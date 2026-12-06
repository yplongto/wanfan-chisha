from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas import CookingLogCreate
from app.store import Store

FAVORITES = "/api/v1/favorites"
PRIVATE_RECIPES = "/api/v1/recipes/private"
CLEAR = "/api/v1/profile/data/clear"
TOMATO_EGGS = "oss_fanqiechaodan"
MAPO_TOFU = "oss_mapodoufu"
OWNER = {"x-wx-openid": "favorites-owner"}
OTHER = {"x-wx-openid": "favorites-other"}
PRIVATE_RECIPE = {
    "id": "favorites-private-eggs",
    "name": "私房炒鸡蛋",
    "cuisine": "家常菜",
    "category": "mixed",
    "ingredients": [{"ingredient_id": "egg", "name": "鸡蛋", "category": "肉禽蛋", "amount": 2, "unit": "个"}],
    "steps": [{"step_no": 1, "phase": "active_fry", "instruction": "起锅把蛋炒熟"}],
}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(tmp_path / "favorites.sqlite")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        with TestClient(app, headers=OWNER) as test_client:
            yield test_client


@pytest.fixture
def private_recipe(client: TestClient) -> str:
    response = client.post(PRIVATE_RECIPES, json=PRIVATE_RECIPE)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _save(client: TestClient, recipe_id: str, *, headers: dict[str, str] = OWNER, **payload: str | bool) -> dict:
    response = client.post(f"{FAVORITES}/{recipe_id}", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _list(client: TestClient, *, headers: dict[str, str] = OWNER, **params: str | bool) -> list[dict]:
    response = client.get(FAVORITES, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_new_user_has_empty_favorites(client: TestClient) -> None:
    assert _list(client) == []
    assert _list(client, signature_only=True) == []


def test_save_returns_full_favorite_with_recipe_details(client: TestClient) -> None:
    saved = _save(client, TOMATO_EGGS)
    detail = client.get(f"/api/v1/recipes/{TOMATO_EGGS}")
    assert detail.status_code == 200, detail.text
    fields = ("recipe_id", "name", "cuisine", "catalog_category", "total_minutes", "estimated_dish_cost", "cheapest_platform_name")
    assert saved == {
        **{key: detail.json()[key] for key in fields},
        "is_signature": False, "note": "", "cooked_count": 0,
        "created_at": saved["created_at"], "updated_at": saved["created_at"],
    }
    assert datetime.fromisoformat(saved["created_at"]).tzinfo is not None
    assert _list(client) == [saved]


def test_repeated_save_is_idempotent_and_persisted(client: TestClient) -> None:
    saved = _save(client, TOMATO_EGGS, is_signature=True, note="少放盐")
    assert _save(client, TOMATO_EGGS, is_signature=True, note="少放盐") == saved
    assert _list(client) == [saved]
    with closing(Store(app.state.store.db_path)) as observer:
        rows = observer.list_favorites(OWNER["x-wx-openid"])
        assert len(rows) == 1 and rows[0]["recipe_id"] == TOMATO_EGGS and rows[0]["note"] == "少放盐"


def test_upgrade_pins_signature_ahead_of_newer_favorite(client: TestClient) -> None:
    saved = _save(client, TOMATO_EGGS)
    signature = _save(client, TOMATO_EGGS, is_signature=True, note="我的拿手菜")
    newer = _save(client, MAPO_TOFU)

    assert signature["is_signature"] is True and signature["note"] == "我的拿手菜"
    assert signature["created_at"] == saved["created_at"]
    assert saved["updated_at"] < signature["updated_at"] < newer["updated_at"]
    assert _list(client) == [signature, newer]


@pytest.mark.parametrize("is_signature", [False, True])
def test_most_recent_update_leads_within_each_group(client: TestClient, is_signature: bool) -> None:
    older = _save(client, TOMATO_EGGS, is_signature=is_signature)
    newer = _save(client, MAPO_TOFU, is_signature=is_signature)
    assert _list(client) == [newer, older]

    updated = _save(client, TOMATO_EGGS, is_signature=is_signature, note="出锅加葱")
    assert updated["created_at"] == older["created_at"]
    assert updated["updated_at"] > newer["updated_at"]
    assert _list(client) == [updated, newer]


def test_signature_only_excludes_regular_and_demoted_favorites(client: TestClient) -> None:
    _save(client, TOMATO_EGGS)
    signature = _save(client, MAPO_TOFU, is_signature=True)
    assert _list(client, signature_only=True) == [signature]

    demoted = _save(client, MAPO_TOFU, is_signature=False)
    assert demoted["is_signature"] is False
    assert _list(client, signature_only=True) == []
    assert len(_list(client, signature_only=False)) == 2


def test_remove_favorite_and_return_404_on_retry(client: TestClient) -> None:
    _save(client, TOMATO_EGGS)
    path = f"{FAVORITES}/{TOMATO_EGGS}"
    deleted = client.delete(path)
    assert deleted.status_code == 200 and deleted.json() == {"ok": True}
    assert _list(client) == []
    assert client.delete(path).status_code == 404


def test_cooked_count_counts_distinct_checkins_across_full_history(client: TestClient) -> None:
    def log(recipe_ids: list[str], headers: dict[str, str] = OWNER) -> None:
        response = client.post("/api/v1/logs", headers=headers, json={"dish_names": ["开饭"], "recipe_ids": recipe_ids, "consume_fridge": False})
        assert response.status_code == 200, response.text

    log([TOMATO_EGGS, TOMATO_EGGS, MAPO_TOFU])
    log([TOMATO_EGGS])
    log([TOMATO_EGGS], OTHER)
    unrelated = CookingLogCreate(dish_names=["米饭"], recipe_ids=["unrelated-recipe"], consume_fridge=False)
    for _ in range(201):
        app.state.store.add_cooking_log(OWNER["x-wx-openid"], unrelated)

    assert _save(client, TOMATO_EGGS)["cooked_count"] == 2
    assert _save(client, MAPO_TOFU)["cooked_count"] == 1
    assert _save(client, TOMATO_EGGS, headers=OTHER)["cooked_count"] == 1
    log([TOMATO_EGGS])
    assert {item["recipe_id"]: item["cooked_count"] for item in _list(client)} == {TOMATO_EGGS: 3, MAPO_TOFU: 1}


def test_user_cannot_read_update_or_delete_another_users_favorite(client: TestClient) -> None:
    owner_favorite = _save(client, TOMATO_EGGS, is_signature=True, note="自己的备忘")
    assert _list(client, headers=OTHER) == []
    path = f"{FAVORITES}/{TOMATO_EGGS}"
    assert client.delete(path, headers=OTHER).status_code == 404

    other_favorite = _save(client, TOMATO_EGGS, headers=OTHER, note="另一份备忘")
    assert _list(client, headers=OTHER) == [other_favorite]
    assert _list(client, signature_only=True) == [owner_favorite]
    assert client.delete(path, headers=OTHER).status_code == 200
    assert _list(client) == [owner_favorite]


def test_owner_can_favorite_private_recipe_and_outsider_gets_404(client: TestClient, private_recipe: str) -> None:
    response = client.post(f"{FAVORITES}/{private_recipe}", headers=OTHER, json={})
    assert response.status_code == 404
    saved = _save(client, private_recipe)
    assert saved["name"] == PRIVATE_RECIPE["name"]
    assert _list(client) == [saved]
    assert _list(client, headers=OTHER) == []


def test_shared_menu_does_not_grant_favorite_access_to_others_private_recipe(client: TestClient, private_recipe: str) -> None:
    menus = "/api/v1/menus"
    created = client.post(menus, json={"title": "共享菜单", "recipe_ids": [private_recipe]})
    assert created.status_code == 200, created.text
    menu = created.json()
    joined = client.post(f"{menus}/join", headers=OTHER, json={"invite_code": menu["invite_code"]})
    assert joined.status_code == 200, joined.text
    params = {"menu_id": menu["id"]}
    assert client.get(f"/api/v1/recipes/{private_recipe}", headers=OTHER, params=params).status_code == 200
    assert client.post(f"{FAVORITES}/{private_recipe}", headers=OTHER, params=params, json={}).status_code == 404


def test_unknown_recipe_returns_404_without_creating_a_favorite(client: TestClient) -> None:
    response = client.post(f"{FAVORITES}/does-not-exist", json={"is_signature": True})
    assert response.status_code == 404
    assert app.state.store.list_favorites(OWNER["x-wx-openid"]) == []


def test_note_accepts_120_characters_and_rejects_longer_updates(client: TestClient) -> None:
    note = "盐" * 120
    saved = _save(client, TOMATO_EGGS, note=note)
    assert saved["note"] == note
    response = client.post(f"{FAVORITES}/{TOMATO_EGGS}", json={"note": note + "少", "is_signature": True})
    assert response.status_code == 422
    assert _list(client) == [saved]


def test_list_hides_stale_and_inaccessible_recipe_ids(client: TestClient, private_recipe: str) -> None:
    store = app.state.store
    for recipe_id in (private_recipe, "removed-recipe"):
        store.upsert_favorite(OTHER["x-wx-openid"], recipe_id, True, "不可见记录")
    visible = _save(client, TOMATO_EGGS, headers=OTHER)
    assert _list(client, headers=OTHER) == [visible]
    assert _list(client, headers=OTHER, signature_only=True) == []


def test_deleting_private_recipe_removes_favorites_from_storage(client: TestClient, private_recipe: str) -> None:
    _save(client, private_recipe)
    app.state.store.upsert_favorite(OTHER["x-wx-openid"], private_recipe, False, "失效记录")
    path = f"{PRIVATE_RECIPES}/{private_recipe}"
    assert client.delete(path, headers=OTHER).status_code == 404
    assert len(_list(client)) == 1
    assert client.delete(path).status_code == 200
    assert app.state.store.list_favorites(OWNER["x-wx-openid"]) == []
    assert app.state.store.list_favorites(OTHER["x-wx-openid"]) == []
    assert client.post(PRIVATE_RECIPES, json=PRIVATE_RECIPE).status_code == 200
    assert _list(client) == []


def test_deleting_same_id_private_recipe_preserves_public_recipe_favorite(client: TestClient) -> None:
    created = client.post(PRIVATE_RECIPES, json={**PRIVATE_RECIPE, "id": TOMATO_EGGS})
    assert created.status_code == 200, created.text
    saved = _save(client, TOMATO_EGGS, headers=OTHER)
    assert saved["name"] != PRIVATE_RECIPE["name"]
    assert client.delete(f"{PRIVATE_RECIPES}/{TOMATO_EGGS}").status_code == 200
    assert _list(client, headers=OTHER) == [saved]


def test_clear_profile_deletes_and_counts_only_target_users_favorites(client: TestClient, private_recipe: str) -> None:
    _save(client, TOMATO_EGGS)
    _save(client, private_recipe, is_signature=True)
    other = _save(client, TOMATO_EGGS, headers=OTHER)
    response = client.post(CLEAR, json={"confirm": True})

    assert response.status_code == 200, response.text
    assert response.json()["deleted_counts"]["favorites"] == 2
    assert app.state.store.list_favorites(OWNER["x-wx-openid"]) == []
    assert _list(client) == []
    assert _list(client, headers=OTHER) == [other]
    assert client.post(CLEAR, json={"confirm": True}).json()["deleted_counts"]["favorites"] == 0


def test_favorite_prices_match_two_serving_recipe_detail_for_each_city(client: TestClient) -> None:
    _save(client, TOMATO_EGGS)
    costs = []
    for city in ("上海", "广州"):
        favorite, = _list(client, city=city)
        response = client.get(f"/api/v1/recipes/{TOMATO_EGGS}", params={"city": city})
        assert response.status_code == 200, response.text
        detail = response.json()
        assert favorite["estimated_dish_cost"] == detail["estimated_dish_cost"] > 0
        assert favorite["cheapest_platform_name"] == detail["cheapest_platform_name"]
        costs.append(favorite["estimated_dish_cost"])
    assert costs[0] != costs[1]
