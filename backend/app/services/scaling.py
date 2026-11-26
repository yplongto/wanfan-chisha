from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

from app.config import SEED_RECIPES_PATH
from app.models.schemas import (
    PlannedDish,
    Recipe,
    ScaledIngredient,
    ScalingType,
    StepPhase,
)


@lru_cache(maxsize=1)
def load_recipes(seed_path: Path = SEED_RECIPES_PATH) -> list[Recipe]:
    raw_list = json.loads(seed_path.read_text(encoding="utf-8"))
    return [Recipe.model_validate(item) for item in raw_list]


def scale_amount(base_amount: float, base_servings: int, target_servings: int, scaling_type: ScalingType, unit: str) -> float:
    """
    中餐烹饪非线性算量公式:
      - LINEAR (主料肉菜): 近似线性 r^0.92，多人多菜时自动轻微抑制边际过量浪费
      - STEP (葱姜蒜等辅料): 1-2人 x1.0, 3-4人 x1.5, 5-6人 x2.0, 7-8人 x2.5
      - LOG (盐糖酱油底油): 对数曲线 1 + 0.65 * ln(r)，防止4人食变成双倍死咸
    """
    if target_servings == base_servings:
        return round(base_amount, 1)

    ratio = target_servings / max(base_servings, 1)

    if scaling_type == ScalingType.LINEAR:
        val = base_amount * (ratio ** 0.92)
    elif scaling_type == ScalingType.STEP:
        if target_servings <= 2:
            factor = 1.0
        elif target_servings <= 4:
            factor = 1.5
        elif target_servings <= 6:
            factor = 2.0
        else:
            factor = 2.5
        val = base_amount * factor
    else:  # ScalingType.LOG
        if ratio < 1.0:
            val = base_amount * max(0.65, ratio)
        else:
            val = base_amount * (1.0 + 0.65 * math.log(ratio))

    if unit == "个" and val >= 1.0:
        return float(max(1, round(val)))
    if val >= 20:
        return float(round(val / 5.0) * 5)
    return round(val, 1)


def scale_recipe_for_servings(
    recipe: Recipe,
    servings: int,
    city_tier_factor: float = 1.0,
    use_ready_to_cook: bool = False,
) -> PlannedDish:
    scaled_ingredients: list[ScaledIngredient] = []
    dish_cost = 0.0

    for ing in recipe.ingredients:
        s_amt = scale_amount(
            base_amount=ing.amount,
            base_servings=recipe.base_servings,
            target_servings=servings,
            scaling_type=ing.scaling_type,
            unit=ing.unit,
        )
        cost = round(s_amt * ing.ref_price_per_unit * city_tier_factor, 2)
        if not ing.is_pantry_staple:
            dish_cost += cost
        scaled_ingredients.append(
            ScaledIngredient(
                **ing.model_dump(),
                scaled_amount=s_amt,
                estimated_cost=cost,
            )
        )

    if use_ready_to_cook and recipe.ready_to_cook is not None:
        packs = max(1, math.ceil(servings / recipe.base_servings))
        dish_cost = round(recipe.ready_to_cook.estimated_price * packs * city_tier_factor, 2)

    has_active_fry = any(s.phase == StepPhase.ACTIVE_FRY for s in recipe.steps)
    wok_warning = (
        f"当前为 {servings} 人食份量，家用炒锅建议分两锅翻炒，避免食材堆叠出水影响锅气。"
        if servings >= 5 and has_active_fry and not use_ready_to_cook
        else None
    )

    total_time = sum(s.duration_minutes for s in recipe.steps)
    if use_ready_to_cook and recipe.ready_to_cook is not None:
        total_time = max(3.0, total_time - recipe.ready_to_cook.saves_minutes)

    return PlannedDish(
        recipe_id=recipe.id,
        name=recipe.name,
        cuisine=recipe.cuisine,
        category=recipe.category,
        source_type=recipe.source_type,
        taste_score=recipe.taste_score,
        prep_complexity=recipe.prep_complexity,
        cook_complexity=recipe.cook_complexity,
        flavor_tags=recipe.flavor_tags,
        servings=servings,
        estimated_dish_cost=round(dish_cost, 2),
        total_time_minutes=round(total_time, 1),
        use_ready_to_cook=use_ready_to_cook,
        ready_to_cook=recipe.ready_to_cook,
        wok_warning=wok_warning,
        ingredients=scaled_ingredients,
        steps=recipe.steps,
    )
