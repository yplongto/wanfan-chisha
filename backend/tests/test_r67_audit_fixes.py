from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import engine
from app.main import app
from app.schemas import GroceryListRequest, Recipe
from app.store import Store

GROCERY = "/api/v1/grocery"
PORTION = 120
FRESH_INGREDIENTS = {
    "lettuce": ("生菜", "新鲜蔬菜"),
    "soft_tofu": ("嫩豆腐", "豆制品与菌菇"),
    "sea_bass": ("鲈鱼", "水产海鲜"),
}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(tmp_path / "r67.sqlite")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.delenv("WANFAN_REQUIRE_AUTH", raising=False)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        with TestClient(app, headers={"x-wx-openid": "r67-owner"}) as test_client:
            yield test_client


def _post(client: TestClient, path: str, **payload) -> dict:
    response = client.post(path, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def recipe(client: TestClient) -> Recipe:
    return Recipe.model_validate(_post(
        client, "/api/v1/recipes/private", id="r67-fresh-recipe", name="鲈鱼豆腐生菜汤", cuisine="家常菜", category="soup", base_servings=2,
        ingredients=[
            {"ingredient_id": ingredient_id, "name": name, "category": category, "amount": PORTION, "ref_price_per_unit": 0.04}
            for ingredient_id, (name, category) in FRESH_INGREDIENTS.items()
        ],
        steps=[{"step_no": 1, "phase": "active_fry", "instruction": "把食材煮熟", "duration_minutes": 10}],
    ))


def _batch_amounts(grocery: dict) -> dict[str, dict[str, float]]:
    return {
        batch["batch_id"]: {item["ingredient_id"]: item["amount"] for item in batch["items"]}
        for batch in grocery["procurement_batches"]
    }


def test_repeated_recipe_splits_each_fresh_ingredient_between_batches(client: TestClient, recipe: Recipe) -> None:
    grocery = _post(client, GROCERY, recipe_ids=[recipe.id, recipe.id], recipe_days=[1, 4], recipe_day_map={recipe.id: 1}, plan_days=5)

    one_meal = dict.fromkeys(FRESH_INGREDIENTS, PORTION)
    assert _batch_amounts(grocery) == {"buy_now": one_meal, "midweek_topup": one_meal}


def test_stock_with_two_days_left_covers_monday_only(client: TestClient, recipe: Recipe) -> None:
    for name, _ in FRESH_INGREDIENTS.values():
        stock = _post(client, "/api/v1/fridge", name=name, amount=2 * PORTION, unit="g", stored_at=date.today().isoformat(), shelf_life_days=2)
        assert stock["days_left"] == 2

    grocery = _post(client, GROCERY, recipe_ids=[recipe.id, recipe.id], recipe_days=[1, 4], plan_days=5)

    assert _batch_amounts(grocery) == {"buy_now": {}, "midweek_topup": dict.fromkeys(FRESH_INGREDIENTS, PORTION)}
    assert {item["ingredient_id"]: item["fridge_deducted_amount"] for item in grocery["items"]} == dict.fromkeys(FRESH_INGREDIENTS, PORTION)
    monday, thursday = grocery["dish_cost_breakdowns"]
    assert monday["fridge_saved"] > 0
    assert thursday["fridge_saved"] == 0


@pytest.mark.parametrize("recipe_days", [[], [1], [1, 4, 5]])
def test_recipe_days_must_match_recipe_count(client: TestClient, recipe_days: list[int]) -> None:
    response = client.post(GROCERY, json={"recipe_ids": ["recipe", "recipe"], "recipe_days": recipe_days, "plan_days": 5})

    assert response.status_code == 422
    assert "recipe_days length must match recipe_ids" in response.json()["detail"][0]["msg"]


@pytest.mark.parametrize("invalid_day", [0, 8, True, "4", 4.0])
def test_recipe_days_require_strict_integers_from_one_to_seven(client: TestClient, invalid_day: object) -> None:
    response = client.post(GROCERY, json={"recipe_ids": ["recipe", "recipe"], "recipe_days": [1, invalid_day], "plan_days": 5})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "recipe_days", 1]


def test_legacy_recipe_day_map_marks_both_occurrences_with_the_mapped_day(client: TestClient, recipe: Recipe) -> None:
    payload = {"recipe_ids": [recipe.id, recipe.id], "recipe_day_map": {recipe.id: 4}, "plan_days": 5}
    grocery = _post(client, GROCERY, **payload)

    assert _batch_amounts(grocery) == {"buy_now": {}, "midweek_topup": dict.fromkeys(FRESH_INGREDIENTS, 2 * PORTION)}
    assert grocery == _post(client, GROCERY, **payload, recipe_days=[4, 4])


def test_internal_recipe_days_take_precedence_over_request_dates(recipe: Recipe) -> None:
    request = GroceryListRequest(recipe_ids=[recipe.id, recipe.id], recipe_days=[4, 4], recipe_day_map={recipe.id: 4}, plan_days=5)
    grocery = engine.merge_grocery(request, recipe_catalog={recipe.id: recipe}, recipe_days=[1, 4])

    one_meal = dict.fromkeys(FRESH_INGREDIENTS, PORTION)
    assert _batch_amounts(grocery.model_dump()) == {"buy_now": one_meal, "midweek_topup": one_meal}


def test_budget_quote_keeps_dates_aligned_when_skipping_unknown_recipe(client: TestClient, recipe: Recipe) -> None:
    payload = {"recipe_ids": [recipe.id, "missing-recipe", recipe.id], "recipe_days": [1, 2, 4], "plan_days": 5, "include_next_day": False}
    grocery = _post(client, GROCERY, **payload)
    optimized = _post(client, "/api/v1/plans/optimize-budget", **payload)

    assert optimized["current_recipe_ids"] == [recipe.id, recipe.id]
    assert optimized["current_payable_total"] == grocery["takeout_comparison"]["self_cook_cost"]
