from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import Store


_HEADERS = {"x-wx-openid": "round-23-shopper"}
_BATCH_PATH = "/api/v1/prices/calibrate/batch"
_CALIBRATIONS_PATH = "/api/v1/prices/calibrations"
_RECIPE_ID = "oss_fanqiechaodan"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    store = Store(tmp_path / "round-23.db")
    monkeypatch.setenv("DB_PATH", store.db_path)
    monkeypatch.setitem(app.state._state, "store", store)
    monkeypatch.setitem(app.state._state, "llm", None)
    monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
    with TestClient(app) as test_client:
        yield test_client
    store.close()


def _price(name, platform, size, unit, price):
    return {"ingredient_name": name, "platform_id": platform, "pack_size": size, "pack_unit": unit, "pack_price": price}


def _calibrate(client, items):
    response = client.post(_BATCH_PATH, headers=_HEADERS, json={"items": items})
    assert response.status_code == 200, response.text
    assert response.json()["calibrated_count"] == len(items)
    return response.json()["items"]


def _grocery(client, **params):
    response = client.post("/api/v1/grocery", headers=_HEADERS, json={"recipe_ids": [_RECIPE_ID], **params})
    assert response.status_code == 200, response.text
    return response.json()


def _compare(client, **params):
    response = client.post(f"/api/v1/recipes/{_RECIPE_ID}/compare", headers=_HEADERS, json=params)
    assert response.status_code == 200, response.text
    return response.json()


def _quotes(result):
    return {quote["platform_id"]: quote for quote in result["platform_quotes"]}


def _grocery_items(result):
    return {item["ingredient_id"]: item for item in result["items"] + result["pantry_staples_folded"]}


def test_disabled_platforms_recalculate_single_split_items_and_market_benchmark(client):
    prices = {"xiaoxiang": (5, 40), "dingdong": (40, 5), "hema": (30, 30), "pupu": (45, 45), "qixian": (50, 50), "duoduo": (2, 2)}
    _calibrate(client, [
        price for platform, (tomato, egg) in prices.items()
        for price in (_price("番茄", platform, 500, "g", tomato), _price("鸡蛋", platform, 6, "个", egg))
    ])
    baseline = _grocery(client, city="广州")["best_buy_strategy"]
    assert baseline["best_single_platform_id"] == "xiaoxiang"
    assert {leg["platform_id"] for leg in baseline["split_legs"]} == {"xiaoxiang", "dingdong"}

    params = {"city": "广州", "disabled_platforms": ["xiaoxiang", "qixian", "duoduo"], "preferred_platforms": ["xiaoxiang"]}
    result = _grocery(client, **params)
    quotes = _quotes(result)
    assert {pid for pid, quote in quotes.items() if quote["is_disabled"]} == set(params["disabled_platforms"])
    assert quotes["xiaoxiang"]["is_preferred"] and quotes["xiaoxiang"]["estimated_checkout_payable_total"] == 45
    strategy = result["best_buy_strategy"]
    assert strategy["best_single_platform_id"] == "dingdong"
    assert strategy["next_day_platform_id"] is None
    assert strategy["recommended_mode"] == "split_order"
    assert {leg["platform_id"] for leg in strategy["split_legs"]} == {"dingdong", "hema"}
    assert result["wet_market_benchmark"]["best_instant_payable_total"] == strategy["split_total_payable"] == 43.5

    tomato = _grocery_items(result)["tomato"]
    assert tomato["cheapest_platform_id"] == "hema"
    assert tomato["cheapest_platform_name"] == quotes["hema"]["platform_name"]
    assert (tomato["cheapest_pack_price"], tomato["max_pack_price"], tomato["next_day_pack_cost"]) == (30, 45, 0)
    assert tomato["unit_price_per_500g"] == 30
    assert tomato["platform_unit_prices_per_500g"]["xiaoxiang"] == 5

    dish = _compare(client, **params)
    assert dish["cheapest_platform_id"] == "dingdong"
    assert _quotes(dish)["xiaoxiang"]["is_disabled"] and _quotes(dish)["xiaoxiang"]["is_preferred"]


def test_disabling_every_covered_instant_platform_reenables_only_covered_instant_platforms(client):
    baseline = _grocery(client, city="上海")
    instant = {pid for pid, quote in _quotes(baseline).items() if quote["is_covered_in_city"] and quote["fulfillment_mode"] == "instant"}
    disabled = sorted(instant | {"pupu", "duoduo"})
    result = _grocery(client, city="上海", disabled_platforms=disabled)
    quotes = _quotes(result)
    assert instant and "pupu" not in instant
    assert {pid for pid, quote in quotes.items() if quote["is_disabled"]} == {"pupu", "duoduo"}
    strategy = result["best_buy_strategy"]
    assert strategy["best_single_platform_id"] == baseline["best_buy_strategy"]["best_single_platform_id"]
    assert result["wet_market_benchmark"] == baseline["wet_market_benchmark"]
    assert _grocery_items(result)["tomato"]["cheapest_platform_id"] in instant
    dish = _compare(client, city="上海", disabled_platforms=disabled)
    assert dish["cheapest_platform_id"] == strategy["best_single_platform_id"]
    assert all(not _quotes(dish)[pid]["is_disabled"] for pid in instant)


@pytest.mark.parametrize(("dingdong_tomato", "expected_platform"), [(8.5, "dingdong"), (8.51, "xiaoxiang")])
def test_preference_only_changes_single_recommendation_within_fifty_cents(client, dingdong_tomato, expected_platform):
    prices = {"xiaoxiang": (5, 8.5), "dingdong": (dingdong_tomato, 5), "hema": (10, 5), "pupu": (30, 6), "qixian": (30, 5)}
    _calibrate(client, [
        price for platform, (tomato, egg) in prices.items()
        for price in (_price("番茄", platform, 500, "g", tomato), _price("鸡蛋", platform, 6, "个", egg))
    ])
    baseline = _grocery(client, city="广州")
    params = {"city": "广州", "preferred_platforms": ["hema", "dingdong"]}
    result = _grocery(client, **params)
    quotes = _quotes(result)
    assert list(quotes)[:2] == ["hema", "dingdong"]
    assert {pid for pid, quote in quotes.items() if quote["is_preferred"]} == {"hema", "dingdong"}
    assert {pid: quote["estimated_checkout_payable_total"] for pid, quote in quotes.items()} == {
        pid: quote["estimated_checkout_payable_total"] for pid, quote in _quotes(baseline).items()
    }
    strategy = result["best_buy_strategy"]
    assert strategy["recommended_mode"] == "single_platform" and strategy["split_total_payable"] == 16.5
    assert strategy["best_single_platform_id"] == expected_platform
    assert strategy["best_single_payable_total"] == quotes[expected_platform]["estimated_checkout_payable_total"]
    assert strategy["highest_single_payable_total"] == 40
    assert result["wet_market_benchmark"]["best_instant_payable_total"] == 16.5
    dish = _compare(client, **params)
    assert dish["cheapest_platform_id"] == expected_platform
    assert dish["cheapest_checkout_cost"] == strategy["best_single_payable_total"]


def test_unit_price_uses_each_platforms_pack_size_and_measurement_dimension(client):
    _calibrate(client, [
        _price("番茄", "xiaoxiang", 400, "g", 5.44), _price("番茄", "dingdong", 0.5, "kg", 8),
        _price("番茄", "hema", 1, "斤", 9), _price("番茄", "qixian", 250, "克", 4),
        _price("鸡蛋", "xiaoxiang", 6, "个", 9), _price("鸡蛋", "dingdong", 10, "枚", 18),
        _price("生抽", "xiaoxiang", 750, "ml", 6.75), _price("生抽", "dingdong", 1, "L", 12),
    ])
    result = _grocery(client, recipe_ids=[_RECIPE_ID, "oss_hongshaorou"], city="上海", disabled_platforms=["hema", "qixian", "duoduo"])
    items = _grocery_items(result)
    for ingredient, expected, label, prices in (
        ("tomato", 6.8, "约 ¥6.80/斤", {"xiaoxiang": 6.8, "dingdong": 8, "hema": 9, "qixian": 8}),
        ("egg", 1.5, "约 ¥1.50/个", {"xiaoxiang": 1.5, "dingdong": 1.8}),
        ("light_soy", 4.5, "约 ¥4.50/500ml", {"xiaoxiang": 4.5, "dingdong": 6}),
    ):
        item = items[ingredient]
        assert (item["unit_price_per_500g"], item["unit_price_label"]) == (expected, label)
        assert {pid: item["platform_unit_prices_per_500g"][pid] for pid in prices} == prices


def test_grocery_assigns_all_five_aisles_including_folded_pantry_items(client):
    result = _grocery(client, recipe_ids=[_RECIPE_ID, "oss_qingzhengluyu", "oss_fanqiedoufujuntang"])
    items = _grocery_items(result)
    for ingredient, expected in {
        "tomato": ("produce", "🥦 蔬菜果蔬", 1), "scallion": ("produce", "🥦 蔬菜果蔬", 1),
        "egg": ("meat_egg", "🥩 肉禽蛋奶", 2), "sea_bass": ("seafood", "🦐 水产海鲜", 3),
        "soft_tofu": ("tofu_mushroom", "🧈 豆菌菇类", 4), "shimeji_mushroom": ("tofu_mushroom", "🧈 豆菌菇类", 4),
        "salt": ("pantry_other", "🧂 粮油调料", 5),
    }.items():
        item = items[ingredient]
        assert (item["aisle_id"], item["aisle_label"], item["aisle_order"]) == expected


def test_batch_calibration_reuses_single_price_validation_history_and_openid(client):
    tomato = _price("番茄", "dingdong", 500, "g", 13)
    single = client.post(_CALIBRATIONS_PATH, headers=_HEADERS, json=tomato)
    assert single.status_code == 200
    saved = _calibrate(client, [{**tomato, "pack_price": 10}, _price("鸡蛋", "dingdong", 6, "个", 9)])
    assert [item["ingredient_name"] for item in saved] == ["番茄", "鸡蛋"]
    assert (saved[0]["id"], saved[0]["prev_pack_price"], saved[0]["sample_count"]) == (single.json()["id"], 13, 2)
    assert [item["unit_price"] for item in saved] == [0.02, 1.5]
    assert len(client.get(_CALIBRATIONS_PATH, headers=_HEADERS).json()) == 2
    assert client.get(_CALIBRATIONS_PATH, headers={"x-wx-openid": "other-shopper"}).json() == []
    for city in ("上海", "广州"):
        assert _grocery_items(_grocery(client, city=city))["tomato"]["platform_pack_prices"]["dingdong"] == 10


def test_batch_calibration_validates_size_and_items_before_saving(client):
    tomato = _price("番茄", "dingdong", 500, "g", 10)
    for items in ([], [tomato] * 41, [tomato, {**tomato, "pack_size": 0}], [tomato, {**tomato, "platform_id": "unknown"}]):
        assert client.post(_BATCH_PATH, headers=_HEADERS, json={"items": items}).status_code == 422
    assert client.get(_CALIBRATIONS_PATH, headers=_HEADERS).json() == []
    assert len(_calibrate(client, [{**tomato, "ingredient_name": f"食材{i}"} for i in range(40)])) == 40


def test_batch_calibration_isolates_per_item_storage_errors(client, monkeypatch):
    original_upsert = app.state.store.upsert_price_observation

    def upsert(openid, observation):
        if observation.ingredient_name == "坏记录":
            raise sqlite3.IntegrityError("failed price write")
        return original_upsert(openid, observation)

    monkeypatch.setattr(app.state.store, "upsert_price_observation", upsert)
    response = client.post(_BATCH_PATH, headers=_HEADERS, json={"items": [
        _price(name, "dingdong", 500, "g", 10) for name in ("番茄", "坏记录", "土豆")
    ]})
    assert response.status_code == 200
    assert response.json()["calibrated_count"] == 2
    assert [item["ingredient_name"] for item in response.json()["items"]] == ["番茄", "土豆"]
    assert {item["ingredient_name"] for item in client.get(_CALIBRATIONS_PATH, headers=_HEADERS).json()} == {"番茄", "土豆"}
