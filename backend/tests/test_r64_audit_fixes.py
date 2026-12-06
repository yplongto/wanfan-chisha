from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import Store


BLIND_BOX = "/api/v1/plans/blind-box"
GROCERY = "/api/v1/grocery"
INSTANT_PLATFORMS = ["xiaoxiang", "dingdong", "hema", "pupu", "qixian"]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(":memory:")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        with TestClient(app, headers={"x-wx-openid": "r64-audit"}) as test_client:
            yield test_client


def _post(client: TestClient, path: str, **payload) -> dict:
    response = client.post(path, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _grocery_for_box(client: TestClient, box: dict, **payload) -> dict:
    return _post(client, GROCERY, recipe_ids=[dish["recipe_id"] for dish in box["dishes"]], servings=box["servings"], **payload)


def _assert_checkout_matches(box: dict, grocery: dict) -> None:
    strategy = grocery["best_buy_strategy"]
    assert box["cheapest_platform_id"] == strategy["best_single_platform_id"]
    assert box["cheapest_platform_name"] == strategy["best_single_platform_name"]
    assert box["cheapest_payable_total"] == strategy["best_single_payable_total"]
    assert box["savings_vs_highest_platform"] == strategy["savings_vs_highest"]
    assert box["takeout_comparison"] == grocery["takeout_comparison"]


def test_r64_blind_box_excludes_disabled_platform_from_checkout(client: TestClient) -> None:
    baseline = _post(client, BLIND_BOX, city="广州", seed=1)
    cheapest = baseline["cheapest_platform_id"]
    assert cheapest in INSTANT_PLATFORMS

    disabled = [cheapest]
    box = _post(client, BLIND_BOX, city="广州", seed=1, disabled_platforms=disabled)
    assert box["cheapest_platform_id"] in set(INSTANT_PLATFORMS) - set(disabled)
    assert all(dish["cheapest_platform_id"] not in disabled for dish in box["dishes"])
    _assert_checkout_matches(box, _grocery_for_box(client, box, city="广州", disabled_platforms=disabled))


def test_r64_blind_box_honors_platform_preference_within_price_threshold(client: TestClient) -> None:
    payload = {"city": "上海", "theme": "quick_15m", "seed": 1}
    baseline = _post(client, BLIND_BOX, **payload)
    assert baseline["cheapest_platform_id"] == "xiaoxiang"

    preferred = ["dingdong"]
    box = _post(client, BLIND_BOX, **payload, preferred_platforms=preferred)
    grocery = _grocery_for_box(client, box, city="上海", preferred_platforms=preferred)
    assert box["cheapest_platform_id"] == "dingdong"
    assert 0 < round(box["cheapest_payable_total"] - baseline["cheapest_payable_total"], 2) <= 0.50
    _assert_checkout_matches(box, grocery)


@pytest.mark.parametrize(("city", "disabled"), [
    ("广州", [*INSTANT_PLATFORMS, "duoduo"]),
    ("广州", INSTANT_PLATFORMS),
    ("温州", ["hema", "duoduo"]),
], ids=["all-platforms", "all-instant", "all-covered-in-city"])
def test_r64_blind_box_uses_reference_cost_without_instant_checkout(client: TestClient, city: str, disabled: list[str]) -> None:
    box = _post(client, BLIND_BOX, city=city, seed=1, disabled_platforms=disabled, preferred_platforms=["hema"])
    assert (box["cheapest_platform_id"], box["cheapest_platform_name"], box["cheapest_payable_total"], box["savings_vs_highest_platform"]) == (
        None, "", 0.0, 0.0,
    )
    assert box["dishes"] and all(dish["cheapest_platform_id"] is None for dish in box["dishes"])
    assert "参考价" in box["fun_tagline"]

    comparison = box["takeout_comparison"]
    cost = comparison["self_cook_cost"]
    grocery = _grocery_for_box(client, box, city=city)
    assert cost == grocery["estimated_ingredients_total"] > 0
    assert box["within_budget"] is (cost <= box["budget"])
    assert box["budget_remaining"] == round(max(0.0, box["budget"] - cost), 2)
    takeout = comparison["estimated_takeout_cost"]
    assert takeout > cost
    assert comparison["saved_vs_takeout"] == round(takeout - cost, 2)
    assert comparison["saved_pct"] == round(comparison["saved_vs_takeout"] * 100 / takeout)
    assert comparison["self_cook_calories"] == sum(dish["total_calories"] for dish in box["dishes"])


@pytest.mark.parametrize("field", ["disabled_platforms", "preferred_platforms"])
def test_r64_blind_box_validates_platform_ids(client: TestClient, field: str) -> None:
    response = client.post(BLIND_BOX, json={field: ["unknown"]})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field, 0]
