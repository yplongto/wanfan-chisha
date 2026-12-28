"""Targeted v3.2.0 regression & performance tests for engine, main, store, collab_rooms, and db_sync."""

from __future__ import annotations

import base64
import gzip
import io
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter

import httpx
import pytest
from anyio import CapacityLimiter, WouldBlock
from fastapi.testclient import TestClient

from app import collab_rooms, db_sync, dining_agent, engine, main, openai_agent
from app.schemas import (
    BlindBoxRequest,
    CookingLogCreate,
    DishCategory,
    FridgeItemCreate,
    GroceryListRequest,
    IngredientItem,
    MealPlanRequest,
    MenuCreateRequest,
    PriceObservationCreate,
    Recipe,
    SwapDishRequest,
)
from app.store import Store, _fridge_name_key


USER_A = "v320_owner"
USER_B = "v320_member"
PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
    b"\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "v320.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.delenv("WANFAN_REQUIRE_AUTH", raising=False)
    monkeypatch.delenv("CLOUDRUN_SNAPSHOT_GUARD", raising=False)
    monkeypatch.setattr(db_sync, "_sync", db_sync._DatabaseSync(db_sync._Config(None, False, "", "")))
    with closing(Store(db_path)) as store:
        monkeypatch.setitem(main.app.state._state, "store", store)
        monkeypatch.setitem(main.app.state._state, "llm", None)
        monkeypatch.setitem(main.app.state._state, "affiliate_price_adapter", None)
        with TestClient(main.app, headers={"x-wx-openid": USER_A}) as test_client:
            yield test_client


# ==================== 1. Recommendation Engine Accuracy & Safety ====================

def test_engine_spicy_exclusion_blocks_all_chili_and_spicy_tag_dishes() -> None:
    recipes = engine._seed_catalog()[1]
    by_name = {r.name: r for r in recipes}
    spicy_dishes = (
        "家常宫保鸡丁", "农家辣椒小炒肉", "干锅风味手撕包菜", "鲜香家常麻婆豆腐",
        "脆爽酸辣土豆丝", "快手鱼香肉丝", "酸汤金针菇肥牛", "家常剁椒蒸鱼块",
        "湘味擂辣椒皮蛋", "泡菜五花肉豆腐汤",
    )
    for keyword in ("辣", "辣椒", "不吃辣"):
        for dish_name in spicy_dishes:
            assert engine._is_excluded(by_name[dish_name], [keyword]), f"{keyword} missed {dish_name}"
        # Gentle non-spicy dishes (including black pepper / salt-pepper) must not be falsely excluded.
        assert not engine._is_excluded(by_name["国民番茄炒蛋"], [keyword])
        assert not engine._is_excluded(by_name["黑椒杏鲍菇牛肉粒"], [keyword])


def test_engine_exclusion_no_false_positives_for_pork_beef_onion_and_plant_names() -> None:
    recipes = engine._seed_catalog()[1]
    by_name = {r.name: r for r in recipes}

    # Beef tenderloin ("牛里脊/上脑") must NEVER be classified as pork.
    assert not engine._is_excluded(by_name["黑椒杏鲍菇牛肉粒"], ["猪肉"])
    assert engine._is_excluded(by_name["本帮红烧肉"], ["猪肉"])
    assert engine._is_excluded(by_name["快手鱼香肉丝"], ["猪肉"])

    # Cabbage ("牛心包菜") must NEVER be excluded by beef ("牛" / "牛肉").
    assert not engine._is_excluded(by_name["干锅风味手撕包菜"], ["牛"])
    assert not engine._is_excluded(by_name["干锅风味手撕包菜"], ["牛肉"])
    assert engine._is_excluded(by_name["番茄土豆炖牛腩"], ["牛"])

    # Onion ("洋葱") must NEVER false-positive on scallion ("小葱") dishes.
    assert not engine._is_excluded(by_name["本帮红烧肉"], ["洋葱"])
    assert not engine._is_excluded(by_name["国民番茄炒蛋"], ["洋葱"])
    assert not engine._is_excluded(by_name["广式清蒸鲈鱼"], ["洋葱"])
    onion_excluded = [r for r in recipes if engine._is_excluded(r, ["洋葱"])]
    assert all(any("洋葱" in ing.name for ing in r.ingredients) for r in onion_excluded)

    # Plant names with fish/abalone/crab/milk substrings stay safe under allergen groups
    # (while real oyster sauce in 干煸杏鲍菇 IS accurately excluded under 海鲜).
    assert not engine._is_excluded(by_name["快手鱼香肉丝"], ["海鲜"])
    assert engine._is_excluded(by_name["干煸杏鲍菇"], ["海鲜"])  # contains 蚝油
    king_oyster = Recipe.model_construct(
        name="椒盐杏鲍菇", category=DishCategory.VEG, flavor_tags=[],
        ingredients=[IngredientItem.model_construct(ingredient_id="king_oyster_mushroom", name="杏鲍菇", category="豆制品与菌菇")],
    )
    assert not engine._is_excluded(king_oyster, ["海鲜"])
    coconut = Recipe.model_construct(
        name="椰奶芋头", category=DishCategory.VEG, flavor_tags=[],
        ingredients=[IngredientItem.model_construct(ingredient_id="coconut_milk", name="椰奶", category="其他")],
    )
    assert not engine._is_excluded(coconut, ["牛奶"])


def test_engine_allergen_groups_eggs_dairy_nuts_compounds_and_all_veg() -> None:
    recipes = engine._seed_catalog()[1]
    by_name = {r.name: r for r in recipes}

    # Egg allergen blocks salted egg yolk, century egg, quail egg, and chicken egg.
    for kw in ("鸡蛋", "蛋", "蛋类"):
        for egg_dish in ("国民番茄炒蛋", "本帮红烧肉", "金沙咸蛋黄豆腐", "皮蛋瘦肉暖胃粥", "葱烧虎皮鹌鹑蛋"):
            assert engine._is_excluded(by_name[egg_dish], [kw]), f"{kw} leaked {egg_dish}"

    # Dairy allergen blocks butter; nut allergen blocks peanuts; retail aliases resolve (芫荽 <-> 香菜).
    assert engine._is_excluded(by_name["蒜香黄油煎口蘑"], ["奶制品"])
    assert engine._is_excluded(by_name["蒜香黄油煎口蘑"], ["牛奶"])
    assert engine._is_excluded(by_name["家常宫保鸡丁"], ["坚果"])
    assert engine._is_excluded(by_name["湘味小炒黄牛肉"], ["芫荽"])

    # Compound avoid terms expand cleanly.
    assert engine._is_excluded(by_name["本帮红烧肉"], ["葱姜蒜"])
    assert engine._is_excluded(by_name["广式清蒸鲈鱼"], ["鱼虾"])
    assert engine._is_excluded(by_name["番茄土豆炖牛腩"], ["牛羊"])

    # Full vegan exclusion blocks meat, seafood, egg, and dairy.
    with closing(Store(":memory:")) as store:
        plan = engine.generate_plan(MealPlanRequest(mode="weekly", days=5, servings=2, excluded_ingredients=["全素"]), store, USER_A)
        dishes = [dish for day in plan.days for dish in day.dishes]
        assert dishes
        for dish in dishes:
            assert dish.category != DishCategory.MEAT
            for ing in dish.ingredients:
                assert ing.category not in {"肉禽蛋", "水产海鲜"}, (dish.name, ing.name)
                assert not engine._DAIRY.search(ing.name), (dish.name, ing.name)


def test_engine_stock_key_matches_scallion_garlic_ginger_and_preserves_green_pepper_weight() -> None:
    for fridge_name, ing_name, ing_id in (
        ("大蒜", "大蒜子", "garlic"),
        ("蒜", "大蒜子", "garlic"),
        ("小葱", "小葱", "scallion"),
        ("香葱", "小葱", "scallion"),
        ("葱", "小葱", "scallion"),
        ("生姜", "生姜", "ginger"),
        ("姜", "生姜", "ginger"),
        ("青椒", "青尖椒", "green_pepper"),
        ("绿彩椒", "青尖椒", "green_pepper"),
    ):
        assert engine._stock_key(fridge_name) == engine._stock_key(ing_name, ing_id)
    # Green pepper must keep its canonical weight lookup in _STOCK_GRAMS_PER_PIECE.
    assert engine._stock_measure_cached(engine._stock_key("青椒"), "个") == ("g", 60)


def test_engine_dietary_goal_expands_to_hard_pool_and_detaches_returned_dishes() -> None:
    with closing(Store(":memory:")) as store:
        plan = engine.generate_plan(
            MealPlanRequest(servings=2, dietary_goal="low_carb", max_prep_complexity=1, max_cook_complexity=1),
            store,
            USER_A,
        )
        assert len(plan.days[0].dishes) == 3
        assert all("控糖低碳" in d.dietary_tags for d in plan.days[0].dishes)

        # Mutating returned dishes must never mutate cached catalog recipes.
        first = plan.days[0].dishes[0]
        first.flavor_tags.clear()
        first.steps.clear()
        first.ingredients.clear()
        catalog_recipe = next(r for r in engine._recipe_catalog(store) if r.id == first.recipe_id)
        assert catalog_recipe.steps and catalog_recipe.ingredients

        swapped = engine.swap_dish(
            SwapDishRequest(current_recipe_id=first.recipe_id, exclude_recipe_ids=[], servings=2),
            store,
            USER_A,
        )
        swapped.steps.clear()
        catalog_swapped = next(r for r in engine._recipe_catalog(store) if r.id == swapped.recipe_id)
        assert catalog_swapped.steps

        box = engine.draw_blind_box(BlindBoxRequest(theme="quick_15m", budget=50, servings=2, seed=0), store, USER_A)
        box.dishes[0].steps.clear()
        catalog_box = next(r for r in engine._recipe_catalog(store) if r.id == box.dishes[0].recipe_id)
        assert catalog_box.steps


# ==================== 2. FastAPI Concurrency Guards, Routes & Latency ====================

def test_vision_and_agent_admission_guards_are_isolated(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    class _FullLimiter:
        def acquire_nowait(self) -> None:
            raise WouldBlock

        def release(self) -> None:
            pass

    class _StaticRunVar:
        def __init__(self, value):
            self._value = value

        def get(self, default=None):
            return self._value

        def set(self, value):
            self._value = value

    async def ok_chat(**_kwargs):
        return {"engine": "openai_agent", "reply": "今晚吃番茄炒蛋", "actions": [], "meta": {}}

    monkeypatch.setattr(dining_agent, "run_agent_chat_async", ok_chat)
    monkeypatch.setattr(openai_agent, "remaining_budget_usd", lambda *_a, **_k: 9.5)

    # Saturated _VISION_ADMISSION -> local collab media gets 429, while text-only agent/chat STILL succeeds.
    with monkeypatch.context() as mp:
        mp.setattr(main, "_VISION_ADMISSION", _StaticRunVar(_FullLimiter()))
        media_resp = client.post("/api/v1/collab/media", json={"mime": "image/png", "data_base64": base64.b64encode(PNG_BYTES).decode()})
        assert media_resp.status_code == 429 and "识图" in media_resp.json()["detail"]

        chat_resp = client.post("/api/v1/agent/chat", json={"message": "今晚吃什么"})
        assert chat_resp.status_code == 200 and chat_resp.json()["reply"] == "今晚吃番茄炒蛋"

    # Saturated _AGENT_ADMISSION -> agent/chat gets 429 AI busy, while collab/media and /health STILL succeed.
    with monkeypatch.context() as mp:
        mp.setattr(main, "_AGENT_ADMISSION", _StaticRunVar(_FullLimiter()))
        chat_429 = client.post("/api/v1/agent/chat", json={"message": "今晚吃什么"})
        assert chat_429.status_code == 429 and "AI 请求繁忙" in chat_429.json()["detail"]
        assert client.get("/health").status_code == 200
        media_ok = client.post("/api/v1/collab/media", json={"mime": "image/png", "data_base64": base64.b64encode(PNG_BYTES).decode()})
        assert media_ok.status_code == 200 and media_ok.json()["media_id"].startswith("m_")


def test_savings_report_queries_only_recent_window_and_collab_room_is_compact(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = main.app.state.store
    # Insert an old cooking log (90 days ago) and a recent cooking log (today).
    old_ts = (datetime.now(timezone.utc) - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with store._menu_transaction():
        store._conn.execute(
            "INSERT INTO cooking_logs (openid, payload, created_at) VALUES (?, ?, ?)",
            (USER_A, '{"dish_names":["旧菜"],"recipe_ids":[],"servings":2,"total_cost":30,"total_calories":600,"rating":5}', old_ts),
        )
    store.add_cooking_log(USER_A, CookingLogCreate(dish_names=["国民番茄炒蛋"], servings=2, total_cost=12.0, total_calories=400, rating=5))

    seen_since: list[str | None] = []
    orig_list = store.list_cooking_logs

    def spy_list(openid: str = "default", limit: int = 50, *, since: str | None = None):
        seen_since.append(since)
        return orig_list(openid, limit, since=since)

    monkeypatch.setattr(store, "list_cooking_logs", spy_list)
    report = client.get("/api/v1/analytics/savings-report", params={"days": 7})
    assert report.status_code == 200
    assert seen_since and seen_since[-1] is not None
    assert report.json()["monthly_meals"] == 1 and report.json()["weekly_meals"] == 1

    # Compact JSON on collab/room preserves full compatibility.
    res = client.post("/api/v1/collab/room", json={"action": "listMenus"})
    assert res.status_code == 200 and res.json() == {"room": []}
    assert b": " not in res.content and b", " not in res.content


def test_large_catalog_menus_baskets_and_recipes_stay_fast(client: TestClient) -> None:
    store = main.app.state.store
    seed = engine.get_all_recipes()
    extra = 1000
    store.upsert_synced_recipes(
        (seed[i % len(seed)].model_copy(update={"id": f"perf320-{i:04d}"}), "bench", f"{i}.json") for i in range(extra)
    )
    menu = client.post("/api/v1/menus", json={"title": "大库测速", "recipe_ids": ["oss_hongshaorou", "oss_shousibaocai"]}).json()
    # Warm catalog
    assert client.get(f"/api/v1/menus/{menu['id']}").status_code == 200
    assert client.get("/api/v1/baskets").status_code == 200
    assert client.get("/api/v1/recipes", params={"sort_by": "high_protein", "limit": 20}).status_code == 200

    for path, params in (
        (f"/api/v1/menus/{menu['id']}", None),
        ("/api/v1/baskets", None),
        ("/api/v1/recipes", {"sort_by": "high_protein", "limit": 20}),
        ("/api/v1/data/status", None),
    ):
        t0 = perf_counter()
        resp = client.get(path, params=params)
        elapsed_ms = (perf_counter() - t0) * 1000
        assert resp.status_code == 200
        assert elapsed_ms < 250, f"{path} took {elapsed_ms:.1f} ms on 1250 recipes"


# ==================== 3. Store Persistence, Lock Avoidance & Bounded Caches ====================

def test_store_list_user_menus_read_only_fast_path_and_legacy_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with closing(Store(tmp_path / "menus.db")) as store:
        store.ensure_default_menu(USER_A, MenuCreateRequest(title="默认菜单"), {})
        tx_modes: list[bool] = []
        orig_tx = store._menu_transaction

        def spy_tx(*, write: bool = True, join_existing: bool = False, sync: bool = True):
            tx_modes.append(write)
            return orig_tx(write=write, join_existing=join_existing, sync=sync)

        monkeypatch.setattr(store, "_menu_transaction", spy_tx)
        menus = store.list_user_menus(USER_A)
        assert len(menus) == 1
        assert tx_modes == [False]  # Pure read-only transaction when no legacy rows exist!

        # Insert an unmigrated legacy fridge item (menu_id IS NULL) and verify upgrade path migrates it.
        tx_modes.clear()
        with store._lock, store._conn:
            store._conn.execute(
                """INSERT INTO fridge_items (openid, name, category, amount, unit, stored_at, shelf_life_days, updated_at, menu_id)
                   VALUES (?, '番茄', '蔬果生鲜', 2, '个', '2026-12-27', 7, '2026-12-27T00:00:00Z', NULL)""",
                (USER_A,),
            )
        menus = store.list_user_menus(USER_A)
        assert menus[0].fridge_item_count == 1
        assert tx_modes == [False, True]

        # Subsequent call returns to pure read-only path.
        tx_modes.clear()
        assert store.list_user_menus(USER_A)[0].fridge_item_count == 1
        assert tx_modes == [False]


def test_store_bounded_caches_and_single_tx_batch_price_calibration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sync_calls: list[str] = []
    monkeypatch.setattr("app.store.schedule_sync", lambda path: sync_calls.append(path))

    with closing(Store(tmp_path / "bounds.db")) as store:
        # 1. Bounded llm_cache & location_weather_cache cap at 500 rows.
        for i in range(525):
            store.set_llm_cache(f"k-{i}", {"i": i}, openid=USER_A)
            store.set_cached_location(f"loc-{i}", {"i": i})
        with store._lock:
            llm_count = store._conn.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
            loc_count = store._conn.execute("SELECT COUNT(*) FROM location_weather_cache").fetchone()[0]
        assert llm_count <= 500
        assert loc_count <= 500

        # 2. Batch price calibration commits in ONE transaction (1 schedule_sync) even with 5 items.
        sync_calls.clear()
        items = [
            PriceObservationCreate(ingredient_name=name, platform_id="dingdong", pack_size=500, pack_unit="g", pack_price=10.0)
            for name in ("番茄", "土豆", "包菜", "胡萝卜", "黄瓜")
        ]
        saved = store.upsert_price_observations_best_effort(USER_A, items)
        assert len(saved) == 5
        assert len(sync_calls) == 1


# ==================== 4. Collab Rooms Concurrency & Index ====================

def test_collab_rooms_idempotency_index_and_concurrent_media_uploads(tmp_path: Path) -> None:
    db_path = str(tmp_path / "collab_v320.db")
    res = collab_rooms.handle_collab_action(db_path, USER_A, {"action": "createMenu", "hostName": "甲"})
    assert "error" not in res

    with closing(sqlite3.connect(db_path)) as db:
        indexes = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert "idx_agent_applied_actions_created" in indexes

    # Concurrent non-chunked uploads should all succeed cleanly under BEGIN IMMEDIATE.
    b64 = base64.b64encode(PNG_BYTES).decode()

    def upload_one(idx: int):
        # Distinct trailing comment byte in PNG? Just vary ephemeral=True so each gets a unique mt_ ID.
        return collab_rooms.upload_collab_media(
            db_path, f"user_{idx}", {"mime": "image/png", "data_base64": b64, "ephemeral": True},
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(upload_one, range(12)))
    assert len({r["media_id"] for r in results}) == 12


# ==================== 5. DB Sync Streaming Digest & No-Op Skip ====================

def test_db_sync_streaming_handover_and_noop_upload_skip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "sync_v320.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE collab_rooms (code TEXT PRIMARY KEY)")
        db.execute("INSERT INTO collab_rooms VALUES ('ROOM1234')")

    initial_blob = db_sync._snapshot(db_path)
    config = db_sync._Config("env", True, "collab-state/test.db.gz", "https://unit.invalid")

    # 1. No-op upload skip when remote already has identical SHA-256 bytes.
    uploads: list[bytes] = []
    download_flags: list[bool] = []

    def mock_download(cfg: db_sync._Config):
        download_flags.append(cfg.digest_only)
        return db_sync._RemoteDigest(db_sync._digest(initial_blob))

    def mock_upload(cfg: db_sync._Config, data):
        with closing(data):
            uploads.append(data.read())

    monkeypatch.setattr(db_sync, "_download", mock_download)
    monkeypatch.setattr(db_sync, "_upload", mock_upload)
    monkeypatch.setattr(db_sync, "_DEBOUNCE_SECONDS", 0.0)

    sync = db_sync._DatabaseSync(config)
    assert sync.restore(db_path) is False
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is True
    assert uploads == []  # Skipped redundant COS upload because remote hash == blob hash!
    assert download_flags == [True]
    assert sync.status()["sync_count"] == 1
    assert db_sync._read_baseline(config, db_path) == db_sync._digest(initial_blob)

    # 2. Guarded upgrade check_handover streams digest_only=True instead of buffering full snapshot in RAM.
    monkeypatch.setenv("CLOUDRUN_SNAPSHOT_GUARD", "v320-upgrade")
    upgrade_db = tmp_path / "upgrade_v320.db"
    files = {config.cloud_path: initial_blob}
    seen_digest_only: list[tuple[str, bool]] = []

    def upgrade_download(cfg: db_sync._Config):
        seen_digest_only.append((cfg.cloud_path, cfg.digest_only))
        raw = files.get(cfg.cloud_path)
        if raw is None:
            return None
        return db_sync._RemoteDigest(db_sync._digest(raw)) if cfg.digest_only else raw

    def upgrade_upload(cfg: db_sync._Config, data):
        files[cfg.cloud_path] = data if isinstance(data, bytes) else data.read()

    monkeypatch.setattr(db_sync, "_download", upgrade_download)
    monkeypatch.setattr(db_sync, "_upload", upgrade_upload)

    up_sync = db_sync._DatabaseSync(config)
    assert up_sync.restore(upgrade_db) is True
    assert up_sync.check_handover() is True
    # Backup verification and handover check both used digest_only=True!
    assert any(path != config.cloud_path and digest_only for path, digest_only in seen_digest_only)
    assert seen_digest_only[-1] == (config.cloud_path, True)


# ==================== 6. Cross-Stack Telemetry, Conflict Codes & Immutability ====================

def test_agent_entry_uses_lightweight_remaining_budget_and_omits_when_unconfigured(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def ok_chat(**_kwargs):
        return {"engine": "openai_agent", "reply": "好的", "actions": [], "meta": {"model": "gpt-test"}}

    monkeypatch.setattr(dining_agent, "run_agent_chat_async", ok_chat)
    # _agent_entry must NEVER call heavy get_status / task_summaries.
    monkeypatch.setattr(openai_agent, "get_status", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("should not call get_status")))

    # Unconfigured OpenAI -> remaining_budget_usd returns None, meta omits remaining_usd.
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    r_unconf = client.post("/api/v1/agent/chat", json={"message": "你好"})
    assert r_unconf.status_code == 200
    assert "remaining_usd" not in r_unconf.json()["meta"]

    # Configured OpenAI -> single-query remaining_budget_usd attaches remaining_usd cleanly.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-budget")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "20.0")
    r_conf = client.post("/api/v1/agent/chat", json={"message": "你好"})
    assert r_conf.status_code == 200
    assert r_conf.json()["meta"]["remaining_usd"] == 20.0


def test_apply_action_exposes_structured_conflict_codes_and_engine_immutability(client: TestClient) -> None:
    created = client.post("/api/v1/collab/room", json={
        "action": "create", "hostName": "甲", "accountMenu": True, "dayMenus": {},
    }).json()["room"]
    code = created["code"]
    rev = created["revision"]

    # 1. PLAN_CONFLICT exposes structured code alongside HTTP 400 + string detail.
    ok_plan = client.post("/api/v1/agent/apply-action", json={
        "type": "replace_planned_dishes", "room_code": code, "action_id": "plan_first",
        "payload": {"date": "2026-12-27", "expectedRevision": rev, "dishes": [{"title": "番茄炒蛋"}]},
    })
    assert ok_plan.status_code == 200
    stale_plan = client.post("/api/v1/agent/apply-action", json={
        "type": "replace_planned_dishes", "room_code": code, "action_id": "plan_stale",
        "payload": {"date": "2026-12-27", "expectedRevision": rev, "dishes": [{"title": "清炒青菜"}]},
    })
    assert stale_plan.status_code == 400
    assert stale_plan.json()["code"] == "PLAN_CONFLICT"
    assert isinstance(stale_plan.json()["detail"], str)

    # 2. FRIDGE_CONFLICT exposes structured code.
    ok_fridge = client.post("/api/v1/agent/apply-action", json={
        "type": "update_fridge", "room_code": code, "fridge_scope": "room", "action_id": "fridge_1",
        "payload": {"added": [{"name": "番茄", "amount": 2, "unit": "个"}], "expectedRevision": 0},
    })
    assert ok_fridge.status_code == 200
    stale_fridge = client.post("/api/v1/agent/apply-action", json={
        "type": "update_fridge", "room_code": code, "fridge_scope": "room", "action_id": "fridge_stale",
        "payload": {"added": [{"name": "鸡蛋", "amount": 4, "unit": "个"}], "expectedRevision": 0},
    })
    assert stale_fridge.status_code == 400
    assert stale_fridge.json()["code"] == "FRIDGE_CONFLICT"

    # 3. ACTION_CONFLICT (both collab and local) exposes structured code.
    replay_mismatch = client.post("/api/v1/agent/apply-action", json={
        "type": "update_fridge", "room_code": code, "fridge_scope": "room", "action_id": "fridge_1",
        "payload": {"added": [{"name": "豆腐", "amount": 1, "unit": "盒"}]},
    })
    assert replay_mismatch.status_code == 400
    assert replay_mismatch.json()["code"] == "ACTION_CONFLICT"

    local_1 = client.post("/api/v1/agent/apply-action", json={
        "type": "add_dishes", "action_id": "local_dup",
        "payload": {"date": "2026-12-27", "dishes": [{"title": "番茄炒蛋"}]},
    })
    assert local_1.status_code == 200
    local_conflict = client.post("/api/v1/agent/apply-action", json={
        "type": "add_dishes", "action_id": "local_dup",
        "payload": {"date": "2026-12-27", "dishes": [{"title": "不同菜名"}]},
    })
    assert local_conflict.status_code == 400
    assert local_conflict.json()["code"] == "ACTION_CONFLICT"

    # 4. Public scale_recipe & rate_recipe detach mutable fields from cached catalog & _SCORE_CACHE.
    cached_recipe = engine._seed_catalog()[1][0]
    orig_steps = len(cached_recipe.steps)
    orig_tags = list(cached_recipe.flavor_tags)
    scaled = engine.scale_recipe(cached_recipe, 2)
    scaled.steps.clear()
    scaled.flavor_tags.clear()
    assert len(cached_recipe.steps) == orig_steps and cached_recipe.flavor_tags == orig_tags

    rated1 = engine.rate_recipe(cached_recipe)
    rated1.social_ratings.clear()
    rated1.dietary_tags.clear()
    rated2 = engine.rate_recipe(cached_recipe)
    assert len(rated2.social_ratings) >= 3

    # 5. Plant whitelist parity: 海鲜菇 / 鸡毛菜 / 鱼腥草 must not false-positive on seafood/chicken/vegan exclusions.
    for name, avoids in (
        ("海鲜菇", ["海鲜"]),
        ("海鲜菇", ["全素"]),
        ("鸡毛菜", ["鸡肉"]),
        ("鸡毛菜", ["全素"]),
        ("鱼腥草", ["海鲜"]),
    ):
        veg_recipe = Recipe.model_construct(
            name=f"清炒{name}", category=DishCategory.VEG, flavor_tags=[],
            ingredients=[IngredientItem.model_construct(ingredient_id="test_veg", name=name, category="新鲜蔬菜")],
        )
        assert not engine._is_excluded(veg_recipe, avoids), (name, avoids)


@pytest.mark.parametrize(("avoid", "foods"), [
    ("大豆", "生抽 老抽 酱油 豉油 豆奶 素鸡 素鸭 素肉 大豆蛋白"),
    ("黄豆", "生抽 老抽 酱油 豉油 豆奶 素鸡 素鸭 素肉"),
    ("蘑菇", "杏鲍菇 海鲜菇 蟹味菇 鸡腿菇 口蘑"),
    ("海鲜", "蛏 蛏子 海带 紫菜 瑶柱"),
    ("全素", "奶粉 黄油 奶油 奶酪 骨汤 瑶柱 蚝油"),
    ("鸡毛菜", "鸡毛菜"), ("鱼腥草", "鱼腥草"), ("豆奶", "豆奶"),
])
def test_shared_allergen_coverage_and_plant_mask_scope(avoid, foods):
    terms = openai_agent.expand_avoid_terms([avoid])
    for food in foods.split():
        name = "鲜" + food + "配料"
        recipe = Recipe.model_construct(name="汤", category=DishCategory.VEG, ingredients=[
            IngredientItem.model_construct(name=name, category="新鲜蔬菜", ingredient_id="test"),
        ])
        dish = {"title": "汤", "ingredients": [{"name": name}]}
        assert engine._is_excluded(recipe, [avoid]), (avoid, name)
        assert openai_agent._dish_violates_avoids(dish, terms, all_veg=avoid == "全素"), (avoid, name)
        if food in {"素鸡", "素鸭", "素肉", "豆奶", "杏鲍菇", "海鲜菇", "蟹味菇", "鸡腿菇", "鸡毛菜", "鱼腥草"}:
            assert not engine._is_excluded(recipe, ["海鲜", "牛奶", "全素"])
            assert not openai_agent._dish_violates_avoids(
                dish, openai_agent.expand_avoid_terms(["海鲜", "牛奶"]), all_veg=True,
            )


def test_fridge_authorization_uses_room_even_with_stale_membership_and_revision(tmp_path):
    path = str(tmp_path / "permissions.db")

    def owner(action, **fields):
        return collab_rooms.handle_collab_action(path, USER_A, {"action": action, **fields})["room"]

    code = owner("create", hostName="甲", name="共享菜单")["code"]

    def guest(action, **fields):
        return collab_rooms.handle_collab_action(path, USER_B, {"action": action, "code": code, **fields})

    guest("join", name="乙")
    update = dict(db_path=path, openid=USER_B, room_code=code, action_type="update_fridge", action_id="act_replay",
                  payload={"added": [{"name": "苹果", "storedDate": "2026-12-25"}]})
    assert dining_agent.apply_agent_action(**update)["ok"]
    assert dining_agent.apply_agent_action(**update)["idempotent_replay"]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE collab_rooms SET payload = json_set(payload, '$.members[1].canEdit', json('false'))")
    assert guest("getFridge")["room"]["revision"] == 1
    with pytest.raises(ValueError, match="查看权限"):
        dining_agent.apply_agent_action(**update)
    assert guest("updateFridge", removed_names=["苹果"])["code"] == "ROOM_FORBIDDEN"
    assert guest("changeFridge", removed="苹果")["code"] == "ROOM_FORBIDDEN"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE collab_rooms SET payload = json_remove(payload, '$.members[1]')")
        assert db.execute("SELECT count(*) FROM collab_room_members WHERE can_edit=1").fetchone() == (2,)
    for args in ({}, {"knownRevision": 1}, {"sinceRevision": 1}):
        assert guest("getFridge", **args)["code"] == "ROOM_FORBIDDEN"
    assert guest("updateFridge", removed_names=["苹果"])["code"] == "ROOM_FORBIDDEN"
    assert owner("getFridge", code=code)["items"][0]["name"] == "苹果"


def test_shared_pantry_categories_survive_update_and_do_not_trigger_review(tmp_path):
    path = str(tmp_path / "categories.db")
    code = collab_rooms.handle_collab_action(path, USER_A, {"action": "create", "hostName": "甲"})["room"]["code"]
    items = [{"name": name, "category": category, "storedDate": "2026-12-20"}
             for name, category in (("大米", "粮油"), ("食盐", "调味品"), ("面粉", "粮油干货"), ("生菜", "蔬菜"))]
    room = collab_rooms.handle_collab_action(path, USER_A, {"action": "updateFridge", "code": code, "added": items})["room"]
    assert [item["category"] for item in room["items"]] == [item["category"] for item in items]
    collab_rooms.handle_collab_action(path, USER_A, {
        "action": "changeFridge", "code": code, "added": [{"name": "大米", "storedDate": "2026-12-20", "amount": 5}],
    })
    context = dining_agent.load_agent_context(path, USER_A, room_code=code, target_date="2026-12-27")
    assert {item["name"] for item in context["fridge"]} == {"大米", "食盐", "面粉"}
    assert [item["name"] for item in context["fridge_review"]] == ["生菜"]


def test_automatic_consumption_prefers_exact_name_then_strict_alias_over_broad_match(tmp_path):
    with closing(Store(tmp_path / "pepper.db")) as store:
        for name, days in (("绿彩椒", 1), ("青尖椒", 6), ("番茄", 6), ("西红柿", 1)):
            store.upsert_fridge_item(USER_A, FridgeItemCreate(name=name, amount=3, unit="个", shelf_life_days=days))
        store.consume_fridge_ingredients(USER_A, [("青尖椒", 2, "个"), ("番茄", 1, "个")])
        assert {i.name: i.amount for i in store.list_fridge_items(USER_A)} == {
            "绿彩椒": 3, "青尖椒": 1, "番茄": 2, "西红柿": 3,
        }
        store.consume_fridge_ingredients(USER_A, [("番茄", 3, "个")])
        assert {i.name: i.amount for i in store.list_fridge_items(USER_A)}["西红柿"] == 2
        store.consume_fridge_ingredients(USER_A, [("青尖椒", 2, "个")])
        assert {i.name: i.amount for i in store.list_fridge_items(USER_A)}["绿彩椒"] == 3


def test_oversized_food_inputs_bypass_caches_without_truncating_avoidance():
    long_name = "菜" * 129
    long_list = tuple(str(i) for i in range(48)) + ("花生",)
    for func, args in (
        (_fridge_name_key, (long_name,)), (engine._canonical_key, ("菜", long_name)),
        (engine._stock_key, (long_name,)), (engine._ingredient_food_forms, (long_name,)),
        (engine._stock_measure_cached, ("菜", long_name)), (engine._unit_info_cached, (long_name,)),
        (engine._protein_cached, (long_name, None, "蔬果")), (engine._compile_exclusions, (long_list,)),
        (engine._compile_exclusions, ((long_name,),)),
    ):
        before = func.cache_info()
        func(*args)
        assert func.cache_info() == before, func.__name__
    assert "花生" in engine._compile_exclusions(long_list)[1]
    for value in (("菜" * 128,), tuple(str(i) for i in range(48))):
        engine._compile_exclusions(value)
        before = engine._compile_exclusions.cache_info().hits
        engine._compile_exclusions(value)
        assert engine._compile_exclusions.cache_info().hits == before + 1


@pytest.mark.parametrize("bad", [{"excluded_ingredients": ["菜"] * 49}, {"excluded_ingredients": ["菜" * 129]},
                                 {"pantry_ingredients": ["菜" * 129]}, {"pantry_ingredients": ["菜"] * 257}])
def test_food_length_guards_at_api_boundaries(client, bad):
    assert client.post("/api/v1/plans/generate", json=bad).status_code == 422
    assert client.post("/api/v1/plans/swap", json={"current_recipe_id": "x", **bad}).status_code == 422
    assert client.put("/api/v1/preferences", json=bad).status_code == 422
    assert client.get("/api/v1/preferences").json()["excluded_ingredients"] == []


def test_list_recipes_owns_nested_mutable_fields(monkeypatch):
    source = next(r for r in engine._seed_catalog()[1] if r.ready_to_cook and r.ingredients and r.steps)
    initial = source.model_dump()
    monkeypatch.setattr(main, "get_runtime", lambda request: (None, None, USER_A))
    monkeypatch.setattr(main, "_recipe_catalog", lambda store: (source,))

    def read():
        return main.list_recipes(None, limit=1, offset=0, max_minutes=None, max_cost=None, sort_by="default",
                                 dietary_goal=None, recommend_source=None)[0]

    returned = read()
    returned.name = "修改"
    returned.flavor_tags.append("修改")
    returned.ingredients[0].substitutes.append("修改")
    returned.ingredients[0].name = "修改"
    returned.steps[0].instruction = "修改"
    returned.ready_to_cook.platforms.clear()
    returned.social_ratings[0].score = 0
    returned.dietary_tags.append("修改")
    assert source.model_dump() == initial == read().model_dump()


@pytest.mark.parametrize("early_write", [False, True])
def test_legacy_gzip_mtime_without_baseline_streams_and_allows_later_writes(tmp_path, monkeypatch, early_write):
    path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE stock(name TEXT)")
        db.execute("INSERT INTO stock VALUES ('米')")
    raw = gzip.decompress(db_sync._snapshot(path))
    remote = [gzip.compress(raw, compresslevel=6, mtime=123456789)]
    config = db_sync._Config("env", True, "legacy.db.gz", "https://unit.invalid")
    uploads = []
    read_chunks = []

    def respond(req):
        if req.url.path.endswith("/uploadfile"):
            return httpx.Response(200, json={"file_id": "file"})
        if req.url.path.endswith("/batchdownloadfile"):
            return httpx.Response(200, json={"file_list": [{"status": 0, "download_url": "https://unit.invalid/file"}]})

        def chunks():
            for pos in range(0, len(remote[0]), 17):
                read_chunks.append(pos)
                yield remote[0][pos:pos + 17]

        return httpx.Response(200, content=chunks())

    def upload(cfg, data):
        with closing(data):
            remote[0] = data.read()
            uploads.append(remote[0])

    monkeypatch.setattr(db_sync.httpx, "HTTPTransport", lambda: httpx.MockTransport(respond))
    monkeypatch.setattr(db_sync, "_upload", upload)
    monkeypatch.setattr(gzip, "decompress", lambda *args: pytest.fail("must stream gzip"))
    sync = db_sync._DatabaseSync(config)
    assert not sync.restore(path)

    def edit():
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("INSERT INTO stock VALUES ('盐')")

    if early_write:
        edit()
    sync.schedule(path)
    assert sync.flush(timeout=3) and len(read_chunks) > 2
    assert len(uploads) == int(early_write)
    assert db_sync._read_baseline(config, path) == db_sync._digest(remote[0])
    sync.schedule(path)
    assert sync.flush(timeout=3) and len(uploads) == int(early_write)
    edit()
    sync.schedule(path)
    assert sync.flush(timeout=3) and len(uploads) == int(early_write) + 1
    assert db_sync._read_baseline(config, path) == db_sync._digest(remote[0])


@pytest.mark.parametrize("change", ["different", "corrupt", "race"])
def test_unknown_gzip_generation_still_blocks_upload(tmp_path, monkeypatch, change):
    path = tmp_path / "unknown.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE stock(name TEXT)")
        db.execute("INSERT INTO stock VALUES ('米')")
    raw = gzip.decompress(db_sync._snapshot(path))
    other = b"corrupt" if change == "corrupt" else gzip.compress(raw + b"different")
    config = db_sync._Config("env", True, "remote.db.gz", "https://unit.invalid")
    copy = io.BytesIO(gzip.compress(raw) if change == "race" else other)
    monkeypatch.setattr(db_sync, "_download", lambda cfg: db_sync._RemoteDigest(db_sync._digest(other)) if cfg.digest_only else copy)
    uploads = []
    monkeypatch.setattr(db_sync, "_upload", lambda *args: uploads.append(True))
    sync = db_sync._DatabaseSync(config)
    sync.restore(path)
    sync.schedule(path)
    assert not sync.flush(timeout=3) and sync.status()["restore_state"] == "blocked"
    assert not uploads and copy.closed and db_sync._read_baseline(config, path) is None


def test_lifespan_shares_bounded_shutdown_deadline(monkeypatch):
    from types import SimpleNamespace

    clock = iter([100.0, 103.25])
    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    monkeypatch.setattr(main, "_load_store", lambda app: None)
    monkeypatch.setattr(main, "guarded_upgrade", lambda: False)
    order = []
    monkeypatch.setattr(openai_agent, "wait_for_bg_releases", lambda timeout: order.append(("drain", timeout)) or True)
    monkeypatch.setattr(main, "flush_sync", lambda timeout: order.append(("flush", timeout)) or True)
    with TestClient(main.app):
        pass
    assert order == [("drain", 3.0), ("flush", db_sync.SHUTDOWN_TIMEOUT - 3.25)]
    assert 3.25 < db_sync.SHUTDOWN_TIMEOUT < 10
