from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import Store


@contextmanager
def accounts(db_path: Path) -> Iterator[tuple[TestClient, TestClient]]:
    with closing(Store(db_path)) as store, pytest.MonkeyPatch.context() as patch:
        patch.setenv("DB_PATH", str(db_path))
        patch.setenv("WANFAN_REQUIRE_AUTH", "true")
        patch.delenv("WANFAN_TRUSTED_GATEWAY_TOKEN", raising=False)
        patch.delenv("WANFAN_GATEWAY_SECRET", raising=False)
        patch.setitem(app.state._state, "store", store)
        with (
            TestClient(app, headers={"X-Wx-Openid": "fridge-owner"}) as owner,
            TestClient(app, headers={"X-Wx-Openid": "fridge-guest"}) as guest,
        ):
            yield owner, guest


def call(client: TestClient, action: str, **payload) -> dict:
    response = client.post("/api/v1/collab/room", json={"action": action, **payload})
    assert response.status_code == 200, response.text
    return response.json()


def room(client: TestClient, action: str, **payload):
    result = call(client, action, **payload)
    assert result.keys() == {"room"}, result
    return result["room"]


def test_shared_fridge_survives_reentry_invite_reuse_and_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "collab.sqlite"
    rice = {"name": "米", "amount": 500, "unit": "克", "storedDate": "2026-12-09"}
    eggs = {"name": "鸡蛋", "amount": 4, "unit": "个", "storedDate": "2026-12-10"}
    with accounts(db_path) as (owner, guest):
        private_rice = {**rice, "remark": "煮粥", "photo": "/assets/private-rice.png"}
        owner_stock = room(owner, "getFridge", seed=[private_rice, {"name": "牛奶"}])
        guest_stock = room(guest, "getFridge", seed=[{"name": "豆腐"}])
        assert owner_stock["items"][0] == private_rice
        assert [item["name"] for item in owner_stock["items"]] == ["米", "牛奶"]
        assert [item["name"] for item in guest_stock["items"]] == ["豆腐"]

        created = room(owner, "create", hostName="甲", accountMenu=True, dayMenus={}, fridgeName="家庭冰箱")
        code = created["code"]
        # The mini program copies only dated stock, omitting personal notes and photos.
        assert room(owner, "getFridge", code=code) == {"items": [], "revision": 0}
        initial = room(owner, "changeFridge", code=code, added=[rice], initializeOnly=True)
        assert initial == {"items": [{**rice, "photo": "collab-media://ing_rice"}], "revision": 1}

        preview = room(guest, "preview", code=code)
        assert preview["alreadyMember"] is False and preview["fridgeName"] == "家庭冰箱"
        joined = room(guest, "join", code=code, name="乙")
        assert joined["ownerId"] == created["selfId"]
        assert joined["selfId"] != joined["ownerId"]
        assert joined["members"] == [*created["members"], {"id": joined["selfId"], "name": "乙", "canEdit": True}]
        assert room(guest, "getFridge", code=code) == initial
        shared = room(guest, "changeFridge", code=code, added=[eggs])
        assert shared == {"items": [*initial["items"], {**eggs, "photo": "collab-media://ing_egg"}], "revision": 2}
        assert room(owner, "getFridge", code=code) == shared

        # Switch to personal stock, then reopen the saved menu without joining again.
        assert room(guest, "getFridge") == guest_stock
        assert room(guest, "listMenus") == [{
            "code": code,
            "name": created["name"],
            "owned": False,
            "canEdit": True,
            "accountMenu": True,
            "independent": False,
            "memberCount": 2,
        }]
        assert room(guest, "get", code=code, distinguishDeleted=True) == joined
        assert room(guest, "getFridge", code=code) == shared

    with accounts(db_path) as (owner, guest):
        assert room(owner, "getOwnedMenu") == {**joined, "selfId": created["selfId"]}
        assert room(guest, "getOwnedMenu") is None
        assert room(guest, "getFridge", code=code) == shared
        preview = room(guest, "preview", code=code.lower())
        assert preview["alreadyMember"] is True and preview["memberCount"] == 2
        assert room(guest, "get", code=preview["code"], distinguishDeleted=True) == joined
        assert room(guest, "join", code=code, name="再次加入") == joined
        for client in (owner, guest):
            assert room(client, "getFridge", code=code) == shared

        tomato = {"name": "番茄", "amount": 2, "unit": "个", "storedDate": "2026-12-11"}
        latest = room(owner, "changeFridge", code=code, added=[tomato])
        assert latest == {"items": [*shared["items"], {**tomato, "photo": "collab-media://ing_tomato"}], "revision": 3}
        assert room(guest, "getFridge", code=code) == latest
        assert room(owner, "getFridge") == owner_stock
        assert room(guest, "getFridge") == guest_stock


def test_only_owner_can_initialize_once_even_if_members_empty_the_fridge(tmp_path: Path) -> None:
    with accounts(tmp_path / "collab.sqlite") as (owner, guest):
        code = room(owner, "create", hostName="甲", accountMenu=True, dayMenus={})["code"]
        room(guest, "join", code=code, name="乙")
        rice = {"name": "米", "amount": 500, "unit": "克", "storedDate": "2026-12-09"}
        copy = {"code": code, "added": [rice], "initializeOnly": True}
        denied = call(guest, "changeFridge", **copy)
        assert denied["room"] is None and denied["code"] == "ROOM_FORBIDDEN"
        assert room(owner, "getFridge", code=code) == {"items": [], "revision": 0}
        assert room(owner, "changeFridge", **copy)["revision"] == 1

        changed = room(guest, "changeFridge", code=code, added=[{**rice, "amount": 200}])
        assert changed["items"][0]["amount"] == 200
        assert room(owner, "changeFridge", **copy) == changed
        emptied = room(guest, "changeFridge", code=code, removed="米")
        assert emptied == {"items": [], "revision": 3}
        assert room(owner, "changeFridge", **copy) == emptied
        assert room(guest, "getFridge", code=code) == emptied


def test_shared_fridge_photo_intent_survives_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "collab.sqlite"
    stock = {"name": "鸡蛋", "amount": 4, "unit": "枚", "storedDate": "2026-12-10"}
    first_photo = "collab-media://m_1111111111111111"
    new_photo = "collab-media://m_2222222222222222"
    with accounts(db_path) as (owner, guest):
        code = room(owner, "createMenu", hostName="甲", name="家里")["code"]
        room(guest, "join", code=code, name="乙")
        room(owner, "changeFridge", code=code, added=[{**stock, "photo": first_photo}])
        update = {"originalName": stock["name"], "item": {**stock, "photo": new_photo}}
        room(guest, "changeFridge", code=code, updated=update)

        stock["amount"] = 2
        update["item"] = stock
        assert room(owner, "changeFridge", code=code, updated=update)["items"] == [{**stock, "photo": new_photo}]
        cleared = room(guest, "changeFridge", code=code, updated={**update, "item": {**stock, "photo": ""}})
        assert cleared["items"] == [{**stock, "photo": "collab-media://ing_egg"}]

    with accounts(db_path) as (owner, guest):
        assert room(owner, "get", code=code)["independent"] is True
        assert room(guest, "getFridge", code=code) == cleared
        edited = room(owner, "changeFridge", code=code, updated={**update, "item": {**stock, "amount": 1}})
        assert edited["items"] == [{**cleared["items"][0], "amount": 1}]
        assert room(guest, "getFridge", code=code) == edited


def test_shared_stock_is_scoped_to_room_and_requires_membership(tmp_path: Path) -> None:
    with accounts(tmp_path / "collab.sqlite") as (owner, guest):
        first = room(owner, "createMenu", hostName="甲", name="家里")["code"]
        other = room(guest, "createMenu", hostName="乙", name="宿舍")["code"]
        rice = {"name": "米", "amount": 100, "unit": "克", "storedDate": "2026-12-09"}
        home = room(owner, "changeFridge", code=first, added=[rice])
        dorm = room(guest, "changeFridge", code=other, added=[{**rice, "amount": 300}])
        assert home["items"][0]["amount"] == 100 and dorm["items"][0]["amount"] == 300

        for action, fields in (("getFridge", {}), ("changeFridge", {"removed": "米"})):
            denied = call(guest, action, code=first, **fields)
            assert denied.keys() == {"room", "code", "error"}
            assert denied["room"] is None and denied["code"] == "ROOM_FORBIDDEN" and denied["error"]

        room(guest, "join", code=first, name="乙")
        assert room(guest, "getFridge", code=first) == home
        changed = room(guest, "changeFridge", code=first, added=[{**rice, "amount": 200}])
        assert changed["items"] == [{**home["items"][0], "amount": 200}]
        assert room(owner, "getFridge", code=first) == changed
        assert room(guest, "getFridge", code=other) == dorm
        for client in (owner, guest):
            assert room(client, "getFridge") == {"items": [], "revision": 0}
