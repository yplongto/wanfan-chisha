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
import re
import socket
import sqlite3
import threading
import time
import weakref
from collections.abc import Awaitable, Callable, Mapping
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
from app.llm_routing import TaskPolicy, resolve_task_policy, routing_profile, task_summaries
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
_INFLIGHT_VISION: dict[tuple[str | None, str], Future[dict[str, Any] | None]] = {}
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
    "花生": ("花生", "花生米", "花生碎", "花生酱", "花生油", "宫保"),
    "坚果": ("坚果", "花生", "花生酱", "核桃", "腰果", "杏仁", "巴旦木", "松子", "开心果", "榛子", "夏威夷果", "碧根果", "芝麻"),
    "牛奶": ("乳制品", "奶制品", "鲜奶", "奶粉", "乳清", "牛奶", "鲜牛奶", "纯牛奶", "淡奶油", "奶油", "黄油", "芝士", "奶酪", "炼乳", "酸奶"),
    "鸡蛋": ("鸡蛋", "鸭蛋", "鹅蛋", "鹌鹑蛋", "皮蛋", "咸蛋", "松花蛋", "变蛋", "卤蛋", "茶叶蛋", "蛋液", "蛋黄", "蛋清", "鸡蛋白", "蛋白液", "滑蛋", "炒蛋", "蒸蛋", "煎蛋", "荷包蛋", "蛋饼", "蛋花"),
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
    "鸡蛋", "鸭蛋", "鹅蛋", "鹌鹑蛋", "皮蛋", "咸蛋", "松花蛋", "变蛋", "卤蛋", "茶叶蛋", "虎皮蛋", "水煮蛋", "鸡蛋羹",
    "蛋液", "蛋黄", "蛋清", "鸡蛋白", "蛋白液", "滑蛋", "炒蛋", "蒸蛋", "煎蛋", "荷包蛋", "蛋饼", "蛋花", "蛋炒",
    "牛奶", "鲜奶", "鲜牛奶", "纯牛奶", "酸奶", "奶粉", "乳清", "奶酪", "芝士", "黄油", "奶油", "淡奶油", "炼乳",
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


class _IncompleteOrFailedResponseError(ValueError):
    """Raised when HTTP 200 Responses payload is incomplete/failed/empty while carrying real usage."""

    def __init__(self, message: str, *, usage: tuple[int, int, int] = (0, 0, 0)):
        super().__init__(message)
        self.usage = usage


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

    @property
    def configured(self) -> bool:
        return self.enabled and bool(self.api_key)

    @property
    def vision_enabled(self) -> bool:
        return self.configured and self.vision_parallel

    @property
    def relay_mode(self) -> Literal["official", "custom_relay"]:
        return "official" if _normalized_host(self.base_url) == "api.openai.com" else "custom_relay"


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


def _validate_base_url(raw: str) -> str:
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


def _verify_public_egress(target_url: str) -> None:
    """Verify non-loopback custom relay hostnames resolve exclusively to public IPs before opening a live socket."""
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


def _load_fallback_config(*, default_stream: bool) -> OpenAIFallbackConfig | None:
    fb_url_raw = os.getenv("OPENAI_FALLBACK_BASE_URL", "").strip()
    fb_key = os.getenv("OPENAI_FALLBACK_API_KEY", "").strip()
    if not fb_url_raw or not fb_key:
        return None
    try:
        fb_url = _validate_base_url(fb_url_raw)
    except OpenAIConfigError:
        _LOG.warning("Ignoring invalid OPENAI_FALLBACK_BASE_URL")
        return None
    return OpenAIFallbackConfig(
        api_key=fb_key,
        base_url=fb_url,
        relay_token=os.getenv("OPENAI_FALLBACK_RELAY_TOKEN", "").strip(),
        wire_api=_parse_wire_api(os.getenv("OPENAI_FALLBACK_WIRE_API")),
        extra_headers=_parse_extra_headers(os.getenv("OPENAI_FALLBACK_EXTRA_HEADERS")),
        model_main=os.getenv("OPENAI_FALLBACK_MODEL_MAIN", "").strip(),
        model_vision=os.getenv("OPENAI_FALLBACK_MODEL_VISION", "").strip(),
        model_fast=os.getenv("OPENAI_FALLBACK_MODEL_FAST", "").strip(),
        stream=_parse_bool(os.getenv("OPENAI_FALLBACK_STREAM"), default_stream),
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
    fallback = _load_fallback_config(default_stream=stream) if api_key else None
    return OpenAIAgentConfig(
        enabled=_parse_bool(os.getenv("OPENAI_ENABLED"), True),
        vision_parallel=_parse_bool(os.getenv("OPENAI_VISION_PARALLEL"), True),
        api_key=api_key,
        base_url=base_url,
        relay_token=relay_token,
        model_main=os.getenv("OPENAI_MODEL_MAIN", "gpt-4.1-mini").strip() or "gpt-4.1-mini",
        model_vision=os.getenv("OPENAI_MODEL_VISION", "").strip() or (os.getenv("OPENAI_MODEL_MAIN", "gpt-4.1-mini").strip() or "gpt-4.1-mini"),
        model_fast=os.getenv("OPENAI_MODEL_FAST", "gpt-4o-mini").strip() or "gpt-4o-mini",
        monthly_budget_usd=_parse_float(os.getenv("OPENAI_MONTHLY_BUDGET_USD"), 35.0, minimum=0.0, maximum=40.0),
        daily_user_limit=_parse_int(os.getenv("OPENAI_DAILY_USER_LIMIT"), 60, minimum=1, maximum=10000),
        timeout_seconds=_parse_float(os.getenv("OPENAI_TIMEOUT_SECONDS"), 18.0, minimum=3.0, maximum=60.0),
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
                       created_at TEXT NOT NULL
                   )"""
            )
            cols = {row[1] for row in db.execute("PRAGMA table_info(openai_usage_ledger)")}
            if "reserved_usd" not in cols:
                db.execute("ALTER TABLE openai_usage_ledger ADD COLUMN reserved_usd REAL NOT NULL DEFAULT 0.0")
            if "status" not in cols:
                db.execute("ALTER TABLE openai_usage_ledger ADD COLUMN status TEXT NOT NULL DEFAULT 'settled'")
            db.execute("CREATE INDEX IF NOT EXISTS idx_openai_usage_month ON openai_usage_ledger (month_key)")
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
            """SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0)
               FROM openai_usage_ledger
               WHERE month_key = ? AND status IN ('settled', 'pending', 'timeout')""",
            (month_key,),
        ).fetchone()
    return round(float(row[0] or 0.0), 4)


def remaining_budget_usd(db_path: str | None) -> float | None:
    """Lightweight budget telemetry for agent routes without recomputing task policies or user daily quota."""
    cfg = load_config()
    if not cfg.configured:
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
            "monthly_calls": 0,
            "monthly_tokens": 0,
            "user_daily_calls": 0,
        }
    _ensure_tables(db_path)
    user_hash = _hash_openid(openid)
    with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
        row = db.execute(
            """SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0),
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
        "monthly_calls": int(row[1] or 0),
        "monthly_tokens": int(row[2] or 0),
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


def check_quota(db_path: str | None, openid: str = "", config: OpenAIAgentConfig | None = None) -> None:
    cfg = config or load_config()
    if not cfg.configured:
        raise OpenAIConfigError("OpenAI API 尚未配置或已关闭。")
    summary = _usage_summary(db_path, openid)
    if cfg.monthly_budget_usd <= 0 or summary["monthly_spent_usd"] >= cfg.monthly_budget_usd:
        raise OpenAIQuotaError("budget_exhausted", "本月 OpenAI 预算已达安全上限，已自动切换至本地引擎。")
    if summary["user_daily_calls"] >= cfg.daily_user_limit:
        raise OpenAIQuotaError("daily_limit_reached", "今日 AI 调用次数已达上限，已自动切换至本地引擎。")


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
    if cfg.monthly_budget_usd <= 0:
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
    try:
        _ensure_tables(db_path)
        with _DB_LOCK, closing(sqlite3.connect(db_path, timeout=5.0, isolation_level=None)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute("BEGIN IMMEDIATE")
            try:
                _expire_stale_reservations(db, now)
                spent_row = db.execute(
                    """SELECT COALESCE(SUM(CASE WHEN status = 'pending' THEN reserved_usd ELSE estimated_usd END), 0.0)
                       FROM openai_usage_ledger
                       WHERE month_key = ? AND status IN ('settled', 'pending', 'timeout')""",
                    (month_key,),
                ).fetchone()
                spent_or_reserved = float(spent_row[0] or 0.0)
                if spent_or_reserved >= cfg.monthly_budget_usd or spent_or_reserved + reserved_usd > cfg.monthly_budget_usd:
                    db.execute("ROLLBACK")
                    raise OpenAIQuotaError("budget_exhausted", "本月 OpenAI 预算已达安全上限，已自动切换至本地引擎。")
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
                        estimated_usd, reserved_usd, status, latency_ms, created_at)
                       VALUES (?, ?, ?, ?, ?, 0, 0, 0, 0.0, ?, 'pending', 0.0, ?)""",
                    (month_key, day_key, user_hash, task[:40], model[:60], reserved_usd, now.isoformat(timespec="seconds")),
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
) -> float:
    cost = estimate_cost_usd(model, prompt_tokens, completion_tokens, cached_tokens)
    if not db_path:
        return cost
    try:
        _ensure_tables(db_path)
        now = _now_china()
        with _DB_LOCK, closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute(
                """INSERT INTO openai_usage_ledger
                   (month_key, day_key, openid_hash, task, model, prompt_tokens, completion_tokens, cached_tokens,
                    estimated_usd, reserved_usd, status, latency_ms, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'settled', ?, ?)""",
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


def _cache_set(
    db_path: str | None,
    cache_key: str,
    task: str,
    payload: dict[str, Any],
    *,
    openid: str = "",
    ttl_seconds: int = _DEFAULT_CACHE_TTL_SECONDS,
) -> None:
    if not db_path:
        return
    try:
        _ensure_tables(db_path)
        now_ts = time.time()
        now_iso = _now_china().isoformat(timespec="seconds")
        user_hash = _hash_openid(openid)
        with _DB_LOCK, closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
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
            db.commit()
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
    if "collab_media_temp" in tables:
        db.execute("DELETE FROM collab_media_temp WHERE owner_id = ?", (openid,))
    if "collab_media_chunks" in tables:
        db.execute("DELETE FROM collab_media_chunks WHERE openid = ?", (openid,))
    if "collab_media_uploads" in tables:
        db.execute("DELETE FROM collab_media_uploads WHERE openid = ?", (openid,))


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


def get_status(db_path: str | None, openid: str = "") -> dict[str, Any]:
    cfg = load_config()
    summary = _usage_summary(db_path, openid)
    remaining_usd = round(max(0.0, cfg.monthly_budget_usd - summary["monthly_spent_usd"]), 4)
    budget_ok = cfg.configured and remaining_usd > 0 and summary["user_daily_calls"] < cfg.daily_user_limit
    return {
        "enabled": cfg.enabled,
        "configured": cfg.configured,
        "vision_parallel": cfg.vision_enabled,
        "relay_mode": cfg.relay_mode,
        "wire_api": cfg.wire_api,
        "reasoning_effort": cfg.reasoning_effort or "off",
        "routing_profile": routing_profile(),
        "task_policies": task_summaries(cfg),
        "extra_headers_count": len(cfg.extra_headers) if cfg.relay_mode == "custom_relay" else 0,
        "models": {
            "main": cfg.model_main,
            "vision": cfg.model_vision,
            "fast": cfg.model_fast,
        },
        "month": summary["month_key"],
        "monthly_budget_usd": cfg.monthly_budget_usd,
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
                    call_id = str(tc.get("id") or f"call_{idx + 1}").strip()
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

    status = str(data.get("status") or "").strip().lower()
    if status and status != "completed":
        raise _IncompleteOrFailedResponseError(f"OpenAI responses status={status}", usage=usage_tuple)
    text_chunks: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    reasoning_items: list[dict[str, Any]] = []
    output = data.get("output")
    if isinstance(output, list):
        for idx, item in enumerate(output):
            if not isinstance(item, dict):
                continue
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
                call_id = str(item.get("call_id") or item.get("id") or f"call_{idx + 1}").strip()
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
            if final_event_type in {"response.incomplete", "response.failed"} and not str(final_resp.get("status") or "").strip():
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
        if fr:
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
        if not tc["id"]:
            tc["id"] = f"call_{idx + 1}"
        merged_tool_calls.append(tc)
    msg = {"role": "assistant", "content": "".join(content_parts)}
    if merged_tool_calls:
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
    has_valid_terminal = saw_done or finish_reason in {"stop", "tool_calls", "content_filter"}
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


def _chat_url(cfg: OpenAIAgentConfig) -> str:
    url = cfg.base_url.rstrip("/")
    for suffix in ("/chat/completions", "/responses"):
        if url.endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
            break
    return f"{url}/responses" if cfg.wire_api == "responses" else f"{url}/chat/completions"


_NO_COOKIE_POLICY = http.cookiejar.DefaultCookiePolicy(allowed_domains=[])


def _request_timeout(remaining: float, *, fast_connect: bool = False) -> httpx.Timeout:
    bounded = max(0.15, float(remaining))
    connect_cap = 3.0 if fast_connect else 5.0
    return httpx.Timeout(timeout=bounded, connect=min(connect_cap, bounded))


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


def _read_stream_sync(resp: httpx.Response, deadline: float) -> bytes:
    encoding = resp.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in {"", "identity", "gzip", "deflate"}:
        raise ValueError("Unexpected OpenAI response content encoding")
    cl = resp.headers.get("content-length")
    if cl is not None:
        try:
            if int(cl) > _MAX_RESPONSE_BYTES:
                raise ValueError("OpenAI response exceeded byte limit")
        except ValueError as err:
            if "exceeded byte limit" in str(err):
                raise
    body = bytearray()
    _install_sync_deadline_hook(_find_sync_network_stream(resp))
    prev_dl = getattr(_SYNC_READ_DEADLINE, "value", None)
    _SYNC_READ_DEADLINE.value = deadline
    try:
        for chunk in resp.iter_bytes():
            if time.monotonic() >= deadline:
                raise httpx.TimeoutException("OpenAI response deadline exceeded")
            if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                raise ValueError("OpenAI response exceeded byte limit")
            body.extend(chunk)
    finally:
        _SYNC_READ_DEADLINE.value = prev_dl
    return bytes(body)


async def _read_stream_async(resp: httpx.Response, deadline: float) -> bytes:
    encoding = resp.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in {"", "identity", "gzip", "deflate"}:
        raise ValueError("Unexpected OpenAI response content encoding")
    cl = resp.headers.get("content-length")
    if cl is not None:
        try:
            if int(cl) > _MAX_RESPONSE_BYTES:
                raise ValueError("OpenAI response exceeded byte limit")
        except ValueError as err:
            if "exceeded byte limit" in str(err):
                raise
    body = bytearray()
    async for chunk in resp.aiter_bytes():
        if time.monotonic() >= deadline:
            raise httpx.TimeoutException("OpenAI response deadline exceeded")
        if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
            raise ValueError("OpenAI response exceeded byte limit")
        body.extend(chunk)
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
    base_url = _validate_base_url(base_url_override) if base_url_override else cfg.base_url
    same_origin = _url_origin(base_url) == _url_origin(cfg.base_url)
    api_key = (api_key_override or "").strip() or (cfg.api_key if same_origin else "")
    if not _key_allowed_for_url(api_key, base_url, cfg) or (not same_origin and api_key == cfg.api_key):
        api_key = ""
    # Never leak Relay A's X-Relay-Token or extra headers to a different custom host B.
    relay_token = cfg.relay_token if same_origin else ""
    extra_headers = cfg.extra_headers if same_origin else ()
    wire_api = cfg.wire_api if same_origin else "chat_completions"
    return OpenAIAgentConfig(
        enabled=cfg.enabled,
        vision_parallel=cfg.vision_parallel,
        api_key=api_key,
        base_url=base_url,
        relay_token=relay_token,
        model_main=cfg.model_main,
        model_vision=cfg.model_vision,
        model_fast=cfg.model_fast,
        monthly_budget_usd=cfg.monthly_budget_usd,
        daily_user_limit=cfg.daily_user_limit,
        timeout_seconds=cfg.timeout_seconds,
        wire_api=wire_api,
        extra_headers=extra_headers,
        reasoning_effort=cfg.reasoning_effort,
        vision_detail=cfg.vision_detail,
        stream=cfg.stream,
        fallback=None,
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
        monthly_budget_usd=cfg.monthly_budget_usd,
        daily_user_limit=cfg.daily_user_limit,
        timeout_seconds=cfg.timeout_seconds,
        wire_api=fb.wire_api,
        extra_headers=fb.extra_headers,
        reasoning_effort=cfg.reasoning_effort,
        vision_detail=cfg.vision_detail,
        stream=fb.stream,
        fallback=None,
    )


_VISION_TASKS = frozenset({"vision_fridge", "vision_recipe", "scan_fridge_batch"})
_FAST_TASKS = frozenset({"parse_fridge_text", "legacy_ask_chef", "legacy_inspire"})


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
) -> str:
    fb = primary_cfg.fallback
    if fb is None:
        return chosen_model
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
        entry = _PRIMARY_OUTAGE_UNTIL.get(key)
        if entry is None:
            return
        marked_at, _ = entry
        if if_older_than is not None and marked_at > if_older_than:
            return
        _PRIMARY_OUTAGE_UNTIL.pop(key, None)


def _build_endpoint_targets(
    cfg: OpenAIAgentConfig, *, chosen_model: str, transport_key: int, task: str = "", has_image: bool = False,
) -> tuple[list[tuple[Literal["primary", "fallback"], OpenAIAgentConfig, str]], tuple[int, str], bool]:
    outage_key = (transport_key, cfg.base_url)
    fb_cfg = _fallback_agent_config(cfg)
    if fb_cfg is None:
        return [("primary", cfg, chosen_model)], outage_key, False
    fb_model = _map_model_for_fallback(cfg, fb_cfg, chosen_model, task=task, has_image=has_image)
    if _primary_outage_active(outage_key):
        return [("fallback", fb_cfg, fb_model)], outage_key, True
    return [("primary", cfg, chosen_model), ("fallback", fb_cfg, fb_model)], outage_key, False


def _primary_attempt_deadline(call_deadline: float, *, can_failover_next: bool) -> float:
    if not can_failover_next:
        return call_deadline
    now = time.monotonic()
    avail = call_deadline - now
    if avail >= 4.0:
        return min(call_deadline, now + max(2.0, avail * 0.60))
    return call_deadline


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
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Synchronous OpenAI Chat Completions call with atomic budget reservation, keep-alive pooling, SSE, and relay failover."""
    cfg = _apply_cfg_overrides(
        load_config(), base_url_override=base_url_override, api_key_override=api_key_override,
    )
    chosen_model = model or cfg.model_main
    timeout = min(cfg.timeout_seconds, timeout_s) if timeout_s is not None else cfg.timeout_seconds
    t0 = time.perf_counter()
    call_deadline = min(deadline, time.monotonic() + timeout) if deadline is not None else (time.monotonic() + timeout)
    if call_deadline - time.monotonic() <= 0.15:
        raise RuntimeError("OpenAI call deadline already exceeded")

    use_test_client = _TEST_SYNC_TRANSPORT is not None
    transport_key = _transport_token(_TEST_SYNC_TRANSPORT) if use_test_client else 0

    if not _OPENAI_SYNC_SEM.acquire(timeout=max(0.1, min(3.0, call_deadline - time.monotonic()))):
        raise AgentBusyError("AI 请求繁忙，请稍后再试。")
    last_error: Exception | None = None
    try:
        request_started_at = time.monotonic()
        has_image_input = _messages_contain_image(messages)
        targets, outage_key, started_in_cooldown = _build_endpoint_targets(
            cfg, chosen_model=chosen_model, transport_key=transport_key, task=task, has_image=has_image_input,
        )
        primary_outage_pending = False
        for target_idx, (endpoint_role, active_cfg, active_model) in enumerate(targets):
            can_failover_next = target_idx + 1 < len(targets)
            endpoint_deadline = _primary_attempt_deadline(call_deadline, can_failover_next=can_failover_next)
            url = _chat_url(active_cfg)
            origin_tag = f"{url}|{active_model}"
            proxy_url = None if use_test_client else _resolve_env_proxy(url)
            if not use_test_client and not proxy_url:
                try:
                    _verify_public_egress(url)
                except OpenAIConfigError as exc:
                    if can_failover_next and (call_deadline - time.monotonic()) > 1.5:
                        primary_outage_pending = True
                        _LOG.warning("Primary OpenAI egress check failed, failing over to backup relay")
                        last_error = exc
                        continue
                    if endpoint_role == "fallback" and started_in_cooldown:
                        _clear_primary_outage(outage_key)
                    raise
            if endpoint_deadline - time.monotonic() <= 0.15:
                if endpoint_role == "fallback" and started_in_cooldown:
                    _clear_primary_outage(outage_key)
                last_error = httpx.TimeoutException("OpenAI call deadline exceeded")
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
                while True:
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
                            raw = _read_stream_sync(resp, endpoint_deadline)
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
                        )
                        settled = True
                        if endpoint_role == "primary":
                            _clear_primary_outage(outage_key, if_older_than=request_started_at)
                        elif primary_outage_pending:
                            _mark_primary_outage(outage_key)
                        meta = {
                            "model": active_model,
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
            should_failover, mark_outage = _should_failover_error(endpoint_error, observed_status=observed_status)
            if endpoint_role == "primary" and mark_outage and len(targets) > 1:
                primary_outage_pending = True
            if endpoint_role == "fallback" and started_in_cooldown:
                _clear_primary_outage(outage_key)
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
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Asynchronous OpenAI Chat Completions call (non-blocking SQLite, keep-alive pooling, SSE, relay failover)."""
    cfg = _apply_cfg_overrides(
        load_config(), base_url_override=base_url_override, api_key_override=api_key_override,
    )
    chosen_model = model or cfg.model_main
    timeout = min(cfg.timeout_seconds, timeout_s) if timeout_s is not None else cfg.timeout_seconds
    t0 = time.perf_counter()
    call_deadline = min(deadline, time.monotonic() + timeout) if deadline is not None else (time.monotonic() + timeout)
    if call_deadline - time.monotonic() <= 0.15:
        raise RuntimeError("OpenAI async deadline already exceeded")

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
            cfg, chosen_model=chosen_model, transport_key=transport_key, task=task, has_image=has_image_input,
        )
        primary_outage_pending = False
        for target_idx, (endpoint_role, active_cfg, active_model) in enumerate(targets):
            can_failover_next = target_idx + 1 < len(targets)
            endpoint_deadline = _primary_attempt_deadline(call_deadline, can_failover_next=can_failover_next)
            url = _chat_url(active_cfg)
            origin_tag = f"{url}|{active_model}"
            proxy_url = None if use_test_client else _resolve_env_proxy(url)
            if not use_test_client and not proxy_url:
                try:
                    await asyncio.to_thread(_verify_public_egress, url)
                except OpenAIConfigError as exc:
                    if can_failover_next and (call_deadline - time.monotonic()) > 1.5:
                        primary_outage_pending = True
                        _LOG.warning("Primary OpenAI async egress check failed, failing over to backup relay")
                        last_error = exc
                        continue
                    if endpoint_role == "fallback" and started_in_cooldown:
                        _clear_primary_outage(outage_key)
                    raise
            if endpoint_deadline - time.monotonic() <= 0.15:
                if endpoint_role == "fallback" and started_in_cooldown:
                    _clear_primary_outage(outage_key)
                last_error = httpx.TimeoutException("OpenAI async deadline exceeded")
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
                while True:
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
                    may_have_run = True
                    observed_status = None
                    try:
                        async with asyncio.timeout_at(asyncio.get_running_loop().time() + max(0.15, remaining)):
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
                                raw = await _read_stream_async(resp, endpoint_deadline)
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
                        )
                        settled = True
                        if endpoint_role == "primary":
                            _clear_primary_outage(outage_key, if_older_than=request_started_at)
                        elif primary_outage_pending:
                            _mark_primary_outage(outage_key)
                        meta = {
                            "model": active_model,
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
            should_failover, mark_outage = _should_failover_error(endpoint_error, observed_status=observed_status)
            if endpoint_role == "primary" and mark_outage and len(targets) > 1:
                primary_outage_pending = True
            if endpoint_role == "fallback" and started_in_cooldown:
                _clear_primary_outage(outage_key)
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
    except _IMAGE_DECODE_ERRORS as exc:
        raise ImageInputError(_DAMAGED_IMAGE) from exc
    except ValueError as exc:
        # photo_vision._read_image wraps Pillow exceptions in its own ValueError.
        if isinstance(exc.__cause__, _IMAGE_DECODE_ERRORS):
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
                cfg, fb_cfg, policy.model, task=task, has_image=has_image,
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
                "required": ["name", "amount", "unit", "confidence", "kind"],
                "properties": {
                    "name": {"type": "string"},
                    "amount": {"type": ["number", "null"]},
                    "unit": {"type": "string"},
                    "confidence": {"type": "number"},
                    "kind": {"type": "string", "enum": ["食材", "生活用品"]},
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
    "required": ["dish_name", "kind", "tentative", "alternatives", "ingredients", "subject_box", "tip"],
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
        "subject_box": {
            "type": ["array", "null"],
            "items": {"type": "integer"},
        },
        "tip": {"type": "string"},
    },
}


_HOUSEHOLD_NAME_RE = re.compile(
    r"酒精|消毒|喷雾|油壶|水壶|热水壶|保温壶|冷水壶|水杯|吸管杯|保温杯|马克杯|玻璃杯|杯子|"
    r"鼠标|键盘|洗洁精|洗衣液|洗发水|沐浴露|洗手液|洗碗|牙膏|牙刷|纸巾|抽纸|厨房纸|湿巾|"
    r"保鲜膜|锡纸|垃圾袋|密封袋|手套|药品|抹布|漂白剂|洁厕|清洁剂|除垢|驱蚊|杀虫|香皂|肥皂|电池|护肤|化妆品|面膜"
)
_TRAILING_QTY_RE = re.compile(r"\s*\d+(?:\.\d+)?\s*(?:千克|公斤|克|毫升|升|kg|g|ml|l|个|颗|根|片|袋|盒|瓶|罐|包|杯|把|条)\s*$", re.I)
def _clean_subject_box(raw: Any) -> list[int] | None:
    if not isinstance(raw, list) or len(raw) != 4:
        return None
    try:
        vals = [int(round(float(v))) for v in raw]
    except (TypeError, ValueError):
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


def merge_vision_item(unique: dict, key: str, item: Mapping[str, Any], *, limit: int) -> None:
    """Cap distinct names only. Later evidence may still disqualify an item as food."""
    current = unique.get(key)
    if current is None:
        if len(unique) >= limit:
            return
        current = unique[key] = dict(item)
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
    if item.get("kind") == "生活用品" or item.get("category") == "生活用品":
        current["kind"] = "生活用品"
    if item.get("status") == "review":
        current["status"] = "review"


def analyze_photo_vision(
    image_bytes: bytes,
    *,
    mode: Literal["fridge", "recipe"],
    text: str = "",
    db_path: str | None = None,
    openid: str = "",
    timeout_s: float = 10.0,
    deadline: float | None = None,
    predecoded_rgb: Any | None = None,
) -> dict[str, Any] | None:
    """High-accuracy OpenAI Vision analyzer returning `photo_vision`-compatible payloads + `subject_box`."""
    cfg = load_config()
    if not cfg.vision_enabled:
        return None
    user_hash = _hash_openid(openid)
    clean_note = text.strip()[:300]
    img_hash = hashlib.sha256(image_bytes).hexdigest()
    policy = resolve_task_policy(cfg, f"vision_{mode}", {"note": clean_note})
    timeout_s = min(timeout_s, policy.timeout_s)
    cache_args = (cfg, f"vision_{mode}", policy, user_hash, img_hash, clean_note)
    cache_key = _task_cache_key(*cache_args)
    # Register before the cache read so two concurrent misses cannot race past a completed flight.
    key = (db_path, cache_key)
    with _INFLIGHT_VISION_LOCK:
        flight = _INFLIGHT_VISION.get(key)
        leader = flight is None
        if flight is None:
            flight = _INFLIGHT_VISION[key] = Future()
    if not leader:
        wait_s = min(timeout_s, cfg.timeout_seconds)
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
            predecoded_rgb=predecoded_rgb,
        )
        flight.set_result(deepcopy(result))
        return result
    except BaseException as exc:
        flight.set_exception(exc)
        raise
    finally:
        with _INFLIGHT_VISION_LOCK:
            del _INFLIGHT_VISION[key]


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
) -> dict[str, Any] | None:
    cached = _cache_get(db_path, cache_key)
    if cached is not None:
        return cached
    if deadline is not None and time.monotonic() >= deadline - 0.5:
        return None
    vision_detail = policy.vision_detail
    data_url, _ = prepare_vision_data_url(
        image_bytes, max_side=policy.max_side, quality=policy.jpeg_quality, predecoded_rgb=predecoded_rgb,
    )

    if mode == "fridge":
        sys_prompt = (
            "你是家庭冰箱与厨房物品视觉识别专家，擅长在杂乱居家背景中精准锁定用户真正想拍的【唯一前景主主体】。\n"
            "识别要求：\n"
            "1. **只识别画面中央或最靠近镜头前景的核心主体**，彻底忽略身后的背景杂物（例如后面的大桶装水、手套盒、其他电器、键盘、桌面角落残留面包边或沙发靠垫）。仅当画面中明确并排摆拍多件主食材时才返回多项（最多 6 项）。\n"
            "2. 使用规范中文名称，例如套白色泡沫网套的黄色香蕉叫「香蕉」。包装商品只依据当前图中主体标签上清晰可读的文字确认品名与净含量，禁止猜测或套用背景标签。品名不清只写可确认的通称，净含量不清填 amount=null。\n"
            "可重复灌装的盛油器皿（如带把手和控油嘴的玻璃控油壶）叫「油壶」，kind='生活用品'。带品牌与净含量标签的商超原装桶装或瓶装食用油是食材，kind='食材'，名称填「食用油」或标签明确的「花生油」「菜籽油」「玉米油」「橄榄油」等，不能仅凭把手或瓶形归为油壶。\n"
            "3. 饮品/调料/茶饮/生鲜/烘焙归 kind='食材'；水杯/吸管杯/油壶/热水壶/喷雾瓶/消毒液/鼠标/键盘/纸巾/洗护归 kind='生活用品'。器皿本身的容量不填为库存数量。\n"
            "4. 若画面主要目标是猫/狗等宠物（哪怕远拍趴在沙发上只占画面一小块），items 返回空数组，subject_kind='宠物'，pet_name 填 '猫' 或 '狗'。\n"
            "5. **subject_box**（极其重要，用于后端高清自动放大抠图）：输出 `[x1, y1, x2, y2]`（0..1000 整数坐标，左上到右下），**严密紧贴唯一主体外轮廓**，完整包含吸管/壶盖/喷头/把手，但**坚决把身后重叠的蓝水桶、黑电器、手套盒、沙发靠垫排除在框外**！\n"
            "6. tip 给一句 22 字以内的温暖俏皮生活小提示（如保存建议或外观夸奖）。\n"
            "严格按 JSON Schema 输出。"
        )
        schema, schema_name = _FRIDGE_VISION_SCHEMA, "fridge_photo_vision_v2"
    else:
        sys_prompt = (
            "你是中餐与家常菜品视觉识别专家，擅长在杂乱餐桌或居家环境中精准锁定【唯一核心菜品或物体】。\n"
            "识别要求：\n"
            "1. dish_name 填最地道准确的中国常见菜名（如 糖醋排骨、农家小炒肉、番茄炒蛋、清炒时蔬、酸汤肥牛）；仔细区分糖醋排骨与拔丝地瓜（看骨头与肉质纹理）。若画面主体是杯子/水壶/鼠标/宠物等非食物，填写准确中文名称并设对应 kind。\n"
            "2. alternatives 给最多 2 个相近候选菜名；拿不准时 tentative=true。\n"
            "3. ingredients 列出该菜品的核心可见食材（最多 5 项，如实估计常见家用分量或 amount=null）。\n"
            "4. **subject_box**：输出 `[x1, y1, x2, y2]`（0..1000 整数坐标），严密紧贴画面主菜盘（含盘子边缘）或前景主物体，把背景杂物、桌边其他碗筷排除在框外。\n"
            "5. tip 给一句 22 字以内的简短风味特点或做法提示。\n"
            "严格按 JSON Schema 输出。"
        )
        schema, schema_name = _RECIPE_VISION_SCHEMA, "recipe_photo_vision_v2"

    user_text = f"补充说明：{text}" if text else "请识别画面中的唯一前景主体并给出精准 subject_box。"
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
        data, meta = call_chat_sync(
            messages=messages,
            task=f"vision_{mode}",
            reasoning_effort=policy.effort,
            model=policy.model,
            max_tokens=policy.max_tokens,
            transient_retries=policy.transient_retries,
            temperature=0.1,
            json_schema=schema,
            schema_name=schema_name,
            db_path=db_path,
            openid=openid,
            timeout_s=timeout_s,
            deadline=deadline,
        )
    finally:
        _OPENAI_VISION_SEM.release()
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
        unique: dict[str, dict[str, Any]] = {}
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
                         or _HOUSEHOLD_NAME_RE.search(name))
            merge_vision_item(unique, vision_item_key(name), {
                "name": name,
                "amount": clean_amount,
                "unit": str(entry.get("unit") or "").strip()[:10],
                "confidence": clean_conf,
                "kind": "生活用品" if household else "食材",
            }, limit=6)
        items = list(unique.values())
        result: dict[str, Any] = {"engine": "openai_vision", "ingredients": items}
        if subject_box is not None:
            result["subject_box"] = subject_box
        if parsed.get("subject_kind") == "宠物":
            pet_name = str(parsed.get("pet_name") or "宠物").strip()[:20] or "宠物"
            result["ingredients"] = []
            result["subject"] = {"name": pet_name, "kind": "宠物", "source": "openai_vision", **({"tip": tip} if tip else {})}
        elif not items:
            return None
        elif tip:
            result["tip"] = tip
        _cache_set(db_path, cache_key, f"vision_{mode}", result, openid=openid, ttl_seconds=policy.cache_ttl_s)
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
    result = {"engine": "openai_vision", "subject": subject, "ingredients": ingredients}
    if subject_box is not None:
        result["subject_box"] = subject_box
    _cache_set(db_path, cache_key, f"vision_{mode}", result, openid=openid, ttl_seconds=policy.cache_ttl_s)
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
                "required": ["name", "amount", "unit", "category", "shelf_life_days", "remark", "kind"],
                "properties": {
                    "name": {"type": "string"},
                    "amount": {"type": ["number", "null"]},
                    "unit": {"type": "string"},
                    "category": {"type": "string", "enum": ["新鲜蔬菜", "肉禽蛋", "水产海鲜", "豆制品与菌菇", "乳品饮品", "水果", "速食主食", "调味酱料", "其他"]},
                    "shelf_life_days": {"type": "integer"},
                    "remark": {"type": "string"},
                    "kind": {"type": "string", "enum": ["食材", "生活用品"]},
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
) -> dict[str, Any]:
    """Identify up to 15 items from a wide fridge interior or grocery haul photo."""
    start = time.perf_counter()
    cfg = load_config()
    user_hash = _hash_openid(openid)
    clean_note = note.strip()[:300]
    img_hash = hashlib.sha256(image_bytes).hexdigest()
    policy = resolve_task_policy(cfg, "scan_fridge_batch")
    cache_args = (cfg, "scan_fridge_batch", policy, user_hash, img_hash, clean_note)
    cache_key = _task_cache_key(*cache_args)

    async def run() -> dict[str, Any]:
        today_iso = _now_china().date().isoformat()
        cached = await asyncio.to_thread(_cache_get, db_path, cache_key)
        if cached is not None:
            return {
                **_cache_hit(cached, start),
                "items": [{**item, "storedDate": today_iso} for item in (cached.get("items") or []) if isinstance(item, dict)],
            }
        data_url, _ = await asyncio.to_thread(prepare_vision_data_url, image_bytes, max_side=policy.max_side, quality=policy.jpeg_quality)

        sys_prompt = (
            "你是家庭冰箱全景盘点专家。用户拍摄了整个冰箱内部或刚买回家的整篮菜。"
            "请尽可能完整准确地列出画面中所有可确认的食材与饮品（最多 15 项，不凭空编造看不清的物品）：\n"
            "- name：简洁规范的中文品名（如 鸡蛋、番茄、鲜牛奶、生菜、五花肉）\n"
            "- amount/unit：能估出个数/盒/瓶/克数就填写，不确定时 amount 填 null\n"
            "- shelf_life_days：常见冷藏建议保质天数（如叶菜 3、鲜肉 2、鸡蛋 14、调味瓶 90）\n"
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
        data, meta = await call_chat_async(
            messages=messages,
            task="scan_fridge_batch",
            model=policy.model,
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
        )
        parsed = _structured_response(data)
        today_iso = _now_china().date().isoformat()
        unique: dict[str, dict[str, Any]] = {}
        for entry in _structured_items(parsed, "items"):
            name = str(entry.get("name") or "").strip()[:36]
            if not name:
                continue
            clean_amount = _safe_positive_amount(entry.get("amount"))
            shelf_life = _safe_bounded_int(entry.get("shelf_life_days"), default=5, low=1, high=365)
            is_household = (
                entry.get("kind") == "生活用品"
                or entry.get("category") == "生活用品"
                or bool(_HOUSEHOLD_NAME_RE.search(name))
            )
            base_item = {
                "name": name,
                "amount": clean_amount,
                "unit": str(entry.get("unit") or "").strip()[:10],
                "category": "生活用品" if is_household else str(entry.get("category") or "其他"),
                "shelf_life_days": shelf_life,
                "remark": str(entry.get("remark") or "").strip()[:100],
                "kind": "生活用品" if is_household else "食材",
            }
            merge_vision_item(unique, vision_item_key(name), base_item, limit=15)
        cached_items = list(unique.values())
        cleaned_items = [{**item, "storedDate": today_iso} for item in cached_items]
        result = {
            "engine": "openai_vision",
            "summary": str(parsed.get("summary") or f"共识别出 {len(cleaned_items)} 项食材"),
            "items": cleaned_items,
            "meta": meta,
        }
        if cached_items:
            write_key = _task_cache_key(
                *cache_args,
                effective_effort=meta.get("reasoning_effort"),
                endpoint=meta.get("endpoint"),
                actual_model=meta.get("model"),
            )
            await asyncio.to_thread(
                _cache_set, db_path, write_key, "scan_fridge_batch", {**result, "items": cached_items},
                openid=openid, ttl_seconds=policy.cache_ttl_s,
            )
        return result

    return await _singleflight(db_path, user_hash, cache_key, run)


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

    async def run() -> dict[str, Any]:
        cached = await asyncio.to_thread(_cache_get, db_path, cache_key)
        if cached is not None:
            return _cache_hit(cached, start)

        sys_prompt = (
            "你是家庭冰箱录入助手。根据用户提供的今天日期和自然语言描述，拆解为冰箱物品列表（最多 20 项，同类食材切勿重复列出）：\n"
            "- 务必把中文数字与口语量词转成阿拉伯数字填入 amount：一=1、两/二=2、三=3、四=4、五=5、六=6、半斤=250(unit='克')、一斤=500(unit='克')、一两=50(unit='克')；例如「两盒嫩豆腐」-> amount=2, unit='盒'；「三颗番茄」-> amount=3, unit='颗'；「一瓶鲜牛奶」-> amount=1, unit='瓶'。仅在完全未提及数量时 amount=null。\n"
            "- days_ago 表示几天前存入（今天=0，昨天=1，前天=2，三天前=3，上周=7，最大 60）。注意区分每样食材各自提到的天数。\n"
            "- remark 记录用户提到的状态或渠道（如 快软了/临期/盒马买/冷冻），没有则为空字符串。\n"
            "严格按 JSON Schema 输出。"
        )
        data, meta = await call_chat_async(
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": f"今天日期：{today_str}\n用户输入：{text}"},
            ],
            task="parse_fridge_text",
            model=policy.model,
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
        )
        parsed = _structured_response(data)
        base_date = date.fromisoformat(today_str)
        items: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        for entry in _structured_items(parsed, "items"):
            name = str(entry.get("name") or "").strip()[:36]
            if not name:
                continue
            clean_amount = _safe_positive_amount(entry.get("amount"))
            days_ago = _safe_bounded_int(entry.get("days_ago"), default=0, low=0, high=60)
            stored_date = (base_date - timedelta(days=days_ago)).isoformat()
            dedupe_key = (name, stored_date)
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)
            item: dict[str, Any] = {
                "name": name,
                "amount": clean_amount,
                "unit": str(entry.get("unit") or "").strip()[:10],
                "storedDate": stored_date,
            }
            remark = str(entry.get("remark") or "").strip()[:100]
            if remark:
                item["remark"] = remark
            items.append(item)
        result = {
            "engine": "openai_agent",
            "summary": str(parsed.get("summary") or f"识别出 {len(items)} 项食材"),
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
                openid=openid, ttl_seconds=policy.cache_ttl_s,
            )
        return result

    return await _singleflight(db_path, user_hash, cache_key, run)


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


async def import_recipe_async(
    *,
    text: str = "",
    image_bytes: bytes | None = None,
    servings: int = 2,
    db_path: str | None = None,
    openid: str = "",
    deadline: float | None = None,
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

    async def run() -> dict[str, Any]:
        cached = await asyncio.to_thread(_cache_get, db_path, cache_key)
        if cached is not None:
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

        data, meta = await call_chat_async(
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_parts if image_bytes else user_parts[0]["text"]},
            ],
            task="import_recipe",
            model=policy.model,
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
        )
        parsed = _structured_response(data)
        dish = _normalize_structured_dish(parsed)
        if not isinstance(parsed.get("title"), str) or not parsed["title"].strip() or not dish["ingredients"] or not dish["steps"]:
            raise InvalidAgentResponse("没有识别出完整菜谱，请补充食材和步骤。")
        result = {"engine": "openai_agent", "dish": dish, "meta": meta}
        write_key = _task_cache_key(
            *cache_args,
            effective_effort=meta.get("reasoning_effort"),
            endpoint=meta.get("endpoint"),
            actual_model=meta.get("model"),
            has_image=bool(image_bytes),
        )
        await asyncio.to_thread(
            _cache_set, db_path, write_key, "import_recipe", result,
            openid=openid, ttl_seconds=policy.cache_ttl_s,
        )
        return result

    return await _singleflight(db_path, user_hash, cache_key, run)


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


_AVOID_PREFIX_RE = re.compile(r"(?:不能吃到?|不能碰|不吃到?|忌口?|不要(?:放|加|吃到?)?|过敏原?|少放|免放|不放|不加|避开|别放|别加)")
_AVOID_SUFFIX_RE = re.compile(r"(?:(?:都|均|全|也|全部|全都)*(?:严重|重度|极度|轻微|高度|容易|会|很|非常|特别|有)*过敏(?!原)(?:反应|史|了)?|不能吃|不能碰|忌口|不行)[了的啊哦呢呀哈吧嘛啦哇哟耶]*(?=$|请|麻烦|帮我|一定|要避开|别放|怎么|如何|能不能|可以)")
_AVOID_SUBJECT_RE = re.compile(
    r"^(?:我们?(?:家|的)?|家里)?(?:家人|宝宝|孩子|小孩|小朋友|儿子|女儿|老公|老婆|爸妈|爸爸|妈妈|老人|孕妇)?对?"
)
_AVOID_VERB_RE = re.compile(r"^(?:吃(?:到|了|过)?|碰到|放|有|加(?!州))")
_AVOID_PUNCTUATION = " \t\n,，。!！?？:：；;“”‘’「」"
_POSITIVE_CLAUSE_RE = re.compile(r"(?:想吃|爱吃|喜欢|多放|要吃|偏爱|偏好|可以|但是|不过|但|尽量|最好|希望)")
_POSITIVE_FLAVOR_ONLY_RE = re.compile(
    r"^(?:微辣|少辣|轻微辣|一点辣|嗜辣|重辣|特辣|麻辣|香辣|中辣|爆辣|清淡|清淡口|少油|少盐|不油腻|酸甜|甜口|酸甜口|下饭|重口|浓油赤酱|咸鲜)$"
)
_AVOID_MIXED_SPLIT_RE = re.compile(
    r"(不过敏|过敏(?!原)(?:反应|史|症状)?)([了的啊哦呢呀哈吧嘛啦哇哟耶]*)"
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


def expand_avoid_terms(avoid_keywords: list[str], taste_avoid_text: str = "", *messages: str) -> list[str]:
    terms: list[str] = []
    raw_items = [
        part
        for k in avoid_keywords[:MAX_EXCLUSIONS]
        for clause in _AVOID_CLAUSE_SPLIT_RE.split(_split_mixed_avoid(str(k)))
        for part in re.split(r"[、\s和与及/]+", clause)
    ]
    # Each source owns its list state and its own input window. A long earlier
    # preference must never hide an allergy in a later turn.
    for source in (taste_avoid_text, *messages):
        text = str(source or "")
        for sentence in re.split(r"[。；;!！?？\n]+|怎么|如何|能不能|(?<!不)可以|帮我|请问", text):
            in_avoid_list = False
            pending_nouns: list[str] = []
            normalized_sentence = _split_mixed_avoid(sentence)
            for clause in _AVOID_CLAUSE_SPLIT_RE.split(normalized_sentence):
                seg = re.sub(r"^(?:但是|不过|只是|但)", "", clause.strip(_AVOID_PUNCTUATION)).strip(_AVOID_PUNCTUATION)
                if not seg:
                    continue
                if re.search(r"不过敏|(?:无|没有|不)(?:其他|别的|任何)?忌口|(?:无|没有)(?:其他|别的|任何)?过敏原", seg):
                    pending_nouns.clear()
                    in_avoid_list = False
                    continue
                suffix = _AVOID_SUFFIX_RE.search(seg)
                if suffix and suffix.start():
                    head = seg[:suffix.start()].strip(_AVOID_PUNCTUATION)
                    if pending_nouns:
                        raw_items.extend(pending_nouns)
                        pending_nouns.clear()
                    if head:
                        raw_items.extend(re.split(r"[、\s和与及/]+", head))
                    in_avoid_list = False
                    continue
                prefix_match = _AVOID_PREFIX_RE.search(seg)
                if prefix_match is not None:
                    pending_nouns.clear()
                    tail = seg[prefix_match.end():].strip(_AVOID_PUNCTUATION)
                    if tail:
                        raw_items.extend(re.split(r"[、\s和与及/]+", tail))
                    in_avoid_list = True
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
                        raw_items.extend(re.split(r"[、\s和与及/]+", seg))
                elif not _POSITIVE_CLAUSE_RE.search(seg) and noun_length <= 8:
                    # Capture comma-separated allergy subjects like "花生，牛奶过敏".
                    pending_nouns.extend(re.split(r"[、\s和与及/]+", seg))
                else:
                    pending_nouns.clear()
        if "不辣" in text or "免辣" in text or "不能吃辣" in text:
            raw_items.append("辣")
    expanded_raw: list[str] = []
    for raw in raw_items:
        clean = _AVOID_SUBJECT_RE.sub("", str(raw or "").strip(_AVOID_PUNCTUATION))
        clean = re.sub(r"^(?:请)?(?:" + _AVOID_PREFIX_RE.pattern + r"|免)", "", clean)
        clean = _AVOID_VERB_RE.sub("", clean)
        clean = _AVOID_SUFFIX_RE.split(clean, maxsplit=1)[0].strip(_AVOID_PUNCTUATION)
        clean = re.sub(r"(?:全都|全部|都|均|全|也)+$", "", clean).strip(_AVOID_PUNCTUATION)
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
        terms.append(clean)
        for key, syns in _AVOID_SYNONYMS.items():
            # A parent allergy excludes its derivatives. A disliked seasoning alone
            # must not exclude the parent food (e.g. 不放生抽 still allows tofu).
            if key == "大豆" and clean not in {"大豆", "黄豆", "豆制品", "大豆蛋白"}:
                continue
            if clean == key or clean in syns or (key == "大豆" and clean == "大豆蛋白") or (key == "海鲜" and clean in {"水产", "水产海鲜", "海产品"}):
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
    for term in terms:
        if not term:
            continue
        start = 0
        while True:
            idx = seg.find(term, start)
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



def _violates_terms(text: str, avoid_terms: list[str], all_veg: bool, *, prose: bool) -> bool:
    if not text or not (avoid_terms or all_veg):
        return False
    text = re.sub(r"[ \t\u200b]+", "", normalize("NFKC", text))
    # Mask only animal-like substrings. Explicit soy, mushroom or plant
    # allergies still check the original words (including 大豆蛋白 and 豆奶).
    animal = [t for t in avoid_terms if t in _ANIMAL_TERMS]
    direct = [t for t in avoid_terms if t and t not in _ANIMAL_TERMS]
    if all_veg:
        animal.extend(_ALL_VEG_FORBIDDEN)
    for seg, terms in ((text, direct), (_PLANT_FALSE_POSITIVE_RE.sub(" ", text), animal)):
        if not terms:
            continue
        if not prose:
            if any(term in seg for term in terms):
                return True
        elif any(_seg_leaks_terms(part.strip(), terms) for part in re.split(r"[，,。；;!！?？\n]+", seg)):
            return True
    return False


def _text_leaks_avoid(text: str, avoid_terms: list[str], *, all_veg: bool = False) -> bool:
    return _violates_terms(text, avoid_terms, all_veg, prose=True)


def _dish_violates_avoids(dish: dict[str, Any], avoid_terms: list[str], *, all_veg: bool = False) -> bool:
    if all_veg and dish.get("category") == "meat":
        return True
    hard = [
        str(dish.get("title") or dish.get("name") or ""),
        *(str(name) for name in dish.get("matched_fridge_items") or []),
        *(str(i.get("name") or "") if isinstance(i, dict) else str(i) for i in dish.get("ingredients") or []),
    ]
    if _violates_terms("\n".join(hard), avoid_terms, all_veg, prose=False):
        return True
    prose = [
        *(str(dish.get(field) or "") for field in ("remark", "reason", "notes")),
        *(str(step.get("text") or step.get("instruction") or "") if isinstance(step, dict) else str(step)
          for step in dish.get("steps") or []),
    ]
    return _text_leaks_avoid("\n".join(prose), avoid_terms, all_veg=all_veg)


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
        str(x).strip()[:24]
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
    fridge_lines: list[str] = []
    for item in (fridge_items or [])[:40]:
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
    )
    parsed = _structured_response(data)
    kept_set = {dish_title_key(t) for t in kept}
    stock = {ingredient_key(it["name"]): it["name"] for it in fridge_items or [] if it.get("name")}
    strict_stock = {strict_fridge_key(it["name"]): it["name"] for it in fridge_items or [] if it.get("name")}
    dishes: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    filtered = False
    for raw_dish in _structured_items(parsed, "dishes")[:20]:
        if not isinstance(raw_dish.get("title"), str) or not raw_dish["title"].strip():
            filtered = True
            continue
        dish = _normalize_structured_dish(raw_dish)
        title_key = dish_title_key(dish["title"])
        if not title_key or title_key in kept_set or title_key in seen_titles or len(dishes) >= need_count:
            filtered = True
            continue
        if _dish_violates_avoids(dish, avoids, all_veg=all_veg):
            filtered = True
            continue
        ing_keys = {ingredient_key(ing["name"]) for ing in dish["ingredients"] if ing.get("name")}
        if dish.get("matched_fridge_items"):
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
        dish["verified_matched_fridge_items"] = list(dict.fromkeys(
            strict_stock[key] for ing in dish["ingredients"] if (key := strict_fridge_key(ing["name"])) in strict_stock
        ))
        seen_titles.add(title_key)
        dishes.append(dish)
    if not dishes:
        raise RuntimeError("AI meal plan returned no compliant dishes")
    headline = str(parsed.get("headline") or "为你挑好了今晚的搭配")
    if filtered or _text_leaks_avoid(headline, avoids, all_veg=all_veg):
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
