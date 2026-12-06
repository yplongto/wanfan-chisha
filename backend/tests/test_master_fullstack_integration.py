from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Iterator
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app


ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "miniprogram"
ADAPTER = NATIVE / "utils/fullstack-adapter.js"
RECIPE = "oss_fanqiechaodan"
MENU = ["oss_qingzhengluyu", "priv_yumipaigutang", "oss_xiangweixiaochaohuangniurou"]
PLATFORMS = {"xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DB_PATH", str(tmp_path / "fullstack.sqlite"))
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "false")
    for field in ("store", "llm", "affiliate_price_adapter"):
        monkeypatch.setitem(app.state._state, field, None)
    for metric in ("total_requests", "error_requests", "total_latency_ms"):
        monkeypatch.setitem(app.state._state, metric, 0)
    try:
        with TestClient(app, headers={"X-Device-Id": "native-fullstack-tests"}) as test_client:
            yield test_client
    finally:
        if app.state.store is not None:
            app.state.store.close()


def api(client: TestClient, path: str, *, payload: dict | None = None, params: dict | None = None):
    url = f"/api/v1{path}"
    response = client.get(url, params=params) if payload is None else client.post(url, json=payload)
    assert response.status_code == 200, f"{url}: {response.status_code} {response.text}"
    return response.json()


def call_adapter(function: str, *args):
    node = shutil.which("node")
    assert node, "Node.js on PATH is required to verify the native adapter"
    script = """
        const fs = require('node:fs');
        const adapter = require(process.argv[1]);
        const args = JSON.parse(fs.readFileSync(0, 'utf8'));
        process.stdout.write(JSON.stringify(adapter[process.argv[2]](...args)));
    """
    run = subprocess.run([node, "-e", script, str(ADAPTER), function], input=json.dumps(args), capture_output=True, encoding="utf-8", timeout=10)
    assert run.returncode == 0, f"{function}: {run.stderr}"
    return json.loads(run.stdout)


def cents(yuan: int | float) -> int:
    return int((Decimal(str(yuan)) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def assert_money(adapted: dict, raw: dict, fields: dict[str, str]) -> None:
    for output, source in fields.items():
        assert type(adapted[output]) is int, output
        assert adapted[output] == cents(raw[source]), f"{output} from {source}"


def assert_dish(adapted: dict, raw: dict) -> None:
    recipe_id = raw.get("recipe_id", raw.get("id"))
    assert adapted["recipeId"] == adapted["backendRecipeId"] == recipe_id
    assert isinstance(adapted["backendRecipeId"], str) and adapted["backendRecipeId"]
    assert adapted["title"] == raw["name"] and adapted["title"]
    assert adapted["category"] == raw["category"] and adapted["categoryLabel"]
    assert type(adapted["lunchboxFriendly"]) is bool
    assert adapted["tags"] == raw["flavor_tags"]
    assert [step["text"] for step in adapted["steps"]] == [step["instruction"].strip() for step in raw["steps"]]
    assert adapted["steps"] and all(isinstance(step["minutes"], (int, float)) and type(step["timer"]) is int for step in adapted["steps"])

    ingredients = raw.get("scaled_ingredients", raw.get("ingredients"))
    assert ingredients and len(adapted["ingredients"]) == len(ingredients)
    for ingredient, source in zip(adapted["ingredients"], ingredients, strict=True):
        assert ingredient["name"] == source["name"].strip()
        assert ingredient["amount"] == source.get("scaled_amount", source["amount"])
        assert isinstance(ingredient["unit"], str) and type(ingredient["inFridge"]) is bool
        assert isinstance(ingredient["substitutes"], list)
        if "estimated_cost" in source:
            assert_money(ingredient, source, {"costCents": "estimated_cost"})


def test_fused_native_assets_exist() -> None:
    project = json.loads((ROOT / "project.config.json").read_text(encoding="utf-8"))
    assert project["miniprogramRoot"] == "miniprogram/"
    assert project["cloudfunctionRoot"] == "cloudfunctions/"
    styles = (NATIVE / "app.wxss").read_text(encoding="utf-8")
    for token in ("--tray-bg", "--espresso", "--tangerine", "--green"):
        assert re.search(rf"{token}\s*:\s*#[0-9a-f]{{6}}\b", styles, re.IGNORECASE), token
    assert "ChillRoundM" in styles
    assert (NATIVE / "utils/backend-client.js").is_file()
    assert ADAPTER.is_file()
    assert "backendRecipeId" in (ROOT / "cloudfunctions/menuRoom/index.js").read_text(encoding="utf-8")
    assert len(list((NATIVE / "assets/dishes").glob("*.jpg"))) > 300


def test_dish_asset_listing_images_and_invalid_paths(client: TestClient) -> None:
    catalog = api(client, "/assets/dishes")
    files = catalog["files"]
    assert type(catalog["count"]) is int and catalog["count"] == len(files) > 300
    assert files == sorted(set(files))
    assert all(Path(file).name == file and Path(file).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} for file in files)
    assert catalog["base_url"] == "/assets/dishes/"

    image = client.get(catalog["base_url"] + files[0])
    assert image.status_code == 200
    assert image.headers["content-type"].startswith("image/")
    assert image.content == (NATIVE / "assets/dishes" / files[0]).read_bytes()
    assert image.content.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or (
        image.content[:4] == b"RIFF" and image.content[8:12] == b"WEBP"
    )
    for name in ("missing.png", "..%2Fapp.js", "bad-extension.txt"):
        assert client.get(catalog["base_url"] + name).status_code in {400, 404}, name


def test_recipe_list_and_scaled_detail_adapters(client: TestClient) -> None:
    detail = api(client, f"/recipes/{RECIPE}", params={"servings": 4, "city": "上海"})
    recipes = api(client, "/recipes", params={"q": detail["name"], "limit": 20})
    raw = next(recipe for recipe in recipes if recipe["id"] == RECIPE)
    item = call_adapter("adaptRecipeListItem", raw)
    assert_dish(item, raw)
    assert item["id"] == RECIPE and item["servings"] == raw["base_servings"]
    assert raw["cheapest_dish_cost"] > 0
    assert_money(item, raw, {"costCents": "cheapest_dish_cost"})
    assert item["valueScore"] == raw["value_score"] and isinstance(item["socialRatings"], list)

    adapted = call_adapter("adaptRecipeDetail", detail)
    assert_dish(adapted, detail)
    assert adapted["id"] == RECIPE and adapted["servings"] == 4
    assert adapted["totalMinutes"] == detail["total_minutes"]
    assert adapted["ingredients"][0]["amount"] > item["ingredients"][0]["amount"]
    assert [rating["platform"] for rating in adapted["platformRatings"]] == [rating["platform"] for rating in detail["platform_ratings"]]
    assert_money(adapted, detail, {"costCents": "estimated_dish_cost"})


def test_weekly_plan_adapter(client: TestClient) -> None:
    options = {"mode": "weekly", "days": 3, "servings": 3, "city": "上海", "budget": 65.25, "seed": "weekly-integration"}
    payload = call_adapter("buildGeneratePlanPayload", options)
    raw = api(client, "/plans/generate", payload=payload)
    plan = call_adapter("adaptPlanResponse", raw, {"budget": options["budget"]})
    assert plan["mode"] == "weekly" and plan["servings"] == 3 and len(plan["days"]) == 3
    assert_money(plan, raw, {"totalCostCents": "total_estimated_cost"})
    for day, source in zip(plan["days"], raw["days"], strict=True):
        assert day["dayIndex"] == source["day_index"]
        assert day["label"] == source["day_label"] and day["label"]
        assert day["overBudget"] is (day["costCents"] > 6525)
        assert_money(day, source, {"costCents": "total_estimated_cost", "costPerPersonCents": "cost_per_person"})
        assert day["dishes"]
        for index, (dish, raw_dish) in enumerate(zip(day["dishes"], source["dishes"], strict=True), start=1):
            assert_dish(dish, raw_dish)
            assert dish["recipeDay"] == day["dayIndex"] + 1 and dish["id"] == f"{day['id']}-dish-{index}"
            assert_money(dish, raw_dish, {"costCents": "estimated_dish_cost"})
    summary = plan["weeklyBudgetSummary"]
    assert summary["totalDays"] == len(summary["dailyEstimates"]) == 3
    assert_money(summary, raw["weekly_budget_summary"], {"estimatedWeekCheckoutTotalCents": "estimated_week_checkout_total"})


def test_blind_box_and_budget_swap_adapters(client: TestClient) -> None:
    raw = api(client, "/plans/blind-box", payload={"budget": 45.67, "city": "上海", "seed": 417, "servings": 2})
    box = call_adapter("adaptBlindBoxResponse", raw)
    assert box["theme"] == raw["theme"] and box["servings"] == 2 and box["dishes"]
    assert box["withinBudget"] is raw["within_budget"]
    assert_money(box, raw, {"budgetCents": "budget", "budgetRemainingCents": "budget_remaining", "cheapestPayableTotalCents": "cheapest_payable_total"})
    assert_money(box["takeoutComparison"], raw["takeout_comparison"], {"savedVsTakeoutCents": "saved_vs_takeout"})
    for dish, source in zip(box["dishes"], raw["dishes"], strict=True):
        assert_dish(dish, source)

    raw = api(client, "/plans/optimize-budget", payload={"recipe_ids": MENU, "city": "上海", "include_next_day": True})
    optimized = call_adapter("adaptBudgetOptimizeResponse", raw)
    assert optimized["currentRecipeIds"] == MENU and optimized["optimizedRecipeIds"] == raw["optimized_recipe_ids"]
    assert optimized["alreadyOptimal"] is False and optimized["swaps"]
    assert_money(optimized, raw, {
        "currentPayableTotalCents": "current_payable_total", "optimizedPayableTotalCents": "optimized_payable_total",
        "estimatedSavingsCents": "estimated_savings",
    })
    assert optimized["estimatedSavingsCents"] > 0
    for swap, source in zip(optimized["swaps"], raw["swaps"], strict=True):
        assert swap["fromRecipeId"] == source["from_recipe_id"]
        assert swap["backendRecipeId"] == swap["toRecipeId"] == source["to_recipe_id"]
        assert swap["backendRecipeId"] in optimized["optimizedRecipeIds"] and swap["reason"]


def test_grocery_adapter_preserves_quotes_batches_and_recipe_ids(client: TestClient) -> None:
    recipe_ids = [RECIPE, MENU[0]]
    dishes = [{"backendRecipeId": recipe_id, "recipeDay": day} for recipe_id, day in zip(recipe_ids, (1, 4), strict=True)]
    payload = call_adapter("buildGroceryPayload", dishes, {"servings": 3, "city": "上海", "pantryIngredients": ["番茄"]})
    raw = api(client, "/grocery", payload=payload)
    target = {"appId": "wx0000000000000000", "path": "pages/example/index"}
    grocery = call_adapter("adaptGroceryResponse", raw, {"elephant": target})
    assert grocery["servings"] == 3 and grocery["items"]
    assert_money(grocery, raw, {"estimatedIngredientsTotalCents": "estimated_ingredients_total", "estimatedCheckoutTotalCents": "estimated_checkout_total"})
    assert {quote["key"] for quote in grocery["platformQuotes"]} == PLATFORMS
    for quote, source in zip(grocery["platformQuotes"], raw["platform_quotes"], strict=True):
        assert quote["key"] == source["platform_id"] and type(quote["complete"]) is bool
        assert_money(quote, source, {"totalCents": "estimated_checkout_payable_total", "goodsCents": "estimated_checkout_basket_total"})
        assert [dish["backendRecipeId"] for dish in quote["dishQuotes"]] == [dish["recipe_id"] for dish in source["dish_quotes"]]
    xiaoxiang = next(quote for quote in grocery["platformQuotes"] if quote["key"] == "xiaoxiang")
    assert xiaoxiang["available"] is True and xiaoxiang["target"] == target
    assert {dish["backendRecipeId"] for dish in grocery["dishCostBreakdowns"]} == set(recipe_ids)
    for item, source in zip(grocery["items"], raw["items"], strict=True):
        assert item["ingredientId"] == source["ingredient_id"] and isinstance(item["quantity"], str)
        assert item["stockCovered"] is source["in_fridge"]
        assert_money(item, source, {"estimate": "estimated_cost", "estimatedPackCostCents": "estimated_pack_cost"})
    assert grocery["procurementBatches"] and any(batch["items"] for batch in grocery["procurementBatches"])
    for batch, source in zip(grocery["procurementBatches"], raw["procurement_batches"], strict=True):
        assert batch["id"] == source["batch_id"]
        assert_money(batch, source, {"estimatedCheckoutTotalCents": "estimated_checkout_total"})


def test_city_groups_and_price_radar_adapters(client: TestClient) -> None:
    raw = api(client, "/location/cities")
    groups = call_adapter("adaptCitiesByRegion", raw)
    assert groups and len(groups) == len({group["region"] for group in groups})
    assert all(city["region"] == group["region"] for group in groups for city in group["cities"])
    cities = {city["code"]: city for group in groups for city in group["cities"]}
    assert len(cities) == len(raw) == 52
    for source in raw:
        city = cities[source["code"]]
        assert (city["name"], city["lat"], city["lng"], city["cityFactor"]) == (source["name"], source["lat"], source["lng"], source["city_factor"])
        assert city["platformMultipliers"] == source["platform_multipliers"]

    raw = api(client, "/prices/radar", params={"city": "上海", "month": 6})
    radar = call_adapter("adaptPriceRadar", raw)
    assert (radar["city"], radar["month"]) == (raw["city"], 6)
    assert radar["items"] and radar["disclaimer"]
    for item, source in zip(radar["items"], raw["items"], strict=True):
        assert item["name"] == source["ingredient_name"] and item["signalType"] == source["signal_type"]
        assert item["isCalibrated"] is source["is_calibrated"]
        assert_money(item, source, {
            "currentPackPriceCents": "current_pack_price", "referenceHighPriceCents": "reference_high_price", "dropAmountCents": "drop_amount",
        })
        assert item["trendPointsCents"] == [cents(value) for value in source["trend_points"]]
        assert item["recommendedRecipeIds"] == source["recommended_recipe_ids"]


def test_timeline_adapter_keeps_dish_identity_and_timers(client: TestClient) -> None:
    recipe_ids = [RECIPE, MENU[1]]
    raw = api(client, "/timeline", payload={"recipe_ids": recipe_ids, "servings": 3})
    timeline = call_adapter("adaptTimelineResponse", raw)
    assert timeline["dishCount"] == len(recipe_ids) and timeline["servings"] == 3
    assert timeline["orchestratedTotalMinutes"] == raw["orchestrated_total_minutes"] <= timeline["serialTotalMinutes"]
    assert timeline["keepScreenOnRecommended"] is raw["keep_screen_on_recommended"]
    assert {node["backendRecipeId"] for node in timeline["nodes"]} == set(recipe_ids)
    for node, source in zip(timeline["nodes"], raw["nodes"], strict=True):
        assert node["backendRecipeId"] == source["recipe_id"] and node["action"] == source["action"]
        assert node["startMinute"] == source["start_minute"] <= node["endMinute"] == source["end_minute"]
        assert type(node["timer"]) is int and node["timer"] == (source["timer_seconds"] or 0)


def test_cooking_logs_feed_the_savings_report_adapter(client: TestClient) -> None:
    dish = api(client, f"/recipes/{RECIPE}")
    created = api(client, "/logs", payload={
        "recipe_ids": [RECIPE], "dish_names": [dish["name"]], "total_cost": 12.34, "rating": 4,
        "servings": 2, "consume_fridge": False, "client_request_id": "native-test-log",
    })
    ledger = api(client, "/logs")
    log, = ledger["logs"]
    assert log == created and log["recipe_ids"] == [RECIPE] and type(log["id"]) is int
    assert ledger["total_meals"] == 1 and ledger["total_spent"] == log["total_cost"]
    # The native adapter has a savings report adapter and a shared currency converter for raw log amounts.
    assert call_adapter("yuanToCents", log["total_cost"]) == 1234
    raw = api(client, "/analytics/savings-report", params={"days": 7})
    report = call_adapter("adaptSavingsReport", raw)
    assert report["days"] == len(report["dailyPoints"]) == 7
    assert report["weeklyMeals"] == report["monthlyMeals"] == ledger["total_meals"]
    assert_money(report, raw, {"weeklySpentCents": "weekly_spent", "weeklySavedCents": "weekly_saved", "avgCostPerMealCents": "avg_cost_per_meal"})
    assert report["weeklySpentCents"] == 1234
    point, = [point for point in report["dailyPoints"] if point["meals"]]
    assert point["selfCookCostCents"] == report["weeklySpentCents"] and point["savedAmountCents"] == report["weeklySavedCents"]
    assert report["topCookedDishes"] == [{"dishName": dish["name"], "count": 1, "avgRating": 4}]


def test_generate_payload_defaults_and_boundary_values() -> None:
    assert call_adapter("buildGeneratePlanPayload") == {
        "city_tier_factor": 1, "mode": "daily", "days": 1, "servings": 2, "meat_ratio": 0.5,
        "max_prep_complexity": 3, "max_cook_complexity": 3, "budget_per_meal": None,
        "lunchbox_only": False, "fridge_only": False, "pantry_ingredients": [], "preferred_flavors": [],
        "excluded_ingredients": [], "liked_recipe_ids": [],
    }
    state = {"planOptions": {"mode": "weekly", "days": 9, "servings": 0, "meatRatio": -1, "maxComp": 9, "budget": -5}}
    options = {
        "servings": "9", "maxCookComplexity": 0, "cityFactor": 0.1, "area": " 上海 ",
        "lat": "31.2", "lng": "unknown", "seed": "same-menu", "flavors": ["微辣", " 微辣 "],
        "tasteAvoidText": "不吃香菜，不辣", "fridgeNames": ["鸡蛋", " 鸡蛋 "], "priorityFridgeNames": ["番茄"],
    }
    payload = call_adapter("buildGeneratePlanPayload", state, options)
    assert (payload["mode"], payload["days"], payload["servings"], payload["meat_ratio"]) == ("weekly", 7, 8, 0.5)
    assert (payload["max_prep_complexity"], payload["max_cook_complexity"], payload["budget_per_meal"]) == (5, 1, None)
    assert (payload["city"], payload["city_tier_factor"], payload["lat"]) == ("上海", 0.7, 31.2) and "lng" not in payload
    assert payload["pantry_ingredients"] == ["鸡蛋", "番茄"] and payload["preferred_flavors"] == ["微辣"]
    assert {"香菜", "芫荽", "辣椒"} <= set(payload["excluded_ingredients"])
    assert type(payload["variation_seed"]) is int and 0 <= payload["variation_seed"] < 2**32
    assert payload["variation_seed"] == call_adapter("buildGeneratePlanPayload", {}, {"seed": "same-menu"})["variation_seed"]


def test_grocery_payload_defaults_days_and_legacy_platform_ids() -> None:
    assert call_adapter("buildGroceryPayload") == {
        "city_tier_factor": 1, "recipe_ids": [], "servings": 2, "plan_days": 1, "ready_to_cook_recipe_ids": [],
        "exclude_pantry_staples": True, "include_next_day": True, "disabled_platforms": [], "preferred_platforms": [], "member_platforms": [],
        "platform_coupons": {}, "pantry_ingredients": [], "excluded_ingredient_ids": [], "ingredient_substitutions": {}, "lunchbox_only": False,
    }
    dishes = [
        {"id": "local-only"}, {"backendRecipeId": f" {RECIPE} ", "servings": 9, "recipeDay": 2, "quickPack": {"selected": True}},
        None, {"backendRecipeId": RECIPE, "recipeDay": 6}, {"backendRecipeId": MENU[0]},
    ]
    payload = call_adapter("buildGroceryPayload", dishes, {
        "recipeDays": [2, 0, None, 8], "recipeDayMap": {MENU[0]: 4},
        "disabledPlatforms": ["elephant", "xiaoxiang", "bad"], "preferredPlatforms": ["elephant", "hema"], "memberPlatforms": ["elephant", "dingdong"],
        "platformCoupons": {"elephant": 4, "xiaoxiang": "5.25", "dingdong": 0, "hema": 51, "duoduo": -1, "pupu": "bad", "unknown": 5},
        "readyToCookRecipeIds": [MENU[0], "unselected"], "excludePantryStaples": False, "includeNextDay": False,
    })
    assert payload["recipe_ids"] == [RECIPE, RECIPE, MENU[0]] and payload["servings"] == 8
    assert payload["recipe_days"] == [1, 7, 4] and payload["plan_days"] == 7
    assert payload["ready_to_cook_recipe_ids"] == [RECIPE, MENU[0]]
    assert payload["disabled_platforms"] == ["xiaoxiang"] and payload["preferred_platforms"] == ["xiaoxiang", "hema"]
    assert payload["member_platforms"] == ["xiaoxiang", "dingdong"] and payload["platform_coupons"] == {"xiaoxiang": 5.25, "dingdong": 0}
    assert payload["exclude_pantry_staples"] is payload["include_next_day"] is False
    assert call_adapter("buildGroceryPayload", [], {"platformCoupons": {"elephant": 4}})["platform_coupons"] == {"xiaoxiang": 4}
