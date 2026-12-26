from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.llm import LLMOrchestrator, _PROVIDER_KEY_ENV
from app.schemas import FridgeItemCreate
from app.store import Store


MENUS = "/api/v1/menus"
FRIDGE = "/api/v1/fridge"
LOGS = "/api/v1/logs"
CLEAR = "/api/v1/profile/data/clear"
ASK = "/api/v1/ai/ask"
OWNER = {"x-wx-openid": "r73-owner"}
MEMBER = {"x-wx-openid": "r73-member"}
PRIVATE_ID = "r73-private-tomato"
PUBLIC_ID = "oss_fanqiechaodan"
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a7XkAAAAASUVORK5CYII="
GIF = "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
JPEG = (
    "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAAIBAQEBAQIBAQECAgICAgQDAgICAgUDBAMEBgUGBgYFBQUGBwkIBgcIBwUFCAsICAkJCgoKBgcLDAsKDAkKCgr/"
    "2wBDAQICAgICAgUDAwUKBgUGCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgr/wAARCAABAAEDASIAAhEBAxEB/"
    "8QAFQABAQAAAAAAAAAAAAAAAAAAAAf/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAACAn/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/"
    "9oADAMBAAIRAxEAPwCFgA+uA//Z"
)
WEBP = "UklGRjwAAABXRUJQVlA4IDAAAADQAQCdASoBAAEAAUAmJaACdLoB+AADsAD+8ut//NgVzXPv9//S4P0uD9Lg/9KQAAA="
FAKE_IMAGE = "ZmFrZV9pbWFnZQ=="


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    db_path = tmp_path / "r73.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    for name in (
        "WANFAN_REQUIRE_AUTH", "WANFAN_ADMIN_TOKEN", "LLM_API_KEY", "LLM_BASE_URL", "LLM_FAILOVER_CHAIN", "LLM_VISION_MODEL",
        "AMAP_API_KEY", "AMAP_WEB_SERVICE_KEY",
        *(key for keys in _PROVIDER_KEY_ENV.values() for key in keys),
    ):
        monkeypatch.delenv(name, raising=False)
    with closing(Store(db_path)) as store:
        monkeypatch.setitem(main.app.state._state, "store", store)
        monkeypatch.setitem(main.app.state._state, "llm", LLMOrchestrator(store=store))
        with TestClient(main.app) as test_client:
            yield test_client


def _post(client: TestClient, path: str, payload: dict, headers: dict = OWNER) -> dict:
    result = client.post(path, headers=headers, json=payload)
    assert result.status_code == 200, result.text
    return result.json()


def _shared_menu(client: TestClient, recipe_ids: list[str] | None = None, *, owner: dict = OWNER, member: dict = MEMBER) -> dict:
    menu = _post(client, MENUS, {"title": "共享晚餐", "recipe_ids": recipe_ids or []}, owner)
    _post(client, f"{MENUS}/join", {"invite_code": menu["invite_code"]}, member)
    return menu


@pytest.mark.parametrize("operation", ["add", "replace", "swap"])
def test_revoked_recipe_cannot_be_reshared_using_an_earlier_catalog(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, operation: str,
) -> None:
    _post(client, "/api/v1/recipes/private", {
        "id": PRIVATE_ID, "name": "自家茄汁鸡蛋", "cuisine": "家常菜", "category": "veg",
        "ingredients": [{"ingredient_id": "tomato", "name": "番茄", "amount": 1, "unit": "个", "category": "新鲜蔬菜"}],
        "steps": [{"step_no": 1, "phase": "active_fry", "instruction": "炒软番茄"}],
    })
    target = _shared_menu(client, [PRIVATE_ID, PUBLIC_ID])
    retained = _shared_menu(client, [PRIVATE_ID])
    target_path = f"{MENUS}/{target['id']}"
    initial = _post(client, f"{target_path}/dishes", {"recipe_id": PRIVATE_ID, "dish_note": "成员可编辑当前共享的菜"}, MEMBER)
    assert initial["dishes"][0]["dish_note"] == "成员可编辑当前共享的菜"

    load_catalog = main._menu_recipe_catalog
    calls = []

    def revoke_after_catalog_read(store: Store) -> dict:
        recipes = load_catalog(store)
        if not calls:
            assert PRIVATE_ID in recipes
            with closing(Store(store.db_path)) as revoker:
                revoker.delete_menu_dish(target["id"], OWNER["x-wx-openid"], PRIVATE_ID, recipes)
            calls.append(True)
        return recipes

    with monkeypatch.context() as patch:
        patch.setattr(main, "_menu_recipe_catalog", revoke_after_catalog_read)
        if operation == "add":
            response = client.post(f"{target_path}/dishes", headers=MEMBER, json={"recipe_id": PRIVATE_ID, "nickname": "不应保存"})
        elif operation == "replace":
            response = client.patch(target_path, headers=MEMBER, json={"recipe_ids": [PRIVATE_ID], "title": "不应保存"})
        else:
            response = client.post(f"{target_path}/dishes/swap", headers=MEMBER, json={"current_recipe_id": PUBLIC_ID, "new_recipe_id": PRIVATE_ID})

    assert calls == [True]
    assert response.status_code == 400, response.text
    latest = client.get(target_path, headers=MEMBER).json()
    assert latest["version"] == initial["version"] + 1
    assert latest["title"] == initial["title"] and latest["members"] == initial["members"]
    assert [dish["recipe_id"] for dish in latest["dishes"]] == [PUBLIC_ID]
    assert client.get(f"{MENUS}/{retained['id']}", headers=MEMBER).json()["dishes"][0]["recipe_id"] == PRIVATE_ID
    readded = _post(client, f"{target_path}/dishes", {"recipe_id": PRIVATE_ID})
    assert {dish["recipe_id"] for dish in readded["dishes"]} == {PRIVATE_ID, PUBLIC_ID}


@pytest.mark.parametrize(("field", "expected"), [("expected_version", 1), ("expected_unit", "g"), ("expected_amount", 450)])
def test_stale_shared_inventory_checkin_and_patch_roll_back(client: TestClient, field: str, expected: str | int) -> None:
    menu = _shared_menu(client)
    menu_path = f"{MENUS}/{menu['id']}"
    fridge = f"{menu_path}/fridge"
    tofu = _post(client, fridge, {"name": "豆腐", "amount": 200, "unit": "g"})
    pork = _post(client, fridge, {"name": "五花肉", "amount": 500, "unit": "g"})
    assert tofu["version"] == pork["version"] == 1
    pork_path = f"{fridge}/{pork['id']}"
    edit = client.patch(pork_path, headers=MEMBER, json={"unit": "kg", "expected_amount": 500, "expected_unit": "g", "expected_version": 1})
    assert edit.status_code == 200, edit.text
    assert (edit.json()["amount"], edit.json()["unit"], edit.json()["version"]) == (500, "kg", 2)

    before = client.get(menu_path, headers=OWNER).json()
    checkin = {
        "menu_id": menu["id"], "dish_names": ["豆腐炒肉"], "client_request_id": "r73-checkin",
        "fridge_deductions": [
            {"item_id": tofu["id"], "deduct_amount": 50, "expected_amount": 200, "expected_unit": "g", "expected_version": 1},
            {"item_id": pork["id"], "deduct_amount": 50, field: expected},
        ],
    }
    stale_deduction = client.post(LOGS, headers=OWNER, json=checkin)
    stale_patch = client.patch(pork_path, headers=OWNER, json={"amount": 0, field: expected})
    assert stale_deduction.status_code == stale_patch.status_code == 409
    assert client.get(menu_path, headers=OWNER).json() == before
    assert client.get(LOGS, headers=OWNER).json()["logs"] == []

    checkin["fridge_deductions"][1].update(expected_amount=500, expected_unit="kg", expected_version=2)
    saved = _post(client, LOGS, checkin)
    stock = {item["id"]: (item["amount"], item["version"]) for item in client.get(fridge, headers=MEMBER).json()}
    assert stock == {tofu["id"]: (150, 2), pork["id"]: (450, 3)}
    assert _post(client, LOGS, checkin)["id"] == saved["id"]
    assert len(client.get(LOGS, headers=OWNER).json()["logs"]) == 1


def test_inventory_version_tracks_restock_expiry_and_automatic_deduction(client: TestClient) -> None:
    payload = {"name": "嫩豆腐", "amount": 200, "unit": "g"}
    item = _post(client, FRIDGE, payload)
    restocked = _post(client, FRIDGE, payload)
    assert (restocked["id"], restocked["version"]) == (item["id"], 2)
    path = f"{FRIDGE}/{item['id']}"
    expiry = client.patch(path, headers=OWNER, json={"shelf_life_days": 6, "expected_version": 2}).json()
    assert (expiry["shelf_life_days"], expiry["version"]) == (6, 3)
    assert client.patch(path, headers=OWNER, json={"shelf_life_days": 6, "expected_version": 3}).json()["version"] == 3
    assert client.patch(path, headers=OWNER, json={"expected_version": 0}).status_code == 422
    _post(client, LOGS, {"dish_names": ["麻婆豆腐"], "recipe_ids": ["oss_mapodoufu"]})
    remaining, = client.get(FRIDGE, headers=OWNER).json()
    assert (remaining["amount"], remaining["version"]) == (50, 4)
    assert client.delete(path, headers=OWNER).status_code == 200
    assert client.patch(path, headers=OWNER, json={"amount": 2, "expected_version": 4}).status_code == 409
    assert client.patch(path, headers=OWNER, json={"amount": 2}).json() is None


def test_cooking_log_deducts_exact_synonyms_in_original_units_only(client: TestClient) -> None:
    _post(client, "/api/v1/recipes/private", {
        "id": PRIVATE_ID, "name": "家常番茄炒蛋", "cuisine": "家常菜", "category": "veg",
        "ingredients": [
            {"ingredient_id": "tomato", "name": "番茄", "amount": 500, "unit": "g", "category": "新鲜蔬菜"},
            {"ingredient_id": "egg", "name": "鸡蛋", "amount": 2, "unit": "个", "category": "肉禽蛋"},
        ],
        "steps": [{"step_no": 1, "phase": "active_fry", "instruction": "炒熟食材"}],
    })
    for name, amount, unit in (("番茄酱", 200, "g"), ("鸡蛋面", 3, "个"), ("西红柿", 2, "斤"), ("土鸡蛋", 5, "枚")):
        _post(client, FRIDGE, {"name": name, "amount": amount, "unit": unit})
    _post(client, LOGS, {"recipe_ids": [PRIVATE_ID], "dish_names": ["家常番茄炒蛋"], "servings": 2})
    items = client.get(FRIDGE, headers=OWNER).json()
    assert {item["name"]: (item["amount"], item["unit"], item["version"]) for item in items} == {
        "番茄酱": (200, "g", 1), "鸡蛋面": (3, "个", 1), "西红柿": (1, "斤", 2), "土鸡蛋": (3, "枚", 2),
    }


@pytest.mark.parametrize(("stock_name", "stock_unit", "used_name", "amount", "unit", "left"), [
    ("马铃薯", "kg", "土豆", 1, "克", 1.999),
    ("圆白菜", "千克", "卷心菜", 5, "两", 1.75),
    ("包菜", "斤", "圆白菜", 0.25, "kg", 1.5),
    ("香葱", "两", "葱", 25, "g", 1.5),
    ("葱", "克", "小葱", 1, "g", 1),
    ("姜", "两", "生姜", 0.1, "斤", 1),
    ("大蒜", "千克", "蒜", 125, "克", 1.875),
    ("鲜鸡蛋", "颗", "土鸡蛋", 1, "只", 1),
    ("五花肉", "斤", "带皮五花肉", 180, "g", 1.64),
    ("红烧五花肉", "g", "五花肉", 1, "g", 2),
    ("牛奶", "L", "牛奶", 1, "毫升", 1.999),
    ("牛奶", "升", "牛奶", 250, "ml", 1.75),
    ("牛奶", "毫升", "牛奶", 0.001, "l", 1),
    ("牛奶", "升", "牛奶", 1, "kg", 2),
    ("番茄", "g", "番茄酱", 1, "g", 2),
    ("鹌鹑蛋", "个", "熟鹌鹑蛋", 1, "个", 2),
])
def test_automatic_deduction_unit_and_name_boundaries(
    tmp_path: Path, stock_name: str, stock_unit: str, used_name: str, amount: float, unit: str, left: float,
) -> None:
    with closing(Store(tmp_path / "inventory.db")) as store:
        store.upsert_fridge_item("default", FridgeItemCreate(name=stock_name, amount=2, unit=stock_unit))
        store.consume_fridge_ingredients("default", [(used_name, amount, unit)])
        item, = store.list_fridge_items()
        assert (item.amount, item.unit, item.version) == (left, stock_unit, 1 if left == 2 else 2)


def test_automatic_deduction_uses_earliest_batch_first_across_units(tmp_path: Path) -> None:
    with closing(Store(tmp_path / "inventory.db")) as store:
        store.upsert_fridge_item("default", FridgeItemCreate(name="番茄", amount=1, unit="kg", shelf_life_days=5))
        store.upsert_fridge_item("default", FridgeItemCreate(name="西红柿", amount=2, unit="两", shelf_life_days=1))
        store.consume_fridge_ingredients("default", [("番茄", 0.125, "千克"), ("西红柿", 1, "斤")])
        item, = store.list_fridge_items()
        assert (item.amount, item.unit, item.version) == (0.475, "kg", 3)


def test_legacy_database_adds_inventory_versions_and_cache_owners(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.executescript("""
            CREATE TABLE fridge_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT, openid TEXT NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL,
                amount REAL NOT NULL, unit TEXT NOT NULL, stored_at TEXT NOT NULL, shelf_life_days INTEGER NOT NULL, updated_at TEXT NOT NULL
            );
            INSERT INTO fridge_items VALUES (1, 'legacy-user', '豆腐', '蛋奶豆品', 200, 'g', '2026-12-06', 3, '2026-12-06');
            CREATE TABLE llm_cache (cache_key TEXT PRIMARY KEY, response_json TEXT NOT NULL, created_at TEXT NOT NULL);
            INSERT INTO llm_cache VALUES ('unattributed', '{"answer":"legacy"}', '2026-12-06');
            CREATE TABLE location_weather_cache (loc_key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL);
            INSERT INTO location_weather_cache VALUES ('unattributed', '{}', '2026-12-06T00:00:00Z');
        """)
    with closing(Store(db_path)) as store:
        original, = store.list_fridge_items("legacy-user")
        assert (original.amount, original.version) == (200, 1)
        changed = store.upsert_fridge_item("legacy-user", FridgeItemCreate(name="豆腐", amount=50, unit="g", stored_at=original.stored_at))
        assert (changed.id, changed.amount, changed.version) == (original.id, 250, 2)
        assert store.get_llm_cache("unattributed") is None
        assert store.get_cached_location("unattributed", ttl_seconds=10**9) is None
        store.set_llm_cache("same-key", {"answer": "user-owned"}, openid="legacy-user")
        store.set_llm_cache("same-key", {"answer": "global"}, openid="")
    with closing(Store(db_path)) as reopened:
        assert reopened.list_fridge_items("legacy-user") == [changed]
        assert reopened.get_llm_cache("same-key", openid="legacy-user") == {"answer": "user-owned"}
        assert reopened.get_llm_cache("same-key", openid="other-user") is None
        assert reopened.get_llm_cache("same-key", openid="") == {"answer": "global"}


@pytest.mark.parametrize("action", ["leave", "remove", "clear-member", "transfer-owner"])
def test_departure_rotates_invite_code(client: TestClient, action: str) -> None:
    menu = _shared_menu(client)
    path = f"{MENUS}/{menu['id']}"
    original = client.get(path, headers=OWNER).json()
    if action == "leave":
        _post(client, f"{path}/leave", {}, MEMBER)
    elif action == "remove":
        assert client.delete(f"{path}/members/{MEMBER['x-wx-openid']}", headers=OWNER).status_code == 200
    else:
        _post(client, CLEAR, {"confirm": True}, OWNER if action == "transfer-owner" else MEMBER)

    remaining, departed = (MEMBER, OWNER) if action == "transfer-owner" else (OWNER, MEMBER)
    updated = client.get(path, headers=remaining).json()
    assert updated["owner_openid"] == remaining["x-wx-openid"] and updated["member_count"] == 1
    assert updated["version"] == original["version"] + 1 and updated["invite_code"] != menu["invite_code"]
    assert client.get(path, headers=departed).status_code == 403
    assert client.post(f"{MENUS}/join", headers=departed, json={"invite_code": menu["invite_code"]}).status_code == 404
    assert _post(client, f"{MENUS}/join", {"invite_code": updated["invite_code"]}, departed)["member_count"] == 2


def test_profile_clear_removes_only_owners_llm_cache(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    llm = main.app.state.llm
    upstream_calls = []

    def upstream(*args, **kwargs) -> tuple[dict, str]:
        answer = f"fixture-personal-answer-{len(upstream_calls) + 1}"
        upstream_calls.append(answer)
        return {"answer": answer, "quick_tips": ["少量试味"]}, "openai"

    monkeypatch.setattr(llm, "_can_dispatch_live", lambda: True)
    monkeypatch.setattr(llm, "_dispatch_chat_json", upstream)
    payload = {"question": "家常菜如何调味？"}
    owner_answer = _post(client, ASK, payload)
    member_answer = _post(client, ASK, payload, MEMBER)
    assert owner_answer["dispatch_mode"] == member_answer["dispatch_mode"] == "live_llm"
    assert owner_answer["answer"] != member_answer["answer"]
    assert _post(client, ASK, payload)["dispatch_mode"] == "cache_hit"
    assert _post(client, CLEAR, {"confirm": True})["deleted_counts"]["llm_cache"] == 1
    with closing(sqlite3.connect(main.app.state.store.db_path)) as db:
        assert db.execute("SELECT openid FROM llm_cache").fetchall() == [(MEMBER["x-wx-openid"],)]
    assert _post(client, ASK, payload, MEMBER)["answer"] == member_answer["answer"]
    assert _post(client, ASK, payload)["dispatch_mode"] == "live_llm"
    assert len(upstream_calls) == 3


def test_clear_rolls_back_cache_and_membership_if_rotation_fails(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    menu = _shared_menu(client)
    store = main.app.state.store
    actor = MEMBER["x-wx-openid"]
    store.set_llm_cache("cached", {"answer": "member-data"}, openid=actor)

    def fail_rotation() -> str:
        raise RuntimeError("fixture rotation failure")

    monkeypatch.setattr(store, "_new_invite_code", fail_rotation)
    with pytest.raises(RuntimeError, match="fixture rotation failure"):
        store.clear_user_data(actor)
    assert store.get_llm_cache("cached", openid=actor) == {"answer": "member-data"}
    snapshot = store.get_user_menu(menu["id"], actor).summary
    assert snapshot.invite_code == menu["invite_code"] and snapshot.member_count == 2


def test_profile_clear_removes_precise_location_cache_and_preserves_public_weather(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed = []

    def upstream(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        return httpx.Response(200, json={"current": {"temperature_2m": 12 + len(observed), "weather_code": 61}})

    monkeypatch.setitem(main.app.state._state, "collector_transport", httpx.MockTransport(upstream))
    path = "/api/v1/location/factor"
    precise = {"city": "上海", "lat": 31.272381, "lng": 121.433584}
    owner_location = client.get(path, headers=OWNER, params=precise).json()
    member_location = client.get(path, headers=MEMBER, params=precise).json()
    assert owner_location["weather_temp_c"] != member_location["weather_temp_c"]
    assert client.get(path, headers=OWNER, params=precise).json() == owner_location
    public = client.get(path, headers=OWNER, params={"city": "上海"}).json()
    assert client.get(path, headers=MEMBER, params={"city": "上海"}).json() == public
    assert len(observed) == 3
    assert _post(client, CLEAR, {"confirm": True})["deleted_counts"]["location_weather_cache"] == 2
    assert client.get(path, headers=MEMBER, params=precise).json() == member_location
    assert client.get(path, headers=OWNER, params=precise).json()["weather_temp_c"] != owner_location["weather_temp_c"]
    assert client.get(path, headers=OWNER, params={"city": "上海"}).json() == public
    assert len(observed) == 4


@pytest.mark.parametrize("shared", [False, True])
def test_invalid_photos_and_overlong_payloads_never_reach_vision(client: TestClient, shared: bool) -> None:
    llm = main.app.state.llm
    llm.configure_pool("openai", api_key="fixture-vision-key")
    requests = []

    def upstream(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(502)

    llm.http_transport = httpx.MockTransport(upstream)
    fridge = FRIDGE
    if shared:
        fridge = f"{MENUS}/{_post(client, MENUS, {'title': '共享菜单'})['id']}/fridge"
    path = f"{fridge}/scan-image"
    for image in (None, FAKE_IMAGE, f"data:image/jpeg;base64,{FAKE_IMAGE}", "not+valid!", f"data:image/gif;base64,{PNG}", f"{PNG}!!"):
        result = _post(client, path, {"image_base64": image, "note": "番茄 3颗"})
        assert result["dispatch_mode"] == "smart_fallback" and result["added"] == result["items"] == []
        assert "有效图片" in result["message"]
    overlong = client.post(path, headers=OWNER, json={"image_base64": "A" * 8_000_001})
    assert overlong.status_code == 422
    error, = overlong.json()["detail"]
    assert error["loc"] == ["body", "image_base64"] and error["type"] == "string_too_long"
    assert set(error) == {"loc", "msg", "type"}
    assert requests == [] and client.get(fridge, headers=OWNER).json() == []


@pytest.mark.parametrize(("image", "media_type", "outcome"), [
    (PNG, "image/png", "recognized"),
    (f"data:image/gif;base64,{GIF}", "image/gif", "recognized"),
    (JPEG, "image/jpeg", "recognized"),
    (WEBP, "image/webp", "recognized"),
    (PNG, "image/png", "upstream-error"),
    (PNG, "image/png", "timeout"),
])
def test_valid_photo_reaches_vision_and_only_success_is_saved(client: TestClient, image: str, media_type: str, outcome: str) -> None:
    llm = main.app.state.llm
    llm.configure_pool("openai", api_key="fixture-vision-key")
    requests = []

    def upstream(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        content = body["messages"][-1]["content"]
        requests.append(content[1]["image_url"]["url"])
        if outcome == "timeout":
            raise httpx.ReadTimeout("fixture timeout", request=request)
        if outcome == "upstream-error":
            return httpx.Response(502)
        result = {"items": [{"name": "番茄", "amount": 3, "unit": "颗"}]}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    llm.http_transport = httpx.MockTransport(upstream)
    path = f"{MENUS}/{_shared_menu(client)['id']}/fridge"
    response = _post(client, f"{path}/scan-image", {"image_base64": image}, MEMBER)
    assert requests == [f"data:{media_type};base64,{image.split(',')[-1]}"]
    if outcome == "recognized":
        added, = response["added"]
        assert response["dispatch_mode"] == "live_llm" and added["amount"] == 3 and added["version"] == 1
        assert client.get(path, headers=OWNER).json() == [added]
    else:
        assert response["dispatch_mode"] == "smart_fallback" and response["added"] == response["items"] == []
        assert client.get(path, headers=OWNER).json() == []


def test_validation_errors_never_echo_credentials_or_dictionary_keys(client: TestClient) -> None:
    secret = "fixture-private-token-r73"
    config = client.put("/api/v1/llm/config", headers=OWNER, json={"api_key": {"token": secret}})
    request = client.post("/api/v1/grocery", headers=OWNER, json={
        "recipe_ids": [], "platform_coupons": {secret: 1}, "ingredient_substitutions": {secret: 42}, "recipe_day_map": {secret: 0},
    })
    too_many = client.post(MENUS, headers=OWNER, json={"title": "共享菜单", "recipe_ids": [secret] * 41})
    malformed = client.put(
        "/api/v1/llm/config", headers={**OWNER, "Content-Type": "application/json"}, content='{"api_key":"' + secret,
    )
    assert config.json()["detail"][0]["loc"] == ["body", "api_key"]
    assert {tuple(error["loc"]) for error in request.json()["detail"]} == {
        ("body", "platform_coupons"), ("body", "ingredient_substitutions"), ("body", "recipe_day_map"),
    }
    error, = too_many.json()["detail"]
    assert error["loc"] == ["body", "recipe_ids"] and error["type"] == "too_long" and "40" in error["msg"]
    for response in (config, request, too_many, malformed):
        assert response.status_code == 422
        assert secret not in response.text
        assert all(set(error) == {"loc", "msg", "type"} for error in response.json()["detail"])
