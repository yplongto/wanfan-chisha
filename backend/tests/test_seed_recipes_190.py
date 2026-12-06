from __future__ import annotations

import json
import math
from collections.abc import Iterator
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.engine import SEED_PATH
from app.main import app
from app.schemas import DishCategory, DishCompareResponse, IngredientItem, Recipe, RecipeDetailResponse, ScalingType, StepPhase
from app.store import Store


_ROUND_63_START = 180
_ROUND_63_END = 190
_CITY = "上海"
_PLATFORMS = {"xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"}
_PANTRY_CATEGORY = "厨房常备调料"
_CORE_INGREDIENT_IDS = {
    "egg", "preserved_egg", "pressed_egg", "quail_egg", "salted_egg_yolk",
    "dried_tofu", "firm_tofu", "soft_tofu", "tofu_sheet",
}


@pytest.fixture(scope="module")
def seed_recipes() -> list[Recipe]:
    return [Recipe.model_validate(row) for row in json.loads(SEED_PATH.read_text(encoding="utf-8"))]


@pytest.fixture(scope="module", params=range(_ROUND_63_START, _ROUND_63_END), ids=lambda index: f"recipe-{index + 1}")
def round_63_recipe(request: pytest.FixtureRequest, seed_recipes: list[Recipe]) -> Recipe:
    return seed_recipes[request.param]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(":memory:")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        with TestClient(app, headers={"x-wx-openid": "seed-recipes-190"}) as test_client:
            yield test_client


def _price_reference(item: IngredientItem) -> tuple[str, str, str, str, float]:
    return item.ingredient_id, item.name, item.category, item.unit, item.ref_price_per_unit


@pytest.fixture(scope="module")
def previous_price_references(seed_recipes: list[Recipe]) -> set[tuple[str, str, str, str, float]]:
    return {_price_reference(item) for recipe in seed_recipes[:_ROUND_63_START] for item in recipe.ingredients}


def test_seed_recipes_190_count_and_uniqueness(seed_recipes: list[Recipe]) -> None:
    assert len(seed_recipes) >= _ROUND_63_END
    assert len({recipe.id for recipe in seed_recipes}) == len(seed_recipes)
    assert len({recipe.name for recipe in seed_recipes}) == len(seed_recipes)


def test_round_63_recipe_ingredients_and_steps(
    round_63_recipe: Recipe, previous_price_references: set[tuple[str, str, str, str, float]],
) -> None:
    recipe = round_63_recipe
    assert recipe.id.strip() and recipe.name.strip()
    assert recipe.base_servings == 2
    assert recipe.category in {DishCategory.VEG, DishCategory.MEAT, DishCategory.MIXED}
    assert {"快手", "下饭"}.issubset(recipe.flavor_tags)
    assert recipe.tips and recipe.tips.strip()
    assert len({item.ingredient_id for item in recipe.ingredients}) == len(recipe.ingredients)

    seasonings = [item for item in recipe.ingredients if item.category == _PANTRY_CATEGORY or item.is_pantry_staple]
    main_and_side = {item.ingredient_id for item in recipe.ingredients if item not in seasonings and not item.is_optional}
    assert len(main_and_side) >= 2
    assert main_and_side & _CORE_INGREDIENT_IDS
    assert 3 <= len(seasonings) <= 5
    for item in seasonings:
        assert item.category == _PANTRY_CATEGORY and item.is_pantry_staple and not item.is_optional, item.ingredient_id
        assert item.scaling_type == ScalingType.LOG and item.unit in {"g", "ml"}, item.ingredient_id
    for item in recipe.ingredients:
        assert item.name.strip() and item.unit.strip(), item.ingredient_id
        assert 0 < item.amount < math.inf and 0 < item.ref_price_per_unit < math.inf, item.ingredient_id
        assert _price_reference(item) in previous_price_references, _price_reference(item)

    assert 10 <= sum(step.duration_minutes for step in recipe.steps) <= 16
    assert recipe.steps[0].phase == StepPhase.PREP
    assert [step.step_no for step in recipe.steps] == list(range(1, len(recipe.steps) + 1))
    for step in recipe.steps:
        assert step.instruction.strip(), step.step_no
        if step.timer_seconds is not None:
            assert 0 < step.timer_seconds <= step.duration_minutes * 60, step.step_no


@pytest.mark.parametrize("servings", (2, 6))
def test_round_63_six_platform_comparison(round_63_recipe: Recipe, client: TestClient, servings: int) -> None:
    recipe = round_63_recipe
    response = client.post(f"/api/v1/recipes/{recipe.id}/compare", json={"city": _CITY, "servings": servings})
    assert response.status_code == 200, response.text
    comparison = DishCompareResponse.model_validate(response.json())
    assert (comparison.recipe_id, comparison.dish_name, comparison.servings, comparison.city_name) == (recipe.id, recipe.name, servings, _CITY)
    assert len(comparison.platform_quotes) == len(_PLATFORMS)
    assert {quote.platform_id for quote in comparison.platform_quotes} == _PLATFORMS
    covered_platforms = {quote.platform_id for quote in comparison.platform_quotes if quote.is_covered_in_city}
    assert covered_platforms == _PLATFORMS - {"pupu"}
    assert comparison.cheapest_platform_id in covered_platforms
    for quote in comparison.platform_quotes:
        assert 0 < quote.estimated_usage_cost < math.inf, quote.platform_id
        assert 0 < quote.estimated_checkout_cost <= quote.estimated_payable_total < math.inf, quote.platform_id


def test_round_63_scales_seasonings_from_two_to_six(round_63_recipe: Recipe, client: TestClient) -> None:
    recipe = round_63_recipe
    seasonings = {item.ingredient_id: item for item in recipe.ingredients if item.is_pantry_staple}
    for servings in (2, 6):
        response = client.get(f"/api/v1/recipes/{recipe.id}", params={"servings": servings})
        assert response.status_code == 200, (servings, response.text)
        detail = RecipeDetailResponse.model_validate(response.json())
        assert (detail.recipe_id, detail.base_servings, detail.servings) == (recipe.id, 2, servings)
        assert detail.tips == recipe.tips and detail.steps == recipe.steps
        assert detail.total_minutes == sum(step.duration_minutes for step in recipe.steps)

        scaled = {item.ingredient_id: item for item in detail.scaled_ingredients if item.is_pantry_staple}
        assert scaled.keys() == seasonings.keys(), servings
        for ingredient_id, base in seasonings.items():
            item = scaled[ingredient_id]
            context = (ingredient_id, servings)
            assert item.scaling_type == ScalingType.LOG and _price_reference(item) == _price_reference(base), context
            if servings == 2:
                assert item.scaled_amount == base.amount, context
            else:
                assert item.scaled_amount == round(base.amount * (1 + 0.65 * math.log(3)), 1), context
