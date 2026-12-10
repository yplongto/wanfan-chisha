from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app.ingredient_icons import load_ingredient_icon_b64, match_ingredient_slug
from app.main import app
from app.store import Store


PATH = "/api/v1/collab/room"
MEDIA_PATH = "/api/v1/collab/media"
ICON_DIR = Path(__file__).resolve().parents[1] / "app" / "data" / "ingredient_icons"
A = "user_a"
B = "user_b"
DAY = "2026-12-09"
NEXT_DAY = "2026-12-10"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    db_path = tmp_path / "collab.sqlite"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.delenv("WANFAN_TRUSTED_GATEWAY_TOKEN", raising=False)
    monkeypatch.delenv("WANFAN_GATEWAY_SECRET", raising=False)
    with closing(Store(db_path)) as store:
        monkeypatch.setitem(app.state._state, "store", store)
        with TestClient(app) as test_client:
            yield test_client


def call(client: TestClient, user: str, action: str, **payload) -> dict:
    response = client.post(PATH, headers={"X-Wx-Openid": user}, json={**payload, "action": action})
    assert response.status_code == 200
    return response.json()


def room(client: TestClient, user: str, action: str, **payload):
    result = call(client, user, action, **payload)
    assert result.keys() == {"room"}, result
    return result["room"]


def error(client: TestClient, user: str, action: str, expected_code: str, **payload) -> None:
    result = call(client, user, action, **payload)
    assert result.keys() == {"room", "code", "error"}
    assert result["room"] is None and result["code"] == expected_code and result["error"]


def media_payload(mime: str, data: bytes) -> dict:
    return {"mime": mime, "data_base64": base64.b64encode(data).decode("ascii")}


def upload_icon(client: TestClient, user: str, slug: str) -> dict:
    response = client.post(MEDIA_PATH, headers={"X-Wx-Openid": user}, json=media_payload("image/png", (ICON_DIR / f"{slug}.png").read_bytes()))
    assert response.status_code == 200
    return response.json()


def test_room_membership_dish_editing_and_plan(client: TestClient) -> None:
    created = room(client, A, "create", hostName="  小甲  ")
    code = created["code"]
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{8}", code)
    owner_id = created["selfId"]
    assert re.fullmatch(r"[a-f0-9]{32}", owner_id)
    assert created == {
        "code": code, "name": "小甲的菜单", "members": [{"id": owner_id, "name": "小甲"}],
        "dishes": [], "recipes": [], "ownerId": owner_id, "selfId": owner_id, "revision": 1,
    }
    assert room(client, B, "preview", code=f" {code.lower()} ") == {
        "code": code, "name": "小甲的菜单", "ownerName": "小甲", "memberCount": 1, "members": created["members"],
        "dishCount": 0, "alreadyMember": False, "accountMenu": False,
    }
    error(client, B, "get", "ROOM_FORBIDDEN", code=code)
    joined = room(client, B, "join", code=code, name="小乙")
    guest_id = joined["selfId"]
    assert guest_id != owner_id
    assert joined["members"] == [*created["members"], {"id": guest_id, "name": "小乙"}]
    assert joined["revision"] == 2
    assert room(client, B, "join", code=code, name="忽略改名") == joined
    assert room(client, B, "preview", code=code)["alreadyMember"] is True
    assert room(client, A, "get", code=code) == {**joined, "selfId": owner_id}
    error(client, B, "join", "INVALID_INPUT", code=code, name="")

    tofu = {
        "id": "tofu", "title": " 葱烧豆腐 ", "photo": " /assets/a.jpg ", "remark": " 少油 ", "notes": " 煎豆腐 ",
        "backendRecipeId": " recipe-tofu ", "ingredients": [{"name": " 豆腐 ", "amount": "0x10", "unit": " 克 ", "secret": 1}],
        "steps": [{"text": " 煎 ", "phase": "active_fry", "minutes": 300, "timer": 15000, "secret": 2},
                  {"text": "装盘", "phase": "invalid", "minutes": "3", "timer": True}],
        "authorId": "spoof", "openId": A, "version": 40, "private": "ignored",
    }
    added = room(client, A, "add", code=code, dish=tofu, date="普通菜单忽略日期")
    assert added["dishes"] == [{
        "id": "tofu", "title": "葱烧豆腐", "notes": "煎豆腐", "photo": "/assets/a.jpg", "remark": "少油", "backendRecipeId": "recipe-tofu",
        "ingredients": [{"name": "豆腐", "amount": 16, "unit": "克"}],
        "steps": [{"text": "煎", "phase": "active_fry", "minutes": 240, "timer": 14400},
                  {"text": "装盘", "phase": "", "minutes": 0, "timer": 0}],
        "authorId": owner_id, "authorName": "小甲", "version": 1,
    }]
    assert room(client, A, "add", code=code, dish={**tofu, "pinned": True}) == added
    error(client, B, "add", "DISH_EXISTS", code=code, dish=tofu)
    guest_dish = {"id": "egg", "title": "鸡蛋"}
    both = room(client, B, "add", code=code, dish=guest_dish)
    assert [(dish["id"], dish["authorId"]) for dish in both["dishes"]] == [("tofu", owner_id), ("egg", guest_id)]
    assert room(client, A, "get", code=code)["dishes"] == both["dishes"]

    patch = {key: value for key, value in tofu.items() if key not in {"remark", "backendRecipeId"}}
    patch.update(title="香煎豆腐", photo="/assets/b.jpg", version=1, pinned=True)
    edited = room(client, B, "update", code=code, dish=patch)
    current = edited["dishes"][0]
    assert current == {**added["dishes"][0], "title": "香煎豆腐", "photo": "/assets/b.jpg", "version": 2, "pinned": False}
    assert room(client, B, "update", code=code, dish=patch) == edited
    error(client, A, "update", "DISH_CONFLICT", code=code, dish={**patch, "photo": "/assets/stale.jpg"})
    error(client, A, "update", "DISH_CONFLICT", code=code, dish={**patch, "photo": "/assets/stale.jpg", "version": "2"})
    error(client, A, "setPinned", "DISH_CONFLICT", code=code, dishId="tofu", pinned=True, version=1)
    pinned = room(client, A, "setPinned", code=code, dishId="egg", pinned=True, version=1)
    assert [dish["id"] for dish in pinned["dishes"]] == ["egg", "tofu"]
    assert pinned["dishes"][0]["version"] == 2 and pinned["dishes"][0]["pinned"] is True
    assert room(client, A, "setPinned", code=code, dishId="egg", pinned=True, version=1) == pinned

    room(client, A, "add", code=code, dish={"id": "old", "title": "旧排菜", "planned": True})
    room(client, B, "add", code=code, dish={"id": "guest-plan", "title": "好友排菜", "planned": True})
    plan = [{"id": "new", "title": "青菜"}, {"id": "skip", "title": "鸡蛋"}]
    planned = room(client, A, "applyPlan", code=code, dishes=plan)
    assert [dish["id"] for dish in planned["dishes"]] == ["egg", "tofu", "guest-plan", "new"]
    assert planned["dishes"][-1]["planned"] is True
    assert room(client, A, "applyPlan", code=code, dishes=plan) == planned
    error(client, A, "applyPlan", "DISH_EXISTS", code=code, dishes=[{"id": "new", "title": "改用同编号"}])
    error(client, B, "remove", "DISH_CONFLICT", code=code, dishId="tofu", version=1)
    removed = room(client, B, "remove", code=code, dishId="tofu", version=2)
    assert removed["revision"] == planned["revision"] + 1
    assert [dish["id"] for dish in removed["dishes"]] == ["egg", "guest-plan", "new"]
    assert room(client, B, "remove", code=code, dishId="tofu", version=2) == removed
    error(client, B, "update", "DISH_MISSING", code=code, dish=patch)
    error(client, B, "setPinned", "DISH_MISSING", code=code, dishId="tofu", pinned=False)


def test_daily_and_independent_menus(client: TestClient) -> None:
    independent = room(client, A, "createMenu", hostName="甲", name="  独立菜单 ", dayMenus={DAY: [{"title": "忽略"}]})
    independent_code = independent["code"]
    assert independent["accountMenu"] is True and independent["dayMenus"] == {} and independent["dishes"] == [] and independent["recipes"] == []
    assert "independent" not in independent
    assert room(client, A, "getOwnedMenu") is None
    initial = {DAY: [{"id": "one", "title": "今日菜"}], NEXT_DAY: [{"id": "one", "title": "明日菜"}]}
    account = room(client, A, "create", hostName="甲", accountMenu=True, dayMenus=initial, dishes=[{"title": "忽略"}])
    code = account["code"]
    assert account["dishes"] == [] and account["accountMenu"] is True
    assert [dish["title"] for day in (DAY, NEXT_DAY) for dish in account["dayMenus"][day]] == ["今日菜", "明日菜"]
    assert room(client, A, "create", hostName="新名", accountMenu=True, dayMenus={}) == account
    assert room(client, A, "getOwnedMenu") == account
    assert room(client, B, "getOwnedMenu") is None
    assert room(client, B, "preview", code=code, date=DAY)["dishCount"] == 1
    assert room(client, B, "preview", code=code, date="2026-12-01")["dishCount"] == 2
    assert room(client, B, "preview", code=code, date="invalid")["dishCount"] == 2
    joined = room(client, B, "join", code=code, name="乙")
    daily = {"id": "daily", "title": "每日菜"}
    error(client, B, "add", "INVALID_INPUT", code=code, dish=daily, date="2026-02-30")
    error(client, B, "add", "INVALID_INPUT", code=code, dish=daily)
    updated = room(client, B, "add", code=code, dish=daily, date=DAY)
    assert [dish["id"] for dish in updated["dayMenus"][DAY]] == ["one", "daily"]
    assert updated["dayMenus"][NEXT_DAY] == joined["dayMenus"][NEXT_DAY]
    assert updated["dishes"] == []
    emptied = room(client, A, "remove", code=code, dishId="one", version=1, date=NEXT_DAY)
    assert emptied["dayMenus"][NEXT_DAY] == []
    assert room(client, B, "preview", code=code, date=NEXT_DAY)["dishCount"] == 0

    error(client, B, "renameMenu", "ROOM_FORBIDDEN", code=code, name="不能改")
    error(client, B, "deleteMenu", "ROOM_FORBIDDEN", code=code)
    renamed = room(client, A, "renameMenu", code=independent_code, name="派对")
    assert renamed["revision"] == independent["revision"] + 1
    assert room(client, A, "renameMenu", code=independent_code, name=" 派对 ") == renamed
    assert room(client, A, "listMenus") == sorted([
        {"code": code, "name": "甲的菜单", "owned": True}, {"code": independent_code, "name": "派对", "owned": True},
    ], key=lambda item: item["code"])
    assert room(client, B, "listMenus") == [{"code": code, "name": "甲的菜单", "owned": False}]

    room(client, A, "changeFridge", code=independent_code, added=[{"name": "米", "storedDate": DAY}])
    assert room(client, A, "deleteMenu", code=independent_code) is None
    assert room(client, B, "deleteMenu", code=independent_code) is None
    error(client, A, "preview", "ROOM_NOT_FOUND", code=independent_code)
    error(client, A, "getFridge", "ROOM_NOT_FOUND", code=independent_code)
    assert room(client, A, "listMenus") == [{"code": code, "name": "甲的菜单", "owned": True}]
    assert room(client, A, "deleteMenu", code=code) is None
    assert room(client, A, "getOwnedMenu") is None
    replacement = room(client, A, "create", hostName="甲", accountMenu=True, dayMenus={})
    assert replacement["code"] != code
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert db.execute("SELECT COUNT(*) FROM collab_fridges").fetchone() == (0,)
        assert db.execute("SELECT payload FROM collab_rooms WHERE code = ?", (code,)).fetchone() == ('{"retired":true}',)


def test_shared_fridge_merge_validation_and_personal_seed(client: TestClient) -> None:
    code = room(client, A, "create", hostName="甲")["code"]
    empty = {"items": [], "revision": 0}
    assert room(client, A, "getFridge", code=code, seed=[{"name": "忽略"}]) == empty
    error(client, B, "getFridge", "ROOM_FORBIDDEN", code=code)
    room(client, B, "join", code=code, name="乙")
    assert room(client, A, "getFridge", seed=[]) == empty
    seed = room(client, A, "getFridge", seed=[{"name": "蘑菇"}, {"name": "蘑菇", "amount": 2}])
    assert seed == {"items": [{"name": "蘑菇", "amount": 2, "unit": "", "photo": "collab-media://ing_mushroom"}], "revision": 1}
    assert room(client, A, "getFridge", seed={"invalid": True}) == seed
    assert room(client, B, "getFridge") == empty
    assert room(client, B, "changeFridge", code=code, removed="不存在") == empty
    item = {"name": "米", "unit": "克", "amount": 200, "storedDate": DAY, "remark": "新米"}
    first = room(client, A, "changeFridge", code=code, added=[item])
    assert first == {"items": [{**item, "photo": "collab-media://ing_rice"}], "revision": 1}
    assert room(client, B, "getFridge", code=code) == first
    changed = room(client, B, "changeFridge", code=code, added=[{"name": "米", "unit": "斤", "storedDate": NEXT_DAY}])
    assert changed == {"items": [{**first["items"][0], "storedDate": NEXT_DAY}], "revision": 2}
    assert room(client, A, "changeFridge", code=code, added=[{"name": "米", "storedDate": NEXT_DAY}]) == changed
    assert room(client, A, "getFridge", code=code) == changed
    error(client, B, "changeFridge", "INVALID_INPUT", code=code, added=[{"name": "葱"}])
    error(client, B, "changeFridge", "INVALID_INPUT", code=code, added=[], removed="米")
    full = room(client, B, "changeFridge", code=code, added=[{"name": f"菜{i}", "storedDate": DAY} for i in range(79)])
    error(client, A, "changeFridge", "FRIDGE_FULL", code=code, added=[{"name": "溢出", "storedDate": DAY}])
    assert room(client, A, "getFridge", code=code) == full
    removed = room(client, A, "changeFridge", code=code, removed="米")
    assert removed["revision"] == full["revision"] + 1 and len(removed["items"]) == 79
    assert room(client, B, "getFridge", code=code) == removed
    assert room(client, A, "getFridge") == seed


def test_concurrent_edits_and_fridge_writes_use_latest_snapshot(client: TestClient) -> None:
    code = room(client, A, "create", hostName="甲", dishes=[{"id": "shared", "title": "修改前"}])["code"]
    room(client, B, "join", code=code, name="乙")

    def race(action: str, first: dict, second: dict) -> list[dict]:
        ready = Barrier(2, timeout=10)

        def send(user: str, fields: dict) -> dict:
            ready.wait()
            return call(client, user, action, code=code, **fields)

        with ThreadPoolExecutor(max_workers=2) as pool:
            one = pool.submit(send, A, first)
            two = pool.submit(send, B, second)
            return [one.result(), two.result()]

    edits = race("update", {"dish": {"id": "shared", "title": "甲改", "version": 1}}, {"dish": {"id": "shared", "title": "乙改", "version": 1}})
    assert [result.get("code") for result in edits].count("DISH_CONFLICT") == 1
    winner = next(result["room"] for result in edits if result["room"] is not None)
    assert winner["dishes"][0]["version"] == 2
    assert room(client, A, "get", code=code)["dishes"] == winner["dishes"]

    results = race("changeFridge", {"added": [{"name": "米", "storedDate": DAY}]}, {"added": [{"name": "菜", "storedDate": DAY}]})
    assert sorted(result["room"]["revision"] for result in results) == [1, 2]
    snapshot = room(client, B, "getFridge", code=code)
    assert {item["name"] for item in snapshot["items"]} == {"米", "菜"}
    assert snapshot["revision"] == 2


def test_delete_account_removes_author_data_and_transfers_plain_room(client: TestClient) -> None:
    old = room(client, A, "create", hostName="甲", dishes=[{"id": "a", "title": "甲菜"}])
    plain = old["code"]
    guest = room(client, B, "join", code=plain, name="乙")
    room(client, B, "add", code=plain, dish={"id": "b", "title": "乙菜"})
    room(client, B, "changeFridge", code=plain, added=[{"name": "保留", "storedDate": DAY}])

    owned = room(client, A, "create", hostName="甲", accountMenu=True, dayMenus={})["code"]
    room(client, B, "join", code=owned, name="乙")
    room(client, A, "changeFridge", code=owned, added=[{"name": "删除", "storedDate": DAY}])
    other = room(client, B, "createMenu", hostName="乙", recipes=[{"id": "b", "title": "乙拿手菜"}])["code"]
    room(client, A, "join", code=other, name="甲")
    room(client, A, "add", code=other, date=DAY, dish={"id": "a", "title": "甲菜"})
    room(client, B, "add", code=other, date=DAY, dish={"id": "b", "title": "乙菜"})
    room(client, A, "addRecipe", code=other, dish={"id": "a", "title": "甲拿手菜"})
    room(client, A, "getFridge", seed=[{"name": "甲私有"}])
    room(client, B, "getFridge", seed=[{"name": "乙私有"}])

    assert room(client, A, "deleteAccount") is None
    assert room(client, A, "deleteAccount") is None
    assert room(client, A, "getOwnedMenu") is None
    assert room(client, A, "listMenus") == []
    assert room(client, A, "getFridge") == {"items": [], "revision": 0}
    assert room(client, B, "getFridge")["items"][0]["name"] == "乙私有"
    error(client, B, "preview", "ROOM_NOT_FOUND", code=owned)
    error(client, A, "get", "ROOM_FORBIDDEN", code=plain)
    transferred = room(client, B, "get", code=plain)
    assert transferred["members"] == [{"id": guest["selfId"], "name": "乙"}]
    assert transferred["ownerId"] == guest["selfId"] == transferred["selfId"]
    assert [dish["id"] for dish in transferred["dishes"]] == ["b"]
    assert transferred["revision"] == 4
    assert room(client, B, "getFridge", code=plain)["items"][0]["name"] == "保留"
    other_room = room(client, B, "get", code=other)
    assert [dish["id"] for dish in other_room["dayMenus"][DAY]] == ["b"]
    assert [recipe["id"] for recipe in other_room["recipes"]] == ["b"]
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM collab_fridges").fetchone() == (2,)
        assert all(A not in payload and B not in payload for (payload,) in db.execute("SELECT payload FROM collab_rooms"))


def test_delete_account_commits_batches_before_requesting_retry(client: TestClient) -> None:
    for _ in range(40):
        room(client, A, "createMenu", hostName="甲")
    room(client, A, "getFridge", seed=[{"name": "米"}])
    error(client, A, "deleteAccount", "DELETE_PENDING")
    assert room(client, A, "listMenus") == []
    assert room(client, A, "getFridge")["revision"] == 1
    assert room(client, A, "deleteAccount") is None
    assert room(client, A, "getFridge")["revision"] == 0


def test_contract_errors_and_capacity(client: TestClient) -> None:
    error(client, A, "preview", "INVALID_CODE", code="IO01ABCDE")
    error(client, A, "preview", "ROOM_NOT_FOUND", code="ABCDEFGH")
    error(client, A, "unknown", "INVALID_ACTION", code="ABCDEFGH")
    error(client, A, "create", "INVALID_INPUT", hostName="甲", accountMenu=True)
    error(client, A, "create", "INVALID_INPUT", hostName="😀" * 13)
    error(client, A, "create", "INVALID_INPUT", hostName="甲", dishes=[{"id": "same", "title": "一"}, {"id": "same", "title": "二"}])
    created = room(client, A, "create", hostName="甲", dishes=[{"title": f"菜{i}"} for i in range(50)])
    code = created["code"]
    assert len({dish["id"] for dish in created["dishes"]}) == 50
    error(client, A, "add", "MENU_FULL", code=code, dish={"title": "加不进"})
    error(client, A, "applyPlan", "MENU_FULL", code=code, dishes=[{"id": "new", "title": "也加不进"}])
    for number in range(29):
        room(client, f"extra_{number}", "join", code=code, name=f"成员{number}")
    error(client, B, "join", "ROOM_FULL", code=code, name="乙")
    assert room(client, A, "preview", code=code)["memberCount"] == 30
    response = client.post(PATH, headers={"X-Wx-Openid": A}, json=["not an object"])
    assert response.status_code == 200
    assert response.json() == {"room": None, "code": "INVALID_INPUT", "error": "无法读取菜单操作。"}


def test_utf16_limits_round_trip_through_sqlite(client: TestClient) -> None:
    name = "菜单\ud800"
    payload = {
        "action": "create", "hostName": "\ufeff甲\ufeff", "name": name,
        "dishes": [{"id": "one", "title": "菜", "backendRecipeId": "a" * 63 + "😀", "photo": "😀" * 1025}],
    }
    response = client.post(PATH, headers={"X-Wx-Openid": A, "Content-Type": "application/json"}, content=json.dumps(payload))
    assert response.status_code == 200
    created = response.json()["room"]
    assert created["members"][0]["name"] == "甲"
    assert created["dishes"][0]["backendRecipeId"] == "a" * 63 + "\ud83d"
    assert "photo" not in created["dishes"][0]
    code = created["code"]
    assert room(client, A, "get", code=code) == created
    assert room(client, A, "listMenus") == [{"code": code, "name": name, "owned": True}]


def test_authentication_uses_existing_trusted_gateway_check(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.post(PATH, json={"action": "listMenus", "openid": A}).status_code == 401
    monkeypatch.setenv("WANFAN_TRUSTED_GATEWAY_TOKEN", "collab-test-gateway")
    assert client.post(PATH, headers={"X-Wx-Openid": A}, json={"action": "listMenus"}).status_code == 401
    response = client.post(
        PATH, headers={"X-Wx-Openid": A, "X-Gateway-Token": "collab-test-gateway"}, json={"action": "listMenus"},
    )
    assert response.status_code == 200
    assert response.json() == {"room": []}


def test_media_upload_deduplication_and_cross_user_read(client: TestClient) -> None:
    png = (ICON_DIR / "tomato.png").read_bytes()
    media_id = "m_" + hashlib.sha256(png).hexdigest()[:20]
    uploaded = upload_icon(client, A, "tomato")
    assert uploaded == {"media_id": media_id, "ref": f"collab-media://{media_id}", "mime": "image/png", "size_bytes": len(png)}
    assert upload_icon(client, B, "tomato") == uploaded
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        assert db.execute("SELECT media_id, owner_id FROM collab_media").fetchall() == [(media_id, A)]

    for item in (media_id, "ing_tomato"):
        path = f"{MEDIA_PATH}/{item}"
        response = client.get(path, headers={"X-Wx-Openid": B})
        assert response.status_code == 200
        assert response.json() == {"media_id": item, "ref": f"collab-media://{item}", **media_payload("image/png", png)}
        assert client.get(path).status_code == 401
    # Outsider who neither uploaded nor belongs to any room referencing this user media gets 404 (built-in ing_ stays readable).
    assert client.get(f"{MEDIA_PATH}/{media_id}", headers={"X-Wx-Openid": "outsider_openid"}).status_code == 404
    assert client.get(f"{MEDIA_PATH}/ing_tomato", headers={"X-Wx-Openid": "outsider_openid"}).status_code == 200
    assert client.post(MEDIA_PATH, json=media_payload("image/png", png)).status_code == 401
    # Oversized raw HTTP body (> 512 KiB) rejected with 413 before JSON decoding.
    oversized = b'{"mime":"image/png","data_base64":"' + b"A" * (520 * 1024) + b'"}'
    assert client.post(MEDIA_PATH, headers={"X-Wx-Openid": A, "content-type": "application/json"}, content=oversized).status_code == 413
    for missing in ("ing_not_found", "ing_tomato.png", "ing_TOMATO", "m_1234", "m_" + "0" * 20):
        assert client.get(f"{MEDIA_PATH}/{missing}", headers={"X-Wx-Openid": B}).status_code == 404
    assert load_ingredient_icon_b64("../ingredient_icons/tomato") is None


@pytest.mark.parametrize("payload", [
    pytest.param([], id="invalid-payload"),
    pytest.param(media_payload("image/gif", b"GIF89a"), id="unsupported-mime"),
    pytest.param({"mime": "image/png", "data_base64": "not@base64"}, id="invalid-base64"),
    pytest.param(media_payload("image/png", b""), id="empty-image"),
    pytest.param(media_payload("image/png", b"plain text"), id="non-image"),
    pytest.param(media_payload("image/webp", b"RIFF\0\0\0\0WAVE"), id="invalid-webp-header"),
    pytest.param(media_payload("image/jpeg", b"\x89PNG\r\n\x1a\n"), id="mismatched-mime"),
])
def test_media_rejects_invalid_uploads(client: TestClient, payload: dict | list) -> None:
    response = client.post(MEDIA_PATH, headers={"X-Wx-Openid": A}, json=payload)
    assert response.status_code == 422


def test_media_enforces_320_kib_upload_limit(client: TestClient) -> None:
    headers = {"X-Wx-Openid": A}
    data = (ICON_DIR / "tomato.png").read_bytes().ljust(320 * 1024, b"\0")
    accepted = client.post(MEDIA_PATH, headers=headers, json=media_payload("image/png", data))
    assert accepted.status_code == 200 and accepted.json()["size_bytes"] == 320 * 1024
    for extra in (1, 4):
        assert client.post(MEDIA_PATH, headers=headers, json=media_payload("image/png", data + b"\0" * extra)).status_code == 422


def test_dish_photo_is_shared_replaced_and_removed(client: TestClient) -> None:
    code = room(client, A, "create", hostName="甲")["code"]
    room(client, B, "join", code=code, name="乙")
    first = upload_icon(client, A, "tomato")
    added = room(client, A, "add", code=code, dish={"id": "dish", "title": "番茄炒蛋", "photo": first["ref"]})
    dish = added["dishes"][0]
    assert dish["photo"] == first["ref"]
    assert room(client, B, "get", code=code)["dishes"] == [dish]
    assert client.get(f"{MEDIA_PATH}/{first['media_id']}", headers={"X-Wx-Openid": B}).status_code == 200

    second = upload_icon(client, B, "egg")
    updated = room(client, B, "update", code=code, dish={**dish, "photo": second["ref"]})
    assert updated["revision"] == added["revision"] + 1
    edited = updated["dishes"][0]
    assert edited["version"] == 2 and edited["photo"] == second["ref"]
    assert room(client, A, "get", code=code)["dishes"] == [edited]
    assert client.get(f"{MEDIA_PATH}/{second['media_id']}", headers={"X-Wx-Openid": A}).status_code == 200
    removed = room(client, B, "update", code=code, dish={**edited, "photo": ""})
    assert removed["revision"] == updated["revision"] + 1
    assert removed["dishes"][0]["version"] == 3 and "photo" not in removed["dishes"][0]
    assert room(client, A, "get", code=code)["dishes"] == removed["dishes"]


def test_photo_urls_are_limited_to_shareable_refs(client: TestClient) -> None:
    allowed = ["cloud://storage/image.png", "/assets/image.jpg", "https://images.example.com/dish.png", "collab-media://ing_tomato"]
    discarded = ["wxfile://tmp/a.jpg", "http://tmp/b.png", "collab-media://ing_tomato.png", "collab-media://m_1234", "file:///tmp/pic.png"]
    created = room(client, A, "create", hostName="甲", dishes=[{"title": "菜", "photo": photo} for photo in allowed + discarded])
    assert [dish.get("photo") for dish in created["dishes"]] == allowed + [None] * len(discarded)

    code = created["code"]
    with closing(sqlite3.connect(app.state.store.db_path)) as db, db:
        payload = json.loads(db.execute("SELECT payload FROM collab_rooms WHERE code = ?", (code,)).fetchone()[0])
        del payload["recipes"]
        payload["dishes"][-1]["photo"] = "wxfile://tmp/legacy.jpg"
        db.execute("UPDATE collab_rooms SET payload = ? WHERE code = ?", (json.dumps(payload), code))
    assert room(client, A, "get", code=code) == created
    updated = room(client, A, "addRecipe", code=code, dish={"id": "first", "title": "旧房间的第一道拿手菜"})
    assert [recipe["id"] for recipe in updated["recipes"]] == ["first"]


@pytest.mark.parametrize(("name", "slug"), [
    ("小白菜", "greens"), ("胡萝卜丝", "carrot"), ("小米辣", "pepper"), ("番茄酱", "seasoning"), ("蚝油", "seasoning"),
    ("猪排骨", "ribs"), ("油麦菜", "greens"), ("鲜鱿鱼", "shrimp"), ("未知食材", "default"),
])
def test_ingredient_icon_prefers_specific_keywords(name: str, slug: str) -> None:
    assert match_ingredient_slug(name) == slug


def test_shared_fridge_fills_old_and_new_photos_and_keeps_custom_upload(client: TestClient) -> None:
    code = room(client, A, "create", hostName="甲")["code"]
    room(client, B, "join", code=code, name="乙")
    item = {"name": "小白菜", "amount": 200, "storedDate": DAY}
    added = room(client, A, "changeFridge", code=code, added=[{**item, "photo": "wxfile://tmp/cabbage.jpg"}])
    assert added["items"][0]["photo"] == "collab-media://ing_greens"
    assert room(client, B, "getFridge", code=code) == added

    old_snapshot = {"items": [{**item, "photo": "http://tmp/cabbage.jpg"}, {"name": "圣女果", "storedDate": DAY}], "revision": 1}
    with closing(sqlite3.connect(app.state.store.db_path)) as db, db:
        db.execute("UPDATE collab_fridges SET payload = ?", (json.dumps(old_snapshot),))
    snapshot = room(client, B, "getFridge", code=code)
    assert snapshot == {
        "items": [{**item, "photo": "collab-media://ing_greens"}, {"name": "圣女果", "storedDate": DAY, "photo": "collab-media://ing_tomato"}],
        "revision": 1,
    }
    assert room(client, A, "getFridge", code=code) == snapshot
    custom_photo = upload_icon(client, B, "greens")["ref"]
    changed = room(client, B, "changeFridge", code=code, added=[{"name": "小白菜", "storedDate": DAY, "photo": custom_photo}])
    assert changed["items"][0] == {**item, "photo": custom_photo}
    assert changed["revision"] == 2
    assert room(client, A, "getFridge", code=code) == changed
    assert room(client, A, "changeFridge", code=code, added=[{"name": "小白菜", "storedDate": DAY}]) == changed


def test_shared_recipes_are_versioned_and_isolated_by_room(client: TestClient) -> None:
    seeded = {"id": "shared", "title": "原始拿手菜", "authorName": "忽略", "version": 5}
    first = room(client, A, "create", hostName="甲", recipes=[seeded])
    other = room(client, B, "createMenu", hostName="乙", recipes=[{**seeded, "title": "另一房间"}])
    assert first["recipes"][0] == {
        "id": "shared", "title": seeded["title"], "notes": "", "ingredients": [], "authorId": first["selfId"], "authorName": "甲", "version": 1,
    }
    code = first["code"]
    dish = {
        "id": "new", "title": "番茄炒蛋", "photo": "collab-media://ing_tomato", "remark": "少盐", "backendRecipeId": "tomato-egg",
        "ingredients": [{"name": "番茄", "amount": 2, "unit": "个"}], "steps": [{"text": "炒蛋"}],
    }
    error(client, B, "addRecipe", "ROOM_FORBIDDEN", code=code, dish=dish)
    error(client, B, "updateRecipe", "ROOM_FORBIDDEN", code=code, dish=dish)
    error(client, B, "removeRecipe", "ROOM_FORBIDDEN", code=code, dishId="new")
    joined = room(client, B, "join", code=code, name="乙")
    added = room(client, B, "addRecipe", code=code, dish=dish)
    assert added["revision"] == joined["revision"] + 1
    assert added["dishes"] == []
    assert added["recipes"][-1] == {
        **dish, "notes": "", "steps": [{"text": "炒蛋", "phase": "", "minutes": 0, "timer": 0}],
        "authorId": joined["selfId"], "authorName": "乙", "version": 1,
    }
    assert room(client, B, "addRecipe", code=code, dish=dish) == added
    assert room(client, A, "get", code=code)["recipes"] == added["recipes"]

    edit = {key: value for key, value in dish.items() if key not in {"remark", "backendRecipeId"}}
    edit.update(photo=upload_icon(client, A, "egg")["ref"], version=1)
    updated = room(client, A, "updateRecipe", code=code, dish=edit)
    assert updated["revision"] == added["revision"] + 1
    assert updated["recipes"][-1] == {**added["recipes"][-1], "photo": edit["photo"], "pinned": False, "version": 2}
    assert room(client, A, "updateRecipe", code=code, dish=edit) == updated
    assert room(client, B, "get", code=code)["recipes"] == updated["recipes"]
    error(client, B, "updateRecipe", "DISH_CONFLICT", code=code, dish={**edit, "backendRecipeId": "stale"})
    error(client, B, "removeRecipe", "DISH_CONFLICT", code=code, dishId="new", version=1)

    removed = room(client, B, "removeRecipe", code=code, dishId="new", version=2)
    assert removed["revision"] == updated["revision"] + 1
    assert room(client, A, "get", code=code)["recipes"] == first["recipes"]
    assert room(client, B, "removeRecipe", code=code, dishId="new", version=2) == removed
    assert room(client, B, "get", code=other["code"]) == other


def test_shared_recipes_capacity_is_independent_of_daily_dishes(client: TestClient) -> None:
    recipes = [{"title": f"拿手菜{i}"} for i in range(120)]
    extra = {"id": "extra", "title": "新增"}
    error(client, A, "createMenu", "INVALID_INPUT", hostName="甲", recipes=[*recipes, extra])
    created = room(client, A, "createMenu", hostName="甲", recipes=recipes)
    assert len({recipe["id"] for recipe in created["recipes"]}) == 120
    error(client, A, "addRecipe", "MENU_FULL", code=created["code"], dish=extra)
    daily = room(client, A, "add", code=created["code"], date=DAY, dish=extra)
    assert daily["dayMenus"][DAY][0]["id"] == "extra" and daily["recipes"] == created["recipes"]
