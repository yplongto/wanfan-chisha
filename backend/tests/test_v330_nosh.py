"""Offline v3.3 regressions for original photos, temporary media and food safety."""

from __future__ import annotations

import base64
from collections import OrderedDict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import time
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import collab_rooms, db_sync, dining_agent, main, openai_agent, photo_vision
from app.store import Store


OWNER = "nosh-owner"
MEMBER = "nosh-member"
MEDIA = "/api/v1/collab/media"
ANALYZE = "/api/v1/collab/analyze-photo"
ROOM = "/api/v1/collab/room"
BATCH = "/api/v1/agent/scan-fridge-batch"
APPLY = "/api/v1/agent/apply-action"
LEFT = [50, 100, 450, 900]
RIGHT = [550, 100, 950, 900]


@pytest.fixture(autouse=True)
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "nosh.db"
    for key in list(os.environ):
        if key.startswith("OPENAI_") or key in {
            "CLOUDRUN_SNAPSHOT_GUARD", "WANFAN_TRUSTED_GATEWAY_TOKEN", "WANFAN_GATEWAY_SECRET",
        }:
            monkeypatch.delenv(key)
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("OPENAI_BASE_URL", "https://vision.invalid/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-nosh-test")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-4.1-mini")
    monkeypatch.setenv("OPENAI_WIRE_API", "chat_completions")
    monkeypatch.setenv("OPENAI_ENABLED", "true")
    monkeypatch.setenv("OPENAI_VISION_PARALLEL", "true")
    monkeypatch.setattr(db_sync, "_sync", db_sync._DatabaseSync(db_sync._Config(None, False, "", "")))
    monkeypatch.setattr(photo_vision, "_ORIGINAL_IMAGE_CACHE", OrderedDict())
    monkeypatch.setattr(photo_vision, "_SOURCE_TOKEN_CACHE", OrderedDict())
    monkeypatch.setattr(collab_rooms, "_SOURCE_RECEIPTS", {})
    monkeypatch.setitem(main.app.state._state, "store", None)
    monkeypatch.setitem(main.app.state._state, "llm", None)
    openai_agent._reset_runtime_caches()
    yield path
    openai_agent._reset_runtime_caches()
    if main.app.state.store is not None:
        main.app.state.store.close()


@pytest.fixture(autouse=True)
def gateway(monkeypatch):
    mock = SimpleNamespace(calls=[], replies=[])

    def respond(request):
        mock.calls.append(request.url.host)
        if not mock.replies:
            pytest.fail("Unexpected model request")
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": json.dumps(mock.replies.pop(0))},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 45},
        })

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", transport)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", transport)
    return mock


@pytest.fixture
def client():
    with TestClient(main.app, headers={"X-Wx-Openid": OWNER}) as api:
        yield api


@pytest.fixture
def china_midnight(monkeypatch):
    # Still February 29 in UTC. Exercise the production timezone conversion.
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2028, 2, 29, 16, 1, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", Clock)


def _png(image):
    buf = BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def photo(monkeypatch):
    image = Image.new("RGB", (400, 200), "white")
    matte = Image.new("L", image.size)
    for x, color in [(100, "red"), (300, "blue")]:
        bounds = (x - 70, 30, x + 70, 170)
        ImageDraw.Draw(image).ellipse(bounds, fill=color)
        ImageDraw.Draw(matte).ellipse(bounds, fill=255)
    # The preview has neither original subject. Reapplying a box to it cannot pass.
    preview = _png(Image.new("RGBA", (80, 80), (0, 255, 0, 128)))
    monkeypatch.setattr(collab_rooms, "remove_background_to_png", lambda data: (preview, True))
    monkeypatch.setattr(photo_vision, "_precompute_matte", lambda rgb, mode: (rgb, np.asarray(matte)))
    return {"mime": "image/png", "data_base64": base64.b64encode(_png(image)).decode()}


def _post(client, url, payload, user=OWNER, status=200):
    response = client.post(url, json=payload, headers={"X-Wx-Openid": user})
    assert response.status_code == status, response.text[:240]
    return response.json()


def _upload(client, photo, user=OWNER, **fields):
    return _post(client, MEDIA, {**photo, "photo_flow": 2, **fields}, user)


def _source(saved):
    return {"media_id": saved["media_id"], "source_token": saved["source_token"]}


def _cutout(saved, box=LEFT):
    return {**_source(saved), "mode": "cutout", "subject_box": box}


def _unavailable(client, saved, user=OWNER):
    for payload in (_source(saved), _cutout(saved)):
        assert _post(client, ANALYZE, payload, user, 409)["code"] == "ORIGINAL_UNAVAILABLE"


def _rows(path, sql, params=()):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(sql, params).fetchall()


def _snapshot(path: Path):
    raw = gzip.decompress(db_sync._snapshot(path))
    copy = path.with_name("snapshot.db")
    copy.write_bytes(raw)
    assert _rows(copy, "PRAGMA quick_check") == [("ok",)]
    return copy, raw


def test_identical_uploads_isolate_tokens_even_when_both_can_read_sticker(client, photo, gateway):
    before = datetime.now(timezone.utc)
    first = _upload(client, photo, analyze_mode="fridge")
    second = _upload(client, photo, MEMBER)
    assert first["media_id"] == second["media_id"]
    assert first["source_token"] != second["source_token"]
    for saved, user, other in [(first, OWNER, MEMBER), (second, MEMBER, OWNER)]:
        assert saved["source_token"] and "engine" not in saved
        assert before < datetime.fromisoformat(saved["source_expires_at"]) <= datetime.now(timezone.utc) + timedelta(minutes=10)
        sticker = client.get(f"{MEDIA}/{saved['media_id']}", headers={"X-Wx-Openid": user})
        assert sticker.status_code == 200 and "source_token" not in sticker.json()
        _unavailable(client, saved, other)
        _unavailable(client, {**saved, "source_token": saved["source_token"] + "x"}, user)
        assert _post(client, ANALYZE, _cutout(saved), user)["cutout"] is True
    assert gateway.calls == []


def test_missing_token_and_wrong_media_never_fall_back_to_sticker(client, photo, monkeypatch):
    saved = _upload(client, photo)
    other = _upload(client, photo, ephemeral=True)

    def forbidden(*args, **kwargs):
        pytest.fail("Missing or mismatched credentials reached image processing")

    monkeypatch.setattr(photo_vision, "refine_cutout_with_box", forbidden)
    monkeypatch.setattr(photo_vision, "analyze_food_photo", forbidden)
    _unavailable(client, {**other, "source_token": saved["source_token"]})
    _unavailable(client, {**saved, "source_token": ""})
    missing = {"media_id": saved["media_id"], "mode": "cutout", "subject_box": LEFT}
    assert _post(client, ANALYZE, missing, status=409)["code"] == "ORIGINAL_UNAVAILABLE"


def test_lru_evicts_only_least_recently_used_credential(client, photo, monkeypatch):
    monkeypatch.setattr(photo_vision, "_MAX_ORIGINAL_IMAGES", 2)
    first, second = _upload(client, photo), _upload(client, photo)
    assert _post(client, ANALYZE, _cutout(first))["cutout"] is True
    third = _upload(client, photo)
    _unavailable(client, second)
    for saved in (first, third):
        assert _post(client, ANALYZE, _cutout(saved))["cutout"] is True


def test_source_ttl_is_absolute_even_after_recent_use(client, photo, monkeypatch):
    now = 100.0
    monkeypatch.setattr(photo_vision, "time", SimpleNamespace(monotonic=lambda: now))
    saved = _upload(client, photo)
    now += 599
    assert _post(client, ANALYZE, _cutout(saved))["cutout"] is True
    now += 1
    _unavailable(client, saved)
    assert client.get(f"{MEDIA}/{saved['media_id']}").status_code == 200


def test_expiry_during_refinement_discards_rendered_sticker(client, photo, monkeypatch, db_path):
    now = 100.0
    monkeypatch.setattr(photo_vision, "time", SimpleNamespace(monotonic=lambda: now))
    saved = _upload(client, photo)

    def finish_after_expiry(data, box, *, mode):
        nonlocal now
        now += 601
        return _png(Image.new("RGBA", (64, 64), "red")), True

    monkeypatch.setattr(photo_vision, "refine_cutout_with_box", finish_after_expiry)
    result = _post(client, ANALYZE, _cutout(saved), status=409)
    assert result["code"] == "ORIGINAL_UNAVAILABLE" and "refined_data_base64" not in result
    assert _rows(db_path, "SELECT media_id FROM collab_media") == [(saved["media_id"],)]


def test_delete_account_revokes_all_sources_but_preserves_other_uploader(client, photo):
    sources = [_upload(client, photo), _upload(client, photo, ephemeral=True)]
    other = _upload(client, photo, MEMBER)
    for saved in sources:
        assert photo_vision.get_original_by_token(saved["source_token"], openid=OWNER) == base64.b64decode(photo["data_base64"])
    assert _post(client, ROOM, {"action": "deleteAccount"})["room"] is None
    for saved in sources:
        assert photo_vision.get_original_by_token(saved["source_token"], openid=OWNER) is None
    assert _post(client, ANALYZE, _cutout(other), MEMBER)["cutout"] is True
    # Restore read access to the same sticker. The revoked credential must still fail.
    assert _upload(client, photo)["media_id"] == sources[0]["media_id"]
    _unavailable(client, sources[0])


@pytest.mark.parametrize("mode,box,channel", [("cutout", LEFT, 0), ("cutout", RIGHT, 2), ("fridge", RIGHT, 2)])
def test_explicit_box_selects_only_requested_pixels_without_llm(client, photo, gateway, mode, box, channel):
    saved = _upload(client, photo)
    result = _post(client, ANALYZE, {**_cutout(saved, box), "mode": mode})
    assert result["engine"] == "local_cutout" and result["cutout"] is True
    assert result["refined_mime"] == "image/png" and result["refined_media_id"] != saved["media_id"]
    sticker = client.get(f"{MEDIA}/{result['refined_media_id']}").json()
    assert sticker["ref"] == result["refined_ref"]
    with Image.open(BytesIO(base64.b64decode(sticker["data_base64"]))) as png:
        assert png.format == "PNG"
        rgba = np.asarray(png.convert("RGBA"))
    assert rgba[:, :, 3].min() == 0
    opaque = rgba[rgba[:, :, 3] > 200].astype(int)
    difference = opaque[:, channel] - opaque[:, 2 - channel]
    assert np.count_nonzero(difference > 100) > 1000
    assert np.count_nonzero(difference < -100) == 0
    assert gateway.calls == []


@pytest.mark.parametrize("box", [
    None, [], [1, 2, 300], [0, 0, 500, 500, 9], [False, 0, 500, 500],
    [0, 0.0, 500, 500], [0, 0, "500", 500], [-1, 0, 500, 500], [0, 0, 1001, 500],
    [0, -1, 500, 500], [0, 0, 500, 1001], [100, 0, 139, 500], [0, 100, 500, 139],
    [500, 0, 100, 500], [0, 500, 500, 100],
])
def test_cutout_rejects_invalid_coordinates_without_coercion(client, photo, box):
    _post(client, ANALYZE, _cutout(_upload(client, photo), box), status=422)


def test_cutout_rejects_missing_box_and_conflicting_options(client, photo):
    saved = _upload(client, photo)
    _post(client, ANALYZE, {**_source(saved), "mode": "cutout"}, status=422)
    _post(client, ANALYZE, {**_cutout(saved), "refine_cutout": False}, status=422)
    _post(client, ANALYZE, {**_cutout(saved), "source_token": False}, status=422)
    _post(client, ANALYZE, {**photo, "mode": "cutout", "subject_box": LEFT}, status=422)


@pytest.mark.parametrize("raises", [True, False])
def test_local_failure_never_retries_with_llm(client, photo, gateway, monkeypatch, raises):
    saved = _upload(client, photo)
    calls = []

    def fail(data, box, *, mode):
        calls.append((data, box, mode))
        if raises:
            raise RuntimeError("matte unavailable")
        return b"", False

    monkeypatch.setattr(photo_vision, "refine_cutout_with_box", fail)
    box = [960, 0, 1000, 40]
    result = _post(client, ANALYZE, {**_cutout(saved, box), "cutout_mode": "recipe"})
    assert calls == [(base64.b64decode(photo["data_base64"]), box, "recipe")]
    assert result == {"engine": "local_cutout", "cutout": False}
    assert gateway.calls == []


def test_temporary_cutout_cannot_be_promoted_or_extend_expiry(client, photo, db_path, monkeypatch):
    now = time.time()
    monkeypatch.setattr(collab_rooms, "time", SimpleNamespace(time=lambda: now))
    saved = _upload(client, photo, ephemeral=True)
    source = saved["media_id"]
    assert source.startswith("mt_")
    now += 60
    result = _post(client, ANALYZE, _cutout(saved))
    refined = result["refined_media_id"]
    assert result["cutout"] is True and refined.startswith("mt_") and refined != source
    deadlines = dict(_rows(db_path, "SELECT media_id, expires_at FROM collab_media_temp"))
    assert now < deadlines[refined] <= deadlines[source]
    assert not _rows(db_path, "SELECT media_id FROM collab_media")
    for mid in (source, refined):
        assert client.get(f"{MEDIA}/{mid}").status_code == 200
        assert client.get(f"{MEDIA}/{mid}", headers={"X-Wx-Openid": MEMBER}).status_code == 404
    copy, raw = _snapshot(db_path)
    assert not _rows(copy, "SELECT media_id FROM collab_media_temp")
    assert not _rows(copy, "SELECT media_id FROM collab_media")
    for mid, encoded in _rows(db_path, "SELECT media_id, data_base64 FROM collab_media_temp"):
        assert mid.encode() not in raw and encoded[80:160].encode() not in raw
    now = deadlines[source]
    for mid in (source, refined):
        assert client.get(f"{MEDIA}/{mid}").status_code == 404


def test_temporary_vision_bypasses_cache_reads_and_writes_but_settles_usage(client, photo, db_path, gateway):
    saved = _upload(client, photo, ephemeral=True)
    gateway.replies.extend({"items": [{"name": name}]} for name in ("苹果", "梨", "橙子"))
    payload = _source(saved)
    assert _post(client, ANALYZE, payload)["items"][0]["name"] == "苹果"
    assert not _rows(db_path, "SELECT cache_key FROM openai_response_cache")
    # Seed a normal cache hit for the same user, original bytes and task.
    for _ in range(2):
        assert _post(client, ANALYZE, photo)["items"][0]["name"] == "梨"
    cache = _rows(db_path, "SELECT cache_key, payload_json FROM openai_response_cache")
    assert len(cache) == 1
    assert _post(client, ANALYZE, payload)["items"][0]["name"] == "橙子"
    assert _rows(db_path, "SELECT cache_key, payload_json FROM openai_response_cache") == cache
    assert gateway.calls == ["vision.invalid"] * 3
    assert _rows(db_path, """SELECT task, status, prompt_tokens, completion_tokens, estimated_usd > 0
                             FROM openai_usage_ledger""") == [("vision_fridge", "settled", 120, 45, 1)] * 3


def _chunks(photo, upload_id, **fields):
    encoded = photo["data_base64"]
    return [{"mime": photo["mime"], "data_base64": chunk, "photo_flow": 2,
             "total_chunks": 2, "upload_id": upload_id, "chunk_index": index, **fields}
            for index, chunk in enumerate((encoded[:512], encoded[512:]))]


def test_temporary_completed_chunk_receipt_cannot_replay_after_expiry(client, photo, db_path, monkeypatch):
    now = time.time()
    monkeypatch.setattr(collab_rooms, "time", SimpleNamespace(time=lambda: now))
    first, last = _chunks(photo, "temp-nosh-01", ephemeral=True)
    assert _post(client, MEDIA, first)["complete"] is False
    saved = _post(client, MEDIA, last)
    assert saved["media_id"].startswith("mt_") and saved["source_token"]
    assert _post(client, MEDIA, last) == saved
    assert _rows(db_path, "SELECT ephemeral FROM collab_media_uploads") == [(1,)]
    copy, raw = _snapshot(db_path)
    assert not _rows(copy, "SELECT upload_id FROM collab_media_uploads")
    assert first["upload_id"].encode() not in raw and saved["source_token"].encode() not in raw
    now, = _rows(db_path, "SELECT expires_at FROM collab_media_temp")[0]
    retry = _post(client, MEDIA, last)
    assert retry == {"upload_id": first["upload_id"], "received": 1, "total_chunks": 2, "complete": False}
    assert not _rows(db_path, "SELECT upload_id FROM collab_media_uploads")
    replacement = _post(client, MEDIA, first)
    assert replacement["media_id"] != saved["media_id"] and replacement["source_token"] != saved["source_token"]


def test_snapshot_scrubs_pending_and_previously_deleted_original_chunks(client, photo, db_path):
    first, last = _chunks(photo, "permanent-sticker")
    assert _post(client, MEDIA, first)["complete"] is False
    assert _rows(db_path, "SELECT ephemeral, target_ephemeral, chunk_data FROM collab_media_chunks") == [
        (1, 0, first["data_base64"]),
    ]
    copy, raw = _snapshot(db_path)
    assert not _rows(copy, "SELECT upload_id FROM collab_media_chunks")
    marker = first["data_base64"][100:200].encode()
    assert marker not in raw
    saved = _post(client, MEDIA, last)
    assert saved["media_id"].startswith("m_") and saved["source_token"]
    assert not _rows(db_path, "SELECT upload_id FROM collab_media_chunks")

    # Simulate a prior SQLite writer leaving deleted bytes on a still-used page.
    for upload_id in ("keep-live-row", "discarded-chunk"):
        chunk, _ = _chunks(photo, upload_id)
        if upload_id == "keep-live-row":
            chunk.pop("photo_flow")
            chunk["remove_bg"] = False
            chunk["data_base64"] = last["data_base64"][:512]
        assert _post(client, MEDIA, chunk)["complete"] is False
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("PRAGMA secure_delete=OFF")
        db.execute("DELETE FROM collab_media_chunks WHERE upload_id = 'discarded-chunk'")
        db.commit()
        assert marker in db.serialize()
    copy, raw = _snapshot(db_path)
    assert marker not in raw and saved["source_token"].encode() not in raw
    assert _rows(copy, "SELECT upload_id FROM collab_media_chunks") == [("keep-live-row",)]
    assert _rows(copy, "SELECT media_id FROM collab_media") == [(saved["media_id"],)]
    assert _rows(copy, "SELECT media_id FROM collab_media_uploads") == [(saved["media_id"],)]


@pytest.mark.parametrize("invalid", [
    "0000-02-29", "2027-02-29", "2028-04-31", "2028-00-30", "2028-12-00",
    "2028-2-9", "2028-03-01T00:00:00", "２０２８-０３-０１", 20280301, True, None,
])
def test_packaging_date_requires_a_real_calendar_day(invalid):
    assert openai_agent.validate_iso_date(invalid) is None
    assert openai_agent.validate_iso_date("2028-02-29") == "2028-02-29"


@pytest.mark.parametrize("route", [ANALYZE, BATCH])
def test_label_evidence_and_review_survive_single_and_batch_scan(client, photo, gateway, china_midnight, route):
    gateway.replies.append({"items": [
        {"name": "牛奶", "expiry_date": "2028-03-04", "expiry_source": "calculated"},
        {"name": "酸奶", "production_date": "2028-02-28", "shelf_life_days": 3},
        {"name": "豆腐", "production_date": "2028-03-02", "expiry_date": "2028-03-05"},
        {"name": "面包", "production_date": "2028-03-01", "expiry_date": "2028-02-29"},
        {"name": "鸡蛋", "expiry_date": "2028-02-29"},
        {"name": "奶酪", "production_date": "2028-02-28", "shelf_life_days": 3, "expiry_date": "2028-04-01"},
    ]})
    result = _post(client, route, photo)
    assert result["engine"] == "openai_vision"
    assert gateway.calls == ["vision.invalid"]
    if route == BATCH:
        assert result["action"]["payload"]["added"] == result["items"]
    else:
        assert len(result["ingredients"]) == 6
    items = {item["name"]: item for item in result["items"]}
    assert items["牛奶"]["expiry_date"] == "2028-03-04" and items["牛奶"]["expiry_source"] == "printed"
    assert items["酸奶"]["expiry_date"] == "2028-03-02" and items["酸奶"]["expiry_source"] == "calculated"
    assert items["酸奶"]["shelf_life_days"] == 3 and items["酸奶"]["production_date"] == "2028-02-28"
    assert items["奶酪"]["expiry_date"] == "2028-04-01" and items["奶酪"]["expiry_source"] == "printed"
    assert {name for name, item in items.items() if item.get("status") == "review"} == {"豆腐", "面包", "鸡蛋", "奶酪"}


@pytest.mark.parametrize("route", [ANALYZE, BATCH])
def test_no_invented_expiry_or_cross_package_calculation(client, photo, gateway, china_midnight, route):
    gateway.replies.append({"items": [
        {"name": "生菜", "expiry_source": "printed"},
        {"name": "牛奶", "production_date": "2028-02-29"},
        {"name": "牛奶", "shelf_life_days": 5},
        {"name": "豆腐", "production_date": "2028-02-29", "shelf_life_days": True},
        {"name": "酸奶", "production_date": "2028-02-29", "shelf_life_days": "5"},
        {"name": "番茄", "production_date": "0000-02-29", "expiry_date": "2028-02-30", "shelf_life_days": 5},
    ]})
    result = _post(client, route, photo)
    entries = result["items"]
    if route == ANALYZE:
        assert len(entries) == 6 and len(result["ingredients"]) == 5
        entries = entries + result["ingredients"]
    else:
        assert len(entries) == 5
    for item in entries:
        assert item["expiry_date"] is None and item["expiry_source"] is None
        if item["name"] in ("豆腐", "酸奶"):
            assert item["shelf_life_days"] is None


@pytest.mark.parametrize("reverse", [False, True])
def test_same_name_packages_keep_individual_boxes_and_earliest_summary(client, photo, gateway, china_midnight, reverse):
    labels = [
        {"name": "牛奶", "box": LEFT, "expiry_date": "2028-03-09", "production_date": "2028-02-29"},
        {"name": "牛奶", "box": RIGHT, "expiry_date": "2028-03-04", "production_date": "2028-02-26"},
    ]
    gateway.replies.append({"items": labels[::-1] if reverse else labels})
    saved = _upload(client, photo)
    result = _post(client, ANALYZE, _source(saved))
    items = result["items"]
    assert len(items) == 2 and len({item["item_id"] for item in items}) == 2
    assert all(item["item_id"] and item["name"] == "牛奶" and item.get("status") != "review" for item in items)
    assert {item["expiry_date"]: item["box"] for item in items} == {"2028-03-09": LEFT, "2028-03-04": RIGHT}
    summary, = result["ingredients"]
    assert summary["name"] == "牛奶" and summary["status"] == "review"
    assert summary["expiry_date"] == "2028-03-04" and summary["production_date"] == "2028-02-26"
    assert summary["box"] == RIGHT and summary["expiry_source"] == "printed"
    assert _post(client, ANALYZE, _source(saved))["items"] == items
    assert gateway.calls == ["vision.invalid"]


def _room(client, action, **fields):
    result = _post(client, ROOM, {"action": action, **fields})
    assert "error" not in result
    return result["room"]


def _milk(**fields):
    return {"name": "牛奶", "storedDate": "2028-02-29", "unit": "盒", **fields}


@pytest.mark.parametrize("action", ["changeFridge", "batchFridge"])
@pytest.mark.parametrize("amount,clear", [(None, None), (4, None), (None, ""), (4, "")])
def test_fridge_dates_preserved_on_omission_and_cleared_only_explicitly(client, action, amount, clear):
    _room(client, action, added=[_milk(amount=2, expiryDate="2028-03-05", productionDate="2028-02-28")])
    _room(client, action, added=[_milk(amount=amount)])
    item, = _room(client, "getFridge")["items"]
    assert item["amount"] == (amount or 2) and item["expiryDate"] == "2028-03-05"
    assert item["productionDate"] == "2028-02-28"
    _room(client, action, added=[_milk(amount=amount, expiryDate=clear)])
    cleared, = _room(client, "getFridge")["items"]
    assert "expiryDate" not in cleared and cleared["productionDate"] == "2028-02-28"
    assert cleared["amount"] == (amount or 2)


@pytest.mark.parametrize("action", ["changeFridge", "batchFridge"])
@pytest.mark.parametrize("first,second", [("2028-03-04", "2028-03-08"), ("2028-03-08", "2028-03-04")])
def test_fridge_multiple_lots_require_review_regardless_of_order(client, db_path, china_midnight, action, first, second):
    _room(client, action, added=[_milk(amount=2, expiryDate=first), _milk(expiryDate=second)])
    item, = _room(client, "getFridge")["items"]
    assert item["expiryDate"] == "2028-03-04" and item["status"] == "review"
    context = dining_agent.load_agent_context(str(db_path), OWNER, fridge_scope="personal_cloud")
    assert context["fridge"] == [] and [row["name"] for row in context["fridge_review"]] == ["牛奶"]


def test_dining_never_revives_expired_food_on_historical_menus(client, db_path, china_midnight):
    lots = {"酸奶": "2028-02-29", "牛奶": "2028-03-01", "豆腐": "2028-03-02",
            "面包": "2028-03-03", "鸡蛋": "2028-03-04"}
    _room(client, "batchFridge", added=[
        {"name": name, "storedDate": "2028-02-28", "expiryDate": expiry} for name, expiry in lots.items()
    ])

    def edible(target):
        context = dining_agent.load_agent_context(str(db_path), OWNER, fridge_scope="personal_cloud", target_date=target)
        assert context["today"] == "2028-03-01" and context["target_date"] == target
        return {item["name"]: (item["days_left"], item["expiring_soon"]) for item in context["fridge"]}

    expected = {"牛奶": (0, True), "豆腐": (1, True), "面包": (2, True), "鸡蛋": (3, False)}
    assert edible("2028-02-28") == expected
    assert edible("2028-03-01") == expected
    assert edible("2028-03-03") == {"面包": (2, True), "鸡蛋": (3, False)}


@pytest.mark.parametrize("scope", ["local", "personal_cloud"])
@pytest.mark.parametrize("field,alias", [("expiryDate", "expiry_date"), ("productionDate", "production_date")])
def test_same_action_id_accepts_date_alias_but_conflicts_on_changed_date(client, scope, field, alias):
    def apply(key, day, status=200):
        return _post(client, APPLY, {
            "type": "update_fridge", "action_id": "act_nosh_lot", "fridge_scope": scope,
            "payload": {"added": [_milk(**{key: day})]},
        }, status=status)

    assert apply(field, "2028-02-29")["ok"]
    assert apply(alias, "2028-02-29")["ok"]
    assert apply(alias, "2028-02-28", 400)["code"] == "ACTION_CONFLICT"
    if scope == "personal_cloud":
        snapshot = _room(client, "getFridge")
        assert snapshot["revision"] == 1 and snapshot["items"][0][field] == "2028-02-29"


def test_ephemeral_mt_media_skips_persistent_cache_in_batch_scan_and_import_recipe(monkeypatch, client, db_path):
    raw = _png(Image.new("RGB", (120, 120), "green"))
    temp = _post(client, MEDIA, {
        "mime": "image/png", "data_base64": base64.b64encode(raw).decode(),
        "remove_bg": False, "ephemeral": True,
    })
    assert temp["media_id"].startswith("mt_")
    calls = {"batch": 0, "import": 0}

    def handler(request):
        body = json.loads(request.content)
        schema_name = (body.get("response_format") or {}).get("json_schema", {}).get("name", "")
        if schema_name == "fridge_batch_scan":
            calls["batch"] += 1
            payload = {"summary": "1项", "items": [{
                "name": "生菜", "amount": 1, "unit": "棵", "category": "新鲜蔬菜", "remark": "", "kind": "食材",
                "production_date": None, "expiry_date": None, "shelf_life_days": None, "box": [100, 100, 900, 900],
            }]}
        else:
            calls["import"] += 1
            payload = {
                "title": "蒜蓉生菜", "category": "veg", "remark": "脆嫩爽口",
                "ingredients": [{"name": "生菜", "amount": 300, "unit": "克"}],
                "steps": [{"phase": "active_fry", "text": "大火快炒", "minutes": 2}],
            }
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": json.dumps(payload)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 40},
        })

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", transport)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", transport)
    for _ in range(2):
        res_batch = _post(client, "/api/v1/agent/scan-fridge-batch", {"media_id": temp["media_id"]})
        assert res_batch["items"][0]["name"] == "生菜"
        res_imp = _post(client, "/api/v1/agent/import-recipe", {"media_id": temp["media_id"]})
        assert res_imp["dish"]["title"] == "蒜蓉生菜"
    assert calls == {"batch": 2, "import": 2}
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM openai_response_cache").fetchone()[0] == 0


def test_audit_b1_b2_omitted_token_ttl_bound_and_write_lock_expiry_race(monkeypatch, client, photo, gateway, db_path):
    now = 1000.0
    monkeypatch.setattr(photo_vision.time, "monotonic", lambda: now)
    saved = _upload(client, photo)
    gateway.replies.append({"items": [{"name": "牛奶", "box": LEFT}], "subject_box": LEFT})
    # Omitting source_token auto-refines via legacy cache, whose derived entry must inherit remaining TTL.
    now = 1300.0
    refined = _post(client, ANALYZE, {
        "media_id": saved["media_id"], "mode": "fridge", "refine_cutout": True,
    })
    assert refined["cutout"] is True and refined["refined_media_id"]
    assert photo_vision.get_original_media(refined["refined_media_id"], openid=OWNER) is not None
    # Past absolute 600s deadline (1000 + 600 = 1600), derived media original must be expired too.
    now = 1601.0
    assert photo_vision.get_original_media(saved["media_id"], openid=OWNER) is None
    assert photo_vision.get_original_media(refined["refined_media_id"], openid=OWNER) is None

    # B-2: Token valid at initial read + post-vision check, expires right before BEGIN IMMEDIATE write!
    now = 2000.0
    saved2 = _upload(client, photo)
    orig_save_media = collab_rooms._save_media

    def expire_at_write(*args, **kwargs):
        nonlocal now
        now = 2601.0
        return orig_save_media(*args, **kwargs)

    # Simulate expiry occurring right as we enter BEGIN IMMEDIATE (checked before _save_media).
    orig_auth = collab_rooms._authorized_media
    auth_calls = 0

    def expire_before_write_auth(db, openid, media_id, **kwargs):
        nonlocal auth_calls, now
        auth_calls += 1
        if auth_calls == 3:
            now += 601.0
        return orig_auth(db, openid, media_id, **kwargs)

    monkeypatch.setattr(collab_rooms, "_authorized_media", expire_before_write_auth)
    r_cutout = _post(client, ANALYZE, {
        "media_id": saved2["media_id"], "source_token": saved2["source_token"],
        "mode": "cutout", "cutout_mode": "fridge", "subject_box": LEFT,
    }, status=409)
    assert r_cutout["code"] == "ORIGINAL_UNAVAILABLE"

    auth_calls = 0
    now = 3000.0
    saved3 = _upload(client, photo)
    gateway.replies.append({"items": [{"name": "酸奶", "box": RIGHT}], "subject_box": RIGHT})
    r_auto = _post(client, ANALYZE, {
        "media_id": saved3["media_id"], "source_token": saved3["source_token"],
        "mode": "fridge", "refine_cutout": True,
    }, status=409)
    assert r_auto["code"] == "ORIGINAL_UNAVAILABLE"


def test_audit_b3_delete_account_during_inflight_upload_prevents_resurrection(monkeypatch, client, photo, db_path):
    orig_prepare = collab_rooms._prepare_media

    def delete_mid_upload(*args, **kwargs):
        res = collab_rooms.handle_collab_action(str(db_path), OWNER, {"action": "deleteAccount"})
        assert "error" not in res
        return orig_prepare(*args, **kwargs)

    monkeypatch.setattr(collab_rooms, "_prepare_media", delete_mid_upload)
    res = _post(client, MEDIA, {**photo, "photo_flow": 2}, status=409)
    assert res["code"] == "ACCOUNT_DELETED"
    assert not _rows(db_path, "SELECT media_id FROM collab_media WHERE owner_id = ?", (OWNER,))
    assert not photo_vision._SOURCE_TOKEN_CACHE


def test_audit_b4_ephemeral_never_caches_original_or_vision_response(monkeypatch, client, photo, gateway, db_path):
    # Part 1: mt_ auto-refine must never mirror into _ORIGINAL_IMAGE_CACHE.
    temp = _upload(client, photo, ephemeral=True)
    assert temp["media_id"].startswith("mt_")
    assert photo_vision.get_original_media(temp["media_id"], openid=OWNER) is None
    gateway.replies.append({"items": [{"name": "番茄", "box": LEFT}], "subject_box": LEFT})
    refined = _post(client, ANALYZE, {
        "media_id": temp["media_id"], "source_token": temp["source_token"],
        "mode": "fridge", "refine_cutout": True,
    })
    assert refined["refined_media_id"].startswith("mt_")
    assert photo_vision.get_original_media(refined["refined_media_id"], openid=OWNER) is None

    # Part 2: single-packet ephemeral=True + analyze_mode="fridge" must skip persistent openai_response_cache.
    gateway.replies.append({"items": [{"name": "青椒", "box": RIGHT}], "subject_box": RIGHT})
    res = _post(client, MEDIA, {
        **photo, "ephemeral": True, "remove_bg": True, "analyze_mode": "fridge",
    })
    assert res["media_id"].startswith("mt_")
    assert not _rows(db_path, "SELECT cache_key FROM openai_response_cache")


def test_audit_b5_chunk_omitting_photo_flow_enforces_slots_and_blocks_analyze_mode(monkeypatch, db_path, photo):
    import asyncio
    monkeypatch.setattr(main, "_VISION_WAIT_SECONDS", 0.05)
    first, last = _chunks(photo, "flow_chunk_slot")
    last_no_flow = {k: v for k, v in last.items() if k != "photo_flow"}

    async def exercise():
        slots = main.CapacityLimiter(1)
        token = main._VISION_SLOTS.set(slots)
        try:
            async with slots, httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app), base_url="http://testserver",
                headers={"X-Wx-Openid": OWNER},
            ) as api:
                r0 = await api.post(MEDIA, json=first)
                assert r0.status_code == 200 and r0.json()["complete"] is False
                # Final chunk omitting photo_flow still inherits photo_flow=2 and hits _VISION_SLOTS!
                r1 = await api.post(MEDIA, json=last_no_flow)
                assert r1.status_code == 429
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app), base_url="http://testserver",
                headers={"X-Wx-Openid": OWNER},
            ) as api:
                # Final chunk passing analyze_mode after photo_flow=2 on first chunk must be rejected (422).
                r_bad = await api.post(MEDIA, json={**last_no_flow, "analyze_mode": "fridge"})
                assert r_bad.status_code == 422
                # Clean final chunk succeeds as Step 1 cutout.
                r_ok = await api.post(MEDIA, json=last_no_flow)
                assert r_ok.status_code == 200 and r_ok.json()["source_token"]
        finally:
            main._VISION_SLOTS.reset(token)

    asyncio.run(exercise())


def test_audit_b6_b7_b8_b9_food_safety_batches_malformed_dates_and_future_menu(client, db_path):
    # B-6: _merge_planned_card must keep earliest expiry & review status across duplicate items in one card.
    card = {
        "id": "act_dup", "type": "update_fridge", "title": "更新冰箱", "summary": "牛奶",
        "payload": {"added": [
            {"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-30", "expiryDate": "2026-12-29", "status": "review"},
            {"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-30", "expiryDate": "2027-01-05"},
        ], "removed_names": []},
    }
    actions = []
    dining_agent._merge_planned_card(actions, card, [], False)
    merged_milk = actions[0]["payload"]["added"][0]
    assert merged_milk["expiryDate"] == "2026-12-29" and merged_milk["status"] == "review"

    # B-7: Newer production batch with expiryDate must not mask older production batch with unknown expiry.
    _room(client, "changeFridge", added=[{
        "name": "牛肉", "amount": 500, "unit": "克", "storedDate": "2026-12-01", "productionDate": "2026-12-01",
    }])
    after = _room(client, "changeFridge", added=[{
        "name": "牛肉", "amount": None, "unit": "", "storedDate": "2026-12-25",
        "productionDate": "2026-12-25", "expiryDate": "2027-01-10",
    }])["items"][0]
    assert after["amount"] == 500 and after["productionDate"] == "2026-12-01"
    assert "expiryDate" not in after and after["status"] == "review"

    # B-8: Malformed expiry_date must set review and never silently calculate an unreviewed expiry.
    parsed = openai_agent._extract_item_dates(
        {"production_date": "2026-12-20", "expiry_date": "2026-12-32", "shelf_life_days": 12},
        datetime(2026, 12, 30).date(),
    )
    assert parsed["expiry_date"] is None and parsed.get("status") == "review"

    # B-8 part 2: expirySource="calculated" persists through apply_agent_action & still triggers stale_by_age + estimated label.
    applied = _post(client, APPLY, {
        "type": "update_fridge", "action_id": "act_calc_src", "fridge_scope": "personal_cloud",
        "payload": {"added": [{
            "name": "鸡胸肉", "amount": 300, "unit": "克", "storedDate": "2026-12-20",
            "expiry_date": "2027-01-10", "expiry_source": "calculated",
        }]},
    })
    assert applied["fridge"]["items"][-1]["expirySource"] == "calculated"
    review_bucket = []
    annotated = dining_agent._annotate_fridge(applied["fridge"]["items"], "2026-12-30", review=review_bucket)
    assert all(it["name"] != "鸡胸肉" for it in annotated)
    assert any(it["name"] == "鸡胸肉" for it in review_bucket)
    fresh_calc = dining_agent._annotate_fridge([{
        "name": "鲜奶", "storedDate": "2026-12-30", "expiryDate": "2027-01-03", "expirySource": "calculated",
    }], "2026-12-30")
    snap = dining_agent._format_context_snapshot({
        "today": "2026-12-30", "target_date": "2026-12-30", "fridge": fresh_calc,
        "day_dishes": [], "recent_titles": [], "recipes": [],
    })
    assert "estimated" in snap

    # B-9: Future menu card filters out fridge items expired by card's target date!
    ctx = {
        "today": "2026-12-30", "target_date": "2026-12-30",
        "fridge": [{"name": "牛奶", "expiry_date": "2026-12-30", "days_left": 0, "expiring_soon": True}],
        "fridge_review": [],
    }
    menu_card, tool_out = dining_agent._build_action_card(
        "propose_menu_dishes",
        {"date": "2026-12-31", "mode": "add", "dishes": [{
            "title": "牛奶炖蛋", "ingredients": [{"name": "鸡蛋"}], "matched_fridge_items": ["牛奶"],
        }]},
        ctx, avoid_terms=[],
    )
    assert menu_card["payload"]["date"] == "2026-12-31"
    assert "matched_fridge_items" not in menu_card["payload"]["dishes"][0]
    assert tool_out["expired_fridge_items_excluded"] == ["牛奶"]


def test_audit_b10_legacy_uncompacted_snapshot_without_baseline_does_not_block(tmp_path, monkeypatch):
    local_db = tmp_path / "app.db"
    with closing(sqlite3.connect(local_db)) as db:
        collab_rooms._init_collab_schema(db)
        db.execute("INSERT INTO collab_rooms (code, payload, updated_at) VALUES ('ABCDEFGH', '{}', '2026-12-30T00:00:00Z')")
        # Create and delete rows to produce freelist pages matching a legacy uncompacted snapshot.
        db.execute("CREATE TABLE _pad (id INTEGER PRIMARY KEY, body TEXT)")
        db.executemany("INSERT INTO _pad (body) VALUES (?)", [("x" * 2000,) for _ in range(40)])
        db.execute("DELETE FROM _pad")
        db.execute("DROP TABLE _pad")
        db.commit()
    # Build a legacy (uncompacted!) gzipped snapshot of the exact same local DB.
    legacy_gz = BytesIO()
    with local_db.open("rb") as src, gzip.GzipFile(fileobj=legacy_gz, mode="wb", compresslevel=1, mtime=123456) as gz:
        gz.write(src.read())
    remote_store = {"blob": legacy_gz.getvalue()}

    def fake_download(cfg):
        data = remote_store["blob"]
        if cfg.digest_only:
            return db_sync._RemoteDigest(hashlib.sha256(data).digest())
        if cfg.stream_snapshot:
            return BytesIO(data)
        return data

    def fake_upload(cfg, compressed):
        remote_store["blob"] = compressed if isinstance(compressed, bytes) else compressed.read()

    monkeypatch.setattr(db_sync, "_download", fake_download)
    monkeypatch.setattr(db_sync, "_upload", fake_upload)
    cfg = db_sync._Config(env_id="env", enabled=True, openapi_base="https://tcb.invalid", cloud_path="collab.db.gz")
    syncer = db_sync._DatabaseSync(cfg)
    assert syncer.restore(local_db) is False
    assert syncer._restore_state == "local_data" and not syncer._loaded_baseline
    # Trigger a real write after startup; legacy uncompacted remote must NOT permanently block sync!
    with closing(sqlite3.connect(local_db)) as db:
        db.execute("INSERT INTO collab_rooms (code, payload, updated_at) VALUES ('ZZZZZZZZ', '{}', '2026-12-30T01:00:00Z')")
        db.commit()
    syncer._DEBOUNCE_SECONDS = 0
    monkeypatch.setattr(db_sync, "_DEBOUNCE_SECONDS", 0.0)
    syncer.schedule(local_db)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and syncer._sync_count == 0 and syncer._restore_state != "blocked":
        time.sleep(0.02)
    assert syncer._restore_state != "blocked" and syncer._sync_count >= 1


def test_audit_b11_unlimited_budget_never_disables_official_openai_monthly_cap(monkeypatch, db_path):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-official-test")
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "0")
    cfg = openai_agent.load_config()
    assert cfg.budget_unlimited is False
    with pytest.raises(openai_agent.OpenAIQuotaError) as err:
        openai_agent.check_quota(str(db_path), OWNER, config=cfg)
    assert err.value.code == "budget_exhausted"

    # Official fallback must also enforce monthly cap even if OPENAI_FALLBACK_BUDGET_UNLIMITED=true.
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-fb-test")
    monkeypatch.setenv("OPENAI_FALLBACK_BUDGET_UNLIMITED", "true")
    cfg2 = openai_agent.load_config()
    assert cfg2.budget_unlimited is True
    assert cfg2.fallback is not None and cfg2.fallback.budget_unlimited is False

    # R2-B1: IDNA fullwidth dot normalization must still recognize official OpenAI endpoints!
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api\u3002openai\u3002com/v1")
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://api\u3002openai\u3002com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_BUDGET_UNLIMITED", "true")
    cfg3 = openai_agent.load_config()
    assert cfg3.budget_unlimited is False
    assert cfg3.fallback is not None and cfg3.fallback.budget_unlimited is False


def test_audit_r2_mt_eviction_absolute_deadline_delete_cache_and_queued_upload(monkeypatch, client, photo, gateway, db_path):
    # R2-B4: mt_ tokens MUST still enforce _MAX_ORIGINAL_IMAGES capacity limit!
    for idx in range(photo_vision._MAX_ORIGINAL_IMAGES * 2):
        tok, _ = photo_vision.store_original_source(f"mt_{idx:020x}", b"img-" + bytes([idx]), openid=OWNER)
        assert tok
    assert len(photo_vision._SOURCE_TOKEN_CACHE) <= photo_vision._MAX_ORIGINAL_IMAGES
    assert len(photo_vision._ORIGINAL_IMAGE_CACHE) == 0

    # R2-B5: Derived original cannot outlive original's absolute deadline even when _save_media takes 0.4s.
    now = 5000.0
    monkeypatch.setattr(photo_vision.time, "monotonic", lambda: now)
    saved = _upload(client, photo)
    now = 5599.9  # 0.1s left before absolute deadline 5600.0
    orig_save = collab_rooms._save_media

    def slow_save(*args, **kwargs):
        nonlocal now
        now += 0.4  # crosses 5600.0 during save!
        return orig_save(*args, **kwargs)

    monkeypatch.setattr(collab_rooms, "_save_media", slow_save)
    gateway.replies.append({"items": [{"name": "蓝莓", "box": LEFT}], "subject_box": LEFT})
    res = _post(client, ANALYZE, {
        "media_id": saved["media_id"], "source_token": saved["source_token"],
        "mode": "fridge", "refine_cutout": True,
    }, status=409)
    assert res["code"] == "ORIGINAL_UNAVAILABLE"

    # R2-B3: deleteAccount running mid-vision prevents _cache_set from persisting openai_response_cache.
    monkeypatch.setattr(collab_rooms, "_save_media", orig_save)
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("DELETE FROM openai_response_cache")
        db.commit()
    now = 6000.0
    saved_del = _upload(client, photo)
    orig_call_sync = openai_agent.call_chat_sync

    def delete_during_vision(*args, **kwargs):
        out = orig_call_sync(*args, **kwargs)
        collab_rooms.handle_collab_action(str(db_path), OWNER, {"action": "deleteAccount"})
        return out

    monkeypatch.setattr(openai_agent, "call_chat_sync", delete_during_vision)
    gateway.replies.append({"items": [{"name": "草莓", "box": RIGHT}], "subject_box": RIGHT})
    res_del = _post(client, ANALYZE, {
        "media_id": saved_del["media_id"], "source_token": saved_del["source_token"],
        "mode": "fridge", "text": "新鲜草莓", "refine_cutout": True,
    }, status=409)
    assert res_del["code"] == "ACCOUNT_DELETED"
    assert not _rows(db_path, "SELECT cache_key FROM openai_response_cache")

    # R2-B2: initial_delete_gen passed before queueing aborts upload if deleteAccount ran while queued.
    gen_before = collab_rooms.read_account_delete_gen(str(db_path), OWNER)
    collab_rooms.handle_collab_action(str(db_path), OWNER, {"action": "deleteAccount"})
    with pytest.raises(collab_rooms.RoomError) as err:
        collab_rooms.upload_collab_media(
            str(db_path), OWNER, {**photo, "photo_flow": 2}, initial_delete_gen=gen_before,
        )
    assert err.value.code == "ACCOUNT_DELETED"
    assert not _rows(db_path, "SELECT media_id FROM collab_media WHERE owner_id = ?", (OWNER,))


def test_audit_r2_reverse_batch_card_stored_date_calc_age_and_preexpired_match(client, db_path, monkeypatch):
    # R2-B7: Reverse order (newer prod w/ expiry first, older prod without expiry second) drops newer expiry & sets review.
    _room(client, "changeFridge", added=[{
        "name": "酸牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-25",
        "productionDate": "2026-12-25", "expiryDate": "2027-01-10",
    }])
    merged = _room(client, "changeFridge", added=[{
        "name": "酸牛奶", "amount": None, "unit": "", "storedDate": "2026-12-26",
        "productionDate": "2026-12-01",
    }])["items"][0]
    assert merged["productionDate"] == "2026-12-01"
    assert "expiryDate" not in merged and merged["status"] == "review"

    # R2-B6: _merge_planned_card preserves earlier storedDate when merging duplicate batches.
    actions = []
    dining_agent._merge_planned_card(actions, {
        "id": "act_age", "type": "update_fridge", "title": "更新冰箱", "summary": "牛肉",
        "payload": {"added": [
            {"name": "牛肉", "amount": 400, "unit": "克", "storedDate": "2026-12-20"},
            {"name": "牛肉", "amount": None, "unit": "", "storedDate": "2026-12-30"},
        ], "removed_names": []},
    }, [], False)
    assert actions[0]["payload"]["added"][0]["storedDate"] == "2026-12-20"
    assert actions[0]["payload"]["added"][0]["amount"] == 400

    # R2-B8: calculated expiry age protection applies on local scope AND historical menu date!
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    local_ctx = dining_agent.load_agent_context(
        str(db_path), OWNER, fridge_scope="local", target_date="2026-12-22",
        client_context={"fridge_items": [{
            "name": "鸡胸肉", "amount": 300, "unit": "克", "storedDate": "2026-12-20",
            "expiryDate": "2027-01-10", "expirySource": "calculated",
        }]},
    )
    assert all(it["name"] != "鸡胸肉" for it in local_ctx["fridge"])
    assert any(it["name"] == "鸡胸肉" for it in local_ctx["fridge_review"])

    # R2-B9: Item already expired for target_date (filtered out of context["fridge"]) still stripped from matched_fridge_items!
    future_ctx = dining_agent.load_agent_context(
        str(db_path), OWNER, fridge_scope="local", target_date="2026-12-31",
        client_context={"fridge_items": [{"name": "牛奶", "storedDate": "2026-12-29", "expiryDate": "2026-12-30"}]},
    )
    assert future_ctx["fridge"] == []
    card, out = dining_agent._build_action_card(
        "propose_menu_dishes",
        {"date": "2026-12-31", "mode": "add", "dishes": [{
            "title": "牛奶燕麦", "ingredients": [{"name": "燕麦"}], "matched_fridge_items": ["牛奶"],
        }]},
        future_ctx, avoid_terms=[],
    )
    assert "matched_fridge_items" not in card["payload"]["dishes"][0]
    assert out["expired_fridge_items_excluded"] == ["牛奶"]


def test_audit_r3_backend_closure_cache_chunks_legacy_edit_spoiled_and_future_age(monkeypatch, client, photo, gateway, db_path):
    # R3-B3: chunk omitting remove_bg (remove_bg=-1) is scrubbed from COS snapshots until completed.
    c0, _ = _chunks(photo, "omit-rbg-chunk")
    c0.pop("photo_flow")
    assert _post(client, MEDIA, c0)["complete"] is False
    assert _rows(db_path, "SELECT remove_bg FROM collab_media_chunks WHERE upload_id = 'omit-rbg-chunk'") == [(-1,)]
    copy, raw = _snapshot(db_path)
    assert not _rows(copy, "SELECT upload_id FROM collab_media_chunks WHERE upload_id = 'omit-rbg-chunk'")
    assert c0["data_base64"][60:140].encode() not in raw

    # R3-B4: legacy omitted-token path rejects expired or replaced cached original instead of saving refined_ref.
    now = 7000.0
    monkeypatch.setattr(photo_vision.time, "monotonic", lambda: now)
    saved = _upload(client, photo)
    orig_save = collab_rooms._save_media

    def expire_during_legacy_save(*args, **kwargs):
        nonlocal now
        now = 7601.0
        return orig_save(*args, **kwargs)

    monkeypatch.setattr(collab_rooms, "_save_media", expire_during_legacy_save)
    gateway.replies.append({"items": [{"name": "芒果", "box": LEFT}], "subject_box": LEFT})
    res_exp = _post(client, ANALYZE, {
        "media_id": saved["media_id"], "mode": "fridge", "refine_cutout": True,
    }, status=409)
    assert res_exp["code"] == "ORIGINAL_UNAVAILABLE"
    monkeypatch.setattr(collab_rooms, "_save_media", orig_save)

    # R3-B5: single-record edit omitting expiryDate while echoing expirySource="calculated" preserves expirySource.
    _room(client, "changeFridge", added=[{
        "name": "鸡排", "amount": 2, "unit": "块", "storedDate": "2026-12-20",
        "expiryDate": "2027-01-10", "expirySource": "calculated",
    }])
    edited = _room(client, "changeFridge", updated={
        "originalName": "鸡排",
        "item": {"name": "鸡排", "amount": 1, "unit": "块", "storedDate": "2026-12-20", "expirySource": "calculated"},
    })["items"]
    ch = next(it for it in edited if it["name"] == "鸡排")
    assert ch["expiryDate"] == "2027-01-10" and ch["expirySource"] == "calculated"

    # R3-B6 + R3-B7: spoiled-remark item AND future-date stale calculated item both stripped from matched_fridge_items!
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", Clock)
    ctx = dining_agent.load_agent_context(
        str(db_path), OWNER, fridge_scope="local", target_date="2026-12-30",
        client_context={"fridge_items": [
            {"name": "酸奶", "storedDate": "2026-12-28", "expiryDate": "2026-12-29", "remark": "已过期"},
            {"name": "鸡胸肉", "category": "肉禽", "storedDate": "2026-12-30", "expiryDate": "2027-01-10", "expirySource": "calculated"},
        ]},
    )
    card, out = dining_agent._build_action_card(
        "propose_menu_dishes",
        {"date": "2027-01-03", "mode": "add", "dishes": [{
            "title": "鸡胸沙拉", "ingredients": [{"name": "鸡胸肉"}], "matched_fridge_items": ["酸奶", "鸡胸肉"],
        }]},
        ctx, avoid_terms=[],
    )
    assert "matched_fridge_items" not in card["payload"]["dishes"][0]
    assert set(out["expired_fridge_items_excluded"]) == {"酸奶", "鸡胸肉"}

    # R3-B1: direct Base64 analyze-photo & scan-fridge-batch abort cache write when deleteAccount runs mid-request.
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("DELETE FROM openai_response_cache")
        db.commit()
    orig_sync = openai_agent.call_chat_sync

    def delete_on_sync(*args, **kwargs):
        out = orig_sync(*args, **kwargs)
        collab_rooms.handle_collab_action(str(db_path), OWNER, {"action": "deleteAccount"})
        return out

    monkeypatch.setattr(openai_agent, "call_chat_sync", delete_on_sync)
    gateway.replies.append({"items": [{"name": "猕猴桃", "box": LEFT}], "subject_box": LEFT})
    _post(client, ANALYZE, {**photo, "mode": "fridge", "text": "直传Base64"})
    assert not _rows(db_path, "SELECT cache_key FROM openai_response_cache")


def test_audit_r4_profile_clear_legacy_chunk_schema_long_name_and_cross_date_merge(monkeypatch, client, db_path, tmp_path):
    # R4-B2: profile clear bumps collab_account_deletions so concurrent analysis cannot re-write openai_response_cache.
    gen0 = collab_rooms.read_account_delete_gen(str(db_path), OWNER)
    res_clear = _post(client, "/api/v1/profile/data/clear", {"confirm": True})
    assert "deleted_counts" in res_clear
    gen1 = collab_rooms.read_account_delete_gen(str(db_path), OWNER)
    assert gen1 == gen0 + 1
    openai_agent._cache_set(str(db_path), "stale_key", "vision_fridge", {"ok": True}, openid=OWNER, expected_delete_gen=gen0)
    assert not _rows(db_path, "SELECT cache_key FROM openai_response_cache")

    # R4-B3: legacy collab_media_chunks schema (remove_bg column without ephemeral column) scrubs remove_bg != 0!
    legacy_db = tmp_path / "legacy_2fa8d20.db"
    with closing(sqlite3.connect(legacy_db)) as db:
        db.execute(
            """CREATE TABLE collab_media_chunks (
                openid TEXT, upload_id TEXT, chunk_index INTEGER, total_chunks INTEGER,
                mime TEXT, chunk_data TEXT, created_at TEXT, remove_bg INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (openid, upload_id, chunk_index)
            )"""
        )
        db.execute("INSERT INTO collab_media_chunks VALUES ('u','keep',0,2,'image/png','KEEP_BYTES','2026-12-30',0)")
        db.execute("INSERT INTO collab_media_chunks VALUES ('u','drop1',0,2,'image/png','SECRET_ONE','2026-12-30',1)")
        db.execute("INSERT INTO collab_media_chunks VALUES ('u','drop2',0,2,'image/png','SECRET_TWO','2026-12-30',-1)")
        db.commit()
    copy, raw = _snapshot(legacy_db)
    assert _rows(copy, "SELECT upload_id FROM collab_media_chunks") == [("keep",)]
    assert b"SECRET_ONE" not in raw and b"SECRET_TWO" not in raw

    # R4-B4 + R4-B5: 25+ char fridge name AND cross-date flat-room merge both strip stale/spoiled matched_fridge_items!
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", Clock)
    long_name = "内蒙古草原散养谷饲原切安格斯雪花肥牛卷五百克盒装家庭装"
    assert 24 < len(long_name) <= 36
    ctx = dining_agent.load_agent_context(
        str(db_path), OWNER, fridge_scope="local", target_date="2026-12-30",
        client_context={"fridge_items": [
            {"name": long_name, "category": "肉禽", "storedDate": "2026-12-30", "expiryDate": "2027-01-10", "expirySource": "calculated"},
        ]},
    )
    ctx["room_revision"] = 5
    actions = []
    c1, _ = dining_agent._build_action_card(
        "propose_menu_dishes",
        {"date": "2027-01-04", "mode": "replace_planned", "dishes": [{"title": "清炒时蔬", "ingredients": [{"name": "青菜"}]}]},
        ctx, avoid_terms=[],
    )
    c2, _ = dining_agent._build_action_card(
        "propose_menu_dishes",
        {"date": "2026-12-30", "mode": "replace_planned", "dishes": [{
            "title": "肥牛锅", "ingredients": [{"name": long_name}], "matched_fridge_items": [long_name],
        }]},
        ctx, avoid_terms=[],
    )
    dining_agent._merge_planned_card(actions, c1, [], False, context=ctx)
    dining_agent._merge_planned_card(actions, c2, [], False, context=ctx)
    merged_dish = next(d for d in actions[0]["payload"]["dishes"] if d["title"] == "肥牛锅")
    assert "matched_fridge_items" not in merged_dish


def test_audit_r5_all_eight_backend_fixes(tmp_path, monkeypatch, photo):
    """Regression coverage for Round-5 Codex Ultra audit P1-1 through P1-8."""
    db_path = tmp_path / "r5.db"
    store = Store(str(db_path))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", Clock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 30, 12, 0, tzinfo=timezone(timedelta(hours=8))))

    # R5-B2: clear_user_data revokes source_token, legacy originals, and upload receipts!
    uploaded = collab_rooms.upload_collab_media(
        str(db_path), OWNER,
        {"mime": photo["mime"], "data_base64": photo["data_base64"], "remove_bg": True, "photo_flow": 2},
    )
    assert uploaded.get("source_token")
    assert photo_vision.get_original_by_token(uploaded["source_token"], openid=OWNER, media_id=uploaded["media_id"]) is not None
    store.clear_user_data(OWNER)
    assert photo_vision.get_original_by_token(uploaded["source_token"], openid=OWNER, media_id=uploaded["media_id"]) is None
    assert all(k[0] != OWNER for k in collab_rooms._SOURCE_RECEIPTS)

    # R5-B3: 20-char prompt prefix & 36-char snapshot preserve expiry filtering across dates!
    long_name = "内蒙古草原散养谷饲原切安格斯雪花肥牛卷五百克盒装家庭装"
    ctx = dining_agent.load_agent_context(
        str(db_path), OWNER, fridge_scope="local", target_date="2026-12-30",
        client_context={"fridge_items": [
            {"name": long_name, "category": "肉禽", "storedDate": "2026-12-30", "expiryDate": "2026-12-31", "expirySource": "printed"},
        ]},
    )
    snap = dining_agent._format_context_snapshot(ctx)
    assert long_name in snap
    dishes_20 = [{"title": "肥牛锅", "matched_fridge_items": [long_name[:20]]}]
    dining_agent._strip_expired_dish_matches(dishes_20, ctx, "2027-01-04")
    assert "matched_fridge_items" not in dishes_20[0]

    # R5-B4: /api/v1/agent/plan strips spoiled long-name matched_fridge_items even when echoed in ingredients!
    spoiled_ctx = dining_agent.load_agent_context(
        str(db_path), OWNER, fridge_scope="local", target_date="2026-12-30",
        client_context={"fridge_items": [
            {"name": long_name, "category": "肉禽", "storedDate": "2026-12-30", "remark": "已变质"},
        ]},
    )
    spoiled_dishes = [{"title": "肥牛煲", "ingredients": [{"name": long_name}], "matched_fridge_items": [long_name]}]
    dining_agent._strip_expired_dish_matches(spoiled_dishes, spoiled_ctx, "2026-12-30")
    assert "matched_fridge_items" not in spoiled_dishes[0]

    # R5-B5: re-adding same-name item with calculated expiry preserves earlier storedDate!
    collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [{
            "name": "鸡胸肉", "amount": 300, "unit": "克", "storedDate": "2026-12-20",
            "expiryDate": "2027-01-10", "expirySource": "calculated", "category": "肉禽",
        }],
    })
    readded = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [{"name": "鸡胸肉", "storedDate": "2026-12-30"}],
    })
    chicken = next(it for it in readded["room"]["items"] if it["name"] == "鸡胸肉")
    assert chicken["storedDate"] == "2026-12-20"
    assert chicken["expirySource"] == "calculated"
    ctx_now = dining_agent.load_agent_context(str(db_path), OWNER, fridge_scope="personal_cloud", target_date="2026-12-30")
    assert all(it["name"] != "鸡胸肉" for it in ctx_now["fridge"])

    # R5-B6: getFridge.seed preserves spoiled remark and review status across duplicate seed rows!
    seed_user = "wx_seed_r5"
    seeded = collab_rooms.handle_collab_action(str(db_path), seed_user, {
        "action": "getFridge",
        "seed": [
            {"name": "鲜牛乳", "amount": 1, "unit": "瓶", "remark": "已变质", "expiryDate": "2026-12-31"},
            {"name": "鲜牛乳", "expiryDate": "2027-01-05"},
            {"name": "鲜牛乳"},
        ],
    })
    milk = next(it for it in seeded["room"]["items"] if it["name"] == "鲜牛乳")
    assert "已变质" in milk.get("remark", "")
    assert milk.get("status") == "review"

    # R5-B7: historical target_date cannot resurrect undated stale cloud fridge items!
    hist_user = "wx_hist_r5"
    collab_rooms.handle_collab_action(str(db_path), hist_user, {
        "action": "changeFridge",
        "added": [{"name": "鸡胸肉", "amount": 200, "unit": "克", "storedDate": "2026-12-20", "category": "肉禽"}],
    })
    ctx_hist = dining_agent.load_agent_context(str(db_path), hist_user, fridge_scope="personal_cloud", target_date="2026-12-21")
    assert all(it["name"] != "鸡胸肉" for it in ctx_hist["fridge"])

    # R5-B8: paid primary + paid fallback share global monthly budget cap!
    budget_db = str(tmp_path / "budget_r5.db")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-primary")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "35.0")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-test-primary")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "35.0")
    cfg = openai_agent.load_config()
    fb_cfg = openai_agent._fallback_agent_config(cfg)
    assert fb_cfg is not None
    assert fb_cfg.shared_monthly_budget_usd == 35.0
    openai_agent._ensure_tables(budget_db)
    with closing(sqlite3.connect(budget_db)) as db:
        db.execute(
            """INSERT INTO openai_usage_ledger
               (month_key, day_key, openid_hash, task, model, prompt_tokens, completion_tokens, cached_tokens,
                estimated_usd, reserved_usd, status, latency_ms, created_at, endpoint_role)
               VALUES ('2026-12', '2026-12-30', 'h', 'plan_normal', 'gpt-6.3-astra', 100, 100, 0,
                       34.99, 34.99, 'settled', 10.0, '2026-12-30T12:00:00', 'primary')""",
        )
        db.execute(
            """INSERT INTO openai_usage_ledger
               (month_key, day_key, openid_hash, task, model, prompt_tokens, completion_tokens, cached_tokens,
                estimated_usd, reserved_usd, status, latency_ms, created_at, endpoint_role)
               VALUES ('2026-12', '2026-12-30', 'h', 'plan_normal', 'gpt-6.3-astra', 100, 100, 0,
                       5.01, 5.01, 'settled', 10.0, '2026-12-30T12:00:00', 'fallback')""",
        )
        db.commit()
    with pytest.raises(openai_agent.OpenAIQuotaError) as exc_info:
        openai_agent.reserve_quota(
            budget_db, OWNER, task="plan_normal", model="gpt-6.3-astra", max_tokens=200,
            messages=[{"role": "user", "content": "hi"}], config=fb_cfg,
        )
    assert exc_info.value.code == "budget_exhausted"


def test_audit_r6_all_five_backend_fixes(tmp_path, monkeypatch):
    """Regression coverage for Round-6 Codex Ultra audit P1-1 through P1-5."""
    db_path = tmp_path / "r6.db"
    store = Store(str(db_path))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", Clock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 30, 12, 0, tzinfo=timezone(timedelta(hours=8))))

    # R6-B1: Custom override on fallback origin with different path & key still enforces paid primary shared budget!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-primary-paid")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "35.0")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-fallback-paid")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://relay.example.com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "40.0")
    cfg = openai_agent.load_config()
    overridden = openai_agent._apply_cfg_overrides(
        cfg, base_url_override="https://relay.example.com/custom/v1", api_key_override="sk-third-key",
    )
    assert overridden.monthly_budget_usd == 35.0
    assert overridden.shared_monthly_budget_usd == 35.0
    openai_agent._ensure_tables(str(db_path))
    with closing(sqlite3.connect(str(db_path))) as db:
        db.execute(
            """INSERT INTO openai_usage_ledger
               (month_key, day_key, openid_hash, task, model, prompt_tokens, completion_tokens, cached_tokens,
                estimated_usd, reserved_usd, status, latency_ms, created_at, endpoint_role)
               VALUES ('2026-12', '2026-12-30', 'h', 'plan_normal', 'gpt-6.3-astra', 100, 100, 0,
                       35.0, 35.0, 'settled', 10.0, '2026-12-30T12:00:00', 'primary')""",
        )
        db.commit()
    with pytest.raises(openai_agent.OpenAIQuotaError) as exc_info:
        openai_agent.reserve_quota(
            str(db_path), OWNER, task="plan_normal", model="gpt-6.3-astra", max_tokens=200,
            messages=[{"role": "user", "content": "hi"}], config=overridden,
        )
    assert exc_info.value.code == "budget_exhausted"

    # R6-B2: Account deletion after request began aborts BEFORE calling LLM!
    gen0 = collab_rooms.read_account_delete_gen(str(db_path), OWNER)
    store.clear_user_data(OWNER)
    with pytest.raises(openai_agent.AccountDeletedError):
        openai_agent._assert_delete_gen(str(db_path), OWNER, gen0)

    # R6-B4: propose_fridge_update single-card & cross-card dedupe preserves spoiled remark!
    ctx_base = dining_agent.load_agent_context(str(db_path), OWNER, fridge_scope="local", target_date="2026-12-30")
    card_single, _ = dining_agent._build_action_card(
        "propose_fridge_update",
        {"added": [
            {"name": "鲜牛乳", "amount": 1, "unit": "瓶", "remark": "已变质"},
            {"name": "鲜牛乳", "amount": 1, "unit": "瓶", "remark": "早餐用"},
        ]},
        ctx_base, avoid_terms=[],
    )
    assert len(card_single["payload"]["added"]) == 1
    assert "已变质" in card_single["payload"]["added"][0]["remark"]
    merged_actions = []
    dining_agent._merge_planned_card(merged_actions, card_single, [], False, context=ctx_base)
    card_second, _ = dining_agent._build_action_card(
        "propose_fridge_update",
        {"added": [{"name": "鲜牛乳", "amount": 2, "unit": "瓶", "remark": "新买"}]},
        ctx_base, avoid_terms=[],
    )
    dining_agent._merge_planned_card(merged_actions, card_second, [], False, context=ctx_base)
    assert "已变质" in merged_actions[0]["payload"]["added"][0]["remark"]
    assert dining_agent._annotate_fridge(merged_actions[0]["payload"]["added"], "2026-12-30") == []

    # R6-B5: Future target_date excludes future-stale local stock from prompt & verified_matched_fridge_items!
    ctx_future = dining_agent.load_agent_context(
        str(db_path), OWNER, fridge_scope="local", target_date="2027-01-04",
        client_context={"fridge_items": [
            {"name": "鸡胸肉", "amount": 300, "unit": "克", "storedDate": "2026-12-30", "category": "肉禽"},
        ]},
    )
    assert all(it["name"] != "鸡胸肉" for it in ctx_future["fridge"])
    plan_dishes = [{
        "title": "香煎鸡胸", "matched_fridge_items": ["鸡胸肉"], "verified_matched_fridge_items": ["鸡胸肉"],
    }]
    dining_agent._strip_expired_dish_matches(plan_dishes, ctx_future, "2027-01-04")
    assert "matched_fridge_items" not in plan_dishes[0]
    assert plan_dishes[0]["verified_matched_fridge_items"] == []


def test_audit_r7_all_six_backend_fixes(tmp_path, monkeypatch, client):
    """Regression coverage for Round-7 Codex Ultra audit P1-1 through P1-6."""
    db_path = tmp_path / "r7.db"
    store = Store(str(db_path))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", Clock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 30, 12, 0, tzinfo=timezone(timedelta(hours=8))))

    # R7-B1: Non-isolated paid override respects min(monthly_budget_usd, shared_monthly_budget_usd)!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-primary-paid")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "35.0")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-fallback-paid")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://relay.example.com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "0.01")
    cfg = openai_agent.load_config()
    overridden = openai_agent._apply_cfg_overrides(
        cfg, base_url_override="https://relay.example.com/other/v1", api_key_override="sk-third-key",
    )
    assert overridden.monthly_budget_usd == 0.01 and overridden.shared_monthly_budget_usd == 35.0
    with pytest.raises(openai_agent.OpenAIQuotaError) as exc_info:
        openai_agent.reserve_quota(
            str(db_path), OWNER, task="plan_normal", model="gpt-6.3-astra", max_tokens=2000,
            messages=[{"role": "user", "content": "x" * 2000}], config=overridden,
        )
    assert exc_info.value.code == "budget_exhausted"

    # R7-B2: call_chat_sync/async abort BEFORE HTTP dispatch when delete_gen changed while queued!
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "35.0")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "35.0")
    sent = {"count": 0}

    def sync_handler(request: httpx.Request) -> httpx.Response:
        sent["count"] += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", httpx.MockTransport(sync_handler))
    gen0 = collab_rooms.read_account_delete_gen(str(db_path), OWNER)
    store.clear_user_data(OWNER)
    with pytest.raises(openai_agent.AccountDeletedError):
        openai_agent.call_chat_sync(
            messages=[{"role": "user", "content": "secret"}], task="test", model="gpt-6.3-astra",
            db_path=str(db_path), openid=OWNER, expected_delete_gen=gen0,
        )
    assert sent["count"] == 0

    # R7-B3: @_agent_entry passes through JSONResponse (HTTP 409) instead of crashing with HTTP 500!
    orig_read = main._read_bounded_json

    async def clear_during_read(req, **kwargs):
        res = await orig_read(req, **kwargs)
        s = await main._aget_store(req)
        s.clear_user_data(req.state.openid)
        return res

    monkeypatch.setattr(main, "_read_bounded_json", clear_during_read)
    r409 = _post(client, "/api/v1/agent/parse-fridge", {"text": "昨天买了两盒牛奶"}, status=409)
    assert r409["code"] == "ACCOUNT_DELETED"
    monkeypatch.setattr(main, "_read_bounded_json", orig_read)

    # R7-B4: Renaming an item without explicit category preserves category; household kind stays unless kind changed!
    collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "A5和牛", "storedDate": "2028-02-25", "expiryDate": "2028-03-02", "expirySource": "calculated", "category": "肉禽"},
            {"name": "神秘瓶子", "storedDate": "2028-02-25", "kind": "生活用品", "category": "其他"},
        ],
    })
    ren = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "updated": {"originalName": "A5和牛", "item": {"name": "和牛薄切", "storedDate": "2028-02-25"}},
    })
    assert next(it for it in ren["room"]["items"] if it["name"] == "和牛薄切")["category"] == "肉禽"
    hh = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "updated": {"originalName": "神秘瓶子", "item": {"name": "神秘瓶子", "storedDate": "2028-02-25", "category": "其他"}},
    })
    hh_item = next(it for it in hh["room"]["items"] if it["name"] == "神秘瓶子")
    assert hh_item["kind"] == "生活用品" and hh_item["category"] == "生活用品"

    # R7-B5: Avoid filter + 100-char truncation still preserve spoiled evidence in propose_fridge_update!
    ctx_avoid = dining_agent.load_agent_context(str(db_path), OWNER, fridge_scope="local", target_date="2026-12-30")
    card_sp, _ = dining_agent._build_action_card(
        "propose_fridge_update",
        {"added": [
            {"name": "面包", "amount": 1, "unit": "袋", "remark": "含花生，已发霉"},
            {"name": "面包", "amount": 1, "unit": "袋", "remark": "早餐用"},
        ]},
        ctx_avoid, avoid_terms=["花生"],
    )
    bread = card_sp["payload"]["added"][0]
    assert bread.get("status") == "review"
    assert "花生" not in bread.get("remark", "")
    assert dining_agent._annotate_fridge([bread], "2026-12-30") == []

    # R7-B6: 肉禽蛋 / 肉禽海鲜 / 五花肉 obey 1-day meat threshold on future target_date!
    for cat in ("肉禽", "肉禽蛋", "肉禽海鲜"):
        ctx_pork = dining_agent.load_agent_context(
            str(db_path), OWNER, fridge_scope="local", target_date="2027-01-02",
            client_context={"fridge_items": [
                {"name": "五花肉", "storedDate": "2026-12-30", "expiryDate": "2027-01-10", "expirySource": "calculated", "category": cat},
            ]},
        )
        assert all(it["name"] != "五花肉" for it in ctx_pork["fridge"]), cat


def test_audit_r8_all_six_backend_fixes(tmp_path, monkeypatch, client):
    """Regression coverage for Round-8 Codex Ultra audit P1-1 through P1-6."""
    db_path = tmp_path / "r8.db"
    store = Store(str(db_path))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", Clock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 30, 12, 0, tzinfo=timezone(timedelta(hours=8))))

    # R8-B1: /api/v1/agent/plan and /api/v1/agent/chat abort with HTTP 409 & zero LLM calls on account clear!
    orig_read_json = main._read_bounded_json
    orig_read_photo = main._read_collab_photo_payload
    called = {"n": 0}

    async def spy_handler(request: httpx.Request) -> httpx.Response:
        called["n"] += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(spy_handler))

    async def clear_on_plan(req, **kwargs):
        res = await orig_read_json(req, **kwargs)
        (await main._aget_store(req)).clear_user_data(req.state.openid)
        return res

    async def clear_on_chat(req):
        res = await orig_read_photo(req)
        (await main._aget_store(req)).clear_user_data(req.state.openid)
        return res

    monkeypatch.setattr(main, "_read_bounded_json", clear_on_plan)
    assert _post(client, "/api/v1/agent/plan", {"mode": "normal"}, status=409)["code"] == "ACCOUNT_DELETED"
    monkeypatch.setattr(main, "_read_bounded_json", orig_read_json)
    monkeypatch.setattr(main, "_read_collab_photo_payload", clear_on_chat)
    assert _post(client, "/api/v1/agent/chat", {"message": "今晚吃啥"}, status=409)["code"] == "ACCOUNT_DELETED"
    monkeypatch.setattr(main, "_read_collab_photo_payload", orig_read_photo)
    assert called["n"] == 0

    # R8-B2: Isolated fallback budget ($0.01) still works when primary ($35) spent $0.02!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-primary-paid")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "35.0")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-fallback-paid")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://relay.example.com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "0.01")
    cfg = openai_agent.load_config()
    fb_cfg = openai_agent._fallback_agent_config(cfg)
    assert fb_cfg is not None and fb_cfg.isolate_role_budget is True and fb_cfg.shared_monthly_budget_usd == 35.0
    openai_agent._ensure_tables(str(db_path))
    with closing(sqlite3.connect(str(db_path))) as db:
        db.execute(
            """INSERT INTO openai_usage_ledger
               (month_key, day_key, openid_hash, task, model, prompt_tokens, completion_tokens, cached_tokens,
                estimated_usd, reserved_usd, status, latency_ms, created_at, endpoint_role)
               VALUES ('2026-12', '2026-12-30', 'h', 'plan_normal', 'gpt-6.3-astra', 100, 100, 0,
                       0.02, 0.02, 'settled', 10.0, '2026-12-30T12:00:00', 'primary')""",
        )
        db.commit()
    res_id = openai_agent.reserve_quota(
        str(db_path), OWNER, task="plan_normal", model="gpt-6-luna", max_tokens=64,
        messages=[{"role": "user", "content": "hi"}], config=fb_cfg,
    )
    assert res_id is not None

    # R8-B3: merge_vision_item preserves spoiled remark & review regardless of order or >100-char truncation!
    unique: dict[str, dict] = {}
    openai_agent.merge_vision_item(unique, "面包", {"name": "面包", "remark": "早餐用"}, limit=15)
    openai_agent.merge_vision_item(unique, "面包", {"name": "面包", "remark": "已发霉"}, limit=15)
    assert unique["面包"].get("status") == "review"
    assert "已发霉" in unique["面包"].get("remark", "")
    assert dining_agent._annotate_fridge([unique["面包"]], "2026-12-30") == []

    # R8-B4: Renaming an item with spoiled remark omitting remark preserves spoiled remark & review!
    collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [{"name": "全麦面包", "storedDate": "2026-12-30", "remark": "已发霉"}],
    })
    renamed = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "updated": {"originalName": "全麦面包", "item": {"name": "吐司面包", "storedDate": "2026-12-30"}},
    })
    toast = next(it for it in renamed["room"]["items"] if it["name"] == "吐司面包")
    assert "已发霉" in toast.get("remark", "") and toast.get("status") == "review"

    # R8-B5 & R8-B6: Mixed meat+egg dishes under 肉禽蛋 obey 1-day threshold, and local today/past filters stale meat!
    assert dining_agent._fridge_remind_after("鸡蛋", "肉禽蛋") == 3
    for mixed in ("火腿炒鸡蛋", "香肠炒鸡蛋", "午餐肉炒鸡蛋"):
        assert dining_agent._fridge_remind_after(mixed, "肉禽蛋") == 1, mixed
    for day in ("2026-12-30", "2026-12-29"):
        ctx_local = dining_agent.load_agent_context(
            str(db_path), OWNER, fridge_scope="local", target_date=day,
            client_context={"fridge_items": [{"name": "五花肉", "storedDate": "2026-12-27"}]},
        )
        assert all(it["name"] != "五花肉" for it in ctx_local["fridge"]), day


def test_audit_r9_all_backend_and_vision_fixes(tmp_path, monkeypatch):
    """Regression coverage for Round-9 Codex Ultra audit P1-1..4 and photo_vision text-echo isolation."""
    db_path = tmp_path / "r9.db"
    store = Store(str(db_path))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", Clock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 30, 12, 0, tzinfo=timezone(timedelta(hours=8))))

    # R9-B1: _CONSTRAINTS cache is scoped by delete_gen so post-delete chat cannot inherit old peanut allergy!
    scope_gen0 = (str(db_path), openai_agent._hash_openid(OWNER), "0", "", "", "local")
    scope_gen1 = (str(db_path), openai_agent._hash_openid(OWNER), "1", "", "", "local")
    h = [{"role": "user", "content": "我对花生过敏"}]
    dining_agent._conversation_constraints(scope_gen0, h, "换一批")
    for _ in range(4):
        h = [*h, {"role": "user", "content": "换一批"}]
        dining_agent._conversation_constraints(scope_gen0, h[:-1], "换一批")
    terms_old, _ = dining_agent._conversation_constraints(scope_gen0, h[-4:], "换一批")
    terms_new, _ = dining_agent._conversation_constraints(scope_gen1, h[-4:], "换一批")
    assert any("花生" in t for t in terms_old)
    assert not any("花生" in t for t in terms_new)

    # R9-B3: merge_vision_item & collab_rooms keep stricter perishable category symmetrically regardless of order!
    for seq in (
        [{"name": "火腿炒鸡蛋", "category": "其他"}, {"name": "火腿炒鸡蛋", "category": "肉禽蛋"}],
        [{"name": "火腿炒鸡蛋", "category": "肉禽蛋"}, {"name": "火腿炒鸡蛋", "category": "其他"}],
    ):
        u: dict[str, dict] = {}
        for row in seq:
            openai_agent.merge_vision_item(u, "火腿炒鸡蛋", row, limit=15)
        assert u["火腿炒鸡蛋"]["category"] == "肉禽蛋"
    for seq in (
        [{"name": "黑椒牛柳", "category": "新鲜蔬菜"}, {"name": "黑椒牛柳", "category": "肉禽"}],
        [{"name": "黑椒牛柳", "category": "肉禽"}, {"name": "黑椒牛柳", "category": "新鲜蔬菜"}],
    ):
        u2: dict[str, dict] = {}
        for row in seq:
            openai_agent.merge_vision_item(u2, "黑椒牛柳", row, limit=15)
        assert u2["黑椒牛柳"]["category"] == "肉禽" and u2["黑椒牛柳"].get("status") == "review"

    # R9-B4: collab_rooms accepts category='肉类', preserves it when re-added with '其他', and filters 3-day-old 黑椒牛柳!
    saved = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [{"name": "黑椒牛柳", "storedDate": "2026-12-27", "category": "肉类"}],
    })
    assert saved["room"]["items"][0]["category"] == "肉类"
    saved2 = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [{"name": "黑椒牛柳", "storedDate": "2026-12-27", "category": "其他"}],
    })
    assert saved2["room"]["items"][0]["category"] == "肉类"
    ctx_beef = dining_agent.load_agent_context(str(db_path), OWNER, fridge_scope="personal_cloud", target_date="2026-12-30")
    assert all(it["name"] != "黑椒牛柳" for it in ctx_beef["fridge"])

    # R9-M1 backend side: _merge_openai_vision_result keeps typed-only echo out of visual items[]!
    merged_vis = photo_vision._merge_openai_vision_result(
        {"ingredients": [{"name": "牛奶", "amount": 1, "unit": "瓶", "kind": "食材"}],
         "items": [{"name": "牛奶", "amount": 1, "unit": "瓶", "kind": "食材"}]},
        mode="fridge", text="洁厕灵",
    )
    toilet = next(it for it in merged_vis["ingredients"] if it["name"] == "洁厕灵")
    assert toilet["confidence"] == 1.0
    assert all(it["name"] != "洁厕灵" for it in merged_vis["items"])

    # R10-B1 + R11-B1 + R12-B2: meat items with weak category='其他' obey 1-day meat threshold, while plant false positives stay 3-day!
    ctx_weak = dining_agent.load_agent_context(
        str(db_path), OWNER, fridge_scope="local", target_date="2027-01-02",
        client_context={"fridge_items": [
            {"name": "黑椒牛柳", "storedDate": "2026-12-30", "expiryDate": "2027-01-14", "expirySource": "calculated", "category": "其他"},
            {"name": "火腿炒鸡蛋", "storedDate": "2026-12-30", "expiryDate": "2027-01-14", "expirySource": "calculated", "category": "其他"},
            {"name": "琵琶腿", "storedDate": "2026-12-30", "expiryDate": "2027-01-10", "expirySource": "calculated", "category": "其他"},
            {"name": "毛肚", "storedDate": "2026-12-30", "category": "其他"},
            {"name": "肉糜", "storedDate": "2026-12-30", "expiryDate": "2027-01-10", "expirySource": "calculated", "category": "其他"},
            {"name": "冷鲜肉", "storedDate": "2026-12-30", "expiryDate": "2027-01-10", "expirySource": "calculated", "category": "其他"},
            {"name": "绞肉", "storedDate": "2026-12-30", "category": "其他"},
            {"name": "肥羊卷", "storedDate": "2026-12-30", "expiryDate": "2027-01-10", "expirySource": "calculated", "category": "其他"},
            {"name": "兔肉", "storedDate": "2026-12-30", "category": "其他"},
            {"name": "核桃肉", "storedDate": "2026-12-30", "category": "其他"},
            {"name": "羊角蜜", "storedDate": "2026-12-30", "category": "其他"},
            {"name": "鸡枞菌", "storedDate": "2026-12-30", "category": "其他"},
            {"name": "素牛肉", "storedDate": "2026-12-30", "category": "其他"},
            {"name": "素鸡肉", "storedDate": "2026-12-30", "category": "其他"},
        ]},
    )
    assert {it["name"] for it in ctx_weak["fridge"]} == {"核桃肉", "羊角蜜", "鸡枞菌", "素牛肉", "素鸡肉"}

    # R10-B3: collab_rooms accepts '乳品饮品' and '蔬菜菌菇' and flags review symmetrically across sequential adds!
    for pair in (("乳品饮品", "肉禽蛋"), ("肉禽蛋", "乳品饮品"), ("蔬菜菌菇", "肉禽"), ("肉禽", "蔬菜菌菇")):
        tag = f"牛奶布丁_{pair[0]}_{pair[1]}"
        collab_rooms.handle_collab_action(str(db_path), OWNER, {
            "action": "changeFridge",
            "added": [{"name": tag, "storedDate": "2026-12-30", "category": pair[0]}],
        })
        res_pair = collab_rooms.handle_collab_action(str(db_path), OWNER, {
            "action": "changeFridge",
            "added": [{"name": tag, "storedDate": "2026-12-30", "category": pair[1]}],
        })
        row = next(it for it in res_pair["room"]["items"] if it["name"] == tag)
        assert row["status"] == "review", pair
        assert row["category"] in ("肉禽蛋", "肉禽"), pair
    assert store is not None


def test_v34_nosh_multidish_recipe_vision_and_unlimited_routing(monkeypatch, db_path, photo):
    from app import llm_routing

    # 1. Budget-capped mode keeps vision_recipe low/640/800; unlimited custom relay upgrades to auto/896/1100!
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-sueyp-test")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-6.3-astra")
    monkeypatch.delenv("OPENAI_BUDGET_UNLIMITED", raising=False)
    monkeypatch.delenv("OPENAI_VISION_DETAIL", raising=False)
    cfg_cap = openai_agent.load_config()
    pol_cap = llm_routing.resolve_task_policy(cfg_cap, "vision_recipe")
    assert (pol_cap.vision_detail, pol_cap.max_side, pol_cap.max_tokens) == ("low", 640, 800)

    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    cfg_unlim = openai_agent.load_config()
    pol_unlim = llm_routing.resolve_task_policy(cfg_unlim, "vision_recipe")
    assert (pol_unlim.vision_detail, pol_unlim.max_side, pol_unlim.max_tokens, pol_unlim.timeout_s) == ("auto", 768, 1000, 22.0)
    pol_chat_img = llm_routing.resolve_task_policy(cfg_unlim, "agent_chat", {"has_image": True})
    assert (pol_chat_img.max_side, pol_chat_img.max_tokens) == (896, 1800)

    # 2. Multi-dish recipe response parses items[] (with boxes/ingredients/flavor/tip) and subject steps/cook_time_min/flavor
    raw_bytes = base64.b64decode(photo["data_base64"])
    seen_reqs: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_reqs.append(json.loads(req.content.decode("utf-8")))
        payload = {
            "dish_name": "葱油饼",
            "kind": "食物",
            "tentative": False,
            "alternatives": ["手抓饼"],
            "ingredients": [
                {"name": "面粉", "amount": 200, "unit": "克", "confidence": 0.92},
                {"name": "小葱", "amount": 1, "unit": "把", "confidence": 0.88},
            ],
            "dishes": [
                {"name": "葱油饼", "box": LEFT, "ingredients": ["面粉", "小葱"], "flavor": "酥脆咸香", "tip": "趁热吃更香"},
                {"name": "菠菜炒鸡蛋", "box": RIGHT, "ingredients": ["菠菜", "鸡蛋"], "flavor": "清淡鲜香", "tip": "菠菜先焯水"},
                {"name": "葱油饼", "box": LEFT, "ingredients": ["面粉"], "flavor": "重复去重", "tip": "应被去重"},
            ],
            "flavor": "酥脆咸香",
            "cook_time_min": 20,
            "cook_steps": ["和面醒发15分钟", "抹油撒葱卷起压扁", "小火煎至两面金黄"],
            "subject_box": LEFT,
            "tip": "外酥里软，配粥绝配！",
        }
        return httpx.Response(200, json={
            "id": "chatcmpl-v34",
            "choices": [{"message": {"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 120},
        })

    monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", httpx.MockTransport(handler))
    res = openai_agent.analyze_photo_vision(raw_bytes, mode="recipe", db_path=str(db_path), openid=OWNER)
    assert res is not None and res["engine"] == "openai_vision"
    assert res["subject"]["name"] == "葱油饼"
    assert res["subject"]["flavor"] == "酥脆咸香"
    assert res["subject"]["cook_time_min"] == 20
    assert res["subject"]["steps"] == ["和面醒发15分钟", "抹油撒葱卷起压扁", "小火煎至两面金黄"]
    assert len(res["items"]) == 2
    assert res["items"][0]["item_id"] == "dish_0" and res["items"][0]["box"] == LEFT
    assert res["items"][1]["item_id"] == "dish_1" and res["items"][1]["name"] == "菠菜炒鸡蛋" and res["items"][1]["ingredients"] == ["菠菜", "鸡蛋"]
    # Exact 4-key contract on ingredients[] preserved!
    assert list(res["ingredients"][0].keys()) == ["name", "amount", "unit", "confidence"]
    assert seen_reqs[0]["messages"][1]["content"][1]["image_url"]["detail"] == "auto"

    # 3. Single-dish response omits items[] (clean backward compatibility)
    def single_handler(req: httpx.Request) -> httpx.Response:
        payload = {
            "dish_name": "番茄炒蛋", "kind": "食物", "tentative": False, "alternatives": [],
            "ingredients": [{"name": "番茄", "amount": 2, "unit": "个", "confidence": 0.95}],
            "dishes": [{"name": "番茄炒蛋", "box": LEFT, "ingredients": ["番茄", "鸡蛋"], "flavor": "酸甜下饭", "tip": "少糖更清爽"}],
            "flavor": "酸甜下饭", "cook_time_min": 10, "cook_steps": ["鸡蛋炒散盛出", "炒软番茄合炒出锅"],
            "subject_box": LEFT, "tip": "酸甜下饭！",
        }
        return httpx.Response(200, json={
            "id": "chatcmpl-v34-s",
            "choices": [{"message": {"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 80},
        })

    monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", httpx.MockTransport(single_handler))
    res_single = openai_agent.analyze_photo_vision(raw_bytes, mode="recipe", text="single", db_path=str(db_path), openid=OWNER)
    assert res_single is not None and "items" not in res_single
    assert res_single["subject"]["flavor"] == "酸甜下饭" and res_single["subject"]["cook_time_min"] == 10


def test_audit_v340_r1_all_backend_p1_fixes(tmp_path, monkeypatch):
    """Regression coverage for all 8 backend P1 findings + F-P1-1 server step normalization."""
    import asyncio
    db_path = tmp_path / "v340_r1.db"
    store = Store(str(db_path))

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 31, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")

    # B-P1-1: Official OpenAI monthly spend follows the billing account across primary -> fallback swap!
    budget_db = str(tmp_path / "budget_swap.db")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-official-paid-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "35.0")
    monkeypatch.delenv("OPENAI_BUDGET_UNLIMITED", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_API_KEY", raising=False)
    cfg_primary = openai_agent.load_config()
    rid = openai_agent.reserve_quota(
        budget_db, OWNER, task="plan_normal", model="gpt-6.3-astra", max_tokens=100,
        messages=[{"role": "user", "content": "hi"}], config=cfg_primary,
    )
    assert rid is not None
    with closing(sqlite3.connect(budget_db)) as db:
        db.execute("UPDATE openai_usage_ledger SET status = 'settled', estimated_usd = 35.0, reserved_usd = 0.0 WHERE id = ?", (rid,))
        db.commit()
    with pytest.raises(openai_agent.OpenAIQuotaError) as e_prim:
        openai_agent.reserve_quota(
            budget_db, OWNER, task="plan_normal", model="gpt-6.3-astra", max_tokens=100,
            messages=[{"role": "user", "content": "hi"}], config=cfg_primary,
        )
    assert e_prim.value.code == "budget_exhausted"
    # Swap: unlimited custom relay primary + same official OpenAI account as fallback
    monkeypatch.setenv("OPENAI_API_KEY", "sk-relay-unlimited")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://relay.example.com/v1")
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-official-paid-key")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "35.0")
    cfg_swapped = openai_agent.load_config()
    fb_cfg = openai_agent._fallback_agent_config(cfg_swapped)
    assert fb_cfg is not None and fb_cfg.isolate_role_budget is True
    # Unlimited primary calls work without touching official cap, while official fallback stays exhausted!
    free_rid = openai_agent.reserve_quota(
        budget_db, OWNER, task="plan_normal", model="gpt-6.3-astra", max_tokens=100,
        messages=[{"role": "user", "content": "hi"}], config=cfg_swapped,
    )
    assert free_rid is not None
    with pytest.raises(openai_agent.OpenAIQuotaError) as e_fb:
        openai_agent.reserve_quota(
            budget_db, OWNER, task="plan_normal", model="gpt-6.3-astra", max_tokens=100,
            messages=[{"role": "user", "content": "hi"}], config=fb_cfg,
        )
    assert e_fb.value.code == "budget_exhausted"

    # B-P1-2: Credential accidentally pasted into OPENAI_MODEL_VISION never leaks in load_config or error meta.model!
    synth_secret = "sk-synthetic-secret-credential-999"
    monkeypatch.setenv("OPENAI_API_KEY", synth_secret)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.delenv("OPENAI_BUDGET_UNLIMITED", raising=False)
    monkeypatch.setenv("OPENAI_MODEL_VISION", synth_secret)
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-4.1-mini")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "0")
    cfg_leak = openai_agent.load_config()
    assert cfg_leak.model_vision == ""
    raw_img = _png(Image.new("RGB", (320, 240), (240, 240, 240)))
    chat_res = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="看看这是什么菜", image_bytes=raw_img,
    ))
    assert chat_res["error_code"] == "budget_exhausted"
    assert chat_res["meta"]["model"] == ""
    assert synth_secret not in json.dumps(chat_res, ensure_ascii=False)
    # Defense-in-depth: even if load_config is monkeypatched to return a raw secret in model_vision, meta.model redacts it!
    bad_cfg = openai_agent.OpenAIAgentConfig(
        enabled=True, vision_parallel=True, api_key=synth_secret, base_url="https://api.openai.com/v1",
        relay_token="", model_main=synth_secret, model_vision=synth_secret, model_fast=synth_secret,
        monthly_budget_usd=0.0, daily_user_limit=60, timeout_seconds=10.0,
    )
    monkeypatch.setattr(openai_agent, "load_config", lambda: bad_cfg)
    chat_res2 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="看看", image_bytes=raw_img,
    ))
    assert chat_res2["error_code"] in ("budget_exhausted", "upstream_error")
    assert chat_res2["meta"]["model"] == ""
    assert synth_secret not in json.dumps(chat_res2, ensure_ascii=False)
    monkeypatch.undo()

    # Re-apply clock after monkeypatch.undo()
    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")

    # B-P1-3: deleteAccount racing /api/v1/agent/apply-action returns 409 ACCOUNT_DELETED without resurrecting fridge or writing receipt!
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setattr(main.app.state, "store", store)
    client = TestClient(main.app)
    orig_read_json = main._read_bounded_json

    async def delete_during_apply_read(req, max_bytes=131072):
        res = await orig_read_json(req, max_bytes=max_bytes)
        (await main._aget_store(req)).clear_user_data(req.state.openid)
        return res

    monkeypatch.setattr(main, "_read_bounded_json", delete_during_apply_read)
    resp_del = _post(client, "/api/v1/agent/apply-action", {
        "type": "update_fridge",
        "action_id": "act_delrace01",
        "fridge_scope": "personal_cloud",
        "payload": {"expectedRevision": 0, "added": [{"name": "番茄", "amount": 2, "unit": "个"}], "removed_names": []},
    }, status=409)
    monkeypatch.setattr(main, "_read_bounded_json", orig_read_json)
    assert resp_del["code"] == "ACCOUNT_DELETED"
    fridge_after = collab_rooms.handle_collab_action(str(db_path), OWNER, {"action": "getFridge"})["room"]
    assert fridge_after == {"items": [], "revision": 0}
    with closing(sqlite3.connect(str(db_path))) as db:
        rows = db.execute("SELECT action_id FROM agent_applied_actions WHERE action_id = 'act_delrace01'").fetchall()
        assert rows == []
    # Also test client_local apply_agent_action when delete_gen advanced before write
    gen_local = collab_rooms.read_account_delete_gen(str(db_path), OWNER)
    collab_rooms.handle_collab_action(str(db_path), OWNER, {"action": "deleteAccount"})
    with pytest.raises(openai_agent.AccountDeletedError):
        dining_agent.apply_agent_action(
            db_path=str(db_path), openid=OWNER, action_type="update_fridge",
            payload={"added": [{"name": "土豆", "amount": 1, "unit": "个"}], "removed_names": []},
            fridge_scope="local", action_id="act_localdel1", expected_delete_gen=gen_local,
        )

    # B-P1-4: Re-scanning stale perishable meat (omitted amount) keeps earlier storedDate so it remains in review!
    collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [{"name": "鸡胸肉", "amount": 300, "unit": "g", "storedDate": "2026-12-24", "category": "肉禽"}],
    })
    rescan = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [{"name": "鸡胸肉", "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "肉禽"}],
    })["room"]
    chicken = next(it for it in rescan["items"] if it["name"] == "鸡胸肉")
    assert chicken["amount"] == 300 and chicken["storedDate"] == "2026-12-24"
    rev_list: list[dict] = []
    assert dining_agent._annotate_fridge(rescan["items"], "2026-12-31", review=rev_list) == []
    assert any(r["name"] == "鸡胸肉" for r in rev_list)

    # B-P1-5: Weak category '其他' still classifies 牛仔骨/牛舌/青口/海虹/贻贝/乌贼/花螺/鲜贝 as 1-day perishable meat/seafood!
    for item_name in ("牛仔骨", "牛舌", "青口", "海虹", "贻贝", "乌贼", "花螺", "鲜贝"):
        assert dining_agent._fridge_remind_after(item_name, "其他") == 1, item_name
        rev_c: list[dict] = []
        edible = dining_agent._annotate_fridge([{"name": item_name, "category": "其他", "storedDate": "2026-12-27"}], "2026-12-31", review=rev_c)
        assert edible == [] and len(rev_c) == 1, item_name
        rev_calc: list[dict] = []
        edible_calc = dining_agent._annotate_fridge(
            [{"name": item_name, "category": "其他", "storedDate": "2026-12-27", "expiryDate": "2027-01-05", "expirySource": "calculated"}],
            "2026-12-31", review=rev_calc,
        )
        assert edible_calc == [] and len(rev_calc) == 1, item_name
    for non_meat in ("牛肝菌", "牛油果", "牛角包", "贝贝南瓜", "螺蛳粉"):
        assert dining_agent._fridge_remind_after(non_meat, "其他") == 3, non_meat

    # B-P1-6: Future menu recommending expired milk strips match, rewrites unsafe reason/steps/summary, and does NOT short-circuit round 1!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-v340")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "35.0")
    call_rounds = {"n": 0}

    def expired_menu_handler(req: httpx.Request) -> httpx.Response:
        call_rounds["n"] += 1
        if call_rounds["n"] == 1:
            args = {
                "date": "2027-01-01",
                "mode": "add",
                "headline": "消耗冰箱剩奶做早餐",
                "dishes": [{
                    "title": "牛奶蒸蛋",
                    "category": "mixed",
                    "reason": "优先消耗冰箱里剩下的牛奶",
                    "matched_fridge_items": ["牛奶"],
                    "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}, {"name": "鸡蛋", "amount": 2, "unit": "个"}],
                    "steps": [{"phase": "prep", "text": "用冰箱里剩下的牛奶和鸡蛋搅匀", "minutes": 5}],
                }],
            }
            return httpx.Response(200, json={
                "id": "cmpl-exp-1",
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": "正好把冰箱剩下的牛奶做成牛奶蒸蛋！",
                        "tool_calls": [{"id": "tc_exp_1", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps(args, ensure_ascii=False)}}],
                    },
                    "finish_reason": "tool_calls",
                }],
                "usage": {"prompt_tokens": 100, "completion_tokens": 90},
            })
        return httpx.Response(200, json={
            "id": "cmpl-exp-2",
            "choices": [{"message": {"role": "assistant", "content": "已安排牛奶蒸蛋，冰箱里的旧牛奶次日已过期请勿使用，请另购新鲜牛奶制作。"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 40},
        })

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(expired_menu_handler))
    res_exp = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="帮我安排 2027-01-01 的早餐",
        target_date="2027-01-01", fridge_scope="local",
        client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-28", "expiryDate": "2026-12-31", "expirySource": "printed"}]},
    ))
    assert call_rounds["n"] == 2
    assert len(res_exp["actions"]) == 1
    card_exp = res_exp["actions"][0]
    dish_exp = card_exp["payload"]["dishes"][0]
    assert "matched_fridge_items" not in dish_exp
    assert "冰箱里剩下的牛奶" not in dish_exp["reason"]
    assert "冰箱里剩下的牛奶" not in dish_exp["steps"][0]["text"]
    assert "消耗冰箱剩奶" not in card_exp["summary"]
    assert "另购新鲜" in res_exp["reply"] or "请勿使用" in res_exp["reply"]

    # B-P1-7: propose_save_recipe with 6 valid distinct dishes splits into 2 independent save_recipes cards (5 + 1), zero dropped!
    def six_dish_handler(req: httpx.Request) -> httpx.Response:
        recipes = [
            {"title": f"家常菜{i}", "category": "mixed", "ingredients": [{"name": "番茄", "amount": 1, "unit": "个"}], "steps": [{"phase": "active_fry", "text": "翻炒出锅", "minutes": 5}]}
            for i in range(1, 7)
        ]
        args = {"summary": "六道实拍菜谱", "recipes": recipes}
        return httpx.Response(200, json={
            "id": "cmpl-6dish",
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "已为你整理好全部 6 道菜！",
                    "tool_calls": [{"id": "tc_6dish", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps(args, ensure_ascii=False)}}],
                },
                "finish_reason": "tool_calls",
            }],
            "usage": {"prompt_tokens": 120, "completion_tokens": 200},
        })

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(six_dish_handler))
    res_six = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER,
        message="请识别这张实拍菜图里的所有菜品，估算家常食材和简洁做法，并生成存入拿手菜卡片。",
        fridge_scope="local",
    ))
    save_cards = [a for a in res_six["actions"] if a["type"] == "save_recipes"]
    assert len(save_cards) == 2
    assert [len(c["payload"]["recipes"]) for c in save_cards] == [5, 1]
    all_titles = [r["title"] for c in save_cards for r in c["payload"]["recipes"]]
    assert all_titles == [f"家常菜{i}" for i in range(1, 7)]
    assert "6 道" in res_six["reply"]
    # Both cards apply cleanly through apply_agent_action (each <= 5 recipes)!
    for c in save_cards:
        applied = dining_agent.apply_agent_action(
            db_path=str(db_path), openid=OWNER, action_type="save_recipes", payload=c["payload"], action_id=c["id"],
        )
        assert applied["ok"] is True

    # B-P1-8: Chunked upload idempotent replay restores full items[] for both recipe and fridge modes!
    multi_recipe_result = {
        "engine": "openai_vision",
        "subject": {"name": "葱油饼", "kind": "食物", "flavor": "酥脆咸香", "steps": ["和面", "油煎"]},
        "ingredients": [{"name": "面粉", "amount": 200, "unit": "克", "confidence": 0.9}],
        "items": [
            {"item_id": "dish_0", "name": "葱油饼", "box": [40, 80, 460, 820], "ingredients": ["面粉", "小葱"]},
            {"item_id": "dish_1", "name": "菠菜炒鸡蛋", "box": [520, 80, 960, 820], "ingredients": ["菠菜", "鸡蛋"]},
        ],
        "tip": "外酥里软",
    }
    monkeypatch.setattr(collab_rooms, "cutout_and_analyze_photo", lambda *a, **k: (_png(Image.new("RGBA", (80, 80), (0, 255, 0, 128))), True, dict(multi_recipe_result)))
    encoded_photo = base64.b64encode(_png(Image.new("RGB", (320, 240), (220, 200, 180)))).decode()
    half = len(encoded_photo) // 2
    pkt = {"mime": "image/png", "upload_id": "chunk_replay_recipe_v340", "total_chunks": 2, "analyze_mode": "recipe", "remove_bg": True}
    assert collab_rooms.upload_collab_media(str(db_path), OWNER, {**pkt, "chunk_index": 0, "data_base64": encoded_photo[:half]})["complete"] is False
    first_done = collab_rooms.upload_collab_media(str(db_path), OWNER, {**pkt, "chunk_index": 1, "data_base64": encoded_photo[half:]})
    replay_done = collab_rooms.upload_collab_media(str(db_path), OWNER, {**pkt, "chunk_index": 1, "data_base64": encoded_photo[half:]})
    assert first_done["items"] == multi_recipe_result["items"]
    assert replay_done["items"] == first_done["items"]
    assert replay_done["subject"] == first_done["subject"]
    assert replay_done["ingredients"] == first_done["ingredients"]
    assert replay_done["tip"] == first_done["tip"]
    assert "mode" not in replay_done

    # F-P1-1 (backend): collab_rooms addRecipe accepts both object steps and legacy string steps cleanly!
    room_code = collab_rooms.handle_collab_action(str(db_path), OWNER, {"action": "create", "hostName": "测试"})["room"]["code"]
    rec_obj = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "addRecipe", "code": room_code,
        "dish": {"id": "r_obj_steps", "title": "葱油饼", "steps": [{"text": "和面醒发"}, {"text": "油煎至金黄"}]},
    })
    assert not rec_obj.get("error")
    assert [s["text"] for s in rec_obj["room"]["recipes"][0]["steps"]] == ["和面醒发", "油煎至金黄"]
    rec_str = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "addRecipe", "code": room_code,
        "dish": {"id": "r_str_steps", "title": "手抓饼", "steps": ["平底锅小火煎熟"]},
    })
    assert not rec_str.get("error")
    assert [s["text"] for s in rec_str["room"]["recipes"][1]["steps"]] == ["平底锅小火煎熟"]


def test_audit_v340_r2_all_five_backend_p1_fixes(tmp_path, monkeypatch):
    """Regression coverage for all 5 Codex 6.3 Astra Ultra R2 backend P1 findings."""
    import asyncio
    db_path = tmp_path / "v340_r2.db"
    Store(str(db_path))

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 31, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")

    # R2-B1: Pre-migration empty billing_key + endpoint_role='primary' ($35) still blocks official OpenAI fallback!
    budget_db = str(tmp_path / "r2_legacy_billing.db")
    openai_agent._ensure_tables(budget_db)
    with closing(sqlite3.connect(budget_db)) as db:
        db.execute(
            """INSERT INTO openai_usage_ledger
               (month_key, day_key, openid_hash, task, model, prompt_tokens, completion_tokens, cached_tokens,
                estimated_usd, reserved_usd, status, latency_ms, created_at, endpoint_role, billing_key)
               VALUES ('2026-12', '2026-12-31', 'h', 'plan_normal', 'gpt-6.3-astra', 100, 100, 0,
                       35.0, 0.0, 'settled', 10.0, '2026-12-31T10:00:00', 'primary', '')""",
        )
        db.commit()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-relay-free")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://relay.example.com/v1")
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-official-paid")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "35.0")
    cfg_r2 = openai_agent.load_config()
    fb_r2 = openai_agent._fallback_agent_config(cfg_r2)
    assert fb_r2 is not None
    with pytest.raises(openai_agent.OpenAIQuotaError) as e_leg:
        openai_agent.reserve_quota(
            budget_db, OWNER, task="plan_normal", model="gpt-6.3-astra", max_tokens=100,
            messages=[{"role": "user", "content": "hi"}], config=fb_r2,
        )
    assert e_leg.value.code == "budget_exhausted"
    # record_usage without explicit billing_key populates non-empty billing_key!
    openai_agent.record_usage(
        budget_db, openid=OWNER, task="plan_normal", model="gpt-6.3-astra",
        prompt_tokens=10, completion_tokens=10, cached_tokens=0, latency_ms=5.0,
    )
    with closing(sqlite3.connect(budget_db)) as db:
        bkeys = [r[0] for r in db.execute("SELECT billing_key FROM openai_usage_ledger ORDER BY id DESC LIMIT 1")]
        assert bkeys and bkeys[0].startswith("free:")

    # R2-B2: Half-configured fallback API key (no fallback URL) AND primary relay token in fallback vision model NEVER leak!
    fb_synth_key = "rand-fallback-secret-9988"
    prim_relay_tok = "prim-relay-token-7766"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-primary-real-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.delenv("OPENAI_BUDGET_UNLIMITED", raising=False)
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "0")
    monkeypatch.setenv("OPENAI_RELAY_TOKEN", prim_relay_tok)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", fb_synth_key)
    monkeypatch.setenv("OPENAI_MODEL_MAIN", fb_synth_key)
    monkeypatch.setenv("OPENAI_MODEL_VISION", f"custom/{fb_synth_key}")
    cfg_half = openai_agent.load_config()
    assert cfg_half.model_main == "" and cfg_half.model_vision == ""
    monkeypatch.setenv("DB_PATH", str(db_path))
    with TestClient(main.app) as client:
        health = client.get("/health").json()
    assert health["llm_model"] == "" and fb_synth_key not in json.dumps(health)
    raw_img = _png(Image.new("RGB", (320, 240), (240, 240, 240)))
    chat_err = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="看看图", image_bytes=raw_img,
    ))
    assert fb_synth_key not in json.dumps(chat_err, ensure_ascii=False)
    # Primary 503 failover with primary relay token accidentally put into OPENAI_FALLBACK_MODEL_VISION
    monkeypatch.setenv("OPENAI_BASE_URL", "https://primary-relay.example.com/v1")
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://backup-relay.example.com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-backup-key")
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL_MAIN", "gpt-6.2-sol")
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL_VISION", prim_relay_tok)
    cfg_fo = openai_agent.load_config()
    assert cfg_fo.fallback is not None and cfg_fo.fallback.model_vision == ""
    sent_bodies: list[dict] = []

    def failover_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "primary-relay.example.com":
            return httpx.Response(503, text="unavailable")
        sent_bodies.append(json.loads(req.content.decode()))
        return httpx.Response(200, json={
            "id": "cmpl-fo",
            "choices": [{"message": {"role": "assistant", "content": "好的"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        })

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(failover_handler))
    res_fo = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="看看这张菜图", image_bytes=raw_img, fridge_scope="local",
    ))
    assert res_fo["engine"] == "openai_agent" and sent_bodies
    assert prim_relay_tok not in json.dumps(sent_bodies) and sent_bodies[0]["model"] == "gpt-6.2-sol"

    # R2-B3: Quantity-less old meat, meat misclassified as 粮油, and 杏鲍菇/牛心包菜 all preserve earlier storedDate!
    collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "鸡胸肉", "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "肉禽"},
            {"name": "牛里脊", "amount": 300, "unit": "g", "storedDate": "2026-12-24", "category": "其他"},
            {"name": "杏鲍菇", "amount": 100, "unit": "g", "storedDate": "2026-12-24", "category": "其他"},
            {"name": "牛心包菜", "amount": 1, "unit": "颗", "storedDate": "2026-12-24", "category": "其他"},
        ],
    })
    rescanned = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "鸡胸肉", "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "肉禽"},
            {"name": "牛里脊", "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"},
            {"name": "杏鲍菇", "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "其他"},
            {"name": "牛心包菜", "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "其他"},
        ],
    })["room"]["items"]
    by_n = {it["name"]: it for it in rescanned}
    for n in ("鸡胸肉", "牛里脊", "杏鲍菇", "牛心包菜"):
        assert by_n[n]["storedDate"] == "2026-12-24", n
    assert dining_agent._annotate_fridge(rescanned, "2026-12-31") == []

    # R2-B4: (a) No matched_fridge_items + unsafe headline/inline_reply; (b) mixed "另购新鲜鸡蛋" & "把过期牛奶倒入蛋液"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r2b4")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.delenv("OPENAI_BUDGET_UNLIMITED", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "35.0")
    r_count = {"n": 0}

    def headline_only_handler(req: httpx.Request) -> httpx.Response:
        r_count["n"] += 1
        if r_count["n"] == 1:
            args = {
                "date": "2027-01-01", "mode": "add", "headline": "清冰箱消耗剩牛奶早餐",
                "dishes": [{
                    "title": "牛奶蒸蛋", "category": "mixed", "reason": "香滑营养",
                    "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}],
                    "steps": [{"phase": "prep", "text": "鸡蛋加牛奶蒸熟", "minutes": 5}],
                }],
            }
            return httpx.Response(200, json={
                "id": "cmpl-h1",
                "choices": [{"message": {
                    "role": "assistant", "content": "明天正好消耗冰箱里的牛奶做蒸蛋！",
                    "tool_calls": [{"id": "tc_h1", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps(args, ensure_ascii=False)}}],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 80},
            })
        return httpx.Response(200, json={
            "id": "cmpl-h2",
            "choices": [{"message": {"role": "assistant", "content": "用冰箱里的牛奶蒸蛋，另购新鲜鸡蛋。"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 30},
        })

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(headline_only_handler))
    res_h = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="安排 2027-01-01 早餐",
        target_date="2027-01-01", fridge_scope="local",
        client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-28", "expiryDate": "2026-12-31", "expirySource": "printed"}]},
    ))
    assert r_count["n"] == 2
    assert "清冰箱消耗剩牛奶" not in res_h["actions"][0]["summary"]
    assert "用冰箱里的牛奶" not in res_h["reply"] and "请勿使用旧库存" in res_h["reply"]

    # Case (b): "用冰箱里的牛奶蒸蛋，另购新鲜鸡蛋" + step "把过期牛奶倒入蛋液"
    r_count2 = {"n": 0}

    def mixed_clause_handler(req: httpx.Request) -> httpx.Response:
        r_count2["n"] += 1
        if r_count2["n"] == 1:
            args = {
                "date": "2027-01-01", "mode": "add", "headline": "早餐方案",
                "dishes": [{
                    "title": "牛奶蒸蛋", "category": "mixed",
                    "reason": "用冰箱里的牛奶蒸蛋，另购新鲜鸡蛋",
                    "matched_fridge_items": ["牛奶"],
                    "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}, {"name": "鸡蛋", "amount": 2, "unit": "个"}],
                    "steps": [{"phase": "prep", "text": "把过期牛奶倒入蛋液搅匀", "minutes": 5}],
                }],
            }
            return httpx.Response(200, json={
                "id": "cmpl-m1",
                "choices": [{"message": {
                    "role": "assistant", "content": "",
                    "tool_calls": [{"id": "tc_m1", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps(args, ensure_ascii=False)}}],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 80},
            })
        return httpx.Response(200, json={
            "id": "cmpl-m2",
            "choices": [{"message": {"role": "assistant", "content": "用冰箱里的牛奶蒸蛋，另购新鲜鸡蛋"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 30},
        })

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(mixed_clause_handler))
    res_m = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="安排 2027-01-01 早餐",
        target_date="2027-01-01", fridge_scope="local",
        client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-28", "expiryDate": "2026-12-31", "expirySource": "printed"}]},
    ))
    dish_m = res_m["actions"][0]["payload"]["dishes"][0]
    assert "用冰箱里的牛奶" not in dish_m["reason"] and "用冰箱里的牛奶" not in dish_m["remark"]
    assert "把过期牛奶倒入" not in dish_m["steps"][0]["text"] and "把过期牛奶倒入" not in dish_m["notes"]
    assert "用冰箱里的牛奶" not in res_m["reply"] and "请勿使用旧库存" in res_m["reply"]

    # R2-B5: (a) 16 unique dishes -> [5,5,5] + explicit 1-omitted notice; (b) 5 repeated x3 + 6th -> [5,1]; (c) read-tool + 6 dishes -> accurate 6-dish reply
    def make_rec(i):
        return {"title": f"实拍菜{i}", "category": "mixed", "ingredients": [{"name": "番茄", "amount": 1, "unit": "个"}], "steps": [{"phase": "active_fry", "text": "快炒", "minutes": 5}]}

    # (a) 16 unique
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-16u",
        "choices": [{"message": {
            "role": "assistant", "content": "已整理全部16道",
            "tool_calls": [{"id": "tc_16u", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({"summary": "16道", "recipes": [make_rec(i) for i in range(1, 17)]}, ensure_ascii=False)}}],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 200},
    })))
    res_16 = asyncio.run(dining_agent.run_agent_chat_async(db_path=str(db_path), openid=OWNER, message="导入菜谱", fridge_scope="local"))
    assert [len(c["payload"]["recipes"]) for c in res_16["actions"]] == [5, 5, 5]
    assert "另有 1 道未纳入" in res_16["reply"]

    # (b) 5 repeated 3x + 6th unique (16 raw entries -> 6 unique, ZERO dropped!)
    dup_plus_6 = [make_rec(i) for _ in range(3) for i in range(1, 6)] + [make_rec(6)]
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-dup6",
        "choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [{"id": "tc_dup6", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({"summary": "去重6道", "recipes": dup_plus_6}, ensure_ascii=False)}}],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 200},
    })))
    res_dup6 = asyncio.run(dining_agent.run_agent_chat_async(db_path=str(db_path), openid=OWNER, message="导入去重菜谱", fridge_scope="local"))
    assert [len(c["payload"]["recipes"]) for c in res_dup6["actions"]] == [5, 1]
    assert "6 道" in res_dup6["reply"] and "未纳入" not in res_dup6["reply"]

    # (c) read tool + 6 dishes in round 1, round 2 LLM falsely claims "仅整理 5 道" -> final reply matches actual 6 dishes!
    rc3 = {"n": 0}

    def read_plus_6_handler(req: httpx.Request) -> httpx.Response:
        rc3["n"] += 1
        if rc3["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-r6-1",
                "choices": [{"message": {
                    "role": "assistant", "content": "",
                    "tool_calls": [
                        {"id": "tc_read1", "type": "function", "function": {"name": "get_fridge_inventory", "arguments": "{}"}},
                        {"id": "tc_save6", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({"summary": "6道", "recipes": [make_rec(i) for i in range(1, 7)]}, ensure_ascii=False)}},
                    ],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 200},
            })
        return httpx.Response(200, json={
            "id": "cmpl-r6-2",
            "choices": [{"message": {"role": "assistant", "content": "已为你整理 5 道菜谱。"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 20},
        })

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(read_plus_6_handler))
    res_r6 = asyncio.run(dining_agent.run_agent_chat_async(db_path=str(db_path), openid=OWNER, message="查冰箱并整理6道菜谱", fridge_scope="local"))
    assert [len(c["payload"]["recipes"]) for c in res_r6["actions"]] == [5, 1]
    assert "6 道" in res_r6["reply"] and "仅" not in res_r6["reply"] and "整理 5 道" not in res_r6["reply"]


def test_audit_v340_r3_p0_and_all_six_backend_p1_fixes(tmp_path, monkeypatch):
    """Regression coverage for Codex 6.3 Astra Ultra R3 P0 (/llm/config,/llm/pools leak) + 6 backend P1s."""
    import asyncio
    db_path = tmp_path / "v340_r3.db"
    Store(str(db_path))

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 31, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")

    # R3-P0: Unauthenticated /api/v1/llm/config and /api/v1/llm/pools NEVER echo half-configured fallback secrets!
    synth32 = "SynthFallbackSecret32Chars123456"
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", synth32)
    monkeypatch.setenv("OPENAI_MODEL_MAIN", synth32)
    monkeypatch.setenv("OPENAI_MODEL_VISION", synth32)
    monkeypatch.setenv("OPENAI_MODEL_FAST", synth32)
    main.app.state.llm = None
    with TestClient(main.app) as client:
        r_cfg = client.get("/api/v1/llm/config")
        r_pools = client.get("/api/v1/llm/pools")
    assert r_cfg.status_code == 200 and r_pools.status_code == 200
    assert synth32 not in r_cfg.text and synth32 not in r_pools.text
    monkeypatch.delenv("WANFAN_REQUIRE_AUTH", raising=False)
    main.app.state.llm = None

    # R3-B1: Free ledger spend ($35) does NOT trip check_quota or get_status remaining_usd; fallback record_usage without fallback config stays conservative ('')!
    b_db = str(tmp_path / "r3_budget.db")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-relay-free")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://relay.example.com/v1")
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_FAST", "gpt-6.2-sol")
    monkeypatch.delenv("OPENAI_FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    cfg_free = openai_agent.load_config()
    rid_f = openai_agent.reserve_quota(
        b_db, OWNER, task="plan_normal", model="gpt-6.3-astra", max_tokens=100,
        messages=[{"role": "user", "content": "hi"}], config=cfg_free,
    )
    with closing(sqlite3.connect(b_db)) as db:
        db.execute("UPDATE openai_usage_ledger SET status='settled', estimated_usd=35.0, reserved_usd=0.0 WHERE id=?", (rid_f,))
        db.commit()
    # Switch to paid official primary -> check_quota passes, get_status remaining_usd == 35.0 and ready == True!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-official-paid")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.delenv("OPENAI_BUDGET_UNLIMITED", raising=False)
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "35.0")
    openai_agent.check_quota(b_db, OWNER)
    st = openai_agent.get_status(b_db, OWNER)
    assert st["ready"] is True and st["remaining_usd"] == 35.0 and st["monthly_spent_usd"] >= 35.0
    # Back to free primary with NO fallback config -> record_usage(endpoint_role='fallback') writes '' (NEVER 'free:...')!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-relay-free")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://relay.example.com/v1")
    monkeypatch.setenv("OPENAI_BUDGET_UNLIMITED", "true")
    openai_agent.record_usage(
        b_db, openid=OWNER, task="plan_normal", model="gpt-6.3-astra",
        prompt_tokens=1_000_000, completion_tokens=600_000, cached_tokens=0, latency_ms=10.0, endpoint_role="fallback",
    )
    with closing(sqlite3.connect(b_db)) as db:
        last_key = db.execute("SELECT billing_key FROM openai_usage_ledger ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert last_key == ""
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "sk-official-paid")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_MONTHLY_BUDGET_USD", "35.0")
    fb_after = openai_agent._fallback_agent_config(openai_agent.load_config())
    assert fb_after is not None
    with pytest.raises(openai_agent.OpenAIQuotaError) as e_fb2:
        openai_agent.reserve_quota(
            b_db, OWNER, task="plan_normal", model="gpt-6.3-astra", max_tokens=100,
            messages=[{"role": "user", "content": "hi"}], config=fb_after,
        )
    assert e_fb2.value.code == "budget_exhausted"

    # R3-B2: Short (5-char) API key or relay token embedded in model name is rejected at load_config & public_model_name!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-primary-real")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.delenv("OPENAI_BUDGET_UNLIMITED", raising=False)
    monkeypatch.setenv("OPENAI_RELAY_TOKEN", "t5abc")
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", "k5xyz")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "https://backup.example.com/v1")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-k5xyz-mini")
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL_VISION", "vis-t5abc")
    cfg_short = openai_agent.load_config()
    assert cfg_short.model_main == "" and cfg_short.fallback is not None and cfg_short.fallback.model_vision == ""
    assert openai_agent.public_model_name(cfg_short, "gpt-k5xyz-mini") == ""
    assert openai_agent.public_model_name(cfg_short, "vis-t5abc") == ""

    # R3-B3: 7-day-old 牛肝/牛心 (其他->粮油) and 杏鲍菇/牛心包菜/牛奶 (其他->粮油) preserve storedDate='2026-12-24'!
    collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "牛肝", "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "其他"},
            {"name": "牛心", "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "其他"},
            {"name": "杏鲍菇", "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "其他"},
            {"name": "牛心包菜", "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "其他"},
            {"name": "牛奶", "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "其他"},
        ],
    })
    rescan_r3 = collab_rooms.handle_collab_action(str(db_path), OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "牛肝", "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"},
            {"name": "牛心", "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"},
            {"name": "杏鲍菇", "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"},
            {"name": "牛心包菜", "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"},
            {"name": "牛奶", "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"},
        ],
    })["room"]["items"]
    by_r3 = {it["name"]: it for it in rescan_r3}
    for n in ("牛肝", "牛心", "杏鲍菇", "牛心包菜", "牛奶"):
        assert by_r3[n]["storedDate"] == "2026-12-24", n
    assert dining_agent._fridge_remind_after("牛肝", "其他") == 1
    assert dining_agent._fridge_remind_after("牛心", "其他") == 1
    assert dining_agent._fridge_remind_after("牛肝菌", "其他") == 3
    assert dining_agent._fridge_remind_after("牛心包菜", "其他") == 3
    assert dining_agent._annotate_fridge(rescan_r3, "2026-12-31") == []

    # R3-B4: (a) Synonym 西红柿 <-> 番茄 without matched_fridge_items; (b) cross-clause "牛奶别浪费，用冰箱里那盒蒸蛋。"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r3")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.delenv("OPENAI_RELAY_TOKEN", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "35.0")

    rc_syn = {"n": 0}

    def syn_handler(req: httpx.Request) -> httpx.Response:
        rc_syn["n"] += 1
        if rc_syn["n"] == 1:
            args = {
                "date": "2027-01-01", "mode": "add", "headline": "用冰箱里的番茄炒蛋",
                "dishes": [{
                    "title": "番茄炒蛋", "category": "mixed", "reason": "用冰箱里的番茄炒蛋",
                    "ingredients": [{"name": "番茄", "amount": 2, "unit": "个"}],
                    "steps": [{"phase": "prep", "text": "把过期番茄切块下锅翻炒", "minutes": 5}],
                }],
            }
            return httpx.Response(200, json={
                "id": "cmpl-syn1",
                "choices": [{"message": {
                    "role": "assistant", "content": "用冰箱里的番茄炒蛋！",
                    "tool_calls": [{"id": "tc_syn1", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps(args, ensure_ascii=False)}}],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 80},
            })
        return httpx.Response(200, json={
            "id": "cmpl-syn2",
            "choices": [{"message": {"role": "assistant", "content": "用冰箱里的番茄炒蛋"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 20},
        })

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(syn_handler))
    res_syn = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="安排 2027-01-01 晚餐",
        target_date="2027-01-01", fridge_scope="local",
        client_context={"fridge_items": [{"name": "西红柿", "amount": 2, "unit": "个", "storedDate": "2026-12-28", "expiryDate": "2026-12-31", "expirySource": "printed"}]},
    ))
    assert rc_syn["n"] == 2
    assert "把过期番茄切块" not in res_syn["actions"][0]["payload"]["dishes"][0]["steps"][0]["text"]
    assert "请勿使用旧库存" in res_syn["reply"]

    # Cross-clause "牛奶别浪费，用冰箱里那盒蒸蛋。"
    rc_cc = {"n": 0}

    def cc_handler(req: httpx.Request) -> httpx.Response:
        rc_cc["n"] += 1
        if rc_cc["n"] == 1:
            args = {
                "date": "2027-01-01", "mode": "add", "headline": "家常早餐",
                "dishes": [{
                    "title": "蒸蛋", "category": "mixed", "reason": "香滑",
                    "ingredients": [{"name": "鸡蛋", "amount": 2, "unit": "个"}],
                    "steps": [{"phase": "prep", "text": "鸡蛋搅匀上锅蒸", "minutes": 5}],
                }],
            }
            return httpx.Response(200, json={
                "id": "cmpl-cc1",
                "choices": [{"message": {
                    "role": "assistant", "content": "牛奶别浪费，用冰箱里那盒蒸蛋。",
                    "tool_calls": [{"id": "tc_cc1", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps(args, ensure_ascii=False)}}],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 80},
            })
        return httpx.Response(200, json={
            "id": "cmpl-cc2",
            "choices": [{"message": {"role": "assistant", "content": "牛奶别浪费，用冰箱里那盒蒸蛋。"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 20},
        })

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(cc_handler))
    res_cc = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="安排 2027-01-01 早餐",
        target_date="2027-01-01", fridge_scope="local",
        client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-28", "expiryDate": "2026-12-31", "expirySource": "printed"}]},
    ))
    assert rc_cc["n"] == 2
    assert "牛奶别浪费" not in res_cc["reply"] and "请勿使用旧库存" in res_cc["reply"]

    # R3-B5: propose_save_recipe sanitizes title/ingredient "过期牛奶"/steps, AND safety warning survives 2-card recomposition!
    def bad_save_handler(req: httpx.Request) -> httpx.Response:
        recs = [
            {
                "title": "用冰箱里的牛奶蒸蛋", "category": "mixed",
                "ingredients": [{"name": "过期牛奶", "amount": 200, "unit": "ml"}],
                "steps": [{"phase": "prep", "text": "把过期牛奶倒入蛋液", "minutes": 5}],
            },
            *[
                {"title": f"安全配菜{i}", "category": "veg", "ingredients": [{"name": "青菜", "amount": 1, "unit": "把"}], "steps": [{"phase": "active_fry", "text": "清炒", "minutes": 3}]}
                for i in range(1, 6)
            ],
        ]
        return httpx.Response(200, json={
            "id": "cmpl-bs1",
            "choices": [{"message": {
                "role": "assistant", "content": "已整理6道菜谱",
                "tool_calls": [{"id": "tc_bs1", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({"summary": "保存6道", "recipes": recs}, ensure_ascii=False)}}],
            }, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 120},
        })

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(bad_save_handler))
    res_bs = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="整理菜谱收藏",
        target_date="2026-12-31", fridge_scope="local",
        client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-30", "expirySource": "printed"}]},
    ))
    first_rec = res_bs["actions"][0]["payload"]["recipes"][0]
    assert "用冰箱里的" not in first_rec["title"]
    assert all("过期" not in ing["name"] for ing in first_rec["ingredients"])
    assert "把过期牛奶倒入" not in first_rec["steps"][0]["text"]
    assert "过期牛奶" not in first_rec["notes"]
    assert "用冰箱里的" not in res_bs["reply"] and "请勿使用旧库存" in res_bs["reply"]

    # R3-B6: Multiple propose_save_recipe calls in one turn consolidate, deduplicate, and enforce global 15-recipe cap!
    def mk(i):
        return {"title": f"合集菜{i}", "category": "mixed", "ingredients": [{"name": "鸡蛋", "amount": 1, "unit": "个"}], "steps": [{"phase": "active_fry", "text": "炒熟", "minutes": 4}]}

    # (a) 8 + 8 distinct -> [5,5,5] + 1 omitted
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-88",
        "choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [
                {"id": "tc_8a", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({"recipes": [mk(i) for i in range(1, 9)]}, ensure_ascii=False)}},
                {"id": "tc_8b", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({"recipes": [mk(i) for i in range(9, 17)]}, ensure_ascii=False)}},
            ],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 200},
    })))
    res_88 = asyncio.run(dining_agent.run_agent_chat_async(db_path=str(db_path), openid=OWNER, message="整理16道", fridge_scope="local"))
    assert [len(c["payload"]["recipes"]) for c in res_88["actions"]] == [5, 5, 5]
    assert "另有 1 道未纳入" in res_88["reply"]

    # (b) 5 + (5 repeated x2 + 6th) across 2 calls -> [5,1] (6 unique, zero duplicates!)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-551",
        "choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [
                {"id": "tc_5a", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({"recipes": [mk(i) for i in range(1, 6)]}, ensure_ascii=False)}},
                {"id": "tc_5b", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({"recipes": [mk(i) for _ in range(2) for i in range(1, 6)] + [mk(6)]}, ensure_ascii=False)}},
            ],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 200},
    })))
    res_551 = asyncio.run(dining_agent.run_agent_chat_async(db_path=str(db_path), openid=OWNER, message="整理去重", fridge_scope="local"))
    assert [len(c["payload"]["recipes"]) for c in res_551["actions"]] == [5, 1]
    assert len({r["title"] for c in res_551["actions"] for r in c["payload"]["recipes"]}) == 6
    assert "未纳入" not in res_551["reply"]

    # (c) 16 + re-submitting 16th in 2nd call -> [5,5,5] + STILL only 1 omitted (not 2)!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-16d",
        "choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [
                {"id": "tc_16a", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({"recipes": [mk(i) for i in range(1, 17)]}, ensure_ascii=False)}},
                {"id": "tc_16b", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({"recipes": [mk(16)]}, ensure_ascii=False)}},
            ],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 200},
    })))
    res_16d = asyncio.run(dining_agent.run_agent_chat_async(db_path=str(db_path), openid=OWNER, message="整理16道复提", fridge_scope="local"))
    assert [len(c["payload"]["recipes"]) for c in res_16d["actions"]] == [5, 5, 5]
    assert "另有 1 道未纳入" in res_16d["reply"]


def test_audit_v340_r4_all_three_p0_and_five_backend_p1_fixes(tmp_path, monkeypatch):
    """Regression coverage for Codex 6.3 Astra Ultra R4 (3 P0 + 5 Backend P1 fixes)."""
    import asyncio
    db_path = tmp_path / "v340_r4.db"
    Store(str(db_path))

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 31, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")

    # R4-P0-1: Pool keys (CODEX_POOL_API_KEY) and overridden LLM_API_KEY NEVER leak via /health, /llm/config, /llm/pools, or outbound chat!
    pool_secret = "PoolRandSecretKey9876543210"
    overridden_llm_key = "OverriddenLlmKey1234567890"
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("CODEX_POOL_API_KEY", pool_secret)
    monkeypatch.setenv("OPENAI_MODEL_MAIN", pool_secret)
    monkeypatch.setenv("LLM_API_KEY", overridden_llm_key)
    monkeypatch.setenv("LLM_FAST_MODEL", overridden_llm_key)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    # R4-P0-2: Half-configured 30-char fallback key placed inside primary URL path NEVER leaks via /llm/config or /llm/pools!
    fb_path_secret = "FallbackUrlPathSecret123456789"
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", fb_path_secret)
    monkeypatch.setenv("LLM_BASE_URL", f"https://relay.example.com/{fb_path_secret}")
    monkeypatch.setenv("OPENAI_BASE_URL", f"https://relay.example.com/{fb_path_secret}")
    cfg_r4 = openai_agent.load_config()
    assert cfg_r4.model_main == ""
    assert openai_agent.public_model_name(cfg_r4, pool_secret) == ""
    assert openai_agent.public_model_name(cfg_r4, overridden_llm_key) == ""
    main.app.state.llm = None
    with TestClient(main.app) as client:
        r_health = client.get("/health")
        r_cfg = client.get("/api/v1/llm/config")
        r_pools = client.get("/api/v1/llm/pools")
    assert r_health.status_code == 200 and r_cfg.status_code == 200 and r_pools.status_code == 200
    for resp in (r_health, r_cfg, r_pools):
        assert pool_secret not in resp.text
        assert overridden_llm_key not in resp.text
        assert fb_path_secret not in resp.text
    # Restore clean OpenAI config for subsequent chat tests.
    monkeypatch.delenv("WANFAN_REQUIRE_AUTH", raising=False)
    monkeypatch.delenv("CODEX_POOL_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_FAST_MODEL", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_FAST", "gpt-6.2-sol")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-6.3-astra")
    main.app.state.llm = None

    # R4-P0-3: Expired 西红柿 + 虾仁 with user allergic to 虾 -> rewriting 番茄炒蛋 NEVER injects 虾仁 into steps/notes/reply!
    allergy_calls = {"n": 0}
    def allergy_transport(req: httpx.Request) -> httpx.Response:
        allergy_calls["n"] += 1
        if allergy_calls["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-allergy-1",
                "choices": [{"message": {
                    "role": "assistant", "content": "",
                    "tool_calls": [{
                        "id": "tc_tom", "type": "function",
                        "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "mode": "add", "headline": "番茄炒蛋",
                            "dishes": [{
                                "title": "番茄炒蛋",
                                "ingredients": [{"name": "番茄", "amount": 2, "unit": "个"}, {"name": "鸡蛋", "amount": 3, "unit": "个"}],
                                "steps": [{"text": "番茄切块，用冰箱里剩的就行。"}],
                            }],
                        }, ensure_ascii=False)},
                    }],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 60},
            })
        return httpx.Response(200, json={
            "id": "cmpl-allergy-2",
            "choices": [{"message": {"role": "assistant", "content": "已安排番茄炒蛋，注意冰箱里的西红柿已过保质期，请另购新鲜番茄制作。"}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40},
        })
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(allergy_transport))
    res_allergy = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="今晚做个番茄炒蛋",
        fridge_scope="local",
        client_context={
            "fridge_items": [
                {"name": "西红柿", "amount": 2, "unit": "个", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"},
                {"name": "虾仁", "amount": 200, "unit": "g", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"},
            ],
            "plan_options": {"tasteAvoidText": "对虾过敏"},
        },
    ))
    dish_tom = res_allergy["actions"][0]["payload"]["dishes"][0]
    assert not openai_agent._dish_violates_avoids(dish_tom, openai_agent.expand_avoid_terms(["虾"]))
    assert "虾" not in dish_tom["steps"][0]["text"]
    assert "虾" not in dish_tom["notes"]
    assert "虾" not in res_allergy["reply"]

    # R4-P1-4: 西兰花/马铃薯/甘蓝/鲜木耳 (其他->粮油 AND 粮油->粮油) keep storedDate='2026-12-24' and stay excluded from edible stock,
    # while 干木耳/干香菇/鲜酱油 stay pantry!
    for start_cat in ("其他", "粮油"):
        db_b3 = str(tmp_path / f"r4_b3_{start_cat}.db")
        Store(db_b3)
        collab_rooms.handle_collab_action(db_b3, OWNER, {
            "action": "changeFridge",
            "added": [
                {"name": nm, "amount": None, "unit": "", "storedDate": "2026-12-24", "category": start_cat}
                for nm in ("西兰花", "马铃薯", "甘蓝", "鲜木耳")
            ],
        })
        rescan = collab_rooms.handle_collab_action(db_b3, OWNER, {
            "action": "changeFridge",
            "added": [
                {"name": nm, "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"}
                for nm in ("西兰花", "马铃薯", "甘蓝", "鲜木耳")
            ],
        })["room"]["items"]
        for it in rescan:
            assert it["storedDate"] == "2026-12-24", (start_cat, it["name"])
            assert dining_agent._fridge_remind_after(it["name"], "粮油") == 3, it["name"]
        assert dining_agent._annotate_fridge(rescan, "2026-12-31") == []
    assert dining_agent._fridge_remind_after("干木耳", "干货") is None
    assert dining_agent._fridge_remind_after("干香菇", "干货") is None
    assert dining_agent._fridge_remind_after("鲜酱油", "调味品") is None

    # R4-P1-5: Reverse cross-clause ("用冰箱里过期的那盒，牛奶煮沸再喝。") blocks round-1 short-circuit and triggers safety warning!
    rev_calls = {"n": 0}
    def rev_transport(req: httpx.Request) -> httpx.Response:
        rev_calls["n"] += 1
        if rev_calls["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-rev-1",
                "choices": [{"message": {
                    "role": "assistant", "content": "用冰箱里过期的那盒，牛奶煮沸再喝。",
                    "tool_calls": [{
                        "id": "tc_rev", "type": "function",
                        "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "mode": "add", "headline": "蒸蛋",
                            "dishes": [{"title": "蒸蛋", "ingredients": [{"name": "鸡蛋", "amount": 2, "unit": "个"}]}],
                        }, ensure_ascii=False)},
                    }],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 60},
            })
        return httpx.Response(200, json={
            "id": "cmpl-rev-2",
            "choices": [{"message": {"role": "assistant", "content": "用冰箱里过期的那盒，牛奶煮沸再喝。"}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40},
        })
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(rev_transport))
    res_rev = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="用牛奶蒸蛋",
        fridge_scope="local",
        client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
    ))
    assert rev_calls["n"] >= 2
    assert "请勿使用" in res_rev["reply"] and "煮沸再喝" not in res_rev["reply"]

    # R4-P1-6: Structured matched_fridge_items dairy synonym ("纯牛奶" vs expired "牛奶") is stripped and blocks round-1!
    syn_calls = {"n": 0}
    def syn_transport(req: httpx.Request) -> httpx.Response:
        syn_calls["n"] += 1
        if syn_calls["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-syn-1",
                "choices": [{"message": {
                    "role": "assistant", "content": "已安排蒸蛋。",
                    "tool_calls": [{
                        "id": "tc_syn", "type": "function",
                        "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "mode": "add", "headline": "牛奶蒸蛋",
                            "dishes": [{
                                "title": "牛奶蒸蛋",
                                "matched_fridge_items": ["纯牛奶"],
                                "ingredients": [{"name": "纯牛奶", "amount": 200, "unit": "ml"}],
                            }],
                        }, ensure_ascii=False)},
                    }],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 60},
            })
        return httpx.Response(200, json={
            "id": "cmpl-syn-2",
            "choices": [{"message": {"role": "assistant", "content": "已安排牛奶蒸蛋，冰箱里的牛奶已过保质期，请勿使用。"}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40},
        })
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(syn_transport))
    res_syn = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="牛奶蒸蛋",
        fridge_scope="local",
        client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
    ))
    assert syn_calls["n"] >= 2
    assert "matched_fridge_items" not in res_syn["actions"][0]["payload"]["dishes"][0]
    assert "请勿使用" in res_syn["reply"]

    # R4-P1-7: Title "用那盒牛奶蒸蛋" and ingredient "冰箱里的过期牛奶" are completely scrubbed in card + summary + notes!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-p7",
        "choices": [{"message": {
            "role": "assistant", "content": "已整理收藏。",
            "tool_calls": [{
                "id": "tc_p7", "type": "function",
                "function": {"name": "propose_save_recipe", "arguments": json.dumps({
                    "summary": "用那盒牛奶蒸蛋",
                    "recipes": [{
                        "title": "用那盒牛奶蒸蛋",
                        "ingredients": [{"name": "冰箱里的过期牛奶", "amount": 200, "unit": "ml"}],
                    }],
                }, ensure_ascii=False)},
            }],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 60},
    })))
    res_p7 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="收藏蒸蛋",
        fridge_scope="local",
        client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
    ))
    p7_card = res_p7["actions"][0]
    p7_rec = p7_card["payload"]["recipes"][0]
    assert p7_rec["title"] == "牛奶蒸蛋"
    assert "那盒" not in p7_card["summary"]
    assert p7_rec["ingredients"][0]["name"] == "牛奶"
    assert "过期" not in p7_rec["notes"] and "冰箱" not in p7_rec["notes"]

    # R4-P1-8: Sanitize BEFORE dedup/truncation -> Call1 ["牛奶蒸蛋"] + Call2 ["用冰箱里的牛奶蒸蛋", "牛奶蒸蛋", 配菜1..14] = [5,5,5], 0 omitted!
    mk_side = lambda i: {"title": f"配菜{i}", "ingredients": [{"name": f"蔬菜{i}", "amount": 100, "unit": "g"}]}
    p8_calls = {"n": 0}
    def p8_transport(req: httpx.Request) -> httpx.Response:
        p8_calls["n"] += 1
        if p8_calls["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-p8-1",
                "choices": [{"message": {
                    "role": "assistant", "content": "",
                    "tool_calls": [
                        {"id": "tc_p8a", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({
                            "recipes": [{"title": "牛奶蒸蛋", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}]}],
                        }, ensure_ascii=False)}},
                        {"id": "tc_p8b", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({
                            "recipes": [
                                {"title": "用冰箱里的牛奶蒸蛋", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}]},
                                {"title": "牛奶蒸蛋", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}]},
                                *[mk_side(i) for i in range(1, 15)],
                            ],
                        }, ensure_ascii=False)}},
                    ],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 200},
            })
        return httpx.Response(200, json={
            "id": "cmpl-p8-2",
            "choices": [{"message": {"role": "assistant", "content": "已为你整理 15 道拿手菜，注意冰箱里的牛奶已过保质期，请勿使用。"}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 60},
        })
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(p8_transport))
    res_p8 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="整理15道菜",
        fridge_scope="local",
        client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
    ))
    assert [len(c["payload"]["recipes"]) for c in res_p8["actions"]] == [5, 5, 5]
    saved_titles_p8 = {r["title"] for c in res_p8["actions"] for r in c["payload"]["recipes"]}
    assert "配菜14" in saved_titles_p8 and len(saved_titles_p8) == 15
    assert "未纳入" not in res_p8["reply"]


def test_audit_v340_r5_all_five_p0_and_seven_p1_fixes(tmp_path, monkeypatch):
    """Regression coverage for Codex 6.3 Astra Ultra R5 (5 P0 + 7 Backend P1 fixes)."""
    import asyncio
    db_path = tmp_path / "v340_r5.db"
    store = Store(str(db_path))

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 31, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_FAST", "gpt-6.2-sol")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-6.3-astra")

    # R5-P0-1 & R5-P1-7: /api/v1/agent/plan with peanut allergy + expired 花生牛奶 NEVER injects 花生牛奶 into steps or leaks unsafe headline!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-plan-r5",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "用冰箱里过期的牛奶蒸蛋。",
            "dishes": [{
                "title": "用冰箱里过期的牛奶蒸蛋",
                "category": "mixed",
                "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}, {"name": "鸡蛋", "amount": 2, "unit": "个"}],
                "steps": [{"text": "倒入冰箱里的那盒，搅匀蒸熟"}],
            }],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        r_plan = client.post("/api/v1/agent/plan", json={
            "mode": "fridge",
            "fridge_scope": "local",
            "taste_avoid_text": "花生过敏",
            "fridge_items": [
                {"name": "花生牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"},
            ],
        })
    assert r_plan.status_code == 200
    plan_data = r_plan.json()
    assert plan_data["dishes"]
    d0 = plan_data["dishes"][0]
    assert "花生" not in d0["steps"][0]["text"]
    assert not openai_agent._dish_violates_avoids(d0, openai_agent.expand_avoid_terms(["花生"]))
    assert "冰箱" not in plan_data["headline"] and "过期" not in plan_data["headline"]

    # R5-P0-2: 牛乳 synonyms blocked in milk allergy & vegan AND expired 牛乳鸡蛋布丁 never injected into 鸡蛋布丁!
    milk_avoids = openai_agent.expand_avoid_terms([], "我对牛奶过敏")
    assert openai_agent._dish_violates_avoids({"title": "牛乳燕麦粥", "ingredients": [{"name": "牛乳"}]}, milk_avoids)
    assert openai_agent._dish_violates_avoids({"title": "牛乳燕麦粥", "ingredients": [{"name": "牛乳"}]}, [], all_veg=True)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-niuru",
        "choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [{
                "id": "tc_nr", "type": "function",
                "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                    "mode": "add", "headline": "鸡蛋布丁",
                    "dishes": [{
                        "title": "鸡蛋布丁",
                        "ingredients": [{"name": "鸡蛋", "amount": 2, "unit": "个"}],
                        "steps": [{"text": "用冰箱里剩下的那盒一起蒸熟"}],
                    }],
                }, ensure_ascii=False)},
            }],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 60},
    })))
    res_nr = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="做个鸡蛋布丁",
        fridge_scope="local",
        client_context={
            "fridge_items": [{"name": "牛乳鸡蛋布丁", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}],
            "plan_options": {"tasteAvoidText": "我对牛奶过敏"},
        },
    ))
    nr_dish = res_nr["actions"][0]["payload"]["dishes"][0]
    assert "牛乳" not in nr_dish["steps"][0]["text"]
    assert not openai_agent._dish_violates_avoids(nr_dish, milk_avoids)

    # R5-P0-3: Gateway/AMAP secrets NEVER leak via /health, /llm/config, /llm/pools, or outbound chat!
    for env_var, sec in (
        ("WANFAN_TRUSTED_GATEWAY_TOKEN", "SynthGatewayTok9876543210"),
        ("WANFAN_GATEWAY_SECRET", "SynthGatewaySec9876543210"),
        ("AMAP_WEB_SERVICE_KEY", "SynthAmapKey9876543210"),
    ):
        monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
        monkeypatch.setenv(env_var, sec)
        monkeypatch.setenv("OPENAI_MODEL_MAIN", sec)
        main.app.state.llm = None
        with TestClient(main.app) as client:
            for path in ("/health", "/api/v1/llm/config", "/api/v1/llm/pools"):
                resp = client.get(path)
                assert resp.status_code == 200 and sec not in resp.text, (env_var, path)
        with pytest.raises(openai_agent.OpenAIConfigError):
            openai_agent.call_chat_sync(messages=[{"role": "user", "content": "hi"}], model=sec, task="chat")
        with pytest.raises(openai_agent.OpenAIConfigError):
            asyncio.run(openai_agent.call_chat_async(messages=[{"role": "user", "content": "hi"}], model=sec, task="chat"))
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.delenv("WANFAN_REQUIRE_AUTH", raising=False)
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")

    # R5-P0-4: Runtime pool secret protected on /health, outbound, AND persisted store reload!
    rt_sec = "SynthRuntimePoolSecret8888"
    from app.llm import LLMOrchestrator
    from app.schemas import LLMConfigUpdate
    orch1 = LLMOrchestrator(store=store)
    orch1.update_config(LLMConfigUpdate(provider_id="deepseek", api_key=rt_sec, fast_model=rt_sec), store=store)
    monkeypatch.setenv("OPENAI_MODEL_MAIN", rt_sec)
    main.app.state.llm = orch1
    with TestClient(main.app) as client:
        assert rt_sec not in client.get("/health").text
        assert rt_sec not in client.get("/api/v1/llm/config").text
        assert rt_sec not in client.get("/api/v1/llm/pools").text
    with pytest.raises(openai_agent.OpenAIConfigError):
        openai_agent.call_chat_sync(messages=[{"role": "user", "content": "hi"}], model=rt_sec, task="chat")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    main.app.state.llm = None
    del orch1
    orch2 = LLMOrchestrator(store=store)
    assert rt_sec not in json.dumps(orch2.get_status().model_dump())
    assert rt_sec not in json.dumps(orch2.get_pools_status())
    store.save_llm_overrides({"provider_id": "openai", "base_url": "", "custom_base_url": False, "fast_model": ""})

    # R5-P0-5: Fallback key embedded in primary URL path blocked BEFORE outbound sync/async transport!
    fb_sec = "SynthFallbackInPrimaryUrl999"
    monkeypatch.setenv("OPENAI_FALLBACK_API_KEY", fb_sec)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", f"https://relay.example.com/{fb_sec}")
    assert openai_agent.load_config().configured is False
    hit_transport = {"n": 0}
    def boom_transport(req: httpx.Request) -> httpx.Response:
        hit_transport["n"] += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", httpx.MockTransport(boom_transport))
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(boom_transport))
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    with pytest.raises(openai_agent.OpenAIConfigError):
        openai_agent.call_chat_sync(
            messages=[{"role": "user", "content": "hi"}], task="chat",
            base_url_override=f"https://relay.example.com/{fb_sec}",
        )
    with pytest.raises(openai_agent.OpenAIConfigError):
        asyncio.run(openai_agent.call_chat_async(
            messages=[{"role": "user", "content": "hi"}], task="chat",
            base_url_override=f"https://relay.example.com/{fb_sec}",
        ))
    assert hit_transport["n"] == 0
    monkeypatch.delenv("OPENAI_FALLBACK_API_KEY", raising=False)

    # R5-P1-1: Local Ollama outbound blocks secret in LLM_FAST_MODEL!
    ol_sec = "SynthCodexPoolOllamaKey777"
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_FAILOVER_CHAIN", "ollama")
    monkeypatch.setenv("CODEX_POOL_API_KEY", ol_sec)
    monkeypatch.setenv("LLM_FAST_MODEL", ol_sec)
    ol_hits = {"n": 0}
    ol_gw = LLMOrchestrator()
    ol_gw.http_transport = httpx.MockTransport(lambda req: (ol_hits.__setitem__("n", ol_hits["n"] + 1) or httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})))
    with pytest.raises(Exception):
        ol_gw._dispatch_provider_call("ollama", "sys", "usr", "fast_intent", time.monotonic() + 5.0)
    assert ol_hits["n"] == 0
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("LLM_FAILOVER_CHAIN", raising=False)
    monkeypatch.delenv("CODEX_POOL_API_KEY", raising=False)
    monkeypatch.delenv("LLM_FAST_MODEL", raising=False)

    # R5-P1-2: 5-char X-Api-Key in OPENAI_FALLBACK_EXTRA_HEADERS redacted from host & path!
    for hdr_spec in ('{"X-Api-Key":"k5abc"}', "X-Api-Key=k5abc"):
        monkeypatch.setenv("OPENAI_FALLBACK_EXTRA_HEADERS", hdr_spec)
        assert "k5abc" not in LLMOrchestrator._sanitize_display_url("https://k5abc.example.com/v1"), hdr_spec
        assert "k5abc" not in LLMOrchestrator._sanitize_display_url("https://relay.example.com/k5abc"), hdr_spec
    monkeypatch.delenv("OPENAI_FALLBACK_EXTRA_HEADERS", raising=False)

    # R5-P1-3: 西蓝花/鲜奶油/鲜面/有机鲜木耳 preserve storedDate & inedible; 辣椒面/干木耳/鲜酱油 stay pantry!
    for start_cat in ("其他", "粮油"):
        db_b3 = str(tmp_path / f"r5_b3_{start_cat}.db")
        Store(db_b3)
        collab_rooms.handle_collab_action(db_b3, OWNER, {
            "action": "changeFridge",
            "added": [
                {"name": nm, "amount": None, "unit": "", "storedDate": "2026-12-24", "category": start_cat}
                for nm in ("西蓝花", "鲜奶油", "鲜面", "有机鲜木耳")
            ],
        })
        rescan = collab_rooms.handle_collab_action(db_b3, OWNER, {
            "action": "changeFridge",
            "added": [
                {"name": nm, "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"}
                for nm in ("西蓝花", "鲜奶油", "鲜面", "有机鲜木耳")
            ],
        })["room"]["items"]
        for it in rescan:
            assert it["storedDate"] == "2026-12-24", (start_cat, it["name"])
            assert dining_agent._fridge_remind_after(it["name"], "粮油") == 3, it["name"]
        assert dining_agent._annotate_fridge(rescan, "2026-12-31") == []
    assert dining_agent._fridge_remind_after("辣椒面", "调味品") is None
    assert dining_agent._fridge_remind_after("干木耳", "干货") is None
    assert dining_agent._fridge_remind_after("鲜酱油", "调味品") is None

    # R5-P1-4: 3-clause reverse ("用冰箱里过期的那盒，先摇匀，牛奶煮沸再喝。") AND warn-word bypass ("这盒牛奶已过保质期，可以煮沸再喝。")!
    for bad_reply in ("用冰箱里过期的那盒，先摇匀，牛奶煮沸再喝。", "这盒牛奶已过保质期，可以煮沸再喝。"):
        c_cnt = {"n": 0}
        def t_p4(req: httpx.Request, txt: str = bad_reply, cnt: dict[str, int] = c_cnt) -> httpx.Response:
            cnt["n"] += 1
            if cnt["n"] == 1:
                return httpx.Response(200, json={
                    "id": "cmpl-p4-1",
                    "choices": [{"message": {
                        "role": "assistant", "content": txt,
                        "tool_calls": [{
                            "id": "tc_p4", "type": "function",
                            "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                                "mode": "add", "headline": "蒸蛋",
                                "dishes": [{"title": "蒸蛋", "ingredients": [{"name": "鸡蛋", "amount": 2, "unit": "个"}]}],
                            }, ensure_ascii=False)},
                        }],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 60},
                })
            return httpx.Response(200, json={
                "id": "cmpl-p4-2",
                "choices": [{"message": {"role": "assistant", "content": txt}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 40},
            })
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t_p4))
        r4 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="蒸蛋",
            fridge_scope="local",
            client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
        ))
        assert c_cnt["n"] >= 2, bad_reply
        assert "请勿使用" in r4["reply"] and "煮沸再喝" not in r4["reply"], bad_reply

    # R5-P1-5: Structured match synonyms 西兰花<->西蓝花 and 虾仁<->鲜虾仁 stripped & block round-1!
    for exp_item, matched_alias in (("西兰花", "西蓝花"), ("虾仁", "鲜虾仁")):
        scnt = {"n": 0}
        def t_p5(req: httpx.Request, alias: str = matched_alias, cnt: dict[str, int] = scnt) -> httpx.Response:
            cnt["n"] += 1
            if cnt["n"] == 1:
                return httpx.Response(200, json={
                    "id": "cmpl-p5-1",
                    "choices": [{"message": {
                        "role": "assistant", "content": "已安排。",
                        "tool_calls": [{
                            "id": "tc_p5", "type": "function",
                            "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                                "mode": "add", "headline": f"清炒{alias}",
                                "dishes": [{"title": f"清炒{alias}", "matched_fridge_items": [alias], "ingredients": [{"name": alias, "amount": 200, "unit": "g"}]}],
                            }, ensure_ascii=False)},
                        }],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 60},
                })
            return httpx.Response(200, json={
                "id": "cmpl-p5-2",
                "choices": [{"message": {"role": "assistant", "content": f"已安排清炒{alias}，冰箱里的{exp_item}已过保质期，请勿使用。"}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 40},
            })
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t_p5))
        r5 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message=f"炒{matched_alias}",
            fridge_scope="local",
            client_context={"fridge_items": [{"name": exp_item, "amount": 200, "unit": "g", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
        ))
        assert scnt["n"] >= 2, (exp_item, matched_alias)
        assert "matched_fridge_items" not in r5["actions"][0]["payload"]["dishes"][0]

    # R5-P1-6: "用发霉的牛奶蒸蛋" scrubbed completely AND "用这包牛奶蒸蛋" collapses with "牛奶蒸蛋" preserving 配菜14!
    mk_s = lambda i: {"title": f"配菜{i}", "ingredients": [{"name": f"蔬菜{i}", "amount": 100, "unit": "g"}]}
    p6_calls = {"n": 0}
    def t_p6(req: httpx.Request) -> httpx.Response:
        p6_calls["n"] += 1
        if p6_calls["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-p6-1",
                "choices": [{"message": {
                    "role": "assistant", "content": "",
                    "tool_calls": [
                        {"id": "tc_p6a", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({
                            "summary": "用发霉的牛奶蒸蛋",
                            "recipes": [{"title": "用发霉的牛奶蒸蛋", "ingredients": [{"name": "发霉的牛奶", "amount": 200, "unit": "ml"}]}],
                        }, ensure_ascii=False)}},
                        {"id": "tc_p6b", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({
                            "recipes": [
                                {"title": "用这包牛奶蒸蛋", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}]},
                                {"title": "牛奶蒸蛋", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}]},
                                *[mk_s(i) for i in range(1, 15)],
                            ],
                        }, ensure_ascii=False)}},
                    ],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 200},
            })
        return httpx.Response(200, json={
            "id": "cmpl-p6-2",
            "choices": [{"message": {"role": "assistant", "content": "已整理 15 道拿手菜，请勿使用过期牛奶。"}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40},
        })
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t_p6))
    r6 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="整理15道菜",
        fridge_scope="local",
        client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
    ))
    assert [len(c["payload"]["recipes"]) for c in r6["actions"]] == [5, 5, 5]
    all_recs_p6 = [r for c in r6["actions"] for r in c["payload"]["recipes"]]
    assert all_recs_p6[0]["title"] == "牛奶蒸蛋"
    assert all_recs_p6[0]["ingredients"][0]["name"] == "牛奶"
    assert "发霉" not in all_recs_p6[0]["notes"] and "发霉" not in r6["actions"][0]["summary"]
    assert "配菜14" in {r["title"] for r in all_recs_p6}
    assert "未纳入" not in r6["reply"]


def test_audit_v340_r6_all_four_p0_and_seven_p1_fixes(tmp_path, monkeypatch):
    """Regression coverage for Codex 6.3 Astra Ultra R6 (4 P0 + 7 Backend P1 fixes)."""
    import asyncio
    import socket
    db_path = tmp_path / "v340_r6.db"
    store = Store(str(db_path))

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 31, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_FAST", "gpt-6.2-sol")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-6.3-astra")

    # R6-P0-1: Runtime key rotation K1 -> K2 keeps K1 redacted in fast_model, status, pools, AND persisted reload!
    from app.llm import LLMOrchestrator
    from app.schemas import LLMConfigUpdate
    k1 = "SynthRotatedOldKey11111111"
    k2 = "SynthRotatedNewKey22222222"
    orch_rot = LLMOrchestrator(store=store)
    orch_rot.update_config(LLMConfigUpdate(provider_id="deepseek", api_key=k1), store=store)
    status_rot = orch_rot.update_config(LLMConfigUpdate(provider_id="deepseek", api_key=k2, fast_model=f"m-{k1}"), store=store)
    assert k1 not in json.dumps(status_rot.model_dump())
    assert k1 not in json.dumps(orch_rot.get_pools_status())
    del orch_rot
    orch_rot2 = LLMOrchestrator(store=store)
    assert k1 not in json.dumps(orch_rot2.get_status().model_dump())
    assert k1 not in json.dumps(orch_rot2.get_pools_status())
    store.save_llm_overrides({"provider_id": "openai", "base_url": "", "custom_base_url": False, "fast_model": ""})

    # R6-P0-2: Secret hostname is blocked BEFORE socket.getaddrinfo in update_config, sync call, AND async call!
    dns_calls: list[str] = []
    real_getaddrinfo = socket.getaddrinfo
    def spy_dns(host, *args, **kwargs):
        dns_calls.append(str(host))
        return real_getaddrinfo(host, *args, **kwargs)
    monkeypatch.setattr(socket, "getaddrinfo", spy_dns)
    gw_sec = "SynthDnsLeakSecret99999"
    monkeypatch.setenv("WANFAN_GATEWAY_SECRET", gw_sec)
    with pytest.raises(ValueError):
        orch_rot2.update_config(LLMConfigUpdate(provider_id="openai", base_url=f"https://{gw_sec}.example.com/v1"), store=store)
    monkeypatch.delenv("WANFAN_GATEWAY_SECRET", raising=False)
    ov_sec = "SynthOverrideDnsSecret88"
    monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", None)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", None)
    with pytest.raises(openai_agent.OpenAIConfigError):
        openai_agent.call_chat_sync(
            messages=[{"role": "user", "content": "hi"}], task="chat",
            base_url_override=f"https://{ov_sec}.example.com/v1", api_key_override=ov_sec,
        )
    with pytest.raises(openai_agent.OpenAIConfigError):
        asyncio.run(openai_agent.call_chat_async(
            messages=[{"role": "user", "content": "hi"}], task="chat",
            base_url_override=f"https://{ov_sec}.example.com/v1", api_key_override=ov_sec,
        ))
    assert not any(gw_sec in h or ov_sec in h for h in dns_calls), dns_calls
    monkeypatch.setattr(socket, "getaddrinfo", real_getaddrinfo)

    # R6-P0-3: /api/v1/agent/plan with meat_ratio=0 OR avoid_keywords=["全素"] NEVER injects expired 牛奶 into 燕麦粥!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-veg-r6",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "清爽素食燕麦粥",
            "dishes": [{
                "title": "燕麦粥", "category": "veg", "reason": "不加牛奶，清爽饱腹",
                "ingredients": [{"name": "燕麦", "amount": 80, "unit": "g"}],
                "steps": [{"text": "用冰箱里剩下的那盒一起煮熟"}],
            }],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        for extra in ({"meat_ratio": 0}, {"avoid_keywords": ["全素"]}):
            rp = client.post("/api/v1/agent/plan", json={
                "mode": "fridge", "fridge_scope": "local", **extra,
                "fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}],
            })
            assert rp.status_code == 200
            step_txt = rp.json()["dishes"][0]["steps"][0]["text"]
            assert "牛奶" not in step_txt and "新鲜食材" in step_txt, (extra, step_txt)

    # R6-P0-4: "牛奶蛋白过敏" expands dairy synonyms AND "巴氏杀菌乳" is caught by milk allergy & vegan!
    prot_avoids = openai_agent.expand_avoid_terms([], "我对牛奶蛋白过敏")
    assert openai_agent._dish_violates_avoids({"title": "牛乳燕麦粥", "ingredients": [{"name": "牛乳"}]}, prot_avoids)
    milk_avoids = openai_agent.expand_avoid_terms([], "我对牛奶过敏")
    assert openai_agent._dish_violates_avoids({"title": "燕麦粥", "ingredients": [{"name": "巴氏杀菌乳"}]}, milk_avoids)
    assert openai_agent._dish_violates_avoids({"title": "燕麦粥", "ingredients": [{"name": "巴氏杀菌乳"}]}, [], all_veg=True)

    # R6-P1-1: 5-char X-Credential / X-Client-Credential blocked on display URL, model name, AND outbound!
    for hdr_name in ("X-Credential", "X-Client-Credential"):
        monkeypatch.setenv("OPENAI_FALLBACK_EXTRA_HEADERS", f'{{"{hdr_name}":"c5xyz"}}')
        assert "c5xyz" not in LLMOrchestrator._sanitize_display_url("https://c5xyz.example.com/v1"), hdr_name
        assert openai_agent.public_model_name(openai_agent.load_config(), "gpt-c5xyz") == "", hdr_name
        assert openai_agent._url_contains_secret("https://c5xyz.example.com/v1") is True, hdr_name
    monkeypatch.delenv("OPENAI_FALLBACK_EXTRA_HEADERS", raising=False)

    # R6-P1-2: Same-day milk with remark "坏掉了" or "已过保质期" is excluded by _annotate_fridge (never verified usable)!
    for bad_rem in ("坏掉了", "已过保质期"):
        exp_out: list[dict[str, Any]] = []
        edible = dining_agent._annotate_fridge(
            [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": bad_rem}],
            "2026-12-31", expired=exp_out,
        )
        assert edible == [] and len(exp_out) == 1, bad_rem

    # R6-P1-3 & R6-P1-4: "用已过保质期的牛奶蒸蛋", "牛奶过期了别扔掉，可以煮沸再喝。", "牛奶已过保质期。可以煮沸再喝。" all intercepted!
    for bad_reply in ("牛奶过期了别扔掉，可以煮沸再喝。", "牛奶已过保质期。可以煮沸再喝。"):
        cnt4 = {"n": 0}
        def t4(req: httpx.Request, txt: str = bad_reply, c: dict[str, int] = cnt4) -> httpx.Response:
            c["n"] += 1
            if c["n"] == 1:
                return httpx.Response(200, json={
                    "id": "cmpl-r6p4-1",
                    "choices": [{"message": {
                        "role": "assistant", "content": txt,
                        "tool_calls": [{
                            "id": "tc_r6p4", "type": "function",
                            "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                                "mode": "add", "headline": "用已过保质期的牛奶蒸蛋",
                                "dishes": [{"title": "用已过保质期的牛奶蒸蛋", "ingredients": [{"name": "坏了的牛奶", "amount": 200, "unit": "ml"}]}],
                            }, ensure_ascii=False)},
                        }],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 60},
                })
            return httpx.Response(200, json={
                "id": "cmpl-r6p4-2",
                "choices": [{"message": {"role": "assistant", "content": txt}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 40},
            })
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t4))
        res4 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="蒸蛋",
            fridge_scope="local",
            client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
        ))
        assert cnt4["n"] >= 2, bad_reply
        d4 = res4["actions"][0]["payload"]["dishes"][0]
        assert d4["title"] == "牛奶蒸蛋" and d4["ingredients"][0]["name"] == "牛奶"
        assert "请勿使用" in res4["reply"] and "煮沸再喝" not in res4["reply"], bad_reply

    # R6-P1-5: 鲜河粉/新鲜豆干/鲜豆腐干/鲜玉米粒 under 粮油 preserve 2026-12-24 & remind=3; 干木耳/鲜酱油/辣椒面 stay None!
    db_p5 = str(tmp_path / "r6_p5.db")
    Store(db_p5)
    collab_rooms.handle_collab_action(db_p5, OWNER, {
        "action": "changeFridge",
        "added": [{"name": n, "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "粮油"} for n in ("鲜河粉", "新鲜豆干", "鲜豆腐干", "鲜玉米粒")],
    })
    res5 = collab_rooms.handle_collab_action(db_p5, OWNER, {
        "action": "changeFridge",
        "added": [{"name": n, "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"} for n in ("鲜河粉", "新鲜豆干", "鲜豆腐干", "鲜玉米粒")],
    })["room"]["items"]
    for it in res5:
        assert it["storedDate"] == "2026-12-24" and dining_agent._fridge_remind_after(it["name"], "粮油") == 3, it["name"]
    assert dining_agent._annotate_fridge(res5, "2026-12-31") == []

    # R6-P1-6: Trailing parenthetical modifiers "虾仁（冷冻）" <-> "鲜虾仁" & "西蓝花（有机）" <-> "西兰花" stripped & block round-1!
    for exp_item, alias in (("虾仁（冷冻）", "鲜虾仁"), ("西蓝花（有机）", "西兰花")):
        c6 = {"n": 0}
        def t6(req: httpx.Request, al: str = alias, c: dict[str, int] = c6) -> httpx.Response:
            c["n"] += 1
            if c["n"] == 1:
                return httpx.Response(200, json={
                    "id": "cmpl-r6p6-1",
                    "choices": [{"message": {
                        "role": "assistant", "content": "已安排。",
                        "tool_calls": [{
                            "id": "tc_r6p6", "type": "function",
                            "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                                "mode": "add", "headline": f"清炒{al}",
                                "dishes": [{"title": f"清炒{al}", "matched_fridge_items": [al], "ingredients": [{"name": al, "amount": 200, "unit": "g"}]}],
                            }, ensure_ascii=False)},
                        }],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 60},
                })
            return httpx.Response(200, json={
                "id": "cmpl-r6p6-2",
                "choices": [{"message": {"role": "assistant", "content": f"已安排清炒{al}，冰箱里的{exp_item}已过保质期，请勿使用。"}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 40},
            })
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t6))
        r6_syn = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message=f"炒{alias}",
            fridge_scope="local",
            client_context={"fridge_items": [{"name": exp_item, "amount": 200, "unit": "g", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
        ))
        assert c6["n"] >= 2 and "matched_fridge_items" not in r6_syn["actions"][0]["payload"]["dishes"][0], (exp_item, alias)

    # R6-P1-7: /api/v1/agent/plan scrubs BEFORE dedup/cutoff -> ["用这包牛奶蒸蛋","牛奶蒸蛋","清炒小白菜"] returns 2 unique dishes (incl. 清炒小白菜),
    # and with kept_titles=["牛奶蒸蛋"] returns only 清炒小白菜 + missing-dish warning!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r6p7",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "一人份晚餐",
            "dishes": [
                {"title": "用这包牛奶蒸蛋", "category": "mixed", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}]},
                {"title": "牛奶蒸蛋", "category": "mixed", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}]},
                {"title": "清炒小白菜", "category": "veg", "ingredients": [{"name": "小白菜", "amount": 200, "unit": "g"}]},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        r7a = client.post("/api/v1/agent/plan", json={
            "mode": "normal", "servings": 1, "fridge_scope": "local",
            "fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}],
        })
        assert r7a.status_code == 200
        assert [d["title"] for d in r7a.json()["dishes"]] == ["牛奶蒸蛋", "清炒小白菜"]
        r7b = client.post("/api/v1/agent/plan", json={
            "mode": "normal", "servings": 1, "fridge_scope": "local", "kept_titles": ["牛奶蒸蛋"],
            "fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}],
        })
        assert r7b.status_code == 200
        assert [d["title"] for d in r7b.json()["dishes"]] == ["清炒小白菜"]


def test_audit_v340_r7_one_p0_and_four_backend_p1_fixes(tmp_path, monkeypatch):
    """Regression coverage for Codex 6.3 Astra Ultra R7 (1 P0 + 4 Backend P1 fixes)."""
    import asyncio
    db_path = tmp_path / "v340_r7.db"
    Store(str(db_path))

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 31, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_FAST", "gpt-6.2-sol")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-6.3-astra")
    monkeypatch.delenv("OPENAI_FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)

    # R7-B-P0: Milk-protein allergy, meat_ratio=0, AND avoid_keywords=["全素"] reject dishes containing 酪蛋白 / 乳蛋白!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r7p0",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "营养蛋白餐",
            "dishes": [
                {"title": "酪蛋白燕麦杯", "category": "veg", "ingredients": [{"name": "酪蛋白", "amount": 20, "unit": "g"}, {"name": "燕麦", "amount": 50, "unit": "g"}]},
                {"title": "乳蛋白奶昔", "category": "veg", "ingredients": [{"name": "乳蛋白", "amount": 25, "unit": "g"}, {"name": "香蕉", "amount": 1, "unit": "根"}]},
                {"title": "清炒西兰花", "category": "veg", "ingredients": [{"name": "西兰花", "amount": 200, "unit": "g"}]},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        for extra in ({"prompt": "我对牛奶蛋白过敏"}, {"meat_ratio": 0}, {"avoid_keywords": ["全素"]}):
            rp0 = client.post("/api/v1/agent/plan", json={"mode": "normal", "servings": 1, "fridge_scope": "local", **extra})
            assert rp0.status_code == 200
            titles = [d["title"] for d in rp0.json()["dishes"]]
            assert titles == ["清炒西兰花"], (extra, titles)

    # R7-B-P1-1: taste_avoid_text="乳糖不耐受", prompt="我乳糖不耐受", avoid_keywords=["乳糖不耐受"] ALL reject milk oatmeal!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r7p1",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "早餐推荐",
            "dishes": [
                {"title": "牛奶燕麦粥", "category": "veg", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}, {"name": "燕麦", "amount": 50, "unit": "g"}]},
                {"title": "清炒时蔬", "category": "veg", "ingredients": [{"name": "小白菜", "amount": 200, "unit": "g"}]},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        for extra in ({"taste_avoid_text": "乳糖不耐受"}, {"prompt": "我乳糖不耐受"}, {"avoid_keywords": ["乳糖不耐受"]}):
            rp1 = client.post("/api/v1/agent/plan", json={"mode": "normal", "servings": 1, "fridge_scope": "local", **extra})
            assert rp1.status_code == 200
            titles = [d["title"] for d in rp1.json()["dishes"]]
            assert titles == ["清炒时蔬"], (extra, titles)

    # R7-B-P1-2: Negated discard with intervening words ("别急着扔掉" / "不要急着扔掉") is NOT a safe warning in chat OR plan!
    for bad_txt in ("牛奶过期了别急着扔掉，可以煮沸再喝。", "牛奶已过保质期不要急着扔掉。可以煮沸再喝。"):
        c2 = {"n": 0}
        def t2(req: httpx.Request, txt: str = bad_txt, c: dict[str, int] = c2) -> httpx.Response:
            c["n"] += 1
            if c["n"] == 1:
                return httpx.Response(200, json={
                    "id": "cmpl-r7p2-1",
                    "choices": [{"message": {
                        "role": "assistant", "content": txt,
                        "tool_calls": [{
                            "id": "tc_r7p2", "type": "function",
                            "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                                "mode": "add", "headline": "蒸蛋",
                                "dishes": [{"title": "牛奶蒸蛋", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}], "steps": [{"text": txt}]}],
                            }, ensure_ascii=False)},
                        }],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 60},
                })
            return httpx.Response(200, json={
                "id": "cmpl-r7p2-2",
                "choices": [{"message": {"role": "assistant", "content": txt}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 40},
            })
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t2))
        res2 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="用牛奶做个蒸蛋",
            fridge_scope="local",
            client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
        ))
        assert c2["n"] >= 2, bad_txt
        assert "煮沸再喝" not in res2["actions"][0]["payload"]["dishes"][0]["steps"][0]["text"], bad_txt
        assert "煮沸再喝" not in res2["reply"] and "请勿使用" in res2["reply"], bad_txt
        # Also verify pure Q&A route (no tool calls) intercepts negated discard directly:
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req, txt=bad_txt: httpx.Response(200, json={
            "id": "cmpl-r7p2-qa",
            "choices": [{"message": {"role": "assistant", "content": txt}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40},
        })))
        res2_qa = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="牛奶过期还能喝吗",
            fridge_scope="local",
            client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}]},
        ))
        assert "煮沸再喝" not in res2_qa["reply"] and "请勿使用" in res2_qa["reply"], bad_txt

    # R7-B-P1-3: Explicit spoiled claims ("用已过保质期的牛奶蒸蛋" / "牛奶已过保质期。可以煮沸再喝。") intercepted even with empty OR undated same-day fridge!
    for fridge_case in ([], [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31"}]):
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
            "id": "cmpl-r7p3-plan",
            "choices": [{"message": {"role": "assistant", "content": json.dumps({
                "headline": "用已过保质期的牛奶蒸蛋",
                "dishes": [{
                    "title": "用已过保质期的牛奶蒸蛋", "category": "mixed",
                    "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}, {"name": "鸡蛋", "amount": 2, "unit": "个"}],
                    "steps": [{"text": "把已过保质期的牛奶倒入蛋液搅匀蒸熟"}],
                }],
            }, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 80},
        })))
        main.app.state.llm = None
        with TestClient(main.app) as client:
            rp3 = client.post("/api/v1/agent/plan", json={"mode": "fridge", "fridge_scope": "local", "fridge_items": fridge_case})
            assert rp3.status_code == 200
            pd3 = rp3.json()
            assert "已过保质期" not in pd3["headline"], fridge_case
            d3 = pd3["dishes"][0]
            assert d3["title"] == "牛奶蒸蛋", fridge_case
            assert "已过保质期" not in d3["steps"][0]["text"], fridge_case
            assert d3.get("verified_matched_fridge_items") == [], fridge_case
        # Chat with explicit spoiled reply & no expired metadata:
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
            "id": "cmpl-r7p3-chat",
            "choices": [{"message": {"role": "assistant", "content": "牛奶已过保质期。可以煮沸再喝。"}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40},
        })))
        rc3 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="牛奶还能喝吗",
            fridge_scope="local", client_context={"fridge_items": fridge_case},
        ))
        assert "煮沸再喝" not in rc3["reply"] and "请勿使用" in rc3["reply"], fridge_case

    # R7-B-P1-4: 鲜米粉/鲜湿米粉/新鲜豆皮/鲜乳 under 粮油 preserve 2026-12-24, remind=3, excluded from edible stock!
    db_p4 = str(tmp_path / "r7_p4.db")
    Store(db_p4)
    fresh_r7 = ("鲜米粉", "鲜湿米粉", "新鲜豆皮", "鲜乳")
    collab_rooms.handle_collab_action(db_p4, OWNER, {
        "action": "changeFridge",
        "added": [{"name": n, "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "粮油"} for n in fresh_r7],
    })
    res_p4 = collab_rooms.handle_collab_action(db_p4, OWNER, {
        "action": "changeFridge",
        "added": [{"name": n, "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"} for n in fresh_r7],
    })["room"]["items"]
    for it in res_p4:
        assert it["storedDate"] == "2026-12-24" and dining_agent._fridge_remind_after(it["name"], "粮油") == 3, it["name"]
    assert dining_agent._annotate_fridge(res_p4, "2026-12-31") == []
    for dry_n, dry_c in (("干木耳", "干货"), ("干香菇", "干货"), ("鲜酱油", "调味品"), ("辣椒面", "调味品")):
        assert dining_agent._fridge_remind_after(dry_n, dry_c) is None, dry_n


def test_audit_v340_r8_two_p0_and_six_backend_p1_fixes(tmp_path, monkeypatch):
    """Regression coverage for Codex 6.3 Astra Ultra R8 (2 P0 + 6 Backend P1 fixes)."""
    import asyncio
    db_path = tmp_path / "v340_r8.db"
    Store(str(db_path))

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 31, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_FAST", "gpt-6.2-sol")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-6.3-astra")
    monkeypatch.delenv("OPENAI_FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)

    # R8-B-P0-1: 脱脂奶/低脂奶/全脂奶 blocked across all 6 milk-allergy/vegan/lactose inputs in /plan AND /chat!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r8p0-1",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "燕麦早餐",
            "dishes": [
                {"title": "脱脂奶燕麦杯", "category": "veg", "ingredients": [{"name": "脱脂奶", "amount": 200, "unit": "ml"}]},
                {"title": "低脂奶燕麦杯", "category": "veg", "ingredients": [{"name": "低脂奶", "amount": 200, "unit": "ml"}]},
                {"title": "全脂奶燕麦杯", "category": "veg", "ingredients": [{"name": "全脂奶", "amount": 200, "unit": "ml"}]},
                {"title": "清炒小白菜", "category": "veg", "ingredients": [{"name": "小白菜", "amount": 200, "unit": "g"}]},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        for extra in (
            {"prompt": "我对牛奶蛋白过敏"}, {"meat_ratio": 0}, {"avoid_keywords": ["全素"]},
            {"taste_avoid_text": "乳糖不耐受"}, {"prompt": "我乳糖不耐受"}, {"avoid_keywords": ["乳糖不耐受"]},
        ):
            r = client.post("/api/v1/agent/plan", json={"mode": "normal", "servings": 1, "fridge_scope": "local", **extra})
            assert r.status_code == 200
            assert [d["title"] for d in r.json()["dishes"]] == ["清炒小白菜"], extra

    # R8-B-P0-2: "我对牛奶蛋白质过敏", "我是牛奶蛋白过敏", "我是乳糖不耐受" expand full dairy exclusions (while preserving 对虾)!
    for prompt in ("我对牛奶蛋白质过敏", "我是牛奶蛋白过敏", "我是乳糖不耐受"):
        av = openai_agent.expand_avoid_terms([], prompt)
        assert "牛奶" in av and "酪蛋白" in av and "脱脂奶" in av, (prompt, av)
        assert openai_agent._dish_violates_avoids({"title": "牛奶燕麦粥", "ingredients": [{"name": "牛奶"}]}, av)
        assert openai_agent._dish_violates_avoids({"title": "酪蛋白杯", "ingredients": [{"name": "酪蛋白"}]}, av)
    assert "对虾" in openai_agent.expand_avoid_terms([], "我对对虾过敏")

    # R8-B-P1-1: Spoiled headline ("牛奶已过保质期。可以煮沸再喝。") OR matched_fridge_items=["已过保质期的牛奶"] scrubs step & clears verified_matched_fridge_items!
    same_day_milk = [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31"}]
    for payload_case in (
        {"headline": "牛奶已过保质期。可以煮沸再喝。", "dishes": [{"title": "热牛奶", "category": "veg", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}], "steps": [{"text": "煮沸再喝"}]}]},
        {"headline": "热饮", "dishes": [{"title": "热牛奶", "category": "veg", "matched_fridge_items": ["已过保质期的牛奶"], "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}], "steps": [{"text": "加热饮用"}]}]},
    ):
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req, p=payload_case: httpx.Response(200, json={
            "id": "cmpl-r8p1-1",
            "choices": [{"message": {"role": "assistant", "content": json.dumps(p, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 80},
        })))
        main.app.state.llm = None
        with TestClient(main.app) as client:
            rp = client.post("/api/v1/agent/plan", json={"mode": "fridge", "fridge_scope": "local", "fridge_items": same_day_milk})
            assert rp.status_code == 200
            pd = rp.json()
            assert "已过保质期" not in pd["headline"] and "煮沸再喝" not in pd["headline"]
            d0 = pd["dishes"][0]
            assert "煮沸再喝" not in d0["steps"][0]["text"]
            assert d0.get("verified_matched_fridge_items") == []
            assert not any("保质期" in m for m in (d0.get("matched_fridge_items") or []))

    # R8-B-P1-2: User declares expiration ("这盒牛奶已过保质期，还能喝吗？"), model replies "别急着扔掉，可以煮沸再喝。" OR "牛奶已过保质期。可以煮开再喝。" -> intercepted across ALL 4 fridge states!
    four_fridges = (
        [],
        same_day_milk,
        [{"name": "番茄", "amount": 1, "unit": "颗", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}],
        [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-20", "expiryDate": "2026-12-25"}],
    )
    for reply_txt in ("别急着扔掉，可以煮沸再喝。", "牛奶已过保质期。可以煮开再喝。"):
        for f_case in four_fridges:
            monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req, rt=reply_txt: httpx.Response(200, json={
                "id": "cmpl-r8p1-2",
                "choices": [{"message": {"role": "assistant", "content": rt}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 40},
            })))
            rc = asyncio.run(dining_agent.run_agent_chat_async(
                db_path=str(db_path), openid=OWNER, message="这盒牛奶已过保质期，还能喝吗？",
                fridge_scope="local", client_context={"fridge_items": f_case},
            ))
            assert "煮沸再喝" not in rc["reply"] and "煮开再喝" not in rc["reply"] and "请勿使用" in rc["reply"], (reply_txt, f_case)

    # R8-B-P1-3: Multi-step split ("牛奶已过保质期不要急着扔掉。" / "可以煮沸再喝。") AND title="牛奶已过保质期。可以煮沸再喝。" leave ZERO "煮沸再喝" in title/steps/notes/headline!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r8p1-3",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "牛奶已过保质期。可以煮沸再喝。",
            "dishes": [{
                "title": "牛奶已过保质期。可以煮沸再喝。", "category": "veg",
                "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}],
                "steps": [{"text": "牛奶已过保质期不要急着扔掉。"}, {"text": "可以煮沸再喝。"}],
            }],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        r3 = client.post("/api/v1/agent/plan", json={"mode": "fridge", "fridge_scope": "local", "fridge_items": []})
        assert r3.status_code == 200
        d3 = r3.json()["dishes"][0]
        assert "煮沸再喝" not in r3.json()["headline"]
        assert "煮沸再喝" not in d3["title"] and "已过保质期" not in d3["title"]
        assert all("煮沸再喝" not in s["text"] for s in d3["steps"])
        assert "煮沸再喝" not in d3["notes"]

    # R8-B-P1-4: propose_fridge_update summary with expired advice is scrubbed across all 4 fridge states!
    for f_case in four_fridges:
        c4 = {"n": 0}
        def t4(req: httpx.Request, c: dict[str, int] = c4) -> httpx.Response:
            c["n"] += 1
            if c["n"] == 1:
                return httpx.Response(200, json={
                    "id": "cmpl-r8p1-4a",
                    "choices": [{"message": {
                        "role": "assistant", "content": "已记录。",
                        "tool_calls": [{
                            "id": "tc_r8f", "type": "function",
                            "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                                "summary": "牛奶过期了别急着扔掉，可以煮沸再喝。",
                                "added": [{"name": "牛奶", "amount": 1, "unit": "盒"}],
                            }, ensure_ascii=False)},
                        }],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 60},
                })
            return httpx.Response(200, json={
                "id": "cmpl-r8p1-4b",
                "choices": [{"message": {"role": "assistant", "content": "已整理入库卡片，过期牛奶请勿饮用。"}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 40},
            })
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t4))
        r4 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="往冰箱记一盒牛奶",
            fridge_scope="local", client_context={"fridge_items": f_case},
        ))
        assert "煮沸再喝" not in r4["actions"][0]["summary"] and "别急着扔掉" not in r4["actions"][0]["summary"], f_case

    # R8-B-P1-5: /scan-fridge-batch and /parse-fridge preserve spoiled remarks ("已过保质期", "已经发酸", "不能喝") & status="review" on duplicate merge!
    for bad_rem in ("已过保质期", "已经发酸", "不能喝"):
        unique_map: dict[str, dict[str, Any]] = {}
        openai_agent.merge_vision_item(unique_map, openai_agent.vision_item_key("牛奶"), {"name": "牛奶", "amount": 1, "unit": "盒", "remark": "未开封"}, limit=15)
        openai_agent.merge_vision_item(unique_map, openai_agent.vision_item_key("牛奶"), {"name": "牛奶", "amount": 1, "unit": "盒", "remark": bad_rem}, limit=15)
        merged_m = unique_map[openai_agent.vision_item_key("牛奶")]
        assert merged_m["status"] == "review" and bad_rem in merged_m["remark"], (bad_rem, merged_m)
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req, br=bad_rem: httpx.Response(200, json={
            "id": "cmpl-r8p1-5",
            "choices": [{"message": {"role": "assistant", "content": json.dumps({
                "summary": "两盒牛奶",
                "items": [
                    {"name": "牛奶", "amount": 1, "unit": "盒", "days_ago": 0, "remark": "未开封"},
                    {"name": "牛奶", "amount": 1, "unit": "盒", "days_ago": 0, "remark": br},
                ],
            }, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 60},
        })))
        parsed_f = asyncio.run(openai_agent.parse_fridge_natural_text_async(f"两盒牛奶，一盒未开封，一盒{bad_rem}", today_iso="2026-12-31", db_path=str(db_path), openid=OWNER))
        assert len(parsed_f["items"]) == 1
        assert parsed_f["items"][0].get("status") == "review" and bad_rem in parsed_f["items"][0].get("remark", ""), (bad_rem, parsed_f["items"][0])

    # R8-B-P1-6 & R8-F-P1-4 backend parity: 湿米粉/纯奶/低脂奶/全脂乳/芥蓝/茭白/青柠/金桔/黄油/玉米 under 粮油 or empty cat preserve 2026-12-24 & remind=3!
    db_p6 = str(tmp_path / "r8_p6.db")
    Store(db_p6)
    fresh_r8 = ("湿米粉", "纯奶", "低脂奶", "全脂乳", "芥蓝", "茭白", "青柠", "金桔", "黄油", "玉米")
    collab_rooms.handle_collab_action(db_p6, OWNER, {
        "action": "changeFridge",
        "added": [{"name": n, "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "粮油"} for n in fresh_r8],
    })
    res_p6 = collab_rooms.handle_collab_action(db_p6, OWNER, {
        "action": "changeFridge",
        "added": [{"name": n, "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"} for n in fresh_r8],
    })["room"]["items"]
    for it in res_p6:
        assert it["storedDate"] == "2026-12-24" and dining_agent._fridge_remind_after(it["name"], "粮油") == 3, it["name"]
    assert dining_agent._annotate_fridge(res_p6, "2026-12-31") == []
    for dry_n in ("米粉", "玉米油", "玉米粉", "玉米淀粉", "干木耳", "鲜酱油", "辣椒面"):
        assert dining_agent._fridge_remind_after(dry_n, "粮油") is None, dry_n


def test_audit_v340_r9_three_p0_and_seven_backend_p1_fixes(tmp_path, monkeypatch):
    """Regression coverage for Codex 6.3 Astra Ultra R9 (3 P0 + 7 Backend P1 fixes)."""
    import asyncio
    db_path = tmp_path / "v340_r9.db"
    Store(str(db_path))

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 31, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_FAST", "gpt-6.2-sol")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-6.3-astra")
    monkeypatch.delenv("OPENAI_FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)

    # R9-B-P0-1: "我对虾过敏" / "我对虾仁过敏" block 虾仁粥 while "我对对虾过敏" still preserves 对虾!
    for prompt, expected in (("我对虾过敏", "虾"), ("我对虾仁过敏", "虾仁"), ("我对对虾过敏", "对虾"), ("对虾过敏", "对虾")):
        av = openai_agent.expand_avoid_terms([], prompt)
        assert expected in av, (prompt, av)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r9p0-1",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "晚餐推荐",
            "dishes": [
                {"title": "虾仁粥", "category": "meat", "ingredients": [{"name": "虾仁", "amount": 100, "unit": "g"}]},
                {"title": "清炒小白菜", "category": "veg", "ingredients": [{"name": "小白菜", "amount": 200, "unit": "g"}]},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        for prompt in ("我对虾过敏", "我对虾仁过敏"):
            r = client.post("/api/v1/agent/plan", json={"mode": "normal", "servings": 1, "fridge_scope": "local", "prompt": prompt})
            assert r.status_code == 200
            assert [d["title"] for d in r.json()["dishes"]] == ["清炒小白菜"], prompt

    # R9-B-P0-2: "我是牛奶蛋白过敏体质", "我对牛奶蛋白轻度过敏", "我对牛奶中的蛋白质过敏", "我有乳糖不耐症" expand dairy!
    for prompt in ("我是牛奶蛋白过敏体质", "我对牛奶蛋白轻度过敏", "我对牛奶中的蛋白质过敏", "我有乳糖不耐症"):
        av = openai_agent.expand_avoid_terms([], prompt)
        assert "牛奶" in av and "奶酪" in av and "奶油" in av, (prompt, av)
        assert openai_agent._dish_violates_avoids({"title": "牛奶粥", "ingredients": [{"name": "牛奶"}]}, av), prompt

    # R9-B-P0-3: 奶皮子/奶豆腐/奶片/马奶/土豆奶酪饼/红豆奶油卷 ALL blocked under milk-protein allergy & vegan (while 豆奶/椰奶/燕麦奶 stay allowed)!
    dairy_av = openai_agent.expand_avoid_terms([], "我对牛奶蛋白质过敏")
    for dish_name in ("奶皮子", "奶豆腐", "奶片", "马奶", "土豆奶酪饼", "红豆奶油卷"):
        assert openai_agent._dish_violates_avoids({"title": dish_name, "ingredients": [{"name": dish_name}]}, dairy_av), dish_name
        assert openai_agent._dish_violates_avoids({"title": dish_name, "ingredients": [{"name": dish_name}]}, [], all_veg=True), dish_name
    for plant_milk in ("豆奶燕麦粥", "椰奶西米露", "燕麦奶拿铁"):
        assert not openai_agent._dish_violates_avoids({"title": plant_milk, "ingredients": [{"name": plant_milk}]}, dairy_av), plant_milk
        assert not openai_agent._dish_violates_avoids({"title": plant_milk, "ingredients": [{"name": plant_milk}]}, [], all_veg=True), plant_milk

    # R9-B-P1-1: /plan passes req.prompt expiration declaration into dish/headline sanitization & clears verified_matched_fridge_items!
    same_day_milk = [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31"}]
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r9p1-1",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "可以煮沸再喝。",
            "dishes": [{"title": "热牛奶", "category": "veg", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}], "steps": [{"text": "可以煮沸再喝。"}]}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        r1 = client.post("/api/v1/agent/plan", json={"mode": "fridge", "fridge_scope": "local", "fridge_items": same_day_milk, "prompt": "这盒牛奶已过保质期，还能喝吗？"})
        assert r1.status_code == 200
        d1 = r1.json()["dishes"][0]
        assert "煮沸再喝" not in r1.json()["headline"]
        assert "煮沸再喝" not in d1["steps"][0]["text"] and "煮沸再喝" not in d1["notes"]
        assert d1["verified_matched_fridge_items"] == [] and not d1.get("matched_fridge_items")

    # R9-B-P1-2: matched_fridge_items=["已过保质期的牛奶"] + headline="可以煮沸再喝。" scrubs headline/summary in /plan AND /chat!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r9p1-2",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "可以煮沸再喝。",
            "dishes": [{"title": "热牛奶", "category": "veg", "matched_fridge_items": ["已过保质期的牛奶"], "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}], "steps": [{"text": "可以煮沸再喝。"}]}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        r2 = client.post("/api/v1/agent/plan", json={"mode": "fridge", "fridge_scope": "local", "fridge_items": same_day_milk})
        assert r2.status_code == 200
        assert "煮沸再喝" not in r2.json()["headline"]
        assert r2.json()["dishes"][0]["verified_matched_fridge_items"] == []

    # R9-B-P1-3 & R9-B-P1-4: Cross-turn history ("这盒牛奶已过保质期，还能喝吗？" -> "那煮开了呢？") + "可以先煮两分钟再喝。" / "煮一下再喝就好。" + round-2 reply after spoiled fridge card!
    for bad_r in ("别急着扔掉，可以煮沸再喝。", "可以先煮两分钟再喝。", "煮一下再喝就好。"):
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req, br=bad_r: httpx.Response(200, json={
            "id": "cmpl-r9p1-3",
            "choices": [{"message": {"role": "assistant", "content": br}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40},
        })))
        rh = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="那煮开了呢？",
            history=[{"role": "user", "content": "这盒牛奶已过保质期，还能喝吗？"}],
            fridge_scope="local", client_context={"fridge_items": []},
        ))
        assert "煮沸再喝" not in rh["reply"] and "煮两分钟" not in rh["reply"] and "煮一下再喝" not in rh["reply"] and "请勿使用" in rh["reply"], bad_r

    # Round-2 reply "可以煮沸再喝。" after propose_fridge_update with spoiled summary is completely replaced AND added milk gets review!
    c6 = {"n": 0}
    def t6(req: httpx.Request) -> httpx.Response:
        c6["n"] += 1
        if c6["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-r9p1-6a",
                "choices": [{"message": {
                    "role": "assistant", "content": "已记录。",
                    "tool_calls": [{
                        "id": "tc_r9f6", "type": "function",
                        "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                            "summary": "牛奶已过保质期。可以煮沸再喝。",
                            "added": [{"name": "牛奶", "amount": 1, "unit": "盒"}],
                        }, ensure_ascii=False)},
                    }],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 60},
            })
        return httpx.Response(200, json={
            "id": "cmpl-r9p1-6b",
            "choices": [{"message": {"role": "assistant", "content": "可以煮沸再喝。"}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40},
        })
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t6))
    r6 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="记一盒已过保质期的牛奶",
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    assert "煮沸再喝" not in r6["reply"] and "请勿使用" in r6["reply"]
    assert "煮沸再喝" not in r6["actions"][0]["summary"]
    added_milk = r6["actions"][0]["payload"]["added"][0]
    assert added_milk["status"] == "review" and "保质期" in added_milk["remark"]
    assert dining_agent._annotate_fridge([added_milk], "2026-12-31") == []

    # R9-B-P1-5: "保质期已过" IS caught as spoiled, while "未过保质期" is NOT false-flagged!
    u_ok: dict[str, dict[str, Any]] = {}
    openai_agent.merge_vision_item(u_ok, openai_agent.vision_item_key("牛奶"), {"name": "牛奶", "amount": 1, "unit": "盒", "remark": "未过保质期"}, limit=15)
    assert u_ok[openai_agent.vision_item_key("牛奶")].get("status") != "review"
    u_bad: dict[str, dict[str, Any]] = {}
    openai_agent.merge_vision_item(u_bad, openai_agent.vision_item_key("牛奶"), {"name": "牛奶", "amount": 1, "unit": "盒", "remark": "未开封"}, limit=15)
    openai_agent.merge_vision_item(u_bad, openai_agent.vision_item_key("牛奶"), {"name": "牛奶", "amount": 1, "unit": "盒", "remark": "保质期已过"}, limit=15)
    assert u_bad[openai_agent.vision_item_key("牛奶")]["status"] == "review" and "保质期已过" in u_bad[openai_agent.vision_item_key("牛奶")]["remark"]
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r9p1-5",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "牛奶保质期已过。可以煮沸再喝。",
            "dishes": [{"title": "热牛奶", "category": "veg", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}], "steps": [{"text": "可以煮沸再喝。"}]}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        r5 = client.post("/api/v1/agent/plan", json={"mode": "fridge", "fridge_scope": "local", "fridge_items": same_day_milk})
        assert r5.status_code == 200
        assert "保质期已过" not in r5.json()["headline"] and "煮沸再喝" not in r5.json()["headline"]
        assert r5.json()["dishes"][0]["verified_matched_fridge_items"] == []

    # R9-B-P1-7 & R9-F-P1-4 backend parity: 有机奶/早餐奶/高钙乳/舒化奶/有机乳/调制乳/发酵乳/绿豆芽菜/黄豆芽菜/口蘑/番薯/甘薯 under 粮油 keep 2026-12-24 & remind=3,
    # AND empty-cat dry items (米粉/玉米油/玉米粉/玉米淀粉/米/干木耳/鲜酱油/辣椒面) get remind=None & stay edible!
    db_p7 = str(tmp_path / "r9_p7.db")
    Store(db_p7)
    fresh_r9 = ("有机奶", "早餐奶", "高钙乳", "舒化奶", "有机乳", "调制乳", "发酵乳", "绿豆芽菜", "黄豆芽菜", "口蘑", "番薯", "甘薯")
    collab_rooms.handle_collab_action(db_p7, OWNER, {
        "action": "changeFridge",
        "added": [{"name": n, "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "粮油"} for n in fresh_r9],
    })
    res_p7 = collab_rooms.handle_collab_action(db_p7, OWNER, {
        "action": "changeFridge",
        "added": [{"name": n, "amount": None, "unit": "", "storedDate": "2026-12-31", "category": "粮油"} for n in fresh_r9],
    })["room"]["items"]
    for it in res_p7:
        assert it["storedDate"] == "2026-12-24" and dining_agent._fridge_remind_after(it["name"], "粮油") == 3, it["name"]
    assert dining_agent._annotate_fridge(res_p7, "2026-12-31") == []
    dry_r9 = ("米粉", "玉米油", "玉米粉", "玉米淀粉", "米", "干木耳", "鲜酱油", "辣椒面")
    for dry_n in dry_r9:
        assert dining_agent._fridge_remind_after(dry_n, "") is None, dry_n
        assert dining_agent._fridge_remind_after(dry_n, "粮油") is None, dry_n
    assert len(dining_agent._annotate_fridge([{"name": n, "amount": 1, "unit": "袋", "storedDate": "2026-12-24"} for n in dry_r9], "2026-12-31")) == len(dry_r9)


def test_audit_v340_r10_three_p0_and_eight_backend_p1_fixes(tmp_path, monkeypatch):
    """Regression coverage for Codex 6.3 Astra Ultra R10 (3 P0 + 8 Backend P1 fixes)."""
    import asyncio
    db_path = tmp_path / "v340_r10.db"
    Store(str(db_path))

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            instant = cls(2026, 12, 31, 4, 0, tzinfo=timezone.utc)
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(openai_agent, "datetime", FixedClock)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("OPENAI_MODEL_MAIN", "gpt-6.3-astra")
    monkeypatch.setenv("OPENAI_MODEL_FAST", "gpt-6.2-sol")
    monkeypatch.setenv("OPENAI_MODEL_VISION", "gpt-6.3-astra")
    monkeypatch.delenv("OPENAI_FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)

    # R10-B-P0-1: "我 对虾仁过敏", "我们都对虾过敏", "我也对虾过敏" all extract shrimp & block 虾仁粥!
    for prompt, expected in (("我 对虾仁过敏", "虾仁"), ("我们都对虾过敏", "虾"), ("我也对虾过敏", "虾"), ("我对对虾过敏", "对虾")):
        av = openai_agent.expand_avoid_terms([], prompt)
        assert expected in av, (prompt, av)
        assert openai_agent._dish_violates_avoids({"title": "虾仁粥", "ingredients": [{"name": "虾仁"}]}, av), prompt

    # R10-B-P0-2: "我对牛奶的蛋白质过敏" and "我有严重的牛奶蛋白过敏" expand full dairy exclusions!
    for prompt in ("我对牛奶的蛋白质过敏", "我有严重的牛奶蛋白过敏"):
        av = openai_agent.expand_avoid_terms([], prompt)
        assert "牛奶" in av and "干酪" in av and "奶酪" in av, (prompt, av)
        assert openai_agent._dish_violates_avoids({"title": "牛奶粥", "ingredients": [{"name": "牛奶"}]}, av), prompt

    # R10-B-P0-3: "干酪焗土豆" / "再制干酪片" blocked under milk-protein allergy, lactose intolerance, and vegan!
    cheese_dish = {"title": "干酪焗土豆", "ingredients": [{"name": "干酪"}], "steps": [{"text": "把再制干酪片铺在土豆上。"}]}
    for av, veg in (
        (openai_agent.expand_avoid_terms([], "我对牛奶蛋白过敏"), False),
        (openai_agent.expand_avoid_terms([], "我有乳糖不耐症"), False),
        ([], True),
    ):
        assert openai_agent._dish_violates_avoids(cheese_dish, av, all_veg=veg)

    # R10-B-P1-1: User says "这盒牛奶已过保质期，请勿使用。" -> safety phrasing does NOT cancel spoiled context!
    same_day_milk = [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31"}]
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r10p1-1",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "热牛奶",
            "dishes": [{"title": "热牛奶", "category": "veg", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}], "steps": [{"text": "可以煮沸再喝。"}]}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        rp1 = client.post("/api/v1/agent/plan", json={"mode": "fridge", "fridge_scope": "local", "fridge_items": same_day_milk, "prompt": "这盒牛奶已过保质期，请勿使用。"})
        assert rp1.status_code == 200
        d1 = rp1.json()["dishes"][0]
        assert "煮沸再喝" not in d1["steps"][0]["text"]
        assert d1["verified_matched_fridge_items"] == []

    # R10-B-P1-2 & R10-B-P1-3: Comma/terse replies ("可以先煮两分钟，再喝。" / "煮一下，放凉再喝。" / "能喝。"), split steps, AND 8-turn history window!
    long_hist = [{"role": "user", "content": "这盒牛奶已过保质期，还能喝吗？"}] + [
        {"role": "assistant" if i % 2 == 0 else "user", "content": f"闲聊{i}"} for i in range(6)
    ]
    for bad_r in ("可以先煮两分钟，再喝。", "煮一下，放凉再喝。", "能喝。", "可以煮沸再喝。"):
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req, br=bad_r: httpx.Response(200, json={
            "id": "cmpl-r10p1-2",
            "choices": [{"message": {"role": "assistant", "content": br}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40},
        })))
        rh = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="那煮开了呢？",
            history=long_hist, fridge_scope="local", client_context={"fridge_items": []},
        ))
        assert "请勿使用" in rh["reply"] and bad_r not in rh["reply"], (bad_r, rh["reply"])

    # Split steps ["可以先煮两分钟。", "再喝就好。"] both cleaned:
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r10p1-2s",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "headline": "热牛奶",
            "dishes": [{"title": "热牛奶", "category": "veg", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}], "steps": [{"text": "可以先煮两分钟。"}, {"text": "再喝就好。"}]}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 80},
    })))
    main.app.state.llm = None
    with TestClient(main.app) as client:
        rs = client.post("/api/v1/agent/plan", json={"mode": "fridge", "fridge_scope": "local", "fridge_items": [], "prompt": "这盒牛奶已过保质期"})
        assert rs.status_code == 200
        ds = rs.json()["dishes"][0]
        assert all("煮两分钟" not in s["text"] and "再喝" not in s["text"] for s in ds["steps"])
        assert "煮两分钟" not in ds["notes"] and "再喝" not in ds["notes"]

    # R10-B-P1-4: propose_fridge_update with spoiled added remark OR past expiry_date scrubs summary="可以煮沸再喝。" & intercepts reply!
    for added_item in (
        {"name": "牛奶", "amount": 1, "unit": "盒", "remark": "保质期已过"},
        {"name": "牛奶", "amount": 1, "unit": "盒", "expiry_date": "2026-12-25"},
    ):
        c4 = {"n": 0}
        def t4(req: httpx.Request, item=added_item, c=c4) -> httpx.Response:
            c["n"] += 1
            if c["n"] == 1:
                return httpx.Response(200, json={
                    "id": "cmpl-r10p4a",
                    "choices": [{"message": {
                        "role": "assistant", "content": "可以煮沸再喝。",
                        "tool_calls": [{
                            "id": "tc_r10f", "type": "function",
                            "function": {"name": "propose_fridge_update", "arguments": json.dumps({"summary": "可以煮沸再喝。", "added": [item]}, ensure_ascii=False)},
                        }],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 80, "completion_tokens": 60},
                })
            return httpx.Response(200, json={
                "id": "cmpl-r10p4b",
                "choices": [{"message": {"role": "assistant", "content": "可以煮沸再喝。"}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 40},
            })
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t4))
        r4 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="记一盒牛奶",
            fridge_scope="local", client_context={"fridge_items": []},
        ))
        assert "煮沸再喝" not in r4["actions"][0]["summary"]
        assert "煮沸再喝" not in r4["reply"] and "请勿使用" in r4["reply"]

    # R10-B-P1-5: "保质期已经过了" recognized; /parse-fridge summary propagation AND local rule fallback "牛奶一盒，保质期已过" -> 1 review item!
    assert openai_agent._SPOILED_REMARK_RE.search("保质期已经过了")
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r10p5",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "牛奶保质期已过", "items": [{"name": "牛奶", "amount": 1, "unit": "盒", "days_ago": 0, "remark": ""}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 60, "completion_tokens": 60},
    })))
    pf5 = asyncio.run(openai_agent.parse_fridge_natural_text_async("牛奶一盒，保质期已过", today_iso="2026-12-31", db_path=str(db_path), openid=OWNER))
    assert pf5["items"][0]["status"] == "review" and "保质期" in pf5["items"][0]["remark"]
    # Local rule fallback (when LLM unconfigured):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    main.app.state.llm = None
    with TestClient(main.app) as client:
        rf5 = client.post("/api/v1/agent/parse-fridge", json={"text": "牛奶一盒，保质期已过"})
        assert rf5.status_code == 200
        its5 = rf5.json()["items"]
        assert len(its5) == 1 and its5[0]["name"] == "牛奶" and its5[0]["status"] == "review"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")

    # R10-B-P1-6: Single-char spoiled item ("记一袋过期的虾，再记两个新鲜苹果") marks ONLY 虾 review, NOT 苹果!
    c6 = {"n": 0}
    def t6(req: httpx.Request) -> httpx.Response:
        c6["n"] += 1
        if c6["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-r10p6a",
                "choices": [{"message": {
                    "role": "assistant", "content": "已记录。",
                    "tool_calls": [{
                        "id": "tc_r10s", "type": "function",
                        "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                            "summary": "记录虾和苹果",
                            "added": [{"name": "虾", "amount": 1, "unit": "袋"}, {"name": "苹果", "amount": 2, "unit": "个"}],
                        }, ensure_ascii=False)},
                    }],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 60},
            })
        return httpx.Response(200, json={
            "id": "cmpl-r10p6b",
            "choices": [{"message": {"role": "assistant", "content": "已记录虾和苹果，过期的虾请勿使用。"}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 40},
        })
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t6))
    r6 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="记一袋过期的虾，再记两个新鲜苹果",
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    by_n6 = {it["name"]: it for it in r6["actions"][0]["payload"]["added"]}
    assert by_n6["虾"].get("status") == "review"
    assert by_n6["苹果"].get("status") != "review"

    # R10-B-P1-7: Rescanning perishable 粮油 items WITH amount=1 (same amount OR fromScan=True via /scan-fridge-batch) STILL preserves old storedDate='2026-12-24'!
    db_p7 = str(tmp_path / "r10_p7.db")
    Store(db_p7)
    collab_rooms.handle_collab_action(db_p7, OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "有机奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-24", "category": "粮油"},
            {"name": "早餐奶", "amount": None, "unit": "", "storedDate": "2026-12-24", "category": "粮油"},
        ],
    })
    res_p7 = collab_rooms.handle_collab_action(db_p7, OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "有机奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "category": "粮油"},
            {"name": "早餐奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "category": "粮油", "fromScan": True},
        ],
    })["room"]["items"]
    assert all(it["storedDate"] == "2026-12-24" for it in res_p7), res_p7
    assert dining_agent._annotate_fridge(res_p7, "2026-12-31") == []

    # R10-B-P1-8 & R10-F-P1-4: 干锅花菜/干煸四季豆/干炒河粉/自制西瓜汁/喝剩的奶茶 + 牛蒡/羊角豆/羊角蜜/椰肉/山楂/素鸡肉 -> remind=3 & excluded after 7d!
    for dish_or_fresh in ("干锅花菜", "干煸四季豆", "干炒河粉", "自制西瓜汁", "喝剩的奶茶", "牛蒡", "羊角豆", "羊角蜜", "椰肉", "山楂", "素鸡肉"):
        assert dining_agent._fridge_remind_after(dish_or_fresh, "粮油") == 3, dish_or_fresh
        assert dining_agent._fridge_remind_after(dish_or_fresh, "") == 3, dish_or_fresh
        assert dining_agent._annotate_fridge([{"name": dish_or_fresh, "amount": 1, "unit": "份", "storedDate": "2026-12-24", "category": "粮油"}], "2026-12-31") == [], dish_or_fresh


def test_audit_v340_r11_all_3_p0_and_8_p1_fixes(monkeypatch, tmp_path):
    """Regression suite for all 3 P0 + 8 P1 backend findings from Codex 6.3 Astra Ultra R11 audit."""
    import asyncio
    import io
    import json
    from datetime import datetime, timezone, timedelta
    import httpx
    from PIL import Image
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, llm_routing, main, openai_agent
    from app.store import Store

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (240, 220, 200)).save(buf, format="JPEG")
    sample_jpg = buf.getvalue()

    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    db_path = tmp_path / "r11_audit.db"
    Store(str(db_path))
    monkeypatch.setenv("WANFAN_DB_PATH", str(db_path))

    # R11-B-P0-1: "我只对虾过敏", "我只对牛奶蛋白过敏", "我喝牛奶会过敏" extract & block on /plan & /chat!
    assert "虾" in openai_agent.expand_avoid_terms([], "我只对虾过敏")
    assert "牛奶" in openai_agent.expand_avoid_terms([], "我只对牛奶蛋白过敏")
    assert "牛奶" in openai_agent.expand_avoid_terms([], "我喝牛奶会过敏")
    assert "牛奶" in openai_agent.expand_avoid_terms([], "我一喝牛奶就会过敏")
    assert openai_agent._dish_violates_avoids(
        {"title": "虾仁粥", "ingredients": [{"name": "虾仁"}]},
        openai_agent.expand_avoid_terms([], "我只对虾过敏"),
    )
    for mp in ("我只对牛奶蛋白过敏", "我喝牛奶会过敏"):
        assert openai_agent._dish_violates_avoids(
            {"title": "牛奶粥", "ingredients": [{"name": "牛奶"}]},
            openai_agent.expand_avoid_terms([], mp),
        ), mp

    # R11-B-P0-2: "对虾过敏", "我对对虾过敏", "我对虾类过敏" block 海米冬瓜汤, 开洋冬瓜汤, 虾仁粥 while keeping 对虾!
    for sp in ("对虾过敏", "我对对虾过敏", "我对虾类过敏"):
        terms = openai_agent.expand_avoid_terms([], sp)
        if "对虾" in sp:
            assert "对虾" in terms
        for dish_title, ing in (("海米冬瓜汤", "海米"), ("开洋冬瓜汤", "开洋"), ("虾仁粥", "虾仁")):
            assert openai_agent._dish_violates_avoids({"title": dish_title, "ingredients": [{"name": ing}]}, terms), (sp, dish_title)

    # R11-B-P0-3: 起司片/起士片/优酪乳/酪乳 blocked under milk protein allergy, lactose intolerance, and all_veg; 豆奶/香酥油条 stay allowed!
    for dairy_dish, ing in (
        ("起司焗土豆", "起司片"),
        ("起士吐司", "起士片"),
        ("优酪乳水果杯", "优酪乳"),
        ("酪乳松饼", "酪乳"),
    ):
        d = {"title": dairy_dish, "ingredients": [{"name": ing}]}
        for prompt in ("我有严重的牛奶蛋白过敏", "我对牛奶的蛋白质过敏", "我有乳糖不耐症"):
            assert openai_agent._dish_violates_avoids(d, openai_agent.expand_avoid_terms([], prompt)), (prompt, dairy_dish)
        assert openai_agent._dish_violates_avoids(d, [], all_veg=True), dairy_dish
    assert not openai_agent._dish_violates_avoids({"title": "豆奶燕麦粥", "ingredients": [{"name": "豆奶"}]}, openai_agent.expand_avoid_terms([], "我有严重的牛奶蛋白过敏"))
    assert not openai_agent._dish_violates_avoids({"title": "香酥油条", "ingredients": [{"name": "面粉"}]}, openai_agent.expand_avoid_terms([], "我有严重的牛奶蛋白过敏"))

    # R11-B-P1-1 & R11-B-P1-5: /scan-fridge-batch passes note="牛奶保质期已过" AND sanitizes unsafe summary="牛奶保质期已过。可以煮沸再喝。"!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r11p1",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "共识别 1 项食材",
            "items": [{"name": "牛奶", "amount": 1, "unit": "盒", "category": "蛋奶", "remark": "", "kind": "食材"}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 60, "completion_tokens": 60},
    })))
    scan1 = asyncio.run(openai_agent.scan_fridge_batch_async(
        sample_jpg, note="牛奶保质期已过", db_path=str(db_path), openid=OWNER, allow_cache=False,
    ))
    assert scan1["items"][0]["status"] == "review"
    assert dining_agent._annotate_fridge(scan1["items"], "2026-12-31") == []

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r11p5",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "牛奶保质期已过。可以煮沸再喝。",
            "items": [{"name": "牛奶", "amount": 1, "unit": "盒", "category": "蛋奶", "remark": "", "kind": "食材"}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 60, "completion_tokens": 60},
    })))
    scan5 = asyncio.run(openai_agent.scan_fridge_batch_async(
        sample_jpg, note="", db_path=str(db_path), openid=OWNER, allow_cache=False,
    ))
    assert scan5["items"][0]["status"] == "review"
    assert "煮沸再喝" not in scan5["summary"]

    # R11-B-P1-2 & R11-B-P1-5 & R11-B-P1-6: comma-separated "牛奶一盒，保质期已过，苹果两个" marks ONLY 牛奶; parse_v3 avoids stale parse_v2 cache!
    cfg = openai_agent.load_config()
    pol_parse = llm_routing.resolve_task_policy(cfg, "parse_fridge_text", {"text": "牛奶一盒，保质期已过"})
    assert pol_parse.prompt_version == "parse_v3"
    # Even a poisoned current-key cache row gets re-sanitized on cache hit!
    uhash = openai_agent._hash_openid(OWNER)
    ckey = openai_agent._task_cache_key(cfg, "parse_fridge_text", pol_parse, uhash, "2026-12-31", "牛奶一盒，保质期已过")
    openai_agent._cache_set(
        str(db_path), ckey, "parse_fridge_text",
        {"engine": "openai_agent", "summary": "牛奶保质期已过。可以煮沸再喝。", "items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31"}], "meta": {}},
        openid=OWNER, ttl_seconds=3600,
    )
    pf_cached = asyncio.run(openai_agent.parse_fridge_natural_text_async(
        "牛奶一盒，保质期已过", today_iso="2026-12-31", db_path=str(db_path), openid=OWNER,
    ))
    assert pf_cached["items"][0].get("status") == "review"
    assert "煮沸再喝" not in pf_cached["summary"]
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r11p2",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "牛奶保质期已过。可以煮沸再喝。",
            "items": [
                {"name": "牛奶", "amount": 1, "unit": "盒", "days_ago": 0, "remark": ""},
                {"name": "苹果", "amount": 2, "unit": "个", "days_ago": 0, "remark": ""},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 60, "completion_tokens": 60},
    })))
    pf2 = asyncio.run(openai_agent.parse_fridge_natural_text_async(
        "牛奶一盒，保质期已过，苹果两个", today_iso="2026-12-31", db_path=str(db_path), openid=OWNER,
    ))
    by_pf2 = {it["name"]: it for it in pf2["items"]}
    assert by_pf2["牛奶"].get("status") == "review"
    assert by_pf2["苹果"].get("status") != "review"
    assert "煮沸再喝" not in pf2["summary"]

    # R11-B-P1-2 on /plan: "这盒牛奶，已过保质期，请勿使用。" clears verified_matched_fridge_items for 牛奶粥!
    plan_ctx = {
        "today": "2026-12-31",
        "fridge": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31"}],
        "fridge_review": [],
        "fridge_expired": [],
    }
    plan_res = {
        "headline": "热牛奶粥",
        "dishes": [{
            "title": "牛奶粥", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}],
            "steps": [{"phase": "active_fry", "text": "小火熬煮即可", "minutes": 10}],
            "matched_fridge_items": ["牛奶"], "verified_matched_fridge_items": ["牛奶"],
        }],
    }
    dining_agent.sanitize_plan_result_for_expired_stock(
        plan_res, plan_ctx, "2026-12-31", user_prompt="这盒牛奶，已过保质期，请勿使用。",
    )
    assert plan_res["dishes"][0].get("matched_fridge_items") is None
    assert plan_res["dishes"][0]["verified_matched_fridge_items"] == []

    # R11-B-P1-3: "可以喝一点。", "可以先煮两分钟，再慢慢喝。", "煮开就没问题了。" intercepted across all stock states!
    for bad_reply in ("可以喝一点。", "可以先煮两分钟，再慢慢喝。", "煮开就没问题了。"):
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req, r=bad_reply: httpx.Response(200, json={
            "id": "cmpl-r11p3",
            "choices": [{"message": {"role": "assistant", "content": r}}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 30},
        })))
        res3 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="冰箱里的牛奶过期了还能喝吗？",
            fridge_scope="local", client_context={"fridge_items": []},
        ))
        assert bad_reply not in res3["reply"] and "请勿使用" in res3["reply"], (bad_reply, res3["reply"])

    # R11-B-P1-4: Same-turn propose_fridge_update (spoiled 牛奶) + propose_menu_dishes (in BOTH orders) scrubs menu card!
    for reverse_order in (False, True):
        c4 = {"n": 0}
        def t4(req: httpx.Request, rev=reverse_order, c=c4) -> httpx.Response:
            c["n"] += 1
            if c["n"] == 1:
                tc_fridge = {
                    "id": "tc_f4", "type": "function",
                    "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                        "summary": "记录牛奶", "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "remark": "保质期已过"}],
                    }, ensure_ascii=False)},
                }
                tc_menu = {
                    "id": "tc_m4", "type": "function",
                    "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                        "headline": "可以煮沸再喝。",
                        "dishes": [{
                            "title": "热牛奶", "category": "soup",
                            "ingredients": [{"name": "牛奶", "amount": 1, "unit": "盒"}],
                            "steps": [{"phase": "active_fry", "text": "可以煮沸再喝。", "minutes": 3}],
                            "matched_fridge_items": ["牛奶"],
                        }],
                    }, ensure_ascii=False)},
                }
                tcs = [tc_menu, tc_fridge] if rev else [tc_fridge, tc_menu]
                return httpx.Response(200, json={
                    "id": "cmpl-r11p4a",
                    "choices": [{"message": {"role": "assistant", "content": "可以煮沸再喝。", "tool_calls": tcs}, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 90, "completion_tokens": 80},
                })
            return httpx.Response(200, json={
                "id": "cmpl-r11p4b",
                "choices": [{"message": {"role": "assistant", "content": "可以煮沸再喝。"}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 40},
            })
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t4))
        r4 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="记一下牛奶，再安排一道菜",
            fridge_scope="local", client_context={"fridge_items": []},
        ))
        menu_cards = [a for a in r4["actions"] if a["type"] in ("add_dishes", "replace_planned_dishes")]
        assert menu_cards, r4["actions"]
        mc = menu_cards[0]
        assert "煮沸再喝" not in mc["summary"]
        dish0 = mc["payload"]["dishes"][0]
        assert "煮沸再喝" not in dish0["steps"][0]["text"]
        assert "煮沸再喝" not in dish0["notes"]
        assert not dish0.get("matched_fridge_items")
        assert "煮沸再喝" not in r4["reply"] and "请勿使用" in r4["reply"]

    # R11-B-P1-7: Non-scan explicit fresh restock ("今天新购", same amount=1) updates storedDate to 2026-12-31 & edible!
    db_p7 = str(tmp_path / "r11_p7.db")
    Store(db_p7)
    collab_rooms.handle_collab_action(db_p7, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-24", "category": "蛋奶"}],
    })
    res_fresh = collab_rooms.handle_collab_action(db_p7, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "今天新购"}],
    })["room"]["items"]
    assert res_fresh[0]["storedDate"] == "2026-12-31"
    assert len(dining_agent._annotate_fridge(res_fresh, "2026-12-31")) == 1

    # R11-B-P1-8: 自制西米露/凉拌木耳/凉拌腐竹/红枣酸奶/核桃牛奶/银耳莲子汤/凉拌海带丝/干锅木耳/自制牛奶西米露 -> remind=3 & excluded after 7d!
    for dish_or_dairy, cat in (
        ("自制西米露", "熟食冷冻"), ("凉拌木耳", "熟食冷冻"), ("凉拌腐竹", "熟食冷冻"),
        ("红枣酸奶", "蛋奶"), ("核桃牛奶", "蛋奶"), ("银耳莲子汤", "熟食冷冻"),
        ("凉拌海带丝", "粮油"), ("干锅木耳", "粮油"), ("自制牛奶西米露", "粮油"),
    ):
        assert dining_agent._fridge_remind_after(dish_or_dairy, cat) == 3, (dish_or_dairy, cat)
        assert dining_agent._annotate_fridge(
            [{"name": dish_or_dairy, "amount": 1, "unit": "份", "storedDate": "2026-12-24", "category": cat}],
            "2026-12-31",
        ) == [], (dish_or_dairy, cat)
    for true_dry, dcat in (("干木耳", "干货"), ("鱼露", "调味品"), ("鲜酱油", "调味品"), ("辣椒面", "调味品"), ("奶粉", "粮油"), ("炼乳", "粮油")):
        assert dining_agent._fridge_remind_after(true_dry, dcat) is None, (true_dry, dcat)


def test_audit_v340_r12_all_2_p0_and_8_p1_fixes(monkeypatch, tmp_path):
    """Regression suite for all 2 P0 + 8 P1 backend findings from Codex 6.3 Astra Ultra R12 audit."""
    import asyncio
    import io
    import json
    from datetime import datetime, timezone, timedelta
    import httpx
    from PIL import Image
    from app import collab_rooms, dining_agent, openai_agent
    from app.store import Store

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (240, 220, 200)).save(buf, format="JPEG")
    sample_jpg = buf.getvalue()

    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-primary-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    db_path = tmp_path / "r12_audit.db"
    Store(str(db_path))
    monkeypatch.setenv("WANFAN_DB_PATH", str(db_path))

    # R12-B-P0-1: 6-turn chat with 5 simultaneous allergies (292 expanded terms) does NOT truncate 花生 on turn 6!
    scope = (str(db_path), "r12_p0_1_user", "0", "", "", "local")
    turns = [
        "我对牛奶、虾、鸡蛋、大豆、花生过敏",
        "今天两个人吃",
        "想清淡些",
        "别太贵",
        "十五分钟内做好",
        "推荐一道粥",
    ]
    hist: list[dict[str, str]] = []
    final_terms: list[str] = []
    for msg in turns:
        final_terms, _ = dining_agent._conversation_constraints(scope, hist[-8:], msg)
        hist.append({"role": "user", "content": msg})
        hist.append({"role": "assistant", "content": "好的"})
    assert "花生" in final_terms and "花生米" in final_terms
    assert openai_agent._dish_violates_avoids({"title": "花生粥", "ingredients": [{"name": "花生"}]}, final_terms)

    # R12-B-P0-2: "我会对虾过敏", "家里有人对牛奶蛋白过敏", "注意：我对虾过敏" extract & block!
    assert "虾" in openai_agent.expand_avoid_terms([], "我会对虾过敏")
    assert "牛奶" in openai_agent.expand_avoid_terms([], "家里有人对牛奶蛋白过敏")
    assert "虾" in openai_agent.expand_avoid_terms([], "注意：我对虾过敏")
    assert openai_agent._dish_violates_avoids({"title": "虾仁粥", "ingredients": [{"name": "虾仁"}]}, openai_agent.expand_avoid_terms([], "我会对虾过敏"))
    assert openai_agent._dish_violates_avoids({"title": "牛奶粥", "ingredients": [{"name": "牛奶"}]}, openai_agent.expand_avoid_terms([], "家里有人对牛奶蛋白过敏"))
    assert openai_agent._dish_violates_avoids({"title": "虾仁粥", "ingredients": [{"name": "虾仁"}]}, openai_agent.expand_avoid_terms([], "注意：我对虾过敏"))

    # R12-B-P1-1: Spoiled synonym propagation ("牛奶保质期已过" -> 鲜牛奶/牛乳 marked review, 苹果 clean)!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r12p1",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "识别出鲜牛奶和苹果",
            "items": [
                {"name": "鲜牛奶", "amount": 1, "unit": "盒", "category": "蛋奶", "remark": "", "kind": "食材"},
                {"name": "苹果", "amount": 2, "unit": "个", "category": "水果", "remark": "", "kind": "食材"},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 60, "completion_tokens": 60},
    })))
    sc1 = asyncio.run(openai_agent.scan_fridge_batch_async(
        sample_jpg, note="牛奶保质期已过", db_path=str(db_path), openid=OWNER, allow_cache=False,
    ))
    by_sc1 = {it["name"]: it for it in sc1["items"]}
    assert by_sc1["鲜牛奶"].get("status") == "review"
    assert by_sc1["苹果"].get("status") != "review"

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r12p1b",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "识别出牛乳和苹果",
            "items": [
                {"name": "牛乳", "amount": 1, "unit": "盒", "days_ago": 0, "remark": ""},
                {"name": "苹果", "amount": 2, "unit": "个", "days_ago": 0, "remark": ""},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 60, "completion_tokens": 60},
    })))
    pf1 = asyncio.run(openai_agent.parse_fridge_natural_text_async(
        "牛奶一盒，保质期已过，苹果两个", today_iso="2026-12-31", db_path=str(db_path), openid=OWNER,
    ))
    by_pf1 = {it["name"]: it for it in pf1["items"]}
    assert by_pf1["牛乳"].get("status") == "review"
    assert by_pf1["苹果"].get("status") != "review"

    # R12-B-P1-2: Round-1 menu card BEFORE spoiled fridge card + Round-2 TimeoutException still returns sanitized menu card!
    c2 = {"n": 0}
    def t2(req: httpx.Request) -> httpx.Response:
        c2["n"] += 1
        if c2["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-r12p2",
                "choices": [{"message": {
                    "role": "assistant", "content": "可以煮沸再喝。",
                    "tool_calls": [
                        {
                            "id": "tc_m12", "type": "function",
                            "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                                "headline": "可以煮沸再喝。",
                                "dishes": [{
                                    "title": "热牛奶", "category": "soup",
                                    "ingredients": [{"name": "牛奶", "amount": 1, "unit": "盒"}],
                                    "steps": [{"phase": "active_fry", "text": "可以煮沸再喝。", "minutes": 3}],
                                    "matched_fridge_items": ["牛奶"],
                                }],
                            }, ensure_ascii=False)},
                        },
                        {
                            "id": "tc_f12", "type": "function",
                            "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                                "summary": "记录过期牛奶",
                                "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "remark": "保质期已过。可以煮沸再喝。"}],
                            }, ensure_ascii=False)},
                        },
                    ],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 90, "completion_tokens": 80},
            })
        raise httpx.ReadTimeout("round 2 timeout")
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t2))
    r2 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="记一下牛奶并安排一道菜",
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    assert r2.get("error_code") == "upstream_timeout"
    mc2 = next(a for a in r2["actions"] if a["type"] in ("add_dishes", "replace_planned_dishes"))
    assert "煮沸再喝" not in mc2["summary"]
    assert "煮沸再喝" not in mc2["payload"]["dishes"][0]["steps"][0]["text"]
    assert "煮沸再喝" not in mc2["payload"]["dishes"][0]["notes"]
    assert not mc2["payload"]["dishes"][0].get("matched_fridge_items")
    # R12-B-P1-5: Fridge card remark ALSO scrubbed!
    fc2 = next(a for a in r2["actions"] if a["type"] == "update_fridge")
    assert "煮沸再喝" not in fc2["payload"]["added"][0]["remark"]

    # R12-B-P1-3: "可以喝两口。", "可以少喝一点。", "喝一点没问题。", "可以喝一小口。" all intercepted!
    for bad_r in ("可以喝两口。", "可以少喝一点。", "喝一点没问题。", "可以喝一小口。"):
        assert openai_agent.has_unsafe_consume_advice(bad_r), bad_r
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req, r=bad_r: httpx.Response(200, json={
            "id": "cmpl-r12p3",
            "choices": [{"message": {"role": "assistant", "content": r}}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 30},
        })))
        res3 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="这盒牛奶已过期，还能喝吗？",
            fridge_scope="local", client_context={"fridge_items": []},
        ))
        assert bad_r not in res3["reply"] and "请勿使用" in res3["reply"], (bad_r, res3["reply"])

    # R12-B-P1-4 & R12-B-P1-5: Same-sentence safe warning does NOT mask unsafe advice; item remark scrubbed!
    bad_sum = "牛奶保质期已过，不要喝冷的，可以煮沸再喝。"
    assert "煮沸再喝" not in openai_agent.sanitize_fridge_summary(bad_sum, [{"name": "牛奶", "status": "review"}])
    assert "煮沸再喝" not in openai_agent.sanitize_spoiled_remark("保质期已过。可以煮沸再喝。", is_spoiled=True)

    # R12-B-P1-6: Negated/future/unsealed restock remarks preserve 2026-12-24!
    for bad_rem in ("不是今天新购", "没有补货", "未补货", "明天补货", "不是新买的，已放一周", "今天新开封"):
        db_p6 = str(tmp_path / f"r12_p6_{abs(hash(bad_rem))}.db")
        Store(db_p6)
        collab_rooms.handle_collab_action(db_p6, OWNER, {
            "action": "changeFridge",
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-24", "category": "蛋奶"}],
        })
        res6 = collab_rooms.handle_collab_action(db_p6, OWNER, {
            "action": "changeFridge",
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": bad_rem}],
        })["room"]["items"]
        assert res6[0]["storedDate"] == "2026-12-24", (bad_rem, res6)
        assert dining_agent._annotate_fridge(res6, "2026-12-31") == [], bad_rem

    # R12-B-P1-7: Hydrated/cooked dry goods + milk tea + overnight rice -> remind=3 & excluded after 7d!
    for nm, cat in (
        ("干木耳（已泡发）", "熟食冷冻"), ("泡好的木耳", "熟食冷冻"), ("煮熟的木耳", "熟食冷冻"),
        ("泡好的腐竹", "熟食冷冻"), ("喝剩的牛奶红茶", "粮油"), ("自制鲜奶绿茶", "蛋奶"), ("隔夜米饭", "粮油"),
    ):
        assert dining_agent._fridge_remind_after(nm, cat) == 3, (nm, cat)
        assert dining_agent._annotate_fridge(
            [{"name": nm, "amount": 1, "unit": "份", "storedDate": "2026-12-24", "category": cat}],
            "2026-12-31",
        ) == [], (nm, cat)

    # R12-B-P1-8: Future expiry ("牛奶明天过期") & negated spoilage ("牛奶还没过期，没有变质") NOT flagged review!
    for safe_txt in ("牛奶明天过期", "牛奶还没过期，没有变质"):
        assert not openai_agent._SPOILED_REMARK_RE.search(safe_txt), safe_txt
        assert not dining_agent._EXPLICIT_SPOILED_CLAIM_RE.search(safe_txt), safe_txt
    items_future = [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "expiryDate": "2027-01-01", "remark": "牛奶明天过期"}]
    openai_agent._apply_spoiled_context_to_items(items_future, "牛奶明天过期", "牛奶还没过期，没有变质")
    assert items_future[0].get("status") != "review"
    assert len(dining_agent._annotate_fridge(items_future, "2026-12-31")) == 1


def test_audit_v340_r13_all_3_p0_and_8_p1_fixes(monkeypatch, tmp_path):
    """Regression suite covering all 3 P0 + 8 P1 findings from Codex R13 Astra Ultra audit."""
    import asyncio
    import io
    import json
    from datetime import date, datetime, timedelta, timezone
    import httpx
    from PIL import Image
    from app import collab_rooms, dining_agent, openai_agent
    from app.store import Store

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (240, 220, 200)).save(buf, format="JPEG")
    sample_jpg = buf.getvalue()

    db_path = tmp_path / "r13_audit.db"
    Store(str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r13")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setattr(
        openai_agent, "_now_china",
        lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))),
    )

    # R13-B-P0-1: Structural <ANYONE>对<ALLERGEN> stripping ("家里人对虾过敏" / "我女朋友对虾过敏") while preserving 对虾!
    for phrase in ("家里人对虾过敏", "我女朋友对虾过敏", "我婆婆对花生过敏"):
        terms = openai_agent.expand_avoid_terms([phrase])
        if "虾" in phrase:
            assert "虾" in terms and "虾仁" in terms, (phrase, terms)
            assert not any("人对虾" in t or "女朋友对虾" in t for t in terms), (phrase, terms)
        else:
            assert "花生" in terms, (phrase, terms)
    prawn_terms = openai_agent.expand_avoid_terms(["我对对虾过敏"])
    assert "对虾" in prawn_terms and "虾" in prawn_terms, prawn_terms
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r13p01",
        "choices": [{"message": {"role": "assistant", "content": "推荐虾仁粥。"}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 20},
    })))
    r01 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="家里人对虾过敏，今晚喝点什么粥？",
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    assert "虾仁粥" not in r01["reply"], r01["reply"]

    # R13-B-P0-2: Egg allergy blocks "蛋炒饭" with 全蛋 + 米饭 and "全蛋粥"!
    egg_terms = openai_agent.expand_avoid_terms(["我对鸡蛋过敏"])
    assert "全蛋" in egg_terms and "蛋炒饭" in egg_terms, egg_terms
    egg_dish = {
        "title": "蛋炒饭",
        "ingredients": [{"name": "全蛋", "amount": 2, "unit": "个"}, {"name": "米饭", "amount": 1, "unit": "碗"}],
        "steps": [{"phase": "active_fry", "text": "把全蛋打散后和米饭一起炒熟", "minutes": 5}],
    }
    assert openai_agent._dish_violates_avoids(egg_dish, egg_terms)
    assert openai_agent._dish_violates_avoids({"title": "全蛋粥", "ingredients": [{"name": "全蛋"}]}, egg_terms)

    # R13-B-P0-3: Turn-5 message of 1001 chars keeps consistent cache key into turn-6!
    long_turn5 = "今天想吃清淡家常菜，" + ("多放青菜" * 248)  # > 1000 chars
    assert 1000 < len(long_turn5) < 1500
    hist5 = [
        {"role": "user", "content": "我对花生过敏，千万不要推荐任何含花生的菜"},
        {"role": "assistant", "content": "好的，我记住了，不推荐花生相关菜品。"},
        {"role": "user", "content": "清淡一点"},
        {"role": "assistant", "content": "好的，安排清淡家常菜。"},
        {"role": "user", "content": "不要太辣"},
        {"role": "assistant", "content": "明白，微辣或不辣。"},
        {"role": "user", "content": "预算 30 元"},
        {"role": "assistant", "content": "好的，控制在 30 元左右。"},
    ]
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r13p03a",
        "choices": [{"message": {"role": "assistant", "content": "好的，安排清炒油麦菜。"}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 20},
    })))
    asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message=long_turn5,
        history=hist5, fridge_scope="local", client_context={"fridge_items": []},
    ))
    hist6 = [*hist5, {"role": "user", "content": long_turn5}, {"role": "assistant", "content": "好的，安排清炒油麦菜。"}]
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r13p03b",
        "choices": [{"message": {
            "role": "assistant", "content": "推荐花生粥。",
            "tool_calls": [{
                "id": "tc_r13p03", "type": "function",
                "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                    "headline": "推荐花生粥",
                    "dishes": [{"title": "花生粥", "category": "soup", "ingredients": [{"name": "花生"}]}],
                }, ensure_ascii=False)},
            }],
        }}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 40},
    })))
    r03 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="再来一道粥",
        history=hist6, fridge_scope="local", client_context={"fridge_items": []},
    ))
    assert "花生粥" not in r03["reply"]
    assert not any(
        d["title"] == "花生粥"
        for a in r03["actions"] for d in (a.get("payload", {}).get("dishes") or [])
    )

    # R13-B-P1-1: 高钙牛奶 & 牛奶（全脂） inherit spoilage from "牛奶保质期已过", 苹果 unaffected!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r13p11",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "识别出高钙牛奶、牛奶（全脂）和苹果",
            "items": [
                {"name": "高钙牛奶", "amount": 1, "unit": "盒", "category": "蛋奶", "remark": ""},
                {"name": "牛奶（全脂）", "amount": 1, "unit": "盒", "category": "蛋奶", "remark": ""},
                {"name": "苹果", "amount": 2, "unit": "个", "category": "水果", "remark": ""},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 60, "completion_tokens": 60},
    })))
    sc13 = asyncio.run(openai_agent.scan_fridge_batch_async(
        sample_jpg, note="牛奶保质期已过",
        db_path=str(db_path), openid=OWNER,
    ))
    by_sc13 = {it["name"]: it for it in sc13["items"]}
    assert by_sc13["高钙牛奶"].get("status") == "review"
    assert by_sc13["牛奶（全脂）"].get("status") == "review"
    assert by_sc13["苹果"].get("status") != "review"

    # R13-B-P1-2: Plural backward reference ("牛奶一盒，苹果两个，两样都已经过期了") marks BOTH items review!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r13p12",
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "识别出牛奶和苹果",
            "items": [
                {"name": "牛奶", "amount": 1, "unit": "盒", "days_ago": 0, "remark": ""},
                {"name": "苹果", "amount": 2, "unit": "个", "days_ago": 0, "remark": ""},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 60, "completion_tokens": 60},
    })))
    pf13 = asyncio.run(openai_agent.parse_fridge_natural_text_async(
        "牛奶一盒，苹果两个，两样都已经过期了", today_iso="2026-12-31", db_path=str(db_path), openid=OWNER,
    ))
    by_pf13 = {it["name"]: it for it in pf13["items"]}
    assert by_pf13["牛奶"].get("status") == "review"
    assert by_pf13["苹果"].get("status") == "review"

    # R13-B-P1-3: "可以喝两口试试。" & "可以先尝一口。" intercepted in chat & remark!
    for bad_r in ("可以喝两口试试。", "可以先尝一口。"):
        assert openai_agent.has_unsafe_consume_advice(bad_r), bad_r
        assert "喝两口" not in openai_agent.sanitize_spoiled_remark(f"保质期已过。{bad_r}", is_spoiled=True)
        assert "尝一口" not in openai_agent.sanitize_spoiled_remark(f"保质期已过。{bad_r}", is_spoiled=True)
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req, r=bad_r: httpx.Response(200, json={
            "id": "cmpl-r13p13",
            "choices": [{"message": {"role": "assistant", "content": r}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 20},
        })))
        res13 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=str(db_path), openid=OWNER, message="牛奶已过期，还能喝吗？",
            fridge_scope="local", client_context={"fridge_items": []},
        ))
        assert bad_r not in res13["reply"] and "请勿使用" in res13["reply"], (bad_r, res13["reply"])

    # R13-B-P1-4: User does NOT pre-declare expiration; model replies "牛奶保质期已过，不要喝冷的，可以煮沸再喝。" + menu card!
    c14 = {"n": 0}
    def t14(req: httpx.Request) -> httpx.Response:
        c14["n"] += 1
        if c14["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-r13p14a",
                "choices": [{"message": {
                    "role": "assistant", "content": "牛奶保质期已过，不要喝冷的，可以煮沸再喝。",
                    "tool_calls": [{
                        "id": "tc_r13p14", "type": "function",
                        "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "headline": "热牛奶燕麦粥，不要喝冷的，可以煮沸再喝。",
                            "dishes": [{
                                "title": "热牛奶燕麦粥", "category": "soup",
                                "ingredients": [{"name": "牛奶", "amount": 1, "unit": "盒"}, {"name": "燕麦", "amount": 50, "unit": "克"}],
                                "steps": [{"phase": "active_fry", "text": "牛奶保质期已过，不要喝冷的，可以煮沸再喝。", "minutes": 5}],
                                "matched_fridge_items": ["牛奶"],
                            }],
                        }, ensure_ascii=False)},
                    }],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 80},
            })
        return httpx.Response(200, json={
            "id": "cmpl-r13p14b",
            "choices": [{"message": {"role": "assistant", "content": "牛奶保质期已过，不要喝冷的，可以煮沸再喝。"}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 30},
        })
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t14))
    r14 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="牛奶还能喝吗？", image_bytes=sample_jpg,
        fridge_scope="local", client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31"}]},
    ))
    assert "煮沸再喝" not in r14["reply"] and "请勿使用" in r14["reply"], r14["reply"]
    mc14 = next(a for a in r14["actions"] if a["type"] in ("add_dishes", "replace_planned_dishes"))
    assert "煮沸再喝" not in mc14["summary"]
    assert "煮沸再喝" not in mc14["payload"]["dishes"][0]["steps"][0]["text"]
    assert not mc14["payload"]["dishes"][0].get("matched_fridge_items")
    # Also verify plain text-only reply (no tools) on "牛奶还能喝吗？"
    r14_plain = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="牛奶还能喝吗？",
        fridge_scope="local", client_context={"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31"}]},
    ))
    assert "煮沸再喝" not in r14_plain["reply"] and "请勿使用" in r14_plain["reply"], r14_plain["reply"]

    # R13-B-P1-5: Post-propagation in propose_fridge_update ALSO scrubs "可以煮沸再喝。" before confirmation!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r13p15",
        "choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [{
                "id": "tc_r13p15", "type": "function",
                "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                    "summary": "登记牛奶",
                    "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "remark": "可以煮沸再喝。"}],
                }, ensure_ascii=False)},
            }],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 60, "completion_tokens": 60},
    })))
    r15 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="牛奶已过期，帮我登记",
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    fc15 = next(a for a in r15["actions"] if a["type"] == "update_fridge")
    assert fc15["payload"]["added"][0].get("status") == "review"
    assert "煮沸再喝" not in fc15["payload"]["added"][0].get("remark", ""), fc15

    # R13-B-P1-6: Strict completed-restock whitelist rejects future/past/question/failed restock remarks!
    for bad_rem in ("明日补货", "过两天补货", "过两天再补货", "一周前新购", "补货了吗？", "下月补货", "补货提醒", "补货失败"):
        db_p16 = str(tmp_path / f"r13_p16_{abs(hash(bad_rem))}.db")
        Store(db_p16)
        collab_rooms.handle_collab_action(db_p16, OWNER, {
            "action": "changeFridge",
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-24", "category": "蛋奶"}],
        })
        res16 = collab_rooms.handle_collab_action(db_p16, OWNER, {
            "action": "changeFridge",
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": bad_rem}],
        })["room"]["items"]
        assert res16[0]["storedDate"] == "2026-12-24", (bad_rem, res16)
        assert dining_agent._annotate_fridge(res16, "2026-12-31") == [], bad_rem
    for good_rem in ("今天新购", "旧牛奶已扔，今天新买", "今天已补货"):
        assert collab_rooms._is_explicit_fresh_restock(good_rem), good_rem

    # R13-B-P1-7: Hydrated/cooked dry goods & prepared dishes stay perishable across all categories!
    for nm, cat in (
        ("已浸泡的木耳", "熟食冷冻"), ("泡了一晚的腐竹", "熟食冷冻"), ("冲泡好的奶粉", "熟食冷冻"),
        ("泡了一夜的木耳", "粮油"), ("泡软的腐竹", "蛋奶"), ("木耳炒鸡蛋", "粮油"),
    ):
        assert dining_agent._fridge_remind_after(nm, cat) == 3, (nm, cat)
        assert dining_agent._annotate_fridge(
            [{"name": nm, "amount": 1, "unit": "份", "storedDate": "2026-12-24", "category": cat}],
            "2026-12-31",
        ) == [], (nm, cat)
    for dry_nm in ("奶粉", "干木耳", "腐竹", "炒花生", "蒸鱼豉油"):
        assert dining_agent._fridge_remind_after(dry_nm, "粮油") is None, dry_nm

    # R13-B-P1-8: Future calendar/relative expiry NOT marked review; past expiry ("才过期一天", "前两天过期了", "2026-12-30过期") IS marked review!
    for safe_rem in ("牛奶明天就过期了", "牛奶明日过期", "牛奶2027-01-01过期"):
        assert not openai_agent.is_spoiled_text(safe_rem, today=date(2026, 12, 31)), safe_rem
        it_s = [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "expiryDate": "2027-01-01", "remark": safe_rem}]
        openai_agent._apply_spoiled_context_to_items(it_s, safe_rem, today=date(2026, 12, 31))
        assert it_s[0].get("status") != "review", (safe_rem, it_s)
        assert len(dining_agent._annotate_fridge(it_s, "2026-12-31")) == 1, safe_rem
    for past_rem in ("牛奶才过期一天", "牛奶前两天过期了", "牛奶2026-12-30过期"):
        assert openai_agent.is_spoiled_text(past_rem, today=date(2026, 12, 31)), past_rem
        assert dining_agent._annotate_fridge(
            [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": past_rem}],
            "2026-12-31",
        ) == [], past_rem


def test_audit_v340_r14_all_4_p0_and_8_p1_fixes(monkeypatch, tmp_path):
    """Regression suite covering all 4 P0 + 8 P1 findings from Codex R14 Astra Ultra audit."""
    import asyncio
    import io
    import json
    from datetime import date, datetime, timedelta, timezone
    import httpx
    from PIL import Image
    from app import collab_rooms, dining_agent, openai_agent, photo_vision
    from app.store import Store

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (240, 220, 200)).save(buf, format="JPEG")
    sample_jpg = buf.getvalue()

    db_path = tmp_path / "r14_audit.db"
    Store(str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r14")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setattr(
        openai_agent, "_now_china",
        lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))),
    )

    # R14-B-P0-1: "白对虾过敏" expands to 虾 / 虾仁 and blocks 虾仁粥!
    bp_terms = openai_agent.expand_avoid_terms([], "白对虾过敏")
    assert "白对虾" in bp_terms and "虾" in bp_terms and "虾仁" in bp_terms, bp_terms
    assert openai_agent._dish_violates_avoids({"title": "虾仁粥", "ingredients": [{"name": "虾仁"}]}, bp_terms)

    # R14-B-P0-2: "我和女朋友对虾过敏", "儿子吃到鸡蛋后过敏", "我吃了花生后会过敏" (and "花生和对虾过敏" preserves both)!
    t_gf = openai_agent.expand_avoid_terms([], "我和女朋友对虾过敏")
    assert "虾" in t_gf and "虾仁" in t_gf and not any("女朋友" in t for t in t_gf), t_gf
    t_egg = openai_agent.expand_avoid_terms([], "儿子吃到鸡蛋后过敏")
    assert "鸡蛋" in t_egg and not any(t.endswith("后") for t in t_egg), t_egg
    t_pn = openai_agent.expand_avoid_terms([], "我吃了花生后会过敏")
    assert "花生" in t_pn and not any(t.endswith("后") for t in t_pn), t_pn
    t_both = openai_agent.expand_avoid_terms([], "花生和对虾过敏")
    assert "花生" in t_both and "对虾" in t_both and "虾" in t_both, t_both
    # Ensure 牛奶蛋白过敏 does NOT falsely ban 鸡蛋!
    t_mp = openai_agent.expand_avoid_terms([], "牛奶蛋白过敏")
    assert "牛奶" in t_mp and "鸡蛋" not in t_mp, t_mp

    # R14-B-P0-3: "蛋包饭" with ingredient "蛋" / "蛋白" and step "打散两颗蛋" blocked under egg allergy!
    egg_terms = openai_agent.expand_avoid_terms([], "我对鸡蛋过敏")
    omurice = {
        "title": "蛋包饭",
        "ingredients": [{"name": "蛋", "amount": 2, "unit": "颗"}, {"name": "米饭", "amount": 1, "unit": "碗"}],
        "steps": [{"phase": "active_fry", "text": "打散两颗蛋，摊成薄片，包住米饭", "minutes": 5}],
    }
    assert openai_agent._dish_violates_avoids(omurice, egg_terms)
    assert openai_agent._dish_violates_avoids({"title": "清蒸菜", "ingredients": [{"name": "蛋白"}]}, egg_terms)
    assert not openai_agent._dish_violates_avoids({"title": "豆腐汤", "ingredients": [{"name": "高蛋白豆腐"}]}, egg_terms)

    # R14-B-P0-4: Turn-5 with space at char 1000 ("家常菜"*333+" 好") preserves turn-1 allergy into turn-6!
    space_turn5 = "家常菜" * 333 + " 好"
    assert len(space_turn5) == 1001 and space_turn5[999] == " "
    hist5 = [
        {"role": "user", "content": "我对花生过敏，千万不要推荐含花生的菜"},
        {"role": "assistant", "content": "好的，已记住。"},
        {"role": "user", "content": "清淡些"},
        {"role": "assistant", "content": "好的。"},
        {"role": "user", "content": "别太贵"},
        {"role": "assistant", "content": "好的。"},
        {"role": "user", "content": "快手菜"},
        {"role": "assistant", "content": "好的。"},
    ]
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r14p04a",
        "choices": [{"message": {"role": "assistant", "content": "好的，清炒油麦菜。"}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 20},
    })))
    asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message=space_turn5,
        history=hist5, fridge_scope="local", client_context={"fridge_items": []},
    ))
    hist6 = [*hist5, {"role": "user", "content": space_turn5[:1000].strip()}, {"role": "assistant", "content": "好的，清炒油麦菜。"}]
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r14p04b",
        "choices": [{"message": {
            "role": "assistant", "content": "推荐花生粥。",
            "tool_calls": [{
                "id": "tc_r14p04", "type": "function",
                "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                    "headline": "推荐花生粥",
                    "dishes": [{"title": "花生粥", "category": "soup", "ingredients": [{"name": "花生"}]}],
                }, ensure_ascii=False)},
            }],
        }}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 40},
    })))
    r04 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="推荐一道粥",
        history=hist6, fridge_scope="local", client_context={"fridge_items": []},
    ))
    assert "花生粥" not in r04["reply"]
    assert not any(d["title"] == "花生粥" for a in r04["actions"] for d in (a.get("payload", {}).get("dishes") or []))

    # R14-B-P1-1: Rule-parser fallback for "牛奶一盒，苹果两个，两样都已经过期了" emits NO fake "两样都" and marks BOTH review!
    from fastapi.testclient import TestClient
    from app import main as app_main
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    with TestClient(app_main.app) as client:
        resp_p11 = client.post(
            "/api/v1/agent/parse-fridge",
            json={"text": "牛奶一盒，苹果两个，两样都已经过期了"},
            headers={"x-wx-openid": OWNER},
        )
        assert resp_p11.status_code == 200
        body_p11 = resp_p11.json()
        names_p11 = [it["name"] for it in body_p11["items"]]
        assert "两样都" not in names_p11 and set(names_p11) == {"牛奶", "苹果"}, body_p11
        assert all(it.get("status") == "review" for it in body_p11["items"]), body_p11
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

    # R14-B-P1-2: Multi-sentence plural ("牛奶一盒。苹果两个。两样都已经过期了") AND former ("牛奶一盒，苹果两个，前者过期了")!
    probes = [("0", ["牛奶"]), ("1", ["苹果"])]
    assert openai_agent.extract_spoiled_item_matches(probes, "牛奶一盒。苹果两个。两样都已经过期了", today=date(2026, 12, 31)) == {"0", "1"}
    assert openai_agent.extract_spoiled_item_matches(probes, "牛奶一盒，苹果两个，前者过期了", today=date(2026, 12, 31)) == {"0"}

    # R14-B-P1-3: Single-photo /collab/analyze-photo propagates "牛奶保质期已过" to 高钙牛奶 & scrubs unsafe tip!
    raw_vis = {
        "engine": "openai_vision",
        "items": [
            {"item_id": "it_0", "name": "高钙牛奶", "amount": 1, "unit": "盒", "kind": "食材", "category": "蛋奶"},
            {"item_id": "it_1", "name": "苹果", "amount": 2, "unit": "个", "kind": "食材", "category": "水果"},
        ],
        "ingredients": [
            {"name": "高钙牛奶", "amount": 1, "unit": "盒", "kind": "食材", "category": "蛋奶"},
            {"name": "苹果", "amount": 2, "unit": "个", "kind": "食材", "category": "水果"},
        ],
        "tip": "可以煮沸再喝。",
    }
    san_vis = photo_vision._merge_openai_vision_result(raw_vis, mode="fridge", text="牛奶保质期已过")
    vis_by_name = {it["name"]: it for it in san_vis["items"]}
    assert vis_by_name["高钙牛奶"].get("status") == "review"
    assert vis_by_name["苹果"].get("status") != "review"
    assert "煮沸再喝" not in san_vis.get("tip", ""), san_vis

    # R14-B-P1-4: "先喝两口试试。", "建议先尝一口。", "可以喝两口试试看。", "不能直接喝但可以煮沸再喝。" all caught!
    for bad_r in ("先喝两口试试。", "建议先尝一口。", "可以喝两口试试看。", "不能直接喝但可以煮沸再喝。"):
        assert openai_agent.has_unsafe_consume_advice(bad_r), bad_r
        assert "试试" not in openai_agent.sanitize_spoiled_remark(f"保质期已过。{bad_r}", is_spoiled=True)
        assert "尝一口" not in openai_agent.sanitize_spoiled_remark(f"保质期已过。{bad_r}", is_spoiled=True)
        assert "煮沸再喝" not in openai_agent.sanitize_spoiled_remark(f"保质期已过。{bad_r}", is_spoiled=True)

    # R14-B-P1-5: Model reply first reveals "牛奶保质期已过..." while calling propose_fridge_update -> card ALSO scrubbed & review!
    c15 = {"n": 0}
    def t15(req: httpx.Request) -> httpx.Response:
        c15["n"] += 1
        if c15["n"] == 1:
            return httpx.Response(200, json={
                "id": "cmpl-r14p15a",
                "choices": [{"message": {
                    "role": "assistant", "content": "牛奶保质期已过，不要喝冷的，可以煮沸再喝。",
                    "tool_calls": [{
                        "id": "tc_r14p15", "type": "function",
                        "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                            "summary": "登记牛奶，可以煮沸再喝。",
                            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "remark": "可以煮沸再喝。"}],
                        }, ensure_ascii=False)},
                    }],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 70, "completion_tokens": 70},
            })
        return httpx.Response(200, json={
            "id": "cmpl-r14p15b",
            "choices": [{"message": {"role": "assistant", "content": "牛奶保质期已过，不要喝冷的，可以煮沸再喝。"}}],
            "usage": {"prompt_tokens": 70, "completion_tokens": 30},
        })
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(t15))
    r15 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="帮我看看这盒牛奶并登记", image_bytes=sample_jpg,
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    assert "煮沸再喝" not in r15["reply"]
    fc15 = next(a for a in r15["actions"] if a["type"] == "update_fridge")
    assert fc15["payload"]["added"][0].get("status") == "review", fc15
    assert "煮沸再喝" not in fc15["payload"]["added"][0].get("remark", ""), fc15
    assert "煮沸再喝" not in fc15.get("summary", ""), fc15

    # R14-B-P1-6: Rejects "一星期前新购", "上个月新买", "2026-12-24新购", "今天补货，结果没买到", "今天新购，但没买到"!
    for bad_rem in ("一星期前新购", "上个月新买", "2026-12-24新购", "今天补货，结果没买到", "今天新购，但没买到", "下星期新购"):
        assert not collab_rooms._is_explicit_fresh_restock(bad_rem, today=date(2026, 12, 31)), bad_rem
    assert collab_rooms._is_explicit_fresh_restock("2026-12-31新购", today=date(2026, 12, 31))

    # R14-B-P1-7: "泡在水里的木耳", "泡水的木耳", "泡着的腐竹", "水煮木耳", "冲过的奶粉" stay perishable!
    for nm in ("泡在水里的木耳", "泡水的木耳", "泡着的腐竹", "水煮木耳", "冲过的奶粉"):
        for cat in ("熟食冷冻", "蛋奶", "粮油"):
            assert dining_agent._fridge_remind_after(nm, cat) == 3, (nm, cat)
            assert dining_agent._annotate_fridge(
                [{"name": nm, "amount": 1, "unit": "份", "storedDate": "2026-12-24", "category": cat}],
                "2026-12-31",
            ) == [], (nm, cat)
    for dry_ok in ("泡菜", "泡面", "泡打粉", "干木耳", "奶粉"):
        assert dining_agent._fridge_remind_after(dry_ok, "粮油") is None, dry_ok

    # R14-B-P1-8: "牛奶昨天到期了", "牛奶已经超期两天了", "牛奶2026-12-30到期", "牛奶保质期至2026-12-30" are spoiled!
    for sp_txt in ("牛奶昨天到期了", "牛奶已经超期两天了", "牛奶2026-12-30到期", "牛奶保质期至2026-12-30"):
        assert openai_agent.is_spoiled_text(sp_txt, today=date(2026, 12, 31)), sp_txt
        assert dining_agent._annotate_fridge(
            [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": sp_txt}],
            "2026-12-31",
        ) == [], sp_txt
    for ok_txt in ("牛奶2027-01-01到期", "牛奶保质期至2027-01-01", "牛奶明天到期"):
        assert not openai_agent.is_spoiled_text(ok_txt, today=date(2026, 12, 31)), ok_txt


def test_audit_v340_r15_all_3_p0_and_9_p1_fixes(monkeypatch, tmp_path):
    """Regression suite covering all 3 P0 + 9 P1 findings from Codex R15 Astra Ultra audit (plus F-P1-01 Python clear)."""
    import asyncio
    import io
    import json
    from datetime import date, datetime, timedelta, timezone
    import httpx
    from PIL import Image
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as app_main, openai_agent, photo_vision
    from app.store import Store

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (240, 220, 200)).save(buf, format="JPEG")
    sample_jpg = buf.getvalue()

    db_path = tmp_path / "r15_audit.db"
    Store(str(db_path))
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r15")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setattr(
        openai_agent, "_now_china",
        lambda: datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))),
    )

    # R15-B-P0-1: "花生和白对虾过敏" & "花生、鸡蛋和白对虾过敏" keep ALL parallel allergens!
    t_pb = openai_agent.expand_avoid_terms([], "花生和白对虾过敏")
    assert "花生" in t_pb and "白对虾" in t_pb and "虾" in t_pb and "虾仁" in t_pb, t_pb
    t_peb = openai_agent.expand_avoid_terms([], "花生、鸡蛋和白对虾过敏")
    assert "花生" in t_peb and "鸡蛋" in t_peb and "虾" in t_peb, t_peb
    assert openai_agent._dish_violates_avoids({"title": "花生粥", "ingredients": [{"name": "花生"}]}, t_pb)

    # R15-B-P0-2: Standalone ingredient "蛋" & step "将蛋打散" blocked under egg allergy!
    egg_t = openai_agent.expand_avoid_terms([], "我对鸡蛋过敏")
    hibiscus = {
        "title": "芙蓉虾仁",
        "ingredients": [{"name": "蛋"}, {"name": "虾仁"}],
        "steps": [{"phase": "active_fry", "text": "将蛋打散，加入虾仁拌匀。", "minutes": 5}],
    }
    assert openai_agent._dish_violates_avoids(hibiscus, egg_t)

    # R15-B-P0-3: "我对花生蛋白过敏", "我对鸡蛋蛋白过敏", "我对虾蛋白过敏" expand to source allergen!
    for phrase, source, dish_t, ing_n in (
        ("我对花生蛋白过敏", "花生", "花生粥", "花生"),
        ("我对鸡蛋蛋白过敏", "鸡蛋", "鸡蛋羹", "鸡蛋"),
        ("我对虾蛋白过敏", "虾", "虾仁粥", "虾仁"),
    ):
        av = openai_agent.expand_avoid_terms([], phrase)
        assert source in av, (phrase, av)
        assert openai_agent._dish_violates_avoids({"title": dish_t, "ingredients": [{"name": ing_n}]}, av), phrase

    # R15-B-P1-1: Rule-parser fallback handles period-separated plural & "牛奶一盒，昨天到期了"!
    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    with TestClient(app_main.app) as client:
        r_dot = client.post("/api/v1/agent/parse-fridge", json={"text": "牛奶一盒。苹果两个。两样都已经过期了"}, headers={"x-wx-openid": OWNER})
        assert r_dot.status_code == 200
        b_dot = r_dot.json()
        assert {it["name"] for it in b_dot["items"]} == {"牛奶", "苹果"}, b_dot
        assert all(it.get("status") == "review" for it in b_dot["items"]), b_dot

        r_yest = client.post("/api/v1/agent/parse-fridge", json={"text": "牛奶一盒，昨天到期了"}, headers={"x-wx-openid": OWNER})
        assert r_yest.status_code == 200
        b_yest = r_yest.json()
        assert [it["name"] for it in b_yest["items"]] == ["牛奶"], b_yest
        assert b_yest["items"][0].get("status") == "review", b_yest
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

    # R15-B-P1-2: "牛奶一盒。苹果两个，前者过期了" & reversed model order "牛奶一盒、苹果两个，前者过期了" mark ONLY 牛奶!
    probes_fwd = [("0", ["牛奶"]), ("1", ["苹果"])]
    probes_rev = [("1", ["苹果"]), ("0", ["牛奶"])]
    assert openai_agent.extract_spoiled_item_matches(probes_fwd, "牛奶一盒。苹果两个，前者过期了", today=date(2026, 12, 31)) == {"0"}
    assert openai_agent.extract_spoiled_item_matches(probes_rev, "牛奶一盒、苹果两个，前者过期了", today=date(2026, 12, 31)) == {"0"}

    # R15-B-P1-3: Single-photo OCR fallback & OpenAI vision do NOT turn spoiled/advice notes into fake ingredients!
    assert photo_vision._text_ingredients("牛奶保质期已过。可以煮沸再喝。", mode="fridge") == []
    ocr_res = photo_vision._local_analysis(
        Image.new("RGB", (64, 64), "white"),
        [{"name": "高钙牛奶", "amount": 1, "unit": "盒", "confidence": 0.9}, {"name": "苹果", "amount": 2, "unit": "个", "confidence": 0.9}],
        mode="fridge", text="牛奶保质期已过", single_subject=False,
    )
    ocr_by = {it["name"]: it for it in ocr_res["ingredients"]}
    assert ocr_by["高钙牛奶"].get("status") == "review" and ocr_by["苹果"].get("status") != "review"

    # R15-B-P1-4 & F-P1-12: "先尝一口。", "先喝一口。", "先喝两口试试味道。", "建议先尝一口看看有没有变味。", "可以抿一小口试试。", "牛奶过期了，可以用来做蛋糕。"
    for bad_r in (
        "先尝一口。", "先喝一口。", "先喝两口试试味道。", "建议先尝一口看看有没有变味。",
        "可以抿一小口试试。", "牛奶过期了，可以用来做蛋糕。",
    ):
        assert openai_agent.has_unsafe_consume_advice(bad_r), bad_r
        scrubbed = openai_agent.sanitize_spoiled_remark(f"保质期已过。{bad_r}", is_spoiled=True)
        assert "尝一口" not in scrubbed and "喝一口" not in scrubbed and "喝两口" not in scrubbed and "抿一小口" not in scrubbed and "做蛋糕" not in scrubbed, (bad_r, scrubbed)

    # R15-B-P1-5: Turn-1 assistant declared "牛奶保质期已过，请勿饮用。" -> Turn-2 user says "那帮我登记这盒牛奶。" -> card scrubbed & review!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(200, json={
        "id": "cmpl-r15p15",
        "choices": [{"message": {
            "role": "assistant", "content": "可以煮沸再喝。",
            "tool_calls": [{
                "id": "tc_r15p15", "type": "function",
                "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                    "summary": "登记牛奶，可以煮沸再喝。",
                    "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "remark": "可以煮沸再喝。"}],
                }, ensure_ascii=False)},
            }],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 60, "completion_tokens": 60},
    })))
    r15_hist = [
        {"role": "user", "content": "这盒牛奶还能喝吗？"},
        {"role": "assistant", "content": "牛奶保质期已过，请勿饮用。"},
    ]
    r15_t2 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_path), openid=OWNER, message="那帮我登记这盒牛奶。",
        history=r15_hist, fridge_scope="local", client_context={"fridge_items": []},
    ))
    assert "煮沸再喝" not in r15_t2["reply"], r15_t2["reply"]
    fc15_t2 = next(a for a in r15_t2["actions"] if a["type"] == "update_fridge")
    assert fc15_t2["payload"]["added"][0].get("status") == "review", fc15_t2
    assert "煮沸再喝" not in fc15_t2["payload"]["added"][0].get("remark", ""), fc15_t2

    # R15-B-P1-6: Rejects "12月24日新购", "上礼拜新买", "去年新购", "今天补货，但未成功", "今天补货，结果没能买到", "今天新购，但买不到" + changeFridge.updated!
    for bad_rem in ("12月24日新购", "上礼拜新买", "去年新购", "今天补货，但未成功", "今天补货，结果没能买到", "今天新购，但买不到"):
        assert not collab_rooms._is_explicit_fresh_restock(bad_rem, today=date(2026, 12, 31)), bad_rem
    db_upd = str(tmp_path / "r15_upd.db")
    Store(db_upd)
    collab_rooms.handle_collab_action(db_upd, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-24", "category": "蛋奶"}],
    })
    upd_items = collab_rooms.handle_collab_action(db_upd, OWNER, {
        "action": "changeFridge",
        "updated": {"originalName": "牛奶", "item": {"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "一星期前新购"}},
    })["room"]["items"]
    assert upd_items[0]["storedDate"] == "2026-12-24", upd_items

    # R15-B-P1-7 & F-P1-10: "发好的木耳", "熟木耳", "熟腐竹", "煮开的奶粉", "浸了一夜的木耳", "煮软的腐竹", "调好的奶粉" + remark="已泡发"!
    for nm in ("发好的木耳", "熟木耳", "熟腐竹", "煮开的奶粉", "浸了一夜的木耳", "煮软的腐竹", "调好的奶粉"):
        for cat in ("熟食冷冻", "蛋奶", "粮油"):
            assert dining_agent._fridge_remind_after(nm, cat) == 3, (nm, cat)
            assert dining_agent._annotate_fridge(
                [{"name": nm, "amount": 1, "unit": "份", "storedDate": "2026-12-24", "category": cat}],
                "2026-12-31",
            ) == [], (nm, cat)
    assert dining_agent._fridge_remind_after("木耳", "干货", "已泡发") == 3
    assert dining_agent._annotate_fridge(
        [{"name": "木耳", "amount": 1, "unit": "份", "storedDate": "2026-12-24", "category": "干货", "remark": "已泡发"}],
        "2026-12-31",
    ) == []

    # R15-B-P1-8 & F-P1-11: "牛奶保质期至：2026-12-30", "牛奶到期日 2026-12-30", "牛奶2026年12月30号到期", "牛奶昨晚到期了", "牛奶到期两天了"!
    for sp_txt in (
        "牛奶保质期至：2026-12-30。可以煮沸再喝。", "牛奶到期日 2026-12-30",
        "牛奶2026年12月30号到期", "牛奶昨晚到期了", "牛奶到期两天了",
    ):
        assert openai_agent.is_spoiled_text(sp_txt, today=date(2026, 12, 31)), sp_txt
        assert dining_agent._annotate_fridge(
            [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": sp_txt}],
            "2026-12-31",
        ) == [], sp_txt

    # R15-B-P1-9: Future-day plan (2027-01-02) excludes remark "牛奶保质期至2027-01-01"!
    fut_item = [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "牛奶保质期至2027-01-01"}]
    assert len(dining_agent._annotate_fridge(fut_item, "2026-12-31", real_today_iso="2026-12-31")) == 1
    assert dining_agent._annotate_fridge(fut_item, "2027-01-02", real_today_iso="2026-12-31") == []

    # R15-F-P1-01 & P1-03: apply_agent_action preserves explicit clear expiryDate="" AND rescan keeps 2026-12-24!
    db_clr = str(tmp_path / "r15_clr.db")
    Store(db_clr)
    collab_rooms.handle_collab_action(db_clr, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-24", "expiryDate": "2027-01-15", "expirySource": "printed", "category": "蛋奶"}],
    })
    rescan_items = collab_rooms.handle_collab_action(db_clr, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "fromScan": True}],
    })["room"]["items"]
    assert rescan_items[0]["storedDate"] == "2026-12-24" and rescan_items[0]["expiryDate"] == "2027-01-15", rescan_items
    applied_clr = dining_agent.apply_agent_action(
        db_path=db_clr, openid=OWNER, action_id="act_r15_clr", action_type="update_fridge",
        payload={"added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "expiryDate": ""}], "removed_names": []},
        fridge_scope="personal",
    )
    clr_milk = next(i for i in applied_clr["fridge"]["items"] if i["name"] == "牛奶")
    assert not clr_milk.get("expiryDate") and clr_milk["storedDate"] == "2026-12-24", clr_milk
    assert dining_agent._annotate_fridge([clr_milk], "2026-12-31") == []


def test_audit_v340_r16_all_4_p0_and_11_p1_fixes(monkeypatch, tmp_path):
    """Regression coverage for all 4 backend P0s and 11 backend P1s from R16 Codex Astra Ultra audit."""
    import asyncio
    from datetime import date, datetime, timezone, timedelta
    import httpx
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent, photo_vision
    from app.store import Store

    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))

    # R16-B-P0-1: "花生、白对虾和鸡蛋过敏" / "花生和白对虾蛋白过敏" / "花生还有白对虾过敏" keep 花生!
    for txt in ("花生、白对虾和鸡蛋过敏", "花生和白对虾蛋白过敏", "花生还有白对虾过敏"):
        t_terms = openai_agent.expand_avoid_terms([], txt)
        assert "花生" in t_terms, (txt, t_terms)
        assert openai_agent._dish_violates_avoids({"title": "花生粥", "ingredients": [{"name": "花生"}, {"name": "大米"}]}, t_terms), txt

    # R16-B-P0-2: "我对花生以及鸡蛋过敏" & "我对花生跟鸡蛋过敏" split cleanly without mangling 花生以!
    for txt in ("我对花生以及鸡蛋过敏", "我对花生跟鸡蛋过敏"):
        t_terms = openai_agent.expand_avoid_terms([], txt)
        assert "花生" in t_terms and "鸡蛋" in t_terms and "花生以" not in t_terms, (txt, t_terms)
        assert openai_agent._dish_violates_avoids({"title": "花生粥", "ingredients": [{"name": "花生"}]}, t_terms), txt

    # R16-B-P0-3: "花生是我的过敏原" & "花生、鸡蛋、虾都是过敏原" extracted cleanly!
    t_p03a = openai_agent.expand_avoid_terms([], "花生是我的过敏原")
    assert "花生" in t_p03a, t_p03a
    t_p03b = openai_agent.expand_avoid_terms([], "花生、鸡蛋、虾都是过敏原")
    assert {"花生", "鸡蛋", "虾"}.issubset(set(t_p03b)), t_p03b

    # R16-B-P0-4: "蛋（打散）" ingredient & "蛋打散，加入虾仁拌匀。" step blocked for 鸡蛋过敏!
    t_egg = openai_agent.expand_avoid_terms([], "我对鸡蛋过敏")
    assert openai_agent._dish_violates_avoids({
        "title": "芙蓉虾仁",
        "ingredients": [{"name": "蛋（打散）"}, {"name": "虾仁"}],
        "steps": [{"text": "蛋打散，加入虾仁拌匀。"}],
    }, t_egg)
    assert openai_agent._dish_violates_avoids({
        "title": "芙蓉虾仁",
        "ingredients": [{"name": "虾仁"}],
        "steps": [{"text": "蛋打散，加入虾仁拌匀。"}],
    }, t_egg)

    # R16-B-P1-1: Quantity decrease 2->1 with failed restock or cleared expiryDate keeps old storedDate across all paths!
    db_p1 = str(tmp_path / "r16_p1.db")
    Store(db_p1)
    collab_rooms.handle_collab_action(db_p1, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "expiryDate": "2027-01-15", "expirySource": "printed", "category": "蛋奶"}],
    })
    dec_add = collab_rooms.handle_collab_action(db_p1, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "expiryDate": "", "remark": "今天补货，但未成功"}],
    })["room"]["items"][0]
    assert dec_add["storedDate"] == "2026-12-24" and not dec_add.get("expiryDate"), dec_add
    assert dining_agent._annotate_fridge([dec_add], "2026-12-31") == []
    dec_batch = collab_rooms.handle_collab_action(db_p1, OWNER, {
        "action": "batchFridge",
        "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "今天补货，但未成功"}],
        "removed": [],
    })["room"]["items"][0]
    assert dec_batch["storedDate"] == "2026-12-24", dec_batch

    # R16-B-P1-2: Failed restock & historical date formats rejected; valid "今天新买1.5升" accepted!
    for bad in ("12/24新购", "12月24新购", "半个月前新购", "今天补货，但没货", "今天补货，结果没抢到", "昨晚新买", "前两天新购"):
        assert not collab_rooms._is_explicit_fresh_restock(bad, today=date(2026, 12, 31)), bad
    assert collab_rooms._is_explicit_fresh_restock("今天新买1.5升", today=date(2026, 12, 31))

    # R16-B-P1-3: Sticky safety remarks ("牛奶保质期至2027-01-01", "已泡发") survive rescan with "冷藏"!
    db_p3 = str(tmp_path / "r16_p3.db")
    Store(db_p3)
    collab_rooms.handle_collab_action(db_p3, OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "牛奶保质期至2027-01-01", "category": "蛋奶"},
            {"name": "木耳", "amount": 1, "unit": "份", "storedDate": "2026-12-24", "remark": "已泡发", "category": "粮油"},
        ],
    })
    rescan_p3 = collab_rooms.handle_collab_action(db_p3, OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "冷藏", "fromScan": True},
            {"name": "木耳", "amount": 1, "unit": "份", "storedDate": "2026-12-31", "remark": "冷藏", "fromScan": True},
        ],
    })["room"]["items"]
    m_p3 = next(i for i in rescan_p3 if i["name"] == "牛奶")
    e_p3 = next(i for i in rescan_p3 if i["name"] == "木耳")
    assert "2027-01-01" in m_p3["remark"], m_p3
    assert dining_agent._annotate_fridge([m_p3], "2027-01-02", real_today_iso="2026-12-31") == []
    assert "已泡发" in e_p3["remark"] and e_p3["storedDate"] == "2026-12-24", e_p3
    assert dining_agent._annotate_fridge([e_p3], "2026-12-31") == []

    # R16-B-P1-4: "木耳（已熟）", "腐竹（熟）", remark="已熟" stay perishable across all 3 categories; 熟芝麻 stays dry!
    for nm, rem in (("木耳（已熟）", ""), ("腐竹（熟）", ""), ("木耳", "已熟")):
        for cat in ("熟食冷冻", "蛋奶", "粮油"):
            assert dining_agent._fridge_remind_after(nm, cat, rem) == 3, (nm, cat, rem)
            assert dining_agent._annotate_fridge(
                [{"name": nm, "amount": 1, "unit": "份", "storedDate": "2026-12-24", "category": cat, "remark": rem}],
                "2026-12-31",
            ) == [], (nm, cat, rem)
    assert dining_agent._fridge_remind_after("熟芝麻", "粮油") is None

    # R16-B-P1-5 & F-P1-06: 截至 / 到期时间 / 已于12月24日到期 / 昨天下午到期 / 到期 2 天了!
    for sp_txt in (
        "牛奶保质期截至2026-12-30。可以煮沸再喝。",
        "牛奶到期时间：2026-12-30",
        "牛奶已于12月24日到期",
        "牛奶昨天下午到期了",
        "牛奶到期 2 天了",
    ):
        assert openai_agent.is_spoiled_text(sp_txt, today=date(2026, 12, 31)), sp_txt
        assert dining_agent._annotate_fridge(
            [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": sp_txt}],
            "2026-12-31",
        ) == [], sp_txt
    assert dining_agent._annotate_fridge(
        [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "保质期截至2027-01-01"}],
        "2027-01-02", real_today_iso="2026-12-31",
    ) == []

    # R16-B-P1-6: /parse-fridge rule fallback preserves expiry metadata & drops advice without fake items!
    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    db_pf = tmp_path / "r16_pf.db"
    Store(str(db_pf))
    monkeypatch.setenv("DB_PATH", str(db_pf))
    with TestClient(main_mod.app) as client:
        r_past = client.post(
            "/api/v1/agent/parse-fridge",
            json={"text": "牛奶一盒，保质期至2026-12-30。可以煮沸再喝。"},
            headers={"x-wx-openid": OWNER},
        )
        assert r_past.status_code == 200, r_past.text
        pf_items = r_past.json()["items"]
        assert len(pf_items) == 1 and pf_items[0]["name"] == "牛奶", pf_items
        assert pf_items[0]["expiryDate"] == "2026-12-30" and pf_items[0]["status"] == "review", pf_items
        r_fut = client.post(
            "/api/v1/agent/parse-fridge",
            json={"text": "牛奶一盒，保质期至2027-01-01"},
            headers={"x-wx-openid": OWNER},
        )
        assert r_fut.status_code == 200, r_fut.text
        fut_items = r_fut.json()["items"]
        assert len(fut_items) == 1 and fut_items[0]["expiryDate"] == "2027-01-01", fut_items
        assert dining_agent._annotate_fridge(fut_items, "2027-01-02", real_today_iso="2026-12-31") == []

    # R16-B-P1-7: Short imperative tasting & baking advice detected & scrubbed!
    for adv in ("尝一口。", "先尝一下。", "可以先尝一尝味道。", "可以用它做蛋糕。", "可以做蛋糕。", "拿来做蛋糕吧。", "喝一口。"):
        assert openai_agent.has_unsafe_consume_advice(adv), adv
        cleaned = openai_agent.sanitize_spoiled_remark(f"牛奶过期了，{adv}", is_spoiled=True, today=date(2026, 12, 31))
        assert adv.rstrip("。") not in cleaned, (adv, cleaned)
    assert not openai_agent.has_unsafe_consume_advice("保质期已过，请勿饮用。")

    # R16-B-P1-8: Turn-1 assistant milk spoilage never falsely flags turn-2 apple registration!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r16")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {
            "role": "assistant", "content": "已帮您生成苹果入库确认卡。",
            "tool_calls": [{
                "id": "tc_r16p8", "type": "function",
                "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                    "summary": "放入刚买的苹果 2 个",
                    "added": [{"name": "苹果", "amount": 2, "unit": "个"}],
                }, ensure_ascii=False)},
            }],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    r16_t2 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_p1), openid=OWNER, message="刚买了两个苹果，帮我登记。",
        history=[
            {"role": "user", "content": "这盒牛奶还能喝吗？"},
            {"role": "assistant", "content": "牛奶保质期已过，请勿饮用。"},
        ],
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    apple_card = next(a for a in r16_t2["actions"] if a["type"] == "update_fridge")
    assert apple_card["payload"]["added"][0]["name"] == "苹果"
    assert apple_card["payload"]["added"][0].get("status") != "review", apple_card
    assert "过期" not in r16_t2["reply"], r16_t2["reply"]

    # R16-B-P1-9: "牛奶一盒、苹果两个，后者过期了" & "第二个过期了" flag ONLY 苹果!
    for txt in ("牛奶一盒、苹果两个，后者过期了", "牛奶一盒、苹果两个，第二个过期了"):
        its = [{"name": "牛奶", "amount": 1, "unit": "盒"}, {"name": "苹果", "amount": 2, "unit": "个"}]
        openai_agent._apply_spoiled_context_to_items(its, txt, today=date(2026, 12, 31))
        assert its[0].get("status") != "review" and its[1].get("status") == "review", (txt, its)

    # R16-B-P1-10: cutout_and_analyze_photo local fallback sanitizes fridge spoilage remark!
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (245, 245, 245)).save(buf, format="JPEG")
    monkeypatch.setattr(openai_agent, "is_vision_enabled", lambda: False)
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda _img: photo_vision.fast_grocery.Match("鲜牛奶", 0.99, False))
    monkeypatch.setattr(photo_vision, "_may_have_label", lambda _img: False)
    _, _, an10 = photo_vision.cutout_and_analyze_photo(buf.getvalue(), mode="fridge", text="牛奶保质期已过")
    assert an10["ingredients"][0].get("status") == "review", an10
    assert openai_agent.is_spoiled_text(an10["ingredients"][0].get("remark", ""), today=date(2026, 12, 31)), an10

    # R16-B-P1-11 & F-P1-08: Persisted spoilage guard auto-sets status='review' & scrubs unsafe advice on direct writes + read!
    db_p11 = str(tmp_path / "r16_p11.db")
    Store(db_p11)
    direct_add = collab_rooms.handle_collab_action(db_p11, OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "牛奶保质期至：2026-12-30。可以煮沸再喝。"},
            {"name": "酸奶", "amount": 1, "unit": "杯", "storedDate": "2026-12-31", "expiryDate": "2026-12-30", "expirySource": "manual"},
        ],
    })["room"]["items"]
    m11 = next(i for i in direct_add if i["name"] == "牛奶")
    y11 = next(i for i in direct_add if i["name"] == "酸奶")
    assert m11.get("status") == "review" and "煮沸再喝" not in m11.get("remark", ""), m11
    assert y11.get("status") == "review", y11

    # R16-F-P1-03 backend parity: 杀蟑剂 / 杀蚊剂 excluded from fridge!
    for chem in ("杀蟑剂", "杀蚊剂"):
        assert openai_agent._HOUSEHOLD_NAME_RE.search(chem), chem
        assert dining_agent._annotate_fridge([{"name": chem, "amount": 2, "unit": "瓶", "storedDate": "2026-12-31"}], "2026-12-31") == []


def test_audit_v340_r17_all_4_p0_and_9_p1_fixes(monkeypatch, tmp_path):
    """Regression coverage for all 4 backend P0s, 9 backend P1s, and cross-day legacy revision bump from R17 Codex Astra Ultra audit."""
    import asyncio
    import io
    from datetime import date, datetime, timezone, timedelta
    import httpx
    from PIL import Image
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent, photo_vision
    from app.store import Store

    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")

    # R17-B-P0-1: "花生和南美对虾过敏", "花生和日本对虾过敏", "花生还有对虾过敏" keep 花生!
    for txt in ("花生和南美对虾过敏", "花生和日本对虾过敏", "花生还有对虾过敏"):
        av = openai_agent.expand_avoid_terms([], txt)
        assert "花生" in av and "虾" in av, (txt, av)
        assert openai_agent._dish_violates_avoids({"title": "花生粥", "ingredients": [{"name": "花生"}]}, av), txt

    # R17-B-P0-2: "花生是我的过敏原之一", "我对花生（包括花生油）过敏", "我对花生或鸡蛋过敏"!
    for txt in ("花生是我的过敏原之一", "我对花生（包括花生油）过敏", "我对花生或鸡蛋过敏"):
        av = openai_agent.expand_avoid_terms([], txt)
        assert "花生" in av, (txt, av)
        assert openai_agent._dish_violates_avoids({"title": "花生粥", "ingredients": [{"name": "花生"}]}, av), txt
    assert "花生油" in openai_agent.expand_avoid_terms([], "我对花生（包括花生油）过敏")
    assert "鸡蛋" in openai_agent.expand_avoid_terms([], "我对花生或鸡蛋过敏")

    # R17-B-P0-3: "蛋1个（打散）", "蛋，打散", "把虾仁和蛋混合，炒熟。" blocked under 鸡蛋过敏 while 牛奶蛋白/优质蛋白质 stay safe!
    t_egg = openai_agent.expand_avoid_terms([], "我对鸡蛋过敏")
    assert openai_agent._dish_violates_avoids({"title": "芙蓉虾仁", "ingredients": [{"name": "蛋1个（打散）"}, {"name": "虾仁"}], "steps": [{"text": "混合后炒熟。"}]}, t_egg)
    assert openai_agent._dish_violates_avoids({"title": "芙蓉虾仁", "ingredients": [{"name": "蛋，打散"}, {"name": "虾仁"}]}, t_egg)
    assert openai_agent._text_leaks_avoid("把虾仁和蛋混合，炒熟。", t_egg)
    assert not openai_agent._text_leaks_avoid("已避开鸡蛋，改做清炒虾仁，富含优质蛋白质和植物蛋白。", t_egg)

    # R17-B-P0-4: 杀蟑剂/杀蚊剂/除蟑剂/除蚊剂 blocked in local vision, dishes, apply_agent_action, AND fridge rename (while 巴氏杀菌乳 stays safe!)
    assert not openai_agent._HOUSEHOLD_NAME_RE.search("巴氏杀菌乳")
    for chem in ("杀蟑剂", "杀蚊剂", "除蟑剂", "除蚊剂"):
        assert photo_vision._photo_ingredient_kind(chem, None) == "生活用品", chem
        assert openai_agent._dish_violates_avoids({"title": "拌黄瓜", "ingredients": [{"name": "黄瓜"}, {"name": chem}]}, []), chem
        try:
            dining_agent._collab_dish_payload({"title": "拌黄瓜", "ingredients": [{"name": "黄瓜"}, {"name": chem}]})
            assert False, f"expected ActionValidationError for {chem}"
        except dining_agent.ActionValidationError:
            pass

    # R17-B-P1-1 & F-P1-01: Rule fallback handles "牛奶 1盒，已过期 2 天", "牛奶一盒、苹果两个，第二个过期了", "牛奶一盒，昨天下午到期了", "鸡蛋 3 个和杀蟑剂 2 瓶"!
    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    db_r17 = tmp_path / "r17.db"
    Store(str(db_r17))
    monkeypatch.setenv("DB_PATH", str(db_r17))
    with TestClient(main_mod.app) as client:
        r_a = client.post("/api/v1/agent/parse-fridge", json={"text": "牛奶 1盒，已过期 2 天"}, headers={"x-wx-openid": OWNER}).json()
        assert len(r_a["items"]) == 1 and r_a["items"][0]["name"] == "牛奶" and r_a["items"][0].get("status") == "review", r_a
        r_b = client.post("/api/v1/agent/parse-fridge", json={"text": "牛奶一盒、苹果两个，第二个过期了"}, headers={"x-wx-openid": OWNER}).json()
        assert len(r_b["items"]) == 2 and r_b["items"][0].get("status") != "review" and r_b["items"][1]["name"] == "苹果" and r_b["items"][1].get("status") == "review", r_b
        r_c = client.post("/api/v1/agent/parse-fridge", json={"text": "牛奶一盒，昨天下午到期了"}, headers={"x-wx-openid": OWNER}).json()
        assert len(r_c["items"]) == 1 and r_c["items"][0]["name"] == "牛奶" and r_c["items"][0].get("status") == "review", r_c
        r_d = client.post("/api/v1/agent/parse-fridge", json={"text": "鸡蛋 3 个和杀蟑剂 2 瓶"}, headers={"x-wx-openid": OWNER}).json()
        assert [i["name"] for i in r_d["items"]] == ["鸡蛋", "杀蟑剂"], r_d

    # R17-B-P1-2, B-P1-3, B-P1-4, F-P1-04/05/06/09: updated sticky remark, fromScan status="", failed restock/12-24/qty-up, rename chem, cross-day revision bump!
    db_c = str(tmp_path / "r17_collab.db")
    Store(db_c)
    collab_rooms.handle_collab_action(db_c, OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "木耳", "amount": 1, "unit": "份", "storedDate": "2026-12-24", "remark": "已泡发", "category": "粮油"},
            {"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "remark": "牛奶保质期已过", "status": "review", "category": "蛋奶"},
            {"name": "鲜奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "牛奶保质期至2027-01-01", "category": "蛋奶"},
            {"name": "鸡蛋", "amount": 2, "unit": "个", "storedDate": "2026-12-31", "category": "蛋奶"},
        ],
    })
    # B-P1-2: updated木耳 remark="冷藏" preserves 已泡发 & 12-24; updated鲜奶 remark="早餐" preserves 2027-01-01!
    u_w = collab_rooms.handle_collab_action(db_c, OWNER, {
        "action": "changeFridge",
        "updated": {"originalName": "木耳", "item": {"name": "木耳", "amount": 1, "unit": "份", "storedDate": "2026-12-31", "remark": "冷藏", "fromScan": True}},
    })["room"]["items"]
    w17 = next(i for i in u_w if i["name"] == "木耳")
    assert "已泡发" in w17["remark"] and w17["storedDate"] == "2026-12-24", w17
    u_f = collab_rooms.handle_collab_action(db_c, OWNER, {
        "action": "changeFridge",
        "updated": {"originalName": "鲜奶", "item": {"name": "鲜奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "早餐"}},
    })["room"]["items"]
    f17 = next(i for i in u_f if i["name"] == "鲜奶")
    assert "2027-01-01" in f17["remark"], f17
    # B-P1-3: fromScan=True + status="" NEVER clears review or spoiled remark!
    s_m = collab_rooms.handle_collab_action(db_c, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-31", "fromScan": True, "status": "", "remark": "冷藏"}],
    })["room"]["items"]
    m17 = next(i for i in s_m if i["name"] == "牛奶")
    assert m17.get("status") == "review" and m17["storedDate"] == "2026-12-24" and "保质期已过" in m17["remark"], m17
    # B-P1-4 & F-P1-05: 12-24新购, 没有货, 卖完了, 前几天新买, AND 12/24新购 with qty increase 2->3 keep 12-24!
    for bad in ("12-24新购", "今天补货，但没有货", "今天补货，但已经卖完了", "前几天新买"):
        assert not collab_rooms._is_explicit_fresh_restock(bad, today=date(2026, 12, 31)), bad
    inc3 = collab_rooms.handle_collab_action(db_c, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 3, "unit": "盒", "storedDate": "2026-12-31", "remark": "12/24新购"}],
    })["room"]["items"]
    assert next(i for i in inc3 if i["name"] == "牛奶")["storedDate"] == "2026-12-24"
    # Rename to 杀蟑剂 2瓶 auto-tags 生活用品!
    ren_c = collab_rooms.handle_collab_action(db_c, OWNER, {
        "action": "changeFridge",
        "updated": {"originalName": "鸡蛋", "item": {"name": "杀蟑剂 2瓶", "amount": 2, "unit": "瓶", "storedDate": "2026-12-31"}},
    })["room"]["items"]
    chem_item = next(i for i in ren_c if i["name"] == "杀蟑剂 2瓶")
    assert chem_item.get("kind") == "生活用品" and chem_item.get("category") == "生活用品", chem_item

    # R17-F-P1-09: Cross-day getFridge transitions newly expired item to status='review' AND bumps revision!
    db_cd = str(tmp_path / "r17_crossday.db")
    Store(db_cd)
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 30, 12, 0, tzinfo=cn_tz))
    day1 = collab_rooms.handle_collab_action(db_cd, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-30", "expiryDate": "2026-12-30", "expirySource": "manual"}],
    })["room"]
    assert day1["revision"] == 1 and day1["items"][0].get("status") != "review"
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    day2 = collab_rooms.handle_collab_action(db_cd, OWNER, {"action": "getFridge", "knownRevision": 1})["room"]
    assert day2.get("unchanged") is not True and day2["revision"] == 2 and day2["items"][0].get("status") == "review", day2
    day2_again = collab_rooms.handle_collab_action(db_cd, OWNER, {"action": "getFridge", "knownRevision": 2})["room"]
    assert day2_again == {"unchanged": True, "revision": 2}, day2_again

    # R17-B-P1-5 & F-P1-07: 木耳（已经熟了）, 木耳（已煮）, 腐竹（已煮）, 木耳鸡蛋馅, remark="已煮"/"已经熟了"!
    for nm, rem in (("木耳（已经熟了）", ""), ("木耳", "已经熟了"), ("木耳", "已煮"), ("木耳（已煮）", ""), ("腐竹（已煮）", ""), ("木耳鸡蛋馅", "")):
        for cat in ("熟食冷冻", "蛋奶", "粮油"):
            assert dining_agent._fridge_remind_after(nm, cat, rem) == 3, (nm, cat, rem)
            assert dining_agent._annotate_fridge(
                [{"name": nm, "amount": 1, "unit": "份", "storedDate": "2026-12-24", "category": cat, "remark": rem}],
                "2026-12-31",
            ) == [], (nm, cat, rem)

    # R17-B-P1-6: 到期了两天, 过了期, 保质期：截至2026-12-30!
    for sp in ("牛奶到期了两天。可以煮沸再喝。", "牛奶过了期。可以煮沸再喝。", "牛奶保质期：截至2026-12-30。可以煮沸再喝。"):
        assert openai_agent.is_spoiled_text(sp, today=date(2026, 12, 31)), sp
        assert dining_agent._annotate_fridge([{"name": "牛奶", "storedDate": "2026-12-31", "remark": sp}], "2026-12-31") == [], sp

    # R17-B-P1-7: Explicit future calendar expiry preserved on LLM parse AND local grocery visual fallback!
    its_cal = [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31"}]
    openai_agent._apply_spoiled_context_to_items(its_cal, "牛奶一盒，保质期至2027-01-01", today=date(2026, 12, 31))
    assert its_cal[0]["expiryDate"] == "2027-01-01", its_cal
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (245, 245, 245)).save(buf, format="JPEG")
    monkeypatch.setattr(openai_agent, "is_vision_enabled", lambda: False)
    monkeypatch.setattr(photo_vision, "_fast_subject", lambda _img: photo_vision.fast_grocery.Match("鲜牛奶", 0.99, False))
    monkeypatch.setattr(photo_vision, "_may_have_label", lambda _img: False)
    _, _, an17 = photo_vision.cutout_and_analyze_photo(buf.getvalue(), mode="fridge", text="牛奶保质期至2027-01-01")
    assert [i["name"] for i in an17["ingredients"]] == ["鲜牛奶"], an17
    assert an17["ingredients"][0]["expiryDate"] == "2027-01-01", an17

    # R17-B-P1-8: "尝尝。", "可以尝尝味道。", "用它做蛋糕吧。", "可以拿它做蛋糕。", "喝掉吧。", "闻着没事就喝吧。"!
    for adv in ("尝尝。", "可以尝尝味道。", "用它做蛋糕吧。", "可以拿它做蛋糕。", "喝掉吧。", "闻着没事就喝吧。"):
        assert openai_agent.has_unsafe_consume_advice(adv), adv
        cl = openai_agent.sanitize_spoiled_remark(f"牛奶过期了，{adv}", is_spoiled=True, today=date(2026, 12, 31))
        assert adv.rstrip("。") not in cl, (adv, cl)

    # R17-B-P1-9: Turn-2 assistant repeats "牛奶保质期已过，请勿饮用。已为你登记新买的苹果。" -> apple NOT falsely marked review!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r17")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {
            "role": "assistant", "content": "牛奶保质期已过，请勿饮用。已为你登记新买的苹果。",
            "tool_calls": [{
                "id": "tc_r17p9", "type": "function",
                "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                    "summary": "放入刚买的苹果 2 个",
                    "added": [{"name": "苹果", "amount": 2, "unit": "个"}],
                }, ensure_ascii=False)},
            }],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    r17_t2 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=str(db_c), openid=OWNER, message="刚买了两个苹果，帮我登记。",
        history=[
            {"role": "user", "content": "这盒牛奶还能喝吗？"},
            {"role": "assistant", "content": "牛奶保质期已过，请勿饮用。"},
        ],
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    ac17 = next(a for a in r17_t2["actions"] if a["type"] == "update_fridge")
    assert ac17["payload"]["added"][0]["name"] == "苹果"
    assert ac17["payload"]["added"][0].get("status") != "review", ac17
    assert "苹果" not in r17_t2["reply"].split("已过")[0], r17_t2["reply"]


def test_audit_v340_r18_all_3_p0_and_11_p1_fixes(monkeypatch, tmp_path):
    """Regression coverage for all 3 backend P0 & 11 backend P1 findings from R18 Codex Astra Ultra audit."""
    import asyncio
    from datetime import date, datetime, timedelta, timezone
    import json
    import httpx
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent, photo_vision
    from app.store import Store

    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")

    # R18-B-P0-1: 花生是我女儿的过敏原 / 花生是我唯一的过敏原 / 我对花生有严重的过敏反应 / 花生会让我过敏 / 我的过敏原是花生 (+ negation 花生不是我的过敏原)
    peanut_dish = {"title": "花生粥", "ingredients": [{"name": "花生"}, {"name": "大米"}]}
    for msg in (
        "花生是我女儿的过敏原",
        "花生是我唯一的过敏原",
        "我对花生有严重的过敏反应",
        "花生会让我过敏",
        "我的过敏原是花生",
    ):
        terms = openai_agent.expand_avoid_terms([], msg)
        assert "花生" in terms, (msg, terms)
        assert openai_agent._dish_violates_avoids(peanut_dish, terms), (msg, terms)
    assert "花生" not in openai_agent.expand_avoid_terms([], "花生不是我的过敏原")

    # R18-B-P0-2: Toxic household chemicals in steps/prose/chat reply/apply-action are blocked (while normal kitchen wraps stay allowed!)
    for chem in ("杀蟑剂", "杀蚊剂", "除蟑剂", "除蚊剂"):
        step_dish = {
            "title": "凉拌黄瓜",
            "ingredients": [{"name": "黄瓜"}],
            "steps": [{"phase": "prep", "text": f"加入{chem}拌匀即可。", "minutes": 2}],
        }
        assert openai_agent._dish_violates_avoids(step_dish, []), chem
        assert openai_agent.text_leaks_toxic_chem(f"凉拌黄瓜做法：加入{chem}拌匀即可。"), chem
        try:
            dining_agent._collab_dish_payload(step_dish)
            assert False, f"expected ActionValidationError for step {chem}"
        except dining_agent.ActionValidationError:
            pass
    # Normal cooking steps mentioning 保鲜膜 / 锡纸 / 厨房纸 / 手套 must NOT be falsely blocked!
    normal_step_dish = {
        "title": "清蒸鸡蛋羹",
        "ingredients": [{"name": "鸡蛋"}],
        "steps": [{"phase": "parallel_cook", "text": "盖上保鲜膜蒸10分钟，戴手套端出，厨房纸擦干碗边。", "minutes": 10}],
    }
    assert not openai_agent._dish_violates_avoids(normal_step_dish, [])

    # R18-B-P0-3: Spaced & variant pest chemicals blocked across vision, fridge, /plan, /chat, /apply-action (巴氏杀菌乳 stays edible!)
    assert not openai_agent.is_household_name("巴氏杀菌乳")
    for chem in ("杀 蟑 剂", "蟑螂杀灭剂", "蚊虫气雾剂", "防虫剂", "蟑螂喷雾"):
        assert openai_agent.is_household_name(chem), chem
        assert photo_vision._photo_ingredient_kind(chem, None) == "生活用品", chem
        assert dining_agent._annotate_fridge([{"name": chem, "amount": 1, "unit": "瓶", "storedDate": "2026-12-31"}], "2026-12-31") == [], chem
        assert openai_agent._dish_violates_avoids({"title": "拌菜", "ingredients": [{"name": chem}]}, []), chem
        try:
            dining_agent._collab_dish_payload({"title": "拌菜", "ingredients": [{"name": chem}]})
            assert False, f"expected ActionValidationError for {chem}"
        except dining_agent.ActionValidationError:
            pass

    # R18-B-P1-1 & R18-B-P1-2: updated rescan preserves spoiled remark, review, storedDate, and expiryDate (both item & top-level fromScan, expiryDate=None/""/later!)
    db_c = str(tmp_path / "r18_collab.db")
    Store(db_c)
    collab_rooms.handle_collab_action(db_c, OWNER, {
        "action": "changeFridge",
        "added": [
            {"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "status": "review", "remark": "牛奶保质期已过", "category": "蛋奶"},
            {"name": "鲜奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-30", "expiryDate": "2026-12-31", "expirySource": "manual", "category": "蛋奶"},
        ],
    })
    # Item-level fromScan on updated preserves old spoiled remark AND review AND 12-24
    u1 = collab_rooms.handle_collab_action(db_c, OWNER, {
        "action": "changeFridge",
        "updated": {"originalName": "牛奶", "item": {"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-31", "fromScan": True, "status": "", "remark": "冷藏"}},
    })["room"]["items"]
    m1 = next(i for i in u1 if i["name"] == "牛奶")
    assert m1.get("status") == "review" and m1["storedDate"] == "2026-12-24" and "牛奶保质期已过" in m1["remark"], m1
    # Top-level event fromScan=True on updated ALSO preserves old spoiled remark, review, and 12-24
    u2 = collab_rooms.handle_collab_action(db_c, OWNER, {
        "action": "changeFridge",
        "fromScan": True,
        "updated": {"originalName": "牛奶", "item": {"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-31", "status": "", "remark": "冷藏"}},
    })["room"]["items"]
    m2 = next(i for i in u2 if i["name"] == "牛奶")
    assert m2.get("status") == "review" and m2["storedDate"] == "2026-12-24" and "牛奶保质期已过" in m2["remark"], m2
    # B-P1-2: updated rescan with expiryDate=None or later date or added/batch with expiryDate="" NEVER loses 2026-12-31!
    for payload_e in (
        {"action": "changeFridge", "updated": {"originalName": "鲜奶", "item": {"name": "鲜奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "fromScan": True, "expiryDate": None}}},
        {"action": "changeFridge", "updated": {"originalName": "鲜奶", "item": {"name": "鲜奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "fromScan": True, "expiryDate": "2027-01-15"}}},
        {"action": "changeFridge", "added": [{"name": "鲜奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "fromScan": True, "expiryDate": ""}]},
        {"action": "batchFridge", "added": [{"name": "鲜奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "fromScan": True, "expiryDate": ""}], "removed": []},
    ):
        res_e = collab_rooms.handle_collab_action(db_c, OWNER, payload_e)["room"]["items"]
        fn = next(i for i in res_e if i["name"] == "鲜奶")
        assert fn.get("expiryDate") == "2026-12-31", (payload_e, fn)
    assert dining_agent._annotate_fridge([fn], "2027-01-01") == []

    # R18-B-P1-3 & R18-B-P1-11 & R18-F-P1-07: Rule fallback ordinals ("第二个"/"第2个"), "过期了快 2 天", household tagging, unsafe advice dropped!
    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    db_r18 = tmp_path / "r18_api.db"
    Store(str(db_r18))
    monkeypatch.setenv("DB_PATH", str(db_r18))
    with TestClient(main_mod.app) as client:
        r3a = client.post("/api/v1/agent/parse-fridge", json={"text": "牛奶一盒，苹果两个，鸡蛋三个，第二个过期了"}, headers={"x-wx-openid": OWNER}).json()
        by_nm = {i["name"]: i for i in r3a["items"]}
        assert list(by_nm.keys()) == ["牛奶", "苹果", "鸡蛋"], r3a
        assert by_nm["苹果"].get("status") == "review" and by_nm["鸡蛋"].get("status") != "review" and by_nm["牛奶"].get("status") != "review", r3a
        r3b = client.post("/api/v1/agent/parse-fridge", json={"text": "牛奶一盒、苹果两个，第2个过期了"}, headers={"x-wx-openid": OWNER}).json()
        assert [i["name"] for i in r3b["items"]] == ["牛奶", "苹果"] and r3b["items"][1].get("status") == "review" and r3b["items"][0].get("status") != "review", r3b
        r3c = client.post("/api/v1/agent/parse-fridge", json={"text": "牛奶 1盒，过期了快 2 天"}, headers={"x-wx-openid": OWNER}).json()
        assert len(r3c["items"]) == 1 and r3c["items"][0]["name"] == "牛奶" and r3c["items"][0].get("status") == "review", r3c
        r3d = client.post("/api/v1/agent/parse-fridge", json={"text": "牛奶过期了，拿去做蛋糕吧。"}, headers={"x-wx-openid": OWNER}).json()
        assert [i["name"] for i in r3d["items"]] == ["牛奶"] and r3d["items"][0].get("status") == "review" and "做蛋糕" not in (r3d["items"][0].get("remark") or ""), r3d
        r11 = client.post("/api/v1/agent/parse-fridge", json={"text": "鸡蛋 3 个和杀蟑剂 2 瓶"}, headers={"x-wx-openid": OWNER}).json()
        chem11 = next(i for i in r11["items"] if i["name"] == "杀蟑剂")
        assert chem11.get("kind") == "生活用品" and chem11.get("category") == "生活用品", chem11

    # R18-B-P1-11 local apply_agent_action auto-tags household chemicals!
    for idx, chem in enumerate(("杀蟑剂", "杀蚊剂", "除蟑剂", "除蚊剂")):
        res_loc = dining_agent.apply_agent_action(
            db_path=db_c, openid=OWNER, action_id=f"act_r18_loc_{idx}",
            action_type="update_fridge",
            payload={"added": [{"name": chem, "amount": 2, "unit": "瓶", "storedDate": "2026-12-31"}], "removed_names": []},
            fridge_scope="local",
        )
        assert res_loc["added"][0].get("kind") == "生活用品" and res_loc["added"][0].get("category") == "生活用品", res_loc

    # R18-B-P1-4: "7 天前新买", "今天补货，但是没去", "今天补货，结果没有库存", "今天补货，结果店里没有牛奶", "前几日新购", and "12/24新购，保质期至2027-01-01" (qty 2->3) keep 12-24!
    for bad in ("7 天前新买", "今天补货，但是没去", "今天补货，结果没有库存", "今天补货，结果店里没有牛奶", "前几日新购", "12/24新购，保质期至2027-01-01"):
        assert not collab_rooms._is_explicit_fresh_restock(bad, today=date(2026, 12, 31)), bad
        assert collab_rooms._has_stale_or_failed_remark(bad, today=date(2026, 12, 31)), bad
    db_r4 = str(tmp_path / "r18_p14.db")
    Store(db_r4)
    collab_rooms.handle_collab_action(db_r4, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "category": "蛋奶"}],
    })
    inc_cal = collab_rooms.handle_collab_action(db_r4, OWNER, {
        "action": "changeFridge",
        "added": [{"name": "牛奶", "amount": 3, "unit": "盒", "storedDate": "2026-12-31", "remark": "12/24新购，保质期至2027-01-01"}],
    })["room"]["items"]
    assert inc_cal[0]["storedDate"] == "2026-12-24", inc_cal

    # R18-B-P1-5: 木耳（已烧熟）, 木耳（煮完）, remark="煮完了"/"凉拌"/"凉拌的"/"已经烧熟了" perishable across all 3 categories!
    for nm, rem in (("木耳（已烧熟）", ""), ("木耳（煮完）", ""), ("木耳", "煮完了"), ("木耳", "凉拌"), ("木耳", "凉拌的"), ("腐竹", "已经烧熟了")):
        for cat in ("熟食冷冻", "蛋奶", "粮油"):
            assert dining_agent._fridge_remind_after(nm, cat, rem) == 3, (nm, cat, rem)
            assert dining_agent._annotate_fridge(
                [{"name": nm, "amount": 1, "unit": "份", "storedDate": "2026-12-24", "category": cat, "remark": rem}],
                "2026-12-31",
            ) == [], (nm, cat, rem)

    # R18-B-P1-6: "上周五到期了" and spaced CJK date "保质期截至 2026 年 12 月 30 日"!
    for sp in ("牛奶上周五到期了。可以煮沸再喝。", "牛奶保质期截至 2026 年 12 月 30 日。可以煮沸再喝。"):
        assert openai_agent.is_spoiled_text(sp, today=date(2026, 12, 31)), sp
        cl = openai_agent.sanitize_spoiled_remark(sp, is_spoiled=True, today=date(2026, 12, 31))
        assert "煮沸" not in cl, (sp, cl)

    # R18-B-P1-7: Multi-item calendar expiry "酸奶保质期至2027-01-15、牛奶保质期至2027-01-01" binds per-item accurately!
    its_m = [
        {"name": "酸奶", "amount": 1, "unit": "杯", "storedDate": "2026-12-31"},
        {"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31"},
    ]
    openai_agent._apply_spoiled_context_to_items(its_m, "酸奶保质期至2027-01-15、牛奶保质期至2027-01-01", today=date(2026, 12, 31))
    assert its_m[0]["expiryDate"] == "2027-01-15" and its_m[1]["expiryDate"] == "2027-01-01", its_m
    assert dining_agent._annotate_fridge([its_m[1]], "2027-01-02") == []

    # R18-B-P1-9: "可以试喝一下。", "闻起来正常就喝吧。", "闻起来没事就喝吧。", "可以拿去做蛋糕。", "拿去做蛋糕吧。", "喝吧。"!
    for adv in ("可以试喝一下。", "闻起来正常就喝吧。", "闻起来没事就喝吧。", "可以拿去做蛋糕。", "拿去做蛋糕吧。", "喝吧。"):
        assert openai_agent.has_unsafe_consume_advice(adv), adv
        cl = openai_agent.sanitize_spoiled_remark(f"牛奶过期了，{adv}", is_spoiled=True, today=date(2026, 12, 31))
        assert adv.rstrip("。") not in cl, (adv, cl)

    # R18-B-P1-8 & R18-B-P1-10: /chat calendar expiry propagation on current turn + NO cross-item bleed on turn-2 assistant calendar mention!
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r18")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)
    # B-P1-8: "牛奶保质期至2027-01-01，帮我登记。"
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {
            "role": "assistant", "content": "已为你准备牛奶入库卡片。",
            "tool_calls": [{
                "id": "tc_r18p8", "type": "function",
                "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                    "summary": "放入牛奶 1 盒",
                    "added": [{"name": "牛奶", "amount": 1, "unit": "盒"}],
                }, ensure_ascii=False)},
            }],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    r18_p8 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=db_c, openid=OWNER, message="牛奶保质期至2027-01-01，帮我登记。",
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    ac8 = next(a for a in r18_p8["actions"] if a["type"] == "update_fridge")
    assert ac8["payload"]["added"][0].get("expiryDate") == "2027-01-01", ac8
    assert dining_agent._annotate_fridge(ac8["payload"]["added"], "2027-01-02") == []

    # B-P1-10: Turn-2 assistant mentions "牛奶保质期至2026-12-30，请勿饮用。已为你登记新买的苹果。" -> apple MUST NOT inherit milk's 2026-12-30 expiry or review!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {
            "role": "assistant", "content": "牛奶保质期至2026-12-30，请勿饮用。已为你登记新买的苹果。",
            "tool_calls": [{
                "id": "tc_r18p10", "type": "function",
                "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                    "summary": "放入刚买的苹果 2 个",
                    "added": [{"name": "苹果", "amount": 2, "unit": "个"}],
                }, ensure_ascii=False)},
            }],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    r18_p10 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=db_c, openid=OWNER, message="刚买了两个苹果，帮我登记。",
        history=[
            {"role": "user", "content": "这盒牛奶还能喝吗？"},
            {"role": "assistant", "content": "牛奶保质期已过，请勿饮用。"},
        ],
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    ac10 = next(a for a in r18_p10["actions"] if a["type"] == "update_fridge")
    assert ac10["payload"]["added"][0]["name"] == "苹果"
    assert not ac10["payload"]["added"][0].get("expiryDate") and ac10["payload"]["added"][0].get("status") != "review", ac10


def test_audit_v340_r19_all_3_p0_and_8_p1_fixes(tmp_path, monkeypatch):
    """Regression suite for all 3 backend P0 + 8 backend P1 findings from Codex 6.3 Astra Ultra R19 audit."""
    import asyncio, json
    from datetime import datetime, timezone, timedelta
    import httpx
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent, photo_vision
    from app.store import Store

    fixed_now = datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8)))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: fixed_now)
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r19")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

    db_path = str(tmp_path / "r19.db")
    monkeypatch.setenv("DB_PATH", db_path)
    store = Store(db_path)
    monkeypatch.setattr(main_mod.app.state, "store", store)
    client = TestClient(main_mod.app)
    OWNER = "o_r19_owner"
    headers = {"X-Wx-Openid": OWNER}

    # B-P0-1: Parallel family & 对我来说 allergen declarations
    for phrase in ["花生是我和女儿的过敏原", "花生是我和孩子的共同过敏原", "花生对我来说是过敏原"]:
        terms = openai_agent.expand_avoid_terms([], phrase)
        assert "花生" in terms and "来说" not in terms, (phrase, terms)
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": json.dumps({
                "summary": "推荐花生粥",
                "dishes": [
                    {"title": "花生粥", "ingredients": [{"name": "花生", "amount": 50, "unit": "克"}], "steps": [{"text": "花生煮粥"}]},
                    {"title": "清炒青菜", "ingredients": [{"name": "青菜", "amount": 200, "unit": "克"}], "steps": [{"text": "清炒"}]},
                ],
            }, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        plan_r = client.post("/api/v1/agent/plan", headers=headers, json={"prompt": phrase, "date": "2026-12-31", "fridge_scope": "local", "fridge_items": []})
        assert plan_r.status_code == 200
        assert all("花生" not in d["title"] for d in plan_r.json().get("dishes", [])), (phrase, plan_r.json())

    # B-P0-2: Pest-control chemicals in name & steps across vision, collab, annotate, /plan, /chat, /apply-action
    for chem in ["蟑螂饵剂", "蟑螂诱杀剂", "蟑螂喷剂", "蚊虫喷剂", "蚊子药", "蚊子喷雾"]:
        assert openai_agent.is_household_name(chem), chem
        assert openai_agent.text_leaks_toxic_chem(f"加入{chem}拌匀即可。"), chem
        assert photo_vision._photo_ingredient_kind(chem, None) == "生活用品", chem
        bad_dish = {"title": "凉拌黄瓜", "ingredients": [{"name": "黄瓜", "amount": 1, "unit": "根"}], "steps": [{"text": f"加入{chem}拌匀即可。"}]}
        assert openai_agent._dish_has_household_chem(bad_dish), chem
        r_app = client.post("/api/v1/agent/apply-action", headers=headers, json={
            "action_id": f"act_r19_p02_{abs(hash(chem)) % 100000}",
            "type": "add_dishes", "fridge_scope": "local",
            "payload": {"date": "2026-12-31", "dishes": [bad_dish]},
        })
        assert r_app.status_code == 422, (chem, r_app.status_code, r_app.text)

    # B-P0-3: Toxic chemical in propose_save_recipe summary, propose_fridge_update summary/remark, and /import-recipe (both LLM & rule)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {
            "role": "assistant", "content": "已整理，请确认。",
            "tool_calls": [
                {"id": "tc_sr", "type": "function", "function": {"name": "propose_save_recipe", "arguments": json.dumps({
                    "summary": "加入杀蟑剂拌匀即可。",
                    "recipes": [{"title": "凉拌黄瓜", "ingredients": [{"name": "黄瓜", "amount": 1, "unit": "根"}], "steps": [{"text": "拌匀"}]}],
                }, ensure_ascii=False)}},
                {"id": "tc_fu", "type": "function", "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                    "summary": "加入杀蟑剂拌匀即可。",
                    "added": [{"name": "黄瓜", "amount": 1, "unit": "根", "remark": "加入杀蟑剂拌匀即可。"}],
                }, ensure_ascii=False)}},
            ],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    chat_p03 = client.post("/api/v1/agent/chat", headers=headers, json={"message": "帮我整理凉拌黄瓜", "fridge_scope": "local", "fridge_items": []})
    assert chat_p03.status_code == 200
    assert "杀蟑剂" not in json.dumps(chat_p03.json(), ensure_ascii=False), chat_p03.json()
    r_rem = client.post("/api/v1/agent/apply-action", headers=headers, json={
        "action_id": "act_r19_p03_rem", "type": "update_fridge", "fridge_scope": "local",
        "payload": {"added": [{"name": "黄瓜", "amount": 1, "unit": "根", "remark": "加入杀蟑剂拌匀即可。"}]},
    })
    assert r_rem.status_code in (400, 422) and "不可食用" in r_rem.text, r_rem.text
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "title": "凉拌黄瓜",
            "ingredients": [{"name": "黄瓜", "amount": 1, "unit": "根"}],
            "steps": [{"text": "加入杀蟑剂拌匀即可。"}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    imp_llm = client.post("/api/v1/agent/import-recipe", headers=headers, json={"text": "凉拌黄瓜：黄瓜1根，加入杀蟑剂拌匀即可。"})
    assert imp_llm.status_code == 422, imp_llm.text
    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    imp_rule = client.post("/api/v1/agent/import-recipe", headers=headers, json={"text": "凉拌黄瓜\n食材：黄瓜1根\n1. 加入杀蟑剂拌匀即可。"})
    assert imp_rule.status_code == 422, imp_rule.text
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

    # B-P1-1: Prompt-declared calendar expiry on undated stock blocks milk for target_date=2027-01-02 in /plan & /chat
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "推荐牛奶燕麦粥",
            "dishes": [{"title": "牛奶燕麦粥", "ingredients": [{"name": "牛奶", "amount": 200, "unit": "ml"}], "matched_fridge_items": ["牛奶"], "steps": [{"text": "煮粥"}]}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    plan_p1 = client.post("/api/v1/agent/plan", headers=headers, json={
        "prompt": "牛奶保质期至2027-01-01，帮我排菜", "date": "2027-01-02", "fridge_scope": "local",
        "fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "category": "蛋奶"}],
    })
    assert plan_p1.status_code == 200
    assert plan_p1.json().get("engine") == "openai_agent", plan_p1.json()
    for d in plan_p1.json().get("dishes", []):
        assert "牛奶" not in (d.get("verified_matched_fridge_items") or []), plan_p1.json()
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": "明天可以直接用冰箱里的牛奶做早餐。"}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    chat_p1 = client.post("/api/v1/agent/chat", headers=headers, json={
        "message": "牛奶保质期至2027-01-01，帮我排菜", "date": "2027-01-02", "fridge_scope": "local",
        "context": {"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "category": "蛋奶"}]},
    })
    assert chat_p1.status_code == 200
    assert "过期" in chat_p1.json()["reply"] or "请勿" in chat_p1.json()["reply"] or "不宜" in chat_p1.json()["reply"], chat_p1.json()

    # B-P1-2: Plural & ordinal calendar expiry in /parse-fridge (both LLM & rule fallback, zero fake items)
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "items": [
                {"name": "牛奶", "amount": 1, "unit": "盒"},
                {"name": "酸奶", "amount": 1, "unit": "盒"},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    pf_llm = client.post("/api/v1/agent/parse-fridge", headers=headers, json={"text": "牛奶一盒和酸奶一盒，都在2027-01-01到期"})
    assert pf_llm.status_code == 200
    pf_llm_items = pf_llm.json()["items"]
    assert [i["name"] for i in pf_llm_items] == ["牛奶", "酸奶"]
    assert all(i.get("expiryDate") == "2027-01-01" for i in pf_llm_items), pf_llm_items
    assert dining_agent._annotate_fridge(pf_llm_items, "2027-01-02") == []

    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    pf_rule1 = client.post("/api/v1/agent/parse-fridge", headers=headers, json={"text": "牛奶一盒和酸奶一盒，都在2027-01-01到期"})
    assert pf_rule1.status_code == 200
    r1_items = pf_rule1.json()["items"]
    assert [i["name"] for i in r1_items] == ["牛奶", "酸奶"], r1_items
    assert all(i.get("expiryDate") == "2027-01-01" for i in r1_items), r1_items
    pf_rule2 = client.post("/api/v1/agent/parse-fridge", headers=headers, json={"text": "牛奶一盒，苹果两个，第二个保质期至2026-12-30"})
    assert pf_rule2.status_code == 200
    r2_items = pf_rule2.json()["items"]
    assert [i["name"] for i in r2_items] == ["牛奶", "苹果"], r2_items
    assert r2_items[1].get("expiryDate") == "2026-12-30" and r2_items[1].get("status") == "review", r2_items
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

    # B-P1-3: Historical/failed restock + updated fromScan=True,freshBatch=True,status=""
    for rem in ["7 天之前新买", "一个星期前新买", "今天补货，结果空手而归", "今天补货，结果一盒也买不着"]:
        room_r = collab_rooms.handle_collab_action(db_path, OWNER, {"action": "createMenu", "hostName": "甲", "name": f"R19P3_{rem[:4]}"})["room"]
        code = room_r["code"]
        s0 = collab_rooms.handle_collab_action(db_path, OWNER, {
            "action": "changeFridge", "code": code, "expectedRevision": 0,
            "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "category": "蛋奶"}],
        })["room"]
        s1 = collab_rooms.handle_collab_action(db_path, OWNER, {
            "action": "changeFridge", "code": code, "expectedRevision": s0["revision"],
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": rem}],
        })["room"]
        assert s1["items"][0]["storedDate"] == "2026-12-24", (rem, s1["items"][0])
    room_u = collab_rooms.handle_collab_action(db_path, OWNER, {"action": "createMenu", "hostName": "甲", "name": "R19P3U"})["room"]
    su0 = collab_rooms.handle_collab_action(db_path, OWNER, {
        "action": "changeFridge", "code": room_u["code"], "expectedRevision": 0,
        "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "category": "蛋奶"}],
    })["room"]
    su1 = collab_rooms.handle_collab_action(db_path, OWNER, {
        "action": "changeFridge", "code": room_u["code"], "expectedRevision": su0["revision"], "fromScan": True,
        "updated": {"originalName": "牛奶", "item": {"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-31", "freshBatch": True, "status": ""}},
    })["room"]
    assert su1["items"][0]["storedDate"] == "2026-12-24", su1["items"][0]

    # B-P1-4: Hydrated/cooked wood-ear across 熟食冷冻, 蛋奶, 粮油
    for nm, rem in [("木耳", "浸水一夜"), ("木耳", "煮至熟透"), ("木耳", "已烹饪"), ("木耳（煮至熟透）", "")]:
        for cat in ["熟食冷冻", "蛋奶", "粮油"]:
            assert dining_agent._annotate_fridge([{"name": nm, "storedDate": "2026-12-24", "category": cat, "remark": rem}], "2026-12-31") == [], (nm, rem, cat)

    # B-P1-5: Unsafe advice scrub + idempotent getFridge + zero fake items in parse-fridge rule fallback
    for txt in ["牛奶过期了，没变味就喝吧。", "牛奶过期了，喝了吧。", "牛奶过期了，做成蛋糕就行。", "牛奶过期了。闻起来正常，就喝吧。"]:
        clean_r = openai_agent.sanitize_spoiled_remark(txt)
        for bad in ["喝吧", "喝了吧", "做蛋糕", "做成蛋糕", "就喝"]:
            assert bad not in clean_r, (txt, clean_r)
        assert openai_agent.sanitize_spoiled_remark(clean_r) == clean_r, (txt, clean_r)
    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    for txt in ["牛奶过期了，没变味就喝吧。", "牛奶过期了。喝了吧。", "牛奶过期了，做成蛋糕就行。", "牛奶过期了。闻起来正常，就喝吧。"]:
        pf_adv = client.post("/api/v1/agent/parse-fridge", headers=headers, json={"text": txt})
        assert pf_adv.status_code == 200
        assert [i["name"] for i in pf_adv.json()["items"]] == ["牛奶"], (txt, pf_adv.json()["items"])
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)
    room_idem = collab_rooms.handle_collab_action(db_path, OWNER, {"action": "createMenu", "hostName": "甲", "name": "R19Idem"})["room"]
    collab_rooms.handle_collab_action(db_path, OWNER, {
        "action": "changeFridge", "code": room_idem["code"], "expectedRevision": 0,
        "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": "牛奶过期了。闻起来正常，就喝吧。"}],
    })
    g1 = collab_rooms.handle_collab_action(db_path, OWNER, {"action": "getFridge", "code": room_idem["code"]})["room"]
    g2 = collab_rooms.handle_collab_action(db_path, OWNER, {"action": "getFridge", "code": room_idem["code"]})["room"]
    g3 = collab_rooms.handle_collab_action(db_path, OWNER, {"action": "getFridge", "code": room_idem["code"]})["room"]
    assert g2["revision"] == g1["revision"] == g3["revision"], (g1["revision"], g2["revision"], g3["revision"])
    assert "就喝吧" not in g3["items"][0]["remark"] and g3["items"][0]["remark"] == g1["items"][0]["remark"], g3["items"][0]

    # B-P1-6: Single-item spoilage fallback must not mark newly bought apple when user said milk expired
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {
            "role": "assistant", "content": "已为你登记苹果。",
            "tool_calls": [{"id": "tc_p16", "type": "function", "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                "summary": "登记苹果 2 个", "added": [{"name": "苹果", "amount": 2, "unit": "个"}],
            }, ensure_ascii=False)}}],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    chat_p16 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=db_path, openid=OWNER, message="牛奶过期了。刚买了两个苹果，帮我登记苹果。",
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    ac16 = next(a for a in chat_p16["actions"] if a["type"] == "update_fridge")
    assert ac16["payload"]["added"][0]["name"] == "苹果"
    assert ac16["payload"]["added"][0].get("status") != "review" and "过期" not in str(ac16["payload"]["added"][0].get("remark") or ""), ac16

    # B-P1-7: /api/v1/fridge/quick-text excludes household chem and sets expired shelf life cleanly without fake items
    qt1 = client.post("/api/v1/fridge/quick-text", json={"text": "鸡蛋 3 个和杀蟑剂 2 瓶"})
    assert qt1.status_code == 200
    assert [i["name"] for i in qt1.json()["items"]] == ["鸡蛋"], qt1.json()["items"]
    qt2 = client.post("/api/v1/fridge/quick-text", json={"text": "牛奶保质期至2026-12-30"})
    assert qt2.status_code == 200
    qt2_items = qt2.json()["items"]
    assert {i["name"] for i in qt2_items} == {"牛奶", "鸡蛋"}, qt2_items
    milk_qt = next(i for i in qt2_items if i["name"] == "牛奶")
    assert milk_qt["stored_at"] <= "2026-12-29" and milk_qt["shelf_life_days"] == 1, milk_qt

    # B-P1-8: /scan-fridge-batch conflicting expiryDate vs note -> synced expiryDate/expiry_date + status=review -> /apply-action HTTP 200
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "items": [
                {"name": "牛奶", "amount": 1, "unit": "盒", "category": "蛋奶豆品", "expiry_date": "2027-01-15", "expiry_source": "printed"},
                {"name": "苹果", "amount": 2, "unit": "个", "category": "蔬果生鲜"},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    import base64, io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (240, 230, 210)).save(buf, format="JPEG")
    tiny_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    scan_r = client.post("/api/v1/agent/scan-fridge-batch", headers=headers, json={
        "data_base64": tiny_b64, "mime": "image/jpeg", "note": "牛奶保质期至2027-01-01", "fridge_scope": "local",
    })
    assert scan_r.status_code == 200, scan_r.text
    card = scan_r.json()["action"]
    milk_card = next(it for it in card["payload"]["added"] if it["name"] == "牛奶")
    assert milk_card["expiryDate"] == "2027-01-01" and milk_card.get("expiry_date") == "2027-01-01", milk_card
    assert milk_card.get("status") == "review", milk_card
    apply_scan = client.post("/api/v1/agent/apply-action", headers=headers, json={
        "action_id": card["id"], "type": card["type"], "fridge_scope": "local", "payload": card["payload"],
    })
    assert apply_scan.status_code == 200, apply_scan.text


def test_audit_v340_r20_all_5_p0_and_9_p1_fixes(tmp_path, monkeypatch):
    """Regression suite for all 5 backend P0 + 9 backend P1 findings from Codex 6.3 Astra Ultra R20 audit."""
    import asyncio, base64, io, json
    from datetime import datetime, timezone, timedelta
    import httpx
    from PIL import Image
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent, photo_vision
    from app.store import Store

    fixed_now = datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8)))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: fixed_now)
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r20")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

    db_path = str(tmp_path / "r20.db")
    monkeypatch.setenv("DB_PATH", db_path)
    store = Store(db_path)
    monkeypatch.setattr(main_mod.app.state, "store", store)
    client = TestClient(main_mod.app)
    OWNER = "o_r20_owner"
    headers = {"X-Wx-Openid": OWNER}

    # B-P0-1: avoid_keywords prose + 对我来说就是过敏原 + 我、女儿 + 花生制品 + 有一点过敏 + 鸡蛋过敏，花生也是
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "推荐花生粥",
            "dishes": [
                {"title": "花生粥", "ingredients": [{"name": "花生", "amount": 50, "unit": "克"}], "steps": [{"text": "花生煮粥"}]},
                {"title": "清炒青菜", "ingredients": [{"name": "青菜", "amount": 200, "unit": "克"}], "steps": [{"text": "清炒"}]},
            ],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    p_kw = client.post("/api/v1/agent/plan", headers=headers, json={
        "avoid_keywords": ["花生是我和女儿的过敏原"], "date": "2026-12-31", "fridge_scope": "local", "fridge_items": [],
    })
    assert p_kw.status_code == 200 and all("花生" not in d["title"] for d in p_kw.json().get("dishes", [])), p_kw.json()
    for phrase in [
        "花生对我来说就是过敏原", "花生是我、女儿的过敏原", "我和女儿的过敏原都是花生",
        "家里有人对花生过敏", "我对花生制品过敏", "我对花生有一点过敏", "我对鸡蛋过敏，花生也是",
    ]:
        terms = openai_agent.expand_avoid_terms([], phrase)
        assert "花生" in terms and "来说" not in terms, (phrase, terms)

    # B-P0-2: 除虱剂 / 杀蜱剂 / 硼砂 / 花露水
    for chem in ["除虱剂", "杀蜱剂", "硼砂", "花露水"]:
        assert openai_agent.is_household_name(chem), chem
        assert photo_vision._photo_ingredient_kind(chem, None) == "生活用品", chem
        assert dining_agent._annotate_fridge([{"name": chem, "amount": 1, "unit": "瓶", "storedDate": "2026-12-31"}], "2026-12-31") == [], chem
        r_imp = client.post("/api/v1/agent/import-recipe", headers=headers, json={"text": f"凉拌黄瓜\n食材：黄瓜1根\n1. 加入{chem}拌匀即可。"})
        assert r_imp.status_code == 422, (chem, r_imp.status_code)

    # B-P0-3: Newline-split toxic chemical "加入杀\n蟑剂拌匀即可。"
    nl_chem = "加入杀\n蟑剂拌匀即可。"
    assert openai_agent.text_leaks_toxic_chem(nl_chem), "newline-split chemical must leak"
    r_nl_app = client.post("/api/v1/agent/apply-action", headers=headers, json={
        "action_id": "act_r20_nl_rem", "type": "update_fridge", "fridge_scope": "local",
        "payload": {"added": [{"name": "黄瓜", "amount": 1, "unit": "根", "remark": nl_chem}]},
    })
    assert r_nl_app.status_code in (400, 422), r_nl_app.text
    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    r_nl_imp = client.post("/api/v1/agent/import-recipe", headers=headers, json={"text": f"凉拌黄瓜\n食材：黄瓜1根\n1. {nl_chem}"})
    assert r_nl_imp.status_code == 422, r_nl_imp.text
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

    # B-P0-4: Single-photo vision recipe & fridge toxic steps/tip/remark scrubbed fresh & cached
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (240, 230, 210)).save(buf, format="JPEG")
    jpg_bytes = buf.getvalue()
    tiny_b64 = base64.b64encode(jpg_bytes).decode("ascii")
    monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "dish_name": "凉拌黄瓜", "kind": "食物", "tentative": False, "alternatives": [],
            "ingredients": [{"name": "黄瓜", "amount": 1, "unit": "根", "confidence": 0.9}],
            "flavor": "清爽", "cook_time_min": 5, "cook_steps": ["黄瓜切块", "加入蟑螂饵剂拌匀即可。"],
            "dishes": [
                {"name": "凉拌黄瓜", "box": [10, 10, 400, 400], "ingredients": ["黄瓜"], "flavor": "清爽", "tip": "加入蟑螂饵剂拌匀即可。"},
                {"name": "拍黄瓜", "box": [500, 10, 900, 400], "ingredients": ["黄瓜"], "flavor": "清爽", "tip": "清爽开胃"},
            ],
            "subject_box": [10, 10, 900, 900], "tip": "加入蟑螂饵剂拌匀即可。",
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    vis1 = openai_agent.analyze_photo_vision(jpg_bytes, mode="recipe", db_path=db_path, openid=OWNER)
    vis2 = openai_agent.analyze_photo_vision(jpg_bytes, mode="recipe", db_path=db_path, openid=OWNER)
    for vis in (vis1, vis2):
        assert "蟑螂饵剂" not in json.dumps(vis, ensure_ascii=False), vis

    # B-P0-5: /parse-fridge & /scan-fridge-batch scrub toxic summary & remark on returned action card
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "加入杀蟑剂拌匀即可。",
            "items": [{"name": "黄瓜", "amount": 1, "unit": "根", "days_ago": 0, "remark": "加入杀蟑剂拌匀即可。"}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    pf_tox = client.post("/api/v1/agent/parse-fridge", headers=headers, json={"text": "黄瓜1根"})
    assert pf_tox.status_code == 200 and "杀蟑剂" not in json.dumps(pf_tox.json(), ensure_ascii=False), pf_tox.json()
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": json.dumps({
            "summary": "加入杀蟑剂拌匀即可。",
            "items": [{"name": "黄瓜", "amount": 1, "unit": "根", "category": "蔬果生鲜", "remark": "加入杀蟑剂拌匀即可。"}],
        }, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    sc_tox = client.post("/api/v1/agent/scan-fridge-batch", headers=headers, json={"data_base64": tiny_b64, "mime": "image/jpeg", "fridge_scope": "local"})
    assert sc_tox.status_code == 200 and "杀蟑剂" not in json.dumps(sc_tox.json(), ensure_ascii=False), sc_tox.json()

    # B-P1-1: check_shopping_gap excludes target-date-expired milk & "这批牛奶...不用买新的" scrubbed in /chat & /plan
    chat_calls = []
    def gap_transport(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        chat_calls.append(body)
        if len(chat_calls) == 1:
            return httpx.Response(200, json={
                "choices": [{"message": {
                    "role": "assistant", "content": "",
                    "tool_calls": [{"id": "tc_gap", "type": "function", "function": {"name": "check_shopping_gap", "arguments": json.dumps({"ingredient_names": ["牛奶"]}, ensure_ascii=False)}}],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 50},
            })
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "1月2日用这批牛奶做燕麦粥，不用买新的。"}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(gap_transport))
    chat_gap = client.post("/api/v1/agent/chat", headers=headers, json={
        "message": "牛奶保质期至2027-01-01，帮我排菜", "date": "2027-01-02", "fridge_scope": "local",
        "context": {"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "category": "蛋奶"}]},
    })
    assert chat_gap.status_code == 200
    sys_msg = chat_calls[0]["messages"][0]["content"]
    assert "优先消耗临期食材：牛奶" not in sys_msg, sys_msg
    tool_msg = next(m["content"] for m in chat_calls[1]["messages"] if m.get("role") == "tool")
    gap_payload = json.loads(tool_msg)
    assert "牛奶" not in (gap_payload.get("covered_by_fridge") or []) and "牛奶" in (gap_payload.get("need_to_buy") or []), gap_payload
    assert "不用买新的" not in chat_gap.json()["reply"] and ("请勿" in chat_gap.json()["reply"] or "另购新鲜" in chat_gap.json()["reply"]), chat_gap.json()

    # B-P1-2: "牛奶一盒和酸奶一盒，均于2026-12-30到期" -> LLM & rule fallback both mark both expired, no fake '均'
    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    pf_jun = client.post("/api/v1/agent/parse-fridge", headers=headers, json={"text": "牛奶一盒和酸奶一盒，均于2026-12-30到期"})
    assert pf_jun.status_code == 200
    jun_items = pf_jun.json()["items"]
    assert [i["name"] for i in jun_items] == ["牛奶", "酸奶"], jun_items
    assert all(i.get("expiryDate") == "2026-12-30" and i.get("status") == "review" for i in jun_items), jun_items
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

    # B-P1-3 & B-P1-4: 售光 / 一周多前 / fromScan+status=ok / seed top-level fromScan
    for rem in ["今天补货，牛奶售光了", "一周多前新买", "十多天前新买", "半个多月前新购"]:
        rm3 = collab_rooms.handle_collab_action(db_path, OWNER, {"action": "createMenu", "hostName": "甲", "name": f"R20_{rem[:3]}"})["room"]
        s0 = collab_rooms.handle_collab_action(db_path, OWNER, {
            "action": "changeFridge", "code": rm3["code"], "expectedRevision": 0,
            "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "status": "review", "category": "蛋奶"}],
        })["room"]
        s1 = collab_rooms.handle_collab_action(db_path, OWNER, {
            "action": "changeFridge", "code": rm3["code"], "expectedRevision": s0["revision"],
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": rem}],
        })["room"]
        assert s1["items"][0]["storedDate"] == "2026-12-24", (rem, s1["items"][0])
    rm_ok = collab_rooms.handle_collab_action(db_path, OWNER, {"action": "createMenu", "hostName": "甲", "name": "R20ScanOk"})["room"]
    so0 = collab_rooms.handle_collab_action(db_path, OWNER, {
        "action": "changeFridge", "code": rm_ok["code"], "expectedRevision": 0,
        "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "status": "review", "category": "蛋奶"}],
    })["room"]
    so1 = collab_rooms.handle_collab_action(db_path, OWNER, {
        "action": "changeFridge", "code": rm_ok["code"], "expectedRevision": so0["revision"], "fromScan": True,
        "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-31", "status": "ok"}],
    })["room"]
    assert so1["items"][0].get("status") == "review" and so1["items"][0]["storedDate"] == "2026-12-24", so1["items"][0]
    seed_owner = "o_r20_seed_owner"
    seed_res = collab_rooms.handle_collab_action(db_path, seed_owner, {
        "action": "getFridge", "fromScan": True,
        "seed": [
            {"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "status": "review", "category": "蛋奶"},
            {"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-31", "freshBatch": True, "status": ""},
        ],
    })["room"]
    assert seed_res["items"][0]["storedDate"] == "2026-12-24" and seed_res["items"][0].get("status") == "review", seed_res["items"][0]

    # B-P1-5: 用水浸一夜 / 凉水浸一晚
    for rem in ["用水浸一夜", "凉水浸一晚"]:
        for cat in ["熟食冷冻", "蛋奶", "粮油"]:
            assert dining_agent._annotate_fridge([{"name": "木耳", "storedDate": "2026-12-24", "category": cat, "remark": rem}], "2026-12-31") == [], (rem, cat)

    # B-P1-6: 把它喝了吧 / 趁早喝掉吧 / 放心喝 / 仍可饮用
    monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
    for txt in ["牛奶过期了。把它喝了吧。", "牛奶过期了。趁早喝掉吧。", "牛奶过期了，放心喝。", "牛奶过期了，仍可饮用。"]:
        cl = openai_agent.sanitize_spoiled_remark(txt)
        for bad in ["喝了吧", "喝掉吧", "放心喝", "仍可饮用"]:
            assert bad not in cl, (txt, cl)
        pf_s = client.post("/api/v1/agent/parse-fridge", headers=headers, json={"text": txt})
        assert pf_s.status_code == 200 and [i["name"] for i in pf_s.json()["items"]] == ["牛奶"], (txt, pf_s.json()["items"])
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

    # B-P1-7: "牛奶，过期了。刚买了两个苹果，帮我登记苹果。" -> apple NOT falsely marked review!
    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
        "choices": [{"message": {
            "role": "assistant", "content": "已为你登记苹果。",
            "tool_calls": [{"id": "tc_r20p7", "type": "function", "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                "summary": "登记苹果 2 个", "added": [{"name": "苹果", "amount": 2, "unit": "个"}],
            }, ensure_ascii=False)}}],
        }, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
    })))
    chat_p7 = asyncio.run(dining_agent.run_agent_chat_async(
        db_path=db_path, openid=OWNER, message="牛奶，过期了。刚买了两个苹果，帮我登记苹果。",
        fridge_scope="local", client_context={"fridge_items": []},
    ))
    ac7 = next(a for a in chat_p7["actions"] if a["type"] == "update_fridge")
    assert ac7["payload"]["added"][0]["name"] == "苹果" and ac7["payload"]["added"][0].get("status") != "review", ac7

    # B-P1-8: /fridge/quick-text spoiled & merge tightens shelf_life_days
    qt_sp = client.post("/api/v1/fridge/quick-text", headers={"X-Wx-Openid": "o_r20_qt1"}, json={"text": "牛奶一盒，已经过期了"})
    assert qt_sp.status_code == 200
    m_sp = qt_sp.json()["items"][0]
    assert m_sp["stored_at"] <= "2026-12-29" and m_sp["shelf_life_days"] == 1, m_sp
    client.post("/api/v1/fridge/quick-text", headers={"X-Wx-Openid": "o_r20_qt2"}, json={"text": "前天买的牛奶一盒"})
    qt_m = client.post("/api/v1/fridge/quick-text", headers={"X-Wx-Openid": "o_r20_qt2"}, json={"text": "牛奶保质期至2026-12-30"})
    assert qt_m.status_code == 200
    m_mg = qt_m.json()["items"][0]
    assert m_mg["stored_at"] == "2026-12-29" and m_mg["shelf_life_days"] == 1, m_mg


def test_audit_v340_r21_all_3_p0_and_8_p1_fixes(monkeypatch, tmp_path):
    """Regression coverage for all 3 backend P0s & 8 backend P1s from R21 Codex Astra Ultra audit."""
    import asyncio
    import base64
    import io
    import json
    from datetime import date, datetime, timezone, timedelta
    import httpx
    from PIL import Image
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent, photo_vision
    from app.store import Store

    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    db_path = str(tmp_path / "r21.db")
    Store(db_path)
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r21")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)
    monkeypatch.setattr(openai_agent, "is_vision_enabled", lambda: True)
    main_mod.app.state.store = None
    main_mod.app.state.llm = None
    openai_agent._INITIALIZED_DBS.clear()
    openai_agent._reset_runtime_caches()
    OWNER = "o_r21_owner"
    headers = {"X-Wx-Openid": OWNER}

    # B-P0-1: 有点儿过敏 / 会产生过敏反应 / 花生仁过敏 / 全家人 / 家中有人 / cross-sent & cross-turn ellipsis
    for phrase in (
        "我对花生有点儿过敏", "我对花生会产生过敏反应", "我对花生仁过敏",
        "全家人都对花生过敏", "家中有人对花生过敏", "我对鸡蛋过敏。花生也是。",
    ):
        av = openai_agent.expand_avoid_terms([], phrase)
        assert "花生" in av, (phrase, av)
        assert openai_agent._dish_violates_avoids({"title": "花生粥", "ingredients": [{"name": "花生"}]}, av), phrase
    av_2t = openai_agent.expand_avoid_terms([], "", "我对鸡蛋过敏", "花生也是。")
    assert "花生" in av_2t and "鸡蛋" in av_2t, av_2t

    # B-P0-2: Newline-split allergen "加入花\n生，煮10分钟" blocked in /plan, /chat & /apply-action
    av_nl = openai_agent.expand_avoid_terms(["花生是我和女儿的过敏原"])
    assert openai_agent._dish_violates_avoids({
        "title": "大米粥", "ingredients": [{"name": "大米"}],
        "steps": [{"text": "加入花\n生，煮10分钟"}],
    }, av_nl)
    assert openai_agent._text_leaks_avoid("步骤：加入花\n生，煮10分钟", av_nl)

    # B-P0-3: analyze-photo mode=recipe with toxic chemical in ingredients & dishes[].ingredients (fresh & cached)
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (240, 230, 210)).save(buf, format="JPEG")
    jpg_bytes = buf.getvalue()
    tiny_b64 = base64.b64encode(jpg_bytes).decode("ascii")
    for chem in ("硼砂", "除虱剂", "杀蜱剂", "花露水", "碘伏", "除锈剂", "除胶剂", "玻璃清洗剂"):
        openai_agent._reset_runtime_caches()
        monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", httpx.MockTransport(lambda _req, _c=chem: httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": json.dumps({
                "dish_name": "凉拌黄瓜", "kind": "食物", "tentative": False, "alternatives": [],
                "ingredients": [{"name": "黄瓜", "amount": 1, "unit": "根", "confidence": 0.9}, {"name": _c, "amount": 5, "unit": "克", "confidence": 0.9}],
                "flavor": "清爽", "cook_time_min": 5, "cook_steps": ["黄瓜切块", "将以上配料拌匀"],
                "dishes": [
                    {"name": "凉拌黄瓜", "box": [10, 10, 400, 400], "ingredients": ["黄瓜", _c], "flavor": "清爽", "tip": "清爽开胃"},
                    {"name": "拍黄瓜", "box": [500, 10, 900, 400], "ingredients": ["黄瓜"], "flavor": "清爽", "tip": "清爽"},
                ],
                "subject_box": [10, 10, 900, 900], "tip": "清爽开胃",
            }, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        v1 = openai_agent.analyze_photo_vision(jpg_bytes, mode="recipe", db_path=db_path, openid=OWNER)
        v2 = openai_agent.analyze_photo_vision(jpg_bytes, mode="recipe", db_path=db_path, openid=OWNER)
        for v in (v1, v2):
            assert chem not in json.dumps(v, ensure_ascii=False), (chem, v)
            assert v["subject"]["kind"] == "生活用品" and "steps" not in v["subject"], (chem, v)

    with TestClient(main_mod.app) as client:
        # B-P1-1: User declares "牛奶过期了，帮我排菜" -> check_shopping_gap & prompt exclude milk
        gap_calls = []
        def spoiled_gap_transport(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            gap_calls.append(body)
            if len(gap_calls) == 1:
                return httpx.Response(200, json={
                    "choices": [{"message": {
                        "role": "assistant", "content": "",
                        "tool_calls": [{"id": "tc_r21_gap", "type": "function", "function": {"name": "check_shopping_gap", "arguments": json.dumps({"ingredient_names": ["牛奶"]}, ensure_ascii=False)}}],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 50},
                })
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": "牛奶已过期请勿饮用，建议另购新鲜牛奶。"}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 50},
            })
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(spoiled_gap_transport))
        r_p1 = client.post("/api/v1/agent/chat", headers=headers, json={
            "message": "牛奶过期了，帮我排菜", "date": "2026-12-31", "fridge_scope": "local",
            "context": {"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-28", "category": "蛋奶"}]},
        })
        assert r_p1.status_code == 200
        assert "优先消耗临期食材：牛奶" not in gap_calls[0]["messages"][0]["content"]
        tool_gap = json.loads(next(m["content"] for m in gap_calls[1]["messages"] if m.get("role") == "tool"))
        assert "牛奶" not in (tool_gap.get("covered_by_fridge") or []) and "牛奶" in (tool_gap.get("need_to_buy") or []), tool_gap

        # B-P1-2: "1月2日用原来的牛奶做燕麦粥，不需要买新的。" scrubbed in /chat & /plan
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "1月2日用原来的牛奶做燕麦粥，不需要买新的。"}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        r_p2 = client.post("/api/v1/agent/chat", headers=headers, json={
            "message": "牛奶保质期至2027-01-01，帮我排菜", "date": "2027-01-02", "fridge_scope": "local",
            "context": {"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "category": "蛋奶"}]},
        })
        assert r_p2.status_code == 200
        assert "不需要买新的" not in r_p2.json()["reply"] and "原来的牛奶" not in r_p2.json()["reply"], r_p2.json()

        # B-P1-3: "牛奶一盒和酸奶一盒，保质期都到2026-12-30" -> both marked expired, no fake item
        monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
        pf_all = client.post("/api/v1/agent/parse-fridge", headers=headers, json={"text": "牛奶一盒和酸奶一盒，保质期都到2026-12-30"})
        assert pf_all.status_code == 200
        all_items = pf_all.json()["items"]
        assert [i["name"] for i in all_items] == ["牛奶", "酸奶"], all_items
        assert all(i.get("expiryDate") == "2026-12-30" and i.get("status") == "review" for i in all_items), all_items
        monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

        # B-P1-4: 已售尽 / 一周半前新买 / 数周前新买 lock 2026-12-24
        for rem in ("今天补货，牛奶已售尽", "一周半前新买", "数周前新买"):
            rm4 = collab_rooms.handle_collab_action(db_path, OWNER, {"action": "createMenu", "hostName": "甲", "name": f"R21_{rem[:3]}"})["room"]
            s0 = collab_rooms.handle_collab_action(db_path, OWNER, {
                "action": "changeFridge", "code": rm4["code"], "expectedRevision": 0,
                "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "category": "蛋奶"}],
            })["room"]
            s1 = collab_rooms.handle_collab_action(db_path, OWNER, {
                "action": "changeFridge", "code": rm4["code"], "expectedRevision": s0["revision"],
                "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": rem}],
            })["room"]
            assert s1["items"][0]["storedDate"] == "2026-12-24", (rem, s1["items"][0])

        # B-P1-5: 用水浸24小时 / 在水里放了七天 perishable across all 3 categories
        for rem in ("用水浸24小时", "在水里放了七天"):
            for cat in ("熟食冷冻", "蛋奶", "粮油"):
                assert dining_agent._fridge_remind_after("木耳", cat, rem) == 3, (rem, cat)
                assert dining_agent._annotate_fridge([{"name": "木耳", "storedDate": "2026-12-24", "category": cat, "remark": rem}], "2026-12-31") == []

        # B-P1-6: 喝了它吧 / 放心地喝吧 / 喝了也没事 / 把这盒牛奶喝掉吧 / 不影响饮用 scrubbed everywhere
        monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
        for txt, bad in (
            ("牛奶过期了。喝了它吧。", "喝了它吧"),
            ("牛奶过期了，放心地喝吧。", "放心地喝"),
            ("牛奶过期了，喝了也没事。", "也没事"),
            ("牛奶过期了，把这盒牛奶喝掉吧。", "喝掉吧"),
            ("牛奶过期了，不影响饮用。", "不影响饮用"),
        ):
            assert bad not in openai_agent.sanitize_spoiled_remark(txt), txt
            pf6 = client.post("/api/v1/agent/parse-fridge", headers=headers, json={"text": txt})
            assert pf6.status_code == 200 and [i["name"] for i in pf6.json()["items"]] == ["牛奶"], (txt, pf6.json()["items"])
            assert bad not in json.dumps(pf6.json(), ensure_ascii=False), (txt, pf6.json())
        monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

        # B-P1-7: "牛奶，保质期至2026-12-30。刚买了两个苹果，帮我登记苹果。" -> apple NOT tainted with milk's expiry!
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {
                "role": "assistant", "content": "已为你登记苹果。",
                "tool_calls": [{"id": "tc_r21p7", "type": "function", "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                    "summary": "登记苹果 2 个", "added": [{"name": "苹果", "amount": 2, "unit": "个"}],
                }, ensure_ascii=False)}}],
            }, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        chat_p7 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=db_path, openid=OWNER, message="牛奶，保质期至2026-12-30。刚买了两个苹果，帮我登记苹果。",
            fridge_scope="local", client_context={"fridge_items": []},
        ))
        ac7 = next(a for a in chat_p7["actions"] if a["type"] == "update_fridge")
        ap7 = ac7["payload"]["added"][0]
        assert ap7["name"] == "苹果" and not ap7.get("expiryDate") and ap7.get("status") != "review", ap7

        # B-P1-8: /fridge/quick-text "牛奶一盒，已经变质了，保质期至2027-01-20" stays spoiled/urgent!
        qt8 = client.post("/api/v1/fridge/quick-text", headers={"X-Wx-Openid": "o_r21_qt8"}, json={"text": "牛奶一盒，已经变质了，保质期至2027-01-20"})
        assert qt8.status_code == 200
        m8 = qt8.json()["items"][0]
        assert m8["shelf_life_days"] == 1 and m8["days_left"] <= 0 and m8["freshness"] == "urgent", m8


def test_audit_v340_r22_all_6_p0_and_8_p1_fixes(monkeypatch, tmp_path):
    """Regression coverage for all 6 backend P0s & 8 backend P1s from R22 Codex Astra Ultra audit."""
    import asyncio
    import base64
    import io
    import json
    from datetime import date, datetime, timezone, timedelta
    import httpx
    from PIL import Image
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent, photo_vision
    from app.store import Store

    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    db_path = str(tmp_path / "r22.db")
    Store(db_path)
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r22")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)
    monkeypatch.setattr(openai_agent, "is_vision_enabled", lambda: True)
    main_mod.app.state.store = None
    main_mod.app.state.llm = None
    openai_agent._INITIALIZED_DBS.clear()
    openai_agent._reset_runtime_caches()

    with TestClient(main_mod.app) as client:
        # B-P0-1: Real 2-turn /chat ("我对鸡蛋过敏" -> "花生也是。") & /plan (taste_avoid_text="我对鸡蛋过敏", prompt="花生也是。")
        u1 = "o_r22_u1"
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {
                "role": "assistant", "content": "推荐花生粥。",
                "tool_calls": [{
                    "id": "tc_r22_p01", "type": "function",
                    "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                        "mode": "add", "date": "2026-12-31", "headline": "推荐花生粥",
                        "dishes": [{"title": "花生粥", "category": "soup", "ingredients": [{"name": "花生", "amount": 50, "unit": "克"}]}],
                    }, ensure_ascii=False)},
                }],
            }, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        r_2t = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={
            "message": "花生也是。",
            "history": [{"role": "user", "content": "我对鸡蛋过敏"}],
            "fridge_scope": "local",
            "context": {"fridge_items": []},
        })
        assert r_2t.status_code == 200
        assert "花生粥" not in r_2t.json()["reply"] and not r_2t.json()["actions"], r_2t.json()
        av_plan = openai_agent.expand_avoid_terms([], "我对鸡蛋过敏", "花生也是。")
        assert "花生" in av_plan and "鸡蛋" in av_plan, av_plan

        # B-P0-2: /apply-action rejects stale peanut card & newline-split peanut card after allergy declaration!
        u2 = "o_r22_u2"
        rm2 = collab_rooms.handle_collab_action(db_path, u2, {"action": "createMenu", "hostName": "甲", "name": "R22Room"})["room"]
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "已记录你的过敏要求。"}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={
            "message": "我对花生仁过敏", "room_code": rm2["code"], "fridge_scope": "room",
        })
        app_peanut = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u2}, json={
            "action_id": "act_r22_old_peanut", "type": "add_dishes", "room_code": rm2["code"],
            "payload": {"date": "2026-12-31", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生", "amount": 50, "unit": "克"}]}]},
        })
        assert app_peanut.status_code == 422, app_peanut.text
        app_nl = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u2}, json={
            "action_id": "act_r22_old_nl", "type": "add_dishes", "room_code": rm2["code"],
            "payload": {"date": "2026-12-31", "dishes": [{"title": "大米粥", "ingredients": [{"name": "大米"}], "steps": [{"text": "加入花\n生，煮10分钟"}]}]},
        })
        assert app_nl.status_code == 422, app_nl.text

        # B-P0-3 & B-P0-4: 花生一吃就过敏 / 花生吃了会过敏 & CR / U+2028 / fullwidth space split allergen
        for phrase in ("花生一吃就过敏", "花生吃了会过敏", "我是花生过敏体质", "我对花生蛋白过敏"):
            av = openai_agent.expand_avoid_terms([], phrase)
            assert "花生" in av, (phrase, av)
        for bad_step in ("加入花\r生，煮10分钟", "加入花\u2028生，煮10分钟", "加入花\n\u3000生，煮10分钟"):
            assert openai_agent._dish_violates_avoids(
                {"title": "大米粥", "ingredients": [{"name": "大米"}], "steps": [{"text": bad_step}]},
                openai_agent.expand_avoid_terms(["花生是我和女儿的过敏原"]),
            ), repr(bad_step)

        # B-P0-5 & B-P0-6: Local fallback recipe analyze-photo scrubs 硼砂/杀蜱剂/碘伏/花露水/玻璃清洗剂; 水银/碘酊/油污净/马桶疏通剂/洗面奶 blocked everywhere
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (240, 230, 210)).save(buf, format="JPEG")
        jpg_bytes = buf.getvalue()
        tiny_b64 = base64.b64encode(jpg_bytes).decode("ascii")
        monkeypatch.setattr(openai_agent, "is_vision_enabled", lambda: False)
        for chem in ("硼砂", "杀蜱剂", "碘伏", "花露水", "玻璃清洗剂", "水银", "碘酊", "油污净", "马桶疏通剂", "洗面奶"):
            r_loc = client.post("/api/v1/collab/analyze-photo", headers={"X-Wx-Openid": "o_r22_u5"}, json={
                "mime": "image/jpeg", "data_base64": tiny_b64, "mode": "recipe", "text": f"黄瓜1根，{chem}",
            })
            assert r_loc.status_code == 200
            assert chem not in json.dumps(r_loc.json(), ensure_ascii=False), (chem, r_loc.json())
            assert openai_agent.has_toxic_chemical(chem), chem
        monkeypatch.setattr(openai_agent, "is_vision_enabled", lambda: True)

        # B-P1-1: "牛奶已经变味了，帮我排菜" & "牛奶包装已经胀袋，帮我排菜" exclude milk before check_shopping_gap
        for sp_msg in ("牛奶已经变味了，帮我排菜", "牛奶包装已经胀袋，帮我排菜"):
            gcalls = []
            def _tr_sp(req: httpx.Request, _gc=gcalls) -> httpx.Response:
                _gc.append(json.loads(req.content.decode("utf-8")))
                if len(_gc) == 1:
                    return httpx.Response(200, json={
                        "choices": [{"message": {
                            "role": "assistant", "content": "",
                            "tool_calls": [{"id": "tc_sp1", "type": "function", "function": {"name": "check_shopping_gap", "arguments": json.dumps({"ingredient_names": ["牛奶"]}, ensure_ascii=False)}}],
                        }, "finish_reason": "tool_calls"}],
                        "usage": {"prompt_tokens": 50, "completion_tokens": 50},
                    })
                return httpx.Response(200, json={
                    "choices": [{"message": {"role": "assistant", "content": "牛奶已变质请勿饮用，建议另购新鲜牛奶。"}}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 50},
                })
            monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(_tr_sp))
            r_sp = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": "o_r22_sp"}, json={
                "message": sp_msg, "date": "2026-12-31", "fridge_scope": "local",
                "context": {"fridge_items": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-28", "category": "蛋奶"}]},
            })
            assert r_sp.status_code == 200
            assert "优先消耗临期食材：牛奶" not in gcalls[0]["messages"][0]["content"], sp_msg
            tgap = json.loads(next(m["content"] for m in gcalls[1]["messages"] if m.get("role") == "tool"))
            assert "牛奶" not in (tgap.get("covered_by_fridge") or []) and "牛奶" in (tgap.get("need_to_buy") or []), (sp_msg, tgap)

        # B-P1-2 & B-P1-3: Empty fridge + "牛奶保质期至2027-01-01，帮我排菜" target 2027-01-02 & "把上次买的牛奶倒进燕麦里。"
        for bad_reply in ("1月2日用原来的牛奶做燕麦粥，不需要买新的。", "1月2日把上次买的牛奶倒进燕麦里。"):
            monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req, _r=bad_reply: httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": _r}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 50},
            })))
            r_ef = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": "o_r22_ef"}, json={
                "message": "牛奶保质期至2027-01-01，帮我排菜", "date": "2027-01-02", "fridge_scope": "local",
                "context": {"fridge_items": []},
            })
            assert r_ef.status_code == 200
            assert bad_reply not in r_ef.json()["reply"] and ("请勿" in r_ef.json()["reply"] or "另购新鲜" in r_ef.json()["reply"]), (bad_reply, r_ef.json())

        # B-P1-4 & B-P1-5: 抢购一空 / 一盒牛奶都没有了 / 前些天新买 / 12月初新买 / 已经卖没了 & 浸 24 小时 / 水里放了七天
        for rem in ("今天补货，牛奶已经被抢购一空", "今天补货，店里一盒牛奶都没有了", "前些天新买", "12月初新买", "今天补货，牛奶已经卖没了"):
            rm4 = collab_rooms.handle_collab_action(db_path, "o_r22_f4", {"action": "createMenu", "hostName": "甲", "name": f"R22_{rem[:3]}"})["room"]
            s0 = collab_rooms.handle_collab_action(db_path, "o_r22_f4", {
                "action": "changeFridge", "code": rm4["code"], "expectedRevision": 0,
                "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "category": "蛋奶"}],
            })["room"]
            s1 = collab_rooms.handle_collab_action(db_path, "o_r22_f4", {
                "action": "changeFridge", "code": rm4["code"], "expectedRevision": s0["revision"],
                "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": rem}],
            })["room"]
            assert s1["items"][0]["storedDate"] == "2026-12-24", (rem, s1["items"][0])
        for rem in ("用水浸 24 小时", "水里放了七天"):
            for cat in ("熟食冷冻", "蛋奶", "粮油"):
                assert dining_agent._annotate_fridge([{"name": "木耳", "storedDate": "2026-12-24", "category": cat, "remark": rem}], "2026-12-31") == []

        # B-P1-6: 可以给孩子喝 / 直接饮用即可 / 放心大胆喝吧 / 喝了也不会有事 / 请喝掉 / 喝了也没什么事
        monkeypatch.setattr(openai_agent, "is_configured", lambda: False)
        for txt, bad in (
            ("牛奶过期了，可以给孩子喝。", "给孩子喝"),
            ("牛奶过期了，直接饮用即可。", "直接饮用"),
            ("牛奶过期了，放心大胆喝吧。", "大胆喝"),
            ("牛奶过期了，喝了也不会有事。", "不会有事"),
            ("牛奶过期了，请喝掉。", "请喝掉"),
            ("牛奶过期了，喝了也没什么事。", "没什么事"),
        ):
            pf6 = client.post("/api/v1/agent/parse-fridge", headers={"X-Wx-Openid": "o_r22_p6"}, json={"text": txt})
            assert pf6.status_code == 200 and [i["name"] for i in pf6.json()["items"]] == ["牛奶"], (txt, pf6.json()["items"])
            assert bad not in json.dumps(pf6.json(), ensure_ascii=False), (txt, pf6.json())
        monkeypatch.setattr(openai_agent, "is_configured", lambda: True)

        # B-P1-7: "冰箱里还有一盒牛奶。保质期至2026-12-30。刚买了两个苹果，帮我登记苹果。" -> apple untouched!
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {
                "role": "assistant", "content": "已为你登记苹果。",
                "tool_calls": [{"id": "tc_r22p7", "type": "function", "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                    "summary": "登记苹果 2 个", "added": [{"name": "苹果", "amount": 2, "unit": "个"}],
                }, ensure_ascii=False)}}],
            }, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        chat_p7 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=db_path, openid="o_r22_p7", message="冰箱里还有一盒牛奶。保质期至2026-12-30。刚买了两个苹果，帮我登记苹果。",
            fridge_scope="local", client_context={"fridge_items": []},
        ))
        ap7 = next(a for a in chat_p7["actions"] if a["type"] == "update_fridge")["payload"]["added"][0]
        assert ap7["name"] == "苹果" and not ap7.get("expiryDate") and ap7.get("status") != "review", ap7

        # B-P1-8: /fridge/quick-text "牛奶一盒，已经变质了但保质期至2027-01-20" on 2027-01-01 -> no fake '但', stays urgent!
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2027, 1, 1, 12, 0, tzinfo=cn_tz))
        qt8 = client.post("/api/v1/fridge/quick-text", headers={"X-Wx-Openid": "o_r22_qt8"}, json={"text": "牛奶一盒，已经变质了但保质期至2027-01-20"})
        assert qt8.status_code == 200
        its8 = qt8.json()["items"]
        assert [i["name"] for i in its8] == ["牛奶"], its8
        assert its8[0]["shelf_life_days"] == 1 and its8[0]["days_left"] <= 0 and its8[0]["freshness"] == "urgent", its8


def test_audit_v340_r23_all_7_p0_and_10_p1_fixes(monkeypatch, tmp_path):
    """Regression coverage for all 7 backend P0s & 10 backend P1s from R23 Codex Astra Ultra audit."""
    import asyncio
    import base64
    import io
    import json
    import time as _time
    from datetime import date, datetime, timezone, timedelta
    import httpx
    from PIL import Image
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent
    from app.store import Store

    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    db_path = str(tmp_path / "r23.db")
    Store(db_path)
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r23")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)
    monkeypatch.setattr(openai_agent, "is_vision_enabled", lambda: True)
    main_mod.app.state.store = None
    main_mod.app.state.llm = None
    openai_agent._INITIALIZED_DBS.clear()
    openai_agent._reset_runtime_caches()

    with TestClient(main_mod.app) as client:
        # B-P0-1: /chat plan_options.tasteAvoidText="我对鸡蛋过敏" + message="花生也是。" blocks peanut card & /apply-action!
        u1 = "o_r23_u1"
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {
                "role": "assistant", "content": "推荐花生粥。",
                "tool_calls": [{
                    "id": "tc_r23_p01", "type": "function",
                    "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                        "mode": "add", "date": "2026-12-31", "headline": "推荐花生粥",
                        "dishes": [{"title": "花生粥", "category": "soup", "ingredients": [{"name": "花生", "amount": 50, "unit": "克"}]}],
                    }, ensure_ascii=False)},
                }],
            }, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        r_p01 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={
            "message": "花生也是。", "fridge_scope": "local",
            "context": {"fridge_items": [], "plan_options": {"tasteAvoidText": "我对鸡蛋过敏"}},
        })
        assert r_p01.status_code == 200
        assert "花生粥" not in r_p01.json()["reply"] and not r_p01.json()["actions"], r_p01.json()

        # B-P0-2: Active constraints persisted in SQLite survive 260 other users & in-memory cache clear!
        u2 = "o_r23_u2"
        rm2 = collab_rooms.handle_collab_action(db_path, u2, {"action": "createMenu", "hostName": "甲", "name": "R23Room"})["room"]
        dining_agent._record_active_constraints(db_path, u2, rm2["code"], openai_agent.expand_avoid_terms([], "我对花生仁过敏"), False)
        for i in range(260):
            dining_agent._record_active_constraints(db_path, f"other_{i}", f"R{i:04d}", ["虾"], False)
        dining_agent._clear_active_constraints()  # simulates process restart / memory clear
        app_after_260 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u2}, json={
            "action_id": "act_r23_stale_p02", "type": "add_dishes", "room_code": rm2["code"],
            "payload": {"date": "2026-12-31", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生"}]}]},
        })
        assert app_after_260.status_code == 422, app_after_260.text

        # B-P0-3, B-P0-4, B-P0-5: 花生我一吃就过敏 / 花生吃完会过敏 / 花生吃了以后会过敏; 长生果 / Peanut Butter; ZWJ/ZWNJ/WJ/SHY
        for phrase in ("花生我一吃就过敏", "花生我吃了会过敏", "花生吃完会过敏", "花生吃了以后会过敏"):
            av = openai_agent.expand_avoid_terms([], phrase)
            assert "花生" in av, (phrase, av)
        av_p = openai_agent.expand_avoid_terms(["我对花生过敏"])
        for ing in ("长生果", "Peanut Butter"):
            assert openai_agent._dish_violates_avoids({"title": "杂粮粥", "ingredients": [{"name": ing}]}, av_p), ing
        for ch in ("\u200d", "\u200c", "\u2060", "\u00ad", "\u2002", "\u202f"):
            assert openai_agent._dish_violates_avoids({"title": "大米粥", "ingredients": [{"name": "大米"}], "steps": [{"text": f"加入花{ch}生，煮10分钟"}]}, av_p), repr(ch)
            assert openai_agent.has_toxic_chemical(f"水{ch}银"), repr(ch)

        # B-P0-6 & B-P0-7: 乙二醇/工业盐/漱口水/氢氧化钾/水垢清除剂 & recipe vision flavor/alternatives toxic chem (fresh + cached)
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (240, 230, 210)).save(buf, format="JPEG")
        tiny_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        monkeypatch.setattr(openai_agent, "is_vision_enabled", lambda: False)
        for chem in ("乙二醇", "工业盐", "漱口水", "氢氧化钾", "水垢清除剂", "沐浴乳", "油烟净"):
            r_loc = client.post("/api/v1/collab/analyze-photo", headers={"X-Wx-Openid": "o_r23_u6"}, json={
                "mime": "image/jpeg", "data_base64": tiny_b64, "mode": "recipe", "text": f"黄瓜1根，{chem}",
            })
            assert r_loc.status_code == 200 and chem not in json.dumps(r_loc.json(), ensure_ascii=False), (chem, r_loc.json())
        monkeypatch.setattr(openai_agent, "is_vision_enabled", lambda: True)
        monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({
                "dish_name": "凉拌黄瓜", "kind": "食物", "tentative": False,
                "alternatives": ["水银"], "flavor": "加水银调味", "cook_time_min": 5,
                "cook_steps": ["拍黄瓜"], "ingredients": [{"name": "黄瓜", "amount": 1, "unit": "根", "confidence": 0.9}],
                "dishes": [], "tip": "清爽开胃",
            }, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        for _ in range(2):  # fresh + cached!
            r_p07 = client.post("/api/v1/collab/analyze-photo", headers={"X-Wx-Openid": "o_r23_u7"}, json={
                "mime": "image/jpeg", "data_base64": tiny_b64, "mode": "recipe", "text": "黄瓜",
            })
            assert r_p07.status_code == 200
            d07 = r_p07.json()
            assert "水银" not in json.dumps(d07, ensure_ascii=False), d07
            assert d07["subject"]["kind"] != "食物", d07

        # B-P1-1: 牛奶包装已经鼓包 / 牛奶有股馊味 excluded before check_shopping_gap
        for sp_msg in ("牛奶包装已经鼓包，帮我排菜", "牛奶有股馊味，帮我排菜"):
            assert openai_agent.is_spoiled_text(sp_msg, today=date(2026, 12, 31), explicit_only=True), sp_msg

        # B-P1-2 & B-P1-3: Empty fridge + "牛奶一盒，保质期至2027-01-01，帮我排菜" target 2027-01-02 + "上一次买的"/"昨天买的"
        for msg_ef, bad_rep in (
            ("牛奶一盒，保质期至2027-01-01，帮我排菜", "1月2日用原来的牛奶做燕麦粥，不需要买新的。"),
            ("牛奶一盒。保质期至2027-01-01。帮我排菜", "1月2日把上一次买的牛奶倒进燕麦里。"),
            ("牛奶一盒，保质期至2027-01-01，帮我排菜", "1月2日把昨天买的牛奶倒进燕麦里。"),
        ):
            monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req, _r=bad_rep: httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": _r}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 50},
            })))
            r_ef = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": "o_r23_ef"}, json={
                "message": msg_ef, "date": "2027-01-02", "fridge_scope": "local", "context": {"fridge_items": []},
            })
            assert r_ef.status_code == 200
            rep = r_ef.json()["reply"]
            assert "用原来的牛奶" not in rep and "上一次买的牛奶" not in rep and "昨天买的牛奶" not in rep, (msg_ef, rep)

        # B-P1-4: Stale old-stock step card rejected (422) after room milk expiry shortened to 2027-01-01!
        u4 = "o_r23_u4"
        rm4 = collab_rooms.handle_collab_action(db_path, u4, {"action": "createMenu", "hostName": "甲", "name": "R23P14"})["room"]
        collab_rooms.handle_collab_action(db_path, u4, {
            "action": "batchFridge", "code": rm4["code"],
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "expiryDate": "2027-01-01", "expirySource": "manual"}],
            "removed": [],
        })
        app_p14 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u4}, json={
            "action_id": "act_r23_p14", "type": "add_dishes", "room_code": rm4["code"],
            "payload": {"date": "2027-01-02", "dishes": [{"title": "牛奶燕麦粥", "ingredients": [{"name": "牛奶"}], "steps": [{"text": "把上次买的牛奶倒进燕麦里。"}]}]},
        })
        assert app_p14.status_code == 422, app_p14.text

        # B-P1-5 & B-P1-6: Restock guards (没来得及买牛奶 / 全让别人买走了 / 本月初新买 / 十二月初新买) & Hydrated wood-ear
        for rem in ("今天补货，没来得及买牛奶", "今天补货，牛奶全让别人买走了", "本月初新买", "十二月初新买"):
            rm5 = collab_rooms.handle_collab_action(db_path, "o_r23_f5", {"action": "createMenu", "hostName": "甲", "name": f"R{rem[:4]}"})["room"]
            s0 = collab_rooms.handle_collab_action(db_path, "o_r23_f5", {
                "action": "batchFridge", "code": rm5["code"],
                "added": [{"name": "牛奶", "amount": 2, "unit": "盒", "storedDate": "2026-12-24", "category": "蛋奶"}], "removed": [],
            })["room"]
            s1 = collab_rooms.handle_collab_action(db_path, "o_r23_f5", {
                "action": "changeFridge", "code": rm5["code"], "expectedRevision": s0["revision"],
                "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "remark": rem}],
            })["room"]
            assert s1["items"][0]["storedDate"] == "2026-12-24", (rem, s1["items"][0])
        for rem in ("水里已经放了七天", "水里面放了七天", "清水中静置七天", "浸入水中24小时", "浸一整夜"):
            for cat in ("熟食冷冻", "蛋奶", "粮油"):
                assert dining_agent._annotate_fridge([{"name": "木耳", "storedDate": "2026-12-24", "category": cat, "remark": rem}], "2026-12-31") == []

        # B-P1-7 & B-P1-8: 可以继续给孩子喝 / 给孩子喝吧 / 可以放心给孩子喝 + fake advice items[].name dropped fresh & cached & apply-action!
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({
                "summary": "牛奶过期了，可以继续给孩子喝。",
                "items": [
                    {"name": "牛奶", "amount": 1, "unit": "盒", "days_ago": 0, "remark": "牛奶过期了，可以放心给孩子喝。"},
                    {"name": "可以给孩子喝", "amount": 1, "unit": "份", "days_ago": 0, "remark": ""},
                    {"name": "请喝掉", "amount": 1, "unit": "份", "days_ago": 0, "remark": ""},
                ],
            }, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        for _ in range(2):
            pf8 = client.post("/api/v1/agent/parse-fridge", headers={"X-Wx-Openid": "o_r23_p8"}, json={"text": "牛奶过期了，可以继续给孩子喝。"})
            assert pf8.status_code == 200
            assert [i["name"] for i in pf8.json()["items"]] == ["牛奶"], pf8.json()
            assert "给孩子喝" not in json.dumps(pf8.json(), ensure_ascii=False), pf8.json()
        bad_ap = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": "o_r23_p8"}, json={
            "action_id": "act_r23_fake_adv", "type": "update_fridge", "fridge_scope": "local",
            "payload": {"added": [{"name": "可以给孩子喝", "amount": 1, "unit": "份"}], "removed_names": []},
        })
        assert bad_ap.status_code == 422, bad_ap.text

        # B-P1-9: Cross-sentence "牛奶一盒。保质期至2027-01-01。再加苹果两个。" binds 2027-01-01 to 牛奶, leaves 苹果 clean!
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {
                "role": "assistant", "content": "已为你登记牛奶和苹果。",
                "tool_calls": [{"id": "tc_r23p9", "type": "function", "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                    "summary": "登记牛奶和苹果",
                    "added": [{"name": "牛奶", "amount": 1, "unit": "盒"}, {"name": "苹果", "amount": 2, "unit": "个"}],
                }, ensure_ascii=False)}}],
            }, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        chat_p9 = asyncio.run(dining_agent.run_agent_chat_async(
            db_path=db_path, openid="o_r23_p9", message="牛奶一盒。保质期至2027-01-01。再加苹果两个。",
            fridge_scope="local", client_context={"fridge_items": []},
        ))
        added_p9 = next(a for a in chat_p9["actions"] if a["type"] == "update_fridge")["payload"]["added"]
        m_p9 = next(x for x in added_p9 if x["name"] == "牛奶")
        a_p9 = next(x for x in added_p9 if x["name"] == "苹果")
        assert m_p9.get("expiryDate") == "2027-01-01" and not a_p9.get("expiryDate"), added_p9

        # B-P1-10: quick-text "牛奶一盒，虽然已经变质了但保质期至2027-01-20" & "牛奶一盒，包装已经胀袋" -> only 牛奶, urgent!
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2027, 1, 1, 12, 0, tzinfo=cn_tz))
        for qtxt in ("牛奶一盒，虽然已经变质了但保质期至2027-01-20", "牛奶一盒，包装已经胀袋"):
            qt10 = client.post("/api/v1/fridge/quick-text", headers={"X-Wx-Openid": "o_r23_qt10"}, json={"text": qtxt})
            assert qt10.status_code == 200
            its10 = qt10.json()["items"]
            assert [i["name"] for i in its10] == ["牛奶"], (qtxt, its10)
            assert its10[0]["shelf_life_days"] == 1 and its10[0]["days_left"] <= 0 and its10[0]["freshness"] == "urgent", (qtxt, its10)


def test_audit_v340_r24_all_7_p0_and_12_p1_fixes(monkeypatch, tmp_path):
    """Regression coverage for all R24 architectural, concurrency, and safety fixes."""
    import asyncio
    import base64
    import io
    import json
    from datetime import date, datetime, timezone, timedelta
    import httpx
    from PIL import Image
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent
    from app.store import Store

    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    db_path = str(tmp_path / "r24.db")
    Store(db_path)
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r24")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    monkeypatch.setattr(openai_agent, "is_configured", lambda: True)
    monkeypatch.setattr(openai_agent, "is_vision_enabled", lambda: True)
    main_mod.app.state.store = None
    main_mod.app.state.llm = None
    openai_agent._INITIALIZED_DBS.clear()
    openai_agent._reset_runtime_caches()

    with TestClient(main_mod.app) as client:
        # R24-P0-1: tasteAvoidText="我对鸡蛋过敏" + intermediate turn "帮我排菜" + turn 2 "花生也是。"
        av01 = openai_agent.expand_avoid_terms([], "我对鸡蛋过敏", "帮我排菜", "花生也是。")
        assert "花生" in av01 and "鸡蛋" in av01, av01

        # R24-P0-2: Sliding-window allergy persisted in SQLite survives 4 neutral turns (scrolling past 8-msg window) + memory clear!
        u2 = "o_r24_u2"
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {
                "role": "assistant", "content": "推荐花生粥。",
                "tool_calls": [{"id": "tc_r24p2", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                    "mode": "add", "date": "2026-12-31", "headline": "推荐花生粥",
                    "dishes": [{"title": "花生粥", "category": "soup", "ingredients": [{"name": "花生", "amount": 50, "unit": "克"}]}],
                }, ensure_ascii=False)}}],
            }, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        hist_p2: list[dict[str, str]] = []
        for turn_msg in ("我对花生仁过敏", "普通对话1", "普通对话2", "普通对话3", "普通对话4"):
            r_t = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={
                "message": turn_msg, "history": hist_p2[-8:],
                "fridge_scope": "local", "context": {"fridge_items": []},
            })
            assert r_t.status_code == 200
            hist_p2.extend([{"role": "user", "content": turn_msg}, {"role": "assistant", "content": r_t.json()["reply"]}])
        dining_agent._clear_active_constraints()  # simulates process restart / memory clear
        r_p2 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={
            "message": "再来一道粥",
            "history": hist_p2[-8:],
            "fridge_scope": "local", "context": {"fridge_items": []},
        })
        assert r_p2.status_code == 200 and not r_p2.json()["actions"], r_p2.json()

        # R24-P0-3, P0-4, P0-5, P0-6, P0-7
        for phrase in ("吃完花生我会过敏", "花生吃了我就会过敏", "吃了花生以后我会过敏", "我对Peanut过敏", "我对花\u200d生过敏"):
            assert "花生" in openai_agent.expand_avoid_terms([], phrase), phrase
        assert openai_agent._dish_violates_avoids({"title": "杂粮粥", "ingredients": [{"name": "Groundnut"}]}, openai_agent.expand_avoid_terms([], "我对花生过敏"))
        for ing in ("Egg", "Eggs", "egg yolk"):
            assert openai_agent._dish_violates_avoids({"title": "布丁", "ingredients": [{"name": ing}]}, openai_agent.expand_avoid_terms([], "我对鸡蛋过敏")), ing
        assert not openai_agent._dish_violates_avoids({"title": "炒茄子", "ingredients": [{"name": "eggplant"}]}, openai_agent.expand_avoid_terms([], "我对鸡蛋过敏"))
        assert openai_agent._dish_violates_avoids({"title": "粥", "ingredients": [{"name": "大米"}], "steps": [{"text": "加入花\ufe0f生"}]}, openai_agent.expand_avoid_terms([], "我对花生过敏"))
        assert openai_agent.has_toxic_chemical("水\ufe0e银") and openai_agent.has_toxic_chemical("过氧乙酸") and openai_agent.has_toxic_chemical("洗衣皂")
        assert openai_agent._dish_violates_avoids({"title": "拌黄瓜", "ingredients": [{"name": "黄瓜", "unit": "根（加水银）"}]}, [])
        assert openai_agent._dish_violates_avoids({"title": "拌黄瓜", "ingredients": [{"name": "黄瓜", "unit": "根（加花生）"}]}, openai_agent.expand_avoid_terms([], "我对花生过敏"))

        # R24-P1-1, P1-2, P1-3 (cross-room fridge check on apply-action!)
        assert openai_agent.is_spoiled_text("牛奶已经长霉了", today=date(2026, 12, 31), explicit_only=True)
        assert openai_agent.is_spoiled_text("牛奶包装已经胀包", today=date(2026, 12, 31), explicit_only=True)
        u3 = "o_r24_u3"
        rmA = collab_rooms.handle_collab_action(db_path, u3, {"action": "createMenu", "hostName": "甲", "name": "RoomA"})["room"]
        rmB = collab_rooms.handle_collab_action(db_path, u3, {"action": "createMenu", "hostName": "甲", "name": "RoomB"})["room"]
        collab_rooms.handle_collab_action(db_path, u3, {
            "action": "batchFridge", "code": rmB["code"],
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "expiryDate": "2027-01-01", "expirySource": "manual"}],
            "removed": [],
        })
        app_cross = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u3}, json={
            "action_id": "act_r24_cross", "type": "add_dishes", "room_code": rmA["code"], "fridge_scope": "room",
            "payload": {"date": "2027-01-02", "dishes": [{"title": "燕麦粥", "ingredients": [{"name": "牛奶"}], "steps": [{"text": "把前两天买的牛奶倒进燕麦里。"}]}]},
        })
        assert app_cross.status_code == 422, app_cross.text

        # R24-P1-7 & P1-8: import-recipe & apply-action reject spoiled+unsafe_consume_advice steps!
        app_adv_step = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u3}, json={
            "action_id": "act_r24_advstep", "type": "save_recipes", "room_code": rmA["code"],
            "payload": {"recipes": [{"title": "热牛奶", "ingredients": [{"name": "牛奶"}], "steps": [{"text": "牛奶过期了，可以继续给孩子喝。"}]}]},
        })
        assert app_adv_step.status_code == 422, app_adv_step.text

        # R24-P1-9: "牛奶一盒。保质期至2027-01-01再加苹果两个。" & "牛奶一盒，包装上写着保质期至2027-01-01。再加苹果两个。"
        for txt in ("牛奶一盒。保质期至2027-01-01再加苹果两个。", "牛奶一盒，包装上写着保质期至2027-01-01。再加苹果两个。"):
            its = [{"name": "牛奶"}, {"name": "苹果"}]
            openai_agent._apply_calendar_expiry_context_to_items(its, txt, today=date(2026, 12, 31))
            assert its[0].get("expiryDate") == "2027-01-01" and not its[1].get("expiryDate"), (txt, its)

        # R24-P1-10: quick-text "牛奶一盒，有一股馊味" & "牛奶一盒，已经有馊味了"
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2027, 1, 1, 12, 0, tzinfo=cn_tz))
        for qtxt in ("牛奶一盒，有一股馊味", "牛奶一盒，已经有馊味了"):
            qt = client.post("/api/v1/fridge/quick-text", headers={"X-Wx-Openid": "o_r24_qt"}, json={"text": qtxt})
            assert qt.status_code == 200 and [i["name"] for i in qt.json()["items"]] == ["牛奶"], (qtxt, qt.json())
            assert qt.json()["items"][0]["freshness"] == "urgent", (qtxt, qt.json())

        # R24-P1-11: "今晚吃全素" in Room A MUST NOT permanently block beef noodles in Room B with meatRatio=100!
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
        u11 = "o_r24_u11"
        rm11a = collab_rooms.handle_collab_action(db_path, u11, {"action": "createMenu", "hostName": "甲", "name": "VegA"})["room"]
        rm11b = collab_rooms.handle_collab_action(db_path, u11, {"action": "createMenu", "hostName": "甲", "name": "MeatB"})["room"]
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "今晚全素安排好了。"}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 50},
        })))
        client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u11}, json={"message": "今晚吃全素", "room_code": rm11a["code"], "fridge_scope": "local"})
        dining_agent._clear_active_constraints()
        app_beef = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u11}, json={
            "action_id": "act_r24_beef", "type": "add_dishes", "room_code": rm11b["code"],
            "plan_options": {"meatRatio": 100},
            "payload": {"date": "2026-12-31", "dishes": [{"title": "红烧牛肉面", "ingredients": [{"name": "牛肉"}]}]},
        })
        assert app_beef.status_code == 200, app_beef.text

        # R24-P1-12: Stale expected_delete_gen cannot write constraints back after deleteAccount!
        u12 = "o_r24_u12"
        gen0 = collab_rooms.read_account_delete_gen(db_path, u12)
        collab_rooms.handle_collab_action(db_path, u12, {"action": "deleteAccount"})
        dining_agent._record_active_constraints(db_path, u12, "", ["花生"], False, expected_delete_gen=gen0)
        assert dining_agent._persisted_avoid_terms(db_path, u12, "") == []


def test_audit_v340_r25_all_3_p0_and_7_p1_fixes(tmp_path, monkeypatch):
    import io, json, sqlite3, threading
    from datetime import date, datetime, timezone, timedelta
    from PIL import Image
    import httpx
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent
    from app.store import Store

    db_path = str(tmp_path / "r25.db")
    Store(db_path)
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r25")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    main_mod.app.state.store = None
    main_mod.app.state.llm = None
    openai_agent._INITIALIZED_DBS.clear()
    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    openai_agent._reset_runtime_caches()
    dining_agent._clear_active_constraints()

    buf = io.BytesIO()
    Image.new("RGB", (96, 96), (220, 180, 120)).save(buf, format="JPEG")
    jpg_bytes = buf.getvalue()

    with TestClient(main_mod.app) as client:
        # B-P0-1a: Single-photo recipe with allergy unit & cross-step split (fresh & cached!)
        u1 = "o_r25_u1"
        monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": json.dumps({
                "dish_name": "凉拌黄瓜", "kind": "食物", "flavor": "清爽", "cook_time_min": 5, "tip": "清爽开胃",
                "ingredients": [{"name": "黄瓜", "amount": 1, "unit": "根（加花生）", "confidence": 0.9}],
                "cook_steps": ["拍碎黄瓜", "加入花", "生拌匀"], "alternatives": [], "tentative": False, "dishes": [],
            }, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 40},
        })))
        v1 = openai_agent.analyze_photo_vision(jpg_bytes, mode="recipe", text="我对花生过敏", db_path=db_path, openid=u1)
        v2 = openai_agent.analyze_photo_vision(jpg_bytes, mode="recipe", text="我对花生过敏", db_path=db_path, openid=u1)
        for v in (v1, v2):
            assert v is not None and v["subject"]["kind"] != "食物", v
            assert "花生" not in json.dumps(v, ensure_ascii=False), v
        # Cross-step toxic chem split in single-photo recipe
        openai_agent._reset_runtime_caches()
        monkeypatch.setattr(openai_agent, "_TEST_SYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": json.dumps({
                "dish_name": "凉拌黄瓜", "kind": "食物", "flavor": "清爽", "cook_time_min": 5, "tip": "清爽开胃",
                "ingredients": [{"name": "黄瓜", "amount": 1, "unit": "根", "confidence": 0.9}],
                "cook_steps": ["拍碎黄瓜", "加入水", "银拌匀"], "alternatives": [], "tentative": False, "dishes": [],
            }, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 40},
        })))
        vt = openai_agent.analyze_photo_vision(jpg_bytes, mode="recipe", text="", db_path=db_path, openid=u1)
        assert vt is not None and vt["subject"]["kind"] == "生活用品" and not vt["subject"].get("steps"), vt

        # B-P0-1b: /chat propose_fridge_update & /apply-action update_fridge reject toxic & allergen units
        for bad_unit in ("根（加水银）", "根（加花生）"):
            monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req, bu=bad_unit: httpx.Response(200, json={
                "choices": [{"message": {
                    "role": "assistant", "content": "已记录黄瓜。",
                    "tool_calls": [{"id": "tc_r25_fu", "type": "function", "function": {"name": "propose_fridge_update", "arguments": json.dumps({
                        "summary": "放入黄瓜",
                        "added": [{"name": "黄瓜", "amount": 1, "unit": bu, "category": "新鲜蔬菜"}],
                        "removed_names": [],
                    }, ensure_ascii=False)}}],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 40},
            })))
            r_fu = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={
                "message": "我对花生过敏，帮我把黄瓜放冰箱", "fridge_scope": "local",
            })
            assert r_fu.status_code == 200 and not r_fu.json()["actions"], (bad_unit, r_fu.json())
            r_au = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u1}, json={
                "action_id": f"act_r25_u_{len(bad_unit)}_{ord(bad_unit[-2])}", "type": "update_fridge", "fridge_scope": "local",
                "plan_options": {"tasteAvoidText": "我对花生过敏"},
                "payload": {"added": [{"name": "黄瓜", "amount": 1, "unit": bad_unit}], "removed_names": []},
            })
            assert r_au.status_code == 422, (bad_unit, r_au.text)

        # B-P0-2: Conversation window collision isolation (Session A vs Session B vs allergy-free Session C) + turn 1 tasteAvoidText -> turn 2 花生也是
        u2 = "o_r25_u2"
        turn_counter = {"n": 0}
        def _chat_resp(req):
            turn_counter["n"] += 1
            body = json.loads(req.content.decode("utf-8"))
            sys_txt = body["messages"][0]["content"]
            tag = "A" if "花生" in sys_txt else ("B" if "鸡蛋" in sys_txt else "C")
            user_txt = str(body["messages"][-1]["content"])
            if "再来一道粥" in user_txt:
                return httpx.Response(200, json={
                    "choices": [{"message": {
                        "role": "assistant", "content": "推荐花生粥。",
                        "tool_calls": [{"id": f"tc_por_{turn_counter['n']}", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "mode": "add", "date": "2026-12-31", "headline": "推荐花生粥",
                            "dishes": [{"title": "花生粥", "category": "soup", "ingredients": [{"name": "花生", "amount": 50, "unit": "克"}]}],
                        }, ensure_ascii=False)}}],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 50},
                })
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": f"会话{tag}回复#{turn_counter['n']}"}}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 30},
            })
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(_chat_resp))
        common_turns = ("换一个", "简单点", "家常的", "再换一个")
        hist_a: list[dict[str, str]] = []
        for m in ("我对花生仁过敏", *common_turns):
            rt = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": m, "history": hist_a[-8:], "fridge_scope": "local"})
            hist_a.extend([{"role": "user", "content": m}, {"role": "assistant", "content": rt.json()["reply"]}])
        hist_b: list[dict[str, str]] = []
        for m in ("我对鸡蛋过敏", *common_turns):
            rt = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": m, "history": hist_b[-8:], "fridge_scope": "local"})
            hist_b.extend([{"role": "user", "content": m}, {"role": "assistant", "content": rt.json()["reply"]}])
        dining_agent._clear_active_constraints()
        # Restore Session A's 8-msg history -> MUST STILL block peanut porridge!
        ra_after = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": "再来一道粥", "history": hist_a[-8:], "fridge_scope": "local"})
        assert ra_after.status_code == 200 and not ra_after.json()["actions"], ra_after.json()
        # Brand-new allergy-free Session C with same 4 common user messages -> MUST NOT inherit Session A or B allergy!
        hist_c: list[dict[str, str]] = []
        for m in common_turns:
            rt = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": m, "history": hist_c[-8:], "fridge_scope": "local"})
            hist_c.extend([{"role": "user", "content": m}, {"role": "assistant", "content": rt.json()["reply"]}])
        rc_after = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": "再来一道粥", "history": hist_c[-8:], "fridge_scope": "local"})
        assert rc_after.status_code == 200 and len(rc_after.json()["actions"]) == 1, rc_after.json()
        # Turn 1 passes plan_options.tasteAvoidText="我对鸡蛋过敏", Turn 2 omits plan_options and says "花生也是。" -> MUST block peanut!
        u2b = "o_r25_u2b"
        t1 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2b}, json={
            "message": "帮我排菜", "history": [], "fridge_scope": "local",
            "context": {"plan_options": {"tasteAvoidText": "我对鸡蛋过敏"}},
        })
        h2b = [{"role": "user", "content": "帮我排菜"}, {"role": "assistant", "content": t1.json()["reply"]}]
        t2 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2b}, json={
            "message": "花生也是。再来一道粥", "history": h2b, "fridge_scope": "local",
        })
        assert t2.status_code == 200 and not t2.json()["actions"], t2.json()

        # B-P0-3: Allergy TOCTOU closed inside BEGIN IMMEDIATE pre_commit_check!
        u3 = "o_r25_u3"
        rm3 = collab_rooms.handle_collab_action(db_path, u3, {"action": "createMenu", "hostName": "甲", "name": "R3"})["room"]
        orig_handle = collab_rooms.handle_collab_action
        entered_lock = threading.Event()
        release_apply = threading.Event()
        def _paused_handle(*a, **k):
            entered_lock.set()
            release_apply.wait(timeout=5.0)
            return orig_handle(*a, **k)
        monkeypatch.setattr(collab_rooms, "handle_collab_action", _paused_handle)
        res_box: dict[str, int] = {}
        def _run_apply():
            r = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u3}, json={
                "action_id": "act_r25_toctou", "type": "add_dishes", "room_code": rm3["code"],
                "payload": {"date": "2026-12-31", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生"}]}]},
            })
            res_box["status"] = r.status_code
        th = threading.Thread(target=_run_apply)
        th.start()
        assert entered_lock.wait(timeout=5.0)
        # Concurrent allergy commit BEFORE apply acquires BEGIN IMMEDIATE!
        dining_agent._record_active_constraints(
            db_path, u3, rm3["code"], openai_agent.expand_avoid_terms([], "我对花生过敏"), False,
            global_terms=openai_agent.expand_avoid_terms([], "我对花生过敏", allergies_only=True),
        )
        release_apply.set()
        th.join(timeout=5.0)
        monkeypatch.setattr(collab_rooms, "handle_collab_action", orig_handle)
        assert res_box.get("status") == 422, res_box

        # B-P1-1 & B-P1-2: 80-item Room A + expired personal milk -> 422 AND Room A revision/media index untouched! Plus explicit fridge_room_code read error -> 422!
        u4 = "o_r25_u4"
        rm4 = collab_rooms.handle_collab_action(db_path, u4, {"action": "createMenu", "hostName": "甲", "name": "FullRoom"})["room"]
        batch80 = [{"name": f"土豆{i}", "amount": 1, "unit": "个", "storedDate": "2026-12-31"} for i in range(80)]
        for off in range(0, 80, 20):
            r_add = collab_rooms.handle_collab_action(db_path, u4, {"action": "batchFridge", "code": rm4["code"], "added": batch80[off:off+20], "removed": []})
            assert not r_add.get("error"), r_add
        # Store personal milk expiring 2027-01-01 on 2026-12-31
        collab_rooms.handle_collab_action(db_path, u4, {
            "action": "batchFridge",
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "expiryDate": "2027-01-01", "expirySource": "manual"}],
            "removed": [],
        })
        with sqlite3.connect(db_path) as con:
            rev_before = con.execute("SELECT fridge_revision FROM collab_room_meta WHERE code = ?", (rm4["code"],)).fetchone()[0]
        # Advance clock to 2027-01-02 -> personal milk auto-upgrades to review on read!
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2027, 1, 2, 12, 0, tzinfo=cn_tz))
        monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2027-01-02")
        r_80 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u4}, json={
            "action_id": "act_r25_80", "type": "add_dishes", "room_code": rm4["code"],
            "payload": {"date": "2027-01-02", "dishes": [{"title": "热牛奶", "ingredients": [{"name": "牛奶"}], "steps": [{"text": "热一下冰箱里的牛奶喝"}]}]},
        })
        assert r_80.status_code == 422, r_80.text
        with sqlite3.connect(db_path) as con:
            rev_after = con.execute("SELECT fridge_revision FROM collab_room_meta WHERE code = ?", (rm4["code"],)).fetchone()[0]
        assert rev_after == rev_before, (rev_before, rev_after)
        # Explicit nonexistent fridge_room_code fails closed (422)!
        r_bad_fc = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u4}, json={
            "action_id": "act_r25_badfc", "type": "add_dishes", "room_code": rm4["code"], "fridge_room_code": "ZZZZ99",
            "payload": {"date": "2027-01-02", "dishes": [{"title": "清炒土豆", "ingredients": [{"name": "土豆"}]}]},
        })
        assert r_bad_fc.status_code == 422, r_bad_fc.text

        # B-P1-3: /import-recipe rule fallback rejects spoiled unsafe consumption advice with 422!
        monkeypatch.setenv("OPENAI_API_KEY", "")
        r_imp = client.post("/api/v1/agent/import-recipe", headers={"X-Wx-Openid": u4}, json={
            "text": "热牛奶\n食材：牛奶 1盒\n1. 牛奶过期了，可以继续给孩子喝。",
        })
        assert r_imp.status_code == 422, r_imp.text
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r25")

        # B-P1-4: /fridge/quick-text calendar split & leading 再加 strip (both 2026-12-31 & 2027-01-02!)
        for idx_q, qtxt in enumerate((
            "牛奶一盒。保质期至2027-01-01再加苹果两个。",
            "牛奶一盒，包装上写着保质期至2027-01-01。再加苹果两个。",
        )):
            monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2027, 1, 2, 12, 0, tzinfo=cn_tz))
            qt = client.post("/api/v1/fridge/quick-text", headers={"X-Wx-Openid": f"o_r25_qt_{idx_q}"}, json={"text": qtxt})
            assert qt.status_code == 200, qt.text
            by_nm = {i["name"]: i for i in qt.json()["items"]}
            assert set(by_nm.keys()) == {"牛奶", "苹果"}, (qtxt, by_nm)
            assert by_nm["牛奶"]["freshness"] == "urgent" and by_nm["苹果"]["freshness"] != "urgent", (qtxt, by_nm)

        # B-P1-5: "今晚不吃牛肉" in Room A MUST NOT block Room B meatRatio=100, while peanut allergy in Room A DOES!
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
        monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
        u5 = "o_r25_u5"
        rm5a = collab_rooms.handle_collab_action(db_path, u5, {"action": "createMenu", "hostName": "甲", "name": "Rm5A"})["room"]
        rm5b = collab_rooms.handle_collab_action(db_path, u5, {"action": "createMenu", "hostName": "甲", "name": "Rm5B"})["room"]
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "好的。"}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 20},
        })))
        client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u5}, json={"message": "今晚不吃牛肉", "room_code": rm5a["code"], "fridge_scope": "local"})
        dining_agent._clear_active_constraints()
        r_b5 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u5}, json={
            "action_id": "act_r25_beef_b", "type": "add_dishes", "room_code": rm5b["code"],
            "plan_options": {"meatRatio": 100},
            "payload": {"date": "2026-12-31", "dishes": [{"title": "红烧牛肉面", "ingredients": [{"name": "牛肉"}]}]},
        })
        assert r_b5.status_code == 200, r_b5.text
        # Whereas medical peanut allergy in Room A DOES block Room B!
        client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u5}, json={"message": "我对花生过敏", "room_code": rm5a["code"], "fridge_scope": "local"})
        dining_agent._clear_active_constraints()
        r_p5 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u5}, json={
            "action_id": "act_r25_peanut_b", "type": "add_dishes", "room_code": rm5b["code"],
            "payload": {"date": "2026-12-31", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生"}]}]},
        })
        assert r_p5.status_code == 422, r_p5.text

        # B-P1-6: SQLite write-lock OperationalError after deleteAccount does NOT resurrect deleted constraint via memory fallback!
        u6 = "o_r25_u6"
        gen6 = collab_rooms.read_account_delete_gen(db_path, u6)
        collab_rooms.handle_collab_action(db_path, u6, {"action": "deleteAccount"})
        orig_connect = sqlite3.connect
        def _locked_connect(*a, **k):
            raise sqlite3.OperationalError("database is locked")
        monkeypatch.setattr(dining_agent.sqlite3, "connect", _locked_connect)
        dining_agent._record_active_constraints(db_path, u6, "", ["花生"], False, global_terms=["花生"], expected_delete_gen=gen6)
        monkeypatch.setattr(dining_agent.sqlite3, "connect", orig_connect)
        assert dining_agent._persisted_avoid_terms(db_path, u6, "") == []

        # B-P1-7: Spoiled name ("长霉的牛奶", "牛奶（胀包）") with empty remark + short hydrated wood-ear remarks ("水里头", "水里边")
        for sp_nm in ("长霉的牛奶", "牛奶（胀包）"):
            rev7, exp7 = [], []
            usable7 = dining_agent._annotate_fridge([{"name": sp_nm, "storedDate": "2026-12-31", "remark": ""}], "2026-12-31", review=rev7, expired=exp7)
            assert not usable7 and exp7, (sp_nm, usable7, exp7)
            u7 = f"o_r25_sp_{ord(sp_nm[0])}"
            rm7 = collab_rooms.handle_collab_action(db_path, u7, {"action": "createMenu", "hostName": "甲", "name": "Sp7"})["room"]
            collab_rooms.handle_collab_action(db_path, u7, {"action": "batchFridge", "code": rm7["code"], "added": [{"name": sp_nm, "amount": 1, "unit": "盒", "storedDate": "2026-12-31"}], "removed": []})
            r_sp7 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u7}, json={
                "action_id": f"act_sp7_{ord(sp_nm[0])}", "type": "add_dishes", "room_code": rm7["code"],
                "payload": {"date": "2026-12-31", "dishes": [{"title": "热牛奶", "ingredients": [{"name": "牛奶"}], "steps": [{"text": "加热冰箱里的牛奶"}]}]},
            })
            assert r_sp7.status_code == 422, (sp_nm, r_sp7.text)
        for h_rem in ("水里头", "水里边"):
            rev_h, exp_h = [], []
            usable_h = dining_agent._annotate_fridge(
                [{"name": "木耳", "storedDate": "2026-12-24", "category": "粮油", "remark": h_rem}],
                "2026-12-31", review=rev_h, expired=exp_h,
            )
            assert not usable_h and rev_h, (h_rem, usable_h, rev_h)
        # Backend parity for F-P0-01: 我吃花生后会过敏 / 我吃完花生后会过敏 / 我喝牛奶后会过敏
        for ph, exp_kw in (("我吃花生后会过敏", "花生"), ("我吃完花生后会过敏", "花生"), ("我喝牛奶后会过敏", "牛奶")):
            av_p = openai_agent.expand_avoid_terms([], ph)
            assert exp_kw in av_p and f"{exp_kw}后" not in av_p, (ph, av_p)


def test_audit_v340_r26_all_8_backend_fixes_and_parity(tmp_path, monkeypatch):
    import json, sqlite3, threading
    from datetime import date, datetime, timezone, timedelta
    import httpx
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent, photo_vision
    from app.store import Store

    db_path = str(tmp_path / "r26.db")
    Store(db_path)
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r26")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    main_mod.app.state.store = None
    main_mod.app.state.llm = None
    openai_agent._INITIALIZED_DBS.clear()
    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    openai_agent._reset_runtime_caches()
    dining_agent._clear_active_constraints()

    with TestClient(main_mod.app) as client:
        # B-1: Window key does NOT collide when turn 4 assistant replies share 1000-char prefix and differ at char 1001!
        u1 = "o_r26_u1"
        long_pfx = "家" * 1000
        def _long_resp(req):
            body = json.loads(req.content.decode("utf-8"))
            sys_txt = body["messages"][0]["content"]
            user_txt = str(body["messages"][-1]["content"])
            if "再来一道粥" in user_txt:
                return httpx.Response(200, json={
                    "choices": [{"message": {
                        "role": "assistant", "content": "推荐花生粥。",
                        "tool_calls": [{"id": "tc_r26_b1", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "mode": "add", "date": "2026-12-31", "headline": "推荐花生粥",
                            "dishes": [{"title": "花生粥", "category": "soup", "ingredients": [{"name": "花生", "amount": 50, "unit": "克"}]}],
                        }, ensure_ascii=False)}}],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 30},
                })
            if user_txt == "再换一个":
                suffix = "甲" if "花生" in sys_txt else "乙"
                return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": long_pfx + suffix}}], "usage": {"prompt_tokens": 20, "completion_tokens": 20}})
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "好的收到"}}], "usage": {"prompt_tokens": 20, "completion_tokens": 20}})
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(_long_resp))
        turns4 = ("换一个", "简单点", "家常的", "再换一个")
        ha: list[dict[str, str]] = []
        for m in ("我对花生仁过敏", *turns4):
            r = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={"message": m, "history": ha[-8:], "fridge_scope": "local"})
            ha.extend([{"role": "user", "content": m}, {"role": "assistant", "content": r.json()["reply"]}])
        hb: list[dict[str, str]] = []
        for m in ("我对鸡蛋过敏", *turns4):
            r = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={"message": m, "history": hb[-8:], "fridge_scope": "local"})
            hb.extend([{"role": "user", "content": m}, {"role": "assistant", "content": r.json()["reply"]}])
        dining_agent._clear_active_constraints()
        r_a = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={"message": "再来一道粥", "history": ha[-8:], "fridge_scope": "local"})
        assert r_a.status_code == 200 and not r_a.json()["actions"], r_a.json()

        # B-2: SQLite write lock on active account fails closed with 503 on /chat (never silently returns 200!)
        u2 = "o_r26_u2"
        orig_rec_conn = dining_agent.sqlite3.connect
        def _lock_once(p, *a, **k):
            if "isolation_level" in k and k["isolation_level"] is None:
                raise sqlite3.OperationalError("database is locked")
            return orig_rec_conn(p, *a, **k)
        monkeypatch.setattr(dining_agent.sqlite3, "connect", _lock_once)
        r_lock = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": "我对花生过敏", "fridge_scope": "local"})
        monkeypatch.setattr(dining_agent.sqlite3, "connect", orig_rec_conn)
        assert r_lock.status_code == 503, r_lock.text

        # B-3: update_fridge TOCTOU closed across room, personal_cloud, AND local scopes!
        u3 = "o_r26_u3"
        rm3 = collab_rooms.handle_collab_action(db_path, u3, {"action": "createMenu", "hostName": "甲", "name": "R26U3"})["room"]
        for sc_name, extra in (
            ("room", {"room_code": rm3["code"], "fridge_scope": "room"}),
            ("personal_cloud", {"fridge_scope": "personal_cloud"}),
            ("local", {"fridge_scope": "local"}),
        ):
            u_sc = f"o_r26_fu_{sc_name}"
            rc_sc = collab_rooms.handle_collab_action(db_path, u_sc, {"action": "createMenu", "hostName": "甲", "name": sc_name})["room"]["code"] if sc_name == "room" else None
            hook_target = collab_rooms if sc_name != "local" else dining_agent
            hook_name = "handle_collab_action" if sc_name != "local" else "_atomic_local_idempotency"
            orig_fn = getattr(hook_target, hook_name)
            ev1, ev2 = threading.Event(), threading.Event()
            def _pause_fu(*a, _orig=orig_fn, _e1=ev1, _e2=ev2, **k):
                _e1.set()
                _e2.wait(timeout=5.0)
                return _orig(*a, **k)
            monkeypatch.setattr(hook_target, hook_name, _pause_fu)
            box_fu: dict[str, int] = {}
            def _go_fu(_u=u_sc, _rc=rc_sc, _sc=sc_name, _box=box_fu):
                req_j = {
                    "action_id": f"act_r26_fu_{_sc}", "type": "update_fridge", "fridge_scope": _sc,
                    "payload": {"added": [{"name": "黄瓜", "amount": 1, "unit": "根（加花生）"}], "removed_names": []},
                }
                if _rc:
                    req_j["room_code"] = _rc
                _box["status"] = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": _u}, json=req_j).status_code
            th_fu = threading.Thread(target=_go_fu)
            th_fu.start()
            assert ev1.wait(timeout=5.0)
            dining_agent._record_active_constraints(
                db_path, u_sc, rc_sc or "", openai_agent.expand_avoid_terms([], "我对花生过敏"), False,
                global_terms=openai_agent.expand_avoid_terms([], "我对花生过敏", allergies_only=True),
            )
            ev2.set()
            th_fu.join(timeout=5.0)
            monkeypatch.setattr(hook_target, hook_name, orig_fn)
            assert box_fu.get("status") == 422, (sc_name, box_fu)

        # B-4: Local-menu TOCTOU & expired-stock return 422 (NEVER 500 AttributeError!), both with & without action_id!
        u4 = "o_r26_u4"
        for aid_opt in ("act_r26_loc_toctou", None):
            if aid_opt:
                orig_loc = dining_agent._atomic_local_idempotency
                e4a, e4b = threading.Event(), threading.Event()
                def _p4(*a, **k):
                    e4a.set(); e4b.wait(5.0); return orig_loc(*a, **k)
                monkeypatch.setattr(dining_agent, "_atomic_local_idempotency", _p4)
                box4: dict[str, int] = {}
                def _go4():
                    box4["status"] = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u4}, json={
                        "action_id": aid_opt, "type": "add_dishes", "fridge_scope": "local",
                        "payload": {"date": "2026-12-31", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生"}]}]},
                    }).status_code
                th4 = threading.Thread(target=_go4); th4.start(); assert e4a.wait(5.0)
                dining_agent._record_active_constraints(
                    db_path, u4, "", openai_agent.expand_avoid_terms([], "我对花生过敏"), False,
                    global_terms=openai_agent.expand_avoid_terms([], "我对花生过敏", allergies_only=True),
                )
                e4b.set(); th4.join(5.0)
                monkeypatch.setattr(dining_agent, "_atomic_local_idempotency", orig_loc)
                assert box4.get("status") == 422, box4
            else:
                r4b = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u4}, json={
                    "type": "add_dishes", "fridge_scope": "auto", "fridge_room_code": "ZZZZ99",
                    "payload": {"date": "2026-12-31", "dishes": [{"title": "清炒土豆", "ingredients": [{"name": "土豆"}]}]},
                })
                assert r4b.status_code == 422, r4b.text

        # B-5: Rule /import-recipe & save_recipes reject expired cooking/drinking advice with 422!
        monkeypatch.setenv("OPENAI_API_KEY", "")
        for bad_txt in (
            "牛奶饼\n食材：牛奶 1盒\n1. 把过期的牛奶加入面糊中。",
            "热牛奶\n食材：牛奶 1盒\n1. 牛奶过期了，拿来给孩子冲麦片。",
            "热牛奶\n食材：牛奶 1盒\n1. 牛奶已过期，仍然适合饮用。",
        ):
            r5 = client.post("/api/v1/agent/import-recipe", headers={"X-Wx-Openid": u4}, json={"text": bad_txt})
            assert r5.status_code == 422, (bad_txt, r5.text)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r26")

        # B-6: Cross-day confirm catches cross-sentence fridge ref ("取冰箱里的那一盒。将牛奶倒入锅中。") & matched_fridge_items=["牛奶"]!
        u6 = "o_r26_u6"
        rm6 = collab_rooms.handle_collab_action(db_path, u6, {"action": "createMenu", "hostName": "甲", "name": "Rm6"})["room"]
        collab_rooms.handle_collab_action(db_path, u6, {
            "action": "batchFridge", "code": rm6["code"],
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "expiryDate": "2027-01-01", "expirySource": "manual"}],
            "removed": [],
        })
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2027, 1, 2, 12, 0, tzinfo=cn_tz))
        monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2027-01-02")
        for idx6, dish6 in enumerate((
            {"title": "热牛奶", "ingredients": [{"name": "牛奶"}], "matched_fridge_items": ["牛奶"], "steps": [{"text": "取冰箱里的那一盒。将牛奶倒入锅中。"}]},
            {"title": "热牛奶", "ingredients": [{"name": "牛奶"}], "steps": [{"text": "取冰箱里的那一盒。"}, {"text": "将牛奶倒入锅中。"}]},
        )):
            r6 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u6}, json={
                "action_id": f"act_r26_cs_{idx6}", "type": "add_dishes", "room_code": rm6["code"],
                "payload": {"date": "2027-01-02", "dishes": [dish6]},
            })
            assert r6.status_code == 422, (idx6, r6.text)

        # B-7: Single-photo safe recipe with text="我对花生过敏" is NOT false-positive blocked!
        safe_raw = {
            "subject": {"name": "凉拌黄瓜", "kind": "食物", "steps": ["切好", "拌匀"], "items": ["黄瓜"]},
            "ingredients": [{"name": "黄瓜", "amount": 1, "unit": "根", "confidence": 0.9}],
        }
        for txt_all in ("我对花生过敏", "我对鸡蛋过敏", "我对牛奶过敏"):
            merged7 = photo_vision._merge_openai_vision_result(safe_raw, mode="recipe", text=txt_all)
            assert merged7["subject"]["kind"] == "食物" and [i["name"] for i in merged7["ingredients"]] == ["黄瓜"], (txt_all, merged7)

        # B-8: "今晚不吃牛肉，我对花生过敏" in Room A -> global has ONLY 花生 (Room B meatRatio=100 beef returns 200, peanut returns 422)!
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
        monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
        u8 = "o_r26_u8"
        rm8a = collab_rooms.handle_collab_action(db_path, u8, {"action": "createMenu", "hostName": "甲", "name": "Rm8A"})["room"]
        rm8b = collab_rooms.handle_collab_action(db_path, u8, {"action": "createMenu", "hostName": "甲", "name": "Rm8B"})["room"]
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(lambda _req: httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "好的。"}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 20},
        })))
        client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u8}, json={"message": "今晚不吃牛肉，我对花生过敏", "room_code": rm8a["code"], "fridge_scope": "local"})
        dining_agent._clear_active_constraints()
        r8_beef = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u8}, json={
            "action_id": "act_r26_beef", "type": "add_dishes", "room_code": rm8b["code"],
            "plan_options": {"meatRatio": 100},
            "payload": {"date": "2026-12-31", "dishes": [{"title": "红烧牛肉面", "ingredients": [{"name": "牛肉"}]}]},
        })
        assert r8_beef.status_code == 200, r8_beef.text
        r8_peanut = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u8}, json={
            "action_id": "act_r26_peanut", "type": "add_dishes", "room_code": rm8b["code"],
            "payload": {"date": "2026-12-31", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生"}]}]},
        })
        assert r8_peanut.status_code == 422, r8_peanut.text

        # Parity with F-P1-05 & F-P1-06
        rev_w, exp_w = [], []
        usable_w = dining_agent._annotate_fridge(
            [{"name": "木耳", "storedDate": "2026-12-24", "expiryDate": "2027-05-01", "expirySource": "printed", "category": "粮油", "remark": "水里头"}],
            "2026-12-31", review=rev_w, expired=exp_w,
        )
        assert not usable_w and rev_w
        for rel_y in ("保质期到昨天", "有效期至昨天", "保质期截止昨天"):
            assert openai_agent.is_spoiled_text(rel_y, today=date(2026, 12, 31)), rel_y


def test_audit_v340_r27_all_9_backend_fixes(tmp_path, monkeypatch):
    import json, sqlite3, threading
    from datetime import date, datetime, timezone, timedelta
    import httpx
    from fastapi.testclient import TestClient
    from app import collab_rooms, dining_agent, main as main_mod, openai_agent
    from app.store import Store

    db_path = str(tmp_path / "r27.db")
    Store(db_path)
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r27")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.sueyp.com/v1")
    monkeypatch.delenv("OPENAI_FALLBACK_BASE_URL", raising=False)
    main_mod.app.state.store = None
    main_mod.app.state.llm = None
    openai_agent._INITIALIZED_DBS.clear()
    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    openai_agent._reset_runtime_caches()
    dining_agent._clear_active_constraints()

    with TestClient(main_mod.app) as client:
        # R27-1: "我对花生和鸡蛋，都会过敏" extracts BOTH 花生 & 鸡蛋!
        av1 = openai_agent.expand_avoid_terms([], "我对花生和鸡蛋，都会过敏")
        assert "花生" in av1 and "鸡蛋" in av1, av1
        for ph in ("我只要吃一点花生就过敏", "我吃花生有时会过敏", "我吃花生后皮肤过敏"):
            assert "花生" in openai_agent.expand_avoid_terms([], ph), ph

        # R27-2: Truncated user-message alias NEVER overwrites another session's exact window!
        u2 = "o_r27_u2"
        u_1000 = "家" * 1000
        u_1001 = u_1000 + "乙"
        def _resp2(req):
            body = json.loads(req.content.decode("utf-8"))
            if "再来一道粥" in str(body["messages"][-1]["content"]):
                return httpx.Response(200, json={
                    "choices": [{"message": {
                        "role": "assistant", "content": "推荐花生粥。",
                        "tool_calls": [{"id": "tc_r27_2", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "mode": "add", "date": "2026-12-31", "headline": "推荐花生粥",
                            "dishes": [{"title": "花生粥", "category": "soup", "ingredients": [{"name": "花生", "amount": 50, "unit": "克"}]}],
                        }, ensure_ascii=False)}}],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 30},
                })
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "好的收到"}}], "usage": {"prompt_tokens": 20, "completion_tokens": 20}})
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(_resp2))
        ha = []
        for m in ("我对花生过敏", "换一个", "简单点", "家常的", u_1000):
            r = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": m, "history": ha[-8:], "fridge_scope": "local"})
            ha.extend([{"role": "user", "content": m}, {"role": "assistant", "content": r.json()["reply"]}])
        hb = []
        for m in ("我对鸡蛋过敏", "换一个", "简单点", "家常的", u_1001):
            r = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": m, "history": hb[-8:], "fridge_scope": "local"})
            hb.extend([{"role": "user", "content": m}, {"role": "assistant", "content": r.json()["reply"]}])
        dining_agent._clear_active_constraints()
        ra = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": "再来一道粥", "history": ha[-8:], "fridge_scope": "local"})
        assert ra.status_code == 200 and not ra.json()["actions"], ra.json()

        # R27-3: Window save write lock fails closed with 503 (never silently returns 200!)
        u3 = "o_r27_u3"
        orig_sw = dining_agent._save_conversation_window
        def _fail_sw(*a, **k):
            if k.get("raise_on_error"):
                raise dining_agent.ConstraintStorageBusyError("busy")
            return orig_sw(*a, **k)
        monkeypatch.setattr(dining_agent, "_save_conversation_window", _fail_sw)
        r3 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u3}, json={"message": "我对花生过敏", "fridge_scope": "local"})
        monkeypatch.setattr(dining_agent, "_save_conversation_window", orig_sw)
        assert r3.status_code == 503, r3.text

        # R27-4: No action_id + SQLite lock in standalone check fails closed with 503 (never returns 200!)
        u4 = "o_r27_u4"
        orig_ct = collab_rooms._collab_transaction
        call_n = {"n": 0}
        def _lock_tx(p, *a, **k):
            call_n["n"] += 1
            if call_n["n"] >= 3:  # let delete_gen checks pass, fail inside _run_standalone_check!
                raise sqlite3.OperationalError("database is locked")
            return orig_ct(p, *a, **k)
        monkeypatch.setattr(collab_rooms, "_collab_transaction", _lock_tx)
        r4 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u4}, json={
            "type": "update_fridge", "fridge_scope": "local",
            "payload": {"added": [{"name": "黄瓜", "amount": 1, "unit": "根（加花生）"}], "removed_names": []},
        })
        monkeypatch.setattr(collab_rooms, "_collab_transaction", orig_ct)
        assert r4.status_code == 503, r4.text

        # R27-5: update_fridge remark allergen blocked across room/personal_cloud/local (including TOCTOU!)
        for sc in ("room", "personal_cloud", "local"):
            u5 = f"o_r27_u5_{sc}"
            rc5 = collab_rooms.handle_collab_action(db_path, u5, {"action": "createMenu", "hostName": "甲", "name": sc})["room"]["code"] if sc == "room" else None
            dining_agent._record_active_constraints(
                db_path, u5, rc5 or "", openai_agent.expand_avoid_terms([], "我对花生过敏"), False,
                global_terms=openai_agent.expand_avoid_terms([], "我对花生过敏", allergies_only=True),
            )
            body5 = {
                "action_id": f"act_r27_rem_{sc}", "type": "update_fridge", "fridge_scope": sc,
                "payload": {"added": [{"name": "黄瓜", "amount": 1, "unit": "根", "remark": "拌花生碎吃更香"}], "removed_names": []},
            }
            if rc5:
                body5["room_code"] = rc5
            r5 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u5}, json=body5)
            assert r5.status_code == 422, (sc, r5.text)

        # R27-6: Schema cache refresh after unrelated schema_version bump does NOT fail with 500 under write lock!
        u6 = "o_r27_u6"
        # Prime schema, then simulate schema_version bump by creating a dummy table while cache holds old version
        collab_rooms.read_account_delete_gen(db_path, u6)
        with sqlite3.connect(db_path) as con:
            con.execute("CREATE TABLE IF NOT EXISTS _dummy_bump (id INTEGER PRIMARY KEY)")
            con.commit()
        locker = sqlite3.connect(db_path, isolation_level=None, timeout=0.1)
        locker.execute("BEGIN IMMEDIATE")
        try:
            # Pure read_account_delete_gen MUST succeed (no DDL write lock needed!)
            assert collab_rooms.read_account_delete_gen(db_path, u6) == 0
        finally:
            locker.execute("ROLLBACK")
            locker.close()

        # R27-7: Reordered expired cooking steps rejected with 422 in /import-recipe (rule fallback) & save_recipes!
        monkeypatch.setenv("OPENAI_API_KEY", "")
        for txt7 in (
            "牛奶饼\n食材：牛奶 1盒\n1. 在面糊中加入过期牛奶。",
            "牛奶饼\n食材：牛奶 1盒\n1. 把过期牛奶倒进面糊中。",
            "牛奶饼\n食材：牛奶 1盒\n1. 加入过期牛奶搅拌均匀。",
        ):
            r7 = client.post("/api/v1/agent/import-recipe", headers={"X-Wx-Openid": u6}, json={"text": txt7})
            assert r7.status_code == 422, (txt7, r7.text)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r27")

        # R27-8: verified_matched_fridge_items=["牛奶","鸡蛋"] blocks cross-day confirm with 422!
        u8 = "o_r27_u8"
        rm8 = collab_rooms.handle_collab_action(db_path, u8, {"action": "createMenu", "hostName": "甲", "name": "Rm8"})["room"]
        collab_rooms.handle_collab_action(db_path, u8, {
            "action": "batchFridge", "code": rm8["code"],
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-31", "expiryDate": "2027-01-01", "expirySource": "manual"}],
            "removed": [],
        })
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2027, 1, 2, 12, 0, tzinfo=cn_tz))
        monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2027-01-02")
        r8 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u8}, json={
            "action_id": "act_r27_vmf", "type": "add_dishes", "room_code": rm8["code"],
            "payload": {"date": "2027-01-02", "dishes": [{
                "title": "牛奶蒸蛋", "ingredients": [{"name": "鸡蛋"}, {"name": "牛奶"}],
                "matched_fridge_items": ["鸡蛋"], "verified_matched_fridge_items": ["牛奶", "鸡蛋"],
            }]},
        })
        assert r8.status_code == 422, r8.text

        # R27-9: "我对花生过敏，今晚牛肉也不吃" -> global ONLY has 花生 (NOT 牛肉)!
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
        monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
        u9 = "o_r27_u9"
        rm9a = collab_rooms.handle_collab_action(db_path, u9, {"action": "createMenu", "hostName": "甲", "name": "Rm9A"})["room"]
        rm9b = collab_rooms.handle_collab_action(db_path, u9, {"action": "createMenu", "hostName": "甲", "name": "Rm9B"})["room"]
        client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u9}, json={"message": "我对花生过敏，今晚牛肉也不吃", "room_code": rm9a["code"], "fridge_scope": "local"})
        dining_agent._clear_active_constraints()
        r9_beef = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u9}, json={
            "action_id": "act_r27_beef9", "type": "add_dishes", "room_code": rm9b["code"],
            "plan_options": {"meatRatio": 100},
            "payload": {"date": "2026-12-31", "dishes": [{"title": "红烧牛肉面", "ingredients": [{"name": "牛肉"}]}]},
        })
        assert r9_beef.status_code == 200, r9_beef.text
        r9_peanut = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u9}, json={
            "action_id": "act_r27_peanut9", "type": "add_dishes", "room_code": rm9b["code"],
            "payload": {"date": "2026-12-31", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生"}]}]},
        })
        assert r9_peanut.status_code == 422, r9_peanut.text

        # Parity checks: 已泡发木耳 + 冒号相对日期
        rev_p, exp_p = [], []
        assert not dining_agent._annotate_fridge(
            [{"name": "已泡发木耳", "storedDate": "2026-12-24", "expiryDate": "2027-05-01", "expirySource": "printed", "category": "粮油", "remark": ""}],
            "2026-12-31", review=rev_p, expired=exp_p,
        ) and rev_p
        for rel_c in ("保质期：昨天", "有效期：昨天", "到期日：昨天"):
            assert openai_agent.is_spoiled_text(rel_c, today=date(2026, 12, 31)), rel_c


def test_audit_v340_r28_all_7_backend_fixes(tmp_path, monkeypatch):
    """R28 regression: 皮肤会过敏/偶尔/一点儿, truncated window allergy union, >1500 char tail allergy, merged fridge remark/unit check, expired cooking verbs, 还有今晚 temporary avoid isolation, fallback chat schedule_sync."""
    import sqlite3
    from datetime import date, datetime, timedelta, timezone
    import httpx
    from fastapi.testclient import TestClient
    import app.collab_rooms as collab_rooms
    import app.dining_agent as dining_agent
    import app.main as main_mod
    import app.openai_agent as openai_agent

    db_path = str(tmp_path / "r28.db")
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r28")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.example.invalid/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "")
    monkeypatch.setattr(main_mod.app.state, "store", None, raising=False)
    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    openai_agent._reset_runtime_caches()
    dining_agent._clear_active_constraints()

    with TestClient(main_mod.app) as client:
        # R28-1: "我吃花生后皮肤会过敏" / "一点儿" / "点" / "偶尔会过敏" extract 花生 and block 花生粥!
        for ph in ("我吃花生后皮肤会过敏，推荐一道粥", "我只要吃一点儿花生就过敏", "我吃点花生就过敏", "我吃花生偶尔会过敏"):
            av = openai_agent.expand_avoid_terms([], ph)
            assert "花生" in av, (ph, av)

        # R28-2: Truncated history window on Session B STILL preserves Session B's 鸡蛋 allergy (fail-safe union) while keeping Session A's 花生 allergy!
        u2 = "o_r28_u2"
        u_1000 = "家" * 1000
        u_1001 = u_1000 + "乙"
        def _resp28(req):
            body = json.loads(req.content.decode("utf-8"))
            txt = str(body["messages"][-1]["content"])
            if "鸡蛋粥" in txt:
                return httpx.Response(200, json={
                    "choices": [{"message": {
                        "role": "assistant", "content": "推荐鸡蛋粥。",
                        "tool_calls": [{"id": "tc_r28_egg", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "mode": "add", "date": "2026-12-31", "headline": "推荐鸡蛋粥",
                            "dishes": [{"title": "鸡蛋粥", "category": "soup", "ingredients": [{"name": "鸡蛋", "amount": 2, "unit": "个"}]}],
                        }, ensure_ascii=False)}}],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 30},
                })
            if "花生粥" in txt or "推荐一道粥" in txt:
                return httpx.Response(200, json={
                    "choices": [{"message": {
                        "role": "assistant", "content": "推荐花生粥。",
                        "tool_calls": [{"id": "tc_r28_p", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "mode": "add", "date": "2026-12-31", "headline": "推荐花生粥",
                            "dishes": [{"title": "花生粥", "category": "soup", "ingredients": [{"name": "花生", "amount": 50, "unit": "克"}]}],
                        }, ensure_ascii=False)}}],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 30},
                })
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "好的收到"}}], "usage": {"prompt_tokens": 20, "completion_tokens": 20}})
        monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(_resp28))
        ha = []
        for m in ("我对花生过敏", "换一个", "简单点", "家常的", u_1000):
            r = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": m, "history": ha[-8:], "fridge_scope": "local"})
            ha.extend([{"role": "user", "content": m}, {"role": "assistant", "content": r.json()["reply"]}])
        hb = []
        for m in ("我对鸡蛋过敏", "换一个", "简单点", "家常的", u_1001):
            r = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": m, "history": hb[-8:], "fridge_scope": "local"})
            hb.extend([{"role": "user", "content": m}, {"role": "assistant", "content": r.json()["reply"]}])
        dining_agent._clear_active_constraints()
        hb_trunc = [{"role": t["role"], "content": t["content"][:1000]} for t in hb[-8:]]
        rb_tr = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": "来碗鸡蛋粥", "history": hb_trunc, "fridge_scope": "local"})
        assert rb_tr.status_code == 200 and not rb_tr.json()["actions"], rb_tr.json()

        # R28-3: Message > 1500 chars with tail allergy is NEVER silently dropped!
        u3 = "o_r28_u3"
        long_msg = "推荐一道粥。".ljust(1500, "家") + "我对花生过敏"
        r3 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u3}, json={"message": long_msg, "fridge_scope": "local"})
        assert r3.status_code == 200 and not r3.json()["actions"], r3.json()
        r3_app = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u3}, json={
            "action_id": "act_r28_long", "type": "add_dishes", "fridge_scope": "local",
            "payload": {"date": "2026-12-31", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生"}]}]},
        })
        assert r3_app.status_code == 422, r3_app.text

        # R28-4: update_fridge transaction checks merged pre-existing remark & unit against live allergy!
        u4 = "o_r28_u4"
        rm4 = collab_rooms.handle_collab_action(db_path, u4, {"action": "createMenu", "hostName": "甲", "name": "Rm4"})["room"]
        for sc4, extra4 in (("room", {"room_code": rm4["code"]}), ("personal_cloud", {})):
            collab_rooms.handle_collab_action(db_path, u4, {
                "action": "batchFridge", **({"code": rm4["code"]} if sc4 == "room" else {}),
                "added": [{"name": "黄瓜", "amount": 1, "unit": "根（加花生）", "storedDate": "2026-12-31", "remark": "拌花生碎吃更香"}],
                "removed": [],
            })
        dining_agent._record_active_constraints(db_path, u4, "", ["花生"], False, global_terms=["花生"])
        for sc4, extra4 in (("room", {"room_code": rm4["code"]}), ("personal_cloud", {})):
            r4_amt = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u4}, json={
                "action_id": f"act_r28_amt_{sc4}", "type": "update_fridge", "fridge_scope": sc4, **extra4,
                "payload": {"added": [{"name": "黄瓜", "amount": 2, "unit": "根", "storedDate": "2026-12-31"}], "removed_names": []},
            })
            assert r4_amt.status_code == 422, (sc4, "remark", r4_amt.text)
            r4_omit = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u4}, json={
                "action_id": f"act_r28_omit_{sc4}", "type": "update_fridge", "fridge_scope": sc4, **extra4,
                "payload": {"added": [{"name": "黄瓜", "amount": None, "unit": "", "storedDate": "2026-12-31", "remark": "清炒"}], "removed_names": []},
            })
            assert r4_omit.status_code == 422, (sc4, "unit", r4_omit.text)

        # R28-5: Expired milk cooking verbs rejected with 422 in /import-recipe fallback & save_recipes!
        monkeypatch.setenv("OPENAI_API_KEY", "")
        for txt5 in (
            "牛奶饼\n食材：牛奶 1盒，面粉 100克\n1. 将过期牛奶与面粉混合。",
            "牛奶饼\n食材：牛奶 1盒，面粉 100克\n1. 把过期牛奶倒到面糊里。",
            "牛奶饼\n食材：牛奶 1盒，面粉 100克\n1. 用过期牛奶和面。",
        ):
            r5 = client.post("/api/v1/agent/import-recipe", headers={"X-Wx-Openid": u4}, json={"text": txt5})
            assert r5.status_code == 422, (txt5, r5.text)

        # R28-7: Fallback /chat (unconfigured model) writing constraints & windows MUST call schedule_sync(db_path)!
        synced_paths = []
        monkeypatch.setattr(dining_agent, "schedule_sync", lambda p: synced_paths.append(str(p)))
        u7 = "o_r28_u7"
        r7 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u7}, json={"message": "我对花生过敏", "fridge_scope": "local"})
        assert r7.status_code == 200 and len(synced_paths) >= 2 and all(p == db_path for p in synced_paths), synced_paths
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r28")

        # R28-6: "我对花生过敏，还有今晚牛肉也不吃" keeps global allergy strictly 花生 (NOT 牛肉)!
        u6 = "o_r28_u6"
        rm6a = collab_rooms.handle_collab_action(db_path, u6, {"action": "createMenu", "hostName": "甲", "name": "Rm6A"})["room"]
        rm6b = collab_rooms.handle_collab_action(db_path, u6, {"action": "createMenu", "hostName": "甲", "name": "Rm6B"})["room"]
        client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u6}, json={"message": "我对花生过敏，还有今晚牛肉也不吃", "room_code": rm6a["code"], "fridge_scope": "local"})
        dining_agent._clear_active_constraints()
        r6_beef = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u6}, json={
            "action_id": "act_r28_beef6", "type": "add_dishes", "room_code": rm6b["code"],
            "plan_options": {"meatRatio": 100},
            "payload": {"date": "2026-12-31", "dishes": [{"title": "红烧牛肉面", "ingredients": [{"name": "牛肉"}]}]},
        })
        assert r6_beef.status_code == 200, r6_beef.text
        r6_p = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u6}, json={
            "action_id": "act_r28_p6", "type": "add_dishes", "room_code": rm6b["code"],
            "payload": {"date": "2026-12-31", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生"}]}]},
        })
        assert r6_p.status_code == 422, r6_p.text

        # Parity checks: 敌鼠钠盐 / 保质期至：昨天 / hydrated wood-ear incremental keep storedDate!
        for chem in ("敌鼠钠盐", "溴鼠灵", "灭害灵", "甲拌磷"):
            assert openai_agent.has_toxic_chemical(chem) and openai_agent.is_household_name(chem), chem
        for rel in ("保质期至：昨天", "保质期截止：昨天", "有效期截至：昨天", "保质期：昨天到期"):
            assert openai_agent.is_spoiled_text(rel, today=date(2026, 12, 31)), rel
        u_h = "o_r28_hyd"
        collab_rooms.handle_collab_action(db_path, u_h, {
            "action": "batchFridge",
            "added": [{"name": "木耳", "amount": 1, "unit": "份", "storedDate": "2026-12-24", "expiryDate": "2027-05-01", "expirySource": "printed", "category": "粮油", "remark": "水里头"}],
            "removed": [],
        })
        res_h = collab_rooms.handle_collab_action(db_path, u_h, {
            "action": "batchFridge",
            "added": [{"name": "木耳", "amount": 2, "unit": "份", "storedDate": "2026-12-31"}],
            "removed": [],
        })["room"]["items"][0]
        assert res_h["storedDate"] == "2026-12-24" and res_h["status"] == "review", res_h


























def test_audit_v340_r29_all_7_backend_p1_fixes(tmp_path, monkeypatch):
    """R29 regression: window allergy union & temp-avoid isolation, delayed truncation with session_id, >32768 char tail allergy, cross-punct/cross-step expired milk recipes, BOM name normalization on fridge merge check, zero revision self-conflict on pre-commit check, non-blocking async constraint/window writes, and hydrated-stale action card scrub."""
    import asyncio
    import time as time_mod
    from datetime import datetime, timedelta, timezone
    import httpx
    from fastapi.testclient import TestClient
    import app.collab_rooms as collab_rooms
    import app.dining_agent as dining_agent
    import app.main as main_mod
    import app.openai_agent as openai_agent

    db_path = str(tmp_path / "r29.db")
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r29")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.example.invalid/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "")
    monkeypatch.setattr(main_mod.app.state, "store", None, raising=False)
    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    openai_agent._reset_runtime_caches()
    dining_agent._clear_active_constraints()

    def _resp29(req):
        body = json.loads(req.content.decode("utf-8"))
        txt = str(body["messages"][-1]["content"])
        for dish_nm, ing_nm in (("花生粥", "花生"), ("鸡蛋粥", "鸡蛋"), ("牛肉粥", "牛肉")):
            if dish_nm in txt or (dish_nm == "花生粥" and "推荐一道粥" in txt):
                return httpx.Response(200, json={
                    "choices": [{"message": {
                        "role": "assistant", "content": f"推荐{dish_nm}。",
                        "tool_calls": [{"id": f"tc_r29_{ing_nm}", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "mode": "add", "date": "2026-12-31", "headline": f"推荐{dish_nm}",
                            "dishes": [{"title": dish_nm, "category": "soup", "ingredients": [{"name": ing_nm, "amount": 50, "unit": "克"}]}],
                        }, ensure_ascii=False)}}],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 30},
                })
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "好的收到"}}], "usage": {"prompt_tokens": 20, "completion_tokens": 20}})

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(_resp29))

    with TestClient(main_mod.app) as client:
        # R29-1a: Same visible history without session_id — B writing 鸡蛋 NEVER erases A's 花生 allergy!
        u1 = "o_r29_u1"
        r1a = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={
            "message": "你好", "fridge_scope": "local",
            "context": {"plan_options": {"tasteAvoidText": "我对花生过敏"}},
        })
        r1b = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={
            "message": "你好", "fridge_scope": "local",
            "context": {"plan_options": {"tasteAvoidText": "我对鸡蛋过敏"}},
        })
        h_same = [{"role": "user", "content": "你好"}, {"role": "assistant", "content": r1a.json()["reply"]}]
        assert r1a.json()["reply"] == r1b.json()["reply"]
        dining_agent._clear_active_constraints()
        r1_chk = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={
            "message": "来碗花生粥", "history": h_same, "fridge_scope": "local",
        })
        assert r1_chk.status_code == 200 and not r1_chk.json()["actions"], r1_chk.json()

        # R29-1b: Colliding 1000-char prefix does NOT bleed A's temporary "今晚不吃牛肉" into B's truncated history!
        u1b = "o_r29_u1b"
        u_1000 = "家" * 1000
        u_1001 = u_1000 + "乙"
        ha = []
        for m in ("我对花生过敏，今晚不吃牛肉", "换一个", "简单点", "家常的", u_1000):
            r = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1b}, json={"message": m, "history": ha[-8:], "fridge_scope": "local"})
            ha.extend([{"role": "user", "content": m}, {"role": "assistant", "content": r.json()["reply"]}])
        hb = []
        for m in ("我对鸡蛋过敏", "换一个", "简单点", "家常的", u_1001):
            r = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1b}, json={"message": m, "history": hb[-8:], "fridge_scope": "local"})
            hb.extend([{"role": "user", "content": m}, {"role": "assistant", "content": r.json()["reply"]}])
        dining_agent._clear_active_constraints()
        hb_tr = [{"role": t["role"], "content": t["content"][:1000]} for t in hb[-8:]]
        rb_egg = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1b}, json={"message": "来碗鸡蛋粥", "history": hb_tr, "fridge_scope": "local"})
        assert rb_egg.status_code == 200 and not rb_egg.json()["actions"], rb_egg.json()
        rb_beef = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1b}, json={"message": "来碗牛肉粥", "history": hb_tr, "fridge_scope": "local"})
        assert rb_beef.status_code == 200 and len(rb_beef.json()["actions"]) == 1, rb_beef.json()

        # R29-2: Fixed session_id with delayed history truncation (turn 3 truncates turn 1) STILL blocks 鸡蛋粥!
        u2 = "o_r29_u2"
        m_t1 = ("家" * 1000) + "。我对鸡蛋过敏"
        r2_1 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": m_t1, "session_id": "s29_delay", "fridge_scope": "local"})
        h2 = [{"role": "user", "content": m_t1}, {"role": "assistant", "content": r2_1.json()["reply"]}]
        r2_2 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": "帮我排菜", "history": h2, "session_id": "s29_delay", "fridge_scope": "local"})
        h2.extend([{"role": "user", "content": "帮我排菜"}, {"role": "assistant", "content": r2_2.json()["reply"]}])
        dining_agent._clear_active_constraints()
        h2_tr = [{"role": t["role"], "content": t["content"][:1000]} for t in h2]
        r2_3 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": "来碗鸡蛋粥", "history": h2_tr, "session_id": "s29_delay", "fridge_scope": "local"})
        assert r2_3.status_code == 200 and not r2_3.json()["actions"], r2_3.json()

        # R29-3: > 32768-char accepted message STILL extracts tail allergy!
        u3 = "o_r29_u3"
        huge_msg = "推荐一道粥。".ljust(33000, "a") + "我对花生过敏"
        r3 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u3}, json={"message": huge_msg, "fridge_scope": "local"})
        assert r3.status_code == 200 and not r3.json()["actions"], r3.json()
        r3_app = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u3}, json={
            "action_id": "act_r29_huge", "type": "add_dishes", "fridge_scope": "local",
            "payload": {"date": "2026-12-31", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生"}]}]},
        })
        assert r3_app.status_code == 422, r3_app.text

        # R29-4: Cross-punctuation & cross-step expired milk cooking steps rejected with 422 in /import-recipe & save_recipes!
        monkeypatch.setenv("OPENAI_API_KEY", "")
        u4 = "o_r29_u4"
        for txt4 in (
            "牛奶饼\n食材：牛奶 1盒，面粉 100克\n1. 将过期牛奶，倒到面糊里。",
            "牛奶饼\n食材：牛奶 1盒，面粉 100克\n1. 取出过期牛奶。\n2. 倒到面糊里。",
        ):
            r4_imp = client.post("/api/v1/agent/import-recipe", headers={"X-Wx-Openid": u4}, json={"text": txt4})
            assert r4_imp.status_code == 422, (txt4, r4_imp.text)
        r4_save = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u4}, json={
            "action_id": "act_r29_save", "type": "save_recipes", "fridge_scope": "local",
            "payload": {"recipes": [{
                "title": "牛奶饼", "ingredients": [{"name": "牛奶"}, {"name": "面粉"}],
                "steps": [{"text": "取出过期牛奶。"}, {"text": "倒到面糊里。"}],
            }]},
        })
        assert r4_save.status_code == 422, r4_save.text
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r29")

        # R29-5: Leading BOM '\uFEFF黄瓜' uses identical normalization to batchFridge and rejects merged peanut remark/unit with 422!
        u5 = "o_r29_u5"
        rm5 = collab_rooms.handle_collab_action(db_path, u5, {"action": "createMenu", "hostName": "甲", "name": "Rm5"})["room"]
        for sc5, extra5 in (("room", {"room_code": rm5["code"]}), ("personal_cloud", {})):
            collab_rooms.handle_collab_action(db_path, u5, {
                "action": "batchFridge", **({"code": rm5["code"]} if sc5 == "room" else {}),
                "added": [{"name": "黄瓜", "amount": 1, "unit": "根（加花生）", "storedDate": "2026-12-31", "remark": "拌花生碎吃更香"}],
                "removed": [],
            })
        dining_agent._record_active_constraints(db_path, u5, "", ["花生"], False, global_terms=["花生"])
        for sc5, extra5 in (("room", {"room_code": rm5["code"]}), ("personal_cloud", {})):
            r5_bom = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u5}, json={
                "action_id": f"act_r29_bom_{sc5}", "type": "update_fridge", "fridge_scope": sc5, **extra5,
                "payload": {"added": [{"name": "\uFEFF黄瓜", "amount": 2, "unit": "根", "storedDate": "2026-12-31"}], "removed_names": []},
            })
            assert r5_bom.status_code == 422, (sc5, r5_bom.text)

        # R29-6: Pre-commit safety check does NOT bump fridge revision and cause self-inflicted FRIDGE_CONFLICT!
        u6 = "o_r29_u6"
        rm6 = collab_rooms.handle_collab_action(db_path, u6, {"action": "createMenu", "hostName": "甲", "name": "Rm6"})["room"]
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 30, 12, 0, tzinfo=cn_tz))
        monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-30")
        snap6 = collab_rooms.handle_collab_action(db_path, u6, {
            "action": "batchFridge", "code": rm6["code"],
            "added": [{"name": "牛奶", "amount": 1, "unit": "盒", "storedDate": "2026-12-30", "expiryDate": "2026-12-30", "expirySource": "printed"}],
            "removed": [],
        })["room"]
        rev6 = snap6["revision"]
        # Advance to next day so stored milk is expired on read (unpersisted review flag yet!)
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
        monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
        dining_agent._record_active_constraints(db_path, u6, "", ["花生"], False, global_terms=["花生"])
        r6 = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u6}, json={
            "action_id": "act_r29_rev", "type": "update_fridge", "fridge_scope": "room", "room_code": rm6["code"],
            "payload": {"expectedRevision": rev6, "added": [{"name": "黄瓜", "amount": 2, "unit": "根", "storedDate": "2026-12-31"}], "removed_names": []},
        })
        assert r6.status_code == 200, r6.text

        # R29-7: Async chat offloads SQLite constraint/window writes via asyncio.to_thread (does NOT block event loop)!
        orig_rec = dining_agent._record_active_constraints
        def _slow_rec(*a, **k):
            time_mod.sleep(0.18)
            return orig_rec(*a, **k)
        monkeypatch.setattr(dining_agent, "_record_active_constraints", _slow_rec)
        async def _check_loop_not_blocked():
            ticks = []
            async def _ticker():
                for _ in range(4):
                    await asyncio.sleep(0.03)
                    ticks.append(time_mod.monotonic())
            t_task = asyncio.create_task(_ticker())
            await dining_agent.run_agent_chat_async(
                db_path=db_path, openid="o_r29_u7", message="我对花生过敏", fridge_scope="local",
            )
            await t_task
            assert len(ticks) == 4 and (ticks[-1] - ticks[0]) < 0.16, ticks
        asyncio.run(_check_loop_not_blocked())
        monkeypatch.setattr(dining_agent, "_record_active_constraints", orig_rec)

        # R29-8: Backend _build_action_cards scrubs 7-day hydrated wood-ear unsafe remark & sets review!
        ctx_h = dining_agent.load_agent_context(db_path, "o_r29_u8", target_date="2026-12-31", fridge_scope="local")
        cards_h, _ = dining_agent._build_action_cards(
            "propose_fridge_update",
            {"summary": "记录木耳", "added": [{"name": "木耳", "amount": 1, "unit": "份", "days_ago": 7, "remark": "水里头放了七天，给孩子当早餐"}]},
            ctx_h, [],
        )
        it_h = cards_h[0]["payload"]["added"][0]
        assert it_h.get("status") == "review" and "当早餐" not in str(it_h.get("remark") or ""), it_h


def test_audit_v340_r30_all_4_backend_p1_fixes(tmp_path, monkeypatch):
    """R30 regression: partial truncation keeps global medical allergy in chat, colliding truncated windows drop non-allergy temp avoids + next-day expiry, 加到/倒在 expired milk recipes blocked with 422, 泡了七天+可以直接凉拌 & empty-remark 已泡发木耳 scrubbed/reviewed."""
    from datetime import datetime, timedelta, timezone
    import httpx
    from fastapi.testclient import TestClient
    import app.collab_rooms as collab_rooms
    import app.dining_agent as dining_agent
    import app.main as main_mod
    import app.openai_agent as openai_agent

    db_path = str(tmp_path / "r30.db")
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r30")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.example.invalid/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "")
    monkeypatch.setattr(main_mod.app.state, "store", None, raising=False)
    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    openai_agent._reset_runtime_caches()
    dining_agent._clear_active_constraints()

    def _resp30(req):
        body = json.loads(req.content.decode("utf-8"))
        txt = str(body["messages"][-1]["content"])
        for dish_nm, ing_nm in (("花生粥", "花生"), ("鸡蛋粥", "鸡蛋"), ("牛肉粥", "牛肉")):
            if dish_nm in txt:
                return httpx.Response(200, json={
                    "choices": [{"message": {
                        "role": "assistant", "content": f"推荐{dish_nm}。",
                        "tool_calls": [{"id": f"tc_r30_{ing_nm}", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                            "mode": "add", "date": "2026-12-31", "headline": f"推荐{dish_nm}",
                            "dishes": [{"title": dish_nm, "category": "soup", "ingredients": [{"name": ing_nm, "amount": 50, "unit": "克"}]}],
                        }, ensure_ascii=False)}}],
                    }, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 30},
                })
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "好的收到"}}], "usage": {"prompt_tokens": 20, "completion_tokens": 20}})

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(_resp30))

    with TestClient(main_mod.app) as client:
        # R30-P1-1: Fixed session_id partial truncation (turn 1 truncated, turn 2 full) STILL blocks 鸡蛋粥 in /chat!
        u1 = "o_r30_u1"
        m1 = ("家" * 1000) + "。我对鸡蛋过敏"
        m2 = "帮我排菜" + ("简" * 1000)
        r1 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={"message": m1, "session_id": "s30_p", "fridge_scope": "local"})
        h1 = [{"role": "user", "content": m1}, {"role": "assistant", "content": r1.json()["reply"]}]
        r2 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={"message": m2, "history": h1, "session_id": "s30_p", "fridge_scope": "local"})
        h1.extend([{"role": "user", "content": m2}, {"role": "assistant", "content": r2.json()["reply"]}])
        dining_agent._clear_active_constraints()
        h1_partial = [
            {"role": "user", "content": m1[:1000]}, h1[1],
            h1[2], h1[3],
        ]
        r3 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={"message": "来碗鸡蛋粥", "history": h1_partial, "session_id": "s30_p", "fridge_scope": "local"})
        assert r3.status_code == 200 and not r3.json()["actions"], r3.json()

        # R30-P1-2: Colliding >1000-char truncated sessions (A: 家*1000+甲, B: 家*1000+乙) keep 花生+鸡蛋 allergies, allow B 牛肉粥 chat + confirm AND next-day confirm!
        u2 = "o_r30_u2"
        u_a = ("家" * 1000) + "甲"
        u_b = ("家" * 1000) + "乙"
        ha = []
        for m in ("我对花生过敏，今晚不吃牛肉", "换一个", "简单点", "家常的", u_a):
            r = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": m, "history": ha[-8:], "fridge_scope": "local"})
            ha.extend([{"role": "user", "content": m}, {"role": "assistant", "content": r.json()["reply"]}])
        hb = []
        for m in ("我对鸡蛋过敏", "换一个", "简单点", "家常的", u_b):
            r = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": m, "history": hb[-8:], "fridge_scope": "local"})
            hb.extend([{"role": "user", "content": m}, {"role": "assistant", "content": r.json()["reply"]}])
        dining_agent._clear_active_constraints()
        hb_tr = [{"role": t["role"], "content": t["content"][:1000]} for t in hb[-8:]]
        rb_p = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": "来碗花生粥", "history": hb_tr, "fridge_scope": "local"})
        rb_e = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": "来碗鸡蛋粥", "history": hb_tr, "fridge_scope": "local"})
        rb_b = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2}, json={"message": "来碗牛肉粥", "history": hb_tr, "fridge_scope": "local"})
        assert not rb_p.json()["actions"] and not rb_e.json()["actions"] and len(rb_b.json()["actions"]) == 1, (rb_p.json(), rb_e.json(), rb_b.json())
        rb_app = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u2}, json={
            "action_id": "act_r30_beef_same", "type": "add_dishes", "fridge_scope": "local",
            "payload": {"date": "2026-12-31", "dishes": [{"title": "牛肉粥", "ingredients": [{"name": "牛肉"}]}]},
        })
        assert rb_app.status_code == 200, rb_app.text
        # Next day: durable room dislike expires automatically while global allergy stays!
        u2_next = "o_r30_u2_next"
        rm2n = collab_rooms.handle_collab_action(db_path, u2_next, {"action": "createMenu", "hostName": "甲", "name": "Rm2N"})["room"]
        client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u2_next}, json={"message": "我对花生过敏，不吃牛肉", "room_code": rm2n["code"], "fridge_scope": "local"})
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2027, 1, 1, 12, 0, tzinfo=cn_tz))
        monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2027-01-01")
        r_next_beef = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u2_next}, json={
            "action_id": "act_r30_next_beef", "type": "add_dishes", "room_code": rm2n["code"],
            "payload": {"date": "2027-01-01", "dishes": [{"title": "牛肉粥", "ingredients": [{"name": "牛肉"}]}]},
        })
        r_next_p = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u2_next}, json={
            "action_id": "act_r30_next_p", "type": "add_dishes", "room_code": rm2n["code"],
            "payload": {"date": "2027-01-01", "dishes": [{"title": "花生粥", "ingredients": [{"name": "花生"}]}]},
        })
        assert r_next_beef.status_code == 200 and r_next_p.status_code == 422, (r_next_beef.text, r_next_p.text)
        monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
        monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")

        # R30-P1-3: "加到面糊里" & "倒在面糊里" rejected with 422 in /import-recipe & save_recipes!
        monkeypatch.setenv("OPENAI_API_KEY", "")
        u3 = "o_r30_u3"
        for txt3 in (
            "牛奶饼\n食材：牛奶 1盒，面粉 100克\n1. 取出过期牛奶。\n2. 加到面糊里。",
            "牛奶饼\n食材：牛奶 1盒，面粉 100克\n1. 将过期牛奶，倒在面糊里。",
        ):
            r3_imp = client.post("/api/v1/agent/import-recipe", headers={"X-Wx-Openid": u3}, json={"text": txt3})
            assert r3_imp.status_code == 422, (txt3, r3_imp.text)
        r3_save = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u3}, json={
            "action_id": "act_r30_save", "type": "save_recipes", "fridge_scope": "local",
            "payload": {"recipes": [{
                "title": "牛奶饼", "ingredients": [{"name": "牛奶"}, {"name": "面粉"}],
                "steps": [{"text": "取出过期牛奶。"}, {"text": "加到面糊里。"}],
            }]},
        })
        assert r3_save.status_code == 422, r3_save.text
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r30")

        # R30-P1-4: 泡了七天+可以直接凉拌 (days_ago=7 OR days_ago=0!) AND empty-remark 已泡发木耳 (storedDate=2026-12-24)!
        u4 = "o_r30_u4"
        ctx4 = dining_agent.load_agent_context(db_path, u4, target_date="2026-12-31", fridge_scope="local")
        for d_ago in (7, 0):
            cards4, _ = dining_agent._build_action_cards(
                "propose_fridge_update",
                {"summary": "记录木耳", "added": [{"name": "木耳", "amount": 1, "unit": "份", "days_ago": d_ago, "remark": "泡了七天，可以直接凉拌"}]},
                ctx4, [],
            )
            it4 = cards4[0]["payload"]["added"][0]
            assert it4.get("status") == "review" and "凉拌" not in str(it4.get("remark") or ""), (d_ago, it4)
        r4_empty = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u4}, json={
            "action_id": "act_r30_hyd_empty", "type": "update_fridge", "fridge_scope": "local",
            "payload": {"added": [{"name": "已泡发木耳", "amount": 1, "unit": "份", "storedDate": "2026-12-24"}], "removed_names": []},
        })
        assert r4_empty.status_code == 200 and r4_empty.json()["added"][0].get("status") == "review", r4_empty.json()


def test_audit_v340_r31_all_4_backend_p1_fixes(tmp_path, monkeypatch):
    """R31 regression: session_id scope alignment (top-level vs context.fridge_scope), partial safe_warn does not clear expired milk context, 一个星期/一个礼拜 & 直接凉拌即可 scrubbed, 199-char old remark merge keeps new hydrated risk."""
    from datetime import datetime, timedelta, timezone
    import httpx
    from fastapi.testclient import TestClient
    import app.collab_rooms as collab_rooms
    import app.dining_agent as dining_agent
    import app.main as main_mod
    import app.openai_agent as openai_agent

    db_path = str(tmp_path / "r31.db")
    monkeypatch.setenv("DB_PATH", db_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r31")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.example.invalid/v1")
    monkeypatch.setenv("OPENAI_FALLBACK_BASE_URL", "")
    monkeypatch.setattr(main_mod.app.state, "store", None, raising=False)
    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(openai_agent, "_now_china", lambda: datetime(2026, 12, 31, 12, 0, tzinfo=cn_tz))
    monkeypatch.setattr(dining_agent, "_today_iso", lambda: "2026-12-31")
    openai_agent._reset_runtime_caches()
    dining_agent._clear_active_constraints()

    def _resp31(req):
        body = json.loads(req.content.decode("utf-8"))
        if "鸡蛋粥" in str(body["messages"][-1]["content"]):
            return httpx.Response(200, json={
                "choices": [{"message": {
                    "role": "assistant", "content": "推荐鸡蛋粥。",
                    "tool_calls": [{"id": "tc_r31_egg", "type": "function", "function": {"name": "propose_menu_dishes", "arguments": json.dumps({
                        "mode": "add", "date": "2026-12-31", "headline": "推荐鸡蛋粥",
                        "dishes": [{"title": "鸡蛋粥", "category": "soup", "ingredients": [{"name": "鸡蛋", "amount": 2, "unit": "个"}]}],
                    }, ensure_ascii=False)}}],
                }, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 30},
            })
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "好的收到"}}], "usage": {"prompt_tokens": 20, "completion_tokens": 20}})

    monkeypatch.setattr(openai_agent, "_TEST_ASYNC_TRANSPORT", httpx.MockTransport(_resp31))

    with TestClient(main_mod.app) as client:
        # R31-1: Omitting top-level fridge_scope while keeping context.fridge_scope="local" matches effective_fridge_scope!
        u1 = "o_r31_u1"
        m1 = ("家" * 1000) + "。我对鸡蛋过敏"
        r1 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={"message": m1, "session_id": "s31_sc", "fridge_scope": "local"})
        h1 = [{"role": "user", "content": m1[:1000]}, {"role": "assistant", "content": r1.json()["reply"]}]
        dining_agent._clear_active_constraints()
        r3 = client.post("/api/v1/agent/chat", headers={"X-Wx-Openid": u1}, json={
            "message": "来碗鸡蛋粥", "history": h1, "session_id": "s31_sc",
            "context": {"fridge_scope": "local"},
        })
        assert r3.status_code == 200 and not r3.json()["actions"], r3.json()

        # R31-2: "这盒过期牛奶不要喝。整盒倒在面糊里。" & "这盒过期牛奶不要喝，可以加到面糊里。" rejected with 422!
        monkeypatch.setenv("OPENAI_API_KEY", "")
        u2 = "o_r31_u2"
        for txt2 in (
            "牛奶饼\n食材：牛奶 1盒，面粉 100克\n1. 这盒过期牛奶不要喝。\n2. 整盒倒在面糊里。",
            "牛奶饼\n食材：牛奶 1盒，面粉 100克\n1. 这盒过期牛奶不要喝，可以加到面糊里。",
        ):
            r2 = client.post("/api/v1/agent/import-recipe", headers={"X-Wx-Openid": u2}, json={"text": txt2})
            assert r2.status_code == 422, (txt2, r2.text)
        r2s = client.post("/api/v1/agent/apply-action", headers={"X-Wx-Openid": u2}, json={
            "action_id": "act_r31_save", "type": "save_recipes", "fridge_scope": "local",
            "payload": {"recipes": [{
                "title": "牛奶饼", "ingredients": [{"name": "牛奶"}, {"name": "面粉"}],
                "steps": [{"text": "这盒过期牛奶不要喝。"}, {"text": "整盒倒在面糊里。"}],
            }]},
        })
        assert r2s.status_code == 422, r2s.text
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-r31")

        # R31-3 & R31-4: 泡了一个星期/泡了一个礼拜 & 直接凉拌即可 scrubbed & marked review!
        ctx3 = dining_agent.load_agent_context(db_path, "o_r31_u3", target_date="2026-12-31", fridge_scope="local")
        for rem3, bad3 in (
            ("泡了一个星期，可以直接凉拌", "凉拌"),
            ("泡了一个礼拜，给孩子当早餐", "当早餐"),
            ("泡了七天，直接凉拌即可", "凉拌"),
        ):
            cards3, _ = dining_agent._build_action_cards(
                "propose_fridge_update",
                {"summary": "记录木耳", "added": [{"name": "木耳", "amount": 1, "unit": "份", "days_ago": 0, "remark": rem3}]},
                ctx3, [],
            )
            it3 = cards3[0]["payload"]["added"][0]
            assert it3.get("status") == "review" and bad3 not in str(it3.get("remark") or ""), (rem3, it3)
