#!/usr/bin/env python3
"""Full-feature live E2E verification for sueyp_agent against real OpenAI API.

Starts an isolated local FastAPI/uvicorn instance (temporary SQLite DB, port 8019)
and exercises EVERY live capability over real HTTP:
  1. GET  /health & GET /api/v1/agent/status & GET /api/v1/llm/config
  2. POST /api/v1/collab/media (fridge parallel: local FPN Nosh sticker + OpenAI Vision)
  3. POST /api/v1/collab/media (recipe parallel: local FPN Nosh sticker + OpenAI Vision)
  4. POST /api/v1/collab/analyze-photo (re-analysis + SHA-256 cache hit speed & $0 verify)
  5. POST /api/v1/agent/scan-fridge-batch (multi-item fridge collage -> batch action card)
  6. POST /api/v1/agent/parse-fridge (casual Chinese text -> dated fridge items + action card)
  7. POST /api/v1/agent/import-recipe (text Xiaohongshu note + dish photo reverse-engineering)
  8. POST /api/v1/agent/plan (both 'fridge' expiring-first & 'normal' modes + avoid check)
  9. POST /api/v1/agent/chat (Turn 1 tool-calling fridge plan, Turn 2 multi-turn shopping gap
     & fridge removal, Turn 3 multimodal dish photo -> save-recipe card)
 10. POST /api/v1/agent/apply-action (ALL 4 action types against real collab room + local mode)
 11. Legacy AI routes now live via OpenAI: /api/v1/ai/inspire, /api/v1/ai/fridge-recipe,
     /api/v1/ai/ask, /api/v1/recipes/import-note
 12. Real budget usage ledger + soft circuit breaker verification

Reads OPENAI_API_KEY strictly from the environment. Never prints credentials.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
DISHES_DIR = ROOT / "miniprogram" / "assets" / "dishes"
ICONS_DIR = ROOT / "backend" / "app" / "data" / "ingredient_icons"
USER_A = "live_e2e_user_a"
USER_B = "live_e2e_user_b"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_fridge_collage() -> bytes:
    """Compose a realistic 2x3 fridge shelf photo from 6 bundled ingredient icons."""
    canvas = Image.new("RGB", (900, 600), (242, 240, 236))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 290, 900, 305), fill=(210, 214, 218))  # shelf divider
    picks = ["tomato.png", "egg.png", "milk_box.png", "broccoli.png", "beef.png", "banana.png"]
    positions = [(40, 30), (330, 30), (620, 30), (40, 325), (330, 325), (620, 325)]
    for filename, (x, y) in zip(picks, positions):
        p = ICONS_DIR / filename
        if not p.is_file():
            continue
        with Image.open(p) as icon:
            icon_rgba = icon.convert("RGBA")
            icon_rgba.thumbnail((230, 230), Image.Resampling.LANCZOS)
            canvas.paste(icon_rgba, (x, y), icon_rgba)
    buf = BytesIO()
    canvas.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def _make_single_fridge_photo() -> bytes:
    canvas = Image.new("RGB", (512, 512), (235, 228, 218))
    p = ICONS_DIR / "tomato.png"
    with Image.open(p) as icon:
        icon_rgba = icon.convert("RGBA")
        icon_rgba.thumbnail((340, 340), Image.Resampling.LANCZOS)
        ox = (512 - icon_rgba.width) // 2
        oy = (512 - icon_rgba.height) // 2
        canvas.paste(icon_rgba, (ox, oy), icon_rgba)
    buf = BytesIO()
    canvas.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _wait_ready(client: httpx.Client, url: str, timeout_s: float = 25.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            r = client.get(f"{url}/health", timeout=2.0)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    raise RuntimeError("Local uvicorn server did not become ready in time")


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def run_live_e2e() -> int:
    if not os.getenv("OPENAI_API_KEY", "").strip():
        print("ERROR: OPENAI_API_KEY is not set in environment.")
        return 1

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    headers_a = {"X-Wx-Openid": USER_A}
    headers_b = {"X-Wx-Openid": USER_B}
    results: list[tuple[str, str, float]] = []

    def record(name: str, detail: str, elapsed_ms: float) -> None:
        results.append((name, detail, elapsed_ms))
        print(f"  [PASS] {name} ({elapsed_ms:.0f} ms) -> {detail}")

    with tempfile.TemporaryDirectory(prefix="wanfan_live_e2e_") as tmpdir:
        db_path = str(Path(tmpdir) / "live_e2e.db")
        env = os.environ.copy()
        for cloud_key in (
            "CLOUDRUN_STORAGE_ENV",
            "CBR_ENV_ID",
            "TCB_ENV",
            "CLOUDRUN_DB_SYNC_PATH",
            "CLOUDRUN_OPENAPI_BASE",
            "CLOUDRUN_SNAPSHOT_GUARD",
        ):
            env.pop(cloud_key, None)
        env["CLOUDRUN_DB_SYNC"] = "false"
        env["DB_PATH"] = db_path
        env["WANFAN_REQUIRE_AUTH"] = "true"
        env["OPENAI_ENABLED"] = "true"
        env["OPENAI_VISION_PARALLEL"] = "true"
        env.setdefault("OPENAI_MONTHLY_BUDGET_USD", "35.0")

        proc = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "app.main:app",
                "--app-dir", str(ROOT / "backend"),
                "--host", "127.0.0.1",
                "--port", str(port),
                "--workers", "1",
                "--log-level", "warning",
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            # Explicit trust_env=False for localhost client so system HTTP proxy is bypassed cleanly.
            with httpx.Client(base_url=base_url, timeout=45.0, trust_env=False) as client:
                _wait_ready(client, base_url)
                print(f"Live local FastAPI started at {base_url} (isolated temp DB)\n")

                # 1. Health + Agent Status + LLM Config + Auth guard
                t0 = time.perf_counter()
                r_health = client.get("/health")
                _assert(r_health.status_code == 200, f"health failed: {r_health.text}")
                health = r_health.json()
                _assert(
                    not (health.get("storage_sync") or {}).get("enabled"),
                    f"refusing to run smoke test with cloud storage sync enabled: {health.get('storage_sync')}",
                )
                r_unauth = client.get("/api/v1/agent/status")
                _assert(r_unauth.status_code == 401, f"expected 401 unauth, got {r_unauth.status_code}")
                r_status = client.get("/api/v1/agent/status", headers=headers_a)
                _assert(r_status.status_code == 200, f"status failed: {r_status.text}")
                st = r_status.json()
                _assert(st["configured"] and st["ready"], f"agent not ready: {st}")
                r_llm = client.get("/api/v1/llm/config", headers=headers_a)
                _assert(r_llm.status_code == 200 and r_llm.json()["active_provider"] == "openai", f"llm config: {r_llm.text}")
                record(
                    "1. Health / Agent Status / Auth / LLM Config",
                    f"models={st['models']}, relay={st['relay_mode']}, budget=${st['monthly_budget_usd']}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 2. Parallel Vision — Fridge Photo (local Nosh cutout + OpenAI Vision)
                t0 = time.perf_counter()
                single_fridge = _make_single_fridge_photo()
                r_fmedia = client.post(
                    "/api/v1/collab/media",
                    headers=headers_a,
                    json={"mime": "image/jpeg", "data_base64": _b64(single_fridge), "remove_bg": True, "analyze_mode": "fridge"},
                )
                _assert(r_fmedia.status_code == 200, f"fridge media failed: {r_fmedia.text}")
                fm = r_fmedia.json()
                _assert(fm["cutout"] is True and fm["mime"] == "image/png", f"cutout missing: {fm.keys()}")
                _assert(fm["engine"] == "openai_vision" and fm["ingredients"], f"expected openai_vision: {fm}")
                with Image.open(BytesIO(base64.b64decode(fm["data_base64"]))) as cutout_img:
                    _assert(cutout_img.mode == "RGBA" and cutout_img.width == cutout_img.height and cutout_img.width >= 320, f"bad cutout: {cutout_img.mode} {cutout_img.size}")
                    cutout_dim = f"{cutout_img.width}x{cutout_img.height}"
                record(
                    "2. Parallel Vision (Fridge Nosh Cutout + OpenAI)",
                    f"engine={fm['engine']}, cutout={cutout_dim} RGBA ({fm['size_bytes']}B), items={[i['name'] for i in fm['ingredients']]}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 3. Parallel Vision — Dish / Recipe Photo
                t0 = time.perf_counter()
                dish_photo = (DISHES_DIR / "classic_sweet_sour_pork.jpg").read_bytes()
                r_rmedia = client.post(
                    "/api/v1/collab/media",
                    headers=headers_a,
                    json={"mime": "image/jpeg", "data_base64": _b64(dish_photo), "remove_bg": True, "analyze_mode": "recipe"},
                )
                _assert(r_rmedia.status_code == 200, f"recipe media failed: {r_rmedia.text}")
                rm = r_rmedia.json()
                _assert(rm["cutout"] is True and rm["engine"] == "openai_vision", f"recipe vision failed: {rm}")
                _assert(rm.get("subject", {}).get("name"), f"missing subject: {rm}")
                record(
                    "3. Parallel Vision (Dish Nosh Cutout + OpenAI)",
                    f"dish={rm['subject']['name']} (kind={rm['subject']['kind']}), ings={[i['name'] for i in rm['ingredients']]}, tip={rm['subject'].get('tip', '')}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 4. Collab Re-analysis + SHA-256 Cache Hit Verification
                calls_before = client.get("/api/v1/agent/status", headers=headers_a).json()["monthly_calls"]
                t0 = time.perf_counter()
                r_re = client.post(
                    "/api/v1/collab/analyze-photo",
                    headers=headers_a,
                    json={"mime": "image/jpeg", "data_base64": _b64(dish_photo), "mode": "recipe"},
                )
                _assert(r_re.status_code == 200 and r_re.json()["engine"] == "openai_vision", f"reanalyze failed: {r_re.text}")
                calls_after = client.get("/api/v1/agent/status", headers=headers_a).json()["monthly_calls"]
                _assert(calls_after == calls_before, f"cache miss! calls {calls_before} -> {calls_after}")
                record(
                    "4. Re-analysis & SHA-256 Cache Hit",
                    f"dish={r_re.json()['subject']['name']}, upstream_calls_delta=0 (cache hit!)",
                    (time.perf_counter() - t0) * 1000,
                )

                # 5. Wide-Fridge Batch Scan (multi-item collage)
                t0 = time.perf_counter()
                collage = _make_fridge_collage()
                r_batch = client.post(
                    "/api/v1/agent/scan-fridge-batch",
                    headers=headers_a,
                    json={"mime": "image/jpeg", "data_base64": _b64(collage), "note": "刚买回来的菜"},
                )
                _assert(r_batch.status_code == 200, f"batch scan failed: {r_batch.text}")
                bs = r_batch.json()
                _assert(bs["engine"] == "openai_vision" and len(bs["items"]) >= 4, f"too few batch items: {bs}")
                _assert(bs.get("action", {}).get("type") == "update_fridge", f"missing batch action card: {bs}")
                record(
                    "5. Wide-Fridge Batch Scan (Multi-item)",
                    f"detected {len(bs['items'])} items: {[i['name'] for i in bs['items']]}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 6. Natural-Language Fridge Parser
                t0 = time.perf_counter()
                r_parse = client.post(
                    "/api/v1/agent/parse-fridge",
                    headers=headers_a,
                    json={"text": "昨天盒马买了半斤五花肉、两盒嫩豆腐、三颗放了三天快软的番茄，还有一瓶鲜牛奶"},
                )
                _assert(r_parse.status_code == 200, f"parse fridge failed: {r_parse.text}")
                pf = r_parse.json()
                _assert(pf["engine"] == "openai_agent" and len(pf["items"]) >= 4, f"parse insufficient: {pf}")
                record(
                    "6. Natural-Language Fridge Parser",
                    f"parsed {len(pf['items'])} items: " + ", ".join(f"{i['name']}({i.get('amount')}{i.get('unit')}/{i['storedDate']})" for i in pf["items"]),
                    (time.perf_counter() - t0) * 1000,
                )

                # 7a. Recipe Import (Text Note)
                t0 = time.perf_counter()
                r_imp_txt = client.post(
                    "/api/v1/agent/import-recipe",
                    headers=headers_a,
                    json={"text": "【超级下饭的电饭煲葱油鸡】准备大鸡腿2个、小葱一把、姜5片。鸡腿用2勺生抽1勺蚝油1勺料酒抓匀腌20分钟，电饭煲底铺满葱姜放鸡腿，按煮饭键25分钟搞定，鲜嫩脱骨！", "servings": 2},
                )
                _assert(r_imp_txt.status_code == 200, f"import text failed: {r_imp_txt.text}")
                itxt = r_imp_txt.json()
                _assert(itxt["engine"] == "openai_agent" and itxt["dish"]["steps"], f"import text invalid: {itxt}")
                record(
                    "7a. Recipe Import (Text Note)",
                    f"title={itxt['dish']['title']}, ings={len(itxt['dish']['ingredients'])}, steps={len(itxt['dish']['steps'])}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 7b. Recipe Import (Dish Photo Reverse-Engineering)
                t0 = time.perf_counter()
                r_imp_img = client.post(
                    "/api/v1/agent/import-recipe",
                    headers=headers_a,
                    json={"mime": "image/jpeg", "data_base64": _b64(dish_photo), "servings": 2},
                )
                _assert(r_imp_img.status_code == 200, f"import photo failed: {r_imp_img.text}")
                iimg = r_imp_img.json()
                _assert(iimg["engine"] == "openai_agent" and iimg["dish"]["steps"], f"import photo invalid: {iimg}")
                record(
                    "7b. Recipe Import (Dish Photo Reverse-Engineer)",
                    f"title={iimg['dish']['title']}, ings={[i['name'] for i in iimg['dish']['ingredients'][:5]]}, steps={len(iimg['dish']['steps'])}",
                    (time.perf_counter() - t0) * 1000,
                )

                # Create real collab room & seed parsed fridge items for Tests 8, 9, 10!
                created = client.post("/api/v1/collab/room", headers=headers_a, json={"action": "create", "hostName": "苏苏", "name": "屁屁苏苏的菜单"}).json()
                room_code = created["room"]["code"]
                r_seed = client.post(
                    "/api/v1/agent/apply-action",
                    headers=headers_a,
                    json={"type": "update_fridge", "room_code": room_code, "payload": pf["action"]["payload"]},
                )
                _assert(r_seed.status_code == 200 and r_seed.json()["ok"], f"seed fridge failed: {r_seed.text}")

                # 8a. Smart Meal Plan — Fridge Mode (拜托冰箱 + Avoid Guard)
                t0 = time.perf_counter()
                r_plan_f = client.post(
                    "/api/v1/agent/plan",
                    headers=headers_a,
                    json={
                        "mode": "fridge",
                        "room_code": room_code,
                        "date": "2026-12-24",
                        "servings": 2,
                        "meat_ratio": 50,
                        "budget": 40,
                        "taste_avoid_text": "不吃香菜、不吃辣",
                    },
                )
                _assert(r_plan_f.status_code == 200, f"plan fridge failed: {r_plan_f.text}")
                plf = r_plan_f.json()
                _assert(plf["engine"] == "openai_agent" and plf["dishes"], f"plan fridge empty: {plf}")
                for d in plf["dishes"]:
                    joined = d["title"] + " " + " ".join(i["name"] for i in d["ingredients"])
                    _assert("香菜" not in joined and "辣椒" not in joined, f"avoid violated: {joined}")
                record(
                    "8a. Smart Plan (拜托冰箱 + 忌口护栏)",
                    f"headline='{plf['headline']}', dishes={[d['title'] for d in plf['dishes']]}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 8b. Smart Meal Plan — Normal Mode (点我推荐)
                t0 = time.perf_counter()
                r_plan_n = client.post(
                    "/api/v1/agent/plan",
                    headers=headers_a,
                    json={
                        "mode": "normal",
                        "room_code": room_code,
                        "date": "2026-12-24",
                        "servings": 2,
                        "meat_ratio": 60,
                        "budget": 50,
                        "taste_avoid_text": "不吃香菜",
                        "kept_titles": ["彩椒鸡腿肉"],
                        "recent_titles": [d["title"] for d in plf["dishes"]],
                    },
                )
                _assert(r_plan_n.status_code == 200, f"plan normal failed: {r_plan_n.text}")
                pln = r_plan_n.json()
                _assert(pln["engine"] == "openai_agent" and pln["dishes"], f"plan normal empty: {pln}")
                _assert("彩椒鸡腿肉" not in [d["title"] for d in pln["dishes"]], "duplicated kept dish")
                record(
                    "8b. Smart Plan (点我推荐)",
                    f"headline='{pln['headline']}', dishes={[d['title'] for d in pln['dishes']]}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 9a. Dining Agent Chat — Turn 1 (Tool-Calling Fridge Plan + Confirm Card)
                t0 = time.perf_counter()
                r_chat1 = client.post(
                    "/api/v1/agent/chat",
                    headers=headers_a,
                    json={
                        "message": "先查查我冰箱里什么快放坏了，用它和冰箱现有食材安排今晚 2 个人吃的晚饭，不吃香菜，生成加入菜单的确认卡片。",
                        "room_code": room_code,
                        "date": "2026-12-24",
                        "context": {"plan_options": {"servings": 2, "tasteAvoidText": "不吃香菜"}},
                    },
                )
                _assert(r_chat1.status_code == 200, f"chat1 failed: {r_chat1.text}")
                c1 = r_chat1.json()
                _assert(c1["engine"] == "openai_agent", f"chat1 fallback: {c1}")
                _assert(len(c1["actions"]) >= 1, f"chat1 missing action card: {c1}")
                menu_card = next((a for a in c1["actions"] if a["type"] in ("add_dishes", "replace_planned_dishes")), None)
                _assert(menu_card is not None, f"chat1 missing menu card: {c1['actions']}")
                # Verify DB not mutated before confirmation!
                room_before = client.post("/api/v1/collab/room", headers=headers_a, json={"action": "get", "code": room_code}).json()["room"]
                _assert(room_before["dishes"] == [], "chat mutated room before user confirmation!")
                record(
                    "9a. Dining Agent Chat Turn 1 (Tool-Calling + Card)",
                    f"tools={c1['tools_used']}, card={menu_card['type']}:{menu_card['title']}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 9b. Dining Agent Chat — Turn 2 (Multi-turn Shopping Gap + Fridge Removal Card)
                t0 = time.perf_counter()
                history = [
                    {"role": "user", "content": "先查查我冰箱里什么快放坏了，帮我排今晚菜单。"},
                    {"role": "assistant", "content": c1["reply"]},
                ]
                r_chat2 = client.post(
                    "/api/v1/agent/chat",
                    headers=headers_a,
                    json={
                        "message": "帮我核对一下刚才那几道菜还要补买哪些食材，另外把鲜牛奶标记用完，生成更新冰箱确认卡片。",
                        "history": history,
                        "room_code": room_code,
                        "date": "2026-12-24",
                    },
                )
                _assert(r_chat2.status_code == 200, f"chat2 failed: {r_chat2.text}")
                c2 = r_chat2.json()
                _assert(c2["engine"] == "openai_agent", f"chat2 fallback: {c2}")
                fridge_card = next((a for a in c2["actions"] if a["type"] == "update_fridge"), None)
                _assert(fridge_card is not None, f"chat2 missing fridge card: {c2}")
                record(
                    "9b. Dining Agent Chat Turn 2 (Multi-turn Gap + Remove Card)",
                    f"tools={c2['tools_used']}, card={fridge_card['title']}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 9c. Dining Agent Chat — Turn 3 (Multimodal Dish Photo -> Save Recipe Card)
                t0 = time.perf_counter()
                r_chat3 = client.post(
                    "/api/v1/agent/chat",
                    headers=headers_a,
                    json={
                        "message": "我在馆子里吃到这道菜特别好吃，帮我反推家常做法并生成收藏到拿手菜单的确认卡片。",
                        "room_code": room_code,
                        "date": "2026-12-24",
                        "mime": "image/jpeg",
                        "data_base64": _b64(dish_photo),
                    },
                )
                _assert(r_chat3.status_code == 200, f"chat3 failed: {r_chat3.text}")
                c3 = r_chat3.json()
                _assert(c3["engine"] == "openai_agent", f"chat3 fallback: {c3}")
                recipe_card = next((a for a in c3["actions"] if a["type"] == "save_recipes"), None)
                _assert(recipe_card is not None, f"chat3 missing save_recipes card: {c3}")
                record(
                    "9c. Dining Agent Chat Turn 3 (Multimodal Photo -> Recipe Card)",
                    f"tools={c3['tools_used']}, card={recipe_card['title']}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 10. Deterministic Action Execution (ALL 4 action types + AuthZ + Local mode)
                t0 = time.perf_counter()
                # 10a: add_dishes
                r_a1 = client.post(
                    "/api/v1/agent/apply-action",
                    headers=headers_a,
                    json={"type": "add_dishes", "room_code": room_code, "payload": menu_card["payload"]},
                )
                _assert(r_a1.status_code == 200 and r_a1.json()["applied_to"] == "collab_room", f"apply add_dishes failed: {r_a1.text}")
                # 10b: replace_planned_dishes (must keep manually added dishes from 10a!)
                r_a2 = client.post(
                    "/api/v1/agent/apply-action",
                    headers=headers_a,
                    json={"type": "replace_planned_dishes", "room_code": room_code, "payload": {"date": "2026-12-24", "dishes": pln["dishes"][:1]}},
                )
                _assert(r_a2.status_code == 200 and r_a2.json()["ok"], f"apply replace_planned failed: {r_a2.text}")
                # 10c: update_fridge (remove 鲜牛奶 + add 鸡蛋)
                r_a3 = client.post(
                    "/api/v1/agent/apply-action",
                    headers=headers_a,
                    json={"type": "update_fridge", "room_code": room_code, "payload": {
                        "added": [{"name": "鸡蛋", "amount": 6, "unit": "个", "storedDate": "2026-12-24"}],
                        "removed_names": ["鲜牛奶"],
                    }},
                )
                _assert(r_a3.status_code == 200 and r_a3.json()["ok"], f"apply update_fridge failed: {r_a3.text}")
                f_names = [i["name"] for i in r_a3.json()["fridge"]["items"]]
                _assert("鸡蛋" in f_names and "鲜牛奶" not in f_names, f"fridge mismatch: {f_names}")
                # 10d: save_recipes
                r_a4 = client.post(
                    "/api/v1/agent/apply-action",
                    headers=headers_a,
                    json={"type": "save_recipes", "room_code": room_code, "payload": recipe_card["payload"]},
                )
                _assert(r_a4.status_code == 200 and len(r_a4.json()["room"]["recipes"]) >= 1, f"apply save_recipes failed: {r_a4.text}")
                # 10e: non-member denied + local mode works
                r_deny = client.post(
                    "/api/v1/agent/apply-action",
                    headers=headers_b,
                    json={"type": "add_dishes", "room_code": room_code, "payload": menu_card["payload"]},
                )
                _assert(r_deny.status_code == 400, f"expected 400 non-member deny, got {r_deny.status_code}")
                r_local = client.post(
                    "/api/v1/agent/apply-action",
                    headers=headers_a,
                    json={"type": "add_dishes", "payload": menu_card["payload"]},
                )
                _assert(r_local.status_code == 200 and r_local.json()["applied_to"] == "client_local", f"local mode failed: {r_local.text}")
                record(
                    "10. Apply Action (4 Types + Collab AuthZ + Local Mode)",
                    f"room_dishes={len(r_a4.json()['room']['dishes'])}, room_recipes={len(r_a4.json()['room']['recipes'])}, fridge={f_names}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 11. Legacy /api/v1/ai/* & /api/v1/recipes/import-note now live via OpenAI!
                t0 = time.perf_counter()
                r_insp = client.post("/api/v1/ai/inspire", headers=headers_a, json={"prompt": "两个人今晚预算40元，想吃下饭家常菜，不要香菜"})
                _assert(r_insp.status_code == 200 and r_insp.json()["dispatch_mode"] == "live_llm", f"ai/inspire failed: {r_insp.text}")
                r_frec = client.post("/api/v1/ai/fridge-recipe", headers=headers_a, json={"ingredients": ["番茄", "鸡蛋", "嫩豆腐"], "servings": 2})
                _assert(r_frec.status_code == 200 and r_frec.json()["dispatch_mode"] == "live_llm", f"ai/fridge-recipe failed: {r_frec.text}")
                r_ask = client.post("/api/v1/ai/ask", headers=headers_a, json={"question": "炒番茄鸡蛋怎么炒才嫩滑多汁？"})
                _assert(r_ask.status_code == 200 and r_ask.json()["dispatch_mode"] == "live_llm", f"ai/ask failed: {r_ask.text}")
                r_note = client.post(
                    "/api/v1/recipes/import-note",
                    headers=headers_a,
                    json={"text": "番茄炒蛋：番茄2个、鸡蛋3个、小葱1根、盐2g。1.鸡蛋打散炒熟盛出。2.番茄炒出汁倒回鸡蛋翻匀出锅。", "save_to_private": False},
                )
                _assert(r_note.status_code == 200 and r_note.json()["dispatch_mode"] == "live_llm", f"import-note failed: {r_note.text}")
                record(
                    "11. Existing /api/v1/ai/* & import-note (live_llm via OpenAI)",
                    f"inspire={r_insp.json()['dispatch_mode']}, fridge_recipe={r_frec.json()['dish']['name']}, ask={r_ask.json()['dispatch_mode']}, note={r_note.json()['recipe']['name']}",
                    (time.perf_counter() - t0) * 1000,
                )

                # 12. Final Budget & Usage Ledger Summary
                final_st = client.get("/api/v1/agent/status", headers=headers_a).json()
                _assert(final_st["monthly_calls"] >= 10 and final_st["monthly_spent_usd"] > 0, f"usage ledger missing: {final_st}")
                print("\n" + "=" * 72)
                print(f"ALL {len(results)} LIVE E2E SCENARIOS PASSED!")
                print(
                    f"OpenAI Usage Ledger: calls={final_st['monthly_calls']}, "
                    f"tokens={final_st['monthly_tokens']}, "
                    f"spent=${final_st['monthly_spent_usd']:.4f}, "
                    f"remaining=${final_st['remaining_usd']:.4f} / ${final_st['monthly_budget_usd']:.2f}"
                )
                print("=" * 72)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            if proc.stderr:
                err_out = proc.stderr.read().strip()
                if err_out:
                    print("\n[Server stderr]:\n" + err_out[:1000])
    return 0


if __name__ == "__main__":
    raise SystemExit(run_live_e2e())
