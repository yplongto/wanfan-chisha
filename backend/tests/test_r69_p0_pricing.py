from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.pricing import resolve_ingredient_pricing
from app.schemas import IngredientItem, PriceObservation
from app.store import Store


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(tmp_path / "r69.sqlite")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        with TestClient(app, headers={"x-wx-openid": "r69-owner"}) as test_client:
            yield test_client


def _post(client: TestClient, path: str, **payload) -> dict:
    response = client.post(path, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(("receipt", "ingredient_id", "name", "size", "label"), [
    ("黄瓜 2 根 ¥4", "cucumber", "黄瓜", 400, "400g/2根"),
    ("黄瓜 0.58 根 ¥4", "cucumber", "黄瓜", 116, "116g/0.58根"),
    ("西红柿 2 颗 ¥4", "tomato", "番茄", 320, "320g/2颗"),
    ("黄瓜 2 袋 ¥4", "cucumber", "黄瓜", 800, "800g/2袋"),
    ("黄油 2 块 ¥4", "butter", "无盐黄油", 200, "200g/2块"),
])
def test_receipt_count_uses_stock_piece_weight(client: TestClient, receipt: str, ingredient_id: str, name: str, size: int, label: str) -> None:
    saved, = _post(client, "/api/v1/prices/receipt-parse", text=receipt)["saved"]
    observation = PriceObservation.model_validate(saved)
    ingredient = IngredientItem(ingredient_id=ingredient_id, name=name, category="新鲜蔬菜", amount=2 * size, unit="g")
    pricing = resolve_ingredient_pricing(ingredient, ingredient.amount, overrides={("general", name): observation})

    assert pricing.is_priced
    assert pricing.packs_needed == 2
    assert pricing.pack_cost == 8.0
    assert pricing.pack_spec.label == label


@pytest.mark.parametrize("calibration_platform", ["general", "dingdong"])
def test_private_recipe_requires_pricing_for_a_full_order(client: TestClient, calibration_platform: str) -> None:
    ingredient = {
        "ingredient_id": "r69-unknown", "name": "自家晒制杂豆", "category": "新鲜蔬菜", "amount": 250, "unit": "g", "ref_price_per_unit": 0,
    }
    recipe = _post(
        client, "/api/v1/recipes/private", id="r69-private", name="私房杂豆", cuisine="家常菜", category="veg",
        ingredients=[ingredient], steps=[{"step_no": 1, "phase": "parallel_cook", "instruction": "煮至软熟"}],
    )
    grocery_path = "/api/v1/grocery"
    menu = {"recipe_ids": [recipe["id"]], "include_next_day": True}
    unknown = _post(client, grocery_path, **menu)
    item, = unknown["items"]
    assert item["total_amount"] == 250 and not item["in_fridge"]
    assert item["cheapest_platform_id"] is None
    assert not item["platform_pack_costs"]
    assert unknown["estimated_checkout_total"] == 0
    strategy = unknown["best_buy_strategy"]
    assert strategy["best_single_platform_id"] is None
    assert strategy["next_day_platform_id"] is None
    assert not strategy["split_legs"]
    note = "部分私房菜食材暂无参考价，请校准实价后再比价"
    assert note in strategy["reason"]
    assert "已集齐" not in strategy["headline"]
    for quote in unknown["platform_quotes"]:
        assert not quote["covers_full_order"]
        assert quote["estimated_checkout_basket_total"] == 0
        assert "已集齐" not in quote["relay_instruction"]
        if quote["is_covered_in_city"]:
            assert note in quote["relay_instruction"]

    _post(
        client, "/api/v1/prices/calibrations", ingredient_name=ingredient["name"], ingredient_id=ingredient["ingredient_id"],
        pack_size=250, pack_unit="g", pack_price=9, platform_id=calibration_platform,
    )
    calibrated = _post(client, grocery_path, **menu)
    assert calibrated["estimated_checkout_total"] == 9
    strategy = calibrated["best_buy_strategy"]
    best = strategy["best_single_platform_id"]
    assert best is not None and strategy["best_single_payable_total"] > 0
    assert note not in strategy["reason"]
    assert calibrated["items"][0]["cheapest_platform_id"] == best
    complete = {quote["platform_id"] for quote in calibrated["platform_quotes"] if quote["covers_full_order"]}
    assert best in complete
    if calibration_platform == "dingdong":
        assert complete == {"dingdong"}
        assert strategy["next_day_platform_id"] is None
        assert not strategy["split_legs"]
