from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import closing
from math import inf
from time import perf_counter
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.engine import SEED_PATH
from app.main import app
from app.schemas import Recipe, RecipeDetailResponse, ScalingType
from app.store import Store


_SERVINGS = (1, 2, 4, 6, 8)
_AROMATICS = {"scallion", "ginger", "garlic"}
_PANTRY_CATEGORY = "厨房常备调料"
_TOMATO_EGGS = "oss_fanqiechaodan"
_DETAIL_PATH = f"/api/v1/recipes/{_TOMATO_EGGS}"
_WARM_LIMIT_SECONDS = 1.0


@pytest.fixture
def store() -> Iterator[Store]:
    with closing(Store(":memory:")) as test_store:
        yield test_store


@pytest.fixture
def client(store: Store, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    def reject_network(transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected outbound HTTP request to {request.url.host}")

    monkeypatch.setenv("DB_PATH", store.db_path)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reject_network)
    monkeypatch.setitem(app.state._state, "store", store)
    monkeypatch.setitem(app.state._state, "llm", None)
    monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
    monkeypatch.setitem(app.state._state, "total_requests", 0)
    monkeypatch.setitem(app.state._state, "error_requests", 0)
    monkeypatch.setitem(app.state._state, "total_latency_ms", 0.0)
    with TestClient(app, headers={"x-wx-openid": "scaling-and-latency-guard"}) as test_client:
        yield test_client


def test_all_seed_recipes_scale_at_one_to_eight_servings(client: TestClient) -> None:
    recipes = [Recipe.model_validate(row) for row in json.loads(SEED_PATH.read_text(encoding="utf-8"))]
    assert recipes, "The curated catalog must not be empty"

    for recipe in recipes:
        ingredient_types = {item.ingredient_id: item.scaling_type for item in recipe.ingredients}
        seasonings = {
            item.ingredient_id for item in recipe.ingredients
            if item.is_pantry_staple or (item.category == _PANTRY_CATEGORY and item.scaling_type == ScalingType.LOG)
        }
        # Aromatics can season a dish and serve as a supporting ingredient.
        main_and_side = (ingredient_types.keys() - seasonings) | (ingredient_types.keys() & _AROMATICS)
        assert len(main_and_side) >= 2, (recipe.id, main_and_side)
        assert len(seasonings) >= 2, (recipe.id, seasonings)
        assert recipe.tips and recipe.tips.strip(), recipe.id

        log_amounts: dict[str, list[float]] = {
            ingredient_id: [] for ingredient_id, scaling_type in ingredient_types.items() if scaling_type == ScalingType.LOG
        }
        for servings in _SERVINGS:
            context = (recipe.id, servings)
            response = client.get(f"/api/v1/recipes/{recipe.id}", params={"servings": servings})
            assert response.status_code == 200, (*context, response.text)
            detail = RecipeDetailResponse.model_validate(response.json())
            assert (detail.recipe_id, detail.servings) == context
            assert detail.tips == recipe.tips, context
            assert len(detail.scaled_ingredients) == len(recipe.ingredients), context
            assert {item.ingredient_id: item.scaling_type for item in detail.scaled_ingredients} == ingredient_types, context
            for item in detail.scaled_ingredients:
                assert 0 < item.scaled_amount < inf, (*context, item.ingredient_id, item.scaled_amount)
                if item.scaling_type == ScalingType.LOG:
                    log_amounts[item.ingredient_id].append(item.scaled_amount)

        for ingredient_id, amounts in log_amounts.items():
            one, two, four, six, eight = amounts
            context = (recipe.id, ingredient_id, amounts)
            assert one <= two <= four <= six <= eight, context
            assert eight < 4 * two, context


@pytest.mark.parametrize(
    ("method", "path", "request_kwargs", "core_field", "cold_read"),
    [
        pytest.param(
            "GET", "/api/v1/recipes/best-value", {"params": {"city": "上海", "servings": 2}},
            "items", "get_price_override_map", id="best-value",
        ),
        pytest.param(
            "GET", "/api/v1/location/city-price-index", {"params": {"city": "上海"}},
            "platforms", "get_price_override_map", id="city-price-index",
        ),
        pytest.param("GET", _DETAIL_PATH, {"params": {"servings": 4}}, "scaled_ingredients", "list_custom_recipes", id="recipe-detail"),
        pytest.param(
            "POST", "/api/v1/grocery", {"json": {"recipe_ids": [_TOMATO_EGGS, "oss_yuxiangrousi"], "city": "上海", "servings": 2}},
            "dish_cost_breakdowns", "list_custom_recipes", id="grocery",
        ),
        pytest.param(
            "POST", f"{_DETAIL_PATH}/compare", {"json": {"city": "上海", "servings": 2}},
            "platform_quotes", "list_custom_recipes", id="dish-compare",
        ),
    ],
)
def test_hot_endpoint_serves_consistent_data_from_warm_cache(
    client: TestClient, store: Store, method: str, path: str, request_kwargs: dict, core_field: str, cold_read: str,
) -> None:
    with patch.object(store, cold_read, wraps=getattr(store, cold_read)) as read:
        cold = client.request(method, path, **request_kwargs)
        assert cold.status_code == 200, cold.text
        cold_data = cold.json()
        assert cold_data[core_field], path
        if core_field == "dish_cost_breakdowns":
            assert len(cold_data[core_field]) == 2, cold_data[core_field]
        cold_reads = read.call_count
        assert cold_reads > 0, (path, cold_read)

        start = perf_counter()
        warm = client.request(method, path, **request_kwargs)
        elapsed = perf_counter() - start

        assert warm.status_code == 200, warm.text
        assert warm.json() == cold_data
        assert read.call_count == cold_reads, f"{path} repeated {cold_read} on a warm request"
        assert elapsed < _WARM_LIMIT_SECONDS, f"{path} warm request took {elapsed:.3f}s"
