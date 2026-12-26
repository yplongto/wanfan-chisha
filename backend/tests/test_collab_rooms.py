from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from threading import Barrier, Event

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import main, photo_vision
from app.collab_rooms import upload_collab_media
from app.ingredient_icons import _KEYWORDS_BY_SLUG, load_ingredient_icon_b64, match_ingredient_slug
from app.main import app
from app.store import Store


PATH = "/api/v1/collab/room"
MEDIA_PATH = "/api/v1/collab/media"
ANALYZE_PATH = "/api/v1/collab/analyze-photo"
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


def media_chunks(mime: str, upload_id: str, chunks: list[str]) -> list[dict]:
    return [
        {"mime": mime, "upload_id": upload_id, "total_chunks": len(chunks), "chunk_index": index, "data_base64": chunk}
        for index, chunk in enumerate(chunks)
    ]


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
        "code": code, "name": "小甲的菜单", "fridgeName": "", "recipesName": "",
        "members": [{"id": owner_id, "name": "小甲", "canEdit": True}],
        "dishes": [], "recipes": [], "ownerId": owner_id, "selfId": owner_id, "canEdit": True, "revision": 1,
        "independent": False,
    }
    assert room(client, B, "preview", code=f" {code.lower()} ") == {
        "code": code, "name": "小甲的菜单", "fridgeName": "", "recipesName": "",
        "ownerName": "小甲", "memberCount": 1, "members": created["members"],
        "dishCount": 0, "alreadyMember": False, "accountMenu": False,
    }
    error(client, B, "get", "ROOM_FORBIDDEN", code=code)
    joined = room(client, B, "join", code=code, name="小乙")
    guest_id = joined["selfId"]
    assert guest_id != owner_id
    assert joined["members"] == [*created["members"], {"id": guest_id, "name": "小乙", "canEdit": True}]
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
    assert independent["independent"] is True
    assert room(client, A, "get", code=independent_code)["independent"] is True
    assert room(client, A, "getOwnedMenu") is None
    initial = {DAY: [{"id": "one", "title": "今日菜"}], NEXT_DAY: [{"id": "one", "title": "明日菜"}]}
    account = room(client, A, "create", hostName="甲", accountMenu=True, dayMenus=initial, dishes=[{"title": "忽略"}])
    code = account["code"]
    assert account["dishes"] == [] and account["accountMenu"] is True
    assert account["independent"] is False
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
    edited = room(client, B, "update", code=code, date=NEXT_DAY, dish={"id": "one", "title": "明日菜改版", "version": 1})
    assert edited["dayMenus"][DAY] == updated["dayMenus"][DAY]
    assert edited["dayMenus"][NEXT_DAY][0]["title"] == "明日菜改版"
    pinned = room(client, B, "setPinned", code=code, date=NEXT_DAY, dishId="one", version=2, pinned=True)
    assert pinned["dayMenus"][NEXT_DAY][0]["pinned"] is True
    planned = room(client, B, "applyPlan", code=code, date=NEXT_DAY, dishes=[{"id": "plan", "title": "明日计划"}])
    assert planned["dayMenus"][NEXT_DAY][-1]["planned"] is True
    assert planned["dayMenus"][DAY] == updated["dayMenus"][DAY]
    room(client, B, "remove", code=code, dishId="one", version=3, date=NEXT_DAY)
    emptied = room(client, B, "remove", code=code, dishId="plan", version=1, date=NEXT_DAY)
    assert emptied["dayMenus"][NEXT_DAY] == []
    assert room(client, B, "preview", code=code, date=NEXT_DAY)["dishCount"] == 0

    renamed_account = room(client, B, "renameMenu", code=code, name="共享菜单")
    assert renamed_account["name"] == "共享菜单"
    error(client, B, "deleteMenu", "ROOM_FORBIDDEN", code=code)
    renamed = room(client, A, "renameMenu", code=independent_code, name="派对")
    assert renamed["revision"] == independent["revision"] + 1
    assert room(client, A, "renameMenu", code=independent_code, name=" 派对 ") == renamed
    default_menu = {"code": code, "name": "共享菜单", "owned": True, "canEdit": True,
                    "accountMenu": True, "independent": False, "memberCount": 2}
    independent_menu = {"code": independent_code, "name": "派对", "owned": True, "canEdit": True,
                        "accountMenu": True, "independent": True, "memberCount": 1}
    assert room(client, A, "listMenus") == sorted([default_menu, independent_menu], key=lambda item: item["code"])
    assert room(client, B, "listMenus") == [{**default_menu, "owned": False}]

    room(client, A, "changeFridge", code=independent_code, added=[{"name": "米", "storedDate": DAY}])
    assert room(client, A, "deleteMenu", code=independent_code) is None
    assert room(client, B, "deleteMenu", code=independent_code) is None
    error(client, A, "preview", "ROOM_NOT_FOUND", code=independent_code)
    error(client, A, "getFridge", "ROOM_NOT_FOUND", code=independent_code)
    assert room(client, A, "listMenus") == [default_menu]
    assert room(client, A, "deleteMenu", code=code) is None
    assert room(client, A, "getOwnedMenu") is None
    replacement = room(client, A, "create", hostName="甲", accountMenu=True, dayMenus={})
    assert replacement["code"] != code
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert db.execute("SELECT COUNT(*) FROM collab_fridges").fetchone() == (0,)
        assert db.execute("SELECT payload FROM collab_rooms WHERE code = ?", (code,)).fetchone() == ('{"retired":true}',)


def test_collaborator_can_rename_menu_fridge_and_recipes(client: TestClient) -> None:
    created = room(client, A, "create", hostName="甲", fridgeName=" 甲的冰箱 ", recipesName=" 甲的拿手菜 ")
    code = created["code"]
    names = {"name": "甲的菜单", "fridgeName": "甲的冰箱", "recipesName": "甲的拿手菜"}
    assert {key: created[key] for key in names} == names
    joined = room(client, B, "join", code=code, name="乙")
    renamed = room(client, B, "renameMenu", code=code, name=" 共享菜单 ", fridgeName=" 共用冰箱 ", recipesName=" 家庭菜谱 ")
    assert renamed["revision"] == joined["revision"] + 1
    names = {"name": "共享菜单", "fridgeName": "共用冰箱", "recipesName": "家庭菜谱"}
    for action in ("get", "preview"):
        snapshot = room(client, A, action, code=code)
        assert {key: snapshot[key] for key in names} == names
    assert room(client, B, "renameMenu", code=code, **names) == renamed
    error(client, B, "renameMenu", "INVALID_INPUT", code=code)
    error(client, B, "renameMenu", "INVALID_INPUT", code=code, name=" ", fridgeName="")
    error(client, B, "renameMenu", "INVALID_INPUT", code=code, fridgeName="冰" * 37)
    error(client, A, "createMenu", "INVALID_INPUT", hostName="甲", recipesName="😀" * 19)
    assert room(client, B, "get", code=code) == renamed
    cleared = room(client, B, "renameMenu", code=code, fridgeName=" ", recipesName="")
    assert cleared == {**renamed, "fridgeName": "", "recipesName": "", "revision": renamed["revision"] + 1}
    assert room(client, B, "renameMenu", code=code, recipesName="") == cleared


def test_owner_can_revoke_and_restore_all_shared_edit_permissions(client: TestClient) -> None:
    created = room(client, A, "createMenu", hostName="甲")
    code, owner_id = created["code"], created["selfId"]
    joined = room(client, B, "join", code=code, name="乙")
    guest_id = joined["selfId"]
    initial = room(client, A, "get", code=code)
    assert room(client, A, "setMemberPermission", code=code, memberId=guest_id, canEdit=True) == initial
    error(client, B, "deleteMenu", "ROOM_FORBIDDEN", code=code)
    error(client, B, "setMemberPermission", "ROOM_FORBIDDEN", code=code, memberId=guest_id, canEdit=False)
    error(client, A, "setMemberPermission", "INVALID_INPUT", code=code, memberId=guest_id, canEdit=0)
    error(client, A, "setMemberPermission", "INVALID_INPUT", code=code, memberId=guest_id)
    error(client, A, "setMemberPermission", "INVALID_INPUT", code=code, memberId=" ", canEdit=False)
    assert call(client, A, "setMemberPermission", code=code, memberId="missing", canEdit=False)["error"] == "没有找到该成员。"
    denied = call(client, A, "setMemberPermission", code=code, memberId=owner_id, canEdit=False)
    assert denied == {"room": None, "code": "INVALID_INPUT", "error": "菜单管理员始终拥有编辑权限。"}

    seed = {"name": "米", "storedDate": DAY}
    fridge = room(client, A, "changeFridge", code=code, added=[seed])
    revoked = room(client, A, "setMemberPermission", code=code, memberId=guest_id, canEdit=False)
    assert revoked == {**initial, "revision": initial["revision"] + 1, "members": [initial["members"][0], {
        "id": guest_id, "name": "乙", "canEdit": False,
    }]}
    assert room(client, A, "setMemberPermission", code=code, memberId=guest_id, canEdit=False) == revoked
    assert room(client, B, "get", code=code) == {**revoked, "selfId": guest_id, "canEdit": False}
    assert room(client, B, "getFridge", code=code) == fridge
    assert room(client, B, "preview", code=code)["members"] == revoked["members"]
    guest_menu = {"code": code, "name": created["name"], "owned": False, "canEdit": False,
                  "accountMenu": True, "independent": True, "memberCount": 2}
    assert room(client, B, "listMenus") == [guest_menu]
    assert room(client, B, "join", code=code, name="乙")["canEdit"] is False
    assert room(client, B, "changeFridge", added=[seed])["items"][0]["name"] == "米"

    dish = {"id": "egg", "title": "鸡蛋"}
    recipe = {"id": "recipe", "title": "拿手菜"}
    writes = [
        ("renameMenu", {"name": "家庭菜单", "fridgeName": "家庭冰箱", "recipesName": "家庭菜谱"}),
        ("add", {"date": DAY, "dish": dish}),
        ("update", {"date": DAY, "dish": {**dish, "title": "煎蛋", "version": 1}}),
        ("setPinned", {"date": DAY, "dishId": dish["id"], "pinned": True, "version": 2}),
        ("applyPlan", {"date": DAY, "dishes": [{"id": "plan", "title": "青菜"}]}),
        ("remove", {"date": DAY, "dishId": dish["id"], "version": 3}),
        ("addRecipe", {"dish": recipe}),
        ("updateRecipe", {"dish": {**recipe, "title": "改好的拿手菜", "version": 1}}),
        ("removeRecipe", {"dishId": recipe["id"], "version": 2}),
    ]
    fridge_writes = [
        {"added": [{"name": "鸡蛋", "storedDate": DAY}]},
        {"updated": {"originalName": "鸡蛋", "item": {"name": "番茄", "storedDate": DAY}}},
        {"removed": "番茄"},
    ]
    for action, fields in [*writes, *(("changeFridge", fields) for fields in fridge_writes)]:
        assert call(client, B, action, code=code, **fields) == {
            "room": None, "code": "ROOM_FORBIDDEN", "error": "你当前仅有查看权限，无法修改共享菜单。",
        }
    error(client, B, "deleteMenu", "ROOM_FORBIDDEN", code=code)
    error(client, B, "setMemberPermission", "ROOM_FORBIDDEN", code=code, memberId=guest_id, canEdit=True)
    assert room(client, A, "get", code=code) == revoked
    assert room(client, A, "getFridge", code=code) == fridge

    restored = room(client, A, "setMemberPermission", code=code, memberId=guest_id, canEdit=True)
    assert restored == {**initial, "revision": revoked["revision"] + 1}
    assert room(client, B, "listMenus") == [{**guest_menu, "canEdit": True}]
    for revision, (action, fields) in enumerate(writes, start=restored["revision"] + 1):
        edited = room(client, B, action, code=code, **fields)
        assert edited["canEdit"] is True and edited["revision"] == revision
    assert [dish["id"] for dish in edited["dayMenus"][DAY]] == ["plan"]
    assert edited["recipes"] == []
    for revision, fields in enumerate(fridge_writes, start=fridge["revision"] + 1):
        changed = room(client, B, "changeFridge", code=code, **fields)
        assert changed["revision"] == revision
    assert changed["items"] == fridge["items"]


def test_legacy_members_keep_edit_access_and_owner_ignores_stored_false(client: TestClient) -> None:
    code = room(client, A, "create", hostName="甲")["code"]
    joined = room(client, B, "join", code=code, name="乙")
    with closing(sqlite3.connect(app.state.store.db_path)) as db, db:
        payload = json.loads(db.execute("SELECT payload FROM collab_rooms WHERE code = ?", (code,)).fetchone()[0])
        del payload["fridgeName"], payload["recipesName"], payload["members"][1]["canEdit"]
        payload["members"][0]["canEdit"] = False
        db.execute("UPDATE collab_rooms SET payload = ? WHERE code = ?", (json.dumps(payload), code))

    assert room(client, B, "get", code=code) == joined
    assert room(client, B, "renameMenu", code=code, fridgeName="", recipesName="") == joined
    for user, owned in ((A, True), (B, False)):
        assert room(client, user, "listMenus") == [{
            "code": code, "name": joined["name"], "owned": owned, "canEdit": True,
            "accountMenu": False, "independent": False, "memberCount": 2,
        }]
    assert room(client, B, "renameMenu", code=code, name="新名字")["name"] == "新名字"
    assert room(client, A, "setMemberPermission", code=code, memberId=joined["selfId"], canEdit=False)["canEdit"] is True


def test_room_poll_checks_membership_revision_and_permissions(client: TestClient) -> None:
    created = room(client, A, "create", hostName="甲", dishes=[{"title": "豆腐"}])
    code = created["code"]
    error(client, B, "get", "ROOM_FORBIDDEN", code=code, knownRevision=1)
    assert room(client, A, "get", code=code, knownRevision=True) == created
    guest = room(client, B, "join", code=code, name="乙")
    room(client, A, "setMemberPermission", code=code, memberId=guest["selfId"], canEdit=False)
    current = room(client, B, "get", code=code)
    poll = {"code": code, "knownRevision": current["revision"]}
    expected = {
        "unchanged": True, "revision": current["revision"], "code": code,
        "selfId": guest["selfId"], "canEdit": False, "memberCount": 2,
    }
    assert room(client, B, "get", **poll) == expected
    assert room(client, B, "get", **poll, knownMemberCount=2, knownCanEdit=False) == expected
    assert room(client, B, "get", **poll, knownMemberCount=1) == current
    assert room(client, B, "get", **poll, knownCanEdit=True) == current
    assert room(client, B, "get", code=code, knownRevision=guest["revision"]) == current
    room(client, A, "deleteMenu", code=code)
    error(client, B, "get", "ROOM_DELETED", **poll, distinguishDeleted=True)
    error(client, B, "get", "ROOM_NOT_FOUND", **poll)


def test_fridge_poll_never_skips_seed_or_membership(client: TestClient) -> None:
    code = room(client, A, "create", hostName="甲")["code"]
    error(client, B, "getFridge", "ROOM_FORBIDDEN", code=code, knownRevision=0)
    assert room(client, A, "getFridge", code=code, knownRevision=0) == {"unchanged": True, "revision": 0}
    seeded = room(client, A, "getFridge", knownRevision=0, seed=[{"name": "米"}])
    assert seeded["revision"] == 1 and seeded["items"][0]["name"] == "米"
    assert room(client, A, "getFridge", knownRevision=1, seed=[{"name": "葱"}]) == {"unchanged": True, "revision": 1}
    assert room(client, A, "getFridge", knownRevision=0) == seeded
    assert room(client, A, "getFridge", knownRevision=True) == seeded
    assert room(client, A, "getFridge") == seeded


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


def test_collaborator_replaces_fridge_item_in_place_and_can_clear_photo_and_remark(client: TestClient) -> None:
    code = room(client, A, "create", hostName="甲")["code"]
    room(client, B, "join", code=code, name="乙")
    first_photo = upload_icon(client, A, "tomato")["ref"]
    new_photo = upload_icon(client, B, "egg")["ref"]
    initial = room(client, A, "changeFridge", code=code, added=[
        {"name": "米", "storedDate": DAY},
        {"name": "番茄", "amount": 3, "unit": "个", "storedDate": DAY, "remark": "先吃", "photo": first_photo},
        {"name": "小白菜", "storedDate": DAY},
    ])
    edited_item = {"name": "鸡蛋", "amount": 4, "unit": "枚", "storedDate": NEXT_DAY, "remark": "新买的", "photo": new_photo}
    update = {"originalName": " 番茄 ", "item": edited_item}
    changed = room(client, B, "changeFridge", code=code, updated=update)
    assert changed == {"items": [initial["items"][0], edited_item, initial["items"][2]], "revision": initial["revision"] + 1}
    error(client, B, "changeFridge", "FRIDGE_ITEM_MISSING", code=code, updated=update)
    error(client, B, "changeFridge", "FRIDGE_ITEM_EXISTS", code=code, updated={"originalName": "鸡蛋", "item": {**edited_item, "name": "米"}})
    for fields in ({}, {"added": [], "updated": update}, {"removed": "米", "updated": update}, {"updated": []},
                   {"updated": {**update, "originalName": ""}}, {"updated": {**update, "item": {"name": "番茄"}}}):
        error(client, B, "changeFridge", "INVALID_INPUT", code=code, **fields)
    assert room(client, A, "getFridge", code=code) == changed
    clear = {"originalName": "鸡蛋", "item": {**edited_item, "remark": " ", "photo": ""}}
    cleared = room(client, B, "changeFridge", code=code, updated=clear)
    expected_item = {key: value for key, value in edited_item.items() if key != "remark"}
    expected_item["photo"] = "collab-media://ing_egg"
    assert cleared == {"items": [initial["items"][0], expected_item, initial["items"][2]], "revision": changed["revision"] + 1}
    assert room(client, B, "changeFridge", code=code, updated=clear) == cleared
    renamed = room(client, B, "changeFridge", code=code, updated={"originalName": "鸡蛋", "item": {"name": "番茄", "storedDate": DAY}})
    assert renamed["items"][1] == {"name": "番茄", "amount": None, "unit": "", "storedDate": DAY, "photo": "collab-media://ing_tomato"}
    assert room(client, A, "getFridge", code=code) == renamed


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


def test_fridge_revision_guards_single_and_batch_writes_atomically(client: TestClient) -> None:
    code = room(client, A, "create", hostName="甲")["code"]
    room(client, B, "join", code=code, name="乙")
    ready = Barrier(2, timeout=10)

    def write(user: str, action: str, name: str) -> dict:
        ready.wait()
        return call(client, user, action, code=code, expectedRevision=0, added=[{"name": name, "storedDate": DAY}])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(write, A, "changeFridge", "米")
        second = pool.submit(write, B, "batchFridge", "葱")
        results = [first.result(), second.result()]
    conflict = {"room": None, "code": "FRIDGE_CONFLICT", "error": "冰箱库存已被其他成员更新，请刷新后重试。"}
    assert results.count(conflict) == 1
    winner = next(result["room"] for result in results if result["room"])
    assert winner["revision"] == 1 and len(winner["items"]) == 1
    name = winner["items"][0]["name"]
    assert call(client, A, "changeFridge", code=code, removed=name, expectedRevision=0) == conflict
    assert call(client, B, "batchFridge", code=code, removed=[name], expectedRevision=0) == conflict
    assert room(client, A, "changeFridge", code=code, added=[], initializeOnly=True, expectedRevision=0) == winner
    assert room(client, A, "getFridge", code=code) == winner
    assert room(client, B, "batchFridge", code=code, removed=[name], expectedRevision=1) == {"items": [], "revision": 2}


def test_delete_account_removes_author_data_and_transfers_plain_room(client: TestClient) -> None:
    old = room(client, A, "create", hostName="甲", dishes=[{"id": "a", "title": "甲菜"}])
    plain = old["code"]
    guest = room(client, B, "join", code=plain, name="乙")
    room(client, B, "add", code=plain, dish={"id": "b", "title": "乙菜"})
    room(client, B, "changeFridge", code=plain, added=[{"name": "保留", "storedDate": DAY}])
    revoked = room(client, A, "setMemberPermission", code=plain, memberId=guest["selfId"], canEdit=False)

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
    assert transferred["members"] == [{"id": guest["selfId"], "name": "乙", "canEdit": True}]
    assert transferred["ownerId"] == guest["selfId"] == transferred["selfId"]
    assert transferred["canEdit"] is True
    assert [dish["id"] for dish in transferred["dishes"]] == ["b"]
    assert transferred["revision"] == revoked["revision"] + 1
    assert room(client, B, "getFridge", code=plain)["items"][0]["name"] == "保留"
    other_room = room(client, B, "get", code=other)
    assert [dish["id"] for dish in other_room["dayMenus"][DAY]] == ["b"]
    assert [recipe["id"] for recipe in other_room["recipes"]] == ["b"]
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM collab_fridges").fetchone() == (2,)
        assert db.execute("SELECT json_type(payload, '$.members[0].canEdit') FROM collab_rooms WHERE code = ?", (plain,)).fetchone() == ("true",)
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
    assert room(client, A, "listMenus") == [{
        "code": code, "name": name, "owned": True, "canEdit": True,
        "accountMenu": False, "independent": False, "memberCount": 1,
    }]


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
    # The raw HTTP body limit is checked before decoding the JSON.
    oversized = b'{"mime":"image/png","data_base64":"' + b"A" * (768 * 1024) + b'"}'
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


def test_media_enforces_520_kib_upload_limit(client: TestClient) -> None:
    headers = {"X-Wx-Openid": A}
    data = (ICON_DIR / "tomato.png").read_bytes().ljust(520 * 1024, b"\0")
    accepted = client.post(MEDIA_PATH, headers=headers, json=media_payload("image/png", data))
    assert accepted.status_code == 200 and accepted.json()["size_bytes"] == 520 * 1024
    for extra in (1, 4):
        assert client.post(MEDIA_PATH, headers=headers, json=media_payload("image/png", data + b"\0" * extra)).status_code == 422


@pytest.mark.parametrize(("mime", "image"), [
    ("image/png", ICON_DIR / "tomato.png"),
    ("image/jpeg", Path(__file__).resolve().parents[2] / "miniprogram" / "assets" / "dishes" / "hz0004.jpg"),
])
def test_media_chunks_accept_duplicates_and_out_of_order_then_deduplicate(client: TestClient, mime: str, image: Path) -> None:
    payload = media_payload(mime, image.read_bytes())
    single = client.post(MEDIA_PATH, headers={"X-Wx-Openid": A}, json=payload)
    assert single.status_code == 200
    encoded = payload["data_base64"]
    split = len(encoded) // 3
    upload_id = "batch_123"
    chunks = media_chunks(mime, upload_id, [encoded[:split], encoded[split:2 * split], encoded[2 * split:]])
    headers = {"X-Wx-Openid": B}
    for index, received in ((2, 1), (0, 2), (2, 2)):
        partial = client.post(MEDIA_PATH, headers=headers, json=chunks[index])
        assert partial.status_code == 200
        assert partial.json() == {"upload_id": upload_id, "received": received, "total_chunks": 3, "complete": False}
    media_id = single.json()["media_id"]
    assert client.get(f"{MEDIA_PATH}/{media_id}", headers=headers).status_code == 404
    complete = client.post(MEDIA_PATH, headers=headers, json=chunks[1])
    assert complete.status_code == 200 and complete.json() == single.json()
    assert client.get(f"{MEDIA_PATH}/{media_id}", headers=headers).json() == {"media_id": media_id, "ref": complete.json()["ref"], **payload}
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM collab_media").fetchone() == (1,)
        assert db.execute("SELECT COUNT(*) FROM collab_media_chunks").fetchone() == (0,)
        assert db.execute("SELECT openid FROM collab_media_owners ORDER BY openid").fetchall() == [(A,), (B,)]


@pytest.mark.parametrize("invalid_fields", [
    {"upload_id": None}, {"upload_id": "short"}, {"upload_id": "x" * 65}, {"upload_id": "unsafe/id"},
    {"mime": "image/gif"}, {"total_chunks": True}, {"total_chunks": 0}, {"total_chunks": 17}, {"total_chunks": 2.0},
    {"chunk_index": False}, {"chunk_index": -1}, {"chunk_index": 2}, {"chunk_index": "0"},
    {"data_base64": ""}, {"data_base64": 1}, {"data_base64": "A" * 80001}, {"data_base64": "not@base64"},
])
def test_media_rejects_invalid_chunk_inputs(client: TestClient, invalid_fields: dict) -> None:
    chunk = media_chunks("image/png", "batch_123", ["AAAA", "AAAA"])[0]
    response = client.post(MEDIA_PATH, headers={"X-Wx-Openid": A}, json={**chunk, **invalid_fields})
    assert response.status_code == 422


@pytest.mark.parametrize(("mime", "extra_bytes", "maximum_chunks", "expected_status"), [
    ("image/jpeg", None, False, 422), ("image/png", 0, False, 200), ("image/png", 0, True, 200),
    ("image/png", 1, False, 422), ("image/png", 4, False, 422),
])
def test_media_chunks_enforce_assembled_image_limits(
    client: TestClient, mime: str, extra_bytes: int | None, maximum_chunks: bool, expected_status: int,
) -> None:
    data = (ICON_DIR / "tomato.png").read_bytes()
    if extra_bytes is not None:
        data = data.ljust(520 * 1024 + extra_bytes, b"\0")
    encoded = media_payload(mime, data)["data_base64"]
    chunk_size = (len(encoded) + 15) // 16 if maximum_chunks else min(56_000, len(encoded) // 2)
    chunks = media_chunks(mime, "batch_123", [encoded[offset:offset + chunk_size] for offset in range(0, len(encoded), chunk_size)])
    if maximum_chunks:
        assert len(chunks) == 16
    elif expected_status == 200:
        assert len(chunks) == 13
    assert all(len(json.dumps(chunk).encode()) < 100_000 for chunk in chunks)
    headers = {"X-Wx-Openid": A}
    for chunk in chunks[:-1]:
        partial = client.post(MEDIA_PATH, headers=headers, json=chunk)
        assert partial.status_code == 200 and partial.json()["complete"] is False
    complete = client.post(MEDIA_PATH, headers=headers, json=chunks[-1])
    assert complete.status_code == expected_status
    if expected_status == 200:
        assert complete.json()["size_bytes"] == 520 * 1024
        stored = client.get(f"{MEDIA_PATH}/{complete.json()['media_id']}", headers=headers)
        assert stored.json()["data_base64"] == encoded
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM collab_media_chunks").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM collab_media").fetchone() == (int(expected_status == 200),)


def test_media_chunk_metadata_expiration_and_uploader_isolation(client: TestClient) -> None:
    upload_id = "batch_123"
    a_headers = {"X-Wx-Openid": A}
    b_headers = {"X-Wx-Openid": B}
    first, second = media_chunks("image/png", upload_id, ["AA", "AAA"])
    assert client.post(MEDIA_PATH, headers=a_headers, json=first).json()["received"] == 1
    for mismatch in ({"total_chunks": 3}, {"mime": "image/jpeg"}, {"remove_bg": True}):
        assert client.post(MEDIA_PATH, headers=a_headers, json={**second, **mismatch}).status_code == 422
    assert client.post(MEDIA_PATH, headers=b_headers, json={**first, "mime": "image/jpeg"}).json()["received"] == 1
    with closing(sqlite3.connect(app.state.store.db_path)) as db, db:
        expired = (datetime.now(timezone.utc) - timedelta(minutes=31)).isoformat()
        db.execute("UPDATE collab_media_chunks SET created_at = ? WHERE openid = ?", (expired, A))
    partial = client.post(MEDIA_PATH, headers=a_headers, json=second)
    assert partial.status_code == 200 and partial.json()["received"] == 1
    assert client.post(MEDIA_PATH, headers=a_headers, json=first).status_code == 422
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        assert db.execute("SELECT openid, chunk_index FROM collab_media_chunks WHERE upload_id = ?", (upload_id,)).fetchall() == [(B, 0)]


def test_concurrent_media_chunks_complete_one_upload(tmp_path: Path) -> None:
    db_path = str(tmp_path / "media.sqlite")
    data = (ICON_DIR / "tomato.png").read_bytes()
    encoded = media_payload("image/png", data)["data_base64"]
    chunks = media_chunks("image/png", "batch_123", [encoded[:101], encoded[101:202], encoded[202:]])
    ready = Barrier(len(chunks), timeout=10)

    def send(chunk: dict) -> dict:
        ready.wait()
        return upload_collab_media(db_path, A, chunk)

    with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
        results = list(pool.map(send, chunks))
    assert sorted(result["received"] for result in results if result.get("complete") is False) == [1, 2]
    completed = [result for result in results if "media_id" in result]
    assert [result["media_id"] for result in completed] == ["m_" + hashlib.sha256(data).hexdigest()[:20]]
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM collab_media").fetchone() == (1,)
        assert db.execute("SELECT COUNT(*) FROM collab_media_chunks").fetchone() == (0,)


def test_fridge_cutouts_stay_private_until_shared_with_members(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    code = room(client, A, "create", hostName="甲")["code"]
    member = room(client, B, "join", code=code, name="乙")
    room(client, A, "setMemberPermission", code=code, memberId=member["selfId"], canEdit=False)

    def upload_cutout(color: tuple[int, int, int]) -> dict:
        photo = Image.new("RGB", (250, 175), "white")
        ImageDraw.Draw(photo).ellipse((30, 40, 135, 135), fill=color)
        buffer = BytesIO()
        photo.save(buffer, format="JPEG", quality=92)
        response = client.post(MEDIA_PATH, headers={"X-Wx-Openid": A}, json={
            **media_payload("image/jpeg", buffer.getvalue()), "remove_bg": True,
        })
        assert response.status_code == 200
        uploaded = response.json()
        assert uploaded["cutout"] is True and uploaded["ref"].startswith("collab-media://m_")
        return uploaded

    first = upload_cutout((194, 37, 28))
    second = upload_cutout((44, 104, 53))
    first_path = f"{MEDIA_PATH}/{first['media_id']}"
    second_path = f"{MEDIA_PATH}/{second['media_id']}"
    member_headers = {"X-Wx-Openid": B}
    item = {"name": "番茄", "storedDate": DAY}
    edit = {**item, "amount": 2, "unit": "个"}
    for fields, reader in (({}, A), ({"code": code}, B)):
        assert client.get(first_path, headers=member_headers).status_code == 404
        added = room(client, A, "changeFridge", **fields, added=[{**item, "photo": first["ref"]}])
        assert added["items"][0]["photo"] == first["ref"]
        assert room(client, reader, "getFridge", **fields) == added
        kept = room(client, A, "changeFridge", **fields, updated={"originalName": item["name"], "item": edit})
        assert kept["items"] == [{**edit, "photo": first["ref"]}]
        assert client.get(first_path, headers=member_headers).status_code == (200 if fields else 404)
        replaced = room(client, A, "changeFridge", **fields, updated={
            "originalName": item["name"], "item": {**edit, "photo": second["ref"]},
        })
        assert replaced["items"] == [{**edit, "photo": second["ref"]}]
        assert room(client, reader, "getFridge", **fields) == replaced
        assert client.get(first_path, headers=member_headers).status_code == 404
    response = client.get(second_path, headers=member_headers)
    assert response.status_code == 200
    assert response.json() == {key: second[key] for key in ("media_id", "ref", "mime", "data_base64")}
    assert client.get(second_path, headers={"X-Wx-Openid": "outsider_openid"}).status_code == 404


def test_dish_photo_is_shared_replaced_and_removed(client: TestClient) -> None:
    code = room(client, A, "create", hostName="甲")["code"]
    room(client, B, "join", code=code, name="乙")
    first = upload_icon(client, A, "tomato")
    added = room(client, A, "add", code=code, dish={"id": "dish", "title": "番茄炒蛋", "photo": first["ref"]})
    dish = added["dishes"][0]
    assert dish["photo"] == first["ref"]
    assert room(client, B, "get", code=code)["dishes"] == [dish]
    assert client.get(f"{MEDIA_PATH}/{first['media_id']}", headers={"X-Wx-Openid": B}).status_code == 200

    kept = room(client, B, "update", code=code, dish={"id": dish["id"], "title": "家常番茄炒蛋", "version": 1})
    dish = kept["dishes"][0]
    assert dish["photo"] == first["ref"] and dish["version"] == 2
    assert room(client, A, "get", code=code)["dishes"] == [dish]
    second = upload_icon(client, B, "egg")
    updated = room(client, B, "update", code=code, dish={**dish, "photo": second["ref"]})
    assert updated["revision"] == kept["revision"] + 1
    edited = updated["dishes"][0]
    assert edited["version"] == 3 and edited["photo"] == second["ref"]
    assert room(client, A, "get", code=code)["dishes"] == [edited]
    assert client.get(f"{MEDIA_PATH}/{second['media_id']}", headers={"X-Wx-Openid": A}).status_code == 200
    text_edit = {"id": edited["id"], "title": "小份番茄炒蛋", "version": edited["version"]}
    kept = room(client, A, "update", code=code, dish=text_edit)
    dish = kept["dishes"][0]
    assert dish["version"] == 4 and dish["photo"] == second["ref"]

    clear = {**dish, "photo": ""}
    removed = room(client, B, "update", code=code, dish=clear)
    assert removed["revision"] == kept["revision"] + 1
    assert removed["dishes"][0]["version"] == 5 and removed["dishes"][0]["photo"] == ""
    assert room(client, B, "update", code=code, dish=clear) == removed
    saved = room(client, A, "update", code=code, dish={**text_edit, "notes": "少盐", "version": 5})
    assert saved["dishes"][0]["photo"] == ""
    assert room(client, B, "get", code=code)["dishes"] == saved["dishes"]
    assert client.get(f"{MEDIA_PATH}/{second['media_id']}", headers={"X-Wx-Openid": A}).status_code == 404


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
    ("小白菜", "greens"), ("大白菜", "cabbage"), ("紫甘蓝", "round_cabbage"), ("菠菜", "spinach"), ("混合生菜", "salad"),
    ("胡萝卜丝", "carrot"), ("红薯", "sweet_potato"), ("青椒", "bell_pepper"), ("小米辣", "chili"), ("小米", "rice"),
    ("番茄酱", "sauce_jar"), ("蚝油", "sauce_jar"), ("酱油", "seasoning"), ("炒菜用花生油", "cooking_oil"),
    ("猪排骨", "ribs"), ("羊排", "bone_meat"), ("牛排", "steak"), ("荷包蛋", "fried_egg"), ("油麦菜", "greens"),
    ("鲜鱿鱼", "squid"), ("小龙虾", "lobster"), ("鱼丸", "fishball"), ("青苹果", "green_apple"), ("未知食材", "default"),
    ("花生酱", "sauce_jar"), ("芝麻酱", "sauce_jar"), ("老干妈", "sauce_jar"), ("辣椒酱", "sauce_jar"),
    ("甜面酱", "sauce_jar"), ("黄豆酱", "sauce_jar"), ("草莓果酱", "sauce_jar"), ("腐乳", "sauce_jar"),
    ("可乐", "canned"), ("雪碧", "canned"), ("橙子果汁", "milk_box"), ("茶饮料", "milk_box"),
    ("咖啡", "sauce_jar"), ("矿泉水", "cooking_oil"), ("啤酒", "canned"),
    ("柠檬洗洁精", "cooking_oil"), ("保鲜膜", "milk_box"), ("厨房用纸", "milk_box"), ("牙膏", "sauce_jar"),
    ("豆乳", "milk_box"), ("Soy Milk", "milk_box"), ("电热水壶", "default"), ("柠檬洗发水", "default"),
    ("桶装水", "default"), ("矿泉水瓶", "default"), ("咖啡机", "default"), ("咖啡豆", "default"), ("蛋白粉", "default"),
    ("鸡琵琶腿", "drumstick"), ("肉桂面包", "bread"), ("魔芋面", "noodle"), ("红酸汤", "hotpot"),
    ("苏打水", "canned"), ("苹果苏打水", "canned"), ("柑橘苏打", "canned"), ("苹果汁", "milk_box"), ("牛筋丸", "fishball"),
])
def test_ingredient_icon_prefers_specific_keywords(name: str, slug: str) -> None:
    assert match_ingredient_slug(name) == slug


def test_all_101_ingredient_icons_load() -> None:
    slugs = {path.stem for path in ICON_DIR.glob("*.png")}
    assert len(slugs) == 101
    assert slugs == _KEYWORDS_BY_SLUG.keys() | {"default"}
    for slug in slugs:
        mime, encoded = load_ingredient_icon_b64(slug)
        assert mime == "image/png"
        with Image.open(BytesIO(base64.b64decode(encoded))) as icon:
            assert icon.format == "PNG"
            assert icon.convert("RGBA").getchannel("A").getextrema() == (0, 255)


@pytest.mark.parametrize(("old", "new"), [("pepper", "bell_pepper"), ("fruit", "apple")])
def test_legacy_ingredient_icon_refs(client: TestClient, old: str, new: str) -> None:
    response = client.get(f"{MEDIA_PATH}/ing_{old}", headers={"X-Wx-Openid": A})
    assert response.status_code == 200
    assert response.json() == {
        "media_id": f"ing_{old}", "ref": f"collab-media://ing_{old}", **media_payload("image/png", (ICON_DIR / f"{new}.png").read_bytes()),
    }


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
    cleared = room(client, A, "changeFridge", code=code, added=[{"name": "小白菜", "storedDate": DAY, "photo": ""}])
    assert cleared == {**snapshot, "revision": changed["revision"] + 1}
    assert room(client, B, "getFridge", code=code) == cleared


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


def test_chunked_upload_replays_completed_result_on_last_chunk_retry(client: TestClient) -> None:
    png = (ICON_DIR / "tomato.png").read_bytes()
    encoded = base64.b64encode(png).decode("ascii")
    mid = len(encoded) // 2
    headers = {"X-Wx-Openid": A}
    first = client.post(
        MEDIA_PATH, headers=headers,
        json={"upload_id": "retry_demo_1234", "chunk_index": 0, "total_chunks": 2, "mime": "image/png", "data_base64": encoded[:mid]},
    )
    assert first.status_code == 200 and first.json()["complete"] is False
    final_payload = {"upload_id": "retry_demo_1234", "chunk_index": 1, "total_chunks": 2, "mime": "image/png", "data_base64": encoded[mid:]}
    done = client.post(MEDIA_PATH, headers=headers, json=final_payload)
    assert done.status_code == 200 and done.json()["ref"].startswith("collab-media://m_")
    replayed = client.post(MEDIA_PATH, headers=headers, json=final_payload)
    assert replayed.status_code == 200 and replayed.json() == done.json()


def test_media_cutout_upload_and_replay_after_legacy_schema_upgrade(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    headers = {"X-Wx-Openid": A}
    image = Image.new("RGB", (250, 175), "white")
    ImageDraw.Draw(image).ellipse((30, 40, 135, 135), fill=(194, 37, 28))
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=92)
    payload = media_payload("image/jpeg", buffer.getvalue())
    encoded = payload["data_base64"]
    mid = len(encoded) // 2

    legacy_first, legacy_last = media_chunks("image/jpeg", "legacy_photo", [encoded[:mid], encoded[mid:]])
    assert client.post(MEDIA_PATH, headers=headers, json=legacy_first).status_code == 200
    legacy_result = client.post(MEDIA_PATH, headers=headers, json=legacy_last).json()
    assert legacy_result["mime"] == "image/jpeg"
    with closing(sqlite3.connect(app.state.store.db_path)) as db, db:
        db.execute("ALTER TABLE collab_media_chunks DROP COLUMN remove_bg")
        db.execute("ALTER TABLE collab_media_uploads DROP COLUMN cutout")
        db.execute("ALTER TABLE collab_media_uploads DROP COLUMN analysis")
    assert client.post(MEDIA_PATH, headers=headers, json=legacy_last).json() == legacy_result

    assert client.post(MEDIA_PATH, headers=headers, json={**payload, "remove_bg": "true"}).status_code == 422
    single = client.post(MEDIA_PATH, headers=headers, json={**payload, "remove_bg": True})
    assert single.status_code == 200
    saved = single.json()
    assert saved["mime"] == "image/png" and saved["cutout"] is True
    raw = base64.b64decode(saved["data_base64"], validate=True)
    assert saved["size_bytes"] == len(raw) <= 460 * 1024
    with Image.open(BytesIO(raw)) as cutout:
        assert cutout.mode == "RGBA" and cutout.size == (512, 512)
        assert cutout.getchannel("A").getextrema() == (0, 255)

    first, last = media_chunks("image/jpeg", "cutout_photo", [encoded[:mid], encoded[mid:]])
    assert client.post(MEDIA_PATH, headers=headers, json={**first, "remove_bg": True}).json()["complete"] is False
    assert client.post(MEDIA_PATH, headers=headers, json={**last, "remove_bg": False}).status_code == 422
    assert client.post(MEDIA_PATH, headers=headers, json=last).json() == saved
    assert client.post(MEDIA_PATH, headers=headers, json=last).json() == saved
    stored = client.get(f"{MEDIA_PATH}/{saved['media_id']}", headers=headers).json()
    assert (stored["data_base64"], stored["mime"]) == (saved["data_base64"], "image/png")


def test_media_returns_large_truecolor_cutout_inline(client: TestClient) -> None:
    headers = {"X-Wx-Openid": A}
    image = Image.new("RGBA", (650, 250))
    pixels = np.random.default_rng(11).integers(0, 256, size=(180, 600, 3), dtype=np.uint8)
    image.paste(Image.fromarray(pixels), (25, 35))
    with BytesIO() as buffer:
        image.save(buffer, format="PNG")
        payload = media_payload("image/png", buffer.getvalue())

    response = client.post(MEDIA_PATH, headers=headers, json={**payload, "remove_bg": True})
    assert response.status_code == 200
    result = response.json()
    raw = base64.b64decode(result["data_base64"], validate=True)
    assert result["cutout"] is True and result["size_bytes"] == len(raw)
    assert 150 * 1024 < len(raw) <= 220 * 1024
    assert len(response.content) < 1_000_000
    with Image.open(BytesIO(raw)) as cutout:
        assert cutout.size == (512, 512) and cutout.mode == "RGBA"


@pytest.mark.parametrize("chunked", [False, True])
@pytest.mark.parametrize("mode", ["fridge", "recipe"])
def test_upload_and_analyze_original_image_in_one_response(client: TestClient, monkeypatch: pytest.MonkeyPatch, chunked: bool, mode: str) -> None:
    headers = {"X-Wx-Openid": A}
    calls = []

    def read_label(rgb):
        with closing(sqlite3.connect(app.state.store.db_path, timeout=0)) as db:
            db.execute("BEGIN IMMEDIATE")
            db.rollback()
        calls.append(rgb.size)
        return [("正大食品", 1.0), ("生鲜鸡琵琶腿", 1.0), ("净含量：2.6千克", 0.97)]

    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", read_label)
    image = Image.new("RGBA", (1200, 800))
    ImageDraw.Draw(image).rectangle((300, 125, 900, 675), fill="red")
    with BytesIO() as buffer:
        image.save(buffer, format="PNG")
        payload = media_payload("image/png", buffer.getvalue())
    if chunked:
        encoded = payload["data_base64"]
        first, payload = media_chunks("image/png", "analyze_upload", [encoded[:101], encoded[101:]])
        partial = client.post(MEDIA_PATH, headers=headers, json={**first, "remove_bg": True})
        assert partial.json() == {"complete": False, "upload_id": "analyze_upload", "received": 1, "total_chunks": 2}
        assert calls == []

    final = {**payload, "analyze_mode": mode, "analyze_text": "鸡蛋3个"}
    response = client.post(MEDIA_PATH, headers=headers, json=final)
    assert response.status_code == 200
    saved = response.json()
    assert saved["mime"] == "image/png" and saved["cutout"] is True and saved["engine"] == "ocr"
    kind = {"kind": "食材"} if mode == "fridge" else {}
    assert saved["ingredients"] == [
        {"name": "鸡琵琶腿", "amount": 2.6, "unit": "千克", "confidence": 1.0, **kind},
        {"name": "鸡蛋", "amount": 3, "unit": "个", "confidence": 1.0, **kind},
    ]
    if mode == "recipe":
        assert saved["subject"] == {"name": "鸡琵琶腿", "kind": "食物", "source": "package"}
    raw = base64.b64decode(saved["data_base64"], validate=True)
    assert len(raw) == saved["size_bytes"] and saved["media_id"] == "m_" + hashlib.sha256(raw).hexdigest()[:20]
    assert saved["ref"] == "collab-media://" + saved["media_id"]
    media = f"{MEDIA_PATH}/{saved['media_id']}"
    assert client.get(media, headers=headers).json() == {key: saved[key] for key in ("media_id", "ref", "mime", "data_base64")}
    assert client.get(media, headers={"X-Wx-Openid": B}).status_code == 404
    if chunked:
        assert client.post(MEDIA_PATH, headers=headers, json=final).json() == saved
        assert client.post(MEDIA_PATH, headers=headers, json=payload).json() == {k: v for k, v in saved.items() if k not in ("ingredients", "engine", "subject")}
    assert calls == [(960, 640)]


@pytest.mark.parametrize("fields", [{"analyze_mode": "invalid"}, {"analyze_mode": []}, {"analyze_mode": None}, {"analyze_mode": "fridge", "analyze_text": 5}])
def test_media_rejects_invalid_analysis_before_consuming_last_chunk(client: TestClient, fields: dict) -> None:
    headers = {"X-Wx-Openid": A}
    payload = media_payload("image/png", (ICON_DIR / "tomato.png").read_bytes())
    encoded = payload["data_base64"]
    first, last = media_chunks("image/png", "bad_analysis", [encoded[:100], encoded[100:]])
    assert client.post(MEDIA_PATH, headers=headers, json={**payload, **fields}).status_code == 422
    assert client.post(MEDIA_PATH, headers=headers, json=first).json()["received"] == 1
    assert client.post(MEDIA_PATH, headers=headers, json={**last, **fields}).status_code == 422
    assert client.post(MEDIA_PATH, headers=headers, json=last).json()["size_bytes"] == len((ICON_DIR / "tomato.png").read_bytes())


def test_media_analysis_failure_preserves_saved_cutout(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args, **kwargs):
        raise RuntimeError("recognizer unavailable")

    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", fail)
    monkeypatch.setattr(photo_vision, "_local_analysis", fail)
    headers = {"X-Wx-Openid": A}
    payload = media_payload("image/png", (ICON_DIR / "tomato.png").read_bytes())
    response = client.post(MEDIA_PATH, headers=headers, json={**payload, "remove_bg": True, "analyze_mode": "fridge"})
    assert response.status_code == 200
    saved = response.json()
    assert saved["cutout"] and "engine" not in saved and "ingredients" not in saved
    assert client.get(f"{MEDIA_PATH}/{saved['media_id']}", headers=headers).json()["data_base64"] == saved["data_base64"]


@pytest.mark.parametrize("setting", [False, None])
def test_final_chunk_analysis_honors_original_media_setting(client: TestClient, monkeypatch: pytest.MonkeyPatch, setting: bool | None) -> None:
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda rgb: [("玉梦红酸汤", 0.98)])
    headers = {"X-Wx-Openid": A}
    png = (ICON_DIR / "tomato.png").read_bytes()
    encoded = media_payload("image/png", png)["data_base64"]
    first, last = media_chunks("image/png", "original_upload", [encoded[:100], encoded[100:]])
    if setting is not None:
        first["remove_bg"] = setting
    assert client.post(MEDIA_PATH, headers=headers, json=first).json()["received"] == 1
    saved = client.post(MEDIA_PATH, headers=headers, json={**last, "analyze_mode": "fridge"}).json()
    assert saved["engine"] == "ocr" and saved["ingredients"][0]["name"] == "红酸汤"
    if setting is False:
        assert "cutout" not in saved and "data_base64" not in saved
        assert saved["media_id"] == "m_" + hashlib.sha256(png).hexdigest()[:20]
    else:
        assert saved["cutout"] and saved["data_base64"] != encoded


def test_analyze_photo_checks_auth_media_access_and_request_size(client: TestClient) -> None:
    uploaded = upload_icon(client, A, "tomato")
    request_data = {"media_id": uploaded["media_id"]}
    assert client.post(ANALYZE_PATH, json=request_data).status_code == 401
    assert client.post(ANALYZE_PATH, headers={"X-Wx-Openid": B}, json=request_data).status_code == 404
    headers = {"X-Wx-Openid": A}
    assert client.post(ANALYZE_PATH, headers=headers, json={"media_id": "m_" + "0" * 20}).status_code == 404
    assert client.post(ANALYZE_PATH, headers=headers, json={**request_data, "mode": "invalid"}).status_code == 422
    assert client.post(ANALYZE_PATH, headers=headers, json={**request_data, "text": []}).status_code == 422
    assert client.post(ANALYZE_PATH, headers=headers, json=media_payload("image/png", b"\x89PNG\r\n\x1a\n")).status_code == 422
    oversized = iter((b'{"data_base64":"', b"A" * (384 * 1024), b"A" * (384 * 1024), b'"}'))
    assert client.post(ANALYZE_PATH, headers=headers, content=oversized).status_code == 413


@pytest.mark.parametrize(("mode", "limit"), [("fridge", 6), ("recipe", 5)])
def test_analyze_photo_returns_ingredients_for_stored_and_inline_media(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, mode: str, limit: int,
) -> None:
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    monkeypatch.delenv("VISION_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    headers = {"X-Wx-Openid": A}
    text = "番茄3个，西红柿，鸡蛋，黄瓜，豆腐，虾，猪肉，牛奶"
    png = (ICON_DIR / "tomato.png").read_bytes()
    inline = media_payload("image/png", png)
    for source in ({"media_id": upload_icon(client, A, "tomato")["media_id"]}, inline):
        response = client.post(ANALYZE_PATH, headers=headers, json={**source, "mode": mode, "text": text})
        assert response.status_code == 200
        result = response.json()
        assert result["engine"] == "fallback"
        assert len(result["ingredients"]) == limit
        kind_fields = {"kind": "食材"} if mode == "fridge" else {}
        assert result["ingredients"][0] == {"name": "番茄", "amount": 3, "unit": "个", "confidence": 1.0, **kind_fields}
        assert result["ingredients"][1] == {"name": "鸡蛋", "amount": None, "unit": "个", "confidence": 1.0, **kind_fields}


def test_analyze_photo_returns_ocr_package_quantity_for_stored_media(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VISION_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setattr(photo_vision, "_ocr_extract_lines", lambda _: [("四季宝", 0.96), ("净含量340g", 0.98)])
    image = upload_icon(client, A, "tomato")
    response = client.post(ANALYZE_PATH, headers={"X-Wx-Openid": A}, json={"media_id": image["media_id"]})
    assert response.status_code == 200
    assert response.json() == {
        "engine": "ocr",
        "ingredients": [{"name": "花生酱", "amount": 340, "unit": "克", "confidence": 0.96, "kind": "食材"}],
    }


def test_media_auth_requires_exact_photo_field_not_remark_text(client: TestClient) -> None:
    uploaded = upload_icon(client, A, "carrot")
    code = room(client, B, "create", hostName="乙")["code"]
    room(client, B, "add", code=code, dish={"id": "spoof", "title": "假装引用", "remark": uploaded["ref"]})
    room(client, B, "changeFridge", code=code, added=[{"name": "胡萝卜", "storedDate": DAY, "remark": uploaded["ref"]}])
    assert client.get(f"{MEDIA_PATH}/{uploaded['media_id']}", headers={"X-Wx-Openid": B}).status_code == 404


def test_local_vision_admission_is_shared_and_health_stays_available(client, monkeypatch):
    thumbnail = ANALYZE_PATH + "/recipe-preview"
    packet = media_payload("image/png", (ICON_DIR / "tomato.png").read_bytes())
    headers = {"X-Wx-Openid": A}
    entered = Barrier(5, timeout=10)
    release = Event()

    def slow_preview(data):
        entered.wait()
        assert release.wait(10)
        return {"engine": "preview"}

    monkeypatch.setattr(main.openai_agent, "is_configured", lambda: False)
    monkeypatch.setattr(main, "_VISION_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(main, "preview_recipe", slow_preview)
    monkeypatch.setattr(main, "analyze_food_photo", lambda *args, **kwargs: {"ingredients": []})
    with ThreadPoolExecutor(max_workers=4) as pool:
        requests = [pool.submit(client.post, thumbnail, headers=headers, json=packet) for _ in range(4)]
        try:
            entered.wait()
            monkeypatch.setattr(main, "preview_recipe", lambda _: {"engine": "preview"})
            assert client.get("/health").status_code == 200
            for path in (ANALYZE_PATH, thumbnail, "/api/v1/agent/scan-fridge-batch"):
                rejected = client.post(path, headers=headers, json=packet)
                assert rejected.status_code == 429
                assert rejected.json()["detail"] == "识图请求繁忙，请稍后重试"
        finally:
            release.set()
        assert all(pending.result().status_code == 200 for pending in requests)
    assert client.post(ANALYZE_PATH, headers=headers, json=packet).status_code == 200


def test_recipe_thumbnail_requires_identity_and_does_not_create_media(client, monkeypatch):
    path = ANALYZE_PATH + "/recipe-preview"
    image = Path(__file__).resolve().parents[2] / "miniprogram/assets/dishes/hz0004.jpg"
    packet = media_payload("image/jpeg", image.read_bytes())
    headers = {"X-Wx-Openid": A}
    monkeypatch.setattr(photo_vision, "_vision_llm", lambda *_: pytest.fail("external vision"))
    monkeypatch.setattr(photo_vision, "_cutout_png", lambda *_: pytest.fail("unnecessary cutout"))
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        version = db.execute("PRAGMA data_version").fetchone()
        assert client.post(path, json=packet).status_code == 401
        assert client.post(path, headers=headers, json={**packet, "data_base64": "a" * 76001}).status_code == 422
        result = client.post(path, headers=headers, json=packet)
        assert result.status_code == 200 and result.json()["subject"]["name"] == "农家小炒肉"
        assert "ref" not in result.json()
        assert db.execute("PRAGMA data_version").fetchone() == version


@pytest.mark.parametrize("mode", ["recipe", "fridge"])
def test_collab_reanalysis_never_uses_configured_external_vision(client, monkeypatch, mode):
    monkeypatch.setattr(photo_vision, "_vision_llm", lambda *_: pytest.fail("external vision"))
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    monkeypatch.setattr(photo_vision, "_recognize_package", lambda _: [])
    image = media_payload("image/png", (ICON_DIR / "tomato.png").read_bytes())
    result = client.post(ANALYZE_PATH, headers={"X-Wx-Openid": A}, json={**image, "mode": mode, "text": "番茄"})
    assert result.status_code == 200
    assert result.json()["engine"] != "vision_llm"


def test_batch_fridge_enforces_expected_revision_even_with_initialize_only_and_rejects_oversize_agent_actions(client):
    from app import dining_agent

    headers = {"X-Wx-Openid": A}
    r1 = client.post("/api/v1/collab/room", headers=headers, json={
        "action": "changeFridge",
        "added": [{"name": "番茄", "amount": 2, "unit": "个", "storedDate": "2026-12-26"}],
    })
    assert r1.status_code == 200 and r1.json()["room"]["revision"] == 1
    r2 = client.post("/api/v1/collab/room", headers=headers, json={
        "action": "changeFridge",
        "added": [{"name": "土豆", "amount": 1, "unit": "个", "storedDate": "2026-12-26"}],
    })
    assert r2.status_code == 200 and r2.json()["room"]["revision"] == 2
    # batchFridge must NEVER allow initializeOnly=True to bypass expectedRevision
    stale = client.post("/api/v1/collab/room", headers=headers, json={
        "action": "batchFridge",
        "expectedRevision": 1,
        "initializeOnly": True,
        "removed": ["番茄"],
    })
    assert stale.status_code == 200
    assert stale.json().get("code") == "FRIDGE_CONFLICT"

    # dining_agent rejects >25 removed items and >5 saved recipes rather than silently truncating
    with pytest.raises(ValueError, match="25"):
        dining_agent.apply_agent_action(
            db_path=app.state.store.db_path, openid=A, action_id="act_rem_26",
            action_type="update_fridge",
            payload={"added": [], "removed_names": [f"食材{i}" for i in range(26)]},
        )
    with pytest.raises(ValueError, match="5"):
        dining_agent.apply_agent_action(
            db_path=app.state.store.db_path, openid=A, action_id="act_rec_6",
            action_type="save_recipes",
            payload={"recipes": [{"title": f"菜{i}"} for i in range(6)]},
        )


def test_collab_media_upload_with_analyze_mode_uses_vision_admission(client, monkeypatch):
    from app import main as app_main

    called = []
    orig = app_main._run_local_vision

    async def spy(func, *args, **kwargs):
        called.append(func.__name__)
        return await orig(func, *args, **kwargs)

    monkeypatch.setattr(app_main, "_run_local_vision", spy)
    monkeypatch.setattr(photo_vision, "_vision_llm", lambda *_: pytest.fail("external vision"))
    monkeypatch.setattr(photo_vision, "_find_model", lambda _: None)
    monkeypatch.setattr(photo_vision, "_recognize_package", lambda _: [])
    image = media_payload("image/png", (ICON_DIR / "tomato.png").read_bytes())
    res = client.post(
        "/api/v1/collab/media",
        headers={"X-Wx-Openid": A},
        json={**image, "remove_bg": False, "analyze_mode": "fridge", "analyze_text": "番茄"},
    )
    assert res.status_code == 200
    assert "upload_collab_media" in called
