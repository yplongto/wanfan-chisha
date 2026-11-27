#!/usr/bin/env python3
"""
晚饭吃啥 (wanfan-chisha) V1.0 — 端到端 8 大核心场景验收 & 持续健康指标监控脚本

用法示例:
  1. 单次执行全量 8 大业务与技术场景强断言验收 (CI / 发版门禁):
     python3 scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000

  2. 完成 8 场景验收后，进入持续健康与大模型网关指标巡检循环 (例如持续 60 秒，每 5 秒采样一次):
     python3 scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000 --watch-seconds 60 --interval 5
"""
from __future__ import annotations

import argparse
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

import httpx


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
            pids == {"xiaoxiang", "dingdong", "hema"},
            f"expected 3 platform quotes xiaoxiang/dingdong/hema, got {pids}",
        )
        return f"fridge_hits={fridge_hits}, saved=¥{saved_amt:.2f}, platforms={sorted(pids)}"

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
        _assert(r_scan.status_code == 200 and len(r_scan.json()["added"]) == 1, "fridge scan-image failed")

        groc = client.post(
            "/api/v1/grocery",
            headers=f_headers,
            json={"recipe_ids": ["oss_hongshaorou", "oss_qingjiaorousi"], "servings": 2},
        ).json()
        pork = next(i for i in groc["items"] if i["ingredient_id"] == "pork_belly")
        _assert(pork["fridge_deducted_amount"] == 200.0 and pork["total_amount"] == 330.0, f"partial deduction mismatch: {pork}")
        return f"items={len(r_scan.json()['items'])}, top={items[0]['name']}({items[0]['freshness']}), pork_buy={pork['total_amount']}g"

    execute_case("Case 1", "Health & CloudRun OpenID", case_1_health_and_identity)
    execute_case("Case 2", "Lunchbox Nitrite Safety", case_2_lunchbox_safety)
    execute_case("Case 3", "6P Nonlinear & Wok Warn", case_3_banquet_scaling_and_wok)
    execute_case("Case 4", "Fridge & 3-Platform Quote", case_4_fridge_and_grocery)
    execute_case("Case 5", "Parallel Timeline Order", case_5_parallel_timeline)
    execute_case("Case 6", "AI Inspire NL Dispatch", case_6_ai_inspire)
    execute_case("Case 7", "AI Fridge Dish & Chef QA", case_7_ai_fridge_and_ask)
    execute_case("Case 8", "Persistence, UI & Metrics", case_8_persistence_ui_and_metrics)
    execute_case("Case 9", "My Fridge Stock & Expiry", case_9_my_fridge_inventory_and_expiry)

    return results


def print_results_table(base_url: str, results: list[CaseResult]) -> bool:
    print(f"\n=== 晚饭吃啥 (wanfan-chisha) V1.0 E2E Verification @ {base_url} ===")
    sep = "+" + "-" * 10 + "+" + "-" * 28 + "+" + "-" * 10 + "+" + "-" * 12 + "+" + "-" * 58 + "+"
    print(sep)
    header = (
        "| "
        + _pad("Case", 8)
        + " | "
        + _pad("Scenario", 26)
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
            + _pad(r.title, 26)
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
        description="晚饭吃啥 (wanfan-chisha) V1.0 端到端 8 场景验收与持续健康监控工具"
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
        help="0 表示单次运行完整 8 场景 E2E 验收后退出；>0 表示随后持续监控指定秒数",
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
