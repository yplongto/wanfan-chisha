from __future__ import annotations

import base64
import gzip
import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from email import policy
from email.parser import BytesParser
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import collab_rooms, db_sync, main
from app.schemas import MenuCreateRequest, UserPreferences
from app.store import Store


ENV = "storage-env"
PATH = "test-snapshots/state.sqlite.gz"
OPENAPI = "http://openapi.test"
UPLOAD_URL = "https://bucket.test/"
DOWNLOAD_URL = "https://bucket.test/snapshot?signature=private-download"
TOKEN = "private-token"
AUTHORIZATION = "private-authorization"
FILE_ID = "cloud://storage-env.bucket/test-snapshots/state.sqlite.gz"
COS_FILE_ID = "private-cos-metadata"
ENV_KEYS = ("CLOUDRUN_STORAGE_ENV", "CBR_ENV_ID", "TCB_ENV", "CLOUDRUN_DB_SYNC", "CLOUDRUN_DB_SYNC_PATH", "CLOUDRUN_OPENAPI_BASE")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(db_sync, "_sync", db_sync._DatabaseSync(db_sync._Config.from_env()))


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("CLOUDRUN_STORAGE_ENV", ENV)
    monkeypatch.setenv("CLOUDRUN_DB_SYNC_PATH", PATH)
    monkeypatch.setenv("CLOUDRUN_OPENAPI_BASE", OPENAPI + "///")
    monkeypatch.setattr(db_sync, "_sync", db_sync._DatabaseSync(db_sync._Config.from_env()))
    yield
    db_sync.flush_sync()


class Cloud:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, snapshot: bytes | None = None) -> None:
        self.snapshot = snapshot
        self.requests: list[httpx.Request] = []
        self.uploads: list[httpx.Request] = []
        self.override: dict[str, Callable[[httpx.Request], httpx.Response]] = {}
        monkeypatch.setattr(db_sync.httpx, "HTTPTransport", lambda: httpx.MockTransport(self.respond))

    def respond(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url in self.override:
            return self.override[url](request)
        if url == f"{OPENAPI}/tcb/uploadfile":
            # The OpenAPI responses may omit errcode on success.
            return httpx.Response(200, json={
                "url": UPLOAD_URL, "token": TOKEN, "authorization": AUTHORIZATION,
                "cos_file_id": COS_FILE_ID, "file_id": FILE_ID,
            })
        if url == f"{OPENAPI}/tcb/batchdownloadfile":
            return httpx.Response(200, json={"errcode": 0, "file_list": [{"status": 0, "download_url": DOWNLOAD_URL}]})
        if url == DOWNLOAD_URL:
            return httpx.Response(404) if self.snapshot is None else httpx.Response(200, content=self.snapshot)
        if url == UPLOAD_URL:
            self.uploads.append(request)
            return httpx.Response(204)
        raise AssertionError("Unexpected CloudBase request")


def query(db_path: Path | str, statement: str) -> list[tuple]:
    with closing(sqlite3.connect(db_path)) as db:
        return db.execute(statement).fetchall()


def snapshot_with_row(db_path: Path, *, corrupt: bool = False) -> bytes:
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE collab_rooms (value TEXT)")
        db.execute("INSERT INTO collab_rooms VALUES ('remote')")
    contents = bytearray(db_path.read_bytes())
    if corrupt:
        # Claim one free page in the database header while the freelist is empty.
        contents[36:40] = (1).to_bytes(4, "big")
    return gzip.compress(contents)


def unpack_upload(request: httpx.Request, db_path: Path) -> dict[str, str]:
    header = request.headers["content-type"]
    assert header.startswith("multipart/form-data; boundary=")
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + header.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + request.content
    )
    parts = list(message.iter_parts())
    assert [part.get_param("name", header="content-disposition") for part in parts] == [
        "key", "Signature", "x-cos-security-token", "x-cos-meta-fileid", "file",
    ]
    *fields, file = parts
    assert file.get_filename() == "state.sqlite.gz"
    assert file.get_content_type() == "application/gzip"
    db_path.write_bytes(gzip.decompress(file.get_payload(decode=True)))
    return {part.get_param("name", header="content-disposition"): part.get_content() for part in fields}


@pytest.mark.parametrize(
    ("envs", "expected"),
    [({}, None), ({"TCB_ENV": "tcb"}, "tcb"), ({"TCB_ENV": "tcb", "CBR_ENV_ID": "cbr"}, "cbr"),
     ({"TCB_ENV": "tcb", "CBR_ENV_ID": "cbr", "CLOUDRUN_STORAGE_ENV": "configured"}, "configured")],
)
def test_config_environment_precedence(monkeypatch: pytest.MonkeyPatch, envs: dict[str, str], expected: str | None) -> None:
    for name, value in envs.items():
        monkeypatch.setenv(name, value)
    config = db_sync._Config.from_env()
    assert config.env_id == expected
    assert config.enabled is bool(expected)
    assert config.cloud_path == "collab-state/wanfan_chisha.db.gz"
    assert config.openapi_base == "http://api.weixin.qq.com"


@pytest.mark.parametrize("flag", [None, "0", " false ", "OFF", "no"])
def test_disabled_is_a_noop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str | None) -> None:
    if flag is not None:
        monkeypatch.setenv("CLOUDRUN_STORAGE_ENV", ENV)
        monkeypatch.setenv("CLOUDRUN_DB_SYNC", flag)
    monkeypatch.setattr(db_sync, "_sync", db_sync._DatabaseSync(db_sync._Config.from_env()))
    cloud = Cloud(monkeypatch)
    db_path = tmp_path / "missing.db"

    assert db_sync.restore_if_needed(db_path) is False
    db_sync.schedule_sync(db_path)
    assert db_sync.flush_sync() is True

    assert db_sync.get_sync_status() == {
        "enabled": False, "env_configured": flag is not None, "cloud_path": "collab-state/wanfan_chisha.db.gz",
        "restored": False, "restore_state": "pending", "sync_count": 0, "pending": False, "last_sync_at": None, "last_error": None,
    }
    assert not cloud.requests
    assert not db_path.exists()


@pytest.mark.parametrize("local", ["missing", "empty", "schema-only", "cache-only"])
def test_restores_valid_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None, local: str) -> None:
    cloud = Cloud(monkeypatch, snapshot_with_row(tmp_path / "source.db"))
    db_path = tmp_path / "local" / "db.sqlite"
    if local == "empty":
        db_path.parent.mkdir()
        db_path.touch()
        for suffix in ("-shm", "-wal"):
            db_path.with_name(db_path.name + suffix).write_bytes(b"stale")
    elif local == "schema-only":
        Store(db_path).close()
    elif local == "cache-only":
        with closing(Store(db_path)) as store:
            store.set_cached_location("city", {"temperature": 20})
            store.set_llm_cache("recipe", {"title": "米饭"})

    assert db_sync.restore_if_needed(db_path) is True
    assert query(db_path, "SELECT * FROM collab_rooms") == [("remote",)]
    assert list(db_path.parent.iterdir()) == [db_path]
    assert db_sync.get_sync_status()["restored"] is True
    assert db_sync.get_sync_status()["restore_state"] == "restored"
    assert [(request.method, str(request.url)) for request in cloud.requests] == [
        ("POST", f"{OPENAPI}/tcb/uploadfile"), ("POST", f"{OPENAPI}/tcb/batchdownloadfile"), ("GET", DOWNLOAD_URL),
    ]
    assert json.loads(cloud.requests[0].content) == {"env": ENV, "path": PATH}
    assert json.loads(cloud.requests[1].content) == {"env": ENV, "file_list": [{"fileid": FILE_ID, "max_age": 300}]}


@pytest.mark.parametrize("table", ["collab_rooms", "collab_media", "collab_fridges", "kv_settings"])
def test_preserves_local_data_in_wal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None, table: str) -> None:
    cloud = Cloud(monkeypatch)
    db_path = tmp_path / "db.sqlite"
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("PRAGMA journal_mode=WAL").fetchone()
        db.execute(f"CREATE TABLE {table} (value TEXT)")
        db.execute(f"INSERT INTO {table} VALUES ('local')")
        db.commit()
        assert db_sync.restore_if_needed(db_path) is False
        assert db_sync.get_sync_status()["restore_state"] == "local_data"
        assert query(db_path, f"SELECT * FROM {table}") == [("local",)]
        assert db_path.with_name("db.sqlite-wal").exists()
    assert not cloud.requests


def test_preserves_local_data_committed_during_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None) -> None:
    cloud = Cloud(monkeypatch)
    db_path = tmp_path / "db.sqlite"
    snapshot = snapshot_with_row(tmp_path / "source.db")

    def download(_request: httpx.Request) -> httpx.Response:
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("CREATE TABLE collab_rooms (value TEXT)")
            db.execute("INSERT INTO collab_rooms VALUES ('new local data')")
        return httpx.Response(200, content=snapshot)

    cloud.override[DOWNLOAD_URL] = download
    assert db_sync.restore_if_needed(db_path) is False
    assert db_sync.get_sync_status()["restore_state"] == "local_data"
    assert query(db_path, "SELECT * FROM collab_rooms") == [("new local data",)]


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("metadata-404", "uploadfile returned HTTP 404"),
        ("openapi-error", "uploadfile rejected the request"),
        ("no-entry", "batchdownloadfile response is incomplete"),
        ("unavailable", "batchdownloadfile rejected the file"),
        ("no-url-with-error", "batchdownloadfile rejected the file"),
        ("download-500", "snapshot download returned HTTP 500"),
        ("timeout", "ReadTimeout"),
        ("gzip", "BadGzipFile"),
        ("header", "snapshot has an invalid SQLite header"),
        ("quick-check", "snapshot failed SQLite quick_check"),
    ],
)
def test_restore_failure_keeps_local_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None, caplog: pytest.LogCaptureFixture,
    failure: str, expected: str,
) -> None:
    cloud = Cloud(monkeypatch, snapshot_with_row(tmp_path / "remote.db"))
    db_path = tmp_path / "db.sqlite"
    db_path.touch()
    stale_wal = db_path.with_name("db.sqlite-wal")
    stale_wal.write_bytes(b"old wal")
    caplog.set_level(logging.INFO)

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(DOWNLOAD_URL, request=request)

    metadata_url = f"{OPENAPI}/tcb/uploadfile"
    batch_url = f"{OPENAPI}/tcb/batchdownloadfile"
    if failure == "metadata-404":
        cloud.override[metadata_url] = lambda _: httpx.Response(404)
    elif failure == "openapi-error":
        cloud.override[metadata_url] = lambda _: httpx.Response(200, json={"errcode": -1, "errmsg": f"permission denied: {TOKEN}"})
    elif failure in {"no-entry", "unavailable", "no-url-with-error"}:
        entries = {
            "no-entry": [],
            "unavailable": [{"status": -1, "download_url": DOWNLOAD_URL}],
            "no-url-with-error": [{"status": 0, "errmsg": "permission denied"}],
        }
        cloud.override[batch_url] = lambda _: httpx.Response(200, json={"file_list": entries[failure]})
    elif failure == "download-500":
        cloud.override[DOWNLOAD_URL] = lambda _: httpx.Response(500)
    elif failure == "timeout":
        cloud.override[DOWNLOAD_URL] = timeout
    elif failure == "gzip":
        cloud.snapshot = b"not gzip"
    elif failure == "header":
        cloud.snapshot = gzip.compress(b"not SQLite")
    elif failure == "quick-check":
        cloud.snapshot = snapshot_with_row(tmp_path / "source.db", corrupt=True)

    assert db_sync.restore_if_needed(db_path) is False
    assert db_path.read_bytes() == b""
    assert stale_wal.read_bytes() == b"old wal"
    assert not list(tmp_path.glob(".*.sqlite"))
    status = db_sync.get_sync_status()
    assert status["restored"] is False and status["last_error"] == expected
    assert status["restore_state"] == "blocked"
    assert expected in caplog.text
    assert TOKEN not in caplog.text and DOWNLOAD_URL not in caplog.text
    restore_requests = cloud.requests.copy()
    stale_wal.unlink()
    with closing(Store(db_path)) as store:
        store.save_preferences("owner", UserPreferences(default_servings=5))
        assert db_sync.flush_sync() is True
        assert db_sync.restore_if_needed(db_path) is False
        store.save_preferences("owner", UserPreferences(default_servings=6))
        assert db_sync.flush_sync() is True
    assert cloud.requests == restore_requests
    assert not cloud.uploads
    assert db_sync.get_sync_status()["restore_state"] == "blocked"


def test_debounced_backup_includes_committed_wal_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None) -> None:
    cloud = Cloud(monkeypatch)
    monkeypatch.setattr(db_sync, "_DEBOUNCE_SECONDS", 0.05)
    uploaded = threading.Event()

    def upload(request: httpx.Request) -> httpx.Response:
        cloud.uploads.append(request)
        uploaded.set()
        return httpx.Response(204)

    cloud.override[UPLOAD_URL] = upload
    db_path = tmp_path / "db.sqlite"
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("PRAGMA journal_mode=WAL").fetchone()
        db.execute("CREATE TABLE rows (value TEXT)")
        db.execute("INSERT INTO rows VALUES ('committed')")
        db.commit()
        db_sync.schedule_sync(db_path)
        assert db_sync.flush_sync() is True
        assert db_sync.restore_if_needed(db_path) is False
        db.execute("INSERT INTO rows VALUES ('uncommitted')")
        with db_sync._sync._condition:
            for _ in range(3):
                db_sync.schedule_sync(db_path)
            assert db_sync.get_sync_status()["pending"] is True
            assert not cloud.requests
        assert uploaded.wait(3)
        assert db_sync.flush_sync() is True
        assert len(cloud.uploads) == 1
        assert (cloud.requests[0].method, str(cloud.requests[0].url)) == ("POST", f"{OPENAPI}/tcb/uploadfile")
        assert json.loads(cloud.requests[0].content) == {"env": ENV, "path": PATH}
        assert (cloud.uploads[0].method, str(cloud.uploads[0].url)) == ("POST", UPLOAD_URL)
        backup = tmp_path / "uploaded.db"
        assert unpack_upload(cloud.uploads[0], backup) == {
            "key": PATH, "Signature": AUTHORIZATION, "x-cos-security-token": TOKEN, "x-cos-meta-fileid": COS_FILE_ID,
        }
        assert query(backup, "PRAGMA quick_check") == [("ok",)]
        assert query(backup, "SELECT * FROM rows") == [("committed",)]
    status = db_sync.get_sync_status()
    assert status["sync_count"] == 1 and status["last_sync_at"] and not status["pending"]
    assert not list(tmp_path.glob(".*.sqlite*"))
    assert all(secret not in repr(status) for secret in (TOKEN, AUTHORIZATION, COS_FILE_ID, ENV, DOWNLOAD_URL))


@pytest.mark.parametrize("persistent_failure", [False, True])
def test_upload_retries_and_leaves_failed_snapshot_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None, caplog: pytest.LogCaptureFixture, persistent_failure: bool,
) -> None:
    cloud = Cloud(monkeypatch)
    monkeypatch.setattr(db_sync, "_RETRY_DELAYS", (0.01, 0.01, 0.01))
    db_path = tmp_path / "db.sqlite"
    snapshot_with_row(db_path)
    assert db_sync.restore_if_needed(db_path) is False

    def upload(request: httpx.Request) -> httpx.Response:
        cloud.uploads.append(request)
        failing = len(cloud.uploads) == 1 or (persistent_failure and len(cloud.uploads) <= 4)
        return httpx.Response(503 if failing else 200, text=AUTHORIZATION)

    cloud.override[UPLOAD_URL] = upload
    db_sync.schedule_sync(db_path)
    assert db_sync.flush_sync() is (not persistent_failure)
    assert len(cloud.uploads) == (4 if persistent_failure else 2)
    status = db_sync.get_sync_status()
    assert status["sync_count"] == (0 if persistent_failure else 1)
    assert status["last_error"] == ("snapshot upload returned HTTP 503" if persistent_failure else None)
    assert status["pending"] is persistent_failure
    if persistent_failure:
        assert db_sync.flush_sync() is False
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("INSERT INTO collab_rooms VALUES ('new write')")
        db_sync.schedule_sync(db_path)
        assert db_sync.flush_sync() is True
        assert len(cloud.uploads) == 5
        backup = tmp_path / "retried.db"
        unpack_upload(cloud.uploads[-1], backup)
        assert query(backup, "SELECT * FROM collab_rooms") == [("remote",), ("new write",)]
    assert not list(tmp_path.glob(".*.sqlite*"))
    assert AUTHORIZATION not in caplog.text


def test_flush_respects_upload_backoff_and_new_writes_refresh_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None) -> None:
    cloud = Cloud(monkeypatch)
    monkeypatch.setattr(db_sync, "_DEBOUNCE_SECONDS", 0.0)
    monkeypatch.setattr(db_sync, "_RETRY_DELAYS", (60.0,))
    db_path = tmp_path / "db.sqlite"
    snapshot_with_row(db_path)
    assert db_sync.restore_if_needed(db_path) is False

    def upload(request: httpx.Request) -> httpx.Response:
        cloud.uploads.append(request)
        return httpx.Response(503 if len(cloud.uploads) == 1 else 204)

    cloud.override[UPLOAD_URL] = upload
    db_sync.schedule_sync(db_path)
    with db_sync._sync._condition:
        assert db_sync._sync._condition.wait_for(lambda: db_sync.get_sync_status()["last_error"], timeout=3.0)
    assert db_sync.get_sync_status()["pending"] is True
    assert db_sync.flush_sync(timeout=0.01) is False
    assert len(cloud.uploads) == 1
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('during backoff')")
    db_sync.schedule_sync(db_path)
    assert db_sync.flush_sync(timeout=3.0) is True
    assert len(cloud.uploads) == 2
    backup = tmp_path / "retried.db"
    unpack_upload(cloud.uploads[-1], backup)
    assert query(backup, "SELECT * FROM collab_rooms") == [("remote",), ("during backoff",)]


@pytest.mark.parametrize("first_status", [204, 503])
def test_flush_timeout_and_writes_during_upload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None, first_status: int) -> None:
    cloud = Cloud(monkeypatch)
    monkeypatch.setattr(db_sync, "_DEBOUNCE_SECONDS", 0.0)
    monkeypatch.setattr(db_sync, "_RETRY_DELAYS", (60.0,))
    db_path = tmp_path / "db.sqlite"
    snapshot_with_row(db_path)
    assert db_sync.restore_if_needed(db_path) is False
    uploading = threading.Event()
    release = threading.Event()
    worker_ids = []

    def upload(request: httpx.Request) -> httpx.Response:
        cloud.uploads.append(request)
        worker_ids.append(threading.get_ident())
        if len(cloud.uploads) == 1:
            uploading.set()
            assert release.wait(4)
            return httpx.Response(first_status)
        return httpx.Response(204)

    cloud.override[UPLOAD_URL] = upload
    db_sync.schedule_sync(db_path)
    try:
        assert uploading.wait(3)
        assert db_sync.flush_sync(timeout=0.01) is False
        assert db_sync.get_sync_status()["pending"] is True
        assert db_sync.get_sync_status()["sync_count"] == 0
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("INSERT INTO collab_rooms VALUES ('new write')")
        db_sync.schedule_sync(db_path)
    finally:
        release.set()
    assert db_sync.flush_sync(timeout=3.0) is True
    assert len(cloud.uploads) == 2
    assert len(set(worker_ids)) == 1 and worker_ids[0] != threading.get_ident()
    for number, expected in enumerate([[("remote",)], [("remote",), ("new write",)]]):
        backup = tmp_path / f"backup-{number}.db"
        unpack_upload(cloud.uploads[number], backup)
        assert query(backup, "SELECT * FROM collab_rooms") == expected
    assert db_sync.get_sync_status()["sync_count"] == (2 if first_status == 204 else 1)


def test_lifespan_restores_before_opening_store_and_flushes_on_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None,
) -> None:
    source = tmp_path / "source.db"
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("CREATE TABLE user_preferences (openid TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        db.execute("INSERT INTO user_preferences VALUES (?, ?)", ("owner", '{"default_servings": 5}'))
    cloud = Cloud(monkeypatch, gzip.compress(source.read_bytes()))
    db_path = tmp_path / "new-container" / "db.sqlite"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("WANFAN_REQUIRE_AUTH", "false")
    monkeypatch.setitem(main.app.state._state, "store", None)
    monkeypatch.setitem(main.app.state._state, "llm", None)
    monkeypatch.setattr(db_sync, "_DEBOUNCE_SECONDS", 60.0)
    try:
        with TestClient(main.app, headers={"X-Wx-Openid": "owner"}) as client:
            assert main.app.state.store.get_preferences("owner").default_servings == 5
            health = client.get("/health")
            assert health.status_code == 200 and health.json()["status"] == "ok"
            assert health.json()["storage_sync"] == db_sync.get_sync_status()
            assert health.json()["storage_sync"]["restored"] is True
            prefs = client.get("/api/v1/preferences")
            assert prefs.status_code == 200 and prefs.json()["default_servings"] == 5
            assert client.put("/api/v1/preferences", json={"default_servings": 6}).status_code == 200
            assert db_sync.get_sync_status()["pending"] is True
            assert not cloud.uploads
        assert len(cloud.uploads) == 1
        backup = tmp_path / "uploaded.db"
        unpack_upload(cloud.uploads[0], backup)
        assert query(backup, "SELECT json_extract(payload, '$.default_servings') FROM user_preferences") == [(6,)]
    finally:
        if main.app.state.store is not None:
            main.app.state.store.close()


@pytest.mark.parametrize("missing_entry", [None, {"status": 0}, {"status": -1, "errmsg": "storage file not exist"}], ids=["404", "no-url", "not-found"])
def test_lifespan_starts_and_uploads_when_snapshot_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None, missing_entry: dict | None,
) -> None:
    cloud = Cloud(monkeypatch)
    if missing_entry is not None:
        cloud.override[f"{OPENAPI}/tcb/batchdownloadfile"] = lambda _: httpx.Response(200, json={"file_list": [missing_entry]})
    monkeypatch.setenv("DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.setitem(main.app.state._state, "store", None)
    monkeypatch.setitem(main.app.state._state, "llm", None)
    try:
        with TestClient(main.app) as client:
            health = client.get("/health")
            assert health.status_code == 200
            status = health.json()["storage_sync"]
            assert status["enabled"] is True and status["restored"] is False
            assert status["restore_state"] == "empty_confirmed" and status["last_error"] is None
            assert len(cloud.requests) == (3 if missing_entry is None else 2)
            assert not cloud.uploads
            main.app.state.store.save_preferences("owner", UserPreferences(default_servings=5))
        assert len(cloud.uploads) == 1
        backup = tmp_path / "uploaded.db"
        unpack_upload(cloud.uploads[0], backup)
        assert query(backup, "SELECT json_extract(payload, '$.default_servings') FROM user_preferences") == [(5,)]
    finally:
        if main.app.state.store is not None:
            main.app.state.store.close()


def test_store_queues_only_committed_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "db.sqlite"
    committed: list[tuple[int, int]] = []

    def schedule(path: str) -> None:
        assert path == str(db_path)
        committed.append(tuple(query(path, "SELECT (SELECT COUNT(*) FROM user_preferences), (SELECT COUNT(*) FROM collab_menus)")[0]))

    monkeypatch.setattr("app.store.schedule_sync", schedule)
    with closing(Store(db_path)) as store:
        store.set_cached_location("city", {"temperature": 20})
        store.set_llm_cache("recipe", {"title": "米饭"})
        assert not committed
        store.save_preferences("owner", UserPreferences(default_servings=5))
        store.create_menu("owner", MenuCreateRequest(title="家庭菜单"), {})
        assert committed == [(1, 0), (1, 1)]
        store.list_user_menus("owner")
        with pytest.raises(ValueError, match="rollback"):
            with store._menu_transaction():
                store.upsert_favorite("owner", "recipe", False, "")
                raise ValueError("rollback")
        assert committed == [(1, 0), (1, 1)]
        assert store.list_favorites("owner") == []


def test_room_mutations_and_media_queue_after_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = str(tmp_path / "db.sqlite")
    commits: list[str] = []

    def schedule(path: str) -> None:
        assert path == db_path
        (last_update,) = query(path, "SELECT payload FROM collab_rooms ORDER BY updated_at DESC LIMIT 1")[0]
        commits.append(last_update)

    monkeypatch.setattr(collab_rooms, "schedule_sync", schedule)

    def action(user: str, operation: str, **fields):
        before = len(commits)
        result = collab_rooms.handle_collab_action(db_path, user, {"action": operation, **fields})
        assert "error" not in result, result
        assert len(commits) == before + 1
        return result["room"]

    code = action("owner", "createMenu", hostName="甲")["code"]
    action("owner", "renameMenu", code=code, name="家庭菜单")
    assert json.loads(commits[-1])["name"] == "家庭菜单"
    guest = action("guest", "join", code=code, name="乙")["selfId"]
    action("owner", "setMemberPermission", code=code, memberId=guest, canEdit=False)
    dish = {"id": "rice", "title": "米饭"}
    date = "2026-12-10"
    action("owner", "add", code=code, date=date, dish=dish)
    action("owner", "update", code=code, date=date, dish={**dish, "title": "白米饭", "version": 1})
    action("owner", "remove", code=code, date=date, dishId="rice", version=2)
    action("owner", "getFridge", seed=[{"name": "米"}])
    action("owner", "changeFridge", code=code, added=[{"name": "米", "storedDate": date}])
    before = len(commits)
    denied = collab_rooms.handle_collab_action(db_path, "guest", {"action": "renameMenu", "code": code, "name": "越权"})
    assert denied["code"] == "ROOM_FORBIDDEN"
    assert "error" not in collab_rooms.handle_collab_action(db_path, "owner", {"action": "get", "code": code})
    assert len(commits) == before
    action("owner", "deleteMenu", code=code)
    action("owner", "deleteAccount")

    media_commits: list[tuple[int, int]] = []

    def schedule_media(path: str) -> None:
        media_commits.append(tuple(query(path, "SELECT (SELECT COUNT(*) FROM collab_media), (SELECT COUNT(*) FROM collab_media_chunks)")[0]))

    monkeypatch.setattr(collab_rooms, "schedule_sync", schedule_media)
    data = base64.b64encode(b"\x89PNG\r\n\x1a\nexample").decode()
    media = collab_rooms.upload_collab_media(db_path, "owner", {"mime": "image/png", "data_base64": data})
    assert query(db_path, "SELECT media_id FROM collab_media") == [(media["media_id"],)]
    chunked = base64.b64encode(b"\x89PNG\r\n\x1a\nchunked").decode()
    request = {"mime": "image/png", "upload_id": "upload_test", "total_chunks": 2}
    first = collab_rooms.upload_collab_media(db_path, "owner", {**request, "chunk_index": 0, "data_base64": chunked[:8]})
    assert first["complete"] is False
    last = collab_rooms.upload_collab_media(db_path, "owner", {**request, "chunk_index": 1, "data_base64": chunked[8:]})
    assert last["media_id"] != media["media_id"]
    assert media_commits == [(1, 0), (1, 1), (1, 2), (2, 0)]
    assert query(db_path, "SELECT COUNT(*) FROM collab_media_chunks") == [(0,)]


def test_partial_account_deletion_queues_committed_batches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = str(tmp_path / "db.sqlite")
    for _ in range(40):
        result = collab_rooms.handle_collab_action(db_path, "owner", {"action": "createMenu", "hostName": "甲"})
        assert "error" not in result
    committed: list[tuple] = []

    def schedule(path: str) -> None:
        committed.extend(query(path, "SELECT COUNT(*) FROM collab_rooms WHERE json_extract(payload, '$.retired')"))

    monkeypatch.setattr(collab_rooms, "schedule_sync", schedule)
    result = collab_rooms.handle_collab_action(db_path, "owner", {"action": "deleteAccount"})
    assert result["code"] == "DELETE_PENDING"
    assert committed == [(40,)]


@pytest.fixture
def upgrade(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDRUN_SNAPSHOT_GUARD", "upgrade-test")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "working.db"))
    monkeypatch.setitem(main.app.state._state, "store", None)
    cfg = db_sync._Config(ENV, True, PATH, OPENAPI)
    monkeypatch.setattr(db_sync, "_sync", db_sync._DatabaseSync(cfg))
    files = {PATH: snapshot_with_row(tmp_path / "test-source.db")}
    monkeypatch.setattr(db_sync, "_download", lambda c: files.get(c.cloud_path))
    monkeypatch.setattr(db_sync, "_upload", lambda c, data: files.update({c.cloud_path: data}))
    yield files
    if main.app.state.store is not None:
        main.app.state.store.close()


def test_upgrade_copies_once_then_rechecks_before_first_request(upgrade, tmp_path):
    original = upgrade[PATH]
    with TestClient(main.app, headers={"X-Wx-Openid": "owner"}) as client:
        status = client.get("/health").json()["storage_sync"]
        assert status["backup_verified"] and status["restored"] and not status["handover_checked"]
        key, = set(upgrade) - {PATH}
        assert upgrade[key] == original and not status["pending"]
        assert client.get("/api/v1/preferences").status_code == 200
        assert client.get("/health").json()["storage_sync"]["handover_checked"]
        assert client.put("/api/v1/preferences", json={"default_servings": 5}).status_code == 200
    assert upgrade[PATH] != original and upgrade[key] == original
    again = db_sync._DatabaseSync(db_sync._sync.config)
    assert again.restore(tmp_path / "restart.db")
    assert len(upgrade) == 2 and upgrade[key] == original


@pytest.mark.parametrize("failure", ["unset", "missing", "invalid", "copy", "nonempty_disk"])
def test_upgrade_fails_closed_without_replacing_primary(upgrade, tmp_path, monkeypatch, failure):
    if failure == "unset":
        monkeypatch.setattr(db_sync, "_sync", db_sync._DatabaseSync(db_sync._Config(None, False, PATH, OPENAPI)))
    if failure == "missing":
        upgrade.clear()
    if failure == "invalid":
        upgrade[PATH] = b"bad"
    if failure == "copy":
        monkeypatch.setattr(db_sync, "_upload", lambda c, data: None)
    if failure == "nonempty_disk":
        snapshot_with_row(tmp_path / "working.db")
    original = dict(upgrade)
    with pytest.raises(db_sync._SyncError):
        with TestClient(main.app):
            pytest.fail("unsafe startup")
    db_sync.schedule_sync(tmp_path / "working.db")
    assert db_sync.flush_sync() and upgrade == original


def test_upgrade_blocks_stale_write_and_retry_after_timeout(upgrade, tmp_path, monkeypatch):
    with TestClient(main.app, headers={"X-Wx-Openid": "owner"}) as client:
        with monkeypatch.context() as patch:
            def offline(c):
                raise TimeoutError
            patch.setattr(db_sync, "_download", offline)
            assert client.put("/api/v1/preferences", json={"default_servings": 4}).status_code == 503
        upgrade[PATH] = b"updated by the previous version"
        assert client.put("/api/v1/preferences", json={"default_servings": 4}).status_code == 503
        assert client.get("/health").status_code == 503
        assert not db_sync.get_sync_status()["pending"]
    assert upgrade[PATH] == b"updated by the previous version"


def test_download_sends_no_cache_headers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: None) -> None:
    cloud = Cloud(monkeypatch, snapshot_with_row(tmp_path / "source.db"))
    db_path = tmp_path / "db.sqlite"

    assert db_sync.restore_if_needed(db_path) is True
    download_reqs = [req for req in cloud.requests if str(req.url) == DOWNLOAD_URL]
    assert len(download_reqs) == 1
    assert download_reqs[0].headers.get("cache-control") == "no-cache, no-store"
    assert download_reqs[0].headers.get("pragma") == "no-cache"


def test_stale_cdn_read_of_own_prior_generation_does_not_brick_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """Reproduces the prod 503 incident: two writes within CloudBase's 2-min CDN cache window."""
    monkeypatch.setenv("CLOUDRUN_SNAPSHOT_GUARD", "cdn-stale-test")
    monkeypatch.setattr(db_sync, "_DEBOUNCE_SECONDS", 0.0)
    monkeypatch.setattr(db_sync, "_RETRY_DELAYS", (60.0,))
    caplog.set_level(logging.WARNING)
    seed_db = tmp_path / "seed.db"
    with closing(sqlite3.connect(seed_db)) as db, db:
        db.execute("CREATE TABLE collab_rooms (value TEXT)")
        db.execute("INSERT INTO collab_rooms VALUES ('remote')")
    # Produce seed with db_sync._snapshot so gzip header/level matches worker output byte-for-byte.
    h0 = db_sync._snapshot(seed_db)
    db_path = tmp_path / "working.db"
    cfg = db_sync._Config(ENV, True, PATH, OPENAPI)
    sync = db_sync._DatabaseSync(cfg)

    cos_origin: dict[str, bytes] = {PATH: h0}
    cdn_cache: dict[str, bytes] = {}
    uploads: list[bytes] = []
    fail_next = [False]

    def mock_download(c: db_sync._Config):
        # Simulate CDN caching the first fetch of PATH across subsequent overwrites.
        if c.cloud_path == PATH and PATH in cdn_cache:
            raw = cdn_cache[PATH]
        else:
            raw = cos_origin.get(c.cloud_path)
            if c.cloud_path == PATH and raw is not None:
                cdn_cache[PATH] = raw
        if raw is None:
            return None
        return db_sync._RemoteDigest(db_sync._digest(raw)) if c.digest_only else raw

    def mock_upload(c: db_sync._Config, data):
        if c.cloud_path == PATH and fail_next[0]:
            fail_next[0] = False
            raise db_sync._SyncError("transient 503")
        raw = data if isinstance(data, bytes) else data.read()
        cos_origin[c.cloud_path] = raw
        if c.cloud_path == PATH:
            uploads.append(raw)

    monkeypatch.setattr(db_sync, "_download", mock_download)
    monkeypatch.setattr(db_sync, "_upload", mock_upload)

    assert sync.restore(db_path) is True
    assert sync.check_handover() is True

    # Write #1: uploads H1 while CDN edge stays pinned on H0.
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('write-1')")
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is True
    assert len(uploads) == 1 and sync.status()["restore_state"] == "restored"

    # Write #2 seconds later: CDN still returns H0, but sync recognizes stale own generation and uploads H2.
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('write-2')")
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is True
    assert len(uploads) == 2
    h2 = cos_origin[PATH]
    assert sync.status()["restore_state"] == "restored"
    assert sync.status()["sync_count"] == 2
    assert sync.status()["last_error"] is None
    assert "stale cached generation" in caplog.text

    # Re-scheduling unchanged local state while CDN/origin returns superseded H0 MUST upload H2
    # rather than skipping (guards against late-arriving timed-out upload overwriting origin with H0).
    cos_origin[PATH] = h0
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is True
    assert len(uploads) == 3
    assert db_sync._digest(cos_origin[PATH]) == db_sync._digest(h2)
    assert sync._last_remote_sha256 == db_sync._digest(h2)

    # Revert to exact H0 bytes + failed upload + retry reading stale H0 (Codex P1-2):
    # retry MUST actually upload H0 to COS rather than falsely treating cached H0 as unchanged!
    db_path.write_bytes(gzip.decompress(h0))
    assert db_sync._digest(db_sync._snapshot(db_path)) == db_sync._digest(h0)
    cdn_cache[PATH] = h0
    fail_next[0] = True
    sync.schedule(db_path)
    with sync._condition:
        assert sync._condition.wait_for(lambda: sync._last_error == "transient 503", timeout=3.0)
    assert cos_origin[PATH] == h2
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is True
    assert len(uploads) == 4
    assert db_sync._digest(cos_origin[PATH]) == db_sync._digest(h0)
    assert sync.status()["restore_state"] == "restored"

    # Genuine concurrent writer (unknown H_other) MUST STILL block and protect remote data!
    rogue = b"unknown concurrent writer snapshot"
    cos_origin[PATH] = rogue
    cdn_cache[PATH] = rogue
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('write-4')")
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is False
    assert sync.status()["restore_state"] == "blocked"
    assert sync.status()["last_error"] == "cloud snapshot changed before upload"
    assert cos_origin[PATH] == rogue


def test_stale_prior_hash_retry_window_expiry_and_resupersede(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(db_sync, "_DEBOUNCE_SECONDS", 0.0)
    monkeypatch.setattr(db_sync, "_RETRY_DELAYS", (60.0,))

    seed_db = tmp_path / "seed.db"
    with closing(sqlite3.connect(seed_db)) as db, db:
        db.execute("CREATE TABLE collab_rooms (value TEXT)")
        db.execute("INSERT INTO collab_rooms VALUES ('remote')")
    h0 = db_sync._snapshot(seed_db)
    db_path = tmp_path / "working.db"
    cfg = db_sync._Config(ENV, True, PATH, OPENAPI)
    sync = db_sync._DatabaseSync(cfg)

    remote_view = [h0]
    cos_origin = [h0]
    fail_next = [False]

    def mock_download(c: db_sync._Config):
        raw = remote_view[0]
        return db_sync._RemoteDigest(db_sync._digest(raw)) if c.digest_only else raw

    def mock_upload(c: db_sync._Config, data):
        raw = data if isinstance(data, bytes) else data.read()
        if fail_next[0]:
            fail_next[0] = False
            raise db_sync._SyncError("transient 503")
        cos_origin[0] = raw

    monkeypatch.setattr(db_sync, "_download", mock_download)
    monkeypatch.setattr(db_sync, "_upload", mock_upload)

    assert sync.restore(db_path) is True

    # 1. Upload #1 succeeds: H0 -> H1 (COS has H1, CDN view stays pinned on H0).
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('v1')")
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is True
    h1 = cos_origin[0]

    # 2. Upload #2 sees stale H0, fails transiently with 503; must NOT downgrade _last_remote_sha256 to H0.
    fail_next[0] = True
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('v2')")
    sync.schedule(db_path)
    with sync._condition:
        assert sync._condition.wait_for(lambda: sync._last_error == "transient 503", timeout=3.0)
    assert sync._last_remote_sha256 == db_sync._digest(h1)
    remote_view[0] = h1
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is True
    assert sync.status()["restore_state"] == "restored"
    assert sync.status()["sync_count"] == 2

    # 3. Re-superseding an earlier hash refreshes its timestamp (Codex P1-3):
    # age H0 close to expiry, revert upload H0 (times out after committing to COS),
    # then write C -> supersedes H0 again -> H0 must remain fresh within window.
    h0_digest = db_sync._digest(h0)
    with sync._condition:
        sync._prior_remote_hashes[h0_digest] = db_sync.time.monotonic() - (db_sync._STALE_CACHE_WINDOW_SECONDS - 5.0)
    db_path.write_bytes(gzip.decompress(h0))
    fail_next[0] = True
    sync.schedule(db_path)
    with sync._condition:
        assert sync._condition.wait_for(lambda: sync._last_error == "transient 503", timeout=3.0)
    # Simulate timed-out upload having actually committed H0 to COS, then new write C supersedes H0.
    cos_origin[0] = h0
    remote_view[0] = h0
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('v3')")
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is True
    with sync._condition:
        assert db_sync.time.monotonic() - sync._prior_remote_hashes[h0_digest] < 5.0

    # 4. Expired prior hash MUST block!
    with sync._condition:
        sync._prior_remote_hashes[h0_digest] = db_sync.time.monotonic() - (db_sync._STALE_CACHE_WINDOW_SECONDS + 10.0)
    remote_view[0] = h0
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('v4')")
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is False
    assert sync.status()["restore_state"] == "blocked"


def test_empty_confirmed_stale_404_then_retry_preserves_confirmed_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Codex P2-1: empty_confirmed seeing stale 404 + upload failure must not wipe _last_remote_sha256."""
    monkeypatch.setattr(db_sync, "_DEBOUNCE_SECONDS", 0.0)
    monkeypatch.setattr(db_sync, "_RETRY_DELAYS", (60.0,))
    db_path = tmp_path / "working.db"
    cfg = db_sync._Config(ENV, True, PATH, OPENAPI)
    sync = db_sync._DatabaseSync(cfg)

    remote_view: list[bytes | None] = [None]
    cos_origin: list[bytes | None] = [None]
    fail_next = [False]

    def mock_download(c: db_sync._Config):
        raw = remote_view[0]
        if raw is None:
            return None
        return db_sync._RemoteDigest(db_sync._digest(raw)) if c.digest_only else raw

    def mock_upload(c: db_sync._Config, data):
        if fail_next[0]:
            fail_next[0] = False
            raise db_sync._SyncError("transient 503")
        cos_origin[0] = data if isinstance(data, bytes) else data.read()

    monkeypatch.setattr(db_sync, "_download", mock_download)
    monkeypatch.setattr(db_sync, "_upload", mock_upload)

    assert sync.restore(db_path) is False
    assert sync.status()["restore_state"] == "empty_confirmed"

    # First upload succeeds: None -> A.
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE collab_rooms (value TEXT)")
        db.execute("INSERT INTO collab_rooms VALUES ('a')")
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is True
    h_a = cos_origin[0]
    assert h_a is not None

    # Second upload sees stale 404 (remote_view still None) and fails transiently.
    fail_next[0] = True
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('b')")
    sync.schedule(db_path)
    with sync._condition:
        assert sync._condition.wait_for(lambda: sync._last_error == "transient 503", timeout=3.0)
    assert sync._last_remote_sha256 == db_sync._digest(h_a)

    # Retry sees real COS A (404 cache expired): must succeed instead of blocking.
    remote_view[0] = h_a
    sync.schedule(db_path)
    assert sync.flush(timeout=3.0) is True
    assert sync.status()["restore_state"] == "empty_confirmed"
    assert sync.status()["sync_count"] == 2


def test_unconfirmed_attempt_survives_prolonged_outage_and_blocks_false_revert_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Codex Round-2 P1-1 & P1-2: unconfirmed attempts neither expire during retries nor allow false unchanged skips."""
    monkeypatch.setenv("CLOUDRUN_SNAPSHOT_GUARD", "round2-test")
    monkeypatch.setattr(db_sync, "_DEBOUNCE_SECONDS", 0.0)
    monkeypatch.setattr(db_sync, "_RETRY_DELAYS", (60.0,))

    seed_db = tmp_path / "seed.db"
    with closing(sqlite3.connect(seed_db)) as db, db:
        db.execute("CREATE TABLE collab_rooms (value TEXT)")
        db.execute("INSERT INTO collab_rooms VALUES ('a')")
    h_a = db_sync._snapshot(seed_db)

    # --- P1-1: A -> B confirmed, revert A commits then times out, C fails past 180s window, then recovers ---
    db1 = tmp_path / "p1_1.db"
    cfg = db_sync._Config(ENV, True, PATH, OPENAPI)
    sync1 = db_sync._DatabaseSync(cfg)
    origin1: dict[str, bytes] = {PATH: h_a}
    fail_mode1 = [None]  # None | "timeout_after_commit" | "fail_503"

    def dl1(c: db_sync._Config):
        raw = origin1.get(c.cloud_path)
        if raw is None:
            return None
        return db_sync._RemoteDigest(db_sync._digest(raw)) if c.digest_only else raw

    def ul1(c: db_sync._Config, data):
        raw = data if isinstance(data, bytes) else data.read()
        if c.cloud_path == PATH and fail_mode1[0] == "timeout_after_commit":
            origin1[PATH] = raw
            fail_mode1[0] = None
            raise db_sync._SyncError("timeout_after_commit")
        if c.cloud_path == PATH and fail_mode1[0] == "fail_503":
            raise db_sync._SyncError("outage_503")
        origin1[c.cloud_path] = raw

    monkeypatch.setattr(db_sync, "_download", dl1)
    monkeypatch.setattr(db_sync, "_upload", ul1)

    assert sync1.restore(db1) is True
    assert sync1.check_handover() is True
    with closing(sqlite3.connect(db1)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('b')")
    sync1.schedule(db1)
    assert sync1.flush(timeout=3.0) is True
    h_b_p1 = origin1[PATH]

    # Revert to exact A bytes; upload commits to COS origin but client times out.
    db1.write_bytes(gzip.decompress(h_a))
    fail_mode1[0] = "timeout_after_commit"
    sync1.schedule(db1)
    with sync1._condition:
        assert sync1._condition.wait_for(lambda: sync1._last_error == "timeout_after_commit", timeout=3.0)
    assert db_sync._digest(origin1[PATH]) == db_sync._digest(h_a)

    # New write C fails repeatedly while COS remains A, and prior_hashes[A] ages past _STALE_CACHE_WINDOW_SECONDS,
    # even after >512 distinct unconfirmed failed uploads (including a committed timed-out X).
    h_x = gzip.compress(b"synthetic-committed-x", compresslevel=1, mtime=0)
    with closing(sqlite3.connect(db1)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('c')")
    fail_mode1[0] = "fail_503"
    sync1.schedule(db1)
    with sync1._condition:
        assert sync1._condition.wait_for(lambda: sync1._last_error == "outage_503", timeout=3.0)
        sync1._unconfirmed_upload_hashes.add(db_sync._digest(h_x))
        for idx in range(600):
            sync1._unconfirmed_upload_hashes.add(f"synthetic-failed-{idx}".encode())
        # Age A in _prior_remote_hashes far past the 180s stale-CDN window.
        sync1._prior_remote_hashes[db_sync._digest(h_a)] = db_sync.time.monotonic() - (
            db_sync._STALE_CACHE_WINDOW_SECONDS + 100.0
        )

    # Storage recovers: retry sees real COS A -> MUST succeed (not block 503!) and persist C.
    fail_mode1[0] = None
    sync1.schedule(db1)
    assert sync1.flush(timeout=3.0) is True
    assert sync1.status()["restore_state"] == "restored"
    assert sync1.check_handover() is True
    assert not sync1._unconfirmed_upload_hashes
    restored_c = tmp_path / "verify_c.db"
    restored_c.write_bytes(gzip.decompress(origin1[PATH]))
    assert query(restored_c, "SELECT value FROM collab_rooms ORDER BY value") == [("a",), ("c",)]

    # Post-recovery (Codex Round-4 & Round-5 P1): superseded baseline B, observed remote A, AND
    # previously unconfirmed X MUST ALL survive within the 180s window (no capacity eviction).
    for stale_blob, label in ((h_b_p1, "d"), (h_a, "e"), (h_x, "f")):
        origin1[PATH] = stale_blob
        with closing(sqlite3.connect(db1)) as db, db:
            db.execute("INSERT INTO collab_rooms VALUES (?)", (label,))
        sync1.schedule(db1)
        assert sync1.flush(timeout=3.0) is True
        assert sync1.status()["restore_state"] == "restored"

    # Codex Round-6 P1: when an earlier prior hash X is observed while recovering from an unconfirmed failure,
    # its TTL refreshes on successful recovery (without stretching normal stale reads).
    hx_digest = db_sync._digest(h_x)
    with sync1._condition:
        sync1._prior_remote_hashes[hx_digest] = db_sync.time.monotonic() - (db_sync._STALE_CACHE_WINDOW_SECONDS - 5.0)
    origin1[PATH] = h_x
    fail_mode1[0] = "fail_503"
    with closing(sqlite3.connect(db1)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('g')")
    sync1.schedule(db1)
    with sync1._condition:
        assert sync1._condition.wait_for(lambda: sync1._last_error == "outage_503", timeout=3.0)
    fail_mode1[0] = None
    sync1.schedule(db1)
    assert sync1.flush(timeout=3.0) is True
    with sync1._condition:
        assert db_sync.time.monotonic() - sync1._prior_remote_hashes[hx_digest] < 5.0
        # Codex Round-6 P2: expired prior hashes are physically pruned even on an unchanged no-op sync.
        for key in list(sync1._prior_remote_hashes):
            sync1._prior_remote_hashes[key] = db_sync.time.monotonic() - (db_sync._STALE_CACHE_WINDOW_SECONDS + 10.0)
    sync1.schedule(db1)
    assert sync1.flush(timeout=3.0) is True
    with sync1._condition:
        assert not sync1._prior_remote_hashes

    # --- P1-2: A confirmed, B commits & times out, revert A fails 503 reading cached A, retry MUST upload A ---
    db2 = tmp_path / "p1_2.db"
    sync2 = db_sync._DatabaseSync(cfg)
    origin2: dict[str, bytes] = {PATH: h_a}
    cdn2: dict[str, bytes] = {PATH: h_a}
    fail_mode2 = [None]
    upload_count2 = [0]

    def dl2(c: db_sync._Config):
        raw = cdn2.get(c.cloud_path) if c.cloud_path == PATH else origin2.get(c.cloud_path)
        if raw is None:
            return None
        return db_sync._RemoteDigest(db_sync._digest(raw)) if c.digest_only else raw

    def ul2(c: db_sync._Config, data):
        raw = data if isinstance(data, bytes) else data.read()
        if c.cloud_path == PATH:
            upload_count2[0] += 1
            if fail_mode2[0] == "timeout_after_commit":
                origin2[PATH] = raw
                fail_mode2[0] = None
                raise db_sync._SyncError("timeout_after_commit")
            if fail_mode2[0] == "fail_503":
                fail_mode2[0] = None
                raise db_sync._SyncError("fail_503")
        origin2[c.cloud_path] = raw

    monkeypatch.setattr(db_sync, "_download", dl2)
    monkeypatch.setattr(db_sync, "_upload", ul2)

    assert sync2.restore(db2) is True
    assert sync2.check_handover() is True

    # Upload B commits to COS origin but times out (CDN stays pinned on A).
    with closing(sqlite3.connect(db2)) as db, db:
        db.execute("INSERT INTO collab_rooms VALUES ('b')")
    fail_mode2[0] = "timeout_after_commit"
    sync2.schedule(db2)
    with sync2._condition:
        assert sync2._condition.wait_for(lambda: sync2._last_error == "timeout_after_commit", timeout=3.0)
    h_b = origin2[PATH]
    assert db_sync._digest(h_b) != db_sync._digest(h_a)

    # Revert locally to exact A; upload fails with 503 while CDN returns A.
    db2.write_bytes(gzip.decompress(h_a))
    fail_mode2[0] = "fail_503"
    sync2.schedule(db2)
    with sync2._condition:
        assert sync2._condition.wait_for(lambda: sync2._last_error == "fail_503", timeout=3.0)
    assert db_sync._digest(origin2[PATH]) == db_sync._digest(h_b)

    # Retry while CDN STILL returns cached A: MUST actually upload A to COS (NOT falsely skip!).
    uploads_before_retry = upload_count2[0]
    sync2.schedule(db2)
    assert sync2.flush(timeout=3.0) is True
    assert upload_count2[0] == uploads_before_retry + 1
    assert db_sync._digest(origin2[PATH]) == db_sync._digest(h_a)
    assert sync2.status()["restore_state"] == "restored"
