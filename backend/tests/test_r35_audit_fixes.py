from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas import CookingStep, DishCategory, IngredientItem, ReadyToCookOption, Recipe, StepPhase
from app.store import Store

GROCERY = "/api/v1/grocery/list"
OPTIMIZE = "/api/v1/plans/optimize-budget"
FRIDGE = "/api/v1/fridge"
PREFERENCES = "/api/v1/preferences"
PROFILE = "/api/v1/profile/data"
CALIBRATIONS = "/api/v1/prices/calibrations"
RADAR = "/api/v1/prices/radar"
OWNER = {"x-wx-openid": "round35-owner"}
OTHER = {"x-wx-openid": "round35-other"}
ONLY_XIAOXIANG = ["dingdong", "hema", "pupu", "qixian", "duoduo"]
MAIN = IngredientItem(ingredient_id="r35-main", name="测试鲜肉", category="肉禽蛋", amount=400, ref_price_per_unit=0.16)


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(tmp_path / "round35.sqlite")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.delenv("WANFAN_REQUIRE_AUTH", raising=False)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        with TestClient(app) as test_client:
            yield test_client


def _post(client: TestClient, url: str, payload: dict) -> dict:
    response = client.post(url, headers=OWNER, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _save_recipe(recipe_id: str, *ingredients: IngredientItem, lunchbox: bool = True, rtc: ReadyToCookOption | None = None) -> str:
    recipe = Recipe(
        id=recipe_id, name=recipe_id, cuisine="回归测试菜系", category=DishCategory.STAPLE, catalog_category="回归测试菜类",
        lunchbox_friendly=lunchbox, ingredients=list(ingredients), ready_to_cook=rtc,
        steps=[CookingStep(step_no=1, phase=StepPhase.PREP, instruction="备齐食材", duration_minutes=5)],
    )
    app.state.store.upsert_synced_recipes([(recipe, "round35-tests", f"{recipe_id}.json")])
    return recipe_id


def test_optimize_checkout_applies_grocery_configuration(client: TestClient) -> None:
    rtc = ReadyToCookOption(sku_keyword="回归测试净菜", estimated_price=8, platforms=["xiaoxiang"])
    ready = _save_recipe("r35-ready", MAIN, rtc=rtc)
    salt = IngredientItem(ingredient_id="salt", name="盐", category="厨房常备调料", amount=3, is_pantry_staple=True)
    egg = IngredientItem(ingredient_id="egg", name="鸡蛋", category="肉禽蛋", amount=2, unit="个", ref_price_per_unit=1)
    entree = _save_recipe("r35-entree", MAIN, salt, egg)
    payload = {
        "recipe_ids": [ready, entree], "ready_to_cook_recipe_ids": [ready], "exclude_pantry_staples": False,
        "excluded_ingredient_ids": ["egg"], "ingredient_substitutions": {MAIN.name: "鸡胸肉"},
        "city_tier_factor": 1.1, "include_next_day": False, "disabled_platforms": ["dingdong", "pupu", "qixian", "duoduo"],
    }
    result = _post(client, OPTIMIZE, {**payload, "target_budget": 2000})
    grocery = _post(client, GROCERY, payload)
    assert result["current_payable_total"] == grocery["takeout_comparison"]["self_cook_cost"] == result["optimized_payable_total"]
    assert result["current_pack_count"] == 2
    assert [item["sku_keyword"] for item in grocery["ready_to_cook_items"]] == [rtc.sku_keyword]
    assert {item["name"] for item in grocery["items"]} == {"鸡胸肉", "盐"}
    assert not grocery["pantry_staples_folded"]
    quotes = {quote["platform_id"]: quote for quote in grocery["platform_quotes"]}
    assert quotes["xiaoxiang"]["covers_full_order"] is True
    assert quotes["hema"]["is_covered_in_city"] is True and quotes["hema"]["covers_full_order"] is False
    assert quotes["hema"]["estimated_checkout_basket_total"] < quotes["xiaoxiang"]["estimated_checkout_basket_total"]
    assert grocery["best_buy_strategy"]["best_single_platform_id"] == "xiaoxiang"
    assert _post(client, GROCERY, {**payload, "ready_to_cook_recipe_ids": []})["takeout_comparison"]["self_cook_cost"] > result["current_payable_total"]


@pytest.mark.parametrize("lunchbox_only", [False, True])
def test_optimize_keeps_duplicate_portions_and_checks_lunchbox_candidates(client: TestClient, lunchbox_only: bool) -> None:
    original = _save_recipe("r35-pricey", MAIN)
    cheaper = MAIN.model_copy(update={"ingredient_id": "r35-cheap", "name": "测试配料", "ref_price_per_unit": 0.02})
    unsuitable = _save_recipe("r35-not-lunchbox", cheaper, lunchbox=False)
    suitable = _save_recipe("r35-lunchbox", cheaper.model_copy(update={"ref_price_per_unit": 0.04}))
    payload = {
        "recipe_ids": [original, "r35-deleted", original], "lunchbox_only": lunchbox_only,
        "include_next_day": False, "disabled_platforms": ONLY_XIAOXIANG,
    }
    result = _post(client, OPTIMIZE, {**payload, "max_swaps": 1})
    current = _post(client, GROCERY, payload)
    assert result["current_recipe_ids"] == [original, original]
    assert current["items"][0]["total_amount"] == MAIN.amount * 2
    assert result["current_payable_total"] == current["takeout_comparison"]["self_cook_cost"]
    replacement = suitable if lunchbox_only else unsuitable
    assert result["optimized_recipe_ids"] == [replacement, original]
    assert [swap["to_recipe_id"] for swap in result["swaps"]] == [replacement]
    optimized = _post(client, GROCERY, {**payload, "recipe_ids": result["optimized_recipe_ids"]})
    assert result["optimized_payable_total"] == optimized["takeout_comparison"]["self_cook_cost"]


@pytest.mark.parametrize(("method", "path"), [("DELETE", PROFILE), ("POST", f"{PROFILE}/clear")])
def test_profile_clear_enforces_explicit_identity_and_deletes_only_own_preferences(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, method: str, path: str,
) -> None:
    for headers, servings in (({}, 7), (OWNER, 5), (OTHER, 3)):
        assert client.put(PREFERENCES, headers=headers, json={"default_servings": servings}).status_code == 200
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    for headers in ({}, {"x-wx-openid": ""}, {"x-wx-openid": "   "}):
        assert client.request(method, path, headers=headers, json={"confirm": True}).status_code == 401
    assert client.get(PREFERENCES).status_code == 401
    assert app.state.store.get_preferences("dev_local_openid").default_servings == 7

    response = client.request(method, path, headers=OWNER, json={"confirm": True})
    assert response.status_code == 200 and response.json()["deleted_counts"]["preferences"] == 1
    assert client.get(PREFERENCES, headers=OWNER).json()["default_servings"] == 2
    assert client.get(PREFERENCES, headers=OTHER).json()["default_servings"] == 3
    assert app.state.store.clear_user_data(OWNER["x-wx-openid"])["preferences"] == 0

    monkeypatch.delenv("WANFAN_REQUIRE_AUTH")
    cleared = client.request(method, path, json={"confirm": True})
    assert cleared.status_code == 200 and cleared.json()["deleted_counts"]["preferences"] == 1


def test_dish_swaps_allow_fully_stocked_zero_but_exclude_unpriced_dishes(client: TestClient) -> None:
    original = _save_recipe("r35-costly", MAIN)
    stocked = MAIN.model_copy(update={"ingredient_id": "r35-stocked", "name": "测试已备菜", "ref_price_per_unit": 0.03})
    unpriced = stocked.model_copy(update={"ingredient_id": "r35-unpriced", "name": "测试未计价菜", "ref_price_per_unit": 0})
    stocked_id = _save_recipe("r35-stocked-dish", stocked)
    _save_recipe("r35-unpriced-dish", unpriced)
    _save_recipe("r35-partially-stocked", stocked, unpriced.model_copy(update={"is_optional": True}))
    _post(client, FRIDGE, {"name": stocked.name, "amount": stocked.amount, "unit": stocked.unit})

    response = client.get(f"/api/v1/recipes/{original}/budget-swaps", headers=OWNER)
    assert response.status_code == 200, response.text
    body = response.json()
    swap, = body["swaps"]
    assert swap["recipe_id"] == stocked_id and swap["estimated_cost"] == 0
    assert swap["estimated_savings"] == body["original_cost"] and swap["savings_percent"] == 100
    assert "冰箱食材已备齐" in swap["swap_reason"]


def _calibrate(client: TestClient, size: float, unit: str, price: float) -> dict:
    return _post(client, CALIBRATIONS, {
        "ingredient_id": "pork_belly", "ingredient_name": "五花肉", "platform_id": "xiaoxiang",
        "pack_size": size, "pack_unit": unit, "pack_price": price,
    })


def _measured_radar_items(client: TestClient) -> list[dict]:
    response = client.get(RADAR, headers=OWNER, params={"city": "上海", "month": 7})
    assert response.status_code == 200, response.text
    return [item for item in response.json()["items"] if item["is_calibrated"]]


def test_price_radar_uses_standard_unit_across_pack_sizes_and_units(client: TestClient) -> None:
    _calibrate(client, 500, "g", 10)
    shrink = _calibrate(client, 0.25, "kg", 8)
    assert shrink["is_historical_low"] is False and shrink["price_delta"] == 3
    assert _measured_radar_items(client) == []

    _calibrate(client, 250, "克", 6)
    drop, = _measured_radar_items(client)
    assert drop["signal_type"] == "calibrated_drop" and drop["reference_high_price"] == 8

    _calibrate(client, 1, "斤", 9)
    low, = _measured_radar_items(client)
    assert low["signal_type"] == "calibrated_low" and low["unit_price_label"] == "约 ¥9.00/斤"
    assert (low["reference_high_price"], low["current_pack_price"], low["drop_amount"]) == (16, 9, 7)


def test_legacy_price_history_with_unknown_pack_sizes_cannot_trigger_radar(client: TestClient) -> None:
    saved = _calibrate(client, 250, "g", 8)
    with closing(sqlite3.connect(app.state.store.db_path)) as db, db:
        db.execute(
            """UPDATE price_observations SET pack_history_normalized = 0, sample_count = 2,
               prev_pack_price = 10, max_pack_price = 10 WHERE id = ?""", (saved["id"],),
        )
    assert _measured_radar_items(client) == []
    _calibrate(client, 250, "g", 7)
    low, = _measured_radar_items(client)
    assert low["signal_type"] == "calibrated_low" and low["reference_high_price"] == 8
    assert _calibrate(client, 1, "盒", 6)["is_historical_low"] is False
    assert _measured_radar_items(client) == []


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("invalid", [{"name": " \t　 "}, {"amount": 0.049}])
def test_invalid_fridge_batch_rolls_back_lot_update_and_activity(client: TestClient, shared: bool, invalid: dict) -> None:
    menu_path = ""
    if shared:
        menu = _post(client, "/api/v1/menus", {"title": "Round 35 批量校验"})
        menu_path = f"/api/v1/menus/{menu['id']}"
    fridge = f"{menu_path}/fridge" if shared else FRIDGE
    lot = {"name": " 番茄 ", "amount": 1, "unit": "g"}
    saved = _post(client, f"{fridge}/batch", {"items": [lot]})
    assert saved["items"][0]["name"] == "番茄"
    state_path = menu_path or fridge
    before = client.get(state_path, headers=OWNER).json()
    with app.state.store.read_cache_snapshot() as versions_before:
        assert versions_before is not None

    response = client.post(f"{fridge}/batch", headers=OWNER, json={"items": [lot, {**lot, **invalid}]})
    assert response.status_code == 422, response.text
    assert client.get(state_path, headers=OWNER).json() == before
    with app.state.store.read_cache_snapshot() as versions_after:
        assert versions_after == versions_before
