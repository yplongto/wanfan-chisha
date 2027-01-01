"""Offline v3.2.0 regressions for gateway, dining actions and collaborative media."""

from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
from contextlib import closing
from io import BytesIO
import json
import os
import sqlite3
import threading
import time
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import collab_rooms, db_sync, dining_agent, main, openai_agent, photo_vision

OWNER = "test-owner"
MEMBER = "test-member"
PRIMARY = "primary.invalid"
BACKUP = "backup.invalid"


@pytest.fixture(autouse=True)
def db_path(tmp_path, monkeypatch):
    path = str(tmp_path / "v320.db")
    for key in list(os.environ):
        if key.startswith("OPENAI_") or key in {
            "CLOUDRUN_SNAPSHOT_GUARD", "WANFAN_TRUSTED_GATEWAY_TOKEN", "WANFAN_GATEWAY_SECRET",
        }:
            monkeypatch.delenv(key)
    monkeypatch.setenv("DB_PATH", path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-unit-primary")
    monkeypatch.setenv("OPENAI_BASE_URL", f"https://{PRIMARY}/v1")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-4.1-mini")
    monkeypatch.setenv("OPENAI_WIRE_API", "chat_completions")
    monkeypatch.setattr(db_sync, "_sync", db_sync._DatabaseSync(db_sync._Config(None, False, "", "")))
    monkeypatch.setattr(photo_vision, "_ORIGINAL_IMAGE_CACHE", OrderedDict())
    monkeypatch.setitem(main.app.state._state, "store", None)
    monkeypatch.setitem(main.app.state._state, "llm", None)

    def unexpected(request):
        pytest.fail("Unexpected outbound request")

    _transport(monkeypatch, unexpected)
    openai_agent._reset_runtime_caches()
    yield path
    openai_agent._reset_runtime_caches()
    if main.app.state.store is not None:
        main.app.state.store.close()


def _transport(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", transport)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", transport)


@pytest.fixture
def backup(monkeypatch):
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", f"https://{BACKUP}/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-unit-backup")
    monkeypatch.setenv("OPENAI_FALLBACK_WIRE_API", "chat_completions")


def _chat(asynchronous=False, **kwargs):
    args = dict(messages=[{"role": "user", "content": "晚餐"}], task="agent_chat", openid=OWNER, **kwargs)
    if asynchronous:
        return asyncio.run(openai_agent.call_chat_async(**args))
    return openai_agent.call_chat_sync(**args)


def _completion(text="ok", *, calls=None, finish="stop"):
    message = {"role": "assistant", "content": text}
    if calls is not None:
        message["tool_calls"] = calls
    return {"choices": [{"message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 10}}


def _events(wire):
    if wire == "responses":
        event = {"type": "response.completed", "response": {
            "status": "completed", "output": [{"type": "message", "status": "completed",
                                              "content": [{"type": "output_text", "text": "ok"}]}],
        }}
        return [b"event: response.completed\ndata: " + json.dumps(event).encode() + b"\n\n"]
    return [b'data: {"choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n',
            b"data: [DONE]\n\n"]


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("wire", ["chat_completions", "responses"])
def test_sse_terminal_event_returns_without_eof(monkeypatch, asynchronous, wire):
    monkeypatch.setenv("OPENAI_STREAM", "true")
    monkeypatch.setenv("OPENAI_WIRE_API", wire)
    events = _events(wire)
    # Split both the terminal payload and the line break across reads.
    chunks = [*events[:-1], events[-1][:-6], events[-1][-6:-1], events[-1][-1:]]

    class HeldOpen(httpx.SyncByteStream, httpx.AsyncByteStream):
        closed = False

        def __iter__(self):
            yield from chunks
            threading.Event().wait(1.5)
            pytest.fail("Read past terminal SSE event")

        async def __aiter__(self):
            for chunk in chunks:
                yield chunk
            await asyncio.sleep(1.5)
            pytest.fail("Read past terminal SSE event")

        def close(self):
            self.closed = True

        async def aclose(self):
            self.close()

    stream = HeldOpen()

    def handler(request):
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=stream)

    _transport(monkeypatch, handler)
    start = time.monotonic()
    result, meta = _chat(asynchronous, timeout_s=3)
    assert time.monotonic() - start < 1
    assert stream.closed and meta["endpoint"] == "primary"
    assert result["choices"][0]["message"]["content"] == "ok"


def test_primary_time_reservation_starts_at_five_seconds(monkeypatch):
    monkeypatch.setattr(openai_agent, "time", SimpleNamespace(monotonic=lambda: 100.0))
    deadline = openai_agent._primary_attempt_deadline
    assert deadline(104.99, can_failover_next=True) == 104.99
    assert deadline(105.0, can_failover_next=True) == pytest.approx(103.4)
    assert deadline(105.5, can_failover_next=True) == pytest.approx(103.9)
    assert deadline(108.0, can_failover_next=True) == pytest.approx(106.0)
    assert deadline(108.0, can_failover_next=False) == 108.0


@pytest.mark.parametrize("asynchronous", [False, True])
def test_primary_200_stream_can_finish_past_header_deadline(monkeypatch, backup, asynchronous):
    monkeypatch.setenv("OPENAI_STREAM", "true")
    hosts = []
    now = 100.0
    monkeypatch.setattr(openai_agent, "time", SimpleNamespace(monotonic=lambda: now, perf_counter=time.perf_counter))

    class SlowBody(httpx.SyncByteStream, httpx.AsyncByteStream):
        def __iter__(self):
            nonlocal now
            assert self.request.extensions["timeout"]["read"] == pytest.approx(8.0)
            now += 7.0
            yield from _events("chat_completions")

        async def __aiter__(self):
            # Advance the event loop too, so a stale timeout_at(6s) would cancel the read.
            loop = asyncio.get_running_loop()
            clock = loop.time
            with monkeypatch.context() as patch:
                patch.setattr(loop, "time", lambda: clock() + 7.0)
                await asyncio.sleep(0.001)
                for chunk in self:
                    yield chunk

    def handler(request):
        hosts.append(request.url.host)
        assert request.extensions["timeout"]["read"] == pytest.approx(6.0)
        stream = SlowBody()
        stream.request = request
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=stream)

    _transport(monkeypatch, handler)
    data, meta = _chat(asynchronous, timeout_s=8)
    assert hosts == [PRIMARY] and meta["endpoint"] == "primary"
    assert data["choices"][0]["message"]["content"] == "ok"


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("scenario", ["expiry", "probe", "short_budget", "failed_probe"])
def test_two_read_timeouts_cool_down_primary(monkeypatch, backup, asynchronous, scenario):
    now = 100.0
    monkeypatch.setattr(openai_agent, "time", SimpleNamespace(monotonic=lambda: now, perf_counter=time.perf_counter))
    hosts = []

    def handler(request):
        host = request.url.host
        hosts.append(host)
        if host == PRIMARY and hosts.count(PRIMARY) <= 2:
            raise httpx.ReadTimeout("stalled", request=request)
        if len(hosts) > 4 and scenario != "expiry" and (host == BACKUP or scenario == "failed_probe"):
            return httpx.Response(503)
        return httpx.Response(200, json=_completion(host))

    _transport(monkeypatch, handler)
    for _ in range(2):
        assert _chat(asynchronous)[1]["endpoint"] == "fallback"
    assert hosts == [PRIMARY, BACKUP, PRIMARY, BACKUP]
    now += 19.99
    if scenario == "expiry":
        assert _chat(asynchronous)[1]["endpoint"] == "fallback"
        now = 120.0
        assert _chat(asynchronous)[1]["endpoint"] == "primary"
    elif scenario == "probe":
        assert _chat(asynchronous, timeout_s=8)[1]["endpoint"] == "primary"
    elif scenario == "failed_probe":
        with pytest.raises(RuntimeError) as error:
            _chat(asynchronous, timeout_s=8)
        assert error.value.http_status == 503
    else:
        with pytest.raises(RuntimeError) as error:
            _chat(asynchronous, timeout_s=4, transient_retries=0)
        assert error.value.http_status == 503
    assert hosts[4:] == ([BACKUP] if scenario == "short_budget" else [BACKUP, PRIMARY])


def _tool(name, **args):
    return {"type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def _dine(db_path, **kwargs):
    return asyncio.run(dining_agent.run_agent_chat_async(
        db_path=db_path, openid=OWNER, message="请查看冰箱和菜单，帮我加两颗番茄", fridge_scope="local", **kwargs,
    ))


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("reason", ["content_filter", "duplicate_id"])
def test_rejected_tools_never_create_cards(monkeypatch, db_path, backup, stream, reason):
    monkeypatch.setenv("OPENAI_STREAM", str(stream))
    hosts = []
    call = dict(_tool("propose_fridge_update", added=[{"name": "番茄", "amount": 2}]), id="same")
    calls = [call] if reason == "content_filter" else [call, dict(call, id=" same ")]
    finish = "content_filter" if reason == "content_filter" else "tool_calls"

    def handler(request):
        hosts.append(request.url.host)
        assert json.loads(request.content)["tools"]
        if not stream:
            return httpx.Response(200, json=_completion(None, calls=calls, finish=finish))
        delta = {"tool_calls": [dict(tc, index=i) for i, tc in enumerate(calls)]}
        event = {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n".encode())

    _transport(monkeypatch, handler)
    result = _dine(db_path)
    assert hosts == [PRIMARY]
    assert result["actions"] == [] and result["tools_used"] == []
    assert result["error_code"] == "invalid_response" and result["retryable"] is True


def test_missing_and_reused_tool_ids_are_paired_across_rounds(monkeypatch, db_path):
    turns = []

    def handler(request):
        messages = json.loads(request.content)["messages"]
        turns.append(messages)
        if len(turns) == 1:
            call = _tool("get_fridge_inventory")
        elif len(turns) == 2:
            previous = next(m["tool_calls"][0]["id"] for m in messages if m.get("tool_calls"))
            call = dict(_tool("get_menu_and_recipes"), id=previous)
        else:
            return httpx.Response(200, json=_completion("已查看"))
        return httpx.Response(200, json=_completion(None, calls=[call], finish="tool_calls"))

    _transport(monkeypatch, handler)
    result = _dine(db_path)
    assert result["reply"] == "已查看" and len(turns) == 3
    ids = [tc["id"] for m in turns[-1] for tc in m.get("tool_calls", [])]
    assert len(ids) == len(set(ids)) == 2 and all(i.strip() for i in ids)
    assert [m["tool_call_id"] for m in turns[-1] if m["role"] == "tool"] == ids


@pytest.mark.parametrize("flag", ["true", "yes"])
def test_unlimited_skips_monthly_and_default_daily_but_keeps_ledger(monkeypatch, db_path, flag):
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", flag)
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "0")
    for _ in range(60):
        openai_agent.record_usage(db_path, openid=OWNER, task="agent_chat", model="gpt-4.1-mini",
                                  prompt_tokens=500, completion_tokens=50, cached_tokens=0, latency_ms=1)
    openai_agent.check_quota(db_path, OWNER)
    _transport(monkeypatch, lambda request: httpx.Response(200, json=_completion()))
    assert _chat(db_path=db_path)[1]["endpoint"] == "primary"
    status = openai_agent.get_status(db_path, OWNER)
    assert status["budget_unlimited"] is True and status["remaining_usd"] is None and status["ready"] is True
    assert status["user_daily_calls"] == 61 and status["monthly_spent_usd"] > 0
    assert openai_agent.remaining_budget_usd(db_path) is None

    monkeypatch.setenv("OPENAI_DAILY_USER_LIMIT", "60")
    with pytest.raises(openai_agent.OpenAIQuotaError) as error:
        _chat(db_path=db_path)
    assert error.value.code == "daily_limit_reached"
    assert openai_agent.get_status(db_path, OWNER)["ready"] is False


@pytest.mark.parametrize(("flag", "monthly"), [(None, "0"), ("maybe", "0"), ("false", "-1")])
def test_nonpositive_monthly_budget_still_blocks(monkeypatch, db_path, flag, monthly):
    if flag is not None:
        monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", flag)
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", monthly)
    status = openai_agent.get_status(db_path, OWNER)
    assert status["budget_unlimited"] is False and status["remaining_usd"] == 0 and status["ready"] is False
    with pytest.raises(openai_agent.OpenAIQuotaError) as error:
        _chat(db_path=db_path)
    assert error.value.code == "budget_exhausted"


def test_unlimited_primary_does_not_bypass_backup_budget(monkeypatch, db_path, backup):
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "0.01")
    openai_agent.record_usage(db_path, openid=OWNER, task="agent_chat", model="gpt-4.1-mini",
                              prompt_tokens=100000, completion_tokens=20, cached_tokens=0, latency_ms=1,
                              endpoint_role="fallback")
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(530)

    _transport(monkeypatch, handler)
    with pytest.raises(openai_agent.OpenAIQuotaError) as error:
        _chat(db_path=db_path)
    assert error.value.code == "budget_exhausted" and hosts == [PRIMARY]


@pytest.mark.parametrize("model", ["gpt-4.1-mini", "sk-unit-primary", "https://private.invalid/v1", "unit-relay-token"])
def test_health_reports_version_catalog_and_public_llm_fields(monkeypatch, backup, model):
    monkeypatch.setenv("OPENAI_MODEL_MAIN", model)
    monkeypatch.setenv("OPENAI_RELAY_TOKEN", "unit-relay-token")
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "yes")
    with TestClient(main.app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == "3.3.0" and body["status"] == "ok"
    assert body["recipes_count"] > 0 and body["city_count"] > 0
    assert body["llm_ready"] is True and body["llm_unlimited"] is True
    assert body["llm_model"] == (model if model == "gpt-4.1-mini" else "")
    for secret in ("://", PRIMARY, BACKUP, "private.invalid", "sk-unit-", "unit-relay-token"):
        assert secret not in response.text


@pytest.mark.parametrize(("failure", "code"), [
    ("read", "upstream_timeout"), ("server", "upstream_error"), ("zero_rounds", "upstream_timeout"),
])
def test_dining_failure_reports_elapsed_time_and_retry(monkeypatch, db_path, failure, code):
    calls = []

    def handler(request):
        calls.append(request.url.host)
        if failure == "read":
            raise httpx.ReadTimeout("read timed out", request=request)
        return httpx.Response(500)

    _transport(monkeypatch, handler)
    before = time.monotonic()
    result = _dine(db_path, deadline=before if failure == "zero_rounds" else before + 10)
    elapsed_ms = (time.monotonic() - before) * 1000
    assert 0 < result["meta"]["latency_ms"] <= elapsed_ms + 0.1
    assert result["engine"] == "fallback" and result["meta"]["rounds"] == 0
    assert result["error_code"] == code and result["retryable"] is True
    assert result["actions"] == [] and bool(calls) == (failure != "zero_rounds")


def test_spoiled_remark_excluded_from_fridge_context(db_path):
    context = dining_agent.load_agent_context(db_path, OWNER, fridge_scope="local", client_context={
        "fridge_items": [{"name": "牛肉", "remark": "发臭，不能吃"}, {"name": "土豆", "remark": "今日买入"}],
    })
    assert [item["name"] for item in context["fridge"]] == ["土豆"]


def _room(db_path, user, action, **fields):
    result = collab_rooms.handle_collab_action(db_path, user, {"action": action, **fields})
    assert "error" not in result
    return result["room"]


def test_failed_room_read_cannot_create_unversioned_replacement(monkeypatch, db_path):
    room = _room(db_path, OWNER, "createMenu", hostName="甲")
    args = {"mode": "replace_planned", "dishes": [{"title": "清炒土豆"}]}
    context = dining_agent.load_agent_context(db_path, OWNER, room_code=room["code"], fridge_scope="local")
    card, _ = dining_agent._build_action_card("propose_menu_dishes", args, context, [])
    assert card["payload"]["expectedRevision"] == room["revision"]

    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("read unavailable")

    monkeypatch.setattr(collab_rooms, "read_room_and_fridge_snapshot", unavailable)
    monkeypatch.setattr(collab_rooms, "handle_collab_action", unavailable)
    failed = dining_agent.load_agent_context(db_path, OWNER, room_code=room["code"],
                                             client_context={"room_revision": room["revision"]})
    assert failed["room_revision_unavailable"] and failed["room_revision"] is None
    card, rejection = dining_agent._build_action_card("propose_menu_dishes", args, failed, [])
    assert card is None and rejection["ok"] is False and "版本" in rejection["error"]


@pytest.mark.parametrize("scope", ["personal_cloud", "room"])
def test_fridge_replay_refreshes_revision_without_reapplying(db_path, scope):
    code = _room(db_path, OWNER, "createMenu", hostName="甲")["code"] if scope == "room" else ""
    action = dict(db_path=db_path, openid=OWNER, action_type="update_fridge", action_id="act_v320_fridge",
                  room_code=code, fridge_scope=scope, payload={"added": [{"name": "番茄"}], "expectedRevision": 0})
    first = dining_agent.apply_agent_action(**action)
    assert first["ok"] and first["fridge"]["revision"] == 1
    latest = _room(db_path, OWNER, "changeFridge", code=code,
                   added=[{"name": "土豆", "storedDate": dining_agent._today_iso()}])
    assert latest["revision"] > first["fridge"]["revision"]
    replay = dining_agent.apply_agent_action(**action)
    assert replay["ok"] and replay["fridge_revision"] == latest["revision"]
    assert _room(db_path, OWNER, "getFridge", code=code) == latest


def _png(image):
    raw = BytesIO()
    image.save(raw, format="PNG")
    return raw.getvalue()


def _image_payload(raw, **kwargs):
    return {"mime": "image/png", "data_base64": base64.b64encode(raw).decode(), **kwargs}


def _rows(db_path, sql):
    with closing(sqlite3.connect(db_path)) as db:
        return db.execute(sql).fetchall()


@pytest.mark.parametrize("vision_flags", [{"analyze_mode": "fridge"}, {"remove_bg": True}])
def test_intermediate_chunks_bypass_full_vision_slots(monkeypatch, db_path, vision_flags):
    monkeypatch.setattr(main, "_VISION_WAIT_SECONDS", 0.05)
    raw = _png(Image.new("RGB", (80, 80), "orange"))
    encoded = base64.b64encode(raw).decode()
    parts = [encoded[:64], encoded[64:128], encoded[128:]]
    packet = dict(mime="image/png", upload_id="slots_v320", total_chunks=3, **vision_flags)

    async def exercise():
        slots = main.CapacityLimiter(1)
        token = main._VISION_SLOTS.set(slots)
        try:
            async with slots, httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app), base_url="http://testserver",
                headers={"X-Wx-Openid": OWNER},
            ) as client:
                for index, part in enumerate(parts):
                    response = await client.post("/api/v1/collab/media", json={
                        **packet, "chunk_index": index, "data_base64": part,
                    })
                    if index < 2:
                        assert response.status_code == 200
                        assert response.json()["received"] == index + 1 and response.json()["complete"] is False
                    else:
                        assert response.status_code == 429
                        assert "识图请求繁忙" in response.json()["detail"]
        finally:
            main._VISION_SLOTS.reset(token)

    asyncio.run(exercise())
    assert _rows(db_path, "SELECT chunk_index FROM collab_media_chunks ORDER BY chunk_index") == [(0,), (1,)]


@pytest.mark.parametrize("timeout_exc", [httpx.ReadTimeout("vision timeout"), TimeoutError("builtin timeout")])
def test_final_chunk_vision_timeout_preserves_retry_and_receipt(monkeypatch, db_path, timeout_exc):
    raw = _png(Image.new("RGB", (80, 80), "blue"))
    encoded = base64.b64encode(raw).decode()
    packet = dict(mime="image/png", upload_id="retry_v320", total_chunks=2, analyze_mode="fridge")
    first = dict(packet, chunk_index=0, data_base64=encoded[:64])
    last = dict(packet, chunk_index=1, data_base64=encoded[64:])
    attempts = []

    def analyze(data, **kwargs):
        attempts.append(data)
        if len(attempts) == 1:
            raise timeout_exc
        return raw, True, {"engine": "offline", "ingredients": [{"name": "蓝莓"}]}

    monkeypatch.setattr(collab_rooms, "cutout_and_analyze_photo", analyze)
    assert collab_rooms.upload_collab_media(db_path, OWNER, first)["complete"] is False
    assert not attempts
    with pytest.raises(type(timeout_exc)):
        collab_rooms.upload_collab_media(db_path, OWNER, last)
    assert _rows(db_path, "SELECT chunk_index, chunk_data FROM collab_media_chunks ORDER BY chunk_index") == [
        (0, encoded[:64]), (1, encoded[64:]),
    ]
    assert not _rows(db_path, "SELECT media_id FROM collab_media")
    assert not _rows(db_path, "SELECT media_id FROM collab_media_uploads")
    saved = collab_rooms.upload_collab_media(db_path, OWNER, last)
    assert saved["ingredients"] == [{"name": "蓝莓"}]
    assert collab_rooms.upload_collab_media(db_path, OWNER, last) == saved
    assert attempts == [raw, raw]
    assert not _rows(db_path, "SELECT chunk_index FROM collab_media_chunks")
    assert _rows(db_path, "SELECT media_id FROM collab_media_uploads") == [(saved["media_id"],)]
    assert _rows(db_path, "SELECT media_id FROM collab_media") == [(saved["media_id"],)]


@pytest.mark.parametrize(("box", "channel"), [([50, 100, 450, 900], 0), ([550, 100, 950, 900], 2)])
def test_cached_original_refined_to_box_selected_sticker(monkeypatch, db_path, box, channel):
    image = Image.new("RGB", (400, 200), "white")
    matte = Image.new("L", image.size, 0)
    for x, color in [(100, "red"), (300, "blue")]:
        bounds = (x - 70, 30, x + 70, 170)
        ImageDraw.Draw(image).ellipse(bounds, fill=color)
        ImageDraw.Draw(matte).ellipse(bounds, fill=255)
    original = _png(image)
    preview = _png(Image.new("RGBA", (80, 80), (0, 255, 0, 128)))
    monkeypatch.setattr(collab_rooms, "remove_background_to_png", lambda data: (preview, True))
    uploaded = collab_rooms.upload_collab_media(db_path, OWNER, _image_payload(original, remove_bg=True))
    media_id = uploaded["media_id"]
    assert photo_vision.get_original_media(media_id) == original

    def analyze(data, **kwargs):
        assert data == original and kwargs["include_subject_box"] is True
        return {"engine": "offline", "subject_box": box, "ingredients": []}

    # Provide only the foreground prediction. Real box selection, polishing,
    # PNG rendering, persistence and read authorization run below.
    monkeypatch.setattr(photo_vision, "analyze_food_photo", analyze)
    monkeypatch.setattr(photo_vision, "_precompute_matte", lambda rgb, mode: (rgb, np.asarray(matte)))
    assert collab_rooms.analyze_collab_media(db_path, MEMBER, media_id, refine_cutout=True) is None
    result = collab_rooms.analyze_collab_media(db_path, OWNER, media_id, refine_cutout=True)
    assert result["cutout"] is True and result["refined_mime"] == "image/png"
    assert "subject_box" not in result and result["refined_media_id"] != media_id
    refined_id = result["refined_media_id"]
    assert photo_vision.get_original_media(refined_id) == original
    sticker = collab_rooms.get_collab_media(db_path, refined_id, openid=OWNER)
    assert sticker["ref"] == result["refined_ref"]
    assert collab_rooms.get_collab_media(db_path, refined_id, openid=MEMBER) is None
    with Image.open(BytesIO(base64.b64decode(sticker["data_base64"]))) as png:
        assert png.format == "PNG"
        rgba = np.asarray(png.convert("RGBA"))
    assert rgba[:, :, 3].min() == 0
    opaque = rgba[rgba[:, :, 3] > 200].astype(int)
    difference = opaque[:, channel] - opaque[:, 2 - channel]
    assert np.count_nonzero(difference > 100) > 1000
    assert np.count_nonzero(difference < -100) == 0


def test_delete_account_purges_private_media_and_retains_live_references(db_path):
    def upload(user, color):
        return collab_rooms.upload_collab_media(db_path, user, _image_payload(_png(Image.new("RGB", (64, 64), color))))

    private = upload(OWNER, "red")
    shared = upload(OWNER, "blue")
    independent = upload(OWNER, "green")
    assert upload(MEMBER, "green")["media_id"] == independent["media_id"]
    for media in (private, shared, independent):
        photo_vision.cache_original_media(media["media_id"], b"private original")
    code = _room(db_path, MEMBER, "create", hostName="乙", dishes=[])["code"]
    _room(db_path, OWNER, "join", code=code, name="甲")
    # The other member may reference the image only after a legitimate share.
    assert collab_rooms.get_collab_media(db_path, shared["media_id"], openid=MEMBER) is None
    _room(db_path, OWNER, "add", code=code, dish={"id": "source", "title": "甲菜", "photo": shared["ref"]})
    _room(db_path, MEMBER, "add", code=code, dish={"id": "copy", "title": "乙菜", "photo": shared["ref"]})
    assert len(_rows(db_path, "SELECT media_id FROM collab_media_owners")) == 4

    assert _room(db_path, OWNER, "deleteAccount") is None
    assert dict(_rows(db_path, "SELECT media_id, owner_id FROM collab_media")) == {
        shared["media_id"]: "", independent["media_id"]: MEMBER,
    }
    assert _rows(db_path, "SELECT media_id, openid FROM collab_media_owners") == [(independent["media_id"], MEMBER)]
    assert [dish["photo"] for dish in _room(db_path, MEMBER, "get", code=code)["dishes"]] == [shared["ref"]]
    assert collab_rooms.get_collab_media(db_path, shared["media_id"], openid=MEMBER) is not None
    assert collab_rooms.get_collab_media(db_path, private["media_id"], openid=MEMBER) is None
    for media in (private, shared, independent):
        assert photo_vision.get_original_media(media["media_id"]) is None
        assert collab_rooms.get_collab_media(db_path, media["media_id"], openid=OWNER) is None


def test_fallback_monthly_budget_isolated_from_unlimited_primary_spend(monkeypatch, db_path, backup):
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "0.02")
    # Primary consumes $0.05 (exceeds fallback's $0.02 cap), recorded under endpoint_role='primary'.
    openai_agent.record_usage(
        db_path, openid=OWNER, task="agent_chat", model="gpt-6.3-astra",
        prompt_tokens=10000, completion_tokens=5000, cached_tokens=0, latency_ms=100.0, endpoint_role="primary",
    )
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        if request.url.host == PRIMARY:
            return httpx.Response(503, json={"error": {"message": "down"}})
        return httpx.Response(200, json=_completion("backup ok"))

    _transport(monkeypatch, handler)
    result, meta = _chat(False, db_path=db_path, timeout_s=10)
    assert meta["endpoint"] == "fallback"
    assert hosts == [PRIMARY, BACKUP]
    assert result["choices"][0]["message"]["content"] == "backup ok"
    roles = _rows(db_path, "SELECT endpoint_role FROM openai_usage_ledger ORDER BY id")
    assert roles[0] == ("primary",) and roles[-1] == ("fallback",)


def test_custom_override_to_fallback_enforces_fallback_budget_and_path_isolation(monkeypatch, backup):
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "0.0")
    cfg = openai_agent.load_config()
    fb_override = openai_agent._apply_cfg_overrides(
        cfg, base_url_override=f"https://{BACKUP}/v1", api_key_override="sk-unit-backup",
    )
    assert fb_override.endpoint_role == "fallback"
    assert fb_override.monthly_budget_usd == 0.0
    assert fb_override.budget_unlimited is False
    # Equivalent canonical URL variants (:443, mixed case host, IDNA dot, //v1, /./, /chat/completions) must still enforce fallback budget!
    for variant in (
        f"https://{BACKUP}/v1/chat/completions",
        f"https://{BACKUP.upper()}:443/v1/./chat/completions",
        f"https://{BACKUP}:443/v1/.",
        f"https://{BACKUP}//v1",
        f"https://{BACKUP.replace('.', '。')}/v1",
    ):
        fb_var = openai_agent._apply_cfg_overrides(cfg, base_url_override=variant, api_key_override="sk-other-key")
        assert fb_var.endpoint_role == "fallback"
        assert fb_var.monthly_budget_usd == 0.0
        assert fb_var.budget_unlimited is False
    # Shared URL between primary (budget $0) and fallback (unlimited) with different keys must NOT grant primary key unlimited!
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "false")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "0")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", f"https://{PRIMARY}/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-fb-diff")
    monkeypatch.setenv("OPENAI_FALLBACK_BUDGET_UNLIMITED", "true")
    shared_cfg = openai_agent.load_config()
    pri_ov = openai_agent._apply_cfg_overrides(
        shared_cfg, base_url_override=f"https://{PRIMARY}:443/v1/./chat/completions", api_key_override="sk-unit-primary",
    )
    assert pri_ov.endpoint_role == "primary"
    assert pri_ov.budget_unlimited is False
    assert pri_ov.monthly_budget_usd == 0.0
    # Percent-encoded paths must never double-decode into another endpoint's wire path.
    enc_cfg = openai_agent._apply_cfg_overrides(
        cfg, base_url_override=f"https://{BACKUP}/v1/chat/completions%23note", api_key_override="sk-other-key",
    )
    assert httpx.URL(openai_agent._chat_url(enc_cfg)).raw_path == b"/v1/chat/completions%23note/chat/completions"
    enc_cfg2 = openai_agent._apply_cfg_overrides(
        cfg, base_url_override=f"https://{BACKUP}/tenant%2520a/v1", api_key_override="sk-other-key",
    )
    assert httpx.URL(openai_agent._chat_url(enc_cfg2)).raw_path == b"/tenant%2520a/v1/chat/completions"
    # Same-origin different path with shared key: overriding primary endpoint must stay on primary's stricter $0 budget!
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "false")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "0")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", f"https://{PRIMARY}/backup/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-unit-primary")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "35")
    monkeypatch.setenv("OPENAI_FALLBACK_BUDGET_UNLIMITED", "false")
    same_org_cfg = openai_agent.load_config()
    pri_same_org = openai_agent._apply_cfg_overrides(
        same_org_cfg, base_url_override=f"https://{PRIMARY.upper()}:443//v1/chat/completions", api_key_override="sk-unit-primary",
    )
    assert pri_same_org.endpoint_role == "primary"
    assert pri_same_org.monthly_budget_usd == 0.0
    # Same-origin different path must NOT inherit primary's budget_unlimited flag.
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    cfg2 = openai_agent.load_config()
    alt_path = openai_agent._apply_cfg_overrides(
        cfg2, base_url_override=f"https://{PRIMARY}/alt/v1", api_key_override="sk-other",
    )
    assert alt_path.budget_unlimited is False


def test_legacy_migrated_ledger_rows_conservatively_count_against_fallback_budget(monkeypatch, tmp_path, backup):
    legacy_db = str(tmp_path / "legacy_v312.db")
    month_key = openai_agent._now_china().strftime("%Y-%m")
    day_key = openai_agent._now_china().strftime("%Y-%m-%d")
    with closing(sqlite3.connect(legacy_db)) as db:
        db.execute(
            """CREATE TABLE openai_usage_ledger (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   month_key TEXT NOT NULL, day_key TEXT NOT NULL, openid_hash TEXT NOT NULL,
                   task TEXT NOT NULL, model TEXT NOT NULL,
                   prompt_tokens INTEGER NOT NULL DEFAULT 0, completion_tokens INTEGER NOT NULL DEFAULT 0,
                   cached_tokens INTEGER NOT NULL DEFAULT 0, estimated_usd REAL NOT NULL DEFAULT 0.0,
                   reserved_usd REAL NOT NULL DEFAULT 0.0, status TEXT NOT NULL DEFAULT 'settled',
                   latency_ms REAL NOT NULL DEFAULT 0.0, created_at TEXT NOT NULL
               )"""
        )
        db.execute(
            """INSERT INTO openai_usage_ledger
               (month_key, day_key, openid_hash, task, model, estimated_usd, status, created_at)
               VALUES (?, ?, 'legacyhash', 'agent_chat', 'gpt-4.1-mini', 0.05, 'settled', '2026-12-29T10:00:00')""",
            (month_key, day_key),
        )
        db.commit()
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "0.02")
    _transport(monkeypatch, lambda req: httpx.Response(530))
    with pytest.raises(openai_agent.OpenAIQuotaError) as exc:
        _chat(db_path=legacy_db)
    assert exc.value.code == "budget_exhausted"
    with closing(sqlite3.connect(legacy_db)) as db:
        assert db.execute("SELECT endpoint_role FROM openai_usage_ledger").fetchall() == [("legacy",)]


def test_original_cache_bound_to_uploader_blocks_delete_transfer_toctou(db_path):
    raw = _png(Image.new("RGB", (64, 64), "green"))
    uploaded = collab_rooms.upload_collab_media(db_path, OWNER, _image_payload(raw))
    media_id = uploaded["media_id"]
    photo_vision.cache_original_media(media_id, b"owner-only-original", openid=OWNER)
    assert photo_vision.get_original_media(media_id, openid=OWNER) == b"owner-only-original"
    assert photo_vision.get_original_media(media_id, openid=MEMBER) is None


def test_ephemeral_media_refine_cutout_stays_ephemeral(monkeypatch, db_path):
    image = Image.new("RGB", (200, 200), "white")
    matte = Image.new("L", image.size, 0)
    ImageDraw.Draw(image).ellipse((40, 40, 160, 160), fill="red")
    ImageDraw.Draw(matte).ellipse((40, 40, 160, 160), fill=255)
    original = _png(image)
    uploaded = collab_rooms.upload_collab_media(
        db_path, OWNER, {**_image_payload(original, remove_bg=False), "ephemeral": True},
    )
    temp_id = uploaded["media_id"]
    assert temp_id.startswith("mt_")
    monkeypatch.setattr(
        photo_vision, "analyze_food_photo",
        lambda data, **kw: {"engine": "offline", "subject_box": [150, 150, 850, 850], "ingredients": []},
    )
    monkeypatch.setattr(photo_vision, "_precompute_matte", lambda rgb, mode: (rgb, np.asarray(matte)))
    result = collab_rooms.analyze_collab_media(db_path, OWNER, temp_id, refine_cutout=True)
    assert result["cutout"] is True
    assert result["refined_media_id"].startswith("mt_")
    assert not _rows(db_path, "SELECT media_id FROM collab_media")
    assert photo_vision.get_original_media(result["refined_media_id"]) is None


def test_out_of_order_chunks_and_corrupt_image_chunk_cleanup(db_path):
    corrupt = b"\x89PNG\r\n\x1a\n" + b"truncated-corrupt-body" * 4
    encoded = base64.b64encode(corrupt).decode()
    packet = dict(mime="image/png", upload_id="ooo_corrupt_v320", total_chunks=2, analyze_mode="fridge")
    chunk1 = dict(packet, chunk_index=1, data_base64=encoded[40:])
    chunk0 = dict(packet, chunk_index=0, data_base64=encoded[:40])
    assert collab_rooms.chunk_upload_completes(db_path, OWNER, chunk1) is False
    assert collab_rooms.upload_collab_media(db_path, OWNER, chunk1, validate_original=True)["complete"] is False
    # Out-of-order chunk 0 now completes the upload and must be detected for _VISION_SLOTS!
    assert collab_rooms.chunk_upload_completes(db_path, OWNER, chunk0) is True
    with pytest.raises(openai_agent.ImageInputError):
        collab_rooms.upload_collab_media(db_path, OWNER, chunk0, validate_original=True)
    # Corrupted image chunks are discarded instead of lingering until TTL.
    assert not _rows(db_path, "SELECT chunk_index FROM collab_media_chunks")


def test_sse_early_stop_without_event_stream_content_type_and_extra_header_redaction(monkeypatch):
    monkeypatch.setenv("OPENAI_STREAM", "true")
    monkeypatch.setenv("OPENAI_EXTRA_HEADERS", json.dumps({"X-Api-Key": "secret-hdr-val"}))
    cfg = openai_agent.load_config()
    assert openai_agent.public_model_name(cfg, "secret-hdr-val") == ""

    class HeldNoCT(httpx.SyncByteStream):
        def __iter__(self):
            yield b'data: {"choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n'
            yield b"data: [DONE]\n\n"
            threading.Event().wait(1.5)
            pytest.fail("Read past terminal SSE without content-type")

    _transport(monkeypatch, lambda req: httpx.Response(200, headers={}, stream=HeldNoCT()))
    start = time.monotonic()
    result, _ = _chat(False, timeout_s=3)
    assert time.monotonic() - start < 1.0
    assert result["choices"][0]["message"]["content"] == "ok"
