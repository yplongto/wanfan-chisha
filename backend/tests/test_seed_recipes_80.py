from __future__ import annotations

import json
import math
from collections.abc import Iterator

import pytest

from app.engine import SEED_PATH, best_value_dishes, build_timeline, merge_grocery, scale_recipe
from app.pricing import RETAIL_PACK_SPECS, convert_amount, infer_pack_spec, resolve_ingredient_pricing
from app.schemas import GroceryListRequest, IngredientItem, Recipe, ScalingType, StepPhase, TimelineRequest
from app.store import Store


_ROUND_24_NAMES = (
    "砂锅白菜豆腐煲", "肉末粉丝豆腐煲", "番茄金针菇肥牛砂锅", "香菇滑鸡砂锅煲",
    "榨菜肉丝粉丝煲", "山药枸杞排骨汤", "萝卜丝奶白鲫鱼汤", "广式腊肠砂锅煲仔饭",
    "虾皮煎老豆腐", "洋葱黑椒嫩炒鸡胸肉", "黄瓜木耳炒虾仁", "洋葱黑椒炒牛肉",
    "魔芋结烧鸡腿肉", "番茄巴沙鱼嫩豆腐锅", "金沙咸蛋黄豆腐", "韩式泡菜五花肉豆腐汤",
    "冬瓜海带小排煲", "莲藕肉丸砂锅", "青椒嫩炒鸡蛋干", "潮汕瘦肉干贝砂锅粥",
)
_PLATFORMS = {"xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"}
_SOCIAL_SOURCES = {"xiaohongshu", "dianping", "xiachufang"}


@pytest.fixture(scope="module")
def seed_recipes() -> list[Recipe]:
    return [Recipe.model_validate(row) for row in json.loads(SEED_PATH.read_text(encoding="utf-8"))]


@pytest.fixture(scope="module")
def seed_recipes_by_name(seed_recipes: list[Recipe]) -> dict[str, Recipe]:
    return {recipe.name: recipe for recipe in seed_recipes}


@pytest.fixture
def empty_store() -> Iterator[Store]:
    store = Store(":memory:")
    try:
        yield store
    finally:
        store.close()


def test_seed_recipes_80_count_and_uniqueness(seed_recipes: list[Recipe], seed_recipes_by_name: dict[str, Recipe]) -> None:
    assert len(seed_recipes) >= 80
    assert len({recipe.id for recipe in seed_recipes}) == len(seed_recipes_by_name) == len(seed_recipes)
    assert set(_ROUND_24_NAMES) <= seed_recipes_by_name.keys()


@pytest.mark.parametrize("name", _ROUND_24_NAMES)
def test_seed_recipes_round_24_scale_and_timeline(name: str, seed_recipes_by_name: dict[str, Recipe]) -> None:
    recipe = seed_recipes_by_name[name]
    assert recipe.id.startswith("oss_") and recipe.base_servings == 2
    assert [step.step_no for step in recipe.steps] == list(range(1, len(recipe.steps) + 1))
    assert StepPhase.PREP in {step.phase for step in recipe.steps}

    base = scale_recipe(recipe, servings=2)
    scaled = scale_recipe(recipe, servings=4)
    assert scaled.servings == 4 and scaled.total_calories == 2 * base.total_calories
    assert scaled.estimated_dish_cost > base.estimated_dish_cost > 0
    assert scaled.lunchbox_friendly == recipe.lunchbox_friendly
    assert scaled.steps == recipe.steps
    assert {rating.source for rating in scaled.social_ratings} == _SOCIAL_SOURCES
    assert all(0 < rating.score <= 100 and rating.highlight_tag for rating in scaled.social_ratings)
    if "高蛋白" in recipe.flavor_tags:
        assert "高蛋白" in base.dietary_tags

    for original, unscaled, resized in zip(recipe.ingredients, base.ingredients, scaled.ingredients, strict=True):
        assert resized.ingredient_id == original.ingredient_id
        assert unscaled.scaled_amount == original.amount
        assert resized.scaled_amount >= original.amount > 0
        if original.scaling_type == ScalingType.LINEAR:
            assert resized.scaled_amount == round(original.amount * 2 ** 0.92, 1)

    timeline = build_timeline(TimelineRequest(recipe_ids=[recipe.id], servings=4))
    assert (timeline.dish_count, timeline.servings) == (1, 4)
    assert timeline.serial_total_minutes == scaled.total_time_minutes
    assert 0 < timeline.orchestrated_total_minutes <= timeline.serial_total_minutes
    steps_by_action = {step.instruction: step for step in recipe.steps}
    assert {node.action for node in timeline.nodes} == steps_by_action.keys()
    assert len(timeline.nodes) == len(recipe.steps)
    for node in timeline.nodes:
        step = steps_by_action[node.action]
        assert (node.recipe_id, node.phase, node.timer_seconds) == (recipe.id, step.phase, step.timer_seconds)
        assert node.end_minute - node.start_minute == pytest.approx(step.duration_minutes)
        if step.phase == StepPhase.PARALLEL_COOK or step.is_marinate:
            assert node.parallel_hint


def test_seed_recipes_all_have_positive_six_platform_pack_prices(seed_recipes: list[Recipe]) -> None:
    for recipe in seed_recipes:
        for ingredient in recipe.ingredients:
            assert 0 < ingredient.ref_price_per_unit < math.inf, (recipe.id, ingredient.ingredient_id)
            assert infer_pack_spec(ingredient) == RETAIL_PACK_SPECS[ingredient.ingredient_id]

        grocery = merge_grocery(GroceryListRequest(recipe_ids=[recipe.id], servings=2, city="广州"))
        assert {quote.platform_id for quote in grocery.platform_quotes} == _PLATFORMS
        for quote in grocery.platform_quotes:
            assert quote.is_covered_in_city
            assert 0 < quote.estimated_checkout_basket_total <= quote.estimated_checkout_payable_total < math.inf, (recipe.id, quote.platform_id)

        assert grocery.items
        for item in [*grocery.items, *grocery.pantry_staples_folded]:
            context = (recipe.id, item.ingredient_id)
            assert item.pack_label and item.pack_size > 0, context
            assert item.platform_pack_prices.keys() == item.platform_unit_prices_per_500g.keys() == _PLATFORMS, context
            assert 0 < item.unit_price_per_500g < math.inf, context
            if not item.is_pantry_staple:
                assert item.packs_needed > 0 and item.estimated_pack_cost > 0, context
                assert all(0 < cost < math.inf for cost in item.platform_pack_costs.values()), context
            grams = convert_amount(item.pack_size, item.pack_unit, "g")
            if grams is not None:
                assert item.unit_price_label.endswith("/斤"), context
            for platform, pack_price in item.platform_pack_prices.items():
                unit_price = item.platform_unit_prices_per_500g[platform]
                assert 0 < pack_price < math.inf and 0 < unit_price < math.inf, (*context, platform)
                if grams is not None:
                    assert unit_price == pytest.approx(pack_price * 500 / grams, abs=0.00501), (*context, platform)


def test_seed_recipes_round_24_best_value_uses_instant_checkout(
    seed_recipes: list[Recipe], seed_recipes_by_name: dict[str, Recipe], empty_store: Store,
) -> None:
    request = GroceryListRequest(recipe_ids=[], servings=2, city="广州")
    ranked = best_value_dishes(request, None, None, len(seed_recipes), empty_store, "round-24")
    items = {item.recipe_id: item for item in ranked.items}
    for name in _ROUND_24_NAMES:
        recipe = seed_recipes_by_name[name]
        item = items[recipe.id]
        assert item.name == name and item.value_score > 0
        assert {rating.source for rating in item.social_ratings} == _SOCIAL_SOURCES
        grocery = merge_grocery(request.model_copy(update={"recipe_ids": [recipe.id]}))
        instant_quotes = [q for q in grocery.platform_quotes if q.fulfillment_mode == "instant"]
        cheapest = min(instant_quotes, key=lambda q: q.estimated_checkout_payable_total)
        assert item.cheapest_platform_id == cheapest.platform_id
        assert item.estimated_checkout_payable_total == cheapest.estimated_checkout_payable_total > 0


def test_seed_recipes_new_product_fallback_price_converts_recipe_units() -> None:
    ingredient = IngredientItem(ingredient_id="imported_tofu", name="北豆腐", category="豆制品与菌菇", amount=0.5, unit="kg")
    priced = resolve_ingredient_pricing(ingredient, ingredient.amount)
    assert (priced.pack_spec.label, priced.packs_needed, priced.pack_cost) == ("350g/盒", 2, 7.0)

    explicit = resolve_ingredient_pricing(ingredient.model_copy(update={"ref_price_per_unit": 12}), ingredient.amount)
    assert explicit.pack_price == 4.2
