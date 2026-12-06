from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import engine
from app.main import app
from app.schemas import MealPlanRequest, MealPlanResponse, Recipe
from app.store import Store

OWNER = {"x-wx-openid": "r44-owner"}
MEMBER = {"x-wx-openid": "r44-member"}
OUTSIDER = {"x-wx-openid": "r44-outsider"}
API = "/api/v1"
TOMATO_EGGS = "oss_fanqiechaodan"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(tmp_path / "r44.sqlite")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.delenv("WANFAN_REQUIRE_AUTH", raising=False)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        with TestClient(app) as test_client:
            yield test_client


def _post(client: TestClient, path: str, *, headers: dict[str, str] = OWNER, **body) -> dict:
    response = client.post(f"{API}{path}", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _ingredient(ingredient_id: str, name: str, category: str = "新鲜蔬菜") -> dict:
    return {"ingredient_id": ingredient_id, "name": name, "category": category, "amount": 120, "ref_price_per_unit": 0.04}


def _private_recipe(client: TestClient, recipe_id: str, *ingredients: dict) -> dict:
    return _post(
        client, "/recipes/private", id=recipe_id, name=recipe_id, cuisine="家常菜", category="veg", ingredients=list(ingredients),
        steps=[{"step_no": 1, "phase": "active_fry", "instruction": "炒熟食材"}],
    )


@pytest.mark.parametrize("flag", ["true", "1"])
def test_production_requires_identity_for_private_reads_and_writes(client: TestClient, monkeypatch: pytest.MonkeyPatch, flag: str) -> None:
    assert client.put(f"{API}/preferences", json={"default_servings": 7}).status_code == 200
    private = Recipe.model_validate(_private_recipe(client, "r44-owner-recipe", _ingredient("potato", "土豆")))
    app.state.store.save_custom_recipe(private.model_copy(update={"id": "r44-legacy-recipe"}))
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", flag)

    routes = {
        "GET": (
            "/fridge", "/favorites", "/menus", "/menus/missing", "/recipes/private", "/preferences", "/prices/calibrations",
            "/prices/trends", "/cooking-logs", "/logs", "/analytics/savings-report", "/baskets", "/grocery/frequent-items",
        ),
        "POST": (
            "/fridge", "/fridge/batch", "/favorites/recipe", "/menus/join", "/recipes/private", "/recipes/import-note",
            "/prices/calibrate", "/prices/calibrate/batch", "/prices/receipt-parse", "/logs", "/baskets", "/profile/data/clear", "/grocery/checkin-fridge",
        ),
        "PUT": ("/preferences",),
        "DELETE": ("/profile/data", "/recipes/private/recipe", "/prices/calibrations/1"),
    }
    for method, paths in routes.items():
        for path in paths:
            for headers in ({}, {"x-wx-openid": ""}, {"x-wx-openid": "   "}):
                response = client.request(method, f"{API}{path}", headers=headers)
                assert response.status_code == 401, (method, path, response.text)

    assert client.get("/health").status_code == 200
    assert client.get(f"{API}/recipes", params={"limit": 1}).status_code == 200
    public_results = client.get(f"{API}/recipes", params={"q": "r44-owner-recipe", "source_type": "private"})
    assert public_results.status_code == 200 and public_results.json() == []
    assert client.get(f"{API}/location/city-price-index", params={"city": "福清"}).status_code == 200
    assert client.get(f"{API}/fridge", headers=OWNER).json() == []
    assert client.get(f"{API}/preferences", headers={"x-wx-openid": "  dev_local_openid  "}).json()["default_servings"] == 7
    monkeypatch.delenv("WANFAN_REQUIRE_AUTH")
    assert client.get(f"{API}/preferences").json()["default_servings"] == 7


@pytest.mark.parametrize(("stock_amount", "early_lettuce"), [(50, 70), (250, 0)])
def test_weekly_buys_split_fresh_ingredients_and_ignore_expired_stock(client: TestClient, stock_amount: int, early_lettuce: int) -> None:
    lettuce = _ingredient("lettuce", "生菜")
    fish = _ingredient("sea_bass", "鲈鱼", "水产海鲜")
    early = _private_recipe(client, "r44-early", lettuce, fish)["id"]
    late = _private_recipe(client, "r44-late", lettuce, fish)["id"]
    stock = _post(client, "/fridge", name="生菜", unit="g", amount=stock_amount, stored_at=date.today().isoformat(), shelf_life_days=1)
    assert stock["days_left"] == 1

    response = _post(client, "/grocery/list", recipe_ids=[late, early], recipe_day_map={early: 2, late: 3}, plan_days=5)
    buy_now, topup = response["procurement_batches"]
    assert (buy_now["batch_id"], topup["batch_id"]) == ("buy_now", "midweek_topup")
    assert {item["ingredient_id"]: item["amount"] for item in buy_now["items"]} == (
        {"sea_bass": 120, "lettuce": early_lettuce} if early_lettuce else {"sea_bass": 120}
    )
    assert {item["ingredient_id"]: item["amount"] for item in topup["items"]} == {"sea_bass": 120, "lettuce": 120}
    assert all(item["packs_needed"] == 1 for batch in (buy_now, topup) for item in batch["items"])
    assert sum(batch["estimated_checkout_total"] for batch in (buy_now, topup)) == pytest.approx(response["estimated_checkout_total"])
    items = {item["ingredient_id"]: item for item in response["items"]}
    assert items["lettuce"]["fridge_deducted_amount"] == min(stock_amount, 120)
    assert items["lettuce"]["total_amount"] == early_lettuce + 120
    assert items["sea_bass"]["packs_needed"] == 2
    late_cost, early_cost = response["dish_cost_breakdowns"]
    assert (late_cost["recipe_id"], late_cost["fridge_saved"], early_cost["recipe_id"]) == (late, 0, early)
    assert early_cost["fridge_saved"] > 0


def test_two_day_grocery_checks_expiry_on_the_scheduled_date(client: TestClient) -> None:
    recipe_id = _private_recipe(client, "r44-two-day", _ingredient("lettuce", "生菜"))["id"]
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    _post(client, "/fridge", name="生菜", unit="g", amount=120, stored_at=yesterday, shelf_life_days=1)
    for day, deducted in ((1, 120), (2, 0)):
        response = _post(client, "/grocery/list", recipe_ids=[recipe_id], recipe_day_map={recipe_id: day}, plan_days=2)
        item, = response["items"]
        assert item["fridge_deducted_amount"] == deducted


@pytest.mark.parametrize(("city", "covered"), [("福清", True), ("福清市", True), ("杭州", False)])
def test_platform_coverage_and_shipping_agree_across_endpoints(client: TestClient, city: str, covered: bool) -> None:
    recipe_id = _private_recipe(client, "r44-platform", _ingredient("lettuce", "生菜"))["id"]
    _post(client, "/prices/calibrations", platform_id="pupu", ingredient_id="lettuce", ingredient_name="生菜", pack_size=300, pack_price=1)

    index = client.get(f"{API}/location/city-price-index", params={"city": city}, headers=OWNER).json()
    pupu_index = next(platform for platform in index["platforms"] if platform["platform_id"] == "pupu")
    grocery = _post(client, "/grocery/list", city=city, recipe_ids=[recipe_id])
    pupu_quote = next(platform for platform in grocery["platform_quotes"] if platform["platform_id"] == "pupu")
    frequent = client.get(f"{API}/grocery/frequent-items", params={"city": city}, headers=OWNER).json()
    lettuce = next(item for item in frequent["items"] if item["ingredient_name"] == "生菜")
    detail = client.get(f"{API}/recipes/{recipe_id}", params={"city": city}, headers=OWNER).json()

    assert pupu_index["is_covered_in_city"] == pupu_quote["is_covered_in_city"] == covered
    assert pupu_index["free_shipping_threshold"] == pupu_quote["delivery_threshold"] == 19
    assert pupu_index["delivery_fee"] == pupu_quote["base_delivery_fee"] == 3
    assert (lettuce["cheapest_platform_id"] == "pupu") is covered
    assert (detail["cheapest_platform_name"] == "朴朴超市") is covered
    if covered:
        assert detail["estimated_dish_cost"] == pupu_quote["estimated_checkout_payable_total"] == 4


def test_weekly_takeout_baseline_counts_populated_meals(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    recipe = Recipe.model_validate(_private_recipe(client, "r44-takeout", _ingredient("lettuce", "生菜")))
    monkeypatch.setattr(engine, "_seed_catalog", lambda: ((tmp_path, 0, 0, 0, 0), (recipe,)))
    request = {"mode": "weekly", "servings": 2}
    plan = MealPlanResponse.model_validate(_post(client, "/plans/generate", **request))
    summary = plan.weekly_budget_summary
    assert summary is not None and summary.total_dishes == 5
    assert summary.estimated_savings_vs_takeout == round(5 * 48 - summary.estimated_week_checkout_total, 2)
    assert "生菜 240g" in summary.weekly_share_plan_text and "生菜 360g" in summary.weekly_share_plan_text

    days = [day.model_copy(update={"dishes": []}) if day.day_index == 1 else day for day in plan.days]
    summary = engine._weekly_budget_summary(
        MealPlanRequest(**request), 2, days, engine._ShoppingPrices(1.0, None, {}, []), {recipe.id: recipe}, None, OWNER["x-wx-openid"],
    )
    assert summary.estimated_savings_vs_takeout == round(4 * 48 - summary.estimated_week_checkout_total, 2)


def test_seven_day_family_menu_fits_grocery_request_and_limits_are_sixty(client: TestClient) -> None:
    plan = _post(client, "/plans/generate", mode="weekly", days=7, servings=8, variation_seed=44)
    scheduled = [(dish["recipe_id"], day["day_index"] + 1) for day in plan["days"] for dish in day["dishes"]]
    assert len(scheduled) == 42
    grocery = _post(client, "/grocery/list", recipe_ids=[rid for rid, _ in scheduled], recipe_day_map=dict(scheduled), plan_days=7, servings=8)
    assert len(grocery["dish_cost_breakdowns"]) == 42

    recipes = client.get(f"{API}/recipes", params={"limit": 61}).json()
    ids = [recipe["id"] for recipe in recipes]
    assert len(ids) == 61
    fields = {"recipe_ids": ids[:60], "recipe_day_map": {rid: index % 7 + 1 for index, rid in enumerate(ids[:60])}, "plan_days": 7}
    assert len(_post(client, "/grocery/list", **fields)["dish_cost_breakdowns"]) == 60
    for field, oversized in (("recipe_ids", ids), ("recipe_day_map", dict.fromkeys(ids, 1))):
        result = client.post(f"{API}/grocery/list", json={**fields, field: oversized})
        assert result.status_code == 422 and result.json()["detail"][0]["loc"] == ["body", field]


def test_max_cost_includes_a_recipe_at_the_cent_boundary(client: TestClient) -> None:
    for limit, expected in ((7.17, False), (7.18, True), (7.19, True)):
        response = client.get(f"{API}/recipes", params={"q": "国民番茄炒蛋", "max_cost": limit})
        assert response.status_code == 200
        assert (TOMATO_EGGS in {recipe["id"] for recipe in response.json()}) is expected


def test_compare_shared_private_recipe_checks_membership_and_uses_menu_stock(client: TestClient) -> None:
    shared_id = _private_recipe(client, "r44-menu-shared", _ingredient("lettuce", "生菜"))["id"]
    unshared_id = _private_recipe(client, "r44-menu-private", _ingredient("lettuce", "生菜"))["id"]
    menu = _post(client, "/menus", title="R44 晚饭", recipe_ids=[shared_id])
    menu_id = menu["id"]
    compare = f"{API}/recipes/{shared_id}/compare"

    for recipe_id in (shared_id, TOMATO_EGGS, "missing"):
        assert client.post(f"{API}/recipes/{recipe_id}/compare", headers=OUTSIDER, json={"menu_id": menu_id}).status_code == 403
    assert client.post(compare, headers=MEMBER, json={"menu_id": "missing-menu"}).status_code == 404
    _post(client, "/menus/join", headers=MEMBER, invite_code=menu["invite_code"])
    assert client.post(compare, headers=MEMBER, json={}).status_code == 404
    assert client.post(f"{API}/recipes/{unshared_id}/compare", headers=MEMBER, json={"menu_id": menu_id}).status_code == 404

    compare_path = f"/recipes/{shared_id}/compare"
    before = _post(client, compare_path, headers=MEMBER, menu_id=menu_id)
    _post(client, "/fridge", menu_id=menu_id, name="生菜", amount=120, unit="g")
    after = _post(client, compare_path, headers=MEMBER, menu_id=menu_id)
    assert before["recipe_id"] == after["recipe_id"] == shared_id
    assert before["cheapest_checkout_cost"] > after["cheapest_checkout_cost"] == 0
    assert _post(client, compare_path)["cheapest_checkout_cost"] == before["cheapest_checkout_cost"]


@pytest.mark.parametrize("known_stock", [False, True])
def test_frequent_grocery_flags_unconvertible_inventory(client: TestClient, known_stock: bool) -> None:
    if known_stock:
        _post(client, "/fridge", name="番茄", amount=500, unit="g", shelf_life_days=7)
    _post(client, "/fridge", name="番茄", amount=2, unit="勺", shelf_life_days=7)
    response = client.get(f"{API}/grocery/frequent-items", headers=OWNER)
    assert response.status_code == 200
    tomato = next(item for item in response.json()["items"] if item["ingredient_name"] == "番茄")
    expected_priority = "stocked" if known_stock else "running_low"
    assert tomato["in_fridge_now"] is True and tomato["restock_priority"] == expected_priority
    assert "2勺" in tomato["fridge_quantity_hint"]
    assert ("无法换算" in tomato["fridge_quantity_hint"]) is (not known_stock)
