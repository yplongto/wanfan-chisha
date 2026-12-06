from __future__ import annotations

import json
import math
from collections.abc import Iterator
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.engine import SEED_PATH
from app.main import app
from app.schemas import DishCompareResponse, Recipe, RecipeDetailResponse, ScalingType, StepPhase
from app.store import Store


_ROUND_49_START = 100
_ROUND_49_END = 120
_PLATFORMS = {"xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"}
_PANTRY_CATEGORY = "厨房常备调料"


@pytest.fixture(scope="module")
def seed_recipes() -> list[Recipe]:
    return [Recipe.model_validate(row) for row in json.loads(SEED_PATH.read_text(encoding="utf-8"))]


@pytest.fixture(scope="module")
def round_49_recipes(seed_recipes: list[Recipe]) -> list[Recipe]:
    recipes = seed_recipes[_ROUND_49_START:_ROUND_49_END]
    assert len(recipes) == _ROUND_49_END - _ROUND_49_START
    return recipes


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(":memory:")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        with TestClient(app, headers={"x-wx-openid": "seed-recipes-120"}) as test_client:
            yield test_client


def test_seed_recipes_120_count_and_uniqueness(seed_recipes: list[Recipe]) -> None:
    assert len(seed_recipes) >= _ROUND_49_END
    assert len({recipe.id for recipe in seed_recipes}) == len(seed_recipes)
    assert len({recipe.name for recipe in seed_recipes}) == len(seed_recipes)


def test_round_49_recipe_ratios_and_steps(seed_recipes: list[Recipe], round_49_recipes: list[Recipe]) -> None:
    existing_price_refs = {
        (ingredient.ingredient_id, ingredient.unit, ingredient.ref_price_per_unit)
        for recipe in seed_recipes[:_ROUND_49_START]
        for ingredient in recipe.ingredients
    }
    for recipe in round_49_recipes:
        assert recipe.base_servings == 2, recipe.id
        assert recipe.tips and recipe.tips.strip(), recipe.id
        seasonings = [item for item in recipe.ingredients if item.is_pantry_staple or item.category == _PANTRY_CATEGORY]
        main_and_side = [item for item in recipe.ingredients if item not in seasonings and not item.is_optional]
        assert len(main_and_side) >= 2, recipe.id
        assert 3 <= len(seasonings) <= 5, recipe.id
        for item in seasonings:
            assert item.category == _PANTRY_CATEGORY and item.is_pantry_staple and item.scaling_type == ScalingType.LOG, (recipe.id, item.ingredient_id)
        for item in recipe.ingredients:
            assert (item.ingredient_id, item.unit, item.ref_price_per_unit) in existing_price_refs, (recipe.id, item.ingredient_id)
            assert 0 < item.ref_price_per_unit < math.inf and math.isfinite(item.amount), (recipe.id, item.ingredient_id)
        assert [step.step_no for step in recipe.steps] == list(range(1, len(recipe.steps) + 1)), recipe.id
        assert recipe.steps and recipe.steps[0].phase == StepPhase.PREP, recipe.id
        assert 15 <= sum(step.duration_minutes for step in recipe.steps) <= 25, recipe.id
        for step in recipe.steps:
            assert step.instruction.strip(), (recipe.id, step.step_no)
            if step.timer_seconds is not None:
                assert 0 < step.timer_seconds <= step.duration_minutes * 60, (recipe.id, step.step_no)


@pytest.mark.parametrize("servings", [2, 6])
def test_round_49_six_platform_comparison(round_49_recipes: list[Recipe], client: TestClient, servings: int) -> None:
    for recipe in round_49_recipes:
        response = client.post(f"/api/v1/recipes/{recipe.id}/compare", json={"city": "广州", "servings": servings})
        assert response.status_code == 200, (recipe.id, response.text)
        comparison = DishCompareResponse.model_validate(response.json())
        assert (comparison.recipe_id, comparison.dish_name, comparison.servings) == (recipe.id, recipe.name, servings)
        assert len(comparison.platform_quotes) == len(_PLATFORMS), recipe.id
        assert {quote.platform_id for quote in comparison.platform_quotes} == _PLATFORMS, recipe.id
        for quote in comparison.platform_quotes:
            context = (recipe.id, servings, quote.platform_id)
            assert quote.is_covered_in_city, context
            assert 0 < quote.estimated_usage_cost < math.inf, context
            assert 0 < quote.estimated_checkout_cost <= quote.estimated_payable_total < math.inf, context
        instant_totals = {quote.platform_id: quote.estimated_payable_total for quote in comparison.platform_quotes if quote.fulfillment_mode == "instant"}
        assert comparison.cheapest_checkout_cost == min(instant_totals.values()), recipe.id
        assert instant_totals[comparison.cheapest_platform_id] == comparison.cheapest_checkout_cost, recipe.id


def test_round_49_scales_recipe_detail_from_two_to_six(round_49_recipes: list[Recipe], client: TestClient) -> None:
    seasoning_factor = 1 + 0.65 * math.log(3)
    for recipe in round_49_recipes:
        details = []
        for servings in (2, 6):
            response = client.get(f"/api/v1/recipes/{recipe.id}", params={"servings": servings})
            assert response.status_code == 200, (recipe.id, response.text)
            detail = RecipeDetailResponse.model_validate(response.json())
            assert (detail.recipe_id, detail.base_servings, detail.servings) == (recipe.id, 2, servings)
            assert detail.tips == recipe.tips and detail.steps == recipe.steps, recipe.id
            details.append(detail)

        for ingredient, two, six in zip(recipe.ingredients, details[0].scaled_ingredients, details[1].scaled_ingredients, strict=True):
            context = (recipe.id, ingredient.ingredient_id)
            assert two.ingredient_id == six.ingredient_id == ingredient.ingredient_id, context
            assert two.unit == six.unit == ingredient.unit, context
            assert two.scaled_amount == ingredient.amount, context
            assert two.scaled_amount < six.scaled_amount < 3 * two.scaled_amount, context
            if ingredient.is_pantry_staple:
                assert two.scaling_type == six.scaling_type == ScalingType.LOG, context
                assert six.scaled_amount == round(ingredient.amount * seasoning_factor, 1), context
