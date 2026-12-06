from __future__ import annotations

from itertools import permutations

import pytest

from app.engine import build_timeline, get_all_recipes, merge_grocery
from app.schemas import GroceryListRequest, OrchestratedTimelineResponse, Recipe, StepPhase, TimelineRequest


_SEED_RECIPES = {recipe.id: recipe for recipe in get_all_recipes()}
_SOUP = "priv_yumipaigutang"
_STIR_FRY = "oss_fanqiechaodan"
_CLAYPOT = "oss_shaguobaicaidoufubao"
_AISLES = ("🥦 蔬菜果蔬", "🥩 肉禽蛋奶", "🦐 水产海鲜", "🧈 豆菌菇类", "🧂 粮油调料")


def _assert_recipe_chain(timeline: OrchestratedTimelineResponse, recipe: Recipe) -> None:
    nodes = [node for node in timeline.nodes if node.recipe_id == recipe.id]
    steps_by_action = {step.instruction: step for step in recipe.steps}
    expected = [step.step_no for step in recipe.steps]
    assert [steps_by_action[node.action].step_no for node in nodes] == expected == sorted(set(expected))
    assert all(previous.end_minute <= current.start_minute for previous, current in zip(nodes, nodes[1:]))


@pytest.mark.parametrize("recipe_id", _SEED_RECIPES)
def test_timeline_preserves_each_seed_recipe_alone_and_in_a_combination(recipe_id: str) -> None:
    partner = _SOUP if recipe_id != _SOUP else _STIR_FRY
    for recipe_ids in ([recipe_id], [recipe_id, partner]):
        timeline = build_timeline(TimelineRequest(recipe_ids=recipe_ids))
        recipes = [_SEED_RECIPES[rid] for rid in recipe_ids]
        assert len(timeline.nodes) == sum(len(recipe.steps) for recipe in recipes)
        assert timeline.orchestrated_total_minutes <= timeline.serial_total_minutes
        for recipe in recipes:
            _assert_recipe_chain(timeline, recipe)


@pytest.mark.parametrize("recipe_ids", tuple(permutations((_SOUP, _STIR_FRY, _CLAYPOT))))
def test_timeline_starts_soup_before_stir_fry_prep_and_saves_time(recipe_ids: tuple[str, ...]) -> None:
    timeline = build_timeline(TimelineRequest(recipe_ids=list(recipe_ids)))
    for recipe_id in recipe_ids:
        _assert_recipe_chain(timeline, _SEED_RECIPES[recipe_id])

    simmer = next(node for node in timeline.nodes if node.recipe_id == _SOUP and node.phase == StepPhase.PARALLEL_COOK)
    prep = next(node for node in timeline.nodes if node.recipe_id == _STIR_FRY and node.phase == StepPhase.PREP)
    assert simmer.start_minute < prep.start_minute < prep.end_minute <= simmer.end_minute
    assert timeline.saved_minutes > 0


def test_timeline_repeated_recipe_ids_keep_one_dependency_chain() -> None:
    timeline = build_timeline(TimelineRequest(recipe_ids=[_SOUP, _STIR_FRY, _SOUP]))
    assert timeline.dish_count == 2
    _assert_recipe_chain(timeline, _SEED_RECIPES[_SOUP])
    _assert_recipe_chain(timeline, _SEED_RECIPES[_STIR_FRY])


def test_grocery_share_report_lists_actual_quotes_and_aisles() -> None:
    recipe_ids = ["oss_shanyaogouqipaigutang", _STIR_FRY, _CLAYPOT, "oss_qingzhengluyu"]
    grocery = merge_grocery(GroceryListRequest(
        recipe_ids=recipe_ids, servings=3, city="广州", district="天河区", poi_name="珠江新城",
        member_platforms=["dingdong"], pantry_ingredients=["鸡蛋"],
    ))
    report = grocery.share_battle_report_text
    assert all(fragment in report for fragment in ("广州", "珠江新城", "3人份", *(_SEED_RECIPES[rid].name for rid in recipe_ids)))

    strategy = grocery.best_buy_strategy
    assert len(grocery.platform_quotes) == 6 and "6 大平台" in report
    assert strategy.best_single_platform_name and strategy.best_single_platform_name in report
    assert f"一站购预估结算 ¥{strategy.best_single_payable_total:.2f}" in report
    assert strategy.split_legs and f"双平台拆单预估结算 ¥{strategy.split_total_payable:.2f}" in report
    assert all(leg.platform_name in report for leg in strategy.split_legs)
    assert grocery.takeout_comparison is not None
    assert f"比外卖预计省 ¥{grocery.takeout_comparison.saved_vs_takeout:.2f}" in report
    highest_savings = round(strategy.highest_single_payable_total - grocery.takeout_comparison.self_cook_cost, 2)
    assert highest_savings > 0 and f"比最贵平台预计省 ¥{highest_savings:.2f}" in report
    assert grocery.saved_by_fridge_amount > 0 and f"冰箱抵扣 ¥{grocery.saved_by_fridge_amount:.2f}" in report
    assert grocery.wet_market_benchmark is not None
    assert f"菜市场散称约 ¥{grocery.wet_market_benchmark.loose_weight_total:.2f}" in report
    member_quote = next(quote for quote in grocery.platform_quotes if quote.platform_id == "dingdong")
    assert member_quote.benefit_summary and member_quote.benefit_summary.replace("已省", "预计省") in report

    lines = report.splitlines()
    assert [line for line in lines if line in _AISLES] == list(_AISLES)
    assert {item.aisle_label for item in grocery.items if not item.in_fridge} == set(_AISLES)
    for item in grocery.items:
        line = next((line for line in lines if line.startswith(f"□ {item.name} ")), "")
        if item.in_fridge:
            assert not line
        else:
            assert item.cheapest_platform_name and item.cheapest_platform_name in line
            assert item.unit_price_label and item.unit_price_label in line
            pack_label, packs_needed = item._platform_packs[item.cheapest_platform_id]
            assert f"{pack_label} ×{packs_needed}" in line
            section = lines.index(item.aisle_label)
            assert not any(other in _AISLES for other in lines[section + 1:lines.index(line)])
            assert section < lines.index(line)
    tomato = next(item for item in grocery.items if item.ingredient_id == "tomato")
    assert tomato.unit_price_label.endswith("/斤")
    assert "参考价" in lines[-1] and "各买菜小程序实时结算页为准" in lines[-1]
