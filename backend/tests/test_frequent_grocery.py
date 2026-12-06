from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from app.main import app
from app.schemas import CookingLogCreate
from app.store import Store

FREQUENT = "/api/v1/grocery/frequent-items"
FRIDGE = "/api/v1/fridge"
MENUS = "/api/v1/menus"
OWNER = {"x-wx-openid": "frequent-owner"}
OTHER = {"x-wx-openid": "frequent-other"}
OUTSIDER = {"x-wx-openid": "frequent-outsider"}
TOMATO_EGGS = "oss_fanqiechaodan"
MAPO_TOFU = "oss_mapodoufu"
PORK_BELLY = "oss_hongshaorou"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(tmp_path / "frequent.sqlite")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        with TestClient(app, headers=OWNER) as test_client:
            yield test_client


def _ok(response: Response):
    response.raise_for_status()
    return response.json()


def _frequent(client: TestClient, *, headers: dict[str, str] = OWNER, **params: str | int) -> dict:
    return _ok(client.get(FREQUENT, headers=headers, params={"city": "上海", **params}))


def _items(result: dict) -> dict[str, dict]:
    return {item["ingredient_name"]: item for item in result["items"]}


def _cook(client: TestClient, *recipe_ids: str, headers: dict[str, str] = OWNER) -> None:
    _ok(client.post("/api/v1/logs", headers=headers, json={"dish_names": ["晚饭"], "recipe_ids": recipe_ids, "consume_fridge": False}))


def _save(client: TestClient, recipe_id: str, *, is_signature: bool = False, headers: dict[str, str] = OWNER) -> None:
    _ok(client.post(f"/api/v1/favorites/{recipe_id}", headers=headers, json={"is_signature": is_signature}))


def _calibrate(
    client: TestClient, name: str, *, platform: str = "xiaoxiang", price: float = 2.40, pack_size: int = 250, headers: dict[str, str] = OWNER,
) -> dict:
    return _ok(client.post("/api/v1/prices/calibrations", headers=headers, json={
        "ingredient_name": name, "platform_id": platform, "pack_size": pack_size, "pack_unit": "g", "pack_price": price,
    }))


def _stock(client: TestClient, name: str, amount: float, unit: str, *, days_left: int = 7, menu_id: str | None = None) -> dict:
    return _ok(client.post(FRIDGE, params={"menu_id": menu_id} if menu_id is not None else {}, json={
        "name": name, "amount": amount, "unit": unit, "shelf_life_days": 14, "stored_at": (date.today() - timedelta(days=14 - days_left)).isoformat(),
    }))


@pytest.fixture
def shared_menu(client: TestClient) -> str:
    menu = _ok(client.post(MENUS, json={"title": "常购共享菜单", "recipe_ids": [TOMATO_EGGS]}))
    joined = _ok(client.post(f"{MENUS}/join", headers=OTHER, json={"invite_code": menu["invite_code"]}))
    assert joined["id"] == menu["id"]
    return menu["id"]


def test_new_user_gets_ranked_household_staples(client: TestClient) -> None:
    result = _frequent(client, city=" 上海市 ")
    assert result["personalized"] is False
    assert result["city"] == "上海"
    assert list(_items(result))[:10] == ["鸡蛋", "番茄", "五花肉", "嫩豆腐", "土豆", "生菜", "鸡胸肉", "大白菜", "胡萝卜", "青椒"]
    assert result["restock_count"] == len(result["items"]) == 12
    assert all(item["frequency_count"] == 1 and item["source_hint"] == "中国家庭常购" for item in result["items"])
    assert all(item["restock_badge"] == "🔁 建议补货" and item["search_keyword"] for item in result["items"])
    assert "实时结算页" in result["disclaimer"]


def test_omitted_city_uses_user_preference_and_explicit_city_wins(client: TestClient) -> None:
    assert _ok(client.get(FREQUENT))["city"] == "标准城市生活圈"
    _ok(client.put("/api/v1/preferences", json={"city_name": "广州"}))
    implicit = _ok(client.get(FREQUENT))
    assert implicit == _frequent(client, city="广州")
    assert _frequent(client)["city"] == "上海"
    assert _ok(client.get(FREQUENT, headers=OTHER))["city"] == "标准城市生活圈"


def test_cooking_counts_distinct_recipe_checkins_and_excludes_seasonings(client: TestClient) -> None:
    _cook(client, TOMATO_EGGS, TOMATO_EGGS)
    _cook(client, TOMATO_EGGS)
    _cook(client, TOMATO_EGGS)
    _cook(client, MAPO_TOFU)
    result = _frequent(client)
    items = _items(result)
    assert result["personalized"] is True
    assert set(items) == {"番茄", "鸡蛋", "嫩豆腐"}
    assert list(items)[-1] == "嫩豆腐"
    assert items["鸡蛋"]["frequency_count"] == items["番茄"]["frequency_count"] == 3
    assert items["番茄"]["source_hint"] == "做过 3 次用到"
    assert items["嫩豆腐"]["frequency_count"] == 1


def test_reads_cooking_history_beyond_recent_pagination(client: TestClient) -> None:
    _cook(client, PORK_BELLY)
    newer = CookingLogCreate(dish_names=["晚饭"], recipe_ids=[MAPO_TOFU], consume_fridge=False)
    for _ in range(55):
        app.state.store.add_cooking_log(OWNER["x-wx-openid"], newer)
    assert {name: item["frequency_count"] for name, item in _items(_frequent(client)).items()} == {"嫩豆腐": 55, "五花肉": 1}


def test_unknown_recipe_logs_leave_fallback_available(client: TestClient) -> None:
    _cook(client, "deleted_recipe_id")
    _cook(client)
    assert _frequent(client)["personalized"] is False


def test_regular_favorite_uses_core_only_and_disappears_after_removal(client: TestClient) -> None:
    _save(client, PORK_BELLY)
    result = _frequent(client)
    assert result["personalized"] is True
    assert list(_items(result)) == ["五花肉"]
    assert result["items"][0]["source_hint"] == "收藏菜谱主材"
    _ok(client.delete(f"/api/v1/favorites/{PORK_BELLY}"))
    assert _frequent(client)["personalized"] is False


def test_signature_rank_bonus_does_not_inflate_frequency(client: TestClient) -> None:
    _cook(client, TOMATO_EGGS)
    _cook(client, TOMATO_EGGS)
    _save(client, MAPO_TOFU, is_signature=True)
    ranked = _frequent(client)["items"]
    assert ranked[0]["ingredient_name"] == "嫩豆腐"
    assert ranked[0]["frequency_count"] == 1
    assert ranked[0]["source_hint"] == "拿手菜高频主材"
    _save(client, MAPO_TOFU)
    assert _frequent(client)["items"][-1]["ingredient_name"] == "嫩豆腐"


def test_combines_cooking_favorite_and_calibration_signals_per_ingredient(client: TestClient) -> None:
    _cook(client, TOMATO_EGGS)
    _save(client, TOMATO_EGGS, is_signature=True)
    _calibrate(client, " 西红柿 ")
    items = _items(_frequent(client))
    assert list(items)[0] == "番茄"
    assert items["番茄"]["frequency_count"] == 3
    assert items["番茄"]["source_hint"] == "做过 1 次用到 · 拿手菜高频主材 · 常购校价"
    assert items["鸡蛋"]["frequency_count"] == 2


def test_recalibrations_and_aliases_increment_one_items_frequency(client: TestClient) -> None:
    _calibrate(client, "西红柿")
    _calibrate(client, "沙瓤番茄", price=1.60)
    _calibrate(client, "番茄", platform="dingdong")
    result = _frequent(client)
    assert result["personalized"] and list(_items(result)) == ["番茄"]
    assert result["items"][0]["frequency_count"] == 3
    assert result["items"][0]["source_hint"] == "常购校价"
    assert result["items"][0]["estimated_pack_price"] == 1.60


def test_calibration_for_product_absent_from_recipe_catalog(client: TestClient) -> None:
    _calibrate(client, "野生蓝莓", pack_size=125, price=7.50)
    result = _frequent(client)
    assert result["personalized"] and list(_items(result)) == ["野生蓝莓"]
    item = result["items"][0]
    assert (item["pack_label"], item["estimated_pack_price"], item["unit_price_label"]) == ("125g/袋", 7.50, "约 ¥30.00/斤")
    assert item["cheapest_platform_id"] == "xiaoxiang"


def test_missing_stock_moves_to_stocked_and_back_after_delete(client: TestClient) -> None:
    _cook(client, TOMATO_EGGS)
    before = _items(_frequent(client))["番茄"]
    assert (before["restock_priority"], before["in_fridge_now"], before["fridge_quantity_hint"]) == ("restock_now", False, "")
    stock = _stock(client, "西红柿", 500, "g")
    result = _frequent(client)
    stocked = _items(result)["番茄"]
    assert list(_items(result)) == ["鸡蛋", "番茄"] and result["restock_count"] == 1
    assert (stocked["restock_priority"], stocked["in_fridge_now"], stocked["fridge_quantity_hint"]) == ("stocked", True, "500g")
    assert stocked["estimated_pack_price"] == before["estimated_pack_price"]
    _ok(client.delete(f"{FRIDGE}/{stock['id']}"))
    assert _items(_frequent(client))["番茄"] == before


@pytest.mark.parametrize(("amount", "unit", "priority"), [
    (1, "颗", "running_low"), (2, "颗", "stocked"), (0.2, "kg", "running_low"),
    (0.5, "斤", "stocked"),
])
def test_low_quantity_converts_mass_and_count_to_half_pack(client: TestClient, amount: float, unit: str, priority: str) -> None:
    _stock(client, "番茄", amount, unit)
    item = _items(_frequent(client))["番茄"]
    assert item["restock_priority"] == priority
    assert item["in_fridge_now"] and item["fridge_quantity_hint"]


def test_default_pack_container_can_supply_fresh_stock(client: TestClient) -> None:
    _stock(client, "青椒", 1, "份")
    pepper = _items(_frequent(client))["青椒"]
    assert pepper["restock_priority"] == "stocked" and pepper["fridge_quantity_hint"] == "1份"


@pytest.mark.parametrize("days_left", [0, 1, 3])
def test_full_pack_counts_as_low_when_near_expiry(client: TestClient, days_left: int) -> None:
    _stock(client, "鸡蛋", 12, "个", days_left=days_left)
    result = _frequent(client)
    egg = _items(result)["鸡蛋"]
    assert egg["in_fridge_now"] is True and egg["restock_priority"] == "running_low"
    assert "临期" in egg["restock_badge"]
    assert result["restock_count"] == len(result["items"])


def test_expired_batches_do_not_count_as_available(client: TestClient) -> None:
    _stock(client, "鸡蛋", 12, "个", days_left=-1)
    egg = _items(_frequent(client))["鸡蛋"]
    assert egg["restock_priority"] == "restock_now"
    assert egg["in_fridge_now"] is False and egg["fridge_quantity_hint"] == ""


def test_fresh_batches_with_aliases_sum_without_expired_quantities(client: TestClient) -> None:
    _stock(client, "西红柿", 120, "g")
    _stock(client, "番茄", 120, "g")
    _stock(client, "沙瓤番茄", 500, "g", days_left=-1)
    tomato = _items(_frequent(client))["番茄"]
    assert tomato["restock_priority"] == "running_low"
    assert tomato["fridge_quantity_hint"] == "240g"
    _stock(client, "西红柿", 10, "g")
    assert _items(_frequent(client))["番茄"]["restock_priority"] == "stocked"


def test_healthy_batch_keeps_stocked_when_another_batch_is_expiring(client: TestClient) -> None:
    _stock(client, "鲜鸡蛋", 6, "个", days_left=1)
    _stock(client, "鸡蛋", 1, "盒", days_left=4)
    egg = _items(_frequent(client))["鸡蛋"]
    assert egg["restock_priority"] == "stocked"
    assert egg["fridge_quantity_hint"] == "6个、1盒"


def test_priority_precedes_history_score_and_limit_counts_returned_items(client: TestClient) -> None:
    _cook(client, TOMATO_EGGS)
    _save(client, TOMATO_EGGS, is_signature=True)
    _save(client, PORK_BELLY)
    _stock(client, "鸡蛋", 1, "个")
    _stock(client, "番茄", 500, "g")
    assert list(_items(_frequent(client))) == ["五花肉", "鸡蛋", "番茄"]
    limited = _frequent(client, limit=2)
    assert list(_items(limited)) == ["五花肉", "鸡蛋"] and limited["restock_count"] == 2


def test_members_share_inventory_but_keep_their_own_history(client: TestClient, shared_menu: str) -> None:
    _cook(client, TOMATO_EGGS)
    _save(client, PORK_BELLY, headers=OTHER)
    _stock(client, "番茄", 500, "g", menu_id=shared_menu)
    _stock(client, "五花肉", 500, "g")
    _stock(client, "五花肉", 80, "g", menu_id=shared_menu)
    owner_items = _items(_frequent(client, menu_id=shared_menu))
    member_items = _items(_frequent(client, headers=OTHER, menu_id=shared_menu))
    assert set(owner_items) == {"鸡蛋", "番茄"} and owner_items["番茄"]["restock_priority"] == "stocked"
    assert set(member_items) == {"五花肉"} and member_items["五花肉"]["restock_priority"] == "running_low"
    assert _items(_frequent(client))["番茄"]["restock_priority"] == "restock_now"
    assert _items(_frequent(client, headers=OTHER))["五花肉"]["restock_priority"] == "restock_now"


def test_shared_default_staples_use_shared_fridge_even_without_history(client: TestClient, shared_menu: str) -> None:
    _stock(client, "鸡蛋", 6, "个", menu_id=shared_menu)
    for headers in (OWNER, OTHER):
        result = _frequent(client, headers=headers, menu_id=shared_menu)
        assert result["personalized"] is False
        assert _items(result)["鸡蛋"]["restock_priority"] == "stocked"


def test_shared_fridge_rejects_nonmember(client: TestClient, shared_menu: str) -> None:
    response = client.get(FREQUENT, headers=OUTSIDER, params={"menu_id": shared_menu})
    assert response.status_code == 403 and response.json()["detail"] == "你不是这个菜单的成员"


def test_missing_menu_returns_404(client: TestClient) -> None:
    response = client.get(FREQUENT, params={"menu_id": "missing-menu-id"})
    assert response.status_code == 404 and response.json()["detail"] == "菜单不存在"


def test_openid_isolates_all_history_stock_and_calibrated_prices(client: TestClient) -> None:
    baseline = _frequent(client, headers=OTHER)
    _cook(client, TOMATO_EGGS)
    _save(client, PORK_BELLY, is_signature=True)
    _calibrate(client, "番茄", price=0.95)
    _stock(client, "鸡蛋", 6, "个")
    owner_items = _items(_frequent(client))
    assert owner_items["鸡蛋"]["in_fridge_now"] and owner_items["番茄"]["estimated_pack_price"] == 0.95
    assert _frequent(client, headers=OTHER) == baseline


def test_shanghai_and_guangzhou_have_different_coverage_and_tomato_prices(client: TestClient) -> None:
    shanghai = _items(_frequent(client, city="上海"))["番茄"]
    guangzhou = _items(_frequent(client, city="广州"))["番茄"]
    assert shanghai["cheapest_platform_id"] == "xiaoxiang"
    assert guangzhou["cheapest_platform_id"] == "pupu"
    assert shanghai["estimated_pack_price"] > guangzhou["estimated_pack_price"] > 0


def test_cheaper_uncovered_and_pickup_platforms_do_not_win(client: TestClient) -> None:
    _calibrate(client, "番茄", platform="pupu", price=0.80)
    _calibrate(client, "番茄", platform="duoduo", price=0.50)
    _calibrate(client, "番茄", platform="dingdong", price=1.70)
    shanghai = _items(_frequent(client))["番茄"]
    guangzhou = _items(_frequent(client, city="广州"))["番茄"]
    assert (shanghai["cheapest_platform_id"], shanghai["estimated_pack_price"]) == ("dingdong", 1.70)
    assert (guangzhou["cheapest_platform_id"], guangzhou["estimated_pack_price"]) == ("pupu", 0.80)


def test_uncovered_city_retains_pack_information_without_a_platform_quote(client: TestClient) -> None:
    _calibrate(client, "番茄", price=1.10)
    result = _frequent(client, city="未收录城市")
    item = result["items"][0]
    assert result["city"] == "未收录城市" and result["personalized"]
    assert item["pack_label"] == "500g/份"
    assert item["cheapest_platform_id"] is None and item["estimated_pack_price"] == 0
    assert item["cheapest_platform_name"] == item["unit_price_label"] == ""


def test_pack_unit_price_matches_winning_retail_pack_and_aisle(client: TestClient) -> None:
    _cook(client, TOMATO_EGGS, MAPO_TOFU)
    _calibrate(client, "番茄", pack_size=250, price=2.40)
    items = _items(_frequent(client))
    assert (items["番茄"]["aisle_id"], items["番茄"]["aisle_label"]) == ("produce", "🥦 蔬菜果蔬")
    assert (items["鸡蛋"]["aisle_id"], items["鸡蛋"]["aisle_label"]) == ("meat_egg", "🥩 肉禽蛋奶")
    assert (items["嫩豆腐"]["aisle_id"], items["嫩豆腐"]["aisle_label"]) == ("tofu_mushroom", "🧈 豆菌菇类")
    assert items["番茄"]["pack_label"] == "250g/份"
    assert items["番茄"]["unit_price_label"] == "约 ¥4.80/斤"
    egg = items["鸡蛋"]
    assert egg["unit_price_label"] == f"约 ¥{egg['estimated_pack_price'] * 500 / (6 * 50):.2f}/斤"


@pytest.mark.parametrize("limit", [-1, 0, 25, "1.5", "bad"])
def test_invalid_limit_returns_422(client: TestClient, limit: int | str) -> None:
    response = client.get(FREQUENT, params={"limit": limit})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "limit"]


@pytest.mark.parametrize(("limit", "length"), [(1, 1), (24, 12)])
def test_limit_boundaries_are_accepted(client: TestClient, limit: int, length: int) -> None:
    result = _frequent(client, limit=limit)
    assert len(result["items"]) == result["restock_count"] == length


def test_applies_limit_when_personalized_candidates_outnumber_it(client: TestClient) -> None:
    observations = [
        {"ingredient_name": f"测试食材{i:02}", "platform_id": "xiaoxiang", "pack_size": 250, "pack_price": 5}
        for i in range(26)
    ]
    response = client.post("/api/v1/prices/calibrate/batch", json={"items": observations})
    response.raise_for_status()
    result = _frequent(client, limit=24)
    assert result["personalized"]
    assert len(result["items"]) == result["restock_count"] == 24
    assert list(_items(result)) == [f"测试食材{i:02}" for i in range(24)]
