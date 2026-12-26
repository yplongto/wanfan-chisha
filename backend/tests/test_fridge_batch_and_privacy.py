from __future__ import annotations

import base64
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import dining_agent, main
from app.engine import get_all_recipes
from app.main import app
from app.schemas import MenuCreateRequest, SourceType
from app.store import Store


FRIDGE = "/api/v1/fridge"
MENUS = "/api/v1/menus"
LOGS = "/api/v1/logs"
PRICES = "/api/v1/prices/calibrations"
BASKETS = "/api/v1/baskets"
RECIPES = "/api/v1/recipes/private"
CLEAR = "/api/v1/profile/data"
APPLY_ACTION = "/api/v1/agent/apply-action"
COLLAB = "/api/v1/collab/room"
OWNER = {"x-wx-openid": "privacy-owner"}
MEMBER = {"x-wx-openid": "privacy-member"}
OUTSIDER = {"x-wx-openid": "privacy-outsider"}
TOMATO = {"name": "番茄", "amount": 100, "unit": "g"}
TOFU = {"name": "嫩豆腐", "amount": 200, "unit": "g"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    path = tmp_path / "batch_and_privacy.sqlite"
    monkeypatch.setenv("DB_PATH", str(path))
    store = Store(path)
    monkeypatch.setitem(app.state._state, "store", store)
    monkeypatch.setitem(app.state._state, "llm", None)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        store.close()


def _post(client: TestClient, path: str, payload: dict, headers: dict = OWNER) -> dict:
    response = client.post(path, json=payload, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _join(client: TestClient, menu: dict, headers: dict = MEMBER) -> None:
    _post(client, f"{MENUS}/join", {"invite_code": menu["invite_code"]}, headers)


def _versions(store: Store) -> tuple[int, int, int, int]:
    with store.read_cache_snapshot() as versions:
        assert versions is not None
        return versions.recipe_version, versions.price_version, versions.fridge_version, versions.menu_scope_version


def test_local_batch_scan_preserves_safety_flags_through_confirmation(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    ingredients = [
        {"name": "砧板", "kind": "生活用品"},
        {"name": "洗洁精", "category": "生活用品"},
        {"name": "青菜", "status": "review"},
        TOMATO,
    ]
    monkeypatch.setattr(main.openai_agent, "is_configured", lambda: False)
    monkeypatch.setattr(main, "analyze_food_photo", lambda *args, **kwargs: {"ingredients": ingredients})
    image = Path(__file__).resolve().parents[1] / "app/data/ingredient_icons/tomato.png"
    scan = _post(client, "/api/v1/agent/scan-fridge-batch", {
        "mime": "image/png", "data_base64": base64.b64encode(image.read_bytes()).decode("ascii"),
    })
    card = scan["action"]
    assert scan["items"] == card["payload"]["added"]
    result = _post(client, APPLY_ACTION, {"type": card["type"], "payload": card["payload"], "action_id": card["id"]})
    for expected, scanned, stored in zip(ingredients, scan["items"], result["fridge"]["items"], strict=True):
        assert expected.items() <= scanned.items() and expected.items() <= stored.items()
    context = dining_agent.load_agent_context(app.state.store.db_path, OWNER["x-wx-openid"], fridge_scope="personal_cloud")
    assert [item["name"] for item in context["fridge"]] == ["番茄"]


@pytest.mark.parametrize(("action", "field", "limit"), [
    ("add_dishes", "dishes", 10), ("replace_planned_dishes", "dishes", 10), ("update_fridge", "added", 25),
])
def test_agent_rejects_oversized_batches_before_writing(client: TestClient, action: str, field: str, limit: int) -> None:
    entry = "name" if field == "added" else "title"
    items = [{entry: f"菜{i}"} for i in range(limit + 1)]
    body = {"type": action, "payload": {field: items}, "action_id": "batch_limit"}
    response = client.post(APPLY_ACTION, headers=OWNER, json=body)
    assert response.status_code == 422 and "分批" in response.json()["detail"]
    assert _post(client, COLLAB, {"action": "getFridge"})["room"] == {"revision": 0, "items": []}
    body["payload"][field] = items[:limit]
    assert len(_post(client, APPLY_ACTION, body)[field]) == limit


@pytest.mark.parametrize("number", ["1" + "0" * 400, "1e500", "-1e500", "NaN", "1000001"])
def test_agent_rejects_out_of_range_amount_without_writing(client: TestClient, number: str) -> None:
    body = '{"type":"update_fridge","payload":{"added":[{"name":"rice","amount":' + number + '}]}}'
    response = client.post(APPLY_ACTION, headers=OWNER, content=body)
    assert response.status_code == 422 and "数量" in response.json()["detail"]
    assert _post(client, COLLAB, {"action": "getFridge"})["room"] == {"revision": 0, "items": []}


def test_agent_forwards_fridge_revision_and_replays_committed_result(client: TestClient) -> None:
    created = _post(client, COLLAB, {"action": "create", "hostName": "甲"})["room"]
    card = {
        "type": "update_fridge", "room_code": created["code"], "action_id": "fridge_revision",
        "payload": {"added": [TOMATO], "expectedRevision": 0},
    }
    first = _post(client, APPLY_ACTION, card)
    assert first["fridge"]["revision"] == 1
    assert _post(client, APPLY_ACTION, card)["idempotent_replay"] is True
    card["action_id"] = "stale_action"
    card["payload"]["added"] = [TOFU]
    stale = client.post(APPLY_ACTION, json=card, headers=OWNER)
    assert stale.status_code == 400 and "刷新后重试" in stale.json()["detail"]
    assert _post(client, COLLAB, {"action": "getFridge", "code": created["code"]})["room"] == first["fridge"]


@pytest.mark.parametrize("daily", [True, False])
def test_agent_summary_counts_only_actual_menu_changes(client: TestClient, daily: bool) -> None:
    day = "2026-12-25"
    existing = [{"title": "豆腐"}, {"title": "旧推荐", "planned": True}]
    seed = {"accountMenu": True, "dayMenus": {day: existing, "2026-12-26": [{"title": "青菜"}]}} if daily else {"dishes": existing}
    created = _post(client, COLLAB, {"action": "create", "hostName": "甲", **seed})["room"]
    card = {
        "type": "replace_planned_dishes", "action_id": "no_changes", "room_code": created["code"],
        "payload": {"date": day, "dishes": [{"title": "豆腐"}]},
    }
    skipped = _post(client, APPLY_ACTION, card)
    assert skipped["room"] == created and "无需重复添加" in skipped["summary"]
    replay = _post(client, APPLY_ACTION, card)
    assert replay["idempotent_replay"] and replay["summary"] == skipped["summary"]
    card.pop("action_id")
    card["payload"]["dishes"].extend([{"title": "青菜"}, {"title": "青菜"}])
    changed = _post(client, APPLY_ACTION, card)
    after = changed["room"]["dayMenus"][day] if daily else changed["room"]["dishes"]
    assert [d["title"] for d in after] == ["豆腐", "青菜"]
    assert "1 道推荐菜" in changed["summary"] and "移除 1 道旧推荐菜" in changed["summary"]


def test_agent_add_batch_summary_accounts_for_existing_dish_ids(client: TestClient) -> None:
    created = _post(client, COLLAB, {"action": "create", "hostName": "甲"})["room"]
    card = {
        "type": "add_dishes", "action_id": "add_existing", "room_code": created["code"],
        "payload": {"dishes": [{"title": "蒸蛋"}, {"title": "青菜"}]},
    }
    # Recreate a previously stored dish without an idempotency receipt.
    existing = dining_agent._collab_dish_payload({"title": "蒸蛋"}, stable_seed=f"add_existing:{created['code']}:dish:0")
    _post(client, COLLAB, {"action": "add", "code": created["code"], "dish": existing})
    result = _post(client, APPLY_ACTION, card)
    assert len(result["room"]["dishes"]) == 2 and "1 道" in result["summary"]
    assert _post(client, APPLY_ACTION, card)["summary"] == result["summary"]


def test_personal_batch_returns_current_stock_and_merges_same_lot(client: TestClient) -> None:
    other_item = _post(client, FRIDGE, TOMATO, MEMBER)
    menu = _post(client, MENUS, {"title": "另一个人的菜单"}, MEMBER)
    existing = _post(client, FRIDGE, TOMATO)
    before = _versions(app.state.store)
    saved = _post(client, f"{FRIDGE}/batch?menu_id={menu['id']}", {"items": [
        {**TOMATO, "name": " 番茄 ", "menu_id": menu["id"]}, TOFU, {**TOMATO, "amount": 40},
    ]})
    assert saved["added_count"] == 3
    assert saved["items"] == client.get(FRIDGE, headers=OWNER).json()
    stock = {item["name"]: item for item in saved["items"]}
    assert (stock["番茄"]["id"], stock["番茄"]["amount"], stock["嫩豆腐"]["amount"]) == (existing["id"], 240, 200)
    assert client.get(FRIDGE, headers=MEMBER).json() == [other_item]
    assert client.get(f"{MENUS}/{menu['id']}/fridge", headers=MEMBER).json() == []
    assert _versions(app.state.store) == (before[0], before[1], before[2] + 3, before[3])


def test_shared_batch_uses_member_scope_and_updates_both_cache_versions(client: TestClient) -> None:
    menu = _post(client, MENUS, {"title": "共享备菜"})
    _join(client, menu)
    path = f"{MENUS}/{menu['id']}/fridge"
    tomato = _post(client, path, TOMATO)
    before = _versions(app.state.store)
    assert client.post(f"{path}/batch", headers=OUTSIDER, json={"items": [TOFU]}).status_code == 403
    assert client.post(f"{MENUS}/missing/fridge/batch", headers=OWNER, json={"items": [TOFU]}).status_code == 404
    assert _versions(app.state.store) == before
    saved = _post(client, f"{path}/batch", {"items": [TOMATO, TOFU]}, MEMBER)
    assert saved["added_count"] == 2
    assert saved["items"] == client.get(path, headers=OWNER).json()
    stock = {item["name"]: item for item in saved["items"]}
    assert (stock["番茄"]["id"], stock["番茄"]["amount"]) == (tomato["id"], 200)
    assert {item["added_by_openid"] for item in saved["items"]} == {MEMBER["x-wx-openid"]}
    assert client.get(FRIDGE, headers=MEMBER).json() == []
    assert _versions(app.state.store) == (before[0], before[1], before[2] + 2, before[3] + 1)


@pytest.mark.parametrize("shared", [False, True])
def test_batch_validates_size_without_writing(client: TestClient, shared: bool) -> None:
    path = FRIDGE
    if shared:
        menu = _post(client, MENUS, {"title": "库存限量测试"})
        path = f"{MENUS}/{menu['id']}/fridge"
    before = _versions(app.state.store)
    for items in ([], [TOMATO] * 31):
        assert client.post(f"{path}/batch", headers=OWNER, json={"items": items}).status_code == 422
    assert _versions(app.state.store) == before
    assert client.get(path, headers=OWNER).json() == []
    assert _post(client, f"{path}/batch", {"items": [TOMATO] * 30})["added_count"] == 30


def test_failed_batch_rolls_back_inventory_activity_and_versions(client: TestClient) -> None:
    menu = _post(client, MENUS, {"title": "库存事务测试"})
    path = f"{MENUS}/{menu['id']}/fridge"
    before = _versions(app.state.store)
    huge = {**TOMATO, "amount": 1e308}
    response = client.post(f"{path}/batch", headers=OWNER, json={"items": [TOFU, huge, huge]})
    assert response.status_code == 400
    assert _versions(app.state.store) == before
    assert client.get(f"{MENUS}/{menu['id']}", headers=OWNER).json() == menu


@pytest.mark.parametrize(("method", "path"), [("DELETE", CLEAR), ("POST", f"{CLEAR}/clear")])
def test_clear_requires_explicit_boolean_confirmation(client: TestClient, method: str, path: str) -> None:
    item = _post(client, FRIDGE, TOMATO)
    before = _versions(app.state.store)
    for payload in (None, {}, {"confirm": False}, {"confirm": "true"}):
        response = client.request(method, path, headers=OWNER, json=payload)
        assert response.status_code == 400
        assert response.json() == {"detail": "请确认后再执行清除操作"}
    assert _versions(app.state.store) == before
    assert client.get(FRIDGE, headers=OWNER).json() == [item]

    confirmed = client.request(method, path, headers=OWNER, json={"confirm": True})
    assert confirmed.status_code == 200
    assert confirmed.json()["deleted_counts"]["fridge_items"] == 1
    assert client.get(FRIDGE, headers=OWNER).json() == []


def test_clear_removes_only_target_user_data_and_invalidates_committed_caches(client: TestClient) -> None:
    store = app.state.store
    seed = get_all_recipes()[0]
    legacy = store.save_custom_recipe(seed.model_copy(update={"id": "legacy-recipe", "source_type": SourceType.PRIVATE}))
    for headers in (OWNER, MEMBER):
        openid = headers["x-wx-openid"]
        _post(client, FRIDGE, TOMATO, headers)
        _post(client, LOGS, {"dish_names": [seed.name], "total_cost": 20, "consume_fridge": False}, headers)
        _post(client, PRICES, {"ingredient_name": "番茄", "pack_size": 500, "pack_price": 10}, headers)
        _post(client, BASKETS, {"name": openid, "recipe_ids": [seed.id]}, headers)
        _post(client, RECIPES, {**seed.model_dump(mode="json"), "id": f"recipe-{openid}"}, headers)

    store.ensure_default_menu(OWNER["x-wx-openid"], MenuCreateRequest(title="个人默认菜单"), {})
    solo = _post(client, MENUS, {"title": "个人自建菜单"})
    outside = _post(client, MENUS, {"title": "另一个人的共享菜单"}, MEMBER)
    _join(client, outside, OWNER)
    outside_path = f"{MENUS}/{outside['id']}"
    outside_stock = _post(client, f"{outside_path}/fridge", TOFU, MEMBER)
    _post(client, f"{outside_path}/dishes", {"recipe_id": f"recipe-{OWNER['x-wx-openid']}"}, OWNER)
    _post(client, f"{outside_path}/dishes", {"recipe_id": f"recipe-{MEMBER['x-wx-openid']}"}, MEMBER)
    other_paths = (FRIDGE, RECIPES, LOGS, PRICES, BASKETS)
    other_data = {path: client.get(path, headers=MEMBER).json() for path in other_paths}

    observer = Store(store.db_path)
    try:
        before = _versions(observer)
        cleared = client.request("DELETE", CLEAR, headers=OWNER, json={"confirm": True})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json() == {"status": "cleared", "deleted_counts": {
            "fridge_items": 1, "cooking_logs": 1, "price_observations": 1, "saved_baskets": 1, "custom_recipes": 1,
            "collab_menu_members": 3, "collab_menus": 2,
        }}
        assert all(after > old for old, after in zip(before, _versions(observer)))

        before_retry = _versions(observer)
        retry = _post(client, f"{CLEAR}/clear", {"confirm": True})
        assert all(count == 0 for count in retry["deleted_counts"].values())
        assert _versions(observer) == tuple(version + 1 for version in before_retry)
    finally:
        observer.close()

    assert client.get(FRIDGE, headers=OWNER).json() == []
    assert client.get(LOGS, headers=OWNER).json()["logs"] == []
    assert client.get(PRICES, headers=OWNER).json() == []
    assert all(basket["is_builtin"] for basket in client.get(BASKETS, headers=OWNER).json())
    assert client.get(RECIPES, headers=OWNER).json() == []
    assert legacy in store.list_custom_recipes()
    assert {path: client.get(path, headers=MEMBER).json() for path in other_paths} == other_data
    assert store.list_user_menus(OWNER["x-wx-openid"]) == []
    assert client.get(f"{MENUS}/{solo['id']}", headers=OWNER).status_code == 404
    assert client.get(outside_path, headers=OWNER).status_code == 403
    retained = client.get(outside_path, headers=MEMBER).json()
    assert retained["owner_openid"] == MEMBER["x-wx-openid"]
    assert retained["fridge_items"] == [outside_stock]
    assert [dish["recipe_id"] for dish in retained["dishes"]] == [f"recipe-{MEMBER['x-wx-openid']}"]


def test_clear_transfers_shared_default_without_changing_successors_default(client: TestClient) -> None:
    store = app.state.store
    for headers in (OWNER, MEMBER):
        store.ensure_default_menu(headers["x-wx-openid"], MenuCreateRequest(title="默认菜单"), {})
    owner_default, = store.list_user_menus(OWNER["x-wx-openid"])
    member_default, = store.list_user_menus(MEMBER["x-wx-openid"])
    path = f"{MENUS}/{owner_default.id}"
    _join(client, owner_default.model_dump())
    _join(client, owner_default.model_dump(), OUTSIDER)
    _post(client, FRIDGE, TOMATO, MEMBER)
    shared = _post(client, f"{path}/fridge", TOFU, MEMBER)
    snapshot = client.get(path, headers=MEMBER).json()

    cleared = _post(client, f"{CLEAR}/clear", {"confirm": True}, OWNER)
    assert cleared["deleted_counts"]["collab_menu_members"] == 1
    assert cleared["deleted_counts"]["collab_menus"] == 0
    assert client.get(path, headers=OWNER).status_code == 403
    retained = client.get(path, headers=MEMBER).json()
    assert (retained["owner_openid"], retained["my_role"], retained["is_default"]) == (MEMBER["x-wx-openid"], "owner", False)
    assert retained["version"] == snapshot["version"] + 1
    assert retained["fridge_items"] == [shared]
    assert {entry["openid"] for entry in retained["members"]} == {MEMBER["x-wx-openid"], OUTSIDER["x-wx-openid"]}
    assert [(item["name"], item["menu_id"]) for item in client.get(FRIDGE, headers=MEMBER).json()] == [(TOMATO["name"], member_default.id)]
    assert client.post(f"{path}/invite-code/reset", headers=MEMBER).status_code == 200


def test_failed_clear_rolls_back_deletions_memberships_and_versions(client: TestClient) -> None:
    store = app.state.store
    owner = OWNER["x-wx-openid"]
    item = _post(client, FRIDGE, TOMATO)
    menu = _post(client, MENUS, {"title": "清除事务测试"})
    _join(client, menu)
    before = _versions(store)
    with sqlite3.connect(store.db_path) as db:
        db.execute("""
            CREATE TRIGGER fail_menu_transfer BEFORE UPDATE OF owner_openid ON collab_menus
            BEGIN SELECT RAISE(ABORT, 'test transfer failure'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="test transfer failure"):
        store.clear_user_data(owner)
    assert _versions(store) == before
    assert client.get(FRIDGE, headers=OWNER).json() == [item]
    assert len(client.get(f"{MENUS}/{menu['id']}", headers=OWNER).json()["members"]) == 2
