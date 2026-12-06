from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from app import engine
from app.pricing import AffiliatePriceAdapter, PackSpec, RetailPackQuote
from app.schemas import FridgeItemCreate, GroceryListRequest, IngredientItem, PricePlatformId
from app.store import Store


@pytest.mark.parametrize(("move_count", "extra_count"), [(1, 0), (2, 0), (2, 10)])
def test_split_can_move_costlier_items_to_reach_free_shipping(move_count: int, extra_count: int) -> None:
    # 盒马 needs every movable item to reach ¥39. Moving the cheaper-to-switch decoy is unnecessary.
    prices = {"豆腐": (45, 39 - 2 * move_count), "鸡蛋": (30, 42), "葱": (.50, .55)}
    moved_names = ["番茄", "土豆"][:move_count]
    prices.update(dict.fromkeys(moved_names, (2, 2.10)))
    extra_names = [f"配菜{index}" for index in range(extra_count)]
    prices.update(dict.fromkeys(extra_names, (.50, 10)))
    template = engine.get_all_recipes()[0]
    recipe = template.model_copy(update={"ingredients": [
        IngredientItem(ingredient_id=name, name=name, category="新鲜蔬菜", amount=100, unit="g", ref_price_per_unit=.02)
        for name in prices
    ]})

    class TestPrices(AffiliatePriceAdapter):
        def fetch_pack(self, ingredient: IngredientItem, platform_id: PricePlatformId, api_key: str) -> RetailPackQuote:
            dingdong, hema = prices[ingredient.ingredient_id]
            return RetailPackQuote(PackSpec(100, "g", "份"), hema if platform_id == "hema" else dingdong)

    request = GroceryListRequest(
        recipe_ids=[recipe.id], servings=recipe.base_servings, city="上海", disabled_platforms=["xiaoxiang", "qixian"],
    )
    grocery = engine.merge_grocery(
        request, recipe_catalog={recipe.id: recipe}, affiliate_adapter=TestPrices({"dingdong": "fixture", "hema": "fixture"}),
    )
    strategy = grocery.best_buy_strategy
    assert strategy.recommended_mode == "split_order"
    cheapest_goods = 69.50 + .50 * extra_count
    assert strategy.split_total_payable == pytest.approx(cheapest_goods + .10 * move_count)
    assert cheapest_goods + 5 - strategy.split_total_payable > 4.75
    assert strategy.split_saves_vs_single > 7.50
    legs = {leg.platform_id: leg for leg in strategy.split_legs}
    assert set(legs) == {"dingdong", "hema"}
    assert sorted(legs["hema"].item_names) == sorted(["豆腐", *moved_names])
    assert sorted(legs["dingdong"].item_names) == sorted(["葱", "鸡蛋", *extra_names])
    assert legs["hema"].delivery_fee == legs["dingdong"].delivery_fee == 0


@pytest.mark.parametrize(("grams", "priority"), [(500, "stocked"), (100, "running_low")])
def test_unknown_bag_does_not_override_known_fresh_stock(tmp_path: Path, grams: int, priority: str) -> None:
    with closing(Store(tmp_path / "r70.sqlite")) as store:
        for amount, unit in ((grams, "g"), (1, "袋")):
            store.upsert_fridge_item("r70-owner", FridgeItemCreate(name="番茄", amount=amount, unit=unit, shelf_life_days=14))
        result = engine.build_frequent_grocery_items("上海", None, "r70-owner", store)
    tomato = next(item for item in result.items if item.ingredient_name == "番茄")
    assert tomato.restock_priority == priority
    assert f"{grams}g" in tomato.fridge_quantity_hint and "1袋" in tomato.fridge_quantity_hint
    if priority == "stocked":
        assert tomato.restock_badge == "✅ 库存充足"
        assert "请核对" not in tomato.fridge_quantity_hint
    else:
        assert "请核对实际余量" in tomato.fridge_quantity_hint


def test_wet_market_has_reference_advice_without_instant_delivery() -> None:
    grocery = engine.merge_grocery(GroceryListRequest(recipe_ids=["oss_fanqiechaodan"], city="乌鲁木齐"))
    benchmark = grocery.wet_market_benchmark
    assert grocery.best_buy_strategy.next_day_platform_id == "duoduo"
    assert benchmark is not None and benchmark.loose_weight_total > 0
    assert benchmark.best_instant_payable_total == benchmark.saves_vs_best_instant == 0
    assert not benchmark.worth_walking
    assert "暂无可买齐的即时达报价" in benchmark.advice and "散称预估" in benchmark.advice
    assert "仅差 ¥0.0" not in benchmark.advice


def test_membership_summaries_show_discount_in_chinese_tenths() -> None:
    request = GroceryListRequest(recipe_ids=["oss_fanqiechaodan"], city="上海", member_platforms=["dingdong", "hema"])
    quotes = {quote.platform_id: quote for quote in engine.merge_grocery(request).platform_quotes}
    assert quotes["dingdong"].benefit_summary.startswith("叮咚绿卡免邮+9.6折已省")
    assert quotes["hema"].benefit_summary.startswith("盒马X会员免邮+9.2折已省")
