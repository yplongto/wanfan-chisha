from __future__ import annotations

import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from threading import Event
from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from app import engine
from app.main import app
from app.schemas import GroceryListRequest, PriceObservationCreate, SourceType
from app.store import Store

BEST_VALUE = "/api/v1/recipes/best-value"
SEASONAL = "/api/v1/seasonal/highlights"
FRIDGE = "/api/v1/fridge"
MENUS = "/api/v1/menus"
CALIBRATE = "/api/v1/prices/calibrate"
TOMATO_EGG = "oss_fanqiechaodan"
OWNER = {"x-wx-openid": "cache-owner"}
MEMBER = {"x-wx-openid": "cache-member"}
TOMATO_PRICE = {"ingredient_name": "番茄", "pack_size": 500, "pack_unit": "g", "pack_price": 30}
NOTE = (
    "【番茄肥牛滑蛋】\n食材：肥牛卷250g、番茄2个、鸡蛋3个、生抽1勺、盐适量\n"
    "步骤：1.番茄切块炒出汁 2.下肥牛煮熟 3.淋入蛋液焖30秒"
)


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    path = tmp_path / "cache.sqlite"
    monkeypatch.setenv("DB_PATH", str(path))
    for key in ("LLM_API_KEY", "AGY_POOL_API_KEY", "CODEX_POOL_API_KEY", "DEEPSEEK_API_KEY", "LLM_FAILOVER_CHAIN"):
        monkeypatch.delenv(key, raising=False)
    store = Store(path)
    monkeypatch.setitem(app.state._state, "store", store)
    monkeypatch.setitem(app.state._state, "llm", None)
    monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
    try:
        with TestClient(app) as client:
            yield client
    finally:
        store.close()


@pytest.fixture
def large_catalog(client: TestClient) -> None:
    seed = engine.get_all_recipes()
    extra_count = 1280 - len(seed)
    assert extra_count >= 0
    assert app.state.store.upsert_synced_recipes(
        (seed[i % len(seed)].model_copy(update={"id": f"bench-{i:04d}"}), "benchmark", f"{i}.json") for i in range(extra_count)
    ) == extra_count
    assert len(engine.get_all_recipes(app.state.store)) == 1280


@pytest.mark.parametrize("path,params", [(BEST_VALUE, {"city": "上海"}), (SEASONAL, {"city": "上海", "month": 7})])
def test_warm_endpoint_under_50ms(client: TestClient, large_catalog: None, path: str, params: dict) -> None:
    cold = client.get(path, params=params)
    assert cold.status_code == 200, cold.text
    assert cold.json()["items" if path == BEST_VALUE else "recommended_dishes"]
    samples = []
    for _ in range(11):
        start = perf_counter()
        warm = client.get(path, params=params)
        samples.append((perf_counter() - start) * 1000)
        assert warm.status_code == 200
        assert warm.content == cold.content
    assert median(samples) < 50, f"{path}: warm p50 {median(samples):.2f} ms"


def _ranked(client: TestClient, path: str, headers: dict = OWNER, **params) -> dict:
    if path == SEASONAL:
        params.setdefault("month", 7)
    response = client.get(path, params={"limit": 500, **params}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _dishes(client: TestClient, path: str, headers: dict = OWNER, **params) -> dict:
    response = _ranked(client, path, headers, **params)
    items = response["items" if path == BEST_VALUE else "recommended_dishes"]
    return {item["recipe_id"]: item for item in items}


@pytest.mark.parametrize("path", [BEST_VALUE, SEASONAL])
def test_single_batch_and_deleted_calibrations_invalidate(client: TestClient, path: str) -> None:
    store = app.state.store
    assert store.price_version == 1

    def checkout() -> float:
        return _dishes(client, path)[TOMATO_EGG]["estimated_checkout_payable_total"]

    original = checkout()
    assert checkout() == original
    single = client.post(CALIBRATE, headers=OWNER, json=TOMATO_PRICE)
    assert single.status_code == 200, single.text
    assert store.price_version == 2
    calibrated = checkout()
    assert calibrated > original

    batch = client.post(f"{CALIBRATE}/batch", headers=OWNER, json={"items": [
        {**TOMATO_PRICE, "pack_price": 51}, {"ingredient_name": "鸡蛋", "pack_size": 6, "pack_unit": "个", "pack_price": 22},
    ]})
    assert batch.status_code == 200 and batch.json()["calibrated_count"] == 2
    assert store.price_version > 2
    assert checkout() > calibrated
    assert _dishes(client, path, MEMBER)[TOMATO_EGG]["estimated_checkout_payable_total"] == original
    for item in batch.json()["items"]:
        assert client.delete(f"/api/v1/prices/calibrations/{item['id']}", headers=OWNER).status_code == 200
    assert checkout() == original


@pytest.mark.parametrize("path", [BEST_VALUE, SEASONAL])
def test_personal_and_shared_fridge_invalidate(client: TestClient, path: str) -> None:
    menu = client.post(MENUS, headers=OWNER, json={"title": "缓存测试菜单"}).json()
    menu_id = menu["id"]
    assert client.post(f"{MENUS}/join", headers=MEMBER, json={"invite_code": menu["invite_code"]}).status_code == 200

    def coverage(headers: dict, **params) -> float:
        return _dishes(client, path, headers, **params)[TOMATO_EGG]["fridge_coverage_ratio"]

    assert coverage(OWNER) == coverage(MEMBER, menu_id=menu_id) == 0
    store = app.state.store
    assert store.fridge_version == 1
    item = {"name": "番茄", "amount": 320, "unit": "g"}
    personal = client.post(FRIDGE, headers=OWNER, json=item)
    assert personal.status_code == 200 and store.fridge_version == 2
    assert coverage(OWNER) > 0
    assert coverage(MEMBER, menu_id=menu_id) == 0
    assert client.delete(f"{FRIDGE}/{personal.json()['id']}", headers=OWNER).status_code == 200
    assert coverage(OWNER) == 0

    shared_path = f"{MENUS}/{menu_id}/fridge"
    shared = client.post(shared_path, headers=OWNER, json=item)
    assert shared.status_code == 200
    stocked = coverage(MEMBER, menu_id=menu_id)
    assert stocked > 0 and coverage(OWNER) == 0
    shared_item = f"{shared_path}/{shared.json()['id']}"
    assert client.patch(shared_item, headers=OWNER, json={"amount": 80}).status_code == 200
    assert 0 < coverage(MEMBER, menu_id=menu_id) < stocked
    assert client.delete(shared_item, headers=OWNER).status_code == 200
    assert coverage(MEMBER, menu_id=menu_id) == 0
    assert client.post(f"{MENUS}/{menu_id}/leave", headers=MEMBER).status_code == 200
    assert client.get(path, headers=MEMBER, params={"menu_id": menu_id}).status_code == 403


@pytest.mark.parametrize("path", [BEST_VALUE, SEASONAL])
def test_import_and_delete_private_recipe_invalidate(client: TestClient, path: str) -> None:
    original = _dishes(client, path)
    assert _dishes(client, path) == original
    store = app.state.store
    assert store.recipe_version == 1
    response = client.post("/api/v1/recipes/import-note", headers=OWNER, json={"text": NOTE})
    assert response.status_code == 200, response.text
    recipe_id = response.json()["recipe"]["id"]
    assert store.recipe_version == 2
    assert recipe_id in _dishes(client, path)
    assert recipe_id not in _dishes(client, path, MEMBER)
    assert client.delete(f"/api/v1/recipes/private/{recipe_id}", headers=OWNER).status_code == 200
    assert store.recipe_version == 3
    assert _dishes(client, path) == original


def test_city_dietary_goal_and_seasonal_only_are_isolated(client: TestClient) -> None:
    baseline = _ranked(client, BEST_VALUE, city="上海")
    guangzhou = _ranked(client, BEST_VALUE, city="广州")
    protein = _ranked(client, BEST_VALUE, city="上海", dietary_goal="high_protein")
    seasonal = _ranked(client, BEST_VALUE, city="上海", seasonal_only=True)
    assert (baseline["city_name"], guangzhou["city_name"]) == ("上海", "广州")
    assert (baseline["dietary_goal"], protein["dietary_goal"]) == ("all", "high_protein")
    assert protein["items"] and protein["items"] != baseline["items"]
    assert 0 < len(seasonal["items"]) < len(baseline["items"])
    assert all(item["seasonal_tag"] for item in seasonal["items"])
    assert _ranked(client, BEST_VALUE, city="上海") == baseline
    assert _ranked(client, BEST_VALUE, city="上海", seasonal_only=True) == seasonal


def test_public_models_and_seed_file_versions_are_isolated(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recipe = next(recipe for recipe in engine.get_all_recipes() if recipe.id == TOMATO_EGG).model_dump(mode="json")
    seed_path = tmp_path / "seed.json"
    seed_path.write_text(json.dumps([recipe]), encoding="utf-8")
    monkeypatch.setattr(engine, "SEED_PATH", seed_path)
    store = app.state.store
    request = GroceryListRequest(recipe_ids=[])
    original = engine.best_value_dishes(request, None, None, 10, store, OWNER["x-wx-openid"])
    original.items[0].social_ratings.clear()
    engine.get_all_recipes(store)[0].ingredients.clear()
    engine._load_seed_recipes()[0].steps.clear()
    assert engine.best_value_dishes(request, None, None, 10, store, OWNER["x-wx-openid"]).items[0].social_ratings
    assert engine.get_all_recipes(store)[0].ingredients and engine.get_all_recipes(store)[0].steps
    for path in (BEST_VALUE, SEASONAL):
        assert _dishes(client, path)[TOMATO_EGG]["name"] == recipe["name"]
    recipe["name"] += "（改版）"
    seed_path.write_text(json.dumps([recipe]), encoding="utf-8")
    assert _dishes(client, BEST_VALUE)[TOMATO_EGG]["name"] == recipe["name"]
    assert _dishes(client, SEASONAL)[TOMATO_EGG]["name"] == recipe["name"]


def test_independent_stores_with_same_path_and_versions_are_isolated() -> None:
    first, second = Store(":memory:"), Store(":memory:")
    try:
        seed = next(recipe for recipe in engine.get_all_recipes() if recipe.id == TOMATO_EGG)
        req = GroceryListRequest(recipe_ids=[])
        for store, name in ((first, "首个菜谱"), (second, "另一菜谱")):
            recipe = seed.model_copy(update={"id": "synced-cache-test", "name": name})
            assert store.upsert_synced_recipes([(recipe, "test", "test.json")]) == 1
        assert first.db_path == second.db_path and first.recipe_version == second.recipe_version == 2
        for store, name in ((first, "首个菜谱"), (second, "另一菜谱"), (first, "首个菜谱")):
            ranked = engine.best_value_dishes(req, None, None, 500, store, "same-user")
            assert next(item.name for item in ranked.items if item.recipe_id == "synced-cache-test") == name
    finally:
        first.close()
        second.close()


def test_read_snapshot_stays_consistent_during_another_connection_write(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    reader = app.state.store
    writer = Store(reader.db_path)
    started, committed = Event(), Event()
    get_prices = reader.get_price_override_map
    checkout_field = "estimated_checkout_payable_total"
    original = _dishes(client, BEST_VALUE)[TOMATO_EGG][checkout_field]

    def read_prices(openid: str):
        started.set()
        assert committed.wait(5)
        return get_prices(openid)

    monkeypatch.setattr(reader, "get_price_override_map", read_prices)
    try:
        # A new limit forces a miss after the SQLite read transaction begins.
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(_dishes, client, BEST_VALUE, limit=499)
            try:
                assert started.wait(5)
                writer.upsert_price_observation(OWNER["x-wx-openid"], PriceObservationCreate(**TOMATO_PRICE))
            finally:
                committed.set()
            assert pending.result(timeout=5)[TOMATO_EGG][checkout_field] == original
        assert reader.price_version == writer.price_version == 2
        assert _dishes(client, BEST_VALUE, limit=499)[TOMATO_EGG][checkout_field] > original
        assert _dishes(client, BEST_VALUE)[TOMATO_EGG][checkout_field] > original
    finally:
        writer.close()


def test_result_cache_expires_and_distinguishes_platform_settings(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    ranking_runs = 0
    clock = 100.0
    grocery_stock = engine._grocery_stock

    def collect_stock(*args):
        nonlocal ranking_runs
        ranking_runs += 1
        return grocery_stock(*args)

    monkeypatch.setattr(engine, "monotonic", lambda: clock)
    monkeypatch.setattr(engine, "_grocery_stock", collect_stock)
    store = app.state.store
    req = GroceryListRequest(recipe_ids=[])

    def rank(request: GroceryListRequest) -> None:
        engine.best_value_dishes(request, None, None, 10, store, OWNER["x-wx-openid"])

    variants = [req] + [req.model_copy(update=fields) for fields in (
        {"member_platforms": ["hema"]}, {"platform_coupons": {"hema": 10}},
        {"disabled_platforms": ["hema"]}, {"preferred_platforms": ["hema"]},
    )]
    for request in variants:
        rank(request)
        rank(request)
    assert ranking_runs == len(variants)
    clock += 61
    rank(req)
    assert ranking_runs == len(variants) + 1


def test_rollback_does_not_publish_a_catalog_or_result(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    store = app.state.store
    seed = next(recipe for recipe in engine.get_all_recipes() if recipe.id == TOMATO_EGG)
    recipe = seed.model_copy(update={"id": "rollback-cache-test", "name": "待提交菜谱", "source_type": SourceType.PRIVATE})
    owner = OWNER["x-wx-openid"]
    menu = client.post(MENUS, headers=OWNER, json={"title": "回滚测试菜单"}).json()
    req = GroceryListRequest(recipe_ids=[], menu_id=menu["id"])

    def visible_name() -> str | None:
        ranked = engine.best_value_dishes(req, None, None, 500, store, owner)
        return next((item.name for item in ranked.items if item.recipe_id == recipe.id), None)

    def fail_menu_insert(*args):
        assert visible_name() == recipe.name
        raise RuntimeError("menu insert failed")

    assert visible_name() is None
    with monkeypatch.context() as patch:
        patch.setattr(store, "add_menu_dish", fail_menu_insert)
        with pytest.raises(RuntimeError, match="menu insert failed"):
            store.save_custom_recipe(recipe, owner_openid=owner, menu_id=menu["id"])
    assert store.recipe_version == 1 and visible_name() is None
    store.save_custom_recipe(recipe.model_copy(update={"name": "已提交菜谱"}), owner_openid=owner)
    assert store.recipe_version == 2 and visible_name() == "已提交菜谱"
