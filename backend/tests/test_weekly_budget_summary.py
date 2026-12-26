from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import engine
from app.main import app
from app.schemas import CookingStep, DishCategory, IngredientItem, Recipe, StepPhase
from app.store import Store

PLAN = "/api/v1/plans/generate"
GROCERY = "/api/v1/grocery/list"
HEADERS = {"x-wx-openid": "weekly-budget-tests"}
WORKDAYS = ["周一", "周二", "周三", "周四", "周五"]


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(tmp_path / "weekly-budget.sqlite")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.delenv("WANFAN_REQUIRE_AUTH", raising=False)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        with TestClient(app) as test_client:
            yield test_client


def _post(client: TestClient, path: str, **payload) -> dict:
    response = client.post(path, headers=HEADERS, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _weekly_grocery(client: TestClient, plan: dict, **payload) -> dict:
    scheduled = [(dish["recipe_id"], day["day_index"] + 1) for day in plan["days"] for dish in day["dishes"]]
    return _post(
        client, GROCERY, recipe_ids=[recipe_id for recipe_id, _ in scheduled], plan_days=len(plan["days"]),
        recipe_day_map=dict(reversed(scheduled)), servings=plan["servings"], **payload,
    )


@pytest.fixture
def weekly_plan(client: TestClient) -> dict:
    return _post(client, PLAN, mode="weekly", city="上海")


@pytest.fixture
def weekly_grocery(client: TestClient, weekly_plan: dict) -> dict:
    return _weekly_grocery(client, weekly_plan, city="上海")


@pytest.fixture
def lettuce_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    recipe = Recipe(
        id="weekly-lettuce", name="蒜蓉生菜", cuisine="粤菜", category=DishCategory.VEG,
        ingredients=[IngredientItem(ingredient_id="lettuce", name="生菜", category="新鲜蔬菜", amount=200, ref_price_per_unit=0.018)],
        steps=[CookingStep(step_no=1, phase=StepPhase.ACTIVE_FRY, instruction="炒熟生菜", duration_minutes=5)],
    )
    monkeypatch.setattr(engine, "_seed_catalog", lambda: ((tmp_path, 0, 0, 0, 0), (recipe,)))


def test_daily_plan_has_no_weekly_budget_summary(client: TestClient) -> None:
    assert _post(client, PLAN, mode="daily", days=3)["weekly_budget_summary"] is None


def test_weekly_plan_includes_five_daily_estimates_and_cuisine_count(weekly_plan: dict, weekly_grocery: dict) -> None:
    summary = weekly_plan["weekly_budget_summary"]
    days = weekly_plan["days"]
    estimates = summary["daily_estimates"]
    dishes = [dish for day in days for dish in day["dishes"]]
    cuisines = {dish["cuisine"] for dish in dishes}
    assert summary["total_days"] == len(days) == len(estimates) == 5
    assert summary["total_dishes"] == len(dishes) == 15
    assert summary["unique_cuisines_count"] == len(cuisines)
    assert f"覆盖{len(cuisines)}大菜系" in summary["cuisine_variety_label"]
    assert [day["day_label"] for day in estimates] == WORKDAYS
    assert [day["day_index"] for day in estimates] == list(range(1, 6))
    breakdowns = iter(weekly_grocery["dish_cost_breakdowns"])
    for day, estimate in zip(days, estimates, strict=True):
        assert estimate["dish_names"] == [dish["name"] for dish in day["dishes"]]
        assert estimate["total_minutes"] == round(day["orchestrated_time_minutes"])
        costs = [next(breakdowns)["usage_cost"] for _ in day["dishes"]]
        assert [dish["estimated_dish_cost"] for dish in day["dishes"]] == costs
        assert estimate["estimated_cost"] == day["total_estimated_cost"] == round(sum(costs), 2)
        assert day["cost_per_person"] == round(day["total_estimated_cost"] / weekly_plan["servings"], 2)
    assert weekly_plan["total_estimated_cost"] == round(sum(day["estimated_cost"] for day in estimates), 2)


def test_weekly_checkout_matches_best_eligible_grocery_quote(weekly_plan: dict, weekly_grocery: dict) -> None:
    summary = weekly_plan["weekly_budget_summary"]
    strategy = weekly_grocery["best_buy_strategy"]
    assert {quote["platform_id"] for quote in weekly_grocery["platform_quotes"]} == {"xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"}
    if strategy["recommended_mode"] == "split_order":
        expected = strategy["split_total_payable"], " + ".join(leg["platform_name"] for leg in strategy["split_legs"])
    else:
        expected = strategy["best_single_payable_total"], strategy["best_single_platform_name"]
    if strategy["next_day_platform_id"] and strategy["next_day_payable_total"] < expected[0]:
        expected = strategy["next_day_payable_total"], strategy["next_day_platform_name"]
    assert (summary["estimated_week_checkout_total"], summary["best_platform_name"]) == expected


def test_weekly_batches_match_grocery_counts_and_pack_subtotals(weekly_plan: dict, weekly_grocery: dict) -> None:
    summary = weekly_plan["weekly_budget_summary"]
    batches = weekly_grocery["procurement_batches"]
    assert [batch["batch_id"] for batch in batches] == ["buy_now", "midweek_topup"]
    for batch in batches:
        prefix, names = batch["batch_id"], batch["item_names"]
        assert summary[f"{prefix}_count"] == len(names)
        assert summary[f"{prefix}_total"] == batch["estimated_checkout_total"]
        assert summary[f"{prefix}_preview"] == names[:5]
    assert summary["buy_now_count"] + summary["midweek_topup_count"] == sum(not item["in_fridge"] for item in weekly_grocery["items"])
    assert round(summary["buy_now_total"] + summary["midweek_topup_total"], 2) == weekly_grocery["estimated_checkout_total"]


def test_weekly_averages_and_takeout_savings_use_weekly_checkout(weekly_plan: dict, weekly_grocery: dict) -> None:
    summary = weekly_plan["weekly_budget_summary"]
    checkout = summary["estimated_week_checkout_total"]
    assert summary["estimated_per_meal_cost"] == round(checkout / 5, 2)
    assert summary["estimated_per_person_per_meal"] == round(checkout / (5 * weekly_plan["servings"]), 2)
    assert summary["estimated_savings_vs_takeout"] == round(weekly_grocery["takeout_comparison"]["estimated_takeout_cost"] - checkout, 2) > 0


def test_weekly_share_text_lists_meals_and_both_batches_with_price_note(weekly_plan: dict, weekly_grocery: dict) -> None:
    summary = weekly_plan["weekly_budget_summary"]
    share = summary["weekly_share_plan_text"]
    for estimate in summary["daily_estimates"]:
        line = next(line for line in share.splitlines() if line.startswith(estimate["day_label"]))
        assert all(name in line for name in estimate["dish_names"])
    for batch, label in zip(weekly_grocery["procurement_batches"], ("周初先买", "周中补买"), strict=True):
        section = share[share.index(label):].splitlines()
        assert f"包装预估 ¥{batch['estimated_checkout_total']:.2f}" in section[0]
        assert all(name in section[1] for name in batch["item_names"])
    assert all(fragment in share for fragment in ("周三晚", "预估结算", "预计省", "参考价", "实时结算页为准"))
    assert not any(fragment in share for fragment in ("实付", "立省", "已省"))


@pytest.mark.usefixtures("lettuce_catalog")
def test_city_pricing_changes_for_the_same_weekly_menu(client: TestClient) -> None:
    plans = {city: _post(client, PLAN, mode="weekly", city=city) for city in ("上海", "广州")}
    totals = {}
    for city, plan in plans.items():
        summary = plan["weekly_budget_summary"]
        assert all(day["dish_names"] == ["蒜蓉生菜"] for day in summary["daily_estimates"])
        assert city in summary["weekly_share_plan_text"]
        totals[city] = summary["estimated_week_checkout_total"]
    assert totals["上海"] != totals["广州"]


@pytest.mark.usefixtures("lettuce_catalog")
def test_weekly_preset_servings_change_portions_and_per_person_cost(client: TestClient) -> None:
    one = _post(client, PLAN, mode="weekly", city="上海", preset_id="solo_quick", dietary_goal="gentle_family")
    four = _post(client, PLAN, mode="weekly", city="上海", servings=4, dietary_goal="gentle_family")
    assert (one["servings"], four["servings"]) == (1, 4)
    small, large = (plan["weekly_budget_summary"] for plan in (one, four))
    assert 0 < small["estimated_week_checkout_total"] < large["estimated_week_checkout_total"]
    assert large["estimated_per_person_per_meal"] == round(large["estimated_week_checkout_total"] / 20, 2)


@pytest.mark.usefixtures("lettuce_catalog")
def test_repeated_fresh_recipe_is_ordered_for_first_use_and_stock_is_deducted_once(client: TestClient) -> None:
    before = _post(client, PLAN, mode="weekly", city="上海")["weekly_budget_summary"]
    _post(client, "/api/v1/fridge", name="生菜", amount=200, unit="g")
    plan = _post(client, PLAN, mode="weekly", city="上海")
    after = plan["weekly_budget_summary"]
    assert after["total_dishes"] == 5 and "不重样" not in after["cuisine_variety_label"]
    assert after["buy_now_count"] == 1 and after["buy_now_preview"] == ["生菜"]
    assert after["midweek_topup_count"] == 1 and after["midweek_topup_preview"] == ["生菜"]
    assert after["midweek_topup_total"] > 0
    assert before["daily_estimates"][0]["estimated_cost"] > after["daily_estimates"][0]["estimated_cost"] == 0
    assert before["daily_estimates"][1:] == after["daily_estimates"][1:]
    assert after["estimated_week_checkout_total"] < before["estimated_week_checkout_total"]
    for index, (day, estimate) in enumerate(zip(plan["days"], after["daily_estimates"], strict=True)):
        dish, = day["dishes"]
        assert day["fridge_hits"] == dish["fridge_matched_items"] == (["生菜"] if index == 0 else [])
        assert dish["ingredients"][0]["in_fridge"] is (index == 0)
        assert day["total_estimated_cost"] == dish["estimated_dish_cost"] == estimate["estimated_cost"]
    assert client.get("/api/v1/fridge", headers=HEADERS).json()[0]["amount"] == 200


@pytest.mark.usefixtures("lettuce_catalog")
def test_daily_plan_carries_partial_stock_and_skips_expired_batches(client: TestClient) -> None:
    _post(client, "/api/v1/fridge", name="生菜", amount=300, unit="g", shelf_life_days=1)
    plan = _post(client, PLAN, mode="daily", days=3)
    first, second, third = [day["dishes"][0] for day in plan["days"]]
    assert [dish["fridge_coverage_ratio"] for dish in (first, second, third)] == [1, 0.5, 0]
    assert first["estimated_dish_cost"] == 0 < second["estimated_dish_cost"] < third["estimated_dish_cost"]

    _post(client, "/api/v1/fridge", name="生菜", amount=300, unit="g", shelf_life_days=1)
    plan = _post(client, PLAN, mode="weekly", days=3)
    assert [day["fridge_hits"] for day in plan["days"]] == [["生菜"], ["生菜"], []]
    estimates = plan["weekly_budget_summary"]["daily_estimates"]
    assert [day["total_estimated_cost"] for day in plan["days"]] == [day["estimated_cost"] for day in estimates]


@pytest.mark.usefixtures("lettuce_catalog")
def test_full_pantry_coverage_needs_no_weekly_purchase(client: TestClient) -> None:
    plan = _post(client, PLAN, mode="weekly", pantry_ingredients=["生菜"])
    summary = plan["weekly_budget_summary"]
    assert summary["estimated_week_checkout_total"] == 0.0
    assert summary["buy_now_count"] == summary["midweek_topup_count"] == 0
    assert summary["best_platform_name"] == ""
    assert all(day["estimated_cost"] == 0 for day in summary["daily_estimates"])
    assert summary["weekly_share_plan_text"].count("无需采购") == 2


def test_explicit_seven_day_plan_preserves_all_42_dishes(client: TestClient) -> None:
    plan = _post(client, PLAN, mode="weekly", days=7, servings=8)
    summary = plan["weekly_budget_summary"]
    assert summary["total_dishes"] == sum(len(day["dishes"]) for day in plan["days"]) == 42
    assert [day["day_index"] for day in summary["daily_estimates"]] == list(range(1, 8))
    assert summary["daily_estimates"][-1]["day_label"] == "周日"
    assert summary["daily_estimates"][-1]["estimated_cost"] > 0
