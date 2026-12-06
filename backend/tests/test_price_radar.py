from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing
from datetime import datetime
from statistics import median
from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from app import engine
from app.main import app
from app.schemas import PriceObservationCreate, UserPreferences
from app.store import Store


RADAR = "/api/v1/prices/radar"
CALIBRATIONS = "/api/v1/prices/calibrations"
TRENDS = "/api/v1/prices/trends"
OWNER = {"x-wx-openid": "radar-owner"}
OTHER = {"x-wx-openid": "radar-other"}
PORK = {"ingredient_name": "五花肉", "ingredient_id": "pork_belly", "platform_id": "xiaoxiang", "pack_size": 400, "pack_unit": "g"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    with closing(Store(tmp_path / "radar.db")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        with TestClient(app) as test_client:
            yield test_client


def _radar(client, headers=OWNER, **params):
    response = client.get(RADAR, headers=headers, params={"city": "上海", "month": 7, **params})
    assert response.status_code == 200, response.text
    return response.json()


def _calibrate(client, *prices, headers=OWNER, **spec):
    for price in prices:
        response = client.post(CALIBRATIONS, headers=headers, json={**PORK, **spec, "pack_price": price})
        assert response.status_code == 200, response.text
    return response.json()


def _assert_trend(item):
    points = item["trend_points"]
    assert len(points) == 5 and all(math.isfinite(point) and point > 0 for point in points)
    assert (points[0], points[-1]) == (item["reference_high_price"], item["current_pack_price"])
    assert max(points) == item["reference_high_price"]
    assert item["drop_amount"] == round(points[0] - points[-1], 2)
    assert item["drop_percent"] == round(item["drop_amount"] / points[0] * 100)


def test_new_user_gets_seasonal_platform_estimates_and_matching_recipes(client):
    result = _radar(client)
    assert (result["city"], result["month"], result["calibrated_count"]) == ("上海", 7, 0)
    assert "参考价" in result["disclaimer"] and "实时结算页" in result["disclaimer"]
    assert len(result["items"]) == len({item["ingredient_name"] for item in result["items"]}) == 8
    recipes = {recipe.id: recipe for recipe in engine.get_all_recipes()}
    for item in result["items"]:
        assert item["signal_type"] == "seasonal_value" and not item["is_calibrated"]
        assert item["signal_badge"] == "🌿 当季低价风向" and "预估" in item["tip"]
        assert item["pack_label"] and item["unit_price_label"].startswith("约 ¥") and item["unit_price_label"].endswith("/斤")
        assert item["cheapest_platform_id"] in {"xiaoxiang", "dingdong", "hema", "qixian"} and item["cheapest_platform_name"]
        _assert_trend(item)
        assert item["trend_points"] == sorted(item["trend_points"], reverse=True)
        ids, names = item["recommended_recipe_ids"], item["recommended_recipe_names"]
        assert 1 <= len(ids) == len(names) <= 2
        for recipe_id, name in zip(ids, names):
            recipe = recipes[recipe_id]
            assert recipe.name == name
            assert any(engine.ingredient_key(ing.name, ing.ingredient_id) == item["ingredient_name"] for ing in recipe.ingredients)


def test_historical_low_and_measured_drop_precede_seasonal_estimates(client):
    _calibrate(client, 16, 13.5)
    _calibrate(client, 8, 16, 12, ingredient_name="鸡蛋", ingredient_id="egg", pack_size=6, pack_unit="枚", platform_id="dingdong")
    result = _radar(client, month=1)
    low, drop, *seasonal = result["items"]
    assert result["calibrated_count"] == 2 and len(seasonal) == 6
    assert all(item["signal_type"] == "seasonal_value" for item in seasonal)
    assert "五花肉" not in {item["ingredient_name"] for item in seasonal}
    assert (low["ingredient_name"], low["signal_type"], low["signal_badge"]) == ("五花肉", "calibrated_low", "🔥 实测历史低价")
    assert (low["unit_price_label"], low["drop_amount"], low["cheapest_platform_id"]) == ("约 ¥16.88/斤", 2.5, "xiaoxiang")
    assert len(low["recommended_recipe_ids"]) in (1, 2)
    assert (drop["ingredient_name"], drop["signal_type"], drop["signal_badge"]) == ("鸡蛋", "calibrated_drop", "📉 实测降价")
    assert drop["unit_price_label"] == "约 ¥2.00/枚" and drop["trend_points"] == [16, 8, 16, 14, 12]
    for item in (low, drop):
        assert item["is_calibrated"]
        _assert_trend(item)


def test_single_sample_and_price_increase_do_not_create_calibrated_signal(client):
    _calibrate(client, 16, 18)
    _calibrate(client, 3, ingredient_name="番茄", ingredient_id="tomato")
    assert _radar(client)["calibrated_count"] == 0
    assert not any(item["is_calibrated"] for item in _radar(client)["items"])


def test_repeat_historical_low_qualifies_without_a_new_drop(client):
    _calibrate(client, 16, 13.5, 13.5, platform_id="general")
    item, = _radar(client, limit=1)["items"]
    assert item["signal_type"] == "calibrated_low" and item["is_calibrated"]
    assert item["drop_amount"] == 2.5 and item["cheapest_platform_id"] is None and item["cheapest_platform_name"] == ""
    _assert_trend(item)


def test_trend_keeps_exact_saved_price_anchors(client):
    _calibrate(client, 16.005, 13.555)
    item, = _radar(client, limit=1)["items"]
    assert (item["reference_high_price"], item["current_pack_price"]) == (16.005, 13.555)
    _assert_trend(item)


def test_openid_isolation_includes_seasonal_prices(client):
    baseline = _radar(client, headers=OTHER)
    _calibrate(client, 44, 30, ingredient_name="番茄", ingredient_id="tomato")
    _calibrate(client, 1, platform_id="general", ingredient_name="黄瓜", ingredient_id="cucumber")
    owner = _radar(client)
    assert owner["calibrated_count"] == 1 and owner["items"][0]["current_pack_price"] == 30
    owner_cucumber = next(item for item in owner["items"] if item["ingredient_name"] == "黄瓜")
    other_cucumber = next(item for item in baseline["items"] if item["ingredient_name"] == "黄瓜")
    assert owner_cucumber == other_cucumber and not owner_cucumber["is_calibrated"]
    assert _radar(client, headers=OTHER) == baseline
    assert _radar(client) == owner


def test_cached_radar_updates_on_calibration_commit_and_deletion(client):
    before = _radar(client)
    _calibrate(client, 16)
    assert _radar(client) == before
    assert _radar(client) == before
    saved = _calibrate(client, 13.5)
    assert _radar(client)["items"][0]["current_pack_price"] == 13.5
    _calibrate(client, 11)
    assert _radar(client)["items"][0]["trend_points"][-1] == 11
    assert client.delete(f"{CALIBRATIONS}/{saved['id']}", headers=OWNER).status_code == 200
    assert _radar(client) == before


def test_calibration_from_another_connection_invalidates_warm_snapshot(client):
    assert _radar(client)["calibrated_count"] == 0
    with closing(Store(app.state.store.db_path)) as writer:
        writer.upsert_price_observations(OWNER["x-wx-openid"], [PriceObservationCreate(**PORK, pack_price=p) for p in (16, 12)])
    result = _radar(client)
    assert result["calibrated_count"] == 1 and result["items"][0]["current_pack_price"] == 12


def test_recipe_cache_refreshes_with_seed_and_scoped_catalog_changes(client, tmp_path, monkeypatch):
    recipe = next(recipe for recipe in engine.get_all_recipes() if recipe.id == "oss_fanqiechaodan")
    seed_path = tmp_path / "seed.json"
    seed_path.write_text(json.dumps([recipe.model_dump(mode="json")]), encoding="utf-8")
    monkeypatch.setattr(engine, "SEED_PATH", seed_path)
    initial = _radar(client)["items"][0]
    assert initial["recommended_recipe_names"] == [recipe.name]
    renamed = recipe.model_copy(update={"name": "番茄炒蛋新版"})
    seed_path.write_text(json.dumps([renamed.model_dump(mode="json")]), encoding="utf-8")
    assert _radar(client)["items"][0]["recommended_recipe_names"] == [renamed.name]

    private = recipe.model_copy(update={"id": "private-tomato-radar", "name": "私房番茄炒蛋"})
    app.state.store.save_custom_recipe(private, OWNER["x-wx-openid"])
    assert private.id in _radar(client)["items"][0]["recommended_recipe_ids"]
    assert private.id not in _radar(client, headers=OTHER)["items"][0]["recommended_recipe_ids"]
    assert app.state.store.delete_custom_recipe(private.id, OWNER["x-wx-openid"])
    assert _radar(client)["items"][0]["recommended_recipe_ids"] == [recipe.id]


def test_user_exclusions_refresh_and_skip_seasonal_items_without_eligible_recipes(client):
    baseline = _radar(client, limit=16)
    assert "番茄" in {item["ingredient_name"] for item in baseline["items"]}
    app.state.store.save_preferences(OWNER["x-wx-openid"], UserPreferences(excluded_ingredients=["番茄"]))
    result = _radar(client, limit=16)
    assert "番茄" not in {item["ingredient_name"] for item in result["items"]}
    recipes = {recipe.id: recipe for recipe in engine.get_all_recipes()}
    for item in result["items"]:
        assert item["recommended_recipe_ids"]
        assert all(not any("番茄" in ing.name for ing in recipes[rid].ingredients) for rid in item["recommended_recipe_ids"])
    assert result["items"] and _radar(client, limit=16, headers=OTHER) == baseline


@pytest.mark.parametrize(("month", "produce", "season"), [(1, "白萝卜", "冬季"), (4, "韭菜", "春季"), (7, "番茄", "夏季"), (10, "莲藕", "秋季")])
def test_month_selects_season_and_cache_key(client, month, produce, season):
    items = _radar(client, month=month, limit=16)["items"]
    assert len(items) >= 8 and produce in {item["ingredient_name"] for item in items}
    assert all(season in item["tip"] for item in items)
    adjacent = _radar(client, month=month + 1, limit=16)
    assert adjacent["month"] == month + 1 and adjacent["items"] == items


def test_omitted_location_and_month_use_standard_city_and_china_calendar(client):
    before = datetime.now(engine._CHINA_TIME).month
    response = client.get(RADAR, headers=OWNER)
    assert response.status_code == 200
    result = response.json()
    assert result["city"] == "标准城市生活圈" and result["month"] in {before, datetime.now(engine._CHINA_TIME).month}
    assert len(result["items"]) == 8


def test_seasonal_platform_price_depends_on_local_coverage(client):
    shanghai, guangzhou = (_radar(client, city=city, limit=16) for city in ("shanghai", "广州市"))
    assert (shanghai["city"], guangzhou["city"]) == ("上海", "广州")
    tomato_sh, tomato_gz = (next(item for item in result["items"] if item["ingredient_name"] == "番茄") for result in (shanghai, guangzhou))
    assert tomato_sh["cheapest_platform_id"] == "xiaoxiang" and tomato_gz["cheapest_platform_id"] == "pupu"
    assert tomato_sh["current_pack_price"] > tomato_gz["current_pack_price"]
    assert tomato_sh["reference_high_price"] != tomato_gz["reference_high_price"]
    assert _radar(client, city="shanghai", limit=16) == shanghai


def test_radar_limit_caps_distinct_signals_and_displayed_calibrations(client):
    for index in range(17):
        _calibrate(client, 12, 8, ingredient_name=f"测试食材{index}", ingredient_id=None)
    single = _radar(client, limit=1)
    maximum = _radar(client, limit=16)
    assert single["calibrated_count"] == len(single["items"]) == 1
    assert maximum["calibrated_count"] == len(maximum["items"]) == 16
    assert maximum["items"][:1] == single["items"]


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 17}, {"month": 0}, {"month": 13}])
def test_invalid_query_parameters_return_422(client, params):
    response = client.get(RADAR, headers=OWNER, params=params)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", next(iter(params))]


def test_legacy_non_finite_prices_are_filtered_or_ignored(client):
    good = _calibrate(client, 16, 12)
    bad_current = _calibrate(client, 14, 11, ingredient_name="鸡蛋", ingredient_id="egg")
    bad_previous = _calibrate(client, 2, 4, ingredient_name="黄瓜", ingredient_id="cucumber")
    with closing(sqlite3.connect(app.state.store.db_path)) as conn, conn:
        conn.execute("UPDATE price_observations SET max_pack_price = ? WHERE id = ?", (math.inf, good["id"]))
        conn.execute("UPDATE price_observations SET pack_price = ? WHERE id = ?", (-math.inf, bad_current["id"]))
        conn.execute("UPDATE price_observations SET prev_pack_price = ? WHERE id = ?", (math.inf, bad_previous["id"]))
    result = _radar(client)
    json.dumps(result, allow_nan=False)
    assert result["calibrated_count"] == 1
    assert result["items"][0]["ingredient_name"] == "五花肉" and result["items"][0]["reference_high_price"] == 16
    for item in result["items"]:
        _assert_trend(item)


def test_warm_get_under_25ms_and_response_mutations_do_not_leak(client, monkeypatch):
    _calibrate(client, 16, 12)
    before = _radar(client)
    store = app.state.store
    borrowed = engine.build_price_radar("上海", OWNER["x-wx-openid"], store, month=7)
    borrowed.items[0].trend_points.clear()
    borrowed.items.clear()

    def fail_if_recomputed(*args, **kwargs):
        pytest.fail("warm radar unexpectedly loaded price observations")

    monkeypatch.setattr(store, "list_price_observations", fail_if_recomputed)
    timings = []
    for _ in range(15):
        started = perf_counter()
        warm = _radar(client)
        timings.append((perf_counter() - started) * 1000)
        assert warm == before
    p50 = median(timings)
    assert p50 < 25, f"warm radar p50 {p50:.2f} ms"


def test_existing_trends_endpoint_keeps_observation_contract(client):
    _calibrate(client, 16)
    observed = _calibrate(client, 11)
    _radar(client)
    trends = client.get(TRENDS, headers=OWNER, params={"limit": 1})
    assert trends.status_code == 200 and trends.json() == [observed]
    assert client.get(TRENDS, headers=OTHER).json() == []
