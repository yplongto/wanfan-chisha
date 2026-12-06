from __future__ import annotations

import json
import math
from collections import Counter, defaultdict

import pytest

from app.engine import SEED_PATH, _build_timeline, merge_grocery
from app.pricing import RETAIL_PACK_SPECS, convert_amount, infer_pack_spec, resolve_ingredient_pricing
from app.schemas import GroceryListRequest, IngredientItem, Recipe, StepPhase, TimelineNode, TimelineRequest


_ROUND_32_BY_CUISINE = {
    "湘菜": ("湘味擂辣椒皮蛋", "湘味小炒黄牛肉", "湘式干锅花菜", "酸豆角炒肉末", "家常剁椒蒸鱼块"),
    "东北菜": ("东北小鸡炖蘑菇", "尖椒焖干豆腐", "东北酸菜白肉砂锅", "糖醋脆皮锅包肉", "蒜香溜肉段"),
    "江浙菜": ("杭式油焖春笋", "本帮糖醋小排", "雪菜炒毛豆", "葱烤鲫鱼", "江南油爆虾"),
    "粤菜": ("凉瓜炒牛肉", "广式梅菜蒸肉饼", "广式豉油皇炒面", "豉汁排骨蒸芋头", "广式啫啫鸡煲"),
}
_PLATFORMS = {"xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"}


@pytest.fixture(scope="module")
def seed_recipes() -> list[Recipe]:
    return [Recipe.model_validate(row) for row in json.loads(SEED_PATH.read_text(encoding="utf-8"))]


def test_seed_recipes_100_count_and_uniqueness(seed_recipes: list[Recipe]) -> None:
    assert len(seed_recipes) >= 100
    assert len({recipe.id for recipe in seed_recipes}) == len(seed_recipes)
    assert len({recipe.name for recipe in seed_recipes}) == len(seed_recipes)


@pytest.mark.parametrize("cuisine", tuple(_ROUND_32_BY_CUISINE))
def test_seed_recipes_round_32_cuisine_coverage(seed_recipes: list[Recipe], cuisine: str) -> None:
    coverage = Counter(recipe.cuisine for recipe in seed_recipes)
    assert coverage[cuisine] >= 5
    cuisine_names = {recipe.name for recipe in seed_recipes if recipe.cuisine == cuisine}
    assert set(_ROUND_32_BY_CUISINE[cuisine]) <= cuisine_names


def test_seed_recipes_100_six_platform_checkout_and_unit_prices(seed_recipes: list[Recipe]) -> None:
    for recipe in seed_recipes:
        for ingredient in recipe.ingredients:
            context = (recipe.id, ingredient.ingredient_id)
            assert 0 < ingredient.ref_price_per_unit < math.inf, context
            assert ingredient.ingredient_id in RETAIL_PACK_SPECS, context
            assert infer_pack_spec(ingredient) == RETAIL_PACK_SPECS[ingredient.ingredient_id], context

        grocery = merge_grocery(GroceryListRequest(recipe_ids=[recipe.id], servings=2, city="广州"))
        assert {quote.platform_id for quote in grocery.platform_quotes} == _PLATFORMS, recipe.id
        for quote in grocery.platform_quotes:
            context = (recipe.id, quote.platform_id)
            assert quote.is_covered_in_city, context
            assert 0 < quote.estimated_checkout_basket_total <= quote.estimated_checkout_payable_total < math.inf, context
            assert len(quote.dish_quotes) == 1 and quote.dish_quotes[0].recipe_id == recipe.id, context
            assert 0 < quote.dish_quotes[0].estimated_checkout_cost < math.inf, context

        items = [*grocery.items, *grocery.pantry_staples_folded]
        assert {item.ingredient_id for item in items} == {ingredient.ingredient_id for ingredient in recipe.ingredients}, recipe.id
        for item in items:
            context = (recipe.id, item.ingredient_id)
            spec = RETAIL_PACK_SPECS[item.ingredient_id]
            assert (item.pack_label, item.pack_size, item.pack_unit) == (spec.label, spec.size, spec.unit), context
            assert item.platform_pack_prices.keys() == item.platform_unit_prices_per_500g.keys() == _PLATFORMS, context
            if not item.is_pantry_staple:
                assert item.packs_needed > 0 and 0 < item.estimated_pack_cost < math.inf, context
            grams = convert_amount(item.pack_size, item.pack_unit, "g")
            if grams is not None:
                assert item.unit_price_label.endswith("/斤") and 0 < item.unit_price_per_500g < math.inf, context
            for platform_id, pack_price in item.platform_pack_prices.items():
                unit_price = item.platform_unit_prices_per_500g[platform_id]
                assert 0 < pack_price < math.inf and 0 < unit_price < math.inf, (*context, platform_id)
                if not item.is_pantry_staple:
                    assert 0 < item.platform_pack_costs[platform_id] < math.inf, (*context, platform_id)
                if grams is not None:
                    assert unit_price == pytest.approx(pack_price * 500 / grams, abs=0.00501), (*context, platform_id)


def test_seed_recipes_round_32_steps_remain_serial_within_each_dish(seed_recipes: list[Recipe]) -> None:
    by_name = {recipe.name: recipe for recipe in seed_recipes}
    recipes = [by_name[name] for names in _ROUND_32_BY_CUISINE.values() for name in names]
    timeline = _build_timeline(TimelineRequest(recipe_ids=[recipe.id for recipe in recipes]), recipes)
    assert (timeline.dish_count, timeline.servings) == (20, 2)
    assert timeline.serial_total_minutes == sum(step.duration_minutes for recipe in recipes for step in recipe.steps)
    assert 0 < timeline.orchestrated_total_minutes < timeline.serial_total_minutes
    assert [node.order for node in timeline.nodes] == list(range(1, len(timeline.nodes) + 1))

    by_recipe: dict[str, list[TimelineNode]] = defaultdict(list)
    for node in timeline.nodes:
        by_recipe[node.recipe_id].append(node)
    for recipe in recipes:
        assert recipe.base_servings == 2 and recipe.source_label and recipe.tips and recipe.flavor_tags
        assert recipe.steps[0].phase == StepPhase.PREP and any(step.phase != StepPhase.PREP for step in recipe.steps)
        assert [step.step_no for step in recipe.steps] == list(range(1, len(recipe.steps) + 1)), recipe.id
        end = 0.0
        for step, node in zip(recipe.steps, by_recipe[recipe.id], strict=True):
            assert (node.action, node.phase, node.timer_seconds) == (step.instruction, step.phase, step.timer_seconds), recipe.id
            assert end <= node.start_minute < node.end_minute, (recipe.id, step.step_no)
            assert node.end_minute - node.start_minute == pytest.approx(step.duration_minutes), (recipe.id, step.step_no)
            if step.timer_seconds is not None:
                assert 0 < step.timer_seconds <= step.duration_minutes * 60, (recipe.id, step.step_no)
            end = node.end_minute


def test_seed_recipes_round_32_retail_fallback_for_alias_and_kg() -> None:
    ingredient = IngredientItem(ingredient_id="imported_tofu_sheet", name="千张", category="豆制品与菌菇", amount=0.4, unit="kg")
    price = resolve_ingredient_pricing(ingredient, ingredient.amount)
    assert (price.pack_spec.label, price.unit_price, price.pack_price, price.packs_needed, price.pack_cost) == ("250g/袋", 24, 6, 2, 12)
