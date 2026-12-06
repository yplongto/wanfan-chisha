from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from statistics import median
from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from app.engine import get_all_recipes
from app.main import app
from app.store import Store

SEA_BASS = "oss_qingzhengluyu"
OWNER = {"x-wx-openid": "budget-swap-owner"}
MEMBER = {"x-wx-openid": "budget-swap-member"}
MENUS = "/api/v1/menus"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    db_path = tmp_path / "budget-swaps.sqlite"
    monkeypatch.setenv("DB_PATH", str(db_path))
    store = Store(db_path)
    monkeypatch.setitem(app.state._state, "store", store)
    monkeypatch.setitem(app.state._state, "llm", None)
    monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
    try:
        with TestClient(app) as client:
            yield client
    finally:
        store.close()


def _path(recipe_id: str = SEA_BASS) -> str:
    return f"/api/v1/recipes/{recipe_id}/budget-swaps"


@pytest.mark.parametrize("recipe_id,category", [(SEA_BASS, "水产海鲜"), ("priv_yumipaigutang", "暖心汤羹")])
def test_expensive_dish_gets_cheaper_swaps_in_its_category(client: TestClient, recipe_id: str, category: str) -> None:
    response = client.get(_path(recipe_id), params={"city": "上海", "district": "浦东新区", "servings": 2})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["original_recipe_id"] == recipe_id
    assert body["servings"] == 2 and body["city"] == "上海"
    assert 1 <= len(body["swaps"]) <= 3 and not body["fallback_note"]
    for swap in body["swaps"]:
        assert swap["recipe_id"] != recipe_id and swap["catalog_category"] == category
        assert 0 < swap["estimated_cost"] < body["original_cost"]
        assert swap["estimated_savings"] == round(body["original_cost"] - swap["estimated_cost"], 2) >= 0.50
        assert swap["savings_percent"] == round(100 * swap["estimated_savings"] / body["original_cost"])
        assert swap["minutes_delta"] == swap["total_minutes"] - body["original_minutes"]
        assert swap["cheapest_platform_id"] and swap["cheapest_platform_name"]
        assert swap["value_score"] > 0 and swap["social_rating"] > 0
        assert "预计省" in swap["swap_reason"] and "预估" in swap["social_badge"]


def test_excluded_menu_dishes_are_skipped_before_limit(client: TestClient) -> None:
    base = client.get(_path(), params={"limit": 6}).json()["swaps"]
    first, second, replacement = (swap["recipe_id"] for swap in base[:3])
    response = client.get(_path(), params={"exclude_recipe_ids": f"{first}, , {second},", "limit": 1})
    assert response.status_code == 200, response.text
    assert [swap["recipe_id"] for swap in response.json()["swaps"]] == [replacement]


def test_unknown_recipe_and_menu_return_404(client: TestClient) -> None:
    assert client.get(_path("unknown-recipe")).status_code == 404
    assert client.get(_path(), params={"menu_id": "unknown-menu"}).status_code == 404


def test_menu_nonmember_is_denied_before_recipe_lookup(client: TestClient) -> None:
    created = client.post(MENUS, headers=OWNER, json={"title": "今晚菜单"})
    assert created.status_code == 200, created.text
    params = {"menu_id": created.json()["id"]}
    assert client.get(_path(), headers=OWNER, params=params).status_code == 200
    assert client.get(_path(), headers=MEMBER, params=params).status_code == 403
    assert client.get(_path("unknown-recipe"), headers=MEMBER, params=params).status_code == 403


def test_menu_member_sees_shared_private_recipe_and_shared_fridge_only(client: TestClient) -> None:
    original = next(recipe for recipe in get_all_recipes() if recipe.id == SEA_BASS)
    private_id = "private-budget-swap-bass"
    recipe = original.model_copy(update={"id": private_id, "name": "房主私房清蒸鲈鱼"})
    saved = client.post("/api/v1/recipes/private", headers=OWNER, json=recipe.model_dump(mode="json"))
    assert saved.status_code == 200, saved.text
    created = client.post(MENUS, headers=OWNER, json={"title": "共享菜单"})
    assert created.status_code == 200, created.text
    menu = created.json()
    joined = client.post(f"{MENUS}/join", headers=MEMBER, json={"invite_code": menu["invite_code"]})
    assert joined.status_code == 200, joined.text

    path = _path(private_id)
    params = {"menu_id": menu["id"]}
    assert client.get(path, headers=MEMBER, params=params).status_code == 404
    shared = client.post(f"{MENUS}/{menu['id']}/dishes", headers=OWNER, json={"recipe_id": private_id})
    assert shared.status_code == 200, shared.text
    assert client.get(path, headers=MEMBER).status_code == 404
    initial = client.get(path, headers=MEMBER, params=params)
    assert initial.status_code == 200, initial.text
    assert initial.json()["original_cost"] > 0 and initial.json()["swaps"]

    fish = original.ingredients[0]
    stock = {"name": fish.name, "amount": fish.amount, "unit": fish.unit}
    assert client.post("/api/v1/fridge", headers=MEMBER, json=stock).status_code == 200
    assert client.get(path, headers=MEMBER, params=params).json() == initial.json()
    assert client.post(f"{MENUS}/{menu['id']}/fridge", headers=OWNER, json=stock).status_code == 200
    stocked = client.get(path, headers=MEMBER, params=params)
    assert stocked.status_code == 200, stocked.text
    assert stocked.json()["original_cost"] == 0 and stocked.json()["swaps"] == []
    assert stocked.json()["fallback_note"]

    assert client.post(f"{MENUS}/{menu['id']}/leave", headers=MEMBER).status_code == 200
    assert client.get(path, headers=MEMBER, params=params).status_code == 403


def test_personal_fridge_increases_candidate_savings_and_value(client: TestClient) -> None:
    params = {"city": "上海", "limit": 6}
    candidate_id = "oss_bashayuliu"
    before = client.get(_path(), headers=OWNER, params=params).json()
    original_candidate = next(swap for swap in before["swaps"] if swap["recipe_id"] == candidate_id)
    stocked = client.post("/api/v1/fridge", headers=OWNER, json={"name": "巴沙鱼柳", "amount": 320, "unit": "g"})
    assert stocked.status_code == 200, stocked.text
    after = client.get(_path(), headers=OWNER, params=params).json()
    candidate = next(swap for swap in after["swaps"] if swap["recipe_id"] == candidate_id)
    assert after["original_cost"] == before["original_cost"]
    assert candidate["estimated_savings"] > original_candidate["estimated_savings"]
    assert candidate["value_score"] > original_candidate["value_score"]
    assert client.get(_path(), headers=MEMBER, params=params).json() == before


def test_threshold_and_unusable_candidate_filtering(client: TestClient) -> None:
    seed = next(recipe for recipe in get_all_recipes() if recipe.id == SEA_BASS)
    fish = seed.ingredients[0]
    entries = [("base", 0.048, seed.steps), ("boundary", 0.047, seed.steps), ("near", 0.04702, seed.steps), ("zero", 0, seed.steps), ("no-steps", 0.02, [])]
    recipes = [seed.model_copy(update={
        "id": recipe_id, "name": recipe_id, "cuisine": "测试菜系", "catalog_category": "测试分类", "flavor_tags": [], "steps": steps,
        "ingredients": [fish.model_copy(update={"ref_price_per_unit": price})],
    }) for recipe_id, price, steps in entries]
    app.state.store.upsert_synced_recipes((recipe, "budget-tests", f"{recipe.id}.json") for recipe in recipes)
    response = client.get(_path("base"))
    assert response.status_code == 200, response.text
    assert [(swap["recipe_id"], swap["estimated_savings"]) for swap in response.json()["swaps"]] == [("boundary", 0.50)]
    assert response.json()["swaps"][0]["cheapest_platform_id"] == "duoduo"


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 7}, {"servings": 0}, {"servings": 9}, {"lat": 91}, {"lng": -181}])
def test_query_bounds(client: TestClient, params: dict[str, int]) -> None:
    assert client.get(_path(), params=params).status_code == 422


def test_very_low_cost_returns_fallback_within_latency_budget(client: TestClient) -> None:
    recipes = get_all_recipes()
    app.state.store.upsert_synced_recipes(
        (recipes[index % len(recipes)].model_copy(update={"id": f"budget-bench-{index}"}), "benchmark", f"{index}.json")
        for index in range(1280 - len(recipes))
    )
    path, params = _path("oss_suanrongshengcai"), {"city": "上海"}
    start = perf_counter()
    cold = client.get(path, params=params)
    assert perf_counter() - start < 1.0
    assert cold.status_code == 200, cold.text
    assert 0 < cold.json()["original_cost"] < 5 and cold.json()["swaps"] == []
    assert cold.json()["fallback_note"]

    samples = []
    for _ in range(7):
        start = perf_counter()
        warm = client.get(path, params=params)
        samples.append((perf_counter() - start) * 1000)
        assert warm.status_code == 200 and warm.content == cold.content
    assert median(samples) < 50, f"warm p50 {median(samples):.2f} ms"
