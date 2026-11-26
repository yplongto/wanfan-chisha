from __future__ import annotations

from app.models.schemas import (
    DailyMealPlan,
    DishCategory,
    MealPlanRequest,
    MealPlanResponse,
    PlanMode,
    PlannedDish,
    Recipe,
    SourceType,
    SwapDishRequest,
)
from app.services.scaling import load_recipes, scale_recipe_for_servings
from app.services.timeline import build_orchestrated_timeline

WEEKDAY_LABELS = ["周一晚餐", "周二晚餐", "周三晚餐", "周四晚餐", "周五晚餐", "周六家宴", "周日家宴"]


def determine_dish_slots(servings: int, meat_ratio: float) -> list[DishCategory]:
    """根据用餐人数与荤素偏重比动态决定一餐的菜品槽位结构"""
    if servings == 1:
        total_main = 2
        include_soup = False
    elif servings == 2:
        total_main = 2
        include_soup = True
    elif servings <= 4:
        total_main = 3
        include_soup = True
    elif servings <= 6:
        total_main = 4
        include_soup = True
    else:
        total_main = 5
        include_soup = True

    meat_slots = round(total_main * meat_ratio)
    veg_slots = total_main - meat_slots

    slots: list[DishCategory] = []
    for i in range(meat_slots):
        # 交替纯荤与半荤半素，让餐桌搭配更均衡
        slots.append(DishCategory.MEAT if i % 2 == 0 else DishCategory.MIXED)
    for _ in range(veg_slots):
        slots.append(DishCategory.VEG)
    if include_soup:
        slots.append(DishCategory.SOUP)
    return slots


def _is_excluded(recipe: Recipe, excluded_keywords: list[str]) -> bool:
    if not excluded_keywords:
        return False
    for kw in excluded_keywords:
        kw_clean = kw.strip()
        if not kw_clean:
            continue
        if kw_clean in recipe.name:
            return True
        if any(kw_clean in ing.name and not ing.is_optional for ing in recipe.ingredients):
            return True
    return False


def score_recipe(
    recipe: Recipe,
    max_prep: int,
    max_cook: int,
    preferred_flavors: list[str],
    liked_ids: list[str],
    recently_used_ids: set[str],
) -> float:
    """多目标加权推荐打分 (好吃度 + 复杂度契合 + 个人口味 + 私域菜谱激励 - 近期重复惩罚)"""
    score = recipe.taste_score * 20.0  # 基础好吃度 (最高 100)

    # 复杂度软硬约束
    if recipe.prep_complexity > max_prep:
        score -= (recipe.prep_complexity - max_prep) * 18.0
    else:
        score += (max_prep - recipe.prep_complexity) * 2.5

    if recipe.cook_complexity > max_cook:
        score -= (recipe.cook_complexity - max_cook) * 18.0
    else:
        score += (max_cook - recipe.cook_complexity) * 2.5

    # 个人口味/菜系匹配激励
    for pref in preferred_flavors:
        if pref in recipe.cuisine or any(pref in tag for tag in recipe.flavor_tags):
            score += 14.0

    # 显式喜爱菜谱激励
    if recipe.id in liked_ids:
        score += 22.0

    # 私域独家菜谱高优推荐激励
    if recipe.source_type == SourceType.PRIVATE:
        score += 8.0

    # 周菜单防吃腻短期衰减惩罚
    if recipe.id in recently_used_ids:
        score -= 45.0

    return round(score, 2)


def generate_meal_plan(req: MealPlanRequest) -> MealPlanResponse:
    all_recipes = [
        r for r in load_recipes()
        if not _is_excluded(r, req.excluded_ingredients) and r.taste_score >= req.min_taste_score - 0.3
    ]
    if not all_recipes:
        all_recipes = load_recipes()

    num_days = 1 if req.mode == PlanMode.DAILY else max(req.days, 3)
    slots = determine_dish_slots(req.servings, req.meat_ratio)

    used_across_days: set[str] = set()
    daily_plans: list[DailyMealPlan] = []

    for d_idx in range(num_days):
        day_dishes: list[PlannedDish] = []
        used_today: set[str] = set()

        for slot_cat in slots:
            candidates = [
                r for r in all_recipes
                if r.id not in used_today and (
                    r.category == slot_cat
                    or (slot_cat == DishCategory.MEAT and r.category == DishCategory.MIXED)
                    or (slot_cat == DishCategory.MIXED and r.category == DishCategory.MEAT)
                )
            ]
            if not candidates:
                candidates = [r for r in all_recipes if r.id not in used_today] or all_recipes

            ranked = sorted(
                candidates,
                key=lambda r: score_recipe(
                    recipe=r,
                    max_prep=req.max_prep_complexity,
                    max_cook=req.max_cook_complexity,
                    preferred_flavors=req.preferred_flavors,
                    liked_ids=req.liked_recipe_ids,
                    recently_used_ids=used_across_days,
                ),
                reverse=True,
            )

            # 若用户设定了较紧的单餐预算，优先在 Top 3 高分候选中挑选符合预算槽位均值的菜品
            chosen = ranked[0]
            if req.budget_per_meal is not None:
                slot_budget = req.budget_per_meal / max(len(slots), 1) * 1.35
                for cand in ranked[:3]:
                    scaled_cand = scale_recipe_for_servings(cand, req.servings, req.city_tier_factor)
                    if scaled_cand.estimated_dish_cost <= slot_budget:
                        chosen = cand
                        break

            used_today.add(chosen.id)
            used_across_days.add(chosen.id)
            day_dishes.append(
                scale_recipe_for_servings(chosen, req.servings, req.city_tier_factor)
            )

        timeline = build_orchestrated_timeline([d.recipe_id for d in day_dishes], req.servings)
        day_cost = round(sum(d.estimated_dish_cost for d in day_dishes), 2)
        day_label = "今日推荐菜单" if num_days == 1 else WEEKDAY_LABELS[d_idx % len(WEEKDAY_LABELS)]

        daily_plans.append(
            DailyMealPlan(
                day_index=d_idx + 1,
                day_label=day_label,
                dishes=day_dishes,
                total_estimated_cost=day_cost,
                serial_time_minutes=timeline.serial_total_minutes,
                orchestrated_time_minutes=timeline.orchestrated_total_minutes,
            )
        )

    return MealPlanResponse(
        servings=req.servings,
        mode=req.mode,
        days=daily_plans,
        total_estimated_cost=round(sum(dp.total_estimated_cost for dp in daily_plans), 2),
    )


def swap_single_dish(req: SwapDishRequest) -> PlannedDish:
    """单菜不满意一键‘换一换’（保持同荤素类型，排除当前已上桌菜谱）"""
    all_recipes = load_recipes()
    current = next((r for r in all_recipes if r.id == req.current_recipe_id), None)
    target_cat = req.target_category or (current.category if current else DishCategory.MIXED)

    blocked = set(req.exclude_recipe_ids) | {req.current_recipe_id}
    candidates = [
        r for r in all_recipes
        if r.id not in blocked
        and not _is_excluded(r, req.excluded_ingredients)
        and (
            r.category == target_cat
            or (target_cat in (DishCategory.MEAT, DishCategory.MIXED) and r.category in (DishCategory.MEAT, DishCategory.MIXED))
        )
    ]
    if not candidates:
        candidates = [r for r in all_recipes if r.id != req.current_recipe_id] or all_recipes

    ranked = sorted(
        candidates,
        key=lambda r: score_recipe(
            recipe=r,
            max_prep=req.max_prep_complexity,
            max_cook=req.max_cook_complexity,
            preferred_flavors=req.preferred_flavors,
            liked_ids=[],
            recently_used_ids=set(),
        ),
        reverse=True,
    )
    return scale_recipe_for_servings(ranked[0], req.servings, req.city_tier_factor)
