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
    assert media_commits == [(1, 0), (1, 1), (1, 0), (2, 0)]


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
