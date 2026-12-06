from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas import MergedGroceryItem
from app.store import Store


STEAMED_EGG = "oss_xiarenzhengshuidan"
BROCCOLI_SHRIMP = "oss_xilanhuaxiaren"
STEAMED_EGG_NAME = "虾仁蒸水蛋"
BROCCOLI_SHRIMP_NAME = "蒜香西兰花炒虾仁"
MARKETS = "/api/v1/location/nearby-markets"
LOCATION = "/api/v1/location/factor"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    with closing(Store(":memory:")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.delenv("AMAP_WEB_SERVICE_KEY", raising=False)
        monkeypatch.delenv("AMAP_API_KEY", raising=False)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(lambda request: httpx.Response(503)))
        with TestClient(app, headers={"x-wx-openid": "r55-audit"}) as test_client:
            yield test_client


@pytest.mark.parametrize(("stock", "recipe_ids", "expected_shortages", "expected_total", "in_fridge"), [
    (100, [STEAMED_EGG, BROCCOLI_SHRIMP], {BROCCOLI_SHRIMP_NAME: 180}, 180, False),
    (100, [BROCCOLI_SHRIMP, STEAMED_EGG], {BROCCOLI_SHRIMP_NAME: 80, STEAMED_EGG_NAME: 100}, 180, False),
    (280, [STEAMED_EGG, BROCCOLI_SHRIMP], {}, 280, True),
    (100, [STEAMED_EGG, BROCCOLI_SHRIMP, STEAMED_EGG, STEAMED_EGG], {BROCCOLI_SHRIMP_NAME: 180, STEAMED_EGG_NAME: 200}, 380, False),
])
def test_grocery_reports_each_dish_shrimp_shortage(
    client: TestClient, stock: int, recipe_ids: list[str], expected_shortages: dict[str, int], expected_total: int, in_fridge: bool,
) -> None:
    saved = client.post("/api/v1/fridge", json={"name": "虾仁", "amount": stock, "unit": "g"})
    assert saved.status_code == 200, saved.text

    response = client.post("/api/v1/grocery", json={"recipe_ids": recipe_ids, "servings": 2})
    assert response.status_code == 200, response.text
    shrimp = next(item for item in response.json()["items"] if item["ingredient_id"] == "shrimp_meat")
    assert shrimp["dish_buy_amounts"] == expected_shortages
    assert (shrimp["total_amount"], shrimp["unit"], shrimp["in_fridge"], shrimp["fridge_deducted_amount"]) == (
        expected_total, "g", in_fridge, stock,
    )
    expected_dishes = [STEAMED_EGG_NAME, BROCCOLI_SHRIMP_NAME]
    assert shrimp["used_in_dishes"] == (expected_dishes if recipe_ids[0] == STEAMED_EGG else expected_dishes[::-1])

    del shrimp["dish_buy_amounts"]
    assert MergedGroceryItem.model_validate(shrimp).dish_buy_amounts == {}


@pytest.mark.parametrize("city", ["中山", "中山市", "zhongshan", "未收录城市"])
def test_explicit_city_without_offline_markets_returns_empty(client: TestClient, city: str) -> None:
    for coordinates in ({}, {"lat": 31.212552, "lng": 121.457963}):
        response = client.get(MARKETS, params={"city": city, **coordinates})
        assert response.status_code == 200, response.text
        assert response.json() == []


@pytest.mark.parametrize("city_hint", [{}, {"city": "苏州"}])
def test_coordinate_fallback_excludes_distant_markets(client: TestClient, city_hint: dict[str, str]) -> None:
    response = client.get(MARKETS, params={"lat": 31.083, "lng": 121.457963, "radius": 3000, **city_hint})
    assert response.status_code == 200, response.text
    assert response.json() == []


def test_wenzhou_center_and_markets_use_gcj02_and_weather_uses_wgs84(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    weather_points = []

    def weather(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.open-meteo.com"
        weather_points.append((float(request.url.params["latitude"]), float(request.url.params["longitude"])))
        return httpx.Response(200, json={"current": {"temperature_2m": 20, "weather_code": 0}})

    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(weather))
    for live in (False, True, True):
        response = client.get(LOCATION, params={"city": "温州", "live": live})
        assert response.status_code == 200, response.text
        location = response.json()
        assert location["coord_system"] == "GCJ-02"
        assert (location["lat"], location["lng"]) == pytest.approx((27.9910179002, 120.7034583005), abs=1e-8, rel=0)
        assert location["live_weather_source"] == ("open-meteo" if live else "builtin")
    assert weather_points == [(27.9943, 120.6994)]

    response = client.get(MARKETS, params={"city": "温州", "lat": location["lat"], "lng": location["lng"]})
    assert response.status_code == 200, response.text
    markets = response.json()
    assert {market["coord_system"] for market in markets} == {"GCJ-02"}
    assert [(market["id"], market["distance_meters"]) for market in markets] == [("B0I63CZDML", 2160), ("B02410316K", 4465)]


def test_steamed_egg_water_instruction_scales_to_six_servings(client: TestClient) -> None:
    response = client.get(f"/api/v1/recipes/{STEAMED_EGG}", params={"servings": 6})
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["servings"] == 6
    assert "蛋液与温水约 1:1.5" in detail["steps"][0]["instruction"]
    assert "2 人份约 150 毫升" in detail["steps"][0]["instruction"]
    assert "一份蛋液加约一份半温水" in detail["tips"]
