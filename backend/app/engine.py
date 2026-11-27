from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

from app.schemas import (
    CookingStep, DailyMealPlan, DishCategory, FridgeItem, GroceryListRequest,
    GroceryListResponse, MealPlanRequest, MealPlanResponse, MergedGroceryItem,
    OrchestratedTimelineResponse, PlanMode, PlannedDish, PlatformRelayConfig,
    ReadyToCookOption, Recipe, ScaledIngredient, ScalingType, ScenePreset,
    SourceType, StepPhase, SwapDishRequest, TimelineNode, TimelineRequest,
)
from app.store import Store

SEED_PATH = Path(__file__).resolve().parent / "data" / "seed_recipes.json"

SCENE_PRESETS: list[ScenePreset] = [
    ScenePreset(
        id="quick_workday", name="工作日快手", icon="⚡", tagline="25分钟两菜一汤，下班开火不纠结",
        servings=2, meat_ratio=0.5, max_prep_complexity=2, max_cook_complexity=2,
        budget_per_meal=45.0, lunchbox_only=False, preferred_flavors=["快手", "下饭"],
    ),
    ScenePreset(
        id="couple_dinner", name="二人精致晚餐", icon="🕯️", tagline="仪式感拉满的双人精致晚餐",
        servings=2, meat_ratio=0.6, max_prep_complexity=3, max_cook_complexity=3,
        budget_per_meal=88.0, lunchbox_only=False, preferred_flavors=["精致晚餐", "鲜美"],
    ),
    ScenePreset(
        id="lunchbox", name="打工人带饭便当", icon="🍱", tagline="严选耐复热菜品，自动过滤易黄绿叶菜与蒸鱼",
        servings=1, meat_ratio=0.5, max_prep_complexity=2, max_cook_complexity=2,
        budget_per_meal=35.0, lunchbox_only=True, preferred_flavors=["耐复热便当", "下饭"],
    ),
    ScenePreset(
        id="light_fit", name="控卡高蛋白轻食", icon="🥗", tagline="高蛋白低热量，吃饱享瘦无负担",
        servings=1, meat_ratio=0.5, max_prep_complexity=2, max_cook_complexity=2,
        budget_per_meal=45.0, lunchbox_only=False, preferred_flavors=["减脂", "清淡", "高蛋白"],
    ),
    ScenePreset(
        id="clear_fridge", name="清冰箱防浪费", icon="🧊", tagline="优先消耗冰箱临期食材，直减买菜账单",
        servings=2, meat_ratio=0.5, max_prep_complexity=3, max_cook_complexity=3,
        budget_per_meal=40.0, lunchbox_only=False, preferred_flavors=["快手", "下饭"],
    ),
]

_SYNONYMS = {"西红柿": "番茄", "马铃薯": "土豆", "圆白菜": "包菜", "卷心菜": "包菜"}
_DAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
_CATEGORY_FRY_RANK = {DishCategory.VEG: 0, DishCategory.SOUP: 1, DishCategory.MIXED: 2, DishCategory.MEAT: 3}


@lru_cache(maxsize=1)
def _load_seed_recipes() -> list[Recipe]:
    return [Recipe.model_validate(x) for x in json.loads(SEED_PATH.read_text(encoding="utf-8"))]


def get_all_recipes(store: Store | None = None) -> list[Recipe]:
    by_id = {r.id: r for r in _load_seed_recipes()}
    if store is not None:
        for custom in store.list_custom_recipes():
            by_id[custom.id] = custom
    return list(by_id.values())


def _norm_kw(raw: str) -> str:
    return _SYNONYMS.get(raw.strip(), raw.strip())


def _matches_any(name: str, keywords: list[str]) -> bool:
    for raw in keywords:
        kw = _norm_kw(raw)
        if kw and (kw in name or name in kw):
            return True
    return False


def _scale_factor(scaling_type: ScalingType, r: float) -> float:
    if scaling_type == ScalingType.LINEAR:
        return r ** 0.92
    if scaling_type == ScalingType.STEP:
        return 1.0 if r <= 1.0 else (1.5 if r <= 1.5 else (2.0 if r <= 2.5 else 2.5))
    return 1.0 + 0.65 * math.log(r) if r >= 1.0 else max(0.65, r)


def scale_recipe(
    recipe: Recipe,
    servings: int,
    city_tier_factor: float = 1.0,
    use_ready_to_cook: bool = False,
    pantry_ingredients: list[str] | None = None,
) -> PlannedDish:
    pantry = pantry_ingredients or []
    r = servings / recipe.base_servings
    scaled_ings: list[ScaledIngredient] = []
    fridge_matched: list[str] = []

    for ing in recipe.ingredients:
        amt = round(ing.amount * _scale_factor(ing.scaling_type, r), 1)
        in_fridge = _matches_any(ing.name, pantry)
        cost = round(amt * ing.ref_price_per_unit * city_tier_factor, 2)
        if in_fridge and ing.name not in fridge_matched:
            fridge_matched.append(ing.name)
        scaled_ings.append(ScaledIngredient(**ing.model_dump(), scaled_amount=amt, estimated_cost=cost, in_fridge=in_fridge))

    rtc_active = bool(use_ready_to_cook and recipe.ready_to_cook is not None)
    raw_minutes = round(sum(s.duration_minutes for s in recipe.steps), 1)
    if rtc_active and recipe.ready_to_cook is not None:
        dish_cost = round(recipe.ready_to_cook.estimated_price * max(1.0, r) * city_tier_factor, 2)
        total_minutes = round(max(3.0, raw_minutes - recipe.ready_to_cook.saves_minutes), 1)
    else:
        dish_cost = round(sum(i.estimated_cost for i in scaled_ings if not i.is_pantry_staple and not i.in_fridge), 2)
        total_minutes = raw_minutes

    wok_warning = (
        f"当前 {servings} 人份食材量较大，建议「{recipe.name}」分两锅猛火快炒以保持锅气。"
        if servings >= 5 and any(s.phase == StepPhase.ACTIVE_FRY for s in recipe.steps)
        else None
    )
    return PlannedDish(
        recipe_id=recipe.id, name=recipe.name, cuisine=recipe.cuisine, category=recipe.category,
        source_type=recipe.source_type, taste_score=recipe.taste_score,
        prep_complexity=recipe.prep_complexity, cook_complexity=recipe.cook_complexity,
        lunchbox_friendly=recipe.lunchbox_friendly, flavor_tags=recipe.flavor_tags,
        servings=servings, estimated_dish_cost=dish_cost,
        total_calories=round(recipe.calories_per_base_serving * servings),
        total_time_minutes=total_minutes, use_ready_to_cook=rtc_active,
        ready_to_cook=recipe.ready_to_cook, wok_warning=wok_warning,
        family_tip=recipe.family_tip, tips=recipe.tips,
        fridge_matched_items=fridge_matched, ingredients=scaled_ings, steps=recipe.steps,
    )


def _fridge_urgency_bonus(recipe: Recipe, pantry: list[str], fridge_items: list[FridgeItem]) -> float:
    """结合冰箱存放天数计算优先推荐权重：临期食材 (+48) > 近期食用 (+34) > 新鲜库存 (+25)"""
    if not pantry and not fridge_items:
        return 0.0
    bonus = 0.0
    for ing in recipe.ingredients:
        if ing.is_pantry_staple:
            continue
        best_w = 0.0
        for f in fridge_items:
            fn = _norm_kw(f.name)
            if fn and (fn in ing.name or ing.name in fn):
                w = 48.0 if f.freshness == "urgent" else (34.0 if f.freshness == "soon" else 25.0)
                best_w = max(best_w, w)
        if best_w == 0.0 and _matches_any(ing.name, pantry):
            best_w = 25.0
        bonus += best_w
    return bonus


def _is_excluded(recipe: Recipe, excluded: list[str]) -> bool:
    return any(_matches_any(i.name, excluded) or i.ingredient_id in excluded for i in recipe.ingredients) if excluded else False


def _score_recipe(
    recipe: Recipe, pantry: list[str], fridge_items: list[FridgeItem], flavors: list[str],
    liked_ids: set[str], recent_ids: set[str], used_across_days: set[str], dish_cost: float, budget: float | None,
) -> float:
    score = recipe.taste_score * 10.0 + _fridge_urgency_bonus(recipe, pantry, fridge_items)
    score += 20.0 if recipe.id in liked_ids else 0.0
    score += 8.0 if recipe.source_type == SourceType.PRIVATE else 0.0
    if flavors:
        score += 10.0 * sum(1 for f in flavors if any(f in tag or tag in f for tag in recipe.flavor_tags))
    score -= 20.0 if recipe.id in recent_ids else 0.0
    score -= 45.0 if recipe.id in used_across_days else 0.0
    score -= 14.0 if (budget and dish_cost > budget * 0.65) else 0.0
    return score


def _target_dish_count(servings: int, lunchbox_only: bool) -> int:
    if servings <= 2:
        return 2 if (servings == 1 or lunchbox_only) else 3
    return 4 if servings <= 4 else (5 if servings <= 6 else 6)


def generate_plan(req: MealPlanRequest, store: Store | None = None, openid: str = "default") -> MealPlanResponse:
    fset = req.model_fields_set
    preset = next((p for p in SCENE_PRESETS if p.id == req.preset_id), None)
    servings = req.servings if "servings" in fset or not preset else preset.servings
    meat_ratio = req.meat_ratio if "meat_ratio" in fset or not preset else preset.meat_ratio
    max_prep = req.max_prep_complexity if "max_prep_complexity" in fset or not preset else preset.max_prep_complexity
    max_cook = req.max_cook_complexity if "max_cook_complexity" in fset or not preset else preset.max_cook_complexity
    budget = req.budget_per_meal if "budget_per_meal" in fset or not preset else preset.budget_per_meal
    lunchbox_only = bool(req.lunchbox_only or (preset.lunchbox_only if preset else False))
    flavors = list(dict.fromkeys([*(preset.preferred_flavors if preset else []), *req.preferred_flavors]))

    prefs = store.get_preferences(openid) if (store and store.has_preferences(openid)) else None
    fridge_items = store.list_fridge_items(openid) if store else []
    base_pantry = req.pantry_ingredients if ("pantry_ingredients" in fset or not prefs) else prefs.pantry_ingredients
    pantry = list(dict.fromkeys([*(f.name for f in fridge_items), *base_pantry]))
    liked_ids = set(req.liked_recipe_ids) | (set(prefs.liked_recipe_ids) if prefs else set())
    excluded = list(dict.fromkeys([*req.excluded_ingredients, *(prefs.excluded_ingredients if prefs else [])]))
    city_factor = req.city_tier_factor if ("city_tier_factor" in fset or not prefs) else prefs.city_factor
    recent_ids = store.get_recent_cooked_recipe_ids(openid) if store else set()

    hard_pool = [r for r in get_all_recipes(store) if (not lunchbox_only or r.lunchbox_friendly) and not _is_excluded(r, excluded)]
    strict_pool = [r for r in hard_pool if r.prep_complexity <= max_prep and r.cook_complexity <= max_cook and r.taste_score >= req.min_taste_score]
    dish_target = _target_dish_count(servings, lunchbox_only)
    pool = strict_pool if len(strict_pool) >= dish_target else hard_pool

    days_count = req.days if (req.mode == PlanMode.DAILY or req.days > 1) else 5
    used_across_days: set[str] = set()
    daily_plans: list[DailyMealPlan] = []

    for day_idx in range(days_count):
        scaled_map = {r.id: scale_recipe(r, servings, city_factor, False, pantry) for r in pool}
        scored = sorted(
            pool,
            key=lambda r: _score_recipe(r, pantry, fridge_items, flavors, liked_ids, recent_ids, used_across_days, scaled_map[r.id].estimated_dish_cost, budget),
            reverse=True,
        )
        soups = [r for r in scored if r.category == DishCategory.SOUP]
        want_soup = 1 if (dish_target >= 3 and soups and not lunchbox_only) else 0
        main_slots = dish_target - want_soup
        meat_slots = round(main_slots * meat_ratio)
        veg_slots = main_slots - meat_slots
        chosen: list[Recipe] = []
        chosen_ids: set[str] = set()

        def _pick(cands: list[Recipe], cnt: int) -> None:
            for c in cands:
                if len(chosen) >= dish_target or cnt <= 0:
                    break
                if c.id not in chosen_ids:
                    chosen.append(c)
                    chosen_ids.add(c.id)
                    cnt -= 1

        if (pantry or fridge_items) and scored and _fridge_urgency_bonus(scored[0], pantry, fridge_items) > 0:
            top = scored[0]
            chosen.append(top)
            chosen_ids.add(top.id)
            if top.category == DishCategory.SOUP and want_soup > 0:
                want_soup -= 1
            elif top.category in (DishCategory.MEAT, DishCategory.MIXED) and meat_slots > 0:
                meat_slots -= 1
            elif veg_slots > 0:
                veg_slots -= 1

        _pick([r for r in scored if r.category in (DishCategory.MEAT, DishCategory.MIXED)], meat_slots)
        _pick([r for r in scored if r.category in (DishCategory.VEG, DishCategory.MIXED)], veg_slots)
        if want_soup > 0:
            _pick(soups, want_soup)
        if len(chosen) < dish_target:
            _pick(scored, dish_target - len(chosen))

        dishes = [scaled_map[r.id] for r in chosen]
        used_across_days.update(r.id for r in chosen)
        tl = build_timeline(TimelineRequest(recipe_ids=[d.recipe_id for d in dishes], servings=servings), store) if dishes else None
        day_cost = round(sum(d.estimated_dish_cost for d in dishes), 2)
        day_cal = sum(d.total_calories for d in dishes)
        daily_plans.append(DailyMealPlan(
            day_index=day_idx, day_label="今日菜单" if days_count == 1 else _DAY_LABELS[day_idx % 7],
            dishes=dishes, total_estimated_cost=day_cost, cost_per_person=round(day_cost / servings, 2),
            total_calories=day_cal, calories_per_person=round(day_cal / servings),
            serial_time_minutes=tl.serial_total_minutes if tl else 0.0,
            orchestrated_time_minutes=tl.orchestrated_total_minutes if tl else 0.0,
            fridge_hits=list(dict.fromkeys(item for d in dishes for item in d.fridge_matched_items)),
        ))

    return MealPlanResponse(
        servings=servings, mode=req.mode, applied_preset=preset.id if preset else None,
        days=daily_plans, total_estimated_cost=round(sum(d.total_estimated_cost for d in daily_plans), 2),
    )


def swap_dish(req: SwapDishRequest, store: Store | None = None, openid: str = "default") -> PlannedDish:
    all_recipes = get_all_recipes(store)
    by_id = {r.id: r for r in all_recipes}
    current = by_id.get(req.current_recipe_id)
    target_cat = req.target_category or (current.category if current else None)
    blocked = {req.current_recipe_id, *req.exclude_recipe_ids}
    fridge_items = store.list_fridge_items(openid) if store else []
    pantry = list(dict.fromkeys([*(f.name for f in fridge_items), *req.pantry_ingredients]))
    valid = [r for r in all_recipes if r.id not in blocked and (not req.lunchbox_only or r.lunchbox_friendly) and not _is_excluded(r, req.excluded_ingredients)]
    if not valid:
        valid = [r for r in all_recipes if (not req.lunchbox_only or r.lunchbox_friendly) and r.id != req.current_recipe_id] or all_recipes
    cat_ok = [r for r in valid if (target_cat is None or r.category == target_cat) and r.prep_complexity <= req.max_prep_complexity and r.cook_complexity <= req.max_cook_complexity]
    cands = cat_ok or [r for r in valid if target_cat is None or r.category == target_cat] or valid
    best = max(cands, key=lambda r: _score_recipe(r, pantry, fridge_items, req.preferred_flavors, set(), set(), set(), 0.0, None))
    return scale_recipe(best, req.servings, req.city_tier_factor, False, pantry)


def build_timeline(req: TimelineRequest, store: Store | None = None) -> OrchestratedTimelineResponse:
    by_id = {r.id: r for r in get_all_recipes(store)}
    rtc_set = set(req.ready_to_cook_recipe_ids)
    selected = [by_id[rid] for rid in req.recipe_ids if rid in by_id]
    raw_tasks: list[tuple[Recipe, CookingStep]] = []

    for r in selected:
        if r.id in rtc_set and r.ready_to_cook is not None:
            fast_dur = max(3.0, round(sum(s.duration_minutes for s in r.steps) - r.ready_to_cook.saves_minutes, 1))
            rtc_phase = StepPhase.PARALLEL_COOK if any(s.phase == StepPhase.PARALLEL_COOK for s in r.steps) else StepPhase.ACTIVE_FRY
            raw_tasks.append((r, CookingStep(
                step_no=1, phase=rtc_phase, duration_minutes=fast_dur, is_marinate=False, timer_seconds=int(fast_dur * 60),
                instruction=f"拆封净菜/预制包【{r.ready_to_cook.sku_keyword}】快速下锅烹制出锅。",
            )))
        else:
            raw_tasks.extend((r, s) for s in r.steps)

    serial_total = round(sum(s.duration_minutes for _, s in raw_tasks), 1)
    marinate = [(r, s) for r, s in raw_tasks if s.is_marinate]
    parallel = sorted([(r, s) for r, s in raw_tasks if not s.is_marinate and s.phase == StepPhase.PARALLEL_COOK], key=lambda x: x[1].duration_minutes, reverse=True)
    normal_prep = [(r, s) for r, s in raw_tasks if not s.is_marinate and s.phase == StepPhase.PREP]
    active_fry = sorted([(r, s) for r, s in raw_tasks if not s.is_marinate and s.phase == StepPhase.ACTIVE_FRY], key=lambda x: (_CATEGORY_FRY_RANK[x[0].category], x[1].step_no))

    ordered = [*marinate, *parallel, *normal_prep, *active_fry]
    cursor, max_end, other_work = 0.0, 0.0, len(ordered) > 1
    nodes: list[TimelineNode] = []
    for idx, (r, s) in enumerate(ordered, start=1):
        start_m = round(cursor, 1)
        end_m = round(start_m + s.duration_minutes, 1)
        max_end = max(max_end, end_m)
        hint: str | None = None
        if s.is_marinate:
            label, hint = "提前腌泡", ("静置腌泡期间可立即切配下一道菜" if other_work else None)
            cursor += round(s.duration_minutes * (0.5 if other_work else 1.0), 1)
        elif s.phase == StepPhase.PARALLEL_COOK:
            label, hint = "并行煲蒸", "锅具后台煲蒸中，腾出双手同步备菜与快炒"
            cursor += min(2.0, round(s.duration_minutes * 0.25, 1))
        elif s.phase == StepPhase.PREP:
            label = "集中备菜"
            cursor += s.duration_minutes
        else:
            label = "猛火快炒"
            cursor += s.duration_minutes
        action = f"{s.instruction}（{req.servings}人份建议分两锅炒）" if (req.servings >= 5 and s.phase == StepPhase.ACTIVE_FRY) else s.instruction
        nodes.append(TimelineNode(
            order=idx, start_minute=start_m, end_minute=end_m, phase=s.phase, phase_label=label,
            recipe_id=r.id, dish_name=r.name, action=action, parallel_hint=hint, timer_seconds=s.timer_seconds,
        ))

    orchestrated_total = round(max(cursor, max_end), 1)
    return OrchestratedTimelineResponse(
        servings=req.servings, dish_count=len(selected), serial_total_minutes=serial_total,
        orchestrated_total_minutes=orchestrated_total, saved_minutes=round(max(0.0, serial_total - orchestrated_total), 1),
        keep_screen_on_recommended=True, nodes=nodes,
    )


def merge_grocery(req: GroceryListRequest, store: Store | None = None, openid: str = "default") -> GroceryListResponse:
    by_id = {r.id: r for r in get_all_recipes(store)}
    rtc_ids, excluded_ids = set(req.ready_to_cook_recipe_ids), set(req.excluded_ingredient_ids)
    fridge_items = store.list_fridge_items(openid) if store else []
    merged: dict[str, MergedGroceryItem] = {}
    rtc_items: list[ReadyToCookOption] = []

    for rid in req.recipe_ids:
        recipe = by_id.get(rid)
        if not recipe:
            continue
        if rid in rtc_ids and recipe.ready_to_cook is not None:
            factor = max(1.0, req.servings / recipe.base_servings) * req.city_tier_factor
            rtc_items.append(ReadyToCookOption(
                sku_keyword=recipe.ready_to_cook.sku_keyword, platforms=recipe.ready_to_cook.platforms,
                estimated_price=round(recipe.ready_to_cook.estimated_price * factor, 2), saves_minutes=recipe.ready_to_cook.saves_minutes,
            ))
            continue
        scaled = scale_recipe(recipe, req.servings, req.city_tier_factor, False, req.pantry_ingredients)
        for si in scaled.ingredients:
            if si.ingredient_id in excluded_ids:
                continue
            if si.ingredient_id in merged:
                cur = merged[si.ingredient_id]
                cur.total_amount = round(cur.total_amount + si.scaled_amount, 1)
                cur.estimated_cost = round(cur.estimated_cost + si.estimated_cost, 2)
                cur.in_fridge = cur.in_fridge or si.in_fridge
                if recipe.name not in cur.used_in_dishes:
                    cur.used_in_dishes.append(recipe.name)
                cur.substitutes = list(dict.fromkeys([*cur.substitutes, *si.substitutes]))
            else:
                merged[si.ingredient_id] = MergedGroceryItem(
                    ingredient_id=si.ingredient_id, name=si.name, category=si.category,
                    total_amount=si.scaled_amount, unit=si.unit, is_pantry_staple=si.is_pantry_staple,
                    is_optional=si.is_optional, in_fridge=si.in_fridge, used_in_dishes=[recipe.name],
                    substitutes=list(si.substitutes), estimated_cost=si.estimated_cost,
                    search_keyword=si.name.split("/")[0].split("(")[0],
                )

    # 按我的冰箱真实克重/颗数执行全额免买或差额补买扣减
    saved_by_fridge = 0.0
    for item in merged.values():
        if item.is_pantry_staple:
            continue
        if item.in_fridge:
            item.fridge_deducted_amount = item.total_amount
            saved_by_fridge += item.estimated_cost
            continue
        matched_f = [f for f in fridge_items if _norm_kw(f.name) in item.name or item.name in _norm_kw(f.name)]
        if not matched_f:
            continue
        same_unit_stock = sum(
            f.amount for f in matched_f
            if f.unit == item.unit or ({f.unit, item.unit} <= {"个", "颗"})
        )
        if same_unit_stock > 0:
            if same_unit_stock >= item.total_amount:
                item.in_fridge = True
                item.fridge_deducted_amount = item.total_amount
                saved_by_fridge += item.estimated_cost
            else:
                unit_cost = item.estimated_cost / item.total_amount if item.total_amount > 0 else 0.0
                deduct_cost = round(same_unit_stock * unit_cost, 2)
                item.fridge_deducted_amount = round(same_unit_stock, 1)
                item.total_amount = round(item.total_amount - same_unit_stock, 1)
                item.estimated_cost = round(max(0.0, item.estimated_cost - deduct_cost), 2)
                saved_by_fridge += deduct_cost
        else:
            # 单位为“盒/把/份”等非克重匹配时默认整项抵扣免买
            item.in_fridge = True
            item.fridge_deducted_amount = item.total_amount
            saved_by_fridge += item.estimated_cost

    saved_by_fridge = round(saved_by_fridge, 2)
    all_items = list(merged.values())
    staples_folded = [i for i in all_items if i.is_pantry_staple] if req.exclude_pantry_staples else []
    items = sorted(
        [i for i in all_items if not i.is_pantry_staple] if req.exclude_pantry_staples else all_items,
        key=lambda x: (x.is_pantry_staple, x.in_fridge, x.category),
    )
    ingredients_total = round(sum(i.estimated_cost for i in items if not i.in_fridge and not i.is_pantry_staple) + sum(x.estimated_price for x in rtc_items), 2)

    platforms_meta = [
        ("xiaoxiang", "美团小象超市", 0.98, 29.0, 3.0, "wx_miniprogram", "wx58110531c764b252", "pages/index/index"),
        ("dingdong", "叮咚买菜", 1.00, 29.0, 3.5, "wx_miniprogram", "wx1e113254eda17715", "pages/home/index"),
        ("hema", "盒马鲜生", 1.06, 39.0, 5.0, "app_scheme_or_clipboard", None, None),
    ]
    quotes: list[PlatformRelayConfig] = []
    for pid, pname, mult, thresh, fee, jmode, appid, path in platforms_meta:
        basket = round(ingredients_total * mult, 2)
        if basket <= 0:
            gap, payable, instr = thresh, 0.0, "冰箱与常备库已集齐全部食材，无需额外下单！"
        elif basket >= thresh:
            gap, payable, instr = 0.0, basket, f"已满 ¥{thresh:.0f} 免基础运费，复制清单即可一键搜购。"
        else:
            gap, payable = round(thresh - basket, 2), round(basket + fee, 2)
            instr = f"还差 ¥{gap:.1f} 免运费（可顺手补葱姜蒜/牛奶凑单）。"
        quotes.append(PlatformRelayConfig(
            platform_id=pid, platform_name=pname, jump_mode=jmode, wx_app_id=appid, wx_path=path,  # type: ignore[arg-type]
            delivery_threshold=thresh, base_delivery_fee=fee, estimated_basket_total=basket,
            estimated_payable_total=payable, free_shipping_gap=gap, relay_instruction=instr,
        ))

    buy_lines = [f"□ {i.name} {i.total_amount:g}{i.unit}" for i in items if not i.in_fridge] + [f"□ [净菜] {x.sku_keyword}" for x in rtc_items]
    summary = f"【晚饭吃啥·买菜清单 ({req.servings}人份)】\n" + ("\n".join(buy_lines) or "全部食材冰箱已有！")
    if saved_by_fridge > 0:
        summary += f"\n✨ 冰箱消纳立省 ¥{saved_by_fridge:.2f}"

    return GroceryListResponse(
        servings=req.servings, items=items, pantry_staples_folded=staples_folded,
        ready_to_cook_items=rtc_items, clipboard_summary_text=summary,
        estimated_ingredients_total=ingredients_total, saved_by_fridge_amount=saved_by_fridge,
        platform_quotes=quotes,
    )
