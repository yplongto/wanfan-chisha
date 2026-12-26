"""Tool-Calling Family Dining Agent with read-only grounding and confirmable Action Cards.

Design invariants:
- Chat turns NEVER mutate user menus, recipes, or fridge stock directly. Instead,
  write proposals are emitted as structured, validated Action Cards that the user
  explicitly confirms via `apply_agent_action`.
- All room/fridge persistence flows through `collab_rooms.handle_collab_action` so
  permissions, size limits, media references, and COS backup sync remain single-owner.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from app import collab_rooms, openai_agent
from app.db_sync import schedule_sync
from app.pricing import ingredient_key

_LOG = logging.getLogger(__name__)
_CHINA_TZ = timezone(timedelta(hours=8))
_MAX_TOOL_ROUNDS = 4
_AGENT_CHAT_DEADLINE_SECONDS = 21.0
_ACTION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")
_IDEMPOTENCY_LOCK = threading.Lock()
_IDEMPOTENCY_INITIALIZED_DBS: set[tuple[str, int, int]] = set()
_PANTRY_STAPLES = frozenset((
    "盐", "食用盐", "食盐", "油", "食用油", "植物油", "花生油", "菜籽油", "橄榄油", "香油",
    "生抽", "老抽", "酱油", "料酒", "醋", "香醋", "陈醋", "白醋", "白糖", "白砂糖", "冰糖",
    "淀粉", "生粉", "胡椒粉", "黑胡椒", "白胡椒", "花椒", "八角", "桂皮", "香叶", "鸡精", "味精",
    "蚝油", "豆瓣酱", "葱", "小葱", "大葱", "姜", "生姜", "蒜", "大蒜", "大蒜子", "葱姜蒜", "清水", "水",
))

_AGENT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_fridge_inventory",
            "description": "读取当前家庭冰箱的全部库存（含放入日期、已放天数与临期优先标记）。",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_menu_and_recipes",
            "description": "读取目标日期的当前菜单、近期已吃过的菜品历史以及用户的拿手菜库。",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_shopping_gap",
            "description": "对比计划使用的食材清单与当前冰箱库存，列出哪些已覆盖、哪些需要补买以及大致预算。",
            "parameters": {
                "type": "object",
                "properties": {
                    "ingredient_names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "需要核对的食材名称列表",
                    },
                },
                "required": ["ingredient_names"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_menu_dishes",
            "description": "生成一张「加入/更新菜单」确认卡片供用户一键应用到菜单中（不会直接覆盖用户锁定菜品）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["add", "replace_planned"],
                        "description": "add=追加菜品到当天菜单；replace_planned=替换当天AI推荐菜并保留手加/置顶菜",
                    },
                    "date": {"type": "string", "description": "YYYY-MM-DD 目标日期，留空则用当前选中日期"},
                    "headline": {"type": "string", "description": "卡片副标题（25字以内，说明搭配或清冰箱思路）"},
                    "dishes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "category": {"type": "string", "enum": ["meat", "mixed", "veg", "soup"]},
                                "reason": {"type": "string"},
                                "matched_fridge_items": {"type": "array", "items": {"type": "string"}},
                                "estimated_cost_yuan": {"type": "number"},
                                "ingredients": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "name": {"type": "string"},
                                            "amount": {"type": ["number", "null"]},
                                            "unit": {"type": "string"},
                                        },
                                        "required": ["name"],
                                    },
                                },
                                "steps": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "phase": {"type": "string", "enum": ["prep", "marinate", "active_fry", "parallel_cook", "wait"]},
                                            "text": {"type": "string"},
                                            "minutes": {"type": "integer"},
                                        },
                                        "required": ["text"],
                                    },
                                },
                            },
                            "required": ["title", "ingredients"],
                        },
                    },
                },
                "required": ["mode", "headline", "dishes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_fridge_update",
            "description": "生成一张「更新冰箱库存」确认卡片（支持批量放入新食材或标记已用完食材）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "description": "简短说明本次冰箱变更"},
                    "added": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "amount": {"type": ["number", "null"]},
                                "unit": {"type": "string"},
                                "days_ago": {"type": "integer"},
                                "remark": {"type": "string"},
                                "kind": {"type": "string", "enum": ["生活用品", "食材"]},
                                "category": {"type": "string"},
                                "status": {"type": "string", "description": "不确定时标记 review，用户明确复核后才可传 verified"},
                            },
                            "required": ["name"],
                        },
                    },
                    "removed_names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要标记为用完/移除的冰箱食材名",
                    },
                },
                "required": ["summary"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_save_recipe",
            "description": "生成一张「收藏到拿手菜单」确认卡片（适合菜谱导入或拍外食反推做法）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string"},
                    "recipes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "category": {"type": "string", "enum": ["meat", "mixed", "veg", "soup"]},
                                "remark": {"type": "string"},
                                "ingredients": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "name": {"type": "string"},
                                            "amount": {"type": ["number", "null"]},
                                            "unit": {"type": "string"},
                                        },
                                        "required": ["name"],
                                    },
                                },
                                "steps": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "phase": {"type": "string", "enum": ["prep", "marinate", "active_fry", "parallel_cook", "wait"]},
                                            "text": {"type": "string"},
                                            "minutes": {"type": "integer"},
                                        },
                                        "required": ["text"],
                                    },
                                },
                            },
                            "required": ["title", "ingredients"],
                        },
                    },
                },
                "required": ["summary", "recipes"],
            },
        },
    },
]


def _today_iso() -> str:
    return datetime.now(_CHINA_TZ).date().isoformat()


def _annotate_fridge(items: list[dict[str, Any]], today_iso: str) -> list[dict[str, Any]]:
    today_date = date.fromisoformat(today_iso)
    annotated: list[dict[str, Any]] = []
    for raw in items[:80]:
        if not isinstance(raw, dict):
            continue
        if raw.get("category") == "生活用品" or raw.get("kind") == "生活用品" or raw.get("status") == "review":
            continue
        name = str(raw.get("name") or "").strip()
        if not name or openai_agent._HOUSEHOLD_NAME_RE.search(name):
            continue
        stored = str(raw.get("storedDate") or raw.get("stored_at") or "").strip()[:10]
        days_stored: int | None = None
        if stored:
            try:
                days_stored = max(0, (today_date - date.fromisoformat(stored)).days)
            except ValueError:
                days_stored = None
        annotated.append({
            "name": name,
            "amount": raw.get("amount"),
            "unit": str(raw.get("unit") or ""),
            "storedDate": stored,
            "days_stored": days_stored,
            "expiring_soon": days_stored is not None and days_stored >= 3,
            "remark": str(raw.get("remark") or ""),
        })
    annotated.sort(key=lambda it: (-(it["days_stored"] if it["days_stored"] is not None else -1), it["name"]))
    return annotated


def load_agent_context(
    db_path: str,
    openid: str,
    *,
    room_code: str | None = None,
    fridge_room_code: str | None = None,
    target_date: str | None = None,
    client_context: dict[str, Any] | None = None,
    fridge_scope: Literal["auto", "local", "personal_cloud", "room"] = "auto",
) -> dict[str, Any]:
    """Load real collaborative room & fridge context with explicit fridge_scope consistency."""
    today = _today_iso()
    if target_date is not None and not isinstance(target_date, str):
        raise ValueError("日期参数格式无效。")
    if room_code is not None and not isinstance(room_code, str):
        raise ValueError("房间邀请码格式无效。")
    if fridge_room_code is not None and not isinstance(fridge_room_code, str):
        raise ValueError("冰箱房间邀请码格式无效。")
    day = (target_date or "").strip() or today
    client = client_context if isinstance(client_context, dict) else {}
    code = (room_code or "").strip().upper()
    fridge_code = (fridge_room_code if fridge_room_code is not None else code).strip().upper()
    raw_scope = fridge_scope if fridge_scope in ("auto", "local", "personal_cloud", "room") else "auto"
    if raw_scope == "auto":
        ctx_scope = client.get("fridge_scope") or client.get("fridgeScope")
        if ctx_scope in ("local", "personal_cloud", "room"):
            raw_scope = ctx_scope
    effective_fridge_scope = raw_scope if raw_scope != "auto" else ("room" if fridge_code else "personal_cloud")
    room_data: dict[str, Any] | None = None
    fridge_raw: list[dict[str, Any]] = []

    if code:
        try:
            res = collab_rooms.handle_collab_action(db_path, openid, {"action": "get", "code": code})
            if not res.get("error") and isinstance(res.get("room"), dict):
                room_data = res["room"]
        except Exception as error:
            _LOG.debug("Agent room read skipped (%s)", type(error).__name__)

    if effective_fridge_scope == "local":
        if isinstance(client.get("fridge_items"), list):
            fridge_raw = client["fridge_items"]
    elif effective_fridge_scope == "room" and fridge_code:
        fridge_read_ok = False
        try:
            fres = collab_rooms.handle_collab_action(db_path, openid, {"action": "getFridge", "code": fridge_code})
            if not fres.get("error") and isinstance(fres.get("room"), dict):
                fridge_raw = list(fres["room"].get("items") or [])
                fridge_read_ok = True
        except Exception as error:
            _LOG.debug("Agent room fridge read skipped (%s)", type(error).__name__)
        if not fridge_read_ok and isinstance(client.get("fridge_items"), list):
            fridge_raw = client["fridge_items"]
    elif effective_fridge_scope == "personal_cloud" and openid:
        fridge_read_ok = False
        try:
            fres = collab_rooms.handle_collab_action(db_path, openid, {"action": "getFridge"})
            if not fres.get("error") and isinstance(fres.get("room"), dict):
                fridge_raw = list(fres["room"].get("items") or [])
                fridge_read_ok = True
        except Exception:
            pass
        # Explicit personal_cloud trusts the cloud ledger (even when empty); legacy auto falls back when empty.
        if (not fridge_read_ok or (raw_scope == "auto" and not fridge_raw)) and isinstance(client.get("fridge_items"), list):
            fridge_raw = client["fridge_items"]
    elif isinstance(client.get("fridge_items"), list):
        fridge_raw = client["fridge_items"]

    day_dishes: list[dict[str, Any]] = []
    recent_titles: list[str] = []
    recipes: list[dict[str, Any]] = []
    menu_name = str(client.get("menu_name") or "我的菜单")
    if room_data is not None:
        menu_name = str(room_data.get("name") or menu_name)
        day_menus = room_data.get("dayMenus")
        if isinstance(day_menus, dict):
            day_dishes = list(day_menus.get(day) or [])
            for d_key, d_list in sorted(day_menus.items(), reverse=True)[:7]:
                if d_key == day:
                    continue
                for entry in d_list or []:
                    title = str(entry.get("title") or "").strip()
                    if title and title not in recent_titles:
                        recent_titles.append(title)
        else:
            day_dishes = list(room_data.get("dishes") or [])
        recipes = list(room_data.get("recipes") or [])
    else:
        if isinstance(client.get("dishes"), list):
            day_dishes = client["dishes"]
        if isinstance(client.get("recipes"), list):
            recipes = client["recipes"]

    plan_options = client.get("plan_options") if isinstance(client.get("plan_options"), dict) else {}
    raw_meat_ratio = plan_options.get("meatRatio") if plan_options.get("meatRatio") is not None else plan_options.get("meat_ratio")
    try:
        if raw_meat_ratio is not None and raw_meat_ratio != "":
            parsed_ratio = int(raw_meat_ratio)
            meat_ratio = -1 if parsed_ratio < 0 else min(100, parsed_ratio)
        else:
            meat_ratio = 50
    except (TypeError, ValueError):
        meat_ratio = 50
    try:
        servings = max(1, min(8, int(plan_options.get("servings") or 2)))
    except (TypeError, ValueError):
        servings = 2
    return {
        "today": today,
        "target_date": day,
        "room_code": code,
        "menu_name": menu_name,
        "fridge": _annotate_fridge(fridge_raw, today),
        "day_dishes": [
            {
                "title": str(d.get("title") or ""),
                "pinned": bool(d.get("pinned")),
                "planned": bool(d.get("planned")),
                "ingredients": [
                    str(i.get("name") or "")
                    for i in (d.get("ingredients") if isinstance(d.get("ingredients"), list) else [])
                    if isinstance(i, dict)
                ],
            }
            for d in day_dishes[:30]
            if isinstance(d, dict) and d.get("title")
        ],
        "recent_titles": recent_titles[:20],
        "recipes": [
            str(r.get("title") or "").strip()
            for r in recipes[:40]
            if isinstance(r, dict) and str(r.get("title") or "").strip()
        ],
        "plan_options": {
            "servings": servings,
            "meat_ratio": meat_ratio,
            "budget": plan_options.get("budget"),
            "taste_avoid_text": str(plan_options.get("tasteAvoidText") or plan_options.get("taste_avoid_text") or ""),
            "avoid_keywords": (
                list(plan_options["avoidKeywords"]) if isinstance(plan_options.get("avoidKeywords"), list)
                else (list(plan_options["avoid_keywords"]) if isinstance(plan_options.get("avoid_keywords"), list) else [])
            ),
            "area": str(client.get("area") or ""),
        },
    }


def _compute_shopping_gap(ingredient_names: list[str], fridge: list[dict[str, Any]]) -> dict[str, Any]:
    fridge_keys = {ingredient_key(it["name"]): it["name"] for it in fridge if it.get("name")}
    covered: list[str] = []
    pantry: list[str] = []
    to_buy: list[str] = []
    for raw in ingredient_names[:40]:
        name = str(raw or "").strip()
        if not name:
            continue
        key = ingredient_key(name)
        if name in _PANTRY_STAPLES or key in _PANTRY_STAPLES:
            pantry.append(name)
        elif key in fridge_keys or any(key in fk or fk in key for fk in fridge_keys):
            covered.append(name)
        else:
            to_buy.append(name)
    # Rough home-grocery estimate: ~6.5 yuan average per missing fresh item.
    est_cost = round(len(set(to_buy)) * 6.5, 1)
    return {
        "covered_by_fridge": list(dict.fromkeys(covered)),
        "pantry_staples": list(dict.fromkeys(pantry)),
        "need_to_buy": list(dict.fromkeys(to_buy)),
        "estimated_extra_cost_yuan": est_cost,
    }


def _fridge_flags(raw: dict[str, Any]) -> dict[str, str]:
    return {
        key: raw[key].strip()[:24]
        for key in ("kind", "category", "status")
        if isinstance(raw.get(key), str) and (key == "status" or raw[key].strip())
    }


_SAFE_AVOID_MENTION_RE = re.compile(
    r"(?:已避开|避开|不含|不包含|没有|无|不放|不加|去除了?|免放|不吃|忌口|过敏)"
)


def _text_leaks_avoid(text: str, avoid_terms: list[str]) -> bool:
    if not text or not avoid_terms:
        return False
    for clause in re.split(r"[，,。；;!！?？\n]+", text):
        seg = clause.strip()
        if not seg:
            continue
        for term in avoid_terms:
            idx = seg.find(term)
            if idx < 0:
                continue
            prefix_ctx = seg[max(0, idx - 6):idx]
            suffix_ctx = seg[idx + len(term):idx + len(term) + 6]
            if _SAFE_AVOID_MENTION_RE.search(prefix_ctx) or re.match(r"^(?:过敏|忌口)", suffix_ctx):
                continue
            return True
    return False


def _build_action_card(
    tool_name: str,
    args: dict[str, Any],
    context: dict[str, Any],
    avoid_terms: list[str],
    *,
    all_veg: bool = False,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    action_id = "act_" + secrets.token_hex(6)
    today_date = date.fromisoformat(context["today"])

    if tool_name in ("propose_menu_dishes", "propose_save_recipe"):
        saving = tool_name == "propose_save_recipe"
        field = "recipes" if saving else "dishes"
        clean_dishes: list[dict[str, Any]] = []
        filtered_titles: list[str] = []
        for raw_dish in (args.get(field) or [])[:5 if saving else 8]:
            if not isinstance(raw_dish, dict) or (saving and not str(raw_dish.get("title") or "").strip()):
                continue
            dish = openai_agent._normalize_structured_dish(raw_dish)
            if openai_agent._dish_violates_avoids(dish, avoid_terms, all_veg=all_veg):
                filtered_titles.append(dish["title"])
                continue
            clean_dishes.append(dish)
        if not clean_dishes:
            if saving and not filtered_titles:
                return None, {"ok": False, "error": "缺少可保存的菜谱内容。"}
            return None, {
                "ok": False,
                "error": "全部提议菜品触碰了用户忌口，请更换完全不含忌口食材的菜品。",
                "filtered": filtered_titles,
            }
        summary = "、".join(d["title"] for d in clean_dishes) if filtered_titles else ""
        if saving:
            raw_summary = str(args.get("summary") or "收藏到拿手菜单").strip()[:80]
            if _text_leaks_avoid(raw_summary, avoid_terms):
                raw_summary = "、".join(d["title"] for d in clean_dishes)
            card = {
                "id": action_id,
                "type": "save_recipes",
                "title": f"收藏拿手菜（{len(clean_dishes)} 道）",
                "summary": summary or raw_summary,
                "payload": {"recipes": clean_dishes},
            }
            return card, {"ok": True, "card_id": action_id, "recipe_count": len(clean_dishes), "filtered_for_avoids": filtered_titles}
        mode = "replace_planned" if args.get("mode") == "replace_planned" else "add"
        target_day = str(args.get("date") or context["target_date"]).strip() or context["target_date"]
        action_type = "replace_planned_dishes" if mode == "replace_planned" else "add_dishes"
        title_prefix = "更新推荐菜单" if mode == "replace_planned" else "加入菜单"
        raw_headline = str(args.get("headline") or "推荐菜单方案").strip()[:60]
        if _text_leaks_avoid(raw_headline, avoid_terms):
            raw_headline = "、".join(d["title"] for d in clean_dishes)
        card = {
            "id": action_id,
            "type": action_type,
            "title": f"{title_prefix}（{len(clean_dishes)} 道菜）",
            "summary": summary or raw_headline,
            "payload": {
                "date": target_day,
                "mode": mode,
                "dishes": clean_dishes,
            },
        }
        return card, {"ok": True, "card_id": action_id, "dish_count": len(clean_dishes), "filtered_for_avoids": filtered_titles}

    if tool_name == "propose_fridge_update":
        summary = str(args.get("summary") or "更新冰箱库存").strip()[:80]
        added: list[dict[str, Any]] = []
        for raw in (args.get("added") or [])[:25]:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()[:36]
            if not name:
                continue
            amount = raw.get("amount")
            clean_amount = float(amount) if type(amount) in (int, float) and 0 < float(amount) <= 1_000_000 else None
            if clean_amount is not None and clean_amount.is_integer():
                clean_amount = int(clean_amount)
            days_ago = max(0, min(60, int(raw.get("days_ago") or 0)))
            item: dict[str, Any] = {
                "name": name,
                "amount": clean_amount,
                "unit": str(raw.get("unit") or "").strip()[:10],
                "storedDate": (today_date - timedelta(days=days_ago)).isoformat(),
                **_fridge_flags(raw),
            }
            remark = str(raw.get("remark") or "").strip()[:100]
            if remark:
                item["remark"] = remark
            added.append(item)
        removed_names = [
            str(n).strip()[:36]
            for n in (args.get("removed_names") or [])[:25]
            if isinstance(n, str) and n.strip()
        ]
        if not added and not removed_names:
            return None, {"ok": False, "error": "没有需要更新的冰箱食材。"}
        parts = []
        if added:
            parts.append(f"放入 {len(added)} 项")
        if removed_names:
            parts.append(f"移除 {len(removed_names)} 项")
        card = {
            "id": action_id,
            "type": "update_fridge",
            "title": "更新冰箱 · " + "，".join(parts),
            "summary": summary,
            "payload": {"added": added, "removed_names": removed_names},
        }
        return card, {"ok": True, "card_id": action_id, "added": len(added), "removed": len(removed_names)}

    return None, {"ok": False, "error": f"Unknown tool: {tool_name}"}


def _default_quick_replies(actions: list[dict[str, Any]]) -> list[str]:
    types = {a.get("type") for a in actions}
    if "add_dishes" in types or "replace_planned_dishes" in types:
        return ["换一道更清淡的", "看看还要补买什么", "再加一道 10 分钟快手汤"]
    if "update_fridge" in types:
        return ["按现在冰箱排今晚菜单", "有哪些快过期要先吃？", "推荐一道快手菜"]
    if "save_recipes" in types:
        return ["顺便加入今晚菜单", "换个更省事的做法"]
    return ["按冰箱食材排今晚菜单", "清一下快过期的菜", "两人 30 元快手晚饭"]


async def run_agent_chat_async(
    *,
    db_path: str,
    openid: str,
    message: str,
    history: list[dict[str, Any]] | None = None,
    room_code: str | None = None,
    fridge_room_code: str | None = None,
    target_date: str | None = None,
    client_context: dict[str, Any] | None = None,
    image_bytes: bytes | None = None,
    fridge_scope: Literal["auto", "local", "personal_cloud", "room"] = "auto",
) -> dict[str, Any]:
    """Run the multi-turn Tool-Calling Family Dining Agent and emit confirmable Action Cards."""
    chat_deadline = time.monotonic() + _AGENT_CHAT_DEADLINE_SECONDS
    context = await asyncio.to_thread(
        load_agent_context,
        db_path,
        openid,
        room_code=room_code,
        fridge_room_code=fridge_room_code,
        target_date=target_date,
        client_context=client_context,
        fridge_scope=fridge_scope,
    )
    opts = context["plan_options"]
    all_veg = opts["meat_ratio"] == 0
    meat_desc = (
        "不限（自由荤素搭配）"
        if opts["meat_ratio"] < 0
        else ("全素（严禁任何肉禽海鲜蛋奶荤腥）" if all_veg else f"{opts['meat_ratio']}%")
    )
    visible_history = []
    for turn in (history or [])[-8:]:
        if not isinstance(turn, dict):
            continue
        role = turn.get("role")
        content = str(turn.get("content") or "").strip()[:1000]
        if role in ("user", "assistant") and content:
            visible_history.append({"role": role, "content": content})
    clean_msg = (message or "").strip()[:1500]
    avoid_terms = openai_agent.expand_avoid_terms(
        opts["avoid_keywords"], opts["taste_avoid_text"], clean_msg,
        *(turn["content"] for turn in visible_history if turn["role"] == "user"),
    )
    cfg = openai_agent.load_config()

    if not cfg.configured:
        return {
            "engine": "fallback",
            "reply": "当前后端尚未配置 OPENAI_API_KEY，暂时无法使用智能厨师对话。你仍可使用首页的「拜托冰箱」「点我推荐」与拍照抠图功能。",
            "actions": [],
            "quick_replies": _default_quick_replies([]),
            "tools_used": [],
        }

    expiring = [it["name"] for it in context["fridge"] if it.get("expiring_soon")][:6]
    sys_prompt = (
        "你是微信小程序「晚上吃啥儿」的贴心家庭餐饮智能体（AI 主厨）。\n"
        f"当前日期：{context['today']}，用户正在查看的菜单日期：{context['target_date']}（菜单名：{context['menu_name']}）。\n"
        f"家庭设置：{opts['servings']} 人份，荤素倾向 {meat_desc}，预算 {opts['budget'] or '家常实惠'}，"
        f"口味忌口：{opts['taste_avoid_text'] or '无'}（严格禁含：{'、'.join(avoid_terms[:20]) or '无'}）。\n"
        f"当前冰箱共 {len(context['fridge'])} 项食材"
        f"{('，其中建议优先消耗：' + '、'.join(expiring)) if expiring else ''}。\n"
        "工作原则：\n"
        "1. 回答前按需先调用工具查看冰箱库存、菜单历史或核对缺买食材，绝不编造用户冰箱里没有的东西。\n"
        "2. 只要用户希望排菜、加菜、清冰箱、记录/盘点冰箱食材、粘贴/拍图导入菜谱，务必调用对应的 propose_* 工具生成「确认卡片」，让用户点一下即可落库。\n"
        "3. 严格遵守用户忌口，不推荐含忌口食材的菜。\n"
        "4. 回复简洁温暖、口语自然、重点清晰（控制在 160 字以内，详细清单放进确认卡片里）。"
    )

    if image_bytes:
        sys_prompt += "\n仅首轮可见照片。若需要调用工具，请在首轮回复或工具参数中保留后续所需的可见信息。"
    messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}, *visible_history]
    if image_bytes:
        clean_msg = clean_msg or "请帮我看看这张照片，识别食材或菜品并给出建议。"
        data_url, _ = await asyncio.to_thread(openai_agent.prepare_vision_data_url, image_bytes, max_side=768, quality=82)
        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": clean_msg},
                {"type": "image_url", "image_url": {"url": data_url, "detail": "auto"}},
            ],
        })
    else:
        messages.append({"role": "user", "content": clean_msg})

    actions: list[dict[str, Any]] = []
    tools_used: list[str] = []
    total_meta: dict[str, Any] = {"model": cfg.model_vision if image_bytes else cfg.model_main, "latency_ms": 0.0, "estimated_usd": 0.0}
    reply_text = ""
    filtered = False

    try:
        for round_idx in range(_MAX_TOOL_ROUNDS):
            remaining = chat_deadline - time.monotonic()
            if remaining <= 1.0:
                break
            model = cfg.model_vision if (image_bytes and round_idx == 0) else cfg.model_main
            data, meta = await openai_agent.call_chat_async(
                messages=messages,
                task="agent_chat",
                model=model,
                max_tokens=1400,
                temperature=0.45,
                tools=_AGENT_TOOLS if round_idx < _MAX_TOOL_ROUNDS - 1 else None,
                db_path=db_path,
                openid=openid,
                deadline=chat_deadline,
            )
            total_meta["model"] = meta["model"]
            total_meta["latency_ms"] = round(total_meta["latency_ms"] + meta["latency_ms"], 1)
            total_meta["estimated_usd"] = round(total_meta["estimated_usd"] + meta["estimated_usd"], 6)

            choice_msg = data["choices"][0]["message"]
            raw_tool_calls = choice_msg.get("tool_calls") or []
            if not raw_tool_calls:
                reply_text = str(choice_msg.get("content") or "").strip()
                break
            tool_calls = raw_tool_calls[:6]

            if image_bytes and round_idx == 0:
                # Only the current user turn can contain an image. Keep its text and the model's observations.
                messages = [*messages[:-1], {"role": "user", "content": f"{clean_msg}\n[已参考首轮用户上传的照片]"}]
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": choice_msg.get("content") or "",
                "tool_calls": tool_calls,
            }
            if isinstance(choice_msg.get("_responses_reasoning_items"), list) and choice_msg["_responses_reasoning_items"]:
                assistant_msg["_responses_reasoning_items"] = choice_msg["_responses_reasoning_items"]
            messages.append(assistant_msg)
            for call in tool_calls:
                fn = call.get("function") or {}
                tool_name = str(fn.get("name") or "")
                tools_used.append(tool_name)
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                    if not isinstance(args, dict):
                        args = {}
                except ValueError:
                    args = {}

                if tool_name == "get_fridge_inventory":
                    tool_out: Any = {"count": len(context["fridge"]), "items": context["fridge"]}
                elif tool_name == "get_menu_and_recipes":
                    tool_out = {
                        "target_date": context["target_date"],
                        "current_dishes": context["day_dishes"],
                        "recent_titles": context["recent_titles"],
                        "favorite_recipes": context["recipes"],
                    }
                elif tool_name == "check_shopping_gap":
                    tool_out = _compute_shopping_gap(list(args.get("ingredient_names") or []), context["fridge"])
                else:
                    card, tool_out = _build_action_card(tool_name, args, context, avoid_terms, all_veg=all_veg)
                    if tool_out.get("filtered_for_avoids") or tool_out.get("filtered"):
                        filtered = True
                    if card is not None:
                        actions.append(card)

                messages.append({
                    "role": "tool",
                    "tool_call_id": str(call.get("id") or f"call_{len(tools_used)}"),
                    "content": json.dumps(tool_out, ensure_ascii=False),
                })
    except openai_agent.OpenAIQuotaError as exc:
        return {
            "engine": "fallback",
            "error_code": exc.code,
            "reply": str(exc),
            "actions": actions,
            "quick_replies": _default_quick_replies(actions),
            "tools_used": list(dict.fromkeys(tools_used)),
            "meta": total_meta,
        }
    except Exception as exc:
        _LOG.warning("Dining agent chat failed (%s)", type(exc).__name__)
        return {
            "engine": "fallback",
            "reply": "AI 主厨暂时开小差了（网络或上游超时），稍后再试，或直接用首页的「拜托冰箱」「点我推荐」。",
            "actions": actions,
            "quick_replies": _default_quick_replies(actions),
            "tools_used": list(dict.fromkeys(tools_used)),
            "meta": total_meta,
        }

    reply_leaked = _text_leaks_avoid(reply_text, avoid_terms)
    if filtered or reply_leaked:
        titles = []
        for card in actions:
            payload = card["payload"]
            dishes = payload.get("dishes") or payload.get("recipes") or []
            if dishes:
                if filtered or _text_leaks_avoid(str(card.get("summary") or ""), avoid_terms):
                    card["summary"] = "、".join(d["title"] for d in dishes)
                titles.extend(d["title"] for d in dishes)
        reply_text = (
            f"已按忌口筛选，保留了{'、'.join(dict.fromkeys(titles))}。请核对卡片后再确认。"
            if titles else "检测到回复内容触碰了你的过敏或忌口要求，已拦截；请告诉我你想吃的安全食材，我为你重新安排。"
        )
    if not reply_text:
        reply_text = "方案已整理好，点击下方卡片确认即可写入菜单或冰箱。" if actions else "告诉我今晚几个人吃、想清哪些冰箱食材，我来帮你安排。"
    return {
        "engine": "openai_agent",
        "reply": reply_text,
        "actions": actions,
        "quick_replies": _default_quick_replies(actions),
        "tools_used": list(dict.fromkeys(tools_used)),
        "meta": total_meta,
    }


def _collab_dish_payload(raw_dish: dict[str, Any], *, planned: bool = False, stable_seed: str | None = None) -> dict[str, Any]:
    dish = openai_agent._normalize_structured_dish(raw_dish)
    dish_id = (
        f"ag_{hashlib.sha256(stable_seed.encode('utf-8')).hexdigest()[:16]}"
        if stable_seed
        else f"agent-{secrets.token_hex(8)}"
    )
    out: dict[str, Any] = {
        "id": dish_id,
        "title": dish["title"],
        "notes": dish["notes"],
        "remark": dish.get("remark") or "",
        "ingredients": dish["ingredients"],
    }
    if dish.get("steps"):
        out["steps"] = dish["steps"]
    if planned:
        out["planned"] = True
    return out


def _idempotency_db_key(db_path: str) -> tuple[str, int, int]:
    try:
        st = os.stat(db_path)
        return (db_path, st.st_dev, st.st_ino)
    except OSError:
        return (db_path, 0, 0)


def _ensure_idempotency_table(db_path: str) -> None:
    key = _idempotency_db_key(db_path)
    if key[2] != 0 and key in _IDEMPOTENCY_INITIALIZED_DBS:
        return
    with _IDEMPOTENCY_LOCK:
        key = _idempotency_db_key(db_path)
        if key[2] != 0 and key in _IDEMPOTENCY_INITIALIZED_DBS:
            return
        with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            collab_rooms._ensure_agent_idempotency_table(db)
            db.commit()
        new_key = _idempotency_db_key(db_path)
        if new_key[2] != 0:
            _IDEMPOTENCY_INITIALIZED_DBS.add(new_key)


def _clean_action_id(raw: str | None) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("操作编号格式无效。")
    clean = raw.strip()
    if not clean:
        return ""
    if not _ACTION_ID_RE.fullmatch(clean):
        raise ValueError("操作编号格式无效。")
    return clean


def _validate_dish_nested_fields(entry: dict[str, Any]) -> None:
    if "ingredients" in entry and entry["ingredients"] is not None:
        ings = entry["ingredients"]
        if not isinstance(ings, list) or any(not isinstance(it, dict) for it in ings):
            raise ValueError("菜品食材列表格式无效。")
    if "steps" in entry and entry["steps"] is not None:
        steps = entry["steps"]
        if not isinstance(steps, list) or any(not isinstance(st, dict) for st in steps):
            raise ValueError("菜品步骤列表格式无效。")


def _action_scope_key(action_type: str, target_scope: str, room_code: str, canonical_body: Any) -> str:
    body_hash = hashlib.sha256(
        json.dumps(canonical_body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:20]
    return f"{action_type}|{target_scope}|{room_code}|{body_hash}"


def _atomic_local_idempotency(
    db_path: str,
    openid: str,
    action_id: str,
    scope_key: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    if not db_path or not action_id:
        return result
    _ensure_idempotency_table(db_path)
    user_hash = openai_agent._hash_openid(openid)
    now = datetime.now(_CHINA_TZ)
    cutoff = (now - timedelta(days=14)).isoformat(timespec="seconds")
    compact = {k: v for k, v in result.items() if k not in {"room", "fridge"}}
    with _IDEMPOTENCY_LOCK, closing(sqlite3.connect(db_path, timeout=5.0, isolation_level=None)) as db:
        db.execute("PRAGMA busy_timeout = 5000")
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute(
                "SELECT scope_key, response_json FROM agent_applied_actions WHERE openid_hash = ? AND action_id = ?",
                (user_hash, action_id),
            ).fetchone()
            if row is not None:
                stored_scope = str(row[0] or "")
                if stored_scope and stored_scope != scope_key:
                    db.execute("ROLLBACK")
                    raise ValueError("该操作编号已被用于其他目标或内容，请重新生成确认卡片。")
                db.execute("ROLLBACK")
                parsed = json.loads(row[1])
                if isinstance(parsed, dict):
                    return {**parsed, "idempotent_replay": True}
            db.execute(
                """INSERT INTO agent_applied_actions (openid_hash, action_id, scope_key, response_json, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (user_hash, action_id, scope_key, json.dumps(compact, ensure_ascii=False), now.isoformat(timespec="seconds")),
            )
            db.execute(
                "DELETE FROM agent_applied_actions WHERE rowid IN (SELECT rowid FROM agent_applied_actions WHERE created_at < ? LIMIT 100)",
                (cutoff,),
            )
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    schedule_sync(db_path)
    return result


class ActionValidationError(ValueError):
    """Action input exceeds the supported limits (HTTP 422)."""


def _require_list_field(payload: dict[str, Any], *keys: str, label: str) -> list[Any]:
    for key in keys:
        if key in payload and payload[key] is not None:
            val = payload[key]
            if not isinstance(val, list):
                raise ValueError(f"{label}必须为列表格式。")
            return val
    return []


def apply_agent_action(
    *,
    db_path: str,
    openid: str,
    action_type: str,
    payload: dict[str, Any],
    room_code: str | None = None,
    action_id: str | None = None,
    fridge_scope: Literal["auto", "local", "personal_cloud", "room"] = "auto",
) -> dict[str, Any]:
    """Deterministically and atomically execute a user-confirmed Action Card with single-transaction idempotency."""
    if room_code is not None and not isinstance(room_code, str):
        raise ValueError("房间邀请码格式无效。")
    if not isinstance(payload, dict):
        raise ValueError("操作负载格式无效。")
    code = (room_code or "").strip().upper()
    today = _today_iso()
    clean_aid = _clean_action_id(action_id)
    user_hash = openai_agent._hash_openid(openid)

    if action_type in ("add_dishes", "replace_planned_dishes"):
        raw_date = payload.get("date")
        if raw_date is not None and not isinstance(raw_date, str):
            raise ValueError("日期参数格式无效。")
        target_day = (raw_date or today).strip() or today
        try:
            collab_rooms._check_day(target_day)
        except Exception as exc:
            raise ValueError("日期格式无效，应为 YYYY-MM-DD。") from exc
        raw_dish_list = _require_list_field(payload, "dishes", label="菜品列表")
        if len(raw_dish_list) > 10:
            raise ActionValidationError("每次最多提交 10 道菜，请分批提交。")
        raw_dishes: list[dict[str, Any]] = []
        for entry in raw_dish_list:
            if not isinstance(entry, dict) or not str(entry.get("title") or "").strip():
                raise ValueError("菜品列表中包含格式无效或缺少名称的条目。")
            _validate_dish_nested_fields(entry)
            raw_dishes.append(entry)
        if not raw_dishes:
            raise ValueError("操作卡片中没有可写入的菜品。")
        planned = action_type == "replace_planned_dishes"
        dishes = [
            _collab_dish_payload(d, planned=planned, stable_seed=f"{clean_aid}:{code}:dish:{idx}" if clean_aid else None)
            for idx, d in enumerate(raw_dishes)
        ]
        target_scope = "collab_room" if code else "client_local"
        scope_key = _action_scope_key(
            action_type,
            target_scope,
            code,
            {
                "date": target_day,
                "dishes": [
                    {
                        "title": d["title"],
                        "notes": d.get("notes", ""),
                        "remark": d.get("remark", ""),
                        "ingredients": d.get("ingredients", []),
                        "steps": d.get("steps", []),
                    }
                    for d in dishes
                ],
            },
        )
        if not code:
            result = {
                "ok": True,
                "applied_to": "client_local",
                "action_type": action_type,
                "date": target_day,
                "dishes": dishes,
                "summary": f"已准备 {len(dishes)} 道菜，正在写入本地菜单",
            }
            return _atomic_local_idempotency(db_path, openid, clean_aid, scope_key, result)

        collab_event = (
            {"action": "applyPlan", "code": code, "date": target_day, "dishes": dishes}
            if planned
            else {"action": "addBatch", "code": code, "date": target_day, "dishes": dishes}
        )

        def _build_dish_res(out: dict[str, Any]) -> dict[str, Any]:
            changed, removed = out["changed_dishes"], out["removed_dishes"]
            if not changed and not removed:
                summary = "共享菜单中已有这些菜，无需重复添加"
            elif not planned:
                summary = f"已添加 {changed} 道菜到共享菜单"
            else:
                summary = f"已将 {changed} 道推荐菜更新到共享菜单" if changed else "已更新共享菜单"
                if removed:
                    summary += f"，移除 {removed} 道旧推荐菜"
            return {
                "ok": True,
                "applied_to": "collab_room",
                "action_type": action_type,
                "date": target_day,
                "dishes": dishes,
                "room": out.get("room"),
                "summary": summary,
            }

        res = collab_rooms.handle_collab_action(
            db_path,
            openid,
            collab_event,
            idempotency=(user_hash, clean_aid, scope_key) if clean_aid else None,
            response_builder=_build_dish_res,
        )
        if "__idempotent_replay__" in res:
            return res["__idempotent_replay__"]
        if res.get("error") or not isinstance(res.get("room"), dict):
            raise ValueError(str(res.get("error") or "写入共享菜单失败。"))
        return _build_dish_res(res)

    if action_type == "update_fridge":
        raw_added = _require_list_field(payload, "added", label="新增食材列表")
        raw_removed = _require_list_field(payload, "removed_names", "removed", label="移除食材列表")
        if len(raw_added) > 25:
            raise ActionValidationError("每次最多放入 25 项食材，请分批提交。")
        added: list[dict[str, Any]] = []
        for raw in raw_added:
            if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not raw["name"].strip():
                raise ValueError("新增食材列表中包含格式无效或缺少名称的条目。")
            raw_amt = raw.get("amount")
            clean_amt: int | float | None
            if raw_amt is None or raw_amt == "":
                clean_amt = None
            elif type(raw_amt) in (int, float):
                try:
                    amount = float(raw_amt)
                except OverflowError as exc:
                    raise ActionValidationError("食材数量超出有效范围。") from exc
                if not math.isfinite(amount) or amount > 1_000_000:
                    raise ActionValidationError("食材数量超出有效范围。")
                if amount <= 0:
                    raise ValueError(f"食材「{raw['name'].strip()[:20]}」的数量格式无效。")
                clean_amt = int(amount) if amount.is_integer() else amount
            else:
                raise ValueError(f"食材「{raw['name'].strip()[:20]}」的数量格式无效。")
            raw_date = raw.get("storedDate")
            if raw_date is not None and not isinstance(raw_date, str):
                raise ValueError("日期参数格式无效。")
            try:
                stored_date = collab_rooms._check_day((raw_date or "").strip() or today)
            except collab_rooms.RoomError as exc:
                raise ValueError("日期格式无效，应为 YYYY-MM-DD。") from exc
            item: dict[str, Any] = {
                "name": raw["name"].strip()[:36],
                "amount": clean_amt,
                "unit": str(raw.get("unit") or "").strip()[:10],
                "storedDate": stored_date,
                **_fridge_flags(raw),
            }
            if raw.get("remark"):
                item["remark"] = str(raw["remark"]).strip()[:200]
            added.append(item)
        if len(raw_removed) > 25:
            raise ValueError("一次最多移除 25 项冰箱食材，请分批操作。")
        removed: list[str] = []
        for raw_name in raw_removed:
            if not isinstance(raw_name, str) or not raw_name.strip():
                raise ValueError("移除食材列表中包含格式无效的条目。")
            removed.append(raw_name.strip()[:36])
        if not added and not removed:
            raise ValueError("没有可更新的冰箱食材。")

        # Strictly honor explicit fridge_scope to prevent cross-scope writes.
        if fridge_scope == "room":
            if not code:
                raise ValueError("更新共享冰箱缺少房间邀请码。")
            target_scope = "collab_room"
            target_code = code
        elif fridge_scope == "personal_cloud":
            target_scope = "personal_cloud_fridge"
            target_code = ""
        elif fridge_scope == "local":
            target_scope = "client_local"
            target_code = ""
        else:
            target_scope = "collab_room" if code else "personal_cloud_fridge"
            target_code = code

        scope_key = _action_scope_key(
            action_type,
            target_scope,
            target_code,
            {"added": added, "removed": removed},
        )
        if target_scope == "client_local":
            result = {
                "ok": True,
                "applied_to": "client_local",
                "action_type": action_type,
                "added": added,
                "removed": removed,
                "summary": f"已准备更新本地冰箱（放入 {len(added)} 项，移除 {len(removed)} 项）",
            }
            return _atomic_local_idempotency(db_path, openid, clean_aid, scope_key, result)

        event: dict[str, Any] = {"action": "batchFridge", "added": added, "removed": removed}
        if "expectedRevision" in payload:
            event["expectedRevision"] = payload["expectedRevision"]
        if target_code:
            event["code"] = target_code

        def _build_fridge_res(out: dict[str, Any]) -> dict[str, Any]:
            return {
                "ok": True,
                "applied_to": target_scope,
                "action_type": action_type,
                "added": added,
                "removed": removed,
                "fridge": out.get("room"),
                "summary": f"已更新冰箱（放入 {len(added)} 项，移除 {len(removed)} 项）",
            }

        res = collab_rooms.handle_collab_action(
            db_path,
            openid,
            event,
            idempotency=(user_hash, clean_aid, scope_key) if clean_aid else None,
            response_builder=_build_fridge_res,
        )
        if "__idempotent_replay__" in res:
            return res["__idempotent_replay__"]
        if res.get("error") or not isinstance(res.get("room"), dict):
            raise ValueError(str(res.get("error") or "更新冰箱失败。"))
        return _build_fridge_res(res)

    if action_type == "save_recipes":
        raw_recipe_list = _require_list_field(payload, "recipes", label="菜谱列表")
        if len(raw_recipe_list) > 5:
            raise ValueError("一次最多收藏 5 道拿手菜，请分批保存。")
        raw_recipes: list[dict[str, Any]] = []
        for entry in raw_recipe_list:
            if not isinstance(entry, dict) or not str(entry.get("title") or "").strip():
                raise ValueError("菜谱列表中包含格式无效或缺少菜名的条目。")
            _validate_dish_nested_fields(entry)
            raw_recipes.append(entry)
        if not raw_recipes:
            raise ValueError("没有可收藏的拿手菜。")
        recipes = [
            _collab_dish_payload(r, planned=False, stable_seed=f"{clean_aid}:{code}:recipe:{idx}" if clean_aid else None)
            for idx, r in enumerate(raw_recipes)
        ]
        target_scope = "collab_room" if code else "client_local"
        scope_key = _action_scope_key(
            action_type,
            target_scope,
            code,
            {
                "recipes": [
                    {
                        "title": r["title"],
                        "notes": r.get("notes", ""),
                        "remark": r.get("remark", ""),
                        "ingredients": r.get("ingredients", []),
                        "steps": r.get("steps", []),
                    }
                    for r in recipes
                ],
            },
        )
        if not code:
            result = {
                "ok": True,
                "applied_to": "client_local",
                "action_type": action_type,
                "recipes": recipes,
                "summary": f"已准备 {len(recipes)} 道拿手菜，正在保存到本地",
            }
            return _atomic_local_idempotency(db_path, openid, clean_aid, scope_key, result)

        def _build_recipe_res(out: dict[str, Any]) -> dict[str, Any]:
            return {
                "ok": True,
                "applied_to": "collab_room",
                "action_type": action_type,
                "recipes": recipes,
                "room": out.get("room"),
                "summary": f"已将 {len(recipes)} 道菜保存到共享拿手菜单",
            }

        res = collab_rooms.handle_collab_action(
            db_path,
            openid,
            {"action": "addRecipeBatch", "code": code, "dishes": recipes},
            idempotency=(user_hash, clean_aid, scope_key) if clean_aid else None,
            response_builder=_build_recipe_res,
        )
        if "__idempotent_replay__" in res:
            return res["__idempotent_replay__"]
        if res.get("error") or not isinstance(res.get("room"), dict):
            raise ValueError(str(res.get("error") or "保存拿手菜失败。"))
        return _build_recipe_res(res)

    raise ValueError(f"不支持的操作类型：{action_type}")
