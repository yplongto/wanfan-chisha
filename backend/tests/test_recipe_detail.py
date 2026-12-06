from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import engine
from app.main import app
from app.store import Store

RECIPES = "/api/v1/recipes"
FRIDGE = "/api/v1/fridge"
MENUS = "/api/v1/menus"
TOMATO_EGGS = f"{RECIPES}/oss_fanqiechaodan"
OWNER = {"x-wx-openid": "recipe-detail-owner"}
MEMBER = {"x-wx-openid": "recipe-detail-member"}
OUTSIDER = {"x-wx-openid": "recipe-detail-outsider"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(tmp_path / "recipe_detail.sqlite")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        with TestClient(app, headers=OWNER) as test_client:
            yield test_client


@pytest.fixture
def private_recipe(client: TestClient) -> dict:
    response = client.post(f"{RECIPES}/private", json={
        "id": "private_recipe_detail_test",
        "name": "私房番茄炒鸡蛋",
        "cuisine": "家常菜",
        "category": "mixed",
        "ingredients": [{"ingredient_id": "egg", "name": "鸡蛋", "category": "肉禽蛋", "amount": 2, "unit": "个"}],
        "steps": [{"step_no": 1, "phase": "active_fry", "instruction": "起锅把蛋炒熟"}],
    })
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def shared_menu(client: TestClient, private_recipe: dict) -> dict:
    response = client.post(MENUS, json={"title": "详情测试共享菜单", "recipe_ids": [private_recipe["id"]]})
    assert response.status_code == 200, response.text
    menu = response.json()
    joined = client.post(f"{MENUS}/join", json={"invite_code": menu["invite_code"]}, headers=MEMBER)
    assert joined.status_code == 200, joined.text
    return menu


def _detail(client: TestClient, **params: str | int) -> dict:
    response = client.get(TOMATO_EGGS, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _ingredients(detail: dict) -> dict[str, dict]:
    return {ingredient["ingredient_id"]: ingredient for ingredient in detail["scaled_ingredients"]}


def test_scales_seasoning_and_warns_when_frying_for_six(client: TestClient) -> None:
    two = _detail(client)
    six = _detail(client, servings=6)
    two_salt = _ingredients(two)["salt"]["scaled_amount"]
    six_salt = _ingredients(six)["salt"]["scaled_amount"]

    assert two["servings"] == two["base_servings"] == six["base_servings"] == 2
    assert six["servings"] == 6 and two_salt < six_salt < 3 * two_salt
    assert two["wok_warning"] is None
    assert "分两锅" in six["wok_warning"]
    assert six["estimated_protein_grams"] > two["estimated_protein_grams"] > 0
    assert two["calories_per_serving"] == six["calories_per_serving"] == 245


def test_matches_personal_stock_and_accounts_for_partial_coverage(client: TestClient) -> None:
    empty = _detail(client, servings=2)
    assert empty["fridge_matched_names"] == [] and empty["fridge_coverage_ratio"] == 0

    tomato = client.post(FRIDGE, json={"name": "西红柿", "amount": 2, "unit": "个"})
    assert tomato.status_code == 200, tomato.text
    two = _detail(client, servings=2)
    six = _detail(client, servings=6)
    assert two["fridge_matched_names"] == six["fridge_matched_names"] == ["沙瓤番茄"]
    assert _ingredients(two)["tomato"]["in_fridge"] is True
    assert _ingredients(two)["egg"]["in_fridge"] is False
    assert 0 < six["fridge_coverage_ratio"] < two["fridge_coverage_ratio"] < 1
    assert 0 < two["estimated_dish_cost"] < empty["estimated_dish_cost"]

    outsider = client.get(TOMATO_EGGS, headers=OUTSIDER)
    assert outsider.status_code == 200, outsider.text
    assert outsider.json()["fridge_matched_names"] == []


def test_uses_shared_fridge_instead_of_personal_stock(client: TestClient, shared_menu: dict) -> None:
    assert client.post(FRIDGE, json={"name": "鸡蛋", "amount": 3, "unit": "个"}, headers=MEMBER).status_code == 200
    params = {"menu_id": shared_menu["id"]}
    stocked = client.post(FRIDGE, json={"name": "番茄", "amount": 320, "unit": "g"}, params=params)
    assert stocked.status_code == 200, stocked.text

    personal = client.get(TOMATO_EGGS, headers=MEMBER)
    shared = client.get(TOMATO_EGGS, headers=MEMBER, params=params)
    assert personal.status_code == shared.status_code == 200
    assert personal.json()["fridge_matched_names"] == ["鲜鸡蛋"]
    assert shared.json()["fridge_matched_names"] == ["沙瓤番茄"]
    assert 0 < shared.json()["fridge_coverage_ratio"] < 1


def test_returns_full_steps_and_reuses_community_scores(client: TestClient) -> None:
    detail = _detail(client)
    response = client.get(RECIPES, params={"q": "国民番茄炒蛋"})
    assert response.status_code == 200, response.text
    catalog_recipe = next(recipe for recipe in response.json() if recipe["id"] == detail["recipe_id"])

    assert detail["steps"] == catalog_recipe["steps"]
    assert len(detail["steps"]) == 2 and detail["steps"][1]["timer_seconds"] == 180
    assert detail["total_minutes"] == 7
    assert detail["taste_score"] == catalog_recipe["taste_score"]
    assert detail["difficulty_label"] == "极简"
    assert detail["source_type"] == "oss" and detail["lunchbox_friendly"] is True
    assert detail["catalog_category"] and detail["tips"] and detail["dietary_tags"]
    ratings = detail["platform_ratings"]
    assert [rating["platform"] for rating in ratings] == ["小红书", "大众点评", "下厨房"]
    assert ratings == [
        {"platform": rating["source_name"], "score": rating["score"], "badge": rating["highlight_tag"], "reason": rating["heat_label"]}
        for rating in catalog_recipe["social_ratings"]
        if rating["source"] in {"xiaohongshu", "dianping", "xiachufang"}
    ]


def test_uses_same_city_reference_prices_including_next_day_pickup(client: TestClient) -> None:
    costs = []
    for city in ("上海", "广州"):
        detail = _detail(client, city=city)
        response = client.post(f"{TOMATO_EGGS}/compare", json={"city": city})
        assert response.status_code == 200, response.text
        quotes = response.json()["platform_quotes"]
        assert len(quotes) == 6
        cheapest = min(
            (quote for quote in quotes if quote["is_covered_in_city"]),
            key=lambda quote: quote["estimated_payable_total"],
        )
        assert cheapest["fulfillment_mode"] == "next_day_pickup"
        assert detail["cheapest_platform_name"] == cheapest["platform_name"]
        assert detail["estimated_dish_cost"] == pytest.approx(cheapest["estimated_payable_total"])
        costs.append(detail["estimated_dish_cost"])
    assert costs[0] != costs[1]


def test_returns_seasonal_tag_for_current_season(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    summer = engine._season_for_month(7)
    monkeypatch.setattr(engine, "_season_for_month", lambda: summer)
    assert _detail(client)["seasonal_tag"] == "夏季清爽应季"


def test_owner_can_view_private_recipe(client: TestClient, private_recipe: dict) -> None:
    response = client.get(f"{RECIPES}/{private_recipe['id']}")
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["recipe_id"] == private_recipe["id"]
    assert detail["source_type"] == "private" and detail["source_label"] == "私房菜"
    assert detail["steps"] == private_recipe["steps"]


def test_outsider_cannot_view_private_recipe_without_menu(client: TestClient, private_recipe: dict) -> None:
    response = client.get(f"{RECIPES}/{private_recipe['id']}", headers=OUTSIDER)
    assert response.status_code == 404


def test_member_can_view_linked_private_recipe_only_with_menu(
    client: TestClient, private_recipe: dict, shared_menu: dict,
) -> None:
    path = f"{RECIPES}/{private_recipe['id']}"
    response = client.get(path, headers=MEMBER, params={"menu_id": shared_menu["id"]})
    assert response.status_code == 200, response.text
    assert response.json()["recipe_id"] == private_recipe["id"]
    assert client.get(path, headers=MEMBER).status_code == 404

    unrelated_menu = client.post(MENUS, json={"title": "另一份菜单"}, headers=MEMBER)
    assert unrelated_menu.status_code == 200, unrelated_menu.text
    assert client.get(path, headers=MEMBER, params={"menu_id": unrelated_menu.json()["id"]}).status_code == 404


def test_non_member_is_denied_for_private_and_public_recipes(client: TestClient, private_recipe: dict, shared_menu: dict) -> None:
    for path in (f"{RECIPES}/{private_recipe['id']}", TOMATO_EGGS):
        response = client.get(path, headers=OUTSIDER, params={"menu_id": shared_menu["id"]})
        assert response.status_code == 403 and response.json()["detail"] == "你不是这个菜单的成员"


def test_missing_menu_returns_404(client: TestClient) -> None:
    response = client.get(TOMATO_EGGS, params={"menu_id": "missing-recipe-detail-menu"})
    assert response.status_code == 404 and response.json()["detail"] == "菜单不存在"


def test_best_value_static_route_remains_reachable(client: TestClient) -> None:
    response = client.get(f"{RECIPES}/best-value", params={"limit": 1})
    assert response.status_code == 200 and len(response.json()["items"]) == 1


def test_private_static_route_remains_reachable(client: TestClient, private_recipe: dict) -> None:
    response = client.get(f"{RECIPES}/private")
    assert response.status_code == 200 and [recipe["id"] for recipe in response.json()] == [private_recipe["id"]]


@pytest.mark.parametrize("servings", [0, 9, "1.5"])
def test_invalid_servings_return_422(client: TestClient, servings: str | int) -> None:
    response = client.get(TOMATO_EGGS, params={"servings": servings})
    assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["query", "servings"]


@pytest.mark.parametrize("servings", [1, 8])
def test_servings_accept_both_bounds(client: TestClient, servings: int) -> None:
    assert _detail(client, servings=servings)["servings"] == servings


def test_unknown_recipe_returns_404(client: TestClient) -> None:
    response = client.get(f"{RECIPES}/missing-recipe-detail-test")
    assert response.status_code == 404 and response.json()["detail"] == "未找到该菜谱"
