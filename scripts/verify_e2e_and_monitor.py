#!/usr/bin/env python3
"""
晚饭吃啥 (wanfan-chisha) V1.0 — 端到端 45 大核心场景验收 & 持续健康指标监控脚本

用法示例:
  1. 单次执行全量 45 大业务与技术场景强断言验收 (CI / 发版门禁):
     python3 scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000

  2. 完成 45 场景验收后，进入持续健康与大模型网关指标巡检循环 (例如持续 60 秒，每 5 秒采样一次):
     python3 scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000 --watch-seconds 60 --interval 5
"""
from __future__ import annotations

import argparse
import math
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable
from uuid import uuid4

import httpx

_SHOPPING_PLATFORMS = {"xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"}


@dataclass
class CaseResult:
    case_id: str
    title: str
    passed: bool
    latency_ms: float
    detail: str


def _display_width(text: str) -> int:
    width = 0
    for ch in text:
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def _pad(text: str, target_width: int) -> str:
    pad_len = max(0, target_width - _display_width(text))
    return text + (" " * pad_len)


def _truncate_display(text: str, max_width: int) -> str:
    if _display_width(text) <= max_width:
        return text
    acc: list[str] = []
    used = 0
    for ch in text:
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + w > max_width - 3:
            break
        acc.append(ch)
        used += w
    return "".join(acc) + "..."


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run_e2e_suite(client: httpx.Client, openid: str) -> list[CaseResult]:
    headers = {"x-wx-openid": openid}
    results: list[CaseResult] = []

    def execute_case(case_id: str, title: str, fn: Callable[[], str]) -> None:
        t0 = time.perf_counter()
        try:
            detail = fn()
            elapsed = (time.perf_counter() - t0) * 1000.0
            results.append(CaseResult(case_id, title, True, elapsed, detail))
        except Exception as exc:
            elapsed = (time.perf_counter() - t0) * 1000.0
            results.append(CaseResult(case_id, title, False, elapsed, f"{type(exc).__name__}: {exc}"))

    # -------------------------------------------------------------------------
    # Case 1: System Health & CloudRun OpenID Identity
    # -------------------------------------------------------------------------
    def case_1_health_and_identity() -> str:
        resp = client.get("/health", headers=headers)
        _assert(resp.status_code == 200, f"/health status={resp.status_code}")
        body = resp.json()
        _assert(body.get("status") in ("ok", "healthy"), f"unexpected health status: {body}")
        _assert(body.get("openid") == openid, f"expected openid={openid}, got {body.get('openid')}")
        mode_hdr = resp.headers.get("X-User-OpenID-Mode", "cloudrun")
        return f"status={body.get('status')}, openid={body.get('openid')}, mode={mode_hdr}"

    # -------------------------------------------------------------------------
    # Case 2: Lunchbox Preset Safety (Nitrite Green-Leafy Filtering)
    # -------------------------------------------------------------------------
    def case_2_lunchbox_safety() -> str:
        resp = client.post(
            "/api/v1/plans/generate",
            headers=headers,
            json={"preset_id": "lunchbox", "lunchbox_only": True, "servings": 2},
        )
        _assert(resp.status_code == 200, f"/api/v1/plans/generate status={resp.status_code}: {resp.text}")
        data = resp.json()
        days = data.get("days", [])
        _assert(len(days) >= 1 and len(days[0].get("dishes", [])) >= 1, "lunchbox plan returned no dishes")
        all_dishes = [d for day in days for d in day.get("dishes", [])]
        for dish in all_dishes:
            _assert(dish.get("lunchbox_friendly") is True, f"non-lunchbox dish leaked: {dish.get('name')}")
            _assert(
                dish.get("recipe_id") != "oss_suanrongshengcai",
                "green-leafy dish oss_suanrongshengcai was not excluded",
            )
        names = " / ".join(d["name"] for d in all_dishes)
        return f"dishes={len(all_dishes)} ({names}), 100% lunchbox_friendly"

    # -------------------------------------------------------------------------
    # Case 3: 6-Person Banquet Nonlinear Scaling & Wok Warning
    # -------------------------------------------------------------------------
    def case_3_banquet_scaling_and_wok() -> str:
        resp = client.post(
            "/api/v1/plans/generate",
            headers=headers,
            json={"servings": 6, "meat_ratio": 0.6, "budget_per_meal": 180.0},
        )
        _assert(resp.status_code == 200, f"6-person plan status={resp.status_code}: {resp.text}")
        data = resp.json()
        _assert(data.get("servings") == 6, f"expected servings=6, got {data.get('servings')}")
        dishes = data.get("days", [{}])[0].get("dishes", [])
        _assert(len(dishes) >= 3, f"expected >=3 dishes for 6-person banquet, got {len(dishes)}")

        wok_dishes = [d for d in dishes if d.get("wok_warning")]
        _assert(len(wok_dishes) >= 1, "expected wok_warning on active_fry dish at servings=6")

        log_ings = [
            ing
            for d in dishes
            for ing in d.get("ingredients", [])
            if ing.get("scaling_type") == "log"
        ]
        _assert(len(log_ings) >= 1, "expected at least one log-scaled seasoning ingredient")
        sample = log_ings[0]
        base_amt = float(sample["amount"])
        scaled_amt = float(sample["scaled_amount"])
        _assert(
            base_amt < scaled_amt < base_amt * 2.5,
            f"nonlinear log scaling out of damped range: base={base_amt}, scaled={scaled_amt} (linear 3x={base_amt * 3})",
        )
        return (
            f"wok_warnings={len(wok_dishes)}, "
            f"{sample['name']} 2p->{base_amt:g}{sample['unit']} vs 6p->{scaled_amt:g}{sample['unit']} (<3x)"
        )

    # -------------------------------------------------------------------------
    # Case 4: Fridge-First Synergy & Grocery Deduction + 3-Platform Quotes
    # -------------------------------------------------------------------------
    def case_4_fridge_and_grocery() -> str:
        pantry = ["番茄", "鸡蛋"]
        plan_resp = client.post(
            "/api/v1/plans/generate",
            headers=headers,
            json={"servings": 2, "pantry_ingredients": pantry},
        )
        _assert(plan_resp.status_code == 200, f"fridge plan status={plan_resp.status_code}")
        day0 = plan_resp.json().get("days", [{}])[0]
        dishes = day0.get("dishes", [])
        fridge_hits = day0.get("fridge_hits", [])
        matched_any = bool(fridge_hits) or any(d.get("fridge_matched_items") for d in dishes)
        _assert(matched_any, f"plan did not hit fridge ingredients {pantry}")

        recipe_ids = [d["recipe_id"] for d in dishes]
        groc_resp = client.post(
            "/api/v1/grocery",
            headers=headers,
            json={
                "recipe_ids": recipe_ids,
                "servings": 2,
                "pantry_ingredients": pantry,
            },
        )
        _assert(groc_resp.status_code == 200, f"/api/v1/grocery status={groc_resp.status_code}: {groc_resp.text}")
        groc = groc_resp.json()
        saved_amt = float(groc.get("saved_by_fridge_amount", 0.0))
        _assert(saved_amt > 0, f"expected saved_by_fridge_amount > 0, got {saved_amt}")

        quotes = groc.get("platform_quotes", [])
        pids = {q.get("platform_id") for q in quotes}
        _assert(
            pids == _SHOPPING_PLATFORMS,
            f"expected six platform quotes, got {pids}",
        )
        return f"fridge_hits={fridge_hits}, saved=¥{saved_amt:.2f}, platforms={len(pids)}"

    # -------------------------------------------------------------------------
    # Case 5: Multi-Dish Parallel Timeline Orchestration
    # -------------------------------------------------------------------------
    def case_5_parallel_timeline() -> str:
        resp = client.post(
            "/api/v1/timeline",
            headers=headers,
            json={
                "recipe_ids": ["oss_gongbaojiding", "priv_yumipaigutang", "oss_fanqiechaodan"],
                "servings": 2,
            },
        )
        _assert(resp.status_code == 200, f"/api/v1/timeline status={resp.status_code}: {resp.text}")
        tl = resp.json()
        saved_min = float(tl.get("saved_minutes", 0.0))
        serial_min = float(tl.get("serial_total_minutes", 0.0))
        orch_min = float(tl.get("orchestrated_total_minutes", 0.0))
        nodes = tl.get("nodes", [])
        _assert(saved_min > 0 and orch_min < serial_min, f"expected saved_minutes > 0, got {tl}")
        _assert(len(nodes) >= 4, f"expected >=4 timeline nodes, got {len(nodes)}")

        first_node = nodes[0]
        is_marinate_first = (
            "腌" in first_node.get("action", "")
            or "腌" in first_node.get("phase_label", "")
            or first_node.get("recipe_id") == "oss_gongbaojiding"
        )
        _assert(is_marinate_first, f"expected marinate step prioritized first, got {first_node}")
        return f"serial={serial_min}m -> orchestrated={orch_min}m (saved {saved_min}m), node#1={first_node.get('phase_label')}"

    # -------------------------------------------------------------------------
    # Case 6: LLM Gateway Dispatch — Natural Language AI Inspire
    # -------------------------------------------------------------------------
    def case_6_ai_inspire() -> str:
        resp = client.post(
            "/api/v1/ai/inspire",
            headers=headers,
            json={"prompt": "老婆生理期没胃口，家里有番茄和嫩豆腐，2人食预算50"},
        )
        _assert(resp.status_code == 200, f"/api/v1/ai/inspire status={resp.status_code}: {resp.text}")
        body = resp.json()
        chef_msg = (body.get("chef_message") or "").strip()
        days = body.get("plan", {}).get("days", [])
        mode = body.get("dispatch_mode")
        _assert(bool(chef_msg), "chef_message should be non-empty")
        _assert(len(days) >= 1 and len(days[0].get("dishes", [])) >= 1, "AI inspire plan.days empty")
        _assert(mode in ("live_llm", "smart_fallback", "cache_hit"), f"invalid dispatch_mode={mode}")
        return f"mode={mode}, provider={body.get('provider_used')}, dishes={len(days[0]['dishes'])}"

    # -------------------------------------------------------------------------
    # Case 7: LLM Gateway Dispatch — AI Fridge Creative Recipe & Kitchen Q&A
    # -------------------------------------------------------------------------
    def case_7_ai_fridge_and_ask() -> str:
        fr_resp = client.post(
            "/api/v1/ai/fridge-recipe",
            headers=headers,
            json={
                "ingredients": ["火腿", "包菜", "鸡蛋"],
                "servings": 2,
                "taste_hint": "家常快手",
                "save_to_private": False,
            },
        )
        _assert(fr_resp.status_code == 200, f"/api/v1/ai/fridge-recipe status={fr_resp.status_code}: {fr_resp.text}")
        fr = fr_resp.json()
        dish = fr.get("dish", {})
        _assert(bool((fr.get("chef_tip") or "").strip()), "fridge-recipe chef_tip empty")
        _assert(bool(dish.get("name")) and len(dish.get("steps", [])) >= 1, f"invalid creative dish: {dish}")
        _assert(fr.get("dispatch_mode") in ("live_llm", "smart_fallback", "cache_hit"), f"bad mode: {fr}")

        ask_resp = client.post(
            "/api/v1/ai/ask",
            headers=headers,
            json={"question": "炒糖色有点发苦怎么补救？", "context_dishes": ["本帮红烧肉"]},
        )
        _assert(ask_resp.status_code == 200, f"/api/v1/ai/ask status={ask_resp.status_code}: {ask_resp.text}")
        ask = ask_resp.json()
        _assert(bool((ask.get("answer") or "").strip()), "ai/ask answer empty")
        _assert(isinstance(ask.get("quick_tips"), list), "ai/ask quick_tips must be list")
        _assert(ask.get("dispatch_mode") in ("live_llm", "smart_fallback", "cache_hit"), f"bad mode: {ask}")
        return f"dish=「{dish['name']}」({fr['dispatch_mode']}), tips={len(ask['quick_tips'])}({ask['dispatch_mode']})"

    # -------------------------------------------------------------------------
    # Case 8: Persistence Roundtrip, Web UI Delivery & Observability Metrics
    # -------------------------------------------------------------------------
    def case_8_persistence_ui_and_metrics() -> str:
        pref_payload = {
            "default_servings": 3,
            "meat_ratio": 0.55,
            "max_complexity": 3,
            "budget_per_meal": 72.0,
            "excluded_ingredients": ["香菜"],
            "liked_recipe_ids": ["oss_fanqiechaodan"],
            "pantry_ingredients": ["番茄", "鸡蛋"],
            "city_factor": 1.05,
            "city_name": "上海生活圈",
        }
        put_pref = client.put("/api/v1/preferences", headers=headers, json=pref_payload)
        _assert(put_pref.status_code == 200, f"PUT /api/v1/preferences status={put_pref.status_code}")
        get_pref = client.get("/api/v1/preferences", headers=headers)
        _assert(get_pref.status_code == 200, f"GET /api/v1/preferences status={get_pref.status_code}")
        prefs = get_pref.json()
        _assert(
            prefs.get("default_servings") == 3 and "香菜" in prefs.get("excluded_ingredients", []),
            f"preferences roundtrip mismatch: {prefs}",
        )

        post_log = client.post(
            "/api/v1/logs",
            headers=headers,
            json={
                "servings": 2,
                "dish_names": ["国民番茄炒蛋", "番茄白玉菇嫩豆腐汤"],
                "recipe_ids": ["oss_fanqiechaodan", "oss_fanqiedoufujuntang"],
                "total_cost": 18.5,
                "total_calories": 680,
                "rating": 5,
                "note": "E2E automated verification log",
            },
        )
        _assert(post_log.status_code in (200, 201), f"POST /api/v1/logs status={post_log.status_code}")
        get_logs = client.get("/api/v1/logs", headers=headers)
        _assert(get_logs.status_code == 200, f"GET /api/v1/logs status={get_logs.status_code}")
        log_summary = get_logs.json()
        takeout_saved = float(log_summary.get("estimated_takeout_saved", 0.0))
        _assert(log_summary.get("total_meals", 0) >= 1 and takeout_saved > 0, f"invalid log summary: {log_summary}")

        ui_resp = client.get("/")
        _assert(
            ui_resp.status_code == 200 and "text/html" in ui_resp.headers.get("content-type", "").lower(),
            f"GET / expected 200 text/html, got {ui_resp.status_code} ({ui_resp.headers.get('content-type')})",
        )

        metrics_resp = client.get("/api/v1/metrics")
        _assert(metrics_resp.status_code == 200, f"GET /api/v1/metrics status={metrics_resp.status_code}")
        metrics = metrics_resp.json()
        _assert(metrics.get("error_requests") == 0, f"expected error_requests == 0, got {metrics.get('error_requests')}")
        llm_stats = metrics.get("llm_stats")
        _assert(isinstance(llm_stats, dict) and len(llm_stats) > 0, f"expected non-empty llm_stats, got {llm_stats}")
        llm_calls = int(llm_stats.get("calls_total", 0))
        _assert(llm_calls >= 3, f"expected llm_stats.calls_total >= 3 after AI cases, got {llm_stats}")
        return (
            f"saved=¥{takeout_saved:.2f}, html={len(ui_resp.text)}B, "
            f"errors={metrics['error_requests']}, llm_calls={llm_calls}"
        )

    def case_9_my_fridge_inventory_and_expiry() -> str:
        f_headers = {"x-wx-openid": f"{openid}_fridge_e2e"}
        existing = client.get("/api/v1/fridge", headers=f_headers)
        if existing.status_code == 200:
            for old_item in existing.json():
                client.delete(f"/api/v1/fridge/{old_item['id']}", headers=f_headers)

        r_txt = client.post(
            "/api/v1/fridge/quick-text",
            headers=f_headers,
            json={"text": "3天前的嫩豆腐 300g，昨天买的五花肉 200g"},
        )
        _assert(r_txt.status_code == 200, f"fridge quick-text status={r_txt.status_code}")
        items = r_txt.json()["items"]
        _assert(len(items) >= 2 and items[0]["freshness"] == "urgent", f"expected urgent item first: {items}")

        r_scan = client.post(
            "/api/v1/fridge/scan-image",
            headers=f_headers,
            json={"image_base64": "ZmFrZV9pbWFnZQ==", "note": "番茄 3颗"},
        )
        scan_data = r_scan.json()
        _assert(
            r_scan.status_code == 200 and scan_data["added"] == [] and scan_data["dispatch_mode"] == "smart_fallback",
            f"fridge scan-image should not write fallback demo items: {scan_data}",
        )

        groc = client.post(
            "/api/v1/grocery",
            headers=f_headers,
            json={"recipe_ids": ["oss_hongshaorou", "oss_qingjiaorousi"], "servings": 2},
        ).json()
        pork = next(i for i in groc["items"] if i["ingredient_id"] == "pork_belly")
        _assert(pork["fridge_deducted_amount"] == 200.0 and pork["total_amount"] == 330.0, f"partial deduction mismatch: {pork}")
        return f"items={len(items)}, top={items[0]['name']}({items[0]['freshness']}), pork_buy={pork['total_amount']}g"

    def case_10_price_calibration_and_agent_export() -> str:
        price_headers = {"x-wx-openid": f"{openid}_price_e2e"}
        calibrations_path = "/api/v1/prices/calibrations"
        menu = {"recipe_ids": ["oss_hongshaorou", "oss_fanqiechaodan"], "servings": 2}

        def clear_calibrations() -> None:
            existing = client.get(calibrations_path, headers=price_headers)
            existing.raise_for_status()
            for observation in existing.json():
                deleted = client.delete(f"{calibrations_path}/{observation['id']}", headers=price_headers)
                deleted.raise_for_status()
                _assert(deleted.json().get("ok") is True, f"failed to delete calibration {observation['id']}")

        clear_calibrations()
        try:
            receipt = client.post(
                "/api/v1/prices/receipt-parse",
                headers=price_headers,
                json={"text": "叮咚买菜 五花肉 400g 19.9元"},
            )
            receipt.raise_for_status()
            parsed = receipt.json()
            _assert(parsed.get("platform_id") == "dingdong" and bool(parsed.get("saved")), f"receipt was not calibrated: {parsed}")

            grocery_response = client.post("/api/v1/grocery", headers=price_headers, json=menu)
            grocery_response.raise_for_status()
            grocery = grocery_response.json()
            _assert(bool(grocery.get("dish_cost_breakdowns")), "dish_cost_breakdowns is empty")
            dingdong = next((quote for quote in grocery["platform_quotes"] if quote["platform_id"] == "dingdong"), {})
            _assert(dingdong.get("pricing_mode") == "mixed_calibrated", f"expected calibrated Dingdong pricing: {dingdong}")
            _assert(bool(dingdong.get("dish_quotes")), "Dingdong dish_quotes is empty")
            pork = next((item for item in grocery["items"] if item["ingredient_id"] == "pork_belly"), {})
            _assert(pork.get("price_source") == "user_calibrated", f"expected user-calibrated pork belly: {pork}")

            export = client.post("/api/v1/grocery/export-agent-task", headers=price_headers, json={**menu, "target_platform": "dingdong"})
            export.raise_for_status()
            task = export.json()
            _assert(task.get("schema_version") == "wanfan-local-cart-agent/v1", f"unexpected schema_version: {task.get('schema_version')}")
            _assert(task.get("usage_scope") == "personal_self_use_only", "expected personal_self_use_only")
            _assert(task.get("stop_before_payment") is True, "expected stop_before_payment=true")
            _assert(bool(task.get("items")), "agent task items is empty")
            return f"Dingdong dish_quotes={len(dingdong['dish_quotes'])}, export_items={len(task['items'])}, payment stop=yes"
        finally:
            clear_calibrations()

    def case_11_multi_menu_and_collab_edit() -> str:
        menus = "/api/v1/menus"
        title = "E2E周末家宴"
        recipe_id = "oss_fanqiechaodan"
        owner = {"x-wx-openid": f"{openid}_owner"}
        friend = {"x-wx-openid": f"{openid}_friend"}
        outsider = {"x-wx-openid": f"{openid}_outsider"}

        owner_list = client.get(menus, headers=owner)
        owner_list.raise_for_status()
        default = next((m for m in owner_list.json() if m["is_default"] and m["my_role"] == "owner"), None)
        _assert(default is not None, "owner's default personal menu is missing")
        default_fridge = f"{menus}/{default['id']}/fridge"
        personal_before = client.get(default_fridge, headers=owner)
        personal_before.raise_for_status()

        created = client.post(menus, headers=owner, json={"title": title, "servings": 4, "nickname": "房主"})
        created.raise_for_status()
        menu = created.json()
        path = f"{menus}/{menu['id']}"
        fridge_path = f"{path}/fridge"
        try:
            _assert(len(menu["invite_code"]) == 6, "expected a six-character invite code")
            _assert(menu["fridge_item_count"] == 0 and menu["fridge_items"] == [], "custom menu inherited personal stock")
            pork = client.post(fridge_path, headers=owner, json={"name": "五花肉", "amount": 500, "unit": "g"})
            pork.raise_for_status()
            pork_id = pork.json()["id"]
            joined = client.post(f"{menus}/join", headers=friend, json={"invite_code": menu["invite_code"], "nickname": "好友"})
            joined.raise_for_status()
            joined_menu = joined.json()
            _assert(joined_menu["id"] == menu["id"] and joined_menu["member_count"] == 2, "friend did not join the created menu")
            _assert(joined_menu["fridge_items"] == [pork.json()] and pork.json()["added_by_name"] == "房主", "friend cannot see owner's stock")

            edited = client.patch(f"{fridge_path}/{pork_id}", headers=friend, json={"amount": 300})
            edited.raise_for_status()
            _assert(edited.json()["amount"] == 300 and edited.json()["added_by_name"] == "好友", "friend could not edit owner's stock")
            tofu = client.post(fridge_path, headers=friend, json={"name": "嫩豆腐", "amount": 300, "unit": "g"})
            tofu.raise_for_status()
            shared_response = client.get(path, headers=owner)
            shared_response.raise_for_status()
            shared_fridge = shared_response.json()
            _assert(shared_fridge["fridge_item_count"] == 2 and edited.json() in shared_fridge["fridge_items"], "owner cannot see shared edits")
            _assert(shared_fridge["version"] == joined_menu["version"], "fridge edits changed the dish version")
            _assert(shared_fridge["activities"][0]["actor_name"] == "好友", "fridge edit activity is missing")
            personal_after = client.get(default_fridge, headers=owner)
            personal_after.raise_for_status()
            _assert(personal_after.json() == personal_before.json(), "shared edits changed personal stock")

            grocery = client.post(
                "/api/v1/grocery", headers=friend, json={"menu_id": menu["id"], "servings": 2, "recipe_ids": ["oss_hongshaorou"]},
            )
            grocery.raise_for_status()
            pork_quote = next(item for item in grocery.json()["items"] if item["ingredient_id"] == "pork_belly")
            _assert((pork_quote["fridge_deducted_amount"], pork_quote["total_amount"]) == (300, 50), f"wrong shared deduction: {pork_quote}")

            friend_list = client.get(menus, headers=friend)
            friend_list.raise_for_status()
            friend_menus = friend_list.json()
            _assert(any(m["is_default"] and m["my_role"] == "owner" for m in friend_menus), "friend's own default menu is missing")
            _assert(
                any(m["id"] == menu["id"] and m["title"] == title and m["my_role"] == "editor" for m in friend_menus),
                "friend's joined menu is missing or has the wrong role",
            )

            added = client.post(f"{path}/dishes", headers=friend, json={"recipe_id": recipe_id})
            added.raise_for_status()
            voted = client.post(f"{path}/dishes/{recipe_id}/vote", headers=friend)
            voted.raise_for_status()

            updated = client.get(path, headers=owner)
            updated.raise_for_status()
            shared = updated.json()
            dish = next((d for d in shared["dishes"] if d["recipe_id"] == recipe_id), None)
            _assert(dish is not None and dish["added_by_openid"] == friend["x-wx-openid"], "friend's dish is missing")
            _assert(dish["vote_count"] >= 1, "owner cannot see the friend's vote")
            _assert(joined_menu["version"] < added.json()["version"] < shared["version"], "menu version did not increase after each edit")
            _assert(bool(shared["activities"]), "collaboration activity is missing")

            forbidden = client.get(path, headers=outsider)
            _assert(forbidden.status_code == 403, f"outsider status={forbidden.status_code}, expected 403")
            forbidden_fridge = client.patch(f"{fridge_path}/{pork_id}", headers=outsider, json={"amount": 1})
            _assert(forbidden_fridge.status_code == 403, f"outsider fridge status={forbidden_fridge.status_code}, expected 403")
            return f"members={shared['member_count']}, votes={dish['vote_count']}, fridge=2, deduct=300g, outsider=403"
        finally:
            deleted = client.delete(path, headers=owner)
            deleted.raise_for_status()
            _assert(deleted.json().get("ok") is True, "failed to clean up the collaborative menu")

    def case_12_dynamic_location_mmr_and_data_sync() -> str:
        # Use a dedicated identity so existing fridge items and price calibrations cannot affect the comparison.
        dynamic_headers = {"x-wx-openid": f"{openid}_dynamic_e2e"}
        cities_response = client.get("/api/v1/location/cities", headers=dynamic_headers)
        cities_response.raise_for_status()
        cities = cities_response.json()
        _assert(len(cities) >= 15, f"expected at least 15 cities, got {len(cities)}")

        status_response = client.get("/api/v1/data/status", headers=dynamic_headers)
        status_response.raise_for_status()
        status = status_response.json()
        _assert(status["total_recipes"] >= 20, f"expected at least 20 recipes, got {status['total_recipes']}")
        _assert(bool(status.get("category_counts")), "catalog category_counts is empty")

        prices: dict[str, dict[str, float]] = {}
        for city in ("上海", "成都"):
            response = client.post(
                "/api/v1/grocery",
                headers=dynamic_headers,
                json={"city": city, "recipe_ids": ["oss_hongshaorou", "oss_fanqiechaodan"], "servings": 2},
            )
            response.raise_for_status()
            grocery = response.json()
            _assert(bool(grocery.get("location_summary", "").strip()), f"{city}: location_summary is empty")
            prices[city] = {quote["platform_id"]: quote["estimated_checkout_payable_total"] for quote in grocery["platform_quotes"]}
            _assert(prices[city].keys() == _SHOPPING_PLATFORMS, f"{city}: expected six platform quotes, got {prices[city]}")
        for platform in sorted(_SHOPPING_PLATFORMS):
            _assert(prices["上海"][platform] > prices["成都"][platform], f"{platform}: expected Shanghai > Chengdu, got {prices}")

        tables: list[set[str]] = []
        for seed in (1, 2):
            response = client.post(
                "/api/v1/plans/generate",
                headers=dynamic_headers,
                json={"city": "上海", "servings": 2, "weather_temp_c": 6.0, "variation_seed": seed},
            )
            response.raise_for_status()
            day = response.json()["days"][0]
            dishes = day["dishes"]
            _assert(bool(dishes) and all(dish.get("recommend_reasons") for dish in dishes), f"seed={seed}: recommend_reasons missing")
            tables.append({dish["recipe_id"] for dish in dishes})
        _assert(tables[0] != tables[1], f"variation seeds produced the same dish combination: {sorted(tables[0])}")
        return f"cities={len(cities)}, recipes={status['total_recipes']}, 沪>蓉×{len(_SHOPPING_PLATFORMS)}, seeds differ"

    def case_13_fridge_only_amap_poi_and_multi_source() -> str:
        case_headers = {"x-wx-openid": f"{openid}_fridge_poi_e2e"}
        fridge_path = "/api/v1/fridge"
        grocery_path = "/api/v1/grocery"

        def clear_fridge() -> None:
            response = client.get(fridge_path, headers=case_headers)
            response.raise_for_status()
            for item in response.json():
                deleted = client.delete(f"{fridge_path}/{item['id']}", headers=case_headers)
                deleted.raise_for_status()
                _assert(deleted.json().get("ok") is True, f"could not remove fridge fixture {item['id']}")

        clear_fridge()
        try:
            for name in ("五花肉", "嫩豆腐", "番茄"):
                # Small gram quantities force a partial deduction even in a large recipe catalog.
                added = client.post(fridge_path, headers=case_headers, json={"name": name, "amount": 1, "unit": "g"})
                added.raise_for_status()

            plan = client.post(
                "/api/v1/plans/generate", headers=case_headers,
                json={"servings": 2, "fridge_only": True, "pantry_ingredients": [], "variation_seed": 1},
            )
            plan.raise_for_status()
            dishes = plan.json()["days"][0]["dishes"]
            _assert(bool(dishes), "fridge_only returned no dishes despite matching stock")
            for dish in dishes:
                _assert(
                    dish.get("fridge_matched_items") and 0 < dish["fridge_coverage_ratio"] <= 1,
                    f"{dish['name']}: no positive fridge coverage",
                )
            _assert(any(dish["missing_core_ingredients"] for dish in dishes), "plan did not report the fixture's core ingredient shortage")

            grocery = client.post(
                grocery_path, headers=case_headers,
                json={"recipe_ids": [dish["recipe_id"] for dish in dishes], "servings": 2, "pantry_ingredients": []},
            )
            grocery.raise_for_status()
            shortages = [
                item for item in grocery.json()["items"]
                if not item["in_fridge"] and item["fridge_deducted_amount"] > 0 and item["total_amount"] > 0
            ]
            _assert(bool(shortages), "grocery did not return a partial fridge deduction")
            for item in shortages:
                required = sum(
                    ing["scaled_amount"] for dish in dishes for ing in dish["ingredients"]
                    if (ing["ingredient_id"], ing["unit"]) == (item["ingredient_id"], item["unit"])
                )
                _assert(
                    math.isclose(item["total_amount"] + item["fridge_deducted_amount"], required, abs_tol=0.1),
                    f"{item['name']}: need {required}, bought and deducted quantities do not add up: {item}",
                )

            poi_response = client.get("/api/v1/location/search-poi", params={"keywords": "世纪花苑", "city": "上海"}, headers=case_headers)
            poi_response.raise_for_status()
            poi = next((
                item for item in poi_response.json()
                if "世纪花苑" in item["name"] and item["city"].removesuffix("市") == "上海" and item["district"].startswith("静安")
                and item["coord_system"] == "GCJ-02" and 30 < item["lat"] < 32 and 120 < item["lng"] < 123
            ), None)
            _assert(poi is not None, "Shanghai Century Garden search returned no GCJ-02 result in Jing'an")
            location = {"city": poi["city"], "poi_name": poi["name"], "district": poi["district"], "lat": poi["lat"], "lng": poi["lng"]}
            factor_response = client.get("/api/v1/location/factor", params={**location, "live": "true"}, headers=case_headers)
            factor_response.raise_for_status()
            factor = factor_response.json()
            _assert(
                factor["poi_name"] == poi["name"] and factor["district_name"] == poi["district"] and factor["coord_system"] == "GCJ-02",
                f"location factor lost the chosen POI: {factor}",
            )
            _assert(factor["effective_price_factor"] > factor["city_factor"], f"expected a core district price uplift: {factor}")

            quote_request = {"city": "上海", "recipe_ids": ["oss_hongshaorou", "oss_fanqiechaodan"], "servings": 2}
            city_response = client.post(grocery_path, headers=case_headers, json=quote_request)
            city_response.raise_for_status()
            poi_quote_response = client.post(grocery_path, headers=case_headers, json={**quote_request, **location})
            poi_quote_response.raise_for_status()
            city_quote, poi_quote = city_response.json(), poi_quote_response.json()
            summary = poi_quote["location_summary"]
            reported_factor = re.search(r"商圈系数\s*×?\s*(\d+(?:\.\d+)?)", summary)
            _assert(
                poi["name"] in summary and poi["district"] in summary and reported_factor is not None
                and math.isclose(float(reported_factor[1]), factor["effective_price_factor"], abs_tol=0.005),
                f"grocery did not use the POI factor: {summary}",
            )
            city_prices = {q["platform_id"]: q["estimated_basket_total"] for q in city_quote["platform_quotes"]}
            poi_prices = {q["platform_id"]: q["estimated_basket_total"] for q in poi_quote["platform_quotes"]}
            _assert(
                poi_prices.keys() == city_prices.keys() == _SHOPPING_PLATFORMS,
                "expected six platform quotes",
            )
            _assert(poi_prices != city_prices, f"platform quotes ignored the POI factor: {poi_prices}")

            status_response = client.get("/api/v1/data/status", headers=case_headers)
            status_response.raise_for_status()
            status = status_response.json()
            sources = status.get("source_counts")
            _assert(isinstance(sources, dict) and all(isinstance(count, int) and count >= 0 for count in sources.values()), "invalid source_counts")
            return f"dishes={len(dishes)}, 补买差额={len(shortages)}, {poi['name']} ×{factor['effective_price_factor']}, sources={len(sources)}"
        finally:
            clear_fridge()

    # -------------------------------------------------------------------------
    # Case 14: 6-Platform Best-Buy Strategy, Split Order & Best-Value Dishes
    # -------------------------------------------------------------------------
    def case_14_six_platform_best_value_and_split() -> str:
        bv_headers = {"x-wx-openid": f"{openid}_best_value_e2e"}
        bv_resp = client.get(
            "/api/v1/recipes/best-value",
            headers=bv_headers,
            params={"city": "深圳", "servings": 2, "limit": 5},
        )
        bv_resp.raise_for_status()
        bv = bv_resp.json()
        items = bv.get("items", [])
        _assert(len(items) >= 3, f"expected >= 3 best-value dishes, got {len(items)}")
        top = items[0]
        _assert(top["value_score"] > 0 and top["cheapest_platform_id"] is not None, f"top dish missing value/platform: {top}")
        _assert(top["estimated_checkout_payable_total"] > 0, f"top dish expected positive price: {top}")
        _assert(len(top.get("social_ratings", [])) >= 3, f"expected >= 3 social ratings, got {top.get('social_ratings')}")

        groc_resp = client.post(
            "/api/v1/grocery",
            headers=bv_headers,
            json={"city": "深圳", "recipe_ids": ["oss_hongshaorou", "oss_fanqiechaodan", "oss_qiaoshoudonggua"], "servings": 2},
        )
        groc_resp.raise_for_status()
        groc = groc_resp.json()
        strategy = groc.get("best_buy_strategy")
        _assert(isinstance(strategy, dict) and strategy.get("best_single_platform_id"), f"missing best_buy_strategy: {strategy}")
        _assert({quote["platform_id"] for quote in groc["platform_quotes"]} == _SHOPPING_PLATFORMS, "expected six platform quotes")
        return (
            f"top={top['name']}({top['value_score']:.1f}分@{top['cheapest_platform_name']}¥{top['estimated_checkout_payable_total']:.1f}), "
            f"strategy={strategy['recommended_mode']}(省¥{strategy['savings_vs_highest']:.1f})"
        )

    def case_15_dish_compare_and_grocery_checkin() -> str:
        case_openid = f"e2e_dish_compare_{uuid4().hex}"
        case_headers = {"x-wx-openid": case_openid}
        health = client.get("/health", headers=case_headers)
        health.raise_for_status()
        _assert(health.json()["openid"] == case_openid, "the service did not honor the isolated E2E OpenID")

        fridge_path = "/api/v1/fridge"
        initial = client.get(fridge_path, headers=case_headers)
        initial.raise_for_status()
        _assert(initial.json() == [], "the isolated E2E fridge must start empty")
        compare_path = "/api/v1/recipes/oss_tudouniunan/compare"
        menu = {"city": "深圳", "servings": 1, "menu_recipe_ids": ["oss_gongbaojiding"]}
        try:
            first = client.post(compare_path, headers=case_headers, json=menu)
            first.raise_for_status()
            quote = first.json()
            platforms = quote["platform_quotes"]
            _assert(len(platforms) == 6 and {p["platform_id"] for p in platforms} == _SHOPPING_PLATFORMS,
                    "expected six distinct shopping platforms")
            _assert(0 < quote["cheapest_checkout_cost"] < quote["highest_checkout_cost"], "invalid checkout range")
            reuse = quote["substitute_options"][0]
            _assert(reuse["from_ingredient_id"] == "beef_brisket" and reuse["to_name"] == "去骨鸡腿肉", "expected chicken thigh as the beef substitute")
            _assert(reuse["shared_in_menu"] and reuse["estimated_savings"] > 0, "missing shared menu savings")

            bought = [{"name": "猪里脊", "amount": 400, "unit": "g"}, {"name": "番茄", "amount": 500, "unit": "g"}]
            checkin = client.post("/api/v1/grocery/checkin-fridge", headers=case_headers, json={"items": bought})
            checkin.raise_for_status()
            inventory = client.get(fridge_path, headers=case_headers)
            inventory.raise_for_status()
            amounts = {item["name"]: item["amount"] for item in inventory.json()}
            _assert(amounts == {item["name"]: item["amount"] for item in bought}, "checked-in quantities were not stored")

            after = client.post(compare_path, headers=case_headers, json=menu)
            after.raise_for_status()
            after_quote = after.json()
            stocked = after_quote["substitute_options"][0]
            _assert(stocked["to_name"] == "猪里脊肉" and stocked["in_fridge"] and stocked["to_cost"] == 0, "fridge substitute did not take priority")
            _assert(stocked["estimated_savings"] == stocked["from_cost"], "fridge substitute must save the full purchase cost")
            _assert(all("番茄" not in p["clipboard_text"] for p in after_quote["platform_quotes"]), "stocked tomato stayed in the shopping keywords")
            return f"platforms={len(platforms)}, 平替立省 ¥{stocked['estimated_savings']:.2f}, 入库={len(amounts)}"
        finally:
            inventory = client.get(fridge_path, headers=case_headers)
            inventory.raise_for_status()
            for item in inventory.json():
                deleted = client.delete(f"{fridge_path}/{item['id']}", headers=case_headers)
                if deleted.status_code != 404:
                    deleted.raise_for_status()

    def case_16_blind_box_and_takeout_savings() -> str:
        case_headers = {"x-wx-openid": f"e2e_blind_box_{uuid4().hex}"}
        payload = {"budget": 30, "theme": "budget_challenge", "seed": 1}
        response = client.post("/api/v1/plans/blind-box", headers=case_headers, json=payload)
        response.raise_for_status()
        box = response.json()
        dish_ids = [dish["recipe_id"] for dish in box["dishes"]]
        _assert(box["theme"] == payload["theme"] and 2 <= len(set(dish_ids)) == len(dish_ids) <= 3, "invalid budget box dishes")
        payable = box["cheapest_payable_total"]
        _assert(box["within_budget"] and 0 <= payable <= 30, f"¥30 budget challenge checkout was ¥{payable:.2f}")
        _assert(math.isclose(box["budget_remaining"], 30 - payable, abs_tol=0.01), "incorrect budget remaining")

        response = client.post("/api/v1/grocery", headers=case_headers, json={"recipe_ids": dish_ids, "servings": box["servings"]})
        response.raise_for_status()
        grocery = response.json()
        strategy = grocery["best_buy_strategy"]
        _assert({quote["platform_id"] for quote in grocery["platform_quotes"]} == _SHOPPING_PLATFORMS, "expected six platform quotes")
        _assert(strategy["best_single_platform_id"] == box["cheapest_platform_id"], "cheapest platforms differ")
        _assert(strategy["best_single_payable_total"] == payable, "cheapest checkout totals differ")
        comparison = grocery["takeout_comparison"]
        _assert(comparison == box["takeout_comparison"] and comparison["self_cook_cost"] == payable, "takeout comparisons differ")
        saved = comparison["saved_vs_takeout"]
        _assert(saved > 0 and math.isclose(saved, comparison["estimated_takeout_cost"] - payable, abs_tol=0.01), "incorrect takeout savings")
        _assert(0 < comparison["saved_pct"] <= 100 and bool(comparison["fun_equivalent"]), "incomplete takeout savings details")
        _assert(0 < comparison["self_cook_calories"] < comparison["estimated_takeout_calories"], "invalid calorie comparison")
        return f"{len(dish_ids)} 道菜，{box['cheapest_platform_name']}实付 ¥{payable:.2f}，比外卖省 ¥{saved:.2f}"

    def case_17_price_trends_and_savings_badges() -> str:
        case_openid = f"e2e_price_trends_{uuid4().hex}"
        case_headers = {"x-wx-openid": case_openid}
        health = client.get("/health", headers=case_headers)
        health.raise_for_status()
        _assert(health.json()["openid"] == case_openid, "the service did not honor the isolated E2E OpenID")

        calibration = {"ingredient_name": "五花肉", "ingredient_id": "pork_belly", "pack_size": 400, "pack_unit": "g"}
        for pack_price in (16.0, 13.5):
            saved = client.post("/api/v1/prices/calibrations", headers=case_headers, json={**calibration, "pack_price": pack_price})
            saved.raise_for_status()

        response = client.get("/api/v1/prices/trends", headers=case_headers, params={"limit": 1})
        response.raise_for_status()
        trend, = response.json()
        expected_trend = {"prev_pack_price": 16.0, "price_delta": -2.5, "is_historical_low": True, "price_trend_label": "历史低价 · 降¥2.5"}
        _assert(trend["sample_count"] == 2 and trend["pack_price"] == 13.5, f"invalid observation history: {trend}")
        _assert({key: trend[key] for key in expected_trend} == expected_trend, f"unexpected price trend: {trend}")

        response = client.post("/api/v1/grocery", headers=case_headers, json={"recipe_ids": ["oss_hongshaorou"], "servings": 2})
        response.raise_for_status()
        pork = next(item for item in response.json()["items"] if item["ingredient_id"] == "pork_belly")
        _assert({key: pork[key] for key in expected_trend} == expected_trend, f"unexpected grocery trend: {pork}")

        log = {"servings": 2, "dish_names": ["本帮红烧肉"], "total_cost": 20, "consume_fridge": False}
        for _ in range(3):
            response = client.post("/api/v1/logs", headers=case_headers, json=log)
            response.raise_for_status()
        response = client.get("/api/v1/cooking-logs", headers=case_headers)
        response.raise_for_status()
        ledger = response.json()
        _assert(ledger["rank_title"] == "社区省钱达人" and ledger["estimated_takeout_saved"] == 108, f"unexpected savings rank: {ledger}")
        _assert(ledger["total_meals"] == 3 and ledger["calibrated_prices_count"] == 1, "incorrect ledger counts")
        badges = ledger["badges"]
        expected_badges = {"首次开火", "省钱破百", "省钱CEO", "比价猎手", "零浪费管家", "坚持自炊"}
        _assert(len(badges) == 6 and {badge["title"] for badge in badges} == expected_badges, f"unexpected badges: {badges}")
        _assert({badge["title"] for badge in badges if badge["unlocked"]} == {"首次开火", "省钱破百"}, "incorrect unlocked badges")
        share = ledger["share_summary_text"]
        _assert(all(text in share for text in ("晚饭吃啥", "开饭 3 次", "¥108.00", "社区省钱达人")), f"incorrect share text: {share}")
        return f"{trend['price_trend_label']}，{ledger['rank_title']}，解锁 2/6 枚勋章"

    def case_18_next_day_pickup_and_platform_inspire() -> str:
        case_headers = {"x-wx-openid": f"e2e_next_day_pickup_{uuid4().hex}"}
        response = client.post("/api/v1/grocery", headers=case_headers, json={"city": "深圳", "recipe_ids": ["oss_fanqiechaodan"]})
        response.raise_for_status()
        grocery = response.json()
        quotes = {quote["platform_id"]: quote for quote in grocery["platform_quotes"]}
        _assert(quotes.keys() == _SHOPPING_PLATFORMS, "expected six platform quotes")
        pickup = quotes["duoduo"]
        _assert(pickup["is_covered_in_city"] and pickup["fulfillment_mode"] == "next_day_pickup", "missing next-day pickup coverage")
        _assert("次日16点" in pickup["delivery_eta_label"] and "0门槛" in pickup["delivery_eta_label"], "incorrect next-day pickup label")
        _assert(pickup["delivery_threshold"] == pickup["base_delivery_fee"] == pickup["checkout_free_shipping_gap"] == 0, "pickup must have zero fees")
        payable = pickup["estimated_checkout_payable_total"]
        _assert(0 < payable == pickup["estimated_checkout_basket_total"], "pickup checkout must equal the packaging subtotal")
        strategy = grocery["best_buy_strategy"]
        instant = quotes[strategy["best_single_platform_id"]]
        _assert(instant["fulfillment_mode"] == "instant", "the single-platform recommendation must support instant delivery")
        _assert(all(quotes[leg["platform_id"]]["fulfillment_mode"] == "instant" for leg in strategy["split_legs"]), "split order used pickup")
        _assert(strategy["next_day_platform_id"] == "duoduo" and strategy["next_day_payable_total"] == payable, "missing next-day best-buy quote")
        savings = strategy["next_day_extra_savings"]
        _assert(savings > 0 and math.isclose(savings, strategy["best_single_payable_total"] - payable, abs_tol=0.01), "incorrect extra pickup savings")

        response = client.post("/api/v1/ai/inspire", headers=case_headers, json={"prompt": "两人想在朴朴超市买菜，不超过30块，来点快手家常菜"})
        response.raise_for_status()
        ai = response.json()
        parsed = ai["parsed_request"]
        _assert(parsed["budget_per_meal"] == 30 and ai["preferred_platform_id"] == "pupu", "AI did not parse the budget and preferred platform")
        recipe_ids = [dish["recipe_id"] for dish in ai["plan"]["days"][0]["dishes"]]
        _assert(bool(recipe_ids), "AI returned no dishes to quote")
        response = client.post("/api/v1/grocery", headers=case_headers, json={
            "recipe_ids": recipe_ids, "servings": ai["plan"]["servings"], "pantry_ingredients": parsed["pantry_ingredients"],
        })
        response.raise_for_status()
        pupu = next(quote for quote in response.json()["platform_quotes"] if quote["platform_id"] == "pupu")
        summary = ai["estimated_best_platform_summary"]
        _assert(ai["preferred_platform_name"] == pupu["platform_name"], "preferred platform name differs from the quote")
        _assert(f"{pupu['platform_name']}包装预估 ¥{pupu['estimated_checkout_payable_total']:.2f}" in summary, "AI summary differs from checkout")
        _assert(summary in ai["chef_message"], "chef message is missing the platform summary")
        return f"多多自提 ¥{payable:.2f}，额外省 ¥{savings:.2f}，AI 识别朴朴/¥30"

    def case_19_weekly_split_procurement_by_shelf_life() -> str:
        case_headers = {"x-wx-openid": f"e2e_procurement_{uuid4().hex}"}
        payload = {"recipe_ids": ["oss_suanrongshengcai", "oss_qingzhengluyu", "oss_suanlatudousi", "oss_hongshaorou"]}
        response = client.post("/api/v1/grocery", headers=case_headers, json={**payload, "plan_days": 5})
        response.raise_for_status()
        weekly = response.json()
        batches = {batch["batch_id"]: batch for batch in weekly["procurement_batches"]}
        _assert(list(batches) == ["buy_now", "midweek_topup"], f"unexpected weekly batches: {list(batches)}")
        items = {item["ingredient_id"]: item for item in weekly["items"]}
        for ingredient_id, days, batch_id in (
            ("lettuce", 2, "midweek_topup"), ("sea_bass", 1, "midweek_topup"), ("potato", 10, "buy_now"), ("pork_belly", 7, "buy_now"),
        ):
            item = items[ingredient_id]
            _assert(item["shelf_life_days"] == days and bool(item["storage_tip"]), f"missing storage guidance: {item['name']}")
            _assert(item["buy_batch"] == batch_id and item["name"] in batches[batch_id]["item_names"], f"wrong batch: {item['name']}")
        total = sum(batch["estimated_checkout_total"] for batch in batches.values())
        _assert(math.isclose(total, weekly["estimated_checkout_total"], abs_tol=0.01), "weekly batch totals differ from checkout")

        response = client.post("/api/v1/grocery", headers=case_headers, json={**payload, "plan_days": 1})
        response.raise_for_status()
        daily = response.json()
        _assert([batch["batch_id"] for batch in daily["procurement_batches"]] == ["buy_now"], "daily grocery must have one buy-now batch")
        _assert(all(item["buy_batch"] == "buy_now" and item["storage_tip"] for item in daily["items"]), "daily items need buy-now and storage advice")
        return "5 天分两批，生菜和鲈鱼周中补买，土豆和五花肉先买，单日统一采购"

    def case_20_protein_per_rmb_and_family_dietary_goals() -> str:
        case_headers = {"x-wx-openid": f"e2e_dietary_goals_{uuid4().hex}"}

        def ranked_dishes(goal: str) -> list[dict]:
            response = client.get(
                "/api/v1/recipes/best-value", headers=case_headers, params={"dietary_goal": goal, "city": "深圳", "servings": 2, "limit": 500},
            )
            response.raise_for_status()
            ranked = response.json()
            _assert(ranked["dietary_goal"] == goal and bool(ranked["items"]), f"missing {goal} ranking")
            return ranked["items"]

        protein_dishes = ranked_dishes("high_protein")
        ranks = [(dish["protein_per_rmb"], dish["value_score"]) for dish in protein_dishes]
        _assert(len(ranks) >= 3 and ranks == sorted(ranks, reverse=True), "high-protein ranking is out of order")
        for dish in protein_dishes:
            protein = dish["estimated_protein_grams"]
            _assert("高蛋白" in dish["dietary_tags"] or protein / 2 >= 12, f"{dish['name']} has too little protein")
            _assert(dish["protein_per_rmb"] == round(protein / max(dish["cheapest_dish_cost"], 1), 2), f"incorrect protein per RMB: {dish['name']}")

        for goal, tag, excluded in (
            ("gentle_family", "老少皆宜", {"oss_gongbaojiding", "oss_suanlatudousi", "oss_paocaidoufutang"}),
            ("low_carb", "控糖低碳", {"priv_kelejichi", "oss_hongshaorou", "oss_tudouniunan", "oss_suanrongfensixia", "priv_huotuichaofan"}),
        ):
            items = ranked_dishes(goal)
            _assert(all(tag in dish["dietary_tags"] for dish in items), f"missing {tag} in ranking")
            _assert(excluded.isdisjoint(dish["recipe_id"] for dish in items), f"{goal} ranking includes excluded dishes")
            response = client.post("/api/v1/plans/generate", headers=case_headers, json={"dietary_goal": goal})
            response.raise_for_status()
            dishes = response.json()["days"][0]["dishes"]
            _assert(bool(dishes) and all(tag in dish["dietary_tags"] for dish in dishes), f"plan ignored {goal}")

        response = client.post("/api/v1/plans/generate", headers=case_headers, json={"preset_id": "solo_quick"})
        response.raise_for_status()
        plan = response.json()
        _assert(plan["applied_preset"] == "solo_quick" and plan["servings"] == 1, "missing one-person preset defaults")
        dishes = plan["days"][0]["dishes"]
        _assert(bool(dishes) and all("15分钟快手" in dish["dietary_tags"] for dish in dishes), "solo preset did not pick quick dishes")
        return f"最高 {ranks[0][0]:.2f}g/元，家庭口味与低碳筛选生效，一人份 {len(dishes)} 道快手菜"

    def case_21_saved_money_saving_baskets() -> str:
        path = "/api/v1/baskets"
        name = f"E2E 菜篮 {uuid4().hex[:20]}"
        payload = {"name": name, "servings": 2, "recipe_ids": ["oss_fanqiechaodan", "oss_shousibaocai"], "note": "Case 21"}

        def list_baskets() -> list[dict]:
            response = client.get(path, headers=headers)
            response.raise_for_status()
            return response.json()

        try:
            response = client.post(path, headers=headers, json=payload)
            response.raise_for_status()
            created = response.json()
            _assert(all(created[key] == value for key, value in payload.items()), "saved basket differs from the submitted payload")
            _assert(not created["is_builtin"] and len(created["dish_names"]) == 2 and created["estimated_cost"] > 0, "incomplete custom basket")

            listed = list_baskets()
            _assert(created in listed, "created basket is missing from the list")
            builtins = [basket for basket in listed if basket["is_builtin"]]
            _assert(len(builtins) == 3 and listed[-3:] == builtins, "expected three built-in templates after the custom baskets")
            _assert(all(basket["dish_names"] and basket["estimated_cost"] > 0 for basket in builtins), "built-in template details are incomplete")
        finally:
            for basket in list_baskets():
                if not basket["is_builtin"] and basket["name"] == name:
                    deleted = client.delete(f"{path}/{basket['id']}", headers=headers)
                    deleted.raise_for_status()
                    _assert(deleted.json().get("ok") is True, f"failed to delete basket {basket['id']}")

        _assert(all(basket["id"] != created["id"] for basket in list_baskets()), "test basket remained after deletion")
        return f"3 套内置模板，自定义菜篮估价 ¥{created['estimated_cost']:.2f}，创建、查询和清理通过"

    def case_22_member_free_shipping_and_coupons() -> str:
        path = "/api/v1/grocery"
        case_headers = {"x-wx-openid": f"e2e_member_coupons_{uuid4().hex}"}
        menu = {"recipe_ids": ["oss_fanqiechaodan"], "servings": 2, "city": "上海"}
        benefits = {"hema": (.92, 5.0), "dingdong": (.96, 0.0)}

        def grocery(**offers: object) -> dict:
            response = client.post(path, headers=case_headers, json={**menu, **offers})
            response.raise_for_status()
            return response.json()

        baseline = grocery()
        discounted = grocery(member_platforms=list(benefits), platform_coupons={"hema": 5.0})
        before = {quote["platform_id"]: quote for quote in baseline["platform_quotes"]}
        quotes = {quote["platform_id"]: quote for quote in discounted["platform_quotes"]}
        _assert(set(before) == set(quotes) == _SHOPPING_PLATFORMS, "expected six platform quotes")
        for pid, (rate, coupon) in benefits.items():
            quote = quotes[pid]
            basket = quote["estimated_checkout_basket_total"]
            paid = quote["estimated_checkout_payable_total"]
            saved = before[pid]["estimated_checkout_payable_total"] - paid
            _assert(quote["member_benefit_applied"] and "免邮" in quote["benefit_summary"], f"{pid}: missing member benefit")
            _assert(quote["checkout_free_shipping_gap"] == 0 and quote["base_delivery_fee"] == 0, f"{pid}: shipping was not waived")
            _assert(math.isclose(paid, max(.01, basket * rate - coupon), abs_tol=.0051), f"{pid}: incorrect member and coupon payable")
            _assert(saved > 0 and math.isclose(quote["coupon_discount_amount"], saved), f"{pid}: incorrect savings")

        strategy = discounted["best_buy_strategy"]
        best_single = min(
            quote["estimated_checkout_payable_total"] for quote in quotes.values() if quote["is_covered_in_city"] and quote["fulfillment_mode"] == "instant"
        )
        _assert(strategy["best_single_payable_total"] == best_single, "single-platform recommendation did not use discounted payables")
        legs = strategy["split_legs"]
        member_legs = [leg for leg in legs if leg["platform_id"] in benefits]
        _assert(len(legs) == 2 and bool(member_legs), "expected two split legs using at least one member platform")
        for leg in member_legs:
            rate, coupon = benefits[leg["platform_id"]]
            expected = max(.01, leg["estimated_checkout_basket_total"] * rate - coupon)
            _assert(leg["delivery_fee"] == 0 and math.isclose(leg["estimated_checkout_payable_total"], expected, abs_tol=.0051), "incorrect member split leg")
        split_total = round(sum(leg["estimated_checkout_payable_total"] for leg in legs), 2)
        _assert(strategy["split_total_payable"] == split_total, "split recommendation did not use discounted payables")
        expected_mode = "split_order" if round(best_single - split_total, 2) >= .5 else "single_platform"
        _assert(strategy["recommended_mode"] == expected_mode, "split recommendation used the wrong savings threshold")
        for coupon in (-.01, 50.01):
            response = client.post(path, headers=case_headers, json={**menu, "platform_coupons": {"hema": coupon}})
            _assert(response.status_code == 422, f"expected invalid coupon to return 422, got {response.status_code}")
        return f"盒马会员叠券省 ¥{quotes['hema']['coupon_discount_amount']:.2f}，一站购 ¥{best_single:.2f} / 拆单 ¥{split_total:.2f}"

    def case_23_recipe_note_import_and_pricing() -> str:
        path = "/api/v1/recipes/private"
        case_headers = {"x-wx-openid": f"e2e_note_{uuid4().hex}"}
        text = (
            "【番茄肥牛滑蛋】\n食材：肥牛卷250g、番茄2个、鸡蛋3个、生抽1勺、盐适量\n"
            f"步骤：1.番茄切块炒出汁 2.下肥牛煮熟 3.淋入蛋液焖30秒\n备注：{case_headers['x-wx-openid']}"
        )
        response = client.post("/api/v1/recipes/import-note", headers=case_headers, json={"text": text, "source_platform": "xiaohongshu"})
        response.raise_for_status()
        result = response.json()
        recipe, recipe_id = result["recipe"], result["recipe"]["id"]
        try:
            _assert(result["saved"] and recipe_id.startswith("private_note_"), "import did not save a private recipe")
            _assert(recipe["name"] == "番茄肥牛滑蛋" and recipe["source_label"] == "小红书笔记导入", "missing title or source")
            items = {item["ingredient_id"]: item for item in recipe["ingredients"]}
            core = {"beef_roll", "tomato", "egg"}
            _assert(core <= items.keys() and all(items[key]["ref_price_per_unit"] > 0 for key in core), "core ingredients lack reference prices")
            _assert(items["beef_roll"]["amount"] == 250 and items["egg"]["amount"] == 3, "incorrect beef or egg amount")
            _assert(len(recipe["steps"]) >= 3 and result["dish"]["value_score"] > 0, "missing steps or value score")

            listed = client.get(path, headers=case_headers)
            listed.raise_for_status()
            _assert(any(item["id"] == recipe_id for item in listed.json()), "recipe is missing from the private catalog")
            grocery = client.post("/api/v1/grocery", headers=case_headers, json={"recipe_ids": [recipe_id], "servings": 2})
            grocery.raise_for_status()
            quotes = grocery.json()["platform_quotes"]
            _assert(len(quotes) == 6 and {quote["platform_id"] for quote in quotes} == _SHOPPING_PLATFORMS, "expected six platform quotes")
            _assert(all(quote["estimated_checkout_payable_total"] > 0 for quote in quotes), "expected six positive checkout quotes")
            _assert(all(any(dish["recipe_id"] == recipe_id for dish in quote["dish_quotes"]) for quote in quotes), "missing imported dish quotes")
        finally:
            deleted = client.delete(f"{path}/{recipe_id}", headers=case_headers)
            deleted.raise_for_status()
            _assert(deleted.json().get("ok") is True, "failed to delete the imported test recipe")

        listed = client.get(path, headers=case_headers)
        listed.raise_for_status()
        _assert(all(item["id"] != recipe_id for item in listed.json()), "test recipe remained after deletion")
        return f"{len(items)} 种食材、{len(recipe['steps'])} 步，六平台结算估价和私房菜清理通过"

    def case_24_wet_market_benchmark_and_nearby_markets() -> str:
        case_headers = {"x-wx-openid": f"e2e_wet_market_{uuid4().hex}"}
        grocery_response = client.post(
            "/api/v1/grocery", headers=case_headers,
            json={
                "recipe_ids": ["oss_hongshaorou", "oss_fanqiechaodan"], "servings": 2, "ready_to_cook_recipe_ids": ["oss_hongshaorou"],
            },
        )
        grocery_response.raise_for_status()
        grocery = grocery_response.json()
        benchmark = grocery["wet_market_benchmark"]
        _assert(bool(benchmark), "grocery list is missing a wet market benchmark")
        usage = sum(item["estimated_cost"] for item in grocery["items"] if not item["in_fridge"] and not item["is_pantry_staple"])
        prepared = sum(option["estimated_price"] for option in grocery["ready_to_cook_items"])
        best_instant = grocery["best_buy_strategy"]["best_single_payable_total"]
        loose = benchmark["loose_weight_total"]
        savings = benchmark["saves_vs_best_instant"]
        _assert(usage > 0 and prepared > 0 and loose == round(usage * .88 + prepared, 2), "incorrect loose-weight estimate")
        _assert(best_instant > 0 and benchmark["best_instant_payable_total"] == best_instant, "incorrect instant checkout comparison")
        _assert(savings == round(max(0.0, best_instant - loose), 2), "incorrect wet market savings")
        _assert(benchmark["worth_walking"] == (savings >= 4) and bool(benchmark["advice"]), "incorrect walking recommendation")

        path = "/api/v1/location/nearby-markets"
        nearby = client.get(path, headers=case_headers, params={"city": "上海", "lat": 31.212552, "lng": 121.457963})
        nearby.raise_for_status()
        markets = nearby.json()
        _assert(bool(markets), "nearby market lookup returned no places")
        _assert(all(
            item["name"] and item["coord_system"] == "GCJ-02" and -90 <= item["lat"] <= 90 and -180 <= item["lng"] <= 180
            for item in markets
        ), "invalid nearby market coordinates or name")
        if markets[0]["source"] == "builtin":
            distances = [item["distance_meters"] for item in markets]
            _assert(all(isinstance(distance, int) and distance >= 0 for distance in distances), "invalid offline market distance")
            _assert(distances == sorted(distances), "offline markets are missing distance ordering")
        _assert(client.get(path, headers=case_headers, params={"lat": 91}).status_code == 422, "invalid latitude was accepted")
        return f"散称 ¥{loose:.2f} / 即时达 ¥{best_instant:.2f}，附近菜市场 {len(markets)} 个"

    def case_25_live_ingredient_substitution_and_platform_recalc() -> str:
        case_headers = {"x-wx-openid": f"e2e_live_substitution_{uuid4().hex}"}
        beef_id, chicken_id = "oss_tudouniunan", "oss_gongbaojiding"
        context = {"city": "深圳", "servings": 1}
        compared = client.post(f"/api/v1/recipes/{beef_id}/compare", headers=case_headers, json={**context, "menu_recipe_ids": [chicken_id]})
        compared.raise_for_status()
        option = next((option for option in compared.json()["substitute_options"] if option["from_ingredient_id"] == "beef_brisket"), None)
        _assert(option is not None and option["to_name"] == "去骨鸡腿肉" and option["shared_in_menu"], "missing shared chicken thigh suggestion")

        path = "/api/v1/grocery"
        payload = {**context, "recipe_ids": [chicken_id, beef_id]}
        baseline_response = client.post(path, headers=case_headers, json=payload)
        baseline_response.raise_for_status()
        applied_response = client.post(path, headers=case_headers, json={
            **payload, "ingredient_substitutions": {option["from_ingredient_id"]: option["to_name"]},
        })
        applied_response.raise_for_status()
        baseline, grocery = baseline_response.json(), applied_response.json()
        items = grocery["items"]
        chickens = [item for item in items if item["ingredient_id"] == "chicken_thigh"]
        _assert(len(chickens) == 1 and all(item["ingredient_id"] != "beef_brisket" for item in items), "unmerged chicken or leftover beef")
        chicken = chickens[0]
        _assert(chicken["substituted_from"] == option["from_name"] and chicken["packs_needed"] == 1, "missing substitution source or duplicate packs")
        _assert(len(chicken["used_in_dishes"]) == 2 and chicken["name"] == option["to_name"], "replacement was not shared by the two dishes")

        before_quotes = {quote["platform_id"]: quote["estimated_checkout_payable_total"] for quote in baseline["platform_quotes"]}
        after_quotes = {quote["platform_id"]: quote["estimated_checkout_payable_total"] for quote in grocery["platform_quotes"]}
        _assert(before_quotes.keys() == after_quotes.keys() == _SHOPPING_PLATFORMS, "expected checkout quotes from all six platforms")
        _assert(all(0 < after_quotes[pid] < before_quotes[pid] for pid in _SHOPPING_PLATFORMS), "checkout did not decrease across all six platforms")
        before, after = baseline["best_buy_strategy"], grocery["best_buy_strategy"]
        _assert(bool(before["split_legs"]) and bool(after["split_legs"]), "missing split-order calculation")
        _assert(sum(leg["item_names"].count(chicken["name"]) for leg in after["split_legs"]) == 1, "split order did not reuse the merged chicken pack")
        previous_payable = min(before["best_single_payable_total"], before["split_total_payable"])
        current_payable = min(after["best_single_payable_total"], after["split_total_payable"])
        savings = grocery["applied_substitutions_savings"]
        _assert(savings == round(previous_payable - current_payable, 2) and savings > 0, "incorrect instant checkout savings")
        loose = grocery["wet_market_benchmark"]["loose_weight_total"]
        _assert(loose < baseline["wet_market_benchmark"]["loose_weight_total"], "wet market estimate did not decrease")
        clipboard = grocery["clipboard_summary_text"]
        _assert(chicken["name"] in clipboard and f"🔄 食材平替再省 ¥{savings:.2f}" in clipboard, "clipboard is missing the replacement or savings")
        return f"六平台重算，鸡腿肉合单 1 盒，即时达省 ¥{savings:.2f}，散称 ¥{loose:.2f}"

    def case_26_weekly_savings_report_and_top_dishes() -> str:
        path = "/api/v1/analytics/savings-report"
        case_headers = {"x-wx-openid": f"e2e_savings_report_{uuid4().hex}"}
        response = client.get(path, headers=case_headers)
        response.raise_for_status()
        empty = response.json()
        _assert(empty["weekly_meals"] == 0 and len(empty["daily_points"]) == 7, "expected a new ledger with seven zero points")
        for point in empty["daily_points"]:
            _assert(
                (point["meals"], point["self_cook_cost"], point["estimated_takeout_cost"], point["saved_amount"]) == (0, 0, 0, 0),
                "empty report contains a nonzero point",
            )

        for dishes, cost, rating in (
            (["番茄炒蛋", "手撕包菜"], 20, 5),
            (["番茄炒蛋", "手撕包菜", "排骨汤"], 40, 3),
            (["番茄炒蛋"], 30, 4),
        ):
            log = client.post("/api/v1/logs", headers=case_headers, json={
                "servings": 2, "dish_names": dishes, "total_cost": cost, "rating": rating, "consume_fridge": False,
            })
            log.raise_for_status()

        response = client.get(path, headers=case_headers)
        response.raise_for_status()
        report = response.json()
        points = report["daily_points"]
        last_day = date.fromisoformat(points[-1]["date"])
        expected_dates = [(last_day - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]
        _assert(report["days"] == 7 and [point["date"] for point in points] == expected_dates, "expected seven consecutive daily points")
        _assert(
            (report["weekly_meals"], report["weekly_spent"], report["weekly_saved"], report["avg_cost_per_meal"]) == (3, 90, 113, 30)
            and (report["monthly_meals"], report["monthly_spent"], report["monthly_saved"]) == (3, 90, 113),
            "incorrect weekly or monthly totals",
        )
        _assert(
            tuple(sum(point[key] for point in points) for key in ("meals", "self_cook_cost", "estimated_takeout_cost", "saved_amount")) == (3, 90, 203, 113)
            and all(point["saved_amount"] >= 0 for point in points),
            "incorrect chart amounts",
        )
        _assert(report["top_cooked_dishes"] == [
            {"dish_name": "番茄炒蛋", "count": 3, "avg_rating": 4.0},
            {"dish_name": "手撕包菜", "count": 2, "avg_rating": 4.0},
            {"dish_name": "排骨汤", "count": 1, "avg_rating": 3.0},
        ], "incorrect top dishes or ratings")
        _assert("自炊 3 顿" in report["fun_headline"], "headline is missing the weekly meal count")
        return f"7 日连续柱状图，自炊 3 顿省 ¥{report['weekly_saved']:.2f}，番茄炒蛋排名第一"

    def case_27_smart_fillers_and_catalog_sort() -> str:
        case_headers = {"x-wx-openid": f"e2e_smart_fillers_{uuid4().hex}"}
        for name, size, unit, price in (("番茄", 500, "g", 19.9), ("鸡蛋", 6, "个", 5.9)):
            response = client.post("/api/v1/prices/calibrations", headers=case_headers, json={
                "ingredient_name": name, "platform_id": "dingdong", "pack_size": size, "pack_unit": unit, "pack_price": price,
            })
            response.raise_for_status()

        def dingdong_quote(**params: object) -> dict:
            response = client.post("/api/v1/grocery", headers=case_headers, json={"recipe_ids": ["oss_fanqiechaodan"], **params})
            response.raise_for_status()
            return next(quote for quote in response.json()["platform_quotes"] if quote["platform_id"] == "dingdong")

        quote = dingdong_quote()
        gap, fee = quote["checkout_free_shipping_gap"], quote["base_delivery_fee"]
        fillers = quote["smart_fillers"]
        _assert((gap, fee) == (3.2, 3.5), "expected ¥3.20 checkout gap and ¥3.50 shipping fee")
        _assert([item["estimated_price"] for item in fillers] == [3.2, 4.5, 6.8], "expected the three closest packs, excluding eggs already in the basket")
        _assert(all(
            item["search_keyword"] and item["pack_label"] and item["fee_saved"] == fee
            and item["net_extra_cost"] == round(item["estimated_price"] - fee, 2) for item in fillers
        ), "incomplete filler details or incorrect net cost")
        _assert(fillers[0]["net_extra_cost"] < 0 and "凑单倒省" in fillers[0]["reason"], "missing the net-savings explanation")
        member = dingdong_quote(member_platforms=["dingdong"])
        _assert(member["member_benefit_applied"] and member["smart_fillers"] == [], "free-shipping member still received fillers")

        def catalog(**params: object) -> list[dict]:
            response = client.get("/api/v1/recipes", headers=case_headers, params={"cuisine": "家常菜", "max_minutes": 15, **params})
            response.raise_for_status()
            return response.json()

        def minutes(recipe: dict) -> float:
            return sum(step["duration_minutes"] for step in recipe["steps"])

        def reference_cost(recipe: dict) -> float:
            return sum(item["amount"] * item["ref_price_per_unit"] for item in recipe["ingredients"] if not item["is_pantry_staple"]) or math.inf

        fastest = catalog(sort_by="fastest", limit=6)
        times = [minutes(recipe) for recipe in fastest]
        _assert(len(times) == 6 and times == sorted(times) and times[-1] <= 15, f"15-minute or fastest filter mismatch: {times}")
        _assert(all(recipe["cuisine"] == "家常菜" for recipe in fastest), "catalog included another cuisine")
        tastes = [recipe["taste_score"] for recipe in catalog(sort_by="tastiest", limit=6)]
        _assert(len(tastes) == 6 and tastes == sorted(tastes, reverse=True), f"taste order mismatch: {tastes}")
        costs = [reference_cost(recipe) for recipe in catalog(sort_by="cheapest", limit=6)]
        _assert(len(costs) == 6 and costs == sorted(costs), f"reference-cost order mismatch: {costs}")
        _assert(catalog(sort_by="fastest", offset=3, limit=3) == fastest[3:], "offset was not applied to the sorted results")
        return f"差 ¥{gap:.2f}，{fillers[0]['name']}倒省 ¥{-fillers[0]['net_extra_cost']:.2f}，15 分钟家常菜支持三种排序及分页"

    def case_28_seasonal_produce_and_best_value_filter() -> str:
        case_headers = {"x-wx-openid": f"e2e_seasonal_{uuid4().hex}"}
        path = "/api/v1/seasonal/highlights"
        response = client.get(path, headers=case_headers, params={"month": 1, "limit": 4})
        response.raise_for_status()
        winter = response.json()
        _assert((winter["month"], winter["season_name"], winter["season_icon"]) == (1, "冬季", "❄️"), "expected January winter highlights")
        _assert({"白萝卜", "排骨", "豆腐"} <= set(winter["produce_names"]), "missing winter produce")
        dishes = winter["recommended_dishes"]
        _assert(len(dishes) == 4 and all(dish["seasonal_tag"] == "冬季应季平价" for dish in dishes), "missing tagged winter recommendations")
        _assert(client.get(path, headers=case_headers, params={"month": 13}).status_code == 422, "month=13 should return 422")

        response = client.get("/api/v1/recipes/best-value", headers=case_headers, params={"seasonal_only": True, "limit": 4})
        response.raise_for_status()
        seasonal = response.json()["items"]
        _assert(bool(seasonal) and all(dish["seasonal_tag"] for dish in seasonal), "seasonal ranking contains untagged dishes or is empty")

        response = client.post("/api/v1/grocery", headers=case_headers, json={
            "recipe_ids": ["oss_fanqiechaodan", "oss_suanrongshengcai", "oss_shousibaocai"],
        })
        response.raise_for_status()
        tags = {item["ingredient_id"]: item["seasonal_tag"] for item in response.json()["items"]}
        _assert(any(tags[key] == "当季平价" for key in ("tomato", "lettuce", "cabbage")), "grocery list is missing seasonal produce tags")
        _assert(tags["egg"] == "", "eggs should have an empty seasonal tag")
        return f"冬季食材 {len(winter['produce_names'])} 种、推荐 {len(dishes)} 道，当季榜单与采购标签通过"

    def case_29_platform_preferences_and_unit_prices() -> str:
        case_headers = {"x-wx-openid": f"e2e_platform_prefs_{uuid4().hex}"}
        packages = {"xiaoxiang": (500, 2), "dingdong": (400, 16), "hema": (500, 28), "qixian": (500, 28), "pupu": (500, 1), "duoduo": (500, 1)}
        response = client.post("/api/v1/prices/calibrate/batch", headers=case_headers, json={"items": [
            {"ingredient_name": "番茄", "platform_id": pid, "pack_size": size, "pack_unit": "g", "pack_price": price}
            for pid, (size, price) in packages.items()
        ]})
        response.raise_for_status()
        batch = response.json()
        _assert(batch["calibrated_count"] == len(packages) and len(batch["items"]) == len(packages), "batch calibration did not save all prices")

        params = {"recipe_ids": ["oss_fanqiechaodan"], "city": "上海", "pantry_ingredients": ["鸡蛋"]}
        response = client.post("/api/v1/grocery", headers=case_headers, json=params)
        response.raise_for_status()
        _assert(response.json()["best_buy_strategy"]["best_single_platform_id"] == "xiaoxiang", "expected Xiaoxiang to win before filtering")

        response = client.post("/api/v1/grocery", headers=case_headers, json={
            **params, "disabled_platforms": ["xiaoxiang", "duoduo"], "preferred_platforms": ["dingdong"],
        })
        response.raise_for_status()
        grocery = response.json()
        quotes = {quote["platform_id"]: quote for quote in grocery["platform_quotes"]}
        strategy = grocery["best_buy_strategy"]
        _assert(quotes["xiaoxiang"]["is_disabled"] and quotes["dingdong"]["is_preferred"], "missing platform settings on quotes")
        _assert(strategy["best_single_platform_id"] == "dingdong" and strategy["next_day_platform_id"] is None, "disabled platforms still recommended")
        _assert(grocery["wet_market_benchmark"]["best_instant_payable_total"] == 19.5, "incorrect active-platform benchmark")

        items = {item["ingredient_id"]: item for item in grocery["items"] + grocery["pantry_staples_folded"]}
        tomato = items["tomato"]
        _assert(tomato["cheapest_platform_id"] == "dingdong" and tomato["cheapest_pack_price"] == 16, "incorrect filtered ingredient price")
        _assert(tomato["unit_price_per_500g"] == tomato["platform_unit_prices_per_500g"]["dingdong"] == 20, "incorrect normalized jin price")
        _assert(tomato["unit_price_label"] == "约 ¥20.00/斤", "incorrect unit price label")
        for ingredient_id, expected in {
            "tomato": ("produce", "🥦 蔬菜果蔬", 1), "egg": ("meat_egg", "🥩 肉禽蛋奶", 2), "salt": ("pantry_other", "🧂 粮油调料", 5),
        }.items():
            item = items[ingredient_id]
            _assert((item["aisle_id"], item["aisle_label"], item["aisle_order"]) == expected, f"incorrect aisle for {ingredient_id}")
        return f"批量校准 {batch['calibrated_count']} 项，屏蔽后由叮咚胜出，番茄 {tomato['unit_price_label']}，货架分区通过"

    def case_30_timeline_dag_and_share_report() -> str:
        case_headers = {"x-wx-openid": f"e2e_timeline_share_{uuid4().hex}"}
        soup_id, stir_fry_id = "priv_yumipaigutang", "oss_fanqiechaodan"
        recipe_ids = [soup_id, stir_fry_id, "oss_shaguobaicaidoufubao"]
        grocery_ids = [*recipe_ids, "oss_qingzhengluyu"]
        response = client.get("/api/v1/recipes", headers=case_headers)
        response.raise_for_status()
        recipes = {recipe["id"]: recipe for recipe in response.json() if recipe["id"] in grocery_ids}
        _assert(recipes.keys() == set(grocery_ids), "missing seed recipes for Case 30")

        response = client.post("/api/v1/timeline", headers=case_headers, json={"recipe_ids": recipe_ids, "servings": 3})
        response.raise_for_status()
        timeline = response.json()
        nodes = timeline["nodes"]
        _assert(timeline["saved_minutes"] > 0 and timeline["orchestrated_total_minutes"] < timeline["serial_total_minutes"], "no parallel time savings")
        _assert(len(nodes) == sum(len(recipes[rid]["steps"]) for rid in recipe_ids), "timeline omitted or repeated steps")
        for rid in recipe_ids:
            dish_nodes = [node for node in nodes if node["recipe_id"] == rid]
            step_numbers = {step["instruction"]: step["step_no"] for step in recipes[rid]["steps"]}
            actual = [step_numbers.get(node["action"]) for node in dish_nodes]
            _assert(actual == sorted(step_numbers.values()), f"{rid} recipe steps out of order: {actual}")
            _assert(all(a["end_minute"] <= b["start_minute"] for a, b in zip(dish_nodes, dish_nodes[1:])), f"{rid} has overlapping dependencies")
        simmer = next(node for node in nodes if node["recipe_id"] == soup_id and node["phase"] == "parallel_cook")
        prep = next(node for node in nodes if node["recipe_id"] == stir_fry_id and node["phase"] == "prep")
        _assert(simmer["start_minute"] < prep["start_minute"] < prep["end_minute"] <= simmer["end_minute"], "quick prep missed the simmer window")

        response = client.post("/api/v1/grocery", headers=case_headers, json={
            "recipe_ids": grocery_ids, "servings": 3, "city": "广州", "district": "天河区", "poi_name": "珠江新城",
            "pantry_ingredients": ["鸡蛋"],
        })
        response.raise_for_status()
        grocery = response.json()
        report = grocery["share_battle_report_text"]
        strategy = grocery["best_buy_strategy"]
        takeout = grocery["takeout_comparison"]
        savings = max(0.0, strategy["highest_single_payable_total"] - takeout["self_cook_cost"])
        _assert({quote["platform_id"] for quote in grocery["platform_quotes"]} == _SHOPPING_PLATFORMS, "missing platform quotes")
        _assert(strategy["best_single_platform_name"] and strategy["split_legs"], "missing single or split strategy")
        expected = (
            "广州", "珠江新城", "3人份", "6 大平台", *(recipe["name"] for recipe in recipes.values()), strategy["best_single_platform_name"],
            f"一站购预估结算 ¥{strategy['best_single_payable_total']:.2f}", f"双平台拆单预估结算 ¥{strategy['split_total_payable']:.2f}",
            f"比最贵平台预计省 ¥{savings:.2f}", f"比外卖预计省 ¥{takeout['saved_vs_takeout']:.2f}", f"冰箱抵扣 ¥{grocery['saved_by_fridge_amount']:.2f}",
            "菜市场散称", "参考价", "各买菜小程序实时结算页为准",
        )
        _assert(all(fragment in report for fragment in expected), "incomplete grocery strategy or missing pricing note")
        aisles = ["🥦 蔬菜果蔬", "🥩 肉禽蛋奶", "🦐 水产海鲜", "🧈 豆菌菇类", "🧂 粮油调料"]
        lines = report.splitlines()
        _assert([line for line in lines if line in aisles] == aisles, "aisles missing or out of order")
        for item in grocery["items"]:
            if item["in_fridge"]:
                continue
            line = next((line for line in lines if line.startswith(f"□ {item['name']} ")), "")
            platform, unit_price = item["cheapest_platform_name"], item["unit_price_label"]
            _assert(
                bool(platform and unit_price and all(fragment in line for fragment in ("建议", platform, unit_price))),
                f"missing pack, platform or unit price for {item['name']}",
            )
        _assert("/斤" in report, "missing per-jin price")
        return f"同菜步骤无倒挂，并行省时 {timeline['saved_minutes']:g} 分钟，6 平台战报与 5 个货架分区通过"

    execute_case("Case 1", "Health & CloudRun OpenID", case_1_health_and_identity)
    execute_case("Case 2", "Lunchbox Nitrite Safety", case_2_lunchbox_safety)
    execute_case("Case 3", "6P Nonlinear & Wok Warn", case_3_banquet_scaling_and_wok)
    execute_case("Case 4", "Fridge & 6-Platform Quote", case_4_fridge_and_grocery)
    execute_case("Case 5", "Parallel Timeline Order", case_5_parallel_timeline)
    execute_case("Case 6", "AI Inspire NL Dispatch", case_6_ai_inspire)
    execute_case("Case 7", "AI Fridge Dish & Chef QA", case_7_ai_fridge_and_ask)
    execute_case("Case 8", "Persistence, UI & Metrics", case_8_persistence_ui_and_metrics)
    execute_case("Case 9", "My Fridge Stock & Expiry", case_9_my_fridge_inventory_and_expiry)
    execute_case("Case 10", "Price Calibration & Agent Export", case_10_price_calibration_and_agent_export)
    execute_case("Case 11", "Menu, Shared Fridge & Grocery", case_11_multi_menu_and_collab_edit)
    execute_case("Case 12", "Dynamic Location, MMR & Data Sync", case_12_dynamic_location_mmr_and_data_sync)
    execute_case("Case 13", "Fridge-Only, AMap POI & Multi-Source", case_13_fridge_only_amap_poi_and_multi_source)
    execute_case("Case 14", "6-Platform Best-Buy & Value Rank", case_14_six_platform_best_value_and_split)
    execute_case("Case 15", "Dish Compare, Substitutes & Fridge Check-in", case_15_dish_compare_and_grocery_checkin)
    execute_case("Case 16", "Blind Box & Takeout Savings", case_16_blind_box_and_takeout_savings)
    execute_case("Case 17", "Price Trends & Savings Badges", case_17_price_trends_and_savings_badges)
    execute_case("Case 18", "6-Platform Next-Day Pickup & AI Platform Inspire", case_18_next_day_pickup_and_platform_inspire)
    execute_case("Case 19", "Weekly Split Procurement by Shelf Life", case_19_weekly_split_procurement_by_shelf_life)
    execute_case("Case 20", "Protein-per-RMB & Family Dietary Goals", case_20_protein_per_rmb_and_family_dietary_goals)
    execute_case("Case 21", "Saved Money-Saving Baskets", case_21_saved_money_saving_baskets)
    execute_case("Case 22", "Member Free-Shipping & Coupon Simulator", case_22_member_free_shipping_and_coupons)
    execute_case("Case 23", "Recipe Note Import & 6-Platform Pricing", case_23_recipe_note_import_and_pricing)
    execute_case("Case 24", "Wet Market Benchmark & Nearby Markets", case_24_wet_market_benchmark_and_nearby_markets)
    execute_case("Case 25", "Live Ingredient Substitution & 6-Platform Recalc", case_25_live_ingredient_substitution_and_platform_recalc)
    execute_case("Case 26", "Weekly Savings Report & Top Dishes", case_26_weekly_savings_report_and_top_dishes)
    execute_case("Case 27", "Smart Free-Shipping Fillers & Multi-Dim Catalog Sort", case_27_smart_fillers_and_catalog_sort)
    execute_case("Case 28", "Seasonal Produce & Best-Value Filter", case_28_seasonal_produce_and_best_value_filter)
    execute_case("Case 29", "Platform Preferences, Unit Prices & Batch Calibration", case_29_platform_preferences_and_unit_prices)
    execute_case("Case 30", "Timeline Dependencies & Grocery Share Report", case_30_timeline_dag_and_share_report)
    execute_case("Case 31", "Fridge Batch & Profile Data Clear", lambda: case_31_fridge_batch_and_data_clear(client, openid))
    execute_case("Case 32", "Budget Recipe Swaps", lambda: case_32_budget_swaps(client, openid))
    execute_case("Case 33", "City Price Radar & Historical Low", lambda: case_33_price_radar(client))
    execute_case("Case 34", "Whole-Menu Budget Optimization", lambda: case_34_optimize_meal_budget(client))
    execute_case("Case 35", "Weekly Budget & Two-Batch Grocery Plan", lambda: case_35_weekly_budget_summary(client))
    execute_case("Case 36", "Multi-Filter Recipe Discovery", lambda: case_36_recipe_discovery_filters(client, openid))
    execute_case("Case 37", "City Price Index & Category Savings", lambda: case_37_city_price_index(client, openid))
    execute_case("Case 38", "Recipe Detail & Dynamic Serving Scaling", lambda: case_38_recipe_detail(client))
    execute_case("Case 39", "Recipe Favorites & Signature Dishes", lambda: case_39_favorites(client))
    execute_case("Case 40", "Frequent Groceries & Smart Restock", lambda: case_40_frequent_grocery(client))
    execute_case("Case 41", "Curated 120 Recipes, 52 Cities & Per-Item 6-Platform Compare", lambda: case_41_curated_recipes_and_prices(client))
    execute_case("Case 42", "Per-Dish Fridge Shortage, Offline Market Isolation & GCJ-02", lambda: case_42_per_dish_shortage_and_markets(client))
    execute_case("Case 43", "Blind-Box Platform Prefs & Curated Recipe Scaling", lambda: case_43_blind_box_prefs_and_recipe_scaling(client))
    execute_case("Case 44", "Idempotent Check-in, Atomic Fridge 409 & Multi-Day Split", lambda: case_44_idempotent_checkin_and_multi_day_split(client))
    execute_case("Case 45", "Piece-Weight Calibration, Unpriced Guard & 9.6/9.2 Discounts", lambda: case_45_pricing_regressions(client))

    return results


def case_31_fridge_batch_and_data_clear(client: httpx.Client, monitor_openid: str) -> str:
    openid = f"e2e_privacy_cleanup_v1_{uuid4().hex}"
    _assert(openid != monitor_openid, "privacy test requires a separate OpenID")
    headers = {"x-wx-openid": openid}
    identity = client.get("/health", headers=headers)
    _assert(identity.status_code == 200 and identity.json().get("openid") == openid, "privacy test OpenID was not honored")

    fridge_path = "/api/v1/fridge"
    items = [{"name": "番茄", "amount": 3, "unit": "颗"}, {"name": "鸡蛋", "amount": 6, "unit": "个"}, {"name": "嫩豆腐", "amount": 300, "unit": "g"}]
    try:
        batch = client.post(f"{fridge_path}/batch", headers=headers, json={"items": items})
        _assert(batch.status_code == 200, f"fridge batch status={batch.status_code}: {batch.text}")
        stocked = client.get(fridge_path, headers=headers)
        _assert(stocked.status_code == 200, f"fridge read status={stocked.status_code}")
        _assert(batch.json()["added_count"] == 3 and batch.json()["items"] == stocked.json(), "expected matching batch and saved inventory")
        _assert({item["name"]: item["amount"] for item in stocked.json()} == {item["name"]: item["amount"] for item in items}, "unexpected inventory")
    finally:
        cleared = client.request("DELETE", "/api/v1/profile/data", headers=headers, json={"confirm": True})
        _assert(cleared.status_code == 200, f"profile data clear status={cleared.status_code}: {cleared.text}")

    result = cleared.json()
    _assert(result["status"] == "cleared" and result["deleted_counts"]["fridge_items"] == 3, "expected 3 fridge items to be cleared")
    empty = client.get(fridge_path, headers=headers)
    _assert(empty.status_code == 200 and empty.json() == [], "temporary fridge was not emptied")
    return "临时 OpenID 批量入库 3 项，清除云端数据后冰箱为空"


def case_32_budget_swaps(client: httpx.Client, openid: str) -> str:
    recipe_id = "oss_qingzhengluyu"
    response = client.get(f"/api/v1/recipes/{recipe_id}/budget-swaps", headers={"x-wx-openid": openid}, params={"city": "上海"})
    _assert(response.status_code == 200, f"budget swaps status={response.status_code}: {response.text}")
    result = response.json()
    swaps = result["swaps"]
    _assert(result["original_recipe_id"] == recipe_id and 1 <= len(swaps) <= 3, "expected 1–3 sea bass swaps")
    for swap in swaps:
        _assert(swap["recipe_id"] != recipe_id and swap["catalog_category"] == "水产海鲜", f"unrelated swap: {swap}")
        _assert(0 < swap["estimated_cost"] < result["original_cost"] and swap["estimated_savings"] >= 0.50, f"invalid estimated savings: {swap}")
        _assert(bool(swap["cheapest_platform_name"]) and "预计省" in swap["swap_reason"], f"missing platform name or estimate wording: {swap}")
    best = swaps[0]
    return f"{len(swaps)} 道同类平替，{best['name']}在{best['cheapest_platform_name']}预计省 ¥{best['estimated_savings']:.2f}"


def case_33_price_radar(client: httpx.Client) -> str:
    openid = f"e2e_price_radar_{uuid4().hex}"
    headers = {"x-wx-openid": openid}
    health = client.get("/health", headers=headers)
    health.raise_for_status()
    _assert(health.json()["openid"] == openid, "the service did not honor the isolated radar OpenID")

    path = "/api/v1/prices/radar"
    params = {"city": "上海", "month": 7, "limit": 4}
    before = client.get(path, headers=headers, params=params)
    before.raise_for_status()
    _assert(before.json()["calibrated_count"] == 0, "new radar OpenID has existing calibrated signals")
    calibration = {"ingredient_name": "五花肉", "ingredient_id": "pork_belly", "platform_id": "xiaoxiang", "pack_size": 400, "pack_unit": "g"}
    calibration_id = None
    try:
        for price in (16.0, 13.5):
            saved = client.post("/api/v1/prices/calibrations", headers=headers, json={**calibration, "pack_price": price})
            saved.raise_for_status()
            calibration_id = saved.json()["id"]

        response = client.get(path, headers=headers, params=params)
        response.raise_for_status()
        radar = response.json()
        _assert((radar["city"], radar["month"], radar["calibrated_count"]) == ("上海", 7, 1), f"unexpected radar result: {radar}")
        low, *seasonal = radar["items"]
        _assert(low["signal_type"] == "calibrated_low" and low["is_calibrated"] and low["ingredient_name"] == "五花肉", "missing first historical low")
        _assert(low["current_pack_price"] == 13.5 and low["reference_high_price"] == 16.0 and low["drop_amount"] == 2.5, "incorrect calibrated prices")
        _assert(len(seasonal) == 3 and all(
            item["signal_type"] == "seasonal_value" and not item["is_calibrated"] and "预估" in item["tip"] for item in seasonal
        ), "missing same-city seasonal estimates")
        for item in radar["items"]:
            points = item["trend_points"]
            _assert(len(points) == 5 and all(math.isfinite(point) and point > 0 for point in points), f"invalid trend: {item}")
            _assert(points[-1] == item["current_pack_price"], "trend does not end at the current pack price")
            _assert(1 <= len(item["recommended_recipe_ids"]) == len(item["recommended_recipe_names"]) <= 2, f"missing recipe recommendations: {item}")
    finally:
        if calibration_id is not None:
            client.delete(f"/api/v1/prices/calibrations/{calibration_id}", headers=headers).raise_for_status()

    return "1 项实测历史低价置顶，3 项当季参考价均含 5 点走势与推荐菜谱"


def case_34_optimize_meal_budget(client: httpx.Client) -> str:
    headers = {"x-wx-openid": f"e2e_budget_optimize_{uuid4().hex}"}
    request = {
        "recipe_ids": ["oss_qingzhengluyu", "priv_yumipaigutang", "oss_xiangweixiaochaohuangniurou"],
        "city": "上海", "servings": 2, "include_next_day": True,
    }
    response = client.post("/api/v1/plans/optimize-budget", headers=headers, json={**request, "max_swaps": 2})
    response.raise_for_status()
    result = response.json()
    current_ids, optimized_ids = result["current_recipe_ids"], result["optimized_recipe_ids"]
    swaps = result["swaps"]
    _assert(current_ids == request["recipe_ids"] and len(optimized_ids) == len(set(optimized_ids)) == 3, "unexpected recipe IDs")
    _assert(1 <= len(swaps) <= 2 and all(swap["from_name"] and swap["to_name"] and "预计省" in swap["swap_reason"] for swap in swaps), "missing swaps")
    _assert(set(current_ids) - set(optimized_ids) == {swap["from_recipe_id"] for swap in swaps}, "swap sources differ from replaced dishes")
    _assert(set(optimized_ids) - set(current_ids) == {swap["to_recipe_id"] for swap in swaps}, "swap targets differ from added dishes")

    for prefix, ids in (("current", current_ids), ("optimized", optimized_ids)):
        grocery = client.post("/api/v1/grocery/list", headers=headers, json={**request, "recipe_ids": ids})
        grocery.raise_for_status()
        body = grocery.json()
        _assert({quote["platform_id"] for quote in body["platform_quotes"]} == _SHOPPING_PLATFORMS, "expected six platform quotes")
        payable = body["takeout_comparison"]["self_cook_cost"]
        strategy = body["best_buy_strategy"]
        if strategy["next_day_platform_id"]:
            payable = min(payable, strategy["next_day_payable_total"])
        _assert(result[f"{prefix}_payable_total"] == payable, f"{prefix} payable differs from grocery checkout")

    savings = result["estimated_savings"]
    _assert(savings == round(result["current_payable_total"] - result["optimized_payable_total"], 2) >= 1, "incorrect estimated savings")
    _assert("预估结算" in result["summary_note"] and "预计省" in result["summary_note"], "missing estimate wording")
    return f"换 {len(swaps)} 道菜预计省 ¥{savings:.2f}，六平台买菜清单复核结算价一致"


def case_35_weekly_budget_summary(client: httpx.Client) -> str:
    headers = {"x-wx-openid": f"e2e_weekly_budget_{uuid4().hex}"}
    request = {"city": "上海", "servings": 2}
    response = client.post("/api/v1/plans/generate", headers=headers, json={**request, "mode": "weekly"})
    response.raise_for_status()
    plan = response.json()
    summary = plan["weekly_budget_summary"]
    days, estimates = plan["days"], summary["daily_estimates"]
    _assert(summary["total_days"] == len(days) == len(estimates) == 5, "expected five dinner plans")
    _assert([day["day_label"] for day in estimates] == ["周一", "周二", "周三", "周四", "周五"], "unexpected weekday labels")
    recipe_ids: list[str] = []
    recipe_day_map: dict[str, int] = {}
    share = summary["weekly_share_plan_text"]
    for index, (day, estimate) in enumerate(zip(days, estimates, strict=True), start=1):
        names = [dish["name"] for dish in day["dishes"]]
        _assert(bool(names) and estimate["day_index"] == index and estimate["dish_names"] == names, f"invalid estimate for day {index}")
        line = next((line for line in share.splitlines() if line.startswith(estimate["day_label"])), "")
        _assert(all(name in line for name in names), f"missing shared dishes for day {index}")
        for dish in day["dishes"]:
            recipe_ids.append(dish["recipe_id"])
            recipe_day_map.setdefault(dish["recipe_id"], index)
    _assert(summary["total_dishes"] == len(recipe_ids), "weekly dish count differs from plan")

    response = client.post("/api/v1/grocery/list", headers=headers, json={
        **request, "recipe_ids": recipe_ids, "plan_days": len(days), "recipe_day_map": recipe_day_map,
    })
    response.raise_for_status()
    grocery = response.json()
    _assert({quote["platform_id"] for quote in grocery["platform_quotes"]} == _SHOPPING_PLATFORMS, "expected six grocery quotes")
    strategy = grocery["best_buy_strategy"]
    comparison = grocery["takeout_comparison"]
    checkout = comparison["self_cook_cost"]
    if strategy["next_day_platform_id"]:
        checkout = min(checkout, strategy["next_day_payable_total"])
    _assert(summary["estimated_week_checkout_total"] == checkout > 0, "weekly checkout differs from grocery checkout")
    _assert(summary["estimated_per_meal_cost"] == round(checkout / len(days), 2), "incorrect per-meal estimate")
    _assert(summary["estimated_per_person_per_meal"] == round(checkout / (len(days) * plan["servings"]), 2), "incorrect per-person estimate")
    _assert(summary["estimated_savings_vs_takeout"] == round(comparison["estimated_takeout_cost"] - checkout, 2), "incorrect takeout savings")
    batches = grocery["procurement_batches"]
    _assert([batch["batch_id"] for batch in batches] == ["buy_now", "midweek_topup"], "expected two procurement batches")
    for batch in batches:
        prefix = batch["batch_id"]
        _assert(summary[f"{prefix}_count"] == len(batch["item_names"]), f"incorrect item count for {prefix}")
        _assert(summary[f"{prefix}_total"] == batch["estimated_checkout_total"], f"incorrect pack subtotal for {prefix}")
        _assert(summary[f"{prefix}_preview"] == batch["item_names"][:5], f"incorrect preview for {prefix}")
    _assert(all(fragment in share for fragment in ("周初先买", "周中补买", "周三晚", "预估结算", "预计省", "参考价")), "missing share copy")
    return f"周一至周五晚饭排班通过，双批清单一致，人均每顿预估 ¥{summary['estimated_per_person_per_meal']:.2f}"


def case_36_recipe_discovery_filters(client: httpx.Client, openid: str) -> str:
    def catalog(**params: str | int) -> list[dict]:
        response = client.get("/api/v1/recipes", headers={"x-wx-openid": openid}, params={"source_type": "oss", "limit": 16, **params})
        response.raise_for_status()
        recipes = response.json()
        _assert(bool(recipes), f"no matching recipes for {params}")
        return recipes

    budget = catalog(max_cost=20, dietary_goal="high_protein", max_minutes=20)
    for recipe in budget:
        cost = sum(item["amount"] * item["ref_price_per_unit"] for item in recipe["ingredients"] if not item["is_pantry_staple"])
        protein = recipe["estimated_protein_grams"] / recipe["base_servings"]
        _assert(0 < cost <= 20, f"recipe {recipe['id']} exceeds the cost bounds: {cost}")
        _assert("高蛋白" in recipe["dietary_tags"] or protein >= 12, f"recipe {recipe['id']} misses the protein target")
        _assert(0 < sum(step["duration_minutes"] for step in recipe["steps"]) <= 20, f"recipe {recipe['id']} misses the time limit")

    ranked = catalog(sort_by="high_protein")
    grams = [recipe["estimated_protein_grams"] for recipe in ranked]
    _assert(grams == sorted(grams, reverse=True) and grams[-1] < grams[0], "expected descending protein amounts with distinct values")

    platforms = {"xiaohongshu": "小红书", "dianping": "大众点评", "xiachufang": "下厨房"}
    platform_matches = set()
    for source, label in platforms.items():
        matches = catalog(recommend_source=source)
        for recipe in matches:
            scores = {rating["source"]: rating["score"] for rating in recipe["social_ratings"] if rating["source"] in platforms}
            _assert(source in scores, f"recipe {recipe['id']} is missing its {label} score")
            _assert(recipe["source_label"].startswith(label) or scores[source] == max(scores.values()) >= 85, f"recipe {recipe['id']} mismatches {label}")
        platform_matches.add(frozenset(recipe["id"] for recipe in matches))
    _assert(len(platform_matches) == len(platforms), "expected distinct platform recommendation results")
    return f"20 元以内、20 分钟内的高蛋白菜谱命中 {len(budget)} 道，蛋白质降序与三平台口碑筛选通过"


def case_37_city_price_index(client: httpx.Client, openid: str) -> str:
    def city_index(city: str) -> tuple[dict, dict[str, dict], dict[str, dict]]:
        response = client.get("/api/v1/location/city-price-index", params={"city": city}, headers={"x-wx-openid": openid})
        response.raise_for_status()
        result = response.json()
        platforms = {item["platform_id"]: item for item in result["platforms"]}
        categories = {item["category_id"]: item for item in result["category_winners"]}
        _assert(result["city"] == city and result["price_index"] == round(result["combined_factor"] * 100), f"{city} index mismatch")
        _assert(len(result["platforms"]) == 6 and platforms.keys() == _SHOPPING_PLATFORMS, f"{city} should list six platforms")
        _assert(len(result["category_winners"]) == 4 and categories.keys() == {"produce", "meat_egg", "seafood", "tofu_mushroom"}, f"{city} category mismatch")
        covered = {pid for pid, item in platforms.items() if item["is_covered_in_city"] and item["fulfillment_mode"] == "instant"}
        _assert(result["covered_instant_count"] == len(covered), f"{city} instant delivery count mismatch")
        for item in categories.values():
            _assert(item["best_instant_platform_id"] in covered, f"{city} recommended a platform without instant delivery coverage")
            _assert(item["avg_unit_price_per_500g"] > 0 and bool(item["sample_items"]), f"{city} has no per-jin reference quote")
            _assert(0 <= item["next_day_savings_percent"] <= 100, f"{city} has an invalid next-day savings estimate")
        _assert(bool(result["mix_match_strategy"]) and "实时结算页" in result["disclaimer"], f"{city} savings guidance missing")
        return result, platforms, categories

    shanghai, sh_platforms, sh_categories = city_index("上海")
    guangzhou, gz_platforms, gz_categories = city_index("广州")
    _assert(shanghai["price_index"] > guangzhou["price_index"] > 100, "Shanghai and Guangzhou should have distinct above-baseline indices")
    _assert(not sh_platforms["pupu"]["is_covered_in_city"] and gz_platforms["pupu"]["is_covered_in_city"], "Pupu should cover Guangzhou only")
    _assert(sh_categories != gz_categories, "Shanghai and Guangzhou should have distinct category guidance")
    return f"上海指数 {shanghai['price_index']}，广州指数 {guangzhou['price_index']}，两城四类斤价、次日省钱估算及朴朴覆盖校验通过"


def case_38_recipe_detail(client: httpx.Client) -> str:
    headers = {"x-wx-openid": f"e2e_recipe_detail_{uuid4().hex}"}
    fridge_path = "/api/v1/fridge"
    recipe_id = "oss_fanqiechaodan"
    detail_path = f"/api/v1/recipes/{recipe_id}"

    stocked = client.post(fridge_path, headers=headers, json={"name": "番茄", "amount": 320, "unit": "g"})
    stocked.raise_for_status()
    try:
        details = []
        salt_amounts = []
        for servings in (2, 6):
            response = client.get(detail_path, headers=headers, params={"servings": servings, "city": "上海"})
            response.raise_for_status()
            detail = response.json()
            details.append(detail)
            _assert(detail["recipe_id"] == recipe_id and detail["servings"] == servings and detail["base_servings"] == 2, "wrong recipe or servings")
            ingredients = {item["ingredient_id"]: item for item in detail["scaled_ingredients"]}
            salt_amounts.append(ingredients["salt"]["scaled_amount"])
            tomato = ingredients["tomato"]
            _assert(tomato["in_fridge"] and tomato["name"] in detail["fridge_matched_names"], "tomato fridge match missing")
            _assert(
                [step["step_no"] for step in detail["steps"]] == [1, 2]
                and all(step["instruction"] and step["duration_minutes"] > 0 for step in detail["steps"]),
                "expected both cooking steps",
            )
            ratings = detail["platform_ratings"]
            _assert(sorted(rating["platform"] for rating in ratings) == sorted(["小红书", "大众点评", "下厨房"]), "expected three community ratings")
            _assert(all(0 < rating["score"] <= 100 and rating["badge"] and rating["reason"] for rating in ratings), "incomplete community rating")

        two, six = details
        salt_two, salt_six = salt_amounts
        _assert(salt_two < salt_six < 3 * salt_two, "salt should scale less than linearly")
        _assert(two["wok_warning"] is None and "分两锅" in (six["wok_warning"] or ""), "incorrect wok warning")
        _assert(0 < six["fridge_coverage_ratio"] < two["fridge_coverage_ratio"] < 1, "fridge coverage should fall for the larger batch")
    finally:
        deleted = client.delete(f"{fridge_path}/{stocked.json()['id']}", headers=headers)
        deleted.raise_for_status()

    return f"番茄炒蛋 2→6 人份，盐 {salt_two:g}→{salt_six:g}g，分锅提示、步骤、冰箱命中与三平台评分通过"


def case_39_favorites(client: httpx.Client) -> str:
    headers = {"x-wx-openid": f"e2e_favorites_{uuid4().hex}"}
    path = "/api/v1/favorites"
    tomato_eggs, mapo_tofu = "oss_fanqiechaodan", "oss_mapodoufu"
    saved_ids: set[str] = set()

    def save(recipe_id: str, **payload: str | bool) -> dict:
        response = client.post(f"{path}/{recipe_id}", headers=headers, json=payload)
        response.raise_for_status()
        saved_ids.add(recipe_id)
        return response.json()

    def favorites(**params: str | bool) -> list[dict]:
        response = client.get(path, headers=headers, params=params)
        response.raise_for_status()
        return response.json()

    def remove(recipe_id: str) -> None:
        response = client.delete(f"{path}/{recipe_id}", headers=headers)
        response.raise_for_status()
        saved_ids.remove(recipe_id)
        _assert(response.json() == {"ok": True}, f"favorite {recipe_id} was not removed")

    try:
        _assert(favorites() == [], "expected an empty favorites list for a new OpenID")
        saved = save(tomato_eggs)
        _assert(saved["recipe_id"] == tomato_eggs and saved["is_signature"] is False, "expected a regular favorite")
        signature = save(tomato_eggs, is_signature=True, note="少放盐")
        _assert(signature["is_signature"] and signature["note"] == "少放盐", "signature update did not persist")
        save(mapo_tofu)

        listed = favorites(city="上海")
        _assert([item["recipe_id"] for item in listed] == [tomato_eggs, mapo_tofu], "signature should precede the newer favorite")
        _assert(listed[0]["estimated_dish_cost"] > 0 and bool(listed[0]["cheapest_platform_name"]), "missing city reference price")
        _assert([item["recipe_id"] for item in favorites(signature_only=True)] == [tomato_eggs], "expected only the signature dish")

        remove(tomato_eggs)
        _assert([item["recipe_id"] for item in favorites()] == [mapo_tofu], "unexpected favorites after removing the signature dish")
        remove(mapo_tofu)
        _assert(favorites() == [], "expected no favorites after removal")
    finally:
        for recipe_id in saved_ids:
            client.delete(f"{path}/{recipe_id}", headers=headers).raise_for_status()

    return "收藏、拿手菜置顶、同城参考价、拿手菜筛选与取消收藏通过"


def case_40_frequent_grocery(client: httpx.Client) -> str:
    headers = {"x-wx-openid": f"e2e_frequent_grocery_{uuid4().hex}"}
    path = "/api/v1/grocery/frequent-items"
    fridge = "/api/v1/fridge"
    tomato_eggs = "oss_fanqiechaodan"

    def frequent() -> tuple[dict, dict[str, dict]]:
        response = client.get(path, headers=headers, params={"city": "上海"})
        response.raise_for_status()
        result = response.json()
        return result, {item["ingredient_name"]: item for item in result["items"]}

    try:
        baseline, defaults = frequent()
        _assert(baseline["personalized"] is False and {"鸡蛋", "番茄", "嫩豆腐"} <= defaults.keys(), "missing new-user defaults")

        for _ in range(2):
            response = client.post("/api/v1/logs", headers=headers, json={"dish_names": ["番茄炒蛋"], "recipe_ids": [tomato_eggs], "consume_fridge": False})
            response.raise_for_status()
        client.post("/api/v1/favorites/oss_mapodoufu", headers=headers, json={"is_signature": True}).raise_for_status()
        personalized, items = frequent()
        _assert(personalized["personalized"] and list(items)[0] == "嫩豆腐", "signature dish must lead the personalized list")
        _assert(items["番茄"]["frequency_count"] == 2 and "做过 2 次" in items["番茄"]["source_hint"], "cooking history was not applied")

        for platform, price in (("xiaoxiang", 1.60), ("pupu", 0.80), ("duoduo", 0.50)):
            response = client.post("/api/v1/prices/calibrations", headers=headers, json={
                "ingredient_name": "西红柿", "platform_id": platform, "pack_size": 250, "pack_unit": "g", "pack_price": price,
            })
            response.raise_for_status()
        before, items = frequent()
        tomato = items["番茄"]
        _assert(tomato["restock_priority"] == "restock_now" and not tomato["in_fridge_now"], "missing tomato must be marked for restock")
        _assert(tomato["cheapest_platform_id"] == "xiaoxiang" and tomato["estimated_pack_price"] == 1.60, "expected cheapest covered instant delivery")
        _assert(tomato["pack_label"] == "250g/份" and "3.20/斤" in tomato["unit_price_label"], "incorrect pack or unit price")
        _assert(tomato["aisle_id"] == "produce" and "蔬菜" in tomato["aisle_label"] and items["鸡蛋"]["aisle_id"] == "meat_egg", "incorrect aisles")

        added = client.post(fridge, headers=headers, json={"name": "西红柿", "amount": 500, "unit": "g", "shelf_life_days": 7})
        added.raise_for_status()
        stocked, items = frequent()
        _assert(list(items)[-1] == "番茄" and stocked["restock_count"] == before["restock_count"] - 1, "stocked item must move below restocks")
        tomato = items["番茄"]
        _assert(tomato["restock_priority"] == "stocked" and tomato["in_fridge_now"] and tomato["fridge_quantity_hint"] == "500g", "missing fridge stock")
        client.delete(f"{fridge}/{added.json()['id']}", headers=headers).raise_for_status()
        after, items = frequent()
        _assert(items["番茄"]["restock_priority"] == "restock_now" and after["restock_count"] == before["restock_count"], "restock did not resume")
    finally:
        client.post("/api/v1/profile/data/clear", headers=headers, json={"confirm": True}).raise_for_status()

    return "拿手菜与打卡排序、库存补货切换、同城即时达最低价、零售包装折算与货架分区通过"


def case_41_curated_recipes_and_prices(client: httpx.Client) -> str:
    headers = {"x-wx-openid": f"e2e_curated_recipes_{uuid4().hex}"}
    recipes_path = "/api/v1/recipes"
    recipe_name = "虎皮青椒炒蛋"
    response = client.get(recipes_path, headers=headers)
    response.raise_for_status()
    catalog_ids = {recipe["id"] for recipe in response.json()}
    _assert(len(catalog_ids) >= 120, f"expected at least 120 recipes, got {len(catalog_ids)}")

    response = client.get(recipes_path, headers=headers, params={"q": recipe_name})
    response.raise_for_status()
    recipe_id = next((recipe["id"] for recipe in response.json() if recipe["name"] == recipe_name), "")
    _assert(recipe_id in catalog_ids, f"recipe search did not find {recipe_name}")

    seasonings = []
    for servings in (2, 6):
        response = client.get(f"{recipes_path}/{recipe_id}", headers=headers, params={"servings": servings})
        response.raise_for_status()
        detail = response.json()
        _assert(detail["recipe_id"] == recipe_id and detail["servings"] == servings, f"wrong recipe or servings for {recipe_name}, {servings}p")
        ingredients = detail["scaled_ingredients"]
        mains = {item["ingredient_id"] for item in ingredients if item["is_pantry_staple"] is False and item["scaled_amount"] > 0}
        _assert({"green_pepper", "egg"} <= mains, f"{recipe_name}, {servings}p: missing green peppers or eggs")
        seasonings.append({item["ingredient_id"]: item for item in ingredients if item["is_pantry_staple"] is True})

    two, six = seasonings
    _assert(len(two) >= 3 and two.keys() == six.keys(), f"{recipe_name}: expected at least three matching seasonings for 2p and 6p")
    for ingredient_id, baseline in two.items():
        scaled = six[ingredient_id]
        base_amount, scaled_amount = baseline["scaled_amount"], scaled["scaled_amount"]
        _assert(
            baseline["unit"] == scaled["unit"] and 0 < base_amount < scaled_amount < 3 * base_amount,
            f"{recipe_name}, {ingredient_id}: unexpected scaling from {base_amount}{baseline['unit']} to {scaled_amount}{scaled['unit']}",
        )

    response = client.get("/api/v1/location/cities", headers=headers)
    response.raise_for_status()
    cities = {profile["name"] for profile in response.json()}
    _assert(len(cities) >= 52, f"expected at least 52 cities, got {len(cities)}")
    city = "珠海"
    _assert(city in cities, f"missing city profile for {city}")

    recipe_ids = [recipe_id, "oss_congshaonendoufu"]
    response = client.post("/api/v1/grocery/list", headers=headers, json={"city": city, "recipe_ids": recipe_ids, "servings": 2})
    response.raise_for_status()
    grocery = response.json()
    _assert(city in grocery["location_summary"], f"grocery list did not use {city}")
    _assert({dish["recipe_id"] for dish in grocery["dish_cost_breakdowns"]} == set(recipe_ids), "grocery list must price both dishes")
    _assert({quote["platform_id"] for quote in grocery["platform_quotes"]} == _SHOPPING_PLATFORMS, "missing platform quotes")
    buy_items = [item for item in grocery["items"] if not item["in_fridge"] and not item["is_pantry_staple"] and item["total_amount"] > 0]
    _assert(bool(buy_items), f"{city}: grocery list has no items to buy")
    for item in buy_items:
        prices, costs = item["platform_pack_prices"], item["platform_pack_costs"]
        valid = {pid for pid in _SHOPPING_PLATFORMS if 0 < prices.get(pid, 0) < math.inf and 0 < costs.get(pid, 0) < math.inf}
        _assert(len(valid) >= 3, f"{city}, {item['name']}: expected at least three valid pack prices and costs, got {len(valid)}")
        cheapest = item["cheapest_platform_id"]
        price = item["cheapest_pack_price"]
        _assert(
            cheapest in valid and price == costs[cheapest] and 0 < price <= item["max_pack_price"] < math.inf,
            f"{city}, {item['name']}: invalid lowest or highest pack cost (platform={cheapest}, min={price}, max={item['max_pack_price']})",
        )
    return f"{len(catalog_ids)} 菜谱，{len(two)} 项调料 2→6 人份非线性缩放，{len(cities)} 城，{city} {len(buy_items)} 项食材比价通过"


def case_42_per_dish_shortage_and_markets(client: httpx.Client) -> str:
    openid = f"e2e_dish_shortage_{uuid4().hex}"
    headers = {"x-wx-openid": openid}
    identity = client.get("/health", headers=headers)
    identity.raise_for_status()
    _assert(identity.json().get("openid") == openid, "dish shortage test OpenID was not honored")

    fridge_path = "/api/v1/fridge"
    recipe_ids = ["oss_xiarenzhengshuidan", "oss_xilanhuaxiaren"]
    try:
        client.post(fridge_path, headers=headers, json={"name": "虾仁", "amount": 100, "unit": "g"}).raise_for_status()
        response = client.post("/api/v1/grocery", headers=headers, json={"recipe_ids": recipe_ids, "servings": 2})
        response.raise_for_status()
        shrimp = next((item for item in response.json()["items"] if item["ingredient_id"] == "shrimp_meat"), None)
        _assert(shrimp is not None, "grocery list is missing shrimp")
        shortages = shrimp["dish_buy_amounts"]
        _assert(shortages == {"蒜香西兰花炒虾仁": 180}, f"expected steamed egg fully covered and 180g for broccoli shrimp, got {shortages}")
        _assert(shrimp["unit"] == "g" and shrimp["fridge_deducted_amount"] == 100, f"expected 100g of shrimp deducted, got {shrimp}")
    finally:
        client.post("/api/v1/profile/data/clear", headers=headers, json={"confirm": True}).raise_for_status()

    response = client.get(fridge_path, headers=headers)
    response.raise_for_status()
    _assert(response.json() == [], "temporary fridge was not emptied")

    city = "温州"
    response = client.get("/api/v1/location/factor", headers=headers, params={"city": city})
    response.raise_for_status()
    _assert(response.json()["coord_system"] == "GCJ-02", f"{city} location factor must use GCJ-02")

    markets_path = "/api/v1/location/nearby-markets"
    response = client.get(markets_path, headers=headers, params={"city": city})
    response.raise_for_status()
    markets = response.json()
    _assert(bool(markets) and all(
        market["city"].removesuffix("市") == city and market["coord_system"] == "GCJ-02" for market in markets
    ), f"expected local {city} markets in GCJ-02, got {markets}")

    unknown_city = "未收录测试市"
    response = client.get(markets_path, headers=headers, params={"city": unknown_city})
    response.raise_for_status()
    markets = response.json()
    _assert(isinstance(markets, list) and all(
        market["source"] == "amap_around" and market["city"].removesuffix("市") == unknown_city.removesuffix("市") for market in markets
    ), f"expected no offline markets or only same-city AMap markets for {unknown_city}, got {markets}")

    recipes_path = "/api/v1/recipes"
    response = client.get(recipes_path, headers=headers)
    response.raise_for_status()
    catalog_count = len({recipe["id"] for recipe in response.json()})
    _assert(catalog_count >= 140, f"expected at least 140 recipes, got {catalog_count}")

    # dietary_goal 是当前菜谱 API 的高蛋白筛选参数。
    response = client.get(recipes_path, headers=headers, params={"high_protein": True, "dietary_goal": "high_protein", "max_minutes": 15})
    response.raise_for_status()
    quick_recipes = response.json()
    quick_count = len({recipe["id"] for recipe in quick_recipes})
    _assert(quick_count >= 10, f"expected at least 10 high-protein recipes within 15 minutes, got {quick_count}")
    for recipe in quick_recipes:
        minutes = sum(step["duration_minutes"] for step in recipe["steps"])
        protein = recipe["estimated_protein_grams"] / recipe["base_servings"]
        _assert("高蛋白" in recipe["dietary_tags"] or protein >= 12, f"recipe {recipe['id']} misses the protein target")
        _assert(0 < minutes <= 15, f"recipe {recipe['id']} misses the 15-minute limit: {minutes}")
    return f"虾仁缺口 180g，温州 GCJ-02，菜谱 {catalog_count} / 高蛋白快手 {quick_count}"


def case_43_blind_box_prefs_and_recipe_scaling(client: httpx.Client) -> str:
    openid = f"e2e_blind_box_prefs_{uuid4().hex}"
    headers = {"x-wx-openid": openid}
    identity = client.get("/health", headers=headers)
    identity.raise_for_status()
    _assert(identity.json().get("openid") == openid, "blind box platform preferences test OpenID was not honored")

    blind_box_path = "/api/v1/plans/blind-box"
    context = {"city": "深圳", "servings": 2}
    payload = {**context, "theme": "budget_challenge", "seed": 42}
    try:
        response = client.post(blind_box_path, headers=headers, json=payload)
        response.raise_for_status()
        baseline_id = response.json()["cheapest_platform_id"]
        _assert(bool(baseline_id), "baseline blind box has no cheapest platform")

        disabled_platforms = [baseline_id]
        response = client.post(blind_box_path, headers=headers, json={**payload, "disabled_platforms": disabled_platforms})
        response.raise_for_status()
        box = response.json()
        platform_id = box["cheapest_platform_id"]
        _assert(bool(platform_id) and platform_id != baseline_id, f"expected an alternative to disabled platform {baseline_id}, got {platform_id}")
        recipe_ids = [dish["recipe_id"] for dish in box["dishes"]]
        response = client.post("/api/v1/grocery", headers=headers, json={
            **context, "recipe_ids": recipe_ids, "disabled_platforms": disabled_platforms,
        })
        response.raise_for_status()
        strategy = response.json()["best_buy_strategy"]
        _assert(strategy["best_single_platform_id"] == platform_id, "blind box and grocery cheapest platforms differ")
        _assert(strategy["best_single_payable_total"] == box["cheapest_payable_total"], "blind box and grocery cheapest checkout totals differ")

        response = client.post(blind_box_path, headers=headers, json={**payload, "disabled_platforms": sorted(_SHOPPING_PLATFORMS)})
        _assert(response.status_code == 200, f"all platforms disabled: status={response.status_code}: {response.text}")
        fallback = response.json()
        _assert(
            fallback["cheapest_platform_id"] is None and fallback["cheapest_platform_name"] == "",
            "blind box should not recommend a platform when all platforms are disabled",
        )
        _assert(fallback["takeout_comparison"]["self_cook_cost"] > 0, "blind box fallback is missing a positive self-cook cost")

        recipes_path = "/api/v1/recipes"
        recipe_name, recipe_id = "鱼香鸡蛋抱豆腐", "oss_yuxiangjidanbaodoufu"
        response = client.get(recipes_path, headers=headers, params={"q": recipe_name})
        response.raise_for_status()
        _assert(any(recipe["id"] == recipe_id for recipe in response.json()), f"recipe search did not find {recipe_name} ({recipe_id})")

        seasonings = []
        for servings in (2, 6):
            response = client.get(f"{recipes_path}/{recipe_id}", headers=headers, params={"servings": servings})
            response.raise_for_status()
            detail = response.json()
            _assert(detail["recipe_id"] == recipe_id and detail["servings"] == servings and detail["base_servings"] == 2, "wrong recipe or servings")
            seasonings.append({
                item["ingredient_id"]: item for item in detail["scaled_ingredients"] if item["is_pantry_staple"] is True and item["amount"] > 0
            })

        two, six = seasonings
        _assert(len(two) >= 3 and two.keys() == six.keys(), f"{recipe_name}: expected at least three matching quantified seasonings for 2p and 6p")
        log_factor = 1.0 + 0.65 * math.log(6 / 2)
        for ingredient_id, baseline in two.items():
            scaled = six[ingredient_id]
            base_amount, scaled_amount = baseline["scaled_amount"], scaled["scaled_amount"]
            _assert(
                baseline["unit"] == scaled["unit"] and baseline["scaling_type"] == scaled["scaling_type"] == "log"
                and 0 < base_amount < scaled_amount < 3 * base_amount and scaled_amount == round(base_amount * log_factor, 1),
                f"{recipe_name}, {ingredient_id}: unexpected scaling from {base_amount}{baseline['unit']} to {scaled_amount}{scaled['unit']}",
            )

        response = client.get("/api/v1/metrics", headers=headers)
        response.raise_for_status()
        recipe_count = response.json()["recipe_count"]
        _assert(recipe_count >= 1395, f"expected at least 1395 recipes, got {recipe_count}")
    finally:
        client.post("/api/v1/profile/data/clear", headers=headers, json={"confirm": True}).raise_for_status()

    return f"菜谱 {recipe_count}，{len(two)} 项调料缩放，盲盒买菜同价，全屏蔽兜底"


def case_44_idempotent_checkin_and_multi_day_split(client: httpx.Client) -> str:
    openid = f"e2e_checkin_split_{uuid4().hex}"
    headers = {"x-wx-openid": openid}
    identity = client.get("/health", headers=headers)
    identity.raise_for_status()
    _assert(identity.json().get("openid") == openid, "atomic check-in test OpenID was not honored")

    fridge_path, logs_path, grocery_path = "/api/v1/fridge", "/api/v1/logs", "/api/v1/grocery"

    def assert_checkin_state(stage: str, log_id: int, item_id: int) -> None:
        response = client.get(logs_path, headers=headers)
        response.raise_for_status()
        summary = response.json()
        log_ids = [log["id"] for log in summary["logs"]]
        _assert(
            summary["total_meals"] == 1 and log_ids == [log_id],
            f"{stage}: expected one log {log_id}, got total_meals={summary['total_meals']} and ids={log_ids}",
        )

        response = client.get(fridge_path, headers=headers)
        response.raise_for_status()
        stock = [(item["id"], item["amount"], item["unit"]) for item in response.json()]
        _assert(stock == [(item_id, 300, "g")], f"{stage}: expected only cucumber {item_id} with 300g left, got {stock}")

    try:
        response = client.post(fridge_path, headers=headers, json={"name": "黄瓜", "amount": 500, "unit": "g"})
        response.raise_for_status()
        item_id = response.json()["id"]
        payload = {
            "dish_names": ["拍黄瓜"],
            "consume_fridge": False,
            "client_request_id": uuid4().hex,
            "fridge_deductions": [{"item_id": item_id, "deduct_amount": 200, "expected_amount": 500}],
        }
        response = client.post(logs_path, headers=headers, json=payload)
        _assert(response.status_code == 200, f"check-in status={response.status_code}: {response.text}")
        log_id = response.json()["id"]
        assert_checkin_state("first check-in", log_id, item_id)

        response = client.post(logs_path, headers=headers, json=payload)
        _assert(response.status_code == 200, f"idempotent retry status={response.status_code}: {response.text}")
        _assert(response.json()["id"] == log_id, f"idempotent retry did not return log {log_id}: {response.text}")
        assert_checkin_state("idempotent retry", log_id, item_id)

        response = client.post(logs_path, headers=headers, json={**payload, "client_request_id": uuid4().hex})
        _assert(response.status_code == 409, f"stale expected_amount should return 409, got {response.status_code}: {response.text}")
        assert_checkin_state("409 conflict", log_id, item_id)

        recipe_id, servings = "oss_qingzhengluyu", 2
        response = client.get(f"/api/v1/recipes/{recipe_id}", headers=headers, params={"servings": servings})
        response.raise_for_status()
        sea_bass = [item for item in response.json()["scaled_ingredients"] if item["ingredient_id"] == "sea_bass"]
        _assert(len(sea_bass) == 1 and sea_bass[0]["scaled_amount"] > 0, "expected a positive single-meal sea bass amount")
        portion = (sea_bass[0]["scaled_amount"], sea_bass[0]["unit"])

        grocery_payload = {"recipe_ids": [recipe_id, recipe_id], "recipe_days": [1, 4], "plan_days": 5, "city": "上海", "servings": servings}
        response = client.post(grocery_path, headers=headers, json=grocery_payload)
        response.raise_for_status()
        batches = {batch["batch_id"]: batch["items"] for batch in response.json()["procurement_batches"]}
        for batch_id in ("buy_now", "midweek_topup"):
            amounts = [(item["amount"], item["unit"]) for item in batches.get(batch_id, []) if item["ingredient_id"] == "sea_bass"]
            _assert(amounts == [portion], f"{batch_id}: expected one sea bass portion {portion}, got {amounts}")

        response = client.post(grocery_path, headers=headers, json={**grocery_payload, "recipe_days": [1]})
        _assert(response.status_code == 422, f"mismatched recipe_days should return 422, got {response.status_code}: {response.text}")
    finally:
        cleared = client.request("DELETE", "/api/v1/user/data", headers=headers, json={"confirm": True})
        if cleared.status_code == 404:
            cleared = client.request("DELETE", "/api/v1/profile/data", headers=headers, json={"confirm": True})
        cleared.raise_for_status()

    return f"幂等 1 条，黄瓜 300g，409 回滚，鲈鱼双批各 {portion[0]:g}{portion[1]}，422"


def case_45_pricing_regressions(client: httpx.Client) -> str:
    openid = f"e2e_pricing_{uuid4().hex}"
    headers = {"x-wx-openid": openid}
    identity = client.get("/health", headers=headers)
    identity.raise_for_status()
    _assert(identity.json().get("openid") == openid, "计价回归临时 OpenID 未生效")

    def grocery(recipe_id: str, city: str, **options) -> dict:
        response = client.post("/api/v1/grocery", headers=headers, json={"recipe_ids": [recipe_id], "city": city, **options})
        response.raise_for_status()
        return response.json()

    try:
        response = client.post("/api/v1/prices/calibrate", headers=headers, json={
            "platform_id": "dingdong", "ingredient_name": "黄瓜", "pack_size": 2, "pack_unit": "根", "pack_price": 4.0,
        })
        response.raise_for_status()
        calibrated = grocery("oss_huangguamuerchaoxiaren", "上海", servings=8)
        cucumber = next((item for item in calibrated["items"] if item["ingredient_id"] == "cucumber"), {})
        amount = cucumber.get("total_amount", 0)
        _assert(cucumber.get("unit") == "g" and 750 <= amount <= 850, f"黄瓜采购需求应约为 800g，实际为 {cucumber}")
        _assert(
            (cucumber["price_source"], cucumber["pack_size"], cucumber["pack_unit"], cucumber["pack_label"]) == ("user_calibrated", 400, "g", "400g/2根"),
            f"黄瓜 2 根应换算为 400g 的校准包装，实际为 {cucumber}",
        )
        packs = cucumber["packs_needed"]
        pack_cost = cucumber["platform_pack_costs"].get("dingdong")
        _assert(packs == math.ceil(amount / 400) and packs >= 2, f"黄瓜 {amount:g}g 的叮咚包装数错误，实际为 {packs}")
        _assert(
            cucumber["platform_pack_prices"].get("dingdong") == 4.0 and pack_cost == cucumber["estimated_pack_cost"] == packs * 4.0,
            f"叮咚黄瓜 {packs} 份应计 ¥{packs * 4:.2f}，实际为 {pack_cost}",
        )

        ingredient = {"ingredient_id": "e2e-unpriced-beans", "name": "自家晒制杂豆", "category": "新鲜蔬菜", "amount": 250, "unit": "g", "ref_price_per_unit": 0}
        response = client.post("/api/v1/recipes/private", headers=headers, json={
            "id": f"{openid}_beans", "name": "私房杂豆", "cuisine": "家常菜", "category": "veg", "ingredients": [ingredient],
            "steps": [{"step_no": 1, "phase": "parallel_cook", "instruction": "煮至软熟"}],
        })
        response.raise_for_status()
        unpriced = grocery(response.json()["id"], "上海")
        strategy = unpriced["best_buy_strategy"]
        _assert(
            strategy["best_single_platform_id"] is None and strategy["next_day_platform_id"] is None and not strategy["split_legs"],
            f"缺价私房菜不应产生下单推荐，实际为 {strategy}",
        )
        _assert("已集齐" not in strategy["headline"] and "请校准实价" in strategy["reason"], f"缺价私房菜应提示校准实价，实际为 {strategy}")
        for quote in unpriced["platform_quotes"]:
            _assert(not quote["covers_full_order"] and "已集齐" not in quote["relay_instruction"], f"缺价平台误报齐单或库存，实际为 {quote}")
            if quote["is_covered_in_city"]:
                _assert("请校准实价" in quote["relay_instruction"], f"缺价平台应提示校准实价，实际为 {quote}")

        membership = grocery("oss_fanqiechaodan", "上海", member_platforms=["dingdong", "hema"])
        benefits = {quote["platform_id"]: quote["benefit_summary"] for quote in membership["platform_quotes"]}
        for platform, discount in (("dingdong", "9.6折"), ("hema", "9.2折")):
            benefit = benefits.get(platform, "")
            _assert(discount in benefit and "96折" not in benefit and "92折" not in benefit, f"{platform} 应显示 {discount}，实际为 {benefit}")

        benchmark = grocery("oss_fanqiechaodan", "乌鲁木齐")["wet_market_benchmark"]
        advice = (benchmark or {}).get("advice", "")
        _assert(
            "暂无可买齐的即时达报价" in advice and "散称预估" in advice and "仅差 ¥0.0" not in advice,
            f"乌鲁木齐应提示参考菜市场散称预估，实际为 {advice}",
        )
    finally:
        cleared = client.request("DELETE", "/api/v1/profile/data", headers=headers, json={"confirm": True})
        cleared.raise_for_status()

    counts = cleared.json()["deleted_counts"]
    _assert(counts.get("custom_recipes") == counts.get("price_observations") == 1, f"应清除 1 道私房菜和 1 条价格校准，实际为 {counts}")
    return f"400g/2根×{packs} ¥{pack_cost:g}，缺价待校准，9.6折/9.2折，散称参考"


def print_results_table(base_url: str, results: list[CaseResult]) -> bool:
    print(f"\n=== 晚饭吃啥 (wanfan-chisha) V1.0 E2E Verification @ {base_url} ===")
    scenario_width = max(26, max((_display_width(r.title) for r in results), default=0))
    sep = "+" + "-" * 10 + "+" + "-" * (scenario_width + 2) + "+" + "-" * 10 + "+" + "-" * 12 + "+" + "-" * 58 + "+"
    print(sep)
    header = (
        "| "
        + _pad("Case", 8)
        + " | "
        + _pad("Scenario", scenario_width)
        + " | "
        + _pad("Status", 8)
        + " | "
        + _pad("Latency", 10)
        + " | "
        + _pad("Verification Detail", 56)
        + " |"
    )
    print(header)
    print(sep)

    all_passed = True
    total_ms = 0.0
    for r in results:
        total_ms += r.latency_ms
        if not r.passed:
            all_passed = False
        status_str = "PASS" if r.passed else "FAIL"
        latency_str = f"{r.latency_ms:.1f} ms"
        detail_trimmed = _truncate_display(r.detail, 56)
        row = (
            "| "
            + _pad(r.case_id, 8)
            + " | "
            + _pad(r.title, scenario_width)
            + " | "
            + _pad(status_str, 8)
            + " | "
            + _pad(latency_str, 10)
            + " | "
            + _pad(detail_trimmed, 56)
            + " |"
        )
        print(row)
        if not r.passed:
            print(f"  [FAILURE DETAIL] {r.case_id}: {r.detail}")

    print(sep)
    passed_cnt = sum(1 for r in results if r.passed)
    verdict = "ALL PASSED" if all_passed else "FAILED"
    print(f"Summary: {passed_cnt}/{len(results)} scenarios passed ({verdict}) | Total suite time: {total_ms:.1f} ms\n")
    return all_passed


def run_continuous_monitor(client: httpx.Client, watch_seconds: int, interval: float, openid: str) -> bool:
    print(f"=== Continuous Health & Metrics Monitor (duration={watch_seconds}s, interval={interval}s) ===")
    deadline = time.monotonic() + watch_seconds
    sample_no = 0
    healthy_all = True

    while True:
        sample_no += 1
        ts = datetime.now(timezone.utc).strftime("%H:%M:%SZ")
        t0 = time.perf_counter()
        try:
            h_resp = client.get("/health", headers={"x-wx-openid": openid})
            m_resp = client.get("/api/v1/metrics")
            ping_ms = (time.perf_counter() - t0) * 1000.0

            if h_resp.status_code != 200 or m_resp.status_code != 200:
                healthy_all = False
                print(f"[{ts}] #{sample_no:02d} ALERT | health={h_resp.status_code} metrics={m_resp.status_code}")
            else:
                m = m_resp.json()
                errs = m.get("error_requests", 0)
                if errs > 0:
                    healthy_all = False
                llm_summary = ", ".join(f"{k}={v}" for k, v in list((m.get("llm_stats") or {}).items())[:5])
                print(
                    f"[{ts}] #{sample_no:02d} OK ({ping_ms:.1f}ms) | "
                    f"uptime={m.get('uptime_seconds', 0):.1f}s reqs={m.get('total_requests', 0)} "
                    f"errors={errs} avg_lat={m.get('avg_latency_ms', 0):.1f}ms "
                    f"recipes={m.get('recipe_count', 0)} logs={m.get('cooking_logs_count', 0)} | "
                    f"llm=({llm_summary})"
                )
        except Exception as exc:
            healthy_all = False
            print(f"[{ts}] #{sample_no:02d} ERROR | {type(exc).__name__}: {exc}")

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(interval, remaining))

    return healthy_all


def main() -> int:
    parser = argparse.ArgumentParser(
        description="晚饭吃啥 (wanfan-chisha) V1.0 端到端 45 场景验收与持续健康监控工具"
    )
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="目标服务根地址 (默认: http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--watch-seconds",
        type=int,
        default=0,
        help="0 表示单次运行完整 45 场景 E2E 验收后退出；>0 表示随后持续监控指定秒数",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=5.0,
        help="持续监控模式下的采样间隔秒数 (默认: 5.0)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        help="单次 HTTP 请求超时秒数 (默认: 20.0)",
    )
    parser.add_argument(
        "--openid",
        default="e2e_monitor_openid_v1",
        help="模拟微信云托管 x-wx-openid 隔离测试账号标识",
    )
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    with httpx.Client(base_url=base_url, timeout=args.timeout, follow_redirects=True) as client:
        results = run_e2e_suite(client, openid=args.openid)
        suite_ok = print_results_table(base_url, results)

        monitor_ok = True
        if args.watch_seconds > 0:
            monitor_ok = run_continuous_monitor(
                client,
                watch_seconds=args.watch_seconds,
                interval=max(0.5, args.interval),
                openid=args.openid,
            )

    return 0 if (suite_ok and monitor_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
