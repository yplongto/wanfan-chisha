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


_ROUND_53_START = 120
_ROUND_53_END = 130
_PLATFORMS = {"xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"}
_PANTRY_CATEGORY = "厨房常备调料"


@pytest.fixture(scope="module")
def seed_recipes() -> list[Recipe]:
    return [Recipe.model_validate(row) for row in json.loads(SEED_PATH.read_text(encoding="utf-8"))]


@pytest.fixture(scope="module")
def round_53_recipes(seed_recipes: list[Recipe]) -> list[Recipe]:
    recipes = seed_recipes[_ROUND_53_START:_ROUND_53_END]
    assert len(recipes) == _ROUND_53_END - _ROUND_53_START
    return recipes


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(":memory:")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        with TestClient(app, headers={"x-wx-openid": "seed-recipes-130"}) as test_client:
            yield test_client


def test_seed_recipes_130_count_and_uniqueness(seed_recipes: list[Recipe]) -> None:
    assert len(seed_recipes) >= _ROUND_53_END
    assert len({recipe.id for recipe in seed_recipes}) == len(seed_recipes)
    assert len({recipe.name for recipe in seed_recipes}) == len(seed_recipes)


def test_round_53_recipe_ingredients_and_steps(seed_recipes: list[Recipe], round_53_recipes: list[Recipe]) -> None:
    existing_price_refs = {
        (item.ingredient_id, item.category, item.unit, item.ref_price_per_unit)
        for recipe in seed_recipes[:_ROUND_53_START]
        for item in recipe.ingredients
    }
    for recipe in round_53_recipes:
        assert recipe.base_servings == 2, recipe.id
        assert recipe.tips and recipe.tips.strip(), recipe.id
        assert len({item.ingredient_id for item in recipe.ingredients}) == len(recipe.ingredients), recipe.id

        seasonings = [item for item in recipe.ingredients if item.is_pantry_staple or item.category == _PANTRY_CATEGORY]
        main_and_side = [item for item in recipe.ingredients if item not in seasonings and not item.is_optional]
        assert len(main_and_side) >= 2, recipe.id
        assert 3 <= len(seasonings) <= 5, recipe.id
        for item in seasonings:
            context = (recipe.id, item.ingredient_id)
            assert item.category == _PANTRY_CATEGORY and item.is_pantry_staple, context
            assert item.scaling_type == ScalingType.LOG, context
        for item in recipe.ingredients:
            context = (recipe.id, item.ingredient_id)
            assert item.name.strip() and item.unit.strip(), context
            assert 0 < item.amount < math.inf, context
            assert (item.ingredient_id, item.category, item.unit, item.ref_price_per_unit) in existing_price_refs, context

        assert recipe.steps and recipe.steps[0].phase == StepPhase.PREP, recipe.id
        assert [step.step_no for step in recipe.steps] == list(range(1, len(recipe.steps) + 1)), recipe.id
        for step in recipe.steps:
            assert step.instruction.strip(), (recipe.id, step.step_no)
            if step.timer_seconds is not None:
                assert 0 < step.timer_seconds <= step.duration_minutes * 60, (recipe.id, step.step_no)


@pytest.mark.parametrize("servings", [2, 6])
def test_round_53_six_platform_comparison(round_53_recipes: list[Recipe], client: TestClient, servings: int) -> None:
    for recipe in round_53_recipes:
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


def test_round_53_scales_seasonings_from_two_to_six(round_53_recipes: list[Recipe], client: TestClient) -> None:
    seasoning_factor = 1 + 0.65 * math.log(3)
    for recipe in round_53_recipes:
        seasonings = {item.ingredient_id: item for item in recipe.ingredients if item.is_pantry_staple}
        amounts_by_servings = {}
        for servings in (2, 6):
            response = client.get(f"/api/v1/recipes/{recipe.id}", params={"servings": servings})
            assert response.status_code == 200, (recipe.id, response.text)
            detail = RecipeDetailResponse.model_validate(response.json())
            assert (detail.recipe_id, detail.base_servings, detail.servings) == (recipe.id, 2, servings)
            assert detail.tips == recipe.tips and detail.steps == recipe.steps, recipe.id

            scaled_seasonings = [item for item in detail.scaled_ingredients if item.is_pantry_staple]
            assert len(scaled_seasonings) == len(seasonings), (recipe.id, servings)
            assert {item.ingredient_id for item in scaled_seasonings} == seasonings.keys(), (recipe.id, servings)
            for item in scaled_seasonings:
                assert item.unit == seasonings[item.ingredient_id].unit, (recipe.id, item.ingredient_id, servings)
                assert item.scaling_type == ScalingType.LOG, (recipe.id, item.ingredient_id, servings)
            amounts_by_servings[servings] = {item.ingredient_id: item.scaled_amount for item in scaled_seasonings}

        for ingredient_id, item in seasonings.items():
            context = (recipe.id, ingredient_id)
            two = amounts_by_servings[2][ingredient_id]
            six = amounts_by_servings[6][ingredient_id]
            assert two == item.amount, context
            assert two < six < 3 * two, context
            assert six == round(item.amount * seasoning_factor, 1), context
