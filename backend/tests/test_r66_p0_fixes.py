from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app.engine import get_all_recipes
from app.main import app
from app.schemas import CookingLogCreate, FridgeDeductionItem, FridgeItemCreate
from app.store import Store


LOGS = "/api/v1/logs"
MENUS = "/api/v1/menus"
FRIDGE = "/api/v1/fridge"
OWNER = {"x-wx-openid": "r66-owner"}
MEMBER = {"x-wx-openid": "r66-member"}
OUTSIDER = {"x-wx-openid": "r66-outsider"}
CONFLICT = "库存已被其他成员更新，请刷新核对后再扣减"
RECIPE_ID = "oss_qingjiaorousi"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(tmp_path / "r66.db")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        with TestClient(app, headers=OWNER) as client:
            yield client


def _post(client: TestClient, path: str, payload: dict, headers: dict = OWNER) -> dict:
    response = client.post(path, json=payload, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _shared_menu(client: TestClient, recipe_id: str = RECIPE_ID) -> str:
    menu = _post(client, MENUS, {"title": "共享晚餐", "recipe_ids": [recipe_id]})
    _post(client, f"{MENUS}/join", {"invite_code": menu["invite_code"]}, MEMBER)
    return menu["id"]


def _amounts(client: TestClient, path: str) -> dict[int, float]:
    response = client.get(path)
    assert response.status_code == 200, response.text
    return {item["id"]: item["amount"] for item in response.json()}


@pytest.mark.parametrize("explicit", [False, True], ids=["recipe-driven", "explicit-deductions"])
def test_cooking_log_retry_returns_original_and_deducts_once(client: TestClient, explicit: bool) -> None:
    item = _post(client, FRIDGE, {"name": "带皮五花肉", "amount": 500, "unit": "g"})
    payload = {"dish_names": ["辣椒小炒肉"], "recipe_ids": [RECIPE_ID], "consume_fridge": True, "client_request_id": " retry "}
    if explicit:
        payload["fridge_deductions"] = [{"item_id": item["id"], "expected_amount": 500, "deduct_amount": 200}]

    first = _post(client, LOGS, payload)
    retry = _post(client, LOGS, {**payload, "client_request_id": "retry", "note": "changed on retry"})
    assert retry == first
    assert "fridge_deductions" not in first and "client_request_id" not in first
    assert client.get(LOGS).json()["logs"] == [first]
    assert _amounts(client, FRIDGE) == {item["id"]: 300 if explicit else 320}


def test_concurrent_cooking_log_retry_uses_one_transaction_per_request(tmp_path: Path) -> None:
    db_path = tmp_path / "concurrent-r66.db"
    with closing(Store(db_path)) as first, closing(Store(db_path)) as second:
        item = first.upsert_fridge_item("cook", FridgeItemCreate(name="五花肉", amount=500, unit="g"))
        log = CookingLogCreate(
            dish_names=["晚餐"], client_request_id="simultaneous", consume_fridge=False,
            fridge_deductions=[FridgeDeductionItem(item_id=item.id, deduct_amount=200.125, expected_amount=500)],
        )
        barrier = Barrier(2)

        def write(store: Store) -> int:
            barrier.wait(timeout=5)
            return store.add_cooking_log("cook", log).id

        with ThreadPoolExecutor(max_workers=2) as pool:
            log_ids = list(pool.map(write, [first, second]))
        saved, = first.list_cooking_logs("cook")
        stock, = first.list_fridge_items("cook")
        assert log_ids == [saved.id, saved.id]
        assert stock.amount == 299.88


def test_idempotency_is_user_scoped_and_cleared_with_user_data(client: TestClient) -> None:
    payload = {"dish_names": ["晚餐"], "client_request_id": "same-key"}
    original = _post(client, LOGS, payload)
    other_user = _post(client, LOGS, payload, MEMBER)
    assert original["id"] != other_user["id"]

    cleared = _post(client, "/api/v1/profile/data/clear", {"confirm": True})
    assert cleared["deleted_counts"]["cooking_logs"] == 1
    assert client.get(LOGS).json()["logs"] == []
    assert _post(client, LOGS, payload)["id"] > original["id"]
    assert _post(client, LOGS, payload, MEMBER) == other_user


def test_stale_shared_stock_aborts_all_deductions_and_can_retry(client: TestClient) -> None:
    menu_id = _shared_menu(client)
    fridge = f"{MENUS}/{menu_id}/fridge"
    pork = _post(client, fridge, {"name": "五花肉", "amount": 500, "unit": "g"})
    tofu = _post(client, fridge, {"name": "嫩豆腐", "amount": 100, "unit": "g"})
    updated = _post(client, fridge, {"name": "五花肉", "amount": 100, "unit": "g", "stored_at": pork["stored_at"]}, MEMBER)
    assert updated["id"] == pork["id"] and updated["amount"] == 600

    payload = {"dish_names": ["晚餐"], "menu_id": menu_id, "client_request_id": "stale-stock", "fridge_deductions": [
        {"item_id": tofu["id"], "expected_amount": 100, "deduct_amount": 100},
        {"item_id": pork["id"], "expected_amount": 500, "deduct_amount": 200},
    ]}
    stale = client.post(LOGS, json=payload)
    assert stale.status_code == 409 and stale.json() == {"detail": CONFLICT}
    assert _amounts(client, fridge) == {pork["id"]: 600, tofu["id"]: 100}
    assert client.get(LOGS).json()["logs"] == []

    payload["fridge_deductions"][1]["expected_amount"] = 600
    saved = _post(client, LOGS, payload)
    assert _amounts(client, fridge) == {pork["id"]: 400}
    assert client.get(LOGS).json()["logs"] == [saved]


def test_deductions_cannot_target_stock_outside_selected_fridge(client: TestClient) -> None:
    menu_id = _shared_menu(client)
    fridge = f"{MENUS}/{menu_id}/fridge"
    private = _post(client, FRIDGE, {"name": "五花肉", "amount": 500, "unit": "g"})
    shared = _post(client, fridge, {"name": "五花肉", "amount": 600, "unit": "g"})

    for scope, item_id in ((menu_id, private["id"]), (None, shared["id"]), (menu_id, shared["id"] + 100)):
        payload = {"dish_names": ["晚餐"], "menu_id": scope, "fridge_deductions": [{"item_id": item_id, "deduct_amount": 200}]}
        response = client.post(LOGS, json=payload)
        assert response.status_code == 409 and "食材" in response.json()["detail"]
    assert _amounts(client, fridge) == {shared["id"]: 600}
    assert _amounts(client, FRIDGE) == {private["id"]: 500}
    assert client.get(LOGS).json()["logs"] == []


def test_fridge_patch_with_stale_expected_amount_returns_conflict(client: TestClient) -> None:
    fridge = f"{MENUS}/{_shared_menu(client)}/fridge"
    item = _post(client, fridge, {"name": "五花肉", "amount": 500, "unit": "g"})
    path = f"{fridge}/{item['id']}"
    edited = client.patch(path, headers=MEMBER, json={"amount": 600, "expected_amount": 500})
    assert edited.status_code == 200 and edited.json()["amount"] == 600
    stale = client.patch(path, json={"amount": 0, "expected_amount": 500})
    assert stale.status_code == 409 and stale.json() == {"detail": CONFLICT}
    assert _amounts(client, fridge) == {item["id"]: 600}


def test_shared_private_recipe_deducts_stock_for_menu_member(client: TestClient) -> None:
    seed = next(recipe for recipe in get_all_recipes() if recipe.id == RECIPE_ID)
    recipe_id = "private-r66-menu-recipe"
    _post(client, "/api/v1/recipes/private", {**seed.model_dump(mode="json"), "id": recipe_id, "name": "家传小炒肉"})
    menu_id = _shared_menu(client, recipe_id)
    fridge = f"{MENUS}/{menu_id}/fridge"
    shared = _post(client, fridge, {"name": "带皮五花肉", "amount": 500, "unit": "g"})
    private = _post(client, FRIDGE, {"name": "带皮五花肉", "amount": 500, "unit": "g"}, MEMBER)
    payload = {"dish_names": ["家传小炒肉"], "recipe_ids": [recipe_id], "consume_fridge": True}

    assert client.post(LOGS, headers=OUTSIDER, json={**payload, "menu_id": menu_id}).status_code == 403
    _post(client, LOGS, payload, MEMBER)
    shared_payload = {**payload, "menu_id": menu_id, "client_request_id": "shared-private-dish"}
    saved = _post(client, LOGS, shared_payload, MEMBER)
    assert _amounts(client, fridge) == {shared["id"]: 320}
    assert client.get(FRIDGE, headers=MEMBER).json()[0]["amount"] == private["amount"]

    assert client.delete(f"{MENUS}/{menu_id}/members/{MEMBER['x-wx-openid']}").status_code == 200
    assert _post(client, LOGS, shared_payload, MEMBER) == saved
    assert _amounts(client, fridge) == {shared["id"]: 320}
