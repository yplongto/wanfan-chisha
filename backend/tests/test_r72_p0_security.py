from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.llm import LLMOrchestrator, _PROVIDER_KEY_ENV
from app.main import app
from app.schemas import FridgeItemCreate, FridgeItemPatch, Recipe
from app.store import FridgeItemValidationError, Store


API = "/api/v1"
FRIDGE = f"{API}/fridge"
RECIPES = f"{API}/recipes"
PRIVATE = f"{RECIPES}/private"
PRIVATE_CATALOG = f"{RECIPES}?source_type=private&q=r72-"
MENUS = f"{API}/menus"
OWNER = {"X-Wx-Openid": "r72-owner"}
OTHER = {"X-Wx-Openid": "r72-other"}
IMAGE = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    db_path = tmp_path / "r72.sqlite"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    for name in (
        "WANFAN_REQUIRE_AUTH", "WANFAN_TRUSTED_GATEWAY_TOKEN", "WANFAN_GATEWAY_SECRET", "WANFAN_ADMIN_TOKEN",
        "LLM_API_KEY", "LLM_BASE_URL", "LLM_FAILOVER_CHAIN", "LLM_VISION_MODEL", "AMAP_WEB_SERVICE_KEY", "AMAP_API_KEY",
        *(key for keys in _PROVIDER_KEY_ENV.values() for key in keys),
    ):
        monkeypatch.delenv(name, raising=False)
    with closing(Store(db_path)) as store:
        monkeypatch.setitem(app.state._state, "store", store)
        monkeypatch.setitem(app.state._state, "llm", LLMOrchestrator(store=store))
        with TestClient(app) as test_client:
            yield test_client


def _recipe(recipe_id: str, *, duration: float = 2) -> dict:
    return {
        "id": recipe_id, "name": recipe_id, "cuisine": "家常菜", "category": "veg", "source_type": "private",
        "ingredients": [{"ingredient_id": "tomato", "name": "番茄", "category": "新鲜蔬菜", "amount": 1, "unit": "个"}],
        "steps": [{"step_no": 1, "phase": "active_fry", "instruction": "炒软番茄", "duration_minutes": duration}],
    }


def _insert_recipe(recipe_id: str, payload: str, owner: str) -> None:
    with closing(sqlite3.connect(app.state.store.db_path)) as db, db:
        db.execute(
            "INSERT INTO custom_recipes (id, payload, created_at, owner_openid) VALUES (?, ?, ?, ?)",
            (recipe_id, payload, "2025-01-01T00:00:00Z", owner),
        )


def test_cloudrun_requires_authentication() -> None:
    config = Path(__file__).resolve().parents[2] / "deploy" / "cloudrun.json"
    assert json.loads(config.read_text(encoding="utf-8"))["envParams"]["WANFAN_REQUIRE_AUTH"] == "true"


@pytest.mark.parametrize("env_name", ["WANFAN_TRUSTED_GATEWAY_TOKEN", "WANFAN_GATEWAY_SECRET"])
def test_production_only_trusts_openid_from_configured_gateway(client: TestClient, monkeypatch: pytest.MonkeyPatch, env_name: str) -> None:
    assert client.post(FRIDGE, headers=OWNER, json={"name": "番茄"}).status_code == 200
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.setenv(env_name, "r72-gateway-token")

    for headers in ({}, OWNER, {**OWNER, "X-Gateway-Token": "wrong"}, {"X-Gateway-Token": "r72-gateway-token"}):
        assert client.get(FRIDGE, headers=headers).status_code == 401
    trusted = client.get(FRIDGE, headers={**OWNER, "X-Gateway-Token": "r72-gateway-token"})
    assert trusted.status_code == 200 and [item["name"] for item in trusted.json()] == ["番茄"]


@pytest.mark.parametrize(("path", "payload", "status_field", "expected"), [
    (f"{API}/llm/config", {"provider_id": "qwen"}, "active_provider", "qwen"),
    (f"{API}/location/amap-config", {"api_key": "fixture-amap-key"}, "has_api_key", True),
])
def test_global_config_requires_admin(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, path: str, payload: dict, status_field: str, expected: str | bool,
) -> None:
    original = client.get(path).json()
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    for headers in ({}, OWNER):
        assert client.put(path, json=payload, headers=headers).status_code == 403

    monkeypatch.setenv("WANFAN_ADMIN_TOKEN", "r72-admin-token")
    for headers in (OWNER, {**OWNER, "X-Admin-Token": "wrong"}):
        assert client.put(path, json=payload, headers=headers).status_code == 403
    assert client.get(path).json() == original
    assert client.put(path, json=payload, headers={"X-Admin-Token": "r72-admin-token"}).status_code == 401
    response = client.put(path, json=payload, headers={**OWNER, "X-Admin-Token": "r72-admin-token"})
    assert response.status_code == 200 and response.json()[status_field] == expected
    assert client.get(path).json()[status_field] == expected

    monkeypatch.delenv("WANFAN_REQUIRE_AUTH")
    assert client.put(path, json=payload).status_code == 403
    assert client.put(path, json=payload, headers={"X-Admin-Token": "r72-admin-token"}).status_code == 200
    monkeypatch.delenv("WANFAN_ADMIN_TOKEN")
    assert client.put(path, json=payload).status_code == 200


def test_unowned_private_recipe_is_excluded_from_user_catalogs(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    legacy = _recipe("r72-unowned")
    _insert_recipe(legacy["id"], json.dumps(legacy), "")
    owned = _recipe("r72-owned")
    assert client.post(PRIVATE, headers=OWNER, json=owned).status_code == 200

    for headers, expected in ((OWNER, [owned["id"]]), (OTHER, [])):
        for path in (PRIVATE, PRIVATE_CATALOG):
            response = client.get(path, headers=headers)
            assert response.status_code == 200 and [recipe["id"] for recipe in response.json()] == expected
        assert client.get(f"{RECIPES}/{legacy['id']}", headers=headers).status_code == 404
    assert client.get(PRIVATE_CATALOG).json() == []


@pytest.mark.parametrize("amount", [float("inf"), float("-inf"), float("nan")], ids=["inf", "neg-inf", "nan"])
def test_nonfinite_amounts_and_durations_are_rejected(client: TestClient, amount: float) -> None:
    stock = client.post(FRIDGE, headers=OWNER, json={"name": "番茄", "amount": 2}).json()
    for method, path, payload, location in (
        ("POST", FRIDGE, {"name": "鸡蛋", "amount": amount}, ["amount"]),
        ("PATCH", f"{FRIDGE}/{stock['id']}", {"amount": amount}, ["amount"]),
        ("POST", PRIVATE, _recipe("r72-invalid-duration", duration=amount), ["steps", 0, "duration_minutes"]),
    ):
        response = client.request(method, path, headers={**OWNER, "Content-Type": "application/json"}, content=json.dumps(payload))
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", *location]
    assert client.get(FRIDGE, headers=OWNER).json() == [stock]
    assert client.get(PRIVATE, headers=OWNER).json() == []


def test_store_rejects_nonfinite_values_when_model_validation_is_bypassed(client: TestClient) -> None:
    store = app.state.store
    owner = OWNER["X-Wx-Openid"]
    item = FridgeItemCreate(name="番茄", amount=2)
    stock = store.upsert_fridge_item(owner, item)
    with pytest.raises(FridgeItemValidationError):
        store.upsert_fridge_item(owner, item.model_copy(update={"amount": float("inf")}))
    with pytest.raises(FridgeItemValidationError):
        store.patch_fridge_item(owner, stock.id, FridgeItemPatch.model_construct(amount=float("-inf")))
    assert store.list_fridge_items(owner) == [stock]

    recipe = Recipe.model_validate(_recipe("r72-nonfinite-store"))
    recipe.steps[0].duration_minutes = float("inf")
    with pytest.raises(ValidationError):
        store.save_custom_recipe(recipe, owner)
    assert store.list_custom_recipes(owner) == []


def test_bad_private_recipe_rows_do_not_hide_valid_recipes(client: TestClient) -> None:
    good = client.post(PRIVATE, headers=OWNER, json=_recipe("r72-valid")).json()
    owner = OWNER["X-Wx-Openid"]
    _insert_recipe("r72-bad-duration", json.dumps(_recipe("r72-bad-duration", duration=float("inf"))), owner)
    _insert_recipe("r72-bad-json", "{", owner)
    for path in (PRIVATE, PRIVATE_CATALOG):
        response = client.get(path, headers=OWNER)
        assert response.status_code == 200 and [recipe["id"] for recipe in response.json()] == [good["id"]]


@pytest.mark.parametrize("shared", [False, True], ids=["personal", "shared"])
@pytest.mark.parametrize(("failure", "image", "expected_calls"), [
    ("no-vision", IMAGE, 0),
    ("empty", None, 0),
    ("empty", "  ", 0),
    ("empty", "data:image/jpeg;base64,", 0),
    ("upstream-error", IMAGE, 1),
    ("timeout", IMAGE, 1),
])
def test_unrecognized_photo_never_writes_to_fridge(
    client: TestClient, failure: str, image: str | None, expected_calls: int, shared: bool,
) -> None:
    llm = app.state.llm
    llm.configure_pool("deepseek", api_key="fixture-text-key")
    if failure != "no-vision":
        llm.configure_pool("openai", api_key="fixture-vision-key")
    requests: list[httpx.Request] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout("fixture timeout", request=request)
        return httpx.Response(502)

    llm.http_transport = httpx.MockTransport(upstream)
    fridge = FRIDGE
    if shared:
        menu = client.post(MENUS, headers=OWNER, json={"title": "共享晚饭"}).json()
        fridge = f"{MENUS}/{menu['id']}/fridge"
    response = client.post(f"{fridge}/scan-image", headers=OWNER, json={"image_base64": image, "note": "番茄 3颗", "auto_save": True})
    assert response.status_code == 200
    result = response.json()
    assert result["dispatch_mode"] == "smart_fallback" and result["items"] == result["added"] == []
    assert "手动录入" in result["message"]
    assert client.get(fridge, headers=OWNER).json() == []
    assert len(requests) == expected_calls
    with closing(sqlite3.connect(app.state.store.db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM fridge_items").fetchone() == (0,)
