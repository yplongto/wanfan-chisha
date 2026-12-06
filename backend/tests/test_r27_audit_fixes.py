from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import engine
from app.llm import LLMOrchestrator, _PROVIDER_KEY_ENV
from app.main import app
from app.pricing import resolve_ingredient_pricing
from app.schemas import PriceObservation, SourceType
from app.store import Store

LLM_CONFIG = "/api/v1/llm/config"
PRIVATE = "/api/v1/recipes/private"
IMPORT_NOTE = "/api/v1/recipes/import-note"
MENUS = "/api/v1/menus"
TIMELINE = "/api/v1/timeline"
GROCERY = "/api/v1/grocery"
PRICES = "/api/v1/prices/calibrations"
LOGS = "/api/v1/logs"
REPORT = "/api/v1/analytics/savings-report"
OWNER = {"x-wx-openid": "r27-owner"}
MEMBER = {"x-wx-openid": "r27-member"}
TOMATO_EGG = "oss_fanqiechaodan"
NOTE = "【番茄炒鸡蛋】\n食材：番茄2个、鸡蛋3个\n步骤：番茄炒软后加入鸡蛋。"
TOMATO = {"ingredient_name": "番茄", "pack_size": 500, "pack_price": 6.0}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    db_path = tmp_path / "audit.sqlite"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    for key in ("WANFAN_ADMIN_TOKEN", "LLM_API_KEY", "LLM_BASE_URL", "LLM_FAILOVER_CHAIN", "OLLAMA_BASE_URL",
                *(name for names in _PROVIDER_KEY_ENV.values() for name in names)):
        monkeypatch.delenv(key, raising=False)
    with closing(Store(db_path)) as store:
        for key, value in {"store": store, "llm": None, "affiliate_price_adapter": None}.items():
            monkeypatch.setitem(app.state._state, key, value)
        with TestClient(app) as test_client:
            yield test_client


def test_llm_config_requires_admin_token_when_configured(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"provider_id": "qwen"}
    monkeypatch.setenv("WANFAN_ADMIN_TOKEN", "r27-admin")
    assert client.put(LLM_CONFIG, json=payload).status_code == 403
    assert client.put(LLM_CONFIG, headers={"x-admin-token": "wrong"}, json=payload).status_code == 403
    assert client.get(LLM_CONFIG).json()["active_provider"] == "deepseek"
    assert client.put(LLM_CONFIG, headers={"x-admin-token": "r27-admin"}, json=payload).status_code == 200

    monkeypatch.setenv("WANFAN_ADMIN_TOKEN", "")
    assert client.put(LLM_CONFIG, json={"provider_id": "deepseek"}).status_code == 200


def test_llm_url_change_detaches_old_key_in_memory_and_after_restart(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fixture-original-key")
    assert client.get(LLM_CONFIG).json()["has_api_key"]
    assert client.put(LLM_CONFIG, json={"provider_id": "deepseek"}).json()["has_api_key"]

    payload = {"provider_id": "deepseek", "base_url": "https://93.184.216.34/new/v1"}
    response = client.put(LLM_CONFIG, json=payload)
    assert response.status_code == 200
    assert not response.json()["has_api_key"]
    assert not LLMOrchestrator(store=app.state.store).get_status().has_api_key

    response = client.put(LLM_CONFIG, json={**payload, "api_key": "fixture-replacement-key"})
    assert response.status_code == 200 and response.json()["has_api_key"]

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer fixture-replacement-key"
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok":true}'}}]})

    llm = app.state.llm
    llm.http_transport = httpx.MockTransport(upstream)
    assert llm._dispatch_chat_json("system", "user") == ({"ok": True}, "deepseek")


def test_ollama_loopback_only_uses_default_or_operator_configured_endpoint(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    default = "http://127.0.0.1:11434/v1"
    operator_url = "http://127.0.0.1:18134/v1"
    monkeypatch.setenv("OLLAMA_BASE_URL", operator_url)
    for url, status in (
        (default, 200), (operator_url, 200), ("http://127.0.0.1:18134/other", 400),
        ("http://127.0.0.1:18135/v1", 400), ("http://127.0.0.1/v1", 400),
    ):
        response = client.put(LLM_CONFIG, json={"provider_id": "ollama", "base_url": url})
        assert response.status_code == status


@pytest.mark.parametrize("status", [302, 401, 429, None])
def test_pool_errors_only_expose_fixed_summaries(client: TestClient, status: int | None) -> None:
    location = "https://upstream.invalid/private-redirect"
    assert client.put(LLM_CONFIG, json={"provider_id": "deepseek", "api_key": "fixture-key"}).status_code == 200

    def upstream(request: httpx.Request) -> httpx.Response:
        if status is None:
            raise httpx.ConnectError(f"Failed reaching {request.url} and {location}", request=request)
        return httpx.Response(status, headers={"Location": location})

    llm = app.state.llm
    llm.http_transport = httpx.MockTransport(upstream)
    with pytest.raises(RuntimeError, match="All LLM pools failed"):
        llm._dispatch_chat_json("system", "user")
    response = client.get("/api/v1/llm/pools")
    assert response.json()["pools"]["deepseek"]["last_error"] == ("network_error" if status is None else f"HTTP {status}")
    assert "chat/completions" not in response.text and location not in response.text


def test_timeline_resolves_shared_private_recipes_for_members(client: TestClient) -> None:
    menu = client.post(MENUS, headers=OWNER, json={"title": "共享晚饭"}).json()
    imported = client.post(IMPORT_NOTE, headers=OWNER, json={"text": NOTE, "add_to_menu_id": menu["id"]})
    recipe_id = imported.json()["recipe"]["id"]
    payload = {"recipe_ids": [recipe_id], "menu_id": menu["id"]}
    assert client.post(TIMELINE, headers=MEMBER, json=payload).status_code == 403
    assert client.post(TIMELINE, headers=MEMBER, json={**payload, "menu_id": "missing"}).status_code == 404

    assert client.post(f"{MENUS}/join", headers=MEMBER, json={"invite_code": menu["invite_code"]}).status_code == 200
    personal = client.post(TIMELINE, headers=MEMBER, json={"recipe_ids": [recipe_id]}).json()
    assert personal["dish_count"] == 0 and personal["nodes"] == []
    shared = client.post(TIMELINE, headers=MEMBER, json=payload).json()
    assert shared["dish_count"] == 1
    assert {node["recipe_id"] for node in shared["nodes"]} == {recipe_id}


def test_unowned_legacy_recipe_cannot_be_claimed_or_removed_from_menus(client: TestClient) -> None:
    legacy = engine.get_all_recipes()[0].model_copy(update={"id": "legacy-unowned", "source_type": SourceType.PRIVATE})
    store = app.state.store
    menu = client.post(MENUS, headers=OWNER, json={"title": "历史菜单"}).json()
    menu_path = f"{MENUS}/{menu['id']}"
    store.save_custom_recipe(legacy, menu_id=menu["id"], openid=OWNER["x-wx-openid"])

    assert client.delete(f"{PRIVATE}/{legacy.id}", headers=MEMBER).status_code in (403, 404)
    assert client.post(PRIVATE, headers=MEMBER, json=legacy.model_dump(mode="json")).status_code == 403
    assert client.delete(f"{PRIVATE}/{legacy.id}", headers=MEMBER).status_code in (403, 404)
    assert client.get(f"{menu_path}", headers=OWNER).json()["dishes"][0]["recipe_id"] == legacy.id
    assert store.list_custom_recipes(OWNER["x-wx-openid"]) == []

    saved = client.post(IMPORT_NOTE, headers=OWNER, json={"text": NOTE, "add_to_menu_id": menu["id"]}).json()["recipe"]
    assert client.delete(f"{PRIVATE}/{saved['id']}", headers=OWNER).status_code == 200
    assert [dish["recipe_id"] for dish in client.get(menu_path, headers=OWNER).json()["dishes"]] == [legacy.id]


@pytest.mark.parametrize(("field", "value"), [
    ("pack_size", 1e-300), ("pack_size", 100_001), ("pack_size", float("inf")),
    ("pack_price", 0.009), ("pack_price", 1e308), ("pack_price", float("nan")),
])
def test_calibration_rejects_unsafe_pack_values(client: TestClient, field: str, value: float) -> None:
    response = client.post(PRICES, content=json.dumps({**TOMATO, field: value}), headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]


@pytest.mark.parametrize("value", [-0.01, 100_001, 1e308, float("inf"), float("nan")])
def test_checkin_rejects_unsafe_cost(client: TestClient, value: float) -> None:
    response = client.post(LOGS, content=json.dumps({"dish_names": ["晚饭"], "total_cost": value}), headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "total_cost"]


def test_calibration_and_cost_boundary_values_are_accepted(client: TestClient) -> None:
    for size, price in ((0.01, 10_000), (100_000, 0.01)):
        assert client.post(PRICES, json={**TOMATO, "pack_size": size, "pack_price": price}).status_code == 200
    for cost in (0, 100_000):
        assert client.post(LOGS, json={"dish_names": ["晚饭"], "total_cost": cost}).status_code == 200


def test_corrupt_historical_calibrations_are_excluded_and_trends_sanitized(client: TestClient) -> None:
    payload = {"recipe_ids": [TOMATO_EGG]}
    original = client.post(GROCERY, json=payload).json()
    invalid = client.post(PRICES, json=TOMATO).json()
    valid = client.post(PRICES, json={**TOMATO, "platform_id": "pupu"}).json()
    with closing(sqlite3.connect(app.state.store.db_path)) as conn, conn:
        conn.execute("UPDATE price_observations SET pack_size = ?, unit_price = ? WHERE id = ?", (1e-300, float("inf"), invalid["id"]))
        conn.execute(
            "UPDATE price_observations SET prev_pack_price = ?, min_pack_price = ?, max_pack_price = ? WHERE id = ?",
            (float("inf"), -1e300, 1e308, valid["id"]),
        )
    response = client.get(PRICES)
    assert response.status_code == 200
    row, = response.json()
    assert row["id"] == valid["id"]
    assert all(row[field] is None for field in ("prev_pack_price", "min_pack_price", "max_pack_price", "price_delta"))
    client.delete(f"{PRICES}/{valid['id']}")
    updated = client.post(GROCERY, json=payload)
    assert updated.status_code == 200
    assert updated.json()["wet_market_benchmark"] == original["wet_market_benchmark"]


def test_pricing_ignores_invalid_in_memory_calibration(client: TestClient) -> None:
    calibration = PriceObservation.model_validate(client.post(PRICES, json=TOMATO).json())
    recipe = next(recipe for recipe in engine.get_all_recipes() if recipe.id == TOMATO_EGG)
    tomato = next(ingredient for ingredient in recipe.ingredients if ingredient.ingredient_id == "tomato")
    overrides = {("general", "tomato"): calibration.model_copy(update={"pack_price": float("inf")})}
    assert resolve_ingredient_pricing(tomato, 250, overrides=overrides) == resolve_ingredient_pricing(tomato, 250)


def test_historical_bad_checkin_costs_are_excluded_from_savings(client: TestClient) -> None:
    assert client.post(LOGS, headers=OWNER, json={"dish_names": ["正常晚饭"], "total_cost": 12.5}).status_code == 200
    expected = client.get(REPORT, headers=OWNER).json()
    assert expected["weekly_meals"] == 1 and expected["weekly_spent"] == 12.5
    created_at = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(app.state.store.db_path)) as conn, conn:
        conn.executemany(
            "INSERT INTO cooking_logs (openid, payload, created_at) VALUES (?, ?, ?)",
            [(OWNER["x-wx-openid"], f'{{"dish_names":["异常"],"total_cost":{value}}}', created_at)
             for value in ("1e999", "1e308", "-1", "null", '"NaN"', "Infinity")],
        )
    response = client.get(REPORT, headers=OWNER)
    assert response.status_code == 200 and response.json() == expected
    summary = app.state.store.get_cooking_summary(OWNER["x-wx-openid"])
    assert summary.total_meals == 1 and summary.total_spent == 12.5


@pytest.mark.parametrize(("platform", "disabled"), [("pupu", []), ("dingdong", ["dingdong"])])
def test_ineligible_platform_calibration_does_not_change_grocery_summary(client: TestClient, platform: str, disabled: list[str]) -> None:
    payload = {"recipe_ids": [TOMATO_EGG], "city": "上海", "disabled_platforms": disabled}
    original = client.post(GROCERY, json=payload).json()
    assert client.post(PRICES, json={**TOMATO, "pack_price": 0.25, "platform_id": platform}).status_code == 200
    updated = client.post(GROCERY, json=payload).json()
    tomato = next(item for item in updated["items"] if item["ingredient_id"] == "tomato")
    assert tomato["platform_pack_prices"][platform] == 0.25
    assert tomato["price_source"] == "reference_estimate"
    assert updated["estimated_checkout_total"] == original["estimated_checkout_total"]
    assert updated["wet_market_benchmark"] == original["wet_market_benchmark"]

    assert client.post(PRICES, json=TOMATO).status_code == 200
    updated = client.post(GROCERY, json=payload).json()
    tomato = next(item for item in updated["items"] if item["ingredient_id"] == "tomato")
    assert tomato["price_source"] == "user_calibrated"


def test_fillers_use_checkout_with_membership_and_large_coupon(client: TestClient) -> None:
    def quote() -> dict:
        result = client.post(GROCERY, json={
            "recipe_ids": [TOMATO_EGG], "city": "上海", "member_platforms": ["qixian"], "platform_coupons": {"qixian": 50},
        })
        assert result.status_code == 200
        return next(item for item in result.json()["platform_quotes"] if item["platform_id"] == "qixian")

    tomato = {**TOMATO, "platform_id": "qixian", "pack_price": 28.5}
    assert client.post(PRICES, json=tomato).status_code == 200
    assert client.post(PRICES, json={
        "ingredient_name": "鸡蛋", "pack_size": 6, "pack_unit": "个", "pack_price": 8, "platform_id": "qixian",
    }).status_code == 200
    before = quote()
    assert before["estimated_checkout_payable_total"] == 2.01
    filler = before["smart_fillers"][0]
    assert filler["estimated_price"] > filler["fee_saved"]
    assert client.post(PRICES, json={**tomato, "pack_price": 28.5 + filler["estimated_price"]}).status_code == 200
    after = quote()
    assert after["estimated_checkout_payable_total"] == 0.01
    assert filler["net_extra_cost"] == pytest.approx(after["estimated_checkout_payable_total"] - before["estimated_checkout_payable_total"])


def test_grocery_share_report_describes_estimates_and_included_staples(client: TestClient) -> None:
    payload = {"recipe_ids": [TOMATO_EGG], "city": "上海"}
    included = client.post(GROCERY, json={**payload, "exclude_pantry_staples": False}).json()
    excluded = client.post(GROCERY, json={**payload, "exclude_pantry_staples": True}).json()
    staple_names = [item["name"] for item in included["items"] if item["is_pantry_staple"]]
    assert staple_names
    report = included["share_battle_report_text"]
    assert all(f"□ {name} " in report and f"□ {name} " not in excluded["share_battle_report_text"] for name in staple_names)
    assert "×0" not in report
    assert f"一站购预估结算 ¥{included['best_buy_strategy']['best_single_payable_total']:.2f}" in report
    assert f"比外卖预计省 ¥{included['takeout_comparison']['saved_vs_takeout']:.2f}" in report
    assert "实付" not in report and "立省" not in report


def test_july_seasonal_highlights_match_pepper_alias(client: TestClient) -> None:
    response = client.get("/api/v1/seasonal/highlights", params={"month": 7, "limit": 500})
    assert response.status_code == 200
    highlights = response.json()
    assert "青椒" in highlights["produce_names"]
    assert any(item["name"] == "虎皮青椒" and item["seasonal_tag"] for item in highlights["recommended_dishes"])


def test_atomic_same_size_and_mtime_seed_replacement_refreshes_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_path = tmp_path / "seed.json"
    replacement = tmp_path / "replacement.json"
    recipe = engine.get_all_recipes()[0].model_copy(update={"id": "same-stat-seed", "name": "旧配方"})
    seed_path.write_text(f"[{recipe.model_dump_json()}]", encoding="utf-8")
    monkeypatch.setattr(engine, "SEED_PATH", seed_path)
    assert engine.get_all_recipes()[0].name == "旧配方"

    original = seed_path.stat()
    replacement.write_text(seed_path.read_text(encoding="utf-8").replace("旧配方", "新配方"), encoding="utf-8")
    os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
    replacement.replace(seed_path)
    current = seed_path.stat()
    assert (current.st_size, current.st_mtime_ns) == (original.st_size, original.st_mtime_ns)
    assert engine.get_all_recipes()[0].name == "新配方"


def test_empty_private_recipe_is_rejected_and_legacy_empty_steps_are_ignored(client: TestClient) -> None:
    template = next(recipe for recipe in engine.get_all_recipes() if recipe.ready_to_cook is not None)
    legacy = template.model_copy(update={"id": "legacy-empty-steps", "name": "历史空步骤", "steps": [], "source_type": SourceType.PRIVATE})
    assert client.post(PRIVATE, headers=OWNER, json=legacy.model_dump(mode="json")).status_code == 422
    with pytest.raises(ValueError, match="至少需要一个"):
        app.state.store.save_custom_recipe(legacy, OWNER["x-wx-openid"])

    with closing(sqlite3.connect(app.state.store.db_path)) as conn, conn:
        conn.execute(
            "INSERT INTO custom_recipes (id, payload, created_at, owner_openid) VALUES (?, ?, ?, ?)",
            (legacy.id, legacy.model_dump_json(), datetime.now(timezone.utc).isoformat(), OWNER["x-wx-openid"]),
        )
    timeline = client.post(TIMELINE, headers=OWNER, json={
        "recipe_ids": [legacy.id, TOMATO_EGG], "ready_to_cook_recipe_ids": [legacy.id],
    }).json()
    assert timeline["dish_count"] == 1 and {node["recipe_id"] for node in timeline["nodes"]} == {TOMATO_EGG}
    assert client.get("/api/v1/recipes", headers=OWNER, params={"q": legacy.name, "max_minutes": 60}).json() == []

    imported = client.post(IMPORT_NOTE, headers=OWNER, json={"text": "番茄炒鸡蛋\n食材：番茄2个、鸡蛋3个"})
    assert imported.status_code == 200 and imported.json()["recipe"]["steps"]


def test_health_returns_503_on_store_read_failure(client: TestClient) -> None:
    assert client.get("/health", headers=OWNER).json()["openid"] == OWNER["x-wx-openid"]
    assert app.state.llm is None
    app.state.store.close()
    assert client.get("/health").status_code == 503


def test_health_returns_503_on_store_initialization_failure(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    invalid_db = tmp_path / "invalid.sqlite"
    invalid_db.write_bytes(b"invalid SQLite file")
    monkeypatch.setenv("DB_PATH", str(invalid_db))
    assert client.get("/health").status_code == 503
