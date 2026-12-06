from __future__ import annotations

from collections import Counter
from contextlib import closing
from statistics import median
from time import perf_counter

import httpx
import pytest
from fastapi.testclient import TestClient

from app import engine
from app.collector import _CITY_DATA, _WET_MARKET_INDEX
from app.main import app
from app.schemas import PriceObservationCreate
from app.store import Store

INDEX = "/api/v1/location/city-price-index"
CALIBRATIONS = "/api/v1/prices/calibrations"
OWNER = {"x-wx-openid": "city-index-owner"}
OTHER = {"x-wx-openid": "city-index-other"}
TOMATO = {"ingredient_id": "tomato", "ingredient_name": "番茄", "platform_id": "hema", "pack_size": 1, "pack_unit": "kg", "pack_price": 2}
CATEGORIES = {"produce": "🥦 蔬菜果蔬", "meat_egg": "🥩 肉禽蛋奶", "seafood": "🦐 水产海鲜", "tofu_mushroom": "🧈 豆菌菇类"}
PLATFORM_IDS = {"xiaoxiang", "dingdong", "pupu", "hema", "qixian", "duoduo"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    with closing(Store(tmp_path / "city_index.db")) as store:
        monkeypatch.setenv("DB_PATH", store.db_path)
        monkeypatch.delenv("AMAP_WEB_SERVICE_KEY", raising=False)
        monkeypatch.delenv("AMAP_API_KEY", raising=False)
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", None)
        monkeypatch.setitem(app.state._state, "affiliate_price_adapter", None)
        monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(lambda request: httpx.Response(503)))
        with TestClient(app) as test_client:
            yield test_client


def _index(client, city="上海", headers=OWNER, **params):
    if city is not None:
        params["city"] = city
    response = client.get(INDEX, params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _platforms(result):
    return {item["platform_id"]: item for item in result["platforms"]}


def _category(result, category="produce"):
    return next(item for item in result["category_winners"] if item["category_id"] == category)


def test_city_profile_count_and_unique_names_and_codes(client):
    response = client.get("/api/v1/location/cities")
    assert response.status_code == 200, response.text
    cities = response.json()
    assert len(cities) == len(_CITY_DATA) >= 52
    assert len({city["name"] for city in cities}) == len({city["code"] for city in cities}) == len(cities)


@pytest.mark.parametrize("code, city", [
    ("jinhua", "金华"), ("yangzhou", "扬州"), ("yantai", "烟台"), ("luoyang", "洛阳"), ("wuhu", "芜湖"),
    ("mianyang", "绵阳"), ("yichang", "宜昌"), ("changzhou", "常州"), ("quanzhou", "泉州"), ("zhongshan", "中山"),
])
def test_new_city_price_index_and_grocery_quotes(client, code, city):
    index = _index(client, code)
    assert index["city"] == city
    assert index["price_index"] == round(index["combined_factor"] * 100) > 0
    assert {winner["category_id"] for winner in index["category_winners"]} == CATEGORIES.keys()
    platforms = _platforms(index)
    assert len(index["platforms"]) == 6 and platforms.keys() == PLATFORM_IDS

    response = client.post("/api/v1/grocery", headers=OWNER, json={"city": f"{city}市", "recipe_ids": ["oss_fanqiechaodan"], "include_next_day": True})
    assert response.status_code == 200, response.text
    grocery = response.json()
    assert city in grocery["location_summary"]
    quotes = grocery["platform_quotes"]
    assert len(quotes) == 6 and {quote["platform_id"] for quote in quotes} == PLATFORM_IDS
    for quote in quotes:
        assert quote["estimated_checkout_payable_total"] >= quote["estimated_checkout_basket_total"] > 0
        assert quote["is_covered_in_city"] == platforms[quote["platform_id"]]["is_covered_in_city"]


def test_offline_market_city_and_point_counts():
    by_city = Counter(row[1] for row in _WET_MARKET_INDEX)
    assert len(by_city) >= 30
    assert len({row[0] for row in _WET_MARKET_INDEX}) == len(_WET_MARKET_INDEX) >= 60
    assert by_city.keys() <= {row[1] for row in _CITY_DATA}
    assert all(by_city[city] >= 2 for city in ("哈尔滨", "海口", "长春", "太原", "温州"))


@pytest.mark.parametrize("city, lat, lng, nearest_id", [
    ("哈尔滨市", 45.769721, 126.625752, "B01C3004B5"),
    ("海口市", 19.985955, 110.350667, "B0I6PDLWXI"),
])
def test_new_offline_market_cities_return_local_points(client, city, lat, lng, nearest_id):
    response = client.get("/api/v1/location/nearby-markets", params={"city": city, "lat": lat, "lng": lng})
    assert response.status_code == 200, response.text
    markets = response.json()
    assert len(markets) >= 2
    assert {(market["city"], market["source"]) for market in markets} == {(city, "builtin")}
    assert (markets[0]["id"], markets[0]["distance_meters"]) == (nearest_id, 0)


def test_shanghai_above_baseline_and_pupu_never_wins(client):
    result = _index(client, "上海市")
    assert result["city"] == "上海"
    assert result["price_index"] == round(result["combined_factor"] * 100) > 100
    assert result["index_label"] == f"高于全国基准 +{result['price_index'] - 100}%"
    assert not _platforms(result)["pupu"]["is_covered_in_city"]
    assert "朴朴" not in result["mix_match_strategy"]
    assert all(winner["best_instant_platform_id"] != "pupu" for winner in result["category_winners"])


def test_guangzhou_covers_pupu_and_changes_produce_winner(client):
    shanghai, guangzhou = _index(client), _index(client, "guangzhou")
    assert guangzhou["city"] == "广州"
    assert 100 < guangzhou["price_index"] < shanghai["price_index"]
    assert guangzhou["covered_instant_count"] == shanghai["covered_instant_count"] + 1
    assert _platforms(guangzhou)["pupu"]["is_covered_in_city"]
    assert _category(guangzhou)["best_instant_platform_id"] == "pupu"


def test_chengdu_below_baseline_and_closed_platform_is_excluded(client):
    result = _index(client, "成都")
    assert result["price_index"] < 100
    assert result["index_label"] == f"平价友好 {result['price_index'] - 100}%"
    assert not _platforms(result)["dingdong"]["is_covered_in_city"]
    assert all(winner["best_instant_platform_id"] != "dingdong" for winner in result["category_winners"])


@pytest.mark.parametrize("city", ["上海", "广州", "成都"])
def test_four_categories_and_six_platform_details(client, city):
    result = _index(client, city)
    platforms = _platforms(result)
    assert len(result["platforms"]) == len(platforms) == 6
    assert platforms.keys() == PLATFORM_IDS
    for platform in platforms.values():
        assert platform["platform_name"] and platform["delivery_eta_label"] and platform["strength_tag"]
        assert platform["free_shipping_threshold"] >= 0 and platform["delivery_fee"] >= 0
    pickup = platforms["duoduo"]
    assert pickup["fulfillment_mode"] == "next_day_pickup" and pickup["is_covered_in_city"]
    assert pickup["free_shipping_threshold"] == pickup["delivery_fee"] == 0
    assert "次日" in pickup["delivery_eta_label"]
    covered = {pid for pid, platform in platforms.items() if platform["is_covered_in_city"] and platform["fulfillment_mode"] == "instant"}
    assert result["covered_instant_count"] == len(covered)
    winners = result["category_winners"]
    assert len(winners) == 4 and {winner["category_id"]: winner["category_label"] for winner in winners} == CATEGORIES
    for winner in winners:
        pid = winner["best_instant_platform_id"]
        assert pid in covered and winner["best_instant_platform_name"] == platforms[pid]["platform_name"]
        assert all(winner["sample_items"]) and len(winner["sample_items"]) >= 2
        assert winner["avg_unit_price_per_500g"] > 0
        assert 0 <= winner["next_day_savings_percent"] <= 100 and winner["tip"]
    assert result["mix_match_strategy"] and "实时结算页" in result["disclaimer"]


def test_poi_and_outlying_district_adjust_index_and_unit_price(client):
    city = _index(client)
    core = _index(client, poi_name="汤臣一品")
    outskirts = _index(client, district="崇明区")
    assert (core["district"], core["poi_name"]) == ("浦东新区", "汤臣一品")
    assert outskirts["district"] == "崇明区"
    assert core["price_index"] > city["price_index"] > outskirts["price_index"]
    assert core["combined_factor"] > city["combined_factor"] > outskirts["combined_factor"]
    assert _category(core)["avg_unit_price_per_500g"] > _category(outskirts)["avg_unit_price_per_500g"]


def test_coordinates_select_city_without_a_city_hint(client):
    result = _index(client, city=None, lat=30.5728, lng=104.0668)
    assert result["city"] == "成都" and result["price_index"] < 100


@pytest.mark.parametrize("params", [{"lat": 90.1}, {"lat": -91}, {"lng": 181}, {"lng": -181}, {"lat": "NaN"}, {"lng": "inf"}])
def test_invalid_coordinates_return_422(client, params):
    response = client.get(INDEX, params=params)
    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["query", next(iter(params))]


def test_unknown_or_missing_city_does_not_recommend_unverified_platforms(client):
    for city in (None, "未收录城市"):
        result = _index(client, city)
        assert result["price_index"] == 100 and result["index_label"] == "接近全国基准"
        assert len(result["platforms"]) == 6 and not any(item["is_covered_in_city"] for item in result["platforms"])
        assert result["covered_instant_count"] == 0 and result["category_winners"] == []


def test_existing_location_api_weather_cache_updates_index_and_eta(client, monkeypatch):
    def mock_weather(request):
        assert request.url.host == "api.open-meteo.com"
        return httpx.Response(200, json={"current": {"temperature_2m": 20, "precipitation": 2, "weather_code": 61}})

    location = client.get("/api/v1/location/factor", params={"city": "广州", "live": "false"}).json()
    before = _index(client, "广州")
    monkeypatch.setitem(app.state._state, "collector_transport", httpx.MockTransport(mock_weather))
    weather = client.get("/api/v1/location/factor", params={"city": "广州"}).json()
    assert weather["weather_label"] == "小雨" and weather["live_weather_source"] == "open-meteo"
    after = _index(client, "广州")
    assert after["combined_factor"] == round(location["effective_price_factor"] * 1.03, 3)
    assert after["price_index"] > before["price_index"]
    assert _platforms(after)["pupu"]["delivery_eta_label"] == "约45分钟送达"


def test_pack_calibration_is_per_jin_and_invalidates_only_owners_result(client):
    baseline = _index(client)
    assert _index(client) == baseline
    amounts = [(1, "kg", 2), (500, "g", 1), (2, "斤", 2)]
    quotes = []
    for size, unit, price in amounts:
        saved = client.post(CALIBRATIONS, headers=OWNER, json={**TOMATO, "pack_size": size, "pack_unit": unit, "pack_price": price})
        assert saved.status_code == 200, saved.text
        winner = _category(_index(client))
        assert winner["best_instant_platform_id"] == "hema"
        quotes.append(winner["avg_unit_price_per_500g"])
        assert _index(client, headers=OTHER) == baseline
        assert client.delete(f"{CALIBRATIONS}/{saved.json()['id']}", headers=OWNER).status_code == 200
        assert _index(client) == baseline
    factor = baseline["combined_factor"]
    # Shanghai Hema uses 1.04 for this location. Potato packs are 500 g and Shanghai greens packs are 300 g.
    expected = (1 + round(0.009 * 500 * factor * 1.04, 2) + round(0.013 * 300 * factor * 1.04, 2) * 500 / 300) / 3
    assert quotes == [round(expected, 2)] * len(amounts)


def test_cross_connection_pickup_calibrations_refresh_savings(client):
    baseline = _index(client)
    before = _category(baseline)
    batch = [PriceObservationCreate(
        ingredient_name=name, platform_id="duoduo", pack_size=500, pack_unit="g", pack_price=1,
    ) for name in before["sample_items"]]
    with closing(Store(app.state.store.db_path)) as writer:
        writer.upsert_price_observations(OWNER["x-wx-openid"], batch)
    after = _category(_index(client))
    assert after["next_day_savings_percent"] == round((1 - 1 / after["avg_unit_price_per_500g"]) * 100)
    assert after["next_day_savings_percent"] > before["next_day_savings_percent"]
    assert after["avg_unit_price_per_500g"] == before["avg_unit_price_per_500g"]
    assert after["best_instant_platform_id"] == before["best_instant_platform_id"]


def test_cache_expiration_recomputes_without_leaking_mutable_results(client, monkeypatch):
    clock = 100.0
    monkeypatch.setattr(engine, "monotonic", lambda: clock)
    store = app.state.store
    get_overrides = store.get_price_override_map
    reads = []

    def read_overrides(openid):
        reads.append(openid)
        return get_overrides(openid)

    monkeypatch.setattr(store, "get_price_override_map", read_overrides)
    args = ("上海", None, None, None, None, OWNER["x-wx-openid"], store)
    first = engine.build_city_price_index(*args)
    first.category_winners[0].sample_items.clear()
    assert engine.build_city_price_index(*args).category_winners[0].sample_items
    assert len(reads) == 1
    clock += 61
    assert engine.build_city_price_index(*args).category_winners[0].sample_items
    assert len(reads) == 2


def test_warm_endpoint_p50_under_25_ms(client):
    params = {"city": "上海", "poi_name": "汤臣一品"}
    cold = client.get(INDEX, params=params, headers=OWNER)
    assert cold.status_code == 200, cold.text
    samples = []
    for _ in range(21):
        start = perf_counter()
        warm = client.get(INDEX, params=params, headers=OWNER)
        samples.append((perf_counter() - start) * 1000)
        assert warm.status_code == 200 and warm.content == cold.content
    assert median(samples) < 25, f"warm P50 {median(samples):.2f} ms"
