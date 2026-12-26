from __future__ import annotations

import json
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app import llm as llm_module
from app.llm import LLMOrchestrator
from app.main import app
from app.schemas import AIChefAskRequest
from app.store import Store


CHEF_PATH = "/api/v1/ai/ask"
CHEF_OPENID = "r73-chef"
CHEF_PAYLOAD = {"question": "汤太咸了怎么补救？"}
CHEF_REPLY = {"answer": "加少量温水", "quick_tips": ["小火慢炖"]}


class TrackedStream(httpx.SyncByteStream):
    def __init__(self, chunks: Iterator[bytes]) -> None:
        self.chunks = chunks
        self.reads = 0
        self.closed = Event()

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.chunks:
            self.reads += 1
            yield chunk

    def close(self) -> None:
        self.closed.set()


def _upstream_reply(data: dict) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(data)}}]})


def _cached_reply(store: Store, cache_key: str) -> dict | None:
    context = Context()
    context.run(store.set_recipe_catalog_scope, CHEF_OPENID)
    return context.run(store.get_llm_cache, cache_key)


@pytest.fixture
def llm(monkeypatch: pytest.MonkeyPatch) -> LLMOrchestrator:
    for name in ("LLM_API_KEY", "LLM_BASE_URL", "DEEPSEEK_API_KEY", "QWEN_API_KEY", "DASHSCOPE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_FAILOVER_CHAIN", "deepseek,qwen,openai")
    gateway = LLMOrchestrator()
    gateway.configure_pool("deepseek", api_key="fixture-key", base_url="https://deepseek.test/v1")
    return gateway


def test_dispatch_status_requires_an_egress_allowed_provider(llm: LLMOrchestrator) -> None:
    assert llm.get_status().has_api_key
    assert llm.get_status().dispatch_mode == llm.get_stats()["dispatch_mode"] == "smart_fallback"

    llm.failover_chain.append("ollama")
    llm.configure_pool("ollama", api_key="fixture-key", base_url="http://127.0.0.1:11434/v1")
    assert llm.get_status().dispatch_mode == llm.get_stats()["dispatch_mode"] == "live_llm"


def test_fridge_text_preserves_complete_quantities_and_normalizes_units() -> None:
    items = LLMOrchestrator.parse_fridge_text(
        "番茄11斤，土豆0.1斤，鸡胸肉 1斤，五花肉半斤，生菜一斤，昨天买的牛肉1.25 KG，"
        "大蒜2两，牛奶0.5L，水1升，酸奶250毫升，豆浆300mL，鸡蛋3枚，番茄2颗"
    )
    assert [(item.name, item.amount, item.unit) for item in items] == [
        ("番茄", 5500, "g"), ("土豆", 50, "g"), ("鸡胸肉", 500, "g"), ("五花肉", 250, "g"),
        ("生菜", 500, "g"), ("牛肉", 1250, "g"), ("大蒜", 100, "g"), ("牛奶", 500, "ml"),
        ("水", 1000, "ml"), ("酸奶", 250, "ml"), ("豆浆", 300, "ml"), ("鸡蛋", 3, "枚"), ("番茄", 2, "颗"),
    ]


@pytest.fixture
def chef_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, llm: LLMOrchestrator) -> Iterator[tuple[TestClient, Store, str]]:
    db_path = tmp_path / "r73.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    store = Store(db_path)
    monkeypatch.setitem(app.state._state, "store", store)
    monkeypatch.setitem(app.state._state, "llm", llm)
    cache_key = llm._cache_key("ask_chef", AIChefAskRequest(**CHEF_PAYLOAD).model_dump())
    try:
        with TestClient(app, headers={"x-wx-openid": CHEF_OPENID}, raise_server_exceptions=False) as client:
            yield client, store, cache_key
    finally:
        store.close()


@pytest.mark.parametrize(("headers", "expected_reads"), [
    ({}, 33), ({"content-length": str(2 * 1024 * 1024 + 1)}, 0), ({"content-encoding": "gzip"}, 0),
])
def test_r73_oversize_llm_body_aborts_stream_and_falls_back(
    llm: LLMOrchestrator, chef_api: tuple[TestClient, Store, str], headers: dict[str, str], expected_reads: int,
) -> None:
    chunk = b" " * (64 * 1024)
    stream = TrackedStream(iter([chunk] * 32 + [b"x", b"unread tail"]))

    def upstream(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, headers=headers, stream=stream)

    llm.http_transport = httpx.MockTransport(upstream)
    client, store, cache_key = chef_api
    response = client.post(CHEF_PATH, json=CHEF_PAYLOAD)

    assert response.status_code == 200
    assert response.json()["dispatch_mode"] == "smart_fallback"
    assert stream.reads == expected_reads and stream.closed.is_set()
    assert llm.is_pool_in_cooldown("deepseek")[0]
    assert _cached_reply(store, cache_key) is None


def test_r73_only_one_half_open_probe_and_new_cooldown_survives(
    llm: LLMOrchestrator, monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr(llm_module, "time", SimpleNamespace(monotonic=lambda: now))
    llm._trip_circuit_breaker("deepseek", "initial failure")
    assert llm.is_pool_in_cooldown("deepseek") == (True, 60.0)
    now += 61
    assert llm.is_pool_in_cooldown("deepseek") == (False, 0.0)
    probe_started, release_probe = Event(), Event()
    hits = []

    def upstream(request: httpx.Request) -> httpx.Response:
        hits.append(request.url.host)
        probe_started.set()
        assert release_probe.wait(5)
        return _upstream_reply(CHEF_REPLY)

    llm.http_transport = httpx.MockTransport(upstream)
    with ThreadPoolExecutor(max_workers=1) as requests:
        first = requests.submit(llm._dispatch_chat_json, "system", "question")
        try:
            assert probe_started.wait(3)
            assert llm.is_pool_in_cooldown("deepseek") == (True, 0.0)
            with pytest.raises(RuntimeError, match="No healthy configured LLM pool"):
                llm._dispatch_chat_json("system", "concurrent question", total_timeout_s=1)
            llm._trip_circuit_breaker("deepseek", "concurrent failure")
        finally:
            release_probe.set()
        assert first.result(timeout=3) == (CHEF_REPLY, "deepseek")

    assert hits == ["deepseek.test"]
    assert llm.is_pool_in_cooldown("deepseek") == (True, 60.0)
    assert llm.get_pools_status()["pools"]["deepseek"]["last_error"] == "concurrent failure"
    now += 61
    assert llm._dispatch_chat_json("system", "after cooldown") == (CHEF_REPLY, "deepseek")
    assert "deepseek" not in llm._pool_cooldown_until


def test_r73_llm_serial_failover_stops_at_total_deadline(
    llm: LLMOrchestrator, monkeypatch: pytest.MonkeyPatch, chef_api: tuple[TestClient, Store, str],
) -> None:
    llm.configure_pool("qwen", api_key="fixture-key", base_url="https://qwen.test/v1")
    llm.configure_pool("openai", api_key="fixture-key", base_url="https://openai.test/v1")
    now = 100.0
    monkeypatch.setattr(llm_module, "time", SimpleNamespace(monotonic=lambda: now, perf_counter=time.perf_counter))
    hits = []
    timeouts = []

    def slow_chunks() -> Iterator[bytes]:
        nonlocal now
        yield b" "
        now += 9
        yield b" "
        yield b"unread tail"

    stream = TrackedStream(slow_chunks())

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal now
        hits.append(request.url.host)
        timeouts.append(request.extensions["timeout"]["read"])
        if request.url.host == "deepseek.test":
            now += 6
            return httpx.Response(503)
        return httpx.Response(200, stream=stream)

    llm.http_transport = httpx.MockTransport(upstream)
    client, _, _ = chef_api
    response = client.post(CHEF_PATH, json=CHEF_PAYLOAD)

    assert response.status_code == 200 and response.json()["dispatch_mode"] == "smart_fallback"
    assert hits == ["deepseek.test", "qwen.test"]
    assert timeouts == pytest.approx([10.0, 9.0])
    assert stream.closed.wait(3) and stream.reads == 2


def test_r73_llm_deadline_returns_before_blocked_stream_finishes(
    llm: LLMOrchestrator, monkeypatch: pytest.MonkeyPatch, chef_api: tuple[TestClient, Store, str],
) -> None:
    dispatch = llm._dispatch_chat_json
    monkeypatch.setattr(llm, "_dispatch_chat_json", lambda *args, **kwargs: dispatch(*args, **kwargs, total_timeout_s=0.75))
    started, release = Event(), Event()

    def blocked_chunks() -> Iterator[bytes]:
        started.set()
        assert release.wait(5)
        yield b" "

    stream = TrackedStream(blocked_chunks())
    llm.http_transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=stream))
    client, _, _ = chef_api
    try:
        response = client.post(CHEF_PATH, json=CHEF_PAYLOAD)
        assert response.status_code == 200 and response.json()["dispatch_mode"] == "smart_fallback"
        assert started.is_set() and not stream.closed.is_set()
    finally:
        release.set()
    assert stream.closed.wait(3)


@pytest.mark.parametrize("malformed", [[{"tip": "无效"}], "不是数组", [1], None])
def test_r73_ask_chef_only_caches_validated_normalized_replies(
    llm: LLMOrchestrator, chef_api: tuple[TestClient, Store, str], malformed: object,
) -> None:
    client, store, cache_key = chef_api
    replies = iter([
        {"answer": "坏回包", "quick_tips": malformed},
        {"answer": " 加少量温水 ", "quick_tips": [" 小火慢炖 ", " "], "_cached_provider": "fake", "extra": "unused"},
    ])
    llm.http_transport = httpx.MockTransport(lambda request: _upstream_reply(next(replies)))

    fallback = client.post(CHEF_PATH, json=CHEF_PAYLOAD)
    assert fallback.status_code == 200 and fallback.json()["dispatch_mode"] == "smart_fallback"
    assert _cached_reply(store, cache_key) is None
    assert llm.live_success == 0

    live = client.post(CHEF_PATH, json=CHEF_PAYLOAD)
    assert live.status_code == 200 and live.json()["dispatch_mode"] == "live_llm"
    assert _cached_reply(store, cache_key) == {"_cached_provider": "deepseek", **CHEF_REPLY}
    cached = client.post(CHEF_PATH, json=CHEF_PAYLOAD)
    assert cached.status_code == 200 and cached.json()["dispatch_mode"] == "cache_hit"
    assert {key: cached.json()[key] for key in CHEF_REPLY} == CHEF_REPLY
    assert cached.json()["provider_used"] == "deepseek"


@pytest.mark.parametrize("raw", ['{"answer":"bad","quick_tips":[{}]}', '{"answer":', '[]', '{"answer":"\\ud800","quick_tips":["bad"]}'])
def test_r73_ask_chef_evicts_bad_historical_cache_and_returns_200(
    llm: LLMOrchestrator, chef_api: tuple[TestClient, Store, str], raw: str,
) -> None:
    client, store, cache_key = chef_api
    context = Context()
    context.run(store.set_recipe_catalog_scope, CHEF_OPENID)
    context.run(store.set_llm_cache, cache_key, CHEF_REPLY)
    with store._lock, store._conn:
        store._conn.execute("UPDATE llm_cache SET response_json = ?", (raw,))
    llm.http_transport = httpx.MockTransport(lambda request: _upstream_reply({"answer": "坏回包", "quick_tips": [None]}))

    for _ in range(2):
        response = client.post(CHEF_PATH, json=CHEF_PAYLOAD)
        assert response.status_code == 200 and response.json()["dispatch_mode"] == "smart_fallback"
        assert _cached_reply(store, cache_key) is None
    assert llm.cache_hits == 0
