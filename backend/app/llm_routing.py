"""Task routing is local and deterministic. Model aliases refer to the caller's configuration."""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any

_LOG = logging.getLogger(__name__)
TASKS = (
    "vision_fridge", "vision_recipe", "scan_fridge_batch", "parse_fridge_text", "import_recipe",
    "plan_fridge", "plan_normal", "agent_chat", "legacy_ask_chef", "legacy_inspire",
)
_CHAT_ROUTES = {"agent_chat_vision", "agent_chat_fast", "agent_chat_complex"}
_DATE = re.compile(
    r"今[天早晚]|昨[天日]|大?前天|前[一二两三四五六七八九十\d]+天|"
    r"(?:上周|上星期|上礼拜|星期|礼拜)[一二三四五六日天]?|"
    r"[一二两三四五六七八九十\d]+[天周]前|\d{1,2}[-/.月]\d{1,2}"
)
_SCREENSHOT_HINT = re.compile(r"长图|截图|小字|文字密集")
_CHAT_HIGH_DETAIL_HINT = re.compile(r"长图|截图|小字|文字密集|盘点")
_FIELDS = {"model", "effort", "max_tokens", "timeout_s", "detail", "max_side"}


@dataclass(frozen=True)
class TaskPolicy:
    model: str
    effort: str
    max_tokens: int
    timeout_s: float
    vision_detail: str = "auto"
    max_side: int = 768
    jpeg_quality: int = 82
    max_rounds: int = 1
    transient_retries: int = 1
    cache_ttl_s: int = 86400
    prompt_version: str = "v1"
    model_role: str = "main"


def routing_profile() -> str:
    profile = os.getenv("OPENAI_ROUTING_PROFILE", "task_v1").strip().lower()
    if profile not in ("task_v1", "legacy"):
        _LOG.warning("Invalid OPENAI_ROUTING_PROFILE, using task_v1")
        return "task_v1"
    return profile


@lru_cache(maxsize=1)
def _routes(raw: str) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        routes = json.loads(raw)
        if not isinstance(routes, dict):
            raise ValueError
        if routes.keys() - set(TASKS) - _CHAT_ROUTES:
            _LOG.warning("Ignoring unknown tasks in OPENAI_TASK_ROUTES_JSON")
        return routes
    except (ValueError, RecursionError):
        _LOG.warning("Invalid OPENAI_TASK_ROUTES_JSON, using defaults")
        return {}


def _overrides(cfg: Any, task: str) -> dict[str, Any]:
    try:
        raw = os.getenv("OPENAI_TASK_ROUTES_JSON", "").strip()
        entry = _routes(raw).get(task, {})
        if not isinstance(entry, dict) or entry.keys() - _FIELDS:
            raise ValueError
        route = entry.copy()
        if "model" in route:
            model = route["model"]
            if not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}", model):
                raise ValueError
            if model.lower().startswith(("sk-", "https:", "http:")):
                raise ValueError
            aliases = {"main": cfg.model_main, "fast": cfg.model_fast, "vision": cfg.model_vision}
            if model in aliases:
                route["model_role"] = model
                route["model"] = aliases[model]
        if "effort" in route and route["effort"] not in ("none", "minimal", "low", "medium", "high", "off"):
            raise ValueError
        if "detail" in route:
            if route["detail"] not in ("low", "auto", "high"):
                raise ValueError
            route["vision_detail"] = route.pop("detail")
        for field, lower, upper in (("max_tokens", 64, 8192), ("max_side", 128, 2048), ("timeout_s", 0.5, 90)):
            if field in route:
                value = route[field]
                types = (int, float) if field == "timeout_s" else (int,)
                if type(value) not in types or not lower <= value <= upper:
                    raise ValueError
        return route
    except (ValueError, RecursionError):
        # A malformed environment value can contain credentials. Never log it.
        _LOG.warning("Invalid OPENAI_TASK_ROUTES_JSON for %s, using defaults", task)
        return {}


def _has_positive_budget(raw: Any) -> bool:
    if raw in (None, "", 0, "0", False):
        return False
    try:
        return float(raw) > 0
    except (TypeError, ValueError):
        return False


def _complex(features: Mapping[str, Any]) -> bool:
    count = features.get("avoid_count", len(features.get("avoid_keywords") or []))
    budget = _has_positive_budget(features.get("budget"))
    all_veg = bool(features.get("all_veg"))
    constraint_count = features.get("constraint_count", 0)
    return (
        count >= 3 or features.get("servings", 0) >= 5 or features.get("complex_constraints", False)
        or (all_veg and (count >= 1 or constraint_count >= 2))
        or (budget and (all_veg or count >= 2 or constraint_count >= 2 or features.get("dish_count", 0) >= 4))
    )


def _complete_note(text: str) -> bool:
    ingredients = re.search(r"用料|食材|原料|配料|材料|主料|辅料|调料|准备|\d+\s*(?:克|个|勺|毫升|g|ml)", text, re.I)
    steps = re.search(r"(?:做法|步骤|制作过程)[：:\s]*\S{3,}|(?:1[.、）)]|第一步).+?(?:2[.、）)]|第二步)", text, re.S)
    return bool(ingredients and steps and not re.search(r"缺步|省略|不详|反推|补全|不知道怎么|看图|见图|待补|自由发挥", text))


def resolve_task_policy(cfg: Any, task: str, features: Mapping[str, Any] | None = None) -> TaskPolicy:
    f = features or {}
    text = str(f.get("text") or f.get("note") or "")
    legacy = routing_profile() == "legacy"
    task = {"ai_chef": "legacy_ask_chef", "ai_inspire": "legacy_inspire"}.get(task, task)
    main, vision, fast = cfg.model_main, cfg.model_vision, cfg.model_fast
    timeout = cfg.timeout_seconds
    image = bool(f.get("has_image"))
    chat_route = ""
    if task in ("vision_fridge", "vision_recipe"):
        recipe = task == "vision_recipe"
        unlimited = bool(getattr(cfg, "budget_unlimited", False))
        detail = "low" if recipe and cfg.vision_detail != "high" and not (unlimited and not legacy) else cfg.vision_detail
        if recipe:
            if not legacy and unlimited:
                side = 768
                policy = TaskPolicy(vision, "none", 1000, 22.0, detail, side, 82,
                                    prompt_version="vision_v5_unlimited", model_role="vision")
            else:
                side = (512 if legacy else 640) if detail == "low" else 768
                policy = TaskPolicy(vision, "none", 620 if legacy else 800, timeout if legacy else 15.0, detail, side, 80,
                                    prompt_version="vision_v5" if not legacy else "vision_v4", model_role="vision")
        else:
            policy = TaskPolicy(vision, "none", 620 if legacy else 900, timeout if legacy else 16.0, detail,
                                768 if legacy else 896, 80, prompt_version="vision_v7" if legacy else "vision_v8",
                                model_role="vision")
    elif task == "scan_fridge_batch":
        policy = TaskPolicy(vision, "low", 1100 if legacy else 2000, timeout if legacy else 22.0, "high", 1024, 84,
                            prompt_version="batch_v3_legacy" if legacy else "batch_v3", model_role="vision")
    elif task == "parse_fridge_text":
        complex_text = len(text) > 180 or len(set(_DATE.findall(text))) > 1 or f.get("multiple_dates")
        policy = TaskPolicy(fast, "low" if complex_text else "none", 700 if legacy else 800, timeout if legacy else 12.0,
                            prompt_version="parse_v3", model_role="fast")
    elif task == "import_recipe":
        if legacy:
            policy = TaskPolicy(vision if image else main, cfg.reasoning_effort, 1100, timeout, model_role="vision" if image else "main")
        elif image:
            screenshot = f.get("long_screenshot") or _SCREENSHOT_HINT.search(text)
            policy = TaskPolicy(vision, "low", 1400, 18.0, "high" if screenshot else "auto", 1024 if screenshot else 768,
                                model_role="vision")
        elif f.get("complete_note", _complete_note(text)):
            policy = TaskPolicy(fast, "none", 1100, 9.0, model_role="fast")
        else:
            policy = TaskPolicy(main, "low", 1400, 18.0)
        policy = replace(policy, prompt_version="import_v2")
    elif task in ("plan_fridge", "plan_normal"):
        dishes = f.get("dish_count", 3)
        tokens = min(1400, max(800, dishes * 320 + 220)) if legacy else min(2000, max(1100, dishes * 360 + 200))
        policy = TaskPolicy(main, "medium" if _complex(f) else "low", tokens, 14.0 if legacy else 18.0)
    elif task == "agent_chat":
        first_image = image and not f.get("round_idx", 0)
        no_tools = not legacy and not first_image and (f.get("summary_only") or f.get("has_tools") is False)
        model = vision if first_image else fast if no_tools else main
        effort = "none" if no_tools else "medium" if not first_image and _complex(f) else "low"
        if first_image:
            chat_route = "agent_chat_vision"
        elif no_tools:
            chat_route = "agent_chat_fast"
        elif effort == "medium":
            chat_route = "agent_chat_complex"
        high_detail_img = first_image and not legacy and bool(f.get("long_screenshot") or _CHAT_HIGH_DETAIL_HINT.search(text))
        unlimited_img = first_image and not legacy and bool(getattr(cfg, "budget_unlimited", False))
        policy = TaskPolicy(
            model, effort, 420 if no_tools else (1800 if unlimited_img else 1400), timeout,
            "high" if high_detail_img else "auto",
            1024 if high_detail_img else (896 if unlimited_img else 640),
            84 if high_detail_img else 82 if unlimited_img else 80,
            max_rounds=4,
            model_role="vision" if first_image else "fast" if no_tools else "main",
        )
    elif task in ("legacy_ask_chef", "legacy_inspire"):
        chef = task == "legacy_ask_chef"
        policy = TaskPolicy(fast, "low" if chef else "none", 1100 if legacy else (650 if chef else 500),
                            timeout if legacy else 14.0, model_role="fast")
    else:
        raise ValueError("Unknown OpenAI task")

    if legacy:
        extraction = task in ("vision_fridge", "vision_recipe", "scan_fridge_batch", "parse_fridge_text")
        effort = "none" if extraction and not os.getenv("OPENAI_REASONING_EFFORT", "").strip() else cfg.reasoning_effort
        return replace(policy, effort=effort if cfg.reasoning_effort and cfg.reasoning_effort != "off" else "")
    overrides = _overrides(cfg, task)
    if chat_route:
        overrides.update(_overrides(cfg, chat_route))
    policy = replace(policy, **overrides)
    if task == "vision_fridge" and "effort" not in overrides and (text or f.get("small_text") or policy.vision_detail == "high"):
        policy = replace(policy, effort="low")
    if not cfg.reasoning_effort or cfg.reasoning_effort == "off" or policy.effort == "off":
        policy = replace(policy, effort="")
    return policy


def task_summaries(cfg: Any) -> dict[str, dict[str, Any]]:
    result = {}
    for task in TASKS:
        policy = resolve_task_policy(cfg, task)
        result[task] = {"model": policy.model, "effort": policy.effort or "off", "max_tokens": policy.max_tokens}
    return result
