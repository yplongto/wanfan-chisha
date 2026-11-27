from __future__ import annotations

import json
import math
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.engine import SCENE_PRESETS, get_all_recipes, scale_recipe
from app.main import app
from app.schemas import StepPhase
from app.store import Store


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_wanfan_v1.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    for env_k in ("LLM_API_KEY", "AGY_POOL_API_KEY", "CODEX_POOL_API_KEY", "DEEPSEEK_API_KEY", "LLM_FAILOVER_CHAIN"):
        monkeypatch.delenv(env_k, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")

    # Reset app singleton state cleanly for each test
    if app.state.store is not None:
        app.state.store.close()
    app.state.store = Store(db_file)
    from app.llm import LLMOrchestrator

    app.state.llm = LLMOrchestrator(store=app.state.store)
    app.state.total_requests = 0
    app.state.error_requests = 0
    app.state.total_latency_ms = 0.0
    return TestClient(app)


def test_nonlinear_scaling_and_6p_wok_warning(tmp_path: Path) -> None:
    store = Store(tmp_path / "scale.db")
    recipes = {r.id: r for r in get_all_recipes(store)}
    hongshaorou = recipes["oss_hongshaorou"]

    dish_2p = scale_recipe(hongshaorou, servings=2)
    dish_6p = scale_recipe(hongshaorou, servings=6)

    assert dish_2p.wok_warning is None
    assert dish_6p.wok_warning is not None
    assert "6" in dish_6p.wok_warning and "分两锅" in dish_6p.wok_warning

    ing_6p = {i.ingredient_id: i for i in dish_6p.ingredients}
    # Linear (r=3 -> 3**0.92): sublinear vs 3x
    assert ing_6p["pork_belly"].scaled_amount == round(350 * (3.0 ** 0.92), 1)
    assert ing_6p["pork_belly"].scaled_amount < 350 * 3
    # Step (r=3 > 2.5 -> 2.5x)
    assert ing_6p["scallion"].scaled_amount == round(15 * 2.5, 1)
    # Log (r=3 -> 1 + 0.65 * ln(3))
    assert ing_6p["rock_sugar"].scaled_amount == round(22 * (1.0 + 0.65 * math.log(3.0)), 1)
    assert ing_6p["rock_sugar"].scaled_amount < 22 * 2
    # Calories scale cleanly with servings
    assert dish_6p.total_calories == hongshaorou.calories_per_base_serving * 6
    store.close()


def test_all_5_presets_and_strict_lunchbox_filtering(client: TestClient) -> None:
    res = client.get("/api/v1/presets")
    assert res.status_code == 200
    presets = res.json()
    preset_ids = [p["id"] for p in presets]
    assert preset_ids == [
        "quick_workday",
        "couple_dinner",
        "lunchbox",
        "light_fit",
        "clear_fridge",
    ]
    assert len(SCENE_PRESETS) == 5

    forbidden_lunchbox_ids = {"oss_suanrongshengcai", "oss_qingzhengluyu", "oss_suanrongfensixia", "oss_zicaidanhuatang"}

    for pid in preset_ids:
        plan_res = client.post("/api/v1/plans/generate", json={"preset_id": pid})
        assert plan_res.status_code == 200
        plan = plan_res.json()
        assert plan["applied_preset"] == pid
        assert len(plan["days"]) == 1
        assert len(plan["days"][0]["dishes"]) >= 2

        if pid == "lunchbox":
            for dish in plan["days"][0]["dishes"]:
                assert dish["lunchbox_friendly"] is True
                assert dish["recipe_id"] not in forbidden_lunchbox_ids

    # Multi-day weekly lunchbox plan & dish swap must also strictly exclude non-lunchbox dishes
    weekly_res = client.post(
        "/api/v1/plans/generate",
        json={"mode": "weekly", "days": 5, "servings": 2, "lunchbox_only": True},
    )
    assert weekly_res.status_code == 200
    weekly = weekly_res.json()
    assert len(weekly["days"]) == 5
    for day in weekly["days"]:
        for dish in day["dishes"]:
            assert dish["lunchbox_friendly"] is True
            assert dish["recipe_id"] not in forbidden_lunchbox_ids

    swap_res = client.post(
        "/api/v1/plans/swap",
        json={
            "current_recipe_id": "oss_shousibaocai",
            "target_category": "veg",
            "lunchbox_only": True,
            "servings": 2,
        },
    )
    assert swap_res.status_code == 200
    swapped = swap_res.json()
    assert swapped["lunchbox_friendly"] is True
    assert swapped["recipe_id"] not in forbidden_lunchbox_ids


def test_fridge_boost_and_grocery_payable_reduction(client: TestClient) -> None:
    plan_res = client.post(
        "/api/v1/plans/generate",
        json={
            "servings": 2,
            "pantry_ingredients": ["番茄", "嫩豆腐"],
        },
    )
    assert plan_res.status_code == 200
    day = plan_res.json()["days"][0]
    chosen_ids = {d["recipe_id"] for d in day["dishes"]}
    assert chosen_ids & {"oss_fanqiedoufujuntang", "oss_fanqiechaodan", "oss_mapodoufu"}
    assert len(day["fridge_hits"]) >= 1

    target_recipes = ["oss_fanqiechaodan", "oss_mapodoufu"]
    g_no_fridge = client.post(
        "/api/v1/grocery",
        json={"recipe_ids": target_recipes, "servings": 2, "pantry_ingredients": []},
    ).json()
    g_with_fridge = client.post(
        "/api/v1/grocery",
        json={"recipe_ids": target_recipes, "servings": 2, "pantry_ingredients": ["番茄", "嫩豆腐"]},
    ).json()

    assert g_no_fridge["saved_by_fridge_amount"] == 0.0
    assert g_with_fridge["saved_by_fridge_amount"] > 0.0
    assert g_with_fridge["estimated_ingredients_total"] < g_no_fridge["estimated_ingredients_total"]

    quotes_before = {q["platform_id"]: q for q in g_no_fridge["platform_quotes"]}
    quotes_after = {q["platform_id"]: q for q in g_with_fridge["platform_quotes"]}
    assert set(quotes_after.keys()) == {"xiaoxiang", "dingdong", "hema"}
    for pid in ("xiaoxiang", "dingdong", "hema"):
        assert quotes_after[pid]["estimated_payable_total"] < quotes_before[pid]["estimated_payable_total"]


def test_timeline_parallel_orchestration_and_ordering(client: TestClient) -> None:
    tl_res = client.post(
        "/api/v1/timeline",
        json={
            "recipe_ids": ["priv_yumipaigutang", "oss_gongbaojiding", "oss_shousibaocai"],
            "servings": 2,
        },
    )
    assert tl_res.status_code == 200
    tl = tl_res.json()
    assert tl["saved_minutes"] > 0
    assert tl["orchestrated_total_minutes"] < tl["serial_total_minutes"]

    nodes = tl["nodes"]
    # 1. Marinate first (宫保鸡丁 step 1 is_marinate=True -> 提前腌泡)
    assert nodes[0]["phase_label"] == "提前腌泡"
    assert nodes[0]["recipe_id"] == "oss_gongbaojiding"
    # 2. Parallel cook soup next (玉米排骨汤 parallel_cook)
    assert nodes[1]["phase"] == StepPhase.PARALLEL_COOK.value
    assert nodes[1]["recipe_id"] == "priv_yumipaigutang"
    # 3. Veg active_fry comes strictly before Meat active_fry
    fry_nodes = [n for n in nodes if n["phase"] == StepPhase.ACTIVE_FRY.value]
    veg_idx = next(i for i, n in enumerate(fry_nodes) if n["recipe_id"] == "oss_shousibaocai")
    meat_idx = next(i for i, n in enumerate(fry_nodes) if n["recipe_id"] == "oss_gongbaojiding")
    assert veg_idx < meat_idx

    # Ready-to-cook option reduces total time further
    tl_rtc = client.post(
        "/api/v1/timeline",
        json={
            "recipe_ids": ["priv_yumipaigutang", "oss_gongbaojiding", "oss_shousibaocai"],
            "ready_to_cook_recipe_ids": ["priv_yumipaigutang"],
            "servings": 2,
        },
    ).json()
    assert tl_rtc["orchestrated_total_minutes"] < tl["orchestrated_total_minutes"]


def test_preferences_cooking_logs_and_takeout_savings(client: TestClient) -> None:
    headers = {"x-wx-openid": "wx_user_alpha"}

    put_pref = client.put(
        "/api/v1/preferences",
        headers=headers,
        json={
            "default_servings": 3,
            "meat_ratio": 0.6,
            "max_complexity": 2,
            "budget_per_meal": 75.0,
            "excluded_ingredients": ["香菜"],
            "liked_recipe_ids": ["priv_kelejichi"],
            "pantry_ingredients": ["鸡中翅"],
            "city_factor": 1.18,
            "city_name": "上海生活圈",
        },
    )
    assert put_pref.status_code == 200
    assert put_pref.headers["X-User-OpenID-Mode"] == "cloudrun"

    got_pref = client.get("/api/v1/preferences", headers=headers).json()
    assert got_pref["default_servings"] == 3
    assert got_pref["pantry_ingredients"] == ["鸡中翅"]

    # Meal 1: servings=2, total_cost=20 -> takeout=max(42, 56)=56 -> saved=36.0
    # Meal 2: servings=2, total_cost=40 -> takeout=max(84, 56)=84 -> saved=44.0
    client.post(
        "/api/v1/logs",
        headers=headers,
        json={
            "servings": 2,
            "dish_names": ["国民番茄炒蛋", "干锅风味手撕包菜"],
            "recipe_ids": ["oss_fanqiechaodan", "oss_shousibaocai"],
            "total_cost": 20.0,
            "total_calories": 770,
            "rating": 5,
            "note": "清爽快手",
        },
    )
    client.post(
        "/api/v1/logs",
        headers=headers,
        json={
            "servings": 2,
            "dish_names": ["本帮红烧肉", "蒜蓉蚝油白灼生菜"],
            "recipe_ids": ["oss_hongshaorou", "oss_suanrongshengcai"],
            "total_cost": 40.0,
            "total_calories": 1310,
            "rating": 5,
            "note": "周末解馋",
        },
    )

    summary = client.get("/api/v1/logs", headers=headers).json()
    assert summary["total_meals"] == 2
    assert summary["total_spent"] == 60.0
    assert summary["estimated_takeout_saved"] == 80.0
    assert summary["avg_calories_per_meal"] == 1040

    # Verify location calibration, health, root, and metrics endpoints
    loc = client.get("/api/v1/location/factor?lat=31.23&lng=121.47").json()
    assert loc["city_factor"] == 1.18
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/").status_code == 200
    metrics = client.get("/api/v1/metrics").json()
    assert metrics["cooking_logs_count"] == 2
    assert metrics["recipe_count"] >= 16


def test_real_http_llm_dispatch_and_cache_hit(client: TestClient) -> None:
    captured_requests: list[httpx.Request] = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["Authorization"] == "Bearer sk-live-unit-test"
        req_body = json.loads(request.content.decode("utf-8"))
        assert req_body["model"] == "qwen-plus"
        assert req_body["response_format"] == {"type": "json_object"}
        user_text = req_body["messages"][1]["content"]

        if "问题：" in user_text:
            llm_json = {
                "answer": "加入去皮土豆块同炖10分钟可高效吸收多余盐分。",
                "quick_tips": ["加土豆吸盐", "少许冰糖柔和咸味"],
            }
        else:
            llm_json = {
                "servings": 3,
                "days": 1,
                "mode": "daily",
                "meat_ratio": 0.5,
                "max_prep_complexity": 2,
                "max_cook_complexity": 2,
                "budget_per_meal": 55,
                "lunchbox_only": False,
                "pantry_ingredients": ["番茄", "鸡蛋"],
                "preferred_flavors": ["暖胃", "下饭"],
                "excluded_ingredients": [],
                "chef_message": "通义主厨为您定制三口之家番茄暖胃餐！",
            }

        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-mock-001",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(llm_json, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200},
            },
        )

    app.state.llm.http_transport = httpx.MockTransport(mock_handler)

    cfg_res = client.put(
        "/api/v1/llm/config",
        json={"provider_id": "qwen", "api_key": "sk-live-unit-test"},
    )
    assert cfg_res.status_code == 200
    cfg = cfg_res.json()
    assert cfg["active_provider"] == "qwen"
    assert cfg["fast_model"] == "qwen-plus"
    assert cfg["has_api_key"] is True
    assert cfg["dispatch_mode"] == "live_llm"
    assert len(cfg["available_providers"]) == 9
    assert cfg["available_providers"][0]["provider_id"] == "agy_pool"
    assert cfg["available_providers"][1]["provider_id"] == "codex_pool"

    # 1st call -> real HTTP /chat/completions via MockTransport
    r1 = client.post("/api/v1/ai/inspire", json={"prompt": "三口之家晚饭想吃番茄鸡蛋暖胃菜"}).json()
    assert r1["dispatch_mode"] == "live_llm"
    assert r1["parsed_request"]["servings"] == 3
    assert r1["chef_message"] == "通义主厨为您定制三口之家番茄暖胃餐！"
    assert len(captured_requests) == 1

    # 2nd identical call -> SQLite llm_cache hit without extra HTTP call
    r2 = client.post("/api/v1/ai/inspire", json={"prompt": "三口之家晚饭想吃番茄鸡蛋暖胃菜"}).json()
    assert r2["dispatch_mode"] == "cache_hit"
    assert r2["chef_message"] == "通义主厨为您定制三口之家番茄暖胃餐！"
    assert len(captured_requests) == 1

    # Live ask_chef call -> increments total_tokens to 400
    ask1 = client.post("/api/v1/ai/ask", json={"question": "炖汤太咸了怎么补救？"}).json()
    assert ask1["dispatch_mode"] == "live_llm"
    assert "土豆" in ask1["answer"]
    assert len(captured_requests) == 2

    stats = client.get("/api/v1/metrics").json()["llm_stats"]
    assert stats["calls_total"] == 3
    assert stats["live_success"] == 2
    assert stats["cache_hits"] == 1
    assert stats["total_tokens"] == 400


def test_smart_fallback_when_api_key_empty(client: TestClient) -> None:
    cfg = client.get("/api/v1/llm/config").json()
    assert cfg["has_api_key"] is False
    assert cfg["dispatch_mode"] == "smart_fallback"

    # 1. Inspire fallback
    ins = client.post(
        "/api/v1/ai/inspire",
        json={"prompt": "老婆生理期没胃口，冰箱有番茄和豆腐，2人食预算45"},
    )
    assert ins.status_code == 200
    ins_data = ins.json()
    assert ins_data["dispatch_mode"] == "smart_fallback"
    parsed = ins_data["parsed_request"]
    assert parsed["servings"] == 2
    assert parsed["budget_per_meal"] == 45.0
    assert "番茄" in parsed["pantry_ingredients"]
    assert "豆腐" in parsed["pantry_ingredients"]
    assert "暖胃" in parsed["preferred_flavors"]
    assert len(ins_data["plan"]["days"][0]["fridge_hits"]) >= 1
    assert "2" in ins_data["chef_message"]

    # 2. Fridge creative recipe fallback + save_to_private persistence
    fr = client.post(
        "/api/v1/ai/fridge-recipe",
        json={
            "ingredients": ["虾仁", "鸡蛋", "西兰花"],
            "servings": 3,
            "taste_hint": "减脂鲜美",
            "save_to_private": True,
        },
    )
    assert fr.status_code == 200
    fr_data = fr.json()
    assert fr_data["dispatch_mode"] == "smart_fallback"
    assert fr_data["dish"]["servings"] == 3
    assert fr_data["dish"]["source_type"] == "private"

    all_recipes = client.get("/api/v1/recipes").json()
    assert any(r["id"] == fr_data["dish"]["recipe_id"] for r in all_recipes)

    # 3. Chef Q&A fallback
    ask = client.post(
        "/api/v1/ai/ask",
        json={"question": "红烧肉盐放多了太咸怎么抢救？", "context_dishes": ["本帮红烧肉"]},
    )
    assert ask.status_code == 200
    ask_data = ask.json()
    assert ask_data["dispatch_mode"] == "smart_fallback"
    assert "本帮红烧肉" in ask_data["answer"]
    assert len(ask_data["quick_tips"]) >= 2

    stats = client.get("/api/v1/metrics").json()["llm_stats"]
    assert stats["fallbacks"] == 3


def test_private_recipe_api_and_recent_log_penalty(client: TestClient) -> None:
    new_priv = {
        "id": "priv_waipo_hongshaoji",
        "name": "外婆秘制芋儿烧鸡",
        "cuisine": "川湘菜",
        "category": "meat",
        "base_servings": 2,
        "taste_score": 4.9,
        "prep_complexity": 2,
        "cook_complexity": 2,
        "lunchbox_friendly": True,
        "flavor_tags": ["软糯", "下饭"],
        "calories_per_base_serving": 340,
        "ingredients": [
            {
                "ingredient_id": "taro",
                "name": "荔浦芋头",
                "category": "新鲜蔬菜",
                "amount": 260,
                "unit": "g",
                "scaling_type": "linear",
                "is_optional": False,
                "is_pantry_staple": False,
                "substitutes": ["土豆"],
                "ref_price_per_unit": 0.016,
            }
        ],
        "steps": [
            {
                "step_no": 1,
                "phase": "parallel_cook",
                "instruction": "鸡块炒香加芋头慢炖 20 分钟。",
                "duration_minutes": 20,
                "is_marinate": False,
                "timer_seconds": 1200,
            }
        ],
    }
    created = client.post("/api/v1/recipes/private", json=new_priv)
    assert created.status_code == 200
    assert created.json()["source_type"] == "private"

    searched = client.get("/api/v1/recipes", params={"q": "芋头", "lunchbox_only": True}).json()
    assert len(searched) == 1
    assert searched[0]["id"] == "priv_waipo_hongshaoji"


def test_ollama_keyless_live_fridge_recipe_and_http_error_fallback(client: TestClient) -> None:
    should_fail = False

    def ollama_handler(request: httpx.Request) -> httpx.Response:
        if should_fail:
            return httpx.Response(502, json={"error": "upstream gateway error"})
        assert str(request.url) == "http://127.0.0.1:11434/v1/chat/completions"
        llm_recipe = {
            "chef_tip": "先煎香午餐肉逼出油脂再下包菜丝更香！",
            "recipe": {
                "name": "Ollama焦香午餐肉炒包菜",
                "cuisine": "家常快手",
                "category": "mixed",
                "calories_per_base_serving": 310,
            },
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": f"```json\n{json.dumps(llm_recipe, ensure_ascii=False)}\n```"}}],
                "usage": {"total_tokens": 95},
            },
        )

    app.state.llm.http_transport = httpx.MockTransport(ollama_handler)
    cfg = client.put("/api/v1/llm/config", json={"provider_id": "ollama", "api_key": ""}).json()
    assert cfg["active_provider"] == "ollama"
    assert cfg["dispatch_mode"] == "live_llm"

    r1 = client.post(
        "/api/v1/ai/fridge-recipe",
        json={"ingredients": ["午餐肉", "包菜"], "servings": 2, "taste_hint": "焦香下饭"},
    ).json()
    assert r1["dispatch_mode"] == "live_llm"
    assert r1["dish"]["name"] == "Ollama焦香午餐肉炒包菜"

    r2 = client.post(
        "/api/v1/ai/fridge-recipe",
        json={"ingredients": ["午餐肉", "包菜"], "servings": 4, "taste_hint": "焦香下饭"},
    ).json()
    assert r2["dispatch_mode"] == "cache_hit"
    assert r2["dish"]["servings"] == 4

    # Simulate upstream HTTP 502 -> must gracefully degrade to smart_fallback
    should_fail = True
    r3 = client.post("/api/v1/ai/ask", json={"question": "没有蚝油用什么代替？"}).json()
    assert r3["dispatch_mode"] == "smart_fallback"
    assert "生抽" in r3["answer"]


def test_multi_pool_circuit_breaker_failover_agy_to_codex(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "test_multipool.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("LLM_FAILOVER_CHAIN", "agy_pool,codex_pool,deepseek")
    monkeypatch.setenv("AGY_POOL_API_KEY", "sk-agy-pool-001")
    monkeypatch.setenv("CODEX_POOL_API_KEY", "sk-codex-pool-002")

    pool_hits = {"agy_pool": 0, "codex_pool": 0}
    agy_status_code = 429

    def multipool_handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        body = json.loads(request.content.decode("utf-8"))
        if "127.0.0.1:8317" in url_str:
            pool_hits["agy_pool"] += 1
            assert request.headers["Authorization"] == "Bearer sk-agy-pool-001"
            assert body["model"] == "gemini-2.5-flash"
            if agy_status_code != 200:
                return httpx.Response(agy_status_code, json={"error": {"message": "Rate limit exceeded"}})
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps({"answer": "AGY正常回复", "quick_tips": ["小火慢炖"]})}}],
                    "usage": {"total_tokens": 60},
                },
            )

        assert "127.0.0.1:8318" in url_str
        pool_hits["codex_pool"] += 1
        assert request.headers["Authorization"] == "Bearer sk-codex-pool-002"
        assert body["model"] == "codex-mini-latest"
        user_msg = body["messages"][1]["content"]

        if "冰箱食材" in user_msg:
            reply = {
                "chef_tip": "Codex结构化生成精准克重食谱！",
                "recipe": {"name": "Codex黑椒口蘑滑牛肉", "cuisine": "粤菜", "category": "meat"},
            }
        elif "问题：" in user_msg:
            reply = {"answer": "Codex号池秒级接管回答：勾芡水淀粉比例1:4最顺滑。", "quick_tips": ["水淀粉1:4", "出锅前淋入"]}
        else:
            reply = {
                "servings": 2,
                "days": 1,
                "mode": "daily",
                "budget_per_meal": 60,
                "pantry_ingredients": ["牛肉"],
                "preferred_flavors": ["快手"],
                "chef_message": "Codex号池无缝接管为您排好双人快手晚餐！",
            }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}],
                "usage": {"total_tokens": 140},
            },
        )

    from app.llm import LLMOrchestrator

    if app.state.store is not None:
        app.state.store.close()
    app.state.store = Store(db_file)
    app.state.llm = LLMOrchestrator(
        store=app.state.store,
        http_transport=httpx.MockTransport(multipool_handler),
    )
    tc = TestClient(app)

    # 1st call (fast_intent): tries agy_pool -> 429 trips 60s circuit breaker -> fails over to codex_pool
    res1 = tc.post("/api/v1/ai/inspire", json={"prompt": "冰箱有牛肉，2个人快手晚餐"}).json()
    assert res1["dispatch_mode"] == "live_llm"
    assert res1["provider_used"] == "codex_pool"
    assert "Codex号池无缝接管" in res1["chef_message"]
    assert pool_hits == {"agy_pool": 1, "codex_pool": 1}

    # Verify /api/v1/llm/pools shows agy_pool in 60s cooldown & codex_pool healthy
    pools_info = tc.get("/api/v1/llm/pools").json()
    assert pools_info["pools"]["agy_pool"]["configured"] is True
    assert pools_info["pools"]["agy_pool"]["in_cooldown"] is True
    assert pools_info["pools"]["agy_pool"]["cooldown_remaining_sec"] > 0
    assert pools_info["pools"]["agy_pool"]["failures"] == 1
    assert pools_info["pools"]["codex_pool"]["in_cooldown"] is False
    assert pools_info["pools"]["codex_pool"]["successes"] == 1

    # 2nd call (new uncached request): skips agy_pool completely during cooldown, goes straight to codex_pool!
    res2 = tc.post("/api/v1/ai/ask", json={"question": "勾芡水淀粉比例多少合适？"}).json()
    assert res2["dispatch_mode"] == "live_llm"
    assert res2["provider_used"] == "codex_pool"
    assert pool_hits == {"agy_pool": 1, "codex_pool": 2}

    # Verify structured_gen task tier prefers codex_pool even when agy_pool cooldown expires
    app.state.llm._pool_cooldown_until.clear()
    agy_status_code = 200
    res3 = tc.post(
        "/api/v1/ai/fridge-recipe",
        json={"ingredients": ["牛肉", "口蘑"], "servings": 2, "taste_hint": "黑椒浓香"},
    ).json()
    assert res3["dispatch_mode"] == "live_llm"
    assert res3["provider_used"] == "codex_pool"
    assert pool_hits == {"agy_pool": 1, "codex_pool": 3}

    metrics = tc.get("/api/v1/metrics").json()
    assert metrics["llm_stats"]["failovers"] == 1
    pool_stats = json.loads(str(metrics["llm_stats"]["pool_stats"]))
    assert pool_stats["agy_pool"]["failures"] == 1
    assert pool_stats["codex_pool"]["successes"] == 3


def test_my_fridge_inventory_expiry_priority_partial_deduction_and_photo_scan(client: TestClient) -> None:
    # 1. 自然语言文字快录：含“3天前的嫩豆腐400g（保鲜3天 -> urgent 临期！）”与“五花肉 200g”
    r_txt = client.post(
        "/api/v1/fridge/quick-text",
        json={"text": "3天前的嫩豆腐 400g，昨天买的五花肉 200g"},
    )
    assert r_txt.status_code == 200
    batch = r_txt.json()
    assert len(batch["added"]) == 2
    items = batch["items"]
    # 嫩豆腐已存 3 天（保鲜 3 天，剩余 0 天）必须排在第一位且标记为 urgent
    assert items[0]["name"] == "嫩豆腐"
    assert items[0]["freshness"] == "urgent"
    assert items[0]["days_stored"] == 3

    # 2. 排菜推荐自动读取我的冰箱并优先消耗临期嫩豆腐
    plan = client.post("/api/v1/plans/generate", json={"servings": 2}).json()
    dish_names = [d["name"] for d in plan["days"][0]["dishes"]]
    assert any("豆腐" in nm for nm in dish_names)

    # 3. 买菜清单克重差额抵扣：本帮红烧肉(350g) + 辣椒小炒肉(180g) 共需 530g 五花肉，冰箱有 200g -> 仅需补买 330g！
    groc = client.post(
        "/api/v1/grocery",
        json={"recipe_ids": ["oss_hongshaorou", "oss_qingjiaorousi"], "servings": 2},
    ).json()
    pork = next(i for i in groc["items"] if i["ingredient_id"] == "pork_belly")
    assert pork["in_fridge"] is False
    assert pork["fridge_deducted_amount"] == 200.0
    assert pork["total_amount"] == 330.0
    assert groc["saved_by_fridge_amount"] > 0

    # 4. 拍照识菜入库接口
    scan = client.post(
        "/api/v1/fridge/scan-image",
        json={"image_base64": "ZmFrZV9pbWFnZQ==", "note": "番茄 3颗，鸡蛋 4个"},
    ).json()
    assert len(scan["added"]) == 2

    # 5. 开饭打卡自动扣减冰箱库存（麻婆豆腐 2人份消耗 350g 嫩豆腐 -> 400g 剩余 50g）
    client.post(
        "/api/v1/logs",
        json={
            "servings": 2,
            "dish_names": ["鲜香家常麻婆豆腐"],
            "recipe_ids": ["oss_mapodoufu"],
            "total_cost": 12.0,
            "total_calories": 420,
            "consume_fridge": True,
        },
    )
    after_items = client.get("/api/v1/fridge").json()
    tofu_after = next(i for i in after_items if i["name"] == "嫩豆腐")
    assert tofu_after["amount"] == 50.0
