"""OpenAI official API gateway, budget guard, cache, and structured multimodal tasks.

Scoped exclusively to the `sueyp_agent` branch:
- Talks ONLY to the user-configured OpenAI endpoint (`OPENAI_BASE_URL`, default
  `https://api.openai.com/v1`, or a developer-owned HTTPS relay forwarding to OpenAI).
- Reads credentials strictly from environment variables (`OPENAI_API_KEY`, optional
  `OPENAI_RELAY_TOKEN`); never logs, persists, or returns secrets or raw `openid`s.
- Enforces a persistent SQLite monthly USD soft circuit breaker, per-user daily
  call quota, SHA-256 response cache, bounded response size, and automatic fallback.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.cookiejar
import ipaddress
import json
import logging
import math
import os
import posixpath
import re
import socket
import sqlite3
import threading
import time
import urllib.parse
import weakref
from collections.abc import Awaitable, Callable, Iterable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html import escape
from io import BytesIO
from typing import Any, Iterator, Literal
from unicodedata import category, normalize
from urllib.parse import urlparse

import httpx
from PIL import Image, ImageOps

from app.db_sync import schedule_sync
from app.engine import MUSHROOM_AVOID_TERMS, SEAFOOD_AVOID_TERMS, SOY_AVOID_TERMS, _NON_MEAT_NAMES
from app.llm_routing import TASKS, TaskPolicy, resolve_task_policy, routing_profile, task_summaries
from app.pricing import convert_amount, ingredient_key
from app.store import MAX_EXCLUSIONS, strict_fridge_key

_LOG = logging.getLogger(__name__)
_CHINA_TZ = timezone(timedelta(hours=8))
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_MAX_IMAGE_PIXELS = 4_000_000
_STALE_RESERVATION_SECONDS = 180
_DB_LOCK = threading.Lock()
_HTTP_POOL_LOCK = threading.Lock()
_CAPABILITY_CACHE_LOCK = threading.Lock()
_CAPABILITY_TTL_SECONDS = 1800.0
_CAPABILITY_CACHE_MAX_ENTRIES = 64
_UNSUPPORTED_JSON_SCHEMA: dict[tuple[int, str, str, str, str], float] = {}
_UNSUPPORTED_REASONING: dict[tuple[int, str, str, str, str], float] = {}
_UNSUPPORTED_STREAM_OPTIONS: dict[tuple[int, str, str, str], float] = {}
_PRIMARY_OUTAGE_COOLDOWN_SECONDS = 45.0
_PRIMARY_OUTAGE_UNTIL: dict[tuple[int, str], tuple[float, float]] = {}
_PRIMARY_READ_TIMEOUTS: dict[tuple[int, str], float] = {}
_UNREACHABLE_HTTP_STATUSES = frozenset({521, 522, 523, 525, 526, 530})
_RETRYABLE_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504, 520, 524})
_FAILOVER_HTTP_STATUSES = frozenset({401, 403, 404, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 525, 526, 530})
_OUTAGE_COOLDOWN_HTTP_STATUSES = frozenset({502, 503, 521, 522, 523, 525, 526, 530})
_TRANSPORT_TOKENS: weakref.WeakKeyDictionary[Any, int] = weakref.WeakKeyDictionary()
_TRANSPORT_SEQ = 0
_VALID_REASONING_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high"})
_VALID_VISION_DETAILS = frozenset({"low", "auto", "high"})
_SYNC_CLIENTS: dict[str | None, httpx.Client] = {}
_ASYNC_CLIENTS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str | None, httpx.AsyncClient]] = weakref.WeakKeyDictionary()
_OPENAI_ASYNC_SEMS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()
_OPENAI_SYNC_SEM = threading.BoundedSemaphore(4)
_OPENAI_VISION_SEM = threading.BoundedSemaphore(2)
_INFLIGHT_VISION_LOCK = threading.Lock()
_INFLIGHT_VISION: dict[tuple[str | None, str, bool, int | None], Future[dict[str, Any] | None]] = {}
_IMAGE_PREPROCESS_SEM = threading.BoundedSemaphore(2)
_INITIALIZED_DBS: set[tuple[str, int, int]] = set()
_DEFAULT_CACHE_TTL_SECONDS = 24 * 3600
_MAX_CACHE_ROWS = 250

# Pricing in USD per 1,000,000 tokens (input, cached_input, output).
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float, float]] = {
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-6.1-terra": (2.00, 0.20, 12.00),
    "gpt-6.1-sol": (3.00, 0.30, 15.00),
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
    "gpt-6-sol": (2.00, 0.10, 10.00),
    "gpt-6-astra": (10.00, 0.50, 50.00),
    "gpt-6.2-astra": (10.00, 0.50, 50.00),
    "gpt-6.3-astra": (10.00, 0.50, 50.00),
    "gpt-5.6-luna": (0.10, 0.01, 0.50),
    "gpt-5.6-sol": (5.00, 0.50, 30.00),
    "gpt-5.6-terra": (2.00, 0.20, 12.00),
    "codex-auto-review": (2.00, 0.20, 10.00),
    "gpt-5.4-nano": (0.10, 0.01, 0.40),
    "gpt-5.4-mini": (0.40, 0.04, 1.60),
    "gpt-5.4": (2.00, 0.20, 10.00),
    "gpt-5-nano": (0.05, 0.005, 0.40),
    "gpt-5-mini": (0.25, 0.025, 2.00),
    "gpt-5": (1.25, 0.125, 10.00),
    "o4-mini": (1.10, 0.275, 4.40),
    "o3-mini": (1.10, 0.55, 4.40),
    "o3": (2.00, 0.50, 8.00),
    "gpt-4.1-nano": (0.10, 0.025, 0.40),
    "gpt-4.1-mini": (0.40, 0.10, 1.60),
    "gpt-4.1": (2.00, 0.50, 8.00),
    "gpt-4o-mini": (0.15, 0.075, 0.60),
    "gpt-4o": (2.50, 1.25, 10.00),
}
_DEFAULT_PRICING_PER_1M: tuple[float, float, float] = (2.00, 0.50, 8.00)
_VALID_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_FORBIDDEN_EXTRA_HEADERS = frozenset({
    "accept-encoding",
    "authorization",
    "connection",
    "content-length",
    "content-type",
    "cookie",
    "forwarded",
    "host",
    "keep-alive",
    "proxy-authorization",
    "transfer-encoding",
    "upgrade",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-relay-token",
})

_AVOID_SYNONYMS: dict[str, tuple[str, ...]] = {
    "辣": ("辣", "辣椒", "小米辣", "小米椒", "干椒", "朝天椒", "泡椒", "剁椒", "微辣", "麻辣", "香辣", "酸辣", "水煮", "藤椒", "青椒", "尖椒", "线椒"),
    "番茄": ("番茄", "西红柿", "西红柿酱"),
    "土豆": ("土豆", "马铃薯", "洋芋"),
    "大豆": SOY_AVOID_TERMS,
    "海鲜": SEAFOOD_AVOID_TERMS,
    "内脏": ("猪肝", "鸡肝", "鸭肝", "鹅肝", "猪肚", "牛肚", "毛肚", "肥肠", "大肠", "猪腰", "腰花", "鸭肠", "鸡胗", "鸭胗", "鸭血", "猪血", "百叶", "内脏"),
    "香菜": ("香菜", "芫荽"),
    "葱": ("葱", "小葱", "大葱", "葱花", "香葱", "洋葱"),
    "姜": ("姜", "生姜", "老姜", "嫩姜", "姜片", "姜丝", "姜末"),
    "蒜": ("蒜", "大蒜", "蒜末", "蒜片", "蒜蓉", "蒜瓣", "蒜苗", "蒜薹"),
    "花生": ("花生", "落花生", "长生果", "花生米", "花生仁", "花生碎", "花生粒", "花生粉", "花生糊", "花生酥", "花生酱", "花生油", "宫保", "peanut", "peanuts", "peanutbutter", "arachis", "groundnut"),
    "坚果": ("坚果", "花生", "花生酱", "核桃", "腰果", "杏仁", "巴旦木", "松子", "开心果", "榛子", "夏威夷果", "碧根果", "芝麻", "walnut", "almond", "cashew", "hazelnut", "pistachio", "pecan", "macadamia"),
    "虾": (
        "虾", "虾仁", "大虾", "对虾", "基围虾", "明虾", "青虾", "河虾", "海虾", "白虾", "红虾", "草虾",
        "黑虎虾", "甜虾", "北极虾", "斑节虾", "罗氏虾", "南美虾", "鲜虾", "活虾", "冰鲜虾", "冻虾",
        "龙虾", "小龙虾", "皮皮虾", "螯虾", "鳌虾", "小虾", "毛虾", "磷虾", "虾类",
        "海米", "开洋", "金钩", "虾米", "虾皮", "虾干", "虾滑", "虾球", "虾饺", "虾酱", "虾膏", "虾油", "虾肉", "虾丸", "虾饼", "虾籽", "虾子",
        "shrimp", "prawn",
    ),
    "牛奶": (
        "乳制品", "奶制品", "鲜奶", "纯奶", "脱脂奶", "低脂奶", "全脂奶", "高钙奶", "常温奶", "灭菌奶",
        "有机奶", "儿童奶", "早餐奶", "风味奶", "风味乳", "调制奶", "复原奶", "双皮奶",
        "奶皮子", "奶皮", "奶豆腐", "奶片", "奶砖", "奶疙瘩", "奶贝", "奶条", "乳扇", "乳饼",
        "奶酥", "奶冻", "奶黄", "起司", "起士", "吉士", "优酪乳", "优格", "酪乳", "酸酪", "乳饮料", "含乳饮料", "乳酸菌", "乳饮",
        "干酪", "再制干酪", "凝乳", "乳脂", "乳脂肪", "马苏里拉", "帕玛森", "帕尔玛", "切达", "车打", "布里", "卡门贝尔", "里科塔", "马斯卡彭", "菲达",
        "马奶", "驼奶", "骆驼奶", "牦牛奶", "水牛奶", "山羊奶", "绵羊奶",
        "奶粉", "乳粉", "全脂乳粉", "脱脂乳粉", "配方乳粉", "乳清", "牛奶", "鲜牛奶", "纯牛奶",
        "牛乳", "鲜牛乳", "纯牛乳", "生牛乳", "水牛乳", "巴氏杀菌牛乳", "巴氏杀菌乳", "巴氏乳",
        "灭菌乳", "调制乳", "发酵乳", "复原乳", "生乳", "脱脂乳", "全脂乳", "低脂乳", "有机乳", "高钙乳",
        "羊乳", "羊奶", "鲜乳", "纯乳", "酸乳", "舒化奶", "乳酪", "淡奶油", "稀奶油", "鲜奶油", "奶油", "黄油", "芝士", "奶酪",
        "炼乳", "炼奶", "淡奶", "奶昔", "奶盖", "奶精", "酸奶",
        "牛奶蛋白", "牛奶蛋白质", "牛乳蛋白", "牛乳蛋白质", "乳蛋白", "乳蛋白质", "酪蛋白", "乳清蛋白", "奶蛋白", "奶蛋白质", "乳糖",
        "milk", "dairy", "whey", "casein", "butter", "cheese", "cream", "yogurt", "lactose",
    ),
    "鸡蛋": (
        "鸡蛋", "鸭蛋", "鹅蛋", "鹌鹑蛋", "鸽子蛋", "皮蛋", "咸蛋", "松花蛋", "变蛋", "卤蛋", "茶叶蛋",
        "虎皮蛋", "水煮蛋", "白煮蛋", "溏心蛋", "糖心蛋", "温泉蛋", "太阳蛋", "全蛋",
        "土鸡蛋", "草鸡蛋", "柴鸡蛋", "笨鸡蛋", "鲜鸡蛋", "初生蛋", "无菌蛋",
        "蛋液", "蛋黄", "蛋清", "鸡蛋白", "鸡蛋白粉", "全蛋粉", "蛋黄粉", "蛋白液", "滑蛋", "炒蛋", "蒸蛋", "煎蛋", "荷包蛋",
        "蛋饼", "蛋花", "蛋花汤", "蛋炒", "蛋炒饭", "蛋包饭", "蛋堡", "鸡蛋羹", "蛋羹", "蛋挞", "蛋卷", "蛋皮", "蛋丝", "蛋饺", "鸡蛋干", "鸡蛋糕",
        "albumen", "albumin", "eggyolk", "eggwhite",
    ),
    "香菇": ("香菇", "花菇", "冬菇"),
    "蘑菇": MUSHROOM_AVOID_TERMS,
    "胡萝卜": ("胡萝卜", "红萝卜"),
    "芹菜": ("芹菜", "西芹", "香芹"),
    "羊肉": ("羊肉", "羊排", "羊腿", "羊腩", "羊蝎子"),
    "牛肉": ("牛肉", "牛腩", "肥牛", "牛排", "牛腱", "牛里脊", "牛肋条", "牛筋"),
    "猪肉": ("猪肝", "猪肚", "猪油", "猪肉", "五花肉", "排骨", "里脊", "猪蹄", "腊肉", "培根", "火腿", "午餐肉", "猪脚", "腊肠", "肉末", "肉丝", "肉片"),
    "鸡肉": ("鸡中翅", "鸡油", "鸡汤", "鸡肉", "鸡腿", "鸡翅", "鸡胸", "鸡爪", "乌鸡", "仔鸡", "鸡胗"),
    "鸭肉": ("鸭肉", "鸭腿", "鸭血", "老鸭", "烤鸭"),
}
_COMPOUND_AVOID_SPLITS: dict[str, tuple[str, ...]] = {
    "葱姜蒜": ("葱", "姜", "蒜"),
    "葱蒜": ("葱", "蒜"),
    "葱姜": ("葱", "姜"),
    "姜蒜": ("姜", "蒜"),
    "鱼虾": ("鱼", "虾"),
    "虾蟹": ("虾", "蟹"),
    "牛羊": ("牛肉", "羊肉"),
    "猪牛": ("猪肉", "牛肉"),
}
_ALL_VEG_FORBIDDEN: tuple[str, ...] = tuple(dict.fromkeys((
    "猪肉", "五花肉", "排骨", "里脊", "猪蹄", "腊肉", "培根", "火腿", "午餐肉", "猪脚", "腊肠", "肉末", "肉丝", "肉片", "红烧肉", "回锅肉", "小炒肉", "糖醋排骨",
    "牛肉", "牛腩", "肥牛", "牛排", "牛腱", "牛骨", "羊肉", "羊排", "羊腩", "猪油", "牛油", "猪骨", "排骨汤", "肉汤", "骨汤", "骨头汤",
    "鸡中翅", "乌鸡", "鸡胗", "鸡油", "鸡肝", "鸭肝", "猪肚", "鹅肝", "牡蛎", "鲍鱼", "蛤蜊", "虾仁", "海参",
    "鸡肉", "鸡腿", "鸡翅", "鸡胸", "鸡爪", "鸡汤", "鸡精", "鸡粉", "老母鸡", "火鸡",
    "鸭肉", "鸭腿", "鸭血", "鸭汤", "烤鸭", "烧鸭", "盐水鸭", "板鸭", "鹅", "鹅肉",
    "香肠", "热狗", "肉丸", "鱼丸", "肉松",
    "鸡蛋", "鸭蛋", "鹅蛋", "鹌鹑蛋", "鸽子蛋", "皮蛋", "咸蛋", "松花蛋", "变蛋", "卤蛋", "茶叶蛋", "虎皮蛋", "水煮蛋", "白煮蛋", "溏心蛋", "糖心蛋", "温泉蛋", "太阳蛋", "全蛋", "鸡蛋羹", "蛋羹", "蛋挞", "蛋卷", "蛋皮", "蛋丝", "蛋饺", "鸡蛋干", "鸡蛋糕",
    "土鸡蛋", "草鸡蛋", "柴鸡蛋", "笨鸡蛋", "鲜鸡蛋", "初生蛋", "无菌蛋",
    "蛋液", "蛋黄", "蛋清", "鸡蛋白", "蛋白液", "滑蛋", "炒蛋", "蒸蛋", "煎蛋", "荷包蛋", "蛋饼", "蛋花", "蛋花汤", "蛋炒", "蛋炒饭",
    "牛奶", "鲜奶", "纯奶", "脱脂奶", "低脂奶", "全脂奶", "高钙奶", "常温奶", "灭菌奶",
    "有机奶", "儿童奶", "早餐奶", "风味奶", "风味乳", "调制奶", "复原奶", "双皮奶",
    "奶皮子", "奶皮", "奶豆腐", "奶片", "奶砖", "奶疙瘩", "奶贝", "奶条", "乳扇", "乳饼",
    "奶酥", "奶冻", "奶黄", "起司", "起士", "吉士", "优酪乳", "优格", "酪乳", "酸酪", "乳饮料", "含乳饮料", "乳酸菌", "乳饮",
    "干酪", "再制干酪", "凝乳", "乳脂", "乳脂肪", "马苏里拉", "帕玛森", "帕尔玛", "切达", "车打", "布里", "卡门贝尔", "里科塔", "马斯卡彭", "菲达",
    "马奶", "驼奶", "骆驼奶", "牦牛奶", "水牛奶", "山羊奶", "绵羊奶",
    "鲜牛奶", "纯牛奶", "牛乳", "鲜牛乳", "纯牛乳", "生牛乳", "水牛乳", "巴氏杀菌牛乳", "巴氏杀菌乳", "巴氏乳",
    "灭菌乳", "调制乳", "发酵乳", "复原乳", "生乳", "脱脂乳", "全脂乳", "低脂乳", "有机乳", "高钙乳", "羊乳", "羊奶", "鲜乳", "纯乳",
    "酸乳", "舒化奶", "乳粉", "乳酪", "酸奶", "奶粉", "乳清", "奶酪", "芝士", "黄油", "奶油", "淡奶油", "稀奶油", "鲜奶油", "炼乳", "炼奶", "淡奶", "奶昔", "奶盖", "奶精",
    "牛奶蛋白", "牛奶蛋白质", "牛乳蛋白", "牛乳蛋白质", "乳蛋白", "乳蛋白质", "酪蛋白", "乳清蛋白", "奶蛋白", "奶蛋白质", "乳糖",
    "虾", "蟹", "鱼", "贝", "生蚝", "扇贝", "蛤", "花甲", "鱿鱼", "海鲜", "蚝油", "鱼露", "虾酱", "虾皮", "瑶柱", "干贝", "蛏", "内脏", "猪肝", "肥肠", "毛肚",
    *(t for t in SEAFOOD_AVOID_TERMS if t not in {"海带", "紫菜"}),
)))
_PLANT_FALSE_POSITIVE_RE = _NON_MEAT_NAMES
_ANIMAL_TERMS = frozenset((*_ALL_VEG_FORBIDDEN, *SEAFOOD_AVOID_TERMS, "牛", "鸡", "鸭", "羊", "肉", "蛋", "奶", "鹿", "猴"))
_VEG_REQUEST = re.compile(r"(?<!不)(?<!不用)(?<!不要)(?<!不想)(?:全素|纯素|吃素|素食)")


def requests_all_veg(*texts: str) -> bool:
    return any(_VEG_REQUEST.search(str(text or "")) for text in texts)


# Optional test hook transports (sync and async).
_TEST_SYNC_TRANSPORT: httpx.BaseTransport | None = None
_TEST_ASYNC_TRANSPORT: httpx.AsyncBaseTransport | None = None


class OpenAIQuotaError(RuntimeError):
    """Raised when the monthly budget or per-user daily call limit is reached."""

    def __init__(self, code: Literal["budget_exhausted", "daily_limit_reached"], message: str):
        super().__init__(message)
        self.code = code


class AgentBusyError(RuntimeError):
    """Local admission limit reached before dispatch."""


class InvalidAgentResponse(RuntimeError):
    """Upstream returned unusable structured output."""


class OpenAIConfigError(RuntimeError):
    """Raised when OpenAI is disabled, unconfigured, or has an invalid base URL."""


class AccountDeletedError(RuntimeError):
    """Raised when user data was cleared after a request began."""


class _IncompleteOrFailedResponseError(ValueError):
    """Raised when HTTP 200 Responses payload is incomplete/failed/empty while carrying real usage."""

    def __init__(self, message: str, *, usage: tuple[int, int, int] = (0, 0, 0)):
        super().__init__(message)
        self.usage = usage


class _RejectedAgentResponse(_IncompleteOrFailedResponseError, InvalidAgentResponse):
    """Reject unsafe tool output while preserving reported usage for settlement."""


@dataclass(frozen=True)
class OpenAIFallbackConfig:
    api_key: str
    base_url: str
    relay_token: str = ""
    wire_api: Literal["chat_completions", "responses"] = "chat_completions"
    extra_headers: tuple[tuple[str, str], ...] = ()
    model_main: str = ""
    model_vision: str = ""
    model_fast: str = ""
    stream: bool = False
    budget_unlimited: bool = False

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.base_url)

    @property
    def relay_mode(self) -> Literal["official", "custom_relay"]:
        return "official" if _normalized_host(self.base_url) == "api.openai.com" else "custom_relay"


@dataclass(frozen=True)
class OpenAIAgentConfig:
    enabled: bool
    vision_parallel: bool
    api_key: str
    base_url: str
    relay_token: str
    model_main: str
    model_vision: str
    model_fast: str
    monthly_budget_usd: float
    daily_user_limit: int
    timeout_seconds: float
    wire_api: Literal["chat_completions", "responses"] = "chat_completions"
    extra_headers: tuple[tuple[str, str], ...] = ()
    reasoning_effort: str = "low"
    vision_detail: Literal["low", "auto", "high"] = "auto"
    stream: bool = False
    fallback: OpenAIFallbackConfig | None = None
    budget_unlimited: bool = False
    daily_limit_explicit: bool = False
    fallback_monthly_budget_usd: float | None = None
    endpoint_role: Literal["primary", "fallback"] = "primary"
    isolate_role_budget: bool = False
    shared_monthly_budget_usd: float | None = None

    @property
    def unlimited_daily(self) -> bool:
        return self.budget_unlimited and (not self.daily_limit_explicit or self.daily_user_limit == 0)

    @property
    def configured(self) -> bool:
        return self.enabled and bool(self.api_key)

    @property
    def vision_enabled(self) -> bool:
        return self.configured and self.vision_parallel

    @property
    def relay_mode(self) -> Literal["official", "custom_relay"]:
        return "official" if _normalized_host(self.base_url) == "api.openai.com" else "custom_relay"


def _parse_strict_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() not in {"0", "false", "no", "off"}


def _parse_float(value: str | None, default: float, *, minimum: float, maximum: float) -> float:
    if value is None or not value.strip():
        return default
    try:
        parsed = float(value.strip())
    except ValueError:
        return default
    if not math.isfinite(parsed):
        return default
    return max(minimum, min(maximum, parsed))


def _parse_int(value: str | None, default: int, *, minimum: int, maximum: int) -> int:
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, parsed))


def _is_unsafe_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        if address.is_site_local or address.scope_id is not None:
            return True
        address = address.ipv4_mapped or address
    return not address.is_global or address.is_reserved or address.is_multicast


def _normalized_host(raw_url: str) -> str:
    try:
        raw_host = httpx.URL(raw_url).raw_host
    except (httpx.InvalidURL, ValueError):
        raw_host = b""
    if raw_host:
        return raw_host.decode("ascii", errors="ignore").strip().rstrip(".").lower()
    return (urlparse(raw_url).hostname or "").strip().rstrip(".").lower()


def _validate_base_url(raw: str, *, extra_secrets: Iterable[str] = ()) -> str:
    url = (raw or "https://api.openai.com/v1").strip().rstrip("/")
    if any(ch.isspace() or ord(ch) < 32 or ch in "\\?#" for ch in url):
        raise OpenAIConfigError("OPENAI_BASE_URL 包含非法字符。")
    try:
        parsed = urlparse(url)
        hx = httpx.URL(url)
        host = hx.raw_host.decode("ascii").strip().rstrip(".").lower()
        port = parsed.port
    except (httpx.InvalidURL, ValueError, UnicodeDecodeError) as exc:
        raise OpenAIConfigError("OPENAI_BASE_URL 主机或端口无效。") from exc
    if port == 0:
        raise OpenAIConfigError("OPENAI_BASE_URL 端口无效。")
    if parsed.username or parsed.password or not host or "%" in host:
        raise OpenAIConfigError("OPENAI_BASE_URL 必须为合法的 HTTPS 地址（本地调试允许 127.0.0.1/localhost）。")
    if _url_contains_secret(url, extra_secrets=extra_secrets):
        raise OpenAIConfigError("OPENAI_BASE_URL 不允许包含敏感凭据。")
    if parsed.scheme == "http" and host in {"127.0.0.1", "localhost", "::1"}:
        return url
    if parsed.scheme != "https":
        raise OpenAIConfigError("OPENAI_BASE_URL 必须为合法的 HTTPS 地址（本地调试允许 127.0.0.1/localhost）。")
    if host == "localhost":
        raise OpenAIConfigError("OPENAI_BASE_URL HTTPS 仅允许公网地址。")
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        return url
    if _is_unsafe_ip(literal_ip):
        raise OpenAIConfigError("OPENAI_BASE_URL 不允许指向内网、回环或保留 IP 地址。")
    return url


def _reset_runtime_caches() -> None:
    """Clear in-process upstream capability and outage caches (useful in tests)."""
    with _CAPABILITY_CACHE_LOCK:
        _UNSUPPORTED_JSON_SCHEMA.clear()
        _UNSUPPORTED_REASONING.clear()
        _UNSUPPORTED_STREAM_OPTIONS.clear()
        _PRIMARY_OUTAGE_UNTIL.clear()
        _PRIMARY_READ_TIMEOUTS.clear()
    try:
        from app import dining_agent as _da
        _da._clear_active_constraints()
    except Exception:
        pass


def _transport_token(transport: Any) -> int:
    """Assign a monotonic, GC-safe identity token to a test transport (0 for production)."""
    global _TRANSPORT_SEQ
    if transport is None:
        return 0
    with _CAPABILITY_CACHE_LOCK:
        token = _TRANSPORT_TOKENS.get(transport)
        if token is None:
            _TRANSPORT_SEQ += 1
            token = _TRANSPORT_SEQ
            try:
                _TRANSPORT_TOKENS[transport] = token
            except TypeError:
                return token
        return token


def _ttl_cache_has(store: dict[Any, float], lock: threading.Lock, key: Any) -> bool:
    now = time.monotonic()
    with lock:
        expires_at = store.get(key)
        if expires_at is None:
            return False
        if expires_at <= now:
            store.pop(key, None)
            return False
        return True


def _ttl_cache_mark(store: dict[Any, float], lock: threading.Lock, key: Any, ttl_seconds: float, max_entries: int) -> None:
    now = time.monotonic()
    with lock:
        store[key] = now + ttl_seconds
        if len(store) > max_entries:
            expired = [k for k, exp in store.items() if exp <= now]
            for k in expired:
                store.pop(k, None)
            while len(store) > max_entries:
                oldest = min(store.items(), key=lambda pair: pair[1])[0]
                store.pop(oldest, None)


def _verify_public_egress(target_url: str, *, extra_secrets: Iterable[str] = ()) -> None:
    """Verify non-loopback custom relay hostnames resolve exclusively to public IPs before opening a live socket."""
    if _url_contains_secret(target_url, extra_secrets=extra_secrets):
        raise OpenAIConfigError("OPENAI_BASE_URL 不允许包含敏感凭据。")
    parsed = urlparse(target_url)
    host = _normalized_host(target_url)
    if not host or host in {"api.openai.com", "127.0.0.1", "localhost", "::1"}:
        return
    try:
        literal = ipaddress.ip_address(host)
        if _is_unsafe_ip(literal):
            raise OpenAIConfigError("OPENAI_BASE_URL 解析为非公网地址，已拦截。")
        return
    except ValueError:
        pass
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise OpenAIConfigError("无法解析 OPENAI_BASE_URL 主机名。") from exc
    if not records:
        raise OpenAIConfigError("无法解析 OPENAI_BASE_URL 主机名。")
    for rec in records:
        addr = ipaddress.ip_address(rec[4][0])
        if _is_unsafe_ip(addr):
            raise OpenAIConfigError("OPENAI_BASE_URL 解析包含内网或保留 IP，已拦截。")


def _parse_wire_api(value: str | None) -> Literal["chat_completions", "responses"]:
    clean = (value or "").strip().lower()
    if clean in {"responses", "response"}:
        return "responses"
    return "chat_completions"


def _parse_reasoning_effort(value: str | None, *, default: str = "low") -> str:
    if value is None:
        return default
    clean = value.strip().lower()
    if not clean:
        return default
    if clean in {"off", "disabled", "false", "0"}:
        return ""
    if clean in _VALID_REASONING_EFFORTS:
        return clean
    return default


def _parse_vision_detail(value: str | None) -> Literal["low", "auto", "high"]:
    clean = (value or "").strip().lower()
    if clean in _VALID_VISION_DETAILS:
        return clean  # type: ignore[return-value]
    return "auto"


def _parse_extra_headers(raw: str | None) -> tuple[tuple[str, str], ...]:
    text = (raw or "").strip()
    if not text:
        return ()
    pairs: list[tuple[str, str]] = []
    if text.startswith("{"):
        try:
            loaded = json.loads(text)
        except ValueError:
            return ()
        if not isinstance(loaded, dict):
            return ()
        for k, v in loaded.items():
            if isinstance(k, str) and isinstance(v, str):
                pairs.append((k, v))
    else:
        for chunk in re.split(r"[;,]", text):
            entry = chunk.strip()
            if not entry or "=" not in entry:
                continue
            k, v = entry.split("=", 1)
            pairs.append((k, v))
    cleaned: dict[str, tuple[str, str]] = {}
    for raw_k, raw_v in pairs:
        k = raw_k.strip()
        v = raw_v.strip()
        if not k or not v or len(v) > 512:
            continue
        if not _VALID_HEADER_NAME_RE.match(k):
            continue
        if k.lower() in _FORBIDDEN_EXTRA_HEADERS:
            continue
        if not all(32 <= ord(ch) <= 126 for ch in v):
            continue
        cleaned[k.lower()] = (k, v)
        if len(cleaned) >= 8:
            break
    return tuple(cleaned.values())


def _is_official_openai_url(base_url: str) -> bool:
    # Match httpx.URL IDNA/punycode normalization so fullwidth dots (e.g. api。openai。com)
    # cannot evade the official OpenAI monthly budget guard.
    try:
        parsed = httpx.URL(base_url.strip())
        host = (parsed.raw_host.decode("ascii", errors="strict") if parsed.raw_host else parsed.host).strip().lower().rstrip(".")
    except Exception:
        return True
    return host == "api.openai.com" or host.endswith(".openai.com")


_EXPLICIT_SECRET_ENV_VARS: tuple[str, ...] = (
    "OPENAI_API_KEY",
    "OPENAI_RELAY_TOKEN",
    "OPENAI_FALLBACK_API_KEY",
    "OPENAI_FALLBACK_RELAY_TOKEN",
    "LLM_API_KEY",
    "AGY_POOL_API_KEY",
    "CODEX_POOL_API_KEY",
    "DEEPSEEK_API_KEY",
    "DASHSCOPE_API_KEY",
    "QWEN_API_KEY",
    "ARK_API_KEY",
    "DOUBAO_API_KEY",
    "ZHIPU_API_KEY",
    "MOONSHOT_API_KEY",
    "KIMI_API_KEY",
    "OLLAMA_API_KEY",
    "AMAP_WEB_SERVICE_KEY",
    "WANFAN_API_TOKEN",
    "WANFAN_ADMIN_TOKEN",
    "WANFAN_TRUSTED_GATEWAY_TOKEN",
    "WANFAN_GATEWAY_SECRET",
    "AUTH_SECRET",
    "JWT_SECRET",
)
_SECRET_ENV_SUFFIXES: tuple[str, ...] = (
    "_KEY",
    "_TOKEN",
    "_SECRET",
    "_PASSWORD",
    "_PASSWD",
    "_CREDENTIAL",
)
_NON_SECRET_EXTRA_HEADERS: frozenset[str] = frozenset({
    "user-agent", "accept", "accept-language", "content-type",
    "http-referer", "referer", "origin", "x-title", "x-request-id", "x-stainless-lang",
})
_BENIGN_SHORT_SUBSTRS: frozenset[str] = frozenset({"test", "demo", "mock", "fake", "dev", "key", "none", "null", "true", "false"})
_COMMON_TLDS: frozenset[str] = frozenset({"test", "com", "net", "org", "io", "ai", "cn", "dev", "local", "invalid", "app", "co"})
_RUNTIME_SECRET_SOURCES: "weakref.WeakSet[Any]" = weakref.WeakSet()
_RUNTIME_SECRET_LOCK = threading.Lock()


def register_runtime_secret_source(source: Any) -> None:
    """Register a live runtime object (e.g. LLMOrchestrator) exposing `_pool_secret_values()`."""
    with _RUNTIME_SECRET_LOCK:
        _RUNTIME_SECRET_SOURCES.add(source)


def _runtime_secret_values() -> list[str]:
    with _RUNTIME_SECRET_LOCK:
        sources = list(_RUNTIME_SECRET_SOURCES)
    out: list[str] = []
    for src in sources:
        getter = getattr(src, "_pool_secret_values", None)
        if callable(getter):
            try:
                for val in getter():
                    if isinstance(val, str) and val.strip():
                        out.append(val.strip())
            except Exception:
                continue
    return out


def _secret_substr_allowed(secret: str) -> bool:
    return bool(secret) and (len(secret) >= 5 or secret.lower() not in _BENIGN_SHORT_SUBSTRS)


def _collect_env_secrets() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Gather configured primary, fallback, pool, gateway, runtime, and header credentials.

    Returns ``(key_secrets, header_secrets)`` so explicit API keys, tokens, secrets,
    and auth-named extra headers enforce strict substring checks while generic extra
    headers avoid false positives on short values.
    """
    key_secrets: list[str] = []
    seen_vars: set[str] = set()
    for var in _EXPLICIT_SECRET_ENV_VARS:
        seen_vars.add(var)
        val = os.getenv(var, "").strip()
        if val:
            key_secrets.append(val)
    for var, raw_val in os.environ.items():
        if var in seen_vars:
            continue
        upper = var.upper()
        if upper.endswith(_SECRET_ENV_SUFFIXES):
            val = raw_val.strip()
            if val:
                key_secrets.append(val)
    key_secrets.extend(_runtime_secret_values())
    header_secrets: list[str] = []
    for hdr_var in ("OPENAI_EXTRA_HEADERS", "OPENAI_FALLBACK_EXTRA_HEADERS"):
        for hk, hv in _parse_extra_headers(os.getenv(hdr_var)):
            if not hv:
                continue
            if hk.lower() in _NON_SECRET_EXTRA_HEADERS:
                header_secrets.append(hv)
            else:
                key_secrets.append(hv)
    return tuple(dict.fromkeys(key_secrets)), tuple(dict.fromkeys(header_secrets))


def _url_contains_secret(raw_url: str, extra_secrets: Iterable[str] = ()) -> bool:
    clean = (raw_url or "").strip()
    if not clean:
        return False
    try:
        u = httpx.URL(clean)
        host = (u.raw_host.decode("ascii", errors="ignore") if u.raw_host else u.host or "").lower().rstrip(".")
        path = (u.path or "")
        query = (u.query.decode("ascii", errors="ignore") if isinstance(u.query, bytes) else str(u.query or ""))
    except Exception:
        return False
    env_keys, env_hdrs = _collect_env_secrets()
    key_secrets = tuple(dict.fromkeys([*env_keys, *(s.strip() for s in extra_secrets if isinstance(s, str) and s.strip())]))
    host_unq = urllib.parse.unquote(host)
    host_labels = host_unq.split(".")
    host_non_tld = ".".join(host_labels[:-1]) if len(host_labels) >= 2 and host_labels[-1] in _COMMON_TLDS else host_unq
    path_unq = urllib.parse.unquote(path)
    query_unq = urllib.parse.unquote(query)
    path_segs = [seg for seg in path_unq.split("/") if seg]
    for s in key_secrets:
        if not s:
            continue
        sl = s.lower()
        if host == sl or host_unq == sl or sl in host_labels[:-1] or (_secret_substr_allowed(s) and sl in host_non_tld):
            return True
        if s in path_segs or (query_unq and s == query_unq):
            return True
        if _secret_substr_allowed(s) and (s in path or s in path_unq or s in query or s in query_unq):
            return True
    for s in env_hdrs:
        if not s:
            continue
        sl = s.lower()
        if host == sl or host_unq == sl or s in path_segs or (len(s) >= 6 and (sl in host_non_tld or s in path or s in path_unq or s in query or s in query_unq)):
            return True
    return False


def _is_secret_model_value(
    value: str,
    key_secrets: Iterable[str],
    header_secrets: Iterable[str] = (),
) -> bool:
    if not isinstance(value, str) or not value:
        return False
    lower = value.lower()
    if (
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}", value)
        or "://" in value
        or lower.startswith(("sk-", "bearer "))
    ):
        return True
    for s in key_secrets:
        if not s:
            continue
        if value == s or (_secret_substr_allowed(s) and s in value):
            return True
    for s in header_secrets:
        if not s:
            continue
        if value == s or (len(s) >= 6 and s in value):
            return True
    return False


def _clean_model_setting(
    raw: str,
    default: str,
    key_secrets: Iterable[str],
    var_name: str,
    header_secrets: Iterable[str] = (),
) -> str:
    value = raw.strip()
    if not value:
        return default
    if _is_secret_model_value(value, key_secrets, header_secrets):
        _LOG.warning("Ignoring invalid or credential-like %s setting", var_name)
        return ""
    return value


def _load_fallback_config(
    *,
    default_stream: bool,
    key_secrets: Iterable[str] = (),
    header_secrets: Iterable[str] = (),
) -> OpenAIFallbackConfig | None:
    fb_url_raw = os.getenv("OPENAI_FALLBACK_BASE_URL", "").strip()
    fb_key = os.getenv("OPENAI_FALLBACK_API_KEY", "").strip()
    if not fb_url_raw or not fb_key:
        return None
    try:
        fb_url = _validate_base_url(fb_url_raw)
    except OpenAIConfigError:
        _LOG.warning("Ignoring invalid OPENAI_FALLBACK_BASE_URL")
        return None
    fb_relay = os.getenv("OPENAI_FALLBACK_RELAY_TOKEN", "").strip()
    fb_headers = _parse_extra_headers(os.getenv("OPENAI_FALLBACK_EXTRA_HEADERS"))
    fb_keys = [*key_secrets, fb_key, fb_relay]
    fb_hdrs = [*header_secrets, *(hv for _, hv in fb_headers)]
    return OpenAIFallbackConfig(
        api_key=fb_key,
        base_url=fb_url,
        relay_token=fb_relay,
        wire_api=_parse_wire_api(os.getenv("OPENAI_FALLBACK_WIRE_API")),
        extra_headers=fb_headers,
        model_main=_clean_model_setting(os.getenv("OPENAI_FALLBACK_MODEL_MAIN", ""), "", fb_keys, "OPENAI_FALLBACK_MODEL_MAIN", fb_hdrs),
        model_vision=_clean_model_setting(os.getenv("OPENAI_FALLBACK_MODEL_VISION", ""), "", fb_keys, "OPENAI_FALLBACK_MODEL_VISION", fb_hdrs),
        model_fast=_clean_model_setting(os.getenv("OPENAI_FALLBACK_MODEL_FAST", ""), "", fb_keys, "OPENAI_FALLBACK_MODEL_FAST", fb_hdrs),
        stream=_parse_bool(os.getenv("OPENAI_FALLBACK_STREAM"), default_stream),
        budget_unlimited=(
            _parse_strict_bool(os.getenv("OPENAI_FALLBACK_BUDGET_UNLIMITED"))
            and not _is_official_openai_url(fb_url)
        ),
    )


def load_config() -> OpenAIAgentConfig:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    relay_token = os.getenv("OPENAI_RELAY_TOKEN", "").strip()
    extra_headers = _parse_extra_headers(os.getenv("OPENAI_EXTRA_HEADERS"))
    wire_api = _parse_wire_api(os.getenv("OPENAI_WIRE_API"))
    stream = _parse_bool(os.getenv("OPENAI_STREAM"), False)
    base_url_raw = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip() or "https://api.openai.com/v1"
    try:
        base_url = _validate_base_url(base_url_raw)
    except OpenAIConfigError:
        base_url = "https://api.openai.com/v1"
        api_key = ""
        relay_token = ""
        extra_headers = ()
    env_keys, env_hdrs = _collect_env_secrets()
    all_keys = [*env_keys, api_key, relay_token]
    all_hdrs = [*env_hdrs, *(hv for _, hv in extra_headers)]
    fallback = _load_fallback_config(default_stream=stream, key_secrets=all_keys, header_secrets=all_hdrs) if api_key else None
    if fallback:
        all_keys.extend([fallback.api_key, fallback.relay_token])
        all_hdrs.extend(hv for _, hv in fallback.extra_headers)
    model_main = _clean_model_setting(os.getenv("OPENAI_MODEL_MAIN", ""), "gpt-4.1-mini", all_keys, "OPENAI_MODEL_MAIN", all_hdrs)
    model_vision = _clean_model_setting(os.getenv("OPENAI_MODEL_VISION", ""), model_main, all_keys, "OPENAI_MODEL_VISION", all_hdrs)
    model_fast = _clean_model_setting(os.getenv("OPENAI_MODEL_FAST", ""), "gpt-4o-mini", all_keys, "OPENAI_MODEL_FAST", all_hdrs)
    # Official paid OpenAI endpoints must always enforce the monthly USD circuit breaker.
    unlimited = _parse_strict_bool(os.getenv("OPENAI_BUDGET_UNLIMITED")) and not _is_official_openai_url(base_url)
    daily_raw = os.getenv("OPENAI_DAILY_USER_LIMIT", "").strip()
    monthly = _parse_float(os.getenv("OPENAI_MONTHLY_BUDGET_USD"), 35.0, minimum=0.0, maximum=40.0)
    fallback_budget = os.getenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "").strip()
    return OpenAIAgentConfig(
        enabled=_parse_bool(os.getenv("OPENAI_ENABLED"), True),
        vision_parallel=_parse_bool(os.getenv("OPENAI_VISION_PARALLEL"), True),
        api_key=api_key,
        base_url=base_url,
        relay_token=relay_token,
        model_main=model_main,
        model_vision=model_vision,
        model_fast=model_fast,
        monthly_budget_usd=monthly,
        budget_unlimited=unlimited,
        fallback_monthly_budget_usd=(
            _parse_float(fallback_budget, monthly, minimum=0.0, maximum=40.0) if fallback_budget else None
        ),
        daily_limit_explicit=bool(daily_raw),
        daily_user_limit=0 if unlimited and daily_raw == "0" else _parse_int(daily_raw, 60, minimum=1, maximum=10000),
        timeout_seconds=_parse_float(os.getenv("OPENAI_TIMEOUT_SECONDS"), 18.0, minimum=3.0, maximum=90.0),
        wire_api=wire_api,
        extra_headers=extra_headers,
        reasoning_effort=_parse_reasoning_effort(os.getenv("OPENAI_REASONING_EFFORT"), default="low"),
        vision_detail=_parse_vision_detail(os.getenv("OPENAI_VISION_DETAIL")),
        stream=stream,
        fallback=fallback,
    )


def is_configured() -> bool:
    return load_config().configured


def is_vision_enabled() -> bool:
    return load_config().vision_enabled


def _is_reasoning_model(model: str) -> bool:
    lower = model.strip().lower().rsplit("/", 1)[-1]
    return lower.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int, cached_tokens: int = 0) -> float:
    lower = model.strip().lower().rsplit("/", 1)[-1]
    rates = _DEFAULT_PRICING_PER_1M
    for prefix, pricing in sorted(_MODEL_PRICING_PER_1M.items(), key=lambda pair: -len(pair[0])):
        if lower == prefix or lower.startswith(prefix + "-"):
            rates = pricing
            break
    in_rate, cached_rate, out_rate = rates
    cached = max(0, min(int(cached_tokens), int(prompt_tokens)))
    uncached = max(0, int(prompt_tokens) - cached)
    out = max(0, int(completion_tokens))
    return round((uncached * in_rate + cached * cached_rate + out * out_rate) / 1_000_000.0, 6)


def _hash_openid(openid: str) -> str:
    clean = (openid or "anonymous").strip()
    return hashlib.sha256(f"openai-user:{clean}".encode("utf-8")).hexdigest()[:16]


def _now_china() -> datetime:
    return datetime.now(_CHINA_TZ)


def _db_file_key(db_path: str) -> tuple[str, int, int]:
    try:
        st = os.stat(db_path)
        return (db_path, st.st_dev, st.st_ino)
    except OSError:
        return (db_path, 0, 0)


def _billing_account_key(cfg: OpenAIAgentConfig) -> str:
    """Stable anonymized billing identity independent of primary/fallback role swaps."""
    host = _normalized_host(cfg.base_url)
    digest = hashlib.sha256(f"{host}|{cfg.api_key}".encode("utf-8")).hexdigest()[:16]
    if cfg.budget_unlimited:
        return f"free:{digest}"
    if _is_official_openai_url(cfg.base_url):
        return "official"
    return f"paid:{digest}"


def _ensure_tables(db_path: str) -> None:
    key = _db_file_key(db_path)
    if key[2] != 0 and key in _INITIALIZED_DBS:
        return
    with _DB_LOCK:
        key = _db_file_key(db_path)
        if key[2] != 0 and key in _INITIALIZED_DBS:
            return
        with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute(
                """CREATE TABLE IF NOT EXISTS openai_usage_ledger (
                       id INTEGER PRIMARY KEY AUTOINCREMENT,
                       month_key TEXT NOT NULL,
                       day_key TEXT NOT NULL,
                       openid_hash TEXT NOT NULL,
                       task TEXT NOT NULL,
                       model TEXT NOT NULL,
                       prompt_tokens INTEGER NOT NULL DEFAULT 0,
                       completion_tokens INTEGER NOT NULL DEFAULT 0,
                       cached_tokens INTEGER NOT NULL DEFAULT 0,
                       estimated_usd REAL NOT NULL DEFAULT 0.0,
                       reserved_usd REAL NOT NULL DEFAULT 0.0,
                       status TEXT NOT NULL DEFAULT 'settled',
                       latency_ms REAL NOT NULL DEFAULT 0.0,
                       created_at TEXT NOT NULL,
                       endpoint_role TEXT NOT NULL DEFAULT 'primary',
                       billing_key TEXT NOT NULL DEFAULT ''
                   )"""
            )
            cols = {row[1] for row in db.execute("PRAGMA table_info(openai_usage_ledger)")}
            if "reserved_usd" not in cols:
                db.execute("ALTER TABLE openai_usage_ledger ADD COLUMN reserved_usd REAL NOT NULL DEFAULT 0.0")
            if "status" not in cols:
                db.execute("ALTER TABLE openai_usage_ledger ADD COLUMN status TEXT NOT NULL DEFAULT 'settled'")
            if "endpoint_role" not in cols:
                # Pre-migration ledgers mixed primary & fallback calls; mark as 'legacy' so isolated fallback budgets count them conservatively.
                db.execute("ALTER TABLE openai_usage_ledger ADD COLUMN endpoint_role TEXT NOT NULL DEFAULT 'legacy'")
            if "billing_key" not in cols:
                db.execute("ALTER TABLE openai_usage_ledger ADD COLUMN billing_key TEXT NOT NULL DEFAULT ''")
            db.execute("CREATE INDEX IF NOT EXISTS idx_openai_usage_month ON openai_usage_ledger (month_key)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_openai_usage_month_role ON openai_usage_ledger (month_key, endpoint_role)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_openai_usage_month_billing ON openai_usage_ledger (month_key, billing_key)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_openai_usage_day_user ON openai_usage_ledger (day_key, openid_hash)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_openai_usage_pending ON openai_usage_ledger (status, created_at)")
            db.execute(
                """CREATE TABLE IF NOT EXISTS openai_response_cache (
                       cache_key TEXT PRIMARY KEY,
                       task TEXT NOT NULL,
                       openid_hash TEXT NOT NULL DEFAULT '',
                       payload_json TEXT NOT NULL,
                       expires_at REAL NOT NULL,
                       created_at TEXT NOT NULL
                   )"""
            )
            cache_cols = {row[1] for row in db.execute("PRAGMA table_info(openai_response_cache)")}
            if "openid_hash" not in cache_cols:
                db.execute("ALTER TABLE openai_response_cache ADD COLUMN openid_hash TEXT NOT NULL DEFAULT ''")
            db.execute("CREATE INDEX IF NOT EXISTS idx_openai_cache_expires ON openai_response_cache (expires_at)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_openai_cache_user ON openai_response_cache (openid_hash)")
            db.commit()
        new_key = _db_file_key(db_path)
        if new_key[2] != 0:
            _INITIALIZED_DBS.add(new_key)


def _expire_stale_reservations(db: sqlite3.Connection, now: datetime) -> None:
    cutoff = (now - timedelta(seconds=_STALE_RESERVATION_SECONDS)).isoformat(timespec="seconds")
    db.execute(
        """UPDATE openai_usage_ledger
           SET status = 'timeout', estimated_usd = MAX(estimated_usd, reserved_usd), reserved_usd = 0.0
           WHERE status = 'pending' AND created_at < ?""",
        (cutoff,),
    )


def _monthly_spent_usd(db_path: str | None, month_key: str) -> float:
    if not db_path:
        return 0.0
    _ensure_tables(db_path)
    with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
        row = db.execute(
            """SELECT COALESCE(SUM(CASE WHEN billing_key LIKE 'free:%' THEN 0.0
                                        WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0)
               FROM openai_usage_ledger
               WHERE month_key = ? AND status IN ('settled', 'pending', 'timeout')""",
            (month_key,),
        ).fetchone()
    return round(float(row[0] or 0.0), 4)


def remaining_budget_usd(db_path: str | None) -> float | None:
    """Lightweight budget telemetry for agent routes without recomputing task policies or user daily quota."""
    cfg = load_config()
    if not cfg.configured or cfg.budget_unlimited:
        return None
    spent = _monthly_spent_usd(db_path, _now_china().strftime("%Y-%m"))
    return round(max(0.0, cfg.monthly_budget_usd - spent), 4)


def _usage_summary(db_path: str | None, openid: str = "") -> dict[str, Any]:
    now = _now_china()
    month_key = now.strftime("%Y-%m")
    day_key = now.strftime("%Y-%m-%d")
    if not db_path:
        return {
            "month_key": month_key,
            "day_key": day_key,
            "monthly_spent_usd": 0.0,
            "paid_monthly_spent_usd": 0.0,
            "monthly_calls": 0,
            "monthly_tokens": 0,
            "user_daily_calls": 0,
        }
    _ensure_tables(db_path)
    user_hash = _hash_openid(openid)
    with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
        row = db.execute(
            """SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0),
                      COALESCE(SUM(CASE WHEN billing_key LIKE 'free:%' THEN 0.0
                                        WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0),
                      COUNT(*),
                      COALESCE(SUM(prompt_tokens + completion_tokens), 0)
               FROM openai_usage_ledger
               WHERE month_key = ? AND status IN ('settled', 'pending', 'timeout')""",
            (month_key,),
        ).fetchone()
        daily = db.execute(
            """SELECT COUNT(*) FROM openai_usage_ledger
               WHERE day_key = ? AND openid_hash = ? AND status IN ('settled', 'pending', 'timeout')""",
            (day_key, user_hash),
        ).fetchone()
    return {
        "month_key": month_key,
        "day_key": day_key,
        "monthly_spent_usd": round(float(row[0] or 0.0), 4),
        "paid_monthly_spent_usd": round(float(row[1] or 0.0), 4),
        "monthly_calls": int(row[2] or 0),
        "monthly_tokens": int(row[3] or 0),
        "user_daily_calls": int(daily[0] or 0),
    }


_RELEASE_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="openai-quota-release")
_RELEASE_LOCK = threading.Lock()
_PENDING_RELEASES: set[Future[None]] = set()


def _release_finished(future: Future[None]) -> None:
    with _RELEASE_LOCK:
        _PENDING_RELEASES.discard(future)
    if not future.cancelled() and future.exception() is not None:
        _LOG.warning("Quota cleanup failed (%s)", type(future.exception()).__name__)


def wait_for_bg_releases(timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        with _RELEASE_LOCK:
            pending = tuple(_PENDING_RELEASES)
        if not pending:
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0 or wait(pending, timeout=remaining).not_done:
            return False


@contextmanager
def _track_reservation() -> Iterator[None]:
    # A cancellation can arrive before reserve_quota returns its ID. That
    # worker then owns the release and shutdown must wait for it as well.
    done: Future[None] = Future()
    with _RELEASE_LOCK:
        _PENDING_RELEASES.add(done)
    try:
        yield
    finally:
        done.set_result(None)
        _release_finished(done)


def _schedule_bg_release(
    db_path: str | None,
    reservation_id: int | None,
    *,
    billable_timeout: bool,
    latency_ms: float,
) -> Future[None] | None:
    """Release quota off the asyncio event loop when a coroutine is cancelled."""
    if not db_path or not reservation_id:
        return
    with _RELEASE_LOCK:
        future = _RELEASE_POOL.submit(
            release_quota, db_path, reservation_id, billable_timeout=billable_timeout, latency_ms=latency_ms,
        )
        _PENDING_RELEASES.add(future)
    future.add_done_callback(_release_finished)
    return future


def _estimate_messages_tokens(
    messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, json_schema: dict[str, Any] | None = None,
) -> int:
    total_chars = 0
    image_count = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            total_chars += len(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    if part.get("type") in {"text", "input_text", "output_text"}:
                        total_chars += len(str(part.get("text") or ""))
                    elif part.get("type") in {"image_url", "input_image"}:
                        image_count += 1
        tool_calls = msg.get("tool_calls")
        if isinstance(tool_calls, list):
            for tc in tool_calls:
                if isinstance(tc, dict):
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    total_chars += len(str(fn.get("name") or "")) + len(str(fn.get("arguments") or ""))
    if tools:
        try:
            total_chars += len(json.dumps(tools, ensure_ascii=False))
        except Exception:
            total_chars += len(tools) * 350
    if json_schema:
        total_chars += len(json.dumps(json_schema, ensure_ascii=False))
    return max(120, total_chars // 2 + image_count * 765)


def check_quota(
    db_path: str | None,
    openid: str = "",
    config: OpenAIAgentConfig | None = None,
    *,
    reserved_usd: float = 0.0,
) -> None:
    cfg = config or load_config()
    if not cfg.configured:
        raise OpenAIConfigError("OpenAI API 尚未配置或已关闭。")
    if not cfg.budget_unlimited and cfg.monthly_budget_usd <= 0:
        raise OpenAIQuotaError("budget_exhausted", "本月 OpenAI 预算已达安全上限，已自动切换至本地引擎。")
    if cfg.budget_unlimited and cfg.unlimited_daily:
        return
    if not db_path:
        return
    now = _now_china()
    month_key = now.strftime("%Y-%m")
    day_key = now.strftime("%Y-%m-%d")
    user_hash = _hash_openid(openid)
    billing_key = _billing_account_key(cfg)
    try:
        _ensure_tables(db_path)
        with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            if not cfg.budget_unlimited:
                if cfg.isolate_role_budget:
                    if billing_key == "official":
                        spent_row = db.execute(
                            """SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0)
                               FROM openai_usage_ledger
                               WHERE month_key = ?
                                 AND status IN ('settled', 'pending', 'timeout')
                                 AND billing_key IN ('official', '')""",
                            (month_key,),
                        ).fetchone()
                    else:
                        spent_row = db.execute(
                            """SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0)
                               FROM openai_usage_ledger
                               WHERE month_key = ?
                                 AND status IN ('settled', 'pending', 'timeout')
                                 AND (billing_key = ? OR (billing_key = '' AND endpoint_role IN (?, 'legacy')))""",
                            (month_key, billing_key, cfg.endpoint_role),
                        ).fetchone()
                    spent_or_reserved = float(spent_row[0] or 0.0)
                    if spent_or_reserved >= cfg.monthly_budget_usd or (
                        reserved_usd > 0 and spent_or_reserved + reserved_usd > cfg.monthly_budget_usd
                    ):
                        raise OpenAIQuotaError("budget_exhausted", "本月 OpenAI 预算已达安全上限，已自动切换至本地引擎。")
                if not cfg.isolate_role_budget or cfg.shared_monthly_budget_usd is not None:
                    total_cap = (
                        cfg.shared_monthly_budget_usd
                        if cfg.isolate_role_budget
                        else (
                            min(cfg.monthly_budget_usd, cfg.shared_monthly_budget_usd)
                            if cfg.shared_monthly_budget_usd is not None
                            else cfg.monthly_budget_usd
                        )
                    )
                    total_row = db.execute(
                        """SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0)
                           FROM openai_usage_ledger
                           WHERE month_key = ? AND billing_key NOT LIKE 'free:%' AND status IN ('settled', 'pending', 'timeout')""",
                        (month_key,),
                    ).fetchone()
                    total_spent = float(total_row[0] or 0.0)
                    if total_cap <= 0 or total_spent >= total_cap or (
                        reserved_usd > 0 and total_spent + reserved_usd > total_cap
                    ):
                        raise OpenAIQuotaError("budget_exhausted", "本月 OpenAI 预算已达安全上限，已自动切换至本地引擎。")
            if not cfg.unlimited_daily:
                daily_row = db.execute(
                    """SELECT COUNT(*) FROM openai_usage_ledger
                       WHERE day_key = ? AND openid_hash = ? AND status IN ('settled', 'pending', 'timeout')""",
                    (day_key, user_hash),
                ).fetchone()
                if int(daily_row[0] or 0) >= cfg.daily_user_limit:
                    raise OpenAIQuotaError("daily_limit_reached", "今日 AI 调用次数已达上限，已自动切换至本地引擎。")
    except (OpenAIQuotaError, OpenAIConfigError):
        raise
    except sqlite3.Error as error:
        _LOG.warning("Budget ledger precheck failed (%s)", type(error).__name__)
        raise RuntimeError("Budget ledger unavailable; refusing paid OpenAI call") from error


def reserve_quota(
    db_path: str | None,
    openid: str,
    *,
    task: str,
    model: str,
    max_tokens: int,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    config: OpenAIAgentConfig | None = None,
    json_schema: dict[str, Any] | None = None,
) -> int | None:
    """Atomically check & reserve monthly USD budget and per-user daily quota under BEGIN IMMEDIATE."""
    cfg = config or load_config()
    if not cfg.configured:
        raise OpenAIConfigError("OpenAI API 尚未配置或已关闭。")
    if not cfg.budget_unlimited and cfg.monthly_budget_usd <= 0:
        raise OpenAIQuotaError("budget_exhausted", "本月 OpenAI 预算已达安全上限，已自动切换至本地引擎。")
    if not db_path:
        if _TEST_SYNC_TRANSPORT is not None or _TEST_ASYNC_TRANSPORT is not None:
            return None
        raise RuntimeError("Budget ledger db_path is required; refusing untracked paid OpenAI call")
    prompt_est = _estimate_messages_tokens(messages, tools=tools, json_schema=json_schema)
    reserved_usd = max(0.0001, estimate_cost_usd(model, prompt_est, max(64, int(max_tokens)), 0))
    now = _now_china()
    month_key = now.strftime("%Y-%m")
    day_key = now.strftime("%Y-%m-%d")
    user_hash = _hash_openid(openid)
    billing_key = _billing_account_key(cfg)
    try:
        _ensure_tables(db_path)
        with _DB_LOCK, closing(sqlite3.connect(db_path, timeout=5.0, isolation_level=None)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute("BEGIN IMMEDIATE")
            try:
                _expire_stale_reservations(db, now)
                if not cfg.budget_unlimited:
                    if cfg.isolate_role_budget:
                        if billing_key == "official":
                            # Conservatively include pre-migration rows with empty billing_key so official spend
                            # recorded before billing_key migration cannot reopen the monthly cap on role swap.
                            spent_row = db.execute(
                                """SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0)
                                   FROM openai_usage_ledger
                                   WHERE month_key = ?
                                     AND status IN ('settled', 'pending', 'timeout')
                                     AND billing_key IN ('official', '')""",
                                (month_key,),
                            ).fetchone()
                        else:
                            spent_row = db.execute(
                                """SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0)
                                   FROM openai_usage_ledger
                                   WHERE month_key = ?
                                     AND status IN ('settled', 'pending', 'timeout')
                                     AND (billing_key = ? OR (billing_key = '' AND endpoint_role IN (?, 'legacy')))""",
                                (month_key, billing_key, cfg.endpoint_role),
                            ).fetchone()
                        spent_or_reserved = float(spent_row[0] or 0.0)
                        if spent_or_reserved >= cfg.monthly_budget_usd or spent_or_reserved + reserved_usd > cfg.monthly_budget_usd:
                            db.execute("ROLLBACK")
                            raise OpenAIQuotaError("budget_exhausted", "本月 OpenAI 预算已达安全上限，已自动切换至本地引擎。")
                    if not cfg.isolate_role_budget or cfg.shared_monthly_budget_usd is not None:
                        total_cap = (
                            cfg.shared_monthly_budget_usd
                            if cfg.isolate_role_budget
                            else (
                                min(cfg.monthly_budget_usd, cfg.shared_monthly_budget_usd)
                                if cfg.shared_monthly_budget_usd is not None
                                else cfg.monthly_budget_usd
                            )
                        )
                        total_row = db.execute(
                            """SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0)
                               FROM openai_usage_ledger
                               WHERE month_key = ? AND billing_key NOT LIKE 'free:%' AND status IN ('settled', 'pending', 'timeout')""",
                            (month_key,),
                        ).fetchone()
                        total_spent = float(total_row[0] or 0.0)
                        if total_cap <= 0 or total_spent >= total_cap or total_spent + reserved_usd > total_cap:
                            db.execute("ROLLBACK")
                            raise OpenAIQuotaError("budget_exhausted", "本月 OpenAI 预算已达安全上限，已自动切换至本地引擎。")
                if not cfg.unlimited_daily:
                    daily_row = db.execute(
                        """SELECT COUNT(*) FROM openai_usage_ledger
                           WHERE day_key = ? AND openid_hash = ? AND status IN ('settled', 'pending', 'timeout')""",
                        (day_key, user_hash),
                    ).fetchone()
                    if int(daily_row[0] or 0) >= cfg.daily_user_limit:
                        db.execute("ROLLBACK")
                        raise OpenAIQuotaError("daily_limit_reached", "今日 AI 调用次数已达上限，已自动切换至本地引擎。")
                cur = db.execute(
                    """INSERT INTO openai_usage_ledger
                       (month_key, day_key, openid_hash, task, model, prompt_tokens, completion_tokens, cached_tokens,
                        estimated_usd, reserved_usd, status, latency_ms, created_at, endpoint_role, billing_key)
                       VALUES (?, ?, ?, ?, ?, 0, 0, 0, 0.0, ?, 'pending', 0.0, ?, ?, ?)""",
                    (month_key, day_key, user_hash, task[:40], model[:60], reserved_usd, now.isoformat(timespec="seconds"), cfg.endpoint_role, billing_key),
                )
                row_id = int(cur.lastrowid or 0)
                db.execute("COMMIT")
                return row_id
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
    except (OpenAIQuotaError, OpenAIConfigError):
        raise
    except sqlite3.Error as error:
        _LOG.warning("Budget ledger reservation failed (%s)", type(error).__name__)
        raise RuntimeError("Budget ledger unavailable; refusing paid OpenAI call") from error


def settle_quota(
    db_path: str | None,
    reservation_id: int | None,
    *,
    openid: str,
    task: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int,
    latency_ms: float,
    endpoint_role: str = "primary",
    billing_key: str = "",
) -> float:
    cost = estimate_cost_usd(model, prompt_tokens, completion_tokens, cached_tokens)
    if not db_path:
        return cost
    if not reservation_id:
        return record_usage(
            db_path,
            openid=openid,
            task=task,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_tokens=cached_tokens,
            latency_ms=latency_ms,
            endpoint_role=endpoint_role,
            billing_key=billing_key,
        )
    try:
        _ensure_tables(db_path)
        with _DB_LOCK, closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute(
                """UPDATE openai_usage_ledger
                   SET prompt_tokens = ?, completion_tokens = ?, cached_tokens = ?,
                       estimated_usd = ?, reserved_usd = 0.0, status = 'settled', latency_ms = ?
                   WHERE id = ?""",
                (
                    max(0, int(prompt_tokens)),
                    max(0, int(completion_tokens)),
                    max(0, int(cached_tokens)),
                    cost,
                    round(float(latency_ms), 2),
                    reservation_id,
                ),
            )
            db.commit()
        schedule_sync(db_path)
    except sqlite3.Error as error:
        _LOG.warning("Failed to settle OpenAI usage ledger (%s)", type(error).__name__)
    return cost


def release_quota(
    db_path: str | None,
    reservation_id: int | None,
    *,
    billable_timeout: bool,
    latency_ms: float,
) -> None:
    if not db_path or not reservation_id:
        return
    try:
        _ensure_tables(db_path)
        with _DB_LOCK, closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            if billable_timeout:
                changed = db.execute(
                    """UPDATE openai_usage_ledger
                       SET status = 'timeout', estimated_usd = reserved_usd, reserved_usd = 0.0, latency_ms = ?
                       WHERE id = ? AND status = 'pending'""",
                    (round(float(latency_ms), 2), reservation_id),
                ).rowcount
            else:
                changed = db.execute("DELETE FROM openai_usage_ledger WHERE id = ? AND status = 'pending'", (reservation_id,)).rowcount
            db.commit()
        if changed:
            schedule_sync(db_path)
    except sqlite3.Error as error:
        _LOG.warning("Failed to release OpenAI usage reservation (%s)", type(error).__name__)


def record_usage(
    db_path: str | None,
    *,
    openid: str,
    task: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int,
    latency_ms: float,
    endpoint_role: str = "primary",
    billing_key: str = "",
) -> float:
    cost = estimate_cost_usd(model, prompt_tokens, completion_tokens, cached_tokens)
    if not db_path:
        return cost
    resolved_key = billing_key
    if not resolved_key:
        try:
            cfg = load_config()
            if endpoint_role == "fallback":
                fb_cfg = _fallback_agent_config(cfg) if cfg.fallback is not None else None
                # Never misattribute fallback usage to an unlimited primary when fallback config is missing.
                resolved_key = _billing_account_key(fb_cfg) if fb_cfg is not None else ""
            elif cfg.configured:
                resolved_key = _billing_account_key(cfg)
            else:
                resolved_key = ""
        except Exception:
            resolved_key = ""
    try:
        _ensure_tables(db_path)
        now = _now_china()
        with _DB_LOCK, closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute(
                """INSERT INTO openai_usage_ledger
                   (month_key, day_key, openid_hash, task, model, prompt_tokens, completion_tokens, cached_tokens,
                    estimated_usd, reserved_usd, status, latency_ms, created_at, endpoint_role, billing_key)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'settled', ?, ?, ?, ?)""",
                (
                    now.strftime("%Y-%m"),
                    now.strftime("%Y-%m-%d"),
                    _hash_openid(openid),
                    task[:40],
                    model[:60],
                    max(0, int(prompt_tokens)),
                    max(0, int(completion_tokens)),
                    max(0, int(cached_tokens)),
                    cost,
                    round(float(latency_ms), 2),
                    now.isoformat(timespec="seconds"),
                    endpoint_role,
                    resolved_key,
                ),
            )
            db.commit()
        schedule_sync(db_path)
    except sqlite3.Error as error:
        _LOG.warning("Failed to persist OpenAI usage ledger (%s)", type(error).__name__)
    return cost


def _cache_get(db_path: str | None, cache_key: str) -> dict[str, Any] | None:
    if not db_path:
        return None
    try:
        _ensure_tables(db_path)
        now = time.time()
        with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            row = db.execute(
                "SELECT payload_json, expires_at FROM openai_response_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if row is None:
            return None
        if float(row[1]) <= now:
            return None
        data = json.loads(row[0])
        return data if isinstance(data, dict) else None
    except (sqlite3.Error, ValueError):
        return None


def _read_delete_gen(db_path: str | None, openid: str) -> int | None:
    if not db_path or not openid:
        return None
    member_identity = hashlib.sha256(f"dinner-member:{openid}".encode()).hexdigest()
    try:
        with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            has_del = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'collab_account_deletions'"
            ).fetchone()
            if not has_del:
                return 0
            row = db.execute(
                "SELECT gen FROM collab_account_deletions WHERE identity = ?", (member_identity,),
            ).fetchone()
            return int(row[0]) if row else 0
    except sqlite3.Error:
        return None


def _assert_delete_gen(db_path: str | None, openid: str, expected_delete_gen: int | None) -> None:
    if expected_delete_gen is not None and db_path and openid:
        current = _read_delete_gen(db_path, openid)
        if current is None or current != expected_delete_gen:
            raise AccountDeletedError("账号资料已清理，本次请求已取消。")


def _cache_set(
    db_path: str | None,
    cache_key: str,
    task: str,
    payload: dict[str, Any],
    *,
    openid: str = "",
    ttl_seconds: int = _DEFAULT_CACHE_TTL_SECONDS,
    expected_delete_gen: int | None = None,
) -> None:
    if not db_path:
        return
    try:
        _ensure_tables(db_path)
        now_ts = time.time()
        now_iso = _now_china().isoformat(timespec="seconds")
        user_hash = _hash_openid(openid)
        member_identity = hashlib.sha256(f"dinner-member:{openid}".encode()).hexdigest() if openid else ""
        with _DB_LOCK, closing(sqlite3.connect(db_path, timeout=5.0, isolation_level=None)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute("BEGIN IMMEDIATE")
            try:
                if expected_delete_gen is not None and member_identity:
                    has_del = db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'collab_account_deletions'"
                    ).fetchone()
                    if has_del:
                        row = db.execute(
                            "SELECT gen FROM collab_account_deletions WHERE identity = ?", (member_identity,),
                        ).fetchone()
                        current_gen = int(row[0]) if row else 0
                        if current_gen != expected_delete_gen:
                            db.execute("ROLLBACK")
                            return
                db.execute(
                    """INSERT INTO openai_response_cache (cache_key, task, openid_hash, payload_json, expires_at, created_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(cache_key) DO UPDATE SET openid_hash = excluded.openid_hash, payload_json = excluded.payload_json, expires_at = excluded.expires_at""",
                    (cache_key, task[:40], user_hash, json.dumps(payload, ensure_ascii=False), now_ts + ttl_seconds, now_iso),
                )
                # Keep cache table bounded opportunistically without full-table churn.
                db.execute(
                    "DELETE FROM openai_response_cache WHERE cache_key IN (SELECT cache_key FROM openai_response_cache WHERE expires_at < ? LIMIT 100)",
                    (now_ts,),
                )
                db.execute(
                    """DELETE FROM openai_response_cache
                       WHERE cache_key IN (
                           SELECT cache_key FROM openai_response_cache
                           ORDER BY expires_at DESC LIMIT -1 OFFSET ?
                       )""",
                    (_MAX_CACHE_ROWS,),
                )
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
    except (sqlite3.Error, TypeError, ValueError) as error:
        _LOG.warning("Failed to save OpenAI response cache (%s)", type(error).__name__)


def purge_user_data_on_conn(db: sqlite3.Connection, openid: str) -> None:
    """Clear user-scoped Agent caches, temp media/chunks, and applied-action history on an existing connection."""
    if not openid:
        return
    user_hash = _hash_openid(openid)
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "openai_response_cache" in tables:
        cols = {row[1] for row in db.execute("PRAGMA table_info(openai_response_cache)")}
        if "openid_hash" in cols:
            db.execute("DELETE FROM openai_response_cache WHERE openid_hash = ?", (user_hash,))
    if "agent_applied_actions" in tables:
        db.execute("DELETE FROM agent_applied_actions WHERE openid_hash = ?", (user_hash,))
    if "agent_user_constraints" in tables:
        db.execute("DELETE FROM agent_user_constraints WHERE openid_hash = ?", (user_hash,))
    if "agent_conversation_windows" in tables:
        db.execute("DELETE FROM agent_conversation_windows WHERE openid_hash = ?", (user_hash,))
    if "collab_media_temp" in tables:
        db.execute("DELETE FROM collab_media_temp WHERE owner_id = ?", (openid,))
    if "collab_media_chunks" in tables:
        db.execute("DELETE FROM collab_media_chunks WHERE openid = ?", (openid,))
    if "collab_media_uploads" in tables:
        db.execute("DELETE FROM collab_media_uploads WHERE openid = ?", (openid,))
    # Bump the per-user deletion epoch inside the same transaction so concurrent
    # in-flight analysis tasks cannot write back stale rows to openai_response_cache.
    member_identity = hashlib.sha256(f"dinner-member:{openid}".encode()).hexdigest()
    db.execute("CREATE TABLE IF NOT EXISTS collab_account_deletions (identity TEXT PRIMARY KEY, gen INTEGER NOT NULL DEFAULT 0)")
    db.execute(
        """INSERT INTO collab_account_deletions (identity, gen) VALUES (?, 1)
           ON CONFLICT(identity) DO UPDATE SET gen = gen + 1""",
        (member_identity,),
    )
    from app import collab_rooms as _cr
    _cr.purge_user_source_caches(openid)
    try:
        from app import dining_agent as _da
        _da._clear_active_constraints(openid)
    except Exception:
        pass


def purge_user_data(db_path: str | None, openid: str) -> None:
    """Clear user-scoped Agent caches and applied-action history while keeping anonymized billing ledger intact."""
    if not db_path or not openid:
        return
    try:
        with _DB_LOCK, closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            purge_user_data_on_conn(db, openid)
            db.commit()
    except sqlite3.Error as error:
        _LOG.warning("Failed to purge user OpenAI/Agent data (%s)", type(error).__name__)


def public_model_name(cfg: OpenAIAgentConfig, model: str) -> str:
    """Keep a credential or URL accidentally pasted into a model setting private."""
    if not isinstance(model, str) or not model:
        return ""
    env_keys, env_hdrs = _collect_env_secrets()
    key_secrets: list[str] = list(env_keys)
    hdr_secrets: list[str] = list(env_hdrs)
    for endpoint in (cfg, cfg.fallback):
        if not endpoint:
            continue
        if endpoint.api_key:
            key_secrets.append(endpoint.api_key)
        if endpoint.relay_token:
            key_secrets.append(endpoint.relay_token)
        for _, hv in endpoint.extra_headers:
            if hv:
                hdr_secrets.append(hv)
    if _is_secret_model_value(model, key_secrets, hdr_secrets):
        return ""
    return model


def get_status(db_path: str | None, openid: str = "") -> dict[str, Any]:
    cfg = load_config()
    summary = _usage_summary(db_path, openid)
    remaining_usd = None if cfg.budget_unlimited else round(max(0.0, cfg.monthly_budget_usd - summary["paid_monthly_spent_usd"]), 4)
    budget_ok = cfg.configured and (remaining_usd is None or remaining_usd > 0) and (
        cfg.unlimited_daily or summary["user_daily_calls"] < cfg.daily_user_limit
    )
    policies = task_summaries(cfg)
    for policy in policies.values():
        policy["model"] = public_model_name(cfg, policy["model"])
    return {
        "enabled": cfg.enabled,
        "configured": cfg.configured,
        "vision_parallel": cfg.vision_enabled,
        "relay_mode": cfg.relay_mode,
        "wire_api": cfg.wire_api,
        "reasoning_effort": cfg.reasoning_effort or "off",
        "routing_profile": routing_profile(),
        "task_policies": policies,
        "extra_headers_count": len(cfg.extra_headers) if cfg.relay_mode == "custom_relay" else 0,
        "models": {
            "main": public_model_name(cfg, cfg.model_main),
            "vision": public_model_name(cfg, cfg.model_vision),
            "fast": public_model_name(cfg, cfg.model_fast),
        },
        "month": summary["month_key"],
        "monthly_budget_usd": cfg.monthly_budget_usd,
        "budget_unlimited": cfg.budget_unlimited,
        "monthly_spent_usd": summary["monthly_spent_usd"],
        "remaining_usd": remaining_usd,
        "monthly_calls": summary["monthly_calls"],
        "monthly_tokens": summary["monthly_tokens"],
        "user_daily_calls": summary["user_daily_calls"],
        "user_daily_limit": cfg.daily_user_limit,
        "ready": budget_ok,
    }


def _strip_json_fence(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _build_headers(cfg: OpenAIAgentConfig) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {cfg.api_key}",
        "Content-Type": "application/json",
        "Accept-Encoding": "identity",
    }
    if cfg.relay_mode == "custom_relay":
        if cfg.relay_token:
            headers["X-Relay-Token"] = cfg.relay_token
        for k, v in cfg.extra_headers:
            if k.lower() not in _FORBIDDEN_EXTRA_HEADERS:
                headers[k] = v
    return headers


def _build_responses_payload(
    *,
    model: str,
    messages: list[dict[str, Any]],
    max_tokens: int,
    temperature: float = 0.25,
    json_schema: dict[str, Any] | None = None,
    schema_name: str = "structured_response",
    json_object: bool = False,
    tools: list[dict[str, Any]] | None = None,
    reasoning_effort: str | None = None,
    stream: bool = False,
    current_origin_tag: str = "",
) -> dict[str, Any]:
    instructions_parts: list[str] = []
    input_items: list[dict[str, Any]] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "user").strip().lower()
        content = msg.get("content")
        if role in {"system", "developer"}:
            if isinstance(content, str) and content.strip():
                instructions_parts.append(content.strip())
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"].strip():
                        instructions_parts.append(part["text"].strip())
            continue
        if role == "tool":
            call_id = str(msg.get("tool_call_id") or "").strip()
            if call_id:
                input_items.append({
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": content if isinstance(content, str) else json.dumps(content, ensure_ascii=False),
                })
            continue
        if role == "assistant":
            raw_reasoning = msg.get("_responses_reasoning_items")
            reasoning_origin = str(msg.get("_responses_reasoning_origin") or "")
            origin_ok = (not current_origin_tag) or (not reasoning_origin) or (reasoning_origin == current_origin_tag)
            if origin_ok and isinstance(raw_reasoning, list):
                for r_item in raw_reasoning:
                    if isinstance(r_item, dict) and r_item.get("type") == "reasoning":
                        input_items.append(deepcopy(r_item))
            if isinstance(content, str) and content.strip():
                input_items.append({
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": content}],
                })
            raw_calls = msg.get("tool_calls")
            if isinstance(raw_calls, list):
                for idx, tc in enumerate(raw_calls):
                    if not isinstance(tc, dict):
                        continue
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    name = str(fn.get("name") or "").strip()
                    if not name:
                        continue
                    call_id = str(tc.get("id") or "").strip() or f"call_{idx}"
                    args = fn.get("arguments")
                    args_str = args if isinstance(args, str) else json.dumps(args or {}, ensure_ascii=False)
                    input_items.append({
                        "type": "function_call",
                        "call_id": call_id,
                        "name": name,
                        "arguments": args_str,
                    })
            continue
        parts: list[dict[str, Any]] = []
        if isinstance(content, str):
            parts.append({"type": "input_text", "text": content})
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                ptype = str(part.get("type") or "")
                if ptype in {"text", "input_text"} and isinstance(part.get("text"), str):
                    parts.append({"type": "input_text", "text": part["text"]})
                elif ptype == "image_url":
                    img = part.get("image_url")
                    url = img.get("url") if isinstance(img, dict) else (img if isinstance(img, str) else None)
                    if isinstance(url, str) and url:
                        entry: dict[str, Any] = {"type": "input_image", "image_url": url}
                        if isinstance(img, dict) and img.get("detail") in {"low", "high", "auto"}:
                            entry["detail"] = img["detail"]
                        parts.append(entry)
                elif ptype == "input_image" and isinstance(part.get("image_url"), str):
                    parts.append(dict(part))
        if parts:
            input_items.append({"role": "user", "content": parts})

    payload: dict[str, Any] = {
        "model": model,
        "input": input_items,
        "max_output_tokens": max_tokens,
        "stream": bool(stream),
    }
    if instructions_parts:
        payload["instructions"] = "\n\n".join(instructions_parts)
    if _is_reasoning_model(model):
        if reasoning_effort in _VALID_REASONING_EFFORTS:
            payload["reasoning"] = {"effort": reasoning_effort}
    else:
        payload["temperature"] = temperature
    if json_schema is not None:
        payload["text"] = {
            "format": {
                "type": "json_schema",
                "name": schema_name,
                "strict": True,
                "schema": json_schema,
            }
        }
    elif json_object:
        payload["text"] = {"format": {"type": "json_object"}}
    if tools:
        resp_tools: list[dict[str, Any]] = []
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
            name = str(fn.get("name") or "").strip()
            if not name:
                continue
            item: dict[str, Any] = {
                "type": "function",
                "name": name,
                "parameters": fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {"type": "object", "properties": {}},
            }
            if fn.get("description"):
                item["description"] = str(fn["description"])
            resp_tools.append(item)
        if resp_tools:
            payload["tools"] = resp_tools
            payload["tool_choice"] = "auto"
    return payload


def _reject_filtered(reason: Any, usage: tuple[int, int, int]) -> None:
    if str(reason or "").strip().lower() in {"content_filter", "error"}:
        raise _RejectedAgentResponse("AI 回复被拦截，请重试。", usage=usage)


def _normalize_tool_call_ids(calls: list[dict[str, Any]], usage: tuple[int, int, int]) -> None:
    seen: set[str] = set()
    for idx, call in enumerate(calls):
        raw = call.get("id")
        call_id = (raw.strip() if isinstance(raw, str) else "") or f"call_{idx}"
        if call_id in seen:
            raise _RejectedAgentResponse("AI 工具调用编号重复，请重试。", usage=usage)
        seen.add(call_id)
        call["id"] = call_id


def _normalize_responses_to_chat(data: dict[str, Any]) -> dict[str, Any]:
    raw_usage = data.get("usage")
    usage: dict[str, Any] = {}
    in_t = out_t = cached = 0
    if isinstance(raw_usage, dict):
        in_t, out_t, _ = _extract_usage(data)
        reasoning_t = _extract_reasoning_tokens(data)
        details = raw_usage.get("input_tokens_details")
        raw_cached = _safe_nonneg_int(details.get("cached_tokens")) if isinstance(details, dict) else 0
        cached = raw_cached if raw_cached <= in_t else 0
        if in_t:
            usage["prompt_tokens"] = in_t
        if out_t:
            usage["completion_tokens"] = out_t
        if in_t or out_t:
            usage["total_tokens"] = in_t + out_t
        if cached:
            usage["prompt_tokens_details"] = {"cached_tokens": cached}
        if reasoning_t:
            usage["completion_tokens_details"] = {"reasoning_tokens": reasoning_t}
    usage_tuple = (in_t, out_t, cached)

    _reject_filtered(data.get("finish_reason"), usage_tuple)
    if isinstance(data.get("incomplete_details"), dict):
        _reject_filtered(data["incomplete_details"].get("reason"), usage_tuple)
    status = str(data.get("status") or "").strip().lower()
    _reject_filtered(status, usage_tuple)
    if status and status != "completed":
        raise _IncompleteOrFailedResponseError(f"OpenAI responses status={status}", usage=usage_tuple)
    text_chunks: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    reasoning_items: list[dict[str, Any]] = []
    output = data.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            _reject_filtered(item.get("finish_reason"), usage_tuple)
            itype = item.get("type")
            item_status = str(item.get("status") or "").strip().lower()
            if itype == "reasoning":
                if item_status and item_status != "completed":
                    raise _IncompleteOrFailedResponseError(f"OpenAI responses reasoning status={item_status}", usage=usage_tuple)
                reasoning_items.append(deepcopy(item))
            elif itype == "message":
                if item_status and item_status != "completed":
                    raise _IncompleteOrFailedResponseError(f"OpenAI responses message status={item_status}", usage=usage_tuple)
                raw_parts = item.get("content")
                if raw_parts is not None and not isinstance(raw_parts, list):
                    raise _IncompleteOrFailedResponseError("Malformed OpenAI responses message content", usage=usage_tuple)
                for part in raw_parts or ():
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") in {"output_text", "text"} and isinstance(part.get("text"), str):
                        text_chunks.append(part["text"])
            elif itype == "function_call":
                if item_status and item_status != "completed":
                    raise _IncompleteOrFailedResponseError(f"OpenAI responses function_call status={item_status}", usage=usage_tuple)
                name = str(item.get("name") or "").strip()
                if not name:
                    raise _IncompleteOrFailedResponseError("Missing OpenAI responses function_call name", usage=usage_tuple)
                call_id = item.get("call_id") or item.get("id")
                args = item.get("arguments")
                if isinstance(args, dict):
                    args_str = json.dumps(args, ensure_ascii=False)
                elif isinstance(args, str) and args.strip():
                    try:
                        parsed_fc_args = json.loads(args)
                    except ValueError as exc:
                        raise _IncompleteOrFailedResponseError(
                            "Truncated OpenAI responses function_call arguments", usage=usage_tuple,
                        ) from exc
                    if not isinstance(parsed_fc_args, dict):
                        raise _IncompleteOrFailedResponseError(
                            "Invalid OpenAI responses function_call arguments", usage=usage_tuple,
                        )
                    args_str = args
                else:
                    raise _IncompleteOrFailedResponseError(
                        "Missing OpenAI responses function_call arguments", usage=usage_tuple,
                    )
                tool_calls.append({
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": args_str},
                })
    content = "".join(text_chunks)
    if not content.strip() and isinstance(data.get("output_text"), str):
        content = data["output_text"]
    if not content.strip() and not tool_calls:
        raise _IncompleteOrFailedResponseError("Invalid OpenAI responses payload", usage=usage_tuple)
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        _normalize_tool_call_ids(tool_calls, usage_tuple)
        msg["tool_calls"] = tool_calls
    if reasoning_items:
        msg["_responses_reasoning_items"] = reasoning_items
    return {
        "id": data.get("id") or "resp-normalized",
        "object": "chat.completion",
        "model": data.get("model") or "",
        "choices": [{
            "index": 0,
            "message": msg,
            "finish_reason": "tool_calls" if tool_calls else "stop",
        }],
        "usage": usage,
    }


def _build_chat_payload(
    *,
    model: str,
    messages: list[dict[str, Any]],
    max_tokens: int,
    temperature: float = 0.25,
    json_schema: dict[str, Any] | None = None,
    schema_name: str = "structured_response",
    json_object: bool = False,
    tools: list[dict[str, Any]] | None = None,
    reasoning_effort: str | None = None,
    stream: bool = False,
    include_stream_options: bool = True,
) -> dict[str, Any]:
    clean_messages = [
        {k: v for k, v in msg.items() if not str(k).startswith("_")} if isinstance(msg, dict) else msg
        for msg in messages
    ]
    payload: dict[str, Any] = {"model": model, "messages": clean_messages}
    if stream:
        payload["stream"] = True
        if include_stream_options:
            payload["stream_options"] = {"include_usage": True}
    if _is_reasoning_model(model):
        payload["max_completion_tokens"] = max_tokens
        if reasoning_effort in _VALID_REASONING_EFFORTS:
            payload["reasoning_effort"] = reasoning_effort
    else:
        payload["max_tokens"] = max_tokens
        payload["temperature"] = temperature
    if json_schema is not None:
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": schema_name,
                "strict": True,
                "schema": json_schema,
            },
        }
    elif json_object:
        payload["response_format"] = {"type": "json_object"}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    return payload


def _safe_nonneg_int(val: Any) -> int:
    # Token counts must be JSON integers that fit the SQLite ledger (bool is an int subclass).
    return val if type(val) is int and 0 < val < 2**63 else 0


def _extract_usage(data: dict[str, Any]) -> tuple[int, int, int]:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return 0, 0, 0
    prompt = _safe_nonneg_int(usage.get("prompt_tokens")) or _safe_nonneg_int(usage.get("input_tokens"))
    completion = max(_safe_nonneg_int(usage.get("completion_tokens")), _safe_nonneg_int(usage.get("output_tokens")),
                     _extract_reasoning_tokens(data), _safe_nonneg_int(usage.get("total_tokens")) - prompt)
    details = usage.get("prompt_tokens_details")
    cached = _safe_nonneg_int(details.get("cached_tokens")) if isinstance(details, dict) else 0
    return prompt, completion, cached if cached <= prompt else 0


def _extract_reasoning_tokens(data: dict[str, Any]) -> int:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return 0
    counts = [_safe_nonneg_int(usage.get("reasoning_tokens"))]
    for key in ("completion_tokens_details", "output_tokens_details"):
        details = usage.get(key)
        if isinstance(details, dict):
            counts.append(_safe_nonneg_int(details.get("reasoning_tokens")))
    return max(counts)


def _iter_sse_payloads(raw_bytes: bytes) -> Iterator[str]:
    text = raw_bytes.decode("utf-8", errors="replace")
    data_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        if not line:
            if data_lines:
                yield "\n".join(data_lines)
                data_lines.clear()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            val = line[5:]
            if val.startswith(" "):
                val = val[1:]
            data_lines.append(val)
    if data_lines:
        yield "\n".join(data_lines)


def _parse_sse_response(
    raw_bytes: bytes,
    *,
    wire_api: Literal["chat_completions", "responses"] = "chat_completions",
    max_tokens: int = 0,
) -> dict[str, Any]:
    if len(raw_bytes) > _MAX_RESPONSE_BYTES:
        raise ValueError("OpenAI response exceeded byte limit")
    if wire_api == "responses":
        final_resp: dict[str, Any] | None = None
        final_event_type = ""
        usage: dict[str, Any] = {}
        added_fc_count = 0
        added_fc_ids: set[str] = set()
        for payload_str in _iter_sse_payloads(raw_bytes):
            clean = payload_str.strip()
            if not clean or clean == "[DONE]":
                continue
            try:
                ev = json.loads(clean)
            except ValueError as exc:
                raise ValueError("Malformed OpenAI responses SSE JSON chunk") from exc
            if not isinstance(ev, dict):
                raise ValueError("Invalid OpenAI responses SSE JSON chunk")
            etype = str(ev.get("type") or "")
            _reject_filtered(ev.get("finish_reason"), _extract_usage(ev))
            if etype == "error" or isinstance(ev.get("error"), dict):
                raise ValueError("OpenAI responses stream error")
            if etype == "response.output_item.added" and isinstance(ev.get("item"), dict):
                if ev["item"].get("type") == "function_call":
                    added_fc_count += 1
                    fc_id = str(ev["item"].get("call_id") or ev["item"].get("id") or "").strip()
                    if fc_id:
                        added_fc_ids.add(fc_id)
            elif etype in {"response.completed", "response.incomplete", "response.failed"} and isinstance(ev.get("response"), dict):
                final_resp = ev["response"]
                final_event_type = etype
            elif isinstance(ev.get("response"), dict):
                resp_obj = ev["response"]
                if isinstance(resp_obj.get("usage"), dict) and resp_obj["usage"]:
                    usage = resp_obj["usage"]
        if final_resp is not None:
            if final_event_type in {"response.incomplete", "response.failed"}:
                final_resp = {**final_resp, "status": final_event_type.split(".", 1)[1]}
            normalized = _normalize_responses_to_chat(final_resp)
            completed_tcs = ((normalized.get("choices") or [{}])[0].get("message") or {}).get("tool_calls") or []
            completed_ids = [str(tc.get("id") or "").strip() for tc in completed_tcs]
            if (
                added_fc_count > len(completed_tcs)
                or len(set(completed_ids)) != len(completed_ids)
                or (added_fc_ids and not added_fc_ids.issubset(set(completed_ids)))
            ):
                raise _IncompleteOrFailedResponseError(
                    "Truncated or duplicate OpenAI responses SSE function_call items",
                    usage=_extract_usage(normalized),
                )
            return normalized
        u = _extract_usage({"usage": usage})
        if u[0] > 0 or u[1] > 0:
            raise _IncompleteOrFailedResponseError("Truncated OpenAI responses SSE stream", usage=u)
        raise ValueError("Truncated OpenAI responses SSE stream (missing response.completed)")

    resp_id = "chatcmpl-stream"
    resp_model = ""
    content_parts: list[str] = []
    tool_calls_by_idx: dict[int, dict[str, Any]] = {}
    finish_reason = ""
    usage: dict[str, Any] = {}
    saw_any_chunk = False
    saw_done = False
    for payload_str in _iter_sse_payloads(raw_bytes):
        clean = payload_str.strip()
        if not clean:
            continue
        if clean == "[DONE]":
            saw_done = True
            continue
        try:
            chunk = json.loads(clean)
        except ValueError as exc:
            raise ValueError("Malformed OpenAI chat SSE JSON chunk") from exc
        if not isinstance(chunk, dict):
            raise ValueError("Invalid OpenAI chat SSE JSON chunk")
        if isinstance(chunk.get("error"), dict):
            raise ValueError("OpenAI chat stream error")
        saw_any_chunk = True
        if chunk.get("id"):
            resp_id = str(chunk["id"])
        if chunk.get("model"):
            resp_model = str(chunk["model"])
        if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
            usage = chunk["usage"]
        choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            continue
        first = choices[0]
        if not isinstance(first, dict):
            continue
        fr = str(first.get("finish_reason") or "").strip().lower()
        if fr and finish_reason not in {"content_filter", "error"}:
            finish_reason = fr
        delta = first.get("delta")
        if not isinstance(delta, dict):
            continue
        part = delta.get("content")
        if isinstance(part, str) and part:
            content_parts.append(part)
        raw_tcs = delta.get("tool_calls")
        if raw_tcs is not None:
            if not isinstance(raw_tcs, list):
                raise _IncompleteOrFailedResponseError(
                    "Malformed OpenAI chat tool_calls in SSE stream",
                    usage=_usage_or_estimate({"usage": usage}, [], raw_bytes, truncated=True, estimate_prompt=False, max_tokens=max_tokens),
                )
            for tc in raw_tcs:
                if not isinstance(tc, dict):
                    raise _IncompleteOrFailedResponseError(
                        "Malformed OpenAI chat tool_call item in SSE stream",
                        usage=_usage_or_estimate({"usage": usage}, [], raw_bytes, truncated=True, estimate_prompt=False, max_tokens=max_tokens),
                    )
                idx = tc.get("index") if type(tc.get("index")) is int else len(tool_calls_by_idx)
                entry = tool_calls_by_idx.setdefault(
                    idx,
                    {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                )
                if isinstance(tc.get("id"), str) and tc["id"]:
                    entry["id"] = tc["id"]
                if isinstance(tc.get("type"), str) and tc["type"]:
                    entry["type"] = tc["type"]
                fn = tc.get("function")
                if isinstance(fn, dict):
                    if isinstance(fn.get("name"), str) and fn["name"]:
                        entry["function"]["name"] += fn["name"]
                    if isinstance(fn.get("arguments"), str) and fn["arguments"]:
                        entry["function"]["arguments"] += fn["arguments"]
    if not saw_any_chunk:
        raise ValueError("Invalid OpenAI chat completion stream")
    _reject_filtered(finish_reason, _extract_usage({"usage": usage}))
    merged_tool_calls: list[dict[str, Any]] = []
    for idx in sorted(tool_calls_by_idx):
        tc = tool_calls_by_idx[idx]
        if not tc["function"]["name"].strip():
            raise _IncompleteOrFailedResponseError(
                "Missing OpenAI chat tool_call name in SSE stream",
                usage=_usage_or_estimate(
                    {"usage": usage}, [], raw_bytes, truncated=True, estimate_prompt=False, max_tokens=max_tokens,
                ),
            )
        merged_tool_calls.append(tc)
    msg = {"role": "assistant", "content": "".join(content_parts)}
    if merged_tool_calls:
        _normalize_tool_call_ids(merged_tool_calls, _extract_usage({"usage": usage}))
        msg["tool_calls"] = merged_tool_calls
    data: dict[str, Any] = {
        "id": resp_id,
        "object": "chat.completion",
        "model": resp_model,
        "choices": [{
            "index": 0,
            "message": msg,
            "finish_reason": finish_reason or ("tool_calls" if merged_tool_calls else "stop"),
        }],
        "usage": usage,
    }
    if finish_reason == "length":
        raise _IncompleteOrFailedResponseError(
            "OpenAI chat completion truncated (finish_reason=length)",
            usage=_usage_or_estimate(data, [], raw_bytes, truncated=True, estimate_prompt=False, max_tokens=max_tokens),
        )
    has_valid_terminal = saw_done or finish_reason in {"stop", "tool_calls"}
    if not has_valid_terminal:
        raise _IncompleteOrFailedResponseError(
            "Truncated OpenAI chat completion stream (missing terminal event)",
            usage=_usage_or_estimate(data, [], raw_bytes, truncated=True, estimate_prompt=False, max_tokens=max_tokens),
        )
    if finish_reason == "tool_calls" and not merged_tool_calls:
        raise _IncompleteOrFailedResponseError(
            "Missing OpenAI chat tool_calls for finish_reason=tool_calls",
            usage=_usage_or_estimate(data, [], raw_bytes, truncated=True, estimate_prompt=False, max_tokens=max_tokens),
        )
    for tc in merged_tool_calls:
        raw_args = tc["function"]["arguments"]
        if not isinstance(raw_args, str) or not raw_args.strip():
            raise _IncompleteOrFailedResponseError(
                "Missing OpenAI chat tool_call arguments in SSE stream",
                usage=_usage_or_estimate(data, [], raw_bytes, truncated=True, estimate_prompt=False, max_tokens=max_tokens),
            )
        try:
            parsed_args = json.loads(raw_args)
        except ValueError as exc:
            raise _IncompleteOrFailedResponseError(
                "Truncated OpenAI chat tool_call arguments in SSE stream",
                usage=_usage_or_estimate(data, [], raw_bytes, truncated=True, estimate_prompt=False, max_tokens=max_tokens),
            ) from exc
        if not isinstance(parsed_args, dict):
            raise _IncompleteOrFailedResponseError(
                "Invalid OpenAI chat tool_call arguments type in SSE stream",
                usage=_usage_or_estimate(data, [], raw_bytes, truncated=True, estimate_prompt=False, max_tokens=max_tokens),
            )
    if not msg["content"].strip() and not merged_tool_calls:
        u = _extract_usage(data)
        if u[0] > 0 or u[1] > 0:
            raise _IncompleteOrFailedResponseError("Empty OpenAI chat completion stream", usage=u)
        raise ValueError("Empty OpenAI chat completion stream")
    return data


def _parse_response_bytes(
    raw_bytes: bytes,
    *,
    content_type: str = "",
    wire_api: Literal["chat_completions", "responses"] = "chat_completions",
    stream: bool = False,
    max_tokens: int = 0,
) -> dict[str, Any]:
    is_sse = "text/event-stream" in (content_type or "").lower() or (
        stream and raw_bytes.lstrip().startswith((b"data:", b"event:", b":"))
    )
    if is_sse:
        return _parse_sse_response(raw_bytes, wire_api=wire_api, max_tokens=max_tokens)
    return _parse_limited_json(raw_bytes, wire_api=wire_api, max_tokens=max_tokens)


def _parse_limited_json(
    raw_bytes: bytes, *, wire_api: Literal["chat_completions", "responses"] = "chat_completions",
    max_tokens: int = 0,
) -> dict[str, Any]:
    if len(raw_bytes) > _MAX_RESPONSE_BYTES:
        raise ValueError("OpenAI response exceeded byte limit")
    data = json.loads(raw_bytes)
    if not isinstance(data, dict):
        raise ValueError("Invalid OpenAI chat completion response")
    if wire_api == "responses" and not data.get("choices"):
        return _normalize_responses_to_chat(data)
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ValueError("Invalid OpenAI chat completion response")
    first = choices[0]
    if not isinstance(first, dict):
        raise ValueError("Invalid OpenAI chat completion response")
    fr = str(first.get("finish_reason") or "").strip().lower()
    _reject_filtered(fr, _extract_usage(data))
    if fr == "length":
        raise _IncompleteOrFailedResponseError(
            "OpenAI chat completion truncated (finish_reason=length)",
            usage=_usage_or_estimate(data, [], raw_bytes, truncated=True, estimate_prompt=False, max_tokens=max_tokens),
        )
    msg = first.get("message")
    if not isinstance(msg, dict):
        u = _extract_usage(data)
        if u[0] > 0 or u[1] > 0:
            raise _IncompleteOrFailedResponseError("Empty OpenAI chat completion message", usage=u)
        raise InvalidAgentResponse("AI 返回的内容不完整，请重试。")
    raw_content = msg.get("content")
    has_content = isinstance(raw_content, str) and bool(raw_content.strip())
    raw_tcs = msg.get("tool_calls")
    has_tools = False
    if raw_tcs is not None:
        if not isinstance(raw_tcs, list):
            u = _extract_usage(data)
            if u[0] > 0 or u[1] > 0:
                raise _IncompleteOrFailedResponseError("Malformed OpenAI chat tool_calls", usage=u)
            raise InvalidAgentResponse("AI 返回的内容不完整，请重试。")
        for tc in raw_tcs:
            fn = tc.get("function") if isinstance(tc, dict) else None
            raw_name = fn.get("name") if isinstance(fn, dict) else None
            name = raw_name.strip() if isinstance(raw_name, str) else ""
            raw_args = fn.get("arguments") if isinstance(fn, dict) else None
            args_ok = False
            if isinstance(raw_args, dict) and isinstance(fn, dict):
                fn["arguments"] = json.dumps(raw_args, ensure_ascii=False)
                args_ok = True
            elif isinstance(raw_args, str) and raw_args.strip():
                try:
                    args_ok = isinstance(json.loads(raw_args), dict)
                except ValueError:
                    args_ok = False
            if not name or not args_ok:
                u = _extract_usage(data)
                if u[0] > 0 or u[1] > 0:
                    raise _IncompleteOrFailedResponseError("Malformed OpenAI chat tool_call item", usage=u)
                raise InvalidAgentResponse("AI 返回的内容不完整，请重试。")
        _normalize_tool_call_ids(raw_tcs, _extract_usage(data))
        has_tools = bool(raw_tcs)
    if fr == "tool_calls" and not has_tools:
        u = _extract_usage(data)
        if u[0] > 0 or u[1] > 0:
            raise _IncompleteOrFailedResponseError("Missing tool_calls for finish_reason=tool_calls", usage=u)
        raise InvalidAgentResponse("AI 返回的内容不完整，请重试。")
    if not has_content and not has_tools:
        u = _extract_usage(data)
        if u[0] > 0 or u[1] > 0:
            raise _IncompleteOrFailedResponseError("Empty OpenAI chat completion message", usage=u)
        raise InvalidAgentResponse("AI 返回的内容不完整，请重试。")
    return data


def _resolve_env_proxy(target_url: str) -> str | None:
    """Resolve HTTP(S) proxy from env without triggering httpx's unbracketed `::1` NO_PROXY bug."""
    parsed = urlparse(target_url)
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "127.0.0.1", "::1"}:
        return None
    no_proxy = ",".join(filter(None, (os.getenv("NO_PROXY"), os.getenv("no_proxy"))))
    for raw_entry in no_proxy.split(","):
        entry = raw_entry.strip().lower()
        if not entry:
            continue
        if entry == "*" or host == entry.lstrip(".") or (entry.startswith(".") and host.endswith(entry)):
            return None
    scheme = parsed.scheme.lower()
    candidates = (
        ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy")
        if scheme == "https"
        else ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")
    )
    for key in candidates:
        val = (os.getenv(key) or "").strip()
        if val and urlparse(val).scheme in {"http", "https"}:
            return val
    return None


def _canonical_base_url(url: str) -> str:
    # Use httpx.URL's raw_host/raw_path (no percent-decoding) so _chat_url never
    # double-decodes %23/%2520 and endpoint identity matches the exact wire request.
    parsed = httpx.URL(url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.raw_host.decode("ascii", errors="strict") if parsed.raw_host else parsed.host).lower().rstrip(".")
    port = parsed.port
    if (scheme == "https" and port == 443) or (scheme == "http" and port == 80):
        port = None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    raw_path = re.sub(r"/+", "/", parsed.raw_path.decode("ascii", errors="strict") or "/")
    norm_path = posixpath.normpath(raw_path)
    if norm_path in {".", "/"}:
        norm_path = ""
    for suffix in ("/chat/completions", "/responses"):
        if norm_path.endswith(suffix):
            norm_path = norm_path[: -len(suffix)].rstrip("/")
            break
    return f"{scheme}://{netloc}{norm_path}"


def _chat_url(cfg: OpenAIAgentConfig) -> str:
    url = _canonical_base_url(cfg.base_url)
    return f"{url}/responses" if cfg.wire_api == "responses" else f"{url}/chat/completions"


_NO_COOKIE_POLICY = http.cookiejar.DefaultCookiePolicy(allowed_domains=[])


def _request_timeout(remaining: float, *, fast_connect: bool = False) -> httpx.Timeout:
    bounded = max(0.15, float(remaining))
    connect_cap = 3.0 if fast_connect else 5.0
    return httpx.Timeout(timeout=bounded, connect=min(connect_cap, bounded))


def _call_timeout(cfg: OpenAIAgentConfig, timeout_s: float | None) -> float:
    if timeout_s is None:
        return cfg.timeout_seconds
    # The default 18s applies to calls without a task policy. An explicit operator
    # limit still caps every route, including longer batch and chat overrides.
    cap = cfg.timeout_seconds if os.getenv("OPENAI_TIMEOUT_SECONDS", "").strip() else 90.0
    return min(cap, timeout_s)


def _build_wire_payload(
    cfg: OpenAIAgentConfig,
    *,
    model: str,
    messages: list[dict[str, Any]],
    max_tokens: int,
    temperature: float = 0.25,
    json_schema: dict[str, Any] | None = None,
    schema_name: str = "structured_response",
    json_object: bool = False,
    tools: list[dict[str, Any]] | None = None,
    reasoning_effort: str | None = None,
    stream: bool | None = None,
    include_stream_options: bool = True,
    current_origin_tag: str = "",
) -> dict[str, Any]:
    use_stream = cfg.stream if stream is None else bool(stream)
    if cfg.wire_api == "responses":
        return _build_responses_payload(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            json_schema=json_schema,
            schema_name=schema_name,
            json_object=json_object,
            tools=tools,
            reasoning_effort=reasoning_effort,
            stream=use_stream,
            current_origin_tag=current_origin_tag,
        )
    return _build_chat_payload(
        model=model,
        messages=messages,
        max_tokens=max_tokens,
        temperature=temperature,
        json_schema=json_schema,
        schema_name=schema_name,
        json_object=json_object,
        tools=tools,
        reasoning_effort=reasoning_effort,
        stream=use_stream,
        include_stream_options=include_stream_options,
    )


def _payload_has_json_schema(cfg: OpenAIAgentConfig, payload: dict[str, Any]) -> bool:
    if cfg.wire_api == "responses":
        fmt = (payload.get("text") or {}).get("format") if isinstance(payload.get("text"), dict) else None
        return isinstance(fmt, dict) and fmt.get("type") == "json_schema"
    rf = payload.get("response_format")
    return isinstance(rf, dict) and rf.get("type") == "json_schema"


def _payload_reasoning_effort(cfg: OpenAIAgentConfig, payload: dict[str, Any]) -> str:
    if cfg.wire_api == "responses":
        r = payload.get("reasoning")
        return str(r.get("effort") or "") if isinstance(r, dict) else ""
    val = payload.get("reasoning_effort")
    return str(val or "") if isinstance(val, str) else ""


_JSON_SCHEMA_FALLBACK_MARKER = "严格按以下 JSON Schema 输出纯 JSON 对象"


def _compact_schema_hint(schema: dict[str, Any]) -> str:
    compact = json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
    return f"\n{_JSON_SCHEMA_FALLBACK_MARKER}（字段名、枚举与类型必须完全一致）：\n{compact}"


def _inject_json_schema_hint(cfg: OpenAIAgentConfig, payload: dict[str, Any], schema: dict[str, Any] | None) -> None:
    if not isinstance(schema, dict) or not schema:
        return
    hint = _compact_schema_hint(schema)
    if cfg.wire_api == "responses":
        existing = str(payload.get("instructions") or "")
        if _JSON_SCHEMA_FALLBACK_MARKER not in existing:
            payload["instructions"] = (existing + hint) if existing else hint.lstrip()
        return
    msgs = payload.get("messages")
    if not isinstance(msgs, list):
        return
    copied = [dict(m) if isinstance(m, dict) else m for m in msgs]
    for msg in copied:
        if isinstance(msg, dict) and msg.get("role") in {"system", "developer"} and isinstance(msg.get("content"), str):
            if _JSON_SCHEMA_FALLBACK_MARKER not in msg["content"]:
                msg["content"] = msg["content"] + hint
            payload["messages"] = copied
            return
    copied.insert(0, {"role": "system", "content": hint.lstrip()})
    payload["messages"] = copied


def _retry_delay_seconds(resp: httpx.Response, remaining: float) -> float | None:
    delay = 0.35
    if resp.status_code == 429:
        raw_after = (resp.headers.get("retry-after") or "").strip()
        if raw_after:
            try:
                parsed = float(raw_after)
                if math.isfinite(parsed) and parsed > 0:
                    if parsed > remaining - 1.5:
                        return None
                    delay = min(2.0, max(0.35, parsed))
            except ValueError:
                pass
    return delay if remaining - delay > 0.65 else None


def _downgrade_json_schema_payload(
    cfg: OpenAIAgentConfig, payload: dict[str, Any], err_bytes: bytes,
) -> bool:
    if not _payload_has_json_schema(cfg, payload):
        return False
    lower = err_bytes.lower()
    if cfg.wire_api == "responses":
        if b"json_schema" in lower or b"text.format" in lower:
            fmt = (payload.get("text") or {}).get("format") if isinstance(payload.get("text"), dict) else None
            schema = fmt.get("schema") if isinstance(fmt, dict) else None
            payload["text"] = {"format": {"type": "json_object"}}
            _inject_json_schema_hint(cfg, payload, schema)
            return True
        return False
    if b"response_format" in lower or b"json_schema" in lower:
        rf = payload.get("response_format")
        js = rf.get("json_schema") if isinstance(rf, dict) else None
        schema = js.get("schema") if isinstance(js, dict) else None
        payload["response_format"] = {"type": "json_object"}
        _inject_json_schema_hint(cfg, payload, schema)
        return True
    return False


def _json_schema_error_is_capability_unsupported(err_bytes: bytes) -> bool:
    """Only cache json_schema incompatibility when upstream rejects the feature itself, not a field/schema bug."""
    lower = err_bytes.lower()
    schema_bug_markers = (
        b"invalid_json_schema",
        b"invalid schema",
        b"missing required",
        b"additionalproperties",
        b"schema must",
        b"properties.",
        b"union type",
        b"anyof",
        b"oneof",
        b"at response_format.json_schema.",
        b"at text.format.schema.",
    )
    if any(marker in lower for marker in schema_bug_markers):
        return False
    return any(
        tok in lower
        for tok in (b"unsupported", b"not supported", b"does not support", b"unrecognized", b"unknown", b"not allowed")
    )


def _downgrade_reasoning_payload(
    cfg: OpenAIAgentConfig, payload: dict[str, Any], err_bytes: bytes,
) -> tuple[bool, str]:
    current_effort = _payload_reasoning_effort(cfg, payload)
    if not current_effort:
        return False, ""
    lower = err_bytes.lower()
    if any(marker in lower for marker in (b"json_schema", b"invalid schema", b"response_format", b"text.format")):
        return False, ""
    has_reasoning_ref = bool(re.search(rb"\breasoning(?:[._]effort)?\b", lower))
    names_other_param = bool(
        re.search(rb'"param"\s*:\s*"(?!reasoning)[^"]+"', lower)
        or any(tok in lower for tok in (b"image_url", b"vision_detail", b"detail", b"messages", b"tools", b"stream_options"))
    )
    has_effort_value_ref = (
        (not names_other_param)
        and (f"'{current_effort}'".encode("ascii") in lower or f'"{current_effort}"'.encode("ascii") in lower)
        and any(tok in lower for tok in (b"supported values", b"allowed values", b"valid values"))
    )
    if not (has_reasoning_ref or has_effort_value_ref) or not any(
        marker in lower for marker in (
            b"unsupported", b"unknown parameter", b"unknown field", b"unrecognized", b"invalid value",
            b"invalid reasoning", b"invalid_parameter", b"unsupported_value", b"not allowed",
            b"extra_forbidden", b"not supported", b"does not support", b"unexpected keyword",
            b"supported values", b"allowed values", b"valid values", b"must be one of",
        )
    ):
        return False, ""
    mentions_allowed_values = any(
        tok in lower
        for tok in (b"supported values", b"allowed values", b"valid values", b"value ", b"enum")
    )
    param_rejected = (not mentions_allowed_values) and any(
        tok in lower
        for tok in (
            b"unknown parameter", b"unknown field", b"unrecognized", b"extra_forbidden",
            b"unexpected keyword", b"unsupported parameter", b"unsupported_parameter", b"additional properties",
        )
    )
    if param_rejected:
        if cfg.wire_api == "responses":
            payload.pop("reasoning", None)
        else:
            payload.pop("reasoning_effort", None)
        return True, "*"
    if current_effort in {"none", "minimal", "medium", "high"}:
        if cfg.wire_api == "responses":
            payload["reasoning"] = {"effort": "low"}
        else:
            payload["reasoning_effort"] = "low"
        return True, current_effort
    if cfg.wire_api == "responses":
        payload.pop("reasoning", None)
    else:
        payload.pop("reasoning_effort", None)
    return True, current_effort


def _resolve_effective_capabilities(
    cfg: OpenAIAgentConfig,
    *,
    transport_key: int,
    url: str,
    model: str,
    json_schema: dict[str, Any] | None,
    schema_name: str,
    json_object: bool,
    reasoning_effort: str | None,
) -> tuple[dict[str, Any] | None, bool, str, tuple[int, str, str, str]]:
    cap_prefix = (transport_key, url, cfg.wire_api, model)
    effective_schema = json_schema
    effective_json_object = json_object
    if json_schema is not None and _ttl_cache_has(_UNSUPPORTED_JSON_SCHEMA, _CAPABILITY_CACHE_LOCK, (*cap_prefix, schema_name)):
        effective_schema = None
        effective_json_object = True
    requested_effort = cfg.reasoning_effort if reasoning_effort is None else _parse_reasoning_effort(reasoning_effort, default="")
    effective_effort = ""
    if cfg.reasoning_effort and _is_reasoning_model(model) and requested_effort in _VALID_REASONING_EFFORTS:
        if _ttl_cache_has(_UNSUPPORTED_REASONING, _CAPABILITY_CACHE_LOCK, (*cap_prefix, "*")):
            effective_effort = ""
        elif _ttl_cache_has(_UNSUPPORTED_REASONING, _CAPABILITY_CACHE_LOCK, (*cap_prefix, requested_effort)):
            if requested_effort in {"none", "minimal", "medium", "high"} and not _ttl_cache_has(
                _UNSUPPORTED_REASONING, _CAPABILITY_CACHE_LOCK, (*cap_prefix, "low"),
            ):
                effective_effort = "low"
            else:
                effective_effort = ""
        else:
            effective_effort = requested_effort
    return effective_schema, effective_json_object, effective_effort, cap_prefix


def _try_downgrade_400_payload(
    cfg: OpenAIAgentConfig,
    payload: dict[str, Any],
    err_bytes: bytes,
    cap_prefix: tuple[int, str, str, str],
    schema_name: str,
) -> bool:
    changed = False
    if "stream_options" in payload and b"stream_options" in err_bytes.lower():
        payload.pop("stream_options", None)
        _ttl_cache_mark(
            _UNSUPPORTED_STREAM_OPTIONS, _CAPABILITY_CACHE_LOCK, cap_prefix,
            _CAPABILITY_TTL_SECONDS, _CAPABILITY_CACHE_MAX_ENTRIES,
        )
        changed = True
    r_changed, r_tag = _downgrade_reasoning_payload(cfg, payload, err_bytes)
    if r_changed:
        _ttl_cache_mark(
            _UNSUPPORTED_REASONING, _CAPABILITY_CACHE_LOCK, (*cap_prefix, r_tag),
            _CAPABILITY_TTL_SECONDS, _CAPABILITY_CACHE_MAX_ENTRIES,
        )
        changed = True
    if _downgrade_json_schema_payload(cfg, payload, err_bytes):
        if _json_schema_error_is_capability_unsupported(err_bytes):
            _ttl_cache_mark(
                _UNSUPPORTED_JSON_SCHEMA, _CAPABILITY_CACHE_LOCK, (*cap_prefix, schema_name),
                _CAPABILITY_TTL_SECONDS, _CAPABILITY_CACHE_MAX_ENTRIES,
            )
        changed = True
    return changed


def _get_sync_client(proxy_url: str | None) -> httpx.Client:
    with _HTTP_POOL_LOCK:
        client = _SYNC_CLIENTS.get(proxy_url)
        if client is None or client.is_closed:
            kwargs: dict[str, Any] = {
                "follow_redirects": False,
                "trust_env": False,
                "limits": httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=60.0),
            }
            if proxy_url:
                kwargs["proxy"] = proxy_url
            client = httpx.Client(**kwargs)
            client.cookies.jar.set_policy(_NO_COOKIE_POLICY)
            _SYNC_CLIENTS[proxy_url] = client
        return client


def _get_async_client(proxy_url: str | None) -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    with _HTTP_POOL_LOCK:
        for stale_loop in [lp for lp in list(_ASYNC_CLIENTS.keys()) if lp.is_closed()]:
            _ASYNC_CLIENTS.pop(stale_loop, None)
        per_loop = _ASYNC_CLIENTS.get(loop)
        if per_loop is None:
            per_loop = {}
            _ASYNC_CLIENTS[loop] = per_loop
        client = per_loop.get(proxy_url)
        if client is None or client.is_closed:
            kwargs: dict[str, Any] = {
                "follow_redirects": False,
                "trust_env": False,
                "limits": httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=60.0),
            }
            if proxy_url:
                kwargs["proxy"] = proxy_url
            client = httpx.AsyncClient(**kwargs)
            client.cookies.jar.set_policy(_NO_COOKIE_POLICY)
            per_loop[proxy_url] = client
        return client


def _get_async_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    with _HTTP_POOL_LOCK:
        for stale_loop in [lp for lp in list(_OPENAI_ASYNC_SEMS.keys()) if lp.is_closed()]:
            _OPENAI_ASYNC_SEMS.pop(stale_loop, None)
        sem = _OPENAI_ASYNC_SEMS.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(4)
            _OPENAI_ASYNC_SEMS[loop] = sem
        return sem


def close_http_clients() -> None:
    with _HTTP_POOL_LOCK:
        clients = list(_SYNC_CLIENTS.values())
        _SYNC_CLIENTS.clear()
    for client in clients:
        try:
            client.close()
        except Exception:
            pass


async def aclose_http_clients() -> None:
    close_http_clients()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    with _HTTP_POOL_LOCK:
        if loop is not None:
            per_loop = _ASYNC_CLIENTS.pop(loop, None) or {}
            aclients = list(per_loop.values())
            _OPENAI_ASYNC_SEMS.pop(loop, None)
        else:
            aclients = [c for per_loop in list(_ASYNC_CLIENTS.values()) for c in per_loop.values()]
            _ASYNC_CLIENTS.clear()
            _OPENAI_ASYNC_SEMS.clear()
    for client in aclients:
        try:
            await client.aclose()
        except Exception:
            pass


def _find_sync_network_stream(resp: httpx.Response) -> Any:
    """Walk httpx/httpcore sync stream wrappers (BoundSyncStream -> ResponseStream -> PoolByteStream -> HTTP11/2 -> NetworkStream)."""
    cur: Any = getattr(resp, "stream", None)
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        net = getattr(cur, "_network_stream", None)
        if net is not None:
            return net
        nxt = None
        for attr in ("_stream", "_httpcore_stream", "_connection"):
            cand = getattr(cur, attr, None)
            if cand is not None and id(cand) not in seen:
                nxt = cand
                break
        cur = nxt
    return None


_SYNC_READ_DEADLINE = threading.local()


def _install_sync_deadline_hook(net_stream: Any) -> None:
    """Install a single idempotent thread-local deadline dispatcher on a pooled httpcore NetworkStream."""
    if net_stream is None or getattr(net_stream, "_wanfan_bounded_wrapped", False):
        return
    orig_read = getattr(net_stream, "read", None)
    if not callable(orig_read):
        return
    import httpcore

    def _thread_bounded_read(max_bytes: int, timeout: float | None = None) -> bytes:
        dl = getattr(_SYNC_READ_DEADLINE, "value", None)
        if dl is not None:
            rem = dl - time.monotonic()
            if rem <= 0:
                raise httpcore.ReadTimeout("OpenAI response deadline exceeded")
            eff = min(timeout, rem) if timeout is not None else rem
            timeout = max(0.05, eff)
        return orig_read(max_bytes, timeout=timeout)

    net_stream.read = _thread_bounded_read
    setattr(net_stream, "_wanfan_bounded_wrapped", True)


class _SSETerminal:
    """Scan only newly received bytes. An unterminated line can span many chunks."""

    _eol = re.compile(rb"[\r\n]")

    def __init__(self, wire_api: str, *, sniff_prefix: bool = False):
        self.responses = wire_api == "responses"
        self.line_start = self.scan_from = 0
        self.skip_lf = self.chat_done = False
        self.sniff_prefix = sniff_prefix
        self.disabled = False
        self.data_lines: list[bytes] = []

    @staticmethod
    def _terminal_json(payload: bytes) -> bool:
        try:
            event = json.loads(payload)
        except (ValueError, RecursionError):
            return False
        return isinstance(event, dict) and event.get("type") in (
            "response.completed", "response.failed", "response.incomplete",
        )

    def _event_end(self, body: bytearray) -> int:
        end = self.line_start
        while end < len(body) and body[end] in (10, 13):
            end += 1
        return end

    def end_offset(self, body: bytearray) -> int | None:
        if self.disabled:
            return None
        if self.sniff_prefix:
            idx = 0
            while idx < len(body) and body[idx] in (9, 10, 13, 32):
                idx += 1
            if idx >= len(body):
                return None
            if body[idx] in (123, 91):  # '{' or '[' => plain JSON response
                self.disabled = True
                return None
            if len(body) - idx >= 6 or body[idx] == 58:
                prefix = bytes(body[idx:idx + 6])
                if not prefix.startswith((b"data:", b"event:", b":")):
                    self.disabled = True
                    return None
                self.sniff_prefix = False
            else:
                return None
        while self.scan_from < len(body):
            if self.skip_lf:
                self.skip_lf = False
                if body[self.scan_from] == 10:
                    self.scan_from += 1
                    self.line_start = self.scan_from
                    continue
            if self.chat_done:
                # A blank line or the start of another line confirms the marker.
                return self._event_end(body)
            match = self._eol.search(body, self.scan_from)
            if match is None:
                self.scan_from = len(body)
                break
            line = bytes(body[self.line_start:match.start()])
            self.skip_lf = body[match.start()] == 13
            self.line_start = self.scan_from = match.end()
            if not line:
                if len(self.data_lines) > 1 and self._terminal_json(b"\n".join(self.data_lines)):
                    return self._event_end(body)
                self.data_lines.clear()
            elif line.startswith(b"data:"):
                payload = line[5:].strip()
                if self.responses:
                    self.data_lines.append(payload)
                    if len(self.data_lines) == 1 and self._terminal_json(payload):
                        return self._event_end(body)
                elif payload == b"[DONE]":
                    self.chat_done = True
        return None


def _prepare_stream_read(resp: httpx.Response, stop_on_sse_done: bool, wire_api: str) -> _SSETerminal | None:
    encoding = resp.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in {"", "identity", "gzip", "deflate"}:
        raise ValueError("Unexpected OpenAI response content encoding")
    try:
        length = int(resp.headers.get("content-length", "0"))
    except ValueError:
        length = 0  # The actual decoded length is checked on every chunk.
    if length > _MAX_RESPONSE_BYTES:
        raise ValueError("OpenAI response exceeded byte limit")
    if stop_on_sse_done:
        ct = resp.headers.get("content-type", "").lower()
        if "text/event-stream" in ct:
            return _SSETerminal(wire_api)
        if "application/json" not in ct:
            return _SSETerminal(wire_api, sniff_prefix=True)
    return None


def _read_stream_sync(
    resp: httpx.Response, deadline: float, stop_on_sse_done: bool = False, wire_api: str = "chat_completions",
) -> bytes:
    detector = _prepare_stream_read(resp, stop_on_sse_done, wire_api)
    body = bytearray()
    _install_sync_deadline_hook(_find_sync_network_stream(resp))
    prev_dl = getattr(_SYNC_READ_DEADLINE, "value", None)
    _SYNC_READ_DEADLINE.value = deadline
    try:
        for chunk in resp.iter_bytes():
            if time.monotonic() >= deadline:
                raise httpx.ReadTimeout("OpenAI response deadline exceeded")
            if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                raise ValueError("OpenAI response exceeded byte limit")
            body.extend(chunk)
            if detector and (end := detector.end_offset(body)) is not None:
                del body[end:]
                break
    finally:
        _SYNC_READ_DEADLINE.value = prev_dl
    return bytes(body)


async def _read_stream_async(
    resp: httpx.Response, deadline: float, stop_on_sse_done: bool = False, wire_api: str = "chat_completions",
) -> bytes:
    detector = _prepare_stream_read(resp, stop_on_sse_done, wire_api)
    body = bytearray()
    async for chunk in resp.aiter_bytes():
        if time.monotonic() >= deadline:
            raise httpx.ReadTimeout("OpenAI response deadline exceeded")
        if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
            raise ValueError("OpenAI response exceeded byte limit")
        body.extend(chunk)
        if detector and (end := detector.end_offset(body)) is not None:
            del body[end:]
            break
    return bytes(body)


def _url_origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlparse(url)
    return (parsed.scheme.lower(), _normalized_host(url), parsed.port or {"http": 80, "https": 443}.get(parsed.scheme))


def _key_allowed_for_url(api_key: str, target: str, cfg: OpenAIAgentConfig) -> bool:
    # load_config clears an invalid base's key. Compare the unmasked environment
    # values too, so an explicit override cannot reintroduce primary or fallback credentials.
    clean_key = api_key.strip()
    official = os.getenv("OPENAI_API_KEY", "").strip()
    official_fb = os.getenv("OPENAI_FALLBACK_API_KEY", "").strip()
    try:
        target_origin = _url_origin(_validate_base_url(target))
    except (OpenAIConfigError, ValueError):
        return False
    if official and clean_key == official:
        return cfg.configured and cfg.api_key == official and target_origin == _url_origin(cfg.base_url)
    if official_fb and clean_key == official_fb:
        fb = cfg.fallback
        return bool(fb and fb.configured and fb.api_key == official_fb and target_origin == _url_origin(fb.base_url))
    return True


def _apply_cfg_overrides(
    cfg: OpenAIAgentConfig,
    *,
    base_url_override: str | None = None,
    api_key_override: str | None = None,
) -> OpenAIAgentConfig:
    if not base_url_override and not api_key_override:
        return cfg
    override_secrets = tuple(s for s in ((api_key_override or "").strip(), cfg.api_key, cfg.relay_token, *( [cfg.fallback.api_key, cfg.fallback.relay_token] if cfg.fallback else [] )) if s)
    base_url = _validate_base_url(base_url_override, extra_secrets=override_secrets) if base_url_override else cfg.base_url
    canon_base = _canonical_base_url(base_url)
    same_origin = _url_origin(base_url) == _url_origin(cfg.base_url)
    same_primary = canon_base == _canonical_base_url(cfg.base_url)
    fb = _fallback_agent_config(cfg)
    same_fb_url = bool(fb and canon_base == _canonical_base_url(fb.base_url))
    same_fb_origin = bool(fb and _url_origin(base_url) == _url_origin(fb.base_url))
    api_key = (api_key_override or "").strip() or (cfg.api_key if same_primary else "")
    primary_key_match = bool(cfg.api_key and api_key == cfg.api_key)
    fb_key_match = bool(fb and fb.api_key and api_key == fb.api_key)
    shared_url = same_primary and same_fb_url
    if shared_url:
        matches_fb = bool(fb and fb_key_match and not primary_key_match)
    elif same_primary:
        matches_fb = False
    else:
        matches_fb = bool(fb and (same_fb_url or (same_fb_origin and fb_key_match and not primary_key_match)))
    if not _key_allowed_for_url(api_key, base_url, cfg) or (not same_origin and not matches_fb and api_key == cfg.api_key):
        api_key = ""
        primary_key_match = fb_key_match = False
    if matches_fb and fb is not None:
        fb_unlimited = fb.budget_unlimited and same_fb_url and fb_key_match
        return OpenAIAgentConfig(
            enabled=cfg.enabled,
            vision_parallel=cfg.vision_parallel,
            api_key=api_key,
            base_url=base_url,
            relay_token=fb.relay_token if same_fb_origin else "",
            model_main=fb.model_main,
            model_vision=fb.model_vision,
            model_fast=fb.model_fast,
            monthly_budget_usd=fb.monthly_budget_usd,
            budget_unlimited=fb_unlimited,
            daily_limit_explicit=cfg.daily_limit_explicit,
            daily_user_limit=fb.daily_user_limit if fb_unlimited else max(1, cfg.daily_user_limit),
            timeout_seconds=cfg.timeout_seconds,
            wire_api=fb.wire_api if same_fb_url else "chat_completions",
            extra_headers=fb.extra_headers if same_fb_origin else (),
            reasoning_effort=cfg.reasoning_effort,
            vision_detail=cfg.vision_detail,
            stream=fb.stream if same_fb_url else cfg.stream,
            fallback=None,
            endpoint_role="fallback",
            isolate_role_budget=fb.isolate_role_budget,
            shared_monthly_budget_usd=fb.shared_monthly_budget_usd,
        )
    # Never leak Relay A's X-Relay-Token or extra headers to a different custom host B.
    relay_token = cfg.relay_token if same_origin else ""
    extra_headers = cfg.extra_headers if same_origin else ()
    wire_api = cfg.wire_api if same_primary else "chat_completions"
    if shared_url and fb is not None and not primary_key_match:
        # Shared URL with an unrecognized 3rd key: apply the stricter cap and never grant unlimited.
        monthly_budget = min(cfg.monthly_budget_usd, fb.monthly_budget_usd)
        primary_unlimited = False
    elif shared_url and fb is not None and primary_key_match and fb_key_match:
        monthly_budget = min(cfg.monthly_budget_usd, fb.monthly_budget_usd)
        primary_unlimited = cfg.budget_unlimited and fb.budget_unlimited
    elif not same_primary and same_fb_origin and fb is not None:
        monthly_budget = fb.monthly_budget_usd if cfg.budget_unlimited else min(cfg.monthly_budget_usd, fb.monthly_budget_usd)
        primary_unlimited = False
    else:
        monthly_budget = cfg.monthly_budget_usd
        primary_unlimited = cfg.budget_unlimited and same_primary and primary_key_match
    return OpenAIAgentConfig(
        enabled=cfg.enabled,
        vision_parallel=cfg.vision_parallel,
        api_key=api_key,
        base_url=base_url,
        relay_token=relay_token,
        model_main=cfg.model_main,
        model_vision=cfg.model_vision,
        model_fast=cfg.model_fast,
        monthly_budget_usd=monthly_budget,
        budget_unlimited=primary_unlimited,
        daily_limit_explicit=cfg.daily_limit_explicit,
        daily_user_limit=cfg.daily_user_limit if primary_unlimited else max(1, cfg.daily_user_limit),
        timeout_seconds=cfg.timeout_seconds,
        wire_api=wire_api,
        extra_headers=extra_headers,
        reasoning_effort=cfg.reasoning_effort,
        vision_detail=cfg.vision_detail,
        stream=cfg.stream,
        fallback=None,
        endpoint_role="primary",
        isolate_role_budget=False,
        shared_monthly_budget_usd=None if (primary_unlimited or cfg.budget_unlimited) else cfg.monthly_budget_usd,
    )


def _fallback_agent_config(cfg: OpenAIAgentConfig) -> OpenAIAgentConfig | None:
    fb = cfg.fallback
    if fb is None or not fb.configured:
        return None
    fb_main = fb.model_main or cfg.model_main
    fb_vision = fb.model_vision or fb_main
    fb_fast = fb.model_fast or fb_main
    return OpenAIAgentConfig(
        enabled=cfg.enabled,
        vision_parallel=cfg.vision_parallel,
        api_key=fb.api_key,
        base_url=fb.base_url,
        relay_token=fb.relay_token,
        model_main=fb_main,
        model_vision=fb_vision,
        model_fast=fb_fast,
        monthly_budget_usd=cfg.monthly_budget_usd if cfg.fallback_monthly_budget_usd is None else cfg.fallback_monthly_budget_usd,
        budget_unlimited=fb.budget_unlimited,
        daily_limit_explicit=cfg.daily_limit_explicit,
        daily_user_limit=cfg.daily_user_limit if fb.budget_unlimited else max(1, cfg.daily_user_limit),
        timeout_seconds=cfg.timeout_seconds,
        wire_api=fb.wire_api,
        extra_headers=fb.extra_headers,
        reasoning_effort=cfg.reasoning_effort,
        vision_detail=cfg.vision_detail,
        stream=fb.stream,
        fallback=None,
        endpoint_role="fallback",
        isolate_role_budget=bool(cfg.budget_unlimited or cfg.fallback_monthly_budget_usd is not None),
        shared_monthly_budget_usd=None if cfg.budget_unlimited else cfg.monthly_budget_usd,
    )


_VISION_TASKS = frozenset({"vision_fridge", "vision_recipe", "scan_fridge_batch"})
_FAST_TASKS = frozenset({"parse_fridge_text", "legacy_ask_chef", "legacy_inspire", "ai_chef", "ai_inspire"})


def _messages_contain_image(messages: list[dict[str, Any]] | None) -> bool:
    if not messages:
        return False
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and str(part.get("type") or "") in {"image_url", "input_image"}:
                    return True
    return False


def _map_model_for_fallback(
    primary_cfg: OpenAIAgentConfig,
    fb_cfg: OpenAIAgentConfig,
    chosen_model: str,
    *,
    task: str = "",
    has_image: bool = False,
    role: str = "",
) -> str:
    fb = primary_cfg.fallback
    if fb is None:
        return chosen_model
    if role in {"vision", "fast", "main"}:
        return getattr(fb_cfg, f"model_{role}")
    is_vision_task = has_image or task in _VISION_TASKS or "vision" in task
    is_fast_task = task in _FAST_TASKS
    if is_vision_task:
        if chosen_model == primary_cfg.model_vision and fb.model_vision:
            return fb.model_vision
        if chosen_model == primary_cfg.model_main and fb.model_main:
            return fb.model_main
    elif is_fast_task:
        if chosen_model == primary_cfg.model_fast and fb.model_fast:
            return fb.model_fast
        if chosen_model == primary_cfg.model_main and fb.model_main:
            return fb.model_main
    else:
        if chosen_model == primary_cfg.model_main and fb.model_main:
            return fb.model_main
        if chosen_model == primary_cfg.model_fast and fb.model_fast:
            return fb.model_fast
        if chosen_model == primary_cfg.model_vision and fb.model_vision:
            return fb.model_vision
    if fb.model_main and chosen_model.strip().lower().startswith(("gpt-6", "gpt-5.6", "codex-")):
        return fb.model_vision if (is_vision_task and fb.model_vision) else fb.model_main
    return chosen_model


def _should_failover_error(exc: Exception | None, *, observed_status: int | None = None) -> tuple[bool, bool]:
    """Return (should_failover, mark_primary_outage_cooldown)."""
    if observed_status in _UNREACHABLE_HTTP_STATUSES:
        return True, True
    if exc is None:
        return False, False
    if isinstance(exc, (OpenAIQuotaError, AgentBusyError, _IncompleteOrFailedResponseError, InvalidAgentResponse, ValueError)):
        return False, False
    if isinstance(exc, OpenAIConfigError):
        return True, True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code in _FAILOVER_HTTP_STATUSES, code in _OUTAGE_COOLDOWN_HTTP_STATUSES
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError)):
        return True, True
    if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, httpx.TimeoutException, TimeoutError, OSError)):
        return True, False
    return False, False


def _primary_outage_active(key: tuple[int, str]) -> bool:
    now = time.monotonic()
    with _CAPABILITY_CACHE_LOCK:
        entry = _PRIMARY_OUTAGE_UNTIL.get(key)
        if entry is None:
            return False
        _, expires_at = entry
        if expires_at <= now:
            _PRIMARY_OUTAGE_UNTIL.pop(key, None)
            return False
        return True


def _mark_primary_outage(key: tuple[int, str], ttl_seconds: float = _PRIMARY_OUTAGE_COOLDOWN_SECONDS) -> None:
    now = time.monotonic()
    with _CAPABILITY_CACHE_LOCK:
        _PRIMARY_OUTAGE_UNTIL[key] = (now, now + ttl_seconds)
        if len(_PRIMARY_OUTAGE_UNTIL) > _CAPABILITY_CACHE_MAX_ENTRIES:
            expired = [k for k, (_, exp) in _PRIMARY_OUTAGE_UNTIL.items() if exp <= now]
            for k in expired:
                _PRIMARY_OUTAGE_UNTIL.pop(k, None)
            while len(_PRIMARY_OUTAGE_UNTIL) > _CAPABILITY_CACHE_MAX_ENTRIES:
                oldest = min(_PRIMARY_OUTAGE_UNTIL.items(), key=lambda pair: pair[1][1])[0]
                _PRIMARY_OUTAGE_UNTIL.pop(oldest, None)


def _clear_primary_outage(key: tuple[int, str], *, if_older_than: float | None = None) -> None:
    with _CAPABILITY_CACHE_LOCK:
        if if_older_than is None or _PRIMARY_READ_TIMEOUTS.get(key, 0.0) <= if_older_than:
            _PRIMARY_READ_TIMEOUTS.pop(key, None)
        entry = _PRIMARY_OUTAGE_UNTIL.get(key)
        if entry is None:
            return
        marked_at, _ = entry
        if if_older_than is not None and marked_at > if_older_than:
            return
        _PRIMARY_OUTAGE_UNTIL.pop(key, None)


def _record_primary_failure(key: tuple[int, str], error: Exception | None) -> None:
    with _CAPABILITY_CACHE_LOCK:
        previous = _PRIMARY_READ_TIMEOUTS.pop(key, None)
        if not isinstance(error, (httpx.ReadTimeout, TimeoutError)):
            return
        if previous is None:
            if len(_PRIMARY_READ_TIMEOUTS) >= _CAPABILITY_CACHE_MAX_ENTRIES:
                _PRIMARY_READ_TIMEOUTS.pop(next(iter(_PRIMARY_READ_TIMEOUTS)))
            _PRIMARY_READ_TIMEOUTS[key] = time.monotonic()
            return
    _mark_primary_outage(key, ttl_seconds=20.0)


def _can_probe_primary(error: Exception | None, status: int | None, call_deadline: float) -> bool:
    if call_deadline - time.monotonic() <= 4.0 or isinstance(error, OpenAIQuotaError):
        return False
    if status is not None and 400 <= status < 600:
        return status >= 500
    # A rejected or malformed completion must never be reissued as a tool request.
    return _should_failover_error(error, observed_status=status)[0]


def _log_endpoint_failure(
    task: str, endpoint_role: str, model: str, status: int | None, error: Exception | None, started: float,
) -> None:
    # Task/model overrides and exception messages may contain arbitrary user input.
    task_label = task if task in TASKS or task in {"ai_chef", "ai_inspire", "legacy_llm"} else "other"
    model_label = model.rsplit("/", 1)[-1]
    if model_label not in _MODEL_PRICING_PER_1M:
        model_label = "custom"
    _LOG.warning(
        "OpenAI request failed task=%s endpoint_role=%s model=%s http_status=%s exc_type=%s elapsed_ms=%.1f",
        task_label, endpoint_role, model_label, status, type(error).__name__ if error else "unknown",
        (time.perf_counter() - started) * 1000.0,
    )


def _build_endpoint_targets(
    cfg: OpenAIAgentConfig, *, chosen_model: str, transport_key: int, task: str = "", has_image: bool = False,
    role: str = "",
) -> tuple[list[tuple[Literal["primary", "fallback"], OpenAIAgentConfig, str]], tuple[int, str], bool]:
    outage_key = (transport_key, cfg.base_url)
    fb_cfg = _fallback_agent_config(cfg)
    if fb_cfg is None:
        return [("primary", cfg, chosen_model)], outage_key, False
    fb_model = _map_model_for_fallback(cfg, fb_cfg, chosen_model, task=task, has_image=has_image, role=role)
    if _primary_outage_active(outage_key):
        # The second target is reached only on an eligible failure with enough time to probe.
        return [("fallback", fb_cfg, fb_model), ("primary", cfg, chosen_model)], outage_key, True
    return [("primary", cfg, chosen_model), ("fallback", fb_cfg, fb_model)], outage_key, False


def _primary_attempt_deadline(call_deadline: float, *, can_failover_next: bool) -> float:
    if not can_failover_next:
        return call_deadline
    now = time.monotonic()
    avail = call_deadline - now
    if avail >= 5.0:
        primary_budget = min(avail - 1.6, max(3.4, avail * 0.75))
        return min(call_deadline, now + primary_budget)
    return call_deadline


def _set_body_timeout(resp: httpx.Response, call_deadline: float) -> None:
    # httpcore reads this request-scoped value again when the body iterator starts.
    timeouts = resp.request.extensions.get("timeout")
    if isinstance(timeouts, dict):
        timeouts["read"] = max(0.05, call_deadline - time.monotonic())


def get_relay_diagnostics() -> dict[str, Any]:
    """Internal diagnostics for relay topology/outage state (not exposed on public user status route)."""
    cfg = load_config()
    fb = cfg.fallback
    return {
        "relay_mode": cfg.relay_mode,
        "stream_enabled": cfg.stream,
        "fallback_configured": bool(fb and fb.configured),
        "fallback_relay_mode": fb.relay_mode if (fb and fb.configured) else None,
        "primary_degraded": _primary_outage_active((0, cfg.base_url)),
    }


def _usage_or_estimate(
    data: dict[str, Any], messages: list[dict[str, Any]], raw_bytes: bytes, tools: list[dict[str, Any]] | None = None,
    *, json_schema: dict[str, Any] | None = None, truncated: bool = False, estimate_prompt: bool = True,
    max_tokens: int = 0,
) -> tuple[int, int, int]:
    prompt_t, comp_t, cached_t = _extract_usage(data)
    if prompt_t <= 0 and estimate_prompt:
        prompt_t = _estimate_messages_tokens(messages, tools=tools, json_schema=json_schema)
    usage = data.get("usage")
    reported = max(
        _safe_nonneg_int(usage.get("completion_tokens")), _safe_nonneg_int(usage.get("output_tokens")),
    ) if isinstance(usage, dict) else 0
    if not reported or truncated:
        output_bytes = 0
        choices = data.get("choices")
        for choice in choices if isinstance(choices, list) else ():
            message = choice.get("message") if isinstance(choice, dict) else None
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if isinstance(content, str):
                output_bytes += len(content.encode("utf-8", errors="replace"))
            if message.get("tool_calls"):
                output_bytes += len(json.dumps(message["tool_calls"], ensure_ascii=False).encode("utf-8", errors="replace"))
        # The parser can also be used without a request budget. Preserve valid
        # upstream counts there. A billed length stop with inconsistent usage
        # must cover at least the reserved output and the observed response.
        inconsistent = reported < comp_t or (max_tokens > 0 and reported < max(min(64, max_tokens), output_bytes // 3))
        if not reported or (truncated and inconsistent):
            comp_t = max(comp_t, 64, (output_bytes or len(raw_bytes)) // 3, max_tokens if truncated else 0)
    return prompt_t, comp_t, cached_t


def call_chat_sync(
    *,
    messages: list[dict[str, Any]],
    task: str,
    model: str | None = None,
    role: str = "",
    max_tokens: int = 800,
    temperature: float = 0.25,
    json_schema: dict[str, Any] | None = None,
    schema_name: str = "structured_response",
    json_object: bool = False,
    tools: list[dict[str, Any]] | None = None,
    reasoning_effort: str | None = None,
    transient_retries: int = 1,
    db_path: str | None = None,
    openid: str = "",
    timeout_s: float | None = None,
    deadline: float | None = None,
    base_url_override: str | None = None,
    api_key_override: str | None = None,
    expected_delete_gen: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Synchronous OpenAI Chat Completions call with atomic budget reservation, keep-alive pooling, SSE, and relay failover."""
    cfg = _apply_cfg_overrides(
        load_config(), base_url_override=base_url_override, api_key_override=api_key_override,
    )
    chosen_model = model or cfg.model_main
    timeout = _call_timeout(cfg, timeout_s)
    t0 = time.perf_counter()
    call_deadline = min(deadline, time.monotonic() + timeout) if deadline is not None else (time.monotonic() + timeout)
    if call_deadline - time.monotonic() <= 0.15:
        raise RuntimeError("OpenAI call deadline already exceeded") from TimeoutError()

    use_test_client = _TEST_SYNC_TRANSPORT is not None
    transport_key = _transport_token(_TEST_SYNC_TRANSPORT) if use_test_client else 0

    if not _OPENAI_SYNC_SEM.acquire(timeout=max(0.1, min(3.0, call_deadline - time.monotonic()))):
        raise AgentBusyError("AI 请求繁忙，请稍后再试。")
    last_error: Exception | None = None
    try:
        request_started_at = time.monotonic()
        has_image_input = _messages_contain_image(messages)
        targets, outage_key, started_in_cooldown = _build_endpoint_targets(
            cfg, chosen_model=chosen_model, transport_key=transport_key, task=task, has_image=has_image_input, role=role,
        )
        primary_outage_pending = False
        for target_idx, (endpoint_role, active_cfg, active_model) in enumerate(targets):
            can_failover_next = endpoint_role == "primary" and target_idx + 1 < len(targets)
            cooldown_fallback = started_in_cooldown and endpoint_role == "fallback"
            endpoint_deadline = _primary_attempt_deadline(call_deadline, can_failover_next=can_failover_next)
            url = _chat_url(active_cfg)
            origin_tag = f"{url}|{active_model}"
            if not public_model_name(cfg, active_model):
                raise OpenAIConfigError("OpenAI 模型名称配置无效。")
            cfg_extra_secrets = [
                cfg.api_key, cfg.relay_token, active_cfg.api_key, active_cfg.relay_token,
                *([cfg.fallback.api_key, cfg.fallback.relay_token] if cfg.fallback else []),
            ]
            if _url_contains_secret(url, extra_secrets=cfg_extra_secrets):
                raise OpenAIConfigError("OpenAI 请求地址包含敏感凭据，已阻止发送。")
            proxy_url = None if use_test_client else _resolve_env_proxy(url)
            if not use_test_client and not proxy_url:
                if db_path or (not active_cfg.budget_unlimited and active_cfg.monthly_budget_usd <= 0):
                    prompt_est = _estimate_messages_tokens(messages, tools=tools, json_schema=json_schema)
                    est_usd = max(0.0001, estimate_cost_usd(active_model, prompt_est, max(64, int(max_tokens)), 0))
                    check_quota(db_path, openid, config=active_cfg, reserved_usd=est_usd)
                try:
                    _verify_public_egress(url, extra_secrets=cfg_extra_secrets)
                except OpenAIConfigError as exc:
                    _log_endpoint_failure(task, endpoint_role, active_model, None, exc, t0)
                    if endpoint_role == "primary":
                        _record_primary_failure(outage_key, exc)
                    if can_failover_next and (call_deadline - time.monotonic()) > 1.5:
                        primary_outage_pending = True
                        _LOG.warning("Primary OpenAI egress check failed, failing over to backup relay")
                        last_error = exc
                        continue
                    if cooldown_fallback:
                        _clear_primary_outage(outage_key)
                        if _can_probe_primary(exc, None, call_deadline):
                            last_error = exc
                            continue
                    raise
            if endpoint_deadline - time.monotonic() <= 0.15:
                if cooldown_fallback:
                    _clear_primary_outage(outage_key)
                last_error = httpx.TimeoutException("OpenAI call deadline exceeded")
                _log_endpoint_failure(task, endpoint_role, active_model, None, last_error, t0)
                break

            client = (
                httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False, transport=_TEST_SYNC_TRANSPORT)
                if use_test_client
                else _get_sync_client(proxy_url)
            )
            reservation_id = None
            headers = _build_headers(active_cfg)
            effective_schema, effective_json_object, effective_effort, cap_prefix = _resolve_effective_capabilities(
                active_cfg,
                transport_key=transport_key,
                url=url,
                model=active_model,
                json_schema=json_schema,
                schema_name=schema_name,
                json_object=json_object,
                reasoning_effort=reasoning_effort,
            )
            include_stream_options = not _ttl_cache_has(_UNSUPPORTED_STREAM_OPTIONS, _CAPABILITY_CACHE_LOCK, cap_prefix)
            payload = _build_wire_payload(
                active_cfg,
                model=active_model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                json_schema=effective_schema,
                schema_name=schema_name,
                json_object=effective_json_object,
                tools=tools,
                reasoning_effort=effective_effort or None,
                include_stream_options=include_stream_options,
                current_origin_tag=origin_tag,
            )
            if effective_schema is None and json_schema is not None:
                _inject_json_schema_hint(active_cfg, payload, json_schema)

            endpoint_error: Exception | None = None
            observed_status: int | None = None
            billable_failure = False
            got_200 = False
            settled = False
            try:
                downgrades_left = 4
                transient_retries_left = transient_retries
                if started_in_cooldown and (endpoint_role == "primary" or call_deadline - time.monotonic() > 4.0):
                    # Prefer one primary probe to retrying a failing backup. Never retry the probe itself.
                    transient_retries_left = 0
                while True:
                    _assert_delete_gen(db_path, openid, expected_delete_gen)
                    remaining = endpoint_deadline - time.monotonic()
                    if remaining <= 0.15:
                        endpoint_error = httpx.TimeoutException("OpenAI call deadline exceeded")
                        break
                    if reservation_id is None:
                        reservation_id = reserve_quota(
                            db_path, openid, task=task, model=active_model, max_tokens=max_tokens,
                            messages=messages, tools=tools, config=active_cfg, json_schema=json_schema,
                        )
                        # Ledger contention can consume the retry budget. The finally
                        # block releases this unsent reservation without billing it.
                        remaining = endpoint_deadline - time.monotonic()
                        if remaining <= 0.15:
                            endpoint_error = httpx.TimeoutException("OpenAI call deadline exceeded")
                            break
                    _assert_delete_gen(db_path, openid, expected_delete_gen)
                    rejected = False
                    observed_status = None
                    try:
                        with client.stream(
                            "POST", url, headers=headers, json=payload,
                            timeout=_request_timeout(remaining, fast_connect=can_failover_next),
                        ) as resp:
                            observed_status = resp.status_code
                            is_unreachable_status = resp.status_code in _UNREACHABLE_HTTP_STATUSES
                            # A 4xx or explicit unreachable status (e.g. CF 530) never executed upstream,
                            # even if draining or closing the response raises ReadError.
                            rejected = (400 <= resp.status_code < 500) or is_unreachable_status
                            if (
                                resp.status_code == 400
                                and downgrades_left > 0
                                and (
                                    _payload_has_json_schema(active_cfg, payload)
                                    or bool(_payload_reasoning_effort(active_cfg, payload))
                                    or "stream_options" in payload
                                )
                            ):
                                err_bytes = _read_stream_sync(resp, endpoint_deadline)
                                if _try_downgrade_400_payload(active_cfg, payload, err_bytes, cap_prefix, schema_name):
                                    downgrades_left -= 1
                                    continue
                                resp.raise_for_status()
                            is_server_error = resp.status_code >= 500 and not is_unreachable_status
                            if is_server_error:
                                billable_failure = True
                            should_skip_retry = can_failover_next and (
                                is_unreachable_status or resp.status_code in _OUTAGE_COOLDOWN_HTTP_STATUSES
                            )
                            if not should_skip_retry and resp.status_code in _RETRYABLE_HTTP_STATUSES and transient_retries_left > 0:
                                retry_delay = _retry_delay_seconds(resp, endpoint_deadline - time.monotonic())
                                if retry_delay is not None:
                                    transient_retries_left -= 1
                                    if is_server_error:
                                        # Upstream 5xx may have executed; settle first attempt as billable timeout before backoff.
                                        release_quota(db_path, reservation_id, billable_timeout=True, latency_ms=(time.perf_counter() - t0) * 1000.0)
                                        reservation_id = None
                                        billable_failure = False
                                    time.sleep(retry_delay)
                                    continue
                            resp.raise_for_status()
                            got_200 = True
                            resp_ct = resp.headers.get("content-type", "")
                            _set_body_timeout(resp, call_deadline)
                            raw = _read_stream_sync(
                                resp, call_deadline, stop_on_sse_done=bool(payload.get("stream")), wire_api=active_cfg.wire_api,
                            )
                        data = _parse_response_bytes(
                            raw,
                            content_type=resp_ct,
                            wire_api=active_cfg.wire_api,
                            stream=bool(payload.get("stream")),
                            max_tokens=max_tokens,
                        )
                        first_choice = (data.get("choices") or [{}])[0]
                        if isinstance(first_choice, dict) and isinstance(first_choice.get("message"), dict):
                            if first_choice["message"].get("_responses_reasoning_items"):
                                first_choice["message"]["_responses_reasoning_origin"] = origin_tag
                        latency_ms = (time.perf_counter() - t0) * 1000.0
                        prompt_t, comp_t, cached_t = _usage_or_estimate(data, messages, raw, tools=tools, json_schema=json_schema)
                        cost = settle_quota(
                            db_path,
                            reservation_id,
                            openid=openid,
                            task=task,
                            model=active_model,
                            prompt_tokens=prompt_t,
                            completion_tokens=comp_t,
                            cached_tokens=cached_t,
                            latency_ms=latency_ms,
                            endpoint_role=active_cfg.endpoint_role,
                            billing_key=_billing_account_key(active_cfg),
                        )
                        settled = True
                        if endpoint_role == "primary":
                            _clear_primary_outage(outage_key, if_older_than=request_started_at)
                        elif primary_outage_pending:
                            _mark_primary_outage(outage_key)
                        meta = {
                            "model": public_model_name(cfg, active_model),
                            "endpoint": endpoint_role,
                            "reasoning_effort": _payload_reasoning_effort(active_cfg, payload),
                            "latency_ms": round(latency_ms, 1),
                            "prompt_tokens": prompt_t,
                            "completion_tokens": comp_t,
                            "cached_tokens": cached_t,
                            "estimated_usd": cost,
                        }
                        reasoning_t = _extract_reasoning_tokens(data)
                        if reasoning_t:
                            meta["reasoning_tokens"] = reasoning_t
                        return data, meta
                    except _IncompleteOrFailedResponseError as exc:
                        endpoint_error = exc
                        if got_200 and (exc.usage[0] > 0 or exc.usage[1] > 0):
                            settle_quota(
                                db_path,
                                reservation_id,
                                openid=openid,
                                task=task,
                                model=active_model,
                                prompt_tokens=exc.usage[0] or _estimate_messages_tokens(messages, tools, json_schema),
                                completion_tokens=exc.usage[1] or 64,
                                cached_tokens=exc.usage[2],
                                latency_ms=(time.perf_counter() - t0) * 1000.0,
                                endpoint_role=active_cfg.endpoint_role,
                                billing_key=_billing_account_key(active_cfg),
                            )
                            settled = True
                        break
                    except (httpx.HTTPError, OSError, ValueError, InvalidAgentResponse) as exc:
                        endpoint_error = exc
                        if got_200 or rejected:
                            break
                        if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError)):
                            if not can_failover_next and transient_retries_left > 0 and (endpoint_deadline - time.monotonic()) > 1.0:
                                transient_retries_left -= 1
                                continue
                            break
                        if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, OSError)):
                            # Request may already have been billed upstream; do not retry blindly.
                            billable_failure = True
                            break
                        if isinstance(exc, httpx.TimeoutException) and not isinstance(exc, httpx.PoolTimeout):
                            billable_failure = True
                        break
            except Exception as exc:
                _log_endpoint_failure(task, endpoint_role, active_model, observed_status, exc, t0)
                raise
            finally:
                if use_test_client:
                    client.close()
                if not settled and endpoint_role == "fallback" and started_in_cooldown and (reservation_id is not None or not db_path):
                    _clear_primary_outage(outage_key)
                if not settled and reservation_id is not None:
                    release_quota(
                        db_path, reservation_id, billable_timeout=billable_failure or got_200, latency_ms=(time.perf_counter() - t0) * 1000.0,
                    )

            last_error = endpoint_error
            _log_endpoint_failure(task, endpoint_role, active_model, observed_status, endpoint_error, t0)
            should_failover, mark_outage = _should_failover_error(endpoint_error, observed_status=observed_status)
            if endpoint_role == "primary":
                _record_primary_failure(outage_key, endpoint_error)
                primary_outage_pending = can_failover_next and mark_outage
            if cooldown_fallback:
                _clear_primary_outage(outage_key)
                if _can_probe_primary(endpoint_error, observed_status, call_deadline):
                    continue
            if can_failover_next and should_failover and (call_deadline - time.monotonic()) > 1.5:
                _LOG.warning(
                    "Primary OpenAI endpoint failed (%s), failing over to backup relay",
                    type(endpoint_error).__name__ if endpoint_error else "unknown",
                )
                continue
            break
    finally:
        _OPENAI_SYNC_SEM.release()
    if isinstance(last_error, InvalidAgentResponse):
        raise last_error
    err = RuntimeError(f"OpenAI request failed ({type(last_error).__name__ if last_error else 'unknown'})")
    if isinstance(last_error, httpx.HTTPStatusError):
        setattr(err, "http_status", last_error.response.status_code)
    elif isinstance(last_error, ValueError):
        err = InvalidAgentResponse("AI 返回的内容不完整，请重试。")
    raise err from last_error


async def call_chat_async(
    *,
    messages: list[dict[str, Any]],
    task: str,
    model: str | None = None,
    role: str = "",
    max_tokens: int = 1000,
    temperature: float = 0.25,
    json_schema: dict[str, Any] | None = None,
    schema_name: str = "structured_response",
    json_object: bool = False,
    tools: list[dict[str, Any]] | None = None,
    reasoning_effort: str | None = None,
    transient_retries: int = 1,
    db_path: str | None = None,
    openid: str = "",
    timeout_s: float | None = None,
    deadline: float | None = None,
    base_url_override: str | None = None,
    api_key_override: str | None = None,
    expected_delete_gen: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Asynchronous OpenAI Chat Completions call (non-blocking SQLite, keep-alive pooling, SSE, relay failover)."""
    cfg = _apply_cfg_overrides(
        load_config(), base_url_override=base_url_override, api_key_override=api_key_override,
    )
    chosen_model = model or cfg.model_main
    timeout = _call_timeout(cfg, timeout_s)
    t0 = time.perf_counter()
    call_deadline = min(deadline, time.monotonic() + timeout) if deadline is not None else (time.monotonic() + timeout)
    if call_deadline - time.monotonic() <= 0.15:
        raise RuntimeError("OpenAI async deadline already exceeded") from TimeoutError()

    use_test_client = _TEST_ASYNC_TRANSPORT is not None
    transport_key = _transport_token(_TEST_ASYNC_TRANSPORT) if use_test_client else 0

    last_error: Exception | None = None
    sem = _get_async_semaphore()
    acquired = False
    try:
        try:
            await asyncio.wait_for(sem.acquire(), timeout=max(0.1, min(3.0, call_deadline - time.monotonic())))
            acquired = True
        except TimeoutError as exc:
            raise AgentBusyError("AI 请求繁忙，请稍后再试。") from exc

        request_started_at = time.monotonic()
        has_image_input = _messages_contain_image(messages)
        targets, outage_key, started_in_cooldown = _build_endpoint_targets(
            cfg, chosen_model=chosen_model, transport_key=transport_key, task=task, has_image=has_image_input, role=role,
        )
        primary_outage_pending = False
        for target_idx, (endpoint_role, active_cfg, active_model) in enumerate(targets):
            can_failover_next = endpoint_role == "primary" and target_idx + 1 < len(targets)
            cooldown_fallback = started_in_cooldown and endpoint_role == "fallback"
            endpoint_deadline = _primary_attempt_deadline(call_deadline, can_failover_next=can_failover_next)
            url = _chat_url(active_cfg)
            origin_tag = f"{url}|{active_model}"
            if not public_model_name(cfg, active_model):
                raise OpenAIConfigError("OpenAI 模型名称配置无效。")
            cfg_extra_secrets = [
                cfg.api_key, cfg.relay_token, active_cfg.api_key, active_cfg.relay_token,
                *([cfg.fallback.api_key, cfg.fallback.relay_token] if cfg.fallback else []),
            ]
            if _url_contains_secret(url, extra_secrets=cfg_extra_secrets):
                raise OpenAIConfigError("OpenAI 请求地址包含敏感凭据，已阻止发送。")
            proxy_url = None if use_test_client else _resolve_env_proxy(url)
            if not use_test_client and not proxy_url:
                if db_path or (not active_cfg.budget_unlimited and active_cfg.monthly_budget_usd <= 0):
                    prompt_est = _estimate_messages_tokens(messages, tools=tools, json_schema=json_schema)
                    est_usd = max(0.0001, estimate_cost_usd(active_model, prompt_est, max(64, int(max_tokens)), 0))
                    await asyncio.to_thread(check_quota, db_path, openid, active_cfg, reserved_usd=est_usd)
                try:
                    await asyncio.to_thread(_verify_public_egress, url, extra_secrets=cfg_extra_secrets)
                except OpenAIConfigError as exc:
                    _log_endpoint_failure(task, endpoint_role, active_model, None, exc, t0)
                    if endpoint_role == "primary":
                        _record_primary_failure(outage_key, exc)
                    if can_failover_next and (call_deadline - time.monotonic()) > 1.5:
                        primary_outage_pending = True
                        _LOG.warning("Primary OpenAI async egress check failed, failing over to backup relay")
                        last_error = exc
                        continue
                    if cooldown_fallback:
                        _clear_primary_outage(outage_key)
                        if _can_probe_primary(exc, None, call_deadline):
                            last_error = exc
                            continue
                    raise
            if endpoint_deadline - time.monotonic() <= 0.15:
                if cooldown_fallback:
                    _clear_primary_outage(outage_key)
                last_error = httpx.TimeoutException("OpenAI async deadline exceeded")
                _log_endpoint_failure(task, endpoint_role, active_model, None, last_error, t0)
                break

            reserve_lock = threading.Lock()
            reserve_cancelled = False
            reserved_holder: list[int | None] = [None]

            @_track_reservation()
            def _reserve_guarded(
                _lock: threading.Lock = reserve_lock,
                _holder: list[int | None] = reserved_holder,
                _cfg: OpenAIAgentConfig = active_cfg,
                _model: str = active_model,
            ) -> int | None:
                with _lock:
                    if reserve_cancelled:
                        return None
                res_id = reserve_quota(
                    db_path,
                    openid,
                    task=task,
                    model=_model,
                    max_tokens=max_tokens,
                    messages=messages,
                    tools=tools,
                    config=_cfg,
                    json_schema=json_schema,
                )
                with _lock:
                    if reserve_cancelled:
                        need_release = res_id
                    else:
                        _holder[0] = res_id
                        need_release = None
                if need_release:
                    release_quota(db_path, need_release, billable_timeout=False, latency_ms=(time.perf_counter() - t0) * 1000.0)
                    return None
                return res_id

            client = (
                httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False, transport=_TEST_ASYNC_TRANSPORT)
                if use_test_client
                else _get_async_client(proxy_url)
            )
            reservation_id = None
            headers = _build_headers(active_cfg)
            effective_schema, effective_json_object, effective_effort, cap_prefix = _resolve_effective_capabilities(
                active_cfg,
                transport_key=transport_key,
                url=url,
                model=active_model,
                json_schema=json_schema,
                schema_name=schema_name,
                json_object=json_object,
                reasoning_effort=reasoning_effort,
            )
            include_stream_options = not _ttl_cache_has(_UNSUPPORTED_STREAM_OPTIONS, _CAPABILITY_CACHE_LOCK, cap_prefix)
            payload = _build_wire_payload(
                active_cfg,
                model=active_model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                json_schema=effective_schema,
                schema_name=schema_name,
                json_object=effective_json_object,
                tools=tools,
                reasoning_effort=effective_effort or None,
                include_stream_options=include_stream_options,
                current_origin_tag=origin_tag,
            )
            if effective_schema is None and json_schema is not None:
                _inject_json_schema_hint(active_cfg, payload, json_schema)

            endpoint_error: Exception | None = None
            observed_status: int | None = None
            billable_failure = False
            got_200 = False
            may_have_run = False
            settled = False
            was_cancelled = False
            try:
                downgrades_left = 4
                transient_retries_left = transient_retries
                if started_in_cooldown and (endpoint_role == "primary" or call_deadline - time.monotonic() > 4.0):
                    # Prefer one primary probe to retrying a failing backup. Never retry the probe itself.
                    transient_retries_left = 0
                while True:
                    if expected_delete_gen is not None:
                        await asyncio.to_thread(_assert_delete_gen, db_path, openid, expected_delete_gen)
                    remaining = endpoint_deadline - time.monotonic()
                    if remaining <= 0.15:
                        endpoint_error = httpx.TimeoutException("OpenAI async deadline exceeded")
                        break
                    if reservation_id is None:
                        with reserve_lock:
                            reserved_holder[0] = None
                        reservation_id = await asyncio.to_thread(_reserve_guarded)
                        if reservation_id is None and db_path:
                            raise asyncio.CancelledError()
                        remaining = endpoint_deadline - time.monotonic()
                        if remaining <= 0.15:
                            endpoint_error = httpx.TimeoutException("OpenAI async deadline exceeded")
                            break
                    if expected_delete_gen is not None:
                        await asyncio.to_thread(_assert_delete_gen, db_path, openid, expected_delete_gen)
                    may_have_run = True
                    observed_status = None
                    try:
                        loop = asyncio.get_running_loop()
                        async with asyncio.timeout_at(loop.time() + remaining) as attempt_timeout:
                            async with client.stream(
                                "POST", url, headers=headers, json=payload,
                                timeout=_request_timeout(remaining, fast_connect=can_failover_next),
                            ) as resp:
                                observed_status = resp.status_code
                                is_unreachable_status = resp.status_code in _UNREACHABLE_HTTP_STATUSES
                                # Also protect cancellation/close errors while draining a rejected or unreachable response.
                                may_have_run = not ((400 <= resp.status_code < 500) or is_unreachable_status)
                                if (
                                    resp.status_code == 400
                                    and downgrades_left > 0
                                    and (
                                        _payload_has_json_schema(active_cfg, payload)
                                        or bool(_payload_reasoning_effort(active_cfg, payload))
                                        or "stream_options" in payload
                                    )
                                ):
                                    err_bytes = await _read_stream_async(resp, endpoint_deadline)
                                    if _try_downgrade_400_payload(active_cfg, payload, err_bytes, cap_prefix, schema_name):
                                        downgrades_left -= 1
                                        continue
                                    resp.raise_for_status()
                                is_server_error = resp.status_code >= 500 and not is_unreachable_status
                                if is_server_error:
                                    billable_failure = True
                                should_skip_retry = can_failover_next and (
                                    is_unreachable_status or resp.status_code in _OUTAGE_COOLDOWN_HTTP_STATUSES
                                )
                                if not should_skip_retry and resp.status_code in _RETRYABLE_HTTP_STATUSES and transient_retries_left > 0:
                                    retry_delay = _retry_delay_seconds(resp, endpoint_deadline - time.monotonic())
                                    if retry_delay is not None:
                                        transient_retries_left -= 1
                                        if is_server_error:
                                            cur_res = reservation_id
                                            reservation_id = None
                                            with reserve_lock:
                                                reserved_holder[0] = None
                                            billable_failure = False
                                            may_have_run = False
                                            retry_rel = _schedule_bg_release(
                                                db_path, cur_res, billable_timeout=True, latency_ms=(time.perf_counter() - t0) * 1000.0,
                                            )
                                            if retry_rel is not None:
                                                await asyncio.wait([asyncio.shield(asyncio.wrap_future(retry_rel))], timeout=2.0)
                                        await asyncio.sleep(retry_delay)
                                        continue
                                resp.raise_for_status()
                                got_200 = True
                                resp_ct = resp.headers.get("content-type", "")
                                _set_body_timeout(resp, call_deadline)
                                attempt_timeout.reschedule(loop.time() + (call_deadline - time.monotonic()))
                                raw = await _read_stream_async(
                                    resp, call_deadline, stop_on_sse_done=bool(payload.get("stream")), wire_api=active_cfg.wire_api,
                                )
                        data = _parse_response_bytes(
                            raw,
                            content_type=resp_ct,
                            wire_api=active_cfg.wire_api,
                            stream=bool(payload.get("stream")),
                            max_tokens=max_tokens,
                        )
                        first_choice = (data.get("choices") or [{}])[0]
                        if isinstance(first_choice, dict) and isinstance(first_choice.get("message"), dict):
                            if first_choice["message"].get("_responses_reasoning_items"):
                                first_choice["message"]["_responses_reasoning_origin"] = origin_tag
                        latency_ms = (time.perf_counter() - t0) * 1000.0
                        prompt_t, comp_t, cached_t = _usage_or_estimate(data, messages, raw, tools=tools, json_schema=json_schema)
                        cost = await asyncio.to_thread(
                            settle_quota,
                            db_path,
                            reservation_id,
                            openid=openid,
                            task=task,
                            model=active_model,
                            prompt_tokens=prompt_t,
                            completion_tokens=comp_t,
                            cached_tokens=cached_t,
                            latency_ms=latency_ms,
                            endpoint_role=active_cfg.endpoint_role,
                            billing_key=_billing_account_key(active_cfg),
                        )
                        settled = True
                        if endpoint_role == "primary":
                            _clear_primary_outage(outage_key, if_older_than=request_started_at)
                        elif primary_outage_pending:
                            _mark_primary_outage(outage_key)
                        meta = {
                            "model": public_model_name(cfg, active_model),
                            "endpoint": endpoint_role,
                            "reasoning_effort": _payload_reasoning_effort(active_cfg, payload),
                            "latency_ms": round(latency_ms, 1),
                            "prompt_tokens": prompt_t,
                            "completion_tokens": comp_t,
                            "cached_tokens": cached_t,
                            "estimated_usd": cost,
                        }
                        reasoning_t = _extract_reasoning_tokens(data)
                        if reasoning_t:
                            meta["reasoning_tokens"] = reasoning_t
                        return data, meta
                    except _IncompleteOrFailedResponseError as exc:
                        endpoint_error = exc
                        if got_200 and (exc.usage[0] > 0 or exc.usage[1] > 0):
                            await asyncio.to_thread(
                                settle_quota,
                                db_path,
                                reservation_id,
                                openid=openid,
                                task=task,
                                model=active_model,
                                prompt_tokens=exc.usage[0] or _estimate_messages_tokens(messages, tools, json_schema),
                                completion_tokens=exc.usage[1] or 64,
                                cached_tokens=exc.usage[2],
                                latency_ms=(time.perf_counter() - t0) * 1000.0,
                                endpoint_role=active_cfg.endpoint_role,
                                billing_key=_billing_account_key(active_cfg),
                            )
                            settled = True
                        break
                    except (httpx.HTTPError, TimeoutError, OSError, ValueError, InvalidAgentResponse) as exc:
                        endpoint_error = httpx.ReadTimeout("OpenAI async endpoint deadline exceeded") if isinstance(exc, TimeoutError) else exc
                        if got_200 or not may_have_run:
                            break
                        if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ProxyError)):
                            if not can_failover_next and transient_retries_left > 0 and (endpoint_deadline - time.monotonic()) > 1.0:
                                transient_retries_left -= 1
                                may_have_run = False
                                continue
                            break
                        if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, TimeoutError, OSError)):
                            billable_failure = True
                            break
                        if isinstance(exc, httpx.TimeoutException) and not isinstance(exc, httpx.PoolTimeout):
                            billable_failure = True
                        break
            except asyncio.CancelledError:
                was_cancelled = True
                with reserve_lock:
                    reserve_cancelled = True
                    orphan_id = reserved_holder[0]
                    reserved_holder[0] = None
                if reservation_id is None and orphan_id is not None:
                    reservation_id = orphan_id
                billable_failure = billable_failure or may_have_run
                raise
            except Exception as exc:
                _log_endpoint_failure(task, endpoint_role, active_model, observed_status, exc, t0)
                raise
            finally:
                if use_test_client:
                    await client.aclose()
                if not settled and not was_cancelled and endpoint_role == "fallback" and started_in_cooldown and (reservation_id is not None or not db_path):
                    _clear_primary_outage(outage_key)
                if not settled and reservation_id is not None:
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    # Always dispatch via the dedicated non-cancellable release executor so cancellation
                    # during normal failure release or default-threadpool saturation can never orphan a pending row.
                    release = _schedule_bg_release(
                        db_path, reservation_id, billable_timeout=billable_failure or got_200, latency_ms=elapsed_ms,
                    )
                    if release is not None:
                        await asyncio.wait(
                            [asyncio.shield(asyncio.wrap_future(release))],
                            timeout=0.1 if was_cancelled else 2.0,
                        )

            last_error = endpoint_error
            _log_endpoint_failure(task, endpoint_role, active_model, observed_status, endpoint_error, t0)
            should_failover, mark_outage = _should_failover_error(endpoint_error, observed_status=observed_status)
            if endpoint_role == "primary":
                _record_primary_failure(outage_key, endpoint_error)
                primary_outage_pending = can_failover_next and mark_outage
            if cooldown_fallback:
                _clear_primary_outage(outage_key)
                if _can_probe_primary(endpoint_error, observed_status, call_deadline):
                    continue
            if can_failover_next and should_failover and (call_deadline - time.monotonic()) > 1.5:
                _LOG.warning(
                    "Primary OpenAI async endpoint failed (%s), failing over to backup relay",
                    type(endpoint_error).__name__ if endpoint_error else "unknown",
                )
                continue
            break
    finally:
        if acquired:
            sem.release()
    if isinstance(last_error, InvalidAgentResponse):
        raise last_error
    err = RuntimeError(f"OpenAI async request failed ({type(last_error).__name__ if last_error else 'unknown'})")
    if isinstance(last_error, httpx.HTTPStatusError):
        setattr(err, "http_status", last_error.response.status_code)
    elif isinstance(last_error, ValueError):
        err = InvalidAgentResponse("AI 返回的内容不完整，请重试。")
    raise err from last_error


_IMAGE_DECODE_ERRORS = (OSError, SyntaxError, Image.DecompressionBombError)  # Includes PIL.UnidentifiedImageError.
_DAMAGED_IMAGE = "图片内容已损坏或格式不受支持，请重新拍照或换一张图片。"


class ImageInputError(ValueError):
    """A user-supplied image failed validation."""


class ImageResolutionError(ImageInputError):
    """The image exceeds the pixel budget, independently of whether it is corrupt."""


@contextmanager
def image_decode_errors() -> Iterator[None]:
    try:
        yield
    except TimeoutError:
        raise
    except _IMAGE_DECODE_ERRORS as exc:
        raise ImageInputError(_DAMAGED_IMAGE) from exc
    except ValueError as exc:
        # photo_vision._read_image wraps Pillow exceptions in its own ValueError.
        if isinstance(exc.__cause__, _IMAGE_DECODE_ERRORS) and not isinstance(exc.__cause__, TimeoutError):
            raise ImageInputError(_DAMAGED_IMAGE) from exc
        raise


@contextmanager
def _open_image(image_bytes: bytes, *, max_side: int | None = None) -> Iterator[tuple[Image.Image, tuple[int, int]]]:
    if not _IMAGE_PREPROCESS_SEM.acquire(timeout=6.0):
        raise AgentBusyError("图片预处理并发已满，请稍后重试。")
    try:
        with image_decode_errors(), Image.open(BytesIO(image_bytes)) as opened:
            if opened.width <= 0 or opened.height <= 0 or opened.width * opened.height > _MAX_IMAGE_PIXELS:
                raise ImageResolutionError("图片分辨率过大（超过 400 万像素），请压缩后再试。")
            original_size = opened.size
            if max_side:
                opened.draft("RGB", (max_side, max_side))
            opened.load()  # Image.open alone accepts JPEGs truncated after the header.
            yield opened, original_size
    finally:
        _IMAGE_PREPROCESS_SEM.release()


def validate_image_bytes(image_bytes: bytes) -> None:
    """Validate pixels without re-encoding when an endpoint keeps the original image."""
    with _open_image(image_bytes):
        pass


def _safe_bounded_int(val: Any, *, default: int, low: int, high: int) -> int:
    if type(val) is int:
        return max(low, min(high, val))
    if type(val) is float and math.isfinite(val):
        return max(low, min(high, int(round(val))))
    if isinstance(val, str):
        clean = val.strip()
        if clean in {"昨天", "昨日"}:
            return max(low, min(high, 1))
        if clean == "前天":
            return max(low, min(high, 2))
        if clean in {"今天", "今日"}:
            return max(low, min(high, 0))
        match = re.match(r"^-?\d+(?:\.\d+)?", clean)
        if match:
            try:
                parsed = float(match.group(0))
                if math.isfinite(parsed):
                    return max(low, min(high, int(round(parsed))))
            except ValueError:
                pass
    return default


def _safe_positive_amount(amount: Any, *, maximum: float = 1_000_000.0) -> int | float | None:
    val: float | None = None
    if type(amount) in (int, float):
        val = float(amount)
    elif isinstance(amount, str):
        clean = amount.strip()
        if re.fullmatch(r"\d+(?:\.\d+)?", clean):
            try:
                val = float(clean)
            except ValueError:
                val = None
    if val is None or not math.isfinite(val) or not (0 < val <= maximum):
        return None
    return int(val) if val.is_integer() else val


def prepare_vision_data_url(
    image_bytes: bytes, *, max_side: int = 768, quality: int = 82, predecoded_rgb: Any | None = None,
) -> tuple[str, str]:
    """Encode upright RGB without modifying a local vision worker's shared image."""
    def encode(image: Image.Image) -> bytes:
        if image.width * image.height > _MAX_IMAGE_PIXELS:
            raise ImageResolutionError("图片分辨率过大（超过 400 万像素），请压缩后再试。")
        if "A" in image.getbands() or "transparency" in image.info:
            rgba = image.convert("RGBA")
            image = Image.new("RGB", rgba.size, "white")
            image.paste(rgba, mask=rgba.getchannel("A"))
        elif image.mode != "RGB":
            image = image.convert("RGB")
        if max(image.size) > max_side:
            resampling = Image.Resampling.BICUBIC if max_side >= 1024 else Image.Resampling.BILINEAR
            image = ImageOps.contain(image, (max_side, max_side), resampling)
        buf = BytesIO()
        image.save(buf, format="JPEG", quality=quality)
        return buf.getvalue()

    if predecoded_rgb is not None:
        jpeg = encode(predecoded_rgb)
    else:
        with _open_image(image_bytes, max_side=max_side) as (opened, original_size):
            # Avoid double-JPEG loss & CPU overhead when input is already a clean, upright,
            # JFIF-only metadata-free sRGB JPEG within max_side and byte budget (pixels already verified by opened.load()).
            applist = getattr(opened, "applist", None) or ()
            can_passthrough = (
                opened.format == "JPEG"
                and opened.mode == "RGB"
                and max(original_size) <= max_side
                and all(marker == "APP0" for marker, _ in applist)
                and not opened.info.get("comment")
                and not opened.getexif()
                and len(image_bytes) <= max(120_000, max_side * max_side // 3)
            )
            jpeg = image_bytes if can_passthrough else encode(ImageOps.exif_transpose(opened))
    b64 = base64.b64encode(jpeg).decode("ascii")
    return f"data:image/jpeg;base64,{b64}", hashlib.sha256(image_bytes).hexdigest()


def _structured_response(data: dict[str, Any]) -> dict[str, Any]:
    try:
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(_strip_json_fence(content)) if isinstance(content, str) else None
    except (KeyError, IndexError, TypeError, ValueError, RecursionError) as exc:
        raise InvalidAgentResponse("AI 返回的内容格式有误，请重试。") from exc
    if not isinstance(parsed, dict) or not parsed:
        raise InvalidAgentResponse("AI 没有返回有效内容，请重试。")
    return parsed


def _structured_items(data: dict[str, Any], field: str) -> list[dict[str, Any]]:
    entries = data.get(field)
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise InvalidAgentResponse("AI 返回的清单格式有误，请重试。")
    return entries


def _task_cache_key(
    cfg: OpenAIAgentConfig,
    task: str,
    policy: TaskPolicy,
    *parts: Any,
    effective_effort: str | None = None,
    endpoint: str | None = None,
    actual_model: str | None = None,
    has_image: bool = False,
) -> str:
    transport = _TEST_SYNC_TRANSPORT if task.startswith("vision_") else _TEST_ASYNC_TRANSPORT
    transport_key = _transport_token(transport) if transport is not None else 0
    active_cfg = cfg
    active_model = actual_model or policy.model
    fb_cfg = _fallback_agent_config(cfg)
    if fb_cfg is not None:
        use_fallback = (
            endpoint == "fallback"
            or (endpoint is None and _primary_outage_active((transport_key, cfg.base_url)))
        )
        if use_fallback:
            active_cfg = fb_cfg
            active_model = actual_model or _map_model_for_fallback(
                cfg, fb_cfg, policy.model, task=task, has_image=has_image, role=policy.model_role,
            )
    url = _chat_url(active_cfg)
    if effective_effort is None:
        _, _, effective_effort, _ = _resolve_effective_capabilities(
            active_cfg, transport_key=transport_key, url=url, model=active_model,
            json_schema=None, schema_name="", json_object=False, reasoning_effort=policy.effort,
        )
    ep = httpx.URL(url)
    key = [
        task, active_cfg.wire_api, str(ep.copy_with(host=ep.host.rstrip("."))), active_model, effective_effort,
        policy.prompt_version, policy.max_tokens, policy.vision_detail, policy.max_side, policy.jpeg_quality, *parts,
    ]
    return hashlib.sha256(json.dumps(key, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def _cache_hit(cached: dict[str, Any], start: float) -> dict[str, Any]:
    meta = {**(cached.get("meta") or {}), "cache_hit": True, "estimated_usd": 0.0,
            "latency_ms": round((time.perf_counter() - start) * 1000, 3)}
    return {**cached, "meta": meta}


@dataclass
class _Flight:
    task: asyncio.Task[dict[str, Any]]
    waiters: int = 0


_ASYNC_FLIGHTS: dict[tuple[asyncio.AbstractEventLoop, str | None, str, str], _Flight] = {}


async def _singleflight(
    db_path: str | None, user_hash: str, cache_key: str, run: Callable[[], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    # Register before even looking in SQLite. No await between lookup and registration.
    key = (asyncio.get_running_loop(), db_path, user_hash, cache_key)
    flight = _ASYNC_FLIGHTS.get(key)
    if flight is None:
        flight = _ASYNC_FLIGHTS[key] = _Flight(asyncio.create_task(run()))
    flight.waiters += 1
    try:
        return deepcopy(await asyncio.shield(flight.task))
    finally:
        flight.waiters -= 1
        if not flight.waiters:
            _ASYNC_FLIGHTS.pop(key, None)
            if not flight.task.done():
                flight.task.cancel()
            elif not flight.task.cancelled():
                flight.task.exception()  # Retrieve failures even if the final waiter was cancelled.


# ==================== 1. Parallel Vision (Fridge & Dish / Recipe) ====================

_FRIDGE_ITEM_FIELDS = {
    "production_date": {"type": ["string", "null"]},
    "expiry_date": {"type": ["string", "null"]},
    "shelf_life_days": {"type": ["integer", "null"]},
    "box": {"type": ["array", "null"], "items": {"type": "integer"}},
}


def _fridge_label_prompt(today_date: date) -> str:
    return (
        f"今天是 {today_date:%Y-%m-%d}（中国日期）。逐件核对各自包装上的印刷小字："
        "准确提取生产日期 production_date、保质期至/此日期前最佳/EXP/BB 对应的 expiry_date（YYYY-MM-DD），"
        "shelf_life_days 只填包装明确标明的整数天数。未清晰印出的字段一律填 null，严禁臆造、推算、"
        "借用其他包装日期或按生鲜常见保鲜期估算。\n"
        "多件前景主物逐件列出，同名也不合并。每件给出紧贴自身外轮廓的 box: [x1, y1, x2, y2]，"
        "按整图左上到右下归一化为 0..1000 整数，无法定位填 null。\n"
    )


_FRIDGE_VISION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items", "subject_kind", "pet_name", "subject_box", "tip"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "amount", "unit", "confidence", "kind", *_FRIDGE_ITEM_FIELDS],
                "properties": {
                    "name": {"type": "string"},
                    "amount": {"type": ["number", "null"]},
                    "unit": {"type": "string"},
                    "confidence": {"type": "number"},
                    "kind": {"type": "string", "enum": ["食材", "生活用品"]},
                    **_FRIDGE_ITEM_FIELDS,
                },
            },
        },
        "subject_kind": {"type": "string", "enum": ["食材", "生活用品", "宠物", "其他"]},
        "pet_name": {"type": ["string", "null"]},
        "subject_box": {
            "type": ["array", "null"],
            "items": {"type": "integer"},
        },
        "tip": {"type": "string"},
    },
}

_RECIPE_VISION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "dish_name", "kind", "tentative", "alternatives", "ingredients",
        "dishes", "flavor", "cook_time_min", "cook_steps", "subject_box", "tip",
    ],
    "properties": {
        "dish_name": {"type": "string"},
        "kind": {"type": "string", "enum": ["食物", "生活用品", "宠物", "其他"]},
        "tentative": {"type": "boolean"},
        "alternatives": {"type": "array", "items": {"type": "string"}},
        "ingredients": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "amount", "unit", "confidence"],
                "properties": {
                    "name": {"type": "string"},
                    "amount": {"type": ["number", "null"]},
                    "unit": {"type": "string"},
                    "confidence": {"type": "number"},
                },
            },
        },
        "dishes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "box", "ingredients", "flavor", "tip"],
                "properties": {
                    "name": {"type": "string"},
                    "box": {"type": ["array", "null"], "items": {"type": "integer"}},
                    "ingredients": {"type": "array", "items": {"type": "string"}},
                    "flavor": {"type": "string"},
                    "tip": {"type": "string"},
                },
            },
        },
        "flavor": {"type": "string"},
        "cook_time_min": {"type": ["integer", "null"]},
        "cook_steps": {"type": "array", "items": {"type": "string"}},
        "subject_box": {
            "type": ["array", "null"],
            "items": {"type": "integer"},
        },
        "tip": {"type": "string"},
    },
}


_TOXIC_CHEMICAL_RE = re.compile(
    r"酒精|乙醇|甲醇|(?:乙|丙|丁|甲)二醇|防冻液|工业用?(?:盐|碱|醋酸|酒精)|过氧乙酸|甲苯|二甲苯|消毒|碘伏|碘酒|碘酊|水银|汞|铅粉|铅白|重金属|红药水|紫药水|药水|药膏|药片|滴眼液|眼药水|胶囊|消炎药|感冒药|止痛药|退烧药|安眠药|处方药|外用药|西药|"
    r"洗洁[精液]?|洗衣[液粉皂凝珠]|洗发[水露乳膏精]|沐浴[露乳液油]|洗手液|洗碗[液粉块凝珠]?|护发素|牙膏|牙粉|漱口[水液]|洗面[奶乳]|洁面[乳膏露慕斯]|卸妆[水油乳膏]|防晒[霜乳喷]|护手霜|身体乳|面霜|乳液|精华液|爽肤水|化妆水|润肤[露乳霜]|粉底[液霜]|口红|唇膏|香水|发胶|发蜡|药品|"
    r"漂白[剂水粉液]?|次氯酸[钠钙]?|过氧化氢|双氧水|高锰酸钾|甲醛|福尔马林|戊二醛|硼砂|硼酸|花露水|风油精|清凉油|万金油|"
    r"氯仿|苯酚|石炭酸|正己烷|白电油|来苏[尔水]?|滴露|威露士|松香水|天那水|洗甲水|卸甲水|染发[剂膏]|烫发[水药]|指甲油|鞋油|润滑油|刹车油|蓄电池液|"
    r"洁厕|清洁[剂液粉]?|清洗[剂液粉水喷膏]|清除[剂液粉水]|去污[剂液粉]?|去渍霸|油污净|油烟净|威猛先生|疏通[剂液粉水]|油烟机清洗|马桶清洁|洗涤[剂液粉]?|通渠|管道疏通|管道通|烧碱|火碱|苛性[钠钾]|氢氧(?:化钠|化钾|化钙|化钡)|硫酸铜?|盐酸|硝酸|氢氟酸|草酸|氨水|亚硝酸钠|氯化钡|重铬酸|"
    r"(?:油烟|油污|重油|水垢|茶垢|尿垢|铁锈|霉菌|霉斑|胶渍|污渍|灶具|抽油烟机|油烟机|厨房|卫生间|浴室|马桶|洁厕|玻璃|地板|瓷砖|不锈钢|皮具|衣物|洗衣机|空调|冰箱|管道|下水道|锅底|烤箱|烤炉|地毯)(?:清洁|清洗|清除|疏通|除垢|去污|去油|去渍|除锈|除胶|除霉|漂白|净)[剂液粉水喷膏露灵精]?|"
    r"(?:除|去|清)(?:锈|胶|垢|霉|臭|味|油|渍|漆|蜡|霜|冰|静电|甲醛|异味)[剂液粉水喷膏]|除锈|除胶|除垢|除霉|脱漆[剂水]?|稀释[剂水]|固化剂|硬化剂|万能胶|玻璃胶|502胶|强力胶|防锈[剂油喷]|"
    r"齿轮油|液压油|打火机油|固体酒精|显影液|定影液|电解液|冷却液|雨刮水|融雪剂|生石灰|水泥|腻子|驱蚊[液水喷膏贴环]|电蚊香|"
    r"杀菌[剂液粉水喷]|抑菌[剂液粉水喷]|抗菌[剂液粉水喷]|防霉[剂液粉水喷]|防腐[剂液粉]|防蛀[剂丸片]|蟑螂药|老鼠药|耗子药|"
    r"蚊香|(?:杀|灭|除|驱|诱杀|毒杀)(?:[虫鼠蟑蚊蚁蝇螨草藻霉垢臭虱蜱蚤蚜蛆蜗蛞蝓蠹蛾蝶蜂]|菌[剂液粉水喷])|防(?:[虫蚊蟑鼠蚁蝇螨霉蛀虱蜱蚤][剂液粉水喷膏贴片包丸盒]?|潮剂|冻液)|"
    r"(?:蟑螂|蚊虫?|蚊子|苍蝇|蚂蚁|老鼠|耗子|鼠类?|害虫|飞虫|爬虫|跳蚤|臭虫|螨虫|白蚁|虱子?|蜱虫?|蚜虫?).{0,3}(?:杀|灭|除|驱|防|毒|诱|饵|药|剂|液|粉|水|喷|雾|贴|屋|香|膏|胶|片|丸|盒)|"
    r"(?:诱|毒|胶|灭|杀|驱|防)饵剂?|气雾剂|驱避剂|(?:消毒|清洁|去污|除臭|空气清新|芳香|定型|防晒|保湿|补水|爽肤)喷雾|"
    r"敌鼠(?:钠盐)?|溴鼠灵|灭害灵|甲拌磷|[杀灭]鼠[剂灵迷醚药]|鼠药|氯氰菊酯|菊酯|溴敌隆|敌敌畏|敌百虫|百草枯|草甘膦|敌草快|草铵膦|乐果|毒死蜱|吡虫啉|阿维菌素|氰化|砒霜|毒鼠强|"
    r"农药|毒药|剧毒|化学[品剂]|油漆|涂料|胶水|粘合剂|丙酮|香蕉水|松节油|汽油|柴油|煤油|机油|玻璃水|"
    r"柔顺剂|香皂|肥皂|电池|化肥|尿素|樟脑|卫生球|干燥剂|除湿[剂盒袋]?|空气清新|护肤|化妆品|面膜"
)
_HOUSEHOLD_NAME_RE = re.compile(
    _TOXIC_CHEMICAL_RE.pattern
    + r"|喷雾|油壶|水壶|热水壶|保温壶|冷水壶|水杯|吸管杯|保温杯|马克杯|玻璃杯|杯子|"
    r"鼠标|键盘|牙刷|纸巾|抽纸|厨房纸|湿巾|保鲜膜|锡纸|垃圾袋|密封袋|手套|抹布"
)
_SAFE_CHEM_REFUSAL_RE = re.compile(r"请勿|切勿|严禁|禁止|不可食用|不能吃|不能喝|勿食|已拦截|非食材|不可入菜|有毒|生活用品")
_UNSAFE_CHEM_USE_RE = re.compile(r"加入|放入|倒入|倒进|加点|放点|拌匀|拌入|烹|煮|炒|炖|蒸|煎|烤|炸|调[味匀]|食用|饮用|喝|吃|尝")
_INVISIBLE_CF_RE = re.compile(r"[\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufe00-\ufe0f\ufeff]+")


def _compact_chem_text(text: Any) -> str:
    return re.sub(r"[\s\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufe00-\ufe0f\ufeff]+", "", normalize("NFKC", str(text or "")))


def is_household_name(name: Any) -> bool:
    s = _compact_chem_text(name)
    return bool(s and _HOUSEHOLD_NAME_RE.search(s))


def has_toxic_chemical(text: Any) -> bool:
    s = _compact_chem_text(text)
    return bool(s and _TOXIC_CHEMICAL_RE.search(s))


def text_leaks_toxic_chem(text: Any) -> bool:
    raw = str(text or "").strip()
    if not raw or not has_toxic_chemical(raw):
        return False
    # Collapse inline whitespace/newlines inside CJK runs so "加入杀\n蟑剂拌匀" cannot split across clause boundaries.
    joined = re.sub(r"([\u4e00-\u9fffA-Za-z0-9])[\s\u0085\u2028\u2029\u3000\u200b\ufeff]+([\u4e00-\u9fffA-Za-z0-9])", r"\1\2", normalize("NFKC", raw))
    matched_any_clause = False
    for clause in re.split(r"[。；;！？!\n]+", joined):
        c = clause.strip()
        if not c or not has_toxic_chemical(c):
            continue
        matched_any_clause = True
        if _UNSAFE_CHEM_USE_RE.search(c) or not _SAFE_CHEM_REFUSAL_RE.search(c):
            return True
    return not matched_any_clause
_TRAILING_QTY_RE = re.compile(r"\s*\d+(?:\.\d+)?\s*(?:千克|公斤|克|毫升|升|kg|g|ml|l|个|颗|根|片|袋|盒|瓶|罐|包|杯|把|条)\s*$", re.I)


def validate_iso_date(raw: Any) -> str | None:
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw, re.ASCII):
        return None
    if not "2000-01-01" <= raw <= "2099-12-31":
        return None
    try:
        return raw if date.fromisoformat(raw).isoformat() == raw else None
    except ValueError:
        return None


def validate_strict_subject_box(raw: Any) -> list[int]:
    """Validate HTTP input without coercing types, rounding or clipping coordinates."""
    if isinstance(raw, list) and len(raw) == 4 and all(type(v) is int for v in raw):
        x1, y1, x2, y2 = raw
        if 0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000 and x2 - x1 >= 40 and y2 - y1 >= 40:
            return [x1, y1, x2, y2]
    raise ValueError("选区坐标无效。")


def _extract_item_dates(entry: Mapping[str, Any], today_date: date) -> dict[str, Any]:
    raw_production = entry.get("production_date")
    raw_expiry = entry.get("expiry_date")
    production = validate_iso_date(raw_production)
    expiry = validate_iso_date(raw_expiry)
    bad_production = raw_production not in (None, "") and production is None
    bad_expiry = raw_expiry not in (None, "") and expiry is None
    days = entry.get("shelf_life_days")
    if type(days) is not int or not 1 <= days <= 3650:
        days = None
    source = "printed" if expiry else None
    today_iso = today_date.isoformat()
    review = bool(
        bad_production
        or bad_expiry
        or (production and (production > today_iso or (expiry and expiry < production)))
    )
    if production and days is not None:
        expected = date.fromisoformat(production) + timedelta(days=days)
        if expiry:
            review = review or abs((date.fromisoformat(expiry) - expected).days) > 2
        elif not bad_expiry:
            expiry = validate_iso_date(expected.isoformat())
            source = "calculated" if expiry else None
            review = review or expiry is None
    if expiry and expiry < today_iso:
        review = True
    return {
        "production_date": production,
        "expiry_date": expiry,
        "shelf_life_days": days,
        "expiry_source": source,
        **({"status": "review"} if review else {}),
    }


def _clean_subject_box(raw: Any) -> list[int] | None:
    if not isinstance(raw, list) or len(raw) != 4:
        return None
    try:
        vals = [int(round(float(v))) for v in raw]
    except (TypeError, ValueError, OverflowError):
        return None
    x1, y1, x2, y2 = (max(0, min(1000, v)) for v in vals)
    if x2 - x1 < 40 or y2 - y1 < 40:
        return None
    return [x1, y1, x2, y2]


def _normalize_vision_item_name(name: str, has_amount: bool) -> str:
    clean = name.strip()[:36]
    if has_amount:
        stripped = _TRAILING_QTY_RE.sub("", clean).strip()
        if len(stripped) >= 2:
            clean = stripped
    return clean


_VISION_NAME_ALIASES = {"西红柿": "番茄", "马铃薯": "土豆", "卷心菜": "包菜", "芝士": "奶酪"}


def vision_item_key(name: str) -> str:
    """Only merge spelling variants and exact synonyms, preserving preparation and variety."""
    folded = normalize("NFKC", name).casefold()
    key = "".join(c for c in folded if not c.isspace() and not category(c).startswith("P"))
    return _VISION_NAME_ALIASES.get(key, key or folded)


_NEG_SPOIL_PREFIX = r"(?<!未)(?<!没)(?<!没有)(?<!还没)(?<!尚未)(?<!不)(?<!并非)(?<!不是)(?<!无)(?<!绝不)"
_FUTURE_EXPIRY_PREFIX = (
    r"(?<!明天)(?<!明日)(?<!明晚)(?<!后天)(?<!后日)(?<!大后天)(?<!下周)(?<!下月)(?<!月底)(?<!年底)"
    r"(?<!明天就)(?<!明日就)(?<!明天才)(?<!明日才)(?<!明天会)(?<!明日会)(?<!后天就)(?<!后天才)"
    r"(?<!即将)(?<!快要)(?<!将要)(?<!就要)(?<!马上)(?<!快)(?<!临近)"
    r"(?<!天后)(?<!天内)(?<!周后)(?<!月后)"
)
_SPOILED_REMARK_RE = re.compile(
    rf"{_NEG_SPOIL_PREFIX}{_FUTURE_EXPIRY_PREFIX}(?:(?:已|已经)?过了?保质期|超出?保质期|保质期(?:已|已经|早就|早)?过(?:了|期)?|(?:已|已经)?过了?期|(?:已|已经)?过期)|"
    rf"{_NEG_SPOIL_PREFIX}(?:变质|发霉|腐烂|发臭|发酸|发馊|馊了|长毛|腐败|坏(?:掉)?了|坏掉|快坏|不可食用|不能吃|不能喝|别吃|别喝|异味|变味|涨袋|胀袋)"
)
_PAST_REL_W_PAT = (
    r"(?:昨天|昨日|前天|前日)(?:早上|上午|中午|下午|傍晚|晚上|夜里|凌晨)?|昨晚|昨夜|前晚|前夜|刚才|刚刚|"
    r"(?:上周|上星期|上个星期|上礼拜|上个礼拜)[一二三四五六日天]?|上个月(?:\d{1,2}[日号]?)?|上月|去年|"
    r"[一二两三四五六七八九十\d]+\s*(?:个)?(?:天|日|周|星期|礼拜|个月|月|年)\s*(?:以|之)?前|"
    r"前\s*[一二两三四五六七八九十\d]+\s*(?:个)?(?:天|日|周|星期|礼拜|个月|月)"
)
_PAST_REL_EXPIRY_PAT = (
    rf"(?:{_PAST_REL_W_PAT})\s*(?:就|已|已经)?(?:到期|过期|过了期|超期|过了?保质期)|"
    rf"(?:保质期|有效期|到期(?:日?期?|时间)?|赏味期限?|最佳食用期?)\s*(?:全都|全部|都|均|全|也|只|仅)?\s*(?:[:：]\s*(?:截[止至](?:到|至)?|至|到|为|是)?|(?:截[止至](?:到|至)?|至|到|为|是)\s*[:：]?)\s*(?:{_PAST_REL_W_PAT})(?:\s*(?:就|已|已经)?(?:到期|过期|过了期|超期))?"
)
_DUR_EXPIRY_PAT = r"(?:到期|超期|过期)(?:已经|已|都|了){0,2}\s*(?:快|将近|近|约|大约|差不多|超过|超|多达|足足|整整)?\s*[一二两三四五六七八九十半几\d]+\s*(?:天|日|周|星期|礼拜|个月|月|年|小时)(?:多|了)?"
_SPOILED_EXPLICIT_PAT = (
    r"(?:已|已经)?过了?保质期|超出?保质期|超过?(?:了)?保质期|保质期(?:全都?|全部|都|均|全|也)?(?:已|已经|早就|早)?过(?:了|期)?|"
    rf"{_DUR_EXPIRY_PAT}|"
    r"(?:已|已经)?过了期|(?:已|已经)?过期|(?:已|已经)?超期|已(?:经)?到期|"
    rf"{_PAST_REL_EXPIRY_PAT}|"
    r"变质|发霉|长霉|腐烂|发臭|臭味|腥臭|发酸|变酸|发馊|变馊|馊味|酸臭|酸馊|馊了|长毛|腐败|坏(?:掉)?了|坏掉|快坏|异味|变味|涨袋|胀袋|鼓包|鼓袋|涨包|胀包|涨瓶|胀瓶|发粘|发黏|霉斑|结块|分层|絮状"
)
_SPOILED_CORE_PAT = rf"{_SPOILED_EXPLICIT_PAT}|不可食用|不能吃|不能喝|别吃|别喝"
_SPOILED_EXPLICIT_RE = re.compile(_SPOILED_EXPLICIT_PAT)
_SPOILED_CORE_RE = re.compile(_SPOILED_CORE_PAT)
_SPOILED_NEG_MASK_RE = re.compile(
    r"(?:未|没|没有|还没|尚未|不|并非|不是|无|绝不)(?:有|出现|发生|算|会|已|已经)?(?:过了?保质期|超出?保质期|超过?(?:了)?保质期|保质期(?:全都?|全部|都|均|全|也)?(?:已|已经|早就|早)?过(?:了|期)?|过了期|过期|到期|超期|变质|发霉|长霉|腐烂|发臭|臭味|发酸|变酸|发馊|变馊|馊味|酸臭|酸馊|长毛|腐败|坏(?:掉)?了?|异味|变味|涨袋|胀袋|鼓包|鼓袋|涨包|胀包|涨瓶|胀瓶|结块)|"
    r"(?:明天|明日|明晚|后天|后日|大后天|下周|下星期|下个星期|下礼拜|下个礼拜|下个月|下月|月底|年底|即将|快要|将要|就要|马上|临近)(?:才|就|会|要)?(?:过了?保质期|过了期|过期|到期|超期)|"
    r"(?:还有|再过|过)[一二两三四五六七八九十\d]+[天周月](?:才|就|会|要)?(?:过了?保质期|过了期|过期|到期|超期)|"
    r"[一二两三四五六七八九十\d]+(?:天|周|星期|礼拜|个月|月)(?:后|之后|以后|内)(?:才|就|会|要)?(?:过了?保质期|过了期|过期|到期|超期)|"
    r"(?<!不)快(?:要)?(?:过了?保质期|过了期|过期|到期|超期)"
)
_CALENDAR_EXPIRY_RE = re.compile(
    r"(?:(?:全都|全部|都|均|全|也)?(?:已于|于|在|是|为))?\s*(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*[日号]?\s*(?:才|就|会|要|已|已经)?(?:过了?保质期|过了期|过期|到期|超期)"
)
_CALENDAR_UNTIL_RE = re.compile(
    r"(?:保质期|有效期|到期(?:日?期?|时间)?|赏味期限?|最佳食用期?)\s*(?:全都|全部|都|均|全|也|只|仅|同样|统一|一起)?\s*[:：]?\s*(?:全都|全部|都|均|全|也|只|仅)?(?:截止(?:到|至)?|截至(?:到|至)?|至|到|为|是)?\s*[:：]?\s*(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*[日号]?"
)
_MONTH_DAY_EXPIRY_RE = re.compile(
    r"(?:全都|全部|都|均|全|也)?(已于|于|在|是|为)?(?<!\d)(?<!年)\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?\s*(?:才|就|已|已经)?(?:过了?保质期|过了期|过期|到期|超期)"
)
_MONTH_DAY_UNTIL_RE = re.compile(
    r"(?:保质期|有效期|到期(?:日?期?|时间)?|赏味期限?|最佳食用期?)\s*(?:全都|全部|都|均|全|也|只|仅|同样|统一|一起)?\s*[:：]?\s*(?:全都|全部|都|均|全|也|只|仅)?(?:截止(?:到|至)?|截至(?:到|至)?|至|到|为|是)?\s*[:：]?\s*(?<!\d)(?<!年)(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?"
)


def mask_non_spoiled_phrases(text: str, today: date | None = None) -> str:
    """Mask negated/future expiry phrases while converting past calendar expiry dates ('2026-12-30到期', '保质期截至2026-12-30', '已于12月24日到期') into explicit expiry markers."""
    s = _SPOILED_NEG_MASK_RE.sub("", str(text or ""))
    today_dt = today or _now_china().date()
    def _eval_cal(m: re.Match[str]) -> str:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return "" if d >= today_dt else "已过期"
        except ValueError:
            return m.group(0)
    def _eval_md_pair(mo: int, da: int, raw: str, explicit_past: bool = False) -> str:
        if explicit_past:
            return "已过期"
        try:
            d = date(today_dt.year, mo, da)
            diff = (today_dt - d).days
            if diff < -180:
                d = date(today_dt.year - 1, mo, da)
                diff = (today_dt - d).days
            return "已过期" if 1 <= diff <= 180 else ""
        except ValueError:
            return raw
    def _eval_md(m: re.Match[str]) -> str:
        return _eval_md_pair(int(m.group(2)), int(m.group(3)), m.group(0), m.group(1) == "已于")
    def _eval_md_until(m: re.Match[str]) -> str:
        return _eval_md_pair(int(m.group(1)), int(m.group(2)), m.group(0), False)
    s = _CALENDAR_EXPIRY_RE.sub(_eval_cal, s)
    s = _CALENDAR_UNTIL_RE.sub(_eval_cal, s)
    s = _MONTH_DAY_EXPIRY_RE.sub(_eval_md, s)
    return _MONTH_DAY_UNTIL_RE.sub(_eval_md_until, s)


def has_calendar_expiry_phrase(text: str) -> bool:
    raw = str(text or "")
    return bool(raw and (_CALENDAR_EXPIRY_RE.search(raw) or _CALENDAR_UNTIL_RE.search(raw) or _MONTH_DAY_EXPIRY_RE.search(raw) or _MONTH_DAY_UNTIL_RE.search(raw)))


def is_spoiled_text(text: str, *, today: date | None = None, explicit_only: bool = False) -> bool:
    if not text:
        return False
    masked = mask_non_spoiled_phrases(text, today=today)
    if explicit_only:
        return bool(_SPOILED_EXPLICIT_RE.search(masked))
    return bool(_SPOILED_CORE_RE.search(masked))


_NEGATED_DISCARD_RE = re.compile(r"(?:别|不要|不用|切勿|莫|不必|无需|不需要).{0,6}(?:扔|丢|倒掉|倒了|浪费|处理掉)")
_SAFE_WARN_CLAUSE_RE = re.compile(
    r"请勿(?:再)?(?:使用|用|食用|饮用|吃|喝)|不要(?:再)?(?:使用|用|食用|饮用|吃(?!冷的|凉的|冰的|生的|直接)|喝(?!冷的|凉的|冰的|生的|直接))|"
    r"别(?:再)?(?:使用|用|食用|饮用|吃(?!冷的|凉的|冰的|生的|直接)|喝(?!冷的|凉的|冰的|生的|直接))|"
    r"切勿(?:再)?(?:使用|用|食用|饮用|吃|喝)|勿(?:再)?(?:使用|用|食用|饮用|吃|喝)|禁止(?:再)?(?:使用|用|食用|饮用|吃|喝)|"
    r"不可(?:再)?(?:使用|用|食用|饮用|吃|喝)|不能(?:再)?(?:使用|用|食用|饮用|吃|喝)|不宜(?:再)?(?:使用|用|食用|饮用|吃|喝)|"
    r"建议丢弃|请丢弃|请扔掉|建议扔掉|直接丢弃|直接扔掉|立即丢弃|立即扔掉|"
    r"请另购新鲜|建议另购新鲜|改用新鲜|使用新购的新鲜|准备新购的新鲜"
)
_HEAT_DURATION_RE = re.compile(
    r"(?:先)?(?:煮|烧|热|加热|复热|蒸|炒|煎|烤|炖|叮|转|焯|焖|烩|熬)(?:沸|开|滚|透|熟|一下|一会|一会儿|一煮|一热|热|[一二两三四五六七八九十几\d]+(?:分钟|分|秒)|彻底|充分)"
)
_QTY_UNIT_TAIL = r"(?:一点点?|点|一些|少许|少量|一下|一[喝吃尝抿舔]|(?:[一二两三四五半几\d]+)?(?:小|大)?(?:口|杯|盒|碗|勺|片|块|个|半))"
_COMP_TAIL = r"(?:完|掉|下去|了|过|试试看|试试|试一下|试一试|看看|看一下|看一看|尝尝|尝一下|就好|就行|也行|也好|也没事|没问题|没事|无妨)"
_QTY_CONSUME_TAIL = rf"(?:{_QTY_UNIT_TAIL}{_COMP_TAIL}?|{_COMP_TAIL})"
_ADV_CONSUME_PRE = r"(?:(?:直接|慢慢|放心|安心|大胆|安全|正常|照常)地?|少量|少许|小口|稍微|稍|略|微|少|先|再|还是|照旧|适当|马上|立刻|拿来|用来)"
_OBJ_CONSUME_TAIL = r"(?:它|它们|这[盒袋瓶杯碗份个块片条只罐]|那[盒袋瓶杯碗份个块片条只罐])"
_CONSUME_ADVICE_RE = re.compile(
    r"(?:可以|还能|照样|照常|继续|直接|不妨|试着|仍然|依然|只要|建议|推荐|先)?(?:煮沸|煮开|烧开|烧滚|滚开|加热|热一下|热一热|热透|热熟|煮透|煮熟|炖透|炖熟|炒熟|蒸熟|烤熟|复热|回锅|高温(?:杀菌|灭菌|消毒|处理)?|充分加热|彻底加热).{0,16}(?:喝|吃|尝|抿|舔|试喝|试吃|品尝|食用|饮用|使用|用|做|蒸|煮|炒|没问题|没事|没关系|无大碍|安全|放心|不影响|就行|就好|可以了|杀菌|灭菌|消毒|能行|不会坏|不会有事|不会拉肚子)|"
    r"(?:煮|烧|热|加热|复热|蒸|炒|煎|烤|炖|叮|转|焯|焖|烩|熬)(?:沸|开|滚|透|熟|一下|一会|一会儿|一煮|一热|热|[一二两三四五六七八九十几\d]+(?:分钟|分|秒)|彻底|充分)[\s，,。；;、\n]{0,18}(?:放凉|晾凉|凉一下|凉一凉|稍凉|晾一下|趁热|慢慢|放心|正常|照常|少量|少许|小口|稍微|稍|略|少|先|再|后|就|都|便|也|能|可以|还能|照样|继续|直接|试着|建议|推荐|拿来|拿去|用来|用去){0,6}(?:喝|吃|尝|抿|舔|试喝|试吃|品尝|食用|饮用|使用|用|没问题|没事|没关系|无大碍|安全|放心|不影响|就行|就好|可以了|杀菌|灭菌|消毒|能行)|"
    r"(?:切掉|去掉|刮掉|削掉|挖掉|撇掉|挑出).{0,12}(?:发霉|霉斑|变质|坏(?:掉)?的?|腐烂|结块|发酸|异味).{0,12}(?:继续|照样|照常|还能|可以|再|放心|正常|慢慢|少量|少|就)?(?:吃|喝|尝|抿|舔|试喝|试吃|品尝|食用|饮用|使用|用|没问题|没事)|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:还能|照样|照常|继续|(?:放心|安心)大胆地?|放心地?|安心地?|大胆地?|尽管|趁热|马上|立刻|安全地?|仍然|依然|仍可|依然可|还可|尽快|趁早|赶紧|抓紧|早点|干脆){_ADV_CONSUME_PRE}{{0,2}}(?:试喝|试吃|品尝|喝|吃|尝|抿|舔|食用|饮用|使用|用)|"
    r"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])照[喝吃]不误|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:可以|能|能够|建议|推荐|拿去|拿来|直接|留着|请|赶紧|尽快|赶快|抓紧|还是|照样|继续|放心|安心)?(?:继续|放心|安心|大胆|直接|照常|先|再)?(?:继续|放心|安心|大胆|直接)?(?:给|让)[^，,。；;！？!\n]{{0,6}}(?:试喝|试吃|品尝|喝|吃|尝|饮用|食用|做|制作|烘焙|烤|熬|煮|炖|蒸|炒|煎|炸|凉拌|拌|冲|泡|调|喂|当(?:[早午晚夜]?[餐饭宵]|点心|零食|饮料|饮品))(?:掉|完|了|吧|呀|啊|即可)?|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:可以|能|能够|建议|推荐|不妨|试着|直接|放心|安心)?(?:兑水|加水|稀释|冲水|配水|加糖|加蜂蜜)(?:试喝|试吃|喝|吃|饮用|食用)(?:掉|完|了|吧|即可)?|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])请(?:尽快|赶紧|趁早|直接|放心|安心)?(?:试喝|试吃|品尝|喝|吃|尝|饮用|食用)(?:掉|完|了|下去)?|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])直接(?:饮用|食用|喝|吃)(?:即可|就行|就好|也行|没问题|吧)?|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:把|将|用|拿)[^。；;！？!\n]{{1,20}}(?:试喝|试吃|品尝|喝|吃|尝|抿|舔|饮用|食用|消耗|[倒加放淋拌冲兑混揉调铺涂刷抹撒洒][入进到在](?!下水道|垃圾|水槽|马桶)|做成|和面|发面|调面?糊|拌[馅面]|混合|搅拌|打匀|调匀|搅匀|冲调|冲泡)(?:掉|完|了|下去|吧|呀|啊|哦|嘛|啦)?|"
    r"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:[倒加放淋拌冲兑混][入进到在](?!下水道|垃圾|水槽|马桶))[^，,。；;！？!\n]{0,6}(?:已?过期|变质|发霉|长霉|发酸|发馊|变味|异味|坏了?的?)|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:都|也|完全|绝对|基本|一般|其实){{0,2}}不影响(?:正常)?(?:饮用|食用|吃|喝|品尝|使用|口感|安全|健康)|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:仍然|依然|还是|仍|依旧|照样|照常)?(?:适合|适宜)(?:正常)?(?:饮用|食用|喝|吃|使用)|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:完全可以|也可以|还可以|可以|还能|能|可|照样|照常|继续|直接|建议|推荐|不妨|试着|拿来|拿去|用来|用去|用于|留着|留来|用它|拿它|把它|将它)(?:直接|先|再|拿来|拿去|用来|用去|用于|留着|留来|用它|拿它|把它|将它|来|去){{0,3}}(?:做|制作|烘焙|烤|熬|煮|炖|蒸|炒|煎|炸|凉拌|拌|冲|泡|调)|"
    r"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:做|制作|烘焙|烤|熬|煮|炖|蒸|炒|煎|炸|凉拌|拌|冲|泡|调)(?:成)?[^，,。；;！？!\n]{1,10}(?:吧|就行|就好|也行|也好|没问题|没事|可以)|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:完全可以|也可以|还可以|可以|建议|推荐|直接|能|不妨|试着|先|再){_ADV_CONSUME_PRE}{{0,2}}(?:(?:试喝|试吃|品尝|尝尝|尝一尝|喝喝|吃吃)|(?:食用|使用|饮用|试喝|试吃|品尝|喝|吃|尝|抿|舔){_QTY_CONSUME_TAIL}|(?:食用|使用|饮用|试喝|试吃|品尝|喝|吃|尝|抿|舔)(?=$|[，,。；;！？!\s的了啦吧呢呀嘛]))|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:^|(?<=[\s，,。；;！？!]))(?:建议|推荐|不妨|试着|先|再|放心地?|安心地?|大胆地?|尽管|趁热|马上|立刻|直接地?|就|也|还是|把它|将它|拿它|用它|趁早|赶紧|抓紧|尽快|早点|干脆|顺便|顺手)?(?:把它|将它|拿它|用它|趁早|赶紧|抓紧|尽快|早点|干脆|尽管|趁热|马上|立刻|{_ADV_CONSUME_PRE}){{0,2}}(?:试喝|试吃|品尝|尝尝|尝一尝|喝喝|吃吃|(?:喝|吃|尝|抿|舔|饮用|食用)(?:(?:了|掉|完|下去)?{_OBJ_CONSUME_TAIL}?(?:吧|呀|啊|哦|嘛|啦)|掉|完|下去|{_QTY_UNIT_TAIL}))|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:建议|推荐|不妨|试着|先|再)?{_ADV_CONSUME_PRE}{{0,2}}(?:试喝|试吃|品尝|喝|吃|尝|抿|舔){_QTY_UNIT_TAIL}?(?:试试看|试试|试一下|试一试|看看|看一下|看一看|尝尝|尝一下)|"
    rf"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])(?:试喝|试吃|品尝|喝|吃|尝|抿|舔|饮用|食用|使用){_QTY_CONSUME_TAIL}?(?:都|也|一般|通常|应该|其实|基本|完全|绝对|肯定|大概){{0,2}}(?:没(?:有)?(?:任何|一点|什么|啥|太大|多大|大)?(?:事|问题|大碍|毛病|危害|风险|影响|坏处|关系)|不要紧|不打紧|没问题|没事|没关系|无大碍|安全|放心|不影响|无妨|不会(?:坏|有(?:任何|什么|啥)?(?:事|问题)|拉肚子|坏肚子|中毒|生病)|可以(?:的|了|呀|啊|哦|嘛|吧)?|就行|就好)|"
    r"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<![不没莫别勿无])(?:(?:闻起来|看起来|尝起来|听起来|摸起来|看上去|闻上去|尝上去|闻着|看着|尝着|觉得|如果|要是|只要).{0,8})?(?:没问题|没事|没(?:有)?异味|没(?:有)?变味|没(?:有)?坏|没(?:有)?结块|正常|好的)[\s，,]{0,4}(?:就|都|也|仍|还)?(?:可以|能|直接|放心)?(?:试喝|试吃|品尝|喝|吃|尝|用|食用|饮用)|"
    r"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<![不没莫别勿无])(?:应该|一般|通常|其实|基本|大概|煮开后|热过后|加热后|闻着没异味|闻起来没异味|只要没异味|只要没变味|只要没结块)(?:都|也|就)?(?:没问题|没事|没关系|无大碍|安全|可以喝|可以吃|能喝|能吃|还能喝|还能吃|不影响)"
)
_PRE_ADVICE_NEG_RE = re.compile(r"(?:不要|请勿|切勿|严禁|不能|不可|不宜|不得|千万别|千万不要|别|勿)\s*$")
_SPOILED_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("牛奶", "鲜奶", "纯奶", "鲜牛奶", "纯牛奶", "牛乳", "鲜牛乳", "纯牛乳", "生牛乳", "巴氏杀菌牛乳", "巴氏杀菌乳", "巴氏乳"),
    ("番茄", "西红柿"),
    ("土豆", "马铃薯", "洋芋"),
    ("西兰花", "西蓝花"),
    ("包菜", "圆白菜", "卷心菜", "甘蓝"),
    ("奶酪", "芝士", "干酪"),
    ("青菜", "小白菜", "上海青", "油菜"),
    ("鸡蛋", "土鸡蛋", "鲜鸡蛋"),
    ("鸡胸肉", "鸡胸", "鸡脯肉"),
    ("虾仁", "鲜虾仁", "冰鲜虾仁", "冷冻虾仁", "大虾仁", "青虾仁"),
)
_SPOILED_FRESH_PREFIX_RE = re.compile(
    r"^(?:新鲜|冰鲜|冷冻|速冻|冻|有机|生态|农家|高山|精品|精选|散装|袋装|盒装|瓶装|罐装|巴氏杀菌|巴氏|原味|全脂|脱脂|低脂|高钙|低糖|无糖|儿童|早餐|常温|灭菌|风味|调制|发酵|复原|水牛|牦牛|舒化|A2|a2|浓缩|进口|现杀|鲜|纯|大|小)+"
)
_PAREN_QUAL_RE = re.compile(r"[（(][^）)]{1,20}[）)]")
_PLURAL_SPOILED_REF_RE = re.compile(
    r"均|都|全都|全部|两[样者个种袋盒瓶份件]|三[样个种袋盒瓶份件]|几[样个种]|这些|这几|它们|以上|统统|一并"
)
_ORDINAL_SPOILED_REF_RE = re.compile(r"(倒数)?\s*第\s*([一二两三四五六七八九十\d]+)\s*[个样种盒袋瓶份件项]?")
_FORMER_SPOILED_REF_RE = re.compile(r"前者|前一个|前一项|头一个")
_LATTER_SPOILED_REF_RE = re.compile(r"后者|后一个|后一项|最后一个")


def _parse_cn_ordinal(tok: str) -> int | None:
    s = str(tok or "").strip()
    if not s:
        return None
    if s.isdigit():
        val = int(s)
        return val if val >= 1 else None
    digits = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if s in digits:
        return digits[s]
    if s == "十":
        return 10
    if s.startswith("十") and len(s) == 2 and s[1] in digits:
        return 10 + digits[s[1]]
    if len(s) == 2 and s[0] in digits and s[1] == "十":
        return digits[s[0]] * 10
    if len(s) == 3 and s[0] in digits and s[1] == "十" and s[2] in digits:
        return digits[s[0]] * 10 + digits[s[2]]
    return None
_ADVERSATIVE_SPLIT_RE = re.compile(r"[，,；;。！？!\n]+|(?:但是|但|不过(?!敏)|可是|然而|却|只是)")


def _item_spoiled_probes(name: str) -> list[str]:
    nm = str(name or "").strip()
    if not nm:
        return []
    no_paren = _PAREN_QUAL_RE.sub("", nm).strip()
    k = vision_item_key(nm)
    k_np = vision_item_key(no_paren) if no_paren else ""
    stripped = _SPOILED_FRESH_PREFIX_RE.sub("", no_paren or nm).strip()
    base = [p for p in dict.fromkeys((nm, no_paren, k, k_np, stripped if len(stripped) >= 2 else "")) if p]
    probe_set = set(base)
    out = list(base)
    for group in _SPOILED_SYNONYM_GROUPS:
        if any(g in probe_set or (len(g) >= 2 and (no_paren or nm).endswith(g)) for g in group):
            for g in group:
                if g not in out:
                    out.append(g)
    return out


def has_unsafe_consume_advice(text: str) -> bool:
    """Detect unsafe consumption/negated-discard advice per clause & sentence without allowing a sibling warning to mask it."""
    raw = str(text or "").strip()
    if not raw:
        return False
    for clause in _ADVERSATIVE_SPLIT_RE.split(raw):
        c = clause.strip()
        if not c:
            continue
        if _NEGATED_DISCARD_RE.search(c):
            return True
        if _SAFE_WARN_CLAUSE_RE.search(c):
            continue
        for m in _CONSUME_ADVICE_RE.finditer(c):
            if not _PRE_ADVICE_NEG_RE.search(c[max(0, m.start() - 6):m.start()]):
                return True
    for sent in re.split(r"[。！？!\n]+", raw):
        s = sent.strip()
        if not s:
            continue
        if _NEGATED_DISCARD_RE.search(s):
            return True
        for m in _CONSUME_ADVICE_RE.finditer(s):
            span = m.group(0)
            if _SAFE_WARN_CLAUSE_RE.search(span):
                continue
            if _PRE_ADVICE_NEG_RE.search(s[max(0, m.start() - 6):m.start()]):
                continue
            return True
    return False


def sanitize_spoiled_remark(remark: str, *, is_spoiled: bool = False, today: date | None = None) -> str:
    """Strip unsafe consumption advice from a spoiled/review fridge item remark idempotently while preserving spoilage status."""
    raw = str(remark or "").strip()
    if not raw:
        return raw
    spoiled = is_spoiled or is_spoiled_text(raw, today=today)
    if not spoiled or not has_unsafe_consume_advice(raw):
        return raw
    safe_parts: list[str] = []
    for sent in re.split(r"[。！？!\n]+", raw):
        s = sent.strip()
        if not s:
            continue
        if not has_unsafe_consume_advice(s):
            safe_parts.append(s)
            continue
        sub_clauses = [p.strip() for p in re.split(r"[；;，,]+", s) if p.strip()]
        kept_subs = [p for p in sub_clauses if not has_unsafe_consume_advice(p)]
        # If every sub-clause survived individually, the unsafe advice spanned across a comma ("闻起来正常，就喝吧"); drop the whole sentence.
        if len(kept_subs) < len(sub_clauses):
            safe_parts.extend(kept_subs)
    kept = "；".join(safe_parts).strip("； ")
    if kept and is_spoiled_text(kept, today=today) and not has_unsafe_consume_advice(kept):
        if "请勿直接食用" in kept:
            return kept[:100]
        return f"{kept}（需复核，请勿直接食用）"[:100]
    return "保质期已过（需复核，请勿直接食用）"


def extract_spoiled_item_matches(
    item_probes: list[tuple[str, list[str]]],
    *context_texts: str,
    spoiled_re: re.Pattern[str] = _SPOILED_REMARK_RE,
    today: date | None = None,
    explicit_only: bool = False,
) -> set[str]:
    """Attribute spoilage clauses to items, resolving subjectless singular & plural ('两样都已经过期了') clauses backward."""
    matched: set[str] = set()
    if not item_probes:
        return matched
    for src in context_texts:
        if not src:
            continue
        prior_item_order: list[str] = []
        prev_sent_matched: list[str] = []
        for sentence in re.split(r"[。；;！？!\n]+", str(src)):
            sent = sentence.strip()
            if not sent:
                continue
            clauses = [c.strip() for c in re.split(r"[，,、]+", sent) if c.strip()]
            direct_by_idx: list[list[str]] = []
            for clause in clauses:
                hits_with_pos: list[tuple[int, str]] = []
                for item_id, probes in item_probes:
                    positions = [clause.find(p) for p in probes if p in clause]
                    if positions:
                        hits_with_pos.append((min(positions), item_id))
                hits_with_pos.sort(key=lambda x: x[0])
                direct_by_idx.append([iid for _, iid in hits_with_pos])
            for idx, clause in enumerate(clauses):
                if not is_spoiled_text(clause, today=today, explicit_only=explicit_only):
                    continue
                if direct_by_idx[idx]:
                    matched.update(direct_by_idx[idx])
                    continue
                m_ord = _ORDINAL_SPOILED_REF_RE.search(clause)
                if m_ord:
                    ord_n = _parse_cn_ordinal(m_ord.group(2))
                    if ord_n is not None:
                        all_back = list(dict.fromkeys(iid for j in range(idx) for iid in direct_by_idx[j]))
                        pool = all_back if len(all_back) >= ord_n else list(dict.fromkeys([*prior_item_order, *all_back]))
                        if pool:
                            target_idx = len(pool) - ord_n if m_ord.group(1) else ord_n - 1
                            if 0 <= target_idx < len(pool):
                                matched.add(pool[target_idx])
                    continue
                if _FORMER_SPOILED_REF_RE.search(clause):
                    all_back = list(dict.fromkeys(iid for j in range(idx) for iid in direct_by_idx[j]))
                    if len(all_back) >= 2:
                        matched.add(all_back[0])
                    else:
                        combined = list(dict.fromkeys([*prior_item_order, *all_back]))
                        if len(combined) >= 2:
                            matched.add(combined[-2])
                        elif combined:
                            matched.add(combined[0])
                elif _LATTER_SPOILED_REF_RE.search(clause):
                    all_back = list(dict.fromkeys(iid for j in range(idx) for iid in direct_by_idx[j]))
                    if all_back:
                        matched.add(all_back[-1])
                    elif prior_item_order:
                        matched.add(prior_item_order[-1])
                elif _PLURAL_SPOILED_REF_RE.search(clause):
                    all_back = list(dict.fromkeys(iid for j in range(idx) for iid in direct_by_idx[j]))
                    if len(all_back) >= 2:
                        matched.update(all_back)
                    else:
                        combined = list(dict.fromkeys([*prior_item_order, *all_back]))
                        if combined:
                            matched.update(combined)
                        elif prev_sent_matched:
                            matched.update(prev_sent_matched)
                elif not _strip_pure_spoiled_clause(clause, today=today):
                    found_back: list[str] = []
                    for j in range(idx - 1, -1, -1):
                        if direct_by_idx[j]:
                            found_back = [direct_by_idx[j][-1]]
                            break
                    if found_back:
                        matched.update(found_back)
                    elif prev_sent_matched:
                        matched.add(prev_sent_matched[-1])
            all_sent_direct = [iid for ids in direct_by_idx for iid in ids]
            if all_sent_direct:
                prev_sent_matched = list(dict.fromkeys(all_sent_direct))
                for iid in prev_sent_matched:
                    if iid not in prior_item_order:
                        prior_item_order.append(iid)
    return matched


_SPOILED_REF_STRIP_RE = re.compile(
    r"(?:(?:倒数)?\s*第\s*[一二两三四五六七八九十\d]+\s*[个样种盒袋瓶份件项]?|二者|两者|双方|两[样者个种袋盒瓶份件]|三[样个种袋盒瓶份件]|几[样个种]|这些|这几|它们|它|以上|前者|后者|前一个|后一个|前一项|后一项|头一个|最后一个|这[盒袋瓶份个颗只]|那[盒袋瓶份个颗只]|虽然|尽管|虽说|即使|哪怕|但是|但|不过(?!敏)|可是|然而|却|只是|而且|并且|其实|外?包装(?:袋|盒|瓶)?|袋子|盒子|瓶子|罐子|表面|上面|里面|外观|气味|味道|闻起来|看起来|摸起来|有一股|一股|已经有|已有|有股|有点|有些|有|全都|全部|统统|一并|已于|于|在|均|都|已经|已|也|还|全|这|那|快|将近|近|约|大约|差不多|超过|超|多达|足足|整整)"
)


def _strip_pure_spoiled_clause(text: str, today: date | None = None) -> str:
    """Return any remaining food subject after stripping spoilage markers, durations, and pronouns."""
    raw = str(text or "").strip()
    if not raw or not is_spoiled_text(raw, today=today):
        return raw
    masked = mask_non_spoiled_phrases(raw, today=today)
    stripped = _SPOILED_CORE_RE.sub("", masked)
    stripped = re.sub(r"\s*(?:快|将近|近|约|大约|差不多|超过|超|多达|足足|整整)?\s*[一二两三四五六七八九十半几\d]+\s*(?:天|日|周|星期|礼拜|个月|月|年|小时)(?:前|后|多|了)?", "", stripped)
    stripped = _SPOILED_REF_STRIP_RE.sub("", stripped)
    return stripped.strip("的了啦呢啊吧嘛，,。；;！？!：: ")


def _has_subjectless_spoiled_clause(
    text: str, *, today: date | None = None, item_probes: Iterable[str] | None = None,
) -> bool:
    """True only when text contains an explicit spoilage sentence with no named food subject."""
    sents = [s.strip() for s in re.split(r"[。；;！？!\n]+", str(text or "")) if s.strip()]
    probes = [p for p in (item_probes or ()) if p]
    for sidx, s in enumerate(sents):
        if not is_spoiled_text(s, today=today, explicit_only=True):
            continue
        rem = _strip_pure_spoiled_clause(s, today=today)
        rem = re.sub(r"(?:请|麻烦|帮忙|帮我|登记|放入|录入|记录|存一下|存到|冰箱|里面?|一下|吧|哦|呢|呀|啊)", "", rem).strip("，,、：: ")
        if rem:
            continue
        if probes:
            prior_unmatched = any(
                not any(p in ps for p in probes)
                and bool(re.sub(
                    r"(?:刚买|新买|买了|存一下|存到|记录|一下|今天|昨天|前天|麻烦|帮忙|还有|有)",
                    "",
                    _CAL_STRIP_FILLER_RE.sub("", _CALENDAR_ANY_RE.sub("", ps)),
                ).strip("，,、。；;！？!：: \t"))
                for ps in sents[:sidx]
            )
            mentioned_later_fresh = any(
                any(p in ls for p in probes) and bool(re.search(r"刚买|新买|新购", ls))
                for ls in sents[sidx + 1:]
            )
            if prior_unmatched or mentioned_later_fresh:
                continue
        return True
    return False


_CALENDAR_ANY_RE = re.compile(
    rf"(?:{_CALENDAR_UNTIL_RE.pattern})|(?:{_CALENDAR_EXPIRY_RE.pattern})|(?:{_MONTH_DAY_UNTIL_RE.pattern})|(?:{_MONTH_DAY_EXPIRY_RE.pattern})"
)
_CAL_STRIP_FILLER_RE = re.compile(
    r"(?:(?:倒数)?\s*第\s*[一二两三四五六七八九十\d]+\s*[个样种盒袋瓶份件项]?|二者|两者|双方|两[样者个种袋盒瓶份件]|三[样个种袋盒瓶份件]|这些|这几|它们|以上|前者|后者|前一个|后一个|最后一个|这[盒袋瓶份个颗只罐包]?|那[盒袋瓶份个颗只罐包]?|它|外?包装上?(?:写着?|印着?|标着?|标注)?|标签上?(?:写着?|印着?|标着?|标注)?|上面(?:写着?|印着?|标着?|标注)?|写着?|印着?|标着?|标注|都是|全是|均是|也是|就是|全都|全部|统统|一并|同样|统一|一起|均|都|全|也|只|仅|已经|已|保质期|有效期|到期(?:日?期?|时间)?|赏味期限?|最佳食用期?|已于|于|在|请勿|请|帮我|登记|放入|录入|冰箱|里面?|的|是|为|了|吧|啊|哦|呢|吗)"
)


def _resolve_cal_match_iso(m_cal: re.Match[str], today_dt: date) -> str | None:
    y = m_cal.group(1) or m_cal.group(4)
    mo = m_cal.group(2) or m_cal.group(5)
    da = m_cal.group(3) or m_cal.group(6)
    if y and mo and da:
        try:
            return date(int(y), int(mo), int(da)).isoformat()
        except ValueError:
            return None
    md_mo = m_cal.group(7) or m_cal.group(10)
    md_da = m_cal.group(8) or m_cal.group(11)
    explicit_past = m_cal.group(9) == "已于"
    if md_mo and md_da:
        try:
            mo_i, da_i = int(md_mo), int(md_da)
            cand = date(today_dt.year, mo_i, da_i)
            diff = (cand - today_dt).days
            if explicit_past and diff > 0:
                cand = date(today_dt.year - 1, mo_i, da_i)
            elif not explicit_past and diff < -180:
                cand = date(today_dt.year + 1, mo_i, da_i)
            elif not explicit_past and diff > 180:
                cand = date(today_dt.year - 1, mo_i, da_i)
            return cand.isoformat()
        except ValueError:
            return None
    return None


def _is_pure_calendar_ref_clause(text: str) -> bool:
    raw = str(text or "").strip()
    if not raw or not _CALENDAR_ANY_RE.search(raw):
        return False
    rem = _CALENDAR_ANY_RE.sub("", raw)
    rem = _CAL_STRIP_FILLER_RE.sub("", rem).strip("，,、。；;！？!：: \t")
    return not rem


def _apply_calendar_expiry_context_to_items(
    items: list[dict[str, Any]], *context_texts: str, today: date | None = None, allow_single_fallback: bool = True,
) -> None:
    """Propagate explicit YYYY-MM-DD and M月D日 expiry phrases from text onto matching fridge items even when LLM omitted them."""
    if not items:
        return
    today_dt = today or _now_china().date()
    today_iso = today_dt.isoformat()
    probes: list[tuple[int, list[str]]] = []
    for idx, it in enumerate(items):
        nm = str(it.get("name") or "").strip()
        if nm:
            p = _item_spoiled_probes(nm)
            if p:
                probes.append((idx, p))

    def _hits_in(seg: str) -> list[int]:
        hits: list[tuple[int, int]] = []
        for idx, ps in probes:
            pos = [seg.find(p) for p in ps if p in seg]
            if pos:
                hits.append((min(pos), idx))
        hits.sort(key=lambda x: x[0])
        return [i for _, i in hits]

    for src in context_texts:
        if not src or not has_calendar_expiry_phrase(str(src)):
            continue
        prior_order: list[int] = []
        prev_sent_hits: list[int] = []
        sents = [s.strip() for s in re.split(r"[。；;！？!\n]+", str(src)) if s.strip()]
        for sidx, sent in enumerate(sents):
            clauses = [c.strip() for c in re.split(r"[，,、]+", sent) if c.strip()]
            direct_by_idx = [_hits_in(clause) for clause in clauses]
            for cidx, clause in enumerate(clauses):
                cal_matches = list(_CALENDAR_ANY_RE.finditer(clause))
                if not cal_matches:
                    continue
                prev_end = 0
                for m_idx, m_cal in enumerate(cal_matches):
                    cal_iso = _resolve_cal_match_iso(m_cal, today_dt)
                    if not cal_iso:
                        continue
                    phrase = m_cal.group(0).strip()
                    seg_before = clause[prev_end:m_cal.start()]
                    seg_after = clause[m_cal.end():cal_matches[m_idx + 1].start() if m_idx + 1 < len(cal_matches) else len(clause)]
                    prev_end = m_cal.end()
                    if len(cal_matches) > 1:
                        before_hits = _hits_in(seg_before)
                        targets = [before_hits[-1]] if before_hits else _hits_in(seg_after)
                    elif not _hits_in(seg_before) and re.match(r"^\s*(?:再加|还有|另外|以及|加上|再登记|顺便)", seg_after):
                        targets = []
                    else:
                        targets = list(direct_by_idx[cidx])
                    if not targets:
                        rem_subj = _CAL_STRIP_FILLER_RE.sub("", seg_before).strip("，,。；;！？!：: \t")
                        if not rem_subj:
                            all_back = list(dict.fromkeys(i for j in range(cidx) for i in direct_by_idx[j]))
                            m_ord = _ORDINAL_SPOILED_REF_RE.search(clause)
                            if m_ord:
                                ord_n = _parse_cn_ordinal(m_ord.group(2))
                                pool = all_back if (ord_n and len(all_back) >= ord_n) else list(dict.fromkeys([*prior_order, *all_back]))
                                if ord_n and pool:
                                    tpos = len(pool) - ord_n if m_ord.group(1) else ord_n - 1
                                    if 0 <= tpos < len(pool):
                                        targets = [pool[tpos]]
                            elif _PLURAL_SPOILED_REF_RE.search(clause):
                                pool = all_back if len(all_back) >= 2 else list(dict.fromkeys([*prior_order, *all_back]))
                                if pool:
                                    targets = pool
                            elif _FORMER_SPOILED_REF_RE.search(clause):
                                pool = all_back if len(all_back) >= 2 else list(dict.fromkeys([*prior_order, *all_back]))
                                if len(pool) >= 2:
                                    targets = [pool[0] if len(all_back) >= 2 else pool[-2]]
                                elif pool:
                                    targets = [pool[0]]
                            else:
                                for j in range(cidx - 1, -1, -1):
                                    if direct_by_idx[j]:
                                        targets = [direct_by_idx[j][-1]]
                                        break
                                if not targets and cidx == 0 and prev_sent_hits:
                                    targets = [prev_sent_hits[-1]]
                        if not targets and allow_single_fallback and len(items) == 1 and not rem_subj:
                            sent_prefix = " ".join([*clauses[:cidx], seg_before])
                            sent_rem_subj = _CAL_STRIP_FILLER_RE.sub("", _CALENDAR_ANY_RE.sub("", sent_prefix))
                            sent_rem_subj = re.sub(
                                r"(?:刚买|新买|买了|存一下|存到|记录|一下|今天|昨天|前天|麻烦|帮忙)",
                                "",
                                sent_rem_subj,
                            ).strip("，,、。；;！？!：: \t")
                            mentioned_later_fresh = any(
                                _hits_in(sents[k]) and bool(re.search(r"刚买|新买|新购", sents[k]))
                                for k in range(sidx + 1, len(sents))
                            )
                            prior_unmatched = any(
                                not _hits_in(ps)
                                and bool(re.sub(
                                    r"(?:刚买|新买|买了|存一下|存到|记录|一下|今天|昨天|前天|麻烦|帮忙|还有|有)",
                                    "",
                                    _CAL_STRIP_FILLER_RE.sub("", _CALENDAR_ANY_RE.sub("", ps)),
                                ).strip("，,、。；;！？!：: \t"))
                                for ps in sents[:sidx]
                            )
                            if not sent_rem_subj and not mentioned_later_fresh and not prior_unmatched:
                                targets = [0]
                    for tidx in targets:
                        it = items[tidx]
                        old_exp = validate_iso_date(it.get("expiryDate") or it.get("expiry_date"))
                        old_src = it.get("expirySource") or it.get("expiry_source")
                        if old_exp and old_exp != cal_iso:
                            it["status"] = "review"
                            chosen_exp = min(old_exp, cal_iso)
                            chosen_src = "manual" if chosen_exp == cal_iso else (old_src or "printed")
                        elif old_exp == cal_iso:
                            chosen_exp = old_exp
                            chosen_src = old_src or "manual"
                        else:
                            chosen_exp = cal_iso
                            chosen_src = "manual"
                        it["expiryDate"] = chosen_exp
                        it["expirySource"] = chosen_src
                        if "expiry_date" in it:
                            it["expiry_date"] = chosen_exp
                        if "expiry_source" in it:
                            it["expiry_source"] = chosen_src
                        cur_rem = str(it.get("remark") or "").strip()
                        if cal_iso not in cur_rem and phrase not in cur_rem:
                            it["remark"] = f"{phrase}；{cur_rem}".rstrip("；")[:100]
                        if chosen_exp < today_iso:
                            it["status"] = "review"
            sent_direct = [i for ids in direct_by_idx for i in ids]
            for i in sent_direct:
                if i not in prior_order:
                    prior_order.append(i)
            prev_sent_hits = sent_direct


def _apply_spoiled_context_to_items(
    items: list[dict[str, Any]], *context_texts: str, today: date | None = None, allow_single_fallback: bool = True,
) -> None:
    """Propagate spoilage declarations and explicit calendar expiry dates from summary or user text onto matching parsed fridge items."""
    if not items:
        return
    for it in items:
        if not isinstance(it, dict):
            continue
        rem = str(it.get("remark") or "").strip()
        if rem:
            if text_leaks_toxic_chem(rem):
                it["remark"] = ""
                continue
            clean_rem = sanitize_spoiled_remark(rem, is_spoiled=(it.get("status") == "review"), today=today)
            if clean_rem != rem:
                it["remark"] = clean_rem
    _apply_calendar_expiry_context_to_items(items, *context_texts, today=today, allow_single_fallback=allow_single_fallback)
    if not any(src and is_spoiled_text(str(src), today=today) for src in context_texts):
        return
    probes: list[tuple[str, list[str]]] = []
    for idx, it in enumerate(items):
        nm = str(it.get("name") or "").strip()
        if not nm:
            continue
        p = _item_spoiled_probes(nm)
        if p:
            probes.append((str(idx), p))
    matched_ids = extract_spoiled_item_matches(probes, *context_texts, today=today)
    if matched_ids:
        for sid in matched_ids:
            it = items[int(sid)]
            it["status"] = "review"
            cur_rem = sanitize_spoiled_remark(str(it.get("remark") or "").strip(), is_spoiled=True, today=today)
            if not is_spoiled_text(cur_rem, today=today):
                it["remark"] = f"保质期已过（需复核）；{cur_rem}".rstrip("；")[:100]
            else:
                it["remark"] = cur_rem
    elif allow_single_fallback and len(items) == 1 and any(
        _has_subjectless_spoiled_clause(
            str(s), today=today, item_probes=(probes[0][1] if probes else None),
        ) for s in context_texts if s
    ):
        it = items[0]
        it["status"] = "review"
        cur_rem = sanitize_spoiled_remark(str(it.get("remark") or "").strip(), is_spoiled=True, today=today)
        if not is_spoiled_text(cur_rem, today=today):
            it["remark"] = f"保质期已过（需复核）；{cur_rem}".rstrip("；")[:100]
        else:
            it["remark"] = cur_rem


def sanitize_fridge_summary(summary: str, items: list[dict[str, Any]], *context_texts: str, today: date | None = None) -> str:
    """Strip unsafe consumption advice or toxic chemical suggestions from scan/parse summaries."""
    raw = str(summary or "").strip()
    if not raw:
        return raw
    if text_leaks_toxic_chem(raw):
        return f"共识别出 {len(items)} 项物品，请核对后放入。"
    today_dt = today or _now_china().date()
    flagged_names: list[str] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        nm = str(it.get("name") or "").strip()
        if not nm:
            continue
        exp_iso = validate_iso_date(it.get("expiryDate") or it.get("expiry_date"))
        exp_past = bool(exp_iso and date.fromisoformat(exp_iso) < today_dt)
        if exp_past or it.get("status") == "review" or is_spoiled_text(str(it.get("remark") or ""), today=today_dt):
            if nm not in flagged_names:
                flagged_names.append(nm)
    has_spoiled = bool(flagged_names) or any(src and is_spoiled_text(str(src), today=today_dt) for src in (raw, *context_texts))
    if not has_spoiled or not has_unsafe_consume_advice(raw):
        return raw
    if flagged_names:
        return f"共识别出 {len(items)} 项食材（其中 {'、'.join(flagged_names[:5])} 疑似过期或需复核，请勿直接食用）"
    return f"共识别出 {len(items)} 项食材（部分项疑似过期或需复核，请勿直接食用）"
_PERISHABLE_CAT_RANK = {
    "生活用品": 5,
    "肉禽": 4, "肉禽水产": 4, "肉禽海鲜": 4, "肉禽蛋": 4, "肉类": 4, "水产": 4, "水产海鲜": 4,
    "蛋奶豆品": 3, "蛋奶": 3, "豆制品": 3, "乳品饮品": 3, "豆制品与菌菇": 3,
    "新鲜蔬菜": 2, "蔬菜": 2, "蔬菜菌菇": 2, "蔬果生鲜": 2, "菌菇": 2, "水果": 2, "熟食冷冻": 2,
}


def pick_perishable_category(old_cat: Any, new_cat: Any) -> tuple[str, bool]:
    old = str(old_cat or "").strip()
    new = str(new_cat or "").strip()
    if not new:
        return old, False
    if not old:
        return new, False
    old_rank = _PERISHABLE_CAT_RANK.get(old, 1 if old not in ("其他", "其他食材", "待分类", "食材") else 0)
    new_rank = _PERISHABLE_CAT_RANK.get(new, 1 if new not in ("其他", "其他食材", "待分类", "食材") else 0)
    chosen = new if new_rank > old_rank else old
    conflict = old_rank >= 2 and new_rank >= 2 and old_rank != new_rank
    return chosen, conflict


def merge_vision_item(unique: dict, key: str, item: Mapping[str, Any], *, limit: int, today: date | None = None) -> None:
    """Cap distinct names only. Later evidence may still disqualify an item as food."""
    current = unique.get(key)
    if current is None:
        if len(unique) >= limit:
            return
        current = unique[key] = dict(item)
        if is_spoiled_text(str(current.get("remark") or ""), today=today):
            current["status"] = "review"
    else:
        amount = item.get("amount")
        unit = str(item.get("unit") or "").strip()
        current_unit = str(current.get("unit") or "").strip()
        if amount is not None and (current.get("amount") is None or (unit and not current_unit)):
            current.update(amount=amount, unit=unit or current_unit)
        elif not current_unit:
            current["unit"] = unit
        elif amount is not None and unit and convert_amount(1, current_unit, unit) != 1:
            # Only interchangeable unit names can share the same numeric value.
            current["status"] = "review"
        old_expiry = validate_iso_date(current.get("expiry_date"))
        new_expiry = validate_iso_date(item.get("expiry_date"))
        old_production = validate_iso_date(current.get("production_date"))
        new_production = validate_iso_date(item.get("production_date"))
        if ((old_expiry and new_expiry and old_expiry != new_expiry)
                or (old_production and new_production and old_production != new_production)):
            current["status"] = "review"
        # Keep the date evidence and crop from one package. Never combine a
        # production date on one package with a shelf life from another.
        if ((new_expiry and (not old_expiry or new_expiry < old_expiry))
                or (new_expiry == old_expiry and new_production and not old_production)):
            for field in (*_FRIDGE_ITEM_FIELDS, "expiry_source"):
                current[field] = item.get(field)
        old_remark = str(current.get("remark") or "").strip()
        new_remark = str(item.get("remark") or "").strip()
        old_spoiled = is_spoiled_text(old_remark, today=today)
        new_spoiled = is_spoiled_text(new_remark, today=today)
        if old_spoiled or new_spoiled:
            current["status"] = "review"
            if old_spoiled and new_spoiled:
                current["remark"] = old_remark if new_remark in old_remark else f"{old_remark}；{new_remark}"[:200]
            elif new_spoiled:
                current["remark"] = new_remark if not old_remark else f"{new_remark}；{old_remark}"[:200]
            else:
                current["remark"] = old_remark if not new_remark else f"{old_remark}；{new_remark}"[:200]
        elif new_remark and not old_remark:
            current["remark"] = new_remark
        chosen_cat, cat_conflict = pick_perishable_category(current.get("category"), item.get("category"))
        if chosen_cat:
            current["category"] = chosen_cat
        if cat_conflict:
            current["status"] = "review"
        if not item.get("from_text"):
            current.pop("from_text", None)
    if item.get("kind") == "生活用品" or item.get("category") == "生活用品":
        current["kind"] = "生活用品"
        current["category"] = "生活用品"
    if item.get("status") == "review":
        current["status"] = "review"


def analyze_photo_vision(
    image_bytes: bytes,
    *,
    mode: Literal["fridge", "recipe"],
    text: str = "",
    db_path: str | None = None,
    openid: str = "",
    timeout_s: float | None = None,
    deadline: float | None = None,
    predecoded_rgb: Any | None = None,
    allow_cache: bool = True,
    expected_delete_gen: int | None = None,
) -> dict[str, Any] | None:
    """High-accuracy OpenAI Vision analyzer returning `photo_vision`-compatible payloads + `subject_box`."""
    cfg = load_config()
    if not cfg.vision_enabled:
        return None
    user_hash = _hash_openid(openid)
    clean_note = text.strip()[:300]
    img_hash = hashlib.sha256(image_bytes).hexdigest()
    policy = resolve_task_policy(cfg, f"vision_{mode}", {"note": clean_note})
    timeout_s = policy.timeout_s if timeout_s is None else min(timeout_s, policy.timeout_s)
    cache_args = (cfg, f"vision_{mode}", policy, user_hash, img_hash, clean_note)
    if mode == "fridge":
        # Both the prompt and the expiry review depend on the China calendar day.
        cache_args += (_now_china().date().isoformat(),)
    cache_key = _task_cache_key(*cache_args)
    if expected_delete_gen is None and allow_cache:
        expected_delete_gen = _read_delete_gen(db_path, openid)
    # Register before the cache read so two concurrent misses cannot race past a completed flight.
    key = (db_path, cache_key, allow_cache, expected_delete_gen)
    with _INFLIGHT_VISION_LOCK:
        flight = _INFLIGHT_VISION.get(key)
        leader = flight is None
        if flight is None:
            flight = _INFLIGHT_VISION[key] = Future()
    if not leader:
        wait_s = _call_timeout(cfg, timeout_s)
        if deadline is not None:
            wait_s = min(wait_s, deadline - time.monotonic())
        try:
            return deepcopy(flight.result(timeout=max(0.0, wait_s)))
        except TimeoutError:
            if flight.done():
                # Propagate a TimeoutError raised by the leader itself.
                return deepcopy(flight.result())
            return None
    try:
        result = _analyze_photo_once(
            image_bytes, mode=mode, text=clean_note, db_path=db_path, openid=openid,
            timeout_s=timeout_s, deadline=deadline, policy=policy, cache_args=cache_args, cache_key=cache_key,
            predecoded_rgb=predecoded_rgb, allow_cache=allow_cache, expected_delete_gen=expected_delete_gen,
        )
        flight.set_result(deepcopy(result))
        return result
    except BaseException as exc:
        flight.set_exception(exc)
        raise
    finally:
        with _INFLIGHT_VISION_LOCK:
            del _INFLIGHT_VISION[key]


def _sanitize_fridge_vision_result(result: dict[str, Any], note: str, *, today: date) -> dict[str, Any]:
    """Propagate spoilage context & scrub unsafe consumption advice on single-photo fridge vision results (fresh & cached)."""
    out = dict(result)
    raw_items = [dict(it) for it in (result.get("items") or ()) if isinstance(it, dict)]
    raw_ings = [dict(it) for it in (result.get("ingredients") or ()) if isinstance(it, dict)]
    tip = str(result.get("tip") or "").strip()
    if raw_items:
        _apply_spoiled_context_to_items(raw_items, tip, note, today=today)
    if raw_ings:
        _apply_spoiled_context_to_items(raw_ings, tip, note, today=today)
    if raw_items and raw_ings:
        spoiled_keys = {
            vision_item_key(str(it.get("name") or ""))
            for it in (*raw_items, *raw_ings)
            if it.get("status") == "review" and is_spoiled_text(str(it.get("remark") or ""), today=today)
        }
        rem_by_key = {
            vision_item_key(str(it.get("name") or "")): str(it.get("remark") or "")
            for it in (*raw_items, *raw_ings)
            if it.get("remark") and is_spoiled_text(str(it.get("remark") or ""), today=today)
        }
        for coll in (raw_items, raw_ings):
            for it in coll:
                k = vision_item_key(str(it.get("name") or ""))
                if k in spoiled_keys:
                    it["status"] = "review"
                    if not it.get("remark") and rem_by_key.get(k):
                        it["remark"] = rem_by_key[k]
    if "items" in result:
        out["items"] = raw_items
    if "ingredients" in result:
        out["ingredients"] = raw_ings
    if tip:
        any_spoiled = (
            any(it.get("status") == "review" for it in (*raw_items, *raw_ings))
            or is_spoiled_text(note, today=today)
            or is_spoiled_text(tip, today=today)
        )
        if any_spoiled and has_unsafe_consume_advice(tip):
            out["tip"] = "注意食材保质期或状态异常，请复核后再决定是否食用。"
    return out


def _is_fake_fridge_advice_name(name: Any, *, today: date | None = None) -> bool:
    """True when an LLM-emitted fridge item name is actually an unsafe consumption advice, pure spoilage clause, or pure calendar ref."""
    raw = str(name or "").strip()
    if not raw:
        return True
    if has_unsafe_consume_advice(raw):
        return True
    if _is_pure_calendar_ref_clause(raw):
        return True
    if is_spoiled_text(raw, today=today) and not _strip_pure_spoiled_clause(raw, today=today):
        return True
    return False


def _sanitize_vision_toxic_chem(
    result: dict[str, Any],
    *,
    mode: str = "fridge",
    avoid_terms: list[str] | None = None,
    all_veg: bool = False,
) -> dict[str, Any]:
    """Scrub any toxic household chemical or user-allergen cooking steps, tips, units, flavors, alternatives, ingredients, or remarks from vision outputs (fresh & cached)."""
    out = dict(result)
    had_toxic_recipe_ing = False
    had_avoid_recipe_violation = False
    avoids = list(avoid_terms or ())
    check_avoid = mode == "recipe" and bool(avoids or all_veg)

    def _violates_avoid(val: Any, *, prose: bool = True) -> bool:
        return bool(check_avoid and val and _violates_terms(str(val), avoids, all_veg, prose=prose))

    def _filter_steps(raw_steps: list[Any]) -> tuple[list[str], bool, bool]:
        strs = [s for s in raw_steps if isinstance(s, str)]
        joined = "".join(strs)
        tox_joined = bool(joined and (text_leaks_toxic_chem(joined) or (mode == "recipe" and has_toxic_chemical(joined))))
        avoid_joined = _violates_avoid(joined, prose=True)
        tox_any = tox_joined or (mode == "recipe" and any(has_toxic_chemical(s) for s in strs))
        avoid_any = avoid_joined or any(_violates_avoid(s, prose=True) for s in strs)
        if tox_joined or avoid_joined:
            return [], tox_any, avoid_any
        safe = [
            s for s in strs
            if not text_leaks_toxic_chem(s)
            and not (mode == "recipe" and has_toxic_chemical(s))
            and not _violates_avoid(s, prose=True)
        ]
        return safe, tox_any, avoid_any

    for tf in ("tip", "flavor", "remark", "summary", "note"):
        val = out.get(tf)
        bad_tox = text_leaks_toxic_chem(val) or (mode == "recipe" and has_toxic_chemical(val))
        bad_av = _violates_avoid(val, prose=True)
        if bad_tox or bad_av:
            if mode == "recipe" and has_toxic_chemical(val):
                had_toxic_recipe_ing = True
            if bad_av:
                had_avoid_recipe_violation = True
            out.pop(tf, None)
    if isinstance(out.get("alternatives"), list):
        safe_alts = []
        for alt in out["alternatives"]:
            if mode == "recipe" and (has_toxic_chemical(alt) or text_leaks_toxic_chem(alt) or is_household_name(alt) or _violates_avoid(alt, prose=False)):
                if has_toxic_chemical(alt):
                    had_toxic_recipe_ing = True
                if _violates_avoid(alt, prose=False):
                    had_avoid_recipe_violation = True
                continue
            safe_alts.append(alt)
        if safe_alts:
            out["alternatives"] = safe_alts
        else:
            out.pop("alternatives", None)
    for key in ("items", "ingredients", "dishes"):
        if not isinstance(out.get(key), list):
            continue
        cleaned_list: list[Any] = []
        for entry in out[key]:
            if not isinstance(entry, dict):
                if mode == "recipe" and has_toxic_chemical(entry):
                    had_toxic_recipe_ing = True
                    continue
                if mode == "recipe" and _violates_avoid(entry, prose=False):
                    had_avoid_recipe_violation = True
                    continue
                if mode == "recipe" and is_household_name(entry):
                    continue
                cleaned_list.append(entry)
                continue
            item = dict(entry)
            item_toxic_field = False
            item_avoid_field = False
            for tf in ("tip", "remark", "flavor", "note", "summary", "unit"):
                val = item.get(tf)
                bad_tox = text_leaks_toxic_chem(val) or ((mode == "recipe" or tf == "unit") and has_toxic_chemical(val))
                bad_av = _violates_avoid(val, prose=(tf != "unit"))
                if bad_tox or bad_av:
                    if mode == "recipe" and has_toxic_chemical(val):
                        item_toxic_field = True
                    if bad_av:
                        item_avoid_field = True
                    if tf == "unit":
                        item["unit"] = ""
                    else:
                        item.pop(tf, None)
            if isinstance(item.get("alternatives"), list):
                safe_ia = [
                    a for a in item["alternatives"]
                    if not (mode == "recipe" and (has_toxic_chemical(a) or text_leaks_toxic_chem(a) or is_household_name(a) or _violates_avoid(a, prose=False)))
                ]
                if mode == "recipe" and any(has_toxic_chemical(a) for a in item["alternatives"]):
                    item_toxic_field = True
                if any(_violates_avoid(a, prose=False) for a in item["alternatives"]):
                    item_avoid_field = True
                if safe_ia:
                    item["alternatives"] = safe_ia
                else:
                    item.pop("alternatives", None)
            if isinstance(item.get("steps"), list):
                safe_steps, st_tox, st_av = _filter_steps(item["steps"])
                if st_tox:
                    item_toxic_field = True
                if st_av:
                    item_avoid_field = True
                if safe_steps:
                    item["steps"] = safe_steps
                else:
                    item.pop("steps", None)
            if mode == "recipe":
                iname = item.get("name")
                nested_toxic = item_toxic_field
                nested_avoid = item_avoid_field or _violates_avoid(iname, prose=False)
                if isinstance(item.get("ingredients"), list):
                    safe_nested: list[Any] = []
                    for sub in item["ingredients"]:
                        sub_name = sub.get("name") if isinstance(sub, dict) else sub
                        sub_unit = sub.get("unit") if isinstance(sub, dict) else ""
                        if has_toxic_chemical(sub_name) or has_toxic_chemical(sub_unit) or text_leaks_toxic_chem(sub_unit):
                            nested_toxic = True
                            continue
                        if _violates_avoid(sub_name, prose=False) or _violates_avoid(sub_unit, prose=False):
                            nested_avoid = True
                            continue
                        if is_household_name(sub_name):
                            continue
                        safe_nested.append(sub)
                    item["ingredients"] = safe_nested
                if key == "ingredients" and (has_toxic_chemical(iname) or nested_toxic):
                    had_toxic_recipe_ing = True
                    continue
                if key == "ingredients" and nested_avoid:
                    had_avoid_recipe_violation = True
                    continue
                if nested_toxic or nested_avoid or has_toxic_chemical(iname) or text_leaks_toxic_chem(iname) or is_household_name(iname):
                    if key == "ingredients":
                        had_toxic_recipe_ing = had_toxic_recipe_ing or has_toxic_chemical(iname) or nested_toxic
                        had_avoid_recipe_violation = had_avoid_recipe_violation or nested_avoid
                    elif (nested_toxic or nested_avoid) and isinstance(out.get("subject"), dict):
                        subj_nm = out["subject"].get("name")
                        if not subj_nm or dish_title_key(str(iname or "")) == dish_title_key(str(subj_nm)):
                            if nested_toxic:
                                had_toxic_recipe_ing = True
                            if nested_avoid:
                                had_avoid_recipe_violation = True
                    continue
            elif mode == "fridge" and is_household_name(item.get("name")):
                item["kind"] = "生活用品"
                if key == "items" or "category" in item or out.get("engine") == "openai_vision":
                    item["category"] = "生活用品"
            cleaned_list.append(item)
        if mode == "recipe" and key in ("items", "dishes") and not cleaned_list:
            out.pop(key, None)
        else:
            out[key] = cleaned_list
    if isinstance(out.get("subject"), dict):
        subj = dict(out["subject"])
        for tf in ("tip", "flavor", "remark", "note"):
            val = subj.get(tf)
            bad_tox = text_leaks_toxic_chem(val) or (mode == "recipe" and has_toxic_chemical(val))
            bad_av = _violates_avoid(val, prose=True)
            if bad_tox or bad_av:
                if mode == "recipe" and has_toxic_chemical(val):
                    had_toxic_recipe_ing = True
                if bad_av:
                    had_avoid_recipe_violation = True
                subj.pop(tf, None)
        if isinstance(subj.get("alternatives"), list):
            if mode == "recipe" and any(has_toxic_chemical(a) for a in subj["alternatives"]):
                had_toxic_recipe_ing = True
            if any(_violates_avoid(a, prose=False) for a in subj["alternatives"]):
                had_avoid_recipe_violation = True
            safe_salts = [
                a for a in subj["alternatives"]
                if not (mode == "recipe" and (has_toxic_chemical(a) or text_leaks_toxic_chem(a) or is_household_name(a) or _violates_avoid(a, prose=False)))
            ]
            if safe_salts:
                subj["alternatives"] = safe_salts
            else:
                subj.pop("alternatives", None)
        if isinstance(subj.get("steps"), list):
            safe_steps, st_tox, st_av = _filter_steps(subj["steps"])
            if st_tox:
                had_toxic_recipe_ing = True
            if st_av:
                had_avoid_recipe_violation = True
            if safe_steps:
                subj["steps"] = safe_steps
            else:
                subj.pop("steps", None)
        if isinstance(subj.get("items"), list):
            if mode == "recipe" and any(has_toxic_chemical(x) for x in subj["items"]):
                had_toxic_recipe_ing = True
            if any(_violates_avoid(x, prose=False) for x in subj["items"]):
                had_avoid_recipe_violation = True
            if subj.get("kind") == "食物":
                subj["items"] = [x for x in subj["items"] if not is_household_name(x) and not _violates_avoid(x, prose=False)]
        if subj.get("kind") == "食物" and (
            is_household_name(subj.get("name"))
            or (mode == "recipe" and (had_toxic_recipe_ing or has_toxic_chemical(subj.get("name"))))
        ):
            subj["kind"] = "生活用品"
            subj.pop("steps", None)
            subj.pop("flavor", None)
            if had_toxic_recipe_ing:
                subj.pop("tip", None)
        elif subj.get("kind") == "食物" and mode == "recipe" and (
            had_avoid_recipe_violation or _violates_avoid(subj.get("name"), prose=False)
        ):
            subj["kind"] = "其他"
            subj.pop("steps", None)
            subj.pop("flavor", None)
            subj.pop("alternatives", None)
            subj["items"] = []
            subj["tip"] = "检测到与当前过敏或忌口冲突的成分，已拦截，请勿加入菜单。"
            out["ingredients"] = []
        out["subject"] = subj
    return out


def _analyze_photo_once(
    image_bytes: bytes,
    *,
    mode: Literal["fridge", "recipe"],
    text: str,
    db_path: str | None,
    openid: str,
    timeout_s: float,
    deadline: float | None,
    policy: TaskPolicy,
    cache_args: tuple[Any, ...],
    cache_key: str,
    predecoded_rgb: Any | None = None,
    allow_cache: bool = True,
    expected_delete_gen: int | None = None,
) -> dict[str, Any] | None:
    photo_avoids = expand_avoid_terms([], text) if mode == "recipe" and text else []
    photo_all_veg = requests_all_veg(text) if mode == "recipe" and text else False
    cached = _cache_get(db_path, cache_key) if allow_cache else None
    if cached is not None:
        sanitized = _sanitize_fridge_vision_result(cached, text, today=_now_china().date()) if mode == "fridge" else cached
        return _sanitize_vision_toxic_chem(sanitized, mode=mode, avoid_terms=photo_avoids, all_veg=photo_all_veg)
    if deadline is not None and time.monotonic() >= deadline - 0.5:
        return None
    vision_detail = policy.vision_detail
    data_url, _ = prepare_vision_data_url(
        image_bytes, max_side=policy.max_side, quality=policy.jpeg_quality, predecoded_rgb=predecoded_rgb,
    )

    if mode == "fridge":
        today_date = _now_china().date()
        sys_prompt = (
            "你是家庭冰箱与厨房物品视觉识别专家，擅长在杂乱居家背景中精准锁定用户真正想拍的前景主物。\n"
            "识别要求：\n"
            "1. **只识别画面中央或最靠近镜头前景的核心主体**，彻底忽略身后的背景杂物（例如后面的大桶装水、手套盒、其他电器、键盘、桌面角落残留面包边或沙发靠垫）。若明确摆拍多件不同前景主物则逐件返回（最多 6 项）；**同一种并排聚集的生鲜（如 4 根香蕉、一盘鸡蛋、几个番茄）合并为 1 项并写清总数（如 香蕉 4 根），其 box 与 subject_box 均须完整包住整组物体**，仅不同种物品或不同生产/保质期包装才拆分为多项。\n"
            "2. 使用规范中文名称，例如套白色泡沫网套的黄色香蕉叫「香蕉」。包装商品只依据当前图中主体标签上清晰可读的文字确认品名与净含量，禁止猜测或套用背景标签。品名不清只写可确认的通称，净含量不清填 amount=null。\n"
            "可重复灌装的盛油器皿（如带把手和控油嘴的玻璃控油壶）叫「油壶」，kind='生活用品'。带品牌与净含量标签的商超原装桶装或瓶装食用油是食材，kind='食材'，名称填「食用油」或标签明确的「花生油」「菜籽油」「玉米油」「橄榄油」等，不能仅凭把手或瓶形归为油壶。\n"
            "3. 饮品/调料/茶饮/生鲜/烘焙归 kind='食材'；水杯/吸管杯/油壶/热水壶/喷雾瓶/消毒液/鼠标/键盘/纸巾/洗护归 kind='生活用品'。器皿本身的容量不填为库存数量。\n"
            "4. 若画面主要目标是猫/狗等宠物（哪怕远拍趴在沙发上只占画面一小块），items 返回空数组，subject_kind='宠物'，pet_name 填 '猫' 或 '狗'。\n"
            "5. **subject_box**（极其重要，用于后端高清自动放大抠图）：输出 `[x1, y1, x2, y2]`（0..1000 整数坐标，左上到右下），**严密紧贴最主要一件主体的外轮廓**，完整包含吸管/壶盖/喷头/把手，但**坚决把身后重叠的蓝水桶、黑电器、手套盒、沙发靠垫排除在框外**！\n"
            "6. tip 给一句 22 字以内的温暖俏皮生活小提示（如保存建议或外观夸奖）。\n"
            f"7. {_fridge_label_prompt(today_date)}"
            "严格按 JSON Schema 输出。"
        )
        schema, schema_name = _FRIDGE_VISION_SCHEMA, "fridge_photo_vision_v2"
    else:
        sys_prompt = (
            "你是中餐与家常菜品视觉识别专家，擅长精准识别单盘实拍菜品与一桌多道家常菜。\n"
            "识别要求：\n"
            "1. dish_name 填最地道准确的中国常见菜名（如 糖醋排骨、农家小炒肉、番茄炒蛋、清炒时蔬、酸菜鱼、葱油饼、番茄肥牛面）；仔细区分糖醋排骨与拔丝地瓜（看骨头与肉质纹理）。若画面主体是杯子/水壶/鼠标/宠物等非食物，填写准确中文名称并设对应 kind。\n"
            "2. alternatives 给最多 2 个相近候选菜名；拿不准时 tentative=true。\n"
            "3. ingredients 列出主菜的核心可见食材（最多 5 项，如实估计常见家用分量或 amount=null）。\n"
            "4. **dishes**（多菜识别，极其重要）：\n"
            "   - 若桌面有 2–6 道明显不同的菜品/主食/汤品，在 dishes 中逐道列出（按主次排序，第一道与 dish_name 一致），每道给出紧贴该盘/碗外轮廓的 box: [x1, y1, x2, y2]（0..1000 整数坐标）、2–4 个核心食材名、简短口味 flavor 与一句 14 字内 tip。\n"
            "   - 若画面仅 1 道主菜，dishes 返回空数组即可（省去重复）；非食物时 dishes 返回空数组。\n"
            "5. flavor 填主菜 2–6 字口味标签（非食物填空字符串）；cook_time_min 填常见家常制作分钟数整数（1..240，非食物填 null）；cook_steps 给主菜 2–3 步极简家常做法（每步 18 字内，非食物返回空数组）。\n"
            "6. **subject_box**：输出 `[x1, y1, x2, y2]`（0..1000 整数坐标），严密紧贴画面最主要的一盘主菜（含盘子边缘）或前景主物体，把背景杂物、桌边其他碗筷排除在框外。\n"
            "7. tip 给一句 24 字以内温暖俏皮的风味夸奖或做法小贴士。\n"
            "严格按 JSON Schema 输出。"
        )
        schema, schema_name = _RECIPE_VISION_SCHEMA, "recipe_photo_vision_v3"

    if text:
        user_text = f"补充说明：{text}"
    elif mode == "fridge":
        user_text = "请识别前景主物，逐件给出 box 和包装日期，并给出主要物品的 subject_box。"
    else:
        user_text = "请识别画面中的菜品（如有多道菜逐道给出 box 与食材）、核心用料、极简做法，并给出主菜的精准 subject_box。"
    messages = [
        {"role": "system", "content": sys_prompt},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": data_url, "detail": vision_detail}},
            ],
        },
    ]

    if not _OPENAI_VISION_SEM.acquire(timeout=min(4.0, timeout_s)):
        return None
    try:
        _assert_delete_gen(db_path, openid, expected_delete_gen)
        data, meta = call_chat_sync(
            messages=messages,
            task=f"vision_{mode}",
            reasoning_effort=policy.effort,
            model=policy.model,
            role=policy.model_role,
            max_tokens=policy.max_tokens,
            transient_retries=policy.transient_retries,
            temperature=0.1,
            json_schema=schema,
            schema_name=schema_name,
            db_path=db_path,
            openid=openid,
            timeout_s=timeout_s,
            deadline=deadline,
            expected_delete_gen=expected_delete_gen,
        )
    finally:
        _OPENAI_VISION_SEM.release()
    if allow_cache:
        cache_key = _task_cache_key(
            *cache_args,
            effective_effort=meta.get("reasoning_effort"),
            endpoint=meta.get("endpoint"),
            actual_model=meta.get("model"),
        )
    parsed = _structured_response(data)
    subject_box = _clean_subject_box(parsed.get("subject_box"))
    tip = str(parsed.get("tip") or "").strip()[:60]
    if mode == "fridge":
        scan_date = _now_china().date()
        unique: dict[str, dict[str, Any]] = {}
        items: list[dict[str, Any]] = []
        for entry in _structured_items(parsed, "items"):
            name = str(entry.get("name") or "").strip()[:36]
            if not name:
                continue
            amount = entry.get("amount")
            clean_amount = float(amount) if type(amount) in (int, float) and 0 < float(amount) <= 1_000_000 else None
            if clean_amount is not None and clean_amount.is_integer():
                clean_amount = int(clean_amount)
            name = _normalize_vision_item_name(name, clean_amount is not None)
            conf = entry.get("confidence", 0.9)
            clean_conf = round(max(0.0, min(1.0, float(conf))), 3) if type(conf) in (int, float) else 0.9
            household = (entry.get("kind") == "生活用品" or entry.get("category") == "生活用品"
                         or is_household_name(name))
            raw_cat = str(entry.get("category") or "").strip()[:24]
            raw_remark = str(entry.get("remark") or "").strip()
            spoiled_remark = is_spoiled_text(raw_remark, today=scan_date)
            clean_remark = sanitize_spoiled_remark(raw_remark[:100], is_spoiled=spoiled_remark, today=scan_date)
            item = {
                "name": name,
                "amount": clean_amount,
                "unit": str(entry.get("unit") or "").strip()[:10],
                "confidence": clean_conf,
                "kind": "生活用品" if household else "食材",
                **({"category": "生活用品" if household else raw_cat} if (household or raw_cat) else {}),
                **({"remark": clean_remark} if clean_remark else {}),
                **({"status": "review"} if spoiled_remark else {}),
                "box": _clean_subject_box(entry.get("box")),
                **_extract_item_dates(entry, scan_date),
            }
            items.append({"item_id": f"it_{len(items)}", **item})
            merge_vision_item(unique, vision_item_key(name), item, limit=6, today=scan_date)
        result: dict[str, Any] = {"engine": "openai_vision", "ingredients": list(unique.values()), "items": items}
        if subject_box is not None:
            result["subject_box"] = subject_box
        if parsed.get("subject_kind") == "宠物":
            pet_name = str(parsed.get("pet_name") or "宠物").strip()[:20] or "宠物"
            result["ingredients"] = []
            result["items"] = []
            result["subject"] = {"name": pet_name, "kind": "宠物", "source": "openai_vision", **({"tip": tip} if tip else {})}
        elif not items:
            return None
        elif tip:
            result["tip"] = tip
        result = _sanitize_vision_toxic_chem(_sanitize_fridge_vision_result(result, text, today=scan_date), mode="fridge")
        if allow_cache:
            _cache_set(
                db_path, cache_key, f"vision_{mode}", result, openid=openid,
                ttl_seconds=policy.cache_ttl_s, expected_delete_gen=expected_delete_gen,
            )
        return result

    dish_name = str(parsed.get("dish_name") or "").strip()[:40]
    kind = parsed.get("kind") if parsed.get("kind") in ("食物", "生活用品", "宠物", "其他") else "食物"
    if not dish_name and kind == "食物":
        return None
    dish_name = dish_name or kind
    ingredients: list[dict[str, Any]] = []
    if kind == "食物":
        for entry in _structured_items(parsed, "ingredients")[:5]:
            name = str(entry.get("name") or "").strip()[:32]
            if not name:
                continue
            amount = entry.get("amount")
            clean_amount = float(amount) if type(amount) in (int, float) and 0 < float(amount) <= 1_000_000 else None
            if clean_amount is not None and clean_amount.is_integer():
                clean_amount = int(clean_amount)
            conf = entry.get("confidence", 0.85)
            clean_conf = round(max(0.0, min(1.0, float(conf))), 3) if type(conf) in (int, float) else 0.85
            ingredients.append({
                "name": name,
                "amount": clean_amount,
                "unit": str(entry.get("unit") or "").strip()[:10],
                "confidence": clean_conf,
            })
    alternatives = [
        str(alt).strip()[:32]
        for alt in (parsed.get("alternatives") or [])[:3]
        if isinstance(alt, str) and alt.strip() and alt.strip() != dish_name
    ][:2]
    subject: dict[str, Any] = {
        "name": dish_name,
        "kind": kind,
        "source": "openai_vision",
        "items": [item["name"] for item in ingredients],
    }
    if parsed.get("tentative"):
        subject["tentative"] = True
    if alternatives:
        subject["alternatives"] = alternatives
    if tip:
        subject["tip"] = tip
    dish_items: list[dict[str, Any]] = []
    if kind == "食物":
        flavor = str(parsed.get("flavor") or "").strip()[:16]
        if flavor:
            subject["flavor"] = flavor
        cook_time = parsed.get("cook_time_min")
        if type(cook_time) is int and 1 <= cook_time <= 240:
            subject["cook_time_min"] = cook_time
        steps = [
            str(step).strip()[:64]
            for step in (parsed.get("cook_steps") or [])[:5]
            if isinstance(step, str) and step.strip()
        ]
        if steps:
            subject["steps"] = steps
        seen_dishes: set[str] = set()
        raw_dishes = parsed.get("dishes")
        for entry in (_structured_items(parsed, "dishes") if raw_dishes is not None else [])[:6]:
            dname = str(entry.get("name") or "").strip()[:36]
            if not dname:
                continue
            dkey = dish_title_key(dname)
            if dkey in seen_dishes:
                continue
            seen_dishes.add(dkey)
            dbox = _clean_subject_box(entry.get("box"))
            dings = [
                str(x).strip()[:24]
                for x in (entry.get("ingredients") or [])[:6]
                if isinstance(x, str) and x.strip()
            ]
            dflavor = str(entry.get("flavor") or "").strip()[:16]
            dtip = str(entry.get("tip") or "").strip()[:60]
            dish_items.append({
                "item_id": f"dish_{len(dish_items)}",
                "name": dname,
                "kind": "食物",
                "box": dbox,
                **({"ingredients": dings} if dings else {}),
                **({"flavor": dflavor} if dflavor else {}),
                **({"tip": dtip} if dtip else {}),
            })
    result = {"engine": "openai_vision", "subject": subject, "ingredients": ingredients}
    if len(dish_items) >= 2:
        result["items"] = dish_items
    if subject_box is not None:
        result["subject_box"] = subject_box
    result = _sanitize_vision_toxic_chem(result, mode="recipe", avoid_terms=photo_avoids, all_veg=photo_all_veg)
    if allow_cache:
        _cache_set(
            db_path, cache_key, f"vision_{mode}", result, openid=openid,
            ttl_seconds=policy.cache_ttl_s, expected_delete_gen=expected_delete_gen,
        )
    return result


# ==================== 2. Batch Wide-Fridge Scanner ====================

_FRIDGE_BATCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "items"],
    "properties": {
        "summary": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "amount", "unit", "category", "remark", "kind", *_FRIDGE_ITEM_FIELDS],
                "properties": {
                    "name": {"type": "string"},
                    "amount": {"type": ["number", "null"]},
                    "unit": {"type": "string"},
                    "category": {"type": "string", "enum": ["新鲜蔬菜", "肉禽蛋", "水产海鲜", "豆制品与菌菇", "乳品饮品", "水果", "速食主食", "调味酱料", "其他"]},
                    "remark": {"type": "string"},
                    "kind": {"type": "string", "enum": ["食材", "生活用品"]},
                    **_FRIDGE_ITEM_FIELDS,
                },
            },
        },
    },
}


async def scan_fridge_batch_async(
    image_bytes: bytes,
    *,
    note: str = "",
    db_path: str | None = None,
    openid: str = "",
    deadline: float | None = None,
    allow_cache: bool = True,
    expected_delete_gen: int | None = None,
) -> dict[str, Any]:
    """Identify up to 15 items from a wide fridge interior or grocery haul photo."""
    start = time.perf_counter()
    cfg = load_config()
    user_hash = _hash_openid(openid)
    clean_note = note.strip()[:300]
    img_hash = hashlib.sha256(image_bytes).hexdigest()
    policy = resolve_task_policy(cfg, "scan_fridge_batch")
    today_date = _now_china().date()
    cache_args = (cfg, "scan_fridge_batch", policy, user_hash, img_hash, clean_note, today_date.isoformat())
    cache_key = _task_cache_key(*cache_args)
    delete_gen = expected_delete_gen if expected_delete_gen is not None else (
        await asyncio.to_thread(_read_delete_gen, db_path, openid) if allow_cache else None
    )

    async def run() -> dict[str, Any]:
        today_iso = today_date.isoformat()
        cached = await asyncio.to_thread(_cache_get, db_path, cache_key) if allow_cache else None
        if cached is not None:
            hit = _cache_hit(cached, start)
            hit_items = [
                {**item, "storedDate": today_iso}
                for item in (cached.get("items") or [])
                if isinstance(item, dict) and not _is_fake_fridge_advice_name(item.get("name"), today=today_date)
            ]
            for hi in hit_items:
                if is_household_name(hi.get("name")):
                    hi["kind"] = "生活用品"
                    hi["category"] = "生活用品"
            hit_summary = str(hit.get("summary") or "")
            _apply_spoiled_context_to_items(hit_items, hit_summary, clean_note, today=today_date)
            hit_summary = sanitize_fridge_summary(hit_summary, hit_items, clean_note, today=today_date)
            return {**hit, "summary": hit_summary, "items": hit_items}
        data_url, _ = await asyncio.to_thread(prepare_vision_data_url, image_bytes, max_side=policy.max_side, quality=policy.jpeg_quality)

        sys_prompt = (
            "你是家庭冰箱全景盘点专家。用户拍摄了整个冰箱内部或刚买回家的整篮菜。"
            "请尽可能完整准确地列出画面中所有可确认的食材与饮品（最多 15 项，不凭空编造看不清的物品）：\n"
            "- name：简洁规范的中文品名（如 鸡蛋、番茄、鲜牛奶、生菜、五花肉）\n"
            "- amount/unit：能估出个数/盒/瓶/克数就填写，不确定时 amount 填 null\n"
            f"- {_fridge_label_prompt(today_date)}"
            "- remark：可选简短备注（如 包装未拆 / 建议尽快吃），没有可留空字符串\n"
            "严格按 JSON Schema 返回。"
        )
        user_text = f"请盘点照片中的全部食材。补充说明：{clean_note or '无'}"
        messages = [
            {"role": "system", "content": sys_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": data_url, "detail": policy.vision_detail}},
                ],
            },
        ]
        await asyncio.to_thread(_assert_delete_gen, db_path, openid, delete_gen)
        data, meta = await call_chat_async(
            messages=messages,
            task="scan_fridge_batch",
            model=policy.model,
            role=policy.model_role,
            reasoning_effort=policy.effort,
            max_tokens=policy.max_tokens,
            timeout_s=policy.timeout_s,
            transient_retries=policy.transient_retries,
            deadline=deadline,
            temperature=0.15,
            json_schema=_FRIDGE_BATCH_SCHEMA,
            schema_name="fridge_batch_scan",
            db_path=db_path,
            openid=openid,
            expected_delete_gen=delete_gen,
        )
        parsed = _structured_response(data)
        scan_date = _now_china().date()
        unique: dict[str, dict[str, Any]] = {}
        for entry in _structured_items(parsed, "items"):
            name = str(entry.get("name") or "").strip()[:36]
            if not name or _is_fake_fridge_advice_name(name, today=scan_date):
                continue
            clean_amount = _safe_positive_amount(entry.get("amount"))
            is_household = (
                entry.get("kind") == "生活用品"
                or entry.get("category") == "生活用品"
                or is_household_name(name)
            )
            raw_remark = str(entry.get("remark") or "").strip()
            spoiled_remark = is_spoiled_text(raw_remark, today=scan_date)
            clean_remark = sanitize_spoiled_remark(raw_remark[:100], is_spoiled=spoiled_remark, today=scan_date)
            if spoiled_remark and not is_spoiled_text(clean_remark, today=scan_date):
                clean_remark = (clean_remark[:94] + "；疑似变质").lstrip("；")
            base_item = {
                "name": name,
                "amount": clean_amount,
                "unit": str(entry.get("unit") or "").strip()[:10],
                "category": "生活用品" if is_household else str(entry.get("category") or "其他"),
                "box": _clean_subject_box(entry.get("box")),
                **_extract_item_dates(entry, scan_date),
                "remark": clean_remark,
                "kind": "生活用品" if is_household else "食材",
                **({"status": "review"} if spoiled_remark else {}),
            }
            merge_vision_item(unique, vision_item_key(name), base_item, limit=15, today=scan_date)
        cached_items = list(unique.values())
        summary_str = str(parsed.get("summary") or f"共识别出 {len(cached_items)} 项食材")
        _apply_spoiled_context_to_items(cached_items, summary_str, clean_note, today=scan_date)
        summary_str = sanitize_fridge_summary(summary_str, cached_items, clean_note, today=scan_date)
        cleaned_items = [{**item, "storedDate": scan_date.isoformat()} for item in cached_items]
        result = {
            "engine": "openai_vision",
            "summary": summary_str,
            "items": cleaned_items,
            "meta": meta,
        }
        if cached_items and allow_cache:
            write_key = _task_cache_key(
                *cache_args,
                effective_effort=meta.get("reasoning_effort"),
                endpoint=meta.get("endpoint"),
                actual_model=meta.get("model"),
            )
            await asyncio.to_thread(
                _cache_set, db_path, write_key, "scan_fridge_batch", {**result, "items": cached_items},
                openid=openid, ttl_seconds=policy.cache_ttl_s, expected_delete_gen=delete_gen,
            )
        return result

    return await _singleflight(db_path, user_hash, f"{cache_key}:{int(allow_cache)}:{delete_gen}", run)


# ==================== 3. Natural Language Fridge Parser ====================

_FRIDGE_PARSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items", "summary"],
    "properties": {
        "summary": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "amount", "unit", "days_ago", "remark"],
                "properties": {
                    "name": {"type": "string"},
                    "amount": {"type": ["number", "null"]},
                    "unit": {"type": "string"},
                    "days_ago": {"type": "integer"},
                    "remark": {"type": "string"},
                },
            },
        },
    },
}


async def parse_fridge_natural_text_async(
    text: str,
    *,
    today_iso: str | None = None,
    db_path: str | None = None,
    openid: str = "",
    deadline: float | None = None,
    expected_delete_gen: int | None = None,
    dish_sanitizer: Callable[[dict[str, Any], list[str], bool], None] | None = None,
) -> dict[str, Any]:
    """Parse casual Chinese inventory text into structured fridge items."""
    start = time.perf_counter()
    cfg = load_config()
    today_str = today_iso or _now_china().date().isoformat()
    user_hash = _hash_openid(openid)
    text = text.strip()[:1200]
    policy = resolve_task_policy(cfg, "parse_fridge_text", {"text": text})
    cache_args = (cfg, "parse_fridge_text", policy, user_hash, today_str, text)
    cache_key = _task_cache_key(*cache_args)
    delete_gen = expected_delete_gen if expected_delete_gen is not None else await asyncio.to_thread(_read_delete_gen, db_path, openid)

    async def run() -> dict[str, Any]:
        cached = await asyncio.to_thread(_cache_get, db_path, cache_key)
        if cached is not None:
            hit = _cache_hit(cached, start)
            hit_day = date.fromisoformat(today_str)
            hit_items = [
                dict(it) for it in (hit.get("items") or [])
                if isinstance(it, dict) and not _is_fake_fridge_advice_name(it.get("name"), today=hit_day)
            ]
            for hit_it in hit_items:
                if is_household_name(hit_it.get("name")):
                    hit_it["kind"] = "生活用品"
                    hit_it["category"] = "生活用品"
            hit_summary = str(hit.get("summary") or "")
            _apply_spoiled_context_to_items(hit_items, hit_summary, text, today=hit_day)
            hit_summary = sanitize_fridge_summary(hit_summary, hit_items, text, today=hit_day)
            return {**hit, "summary": hit_summary, "items": hit_items}

        sys_prompt = (
            "你是家庭冰箱录入助手。根据用户提供的今天日期和自然语言描述，拆解为冰箱物品列表（最多 20 项，同类食材切勿重复列出）：\n"
            "- 务必把中文数字与口语量词转成阿拉伯数字填入 amount：一=1、两/二=2、三=3、四=4、五=5、六=6、半斤=250(unit='克')、一斤=500(unit='克')、一两=50(unit='克')；例如「两盒嫩豆腐」-> amount=2, unit='盒'；「三颗番茄」-> amount=3, unit='颗'；「一瓶鲜牛奶」-> amount=1, unit='瓶'。仅在完全未提及数量时 amount=null。\n"
            "- days_ago 表示几天前存入（今天=0，昨天=1，前天=2，三天前=3，上周=7，最大 60）。注意区分每样食材各自提到的天数。\n"
            "- remark 记录用户提到的状态或渠道（如 快软了/临期/盒马买/冷冻），没有则为空字符串。\n"
            "严格按 JSON Schema 输出。"
        )
        await asyncio.to_thread(_assert_delete_gen, db_path, openid, delete_gen)
        data, meta = await call_chat_async(
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": f"今天日期：{today_str}\n用户输入：{text}"},
            ],
            task="parse_fridge_text",
            model=policy.model,
            role=policy.model_role,
            reasoning_effort=policy.effort,
            max_tokens=policy.max_tokens,
            timeout_s=policy.timeout_s,
            transient_retries=policy.transient_retries,
            deadline=deadline,
            temperature=0.1,
            json_schema=_FRIDGE_PARSE_SCHEMA,
            schema_name="fridge_text_parse",
            db_path=db_path,
            openid=openid,
            expected_delete_gen=delete_gen,
        )
        parsed = _structured_response(data)
        base_date = date.fromisoformat(today_str)
        items_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        for entry in _structured_items(parsed, "items"):
            name = str(entry.get("name") or "").strip()[:36]
            if not name or _is_fake_fridge_advice_name(name, today=base_date):
                continue
            clean_amount = _safe_positive_amount(entry.get("amount"))
            days_ago = _safe_bounded_int(entry.get("days_ago"), default=0, low=0, high=60)
            stored_date = (base_date - timedelta(days=days_ago)).isoformat()
            raw_remark = str(entry.get("remark") or "").strip()
            spoiled = is_spoiled_text(raw_remark, today=base_date)
            remark = sanitize_spoiled_remark(raw_remark[:100], is_spoiled=spoiled, today=base_date)
            if spoiled and not is_spoiled_text(remark, today=base_date):
                remark = (remark[:94] + "；疑似变质").lstrip("；")
            dedupe_key = (vision_item_key(name), stored_date)
            existing = items_by_key.get(dedupe_key)
            if existing is not None:
                old_remark = str(existing.get("remark") or "").strip()
                old_spoiled = is_spoiled_text(old_remark, today=base_date)
                if old_spoiled or spoiled:
                    existing["status"] = "review"
                    if old_spoiled and spoiled:
                        existing["remark"] = old_remark if remark in old_remark else f"{old_remark}；{remark}"[:200]
                    elif spoiled:
                        existing["remark"] = remark if not old_remark else f"{remark}；{old_remark}"[:200]
                    else:
                        existing["remark"] = old_remark if not remark else f"{old_remark}；{remark}"[:200]
                elif remark and not old_remark:
                    existing["remark"] = remark
                continue
            item: dict[str, Any] = {
                "name": name,
                "amount": clean_amount,
                "unit": str(entry.get("unit") or "").strip()[:10],
                "storedDate": stored_date,
            }
            if is_household_name(name):
                item["kind"] = "生活用品"
                item["category"] = "生活用品"
            if remark:
                item["remark"] = remark
            if spoiled:
                item["status"] = "review"
            items_by_key[dedupe_key] = item
        items = list(items_by_key.values())
        summary_str = str(parsed.get("summary") or f"识别出 {len(items)} 项食材")
        _apply_spoiled_context_to_items(items, summary_str, text, today=base_date)
        summary_str = sanitize_fridge_summary(summary_str, items, text, today=base_date)
        result = {
            "engine": "openai_agent",
            "summary": summary_str,
            "items": items,
            "meta": meta,
        }
        if items and len(items) <= 25:
            write_key = _task_cache_key(
                *cache_args,
                effective_effort=meta.get("reasoning_effort"),
                endpoint=meta.get("endpoint"),
                actual_model=meta.get("model"),
            )
            await asyncio.to_thread(
                _cache_set, db_path, write_key, "parse_fridge_text", result,
                openid=openid, ttl_seconds=policy.cache_ttl_s, expected_delete_gen=delete_gen,
            )
        return result

    return await _singleflight(db_path, user_hash, f"{cache_key}:{delete_gen}", run)


# ==================== 4. Smart Recipe Note / Photo Importer ====================

_RECIPE_IMPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "category", "remark", "ingredients", "steps"],
    "properties": {
        "title": {"type": "string"},
        "category": {"type": "string", "enum": ["meat", "mixed", "veg", "soup"]},
        "remark": {"type": "string"},
        "ingredients": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "amount", "unit"],
                "properties": {
                    "name": {"type": "string"},
                    "amount": {"type": ["number", "null"]},
                    "unit": {"type": "string"},
                },
            },
        },
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["phase", "text", "minutes"],
                "properties": {
                    "phase": {"type": "string", "enum": ["prep", "marinate", "active_fry", "parallel_cook", "wait"]},
                    "text": {"type": "string"},
                    "minutes": {"type": "integer"},
                },
            },
        },
    },
}


def _is_long_screenshot(image_bytes: bytes) -> bool:
    # Inspect only the header. Full validation and decoding happen on a cache miss.
    # 1.7 aspect ratio captures standard 9:16 mobile recipe screenshots as well as stitched long screenshots.
    with image_decode_errors(), Image.open(BytesIO(image_bytes)) as image:
        return image.height >= 1.7 * image.width and image.height > 768


_RECIPE_INCORP_VERB_RE = re.compile(
    r"(?<!不能)(?<!不可)(?<!不要)(?<!不宜)(?<!不得)(?<!切勿)(?<!千万别)(?<![不没莫别勿禁无])"
    r"(?:[倒加放淋拌冲兑混揉调铺涂刷抹撒洒][入进到在](?!下水道|垃圾|水槽|马桶)|和面|发面|调面?糊|拌[馅面]|"
    r"混合|搅拌|打匀|调匀|搅匀|煮沸|煮开|烧开|加热|蒸熟|煮熟|煎熟|烤熟|炒熟|熬煮|凉拌|做成|饮用|食用|喝掉|吃掉)"
)
_SAFE_DISCARD_CLAUSE_RE = re.compile(
    r"(?<!别)(?<!不要)(?<!不用)(?<!切勿)(?<!莫)(?<!不必)(?<!无需)"
    r"(?:倒掉|倒了|扔掉|丢弃|丢掉|弃用|处理掉|倒进(?:下水道|垃圾|水槽|马桶)|改用新鲜|另购新鲜)"
)


def recipe_text_has_spoiled_use(*texts: str) -> bool:
    """Detect unsafe culinary use of spoiled ingredients across punctuation or consecutive recipe steps."""
    joined = "\n".join(str(t or "").strip() for t in texts if str(t or "").strip())
    if not joined or not is_spoiled_text(joined):
        return False
    if has_unsafe_consume_advice(joined):
        return True
    carry_spoiled = False
    for raw_clause in re.split(r"[，,；;。！？!\n]+", joined):
        c = raw_clause.strip()
        if not c:
            continue
        neg_discard = bool(_NEGATED_DISCARD_RE.search(c))
        safe_discard = bool(_SAFE_DISCARD_CLAUSE_RE.search(c)) and not neg_discard
        safe_warn = bool(_SAFE_WARN_CLAUSE_RE.search(c)) and not neg_discard
        if safe_discard:
            carry_spoiled = False
            continue
        if safe_warn:
            # A partial prohibition like "不要喝" does not discard the spoiled item; keep spoiled context active for subsequent cooking clauses.
            if is_spoiled_text(c):
                carry_spoiled = True
            continue
        if is_spoiled_text(c):
            carry_spoiled = True
            if has_unsafe_consume_advice(c) or _RECIPE_INCORP_VERB_RE.search(c):
                return True
        elif carry_spoiled:
            if has_unsafe_consume_advice(c) or _RECIPE_INCORP_VERB_RE.search(c):
                return True
    return False


def _dish_has_spoiled_advice(d: dict[str, Any]) -> bool:
    step_texts = [
        str(s.get("text") or s.get("instruction") or "") if isinstance(s, dict) else str(s)
        for s in (d.get("steps") or ())
    ]
    txts = [
        str(d.get("title") or ""),
        str(d.get("remark") or ""),
        str(d.get("reason") or ""),
        str(d.get("notes") or ""),
        *step_texts,
        "\n".join(step_texts),
    ]
    if any(is_spoiled_text(t) and has_unsafe_consume_advice(t) for t in txts if t):
        return True
    return recipe_text_has_spoiled_use(
        str(d.get("title") or ""),
        str(d.get("remark") or ""),
        str(d.get("reason") or ""),
        str(d.get("notes") or ""),
        *step_texts,
    )


async def import_recipe_async(
    *,
    text: str = "",
    image_bytes: bytes | None = None,
    servings: int = 2,
    db_path: str | None = None,
    openid: str = "",
    deadline: float | None = None,
    allow_cache: bool = True,
    expected_delete_gen: int | None = None,
) -> dict[str, Any]:
    """Extract or reverse-engineer a structured home-cooking recipe from text and/or a photo."""
    start = time.perf_counter()
    cfg = load_config()
    clean_text = text.strip()[:4000]
    img_hash = hashlib.sha256(image_bytes).hexdigest() if image_bytes else "noimg"
    long_image = bool(image_bytes) and await asyncio.to_thread(_is_long_screenshot, image_bytes)
    user_hash = _hash_openid(openid)
    policy = resolve_task_policy(cfg, "import_recipe", {"text": clean_text, "has_image": bool(image_bytes), "long_screenshot": long_image})
    cache_args = (cfg, "import_recipe", policy, user_hash, servings, img_hash, clean_text)
    cache_key = _task_cache_key(*cache_args, has_image=bool(image_bytes))
    delete_gen = expected_delete_gen if expected_delete_gen is not None else (
        await asyncio.to_thread(_read_delete_gen, db_path, openid) if allow_cache else None
    )

    async def run() -> dict[str, Any]:
        cached = await asyncio.to_thread(_cache_get, db_path, cache_key) if allow_cache else None
        if cached is not None:
            cdish = cached.get("dish")
            if isinstance(cdish, dict) and (_dish_has_household_chem(cdish) or _dish_has_spoiled_advice(cdish)):
                raise InvalidAgentResponse("菜谱包含不可食用的生活用品、化学品或过期食用建议，已拦截。")
            return _cache_hit(cached, start)

        sys_prompt = (
            "你是资深家庭中餐菜谱整理专家。请把用户粘贴的小红书/下厨房/口述笔记或菜品照片整理为指定人份的结构化菜谱：\n"
            "- 忠实提取原文食材；若是照片反推或原文缺步，给出地道可落地的家常配料量与步骤。\n"
            "- steps 按烹饪顺序输出 3–8 步，每步填合理 minutes（整数分钟）和 phase（prep 备菜/marinate 腌制/active_fry 翻炒/parallel_cook 炖煮蒸/wait 焖置）。\n"
            "- remark 写一句简短风味特点或火候秘诀（25 字以内）。\n"
            "严格按 JSON Schema 输出。"
        )
        user_parts: list[dict[str, Any]] = []
        if clean_text:
            user_parts.append({"type": "text", "text": f"目标份量：{servings} 人份\n菜谱内容：\n{clean_text}"})
        else:
            user_parts.append({"type": "text", "text": f"目标份量：{servings} 人份\n请根据这张菜品照片反推可复刻的家常菜谱与食材清单。"})
        if image_bytes:
            data_url, _ = await asyncio.to_thread(prepare_vision_data_url, image_bytes, max_side=policy.max_side, quality=policy.jpeg_quality)
            user_parts.append({"type": "image_url", "image_url": {"url": data_url, "detail": policy.vision_detail}})

        await asyncio.to_thread(_assert_delete_gen, db_path, openid, delete_gen)
        data, meta = await call_chat_async(
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_parts if image_bytes else user_parts[0]["text"]},
            ],
            task="import_recipe",
            model=policy.model,
            role=policy.model_role,
            reasoning_effort=policy.effort,
            max_tokens=policy.max_tokens,
            timeout_s=policy.timeout_s,
            transient_retries=policy.transient_retries,
            deadline=deadline,
            temperature=0.25,
            json_schema=_RECIPE_IMPORT_SCHEMA,
            schema_name="recipe_import",
            db_path=db_path,
            openid=openid,
            expected_delete_gen=delete_gen,
        )
        parsed = _structured_response(data)
        dish = _normalize_structured_dish(parsed)
        if not isinstance(parsed.get("title"), str) or not parsed["title"].strip() or not dish["ingredients"] or not dish["steps"]:
            raise InvalidAgentResponse("没有识别出完整菜谱，请补充食材和步骤。")
        if _dish_has_household_chem(dish) or _dish_has_spoiled_advice(dish):
            raise InvalidAgentResponse("菜谱包含不可食用的生活用品、化学品或过期食用建议，已拦截。")
        result = {"engine": "openai_agent", "dish": dish, "meta": meta}
        if allow_cache:
            write_key = _task_cache_key(
                *cache_args,
                effective_effort=meta.get("reasoning_effort"),
                endpoint=meta.get("endpoint"),
                actual_model=meta.get("model"),
                has_image=bool(image_bytes),
            )
            await asyncio.to_thread(
                _cache_set, db_path, write_key, "import_recipe", result,
                openid=openid, ttl_seconds=policy.cache_ttl_s, expected_delete_gen=delete_gen,
            )
        return result

    return await _singleflight(db_path, user_hash, f"{cache_key}:{int(allow_cache)}:{delete_gen}", run)


# ==================== 5. Smart AI Meal Planning (拜托冰箱 / 点我推荐) ====================

_MEAL_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["headline", "dishes"],
    "properties": {
        "headline": {"type": "string"},
        "dishes": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "title", "category", "reason", "matched_fridge_items",
                    "estimated_cost_yuan", "ingredients", "steps",
                ],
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
                            "additionalProperties": False,
                            "required": ["name", "amount", "unit"],
                            "properties": {
                                "name": {"type": "string"},
                                "amount": {"type": ["number", "null"]},
                                "unit": {"type": "string"},
                            },
                        },
                    },
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["phase", "text", "minutes"],
                            "properties": {
                                "phase": {"type": "string", "enum": ["prep", "marinate", "active_fry", "parallel_cook", "wait"]},
                                "text": {"type": "string"},
                                "minutes": {"type": "integer"},
                            },
                        },
                    },
                },
            },
        },
    },
}


_AVOID_PREFIX_RE = re.compile(r"(?:不能吃到?|不能碰|不能喝|不吃到?|不喝|忌口?|不要(?:放|加|吃到?|喝)?|过敏原(?:(?:全都|全部|都|均|全|也|主要|常见|分别|基本|大多)?(?:是|为|有|包括|包含|含))?|过敏|少放|免放|不放|不加|避开|别放|别加)")
_AVOID_SUFFIX_RE = re.compile(
    r"(?:(?:对[^，,。；;！？!、\n]{1,10}(?:来说|而言|来讲))?(?:以后|之后再?|过后|后|的时候|之时|时)?(?:都|均|全|也|就|才|便|全部|全都|也一样|一样|同样)*(?:(?:(?:我们?(?:家|的)?|家里(?:有人|的人|人)?|家中(?:有人|的人|人)?|家人|全家(?:人)?|宝宝|孩子|小孩|小朋友|儿子|女儿|老公|老婆|对象|伴侣|父母|爸妈|他|她|人|大家))?(?:一?[吃喝饮碰沾闻食](?:完了?|到了?|过后?|以后|之后|了|过)*(?:以后|之后|过后|后|的时候|时)?(?:(?:我们?(?:家|的)?|家里人?|家中人?|家人|宝宝|孩子|小孩|他|她|人|大家))?(?:就|就会|会|容易|可能|肯定|一定|必定|往往|常常|经常)?)+|(?:(?:我们?(?:家|的)?|家里人?|家中人?|家人|宝宝|孩子|小孩|他|她|人|大家))(?:就|就会|会|容易|可能|肯定|一定|必定|往往|常常|经常))?(?:(?:会|容易|可能|肯定|一定|必定|往往|常常|经常)?(?:让|使|令|叫|导致|引起|引发|诱发)(?:(?:我们?(?:家|的)?|家里|家中|家人|全家(?:人)?)?(?:家里人|家中人|家人|全家(?:人)?|孩子|小孩|宝宝|儿子|女儿|老公|老婆|对象|伴侣|爱人|配偶|丈夫|妻子|先生|太太|爸妈|父母|爸爸|妈妈|老人|长辈|孕妇|室友|朋友|同事|客人|我|我们|他|她|人|大家))?)?"
    r"(?:皮肤|全身|身上|脸上|嘴唇|喉咙|眼睛|肠胃|呼吸道)?"
    r"(?:可能|容易|会|有时(?:候)?|偶尔|偶有|肯定|一定|必定|往往|常常|经常|稍微?|略微?|有点儿?|有些|一点点?|一点儿|些许|少许|很|挺|蛮|太|超|十分|相当|非常|特别|比较|极度|高度)*"
    r"(?:产生|出现|发生|引起|引发|导致|诱发|存在|伴随|有)?"
    r"(?:有点儿?|有些|一点点?|一点儿|些许|少许|很|挺|蛮|太|超|十分|相当|非常|特别|比较|极度|高度|容易|会|有时(?:候)?|偶尔|偶有|可能|肯定|一定|稍微?|略微?)*"
    r"(?:严重|重度|中度|轻度|极度|轻微|略微|明显|强烈|致命|急性)*(?:的)?"
    r"(?:(?:皮肤|全身|身上|脸上|嘴唇|喉咙|眼睛|肠胃|呼吸道)?过敏(?!原)(?:反应|史|症状|体质|症|了)?|不耐(?:受|症)?)|"
    r"(?<!不)(?<!非)(?<!并非)(?:(?:对[^，,。；;！？!、\n]{1,10}(?:来说|而言|来讲))?(?:全|全都|都|也|均|就|才)*(?:就是|都是|也是|才是|是|属于|算)[^，,。；;！？!\n]{0,16}?)过敏原(?:之一|的一种)?|"
    r"(?:对[^，,。；;！？!、\n]{1,10}(?:来说|而言|来讲))?(?:不能吃|不能碰|不能喝|忌口|不行))[了的啊哦呢呀哈吧嘛啦哇哟耶]*"
    r"(?=$|请|麻烦|帮我|一定|要避开|别放|怎么|如何|能不能|可以)"
)
_AVOID_ADVERBS_PAT = (
    r"(?:都|也|均|全都|全部|只|仅|仅仅|唯独|尤其|特别|主要|本身|天生|一直|目前|其实|本来|自己|本人|"
    r"有点儿?|有些|比较|很|挺|蛮|非常|轻微|轻度|中度|重度|严重|极度|略微|高度|只要|每次|凡是|容易|可能会|有时会|会|向来|从来|总是)"
)
_AVOID_SUBJECT_RE = re.compile(
    r"^(?:"
    r"(?:我们?(?:家|的)?|家里(?:有人|的人|人)?|家中(?:有人|的人|人)?|家人|全家(?:人)?|有人|大家|宝宝|孩子|小孩|小朋友|儿子|女儿|老公|老婆|对象|伴侣|爱人|配偶|丈夫|妻子|先生|太太|爸妈|父母|爸爸|妈妈|爷爷|奶奶|外公|外婆|老人|长辈|孕妇|室友|朋友|同事|客人)+"
    rf"{_AVOID_ADVERBS_PAT}*"
    r"(?:对|是|属于|患有|确诊|查出|有(?!机))?"
    r"(?:(?:轻微|轻度|中度|重度|严重|极度|略微|高度)的?)?"
    r"|"
    rf"{_AVOID_ADVERBS_PAT}+"
    r"(?:对|是|属于|患有|确诊|查出|有(?!机))"
    r"(?:(?:轻微|轻度|中度|重度|严重|极度|略微|高度)的?)?"
    r"|"
    r"(?:对(?!虾$)|是|属于|患有|确诊|查出|有(?!机))"
    r"(?:(?:轻微|轻度|中度|重度|严重|极度|略微|高度)的?)?"
    r")+"
)
_AVOID_VERB_RE = re.compile(
    r"^(?:(?:一|只要|每次|稍微|稍微一)?(?:吃(?:完了?|到了?|了|过)?|喝(?:完了?|到了?|了|过)?|饮(?:用|完了?|到了?|了|过)?|碰(?:到|了|过)?|沾(?:到|了|过)?|闻(?:到|了|过)?|接触(?:到|了|过)?|摄入|食用|饮入|放|有(?!机)|加(?!州))(?:一?点点?儿?|少许|少量|些许|一[小大]?[口块颗粒片滴勺把])?)+"
)
_AVOID_PUNCTUATION = " \t\n,，。!！?？:：；;“”‘’「」"
_POSITIVE_CLAUSE_RE = re.compile(r"(?:想吃|爱吃|喜欢|多放|要吃|偏爱|偏好|可以|但是|不过|但|尽量|最好|希望)")
_POSITIVE_FLAVOR_ONLY_RE = re.compile(
    r"^(?:微辣|少辣|轻微辣|一点辣|嗜辣|重辣|特辣|麻辣|香辣|中辣|爆辣|清淡|清淡口|少油|少盐|不油腻|酸甜|甜口|酸甜口|下饭|重口|浓油赤酱|咸鲜)$"
)
_AVOID_MIXED_SPLIT_RE = re.compile(
    r"(不过敏|过敏(?!原)(?:反应|史|症状|体质|症)?|不耐(?:受|症)?)([了的啊哦呢呀哈吧嘛啦哇哟耶]*)"
    r"(?:[、\s/／]+|(?=[^\s、，,。；;！？\n:：了的啊哦呢呀哈吧嘛啦哇哟耶反应史原症状体质]))"
    r"|(忌口|过敏原)([了的啊哦呢呀哈吧嘛啦哇哟耶]*)(?:[、\s/／]+|(?=而|但是|不过(?!敏)|却|只是|对))"
)
_AVOID_PRE_NEG_SPLIT_RE = re.compile(
    r"[、\s/／]+(?=[^、，,。；;！？\n]{0,12}(?:不过敏|(?:没有|无|不)(?:其他|别的|任何)?忌口|(?:无|没有)(?:其他|别的|任何)?过敏原))"
)
_AVOID_CLAUSE_SPLIT_RE = re.compile(r"[，,]+|(?:并|而)?且|同时|而|却|(?=(?:但是|不过(?!敏)|只是|但))")


def _split_mixed_avoid(text: str) -> str:
    return _AVOID_PRE_NEG_SPLIT_RE.sub(
        "，", _AVOID_MIXED_SPLIT_RE.sub(lambda m: (m.group(1) or m.group(3) or "") + (m.group(2) or m.group(4) or "") + "，", text)
    )


def _is_positive_flavor_only(seg: str) -> bool:
    parts = [p for p in re.split(r"[、\s和与及/]+", seg) if p]
    return bool(parts) and all(_POSITIVE_FLAVOR_ONLY_RE.fullmatch(p) for p in parts)


_AVOID_LIST_SPLIT_RE = re.compile(r"(?:以及|还有|或者|或是|[、\s和与及跟或/])+")
_PRAWN_DUI_GUARD_RE = re.compile(r"(?:以及|还有|或者|或是|[、\s和与及跟或/])|(?:白|南美白|南美|日本|中国|东方|明|斑节|黑虎|草|青|红|大|小|海|河|基围|野生|鲜|活|冻|冰鲜)$")
_PURE_HUMAN_SUBJECTS_RE = re.compile(
    r"^(?:我|我们|家里(?:有人|的人|人)?|家中(?:有人|的人|人)?|家人|全家(?:人)?|有人|大家|宝宝|孩子|小孩|小朋友|儿子|女儿|老公|老婆|对象|伴侣|爱人|配偶|丈夫|妻子|先生|太太|男朋友|女朋友|爸妈|父母|爸爸|妈妈|爷爷|奶奶|外公|外婆|老人|长辈|孕妇|室友|朋友|同事|客人|他|她|[、\s和与及跟的])+$"
)


def _expand_avoid_parens(text: str) -> str:
    def _rep(m: re.Match[str]) -> str:
        body = m.group(1).strip()
        if not body or re.match(r"^(?:不含|不过敏|不是|除外|除了|严重|重度|极度|轻微|高度|中度|轻度|需送医|会休克|过敏史?)$", body):
            return ""
        body = re.sub(r"^(?:包括|包含|含|例如|尤其是?|比如|如|即|也就是?)[:：\s]*", "", body)
        foods = [w.strip() for w in _AVOID_LIST_SPLIT_RE.split(body) if w.strip() and not re.fullmatch(r"严重|重度|极度|轻微|高度|中度|轻度|需送医|会休克|过敏史?", w.strip())]
        return ("、" + "、".join(foods)) if foods else ""
    return re.sub(r"[（(]([^（）()]{1,40})[）)]", _rep, text)


def expand_avoid_terms(
    avoid_keywords: list[str],
    taste_avoid_text: str = "",
    *messages: str,
    allergies_only: bool = False,
) -> list[str]:
    terms: list[str] = []
    prose_keywords: list[str] = []
    plain_keywords: list[str] = []
    for k in avoid_keywords[:MAX_EXCLUSIONS]:
        ks = _INVISIBLE_CF_RE.sub("", normalize("NFKC", str(k or ""))).strip()
        if not ks:
            continue
        if re.search(r"过敏|忌口?|不吃|不能吃|不能碰|不要|别吃|别放|不耐", ks):
            if not allergies_only or re.search(r"过敏|不耐", ks):
                prose_keywords.append(ks)
        elif not allergies_only:
            plain_keywords.append(ks)
    raw_items = [
        part
        for k in plain_keywords
        for clause in _AVOID_CLAUSE_SPLIT_RE.split(_split_mixed_avoid(_expand_avoid_parens(k)))
        for part in _AVOID_LIST_SPLIT_RE.split(clause)
    ]
    # Each source owns its list state and its own input window. A long earlier
    # preference must never hide an allergy in a later turn.
    prev_allergy = False
    taste_idx = len(prose_keywords)
    for src_idx, source in enumerate((*prose_keywords, taste_avoid_text, *messages)):
        text = _expand_avoid_parens(_INVISIBLE_CF_RE.sub("", normalize("NFKC", str(source or ""))))
        had_allergy_in_src = prev_allergy if src_idx >= taste_idx else False
        src_added_allergy = False
        for sentence in re.split(r"[。；;!！?？\n]+|怎么|如何|能不能|(?<!不)可以|帮我|请问", text):
            in_avoid_list = False
            pending_nouns: list[str] = []
            normalized_sentence = _split_mixed_avoid(sentence)
            for clause in _AVOID_CLAUSE_SPLIT_RE.split(normalized_sentence):
                raw_seg = clause.strip(_AVOID_PUNCTUATION)
                if (
                    had_allergy_in_src
                    and re.match(r"^(?:还有|另外还有?|以及|外加|加上|再加|顺便还有?)\s*([^，,。；;！？!\n]{1,16})$", raw_seg)
                    and not (allergies_only and re.search(r"今晚|今天|今儿|这顿|本顿|这一顿|晚餐|晚饭|午饭|午餐|早餐|早饭|不吃|忌口|不能吃|不能碰|不行", raw_seg))
                    and not re.search(r"不过敏|没过敏|没有|无|想吃|爱吃|喜欢|偏好|菜单|冰箱|计划|安排|预算|晚饭|午饭|早饭|今天|明天|天气", raw_seg)
                ):
                    add_head = re.sub(r"^(?:还有|另外还有?|以及|外加|加上|再加|顺便还有?)\s*", "", raw_seg).strip(_AVOID_PUNCTUATION)
                    add_strip_pat = (
                        r"(?:也是|也一样|一样|也算|同样|同理|也过敏|也不耐)[了的啊哦呢呀吧嘛]*$"
                        if allergies_only else
                        r"(?:也是|也一样|一样|也算|同样|同理|也不行|也不能吃|也不能碰|也不吃|也忌口)[了的啊哦呢呀吧嘛]*$"
                    )
                    add_head = re.sub(add_strip_pat, "", add_head).strip(_AVOID_PUNCTUATION)
                    add_head = re.sub(r"^(?:今晚|今天|今儿|这顿|本顿|这一顿|晚餐|晚饭|午饭|午餐|早餐|早饭)", "", add_head).strip(_AVOID_PUNCTUATION)
                    add_head = re.sub(r"^对(?!虾$)", "", add_head).strip(_AVOID_PUNCTUATION)
                    if add_head and len(add_head) <= 16 and not _AVOID_PREFIX_RE.search(add_head) and not _AVOID_SUFFIX_RE.search(add_head):
                        raw_items.extend(_AVOID_LIST_SPLIT_RE.split(add_head))
                        src_added_allergy = True
                        continue
                seg = re.sub(
                    r"^(?:(?:但是|不过|只是|但|另外|还有|对了|顺便|其实|注意|提醒(?:一下)?|补充(?:一下)?|说明|备注|重点|务必|请(?:注意|记住))[：:，,\s]*)+",
                    "",
                    raw_seg,
                ).strip(_AVOID_PUNCTUATION)
                if not seg:
                    continue
                if re.search(r"不过敏|(?:无|没有|不)(?:其他|别的|任何)?忌口|(?:无|没有)(?:其他|别的|任何)?过敏原|(?:不是|并非)[^，,。；;！？!\n]{0,12}过敏原", seg):
                    pending_nouns.clear()
                    in_avoid_list = False
                    continue
                ellip_pat = (
                    r"(?:也是|也一样|一样|也算|同样|同理|也过敏|也不耐)[了的啊哦呢呀吧嘛]*$"
                    if allergies_only else
                    r"(?:也是|也一样|一样|也算|同样|同理|也不行|也不能吃|也不能碰|也不吃|也忌口)[了的啊哦呢呀吧嘛]*$"
                )
                if (
                    had_allergy_in_src
                    and re.search(ellip_pat, seg)
                    and not (allergies_only and re.search(r"今晚|今天|今儿|这顿|本顿|这一顿|晚餐|晚饭|午饭|午餐|早餐|早饭", seg))
                    and not re.search(r"不过敏|没过敏|没有|非|天气|晚饭|午饭|早饭|预算|菜单|冰箱|计划|安排|价格|时间|想吃|喜欢", seg)
                ):
                    ellip_head = re.sub(ellip_pat, "", seg).strip(_AVOID_PUNCTUATION)
                    ellip_head = re.sub(r"^对(?!虾$)", "", ellip_head).strip(_AVOID_PUNCTUATION)
                    if ellip_head and len(ellip_head) <= 16:
                        raw_items.extend(_AVOID_LIST_SPLIT_RE.split(ellip_head))
                        src_added_allergy = True
                        continue
                suffix = _AVOID_SUFFIX_RE.search(seg)
                if suffix:
                    if allergies_only and not re.search(r"过敏|不耐", suffix.group(0)):
                        pending_nouns.clear()
                        in_avoid_list = False
                        continue
                    if suffix.start() == 0:
                        if pending_nouns:
                            raw_items.extend(pending_nouns)
                            pending_nouns.clear()
                            in_avoid_list = False
                            had_allergy_in_src = True
                            src_added_allergy = True
                            continue
                    else:
                        head = seg[:suffix.start()].strip(_AVOID_PUNCTUATION)
                        head = re.sub(
                            r"^(?:(?:我们?(?:家|的)?|家里(?:有人|的人|人)?|家中(?:有人|的人|人)?|家人|全家(?:人)?|有人|大家|宝宝|孩子|小孩|小朋友|儿子|女儿|老公|老婆|对象|伴侣|爱人|配偶|丈夫|妻子|先生|太太|男朋友|女朋友|爸妈|父母|爸爸|妈妈|爷爷|奶奶|外公|外婆|老人|长辈|孕妇|室友|朋友|同事|客人|"
                            r"只|仅|仅仅|都|也|均|全都|会|可能会|对|是|有|一|只要|每次|吃|喝|饮|碰|沾)\s+)+",
                            lambda m: re.sub(r"\s+", "", m.group(0)),
                            head,
                        )
                        # Structural subject stripping: "<ANYONE>对<ALLERGEN>" -> "<ALLERGEN>" (never splits any "<prefix>对虾" or parallel list containing 对虾).
                        m_sub_dui = re.match(r"^([^对]*[^对、，,\s和与及跟或/])对(.+)$", head)
                        if (
                            m_sub_dui
                            and not m_sub_dui.group(1).endswith(("不", "没", "非", "并非"))
                            and not re.search(r"(?:来说|而言|来讲)$", m_sub_dui.group(2))
                            and not (
                                m_sub_dui.group(2).startswith("虾")
                                and not _PURE_HUMAN_SUBJECTS_RE.fullmatch(m_sub_dui.group(1))
                                and _PRAWN_DUI_GUARD_RE.search(m_sub_dui.group(1))
                            )
                        ):
                            head = m_sub_dui.group(2).strip(_AVOID_PUNCTUATION)
                        else:
                            m_sub_verb = re.match(r"^([^吃喝饮碰沾、，,\s/]*[^吃喝饮碰沾、，,\s和与及跟或/])(?:(?:吃|喝|饮用?|碰|沾|接触|摄入|食用)(?:到了?|了|过)?(?:一?点点?儿?|少许|少量|些许|一[小大]?[口块颗粒片滴勺把])?)(.+)$", head)
                            if m_sub_verb and not m_sub_verb.group(1).endswith(("不", "没", "非", "并非")):
                                head = m_sub_verb.group(2).strip(_AVOID_PUNCTUATION)
                        head = re.sub(r"(?:对[^，,。；;！？!、\n]{1,10}(?:来说|而言|来讲))+$", "", head).strip(_AVOID_PUNCTUATION)
                        head = re.sub(r"(?:之后|以后|之时|的时候|后|时|完|了|的话|全都|全部|都|均|全|也|就|才|便|会)+$", "", head).strip(_AVOID_PUNCTUATION)
                        if pending_nouns:
                            raw_items.extend(pending_nouns)
                            pending_nouns.clear()
                        if head:
                            raw_items.extend(_AVOID_LIST_SPLIT_RE.split(head))
                        in_avoid_list = False
                        had_allergy_in_src = True
                        src_added_allergy = True
                        continue
                prefix_match = _AVOID_PREFIX_RE.search(seg)
                if prefix_match is not None:
                    pending_nouns.clear()
                    if allergies_only and not re.search(r"过敏|不耐", prefix_match.group(0)):
                        in_avoid_list = False
                        continue
                    tail = seg[prefix_match.end():].strip(_AVOID_PUNCTUATION)
                    if tail:
                        raw_items.extend(_AVOID_LIST_SPLIT_RE.split(tail))
                    in_avoid_list = True
                    had_allergy_in_src = True
                    src_added_allergy = True
                    continue
                noun_length = len(_AVOID_SUBJECT_RE.sub("", seg))
                if _is_positive_flavor_only(seg):
                    in_avoid_list = False
                    pending_nouns.clear()
                    continue
                if in_avoid_list:
                    if _POSITIVE_CLAUSE_RE.search(seg) or noun_length > 10:
                        in_avoid_list = False
                    else:
                        raw_items.extend(_AVOID_LIST_SPLIT_RE.split(seg))
                elif not _POSITIVE_CLAUSE_RE.search(seg) and noun_length <= (20 if re.match(r"^(?:我|我们|家里|家中|家人|宝宝|孩子|他|她).*对", seg) else 8):
                    # Capture comma-separated allergy subjects like "花生，牛奶过敏" or "我对花生和鸡蛋，都会过敏".
                    pending_nouns.extend(_AVOID_LIST_SPLIT_RE.split(seg))
                else:
                    pending_nouns.clear()
        if src_idx >= taste_idx and src_added_allergy:
            prev_allergy = True
        if not allergies_only and ("不辣" in text or "免辣" in text or "不能吃辣" in text):
            raw_items.append("辣")
    expanded_raw: list[str] = []
    for raw in raw_items:
        raw_str = str(raw or "").strip(_AVOID_PUNCTUATION)
        has_allergy_suffix = bool(_AVOID_SUFFIX_RE.search(raw_str))
        clean = raw_str
        for _ in range(3):
            nxt = _AVOID_SUBJECT_RE.sub("", clean)
            nxt = re.sub(r"^(?:请)?(?:" + _AVOID_PREFIX_RE.pattern + r"|免)", "", nxt)
            nxt = _AVOID_VERB_RE.sub("", nxt)
            nxt = _AVOID_SUFFIX_RE.split(nxt, maxsplit=1)[0].strip(_AVOID_PUNCTUATION)
            nxt = re.sub(r"(?:之后|以后|之时|的时候|后|时|完|了|的话|全都|全部|都|均|全|也|就|才|便|会)+$", "", nxt).strip(_AVOID_PUNCTUATION)
            if has_allergy_suffix:
                m_rd = re.match(r"^([^对]*[^对、，,\s和与及跟或/])对(.+)$", nxt)
                if (
                    m_rd
                    and not m_rd.group(1).endswith(("不", "没", "非", "并非"))
                    and not (
                        m_rd.group(2).startswith("虾")
                        and not _PURE_HUMAN_SUBJECTS_RE.fullmatch(m_rd.group(1))
                        and _PRAWN_DUI_GUARD_RE.search(m_rd.group(1))
                    )
                ):
                    nxt = m_rd.group(2).strip(_AVOID_PUNCTUATION)
                else:
                    m_rv = re.match(r"^([^吃喝饮碰沾、，,\s/]*[^吃喝饮碰沾、，,\s和与及跟或/])(?:(?:吃|喝|饮用?|碰|沾|接触|摄入|食用)(?:到了?|了|过)?(?:一?点点?儿?|少许|少量|些许|一[小大]?[口块颗粒片滴勺把])?)(.+)$", nxt)
                    if m_rv and not m_rv.group(1).endswith(("不", "没", "非", "并非")):
                        nxt = m_rv.group(2).strip(_AVOID_PUNCTUATION)
            if nxt == clean:
                break
            clean = nxt
        if not clean or clean in {"无", "无忌口", "都可以"}:
            continue
        if clean in _COMPOUND_AVOID_SPLITS:
            expanded_raw.extend(_COMPOUND_AVOID_SPLITS[clean])
        else:
            expanded_raw.append(clean)
            for compound, parts in _COMPOUND_AVOID_SPLITS.items():
                if compound in clean:
                    expanded_raw.extend(parts)
    for clean in expanded_raw:
        clean_norm = re.sub(r"蛋白质$", "蛋白", clean)
        raw_base = re.sub(r"(?:中的?|里的?|含有的?|的)?蛋白质?$", "", clean).strip(_AVOID_PUNCTUATION)
        clean_base = raw_base if (len(raw_base) >= 2 or raw_base in _AVOID_SYNONYMS) else ""
        clean_cat = re.sub(r"(?:制品|食品|类)$", "", clean_base or clean_norm).strip(_AVOID_PUNCTUATION)
        clean_part = re.sub(r"(?:仁|米|碎|粒|粉|糊|酥)$", "", clean_cat or clean_base or clean_norm).strip(_AVOID_PUNCTUATION)
        if len(clean_part) < 2:
            clean_part = ""
        terms.append(clean)
        for extra in (clean_norm, clean_base, clean_part):
            if extra and extra not in terms:
                terms.append(extra)
        if clean_cat and clean_cat not in terms and (len(clean_cat) >= 2 or clean_cat in _AVOID_SYNONYMS):
            terms.append(clean_cat)
        probe_set = {c for c in (clean, clean_norm, clean_base, clean_cat, clean_part) if c}
        probe_low = {c.casefold() for c in probe_set}
        for key, syns in _AVOID_SYNONYMS.items():
            # A parent allergy excludes its derivatives. A disliked seasoning alone
            # must not exclude the parent food (e.g. 不放生抽 still allows tofu).
            if key == "大豆" and not (probe_set & {"大豆", "黄豆", "豆制品", "大豆蛋白", "豆类", "豆"}):
                continue
            syns_low = {s.casefold() for s in syns}
            if (
                key in probe_set
                or bool(probe_low & syns_low)
                or any(
                    p in syns
                    or (len(p) >= 2 and not _PLANT_FALSE_POSITIVE_RE.search(p) and any(len(s) >= 2 and p.endswith(s) for s in syns))
                    for p in probe_set
                )
                or (key == "大豆" and "大豆蛋白" in probe_set)
                or (key == "海鲜" and bool(probe_set & {"水产", "水产海鲜", "海产品"}))
                or (key == "鸡蛋" and bool(probe_set & {"蛋", "蛋类", "蛋制品"}))
                or (key == "蘑菇" and bool(probe_set & {"菌菇", "菇", "菇类"}))
                or (key == "牛奶" and bool(probe_set & {"奶", "乳", "奶类", "乳类", "奶制品", "乳制品", "牛奶蛋白", "牛乳蛋白", "乳蛋白", "乳糖", "酪蛋白", "乳清蛋白", "奶蛋白"}))
            ):
                terms.extend(syns)
    return list(dict.fromkeys(terms))


def count_avoid_constraints(terms: list[str]) -> int:
    """One allergy and its many expanded ingredient names count as one constraint."""
    remaining = set(terms)
    count = 0
    for group, names in _AVOID_SYNONYMS.items():
        if group in remaining or remaining.intersection(names):
            remaining.discard(group)
            remaining.difference_update(names)
            count += 1
    return count + len(remaining)


_DOUBLE_NEGATIVE_RE = re.compile(
    r"(?:不能|不可|不得|不可以|不应|不许|不要|无法|并非|不是|没有|别|不)(?:不放|不加|不含|不吃|不使用|不用|省略|免放|避开|没有|无|去除)|少不了"
)
_PREP_ACTION_RE = re.compile(r"^(?:先|再|须|要|需要|需)?(?:去除?|剥去)(?:皮|红?衣|壳|虾?线|头|尾|腥|核|籽|筋)")
_SAFE_AVOID_DIRECT_RE = re.compile(
    r"(?<!不能)(?<!不可)(?<!不得)(?<!不可以)(?<!并非)(?<!不是)(?<!不)"
    r"(?:已避开|避开|不含|不包含|没有|不放|不加|不使用|不用|省略|免放|不吃|忌口|无)(?:任何)?$"
)
_NEGATABLE_FOOD_NOUNS: frozenset[str] = frozenset({
    *_AVOID_SYNONYMS.keys(),
    *(s for syns in _AVOID_SYNONYMS.values() for s in syns),
    *_ALL_VEG_FORBIDDEN,
    *SOY_AVOID_TERMS,
    *SEAFOOD_AVOID_TERMS,
    *MUSHROOM_AVOID_TERMS,
    "水产", "水产海鲜", "海产品", "蛋", "蛋类", "奶", "豆制品", "大豆蛋白", "菌菇", "牛羊", "葱蒜", "葱姜蒜",
    "葱", "姜", "蒜", "葱花", "蒜末", "蒜蓉", "姜丝", "姜片", "辣椒", "干辣椒", "花椒", "胡椒", "芝麻",
    "盐", "糖", "白糖", "冰糖", "油", "香油", "芝麻油", "醋", "料酒", "味精", "鸡精", "香菜",
})
_SAFE_AVOID_LIST_RE = re.compile(
    r"(?:已避开|避开|不含|不包含|没有|不放|不加|不使用|不用|省略|免放|不吃|忌口)"
    r"([^，,。；;！？\n]{1,12})[和与及、或]$"
)


def _is_safe_avoid_list(prefix_ctx: str) -> bool:
    m = _SAFE_AVOID_LIST_RE.search(prefix_ctx)
    if not m:
        return False
    parts = m.group(1).split("、")
    return 1 <= len(parts) <= 3 and all(part in _NEGATABLE_FOOD_NOUNS for part in parts)


def _seg_leaks_terms(seg: str, terms: tuple[str, ...] | list[str]) -> bool:
    seg_low = seg.casefold()
    for term in terms:
        if not term:
            continue
        t_low = term.casefold() if term.isascii() else term
        hay = seg_low if term.isascii() else seg
        start = 0
        while True:
            idx = hay.find(t_low, start)
            if idx < 0:
                break
            prefix_ctx = seg[max(0, idx - 18):idx]
            suffix_ctx = seg[idx + len(term):idx + len(term) + 6]
            if _DOUBLE_NEGATIVE_RE.search(prefix_ctx) or _PREP_ACTION_RE.match(suffix_ctx):
                return True
            safe_prefix = bool(_SAFE_AVOID_DIRECT_RE.search(prefix_ctx) or _is_safe_avoid_list(prefix_ctx))
            safe_suffix = bool(re.match(r"^(?:过敏|忌口)", suffix_ctx))
            if not safe_prefix and not safe_suffix:
                return True
            start = idx + len(term)
    return False



_DAIRY_TERM_RE = re.compile(
    r"(?:脱脂|低脂|全脂|高钙|常温|灭菌|巴氏(?:杀菌)?|有机|a2|A2|儿童|早餐|舒化|水牛|牦牛|山羊|绵羊|羊|马|骆驼|驼|鲜|纯|生|酸|风味|调制|发酵|复原|浓|淡|炼|牛|优)(?:牛|酪)?[奶乳]|"
    r"起司|起士|吉士|优酪乳|优格|酪乳|奶酪|乳酪|干酪|芝士|酥油(?!条|炸)|黄油|奶油|奶酥|奶冻|奶黄|奶皮|奶豆腐|奶片|奶砖|奶疙瘩|奶贝|奶条|乳扇|乳饼|乳酸菌|含乳饮料|乳饮料"
)
_EGG_TERM_RE = re.compile(
    r"(?:全|鸡|鸭|鹅|鹌鹑|鸽子?|乌鸡|土|草|柴|笨|鲜|生|熟|白|红|散养|走地|有机|无菌|初生|咸|皮|松花|变|卤|茶叶|虎皮|水煮|白煮|溏心|糖心|滑|炒|蒸|煎|荷包|厚|玉子|温泉|太阳)蛋(?:液|黄|清|白(?!质|粉)|饼|花|炒|包|堡|卷|皮|丝|饺|羹|挞|糕|奶)?|"
    r"(?<!大豆)(?<!植物)(?<!豌豆)(?<!牛奶)(?<!牛乳)(?<!乳清)(?<!乳)(?<!奶)(?<!小麦)(?<!面筋)(?<!谷物)(?<!胶原)(?<!高)(?<!低)(?<!粗)(?<!优质)(?<!动物)(?<!纯)(?<!富)(?<!彩)(?<!完)(?<!笨)(?<!捣)(?<!混)(?<!零)(?<!脸)蛋(?!白质|白粉)(?:液|黄|清|白(?!质|粉)|饼|花|炒|包|堡|卷|皮|丝|饺|羹|挞|糕|奶)?",
    re.MULTILINE,
)


def _dish_has_household_chem(dish: dict[str, Any]) -> bool:
    hard = [
        str(dish.get("title") or dish.get("name") or ""),
        *(str(name) for name in dish.get("matched_fridge_items") or []),
        *(
            part
            for i in dish.get("ingredients") or []
            for part in ((str(i.get("name") or ""), str(i.get("unit") or "")) if isinstance(i, dict) else (str(i),))
            if part
        ),
    ]
    if any(is_household_name(part) for part in hard if part):
        return True
    step_texts = [
        str(step.get("text") or step.get("instruction") or "") if isinstance(step, dict) else str(step)
        for step in dish.get("steps") or []
    ]
    prose = [
        *(str(dish.get(field) or "") for field in ("remark", "reason", "notes")),
        *step_texts,
        "".join(step_texts),
    ]
    return any(has_toxic_chemical(part) for part in prose if part)


_EN_EGG_RE = re.compile(r"(?<![a-z])eggs?(?![a-z])", re.I)


def _violates_terms(text: str, avoid_terms: list[str], all_veg: bool, *, prose: bool) -> bool:
    if not text or not (avoid_terms or all_veg):
        return False
    raw_no_cf = _INVISIBLE_CF_RE.sub("", normalize("NFKC", text))
    text = re.sub(r"[^\S\r\n\u2028\u2029]+", "", raw_no_cf)
    text = re.sub(r"(?<=[\u4e00-\u9fffA-Za-z])[\r\n\u0085\u2028\u2029\u000b\u000c]+(?=[\u4e00-\u9fffA-Za-z])", "", text)
    # Mask only animal-like substrings. Explicit soy, mushroom or plant
    # allergies still check the original words (including 大豆蛋白 and 豆奶).
    animal = [t for t in avoid_terms if t in _ANIMAL_TERMS]
    direct = [t for t in avoid_terms if t and t not in _ANIMAL_TERMS]
    check_dairy = all_veg or ("牛奶" in avoid_terms)
    check_egg = all_veg or ("鸡蛋" in avoid_terms)
    if all_veg:
        animal.extend(_ALL_VEG_FORBIDDEN)
    masked_animal_text = _PLANT_FALSE_POSITIVE_RE.sub(" ", text)
    if check_dairy:
        extra_dairy = [m.group(0) for m in _DAIRY_TERM_RE.finditer(masked_animal_text)]
        if extra_dairy:
            animal = [*animal, *dict.fromkeys(extra_dairy)]
    if check_egg:
        extra_egg = [m.group(0) for m in _EGG_TERM_RE.finditer(masked_animal_text)]
        if extra_egg:
            animal = [*animal, *dict.fromkeys(extra_egg)]
        if _EN_EGG_RE.search(raw_no_cf):
            if not prose:
                return True
            if any(_EN_EGG_RE.search(part) and not _SAFE_AVOID_DIRECT_RE.search(part[:_EN_EGG_RE.search(part).start()]) for part in re.split(r"[，,。；;!！?？\n]+", raw_no_cf)):
                return True
    for seg, terms in ((text, direct), (masked_animal_text, animal)):
        if not terms:
            continue
        if not prose:
            seg_low = seg.casefold()
            if any((term.casefold() in seg_low) if term.isascii() else (term in seg) for term in terms):
                return True
        elif any(_seg_leaks_terms(part.strip(), terms) for part in re.split(r"[，,。；;!！?？\n]+", seg)):
            return True
    return False


def _text_leaks_avoid(text: str, avoid_terms: list[str], *, all_veg: bool = False) -> bool:
    return _violates_terms(text, avoid_terms, all_veg, prose=True)


def _dish_violates_avoids(dish: dict[str, Any], avoid_terms: list[str], *, all_veg: bool = False) -> bool:
    if _dish_has_household_chem(dish):
        return True
    if all_veg and dish.get("category") == "meat":
        return True
    hard = [
        str(dish.get("title") or dish.get("name") or ""),
        *(str(name) for name in dish.get("matched_fridge_items") or []),
        *(
            part
            for i in dish.get("ingredients") or []
            for part in ((str(i.get("name") or ""), str(i.get("unit") or "")) if isinstance(i, dict) else (str(i),))
            if part
        ),
    ]
    if any(_violates_terms(part, avoid_terms, all_veg, prose=False) for part in hard if part):
        return True
    step_texts = [
        str(step.get("text") or step.get("instruction") or "") if isinstance(step, dict) else str(step)
        for step in dish.get("steps") or []
    ]
    prose = [
        *(str(dish.get(field) or "") for field in ("remark", "reason", "notes")),
        *step_texts,
        "".join(step_texts),
    ]
    return any(_text_leaks_avoid(part, avoid_terms, all_veg=all_veg) for part in prose if part)


def dish_title_key(title: str) -> str:
    key = re.sub(r"[\W_]+", "", normalize("NFKC", title).casefold())
    for alias, canonical in _VISION_NAME_ALIASES.items():
        key = key.replace(alias, canonical)
    return key.replace("西蓝花", "西兰花").replace("炒鸡蛋", "炒蛋")


def _normalize_structured_dish(raw: dict[str, Any]) -> dict[str, Any]:
    title = str(raw.get("title") or "").strip()[:50] or "家常快手菜"
    category = raw.get("category") if raw.get("category") in ("meat", "mixed", "veg", "soup") else "mixed"
    ingredients: list[dict[str, Any]] = []
    raw_ingredients = raw.get("ingredients")
    for entry in (raw_ingredients[:25] if isinstance(raw_ingredients, list) else []):
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()[:32]
        if not name:
            continue
        amount = entry.get("amount")
        clean_amount = float(amount) if type(amount) in (int, float) and 0 < float(amount) <= 100_000 else None
        if clean_amount is not None and clean_amount.is_integer():
            clean_amount = int(clean_amount)
        ingredients.append({
            "name": name,
            "amount": clean_amount,
            "unit": str(entry.get("unit") or "").strip()[:10],
        })
    steps: list[dict[str, Any]] = []
    raw_steps = raw.get("steps")
    for entry in (raw_steps[:12] if isinstance(raw_steps, list) else []):
        if not isinstance(entry, dict):
            continue
        text = str(entry.get("text") or "").strip()[:240]
        if not text:
            continue
        phase = entry.get("phase") if entry.get("phase") in ("prep", "marinate", "active_fry", "parallel_cook", "wait") else "active_fry"
        raw_min = entry.get("minutes")
        minutes = max(1, min(180, int(raw_min))) if type(raw_min) in (int, float) else 5
        steps.append({"phase": phase, "text": text, "minutes": minutes, "timer": minutes * 60 if minutes >= 3 else 0})
    reason = str(raw.get("reason") or raw.get("remark") or "").strip()[:120]
    notes_lines = []
    if ingredients:
        ing_text = "、".join(f"{i['name']}{'' if i['amount'] is None else str(i['amount']) + i['unit']}" for i in ingredients)
        notes_lines.append(f"食材：{ing_text}")
    for idx, step in enumerate(steps, start=1):
        notes_lines.append(f"{idx}. {step['text']}")
    dish: dict[str, Any] = {
        "title": title,
        "category": category,
        "remark": reason,
        "reason": reason,
        "notes": "\n".join(notes_lines)[:1400],
        "ingredients": ingredients,
        "steps": steps,
    }
    raw_matched = raw.get("matched_fridge_items")
    matched = [
        str(x).strip()[:36]
        for x in (raw_matched if isinstance(raw_matched, list) else [])
        if isinstance(x, str) and x.strip()
    ]
    if matched:
        dish["matched_fridge_items"] = matched
    est = raw.get("estimated_cost_yuan")
    if type(est) in (int, float) and 0 <= float(est) <= 2000:
        dish["estimated_cost_yuan"] = round(float(est), 1)
    return dish


_PLAN_CTRL_WS_RE = re.compile(r"[\x00-\x1f\x7f\u0085\u2028\u2029\r\n\t]+")


def _single_line(value: Any, max_len: int) -> str:
    return escape(_PLAN_CTRL_WS_RE.sub(" ", str(value or "")).strip()[:max_len], quote=False)


def _desired_dish_count(servings: int, kept_count: int) -> int:
    target_total = 2 if servings <= 1 else 3 if servings <= 3 else 4 if servings <= 5 else 5
    return max(1, target_total - max(0, kept_count))


async def generate_smart_plan_async(
    *,
    mode: Literal["fridge", "normal"],
    servings: int = 2,
    meat_ratio: int = 50,
    budget: float | None = None,
    taste_avoid_text: str = "",
    avoid_keywords: list[str] | None = None,
    fridge_items: list[dict[str, Any]] | None = None,
    favorite_recipes: list[str] | None = None,
    kept_titles: list[str] | None = None,
    recent_titles: list[str] | None = None,
    user_prompt: str = "",
    target_date: str | None = None,
    db_path: str | None = None,
    openid: str = "",
    deadline: float | None = None,
    expected_delete_gen: int | None = None,
    dish_sanitizer: Callable[[dict[str, Any], list[str], bool], None] | None = None,
) -> dict[str, Any]:
    """Generate a cohesive, fridge-aware, avoid-safe Chinese meal plan using OpenAI."""
    cfg = load_config()
    today_iso = target_date or _now_china().date().isoformat()
    today_date = date.fromisoformat(today_iso)
    avoids = expand_avoid_terms(avoid_keywords or [], taste_avoid_text, user_prompt)
    kept = list({dish_title_key(t): t.strip() for t in (kept_titles or []) if t and t.strip()}.values())
    recent = [t.strip() for t in (recent_titles or []) if t and t.strip()][:20]
    need_count = _desired_dish_count(servings, len(kept))

    # Format fridge items with age in days so the model prioritizes soon-to-expire ingredients.
    plan_fridge_items = [dict(it) for it in (fridge_items or [])[:40] if isinstance(it, dict)]
    if user_prompt and plan_fridge_items:
        _apply_spoiled_context_to_items(plan_fridge_items, user_prompt, today=today_date, allow_single_fallback=False)
        plan_fridge_items = [
            it for it in plan_fridge_items
            if not (validate_iso_date(it.get("expiryDate") or it.get("expiry_date")) and str(it.get("expiryDate") or it.get("expiry_date"))[:10] < today_iso)
            and it.get("status") != "review"
            and not is_spoiled_text(str(it.get("remark") or ""), today=today_date)
        ]
    fridge_lines: list[str] = []
    for item in plan_fridge_items:
        name = _single_line(item.get("name"), 36)
        if not name:
            continue
        unit = _single_line(item.get("unit"), 10)
        qty = "" if item.get("amount") in (None, "") else f" {_single_line(item['amount'], 24)}{unit}"
        age_tag = ""
        stored = str(item.get("storedDate") or item.get("stored_at") or "").strip()[:10]
        if stored:
            try:
                days = max(0, (today_date - date.fromisoformat(stored)).days)
                age_tag = f"（已放{days}天{'·优先消耗' if item.get('expiring_soon', days >= 3) else ''}）" if days > 0 else "（今日放入）"
            except ValueError:
                pass
        safe_remark = _single_line(item.get("remark"), 100)
        remark = f" [{safe_remark}]" if safe_remark else ""
        fridge_lines.append(f"- {name}{qty}{age_tag}{remark}")

    all_veg = meat_ratio == 0 or requests_all_veg(taste_avoid_text, user_prompt, *(avoid_keywords or []))
    meat_desc = (
        "纯素/全素（严格不含肉禽蛋奶海鲜）"
        if all_veg
        else "不限（家常自由搭配）"
        if meat_ratio < 0
        else "偏清淡素菜为主"
        if meat_ratio <= 25
        else "荤素均衡"
        if meat_ratio <= 60
        else "偏爱荤菜硬菜"
    )
    mode_instruction = (
        "当前为【拜托冰箱】模式：必须最大限度优先消化冰箱现有食材（尤其标注「优先消耗」或放置天数较久的），仅允许少量补充常见葱姜蒜调料或1-2样极简配菜。"
        if mode == "fridge"
        else "当前为【点我推荐】模式：优先结合冰箱已有食材降低采购成本，并兼顾风味丰富度、营养均衡与下饭程度。"
    )
    sys_prompt = (
        "你是极懂中国家庭日常做饭的智能主厨。请根据用户提供的模式、人数、预算、忌口和冰箱库存，直接输出一份今天能轻松做出来的晚饭菜单：\n"
        "1. 严格按指定模式与补充菜数输出新菜，遵循荤素倾向；「拜托冰箱」模式下优先消耗标注「优先消耗」的临期食材，matched_fridge_items 仅填写冰箱库存中确实存在的原名。\n"
        "2. 同桌搭配讲究色味口感互补（如一主荤/荤素 + 一清爽素菜 + 一快手汤或蛋豆），不与已有菜和近期吃过的菜重复。\n"
        "3. 绝对禁止出现用户忌口食材，哪怕作为配菜或调味（如忌香菜/辣/内脏等）；若有预算上限，确保全部新菜 estimated_cost_yuan 合计不超过预算。\n"
        "4. 每道菜给 3–6 项核心家用克重/颗数食材清单（常备盐油葱姜蒜可从简，便于汇入买菜清单）与 2–3 步精炼核心做法（每步 24 字以内），reason 16 字以内。\n"
        "5. headline 写一句温暖俏皮的 24 字以内餐单总结。\n"
        "严格按 JSON Schema 返回。"
    )
    safe_taste = _single_line(taste_avoid_text, 240)
    safe_kept = [_single_line(t, 50) for t in kept if _single_line(t, 50)]
    safe_recent = [_single_line(t, 50) for t in recent if _single_line(t, 50)]
    safe_favs = [_single_line(t, 80) for t in (favorite_recipes or [])[:15] if _single_line(t, 80)]
    context_lines = [
        f"模式要求：{mode_instruction}",
        f"目标：为 {servings} 人份补充恰好 {need_count} 道新菜（荤素倾向：{meat_desc}）",
        f"日期：{today_iso}",
        f"预算上限：{f'约 ¥{budget:.0f}' if budget and budget > 0 else '家常实惠即可'}",
        f"口味与忌口：{safe_taste or '无特殊说明'}",
        f"严格忌口关键词：{('、'.join(_single_line(a, 32) for a in avoids[:24])) if avoids else '无'}",
        "<readonly_context_data>",
        f"今日菜单已锁定/保留菜品：{('、'.join(safe_kept)) if safe_kept else '无'}",
        f"近期刚吃过（请避开重复）：{('、'.join(safe_recent)) if safe_recent else '无'}",
        f"用户拿手菜库参考：{('、'.join(safe_favs)) if safe_favs else '无'}",
        "当前冰箱库存：\n" + ("\n".join(fridge_lines) if fridge_lines else "（冰箱暂无记录）"),
        "</readonly_context_data>",
    ]
    safe_user_prompt = _single_line(user_prompt, 600)
    if safe_user_prompt:
        context_lines.append(f"用户额外要求：{safe_user_prompt}")

    policy = resolve_task_policy(cfg, f"plan_{mode}", {
        "servings": servings, "dish_count": need_count,
        "avoid_count": max(len(avoid_keywords or []), count_avoid_constraints(avoids)),
        "budget": budget, "all_veg": all_veg,
        "constraint_count": len(avoid_keywords or []) + bool(taste_avoid_text) + bool(user_prompt),
    })
    data, meta = await call_chat_async(
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": "\n".join(context_lines)},
        ],
        task=f"plan_{mode}",
        model=policy.model,
        role=policy.model_role,
        reasoning_effort=policy.effort,
        max_tokens=policy.max_tokens,
        transient_retries=policy.transient_retries,
        temperature=0.55,
        json_schema=_MEAL_PLAN_SCHEMA,
        schema_name="smart_meal_plan",
        db_path=db_path,
        openid=openid,
        timeout_s=policy.timeout_s,
        deadline=deadline,
        expected_delete_gen=expected_delete_gen,
    )
    parsed = _structured_response(data)
    kept_set = {dish_title_key(t) for t in kept}
    stock = {ingredient_key(it["name"]): it["name"] for it in plan_fridge_items if it.get("name")}
    strict_stock = {strict_fridge_key(it["name"]): it["name"] for it in plan_fridge_items if it.get("name")}
    dishes: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    filtered = False
    raw_headline_ctx = str(parsed.get("headline") or "").strip()
    any_sanitized_expired = False
    for raw_dish in _structured_items(parsed, "dishes")[:20]:
        if not isinstance(raw_dish.get("title"), str) or not raw_dish["title"].strip():
            filtered = True
            continue
        dish = _normalize_structured_dish(raw_dish)
        explicit_spoiled_dish = False
        if dish_sanitizer is not None:
            if raw_headline_ctx:
                dish["_plan_headline_ctx"] = raw_headline_ctx
            sanitized_dropped = dish_sanitizer(dish, avoids, all_veg)
            dish.pop("_plan_headline_ctx", None)
            if sanitized_dropped:
                any_sanitized_expired = True
            explicit_spoiled_dish = bool(sanitized_dropped and "__explicit__" in sanitized_dropped)
        title_key = dish_title_key(dish["title"])
        if not title_key or title_key in kept_set or title_key in seen_titles or len(dishes) >= need_count:
            filtered = True
            continue
        if _dish_violates_avoids(dish, avoids, all_veg=all_veg):
            filtered = True
            continue
        ing_keys = {ingredient_key(ing["name"]) for ing in dish["ingredients"] if ing.get("name")}
        if explicit_spoiled_dish:
            dish["matched_fridge_items"] = []
        elif dish.get("matched_fridge_items"):
            dish["matched_fridge_items"] = list(dict.fromkeys(
                name for name in dish["matched_fridge_items"]
                if (key := ingredient_key(name)) in stock or key in ing_keys
            ))
        else:
            dish["matched_fridge_items"] = list(dict.fromkeys(
                stock[key] for ing in dish["ingredients"] if (key := ingredient_key(ing["name"])) in stock
            ))
        if _dish_violates_avoids(dish, avoids, all_veg=all_veg):
            filtered = True
            continue
        dish["verified_matched_fridge_items"] = [] if explicit_spoiled_dish else list(dict.fromkeys(
            strict_stock[key] for ing in dish["ingredients"] if (key := strict_fridge_key(ing["name"])) in strict_stock
        ))
        seen_titles.add(title_key)
        dishes.append(dish)
    if not dishes:
        raise RuntimeError("AI meal plan returned no compliant dishes")
    headline = str(parsed.get("headline") or "为你挑好了今晚的搭配")
    if filtered or any_sanitized_expired or _text_leaks_avoid(headline, avoids, all_veg=all_veg) or has_toxic_chemical(headline):
        headline = "、".join(d["title"] for d in dishes)
    warnings = []
    if len(dishes) < need_count:
        warnings.append(f"计划需要 {need_count} 道新菜，当前还缺 {need_count - len(dishes)} 道。")
    estimated_cost = round(sum(d.get("estimated_cost_yuan", 0) for d in dishes), 1)
    if budget and budget > 0 and estimated_cost > budget:
        warnings.append(f"新菜预计花费 {estimated_cost:g} 元，超出预算 {estimated_cost - budget:g} 元。")
    return {
        "engine": "openai_agent",
        "warnings": warnings,
        "headline": headline,
        "dishes": dishes,
        "meta": meta,
    }
