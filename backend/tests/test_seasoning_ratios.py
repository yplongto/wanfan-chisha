from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.engine import SEED_PATH
from app.main import app
from app.schemas import ScalingType
from app.store import Store


_COMPLETED_RECIPE_IDS = (
    "oss_muxurou",
    "priv_huotuichaofan",
    "oss_荷塘小炒",
    "oss_fanqiedoufujuntang",
    "oss_zicaidanhuatang",
)


@pytest.fixture(scope="module")
def seed_recipes() -> list[dict]:
    return json.loads(SEED_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(":memory:")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        with TestClient(app, headers={"x-wx-openid": "seasoning-ratios-test"}) as test_client:
            yield test_client


def _seasonings(ingredients: list[dict]) -> list[dict]:
    return [ingredient for ingredient in ingredients if ingredient.get("is_pantry_staple") is True or ingredient["category"] == "厨房常备调料"]


def test_seed_recipes_have_valid_seasoning_ratios(seed_recipes: list[dict]) -> None:
    valid_scaling_types = {scaling_type.value for scaling_type in ScalingType}
    for recipe in seed_recipes:
        ingredients = recipe["ingredients"]
        ingredient_ids = [ingredient["ingredient_id"] for ingredient in ingredients]
        assert len(set(ingredient_ids)) == len(ingredient_ids), recipe["id"]

        seasonings = _seasonings(ingredients)
        assert len(seasonings) >= 2, recipe["id"]
        for seasoning in seasonings:
            context = (recipe["id"], seasoning["ingredient_id"])
            assert seasoning["amount"] > 0, context
            assert seasoning["unit"].strip(), context
            assert seasoning["scaling_type"] in valid_scaling_types, context


@pytest.mark.parametrize("recipe_id", _COMPLETED_RECIPE_IDS)
def test_recipe_detail_scales_seasonings_sublinearly(recipe_id: str, seed_recipes: list[dict], client: TestClient) -> None:
    recipe = next(recipe for recipe in seed_recipes if recipe["id"] == recipe_id)
    expected = {ingredient["ingredient_id"]: ingredient for ingredient in _seasonings(recipe["ingredients"])}
    assert 3 <= len(expected) <= 4

    amounts_by_servings = {}
    for servings in (2, 6):
        response = client.get(f"/api/v1/recipes/{recipe_id}", params={"servings": servings})
        assert response.status_code == 200, response.text
        detail = response.json()
        assert (detail["recipe_id"], detail["base_servings"], detail["servings"]) == (recipe_id, 2, servings)

        seasonings = _seasonings(detail["scaled_ingredients"])
        returned = {ingredient["ingredient_id"]: ingredient for ingredient in seasonings}
        assert len(seasonings) == len(expected) and returned.keys() == expected.keys(), servings
        for ingredient_id, seed in expected.items():
            item = returned[ingredient_id]
            assert (item["name"], item["unit"], item["scaling_type"]) == (seed["name"], seed["unit"], seed["scaling_type"]), (servings, ingredient_id)
        amounts_by_servings[servings] = {ingredient_id: item["scaled_amount"] for ingredient_id, item in returned.items()}

    for ingredient_id, seed in expected.items():
        scaled_2 = amounts_by_servings[2][ingredient_id]
        scaled_6 = amounts_by_servings[6][ingredient_id]
        assert scaled_2 == pytest.approx(seed["amount"]), ingredient_id
        assert scaled_2 < scaled_6 < scaled_2 * 3, ingredient_id
