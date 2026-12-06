from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from app.engine import get_all_recipes
from app.main import app
from app.schemas import DishCategory, IngredientItem, Recipe
from app.store import Store

OPTIMIZE = "/api/v1/plans/optimize-budget"
GROCERY = "/api/v1/grocery/list"
MENUS = "/api/v1/menus"
SEA_BASS = "oss_qingzhengluyu"
EXPENSIVE_MENU = [SEA_BASS, "priv_yumipaigutang", "oss_xiangweixiaochaohuangniurou"]
PLATFORMS = {"xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"}
ONLY_XIAOXIANG = sorted(PLATFORMS - {"xiaoxiang"})
OWNER = {"x-wx-openid": "budget-optimize-owner"}
MEMBER = {"x-wx-openid": "budget-optimize-member"}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    db_path = tmp_path / "budget-optimize.sqlite"
    monkeypatch.setenv("DB_PATH", str(db_path))
    store = Store(db_path)
    monkeypatch.setitem(app.state._state, "store", store)
    monkeypatch.setitem(app.state._state, "llm", None)
    monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
    try:
        with TestClient(app) as client:
            yield client
    finally:
        store.close()


def _post(client: TestClient, path: str, payload: dict, headers: dict[str, str] = OWNER) -> dict:
    response = client.post(path, headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _payable(grocery: dict, *, allow_pickup: bool = False) -> float:
    payable = grocery["takeout_comparison"]["self_cook_cost"]
    strategy = grocery["best_buy_strategy"]
    return min(payable, strategy["next_day_payable_total"]) if allow_pickup and strategy["next_day_platform_id"] else payable


def _save_recipes(*recipes: Recipe) -> None:
    app.state.store.upsert_synced_recipes((recipe, "budget-tests", f"{recipe.id}.json") for recipe in recipes)


def _recipe(recipe_id: str, ingredient: IngredientItem, *, category: str = "预算测试主食") -> Recipe:
    seed = next(recipe for recipe in get_all_recipes() if recipe.id == SEA_BASS)
    return seed.model_copy(update={
        "id": recipe_id, "name": recipe_id, "cuisine": "预算测试菜系", "category": DishCategory.STAPLE,
        "catalog_category": category, "flavor_tags": [], "ingredients": [ingredient],
    })


def test_expensive_table_saves_on_six_platform_checkout(client: TestClient) -> None:
    payload = {"recipe_ids": EXPENSIVE_MENU, "city": "上海", "include_next_day": True}
    result = _post(client, OPTIMIZE, payload)
    assert result["city"] == "上海" and result["servings"] == 2
    assert result["current_recipe_ids"] == EXPENSIVE_MENU and not result["already_optimal"]
    assert 1 <= len(result["swaps"]) <= 2
    assert len(result["optimized_recipe_ids"]) == len(set(result["optimized_recipe_ids"])) == 3
    assert result["estimated_savings"] > 20
    assert result["estimated_savings"] == round(result["current_payable_total"] - result["optimized_payable_total"], 2)
    assert result["savings_percent"] == round(100 * result["estimated_savings"] / result["current_payable_total"])
    assert result["packs_saved"] == max(0, result["current_pack_count"] - result["optimized_pack_count"])
    assert "预估结算" in result["summary_note"] and "预计省" in result["summary_note"]
    for prefix in ("current", "optimized"):
        grocery = _post(client, GROCERY, {**payload, "recipe_ids": result[f"{prefix}_recipe_ids"]})
        assert {quote["platform_id"] for quote in grocery["platform_quotes"]} == PLATFORMS
        assert result[f"{prefix}_payable_total"] == _payable(grocery, allow_pickup=True)
    ids, previous = EXPENSIVE_MENU.copy(), result["current_payable_total"]
    for swap in result["swaps"]:
        ids[ids.index(swap["from_recipe_id"])] = swap["to_recipe_id"]
        payable = _payable(_post(client, GROCERY, {**payload, "recipe_ids": ids}), allow_pickup=True)
        assert round(previous - payable, 2) >= 1
        previous = payable
    assert ids == result["optimized_recipe_ids"] and previous == result["optimized_payable_total"]


def test_max_swaps_targets_only_the_most_expensive_dish(client: TestClient) -> None:
    payload = {"recipe_ids": EXPENSIVE_MENU, "city": "上海"}
    current = _post(client, GROCERY, payload)
    most_expensive = max(current["dish_cost_breakdowns"], key=lambda dish: dish["checkout_cost"])
    result = _post(client, OPTIMIZE, {**payload, "max_swaps": 1})
    swap, = result["swaps"]
    assert swap["from_recipe_id"] == most_expensive["recipe_id"]
    assert swap["from_name"] == most_expensive["dish_name"] and swap["to_name"] and swap["to_total_minutes"] > 0
    index = EXPENSIVE_MENU.index(swap["from_recipe_id"])
    assert result["optimized_recipe_ids"] == [*EXPENSIVE_MENU[:index], swap["to_recipe_id"], *EXPENSIVE_MENU[index + 1:]]
    assert result["estimated_savings"] >= 1


def test_reachable_budget_ends_after_first_successful_round(client: TestClient) -> None:
    payload = {"recipe_ids": EXPENSIVE_MENU, "city": "上海", "max_swaps": 2}
    unrestricted = _post(client, OPTIMIZE, payload)
    target = unrestricted["current_payable_total"] - 5
    result = _post(client, OPTIMIZE, {**payload, "target_budget": target})
    assert len(unrestricted["swaps"]) == 2 and len(result["swaps"]) == 1
    assert result["optimized_payable_total"] <= target and "已满足目标预算" in result["summary_note"]


def test_unreachable_budget_keeps_savings_and_reports_gap(client: TestClient) -> None:
    payload = {"recipe_ids": EXPENSIVE_MENU, "city": "上海"}
    unrestricted = _post(client, OPTIMIZE, payload)
    result = _post(client, OPTIMIZE, {**payload, "target_budget": 1})
    assert result["optimized_recipe_ids"] == unrestricted["optimized_recipe_ids"]
    assert result["optimized_payable_total"] == unrestricted["optimized_payable_total"] > 1
    assert f"距目标预算还差 ¥{result['optimized_payable_total'] - 1:.2f}" in result["summary_note"]


def test_budget_already_met_can_keep_current_menu(client: TestClient) -> None:
    result = _post(client, OPTIMIZE, {"recipe_ids": EXPENSIVE_MENU, "city": "上海", "target_budget": 2000})
    assert result["optimized_recipe_ids"] == EXPENSIVE_MENU and result["swaps"] == []
    assert result["estimated_savings"] == 0 and "已满足目标预算" in result["summary_note"]


def test_low_cost_table_returns_already_optimal(client: TestClient) -> None:
    ids = ["oss_suanrongshengcai"]
    result = _post(client, OPTIMIZE, {"recipe_ids": ids, "city": "上海"})
    assert result["already_optimal"] and result["swaps"] == []
    assert result["optimized_recipe_ids"] == result["current_recipe_ids"] == ids
    assert 0 < result["optimized_payable_total"] == result["current_payable_total"] < 10
    assert result["estimated_savings"] == result["savings_percent"] == result["packs_saved"] == 0
    assert "预估结算" in result["summary_note"]


def test_shared_main_uses_one_combined_retail_pack(client: TestClient) -> None:
    fish = next(recipe for recipe in get_all_recipes() if recipe.id == SEA_BASS).ingredients[0]
    potato = IngredientItem(ingredient_id="potato", name="土豆", category="新鲜蔬菜", amount=200, ref_price_per_unit=0.01)
    original, retained, replacement = (
        _recipe("test-original", fish), _recipe("test-retained", potato, category="预算测试配菜"), _recipe("test-replacement", potato),
    )
    _save_recipes(original, retained, replacement)
    payload = {"recipe_ids": [original.id, retained.id], "disabled_platforms": ONLY_XIAOXIANG}
    result = _post(client, OPTIMIZE, {**payload, "max_swaps": 1})
    assert result["optimized_recipe_ids"] == [replacement.id, retained.id]
    assert result["shared_ingredients_reused"] == result["swaps"][0]["shared_ingredients"] == ["土豆"]
    assert (result["current_pack_count"], result["optimized_pack_count"], result["packs_saved"]) == (2, 1, 1)
    grocery = _post(client, GROCERY, {**payload, "recipe_ids": result["optimized_recipe_ids"]})
    item, = grocery["items"]
    assert (item["name"], item["total_amount"], item["packs_needed"]) == ("土豆", 400, 1)
    assert result["optimized_payable_total"] == _payable(grocery)


def test_exact_yuan_threshold_uses_payable_with_shipping(client: TestClient) -> None:
    potato = IngredientItem(ingredient_id="potato", name="土豆", category="新鲜蔬菜", amount=200)
    recipes = [
        _recipe(rid, potato.model_copy(update={"ref_price_per_unit": pack_price / (500 * 0.98)}))
        for rid, pack_price in (("test-full-price", 30.0), ("test-0.99-cheaper", 29.01), ("test-loses-free-shipping", 28.0))
    ]
    _save_recipes(*recipes)
    payload = {"recipe_ids": [recipes[0].id], "disabled_platforms": ONLY_XIAOXIANG}
    result = _post(client, OPTIMIZE, payload)
    assert result["current_payable_total"] == 30
    assert result["already_optimal"] and not result["swaps"]
    _save_recipes(_recipe("test-1.00-cheaper", potato.model_copy(update={"ref_price_per_unit": 29 / (500 * 0.98)})))
    result = _post(client, OPTIMIZE, payload)
    assert result["optimized_recipe_ids"] == ["test-1.00-cheaper"]
    assert result["optimized_payable_total"] == 29 and result["estimated_savings"] == 1


def test_disabled_platforms_member_discounts_and_coupons_match_grocery(client: TestClient) -> None:
    payload = {"recipe_ids": EXPENSIVE_MENU, "city": "上海", "disabled_platforms": ONLY_XIAOXIANG}
    offers = {"member_platforms": ["xiaoxiang"], "platform_coupons": {"xiaoxiang": 5}, "preferred_platforms": ["hema"]}
    regular = _post(client, OPTIMIZE, payload)
    result = _post(client, OPTIMIZE, {**payload, **offers})
    assert regular["current_payable_total"] - result["current_payable_total"] == 8
    for prefix in ("current", "optimized"):
        grocery = _post(client, GROCERY, {**payload, **offers, "recipe_ids": result[f"{prefix}_recipe_ids"]})
        active, = [quote for quote in grocery["platform_quotes"] if quote["is_covered_in_city"] and not quote["is_disabled"]]
        assert active["platform_id"] == "xiaoxiang"
        assert result[f"{prefix}_best_platform_name"] == active["platform_name"]
        assert result[f"{prefix}_payable_total"] == active["estimated_checkout_payable_total"] == _payable(grocery)


def test_split_order_counts_packs_at_each_chosen_platform(client: TestClient) -> None:
    potato = IngredientItem(ingredient_id="potato", name="土豆", category="新鲜蔬菜", amount=400, ref_price_per_unit=0.03)
    dish = _recipe("test-potato-plate", potato)
    _save_recipes(dish)
    for name, ingredient_id, platform_id in (("鲈鱼", "sea_bass", "xiaoxiang"), ("土豆", "potato", "hema")):
        _post(client, "/api/v1/prices/calibrations", {
            "ingredient_name": name, "ingredient_id": ingredient_id, "platform_id": platform_id,
            "pack_size": 100, "pack_unit": "g", "pack_price": 1,
        })
    payload = {
        "recipe_ids": [SEA_BASS, dish.id], "include_next_day": False,
        "disabled_platforms": sorted(PLATFORMS - {"xiaoxiang", "hema"}), "member_platforms": ["xiaoxiang", "hema"],
    }
    grocery = _post(client, GROCERY, payload)
    strategy = grocery["best_buy_strategy"]
    assert strategy["recommended_mode"] == "split_order"
    legs = {leg["platform_id"]: leg["item_names"] for leg in strategy["split_legs"]}
    assert legs == {"xiaoxiang": ["鲜活加州鲈鱼(开背)"], "hema": ["土豆"]}
    result = _post(client, OPTIMIZE, payload)
    assert result["current_pack_count"] == 9
    assert result["current_payable_total"] == strategy["split_total_payable"] == _payable(grocery)
    assert result["current_best_platform_name"] == " + ".join(leg["platform_name"] for leg in strategy["split_legs"])


def test_shared_menu_rejects_nonmember_and_missing_menu(client: TestClient) -> None:
    menu = _post(client, MENUS, {"title": "共享菜单"})
    payload = {"recipe_ids": ["not-a-recipe"], "menu_id": menu["id"]}
    assert client.post(OPTIMIZE, headers=MEMBER, json=payload).status_code == 403
    assert client.post(OPTIMIZE, headers=OWNER, json={**payload, "menu_id": "missing-menu"}).status_code == 404


def test_shared_menu_uses_owner_shared_recipe_and_only_shared_fridge(client: TestClient) -> None:
    seed = next(recipe for recipe in get_all_recipes() if recipe.id == SEA_BASS)
    private = seed.model_copy(update={"id": "budget-private-bass", "name": "房主私房鲈鱼"})
    _post(client, "/api/v1/recipes/private", private.model_dump(mode="json"))
    menu = _post(client, MENUS, {"title": "共享菜谱和冰箱"})
    _post(client, f"{MENUS}/join", {"invite_code": menu["invite_code"]}, MEMBER)
    payload = {"recipe_ids": [private.id], "menu_id": menu["id"]}
    assert client.post(OPTIMIZE, headers=MEMBER, json=payload).status_code == 400
    _post(client, f"{MENUS}/{menu['id']}/dishes", {"recipe_id": private.id})
    initial = _post(client, OPTIMIZE, payload, MEMBER)
    assert initial["current_payable_total"] > 0
    fish = next(i for i in seed.ingredients if not i.is_pantry_staple and not i.is_optional)
    stock = {"name": fish.name, "amount": fish.amount, "unit": fish.unit}
    _post(client, "/api/v1/fridge", stock, MEMBER)
    assert _post(client, OPTIMIZE, payload, MEMBER) == initial
    _post(client, f"{MENUS}/{menu['id']}/fridge", stock)
    stocked = _post(client, OPTIMIZE, payload, MEMBER)
    assert stocked["already_optimal"] and stocked["current_payable_total"] == stocked["current_pack_count"] == 0
    assert stocked["current_payable_total"] == _payable(_post(client, GROCERY, payload, MEMBER))
    assert client.post(OPTIMIZE, headers=MEMBER, json={"recipe_ids": [private.id]}).status_code == 400


def test_pantry_ingredients_and_saved_preferences_match_grocery(client: TestClient) -> None:
    payload = {"recipe_ids": ["oss_suanrongshengcai"], "include_next_day": False}
    response = client.put("/api/v1/preferences", headers=OWNER, json={"pantry_ingredients": ["生菜"]})
    assert response.status_code == 200, response.text
    for pantry in ({}, {"pantry_ingredients": []}, {"pantry_ingredients": ["罗马生菜"]}):
        result = _post(client, OPTIMIZE, {**payload, **pantry})
        assert result["current_payable_total"] == _payable(_post(client, GROCERY, {**payload, **pantry}))
        assert (result["current_payable_total"] > 0) == (pantry == {"pantry_ingredients": []})


def test_missing_and_duplicate_recipe_ids(client: TestClient) -> None:
    assert client.post(OPTIMIZE, json={"recipe_ids": ["missing-id"]}).status_code == 400
    payload = {"recipe_ids": [SEA_BASS, "missing-id", SEA_BASS]}
    result = _post(client, OPTIMIZE, payload)
    assert result["current_recipe_ids"] == [SEA_BASS, SEA_BASS]
    assert len(result["optimized_recipe_ids"]) == 2
    assert result["current_payable_total"] == _payable(_post(client, GROCERY, payload))


@pytest.mark.parametrize("fields", [
    {"recipe_ids": []}, {"recipe_ids": [SEA_BASS] * 13}, {"servings": 9}, {"max_swaps": 4},
    {"target_budget": 0}, {"target_budget": "NaN"}, {"target_budget": 2001}, {"lat": 91}, {"lng": -181}, {"platform_coupons": {"hema": 51}},
])
def test_request_validation(client: TestClient, fields: dict) -> None:
    assert client.post(OPTIMIZE, json={"recipe_ids": [SEA_BASS], **fields}).status_code == 422


def test_large_menu_with_offers_finishes_under_300ms(client: TestClient) -> None:
    more_ids = [recipe.id for recipe in get_all_recipes() if recipe.id not in EXPENSIVE_MENU][7:16]
    payload = {
        "recipe_ids": [*EXPENSIVE_MENU, *more_ids], "city": "上海", "servings": 8, "max_swaps": 3,
        "include_next_day": True, "member_platforms": ["xiaoxiang", "hema"], "platform_coupons": {"xiaoxiang": 4},
    }
    start = perf_counter()
    result = _post(client, OPTIMIZE, payload)
    elapsed_ms = (perf_counter() - start) * 1000
    assert elapsed_ms < 300, f"optimization took {elapsed_ms:.1f} ms"
    assert 1 <= len(result["swaps"]) <= 3 and len(result["optimized_recipe_ids"]) == len(set(result["optimized_recipe_ids"])) == 12
