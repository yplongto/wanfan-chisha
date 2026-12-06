from __future__ import annotations

import json
import socket
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.engine import get_all_recipes
from app.llm import _PROVIDER_KEY_ENV
from app.main import app
from app.schemas import MenuCreateRequest
from app.store import Store


MENUS = "/api/v1/menus"
FRIDGE = "/api/v1/fridge"
BEST_VALUE = "/api/v1/recipes/best-value"
LOCATION_FACTOR = "/api/v1/location/factor"
SEARCH_POI = "/api/v1/location/search-poi"
COMPARE = "/api/v1/recipes/oss_fanqiechaodan/compare"
LLM_CONFIG = "/api/v1/llm/config"
PRIVATE_RECIPES = "/api/v1/recipes/private"
IMPORT_NOTE = "/api/v1/recipes/import-note"
RECIPE_NOTE = "【番茄炒鸡蛋】\n食材：番茄2个、鸡蛋3个\n步骤：番茄炒软后加入鸡蛋。"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    db_path = tmp_path / "security.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    for name in ("LLM_API_KEY", "LLM_FAILOVER_CHAIN", *(key for keys in _PROVIDER_KEY_ENV.values() for key in keys)):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("AMAP_WEB_SERVICE_KEY", raising=False)
    monkeypatch.delenv("AMAP_API_KEY", raising=False)
    store = Store(db_path)
    monkeypatch.setitem(app.state._state, "store", store)
    monkeypatch.setitem(app.state._state, "llm", None)
    monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(lambda request: httpx.Response(503)))
    for counter in ("total_requests", "error_requests", "total_latency_ms"):
        monkeypatch.setitem(app.state._state, counter, 0)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        store.close()


@pytest.mark.parametrize("payload", ["' OR 1=1 --", "; DROP TABLE fridge_items; --"], ids=["predicate", "statement"])
def test_sql_metacharacters_are_treated_as_data(client: TestClient, monkeypatch: pytest.MonkeyPatch, payload: str) -> None:
    headers = {"x-wx-openid": "sql-regression"}
    store = app.state.store
    with closing(sqlite3.connect(store.db_path)) as db:
        tables_query = "SELECT name FROM sqlite_schema WHERE type = 'table' ORDER BY name"
        tables_before = db.execute(tables_query).fetchall()
        assert ("fridge_items",) in tables_before

        recipes = client.get("/api/v1/recipes", params={"q": payload})
        assert recipes.status_code == 200 and recipes.json() == []

        def amap(request: httpx.Request) -> httpx.Response:
            assert request.url.host == "restapi.amap.com"
            assert request.url.path == "/v3/place/text"
            assert request.url.params["keywords"] == payload
            poi = {"id": "safe-poi", "name": "测试地点", "cityname": "上海市", "location": "121.4,31.2"}
            return httpx.Response(200, json={"status": "1", "pois": [poi]})

        store.set_amap_api_key("fixture-amap-key")
        monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(amap))
        pois = client.get(SEARCH_POI, params={"keywords": payload})
        assert pois.status_code == 200
        assert [poi["id"] for poi in pois.json()] == ["safe-poi"]

        menu = client.post(MENUS, headers=headers, json={"title": payload})
        assert menu.status_code == 200
        saved_menu = client.get(f"{MENUS}/{menu.json()['id']}", headers=headers)
        assert saved_menu.status_code == 200 and saved_menu.json()["title"] == payload

        item = client.post(FRIDGE, headers=headers, json={"name": payload, "amount": 1})
        assert item.status_code == 200
        inventory = client.get(FRIDGE, headers=headers)
        assert inventory.status_code == 200
        assert [(row["id"], row["name"]) for row in inventory.json()] == [(item.json()["id"], payload)]

        receipt = client.post("/api/v1/prices/receipt-parse", headers=headers, json={"text": f"{payload}\n番茄 500g 6.80元"})
        assert receipt.status_code == 200
        assert [(entry["ingredient_name"], entry["pack_price"]) for entry in receipt.json()["saved"]] == [("番茄", 6.8)]
        assert db.execute(tables_query).fetchall() == tables_before
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


@pytest.mark.parametrize("path", [LOCATION_FACTOR, BEST_VALUE])
@pytest.mark.parametrize("field,value", [("lat", "999"), ("lng", "-250"), ("lat", "NaN")])
def test_location_queries_reject_invalid_coordinates(client: TestClient, path: str, field: str, value: str) -> None:
    response = client.get(path, params={field: value})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", field]


@pytest.mark.parametrize(
    "path,body",
    [
        ("/api/v1/plans/generate", {}),
        ("/api/v1/plans/blind-box", {}),
        ("/api/v1/plans/swap", {"current_recipe_id": "oss_fanqiechaodan"}),
        ("/api/v1/grocery", {"recipe_ids": []}),
        ("/api/v1/grocery/export-agent-task", {"recipe_ids": [], "target_platform": "hema"}),
        (COMPARE, {}),
    ],
)
@pytest.mark.parametrize("field,value", [("lat", 999), ("lng", -250), ("lat", float("nan"))], ids=["latitude", "longitude", "nan"])
def test_location_bodies_reject_invalid_coordinates(client: TestClient, path: str, body: dict, field: str, value: float) -> None:
    response = client.post(path, content=json.dumps({**body, field: value}), headers={"content-type": "application/json"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]


@pytest.mark.parametrize(
    "path,field,body",
    [
        ("/api/v1/prices/calibrations", "pack_price", {"ingredient_name": "番茄", "pack_size": 500}),
        ("/api/v1/prices/calibrations", "pack_size", {"ingredient_name": "番茄", "pack_price": 6.8}),
        ("/api/v1/plans/generate", "budget_per_meal", {}),
        ("/api/v1/plans/blind-box", "budget", {}),
    ],
)
@pytest.mark.parametrize("value", [-1, 0, float("inf")], ids=["negative", "zero", "infinite"])
def test_invalid_prices_and_budgets_return_422(client: TestClient, path: str, field: str, body: dict, value: float) -> None:
    response = client.post(path, content=json.dumps({**body, field: value}), headers={"content-type": "application/json"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]


@pytest.mark.parametrize(
    "method,path,field,body,limit",
    [
        ("POST", "/api/v1/grocery", "recipe_ids", {}, 60),
        ("POST", "/api/v1/timeline", "recipe_ids", {}, 40),
        ("POST", MENUS, "recipe_ids", {"title": "测试菜单"}, 40),
        ("PATCH", f"{MENUS}/unused", "recipe_ids", {}, 40),
        ("POST", COMPARE, "menu_recipe_ids", {}, 40),
    ],
)
def test_recipe_id_lists_over_40_return_422(client: TestClient, method: str, path: str, field: str, body: dict, limit: int) -> None:
    response = client.request(method, path, json={**body, field: ["oss_fanqiechaodan"] * (limit + 1)})
    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert error["loc"] == ["body", field] and error["type"] == "too_long" and str(limit) in error["msg"]


def test_poi_keyword_length_is_bounded(client: TestClient) -> None:
    assert client.get(SEARCH_POI, params={"keywords": "某" * 80}).status_code == 200
    assert client.get(SEARCH_POI, params={"keywords": "某" * 81}).status_code == 422


@pytest.mark.parametrize("budget", ["-1", "5000.01", "Inf"])
def test_best_value_rejects_out_of_range_budget(client: TestClient, budget: str) -> None:
    assert client.get(BEST_VALUE, params={"budget_max": budget}).status_code == 422


def test_tiny_budget_and_unknown_city_are_handled(client: TestClient) -> None:
    city = "不存在的测试城市"
    location = client.get(LOCATION_FACTOR, params={"city": city, "live": False})
    assert location.status_code == 200 and location.json()["city_factor"] > 0
    deals = client.get(BEST_VALUE, params={"city": city, "budget_max": 0.5})
    assert deals.status_code == 200
    assert all(item["estimated_checkout_payable_total"] <= 0.5 for item in deals.json()["items"])


def test_menu_version_conflict_preserves_latest_update(client: TestClient) -> None:
    owner = {"x-wx-openid": "menu-owner"}
    created = client.post(MENUS, headers=owner, json={"title": "原菜单"})
    assert created.status_code == 200
    menu = created.json()
    path = f"{MENUS}/{menu['id']}"
    expected_version = menu["version"]
    updated = client.patch(path, headers=owner, json={"title": "已保存", "expected_version": expected_version})
    assert updated.status_code == 200 and updated.json()["version"] == expected_version + 1
    stale = client.patch(path, headers=owner, json={"title": "过期修改", "expected_version": expected_version})
    assert stale.status_code == 409
    assert client.get(path, headers=owner).json() == updated.json()


def test_other_user_cannot_access_private_menu(client: TestClient) -> None:
    owner = {"x-wx-openid": "private-menu-owner"}
    created = client.post(MENUS, headers=owner, json={"title": "私密菜单"})
    assert created.status_code == 200
    path = f"{MENUS}/{created.json()['id']}"
    assert client.get(path, headers={"x-wx-openid": "uninvited"}).status_code in (403, 404)
    assert client.get(path, headers=owner).status_code == 200


def test_other_user_cannot_delete_fridge_item(client: TestClient) -> None:
    owner = {"x-wx-openid": "fridge-owner"}
    created = client.post(FRIDGE, headers=owner, json={"name": "番茄", "amount": 3, "unit": "个"})
    assert created.status_code == 200
    path = f"{FRIDGE}/{created.json()['id']}"
    assert client.delete(path, headers={"x-wx-openid": "another-kitchen"}).status_code == 404
    assert [item["id"] for item in client.get(FRIDGE, headers=owner).json()] == [created.json()["id"]]


@pytest.mark.parametrize("provider,base_url", [
    ("deepseek", "http://169.254.169.254/latest/meta-data"),
    ("deepseek", "http://10.0.0.1:8080/v1"),
    ("deepseek", "http://192.168.1.1/v1"),
    ("deepseek", "file:///etc/passwd"),
    ("deepseek", "http://127.0.0.1:11434/v1"),
    ("deepseek", "http://localhost:11434/v1"),
    ("deepseek", "http://[::ffff:127.0.0.1]/v1"),
    ("ollama", "http://[fd00::1]/v1"),
])
def test_llm_config_rejects_nonpublic_destinations(client: TestClient, provider: str, base_url: str) -> None:
    current = client.get(LLM_CONFIG).json()
    overrides = app.state.store.get_llm_overrides()
    response = client.put(LLM_CONFIG, json={"provider_id": provider, "base_url": base_url})
    assert response.status_code == 400
    assert client.get(LLM_CONFIG).json() == current
    assert app.state.store.get_llm_overrides() == overrides


def test_llm_config_checks_all_dns_results_and_accepts_allowed_hosts(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def resolved(host: str, port: int, **kwargs) -> list[tuple]:
        addresses = {"llm.example": ["93.184.216.34"], "mixed.example": ["93.184.216.34", "172.16.0.1"], "localhost": ["127.0.0.1"]}
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port)) for address in addresses[host]]

    monkeypatch.setattr(socket, "getaddrinfo", resolved)
    rejected = client.put(LLM_CONFIG, json={"provider_id": "deepseek", "base_url": "https://mixed.example/v1"})
    assert rejected.status_code == 400
    for provider, url in (("deepseek", "https://llm.example/v1"), ("ollama", "http://localhost:11434/v1"), ("ollama", "http://[::1]:11434/v1")):
        accepted = client.put(LLM_CONFIG, json={"provider_id": provider, "base_url": url})
        assert accepted.status_code == 200
        assert accepted.json()["base_url"] == url


def test_custom_llm_dispatch_uses_only_validated_dns_addresses(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    address = "93.184.216.34"

    def resolved(host: str, port: int, **kwargs) -> list[tuple]:
        assert host == "llm.example"
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port))]

    monkeypatch.setattr(socket, "getaddrinfo", resolved)
    monkeypatch.setenv("LLM_FAILOVER_CHAIN", "deepseek")
    cfg = client.put(LLM_CONFIG, json={"provider_id": "deepseek", "base_url": "https://llm.example/v1", "api_key": "test-key"})
    assert cfg.status_code == 200

    requests = []

    def upstream(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        data = {"choices": [{"message": {"content": '{"answer":"测试"}'}}]}
        return httpx.Response(200, json=data)

    llm = app.state.llm
    llm.http_transport = httpx.MockTransport(upstream)
    assert llm._dispatch_chat_json("system", "test") == ({"answer": "测试"}, "deepseek")
    request, = requests
    assert str(request.url) == "https://93.184.216.34/v1/chat/completions"
    assert request.headers["host"] == request.extensions["sni_hostname"] == "llm.example"

    address = "169.254.169.254"
    with pytest.raises(RuntimeError, match="All LLM pools failed"):
        llm._dispatch_chat_json("system", "test")
    assert requests == [request]


def test_private_recipe_import_prevents_cross_user_reads_and_writes(client: TestClient) -> None:
    owner = {"x-wx-openid": "recipe-owner"}
    other = {"x-wx-openid": "other-cook"}
    menu = client.post(MENUS, headers=owner, json={"title": "私房菜菜单"}).json()
    created = client.post(IMPORT_NOTE, headers=owner, json={"text": RECIPE_NOTE, "add_to_menu_id": menu["id"]})
    assert created.status_code == 200
    recipe = created.json()["recipe"]
    path = f"{PRIVATE_RECIPES}/{recipe['id']}"
    menu_path = f"{MENUS}/{menu['id']}"
    original_menu = client.get(menu_path, headers=owner).json()

    assert client.get(PRIVATE_RECIPES, headers=other).json() == []
    assert client.get("/api/v1/recipes", headers=other, params={"q": recipe["name"], "source_type": "private"}).json() == []
    assert client.delete(path, headers=other).status_code in (403, 404)
    assert client.post(PRIVATE_RECIPES, headers=other, json={**recipe, "name": "被别的用户改名"}).status_code in (403, 404)
    assert client.get(PRIVATE_RECIPES, headers=owner).json() == [recipe]
    assert client.get(menu_path, headers=owner).json() == original_menu
    assert original_menu["dishes"][0]["recipe_id"] == recipe["id"]

    joined = client.post(f"{MENUS}/join", headers=other, json={"invite_code": menu["invite_code"]})
    assert joined.status_code == 200 and joined.json()["dishes"][0]["recipe_id"] == recipe["id"]
    assert client.get(PRIVATE_RECIPES, headers=other).json() == []
    assert client.delete(path, headers=other).status_code in (403, 404)

    other_import = client.post(IMPORT_NOTE, headers=other, json={"text": RECIPE_NOTE})
    assert other_import.status_code == 200
    assert other_import.json()["recipe"]["id"] != recipe["id"]
    assert client.get(PRIVATE_RECIPES, headers=owner).json() == [recipe]
    assert client.delete(path, headers=owner).status_code == 200


def test_custom_recipe_migration_keeps_legacy_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy-recipes.db"
    legacy = get_all_recipes()[0].model_copy(update={"id": "legacy-recipe"})
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("CREATE TABLE custom_recipes (id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT NOT NULL)")
        conn.execute("INSERT INTO custom_recipes VALUES (?, ?, ?)", (legacy.id, legacy.model_dump_json(), "2025-01-01T00:00:00Z"))

    with closing(Store(db_path)) as store:
        assert store.list_custom_recipes() == [legacy]
        assert store.list_custom_recipes("first") == store.list_custom_recipes("second") == []
        owned = store.save_custom_recipe(legacy.model_copy(update={"id": "new-owned-recipe"}), "first")
        assert store.list_custom_recipes("first") == [owned]
        assert store.list_custom_recipes("second") == []
        assert not store.delete_custom_recipe(legacy.id, "second")
        assert store.delete_custom_recipe(owned.id, "first")


@pytest.mark.parametrize("note", ["哈哈哈哈今天天气真好", "食材：哈哈哈哈今天天气真好", "\uFFFD" * 6, "番茄炒蛋\n食材：鸡蛋999999999999个"])
def test_note_import_without_ingredients_does_not_save(client: TestClient, note: str) -> None:
    before = app.state.store.list_custom_recipes()
    response = client.post(IMPORT_NOTE, json={"text": note})
    assert response.status_code == 400
    assert response.json()["detail"] == "未能从笔记中识别出有效食材，请确认内容包含食材名称或用量"
    assert app.state.store.list_custom_recipes() == before


def test_note_import_does_not_save_ingredients_invented_by_model(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.get(LLM_CONFIG).status_code == 200
    llm = app.state.llm
    monkeypatch.setattr(llm, "_can_dispatch_live", lambda: True)
    monkeypatch.setattr(llm, "_dispatch_chat_json", lambda *args, **kwargs: ({"name": "番茄炒蛋", "ingredients": ["番茄2个", "鸡蛋3个"]}, "test"))
    response = client.post(IMPORT_NOTE, json={"text": "哈哈哈哈今天天气真好"})
    assert response.status_code == 400
    assert app.state.store.list_custom_recipes() == []


def test_note_import_accepts_known_ingredients_without_quantities(client: TestClient) -> None:
    response = client.post(IMPORT_NOTE, json={"text": "番茄炒蛋\n食材：西红柿、鸡蛋"})
    assert response.status_code == 200
    assert [item["ingredient_id"] for item in response.json()["recipe"]["ingredients"]] == ["tomato", "egg"]


def test_generated_fridge_recipes_are_private_to_the_requesting_user(client: TestClient) -> None:
    payload = {"ingredients": ["番茄", "鸡蛋"], "save_to_private": True}
    owner, other = {"x-wx-openid": "one"}, {"x-wx-openid": "two"}
    generated = client.post("/api/v1/ai/fridge-recipe", headers=owner, json=payload)
    assert generated.status_code == 200
    recipe_id = generated.json()["dish"]["recipe_id"]
    assert client.get(PRIVATE_RECIPES, headers=other).json() == []
    other_recipe = client.post("/api/v1/ai/fridge-recipe", headers=other, json=payload)
    assert other_recipe.status_code == 200 and other_recipe.json()["dish"]["recipe_id"] != recipe_id
    assert [recipe["id"] for recipe in client.get(PRIVATE_RECIPES, headers=owner).json()] == [recipe_id]


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("\t clean\r\n\x00\x7f-openid ", "clean-openid"),
        ("\x00" + "x" * 200, "x" * 128),
        (" \r\n\x00\t ", "dev_local_openid"),
    ],
    ids=["controls", "too-long", "empty-after-cleaning"],
)
def test_openid_header_is_cleaned_before_use(client: TestClient, raw: str, expected: str) -> None:
    headers = {"x-wx-openid": raw}
    health = client.get("/health", headers=headers)
    assert health.status_code == 200 and health.json()["openid"] == expected
    created = client.post(MENUS, headers=headers, json={"title": "标识测试"})
    assert created.status_code == 200 and created.json()["owner_openid"] == expected


def test_existing_menu_with_more_than_40_dishes_still_loads(client: TestClient) -> None:
    store = app.state.store
    template = get_all_recipes(store)[0]
    store.save_custom_recipe(template.model_copy(update={"id": "fixture-extra-recipe"}))
    recipes = {recipe.id: recipe for recipe in get_all_recipes(store)}
    recipe_ids = list(recipes)[:41]
    assert len(recipe_ids) == 41
    legacy = MenuCreateRequest.model_construct(title="已有菜单", recipe_ids=recipe_ids)
    menu = store.create_menu("legacy-owner", legacy, recipes)
    response = client.get(f"{MENUS}/{menu.summary.id}", headers={"x-wx-openid": "legacy-owner"})
    assert response.status_code == 200
    assert [dish["recipe_id"] for dish in response.json()["dishes"]] == recipe_ids


def test_sqlite_indexes_have_expected_columns(client: TestClient) -> None:
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        columns = [row[2] for row in db.execute("PRAGMA index_info(idx_collab_menu_dishes_menu_pos)")]
        assert columns == ["menu_id", "position"]
        columns = [row[2] for row in db.execute("PRAGMA index_info(idx_fridge_openid_menu)")]
        assert columns == ["openid", "menu_id", "stored_at"]
