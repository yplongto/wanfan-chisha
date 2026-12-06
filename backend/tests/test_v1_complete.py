from __future__ import annotations

import json
import math
import re
import runpy
import sqlite3
import sys
import tarfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from threading import Barrier
from time import perf_counter

import httpx
import pytest
from fastapi.testclient import TestClient

from app import collector, engine
from app.engine import SCENE_PRESETS, get_all_recipes, scale_recipe
from app.main import app
from app.pricing import AffiliatePriceAdapter, PackSpec, RetailPackQuote
from app.schemas import (
    GroceryListRequest, IngredientItem, MenuCreateRequest, MenuJoinRequest, MenuUpdateRequest, PriceObservationCreate, PricePlatformId, StepPhase,
)
from app.store import MenuConflictError, Store


_SHOPPING_PLATFORMS = {"xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"}


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_wanfan_v1.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    for env_k in ("LLM_API_KEY", "AGY_POOL_API_KEY", "CODEX_POOL_API_KEY", "DEEPSEEK_API_KEY", "LLM_FAILOVER_CHAIN", "AMAP_WEB_SERVICE_KEY", "AMAP_API_KEY"):
        monkeypatch.delenv(env_k, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")

    # Reset app singleton state cleanly for each test
    if app.state.store is not None:
        app.state.store.close()
    app.state.store = Store(db_file)
    from app.llm import LLMOrchestrator

    app.state.llm = LLMOrchestrator(store=app.state.store)
    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(lambda request: httpx.Response(503)))
    app.state.total_requests = 0
    app.state.error_requests = 0
    app.state.total_latency_ms = 0.0
    return TestClient(app)


def test_price_trends_in_calibration_and_grocery(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.store._utc_now_iso", lambda: "2026-01-01T00:00:00Z")
    headers = {"x-wx-openid": "price-trends-shopper"}
    trends_path = "/api/v1/prices/trends"
    calibration = {"ingredient_name": "五花肉", "ingredient_id": "pork_belly", "pack_size": 400, "pack_unit": "g"}

    def save(price: float, platform: str = "general") -> dict:
        response = client.post("/api/v1/prices/calibrations", headers=headers, json={**calibration, "pack_price": price, "platform_id": platform})
        assert response.status_code == 200
        return response.json()

    def grocery_pork() -> dict:
        response = client.post("/api/v1/grocery", headers=headers, json={"recipe_ids": ["oss_hongshaorou"], "servings": 2})
        assert response.status_code == 200
        return next(item for item in response.json()["items"] if item["ingredient_id"] == "pork_belly")

    first = save(16.0)
    assert (first["prev_pack_price"], first["price_delta"], first["sample_count"]) == (None, None, 1)
    assert (first["min_pack_price"], first["max_pack_price"]) == (16.0, 16.0)
    assert first["is_historical_low"] is False and first["price_trend_label"] == "已校准实价"

    low = save(13.5)
    assert (low["id"], low["sample_count"], low["min_pack_price"], low["max_pack_price"]) == (first["id"], 2, 13.5, 16.0)
    fields = ("prev_pack_price", "price_delta", "is_historical_low", "price_trend_label")
    assert (low["prev_pack_price"], low["price_delta"], low["price_trend_label"]) == (16.0, -2.5, "历史低价 · 降¥2.5")
    assert low["is_historical_low"] is True
    assert client.get(trends_path, headers=headers).json() == [low]
    assert client.get(trends_path, headers={"x-wx-openid": "another-shopper"}).json() == []
    pork = grocery_pork()
    assert pork["price_source"] == "user_calibrated"
    assert {key: pork[key] for key in fields} == {key: low[key] for key in fields}

    save(15.0, "dingdong")
    platform_low = save(11.0, "dingdong")
    assert client.get(trends_path, headers=headers).json() == [platform_low, low]
    assert client.get(trends_path, headers=headers, params={"limit": 1}).json() == [platform_low]
    assert client.get(trends_path, headers=headers, params={"limit": 101}).status_code == 422
    pork = grocery_pork()
    assert pork["cheapest_platform_id"] == "dingdong"
    assert {key: pork[key] for key in fields} == {key: platform_low[key] for key in fields}

    for price, label in ((13.5, "历史低价"), (16.3, "较上次涨¥2.8"), (15.1, "较上次降¥1.2"), (15.1, "价格平稳")):
        observation = save(price)
        assert observation["price_trend_label"] == label
    assert (observation["sample_count"], observation["min_pack_price"], observation["max_pack_price"]) == (6, 13.5, 16.3)


def test_price_observation_migration_preserves_legacy_sample(tmp_path: Path) -> None:
    db_path = tmp_path / "old_prices.db"
    with sqlite3.connect(db_path) as db:
        db.executescript(
            """
            CREATE TABLE price_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT, openid TEXT NOT NULL, ingredient_key TEXT NOT NULL, ingredient_id TEXT,
                ingredient_name TEXT NOT NULL, platform_id TEXT NOT NULL, pack_size REAL NOT NULL, pack_unit TEXT NOT NULL,
                pack_price REAL NOT NULL, unit_price REAL NOT NULL, source TEXT NOT NULL, observed_at TEXT NOT NULL,
                UNIQUE (openid, ingredient_key, platform_id)
            );
            INSERT INTO price_observations VALUES (7, 'legacy-shopper', '五花肉', 'pork_belly', '五花肉', 'general', 400, 'g', 16, 0.04, 'manual', '2026-01-01T00:00:00Z');
            """
        )

    store = Store(db_path)
    try:
        legacy, = store.list_price_observations("legacy-shopper")
        assert (legacy.id, legacy.pack_price, legacy.sample_count, legacy.prev_pack_price) == (7, 16.0, 1, None)
        assert legacy.price_trend_label == "已校准实价" and legacy.is_historical_low is False
        updated = store.upsert_price_observation(
            "legacy-shopper", PriceObservationCreate(ingredient_name="五花肉", ingredient_id="pork_belly", pack_size=400, pack_price=13.5),
        )
        assert (updated.id, updated.sample_count, updated.min_pack_price, updated.max_pack_price) == (7, 2, 13.5, 16.0)
        assert (updated.prev_pack_price, updated.price_delta, updated.is_historical_low) == (16.0, -2.5, True)
    finally:
        store.close()

    reopened = Store(db_path)
    try:
        assert reopened.list_price_observations("legacy-shopper") == [updated]
    finally:
        reopened.close()


def test_cooking_ledger_ranks_badges_and_share_text(client: TestClient) -> None:
    headers = {"x-wx-openid": "savings-cook"}
    ledger_path = "/api/v1/cooking-logs"

    def get_ledger() -> dict:
        response = client.get(ledger_path, headers=headers)
        assert response.status_code == 200
        return response.json()

    initial = get_ledger()
    assert initial["rank_title"] == "精打细算新手" and len(initial["badges"]) == 6
    assert not any(badge["unlocked"] for badge in initial["badges"])

    for name, price in (("五花肉", 13.5), ("番茄", 6.8), ("土豆", 3.0)):
        calibration = {"ingredient_name": name, "pack_size": 400, "pack_price": price}
        assert client.post("/api/v1/prices/calibrations", headers=headers, json=calibration).status_code == 200
        assert client.post("/api/v1/fridge", headers=headers, json={"name": name, "amount": 400, "unit": "g"}).status_code == 200

    log = {"servings": 2, "dish_names": ["番茄炒蛋"], "total_cost": 6, "total_calories": 550, "consume_fridge": False}
    for meals in range(1, 11):
        assert client.post("/api/v1/logs", headers=headers, json=log).status_code == 200
        if meals == 1:
            ledger = get_ledger()
            assert (ledger["estimated_takeout_saved"], ledger["rank_title"]) == (50, "社区省钱达人")
            assert {badge["title"] for badge in ledger["badges"] if badge["unlocked"]} == {"首次开火", "比价猎手", "零浪费管家"}
        if meals == 4:
            ledger = get_ledger()
            assert (ledger["estimated_takeout_saved"], ledger["rank_title"]) == (200, "精明主厨")

    ledger = get_ledger()
    assert (ledger["total_meals"], ledger["estimated_takeout_saved"], ledger["rank_title"]) == (10, 500, "家庭省钱CEO")
    assert (ledger["calibrated_prices_count"], ledger["fridge_items_count"]) == (3, 3)
    assert {badge["title"] for badge in ledger["badges"]} == {"首次开火", "省钱破百", "省钱CEO", "比价猎手", "零浪费管家", "坚持自炊"}
    assert all(badge["unlocked"] and badge["progress_text"] for badge in ledger["badges"])
    assert ledger["share_summary_text"] == "我在「晚饭吃啥」累计开饭 10 次，买菜比价+自炊比外卖立省 ¥500.00，解锁「家庭省钱CEO」段位！"
    assert client.get("/api/v1/logs", headers=headers).json() == ledger
    assert client.get(ledger_path, headers={"x-wx-openid": "another-cook"}).json() == initial


def test_cooking_ledger_counts_logs_beyond_recent_entries(client: TestClient) -> None:
    openid = "long-time-cook"
    with sqlite3.connect(app.state.store.db_path) as db:
        db.executemany(
            "INSERT INTO cooking_logs(openid, payload, created_at) VALUES (?, ?, ?)",
            [(openid, '{"dish_names":["番茄炒蛋"]}', "2026-01-01T00:00:00Z")] * 201,
        )

    ledger = client.get("/api/v1/cooking-logs", headers={"x-wx-openid": openid}).json()
    assert (ledger["total_meals"], len(ledger["logs"]), ledger["estimated_takeout_saved"]) == (201, 200, 201 * 56)


@pytest.fixture()
def savings_report_today(monkeypatch: pytest.MonkeyPatch) -> date:
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 2, 16, 10, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr("app.main.datetime", FixedDateTime, raising=False)
    return date(2026, 12, 3)


def test_savings_report_empty_days_and_openid_isolation(client: TestClient, savings_report_today: date, monkeypatch: pytest.MonkeyPatch) -> None:
    path = "/api/v1/analytics/savings-report"
    monkeypatch.setattr("app.store._utc_now_iso", lambda: "2026-12-02T16:00:00Z")
    other_headers = {"x-wx-openid": "other-savings-cook"}
    log = client.post("/api/v1/logs", headers=other_headers, json={"dish_names": ["蒜蓉生菜"], "total_cost": 8})
    assert log.status_code == 200
    other_report = client.get(path, headers=other_headers).json()
    assert (other_report["weekly_meals"], other_report["weekly_saved"]) == (1, 48.0)
    assert other_report["top_cooked_dishes"] == [{"dish_name": "蒜蓉生菜", "count": 1, "avg_rating": 5.0}]

    response = client.get(path, headers={"x-wx-openid": "empty-savings-cook"})
    assert response.status_code == 200
    report = response.json()
    assert report["days"] == 7
    assert report["fun_headline"] == "完成首顿开饭打卡，自动点亮你的 7 日省钱柱状图！"
    assert report["top_cooked_dishes"] == []
    for key in ("weekly_meals", "weekly_spent", "weekly_saved", "monthly_meals", "monthly_spent", "monthly_saved", "avg_cost_per_meal"):
        assert report[key] == 0
    points = report["daily_points"]
    assert [point["date"] for point in points] == [(savings_report_today - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]
    for point in points:
        assert point["label"]
        assert (point["meals"], point["self_cook_cost"], point["estimated_takeout_cost"], point["saved_amount"]) == (0, 0.0, 0.0, 0.0)


def test_savings_report_aggregates_local_dates_and_ranks_dishes(client: TestClient, savings_report_today: date, monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"x-wx-openid": "savings-report-cook"}
    path = "/api/v1/analytics/savings-report"
    for created_at, dishes, servings, cost, rating in (
        ("2026-12-02T16:00:00Z", ["番茄炒蛋", "手撕包菜", "番茄炒蛋"], 2, 20.0, 5),
        ("2026-12-02T16:05:00", ["番茄炒蛋", "手撕包菜", "排骨汤"], 2, 40.0, 3),
        ("2026-11-26T16:00:00Z", ["番茄炒蛋", "排骨汤", "土豆丝"], 1, 12.5, 4),
        ("2026-11-26T15:59:59Z", ["排骨汤", "清蒸鱼"], 3, 30.0, 4),
        ("2026-11-03T16:00:00Z", ["番茄炒蛋", "清蒸鱼"], 1, 8.0, 5),
        ("2026-11-03T15:59:59Z", ["月报前一天"], 1, 1.0, 5),
        ("2026-12-03T16:00:00Z", ["未来打卡"], 1, 1.0, 5),
    ):
        monkeypatch.setattr("app.store._utc_now_iso", lambda value=created_at: value)
        log = client.post("/api/v1/logs", headers=headers, json={"dish_names": dishes, "servings": servings, "total_cost": cost, "rating": rating})
        assert log.status_code == 200

    response = client.get(path, headers=headers)
    assert response.status_code == 200
    report = response.json()
    assert (report["weekly_meals"], report["weekly_spent"], report["weekly_saved"]) == (3, 72.5, 95.5)
    assert (report["monthly_meals"], report["monthly_spent"], report["monthly_saved"]) == (5, 110.5, 169.5)
    assert report["avg_cost_per_meal"] == 24.17
    assert "自炊 3 顿" in report["fun_headline"] and "¥95.5" in report["fun_headline"]
    assert report["top_cooked_dishes"] == [
        {"dish_name": "番茄炒蛋", "count": 3, "avg_rating": 4.0},
        {"dish_name": "手撕包菜", "count": 2, "avg_rating": 4.0},
        {"dish_name": "排骨汤", "count": 2, "avg_rating": 3.5},
    ]
    points = report["daily_points"]
    assert points[0]["date"] == "2026-11-27" and points[-1]["date"] == savings_report_today.isoformat()
    assert [point["meals"] for point in points] == [1, 0, 0, 0, 0, 0, 2]
    assert (points[-1]["self_cook_cost"], points[-1]["estimated_takeout_cost"], points[-1]["saved_amount"]) == (60.0, 140.0, 80.0)
    assert all(point["saved_amount"] >= 0 for point in points)

    response = client.get(path, headers=headers, params={"days": 30})
    assert response.status_code == 200
    monthly = response.json()
    assert monthly["days"] == 30 and len(monthly["daily_points"]) == 30
    assert monthly["daily_points"][0]["date"] == "2026-11-04"
    assert monthly["daily_points"][-7:] == points
    assert (monthly["weekly_saved"], monthly["monthly_saved"], monthly["avg_cost_per_meal"]) == (95.5, 169.5, 22.1)
    assert monthly["top_cooked_dishes"][0] == {"dish_name": "番茄炒蛋", "count": 4, "avg_rating": 4.25}


def test_savings_report_matches_ledger_beyond_recent_entries(client: TestClient, savings_report_today: date) -> None:
    openid = "high-frequency-savings-cook"
    headers = {"x-wx-openid": openid}
    with sqlite3.connect(app.state.store.db_path) as db:
        db.executemany(
            "INSERT INTO cooking_logs(openid, payload, created_at) VALUES (?, ?, ?)",
            [(openid, '{"dish_names":["番茄炒蛋"],"total_cost":2.25}', f"{savings_report_today}T00:00:00Z")] * 205,
        )

    report = client.get("/api/v1/analytics/savings-report", headers=headers).json()
    ledger = client.get("/api/v1/cooking-logs", headers=headers).json()
    assert report["weekly_meals"] == ledger["total_meals"] == 205
    assert report["weekly_saved"] == ledger["estimated_takeout_saved"] == 11018.75
    assert report["top_cooked_dishes"] == [{"dish_name": "番茄炒蛋", "count": 205, "avg_rating": 5.0}]


@pytest.mark.parametrize("days", [6, 99])
def test_savings_report_rejects_invalid_days(client: TestClient, days: int) -> None:
    response = client.get("/api/v1/analytics/savings-report", params={"days": days})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "days"]


def test_nonlinear_scaling_and_6p_wok_warning(tmp_path: Path) -> None:
    store = Store(tmp_path / "scale.db")
    recipes = {r.id: r for r in get_all_recipes(store)}
    hongshaorou = recipes["oss_hongshaorou"]

    dish_2p = scale_recipe(hongshaorou, servings=2)
    dish_6p = scale_recipe(hongshaorou, servings=6)

    assert dish_2p.wok_warning is None
    assert dish_6p.wok_warning is not None
    assert "6" in dish_6p.wok_warning and "分两锅" in dish_6p.wok_warning

    ing_6p = {i.ingredient_id: i for i in dish_6p.ingredients}
    # Linear (r=3 -> 3**0.92): sublinear vs 3x
    assert ing_6p["pork_belly"].scaled_amount == round(350 * (3.0 ** 0.92), 1)
    assert ing_6p["pork_belly"].scaled_amount < 350 * 3
    # Step (r=3 > 2.5 -> 2.5x)
    assert ing_6p["scallion"].scaled_amount == round(15 * 2.5, 1)
    # Log (r=3 -> 1 + 0.65 * ln(3))
    assert ing_6p["rock_sugar"].scaled_amount == round(22 * (1.0 + 0.65 * math.log(3.0)), 1)
    assert ing_6p["rock_sugar"].scaled_amount < 22 * 2
    # Calories scale cleanly with servings
    assert dish_6p.total_calories == hongshaorou.calories_per_base_serving * 6
    store.close()


def test_all_presets_and_strict_lunchbox_filtering(client: TestClient) -> None:
    res = client.get("/api/v1/presets")
    assert res.status_code == 200
    presets = res.json()
    preset_ids = [p["id"] for p in presets]
    assert preset_ids == [
        "quick_workday",
        "couple_dinner",
        "lunchbox",
        "light_fit",
        "clear_fridge",
        "best_value",
        "solo_quick",
    ]
    assert len(SCENE_PRESETS) == 7
    assert presets[-1] == {
        "id": "solo_quick", "name": "一人食快手", "icon": "🥢", "tagline": "1人份15分钟搞定，不剩菜不浪费",
        "servings": 1, "meat_ratio": 0.5, "max_prep_complexity": 2, "max_cook_complexity": 2,
        "budget_per_meal": 22.0, "lunchbox_only": False, "preferred_flavors": ["快手", "下饭", "高性价比"],
    }

    forbidden_lunchbox_ids = {"oss_suanrongshengcai", "oss_qingzhengluyu", "oss_suanrongfensixia", "oss_zicaidanhuatang"}

    for pid in preset_ids:
        plan_res = client.post("/api/v1/plans/generate", json={"preset_id": pid})
        assert plan_res.status_code == 200
        plan = plan_res.json()
        assert plan["applied_preset"] == pid
        assert len(plan["days"]) == 1
        assert len(plan["days"][0]["dishes"]) >= 2

        if pid == "lunchbox":
            for dish in plan["days"][0]["dishes"]:
                assert dish["lunchbox_friendly"] is True
                assert dish["recipe_id"] not in forbidden_lunchbox_ids
        if pid == "solo_quick":
            assert plan["servings"] == 1
            for dish in plan["days"][0]["dishes"]:
                assert dish["servings"] == 1 and dish["prep_complexity"] <= 2 and dish["cook_complexity"] <= 2
                assert "15分钟快手" in dish["dietary_tags"]

    # Multi-day weekly lunchbox plan & dish swap must also strictly exclude non-lunchbox dishes
    weekly_res = client.post(
        "/api/v1/plans/generate",
        json={"mode": "weekly", "days": 5, "servings": 2, "lunchbox_only": True},
    )
    assert weekly_res.status_code == 200
    weekly = weekly_res.json()
    assert len(weekly["days"]) == 5
    for day in weekly["days"]:
        for dish in day["dishes"]:
            assert dish["lunchbox_friendly"] is True
            assert dish["recipe_id"] not in forbidden_lunchbox_ids

    swap_res = client.post(
        "/api/v1/plans/swap",
        json={
            "current_recipe_id": "oss_shousibaocai",
            "target_category": "veg",
            "lunchbox_only": True,
            "servings": 2,
        },
    )
    assert swap_res.status_code == 200
    swapped = swap_res.json()
    assert swapped["lunchbox_friendly"] is True
    assert swapped["recipe_id"] not in forbidden_lunchbox_ids


def test_fridge_boost_and_grocery_payable_reduction(client: TestClient) -> None:
    plan_res = client.post(
        "/api/v1/plans/generate",
        json={
            "servings": 2,
            "pantry_ingredients": ["番茄", "嫩豆腐"],
        },
    )
    assert plan_res.status_code == 200
    day = plan_res.json()["days"][0]
    chosen_ids = {d["recipe_id"] for d in day["dishes"]}
    assert chosen_ids & {"oss_fanqiedoufujuntang", "oss_fanqiechaodan", "oss_mapodoufu"}
    assert len(day["fridge_hits"]) >= 1

    target_recipes = ["oss_fanqiechaodan", "oss_mapodoufu"]
    g_no_fridge = client.post(
        "/api/v1/grocery",
        json={"recipe_ids": target_recipes, "servings": 2, "pantry_ingredients": []},
    ).json()
    g_with_fridge = client.post(
        "/api/v1/grocery",
        json={"recipe_ids": target_recipes, "servings": 2, "pantry_ingredients": ["番茄", "嫩豆腐"]},
    ).json()

    assert g_no_fridge["saved_by_fridge_amount"] == 0.0
    assert g_with_fridge["saved_by_fridge_amount"] > 0.0
    assert g_with_fridge["estimated_ingredients_total"] < g_no_fridge["estimated_ingredients_total"]

    quotes_before = {q["platform_id"]: q for q in g_no_fridge["platform_quotes"]}
    quotes_after = {q["platform_id"]: q for q in g_with_fridge["platform_quotes"]}
    assert quotes_after.keys() == _SHOPPING_PLATFORMS
    for pid in _SHOPPING_PLATFORMS:
        assert quotes_after[pid]["estimated_payable_total"] < quotes_before[pid]["estimated_payable_total"]


@pytest.mark.parametrize(("theme", "theme_label"), [
    ("budget_challenge", "预算省钱挑战"), ("quick_15m", "15分钟极速开饭"), ("high_protein", "高蛋白轻食局"),
    ("xiaohongshu_hot", "小红书爆款盲盒"), ("fridge_clear", "冰箱清仓盲盒"),
])
def test_blind_box_themes_and_seed_rotation(client: TestClient, theme: str, theme_label: str) -> None:
    path = "/api/v1/plans/blind-box"
    if theme == "fridge_clear":
        assert client.post("/api/v1/fridge", json={"name": "嫩豆腐", "amount": 500, "unit": "g", "shelf_life_days": 1}).status_code == 200
    payload = {"budget": 30, "servings": 2, "theme": theme, "seed": 1}
    response = client.post(path, json=payload)
    assert response.status_code == 200
    box = response.json()
    assert client.post(path, json=payload).json() == box
    next_box = client.post(path, json={**payload, "seed": 2}).json()
    dishes = box["dishes"]
    recipe_ids = [dish["recipe_id"] for dish in dishes]
    assert 2 <= len(set(recipe_ids)) == len(dishes) <= 3
    assert set(recipe_ids) != {dish["recipe_id"] for dish in next_box["dishes"]}
    assert box["theme"] == theme and box["theme_label"] == theme_label
    assert box["budget"] == 30 and box["servings"] == 2 and box["fun_tagline"]
    assert box["cheapest_platform_id"] in _SHOPPING_PLATFORMS and box["cheapest_platform_name"]
    assert box["cheapest_payable_total"] >= 0 and box["savings_vs_highest_platform"] >= 0
    assert box["within_budget"] == (box["cheapest_payable_total"] <= 30)
    assert box["budget_remaining"] == pytest.approx(max(0, 30 - box["cheapest_payable_total"]), abs=0.01)

    grocery = client.post("/api/v1/grocery", json={"recipe_ids": recipe_ids, "servings": 2})
    assert grocery.status_code == 200
    strategy = grocery.json()["best_buy_strategy"]
    assert box["cheapest_platform_id"] == strategy["best_single_platform_id"]
    assert box["cheapest_payable_total"] == strategy["best_single_payable_total"]
    assert box["savings_vs_highest_platform"] == strategy["savings_vs_highest"]
    comparison = box["takeout_comparison"]
    assert comparison == grocery.json()["takeout_comparison"]
    assert comparison["self_cook_cost"] == box["cheapest_payable_total"]
    assert comparison["estimated_takeout_cost"] >= comparison["self_cook_cost"]
    assert comparison["saved_vs_takeout"] == pytest.approx(comparison["estimated_takeout_cost"] - comparison["self_cook_cost"])
    assert 0 <= comparison["saved_pct"] <= 100 and comparison["fun_equivalent"]
    assert comparison["self_cook_calories"] == sum(dish["total_calories"] for dish in dishes)
    assert comparison["estimated_takeout_calories"] == round(comparison["self_cook_calories"] * 1.32)

    if theme == "budget_challenge":
        assert box["within_budget"] and next_box["within_budget"]
    elif theme == "quick_15m":
        assert sum(dish["total_time_minutes"] for dish in dishes) <= 15
    elif theme == "high_protein":
        assert all("高蛋白" in dish["flavor_tags"] for dish in dishes)
    elif theme == "xiaohongshu_hot":
        assert all(next(r["score"] for r in dish["social_ratings"] if r["source"] == "xiaohongshu") >= 90 for dish in dishes)
    else:
        assert any("嫩豆腐" in dish["fridge_matched_items"] for dish in dishes)
        assert any("消耗临期嫩豆腐" in reason for dish in dishes for reason in dish["recommend_reasons"])


def test_blind_box_with_offers_matches_grocery_checkout(client: TestClient) -> None:
    path = "/api/v1/plans/blind-box"
    payload = {"city": "上海", "theme": "quick_15m", "seed": 1}
    offers = {"member_platforms": ["hema"], "platform_coupons": {"hema": 5.0}}

    baseline = client.post(path, json=payload)
    discounted = client.post(path, json={**payload, **offers})
    assert baseline.status_code == discounted.status_code == 200
    box = discounted.json()
    recipe_ids = [dish["recipe_id"] for dish in box["dishes"]]
    assert recipe_ids == [dish["recipe_id"] for dish in baseline.json()["dishes"]]
    grocery_response = client.post("/api/v1/grocery", json={"city": "上海", "recipe_ids": recipe_ids, "servings": box["servings"], **offers})
    assert grocery_response.status_code == 200
    grocery = grocery_response.json()
    strategy = grocery["best_buy_strategy"]
    assert box["cheapest_platform_id"] == strategy["best_single_platform_id"] == "hema"
    assert box["cheapest_payable_total"] == strategy["best_single_payable_total"] < baseline.json()["cheapest_payable_total"]
    assert box["takeout_comparison"] == grocery["takeout_comparison"]


def test_blind_box_tight_budget_and_menu_access(client: TestClient) -> None:
    path = "/api/v1/plans/blind-box"
    response = client.post(path, json={"budget": 10, "servings": 8, "city": "深圳", "seed": 1})
    assert response.status_code == 200
    assert response.json()["within_budget"] is False
    assert response.json()["budget_remaining"] == 0
    assert response.json()["cheapest_payable_total"] > 10
    assert client.post(path, json={"budget": 9}).status_code == 422
    assert client.post(path, json={"theme": "unknown"}).status_code == 422

    created = client.post("/api/v1/menus", json={"title": "盲盒共享冰箱"})
    assert created.status_code == 200
    menu = created.json()
    payload = {"menu_id": menu["id"], "theme": "fridge_clear", "seed": 1}
    fridge_item = {"name": "嫩豆腐", "amount": 500, "unit": "g"}
    assert client.post(f"/api/v1/menus/{menu['id']}/fridge", json=fridge_item).status_code == 200
    shared_box = client.post(path, json=payload).json()
    personal_box = client.post(path, json={"theme": "fridge_clear", "seed": 1}).json()
    assert any("嫩豆腐" in dish["fridge_matched_items"] for dish in shared_box["dishes"])
    assert all(not dish["fridge_matched_items"] for dish in personal_box["dishes"])
    assert client.post(path, json=payload, headers={"x-wx-openid": "outsider"}).status_code == 403


def test_timeline_parallel_orchestration_and_ordering(client: TestClient) -> None:
    tl_res = client.post(
        "/api/v1/timeline",
        json={
            "recipe_ids": ["priv_yumipaigutang", "oss_gongbaojiding", "oss_shousibaocai"],
            "servings": 2,
        },
    )
    assert tl_res.status_code == 200
    tl = tl_res.json()
    assert tl["saved_minutes"] > 0
    assert tl["orchestrated_total_minutes"] < tl["serial_total_minutes"]

    nodes = tl["nodes"]
    # 1. Marinate first (宫保鸡丁 step 1 is_marinate=True -> 提前腌泡)
    assert nodes[0]["phase_label"] == "提前腌泡"
    assert nodes[0]["recipe_id"] == "oss_gongbaojiding"
    # 2. Soup prerequisite prep runs strictly before soup parallel_cook (DAG dependency)
    soup_nodes = [(i, n) for i, n in enumerate(nodes) if n["recipe_id"] == "priv_yumipaigutang"]
    soup_prep_idx = next(i for i, n in soup_nodes if n["phase"] == StepPhase.PREP.value)
    soup_cook_idx = next(i for i, n in soup_nodes if n["phase"] == StepPhase.PARALLEL_COOK.value)
    assert soup_prep_idx < soup_cook_idx
    assert nodes[1]["recipe_id"] == "priv_yumipaigutang"
    assert nodes[soup_cook_idx]["phase"] == StepPhase.PARALLEL_COOK.value
    # 3. Veg active_fry comes strictly before Meat active_fry, and after soup parallel_cook starts
    fry_nodes = [n for n in nodes if n["phase"] == StepPhase.ACTIVE_FRY.value]
    first_fry_idx = next(i for i, n in enumerate(nodes) if n["phase"] == StepPhase.ACTIVE_FRY.value)
    assert soup_cook_idx < first_fry_idx
    veg_idx = next(i for i, n in enumerate(fry_nodes) if n["recipe_id"] == "oss_shousibaocai")
    meat_idx = next(i for i, n in enumerate(fry_nodes) if n["recipe_id"] == "oss_gongbaojiding")
    assert veg_idx < meat_idx

    # Ready-to-cook option reduces total time further
    tl_rtc = client.post(
        "/api/v1/timeline",
        json={
            "recipe_ids": ["priv_yumipaigutang", "oss_gongbaojiding", "oss_shousibaocai"],
            "ready_to_cook_recipe_ids": ["priv_yumipaigutang"],
            "servings": 2,
        },
    ).json()
    assert tl_rtc["orchestrated_total_minutes"] < tl["orchestrated_total_minutes"]


def test_preferences_cooking_logs_and_takeout_savings(client: TestClient) -> None:
    headers = {"x-wx-openid": "wx_user_alpha"}

    put_pref = client.put(
        "/api/v1/preferences",
        headers=headers,
        json={
            "default_servings": 3,
            "meat_ratio": 0.6,
            "max_complexity": 2,
            "budget_per_meal": 75.0,
            "excluded_ingredients": ["香菜"],
            "liked_recipe_ids": ["priv_kelejichi"],
            "pantry_ingredients": ["鸡中翅"],
            "city_factor": 1.18,
            "city_name": "上海生活圈",
        },
    )
    assert put_pref.status_code == 200
    assert put_pref.headers["X-User-OpenID-Mode"] == "cloudrun"

    got_pref = client.get("/api/v1/preferences", headers=headers).json()
    assert got_pref["default_servings"] == 3
    assert got_pref["pantry_ingredients"] == ["鸡中翅"]

    # Meal 1: servings=2, total_cost=20 -> takeout=max(42, 56)=56 -> saved=36.0
    # Meal 2: servings=2, total_cost=40 -> takeout=max(84, 56)=84 -> saved=44.0
    client.post(
        "/api/v1/logs",
        headers=headers,
        json={
            "servings": 2,
            "dish_names": ["国民番茄炒蛋", "干锅风味手撕包菜"],
            "recipe_ids": ["oss_fanqiechaodan", "oss_shousibaocai"],
            "total_cost": 20.0,
            "total_calories": 770,
            "rating": 5,
            "note": "清爽快手",
        },
    )
    client.post(
        "/api/v1/logs",
        headers=headers,
        json={
            "servings": 2,
            "dish_names": ["本帮红烧肉", "蒜蓉蚝油白灼生菜"],
            "recipe_ids": ["oss_hongshaorou", "oss_suanrongshengcai"],
            "total_cost": 40.0,
            "total_calories": 1310,
            "rating": 5,
            "note": "周末解馋",
        },
    )

    summary = client.get("/api/v1/logs", headers=headers).json()
    assert summary["total_meals"] == 2
    assert summary["total_spent"] == 60.0
    assert summary["estimated_takeout_saved"] == 80.0
    assert summary["avg_calories_per_meal"] == 1040

    # Verify location calibration, health, root, and metrics endpoints
    loc = client.get("/api/v1/location/factor?lat=31.23&lng=121.47").json()
    assert loc["city_factor"] == 1.18
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/").status_code == 200
    metrics = client.get("/api/v1/metrics").json()
    assert metrics["cooking_logs_count"] == 2
    assert metrics["recipe_count"] >= 16


def test_real_http_llm_dispatch_and_cache_hit(client: TestClient) -> None:
    captured_requests: list[httpx.Request] = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["Authorization"] == "Bearer sk-live-unit-test"
        req_body = json.loads(request.content.decode("utf-8"))
        assert req_body["model"] == "qwen-plus"
        assert req_body["response_format"] == {"type": "json_object"}
        user_text = req_body["messages"][1]["content"]

        if "问题：" in user_text:
            llm_json = {
                "answer": "加入去皮土豆块同炖10分钟可高效吸收多余盐分。",
                "quick_tips": ["加土豆吸盐", "少许冰糖柔和咸味"],
            }
        else:
            llm_json = {
                "servings": 3,
                "days": 1,
                "mode": "daily",
                "meat_ratio": 0.5,
                "max_prep_complexity": 2,
                "max_cook_complexity": 2,
                "budget_per_meal": 55,
                "lunchbox_only": False,
                "pantry_ingredients": ["番茄", "鸡蛋"],
                "preferred_flavors": ["暖胃", "下饭"],
                "excluded_ingredients": [],
                "chef_message": "通义主厨为您定制三口之家番茄暖胃餐！",
            }

        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-mock-001",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(llm_json, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200},
            },
        )

    app.state.llm.http_transport = httpx.MockTransport(mock_handler)

    cfg_res = client.put(
        "/api/v1/llm/config",
        json={"provider_id": "qwen", "api_key": "sk-live-unit-test"},
    )
    assert cfg_res.status_code == 200
    cfg = cfg_res.json()
    assert cfg["active_provider"] == "qwen"
    assert cfg["fast_model"] == "qwen-plus"
    assert cfg["has_api_key"] is True
    assert cfg["dispatch_mode"] == "live_llm"
    assert len(cfg["available_providers"]) == 9
    assert cfg["available_providers"][0]["provider_id"] == "agy_pool"
    assert cfg["available_providers"][1]["provider_id"] == "codex_pool"

    # 1st call -> real HTTP /chat/completions via MockTransport
    payload = {"prompt": "三口之家晚饭想吃番茄鸡蛋暖胃菜，想用拼多多买菜，35元以内"}
    r1 = client.post("/api/v1/ai/inspire", json=payload).json()
    assert r1["dispatch_mode"] == "live_llm"
    assert r1["parsed_request"]["servings"] == 3
    assert r1["parsed_request"]["budget_per_meal"] == 35
    assert r1["preferred_platform_id"] == "duoduo"
    assert "次日16点" in r1["estimated_best_platform_summary"]
    assert r1["chef_message"].startswith("通义主厨为您定制三口之家番茄暖胃餐！")
    assert r1["estimated_best_platform_summary"] in r1["chef_message"]
    assert len(captured_requests) == 1

    # 2nd identical call -> SQLite llm_cache hit without extra HTTP call
    r2 = client.post("/api/v1/ai/inspire", json=payload).json()
    assert r2["dispatch_mode"] == "cache_hit"
    for key in ("parsed_request", "preferred_platform_id", "preferred_platform_name", "estimated_best_platform_summary", "chef_message"):
        assert r2[key] == r1[key]
    assert len(captured_requests) == 1

    # Live ask_chef call -> increments total_tokens to 400
    ask1 = client.post("/api/v1/ai/ask", json={"question": "炖汤太咸了怎么补救？"}).json()
    assert ask1["dispatch_mode"] == "live_llm"
    assert "土豆" in ask1["answer"]
    assert len(captured_requests) == 2

    stats = client.get("/api/v1/metrics").json()["llm_stats"]
    assert stats["calls_total"] == 3
    assert stats["live_success"] == 2
    assert stats["cache_hits"] == 1
    assert stats["total_tokens"] == 400


def test_smart_fallback_when_api_key_empty(client: TestClient) -> None:
    cfg = client.get("/api/v1/llm/config").json()
    assert cfg["has_api_key"] is False
    assert cfg["dispatch_mode"] == "smart_fallback"

    # 1. Inspire fallback
    ins = client.post(
        "/api/v1/ai/inspire",
        json={"prompt": "老婆生理期没胃口，冰箱有番茄和豆腐，2人食预算45"},
    )
    assert ins.status_code == 200
    ins_data = ins.json()
    assert ins_data["dispatch_mode"] == "smart_fallback"
    parsed = ins_data["parsed_request"]
    assert parsed["servings"] == 2
    assert parsed["budget_per_meal"] == 45.0
    assert "番茄" in parsed["pantry_ingredients"]
    assert "豆腐" in parsed["pantry_ingredients"]
    assert "暖胃" in parsed["preferred_flavors"]
    assert len(ins_data["plan"]["days"][0]["fridge_hits"]) >= 1
    assert "2" in ins_data["chef_message"]
    assert ins_data["preferred_platform_id"] is None and ins_data["preferred_platform_name"] == ""
    recipe_ids = [dish["recipe_id"] for dish in ins_data["plan"]["days"][0]["dishes"]]
    grocery = client.post("/api/v1/grocery", json={"recipe_ids": recipe_ids, "pantry_ingredients": parsed["pantry_ingredients"]}).json()
    strategy = grocery["best_buy_strategy"]
    assert strategy["best_single_platform_name"] in ins_data["estimated_best_platform_summary"]
    assert f"¥{strategy['best_single_payable_total']:.2f}" in ins_data["chef_message"]

    # 2. Fridge creative recipe fallback + save_to_private persistence
    fr = client.post(
        "/api/v1/ai/fridge-recipe",
        json={
            "ingredients": ["虾仁", "鸡蛋", "西兰花"],
            "servings": 3,
            "taste_hint": "减脂鲜美",
            "save_to_private": True,
        },
    )
    assert fr.status_code == 200
    fr_data = fr.json()
    assert fr_data["dispatch_mode"] == "smart_fallback"
    assert fr_data["dish"]["servings"] == 3
    assert fr_data["dish"]["source_type"] == "private"

    all_recipes = client.get("/api/v1/recipes").json()
    assert any(r["id"] == fr_data["dish"]["recipe_id"] for r in all_recipes)

    # 3. Chef Q&A fallback
    ask = client.post(
        "/api/v1/ai/ask",
        json={"question": "红烧肉盐放多了太咸怎么抢救？", "context_dishes": ["本帮红烧肉"]},
    )
    assert ask.status_code == 200
    ask_data = ask.json()
    assert ask_data["dispatch_mode"] == "smart_fallback"
    assert "本帮红烧肉" in ask_data["answer"]
    assert len(ask_data["quick_tips"]) >= 2

    stats = client.get("/api/v1/metrics").json()["llm_stats"]
    assert stats["fallbacks"] == 3


def test_private_recipe_api_and_recent_log_penalty(client: TestClient) -> None:
    new_priv = {
        "id": "priv_waipo_hongshaoji",
        "name": "外婆秘制芋儿烧鸡",
        "cuisine": "川湘菜",
        "category": "meat",
        "base_servings": 2,
        "taste_score": 4.9,
        "prep_complexity": 2,
        "cook_complexity": 2,
        "lunchbox_friendly": True,
        "flavor_tags": ["软糯", "下饭"],
        "calories_per_base_serving": 340,
        "ingredients": [
            {
                "ingredient_id": "taro",
                "name": "荔浦芋头",
                "category": "新鲜蔬菜",
                "amount": 260,
                "unit": "g",
                "scaling_type": "linear",
                "is_optional": False,
                "is_pantry_staple": False,
                "substitutes": ["土豆"],
                "ref_price_per_unit": 0.016,
            }
        ],
        "steps": [
            {
                "step_no": 1,
                "phase": "parallel_cook",
                "instruction": "鸡块炒香加芋头慢炖 20 分钟。",
                "duration_minutes": 20,
                "is_marinate": False,
                "timer_seconds": 1200,
            }
        ],
    }
    created = client.post("/api/v1/recipes/private", json=new_priv)
    assert created.status_code == 200
    assert created.json()["source_type"] == "private"

    searched = client.get("/api/v1/recipes", params={"q": "芋头", "lunchbox_only": True}).json()
    assert any(item["id"] == "priv_waipo_hongshaoji" for item in searched)
    private_only = client.get("/api/v1/recipes", params={"q": "芋头", "lunchbox_only": True, "source_type": "private"}).json()
    assert [item["id"] for item in private_only] == ["priv_waipo_hongshaoji"]


_IMPORT_NOTE = "/api/v1/recipes/import-note"
_PRIVATE_RECIPES = "/api/v1/recipes/private"
_TOMATO_BEEF_NOTE = (
    "【番茄肥牛滑蛋】\n食材：肥牛卷250g、番茄2个、鸡蛋3个、生抽1勺、盐适量\n"
    "步骤：1.番茄切块炒出汁 2.下肥牛煮熟 3.淋入蛋液焖30秒"
)


def test_list_recipes_filters_private_and_imported_notes(client: TestClient) -> None:
    path = "/api/v1/recipes"
    seed = client.get(path, params={"source_type": "oss", "limit": 1}).json()[0]
    manual = {**seed, "id": "priv_source_filter", "name": "筛选测试私房菜"}
    created = client.post(_PRIVATE_RECIPES, json=manual)
    assert created.status_code == 200 and created.json()["source_type"] == "private"
    imported = client.post(_IMPORT_NOTE, json={"text": _TOMATO_BEEF_NOTE})
    assert imported.status_code == 200 and imported.json()["saved"]
    imported_id = imported.json()["recipe"]["id"]

    all_recipes = client.get(path).json()
    for source in ("private", "oss"):
        response = client.get(path, params={"source_type": source})
        assert response.status_code == 200
        assert response.json() == [recipe for recipe in all_recipes if recipe["source_type"] == source]
    private_ids = {recipe["id"] for recipe in client.get(path, params={"source_type": "private"}).json()}
    assert {manual["id"], imported_id} <= private_ids and seed["id"] not in private_ids
    searched = client.get(path, params={"source_type": "private", "q": "筛选测试", "limit": 1})
    assert [recipe["id"] for recipe in searched.json()] == [manual["id"]]
    assert client.get(path, params={"source_type": "unknown"}).status_code == 422


def test_list_recipes_filters_sorts_and_paginates(client: TestClient) -> None:
    path = "/api/v1/recipes"
    for recipe_id, cuisine, minutes, taste, price, seasoning_price in (
        ("boundary", "测试家常菜", 15, 4.1, 2, 100),
        ("fastest", "测试家常菜", 8, 4.7, 9, 0.1),
        ("tastiest", "测试家常菜", 12, 4.9, 4, 0.1),
        ("zero", "测试家常菜", 10, 4.4, 0, 0.1),
        ("slow", "测试家常菜", 15.25, 5, 1, 0.1),
        ("other_cuisine", "另一菜系", 6, 5, 1, 0.1),
    ):
        response = client.post(_PRIVATE_RECIPES, json={
            "id": recipe_id, "name": f"目录筛选测试 {recipe_id}", "cuisine": cuisine, "category": "veg", "taste_score": taste,
            "ingredients": [
                {"ingredient_id": "dry_noodles", "name": "挂面", "category": "厨房常备调料", "amount": 100, "ref_price_per_unit": price / 100},
                {
                    "ingredient_id": "test_salt", "name": "盐", "category": "厨房常备调料",
                    "amount": 1, "ref_price_per_unit": seasoning_price, "is_pantry_staple": True,
                },
            ],
            "steps": [
                {"step_no": 1, "phase": "prep", "instruction": "备料", "duration_minutes": minutes / 2},
                {"step_no": 2, "phase": "parallel_cook", "instruction": "煮面", "duration_minutes": minutes / 2},
            ],
        })
        assert response.status_code == 200

    def recipe_ids(**params: object) -> list[str]:
        response = client.get(path, params={"q": "目录筛选测试", "source_type": "private", **params})
        assert response.status_code == 200
        return [recipe["id"] for recipe in response.json()]

    default_ids = recipe_ids()
    assert set(default_ids) == {"boundary", "fastest", "tastiest", "zero", "slow", "other_cuisine"}
    assert recipe_ids(sort_by="default", offset=2, limit=2) == default_ids[2:4]
    filters = {"max_minutes": 15, "cuisine": " 测试家常菜 "}
    assert recipe_ids(**filters, sort_by="fastest") == ["fastest", "zero", "tastiest", "boundary"]
    assert recipe_ids(**filters, sort_by="tastiest") == ["tastiest", "fastest", "zero", "boundary"]
    assert recipe_ids(**filters, sort_by="cheapest") == ["boundary", "tastiest", "fastest", "zero"]
    assert recipe_ids(**filters, sort_by="fastest", offset=1, limit=2) == ["zero", "tastiest"]
    assert recipe_ids(**filters, sort_by="fastest", offset=2) == ["tastiest", "boundary"]
    assert recipe_ids(**filters, offset=5000) == []


@pytest.mark.parametrize(("name", "value"), [("sort_by", "unknown"), ("max_minutes", 0), ("max_minutes", 241), ("offset", -1), ("offset", 5001)])
def test_list_recipes_rejects_invalid_sort_and_pagination(client: TestClient, name: str, value: str | int) -> None:
    response = client.get("/api/v1/recipes", params={name: value})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", name]


def test_import_recipe_note_private_catalog_and_six_platform_pricing(client: TestClient) -> None:
    response = client.post(_IMPORT_NOTE, json={"text": f"  {_TOMATO_BEEF_NOTE}\n "})
    assert response.status_code == 200
    result = response.json()
    assert result["saved"] and not result["added_to_menu"] and result["dispatch_mode"] == "rule_parser"
    recipe, dish = result["recipe"], result["dish"]
    recipe_id = recipe["id"]
    assert recipe_id.startswith("private_note_") and dish["recipe_id"] == recipe_id
    assert (recipe["name"], recipe["source_type"], recipe["source_label"]) == ("番茄肥牛滑蛋", "private", "小红书笔记导入")
    assert recipe["value_score"] == dish["value_score"] > 0 and dish["estimated_dish_cost"] > 0
    ingredients = {item["ingredient_id"]: item for item in recipe["ingredients"]}
    assert {key: (i["name"], i["amount"], i["unit"], i["category"], i["is_pantry_staple"]) for key, i in ingredients.items()} == {
        "beef_roll": ("肥牛卷", 250, "g", "肉禽蛋", False),
        "tomato": ("番茄", 320, "g", "新鲜蔬菜", False),
        "egg": ("鸡蛋", 3, "个", "肉禽蛋", False),
        "light_soy": ("生抽", 10, "ml", "厨房常备调料", True),
        "salt": ("盐", 2, "g", "厨房常备调料", True),
    }
    assert ingredients["beef_roll"]["substitutes"] and all(item["ref_price_per_unit"] > 0 for item in ingredients.values())
    assert [step["instruction"] for step in recipe["steps"]] == ["番茄切块炒出汁", "下肥牛煮熟", "淋入蛋液焖30秒"]
    assert recipe["steps"][-1]["timer_seconds"] == 30
    assert client.get(_PRIVATE_RECIPES).json() == [recipe]

    preview = client.post(_IMPORT_NOTE, json={"text": _TOMATO_BEEF_NOTE, "servings": 4, "save_to_private": False}).json()
    assert preview["recipe"] == recipe and not preview["saved"] and preview["dish"]["servings"] == 4
    assert preview["dish"]["ingredients"][0]["scaled_amount"] > 250
    calibration = {"ingredient_name": "肥牛卷", "platform_id": "hema", "pack_size": 250, "pack_unit": "g", "pack_price": 19.9}
    assert client.post("/api/v1/prices/calibrations", json=calibration).status_code == 200
    response = client.post("/api/v1/grocery", json={"recipe_ids": [recipe_id], "servings": 2})
    assert response.status_code == 200
    grocery = response.json()
    quotes = {quote["platform_id"]: quote for quote in grocery["platform_quotes"]}
    assert set(quotes) == _SHOPPING_PLATFORMS
    assert all(quote["estimated_checkout_payable_total"] > 0 and quote["dish_quotes"][0]["recipe_id"] == recipe_id for quote in quotes.values())
    packs = {item["ingredient_id"]: item for item in grocery["items"]}
    assert packs["tomato"]["pack_size"] == 500 and packs["egg"]["pack_size"] == 6
    assert packs["beef_roll"]["platform_pack_prices"]["hema"] == 19.9
    assert quotes["hema"]["pricing_mode"] == "mixed_calibrated"
    ranked = client.get("/api/v1/recipes/best-value", params={"source_filter": "xiaohongshu", "limit": 500}).json()["items"]
    assert any(item["recipe_id"] == recipe_id and item["value_score"] > 0 for item in ranked)

    path = f"{_PRIVATE_RECIPES}/{recipe_id}"
    assert client.delete(path).json() == {"ok": True}
    assert client.get(_PRIVATE_RECIPES).json() == []
    assert client.delete(path).status_code == 404


@pytest.mark.parametrize(("platform", "title", "source_label", "steps"), [
    ("dianping", "✨《海鲜豆腐煲》🌶", "大众点评复刻导入", "第一步 切豆腐\n步骤2 煮至入味"),
    ("xiachufang", "#海鲜豆腐煲#", "下厨房笔记导入", ""),
    ("private", "🍲 海鲜豆腐煲！", "私房笔记导入", ""),
])
def test_import_recipe_note_formats_and_default_steps(client: TestClient, platform: str, title: str, source_label: str, steps: str) -> None:
    text = f"{title}\n份量：2人份\n嫩豆腐 1盒，鲜虾半斤\n鸡蛋3颗、生抽2勺、葱姜蒜少许\n{steps}"
    response = client.post(_IMPORT_NOTE, json={"text": text, "source_platform": platform, "save_to_private": False})
    assert response.status_code == 200
    recipe = response.json()["recipe"]
    assert recipe["name"] == "海鲜豆腐煲" and recipe["source_label"] == source_label
    items = {item["name"]: item for item in recipe["ingredients"]}
    assert (items["嫩豆腐"]["amount"], items["嫩豆腐"]["category"]) == (350, "豆制品与菌菇")
    assert (items["鲜虾"]["amount"], items["鲜虾"]["category"]) == (250, "水产海鲜")
    assert (items["鸡蛋"]["amount"], items["鸡蛋"]["unit"]) == (3, "个")
    assert (items["生抽"]["amount"], items["生抽"]["unit"]) == (20, "ml")
    assert items["葱姜蒜"]["is_pantry_staple"] and items["葱姜蒜"]["amount"] == 5
    assert [step["step_no"] for step in recipe["steps"]] == [1, 2]
    if steps:
        assert [step["instruction"] for step in recipe["steps"]] == ["切豆腐", "煮至入味"]
    assert client.get(_PRIVATE_RECIPES).json() == []


def test_import_recipe_note_handles_oversized_quantity(client: TestClient) -> None:
    title = "【家常煎蛋】\n食材：鸡蛋"
    payload = {"text": f"{title}{'9' * (5999 - len(title))}个", "save_to_private": False}
    response = client.post(_IMPORT_NOTE, json=payload)
    assert response.status_code == 200
    result = response.json()
    assert result["recipe"]["ingredients"] == [] and len(result["recipe"]["steps"]) == 2
    assert "未识别到食材" in result["message"]
    assert client.post(_IMPORT_NOTE, json={"text": payload["text"] + "。"}).status_code == 422


def test_import_recipe_note_menu_membership_and_retry(client: TestClient) -> None:
    owner, editor = {"x-wx-openid": "note-owner"}, {"x-wx-openid": "note-editor"}
    seed_id = "oss_fanqiechaodan"
    menu = client.post("/api/v1/menus", headers=owner, json={"title": "今晚菜单", "recipe_ids": [seed_id]}).json()
    payload = {"text": _TOMATO_BEEF_NOTE, "add_to_menu_id": menu["id"], "save_to_private": False}
    assert client.post(_IMPORT_NOTE, headers=editor, json=payload).status_code == 403
    assert client.post(_IMPORT_NOTE, headers=owner, json={**payload, "add_to_menu_id": "missing"}).status_code == 404
    assert client.get(_PRIVATE_RECIPES).json() == []
    assert client.post("/api/v1/menus/join", headers=editor, json={"invite_code": menu["invite_code"]}).status_code == 200

    result = client.post(_IMPORT_NOTE, headers=editor, json=payload).json()
    assert result["saved"] and result["added_to_menu"]
    recipe_id = result["recipe"]["id"]
    path = f"/api/v1/menus/{menu['id']}"
    added = client.get(path, headers=owner).json()
    assert [entry["recipe_id"] for entry in added["dishes"]] == [seed_id, recipe_id]
    assert added["dishes"][1]["added_by_openid"] == "note-editor"
    assert client.post(_IMPORT_NOTE, headers=editor, json=payload).json()["recipe"]["id"] == recipe_id
    assert client.get(path, headers=owner).json()["version"] == added["version"]

    next_id = "oss_hongshaorou"
    assert client.post(f"{path}/dishes", headers=owner, json={"recipe_id": next_id}).status_code == 200
    assert client.delete(f"{_PRIVATE_RECIPES}/{recipe_id}", headers=editor).json() == {"ok": True}
    remaining = client.get(path, headers=owner).json()
    assert [(entry["recipe_id"], entry["position"]) for entry in remaining["dishes"]] == [(seed_id, 0), (next_id, 1)]


@pytest.mark.parametrize("live_ok", [True, False])
def test_import_recipe_note_live_and_fallback(client: TestClient, live_ok: bool) -> None:
    calls = []

    def upstream(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        data = {"name": "鲜虾番茄", "ingredients": ["鲜虾200g", "番茄2个"], "steps": ["鲜虾煮熟。"]}
        content = data if live_ok else {"name": "无效结果", "ingredients": [], "steps": []}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}]})

    app.state.llm.configure_pool("deepseek", api_key="test-key")
    app.state.llm.http_transport = httpx.MockTransport(upstream)
    result = client.post(_IMPORT_NOTE, json={"text": _TOMATO_BEEF_NOTE, "save_to_private": False}).json()
    assert calls == ["/v1/chat/completions"]
    assert result["dispatch_mode"] == ("live_llm" if live_ok else "rule_parser")
    assert result["recipe"]["name"] == ("鲜虾番茄" if live_ok else "番茄肥牛滑蛋")
    assert result["recipe"]["source_label"] == "小红书笔记导入"


def test_ollama_keyless_live_fridge_recipe_and_http_error_fallback(client: TestClient) -> None:
    should_fail = False

    def ollama_handler(request: httpx.Request) -> httpx.Response:
        if should_fail:
            return httpx.Response(502, json={"error": "upstream gateway error"})
        assert str(request.url) == "http://127.0.0.1:11434/v1/chat/completions"
        llm_recipe = {
            "chef_tip": "先煎香午餐肉逼出油脂再下包菜丝更香！",
            "recipe": {
                "name": "Ollama焦香午餐肉炒包菜",
                "cuisine": "家常快手",
                "category": "mixed",
                "calories_per_base_serving": 310,
            },
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": f"```json\n{json.dumps(llm_recipe, ensure_ascii=False)}\n```"}}],
                "usage": {"total_tokens": 95},
            },
        )

    app.state.llm.http_transport = httpx.MockTransport(ollama_handler)
    cfg = client.put("/api/v1/llm/config", json={"provider_id": "ollama", "api_key": ""}).json()
    assert cfg["active_provider"] == "ollama"
    assert cfg["dispatch_mode"] == "live_llm"

    r1 = client.post(
        "/api/v1/ai/fridge-recipe",
        json={"ingredients": ["午餐肉", "包菜"], "servings": 2, "taste_hint": "焦香下饭"},
    ).json()
    assert r1["dispatch_mode"] == "live_llm"
    assert r1["dish"]["name"] == "Ollama焦香午餐肉炒包菜"

    r2 = client.post(
        "/api/v1/ai/fridge-recipe",
        json={"ingredients": ["午餐肉", "包菜"], "servings": 4, "taste_hint": "焦香下饭"},
    ).json()
    assert r2["dispatch_mode"] == "cache_hit"
    assert r2["dish"]["servings"] == 4

    # Simulate upstream HTTP 502 -> must gracefully degrade to smart_fallback
    should_fail = True
    r3 = client.post("/api/v1/ai/ask", json={"question": "没有蚝油用什么代替？"}).json()
    assert r3["dispatch_mode"] == "smart_fallback"
    assert "生抽" in r3["answer"]


def test_multi_pool_circuit_breaker_failover_agy_to_codex(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "test_multipool.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("LLM_FAILOVER_CHAIN", "agy_pool,codex_pool,deepseek")
    monkeypatch.setenv("AGY_POOL_API_KEY", "sk-agy-pool-001")
    monkeypatch.setenv("CODEX_POOL_API_KEY", "sk-codex-pool-002")

    pool_hits = {"agy_pool": 0, "codex_pool": 0}
    agy_status_code = 429

    def multipool_handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        body = json.loads(request.content.decode("utf-8"))
        if "127.0.0.1:8317" in url_str:
            pool_hits["agy_pool"] += 1
            assert request.headers["Authorization"] == "Bearer sk-agy-pool-001"
            assert body["model"] == "gemini-2.5-flash"
            if agy_status_code != 200:
                return httpx.Response(agy_status_code, json={"error": {"message": "Rate limit exceeded"}})
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps({"answer": "AGY正常回复", "quick_tips": ["小火慢炖"]})}}],
                    "usage": {"total_tokens": 60},
                },
            )

        assert "127.0.0.1:8318" in url_str
        pool_hits["codex_pool"] += 1
        assert request.headers["Authorization"] == "Bearer sk-codex-pool-002"
        assert body["model"] == "codex-mini-latest"
        user_msg = body["messages"][1]["content"]

        if "冰箱食材" in user_msg:
            reply = {
                "chef_tip": "Codex结构化生成精准克重食谱！",
                "recipe": {"name": "Codex黑椒口蘑滑牛肉", "cuisine": "粤菜", "category": "meat"},
            }
        elif "问题：" in user_msg:
            reply = {"answer": "Codex号池秒级接管回答：勾芡水淀粉比例1:4最顺滑。", "quick_tips": ["水淀粉1:4", "出锅前淋入"]}
        else:
            reply = {
                "servings": 2,
                "days": 1,
                "mode": "daily",
                "budget_per_meal": 60,
                "pantry_ingredients": ["牛肉"],
                "preferred_flavors": ["快手"],
                "chef_message": "Codex号池无缝接管为您排好双人快手晚餐！",
            }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}],
                "usage": {"total_tokens": 140},
            },
        )

    from app.llm import LLMOrchestrator

    if app.state.store is not None:
        app.state.store.close()
    app.state.store = Store(db_file)
    app.state.llm = LLMOrchestrator(
        store=app.state.store,
        http_transport=httpx.MockTransport(multipool_handler),
    )
    tc = TestClient(app)

    # 1st call (fast_intent): tries agy_pool -> 429 trips 60s circuit breaker -> fails over to codex_pool
    res1 = tc.post("/api/v1/ai/inspire", json={"prompt": "冰箱有牛肉，2个人快手晚餐"}).json()
    assert res1["dispatch_mode"] == "live_llm"
    assert res1["provider_used"] == "codex_pool"
    assert "Codex号池无缝接管" in res1["chef_message"]
    assert pool_hits == {"agy_pool": 1, "codex_pool": 1}

    # Verify /api/v1/llm/pools shows agy_pool in 60s cooldown & codex_pool healthy
    pools_info = tc.get("/api/v1/llm/pools").json()
    assert pools_info["pools"]["agy_pool"]["configured"] is True
    assert pools_info["pools"]["agy_pool"]["in_cooldown"] is True
    assert pools_info["pools"]["agy_pool"]["cooldown_remaining_sec"] > 0
    assert pools_info["pools"]["agy_pool"]["failures"] == 1
    assert pools_info["pools"]["codex_pool"]["in_cooldown"] is False
    assert pools_info["pools"]["codex_pool"]["successes"] == 1

    # 2nd call (new uncached request): skips agy_pool completely during cooldown, goes straight to codex_pool!
    res2 = tc.post("/api/v1/ai/ask", json={"question": "勾芡水淀粉比例多少合适？"}).json()
    assert res2["dispatch_mode"] == "live_llm"
    assert res2["provider_used"] == "codex_pool"
    assert pool_hits == {"agy_pool": 1, "codex_pool": 2}

    # Verify structured_gen task tier prefers codex_pool even when agy_pool cooldown expires
    app.state.llm._pool_cooldown_until.clear()
    agy_status_code = 200
    res3 = tc.post(
        "/api/v1/ai/fridge-recipe",
        json={"ingredients": ["牛肉", "口蘑"], "servings": 2, "taste_hint": "黑椒浓香"},
    ).json()
    assert res3["dispatch_mode"] == "live_llm"
    assert res3["provider_used"] == "codex_pool"
    assert pool_hits == {"agy_pool": 1, "codex_pool": 3}

    metrics = tc.get("/api/v1/metrics").json()
    assert metrics["llm_stats"]["failovers"] == 1
    pool_stats = json.loads(str(metrics["llm_stats"]["pool_stats"]))
    assert pool_stats["agy_pool"]["failures"] == 1
    assert pool_stats["codex_pool"]["successes"] == 3


@pytest.mark.parametrize("bad_response", [
    {"choices": [{"message": {"content": "{broken json"}}]},
    {"choices": []},
    {"choices": [{"message": {"content": "[]"}}]},
], ids=["malformed-json", "empty-choices", "non-object-json"])
def test_llm_invalid_response_trips_circuit_and_fails_over(client: TestClient, bad_response: dict) -> None:
    llm = client.app.state.llm
    llm.configure_pool("agy_pool", api_key="test-agy-key", base_url="https://agy.test/v1")
    llm.configure_pool("codex_pool", api_key="test-codex-key", base_url="https://codex.test/v1")
    answer = {"answer": "转小火慢炖", "quick_tips": ["盖上锅盖"]}
    hosts = []

    def upstream(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "agy.test":
            return httpx.Response(200, json=bad_response)
        assert request.url.host == "codex.test"
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})

    llm.http_transport = httpx.MockTransport(upstream)
    assert llm._dispatch_chat_json("你是主厨", "怎样把牛腩炖软？") == (answer, "codex_pool")
    assert hosts == ["agy.test", "codex.test"]
    first_pool = llm.get_pools_status()["pools"]["agy_pool"]
    assert first_pool["in_cooldown"] and first_pool["failures"] == 1 and llm.failovers == 1
    assert llm._dispatch_chat_json("你是主厨", "怎样把牛腩炖软？") == (answer, "codex_pool")
    assert hosts == ["agy.test", "codex.test", "codex.test"]


def test_fridge_recipe_caches_only_valid_scaled_recipes(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    llm = client.app.state.llm
    replies = iter([
        {"recipe": {"name": "不应缓存的食谱", "ingredients": [{"name": "鸡蛋", "amount": -1}]}},
        {"recipe": {"name": "主厨番茄炒鸡蛋", "category": "mixed"}},
    ])
    monkeypatch.setattr(llm, "_can_dispatch_live", lambda: True)
    monkeypatch.setattr(llm, "_dispatch_chat_json", lambda *args, **kwargs: (next(replies), "codex_pool"))
    path = "/api/v1/ai/fridge-recipe"
    payload = {"ingredients": ["番茄", "鸡蛋"]}

    failed = client.post(path, json=payload).json()
    assert failed["dispatch_mode"] == "smart_fallback"
    assert llm.live_success == 0
    valid = client.post(path, json=payload).json()
    assert valid["dispatch_mode"] == "live_llm" and valid["dish"]["name"] == "主厨番茄炒鸡蛋"
    cached = client.post(path, json={**payload, "servings": 4}).json()
    assert cached["dispatch_mode"] == "cache_hit" and cached["provider_used"] == "codex_pool"
    assert cached["dish"]["name"] == valid["dish"]["name"] and cached["dish"]["servings"] == 4


def test_my_fridge_inventory_expiry_priority_partial_deduction_and_photo_scan(client: TestClient) -> None:
    # 1. 自然语言文字快录：含“3天前的嫩豆腐400g（保鲜3天 -> urgent 临期！）”与“五花肉 200g”
    r_txt = client.post(
        "/api/v1/fridge/quick-text",
        json={"text": "3天前的嫩豆腐 400g，昨天买的五花肉 200g"},
    )
    assert r_txt.status_code == 200
    batch = r_txt.json()
    assert len(batch["added"]) == 2
    items = batch["items"]
    # 嫩豆腐已存 3 天（保鲜 3 天，剩余 0 天）必须排在第一位且标记为 urgent
    assert items[0]["name"] == "嫩豆腐"
    assert items[0]["freshness"] == "urgent"
    assert items[0]["days_stored"] == 3

    # 2. 排菜推荐自动读取我的冰箱并优先消耗临期嫩豆腐
    plan = client.post("/api/v1/plans/generate", json={"servings": 2}).json()
    dish_names = [d["name"] for d in plan["days"][0]["dishes"]]
    assert any("豆腐" in nm for nm in dish_names)

    # 3. 买菜清单克重差额抵扣：本帮红烧肉(350g) + 辣椒小炒肉(180g) 共需 530g 五花肉，冰箱有 200g -> 仅需补买 330g！
    groc = client.post(
        "/api/v1/grocery",
        json={"recipe_ids": ["oss_hongshaorou", "oss_qingjiaorousi"], "servings": 2},
    ).json()
    pork = next(i for i in groc["items"] if i["ingredient_id"] == "pork_belly")
    assert pork["in_fridge"] is False
    assert pork["fridge_deducted_amount"] == 200.0
    assert pork["total_amount"] == 330.0
    assert groc["saved_by_fridge_amount"] > 0

    # 4. 未配置视觉模型时返回空识别结果
    scan = client.post(
        "/api/v1/fridge/scan-image",
        json={"image_base64": "ZmFrZV9pbWFnZQ==", "note": "番茄 3颗，鸡蛋 4个"},
    ).json()
    assert scan["dispatch_mode"] == "smart_fallback" and scan["added"] == scan["items"] == []

    # 5. 开饭打卡自动扣减冰箱库存（麻婆豆腐 2人份消耗 350g 嫩豆腐 -> 400g 剩余 50g）
    client.post(
        "/api/v1/logs",
        json={
            "servings": 2,
            "dish_names": ["鲜香家常麻婆豆腐"],
            "recipe_ids": ["oss_mapodoufu"],
            "total_cost": 12.0,
            "total_calories": 420,
            "consume_fridge": True,
        },
    )
    after_items = client.get("/api/v1/fridge").json()
    tofu_after = next(i for i in after_items if i["name"] == "嫩豆腐")
    assert tofu_after["amount"] == 50.0


def test_retail_packs_round_up_and_shared_pack_cost_is_split_by_dish(client: TestClient) -> None:
    recipe_ids = ["oss_hongshaorou", "oss_qingjiaorousi"]
    response = client.post("/api/v1/grocery", json={"recipe_ids": recipe_ids, "servings": 2})
    assert response.status_code == 200
    grocery = response.json()
    pork = next(item for item in grocery["items"] if item["ingredient_id"] == "pork_belly")
    assert pork["total_amount"] == 530.0
    assert (pork["pack_size"], pork["pack_unit"], pork["pack_label"]) == (350.0, "g", "350g/盒")
    assert pork["packs_needed"] == 2
    assert pork["unit_price_ref"] == 0.042
    assert pork["estimated_cost"] == 22.26
    assert pork["estimated_pack_cost"] == 29.40
    assert pork["platform_pack_prices"] == {"xiaoxiang": 14.41, "dingdong": 14.70, "hema": 15.58, "pupu": 14.70, "qixian": 14.70, "duoduo": 12.64}

    dishes = grocery["dish_cost_breakdowns"]
    assert [dish["recipe_id"] for dish in dishes] == recipe_ids
    pork_details = [next(item for item in dish["ingredients"] if item["ingredient_id"] == "pork_belly") for dish in dishes]
    assert [item["amount"] for item in pork_details] == [350.0, 180.0]
    assert [item["usage_cost"] for item in pork_details] == [14.70, 7.56]
    assert [item["pack_cost"] for item in pork_details] == [19.42, 9.98]
    assert sum(dish["usage_cost"] for dish in dishes) == pytest.approx(grocery["estimated_ingredients_total"])
    assert sum(dish["checkout_cost"] for dish in dishes) == pytest.approx(grocery["estimated_checkout_total"])
    for quote in grocery["platform_quotes"]:
        assert quote["pricing_mode"] == "reference_estimate"
        assert quote["total_buy_item_count"] == 3
        assert [dish["recipe_id"] for dish in quote["dish_quotes"]] == recipe_ids
        assert sum(dish["estimated_usage_cost"] for dish in quote["dish_quotes"]) == pytest.approx(quote["estimated_basket_total"])
        assert sum(dish["estimated_checkout_cost"] for dish in quote["dish_quotes"]) == pytest.approx(quote["estimated_checkout_basket_total"])
        assert quote["estimated_checkout_basket_total"] > quote["estimated_basket_total"]

    client.post("/api/v1/fridge", json={"name": "五花肉", "amount": 200, "unit": "g"})
    stocked = client.post("/api/v1/grocery", json={"recipe_ids": recipe_ids}).json()
    stocked_dishes = stocked["dish_cost_breakdowns"]
    assert stocked_dishes[0]["fridge_saved"] == 8.40
    assert stocked_dishes[1]["fridge_saved"] == 0.0
    discounted_pork = next(item for item in stocked["items"] if item["ingredient_id"] == "pork_belly")
    assert (discounted_pork["total_amount"], discounted_pork["packs_needed"], discounted_pork["estimated_pack_cost"]) == (330.0, 1, 14.70)


def test_wet_market_benchmark_uses_usage_cost_and_instant_checkout() -> None:
    req = GroceryListRequest(recipe_ids=["oss_hongshaorou"], exclude_pantry_staples=False)
    grocery = engine.merge_grocery(req)
    benchmark = grocery.wet_market_benchmark
    assert benchmark is not None
    usage = sum(item.estimated_cost for item in grocery.items if not item.is_pantry_staple)
    assert benchmark.loose_weight_total == round(usage * 0.88, 2) < grocery.estimated_checkout_total
    best_instant = grocery.best_buy_strategy.best_single_payable_total
    assert benchmark.best_instant_payable_total == best_instant
    assert benchmark.saves_vs_best_instant == round(best_instant - benchmark.loose_weight_total, 2) > 4

    platform = grocery.best_buy_strategy.best_single_platform_id
    assert platform is not None
    for target_savings, expected_savings in ((4.0, 4.0), (3.99, 3.99), (-1.0, 0.0)):
        coupon = round(benchmark.saves_vs_best_instant - target_savings, 2)
        result = engine.merge_grocery(req.model_copy(update={"platform_coupons": {platform: coupon}})).wet_market_benchmark
        assert result is not None and result.loose_weight_total == benchmark.loose_weight_total
        assert result.saves_vs_best_instant == expected_savings
        assert result.worth_walking is (expected_savings >= 4)
        assert ("下班顺路" if result.worth_walking else "直接送上门") in result.advice


def test_wet_market_benchmark_counts_ready_to_cook_and_excludes_fridge_stock() -> None:
    req = GroceryListRequest(
        recipe_ids=["oss_hongshaorou", "oss_fanqiechaodan"], ready_to_cook_recipe_ids=["oss_hongshaorou"], pantry_ingredients=["鸡蛋"],
    )
    grocery = engine.merge_grocery(req)
    rtc, = grocery.ready_to_cook_items
    assert [item.ingredient_id for item in grocery.items if item.in_fridge] == ["egg"]
    tomato, = [item for item in grocery.items if not item.in_fridge]
    assert tomato.ingredient_id == "tomato" and tomato.estimated_cost > 0
    assert grocery.wet_market_benchmark is not None
    assert grocery.wet_market_benchmark.loose_weight_total == round(tomato.estimated_cost * 0.88 + rtc.estimated_price, 2)

    stocked = req.model_copy(update={"pantry_ingredients": ["鸡蛋", "番茄"]})
    rtc_only = engine.merge_grocery(stocked).wet_market_benchmark
    assert rtc_only is not None and rtc_only.loose_weight_total == rtc.estimated_price
    assert engine.merge_grocery(stocked.model_copy(update={"recipe_ids": ["oss_fanqiechaodan"]})).wet_market_benchmark is None


@pytest.mark.parametrize("reverse", [False, True])
def test_merge_grocery_combines_tomato_weight_and_count(client: TestClient, reverse: bool) -> None:
    store = client.app.state.store
    openid = "cross-unit-shopper"
    template = next(recipe for recipe in get_all_recipes() if recipe.id == "oss_fanqiechaodan")
    quantities = [("tomato", "沙瓤番茄", 300, "g", .01, "洋葱"), ("fresh_tomato", "番茄", 2, "个", 1.6, "黄瓜")]
    recipes = []
    for recipe_id, name, amount, unit, price, substitute in quantities:
        ingredient = IngredientItem(
            ingredient_id=recipe_id, name=name, category="新鲜蔬菜", amount=amount, unit=unit, ref_price_per_unit=price, substitutes=[substitute],
        )
        recipe = template.model_copy(update={"id": f"test_{recipe_id}", "name": f"{name}做法", "base_servings": 2, "ingredients": [ingredient]})
        recipes.append(store.save_custom_recipe(recipe))
    if reverse:
        recipes.reverse()
    req = GroceryListRequest(recipe_ids=[recipe.id for recipe in recipes])
    grocery = engine.merge_grocery(req, store, openid)
    item, = grocery.items
    assert (item.total_amount, item.unit, item.estimated_cost) == (620, "g", 6.2)
    assert (item.pack_size, item.pack_unit, item.packs_needed, item.estimated_pack_cost) == (500, "g", 2, 10)
    assert item.used_in_dishes == [recipe.name for recipe in recipes]
    assert set(item.substitutes) == {"洋葱", "黄瓜"}
    details = {dish.recipe_id: dish.ingredients[0] for dish in grocery.dish_cost_breakdowns}
    assert (details["test_tomato"].amount, details["test_tomato"].unit, details["test_tomato"].pack_cost) == (300, "g", 4.84)
    assert (details["test_fresh_tomato"].amount, details["test_fresh_tomato"].unit, details["test_fresh_tomato"].pack_cost) == (2, "个", 5.16)
    assert sum(detail.usage_cost for detail in details.values()) == pytest.approx(item.estimated_cost)
    for quote in grocery.platform_quotes:
        assert quote.total_buy_item_count == 1
        assert quote.estimated_checkout_basket_total == item.platform_pack_costs[quote.platform_id]

    assert client.post("/api/v1/fridge", headers={"x-wx-openid": openid}, json={"name": "西红柿", "amount": 1, "unit": "颗"}).status_code == 200
    grocery = engine.merge_grocery(req, store, openid)
    item, = grocery.items
    assert (item.fridge_deducted_amount, item.total_amount, item.packs_needed, item.estimated_pack_cost) == (160, 460, 1, 5)
    first, second = grocery.dish_cost_breakdowns
    assert (first.fridge_saved, second.fridge_saved) == (1.6, 0)
    assert first.checkout_cost == (1.74 if reverse else 1.52)
    assert first.checkout_cost + second.checkout_cost == pytest.approx(item.estimated_pack_cost)


@pytest.mark.parametrize(("name", "amounts", "expected"), [
    ("五花肉", [(0.35, "kg"), (0.5, "斤"), (2, "两")], {(700, "g", 350, "g", 2)}),
    ("可乐", [(0.125, "L"), (205, "ml")], {(330, "ml", 330, "ml", 1)}),
    ("鸡蛋", [(50, "g"), (5, "枚")], {(6, "个", 6, "个", 1)}),
    ("黄瓜", [(200, "g"), (1, "根"), (1, "条")], {(600, "g", 400, "g", 2)}),
    ("番茄", [(300, "g"), (2, "把")], {(300, "g", 500, "g", 1), (2, "把", 1, "把", 2)}),
])
def test_merge_grocery_respects_unit_dimensions(
    monkeypatch: pytest.MonkeyPatch, name: str, amounts: list[tuple[float, str]], expected: set[tuple[float, str, float, str, int]],
) -> None:
    template = next(recipe for recipe in get_all_recipes() if recipe.id == "oss_fanqiechaodan")
    category = "肉禽蛋" if name in {"五花肉", "鸡蛋"} else "新鲜蔬菜"
    ingredient = IngredientItem(ingredient_id=name, name=name, category=category, amount=1, ref_price_per_unit=1)
    recipes = [
        template.model_copy(update={
            "id": f"unit_test_{index}", "name": f"做法{index}", "base_servings": 2,
            "ingredients": [ingredient.model_copy(update={"amount": amount, "unit": unit})],
        })
        for index, (amount, unit) in enumerate(amounts)
    ]
    monkeypatch.setattr(engine, "get_all_recipes", lambda store: recipes)
    req = GroceryListRequest(recipe_ids=[recipe.id for recipe in recipes])
    grocery = engine.merge_grocery(req)
    assert {(item.total_amount, item.unit, item.pack_size, item.pack_unit, item.packs_needed) for item in grocery.items} == expected
    assert sum(dish.checkout_cost for dish in grocery.dish_cost_breakdowns) == pytest.approx(grocery.estimated_checkout_total)


def test_receipt_calibration_updates_platform_quotes_and_can_be_removed(client: TestClient) -> None:
    menu = {"recipe_ids": ["oss_hongshaorou"], "excluded_ingredient_ids": ["quail_egg"], "city_tier_factor": 1.1}
    grocery_path = "/api/v1/grocery"
    calibration_path = "/api/v1/prices/calibrations"
    headers = {"x-wx-openid": "shopper-one"}
    other_headers = {"x-wx-openid": "shopper-two"}
    baseline = client.post(grocery_path, json=menu, headers=headers).json()
    before = {quote["platform_id"]: quote for quote in baseline["platform_quotes"]}

    receipt = "叮咚买菜 五花肉 400g 19.9元，嫩豆腐 350g 3.5元；西红柿 500g ¥6.8\n鸡蛋 6个 7.5块"
    preview = client.post("/api/v1/prices/receipt-parse", headers=headers, json={"text": receipt, "platform_id": "hema", "auto_save": False}).json()
    assert preview["platform_id"] == "hema"
    assert preview["saved"] == []
    assert client.get(calibration_path, headers=headers).json() == []

    parsed_response = client.post("/api/v1/prices/receipt-parse", json={"text": receipt}, headers=headers)
    assert parsed_response.status_code == 200
    parsed = parsed_response.json()
    assert parsed["platform_id"] == "dingdong"
    assert [(item["ingredient_name"], item["pack_size"], item["pack_unit"], item["pack_price"]) for item in parsed["parsed"]] == [
        ("五花肉", 400.0, "g", 19.9), ("嫩豆腐", 350.0, "g", 3.5), ("番茄", 500.0, "g", 6.8), ("鸡蛋", 6.0, "个", 7.5),
    ]
    saved_pork = parsed["saved"][0]
    assert saved_pork["source"] == "receipt"
    assert saved_pork["unit_price"] == pytest.approx(19.9 / 400)
    reopened = Store(app.state.store.db_path)
    try:
        assert {obs.id for obs in reopened.list_price_observations("shopper-one")} == {item["id"] for item in parsed["saved"]}
        recipe = next(recipe for recipe in get_all_recipes(reopened) if recipe.id == "oss_hongshaorou")
        scaled = scale_recipe(recipe, 2, price_overrides=reopened.get_price_override_map("shopper-one"))
        assert next(item for item in scaled.ingredients if item.ingredient_id == "pork_belly").estimated_cost == 17.41
    finally:
        reopened.close()

    calibrated = client.post(grocery_path, json=menu, headers=headers).json()
    pork = next(item for item in calibrated["items"] if item["ingredient_id"] == "pork_belly")
    assert pork["price_source"] == "user_calibrated"
    assert pork["pack_label"] == "400g/盒"
    assert pork["platform_pack_prices"]["dingdong"] == 19.9
    assert calibrated["calibrated_items_count"] == 1
    assert calibrated["estimated_ingredients_total"] == 17.41
    after = {quote["platform_id"]: quote for quote in calibrated["platform_quotes"]}
    for pid in ("xiaoxiang", "hema", "pupu", "qixian"):
        assert {key: value for key, value in after[pid].items() if key != "savings_vs_highest"} == {
            key: value for key, value in before[pid].items() if key != "savings_vs_highest"
        }
    assert after["xiaoxiang"]["savings_vs_highest"] > before["xiaoxiang"]["savings_vs_highest"]
    quote = after["dingdong"]
    assert quote["pricing_mode"] == "mixed_calibrated"
    assert quote["calibrated_item_count"] == quote["total_buy_item_count"] == 1
    assert (quote["estimated_basket_total"], quote["estimated_payable_total"]) == (17.41, 20.91)
    assert (quote["estimated_checkout_basket_total"], quote["estimated_checkout_payable_total"], quote["checkout_free_shipping_gap"]) == (19.9, 23.4, 9.1)
    assert quote["dish_quotes"][0]["estimated_usage_cost"] == 17.41
    assert quote["dish_quotes"][0]["estimated_checkout_cost"] == 19.9

    tomato = client.post(calibration_path, json={
        "ingredient_name": "沙瓤番茄", "ingredient_id": "tomato", "platform_id": "dingdong", "pack_size": 500, "pack_price": 8.5,
    }, headers=headers)
    assert tomato.status_code == 200
    assert tomato.json()["id"] == parsed["saved"][2]["id"]
    assert len(client.get(calibration_path, headers=headers).json()) == 4
    assert client.get(calibration_path, headers=other_headers).json() == []
    assert client.delete(f"{calibration_path}/{saved_pork['id']}", headers=other_headers).status_code == 404
    assert client.post(grocery_path, json=menu, headers=other_headers).json() == baseline

    assert client.delete(f"{calibration_path}/{saved_pork['id']}", headers=headers).json() == {"ok": True}
    assert client.post(grocery_path, json=menu, headers=headers).json() == baseline


def test_receipt_container_calibration_uses_standard_pack_sizes(client: TestClient) -> None:
    path = "/api/v1/prices/receipt-parse"
    assert client.post(path, json={"text": "叮咚买菜 嫩豆腐 1盒 2.8元"}).status_code == 200
    receipt = client.post(path, json={"text": "叮咚买菜 嫩豆腐 1盒 2.5元\n五花肉 1盒 14.8元\n黄心土豆 2袋 6.8元"})
    assert receipt.status_code == 200 and len(receipt.json()["saved"]) == 3

    response = client.post("/api/v1/grocery", json={"recipe_ids": ["oss_mapodoufu", "oss_hongshaorou", "oss_tudouniunan"]})
    assert response.status_code == 200
    items = {item["ingredient_id"]: item for item in response.json()["items"]}
    for ingredient_id, size, price in (("soft_tofu", 350, 2.5), ("pork_belly", 350, 14.8), ("potato", 1000, 6.8)):
        item = items[ingredient_id]
        assert (item["price_source"], item["pack_size"], item["pack_unit"]) == ("user_calibrated", size, "g")
        assert item["platform_pack_prices"]["dingdong"] == price
        assert item["platform_pack_costs"]["dingdong"] == price
    assert items["soft_tofu"]["price_delta"] == -.3


def test_grocery_and_dish_compare_rank_covered_instant_checkout_prices(client: TestClient) -> None:
    for platform_id, size, price in (
        ("xiaoxiang", 500, 5), ("dingdong", 200, 3), ("hema", 100, 4), ("qixian", 500, 9), ("pupu", 500, .5), ("duoduo", 500, 1),
    ):
        response = client.post("/api/v1/prices/calibrations", json={
            "platform_id": platform_id, "ingredient_name": "番茄", "pack_size": size, "pack_price": price,
        })
        assert response.status_code == 200
    stocked = client.post("/api/v1/grocery/checkin-fridge", json={"items": [{"name": "鸡蛋", "amount": 12, "unit": "个"}]})
    assert stocked.status_code == 200

    recipe_id = "oss_fanqiechaodan"
    request = {"city": "上海", "recipe_ids": [recipe_id]}
    grocery = client.post("/api/v1/grocery", json=request).json()
    tomato = next(item for item in grocery["items"] if item["ingredient_id"] == "tomato")
    assert tomato["platform_pack_prices"]["dingdong"] == 3
    assert tomato["platform_pack_costs"]["dingdong"] == 6
    assert tomato["cheapest_platform_id"] == "xiaoxiang"
    assert (tomato["cheapest_pack_price"], tomato["max_pack_price"], tomato["next_day_pack_cost"]) == (5, 16, 1)
    instant = client.post("/api/v1/grocery", json={**request, "include_next_day": False}).json()
    instant_tomato = next(item for item in instant["items"] if item["ingredient_id"] == "tomato")
    assert instant_tomato["next_day_pack_cost"] == 0 and "duoduo" not in instant_tomato["platform_pack_costs"]
    assert instant_tomato["cheapest_platform_id"] == tomato["cheapest_platform_id"]

    comparison = client.post(f"/api/v1/recipes/{recipe_id}/compare", json={"city": "上海"}).json()
    quotes = {quote["platform_id"]: quote for quote in comparison["platform_quotes"]}
    assert quotes.keys() == _SHOPPING_PLATFORMS
    assert quotes["duoduo"]["fulfillment_mode"] == "next_day_pickup" and quotes["duoduo"]["estimated_payable_total"] == 1
    assert not quotes["pupu"]["is_covered_in_city"] and quotes["pupu"]["estimated_payable_total"] < comparison["cheapest_checkout_cost"]
    assert comparison["cheapest_platform_id"] == grocery["best_buy_strategy"]["best_single_platform_id"] == "xiaoxiang"
    assert comparison["cheapest_platform_name"] == quotes["xiaoxiang"]["platform_name"]
    assert (comparison["cheapest_checkout_cost"], comparison["highest_checkout_cost"], comparison["savings_vs_highest"]) == (8, 21, 13)


def test_cart_agent_export_uses_target_pack_size_and_enforces_price_limit(client: TestClient) -> None:
    saved = client.post("/api/v1/prices/calibrations", json={
        "ingredient_name": "带皮五花肉", "platform_id": "dingdong", "pack_size": 0.6, "pack_unit": "kg", "pack_price": 19.9,
    })
    assert saved.status_code == 200
    req = {
        "recipe_ids": ["oss_hongshaorou", "oss_qingjiaorousi", "oss_tudouniunan"],
        "ready_to_cook_recipe_ids": ["oss_tudouniunan"],
        "pantry_ingredients": ["熟鹌鹑蛋", "螺丝椒"],
        "exclude_pantry_staples": False,
    }
    grocery = client.post("/api/v1/grocery", json=req).json()
    response = client.post("/api/v1/grocery/export-agent-task", json={**req, "target_platform": "dingdong"})
    assert response.status_code == 200
    cart = response.json()
    assert cart["schema_version"] == "wanfan-local-cart-agent/v1"
    assert cart["usage_scope"] == "personal_self_use_only"
    assert cart["stop_before_payment"] is True
    assert cart["target_platform"] == "dingdong"
    assert len(cart["items"]) == 1
    pork = cart["items"][0]
    assert (pork["ingredient_id"], pork["required_amount"], pork["pack_label"], pork["packs_needed"]) == ("pork_belly", 530.0, "0.6kg/盒", 1)
    assert pork["max_acceptable_pack_price"] == 24.87
    other_cart = client.post("/api/v1/grocery/export-agent-task", json={**req, "price_tolerance_ratio": 1.0}).json()
    assert other_cart["target_platform"] == "xiaoxiang"
    assert (other_cart["items"][0]["pack_label"], other_cart["items"][0]["packs_needed"], other_cart["items"][0]["max_acceptable_pack_price"]) == (
        "350g/盒", 2, 14.41,
    )
    for exported in (cart, other_cart):
        assert [item["sku_keyword"] for item in exported["ready_to_cook_items"]] == ["番茄牛腩预制煲 500g"]
        quote = next(quote for quote in grocery["platform_quotes"] if quote["platform_id"] == exported["target_platform"])
        assert exported["estimated_checkout_payable_total"] == quote["estimated_checkout_payable_total"]


@pytest.mark.parametrize(("tomato_receipt", "platform_id"), [
    ("朴朴超市", "pupu"), ("朴朴", "pupu"), ("京东七鲜超市", "qixian"), ("七鲜", "qixian"),
    ("多多", "duoduo"), ("多多买菜", "duoduo"), ("拼多多买菜", "duoduo"),
])
def test_new_platform_receipts_and_cart_export(client: TestClient, tomato_receipt: str, platform_id: str) -> None:
    parsed = client.post("/api/v1/prices/receipt-parse", json={"text": f"{tomato_receipt} 番茄 500g ¥6.8"})
    assert parsed.status_code == 200
    assert parsed.json()["platform_id"] == parsed.json()["saved"][0]["platform_id"] == platform_id

    menu = {"recipe_ids": ["oss_fanqiechaodan"], "city": "广州", "target_platform": platform_id, "price_tolerance_ratio": 1.0}
    export = client.post("/api/v1/grocery/export-agent-task", json=menu)
    assert export.status_code == 200
    assert export.json()["target_platform"] == platform_id
    tomato = next(item for item in export.json()["items"] if item["ingredient_id"] == "tomato")
    assert tomato["max_acceptable_pack_price"] == 6.8


@pytest.mark.parametrize(("platform_id", "regular_total", "member_total"), [
    ("pupu", 21, 17.46), ("qixian", 23, 19.10), ("duoduo", 18, 16),
])
def test_cart_agent_export_applies_new_platform_membership(client: TestClient, platform_id: str, regular_total: float, member_total: float) -> None:
    saved = client.post("/api/v1/prices/calibrations", json={"ingredient_name": "番茄", "pack_size": 500, "pack_price": 18})
    assert saved.status_code == 200
    payload = {"recipe_ids": ["oss_fanqiechaodan"], "excluded_ingredient_ids": ["egg"], "city": "广州", "target_platform": platform_id}
    path = "/api/v1/grocery/export-agent-task"
    regular = client.post(path, json=payload)
    member = client.post(path, json={**payload, "member_platforms": [platform_id, "hema"]})
    for response, expected_total in ((regular, regular_total), (member, member_total)):
        assert response.status_code == 200
        task = response.json()
        assert task["target_platform"] == platform_id
        assert task["stop_before_payment"] is True
        assert task["estimated_checkout_payable_total"] == expected_total


@pytest.mark.parametrize("platform_id", [*sorted(_SHOPPING_PLATFORMS), pytest.param(None, id="defaults")])
def test_local_cart_agent_cli(platform_id: str | None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    script = Path(__file__).resolve().parents[2] / "scripts" / "local_cart_agent_stub.py"
    args = [str(script), "--recipes", "oss_fanqiechaodan"]
    target = platform_id or "xiaoxiang"
    expected_request: dict[str, object] = {"recipe_ids": ["oss_fanqiechaodan"], "servings": 2, "target_platform": target, "price_tolerance_ratio": 1.25}
    if platform_id is not None:
        args += ["--platform", platform_id, "--city", "广州", "--member-platform", "pupu", "--member-platform", "duoduo"]
        expected_request.update(city="广州", member_platforms=["pupu", "duoduo"])
    monkeypatch.setattr(sys, "argv", args)

    def export(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/v1/grocery/export-agent-task"
        assert json.loads(request.content) == expected_request
        return httpx.Response(200, json={
            "schema_version": "wanfan-local-cart-agent/v1", "usage_scope": "personal_self_use_only", "stop_before_payment": True,
            "target_platform": target, "platform_name": "测试平台", "servings": 2, "estimated_checkout_payable_total": 16.5,
            "items": [], "ready_to_cook_items": [],
        })

    http_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: http_client(transport=httpx.MockTransport(export), **kwargs))
    with pytest.raises(SystemExit) as exit_status:
        runpy.run_path(str(script), run_name="__main__")
    assert exit_status.value.code == 0
    output = capsys.readouterr().out
    assert f"履约平台 测试平台 ({target})" in output
    assert "预计实付 ¥16.50" in output
    assert "严禁自动付款" in output


@pytest.mark.parametrize(("egg_price", "savings", "mode", "reason"), [
    (5.01, 0, "single_platform", "拆单含运费反贵 ¥3.49，一站购更划算。"),
    (8.50, 0, "single_platform", "两种买法含运费实付相同，建议一站购。"),
    (8.99, .49, "single_platform", "拆单含运费仅净省 ¥0.49，低于 ¥0.50，建议一站购。"),
    (9, .50, "split_order", "双平台合计含运费比最低价一站购净省 ¥0.50。"),
    (40, 28.50, "split_order", "双平台合计含运费比最低价一站购净省 ¥28.50。"),
], ids=["split-costs-more", "same-total", "below-threshold", "at-threshold", "single-ships-free"])
def test_split_uses_platform_pack_counts_and_shipping_threshold(client: TestClient, egg_price: float, savings: float, mode: str, reason: str) -> None:
    platform_prices = {"xiaoxiang": (5, egg_price), "dingdong": (40, 5), "hema": (40, 40), "pupu": (4, 45), "qixian": (50, 50), "duoduo": (2, 2)}
    for platform_id, (tomato_price, platform_egg_price) in platform_prices.items():
        for name, pack_size, pack_unit, pack_price in (
            ("番茄", 100 if platform_id == "pupu" else 500, "g", tomato_price),
            ("鸡蛋", 6, "个", platform_egg_price),
        ):
            assert client.post("/api/v1/prices/calibrations", json={
                "platform_id": platform_id, "ingredient_name": name, "pack_size": pack_size, "pack_unit": pack_unit, "pack_price": pack_price,
            }).status_code == 200

    grocery = client.post("/api/v1/grocery", json={"recipe_ids": ["oss_fanqiechaodan"], "city": "广州"}).json()
    quotes = grocery["platform_quotes"]
    assert {quote["platform_id"] for quote in quotes} == _SHOPPING_PLATFORMS
    assert all(quote["is_covered_in_city"] and quote["promo_tag"] and quote["coverage_note"] for quote in quotes)
    instant_quotes = quotes[:-1]
    assert quotes[-1]["platform_id"] == "duoduo"
    assert instant_quotes == sorted(instant_quotes, key=lambda quote: quote["estimated_checkout_payable_total"])
    assert quotes[0]["platform_id"] == "xiaoxiang"
    assert quotes[0]["savings_vs_highest"] == pytest.approx(100 - quotes[0]["estimated_checkout_payable_total"])
    assert all(2 <= len(q["filler_suggestions"]) <= 3 if q["checkout_free_shipping_gap"] > 0 else not q["filler_suggestions"] for q in quotes)
    tomato = next(item for item in grocery["items"] if item["ingredient_id"] == "tomato")
    assert (tomato["cheapest_platform_id"], tomato["cheapest_pack_price"], tomato["max_pack_price"]) == ("xiaoxiang", 5, 50)
    pupu = next(quote for quote in quotes if quote["platform_id"] == "pupu")
    assert pupu["estimated_checkout_basket_total"] == 4 * 4 + 45
    assert (pupu["wx_app_id"], pupu["delivery_threshold"], pupu["base_delivery_fee"]) == ("wx12c9566e004f86b2", 19, 3)

    strategy = grocery["best_buy_strategy"]
    assert strategy["recommended_mode"] == mode
    assert strategy["best_single_platform_id"] == "xiaoxiang"
    assert strategy["best_single_payable_total"] == quotes[0]["estimated_checkout_payable_total"]
    assert strategy["next_day_platform_id"] == "duoduo"
    assert strategy["next_day_payable_total"] == 4
    assert strategy["next_day_extra_savings"] == pytest.approx(strategy["best_single_payable_total"] - 4)
    assert strategy["highest_single_payable_total"] == 100
    assert strategy["split_saves_vs_single"] == savings
    assert strategy["split_total_payable"] == 16.5
    single_fee = quotes[0]["estimated_checkout_payable_total"] - quotes[0]["estimated_checkout_basket_total"]
    assert strategy["reason"] == f"拆单合计运费 ¥6.50，比一站购多付 ¥{6.50 - single_fee:.2f} 运费。{reason}"
    legs = {leg["platform_id"]: leg for leg in strategy["split_legs"]}
    assert set(legs) == {"xiaoxiang", "dingdong"}
    for platform_id, (name, fee, path) in {
        "xiaoxiang": ("沙瓤番茄", 3, "pages/index/index"), "dingdong": ("鲜鸡蛋", 3.5, "pages/home/index"),
    }.items():
        leg = legs[platform_id]
        assert leg["item_names"] == [name]
        assert name in leg["clipboard_text"]
        assert leg["wx_path"] == path
        assert (leg["estimated_checkout_basket_total"], leg["delivery_fee"], leg["estimated_checkout_payable_total"]) == (5, fee, 5 + fee)
        assert leg["free_shipping_gap"] == 24


def test_tied_items_can_be_split_to_meet_free_delivery(client: TestClient) -> None:
    for name, size, unit, price in (("番茄", 500, "g", 20), ("鸡蛋", 6, "个", 10)):
        assert client.post("/api/v1/prices/calibrations", json={
            "ingredient_name": name, "pack_size": size, "pack_unit": unit, "pack_price": price,
        }).status_code == 200
    grocery = client.post("/api/v1/grocery", json={"recipe_ids": ["oss_fanqiechaodan"], "city": "广州"}).json()
    strategy = grocery["best_buy_strategy"]
    assert strategy["recommended_mode"] == "single_platform"
    assert strategy["best_single_payable_total"] == 30
    assert strategy["split_total_payable"] == 33
    assert strategy["reason"] == "拆单合计运费 ¥3.00，比一站购多付 ¥3.00 运费。拆单含运费反贵 ¥3.00，一站购更划算。"
    assert {leg["platform_id"]: leg["delivery_fee"] for leg in strategy["split_legs"]} == {"pupu": 0, "xiaoxiang": 3}


def test_smart_free_shipping_fillers_match_checkout_gap_and_shipping_fee(client: TestClient) -> None:
    def calibrate(name: str, size: int, unit: str, price: float) -> None:
        response = client.post("/api/v1/prices/calibrations", json={
            "platform_id": "dingdong", "ingredient_name": name, "pack_size": size, "pack_unit": unit, "pack_price": price,
        })
        assert response.status_code == 200

    def quotes(**overrides: object) -> dict:
        response = client.post("/api/v1/grocery", json={"recipe_ids": ["oss_fanqiechaodan"], **overrides})
        assert response.status_code == 200
        return {quote["platform_id"]: quote for quote in response.json()["platform_quotes"]}

    calibrate("番茄", 500, "g", 19.9)
    calibrate("鸡蛋", 6, "个", 5.9)
    baseline = quotes()
    dingdong = baseline["dingdong"]
    assert (dingdong["estimated_checkout_basket_total"], dingdong["checkout_free_shipping_gap"], dingdong["base_delivery_fee"]) == (25.8, 3.2, 3.5)
    assert dingdong["filler_suggestions"]
    enoki, noodles, milk = dingdong["smart_fillers"]
    assert enoki == {
        "name": "金针菇", "search_keyword": "金针菇", "pack_label": "150g/盒", "estimated_price": 3.2,
        "fee_saved": 3.5, "net_extra_cost": -0.3, "reason": "凑单倒省 ¥0.3 · 白拿金针菇还免 ¥3.5 运费！",
    }
    assert (noodles["name"], noodles["estimated_price"], noodles["net_extra_cost"]) == ("挂面", 4.5, 1.0)
    assert noodles["reason"] == "仅多花 ¥1.0 即可免 ¥3.5 运费"
    assert (milk["name"], milk["estimated_price"]) == ("纯牛奶", 6.8)
    assert baseline["duoduo"]["smart_fillers"] == []

    scaled = quotes(city_tier_factor=1.2)["dingdong"]["smart_fillers"]
    assert (scaled[0]["name"], scaled[0]["estimated_price"]) == ("金针菇", 3.52)

    member = quotes(member_platforms=["dingdong"])["dingdong"]
    assert member["member_benefit_applied"] and member["estimated_checkout_basket_total"] == 25.8
    assert member["smart_fillers"] == []
    assert all(quote["smart_fillers"] == [] for quote in quotes(recipe_ids=[]).values())

    calibrate("番茄", 500, "g", 23.1)
    threshold_met = quotes()["dingdong"]
    assert threshold_met["checkout_free_shipping_gap"] == 0 and threshold_met["smart_fillers"] == []


def test_hema_membership_and_coupon_stack_on_checkout(client: TestClient) -> None:
    path = "/api/v1/grocery"
    menu = {"recipe_ids": ["oss_fanqiechaodan"], "city": "上海"}

    def quotes(**offers: object) -> dict[str, dict]:
        response = client.post(path, json={**menu, **offers})
        assert response.status_code == 200
        return {quote["platform_id"]: quote for quote in response.json()["platform_quotes"]}

    baseline = quotes()
    assert quotes(member_platforms=[], platform_coupons={}) == baseline
    member = quotes(member_platforms=["hema"])["hema"]
    hema = quotes(member_platforms=["hema"], platform_coupons={"hema": 5.0})["hema"]
    assert hema["estimated_checkout_basket_total"] == baseline["hema"]["estimated_checkout_basket_total"]
    assert hema["estimated_checkout_payable_total"] == pytest.approx(member["estimated_checkout_payable_total"] - 5)
    assert member["estimated_checkout_payable_total"] < baseline["hema"]["estimated_checkout_payable_total"]
    assert hema["coupon_discount_amount"] == pytest.approx(baseline["hema"]["estimated_checkout_payable_total"] - hema["estimated_checkout_payable_total"])
    assert hema["member_benefit_applied"] is True
    assert "盒马X会员免邮+9.2折+红包已省" in hema["benefit_summary"]
    assert (hema["delivery_threshold"], hema["base_delivery_fee"], hema["checkout_free_shipping_gap"]) == (0, 0, 0)
    assert hema["filler_suggestions"] == []
    quotes_with_large_coupon = quotes(member_platforms=["hema", "qixian"], platform_coupons={"hema": 50, "qixian": 50})
    assert quotes_with_large_coupon["hema"]["estimated_checkout_payable_total"] == .01
    assert quotes_with_large_coupon["qixian"]["estimated_checkout_payable_total"] == 2.01

    empty = client.post(path, json={**menu, "recipe_ids": [], "member_platforms": ["hema"], "platform_coupons": {"hema": 50}})
    assert empty.status_code == 200
    hema_empty = next(quote for quote in empty.json()["platform_quotes"] if quote["platform_id"] == "hema")
    assert (hema_empty["estimated_checkout_payable_total"], hema_empty["member_benefit_applied"], hema_empty["benefit_summary"]) == (0, False, "")
    assert hema_empty["coupon_discount_amount"] == 0


@pytest.mark.parametrize("basket", [12, 15, 29, 39])
def test_six_platform_member_pricing_at_order_thresholds(client: TestClient, basket: int) -> None:
    assert client.post("/api/v1/prices/calibrations", json={
        "ingredient_name": "番茄", "pack_size": 500, "pack_unit": "g", "pack_price": basket,
    }).status_code == 200
    response = client.post("/api/v1/grocery", json={
        "recipe_ids": ["oss_fanqiechaodan"], "excluded_ingredient_ids": ["egg"], "city": "广州", "member_platforms": sorted(_SHOPPING_PLATFORMS),
    })
    assert response.status_code == 200
    result = response.json()
    quotes = {quote["platform_id"]: quote for quote in result["platform_quotes"]}
    assert {quote["estimated_checkout_basket_total"] for quote in quotes.values()} == {basket}
    expected = {
        "dingdong": basket * .96, "hema": basket * .92, "pupu": basket * .97,
        "qixian": basket * .95 + (2 if basket < 39 else 0),
        "xiaoxiang": basket - (3 if basket >= 29 else 0), "duoduo": basket - (2 if basket >= 15 else 0),
    }
    assert {pid: quote["estimated_checkout_payable_total"] for pid, quote in quotes.items()} == pytest.approx(expected)
    assert quotes["duoduo"]["member_benefit_applied"] is (basket >= 15)
    assert result["best_buy_strategy"]["next_day_payable_total"] == expected["duoduo"]


def test_dingdong_membership_changes_the_split_recommendation(client: TestClient) -> None:
    platform_prices = {"xiaoxiang": (5, 6), "dingdong": (40, 5), "hema": (40, 40), "pupu": (40, 40), "qixian": (50, 50)}
    for platform_id, (tomato, eggs) in platform_prices.items():
        for name, size, unit, price in (("番茄", 500, "g", tomato), ("鸡蛋", 6, "个", eggs)):
            assert client.post("/api/v1/prices/calibrations", json={
                "platform_id": platform_id, "ingredient_name": name, "pack_size": size, "pack_unit": unit, "pack_price": price,
            }).status_code == 200
    menu = {"recipe_ids": ["oss_fanqiechaodan"], "city": "广州"}

    def strategy(**offers: object) -> dict:
        response = client.post("/api/v1/grocery", json={**menu, **offers})
        assert response.status_code == 200
        return response.json()["best_buy_strategy"]

    baseline = strategy()
    discounted = strategy(member_platforms=["dingdong"])
    assert baseline["recommended_mode"] == "single_platform"
    assert baseline["split_total_payable"] == 16.5
    assert baseline["best_single_payable_total"] == discounted["best_single_payable_total"] == 14.0
    assert discounted["recommended_mode"] == "split_order"
    assert discounted["split_total_payable"] == 12.8
    assert discounted["split_saves_vs_single"] == 1.2
    dingdong = next(leg for leg in discounted["split_legs"] if leg["platform_id"] == "dingdong")
    assert (dingdong["estimated_checkout_basket_total"], dingdong["estimated_checkout_payable_total"]) == (5.0, 4.8)
    assert dingdong["delivery_fee"] == dingdong["free_shipping_gap"] == 0
    assert "拆单合计运费 ¥3.00，与一站购运费相同" in discounted["reason"]

    # The coupon makes a platform with higher pre-discount pack prices useful in the split.
    coupon_split = strategy(member_platforms=["hema"], platform_coupons={"hema": 50})
    assert coupon_split["best_single_payable_total"] == 14.0
    assert coupon_split["split_total_payable"] == 8.01
    hema = next(leg for leg in coupon_split["split_legs"] if leg["platform_id"] == "hema")
    assert (hema["item_names"], hema["estimated_checkout_payable_total"]) == (["鲜鸡蛋"], .01)


@pytest.mark.parametrize("item_count", [30, 40])
def test_weekly_grocery_split_with_five_memberships_and_large_coupons(monkeypatch: pytest.MonkeyPatch, item_count: int) -> None:
    template = get_all_recipes()[0]
    ingredients = [IngredientItem(
        ingredient_id=str(index), name=f"周计划食材{index}", category="新鲜蔬菜", amount=100, unit="g", ref_price_per_unit=.02,
    ) for index in range(item_count)]
    recipes = [template.model_copy(update={"id": f"weekly-{day}", "ingredients": ingredients[day::5]}) for day in range(5)]
    monkeypatch.setattr(engine, "get_all_recipes", lambda store=None: recipes)

    class WeeklyPrices(AffiliatePriceAdapter):
        def fetch_pack(self, ingredient: IngredientItem, platform_id: PricePlatformId, api_key: str) -> RetailPackQuote:
            price = 1.9 + (int(ingredient.ingredient_id) * 73 % 53) / 100
            return RetailPackQuote(PackSpec(100, "g", "份"), price)

    platforms = ["xiaoxiang", "dingdong", "hema", "pupu", "qixian"]
    adapter = WeeklyPrices(dict.fromkeys(platforms, "test-key"))
    req = GroceryListRequest(
        recipe_ids=[recipe.id for recipe in recipes], plan_days=5, servings=template.base_servings,
        city="广州", member_platforms=platforms, platform_coupons=dict.fromkeys(platforms, 50),
    )
    start = perf_counter()
    grocery = engine.merge_grocery(req, affiliate_adapter=adapter)
    assert perf_counter() - start < .5

    strategy = grocery.best_buy_strategy
    assert len(grocery.items) == item_count
    assert strategy.recommended_mode == "split_order"
    assert len({leg.platform_id for leg in strategy.split_legs}) == 2
    assert sorted(name for leg in strategy.split_legs for name in leg.item_names) == sorted(item.name for item in grocery.items)
    # Each nonempty leg has a one-cent goods floor. Two legs at that floor are globally optimal.
    assert [leg.estimated_checkout_payable_total for leg in strategy.split_legs] == [.01, .01]
    assert strategy.split_total_payable == .02 < strategy.best_single_payable_total
    assert grocery.wet_market_benchmark.best_instant_payable_total == strategy.split_total_payable
    assert grocery.takeout_comparison.self_cook_cost == strategy.split_total_payable


@pytest.mark.parametrize("coupon", [-.01, 50.01, math.nan, math.inf, -math.inf])
def test_grocery_rejects_invalid_platform_coupons(client: TestClient, coupon: float) -> None:
    response = client.post("/api/v1/grocery", headers={"Content-Type": "application/json"}, content=json.dumps({
        "recipe_ids": ["oss_fanqiechaodan"], "platform_coupons": {"hema": coupon},
    }))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "platform_coupons", "hema"]


@pytest.mark.parametrize(("path", "body"), [
    ("/api/v1/plans/blind-box", {}),
    ("/api/v1/recipes/oss_fanqiechaodan/compare", {}),
    ("/api/v1/ai/inspire", {"prompt": "两人晚餐"}),
])
@pytest.mark.parametrize("coupon", [-.01, 50.01, math.nan, math.inf])
def test_other_checkout_pages_reject_invalid_platform_coupons(client: TestClient, path: str, body: dict, coupon: float) -> None:
    response = client.post(path, headers={"Content-Type": "application/json"}, content=json.dumps({**body, "platform_coupons": {"hema": coupon}}))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "platform_coupons", "hema"]


@pytest.mark.parametrize("plan_days", [None, 1, 2, 3, 5])
def test_procurement_batches_by_shelf_life(client: TestClient, plan_days: int | None) -> None:
    payload: dict[str, list[str] | int] = {"recipe_ids": [
        "oss_suanrongshengcai", "oss_qingzhengluyu", "oss_suanlatudousi", "oss_hongshaorou", "oss_fanqiechaodan", "oss_mapodoufu",
    ]}
    if plan_days is not None:
        payload["plan_days"] = plan_days
    response = client.post("/api/v1/grocery", json=payload)
    assert response.status_code == 200
    grocery = response.json()
    batches = grocery["procurement_batches"]
    weekly = plan_days is not None and plan_days >= 3
    assert [batch["batch_id"] for batch in batches] == (["buy_now", "midweek_topup"] if weekly else ["buy_now"])

    items = {item["ingredient_id"]: item for item in grocery["items"]}
    expected_storage = {
        "lettuce": (2, "冷藏 1-2 天尽早吃"),
        "sea_bass": (1, "建议当天烹制，未用需冷冻"),
        "potato": (10, "阴凉或冷藏可存 10 天+"),
        "pork_belly": (7, "按顿分装冷冻可存 14 天"),
        "soft_tofu": (3, "冷藏 3-4 天保鲜"),
        "tomato": (4, "冷藏 3-4 天保鲜"),
        "egg": (14, "阴凉或冷藏可存 10 天+"),
    }
    for ingredient_id, storage in expected_storage.items():
        item = items[ingredient_id]
        assert (item["shelf_life_days"], item["storage_tip"]) == storage
        assert item["buy_batch"] == ("midweek_topup" if weekly and storage[0] <= 3 else "buy_now")
    assert all(item["storage_tip"] for item in [*items.values(), *grocery["pantry_staples_folded"]])
    for batch in batches:
        batch_items = [item for item in items.values() if item["buy_batch"] == batch["batch_id"]]
        assert batch["item_names"] == [item["name"] for item in batch_items]
        assert batch["estimated_checkout_total"] == pytest.approx(sum(item["estimated_pack_cost"] for item in batch_items))
    assert sum(batch["estimated_checkout_total"] for batch in batches) == pytest.approx(grocery["estimated_checkout_total"])
    if weekly:
        assert batches[0]["title"] == "🛒 今日先买 / 耐放囤货"
        assert batches[0]["recommended_channel_hint"] == "耐放与肉蛋走多多买菜次日自提更省钱"
        assert batches[1]["title"] == "🌿 周中补买鲜菜（防发黄）"
        assert batches[1]["recommended_channel_hint"] == "周三下班走即时达补买新鲜绿叶与鲜品，零浪费"


def test_weekly_procurement_uses_earliest_recipe_day(client: TestClient) -> None:
    fish, lettuce = "oss_qingzhengluyu", "oss_suanrongshengcai"
    early_tofu, late_tofu = "oss_mapodoufu", "oss_fanqiedoufujuntang"
    path = "/api/v1/grocery"
    payload = {"plan_days": 7, "recipe_ids": [lettuce, fish, late_tofu, early_tofu], "recipe_day_map": {fish: 1, lettuce: 4, late_tofu: 3, early_tofu: 2}}
    response = client.post(path, json=payload)
    assert response.status_code == 200
    grocery = response.json()
    items = {item["ingredient_id"]: item for item in grocery["items"]}
    batches = {batch["batch_id"]: batch for batch in grocery["procurement_batches"]}
    assert items["sea_bass"]["buy_batch"] == "buy_now"
    assert items["lettuce"]["buy_batch"] == "midweek_topup"
    assert items["sea_bass"]["name"] in batches["buy_now"]["item_names"]
    assert items["lettuce"]["name"] in batches["midweek_topup"]["item_names"]
    assert len(items["soft_tofu"]["used_in_dishes"]) == 2
    assert items["soft_tofu"]["buy_batch"] == "buy_now"

    unscheduled = client.post(path, json={**payload, "recipe_day_map": {lettuce: 4}})
    assert unscheduled.status_code == 200
    assert next(item for item in unscheduled.json()["items"] if item["ingredient_id"] == "sea_bass")["buy_batch"] == "buy_now"

    for invalid_map in ({fish: 9}, {fish: 0}, {fish: True}, {str(i): 1 for i in range(61)}):
        invalid = client.post(path, json={**payload, "recipe_day_map": invalid_map})
        assert invalid.status_code == 422
        assert invalid.json()["detail"][0]["loc"][:2] == ["body", "recipe_day_map"]


def test_weekly_procurement_counts_only_ingredients_to_buy(client: TestClient) -> None:
    payload = {"plan_days": 5, "recipe_ids": ["oss_suanrongshengcai"], "pantry_ingredients": ["生菜"]}
    response = client.post("/api/v1/grocery", json=payload)
    assert response.status_code == 200
    grocery = response.json()
    lettuce, = grocery["items"]
    assert lettuce["in_fridge"] and lettuce["storage_tip"]
    assert grocery["procurement_batches"] == []

    response = client.post("/api/v1/grocery", json={**payload, "recipe_ids": [*payload["recipe_ids"], "oss_suanlatudousi"]})
    assert response.status_code == 200
    buy_now, topup = response.json()["procurement_batches"]
    assert buy_now["batch_id"] == "buy_now" and buy_now["estimated_checkout_total"] > 0
    assert lettuce["name"] not in buy_now["item_names"]
    assert topup["batch_id"] == "midweek_topup" and topup["item_names"] == [] and topup["estimated_checkout_total"] == 0


def test_next_day_pickup_quotes_and_opt_out(client: TestClient) -> None:
    payload = {"recipe_ids": ["oss_fanqiechaodan", "oss_hongshaorou", "oss_mapodoufu"]}
    response = client.post("/api/v1/grocery", json=payload)
    assert response.status_code == 200
    grocery = response.json()
    quotes = {quote["platform_id"]: quote for quote in grocery["platform_quotes"]}
    assert quotes.keys() == _SHOPPING_PLATFORMS
    pickup = quotes["duoduo"]
    assert pickup["is_covered_in_city"] and pickup["fulfillment_mode"] == "next_day_pickup"
    assert pickup["platform_name"] == "多多买菜(次日自提)"
    assert pickup["delivery_eta_label"] == "次日16点小区自提 · 0门槛"
    assert pickup["promo_tag"] == "次日自提·0元起送极致低价"
    assert (pickup["jump_mode"], pickup["wx_app_id"], pickup["wx_path"]) == ("wx_miniprogram", "wx325405523b26728b", "pages/index/index")
    assert pickup["delivery_threshold"] == pickup["base_delivery_fee"] == pickup["checkout_free_shipping_gap"] == 0
    assert pickup["filler_suggestions"] == []
    assert 0 < pickup["estimated_checkout_payable_total"] == pickup["estimated_checkout_basket_total"]
    assert 0 < pickup["estimated_payable_total"] == pickup["estimated_basket_total"]
    assert "无需运费" in pickup["relay_instruction"]
    items = {item["ingredient_id"]: item for item in grocery["items"]}
    for ingredient_id, factor in {"tomato": .80, "egg": .82, "soft_tofu": .84, "pork_belly": .86}.items():
        item = items[ingredient_id]
        assert item["platform_pack_prices"]["duoduo"] == round(item["unit_price_ref"] * item["pack_size"] * factor, 2)
    strategy = grocery["best_buy_strategy"]
    assert strategy["next_day_platform_name"] == pickup["platform_name"]
    assert strategy["next_day_payable_total"] == pickup["estimated_checkout_payable_total"]
    assert strategy["next_day_extra_savings"] == pytest.approx(strategy["best_single_payable_total"] - strategy["next_day_payable_total"])

    instant = client.post("/api/v1/grocery", json={**payload, "include_next_day": False}).json()
    assert instant["platform_quotes"] == [quote for quote in grocery["platform_quotes"] if quote["platform_id"] != "duoduo"]
    assert all("duoduo" not in item["platform_pack_prices"] for item in instant["items"])
    assert {key: value for key, value in instant["best_buy_strategy"].items() if not key.startswith("next_day_")} == {
        key: value for key, value in strategy.items() if not key.startswith("next_day_")
    }
    assert instant["best_buy_strategy"]["next_day_platform_id"] is None
    assert instant["best_buy_strategy"]["next_day_extra_savings"] == 0
    export = client.post("/api/v1/grocery/export-agent-task", json={**payload, "target_platform": "duoduo", "include_next_day": False})
    assert export.status_code == 200 and export.json()["target_platform"] == "duoduo"

    ready_to_cook_ids = ["oss_tudouniunan"]
    partial = client.post("/api/v1/grocery", json={
        "recipe_ids": ["oss_fanqiechaodan", *ready_to_cook_ids], "ready_to_cook_recipe_ids": ready_to_cook_ids,
    }).json()
    assert partial["best_buy_strategy"]["next_day_platform_id"] is None
    partial_pickup = next(quote for quote in partial["platform_quotes"] if quote["platform_id"] == "duoduo")
    assert "缺少所选净菜" in partial_pickup["relay_instruction"]


@pytest.mark.parametrize(("merchant", "platform_id", "budget_text", "budget"), [
    ("小象", "xiaoxiang", "35元以内", 35), ("美团", "xiaoxiang", "预算30", 30),
    ("叮咚", "dingdong", "预算控制在３５．５元", 35.5), ("盒马", "hema", "最多25元", 25),
    ("朴朴", "pupu", "不超过30块", 30), ("七鲜", "qixian", "30块钱以下", 30),
    ("京东", "qixian", "预算：¥23.50", 23.5), ("多多", "duoduo", "9块以内", 9),
    ("拼多多", "duoduo", "30元封顶", 30),
    ("小象也行，但不用盒马，优先用朴朴", "pupu", "不超过30块", 30),
])
def test_ai_inspire_fallback_matches_platform_checkout(client: TestClient, merchant: str, platform_id: str, budget_text: str, budget: float) -> None:
    response = client.post("/api/v1/ai/inspire", json={"prompt": f"2人想在{merchant}买菜，{budget_text}，蛋白质丰富的家常晚餐"})
    assert response.status_code == 200
    inspire = response.json()
    parsed = inspire["parsed_request"]
    assert inspire["dispatch_mode"] == "smart_fallback"
    assert parsed["budget_per_meal"] == budget
    assert inspire["preferred_platform_id"] == platform_id
    recipe_ids = [dish["recipe_id"] for dish in inspire["plan"]["days"][0]["dishes"]]
    grocery = client.post("/api/v1/grocery", json={"recipe_ids": recipe_ids, "servings": 2, "pantry_ingredients": parsed["pantry_ingredients"]}).json()
    quote = next(quote for quote in grocery["platform_quotes"] if quote["platform_id"] == platform_id)
    assert inspire["preferred_platform_name"] == quote["platform_name"]
    summary = inspire["estimated_best_platform_summary"]
    assert summary.startswith(f"{quote['platform_name']}包装预估 ¥{quote['estimated_checkout_payable_total']:.2f}")
    assert summary in inspire["chef_message"]
    if quote["estimated_checkout_payable_total"] > budget:
        assert f"预算多 ¥{quote['estimated_checkout_payable_total'] - budget:.2f}" in inspire["chef_message"]


@pytest.mark.parametrize("live", [False, True], ids=["fallback", "live-and-cache"])
def test_ai_inspire_with_offers_matches_grocery_checkout(client: TestClient, monkeypatch: pytest.MonkeyPatch, live: bool) -> None:
    llm = client.app.state.llm
    monkeypatch.setattr(llm, "_can_dispatch_live", lambda: live)
    monkeypatch.setattr(llm, "_dispatch_chat_json", lambda *args, **kwargs: ({"servings": 2}, "codex_pool"))
    payload = {"prompt": "两个人在盒马买菜，预算100元", "city": "上海"}
    membership = {"member_platforms": ["hema"]}
    offers = {**membership, "platform_coupons": {"hema": 5.0}}
    payables = []
    quoted_menus = []
    modes = ("live_llm", "live_llm", "live_llm", "cache_hit") if live else ("smart_fallback",) * 4

    for checkout_offers, mode in zip(({}, membership, offers, offers), modes, strict=True):
        response = client.post("/api/v1/ai/inspire", json={**payload, **checkout_offers})
        assert response.status_code == 200
        inspire = response.json()
        assert inspire["dispatch_mode"] == mode
        parsed, plan = inspire["parsed_request"], inspire["plan"]
        dishes = plan["days"][0]["dishes"]
        recipe_ids = [dish["recipe_id"] for dish in dishes]
        quoted_menus.append(recipe_ids)
        grocery_response = client.post("/api/v1/grocery", json={
            "city": parsed["city"], "recipe_ids": recipe_ids, "servings": plan["servings"], "pantry_ingredients": parsed["pantry_ingredients"],
            "ready_to_cook_recipe_ids": [dish["recipe_id"] for dish in dishes if dish["use_ready_to_cook"]], **checkout_offers,
        })
        assert grocery_response.status_code == 200
        hema = next(quote for quote in grocery_response.json()["platform_quotes"] if quote["platform_id"] == "hema")
        payable = hema["estimated_checkout_payable_total"]
        payables.append(payable)
        summary = inspire["estimated_best_platform_summary"]
        assert summary.startswith(f"{hema['platform_name']}包装预估 ¥{payable:.2f}（")
        assert hema["benefit_summary"] in summary
        assert summary in inspire["chef_message"]

    assert all(recipe_ids == quoted_menus[0] for recipe_ids in quoted_menus)
    assert payables[0] > payables[1] > payables[2] == payables[3]


def test_ai_inspire_ignores_ingredient_counts_and_declined_platforms(client: TestClient) -> None:
    response = client.post("/api/v1/ai/inspire", json={"prompt": "最多2人，冰箱有豆腐2块，别在朴朴下单，可以在叮咚买菜"})
    assert response.status_code == 200
    inspire = response.json()
    assert inspire["parsed_request"]["budget_per_meal"] == 65
    assert inspire["preferred_platform_id"] == "dingdong"


@pytest.mark.parametrize(("prompt", "pantry", "desired"), [
    ("今晚想吃番茄土豆炖牛腩", [], {"番茄", "土豆", "牛腩"}),
    ("冰箱里还剩番茄和鸡蛋", ["番茄", "鸡蛋"], set()),
    ("家里剩西红柿和鸡蛋 要吃土豆炖牛腩", ["番茄", "鸡蛋"], {"土豆", "牛腩"}),
    ("现有番茄，清冰箱鸡蛋，来道土豆炖牛腩", ["番茄", "鸡蛋"], {"土豆", "牛腩"}),
    ("做个番茄炖牛腩，冰箱里没有牛腩", [], {"番茄", "牛腩"}),
])
def test_ai_inspire_distinguishes_explicit_stock_from_desired_ingredients(client: TestClient, prompt: str, pantry: list[str], desired: set[str]) -> None:
    response = client.post("/api/v1/ai/inspire", json={"prompt": prompt})
    assert response.status_code == 200
    inspire = response.json()
    assert inspire["parsed_request"]["pantry_ingredients"] == pantry
    assert set(inspire["parsed_request"]["preferred_flavors"]) == desired
    if not pantry:
        assert not inspire["plan"]["days"][0]["fridge_hits"]
        assert "¥" in inspire["estimated_best_platform_summary"]


def test_ai_inspire_filters_unstated_pantry_in_live_and_cached_intent(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    llm = client.app.state.llm
    monkeypatch.setattr(llm, "_can_dispatch_live", lambda: True)
    monkeypatch.setattr(llm, "_dispatch_chat_json", lambda *args, **kwargs: ({"pantry_ingredients": ["口蘑", "牛腩", "土豆"]}, "codex_pool"))
    payload = {"prompt": "冰箱有鸡蛋和口蘑，想吃土豆炖牛腩"}

    for mode in ("live_llm", "cache_hit"):
        response = client.post("/api/v1/ai/inspire", json=payload).json()
        assert response["dispatch_mode"] == mode
        assert response["parsed_request"]["pantry_ingredients"] == ["鸡蛋", "口蘑"]
        assert set(response["parsed_request"]["preferred_flavors"]) == {"土豆", "牛腩"}


@pytest.mark.parametrize("live", [False, True], ids=["fallback", "live-and-cache"])
def test_ai_inspire_uses_amap_location_in_plan_and_checkout(client: TestClient, monkeypatch: pytest.MonkeyPatch, live: bool) -> None:
    llm = client.app.state.llm
    monkeypatch.setattr(llm, "_can_dispatch_live", lambda: live)
    monkeypatch.setattr(llm, "_dispatch_chat_json", lambda *args, **kwargs: ({"servings": 2}, "codex_pool"))
    location = {"city": "上海", "poi_name": "世纪花苑", "district": "静安区", "lat": 31.272381, "lng": 121.433584}

    for mode in (("live_llm", "cache_hit") if live else ("smart_fallback",)):
        response = client.post("/api/v1/ai/inspire", json={"prompt": "两个人在小象买菜，预算100元", **location})
        assert response.status_code == 200
        inspire = response.json()
        assert inspire["dispatch_mode"] == mode
        assert {key: inspire["parsed_request"][key] for key in location} == location
        plan = inspire["plan"]["days"][0]
        assert plan["weather_context"].startswith("上海 ·")
        recipes = {recipe.id: recipe for recipe in get_all_recipes(client.app.state.store)}
        expected_plan_cost = sum(
            scale_recipe(recipes[dish["recipe_id"]], dish["servings"], city_tier_factor=1.227).estimated_dish_cost for dish in plan["dishes"]
        )
        assert plan["total_estimated_cost"] == pytest.approx(expected_plan_cost)
        request = {
            "recipe_ids": [dish["recipe_id"] for dish in plan["dishes"]],
            "ready_to_cook_recipe_ids": [dish["recipe_id"] for dish in plan["dishes"] if dish["use_ready_to_cook"]],
            "servings": inspire["plan"]["servings"],
        }
        central = client.post("/api/v1/grocery", json={**request, **location}).json()
        outer = client.post("/api/v1/grocery", json={**request, "city": "上海", "district": "崇明区"}).json()
        assert "静安区 · 世纪花苑 · 商圈系数 ×1.227" in central["location_summary"]
        central_quote, outer_quote = (next(q for q in result["platform_quotes"] if q["platform_id"] == "xiaoxiang") for result in (central, outer))
        assert central_quote["estimated_checkout_payable_total"] > outer_quote["estimated_checkout_payable_total"]
        assert f"¥{central_quote['estimated_checkout_payable_total']:.2f}" in inspire["estimated_best_platform_summary"]


@pytest.mark.parametrize(("field", "value"), [("lat", 91), ("lng", -181), ("lat", "NaN"), ("lng", "Inf")])
def test_ai_inspire_rejects_invalid_location_coordinates(client: TestClient, field: str, value: float | str) -> None:
    response = client.post("/api/v1/ai/inspire", json={"prompt": "两人家常晚餐", field: value})
    assert response.status_code == 422


def test_grocery_coverage_and_weather_delay_at_selected_address(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    location = {"city": "上海", "district": "浦东新区", "lat": 31.23, "lng": 121.47}
    for name, price in (("番茄", 1), ("鸡蛋", 1)):
        assert client.post("/api/v1/prices/calibrations", json={
            "platform_id": "pupu", "ingredient_name": name, "pack_size": 500 if name == "番茄" else 6,
            "pack_unit": "g" if name == "番茄" else "个", "pack_price": price,
        }).status_code == 200
    menu = {"recipe_ids": ["oss_fanqiechaodan"], **location}
    before = {q["platform_id"]: q for q in client.post("/api/v1/grocery", json=menu).json()["platform_quotes"]}
    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(lambda request: httpx.Response(200, json={
        "current": {"temperature_2m": 16, "weather_code": 63, "precipitation": 2},
    })))
    weather = client.get("/api/v1/location/factor", params=location).json()
    assert weather["weather_label"] == "中雨"

    grocery = client.post("/api/v1/grocery", json=menu).json()
    quotes = grocery["platform_quotes"]
    assert quotes[-1]["platform_id"] == "pupu"
    assert not quotes[-1]["is_covered_in_city"]
    assert quotes[-1]["estimated_delivery_minutes"] == 0
    assert quotes[-1]["estimated_checkout_payable_total"] < quotes[0]["estimated_checkout_payable_total"]
    assert grocery["best_buy_strategy"]["best_single_platform_id"] == quotes[0]["platform_id"]
    for quote in quotes[:-1]:
        previous = before[quote["platform_id"]]
        if quote["fulfillment_mode"] == "instant":
            assert quote["estimated_delivery_minutes"] == previous["estimated_delivery_minutes"] + 15
            assert "配送可能延迟" in quote["relay_instruction"]
        else:
            assert quote["estimated_delivery_minutes"] == previous["estimated_delivery_minutes"]
            assert quote["delivery_eta_label"] == previous["delivery_eta_label"]
    for item in grocery["items"]:
        covered_pack_costs = [
            item["platform_pack_costs"][quote["platform_id"]] for quote in quotes if quote["is_covered_in_city"] and quote["fulfillment_mode"] == "instant"
        ]
        assert item["cheapest_pack_price"] == min(covered_pack_costs)
        assert item["max_pack_price"] == max(covered_pack_costs)
    qixian = next(quote for quote in quotes if quote["platform_id"] == "qixian")
    assert (qixian["wx_app_id"], qixian["delivery_threshold"], qixian["base_delivery_fee"]) == ("wx217b7e5f2335e28d", 39, 5)


def test_best_value_dishes_budget_ranking_and_fridge(client: TestClient) -> None:
    path = "/api/v1/recipes/best-value"
    place = {"city": "广州", "district": "天河区", "poi_name": "珠江新城"}
    dish_id = "oss_fanqiechaodan"
    params = {**place, "servings": 2, "limit": 500}
    response = client.get(path, params=params)
    assert response.status_code == 200
    ranked = response.json()
    assert ranked == client.get(path, params=params).json()
    assert (ranked["city_name"], ranked["servings"], ranked["source_filter"]) == ("广州", 2, None)
    assert ranked["dietary_goal"] == "all"
    assert ranked == client.get(path, params={**params, "dietary_goal": "all"}).json()
    items = ranked["items"]
    assert len(items) > 2
    assert [item["value_score"] for item in items] == sorted((item["value_score"] for item in items), reverse=True)
    assert all(0 <= item["value_score"] <= 100 and item["value_label"] for item in items)
    assert client.get(path, params={**params, "limit": 2}).json()["items"] == items[:2]

    dish = next(item for item in items if item["recipe_id"] == dish_id)
    grocery = client.post("/api/v1/grocery", json={"recipe_ids": [dish_id], **place}).json()["best_buy_strategy"]
    assert dish["cheapest_platform_name"] == grocery["best_single_platform_name"]
    assert dish["cheapest_platform_id"] == grocery["best_single_platform_id"]
    assert dish["estimated_checkout_payable_total"] == dish["cheapest_dish_cost"] == grocery["best_single_payable_total"]
    assert dish["estimated_protein_grams"] == pytest.approx(3 * 6.5 + 320 * .02)
    assert dish["protein_per_rmb"] == round(dish["estimated_protein_grams"] / max(dish["cheapest_dish_cost"], 1.0), 2)
    assert dish["dietary_tags"] == ["高蛋白", "控糖低碳", "老少皆宜", "15分钟快手"]
    assert dish["savings_vs_highest"] == grocery["savings_vs_highest"]
    scores = {rating["source"]: rating["score"] for rating in dish["social_ratings"]}
    assert scores.keys() == {"xiaohongshu", "dianping", "xiachufang"}
    assert all(0 <= score <= 100 for score in scores.values())
    source_filtered = client.get(path, params={**params, "source_filter": "xiaohongshu"}).json()
    assert source_filtered["source_filter"] == "xiaohongshu"
    assert dish in source_filtered["items"]
    assert all(next(r["score"] for r in item["social_ratings"] if r["source"] == "xiaohongshu") >= 85 for item in source_filtered["items"])
    budget = dish["estimated_checkout_payable_total"]
    assert dish in client.get(path, params={**params, "budget_max": budget}).json()["items"]
    below = client.get(path, params={**params, "budget_max": budget - .01}).json()["items"]
    assert dish not in below and all(item["estimated_checkout_payable_total"] < budget for item in below)
    assert client.get(path, params={**params, "source_filter": "missing"}).status_code == 422

    catalog_dish, = client.get("/api/v1/recipes", params={"q": dish["name"]}).json()
    assert catalog_dish["social_ratings"] == dish["social_ratings"]
    assert catalog_dish["value_score"] > 0
    planned = client.post("/api/v1/plans/generate", json={"preset_id": "best_value", **place}).json()["days"][0]["dishes"]
    assert planned and all(item["value_score"] > 0 and item["social_ratings"] for item in planned)

    for name, amount, unit in (("番茄", 400, "g"), ("鸡蛋", 6, "个")):
        assert client.post("/api/v1/fridge", json={"name": name, "amount": amount, "unit": unit}).status_code == 200
    stocked = client.get(path, params={**params, "budget_max": 0}).json()["items"]
    stocked_dish = next(item for item in stocked if item["recipe_id"] == dish_id)
    assert stocked_dish["cheapest_dish_cost"] == 0
    assert stocked_dish["fridge_coverage_ratio"] == 1
    assert stocked_dish["value_score"] > dish["value_score"]
    assert stocked_dish["estimated_protein_grams"] == stocked_dish["protein_per_rmb"] == dish["estimated_protein_grams"]
    no_checkout = client.post("/api/v1/grocery", json={"recipe_ids": [dish_id], **place}).json()["best_buy_strategy"]
    assert no_checkout["best_single_payable_total"] == 0 and no_checkout["split_legs"] == []


@pytest.mark.parametrize(("month", "season_name", "icon", "tag", "produce", "off_season"), [
    (1, "冬季", "❄️", "冬季应季平价", {"白萝卜", "排骨", "肥牛", "豆腐"}, "丝瓜"),
    (4, "春季", "🌱", "春季鲜嫩应季", {"韭菜", "菜心", "荷兰豆", "鲜虾"}, "白萝卜"),
    (7, "夏季", "☀️", "夏季清爽应季", {"丝瓜", "番茄", "豆角", "青椒"}, "韭菜"),
    (10, "秋季", "🍂", "秋季润燥应季", {"莲藕", "杏鲍菇", "甜玉米", "香菇"}, "丝瓜"),
])
def test_seasonal_highlights_by_month(
    client: TestClient, month: int, season_name: str, icon: str, tag: str, produce: set[str], off_season: str,
) -> None:
    response = client.get("/api/v1/seasonal/highlights", params={"month": month, "limit": 3})
    assert response.status_code == 200
    highlights = response.json()
    assert (highlights["month"], highlights["season_name"], highlights["season_icon"]) == (month, season_name, icon)
    assert highlights["tagline"] and produce <= set(highlights["produce_names"])
    assert off_season not in highlights["produce_names"]
    dishes = highlights["recommended_dishes"]
    assert len(dishes) == 3 and all(dish["seasonal_tag"] == tag for dish in dishes)
    ranks = [(-dish["value_score"], dish["estimated_checkout_payable_total"], dish["recipe_id"]) for dish in dishes]
    assert ranks == sorted(ranks)


def test_seasonal_highlights_rejects_invalid_month(client: TestClient) -> None:
    response = client.get("/api/v1/seasonal/highlights", params={"month": 13})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "month"]


@pytest.fixture()
def summer_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    class SummerClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 5, 31, 16, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz is not None else instant.replace(tzinfo=None)

    monkeypatch.setattr(engine, "datetime", SummerClock)


@pytest.mark.usefixtures("summer_clock")
def test_seasonal_best_value_filter_uses_china_month(client: TestClient) -> None:
    path = "/api/v1/recipes/best-value"
    place = {"city": "广州", "district": "天河区", "poi_name": "珠江新城", "servings": 3, "lat": 23.12, "lng": 113.32}
    unrestricted = client.get(path, params={**place, "limit": 500})
    filtered = client.get(path, params={**place, "limit": 8, "seasonal_only": True})
    highlights = client.get("/api/v1/seasonal/highlights", params=place)
    assert unrestricted.status_code == filtered.status_code == highlights.status_code == 200
    all_dishes = unrestricted.json()["items"]
    seasonal = filtered.json()["items"]
    assert any(not dish["seasonal_tag"] for dish in all_dishes)
    assert len(seasonal) == 8 and all(dish["seasonal_tag"] == "夏季清爽应季" for dish in seasonal)
    assert seasonal == [dish for dish in all_dishes if dish["seasonal_tag"]][:8]
    assert highlights.json()["month"] == 6
    assert highlights.json()["recommended_dishes"] == seasonal


@pytest.mark.usefixtures("summer_clock")
def test_merge_grocery_marks_seasonal_ingredients() -> None:
    grocery = engine.merge_grocery(GroceryListRequest(recipe_ids=["oss_fanqiechaodan"]))
    tags = {item.ingredient_id: item.seasonal_tag for item in grocery.items}
    assert tags["tomato"] == "当季平价"
    assert tags["egg"] == ""


@pytest.mark.usefixtures("summer_clock")
def test_planned_dish_seasonal_tag_requires_core_ingredient() -> None:
    recipe = next(recipe for recipe in get_all_recipes() if recipe.id == "oss_fanqiechaodan")
    assert scale_recipe(recipe, 2, pantry_ingredients=["番茄"]).seasonal_tag == "夏季清爽应季"
    ingredients = [item.model_copy(update={"is_optional": True}) if item.ingredient_id == "tomato" else item for item in recipe.ingredients]
    assert scale_recipe(recipe.model_copy(update={"ingredients": ingredients}), 2).seasonal_tag == ""


@pytest.mark.parametrize("servings", [1, 2])
def test_best_value_high_protein_uses_protein_per_rmb_ranking(client: TestClient, servings: int) -> None:
    response = client.get("/api/v1/recipes/best-value", params={"dietary_goal": "high_protein", "servings": servings, "limit": 500})
    assert response.status_code == 200
    ranked = response.json()
    assert ranked["dietary_goal"] == "high_protein"
    items = ranked["items"]
    assert len(items) > 2
    ranks = [(item["protein_per_rmb"], item["value_score"]) for item in items]
    assert ranks == sorted(ranks, reverse=True)
    assert all("高蛋白" in item["dietary_tags"] or item["estimated_protein_grams"] / servings >= 12 for item in items)
    tomato_eggs = next(item for item in items if item["recipe_id"] == "oss_fanqiechaodan")
    assert ("高蛋白" in tomato_eggs["dietary_tags"]) == (servings == 2)
    assert "oss_suanrongshengcai" not in {item["recipe_id"] for item in items}


@pytest.mark.parametrize(("goal", "tag", "excluded_ids"), [
    ("gentle_family", "老少皆宜", {"oss_gongbaojiding", "oss_qingjiaorousi", "oss_paocaidoufutang", "oss_suantangfeiniu"}),
    ("low_carb", "控糖低碳", {
        "priv_kelejichi", "oss_hongshaorou", "oss_suanlatudousi", "oss_suanrongwawacai", "oss_mayishangshu", "priv_huotuichaofan", "oss_congyoubanmian",
    }),
])
def test_family_dietary_goal_filters_rankings_and_plans(client: TestClient, goal: str, tag: str, excluded_ids: set[str]) -> None:
    response = client.get("/api/v1/recipes/best-value", params={"dietary_goal": goal, "limit": 500})
    assert response.status_code == 200
    ranked = response.json()
    assert ranked["dietary_goal"] == goal
    ids = {item["recipe_id"] for item in ranked["items"]}
    assert "oss_fanqiechaodan" in ids and not excluded_ids & ids
    assert all(tag in item["dietary_tags"] for item in ranked["items"])

    response = client.post("/api/v1/plans/generate", json={"dietary_goal": goal, "liked_recipe_ids": sorted(excluded_ids)})
    assert response.status_code == 200
    dishes = response.json()["days"][0]["dishes"]
    assert dishes and all(tag in dish["dietary_tags"] for dish in dishes)
    assert not excluded_ids & {dish["recipe_id"] for dish in dishes}


def test_solo_quick_dietary_goal_filters_rankings_and_prefers_quick_plans(client: TestClient) -> None:
    response = client.get("/api/v1/recipes/best-value", params={"dietary_goal": "solo_quick", "limit": 500})
    assert response.status_code == 200
    ranked = response.json()
    assert (ranked["dietary_goal"], ranked["servings"]) == ("solo_quick", 2)
    items = {item["recipe_id"]: item for item in ranked["items"]}
    assert set(items) == {
        recipe.id for recipe in get_all_recipes() if recipe.prep_complexity <= 2 and sum(step.duration_minutes for step in recipe.steps) <= 18
    }
    assert "15分钟快手" in items["oss_fanqiechaodan"]["dietary_tags"]
    assert "15分钟快手" not in items["oss_qingzhengluyu"]["dietary_tags"]

    response = client.post("/api/v1/plans/generate", json={"dietary_goal": "solo_quick", "weather_temp_c": 20})
    assert response.status_code == 200
    plan = response.json()
    assert plan["servings"] == 2
    dishes = plan["days"][0]["dishes"]
    assert dishes and all(dish["recipe_id"] in items for dish in dishes)


def test_best_value_dishes_uses_shared_menu_fridge_for_members(client: TestClient) -> None:
    owner = {"x-wx-openid": "best-value-owner"}
    member = {"x-wx-openid": "best-value-member"}
    recipe_id = "oss_fanqiechaodan"
    created = client.post(_MENUS, headers=owner, json={"title": "合租晚餐", "recipe_ids": [recipe_id]})
    assert created.status_code == 200
    menu = created.json()
    joined = client.post(f"{_MENUS}/join", headers=member, json={"invite_code": menu["invite_code"], "nickname": "小白"})
    assert joined.status_code == 200
    assert client.post("/api/v1/fridge", headers=member, json={"name": "鸡蛋", "amount": 6, "unit": "个"}).status_code == 200

    def dish_for(menu_id: str | None = None) -> dict:
        params: dict[str, str | int] = {"limit": 500}
        if menu_id is not None:
            params["menu_id"] = menu_id
        response = client.get("/api/v1/recipes/best-value", params=params, headers=member)
        assert response.status_code == 200
        return next(dish for dish in response.json()["items"] if dish["recipe_id"] == recipe_id)

    personal = dish_for()
    empty_shared = dish_for(menu["id"])
    assert empty_shared["fridge_coverage_ratio"] == 0 < personal["fridge_coverage_ratio"] < 1

    fridge_path = f"{_MENUS}/{menu['id']}/fridge"
    assert client.post(fridge_path, headers=owner, json={"name": "番茄", "amount": 2, "unit": "颗"}).status_code == 200
    shared = dish_for(menu["id"])
    assert 0 < shared["fridge_coverage_ratio"] < 1
    assert 0 < shared["estimated_checkout_payable_total"] < empty_shared["estimated_checkout_payable_total"]
    assert shared["value_score"] > empty_shared["value_score"]

    assert client.post(fridge_path, headers=owner, json={"name": "鸡蛋", "amount": 6, "unit": "个"}).status_code == 200
    stocked_shared = dish_for(menu["id"])
    assert stocked_shared["fridge_coverage_ratio"] == 1
    assert stocked_shared["estimated_checkout_payable_total"] == 0
    assert stocked_shared["value_score"] > personal["value_score"]
    assert dish_for() == personal


def test_best_value_dishes_denies_access_to_another_users_menu(client: TestClient) -> None:
    owner = {"x-wx-openid": "best-value-owner"}
    outsider = {"x-wx-openid": "best-value-outsider"}
    created = client.post(_MENUS, headers=owner, json={"title": "合租晚餐"})
    assert created.status_code == 200
    path = "/api/v1/recipes/best-value"
    assert client.get(path, params={"menu_id": created.json()["id"]}, headers=outsider).status_code == 403
    assert client.get(path, params={"menu_id": "missing-menu"}, headers=outsider).status_code == 404


def test_all_seed_recipes_have_checkout_estimates(client: TestClient) -> None:
    recipes = get_all_recipes()
    assert len({recipe.id for recipe in recipes}) == len(recipes) >= 40
    response = client.get("/api/v1/recipes/best-value", params={"city": "广州", "limit": 500})
    assert response.status_code == 200
    items = {item["recipe_id"]: item for item in response.json()["items"]}
    assert set(items) == {recipe.id for recipe in recipes}
    for item in items.values():
        assert item["cheapest_platform_id"] in _SHOPPING_PLATFORMS
        assert item["cheapest_platform_name"]
        assert 0 < item["cheapest_dish_cost"] == item["estimated_checkout_payable_total"] < math.inf


@pytest.mark.parametrize(("source", "source_label"), [
    ("xiaohongshu", "小红书爆款灵感"), ("dianping", "大众点评复刻灵感"), ("xiachufang", "下厨房高分灵感"),
], ids=["xiaohongshu", "dianping", "xiachufang"])
def test_best_value_seed_sources_use_the_cheapest_platform_checkout(client: TestClient, source: str, source_label: str) -> None:
    place = {"city": "广州", "servings": 2}
    response = client.get("/api/v1/recipes/best-value", params={**place, "source_filter": source, "limit": 500})
    assert response.status_code == 200
    ranked = response.json()
    assert ranked["source_filter"] == source
    items = {item["recipe_id"]: item for item in ranked["items"]}
    source_recipes = [recipe for recipe in get_all_recipes() if recipe.source_label == source_label]
    assert len(source_recipes) >= 5
    for recipe in source_recipes:
        item = items[recipe.id]
        assert item["source_label"] == source_label
        score = next(rating["score"] for rating in item["social_ratings"] if rating["source"] == source)
        unlabeled = scale_recipe(recipe.model_copy(update={"source_label": ""}), servings=2)
        baseline = next(rating.score for rating in unlabeled.social_ratings if rating.source == source)
        assert 85 <= score <= 100 and score > baseline

        response = client.post("/api/v1/grocery", json={**place, "recipe_ids": [recipe.id]})
        assert response.status_code == 200
        quotes = response.json()["platform_quotes"]
        assert {quote["platform_id"] for quote in quotes if quote["is_covered_in_city"]} == _SHOPPING_PLATFORMS
        cheapest = min((quote for quote in quotes if quote["fulfillment_mode"] == "instant"), key=lambda quote: quote["estimated_checkout_payable_total"])
        assert item["cheapest_platform_id"] == cheapest["platform_id"]
        assert item["cheapest_platform_name"] == cheapest["platform_name"]
        assert 0 < item["cheapest_dish_cost"] == item["estimated_checkout_payable_total"] == cheapest["estimated_checkout_payable_total"]


def test_dish_compare_reuses_six_platform_grocery_quotes(client: TestClient) -> None:
    recipe_id = "oss_tudouniunan"
    location = {"city": "深圳", "servings": 2}
    response = client.post(f"/api/v1/recipes/{recipe_id}/compare", json=location)
    assert response.status_code == 200
    dish = response.json()
    grocery = client.post("/api/v1/grocery", json={**location, "recipe_ids": [recipe_id]}).json()
    platform_quotes = {quote["platform_id"]: quote for quote in grocery["platform_quotes"]}
    assert (dish["recipe_id"], dish["dish_name"], dish["city_name"], dish["servings"]) == (recipe_id, "番茄土豆炖牛腩", "深圳", 2)
    assert dish["value_score"] > 0 and dish["value_label"] and len(dish["social_ratings"]) >= 3
    assert {quote["platform_id"] for quote in dish["platform_quotes"]} == _SHOPPING_PLATFORMS
    assert len(dish["platform_quotes"]) == 6
    totals = []
    for quote in dish["platform_quotes"]:
        grocery_quote = platform_quotes[quote["platform_id"]]
        assert quote["is_covered_in_city"] and quote["coverage_note"] and quote["estimated_delivery_minutes"] > 0
        for key in ("jump_mode", "wx_app_id", "fulfillment_mode", "delivery_eta_label"):
            assert quote[key] == grocery_quote[key]
        assert quote["delivery_eta_label"]
        assert quote["estimated_usage_cost"] == grocery_quote["estimated_basket_total"]
        assert quote["estimated_checkout_cost"] == grocery_quote["estimated_checkout_basket_total"]
        assert quote["estimated_payable_total"] == grocery_quote["estimated_checkout_payable_total"]
        assert set(quote["clipboard_text"].splitlines()) == {"谷饲牛腩块", "黄心土豆", "沙瓤番茄"}
        if quote["fulfillment_mode"] == "instant":
            totals.append(quote["estimated_payable_total"])
        else:
            assert quote["estimated_payable_total"] == quote["estimated_checkout_cost"]
            assert "自提" in quote["relay_instruction"]
    assert dish["cheapest_platform_id"] == grocery["best_buy_strategy"]["best_single_platform_id"]
    assert dish["cheapest_checkout_cost"] == min(totals)
    assert dish["highest_checkout_cost"] == max(totals)
    assert dish["savings_vs_highest"] == pytest.approx(max(totals) - min(totals))
    assert all(quote["savings_vs_highest"] == pytest.approx(max(totals) - quote["estimated_payable_total"]) for quote in dish["platform_quotes"])
    options = {option["from_ingredient_id"]: option for option in dish["substitute_options"]}
    assert len(options) == len(dish["substitute_options"])
    beef = options["beef_brisket"]
    assert beef["to_name"] == beef["search_keyword"] == "去骨鸡腿肉"
    assert beef["estimated_savings"] == pytest.approx(beef["from_cost"] - beef["to_cost"])
    assert beef["estimated_savings"] > 0.3 and "高蛋白" in beef["reason"]
    assert options["potato"]["to_name"] == "胡萝卜"
    assert dish["total_potential_substitute_savings"] == pytest.approx(sum(option["estimated_savings"] for option in options.values()))


def test_dish_compare_with_offers_matches_six_grocery_checkout_quotes(client: TestClient) -> None:
    recipe_id = "oss_fanqiechaodan"
    path = f"/api/v1/recipes/{recipe_id}/compare"
    location = {"city": "上海"}
    offers = {"member_platforms": ["hema"], "platform_coupons": {"hema": 5.0}}

    baseline = client.post(path, json=location)
    discounted = client.post(path, json={**location, **offers})
    grocery = client.post("/api/v1/grocery", json={**location, **offers, "recipe_ids": [recipe_id]})
    assert baseline.status_code == discounted.status_code == grocery.status_code == 200
    before, after, expected = ({q["platform_id"]: q for q in result.json()["platform_quotes"]} for result in (baseline, discounted, grocery))
    assert before.keys() == after.keys() == expected.keys() == _SHOPPING_PLATFORMS
    for pid, quote in after.items():
        assert quote["estimated_payable_total"] == expected[pid]["estimated_checkout_payable_total"]
        for field in ("member_benefit_applied", "coupon_discount_amount", "benefit_summary"):
            assert quote[field] == expected[pid][field]
    assert after["hema"]["estimated_payable_total"] < before["hema"]["estimated_payable_total"]
    assert after["hema"]["member_benefit_applied"] and after["hema"]["coupon_discount_amount"] > 0


def test_dish_compare_prioritizes_fridge_stock_and_menu_pack_reuse(client: TestClient) -> None:
    recipe_id = "oss_tudouniunan"
    url = f"/api/v1/recipes/{recipe_id}/compare"
    checkin = "/api/v1/grocery/checkin-fridge"
    single = {"city": "深圳", "servings": 1}
    menu = {**single, "menu_recipe_ids": [recipe_id, "oss_gongbaojiding", "oss_gongbaojiding", "missing_recipe"]}
    standalone = client.post(url, json=single).json()
    shared = client.post(url, json=menu).json()
    assert shared["platform_quotes"] == standalone["platform_quotes"]
    original, reused = standalone["substitute_options"][0], shared["substitute_options"][0]
    assert reused["from_ingredient_id"] == original["from_ingredient_id"] == "beef_brisket"
    assert reused["shared_in_menu"] and not reused["in_fridge"]
    assert reused["to_name"] == "去骨鸡腿肉" and reused["to_cost"] == 0 < original["to_cost"]
    assert reused["reason"] == "同桌其他菜复用主料，少买一盒更省钱"

    assert client.post(checkin, json={"items": [{"name": "猪里脊", "amount": 0.4, "unit": "kg"}]}).status_code == 200
    stocked = client.post(url, json=menu).json()["substitute_options"][0]
    assert stocked["from_ingredient_id"] == "beef_brisket" and stocked["to_name"] == "猪里脊肉"
    assert stocked["in_fridge"] and not stocked["shared_in_menu"] and stocked["to_cost"] == 0
    assert stocked["estimated_savings"] == stocked["from_cost"]
    assert stocked["reason"] == f"冰箱已有，替换立省 ¥{stocked['from_cost']:.1f}"

    chicken = {"name": "鸡腿肉", "unit": "g"}
    assert client.post(checkin, json={"items": [{**chicken, "amount": 200}]}).status_code == 200
    assert client.post(url, json=menu).json()["substitute_options"][0]["to_name"] == "猪里脊肉"
    assert client.post(checkin, json={"items": [{**chicken, "amount": 150}]}).status_code == 200
    stocked_and_shared = client.post(url, json=menu).json()["substitute_options"][0]
    assert stocked_and_shared["to_name"] == "去骨鸡腿肉" and stocked_and_shared["to_cost"] == 0
    assert stocked_and_shared["in_fridge"] and stocked_and_shared["shared_in_menu"]
    assert stocked_and_shared["reason"].startswith("冰箱已有") and reused["reason"] in stocked_and_shared["reason"]


def test_grocery_live_substitution_reprices_six_platforms_and_combines_packs(client: TestClient) -> None:
    path = "/api/v1/grocery"
    dish_ids = ["oss_gongbaojiding", "oss_tudouniunan"]
    payload = {"recipe_ids": dish_ids, "servings": 1, "city": "深圳"}
    baseline = client.post(path, json=payload).json()
    substitution = {"beef_brisket": "去骨鸡腿肉"}
    response = client.post(path, json={**payload, "ingredient_substitutions": substitution})
    assert response.status_code == 200
    grocery = response.json()
    original = {item["ingredient_id"]: item for item in baseline["items"]}
    assert baseline["applied_substitutions_savings"] == 0
    assert not original["beef_brisket"]["substituted_from"]
    assert not any(item["ingredient_id"] == "beef_brisket" for item in grocery["items"])
    chicken, = [item for item in grocery["items"] if item["ingredient_id"] == "chicken_thigh"]
    assert chicken["name"] == "去骨鸡腿肉" and chicken["substituted_from"] == original["beef_brisket"]["name"]
    assert chicken["total_amount"] == pytest.approx(original["chicken_thigh"]["total_amount"] + original["beef_brisket"]["total_amount"])
    assert chicken["used_in_dishes"] == ["家常宫保鸡丁", "番茄土豆炖牛腩"]
    assert chicken["packs_needed"] == 1
    assert chicken["platform_pack_costs"] == original["chicken_thigh"]["platform_pack_costs"]
    assert all(cost > 0 for cost in chicken["platform_pack_costs"].values())

    before_quotes = {quote["platform_id"]: quote["estimated_checkout_payable_total"] for quote in baseline["platform_quotes"]}
    after_quotes = {quote["platform_id"]: quote["estimated_checkout_payable_total"] for quote in grocery["platform_quotes"]}
    assert before_quotes.keys() == after_quotes.keys() == _SHOPPING_PLATFORMS
    assert all(0 < after_quotes[pid] < before_quotes[pid] - 10 for pid in _SHOPPING_PLATFORMS)
    before, after = baseline["best_buy_strategy"], grocery["best_buy_strategy"]
    assert before["recommended_mode"] == "split_order" and after["recommended_mode"] == "single_platform"
    savings = round(before["split_total_payable"] - after["best_single_payable_total"], 2)
    assert grocery["applied_substitutions_savings"] == savings > 0
    assert sum(leg["item_names"].count(chicken["name"]) for leg in after["split_legs"]) == 1
    benchmark = grocery["wet_market_benchmark"]
    assert benchmark["loose_weight_total"] == round(grocery["estimated_ingredients_total"] * 0.88, 2)
    assert benchmark["loose_weight_total"] < baseline["wet_market_benchmark"]["loose_weight_total"]
    assert f"□ {chicken['name']} {chicken['total_amount']:g}g" in grocery["clipboard_summary_text"]
    assert "牛腩" not in grocery["clipboard_summary_text"]
    assert f"🔄 食材平替再省 ¥{savings:.2f}" in grocery["clipboard_summary_text"]

    for ignored in ({}, {"missing-ingredient": "去骨鸡腿肉"}, {"牛腩": "未知食材"}):
        assert client.post(path, json={**payload, "ingredient_substitutions": ignored}).json() == baseline


def test_grocery_live_substitution_uses_cross_unit_fridge_stock(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    chicken_id, beef_id = "oss_jituigaifan", "oss_tudouniunan"
    recipes = get_all_recipes()
    chicken_recipe = next(recipe for recipe in recipes if recipe.id == chicken_id)
    ingredients = [
        item.model_copy(update={"name": "鸡腿肉", "unit": "kg", "amount": item.amount / 1000, "ref_price_per_unit": item.ref_price_per_unit * 1000})
        if item.ingredient_id == "chicken_thigh" else item for item in chicken_recipe.ingredients
    ]
    recipes = [recipe.model_copy(update={"ingredients": ingredients}) if recipe.id == chicken_id else recipe for recipe in recipes]
    monkeypatch.setattr(engine, "get_all_recipes", lambda store=None: recipes)
    payload = {"recipe_ids": [chicken_id, beef_id], "servings": 1, "ingredient_substitutions": {"牛腩": "去骨鸡腿肉"}}

    def chicken() -> dict:
        response = client.post("/api/v1/grocery", json=payload)
        assert response.status_code == 200
        item, = [item for item in response.json()["items"] if item["ingredient_id"] == "chicken_thigh"]
        return item

    original = chicken()
    assert original["unit"] == "g" and original["total_amount"] == pytest.approx(306.5)
    assert original["name"] == "去骨鸡腿肉" and original["substituted_from"]
    fridge_path = "/api/v1/grocery/checkin-fridge"
    assert client.post(fridge_path, json={"items": [{"name": "鸡腿肉", "amount": 0.2, "unit": "kg"}]}).status_code == 200
    partial = chicken()
    assert not partial["in_fridge"] and partial["fridge_deducted_amount"] == pytest.approx(200)
    assert partial["total_amount"] == pytest.approx(106.5)
    assert client.post(fridge_path, json={"items": [{"name": "鸡腿肉", "amount": 0.2, "unit": "kg"}]}).status_code == 200
    stocked = chicken()
    assert stocked["in_fridge"] and stocked["fridge_deducted_amount"] == original["total_amount"]
    assert stocked["packs_needed"] == 0 and set(stocked["platform_pack_costs"].values()) == {0.0}
    assert sum(item["amount"] for item in client.get("/api/v1/fridge").json()) == pytest.approx(0.4)


@pytest.mark.parametrize("substitutions", [
    {f"ingredient-{i}": "去骨鸡腿肉" for i in range(21)},
    {"牛" * 41: "去骨鸡腿肉"},
    {"牛腩": "鸡" * 41},
    {"牛腩": " " * 40 + "鸡"},
    {"": "去骨鸡腿肉"},
    {" \t ": "去骨鸡腿肉"},
    {"牛腩": "　"},
    {"牛腩": 123},
    ["牛腩", "去骨鸡腿肉"],
    None,
])
def test_grocery_live_substitution_rejects_invalid_mapping(client: TestClient, substitutions: object) -> None:
    response = client.post("/api/v1/grocery", json={"recipe_ids": ["oss_tudouniunan"], "ingredient_substitutions": substitutions})
    assert response.status_code == 422
    assert all(error["loc"][:2] == ["body", "ingredient_substitutions"] for error in response.json()["detail"])


def test_dish_compare_checkout_includes_delivery_and_respects_coverage(client: TestClient) -> None:
    fridge = {"items": [{"name": "牛腩", "amount": 500, "unit": "g"}, {"name": "番茄", "amount": 500, "unit": "g"}]}
    assert client.post("/api/v1/grocery/checkin-fridge", json=fridge).status_code == 200
    url = "/api/v1/recipes/oss_tudouniunan/compare"
    result = client.post(url, json={}).json()
    quotes = {quote["platform_id"]: quote for quote in result["platform_quotes"]}
    assert quotes["xiaoxiang"]["estimated_payable_total"] == pytest.approx(quotes["xiaoxiang"]["estimated_checkout_cost"] + 3)
    assert quotes["xiaoxiang"]["clipboard_text"] == "黄心土豆"
    assert not quotes["pupu"]["is_covered_in_city"]
    assert quotes["pupu"]["estimated_delivery_minutes"] == 0 and quotes["pupu"]["savings_vs_highest"] == 0
    assert result["cheapest_platform_id"] in {pid for pid, quote in quotes.items() if quote["is_covered_in_city"]}
    higher = client.post(url, json={"city_tier_factor": 1.2}).json()
    assert higher["cheapest_checkout_cost"] > result["cheapest_checkout_cost"]
    assert higher["total_potential_substitute_savings"] > result["total_potential_substitute_savings"]


def test_dish_compare_missing_recipe_returns_404(client: TestClient) -> None:
    assert client.post("/api/v1/recipes/missing_recipe/compare", json={}).status_code == 404


def test_grocery_checkin_increments_fridge_inventory(client: TestClient) -> None:
    fridge = "/api/v1/fridge"
    original = client.post(fridge, json={"name": "土豆", "amount": 100, "unit": "g"}).json()
    checkin = "/api/v1/grocery/checkin-fridge"
    response = client.post(checkin, json={"nickname": "小雨", "items": [
        {"name": " 土豆 ", "amount": 250, "unit": "g"},
        {"name": "嫩豆腐", "category": "蛋奶豆品"},
    ]})
    assert response.status_code == 200
    body = response.json()
    assert "2 项" in body["message"] and "我的冰箱" in body["message"]
    added = {item["name"]: item for item in body["added"]}
    assert (added["土豆"]["id"], added["土豆"]["amount"]) == (original["id"], 350)
    assert (added["嫩豆腐"]["amount"], added["嫩豆腐"]["unit"], added["嫩豆腐"]["category"]) == (1, "份", "蛋奶豆品")
    assert all(item["added_by_name"] == "小雨" for item in added.values())
    assert client.get(fridge).json() == body["items"]
    assert client.get(fridge, headers={"x-wx-openid": "other"}).json() == []


def test_grocery_checkin_validates_batch_and_menu_scope(client: TestClient) -> None:
    checkin = "/api/v1/grocery/checkin-fridge"
    menu_id = client.post("/api/v1/menus", json={"title": "同桌菜单"}).json()["id"]
    valid = {"name": "鸡蛋", "amount": 6, "unit": "个"}
    for items in ([], [valid] * 51, [valid, {"name": "  "}], [valid, {"name": "鸡蛋", "amount": 0}]):
        assert client.post(checkin, json={"menu_id": menu_id, "items": items}).status_code == 422
    assert client.get("/api/v1/fridge", params={"menu_id": menu_id}).json() == []
    params = {"menu_id": menu_id, "items": [valid]}
    assert client.post(checkin, headers={"x-wx-openid": "stranger"}, json=params).status_code == 403
    saved = client.post(checkin, json=params)
    assert saved.status_code == 200
    assert saved.json()["added"][0]["menu_id"] == menu_id
    assert client.get("/api/v1/fridge", params={"menu_id": menu_id}).json() == saved.json()["items"]
    assert client.get("/api/v1/fridge").json() == []


def test_new_seed_checkout_uses_retail_pack_sizes(client: TestClient) -> None:
    response = client.post("/api/v1/grocery", json={
        "recipe_ids": ["oss_fanqiehuacai", "oss_suantangfeiniu", "oss_congyoubanmian"], "servings": 4, "city": "广州",
    })
    assert response.status_code == 200
    items = {item["ingredient_id"]: item for item in response.json()["items"]}
    for ingredient_id, label, count in (("cauliflower", "500g/份", 2), ("beef_roll", "250g/盒", 2), ("dry_noodles", "500g/袋", 1)):
        item = items[ingredient_id]
        assert (item["pack_label"], item["packs_needed"]) == (label, count)
        assert set(item["platform_pack_prices"]) == _SHOPPING_PLATFORMS
        assert all(price > 0 for price in item["platform_pack_prices"].values())


def test_official_affiliate_adapter_requires_key_and_yields_to_user_price(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, str]] = []

    class TestAffiliateAdapter(AffiliatePriceAdapter):
        def fetch_pack(self, ingredient: IngredientItem, platform_id: PricePlatformId, api_key: str) -> RetailPackQuote:
            calls.append((ingredient.ingredient_id, platform_id, api_key))
            return RetailPackQuote(PackSpec(350, "g", "盒"), 18.0)

    monkeypatch.setitem(app.state._state, "affiliate_price_adapter", TestAffiliateAdapter({"dingdong": "test-key"}))
    menu = {"recipe_ids": ["oss_hongshaorou"], "excluded_ingredient_ids": ["quail_egg"], "city_tier_factor": 1.25}

    def quotes() -> dict:
        return {quote["platform_id"]: quote for quote in client.post("/api/v1/grocery", json=menu).json()["platform_quotes"]}

    affiliate = quotes()
    assert calls == [("pork_belly", "dingdong", "test-key")]
    assert affiliate["dingdong"]["pricing_mode"] == "affiliate_api"
    assert affiliate["dingdong"]["estimated_checkout_basket_total"] == 18.0
    assert affiliate["xiaoxiang"]["pricing_mode"] == "reference_estimate"
    assert affiliate["hema"]["pricing_mode"] == "reference_estimate"

    calibration = {"ingredient_name": "五花肉", "pack_size": 350, "pack_price": 12.0}
    assert client.post("/api/v1/prices/calibrations", json=calibration).status_code == 200
    assert client.post("/api/v1/prices/calibrations", json={**calibration, "platform_id": "dingdong", "pack_price": 17.0}).status_code == 200
    calibrated = quotes()
    assert calls == [("pork_belly", "dingdong", "test-key")]
    assert calibrated["dingdong"]["estimated_basket_total"] == 17.0
    assert calibrated["xiaoxiang"]["estimated_checkout_basket_total"] == 12.0
    assert calibrated["hema"]["estimated_checkout_basket_total"] == 12.0


_BASKETS = "/api/v1/baskets"


def test_saved_baskets_return_three_builtins_with_dish_names_and_estimates(client: TestClient) -> None:
    response = client.get(_BASKETS)
    assert response.status_code == 200
    baskets = response.json()
    assert [basket["name"] for basket in baskets] == ["💰 两人¥28下饭经典篮", "💪 极省高蛋白健身篮", "⚡ 15分钟双人快手篮"]
    assert len({basket["id"] for basket in baskets}) == 3

    seed_recipes = {recipe.id: recipe for recipe in get_all_recipes()}
    for basket in baskets:
        assert basket["is_builtin"] is True
        assert basket["servings"] == 2
        dishes = [scale_recipe(seed_recipes[recipe_id], basket["servings"]) for recipe_id in basket["recipe_ids"]]
        assert basket["dish_names"] == [dish.name for dish in dishes]
        assert basket["estimated_cost"] == round(sum(dish.estimated_dish_cost for dish in dishes), 2) > 0
        assert client.delete(f"{_BASKETS}/{basket['id']}").status_code == 400
    assert baskets[0]["estimated_cost"] <= 28
    assert client.get(_BASKETS).json() == baskets


def test_saved_basket_create_list_and_delete(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.store._utc_now_iso", lambda: "2026-01-01T00:00:00Z")
    owner = {"x-wx-openid": "basket-owner"}
    recipe_ids = ["oss_荷塘小炒", "oss_gongbaojiding"]
    created = client.post(_BASKETS, headers=owner, json={"name": "  周末晚餐  ", "servings": 4, "recipe_ids": recipe_ids, "note": "常备两道"})
    assert created.status_code == 200
    basket = created.json()
    assert basket["id"] and basket["created_at"] == "2026-01-01T00:00:00Z"
    assert (basket["name"], basket["servings"], basket["note"], basket["is_builtin"]) == ("周末晚餐", 4, "常备两道", False)
    assert basket["recipe_ids"] == recipe_ids
    assert basket["dish_names"] == ["清甜荷塘小炒", "家常宫保鸡丁"]
    recipes = {recipe.id: recipe for recipe in get_all_recipes()}
    assert basket["estimated_cost"] == round(sum(scale_recipe(recipes[recipe_id], 4).estimated_dish_cost for recipe_id in recipe_ids), 2)

    latest = client.post(_BASKETS, headers=owner, json={"name": "工作日晚餐", "recipe_ids": recipe_ids[:1]})
    assert latest.status_code == 200
    latest_basket = latest.json()
    assert latest_basket["servings"] == 2
    listed = client.get(_BASKETS, headers=owner)
    assert listed.status_code == 200
    baskets = listed.json()
    assert baskets[:2] == [latest_basket, basket]
    builtins = baskets[2:]
    assert len(builtins) == 3 and all(item["is_builtin"] for item in builtins)

    path = f"{_BASKETS}/{basket['id']}"
    deleted = client.delete(path, headers=owner)
    assert deleted.status_code == 200 and deleted.json() == {"ok": True}
    assert client.get(_BASKETS, headers=owner).json() == [latest_basket, *builtins]
    assert client.delete(path, headers=owner).status_code == 404


def test_saved_basket_rejects_unknown_recipe_without_saving(client: TestClient) -> None:
    response = client.post(_BASKETS, json={"name": "测试菜篮", "recipe_ids": ["oss_fanqiechaodan", "missing-recipe"]})
    assert response.status_code == 400
    assert all(item["is_builtin"] for item in client.get(_BASKETS).json())


def test_saved_basket_is_isolated_by_openid(client: TestClient) -> None:
    owner = {"x-wx-openid": "basket-owner"}
    outsider = {"x-wx-openid": "basket-outsider"}
    created = client.post(_BASKETS, headers=owner, json={"name": "私人晚餐", "recipe_ids": ["oss_fanqiechaodan"]})
    assert created.status_code == 200
    basket = created.json()
    assert all(item["is_builtin"] for item in client.get(_BASKETS, headers=outsider).json())
    assert client.delete(f"{_BASKETS}/{basket['id']}", headers=outsider).status_code == 404
    assert client.get(_BASKETS, headers=owner).json()[0] == basket


_MENUS = "/api/v1/menus"


def test_default_menu_initializes_once_and_custom_menus_can_be_deleted(client: TestClient) -> None:
    owner = {"x-wx-openid": "user_a"}
    listed = client.get(_MENUS, headers=owner)
    assert listed.status_code == 200
    default, = listed.json()
    assert (default["title"], default["is_default"], default["my_role"], default["owner_openid"]) == ("我的默认菜单", True, "owner", "user_a")
    assert default["member_count"] == 1
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{6}", default["invite_code"])
    default_path = f"{_MENUS}/{default['id']}"
    detail = client.get(default_path, headers=owner).json()
    plan = client.post("/api/v1/plans/generate", json={}, headers=owner).json()
    assert [entry["dish"] for entry in detail["dishes"]] == plan["days"][0]["dishes"]
    assert default["dish_count"] == len(detail["dishes"]) > 0
    assert client.get(_MENUS, headers=owner).json() == [default]

    created = client.post(_MENUS, json={"title": "工作日晚餐"}, headers=owner)
    assert created.status_code == 200
    custom = created.json()
    assert custom["is_default"] is False
    assert custom["invite_code"] != default["invite_code"]
    assert custom["members"][0]["is_me"]
    assert custom["dishes"] == [] and custom["total_estimated_cost"] == 0
    custom_path = f"{_MENUS}/{custom['id']}"
    assert client.get(custom_path, headers=owner).json() == custom
    assert [item["id"] for item in client.get(_MENUS, headers=owner).json()] == [default["id"], custom["id"]]
    assert client.delete(default_path, headers=owner).status_code == 400
    assert client.post(f"{custom_path}/leave", headers=owner).status_code == 400
    assert client.delete(custom_path, headers=owner).json() == {"ok": True}
    assert client.get(custom_path, headers=owner).status_code == 404
    assert client.get(_MENUS, headers=owner).json() == [default]


def test_collaborative_menu_editing_votes_and_activities(client: TestClient) -> None:
    owner = {"x-wx-openid": "user_a"}
    editor = {"x-wx-openid": "user_b"}
    first_recipe = "oss_hongshaorou"
    added_recipe = "oss_fanqiechaodan"
    replacement = "oss_gongbaojiding"
    response = client.post(_MENUS, headers=owner, json={"title": "周末家宴", "nickname": "小安", "recipe_ids": [first_recipe]})
    assert response.status_code == 200
    created = response.json()
    path = f"{_MENUS}/{created['id']}"
    join_request = {"invite_code": created["invite_code"].lower(), "nickname": "小白"}
    response = client.post(f"{_MENUS}/join", headers=editor, json=join_request)
    assert response.status_code == 200
    joined = response.json()
    assert joined["version"] == created["version"] + 1
    assert joined["my_role"] == "editor"
    assert [(m["openid"], m["nickname"], m["role"], m["is_me"]) for m in joined["members"]] == [
        ("user_a", "小安", "owner", False),
        ("user_b", "小白", "editor", True),
    ]
    assert client.post(f"{_MENUS}/join", headers=editor, json=join_request).json() == joined

    default, shared = client.get(_MENUS, headers=editor).json()
    assert (default["title"], default["my_role"], default["is_default"]) == ("我的默认菜单", "owner", True)
    assert (shared["id"], shared["title"], shared["my_role"], shared["member_count"]) == (created["id"], "周末家宴", "editor", 2)
    add_body = {"recipe_id": added_recipe, "dish_note": "少油", "expected_version": joined["version"]}
    added = client.post(f"{path}/dishes", headers=editor, json=add_body).json()
    assert added["version"] == joined["version"] + 1
    dish = added["dishes"][1]
    assert (dish["recipe_id"], dish["position"], dish["added_by_openid"], dish["added_by_name"], dish["dish_note"]) == (
        added_recipe, 1, "user_b", "小白", "少油",
    )
    assert client.post(f"{path}/dishes", headers=editor, json={"recipe_id": added_recipe}).json() == added
    vote_path = f"{path}/dishes/{added_recipe}/vote"
    voted = client.post(vote_path, headers=editor, json={"dish_note": "少油不放葱"}).json()
    assert voted["version"] == added["version"] + 1
    assert voted["dishes"][1]["voted_by_me"]
    assert voted["dishes"][1]["vote_count"] == 1

    swapped = client.post(
        f"{path}/dishes/swap", headers=editor,
        json={"current_recipe_id": first_recipe, "new_recipe_id": replacement, "expected_version": voted["version"]},
    ).json()
    assert swapped["version"] == voted["version"] + 1
    assert [(entry["recipe_id"], entry["position"]) for entry in swapped["dishes"]] == [(replacement, 0), (added_recipe, 1)]
    edited = client.patch(
        path, headers=editor, json={"servings": 4, "title": "周日家宴", "note": "提前备菜", "expected_version": swapped["version"]},
    ).json()
    latest = client.get(path, headers=owner).json()
    assert latest["my_role"] == "owner" and latest["members"][0]["is_me"]
    assert latest["version"] == edited["version"] == swapped["version"] + 1
    assert latest["updated_at"] == edited["updated_at"]
    assert (latest["title"], latest["servings"], latest["note"]) == ("周日家宴", 4, "提前备菜")
    assert [(entry["recipe_id"], entry["dish"]["servings"]) for entry in latest["dishes"]] == [(replacement, 4), (added_recipe, 4)]
    dish = latest["dishes"][1]
    assert (dish["votes"], dish["vote_count"], dish["voted_by_me"], dish["dish_note"]) == (["user_b"], 1, False, "少油不放葱")
    assert [activity["actor_name"] for activity in latest["activities"]] == ["小白"] * 5 + ["小安"]
    assert "用餐人数" in latest["activities"][0]["action"]
    assert "想吃" in latest["activities"][2]["action"]
    assert all(activity["created_at"] for activity in latest["activities"])

    unvoted = client.post(vote_path, headers=editor).json()
    assert unvoted["version"] == latest["version"] + 1
    assert unvoted["dishes"][1]["votes"] == []
    assert unvoted["dishes"][1]["dish_note"] == "少油不放葱"


def test_collaborative_menu_permissions_version_conflicts_and_invites(client: TestClient) -> None:
    owner = {"x-wx-openid": "user_a"}
    editor = {"x-wx-openid": "user_b"}
    stranger = {"x-wx-openid": "user_stranger"}
    recipe_id = "oss_hongshaorou"
    created = client.post(_MENUS, headers=owner, json={"title": "周末家宴", "recipe_ids": [recipe_id]}).json()
    path = f"{_MENUS}/{created['id']}"
    member_path = f"{path}/members/user_b"
    reset_path = f"{path}/invite-code/reset"
    leave_path = f"{path}/leave"
    old_invite = {"invite_code": created["invite_code"]}
    joined = client.post(f"{_MENUS}/join", headers=editor, json=old_invite).json()

    for method, endpoint, body in [
        ("GET", path, None),
        ("PATCH", path, {"recipe_ids": ["unknown"], "expected_version": created["version"]}),
        ("DELETE", path, None),
        ("POST", leave_path, None),
        ("DELETE", member_path, None),
        ("POST", reset_path, None),
        ("POST", f"{path}/dishes", {"recipe_id": recipe_id}),
        ("POST", f"{path}/dishes/swap", {"current_recipe_id": recipe_id}),
        ("DELETE", f"{path}/dishes/{recipe_id}", None),
        ("POST", f"{path}/dishes/{recipe_id}/vote", {}),
    ]:
        forbidden = client.request(method, endpoint, headers=stranger, json=body)
        assert forbidden.status_code == 403, (method, endpoint, forbidden.text)

    assert client.delete(path, headers=editor).status_code == 403
    assert client.delete(f"{path}/members/user_a", headers=editor).status_code == 403
    assert client.post(reset_path, headers=editor).status_code == 403
    assert client.delete(f"{path}/members/user_a", headers=owner).status_code == 400
    assert client.patch(path, headers=editor, json={"servings": 6, "expected_version": created["version"]}).status_code == 409
    assert client.post(
        f"{path}/dishes", headers=editor, json={"recipe_id": "oss_gongbaojiding", "expected_version": created["version"]},
    ).status_code == 409
    assert client.post(
        f"{path}/dishes/swap", headers=editor, json={"current_recipe_id": recipe_id, "expected_version": created["version"]},
    ).status_code == 409
    assert client.post(reset_path, headers=owner, params={"expected_version": created["version"]}).status_code == 409
    assert client.get(path, headers=editor).json() == joined

    reset = client.post(reset_path, headers=owner, params={"expected_version": joined["version"]}).json()
    assert reset["version"] == joined["version"] + 1
    assert reset["invite_code"] != created["invite_code"]
    assert client.post(f"{_MENUS}/join", headers=stranger, json=old_invite).status_code == 404
    removed = client.delete(member_path, headers=owner).json()
    assert removed["member_count"] == 1 and removed["version"] == reset["version"] + 1
    assert client.get(path, headers=editor).status_code == 403
    assert client.patch(path, headers=editor, json={"servings": 6}).status_code == 403
    assert client.delete(member_path, headers=owner).status_code == 404
    assert removed["invite_code"] != reset["invite_code"]
    assert client.post(f"{_MENUS}/join", headers=editor, json={"invite_code": reset["invite_code"]}).status_code == 404
    new_invite = {"invite_code": removed["invite_code"]}
    rejoined = client.post(f"{_MENUS}/join", headers=editor, json=new_invite).json()
    assert rejoined["my_role"] == "editor" and rejoined["member_count"] == 2
    assert client.post(leave_path, headers=editor, params={"expected_version": rejoined["version"]}).json() == {"ok": True}
    latest = client.get(path, headers=owner).json()
    assert latest["member_count"] == 1 and latest["version"] == rejoined["version"] + 1
    assert "退出" in latest["activities"][0]["action"]
    assert client.get(path, headers=editor).status_code == 403
    assert [menu["title"] for menu in client.get(_MENUS, headers=editor).json()] == ["我的默认菜单"]


def test_menu_bound_shared_fridge_isolation_coediting_and_permissions(client: TestClient) -> None:
    owner = {"x-wx-openid": "user_a"}
    editor = {"x-wx-openid": "user_b"}
    stranger = {"x-wx-openid": "user_stranger"}
    legacy = "/api/v1/fridge"
    pork_recipe = "oss_hongshaorou"
    pork = {"name": "五花肉", "amount": 500, "unit": "g"}
    private = client.post(legacy, headers=owner, json={**pork, "amount": 900}).json()
    assert private["menu_id"] is None
    default, = client.get(_MENUS, headers=owner).json()
    assert default["is_default"] and default["fridge_item_count"] == 1
    default_fridge = f"{_MENUS}/{default['id']}/fridge"
    assert client.get(default_fridge, headers=owner).json() == [{**private, "menu_id": default["id"]}]
    assert client.put("/api/v1/preferences", headers=editor, json={"pantry_ingredients": ["番茄", "鸡蛋"]}).status_code == 200

    menu = client.post(_MENUS, headers=owner, json={"title": "合租晚餐", "nickname": "小安", "recipe_ids": [pork_recipe]}).json()
    menu_id = menu["id"]
    path = f"{_MENUS}/{menu_id}"
    fridge = f"{path}/fridge"
    assert menu["fridge_items"] == client.get(fridge, headers=owner).json() == []
    assert menu["fridge_item_count"] == 0 and menu["fridge_hits"] == []
    stored = client.post(fridge, headers=owner, json=pork).json()
    item_path = f"{fridge}/{stored['id']}"
    joined = client.post(f"{_MENUS}/join", headers=editor, json={"invite_code": menu["invite_code"], "nickname": "小白"}).json()
    assert joined["my_role"] == "editor" and joined["version"] == menu["version"] + 1
    assert joined["fridge_items"] == client.get(fridge, headers=editor).json() == [stored]
    assert (stored["menu_id"], stored["added_by_openid"], stored["added_by_name"]) == (menu_id, "user_a", "小安")

    edited = client.patch(item_path, headers=editor, json={"amount": 300}).json()
    assert (edited["id"], edited["amount"], edited["added_by_openid"], edited["added_by_name"]) == (stored["id"], 300, "user_b", "小白")
    tofu = client.post(fridge, headers=editor, json={"name": "嫩豆腐", "amount": 300, "unit": "g"}).json()
    assert (tofu["added_by_name"], tofu["amount"]) == ("小白", 300)
    extra = client.post(fridge, headers=owner, json={"name": "胡萝卜", "amount": 100, "unit": "g"}).json()
    assert client.delete(f"{fridge}/{extra['id']}", headers=editor).json() == {"ok": True}
    assert client.delete(f"{fridge}/{extra['id']}", headers=editor).status_code == 404
    assert client.delete(f"{fridge}/{private['id']}", headers=owner).status_code == 404

    for headers in (owner, editor):
        detail = client.get(path, headers=headers).json()
        assert detail["fridge_items"] == [tofu, edited]
        assert detail["fridge_item_count"] == 2 and detail["fridge_hits"] == ["带皮五花肉"]
        assert detail["total_estimated_cost"] < menu["total_estimated_cost"]
        assert detail["version"] == joined["version"] and detail["updated_at"] > joined["updated_at"]
        assert [(activity["actor_name"], activity["action"]) for activity in detail["activities"][:4]] == [
            ("小白", "用完了冰箱食材「胡萝卜」"), ("小安", "放入了冰箱食材「胡萝卜 100g」"),
            ("小白", "放入了冰箱食材「嫩豆腐 300g」"), ("小白", "将冰箱食材「五花肉」调整为 300g"),
        ]
        summaries = {summary["id"]: summary for summary in client.get(_MENUS, headers=headers).json()}
        assert summaries[menu_id]["fridge_item_count"] == 2

    plan_response = client.post("/api/v1/plans/generate", headers=editor, json={"menu_id": menu_id, "fridge_only": True})
    assert plan_response.status_code == 200
    day, = plan_response.json()["days"]
    assert set(day["fridge_hits"]) == {"带皮五花肉", "嫩豆腐"}
    assert all(dish["fridge_coverage_ratio"] > 0 for dish in day["dishes"])

    grocery_request = {"menu_id": menu_id, "recipe_ids": [pork_recipe, "oss_fanqiechaodan"], "servings": 2}
    grocery = client.post("/api/v1/grocery", headers=editor, json=grocery_request)
    assert grocery.status_code == 200
    groceries = {item["ingredient_id"]: item for item in grocery.json()["items"]}
    assert (groceries["pork_belly"]["fridge_deducted_amount"], groceries["pork_belly"]["total_amount"]) == (300, 50)
    assert groceries["tomato"]["fridge_deducted_amount"] == groceries["egg"]["fridge_deducted_amount"] == 0
    explicit = client.post("/api/v1/grocery", headers=editor, json={**grocery_request, "pantry_ingredients": ["番茄"]}).json()
    assert next(item for item in explicit["items"] if item["ingredient_id"] == "tomato")["in_fridge"]

    yesterday = (date.today() - timedelta(days=1)).isoformat()
    prior_batch = client.post(fridge, headers=owner, json={**pork, "amount": 100, "stored_at": yesterday}).json()
    log = {"menu_id": menu_id, "recipe_ids": ["oss_qingjiaorousi"], "dish_names": ["辣椒小炒肉"], "servings": 2, "consume_fridge": True}
    assert client.post("/api/v1/logs", headers=editor, json=log).status_code == 200
    after_log = client.get(path, headers=owner).json()
    assert after_log["version"] == joined["version"]
    assert after_log["activities"][0]["action"] == "下厨打卡消耗了冰箱食材"
    stock = {item["id"]: item["amount"] for item in after_log["fridge_items"]}
    assert prior_batch["id"] not in stock and stock == {tofu["id"]: 300, stored["id"]: 220}
    assert client.get(legacy, headers=owner).json() == [{**private, "menu_id": default["id"]}]

    swap = {"current_recipe_id": pork_recipe, "expected_version": joined["version"]}
    swapped = client.post(f"{path}/dishes/swap", headers=editor, json=swap)
    assert swapped.status_code == 200 and swapped.json()["version"] == joined["version"] + 1
    assert client.delete(f"{path}/members/user_b", headers=owner).status_code == 200
    for headers in (stranger, editor):
        for method, endpoint, body in [
            ("GET", fridge, None), ("POST", fridge, pork), ("PATCH", item_path, {"amount": 100}), ("DELETE", item_path, None),
            ("POST", f"{fridge}/quick-text", {"text": "胡萝卜 100g"}), ("POST", f"{fridge}/scan-image", {"auto_save": False}),
            ("GET", f"{legacy}?menu_id={menu_id}", None), ("POST", legacy, {**pork, "menu_id": menu_id}),
            ("POST", "/api/v1/plans/generate", {"menu_id": menu_id}), ("POST", "/api/v1/plans/swap", {"menu_id": menu_id, **swap}),
            ("POST", "/api/v1/grocery", grocery_request), ("POST", "/api/v1/logs", log),
            ("POST", "/api/v1/ai/inspire", {"menu_id": menu_id, "prompt": "两人晚餐"}),
        ]:
            denied = client.request(method, endpoint, headers=headers, json=body)
            assert denied.status_code == 403, (method, endpoint, denied.text)
    assert {item["id"]: item["amount"] for item in client.get(fridge, headers=owner).json()} == stock
    assert client.get("/api/v1/logs", headers=editor).json()["total_meals"] == 1
    assert client.get("/api/v1/logs", headers=stranger).json()["total_meals"] == 0
    assert client.delete(path, headers=owner).json() == {"ok": True}
    assert client.get(fridge, headers=owner).status_code == 404
    with sqlite3.connect(client.app.state.store.db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM fridge_items WHERE menu_id = ?", (menu_id,)).fetchone() == (0,)


def test_fridge_schema_migrates_and_binds_legacy_rows_to_default_menu(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_fridge.db"
    insert_legacy = """
        INSERT INTO fridge_items (openid, name, category, amount, unit, stored_at, shelf_life_days, updated_at)
        VALUES ('owner', ?, '蔬果生鲜', 300, 'g', ?, 7, '2026-01-01T00:00:00Z')
    """
    today = date.today().isoformat()
    with sqlite3.connect(db_path) as db:
        db.execute("""
            CREATE TABLE fridge_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT, openid TEXT NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL,
                amount REAL NOT NULL, unit TEXT NOT NULL, stored_at TEXT NOT NULL, shelf_life_days INTEGER NOT NULL, updated_at TEXT NOT NULL
            )
        """)
        db.execute(insert_legacy, ("胡萝卜", today))

    store = Store(db_path)
    try:
        original, = store.list_fridge_items("owner")
        assert (original.id, original.menu_id, original.amount, original.added_by_openid, original.added_by_name) == (1, None, 300, "", "")
        store.ensure_default_menu("owner", MenuCreateRequest(title="我的默认菜单"), {})
        default, = store.list_user_menus("owner")
        assert default.fridge_item_count == 1 and default.version == 1
        assert store.list_fridge_items("owner") == [original.model_copy(update={"menu_id": default.id})]
    finally:
        store.close()

    with sqlite3.connect(db_path) as db:
        db.execute(insert_legacy, ("土豆", today))
        assert [row[2] for row in db.execute("PRAGMA index_info(idx_fridge_menu_id)")] == ["menu_id", "stored_at"]
        assert [(row[2], row[3], row[6]) for row in db.execute("PRAGMA foreign_key_list(fridge_items)")] == [("collab_menus", "menu_id", "CASCADE")]

    reopened = Store(db_path)
    try:
        reopened.join_menu("editor", MenuJoinRequest(invite_code=default.invite_code, nickname="朋友"))
        shown = reopened.list_fridge_items("editor", menu_id=default.id)
        assert [(item.name, item.menu_id) for item in shown] == [("胡萝卜", default.id), ("土豆", default.id)]
        with sqlite3.connect(db_path) as db:
            db.execute(insert_legacy, ("番茄", today))
        assert [item.name for item in reopened.list_fridge_items("owner")] == ["胡萝卜", "土豆", "番茄"]
        assert reopened.list_fridge_items("editor") == []
        assert reopened.list_user_menus("owner")[0].fridge_item_count == 3
    finally:
        reopened.close()


def test_menu_fridge_batch_input_and_legacy_routes_share_the_same_stock(client: TestClient) -> None:
    menu = client.post(_MENUS, json={"title": "共享备菜", "nickname": "房主"}).json()
    menu_id = menu["id"]
    path = f"{_MENUS}/{menu_id}/fridge"
    legacy = "/api/v1/fridge"
    params = {"menu_id": menu_id}
    text = {"text": "嫩豆腐 100g", "nickname": "文字录入"}
    first = client.post(f"{path}/quick-text", json=text).json()["added"][0]
    assert (first["menu_id"], first["amount"], first["added_by_name"]) == (menu_id, 100, "文字录入")
    second = client.post(f"{legacy}/quick-text", json={**text, **params, "nickname": "累计录入"}).json()["added"][0]
    assert (second["id"], second["amount"], second["added_by_name"]) == (first["id"], 200, "累计录入")

    image = {
        "image_base64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
        "note": "番茄 3颗",
        "nickname": "拍照录入",
    }
    app.state.llm.configure_pool("openai", api_key="fixture-vision-key")
    recognized = {"items": [{"name": "番茄", "amount": 3, "unit": "颗"}]}
    app.state.llm.http_transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(recognized)}}]}),
    )
    preview = client.post(f"{path}/scan-image", json={**image, "auto_save": False}).json()
    assert preview["added"] == [] and preview["items"] == [second]
    saved = client.post(f"{legacy}/scan-image", params=params, json=image).json()["added"][0]
    assert saved["added_by_name"] == "拍照录入" and saved["menu_id"] == menu_id
    assert client.post(f"{path}/scan-image", json=image).json()["added"][0]["amount"] == 6

    yesterday = (date.today() - timedelta(days=1)).isoformat()
    fields = {"name": "樱桃番茄", "unit": "g", "amount": 240, "category": "熟食冷冻", "stored_at": yesterday, "shelf_life_days": 17}
    edited = client.patch(f"{legacy}/{saved['id']}", json={**fields, **params}).json()
    assert {key: edited[key] for key in fields} == fields
    assert edited["added_by_name"] == "房主"
    assert {item["id"] for item in client.get(legacy, params=params).json()} == {first["id"], saved["id"]}
    removed = client.patch(f"{path}/{first['id']}", json={"amount": 0})
    assert removed.status_code == 200 and removed.json() is None
    assert client.delete(f"{legacy}/{saved['id']}", params=params).json() == {"ok": True}
    assert client.get(path).json() == client.get(legacy).json() == []
    detail = client.get(f"{_MENUS}/{menu_id}").json()
    assert detail["version"] == menu["version"] and detail["fridge_item_count"] == 0


def test_ai_inspire_scopes_cached_intent_and_recomputes_shared_fridge_stock(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    menu_id = client.post(_MENUS, json={"title": "冰箱灵感"}).json()["id"]
    fridge = f"{_MENUS}/{menu_id}/fridge"
    prompt = {"prompt": "两人家常晚餐"}
    path = "/api/v1/ai/inspire"
    scoped = {**prompt, "menu_id": menu_id}
    stock = client.post(fridge, json={"name": "嫩豆腐", "amount": 500, "unit": "g"}).json()
    fallback = client.post(path, json=scoped).json()
    assert fallback["dispatch_mode"] == "smart_fallback" and fallback["parsed_request"]["menu_id"] == menu_id
    assert "嫩豆腐" in fallback["plan"]["days"][0]["fridge_hits"]

    llm = client.app.state.llm
    monkeypatch.setattr(llm, "_can_dispatch_live", lambda: True)
    monkeypatch.setattr(llm, "_dispatch_chat_json", lambda *args, **kwargs: ({"pantry_ingredients": []}, "test"))
    personal = client.post(path, json=prompt).json()
    shared = client.post(path, json=scoped).json()
    assert personal["dispatch_mode"] == shared["dispatch_mode"] == "live_llm"
    assert personal["plan"]["days"][0]["fridge_hits"] == []
    assert "嫩豆腐" in shared["plan"]["days"][0]["fridge_hits"]

    assert client.delete(f"{fridge}/{stock['id']}").status_code == 200
    cached = client.post(path, json=scoped).json()
    assert cached["dispatch_mode"] == "cache_hit" and cached["parsed_request"]["menu_id"] == menu_id
    assert cached["plan"]["days"][0]["fridge_hits"] == []


def test_menu_recipe_validation_ordering_replacement_and_recent_activities(client: TestClient) -> None:
    owner = {"x-wx-openid": "user_a"}
    editor = {"x-wx-openid": "user_b"}
    first, second = "oss_hongshaorou", "oss_fanqiechaodan"
    invalid_menu = {"title": "无效菜单", "recipe_ids": [first, "unknown"]}
    assert client.post(_MENUS, headers=owner, json=invalid_menu).status_code == 400
    default, = client.get(_MENUS, headers=owner).json()
    for invalid_fields in [{"title": "   "}, {"title": "菜" * 33}, {"servings": 0}, {"servings": 9}, {"note": "菜" * 121}]:
        assert client.post(_MENUS, headers=owner, json={"title": "菜单", **invalid_fields}).status_code == 422
    first_menu = client.post(_MENUS, headers=owner, json={"title": "早午餐", "recipe_ids": [first, second, first]}).json()
    second_menu = client.post(_MENUS, headers=owner, json={"title": "晚餐"}).json()
    path = f"{_MENUS}/{first_menu['id']}"
    assert [dish["recipe_id"] for dish in first_menu["dishes"]] == [first, second]
    assert client.patch(path, headers=owner, json={"title": "回滚", "nickname": "回滚", "recipe_ids": [first, "unknown"]}).status_code == 400
    assert client.post(f"{path}/dishes", headers=owner, json={"recipe_id": "unknown"}).status_code == 400
    assert client.post(f"{path}/dishes/swap", headers=owner, json={"current_recipe_id": first, "new_recipe_id": "unknown"}).status_code == 400
    assert client.post(f"{path}/dishes/swap", headers=owner, json={"current_recipe_id": "unknown", "new_recipe_id": second}).status_code == 400
    assert client.delete(f"{path}/dishes/unknown", headers=owner).status_code == 400
    assert client.post(f"{path}/dishes/unknown/vote", headers=owner).status_code == 400
    assert client.get(path, headers=owner).json() == first_menu

    private_recipe = get_all_recipes()[0].model_dump(mode="json")
    private_recipe.update(id="private_menu_test", name="家传菜")
    assert client.post("/api/v1/recipes/private", headers=owner, json=private_recipe).status_code == 200
    noted = client.post(f"{path}/dishes", headers=owner, json={"recipe_id": second, "dish_note": "少盐"}).json()
    assert noted["version"] == first_menu["version"] + 1
    assert noted["dish_count"] == 2 and noted["dishes"][1]["dish_note"] == "少盐"
    replaced = client.patch(path, headers=owner, json={"recipe_ids": [second, private_recipe["id"]]}).json()
    assert replaced["dishes"][0]["dish_note"] == "少盐"
    assert replaced["dishes"][1]["dish"]["source_type"] == "private"
    removed = client.delete(f"{path}/dishes/{second}", headers=owner, params={"expected_version": replaced["version"]}).json()
    assert removed["dishes"][0]["recipe_id"] == private_recipe["id"] and removed["dishes"][0]["position"] == 0
    recommended = client.post(f"{path}/dishes/swap", headers=owner, json={"current_recipe_id": private_recipe["id"], "lunchbox_only": True}).json()
    assert recommended["dishes"][0]["dish"]["lunchbox_friendly"] is True
    assert recommended["dishes"][0]["recipe_id"] != private_recipe["id"]
    assert recommended["version"] == removed["version"] + 1
    foreign = client.post(_MENUS, headers=editor, json={"title": "好友菜单"}).json()
    assert client.post(f"{_MENUS}/join", headers=owner, json={"invite_code": foreign["invite_code"]}).status_code == 200
    assert [item["id"] for item in client.get(_MENUS, headers=owner).json()] == [default["id"], first_menu["id"], second_menu["id"], foreign["id"]]

    for i in range(21):
        updated = client.patch(path, headers=owner, json={"note": str(i)}).json()
    assert updated["version"] == recommended["version"] + 21
    activity_ids = [item["id"] for item in updated["activities"]]
    assert len(activity_ids) == 20
    assert activity_ids == sorted(set(activity_ids), reverse=True)
    cleared = client.patch(path, headers=owner, json={"recipe_ids": []}).json()
    assert cleared["dish_count"] == 0 and cleared["dishes"] == []
    assert cleared["total_calories"] == 0 and cleared["orchestrated_time_minutes"] == 0


def test_menu_detail_uses_shared_fridge_and_requesting_members_calibrated_prices(client: TestClient) -> None:
    owner = {"x-wx-openid": "user_a"}
    editor = {"x-wx-openid": "user_b"}
    recipe_ids = ["oss_hongshaorou", "oss_fanqiechaodan"]
    menu = client.post(_MENUS, headers=owner, json={"title": "两菜", "servings": 3, "recipe_ids": recipe_ids}).json()
    path = f"{_MENUS}/{menu['id']}"
    assert client.post(f"{_MENUS}/join", headers=editor, json={"invite_code": menu["invite_code"]}).status_code == 200
    base = client.get(path, headers=owner).json()
    assert client.post("/api/v1/fridge", headers=editor, json={"name": "带皮五花肉", "amount": 600, "unit": "g"}).status_code == 200
    assert client.post(
        "/api/v1/prices/calibrations", headers=owner,
        json={"ingredient_name": "五花肉", "ingredient_id": "pork_belly", "pack_size": 100, "pack_price": 9},
    ).status_code == 200
    a_view = client.get(path, headers=owner).json()
    b_view = client.get(path, headers=editor).json()
    a_pork = next(item for item in a_view["dishes"][0]["dish"]["ingredients"] if item["ingredient_id"] == "pork_belly")
    b_pork = next(item for item in b_view["dishes"][0]["dish"]["ingredients"] if item["ingredient_id"] == "pork_belly")
    assert a_pork["estimated_cost"] == round(a_pork["scaled_amount"] * 0.09, 2)
    assert a_pork["estimated_cost"] > b_pork["estimated_cost"]
    assert not a_pork["in_fridge"] and not b_pork["in_fridge"]
    assert a_view["fridge_hits"] == b_view["fridge_hits"] == []
    assert b_view["total_estimated_cost"] == base["total_estimated_cost"] < a_view["total_estimated_cost"]
    assert a_view["version"] == b_view["version"] == base["version"]
    timeline = client.post("/api/v1/timeline", headers=owner, json={"recipe_ids": recipe_ids, "servings": 3}).json()
    for view in [a_view, b_view]:
        assert view["total_calories"] == sum(item["dish"]["total_calories"] for item in view["dishes"])
        assert view["calories_per_person"] == round(view["total_calories"] / 3)
        assert view["cost_per_person"] == round(view["total_estimated_cost"] / 3, 2)
        assert view["serial_time_minutes"] == timeline["serial_total_minutes"]
        assert view["orchestrated_time_minutes"] == timeline["orchestrated_total_minutes"]

    assert client.post(f"{path}/fridge", headers=editor, json={"name": "带皮五花肉", "amount": 600, "unit": "g"}).status_code == 200
    for headers, before in [(owner, a_view), (editor, b_view)]:
        stocked = client.get(path, headers=headers).json()
        pork = next(item for item in stocked["dishes"][0]["dish"]["ingredients"] if item["ingredient_id"] == "pork_belly")
        assert pork["in_fridge"]
        assert stocked["fridge_hits"] == ["带皮五花肉"]
        assert stocked["total_estimated_cost"] < before["total_estimated_cost"]
        assert stocked["version"] == before["version"]


def test_menu_version_check_serializes_writes_across_connections(client: TestClient) -> None:
    owner = {"x-wx-openid": "user_a"}
    editor = {"x-wx-openid": "user_b"}
    menu = client.post(_MENUS, headers=owner, json={"title": "并发编辑"}).json()
    joined = client.post(f"{_MENUS}/join", headers=editor, json={"invite_code": menu["invite_code"]}).json()
    barrier = Barrier(2)

    def update(store: Store, openid: str, title: str) -> str | None:
        barrier.wait(timeout=5)
        try:
            return store.update_menu(menu["id"], openid, MenuUpdateRequest(title=title, expected_version=joined["version"]), {}).summary.title
        except MenuConflictError:
            return None

    current = app.state.store
    reopened = Store(current.db_path)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            writes = [pool.submit(update, store, openid, title) for store, openid, title in [
                (current, "user_a", "房主修改"),
                (reopened, "user_b", "好友修改"),
            ]]
            results = [write.result() for write in writes]
        assert results.count(None) == 1
        detail = reopened.get_user_menu(menu["id"], "user_a")
        assert detail.summary.title in results
        assert detail.summary.version == joined["version"] + 1
        assert len(detail.activities) == len(joined["activities"]) + 1
        assert detail.activities[0].created_at == detail.summary.updated_at
    finally:
        reopened.close()


def test_howtocook_live_sync_and_catalog_category_filter(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = {
        "dishes/aquatic/葱蒸鲳鱼.md": """# 葱蒸鲳鱼的做法

难度：★★
适合 2 人

## 必备原料和工具

- 鲳鱼 1 条
- 大葱 20 克
- 蒸锅

## 计算

- 鲳鱼 360 克
- 大葱 20 克

## 操作

1. 鲳鱼处理干净，铺上葱段。
2. 大火蒸 9 分钟。
""",
        "dishes/staple/紫甘蓝炒饭.md": """# 紫甘蓝炒饭的做法

## 原料

- 米饭 300 克
- 紫甘蓝 120 克

## 操作

- 紫甘蓝切丝。
- 热锅倒入米饭和紫甘蓝，翻炒 5 分钟。
""",
    }

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.host == "codeload.github.com":
            assert request.url.path == "/Anduin2017/HowToCook/tar.gz/refs/heads/master"
            return httpx.Response(503)
        if request.url.host == "api.github.com":
            assert request.url.params["recursive"] == "1"
            tree = [{"type": "blob", "path": path} for path in [*paths, "dishes/breakfast/未选择的早餐.md"]]
            return httpx.Response(200, json={"tree": tree})
        assert request.url.host == "raw.githubusercontent.com"
        path = request.url.path.split("/master/", 1)[1]
        assert path in paths
        return httpx.Response(200, text=paths[path])

    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(upstream))
    before = client.get("/api/v1/data/status").json()
    sync_request = {"sync_market": False, "categories": ["水产海鲜", "staple"], "max_recipes": 6, "sources": ["howtocook"]}
    response = client.post("/api/v1/data/sync", json=sync_request)
    assert response.status_code == 200
    sync = response.json()
    after = sync["status"]
    assert sync["synced_recipes_added_or_updated"] == 2
    assert sync["market_items_updated"] == 0
    assert after == client.get("/api/v1/data/status").json()
    assert after["last_recipe_sync_at"]
    assert after["seed_recipes"] == before["seed_recipes"]
    assert after["synced_oss_recipes"] == before["synced_oss_recipes"] + 2
    assert after["total_recipes"] == before["total_recipes"] + 2
    for category in ("水产海鲜", "主食面饭"):
        assert after["category_counts"][category] == before["category_counts"].get(category, 0) + 1

    stored = {r.name: r for r in app.state.store.list_synced_recipes()}
    fish = stored["葱蒸鲳鱼"]
    assert fish.source_url and fish.source_url.startswith("https://github.com/Anduin2017/HowToCook/")
    assert fish.ingredients[0].name == "鲳鱼"
    assert fish.ingredients[0].amount == 360
    assert fish.steps[-1].timer_seconds == 540
    filtered = client.get("/api/v1/recipes", params={"catalog_category": "水产海鲜"}).json()
    assert fish.id in {r["id"] for r in filtered}
    assert all(r["catalog_category"] == "水产海鲜" for r in filtered)
    assert client.get("/api/v1/recipes", params={"catalog_category": "暖心汤羹", "q": "鲳鱼"}).json() == []
    assert len(client.get("/api/v1/recipes", params={"catalog_category": "水产海鲜", "limit": 1}).json()) == 1
    assert client.get("/api/v1/recipes", params={"limit": 501}).status_code == 422

    staple = stored["紫甘蓝炒饭"]
    timeline = client.post("/api/v1/timeline", json={"recipe_ids": [staple.id]})
    assert timeline.status_code == 200
    assert timeline.json()["nodes"][-1]["phase"] == "active_fry"
    plan = client.post("/api/v1/plans/generate", json={"liked_recipe_ids": [fish.id, staple.id]}).json()
    assert {fish.id, staple.id} <= {dish["recipe_id"] for dish in plan["days"][0]["dishes"]}
    assert client.post("/api/v1/data/sync", json=sync_request).json()["status"]["total_recipes"] == after["total_recipes"]

    seed = next(recipe for recipe in get_all_recipes() if recipe.id == "oss_hongshaorou")
    conflict = seed.model_copy(update={"name": "同 ID 的同步菜谱"})
    app.state.store.upsert_synced_recipes([(conflict, "fixture", "dishes/meat_dish/conflict.md")])
    assert next(recipe for recipe in get_all_recipes(app.state.store) if recipe.id == seed.id) == seed


def test_market_snapshot_and_city_location_dynamic_platform_quotes(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    upstream_hosts: list[str] = []
    collector_client = collector._client

    def mocked_client(transport):
        assert isinstance(transport, httpx.MockTransport)
        return collector_client(transport)

    def upstream(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        upstream_hosts.append(host)
        if host == "push2.eastmoney.com":
            return httpx.Response(200, json={"data": {"diff": [
                {"f12": "lhm", "f2": 9000, "f3": -2.5},
                {"f12": "jdm", "f2": 3800, "f18": 3650},
                {"f12": "am", "f2": 3900, "f3": -1.5},
            ]}})
        if host == "datacenter-web.eastmoney.com":
            assert request.url.params["reportName"] == "RPT_ECONOMY_CPI"
            return httpx.Response(200, json={"result": {"data": [{"TIME": "2026年10月份", "NATIONAL_SAME": "0.8"}]}})
        assert host == "api.open-meteo.com"
        weather_lat, weather_lng = (float(request.url.params[field]) for field in ("latitude", "longitude"))
        assert weather_lng < 121.467
        assert collector.wgs84_to_gcj02(weather_lat, weather_lng) == pytest.approx((31.23, 121.47), abs=1e-8)
        return httpx.Response(200, json={"current": {
            "temperature_2m": 6.5, "apparent_temperature": 4.0, "weather_code": 63, "precipitation": 3.6,
        }})

    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(upstream))
    monkeypatch.setattr(collector, "_client", mocked_client)
    profiles = {city["code"]: city for city in client.get("/api/v1/location/cities").json()}
    assert profiles["shanghai"]["city_factor"] == 1.18
    assert profiles["chengdu"]["city_factor"] == 0.92

    coords = {"lat": 31.23, "lng": 121.47}
    location = client.get("/api/v1/location/factor", params=coords).json()
    assert location["city_factor"] == location["city_tier_factor"] == 1.18
    assert (location["weather_temp_c"], location["weather_label"], location["live_weather_source"]) == (6.5, "中雨", "open-meteo")
    assert location["is_rainy_or_cold"]
    assert client.get("/api/v1/location/factor", params=coords).json() == location
    assert client.get("/api/v1/location/factor", params={**coords, "live": "false"}).json()["live_weather_source"] == "builtin"
    assert upstream_hosts == ["api.open-meteo.com"]

    menu = {"recipe_ids": ["oss_hongshaorou", "oss_fanqiechaodan", "oss_mapodoufu"], "servings": 2}
    before = client.post("/api/v1/grocery", json={**menu, **coords}).json()
    assert before["market_index_note"] == ""
    response = client.post("/api/v1/data/sync", json={"sync_recipes": False})
    assert response.status_code == 200
    sync = response.json()
    assert sync["synced_recipes_added_or_updated"] == 0
    assert sync["market_items_updated"] == 3
    status = sync["status"]
    assert status == client.get("/api/v1/data/status").json()
    assert status["last_market_sync_at"]
    assert status["cpi_yoy_pct"] == 0.8 and status["cpi_period"] == "2026年10月份"
    factors = {r["commodity_code"]: r["price_multiplier"] for r in status["market_benchmarks"]}
    assert factors["lhm"] < 1 < factors["jdm"]
    assert factors["am"] < 1

    shanghai = client.post("/api/v1/grocery", json={**menu, **coords}).json()
    chengdu = client.post("/api/v1/grocery", json={**menu, "city": "成都"}).json()
    assert "上海" in shanghai["location_summary"] and "1.18" in shanghai["location_summary"]
    assert "成都" in chengdu["location_summary"] and "0.92" in chengdu["location_summary"]
    assert "配送可能延迟" in shanghai["location_summary"]
    assert all(name in shanghai["market_index_note"] for name in ("生猪", "鸡蛋", "豆一", "CPI", "0.8%"))
    before_items, sh_items, cd_items = ({i["ingredient_id"]: i for i in grocery["items"]} for grocery in (before, shanghai, chengdu))
    for ingredient, code in {"pork_belly": "lhm", "egg": "jdm", "soft_tofu": "am"}.items():
        assert sh_items[ingredient]["unit_price_ref"] == pytest.approx(before_items[ingredient]["unit_price_ref"] * factors[code])
        assert sh_items[ingredient]["unit_price_ref"] / cd_items[ingredient]["unit_price_ref"] == pytest.approx(1.18 / 0.92)
    assert sh_items["tomato"]["unit_price_ref"] == before_items["tomato"]["unit_price_ref"]
    for grocery_items, city in ((sh_items, "shanghai"), (cd_items, "chengdu")):
        pork = grocery_items["pork_belly"]
        multiplier = profiles[city]["platform_multipliers"]["xiaoxiang"]
        assert pork["platform_pack_prices"]["xiaoxiang"] == round(pork["unit_price_ref"] * pork["pack_size"] * multiplier * 0.98, 2)
    assert sh_items["pork_belly"]["platform_pack_prices"]["hema"] > sh_items["pork_belly"]["platform_pack_prices"]["xiaoxiang"]
    assert sh_items["soft_tofu"]["platform_pack_prices"]["dingdong"] < sh_items["soft_tofu"]["platform_pack_prices"]["xiaoxiang"]
    for grocery in (shanghai, chengdu):
        for quote in grocery["platform_quotes"]:
            total = sum(
                item["platform_pack_prices"][quote["platform_id"]] * item["packs_needed"]
                for item in grocery["items"] if not item["in_fridge"]
            )
            assert quote["estimated_checkout_basket_total"] == pytest.approx(total)
    chengdu_quotes = {quote["platform_id"]: quote for quote in chengdu["platform_quotes"]}
    for sh_quote in shanghai["platform_quotes"]:
        cd_quote = chengdu_quotes[sh_quote["platform_id"]]
        assert sh_quote["estimated_checkout_basket_total"] > cd_quote["estimated_checkout_basket_total"]
        if sh_quote["is_covered_in_city"] and sh_quote["fulfillment_mode"] == "instant":
            assert "配送可能延迟" in sh_quote["relay_instruction"]
    plan = client.post("/api/v1/plans/generate", json=coords).json()
    assert "中雨" in plan["days"][0]["weather_context"] and "6.5°C" in plan["days"][0]["weather_context"]
    assert upstream_hosts == ["api.open-meteo.com", "push2.eastmoney.com", "datacenter-web.eastmoney.com"]


def test_mmr_recommendation_v2_weather_diversity_and_reasons(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    class NovemberClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 18, 12, tzinfo=tz)

    def unexpected_network(*args, **kwargs):
        pytest.fail("推荐和换菜应只使用本地数据")

    monkeypatch.setattr(engine, "datetime", NovemberClock)
    monkeypatch.setattr(collector, "_client", unexpected_network)

    def recommend(**fields):
        response = client.post("/api/v1/plans/generate", json=fields)
        assert response.status_code == 200
        return response.json()["days"][0]

    cold = recommend(weather_temp_c=5, city="上海")
    hot = recommend(weather_temp_c=33, city="上海")
    assert "5°C" in cold["weather_context"]
    assert "33°C" in hot["weather_context"]
    assert any("暖胃优选" in reason for dish in cold["dishes"] for reason in dish["recommend_reasons"])
    assert any("清爽开胃" in reason for dish in hot["dishes"] for reason in dish["recommend_reasons"])

    def long_stews(day):
        return sum(
            any(step["phase"] == "parallel_cook" and step["duration_minutes"] >= 20 for step in dish["steps"])
            for dish in day["dishes"]
        )

    assert long_stews(cold) > long_stews(hot)
    assert hot == recommend(weather_temp_c=33, city="上海")

    first = recommend(weather_temp_c=33, variation_seed=1)
    second = recommend(weather_temp_c=33, variation_seed=2)
    assert first == recommend(weather_temp_c=33, variation_seed=1)
    assert {d["recipe_id"] for d in first["dishes"]} != {d["recipe_id"] for d in second["dishes"]}

    assert client.post("/api/v1/fridge", json={"name": "嫩豆腐", "amount": 400, "unit": "g", "shelf_life_days": 1}).status_code == 200
    stocked = recommend(pantry_ingredients=["西红柿"])
    assert any("临期嫩豆腐" in reason for dish in stocked["dishes"] for reason in dish["recommend_reasons"])
    for day in (cold, hot, first, second, stocked):
        assert "MMR" in day["algorithm_summary"]
        assert len(day["dishes"]) == 3
        categories = {d["category"] for d in day["dishes"]}
        assert {"soup", "veg"} <= categories and categories & {"meat", "mixed"}
        seen = set()
        for dish in day["dishes"]:
            assert 1 <= len(dish["recommend_reasons"]) <= 3
            main = {i["ingredient_id"] for i in dish["ingredients"] if not i["is_pantry_staple"] and not i["is_optional"]}
            assert not (seen & main)
            seen |= main

    assert client.put("/api/v1/preferences", json={"city_name": "上海"}).status_code == 200
    swap = client.post("/api/v1/plans/swap", json={
        "current_recipe_id": stocked["dishes"][0]["recipe_id"],
        "exclude_recipe_ids": [dish["recipe_id"] for dish in stocked["dishes"]],
    })
    assert swap.status_code == 200
    assert swap.json()["recommend_reasons"]
    assert swap.json()["recipe_id"] not in {dish["recipe_id"] for dish in stocked["dishes"]}


def test_fridge_only_mode_recommends_from_stock_and_replenishes_shortfall(client: TestClient) -> None:
    request = {"servings": 2, "fridge_only": True, "weather_temp_c": 20}
    empty = client.post("/api/v1/plans/generate", json=request).json()["days"][0]
    assert len(empty["dishes"]) == 3
    assert "先往冰箱录入食材" in empty["algorithm_summary"]
    pantry_only = client.post("/api/v1/plans/generate", json={**request, "pantry_ingredients": ["食用盐"]}).json()["days"][0]
    assert pantry_only["dishes"] == []

    for name, amount, unit in (("五花肉", 200, "g"), ("番茄", 2, "颗"), ("鸡蛋", 3, "个")):
        assert client.post("/api/v1/fridge", json={"name": name, "amount": amount, "unit": unit}).status_code == 200

    response = client.post("/api/v1/plans/generate", json={**request, "pantry_ingredients": ["带皮五花肉"]})
    assert response.status_code == 200
    day = response.json()["days"][0]
    dishes = day["dishes"]
    recipe_ids = [dish["recipe_id"] for dish in dishes]
    assert recipe_ids == ["oss_fanqiechaodan", "oss_hongshaorou"]
    assert "围绕冰箱 3 样存菜排菜" in day["algorithm_summary"]
    assert all(0 < dish["fridge_coverage_ratio"] <= 1 for dish in dishes)
    assert dishes[0]["fridge_coverage_ratio"] == 1
    assert dishes[0]["missing_core_ingredients"] == []
    assert dishes[0]["source_label"] == "精选家常"
    assert "🧊 冰箱食材全齐·免买主料" in dishes[0]["recommend_reasons"]
    assert dishes[1]["fridge_coverage_ratio"] == pytest.approx(200 / 350)
    assert dishes[1]["missing_core_ingredients"] == ["带皮五花肉差150g"]
    assert "🧊 用掉冰箱五花肉·仅补差额" in dishes[1]["recommend_reasons"]

    partial_menu = client.post("/api/v1/plans/generate", json={**request, "excluded_ingredients": ["黄冰糖"]}).json()["days"][0]
    stir_fry = next(dish for dish in partial_menu["dishes"] if dish["recipe_id"] == "oss_qingjiaorousi")
    assert stir_fry["missing_core_ingredients"] == ["缺螺丝椒200g"]

    response = client.post("/api/v1/grocery", json={"recipe_ids": recipe_ids, "servings": 2, "pantry_ingredients": ["五花肉"]})
    assert response.status_code == 200
    grocery = response.json()
    items = {item["ingredient_id"]: item for item in grocery["items"]}
    for ingredient_id, needed in (("tomato", 320), ("egg", 3)):
        assert items[ingredient_id]["in_fridge"] is True
        assert items[ingredient_id]["fridge_deducted_amount"] == needed
        assert items[ingredient_id]["packs_needed"] == 0
    pork = items["pork_belly"]
    assert pork["in_fridge"] is False
    assert (pork["fridge_deducted_amount"], pork["total_amount"], pork["unit"]) == (200, 150, "g")
    assert "带皮五花肉 150g" in grocery["clipboard_summary_text"]
    assert {item["name"]: item["amount"] for item in client.get("/api/v1/fridge").json()} == {"五花肉": 200, "番茄": 2, "鸡蛋": 3}


def test_amap_poi_search_and_neighborhood_dynamic_pricing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    key = "test-amap-key-1234"
    calls: list[str] = []
    seasonal_temp = collector.resolve_location_context(city="上海", live_network=False).weather_temp_c

    def upstream(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.host == "nominatim.openstreetmap.org":
            assert request.url.params["q"] == "上海 世纪花苑"
            return httpx.Response(200, json=[])
        if request.url.host == "photon.komoot.io":
            assert request.url.params["q"] == "上海 世纪花苑"
            return httpx.Response(200, json={"features": []})
        assert request.url.host == "restapi.amap.com"
        assert request.url.params["key"] == key
        if request.url.path == "/v3/place/text":
            assert request.url.params["keywords"] == "世纪花苑"
            assert request.url.params["city"] == "上海"
            assert request.url.params["citylimit"] == "false"
            return httpx.Response(200, json={"status": "1", "pois": [{
                "id": "hangzhou-example", "name": "世纪花苑", "cityname": "杭州市", "location": "120.1671508,30.3090873",
            }, {
                "id": "B00155L2P7", "name": "世纪花苑", "address": "沪太路909弄", "pname": "上海市",
                "cityname": "上海市", "adname": "静安区", "business_area": "大宁", "location": "121.433584,31.272381",
            }]})
        if request.url.path == "/v3/geocode/regeo":
            assert request.url.params["location"] == "121.433584,31.272381"
            return httpx.Response(200, json={"status": "1", "regeocode": {
                "formatted_address": "上海市静安区沪太路909弄",
                "addressComponent": {"province": "上海市", "district": "静安区", "adcode": "310106", "township": "彭浦镇"},
            }})
        assert request.url.path == "/v3/weather/weatherInfo"
        assert request.url.params["city"] == "310106"
        return httpx.Response(200, json={"status": "1", "lives": [{"temperature": str(seasonal_temp), "weather": "晴"}]})

    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(upstream))
    config_path = "/api/v1/location/amap-config"
    poi_path = "/api/v1/location/search-poi"
    poi_query = {"keywords": "世纪花苑", "city": "上海"}
    assert client.get(poi_path).status_code == 422
    assert client.get(config_path).json() == {"has_api_key": False, "masked_key": "", "provider_mode": "amap_compatible_poi"}
    fallback = client.get(poi_path, params=poi_query).json()[0]
    assert (fallback["name"], fallback["district"], fallback["source"]) == ("世纪花苑", "静安区", "amap_compatible")

    saved = client.put(config_path, json={"api_key": key})
    assert saved.status_code == 200 and key not in saved.text
    assert saved.json() == {"has_api_key": True, "masked_key": "test****1234", "provider_mode": "amap_official"}
    assert client.get(config_path).json() == saved.json()
    official = client.get(poi_path, params=poi_query).json()[0]
    assert (official["id"], official["district"], official["source"], official["coord_system"]) == ("B00155L2P7", "静安区", "amap", "GCJ-02")

    factor_path = "/api/v1/location/factor"
    center = {"city": "上海", "poi_name": official["name"], "district": official["district"], "lat": official["lat"], "lng": official["lng"]}
    outer = {"city": "上海", "district": "崇明区"}
    central_context = client.get(factor_path, params=center).json()
    outer_context = client.get(factor_path, params={**outer, "live": False}).json()
    assert client.get(factor_path, params={"lat": 31.23, "lng": 121.47, "live": False}).json()["city_factor"] == 1.18
    assert central_context["location_provider"] == "高德地图开放平台"
    assert central_context["live_weather_source"] == "amap"
    assert (central_context["poi_name"], central_context["district_name"]) == ("世纪花苑", "静安区")
    assert (central_context["city_factor"], central_context["micro_area_factor"], central_context["effective_price_factor"]) == (1.18, 1.04, 1.227)
    assert (outer_context["district_name"], outer_context["micro_area_factor"], outer_context["effective_price_factor"]) == ("崇明区", 0.95, 1.121)

    menu = {"servings": 2, "recipe_ids": ["oss_hongshaorou", "oss_fanqiechaodan", "oss_mapodoufu"]}
    central_grocery, outer_grocery = (client.post("/api/v1/grocery", json={**menu, **place}).json() for place in (center, outer))
    assert central_grocery["location_summary"].startswith("上海 · 静安区 · 世纪花苑 · 商圈系数 ×1.227")
    assert outer_grocery["location_summary"].startswith("上海 · 崇明区 · 商圈系数 ×1.121")
    central_quotes, outer_quotes = (
        {quote["platform_id"]: quote["estimated_checkout_basket_total"] for quote in grocery["platform_quotes"]}
        for grocery in (central_grocery, outer_grocery)
    )
    assert central_quotes.keys() == outer_quotes.keys() == _SHOPPING_PLATFORMS
    assert all(central_quotes[pid] > outer_quotes[pid] for pid in central_quotes)

    for path, fields in (
        ("/api/v1/plans/generate", {"weather_temp_c": 20, "budget_per_meal": 200}),
        ("/api/v1/plans/swap", {"current_recipe_id": "oss_hongshaorou"}),
    ):
        central, outlying = (client.post(path, json={**fields, **place}).json() for place in (center, outer))
        if path.endswith("generate"):
            central, outlying = (plan["days"][0] for plan in (central, outlying))
            assert [d["recipe_id"] for d in central["dishes"]] == [d["recipe_id"] for d in outlying["dishes"]]
            assert central["total_estimated_cost"] > outlying["total_estimated_cost"]
        else:
            assert central["recipe_id"] == outlying["recipe_id"]
            assert central["estimated_dish_cost"] > outlying["estimated_dish_cost"]
    assert client.put(config_path, json={"api_key": ""}).json()["provider_mode"] == "amap_compatible_poi"
    assert calls == ["/search", "/api/", "/v3/place/text", "/v3/geocode/regeo", "/v3/weather/weatherInfo"]


@pytest.mark.parametrize(("temperature", "reason"), [(8, "暖胃优选"), (13, "雨雪天暖胃")])
def test_amap_rain_weather_weights_warming_dishes(client: TestClient, monkeypatch: pytest.MonkeyPatch, temperature: int, reason: str) -> None:
    monkeypatch.setenv("AMAP_WEB_SERVICE_KEY", "mock-amap-web-key")
    location = {"city": "上海", "district": "静安区", "lat": 31.272381, "lng": 121.433584}

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "restapi.amap.com"
        if request.url.path == "/v3/geocode/regeo":
            return httpx.Response(200, json={"status": "1", "regeocode": {"addressComponent": {"adcode": "310106"}}})
        assert request.url.path == "/v3/weather/weatherInfo"
        return httpx.Response(200, json={"status": "1", "lives": [{"temperature": str(temperature), "weather": "小雨"}]})

    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(upstream))
    weather = client.get("/api/v1/location/factor", params=location).json()
    assert (weather["live_weather_source"], weather["weather_temp_c"], weather["weather_label"]) == ("amap", temperature, "小雨")
    response = client.post("/api/v1/plans/generate", json={**location, "variation_seed": 1})
    assert response.status_code == 200
    day = response.json()["days"][0]
    assert "小雨" in day["weather_context"]
    assert any(reason in explanation for dish in day["dishes"] for explanation in dish["recommend_reasons"])


@pytest.mark.parametrize(("cached_factors", "expected"), [({}, 1.18), ({"micro_area_factor": 1.04}, 1.227), (
    {"micro_area_factor": 1.04, "effective_price_factor": 1.23}, 1.23,
)])
def test_offline_location_preserves_legacy_cache_price_factors(client: TestClient, cached_factors: dict, expected: float) -> None:
    app.state.store.set_cached_location("31.270,121.430:上海", {"city_name": "上海", "city_factor": 1.18, **cached_factors})
    location = engine._offline_location(app.state.store, "上海", 31.27, 121.43)
    assert location.micro_area_factor == cached_factors.get("micro_area_factor", 1.0)
    assert location.effective_price_factor == expected


def test_nearby_markets_amap_lookup_and_network_fallback(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AMAP_WEB_SERVICE_KEY", "mock-amap-web-key")
    path = "/api/v1/location/nearby-markets"
    params = {"lat": 31.212552, "lng": 121.457963, "city": "上海", "district": "徐汇区", "radius": 2000}

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "restapi.amap.com" and request.url.path == "/v3/place/around"
        assert dict(request.url.params) == {
            "key": "mock-amap-web-key", "location": "121.457963,31.212552", "keywords": "菜市场|农贸市场", "radius": "2000", "offset": "10",
        }
        return httpx.Response(200, json={"status": "1", "pois": [
            {"id": "bad", "name": "无效位置信息", "location": "121,91"},
            {"id": "far", "name": "西安东区市场", "distance": "100", "location": "108.954431,34.239090"},
            {
                "id": "market-poi", "name": "社区菜市场", "address": "复兴中路125号", "adname": "徐汇区",
                "cityname": [], "pname": "上海市", "distance": "136", "location": "121.45903,31.21357",
            },
        ]})

    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(upstream))
    response = client.get(path, params=params)
    assert response.status_code == 200
    assert response.json() == [{
        "id": "market-poi", "name": "社区菜市场", "address": "复兴中路125号", "district": "徐汇区", "city": "上海市",
        "distance_meters": 136, "lat": 31.21357, "lng": 121.45903, "coord_system": "GCJ-02", "market_type": "农贸菜市场", "source": "amap_around",
    }]

    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(offline))
    response = client.get(path, params=params)
    assert response.status_code == 200
    markets = response.json()
    assert {market["source"] for market in markets} == {"builtin"}
    assert (markets[0]["id"], markets[0]["distance_meters"]) == ("B00155ICH5", 0)


def test_nearby_markets_offline_city_district_and_distance(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    path = "/api/v1/location/nearby-markets"

    def unexpected_request(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected offline request to {request.url.host}")

    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(unexpected_request))
    params = {"lat": 31.222552, "lng": 121.457963, "city": "shanghai", "district": "徐汇"}
    response = client.get(path, params=params)
    assert response.status_code == 200
    markets = response.json()
    assert len(markets) >= 2
    assert {(market["city"], market["district"], market["source"], market["coord_system"]) for market in markets} == {
        ("上海市", "徐汇区", "builtin", "GCJ-02"),
    }
    distances = [market["distance_meters"] for market in markets]
    assert distances[0] == 1112 and distances == sorted(distances)
    assert all(market["city"] == "上海市" for market in client.get(path, params={"lat": params["lat"], "lng": params["lng"]}).json())
    assert client.get(path).json()[0]["distance_meters"] is None
    assert client.get(path, params={"city": "未收录城市"}).json() == []
    assert client.get(path, params={"city": "上海市", "district": "未收录区"}).json() == client.get(path).json()


def test_nearby_markets_respect_coordinates_in_xian_and_remote_areas(client: TestClient) -> None:
    path = "/api/v1/location/nearby-markets"
    for city_hint in ({}, {"city": "西安"}, {"city": "上海", "district": "徐汇区"}):
        response = client.get(path, params={"lat": 34.256677, "lng": 108.951611, "radius": 1000, **city_hint})
        assert response.status_code == 200
        markets = response.json()
        assert markets[0]["name"] == "南柳巷早市" and markets[0]["distance_meters"] == 0
        assert all(market["city"] == "西安市" and market["distance_meters"] <= 30_000 for market in markets)

    for lat, lng, city_hint in ((39.0, 83.0, "西安"), (0.0, -150.0, "上海"), (31.22, 121.10, "上海")):
        response = client.get(path, params={"lat": lat, "lng": lng, "city": city_hint, "radius": 500})
        assert response.status_code == 200
        assert response.json() == []


@pytest.mark.parametrize("params", [{"lat": 90.1}, {"lng": -180.1}, {"lat": "NaN"}, {"lng": "inf"}, {"radius": 499}, {"radius": 10001}])
def test_nearby_markets_rejects_invalid_coordinates_or_radius(client: TestClient, params: dict) -> None:
    assert client.get("/api/v1/location/nearby-markets", params=params).status_code == 422


def test_hangzhou_santang_qinyuan_poi_hierarchy_and_rapid_search(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    search_path = "/api/v1/location/search-poi"
    query = {"keywords": "三塘沁园", "city": "杭州市"}
    nominatim_row = {
        "display_name": "三塘沁园, 东新街道, 拱墅区, 杭州市, 浙江省, 中国",
        "lat": "30.3090873", "lon": "120.1671508",
        "address": {"residential": "三塘沁园", "suburb": "东新街道", "city": "拱墅区", "state": "浙江省"},
    }
    nominatim_queries: list[str] = []
    photon_queries: list[str] = []
    waits: list[float] = []
    now = 100.0
    nominatim_status = "ok"

    def sleep(seconds: float) -> None:
        nonlocal now
        waits.append(seconds)
        now += seconds

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.host == "nominatim.openstreetmap.org":
            nominatim_queries.append(request.url.params["q"])
            assert request.extensions["timeout"]["connect"] == 4.0
            assert request.extensions["timeout"]["read"] == 8.0
            if nominatim_queries[-1].startswith("上海 "):
                return httpx.Response(200, json=[])
            if nominatim_status == "timeout":
                raise httpx.ConnectTimeout("mock timeout", request=request)
            return httpx.Response(200, json=[nominatim_row] if nominatim_status == "ok" else [])
        if request.url.host == "photon.komoot.io":
            assert request.url.path == "/api/"
            assert request.url.params["limit"] == "8"
            photon_queries.append(request.url.params["q"])
            if photon_queries[-1].startswith("上海 "):
                return httpx.Response(200, json={"features": []})
            properties = {"name": "三塘沁园", "district": "东新街道", "city": "杭州市", "state": "浙江省"}
            if nominatim_status == "timeout":
                properties["county"] = "拱墅区"
            return httpx.Response(200, json={"features": [{
                "geometry": {"type": "Point", "coordinates": [120.1671508, 30.3090873]},
                "properties": properties,
            }]})
        assert request.url.host == "api.open-meteo.com"
        return httpx.Response(503)

    transport = httpx.MockTransport(upstream)
    original_client = collector._client
    with monkeypatch.context() as live:
        live.setitem(app.state._state, "collector_transport", None)
        live.setattr(collector, "_client", lambda _: original_client(transport))
        live.setattr(collector, "_nominatim_cache", {})
        live.setattr(collector, "_nominatim_next_request", 0.0)
        live.setattr(collector, "monotonic", lambda: now)
        live.setattr(collector, "sleep", sleep)

        assert client.get(search_path, params={**query, "city": "杭州"}).json()
        first, second = (client.get(search_path, params=query) for _ in range(2))
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        poi = first.json()[0]
        assert (poi["name"], poi["province"], poi["city"], poi["district"], poi["business_area"]) == (
            "三塘沁园", "浙江省", "杭州市", "拱墅区", "东新街道",
        )
        assert nominatim_queries == ["杭州 三塘沁园", "杭州市 三塘沁园"]
        assert waits == pytest.approx([0.9])
        assert not photon_queries

        selection = {"city": poi["city"], "district": poi["district"], "poi_name": poi["name"], "lat": poi["lat"], "lng": poi["lng"]}
        response = client.get("/api/v1/location/factor", params=selection)
        assert response.status_code == 200
        factor = response.json()
        assert (factor["city_name"], factor["district_name"], factor["poi_name"]) == ("杭州", "拱墅区", "三塘沁园")
        assert (factor["micro_area_factor"], factor["effective_price_factor"]) == (1.04, 1.165)

    monkeypatch.setitem(app.state._state, "collector_transport", transport)
    for nominatim_status, district in (("empty", ""), ("timeout", "拱墅区")):
        response = client.get(search_path, params=query)
        assert response.status_code == 200
        fallback = response.json()[0]
        assert (fallback["name"], fallback["province"], fallback["city"], fallback["district"], fallback["business_area"]) == (
            "三塘沁园", "浙江省", "杭州市", district, "东新街道",
        )
        assert fallback["coord_system"] == "GCJ-02"
        assert (fallback["lat"], fallback["lng"]) == (poi["lat"], poi["lng"])
        assert (fallback["lat"], fallback["lng"]) != (30.3090873, 120.1671508)
    assert photon_queries == ["杭州市 三塘沁园"] * 2

    nominatim_status = "ok"
    for keywords in ("三塘沁园", "杭州三塘沁园"):
        response = client.get(search_path, params={"keywords": keywords, "city": "上海"})
        assert response.status_code == 200
        match = response.json()[0]
        assert (match["name"], match["city"], match["district"]) == ("三塘沁园", "杭州市", "拱墅区")
    assert nominatim_queries[-3:] == ["上海 三塘沁园", "三塘沁园", "杭州三塘沁园"]
    assert photon_queries[-1] == "上海 三塘沁园"
    assert client.get(search_path, params={"keywords": "三塘沁园"}).json()[0]["city"] == "杭州市"


def test_multi_source_open_recipes_sync_and_hoc_batch_scaling(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def recipe_archive(path: str, markdown: str) -> bytes:
        stream = BytesIO()
        with tarfile.open(fileobj=stream, mode="w:gz") as archive:
            content = markdown.encode()
            entry = tarfile.TarInfo(path)
            entry.size = len(content)
            archive.addfile(entry, BytesIO(content))
        return stream.getvalue()

    archives = {
        "/Anduin2017/HowToCook/tar.gz/refs/heads/master": recipe_archive(
            "HowToCook-master/dishes/vegetable_dish/西红柿拌黄瓜.md",
            "# 西红柿拌黄瓜的做法\n\n## 原料\n- 西红柿 200 克\n- 黄瓜 120 克\n\n## 操作\n- 番茄与黄瓜切片后拌匀。\n",
        ),
        "/Gar-b-age/CookLikeHOC/tar.gz/refs/heads/main": recipe_archive(
            "CookLikeHOC-main/炖菜/莲藕煨鸡腿.md",
            "# 莲藕煨鸡腿\n\n## 原料\n- 去骨鸡腿肉\n- 莲藕\n\n## 做法\n- 加入2250g去骨鸡腿肉、1500g莲藕炖煮25分钟（15份）。\n",
        ),
    }
    csv = (
        "id,name,stuff,methods,tags,difficulty,bv,link\n"
        "1,番茄拌黄瓜,番茄、黄瓜,拌,,简单,,\n"
        "2,芹菜炒虾仁,芹菜、虾仁,炒,,简单,BV1fixture,\n"
        "3,本帮红烧肉,五花肉,焖,,普通,,\n"
    )

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.url.host == "codeload.github.com":
            return httpx.Response(200, content=archives[request.url.path])
        assert request.url.host == "raw.githubusercontent.com"
        assert request.url.path == "/YunYouJun/cook/main/packages/data/recipe.csv"
        return httpx.Response(200, content=csv.encode())

    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(upstream))
    sync_request = {"sync_market": False, "max_recipes": 6, "sources": ["howtocook", "cooklikehoc", "yunyoujun_cook"]}
    response = client.post("/api/v1/data/sync", json=sync_request)
    assert response.status_code == 200
    result = response.json()
    assert result["synced_recipes_added_or_updated"] == result["status"]["synced_oss_recipes"] == 3
    status = client.get("/api/v1/data/status").json()
    assert result["status"] == status
    assert status["source_counts"] == {"Anduin2017/HowToCook": 1, "Gar-b-age/CookLikeHOC": 1, "YunYouJun/cook": 1}
    recipes = {recipe.name: recipe for recipe in app.state.store.list_synced_recipes()}
    assert set(recipes) == {"西红柿拌黄瓜", "莲藕煨鸡腿", "芹菜炒虾仁"}
    assert recipes["西红柿拌黄瓜"].source_label == "HowToCook"
    assert recipes["芹菜炒虾仁"].source_url == "https://www.bilibili.com/video/BV1fixture"
    hoc = recipes["莲藕煨鸡腿"]
    assert hoc.base_servings == 2
    assert {i.name: (i.amount, i.unit) for i in hoc.ingredients} == {"去骨鸡腿肉": (300, "g"), "莲藕": (200, "g")}
    assert "两人用量折算" in hoc.tips
    assert "300g去骨鸡腿肉、200g莲藕" in hoc.steps[0].instruction
    assert "2份" in hoc.steps[0].instruction
    assert hoc.source_url.startswith("https://github.com/Gar-b-age/CookLikeHOC/")
    planned = scale_recipe(hoc, 2)
    assert (planned.source_label, planned.source_url) == ("老乡鸡开源溯源", hoc.source_url)
    assert {i.name: i.scaled_amount for i in planned.ingredients} == {"去骨鸡腿肉": 300, "莲藕": 200}
    for source, name in {"howtocook": "西红柿拌黄瓜", "laoxiangji": "莲藕煨鸡腿", "cook": "芹菜炒虾仁"}.items():
        ranked = client.get("/api/v1/recipes/best-value", params={"source_filter": source}).json()
        assert ranked["source_filter"] == source
        assert [item["recipe_id"] for item in ranked["items"]] == [recipes[name].id]
    assert client.post("/api/v1/data/sync", json=sync_request).json()["status"]["source_counts"] == status["source_counts"]
