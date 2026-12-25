"""SQLite snapshots for a single Cloud Run database backed by CloudBase storage."""

from __future__ import annotations

import gzip
import hashlib
import io
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx


_LOG = logging.getLogger(__name__)
_DEBOUNCE_SECONDS = 1.5
_MAX_DEBOUNCE_LAG_SECONDS = 10.0
_IO_TIMEOUT = 10.0
_RETRY_DELAYS = (2.0, 15.0, 15.0)
_SQLITE_HEADER = b"SQLite format 3\x00"


@dataclass(frozen=True)
class _Config:
    env_id: str | None
    enabled: bool
    cloud_path: str
    openapi_base: str

    @classmethod
    def from_env(cls) -> _Config:
        env_id = os.getenv("CLOUDRUN_STORAGE_ENV") or os.getenv("CBR_ENV_ID") or os.getenv("TCB_ENV")
        enabled = bool(env_id) and os.getenv("CLOUDRUN_DB_SYNC", "").strip().lower() not in {"0", "false", "off", "no"}
        return cls(
            env_id,
            enabled,
            os.getenv("CLOUDRUN_DB_SYNC_PATH", "collab-state/wanfan_chisha.db.gz"),
            os.getenv("CLOUDRUN_OPENAPI_BASE", "http://api.weixin.qq.com").rstrip("/"),
        )


class _SyncError(Exception):
    """An error with a fixed message safe to publish to logs and health checks."""


def _error_message(error: Exception) -> str:
    return str(error) if isinstance(error, _SyncError) else type(error).__name__


def _request(transport: httpx.BaseTransport, method: str, url: str, **kwargs: Any) -> httpx.Response:
    # Client logs full URLs at INFO. Send through the transport to keep signed COS URLs out of logs.
    request = httpx.Request(method, url, extensions={"timeout": httpx.Timeout(_IO_TIMEOUT).as_dict()}, **kwargs)
    with closing(transport.handle_request(request)) as response:
        response.read()
        return response


def _openapi(transport: httpx.BaseTransport, config: _Config, endpoint: str, **fields: Any) -> dict[str, Any]:
    response = _request(transport, "POST", f"{config.openapi_base}/tcb/{endpoint}", json={"env": config.env_id, **fields})
    if response.status_code != 200:
        raise _SyncError(f"{endpoint} returned HTTP {response.status_code}")
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("errcode", 0) != 0:
        raise _SyncError(f"{endpoint} rejected the request")
    return payload


def _metadata_field(metadata: dict[str, Any], field: str) -> str:
    value = metadata.get(field)
    if not isinstance(value, str) or not value:
        raise _SyncError("uploadfile response is incomplete")
    return value


def _download(config: _Config) -> bytes | None:
    with httpx.HTTPTransport() as transport:
        metadata = _openapi(transport, config, "uploadfile", path=config.cloud_path)
        file_id = _metadata_field(metadata, "file_id")
        payload = _openapi(transport, config, "batchdownloadfile", file_list=[{"fileid": file_id, "max_age": 300}])
        files = payload.get("file_list")
        if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict):
            raise _SyncError("batchdownloadfile response is incomplete")
        entry = files[0]
        status = entry.get("status")
        errmsg = entry.get("errmsg")
        if type(status) is not int or (errmsg is not None and not isinstance(errmsg, str)):
            raise _SyncError("batchdownloadfile response is incomplete")
        message = (errmsg or "").strip().rstrip(".。").casefold()
        if status != 0:
            if message in {
                "file not found", "file not exist", "file not exists", "file does not exist", "storage file not exist",
                "storage_file_nonexist", "nosuchkey", "the specified key does not exist", "文件不存在",
            }:
                return None
            raise _SyncError("batchdownloadfile rejected the file")
        if message not in {"", "ok", "success"}:
            raise _SyncError("batchdownloadfile rejected the file")
        url = entry.get("download_url")
        if url is None or url == "":
            return None
        if not isinstance(url, str):
            raise _SyncError("batchdownloadfile response is incomplete")
        response = _request(transport, "GET", url)
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise _SyncError(f"snapshot download returned HTTP {response.status_code}")
        return response.content


def _upload(config: _Config, compressed: bytes) -> None:
    with httpx.HTTPTransport() as transport:
        metadata = _openapi(transport, config, "uploadfile", path=config.cloud_path)
        url = _metadata_field(metadata, "url")
        fields = {
            "key": config.cloud_path,
            "Signature": _metadata_field(metadata, "authorization"),
            "x-cos-security-token": _metadata_field(metadata, "token"),
            "x-cos-meta-fileid": _metadata_field(metadata, "cos_file_id"),
        }
        response = _request(transport, "POST", url, data=fields, files={
            "file": (Path(config.cloud_path).name, compressed, "application/gzip"),
        })
        if response.status_code not in (200, 204):
            raise _SyncError(f"snapshot upload returned HTTP {response.status_code}")


def _read_only(db_path: Path, *, immutable: bool = False) -> sqlite3.Connection:
    uri = f"{db_path.absolute().as_uri()}?mode=ro"
    if immutable:
        uri += "&immutable=1"
    return sqlite3.connect(uri, uri=True, timeout=_IO_TIMEOUT)


def _has_local_data(db_path: Path) -> bool:
    try:
        if db_path.stat().st_size == 0:
            return False
    except FileNotFoundError:
        return False
    with closing(_read_only(db_path)) as db:
        tables = db.execute("""
            SELECT name FROM sqlite_schema
            WHERE type = 'table' AND substr(name, 1, 7) <> 'sqlite_'
              AND name NOT IN (
                  'cache_versions', 'llm_cache', 'location_weather_cache',
                  'openai_response_cache', 'openai_usage_ledger', 'agent_applied_actions',
                  'collab_media_temp'
              )
        """)
        for (table,) in tables:
            quoted = table.replace('"', '""')
            if db.execute(f'SELECT 1 FROM "{quoted}" LIMIT 1').fetchone() is not None:
                return True
    return False


@contextmanager
def _temporary_db(db_path: Path) -> Iterator[Path]:
    fd, name = tempfile.mkstemp(prefix=f".{db_path.name}.", suffix=".sqlite", dir=db_path.parent)
    os.close(fd)
    temp_path = Path(name)
    try:
        yield temp_path
    finally:
        temp_path.unlink(missing_ok=True)


def _restore_snapshot(db_path: Path, compressed: bytes) -> bool:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with _temporary_db(db_path) as temp_path:
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as source, temp_path.open("wb") as dest:
            header = source.read(len(_SQLITE_HEADER))
            if header != _SQLITE_HEADER:
                raise _SyncError("snapshot has an invalid SQLite header")
            dest.write(header)
            shutil.copyfileobj(source, dest)
        with closing(_read_only(temp_path, immutable=True)) as db:
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise _SyncError("snapshot failed SQLite quick_check")
        # A local write could have committed while the snapshot was downloading.
        if _has_local_data(db_path):
            return False
        for suffix in ("-shm", "-wal"):
            db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)
        os.replace(temp_path, db_path)
    return True


def _snapshot(db_path: Path) -> bytes:
    deadline = time.monotonic() + _IO_TIMEOUT

    def check_deadline(status: int, remaining: int, total: int) -> None:
        if status != sqlite3.SQLITE_DONE and time.monotonic() >= deadline:
            raise _SyncError("SQLite backup timed out")

    with _temporary_db(db_path) as temp_path:
        with closing(_read_only(db_path)) as source, closing(sqlite3.connect(temp_path)) as dest:
            source.backup(dest, pages=256, progress=check_deadline, sleep=0.05)
            # Ephemeral Agent vision photos/chunks must never be baked into COS snapshots.
            dest.execute("PRAGMA secure_delete = ON")
            tables = {row[0] for row in dest.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "collab_media_temp" in tables:
                dest.execute("DELETE FROM collab_media_temp")
            if "collab_media_chunks" in tables:
                cols = {row[1] for row in dest.execute("PRAGMA table_info(collab_media_chunks)")}
                if "ephemeral" in cols:
                    dest.execute("DELETE FROM collab_media_chunks WHERE ephemeral = 1")
            if "collab_media_uploads" in tables:
                cols = {row[1] for row in dest.execute("PRAGMA table_info(collab_media_uploads)")}
                if "ephemeral" in cols:
                    dest.execute("DELETE FROM collab_media_uploads WHERE ephemeral = 1")
            dest.commit()
        buf = io.BytesIO()
        with temp_path.open("rb") as src_file, gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=1) as gz:
            shutil.copyfileobj(src_file, gz, length=65536)
        return buf.getvalue()


def _preserve_before_upgrade(config: _Config, release: str, snapshot: bytes) -> None:
    # A new object in the same private storage area. Never write to the
    # working snapshot during startup or replace an earlier recovery copy.
    key = hashlib.sha256(f"{config.cloud_path}:{release}".encode()).hexdigest()
    copy = replace(config, cloud_path=f"collab-state/backups/{key}.db.gz")
    if copy.cloud_path == config.cloud_path:
        raise _SyncError("invalid recovery path")
    previous = _download(copy)
    if previous is None:
        _upload(copy, snapshot)
        if _download(copy) != snapshot:
            raise _SyncError("snapshot copy verification failed")
    elif previous != snapshot:
        # The service can restart after legitimate writes. Validate the
        # original recovery copy separately and continue with the latest.
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "verify.db"
            if not _restore_snapshot(db_path, previous) or not _has_local_data(db_path):
                raise _SyncError("existing recovery copy is empty")


class _DatabaseSync:
    def __init__(self, config: _Config) -> None:
        self.config = config
        self._condition = threading.Condition()
        self._upgrade = os.getenv("CLOUDRUN_SNAPSHOT_GUARD", "").strip()
        self._first_request_lock = threading.Lock()
        self._restored_hash: bytes | None = None
        self._expected_remote_hash: bytes | None = None
        self._last_attempted_upload_hash: bytes | None = None
        self._copy_verified = False
        self._pending_path: Path | None = None
        self._first_pending_at: float | None = None
        self._due_at: float | None = None
        self._retry_count = 0
        self._running = False
        self._restore_path: Path | None = None
        self._restore_state = "pending"
        self._sync_count = 0
        self._last_sync_at: str | None = None
        self._last_error: str | None = None

    def _record_error(self, operation: str, error: Exception) -> None:
        message = _error_message(error)
        with self._condition:
            self._last_error = message
        _LOG.warning("SQLite snapshot %s failed (%s)", operation, message)

    def restore(self, db_path: str | Path) -> bool:
        if not self.config.enabled:
            if self._upgrade:
                raise _SyncError("upgrade requires cloud snapshot storage")
            return False
        path = Path(db_path).absolute()
        with self._condition:
            # Classify the startup database once. Writes made after a failed restore cannot authorize an upload.
            if self._restore_path is not None:
                if self._upgrade and (not self._copy_verified or path != self._restore_path):
                    raise _SyncError("upgrade could not restore a verified snapshot")
                return False
            self._restore_path = path
        try:
            if self._upgrade:
                # This option is only for replacing a running, single-writer
                # service with ephemeral disk. Never initialize an empty DB.
                if _has_local_data(path):
                    raise _SyncError("unexpected database on upgrade disk")
                compressed = _download(self.config)
                if not compressed or not _restore_snapshot(path, compressed) or not _has_local_data(path):
                    raise _SyncError("required nonempty snapshot missing")
                _preserve_before_upgrade(self.config, self._upgrade, compressed)
                self._copy_verified = True
                self._restored_hash = hashlib.sha256(compressed).digest()
                self._expected_remote_hash = self._restored_hash
                state = "restored"
            elif _has_local_data(path):
                state = "local_data"
            else:
                compressed = _download(self.config)
                if compressed is None:
                    state = "empty_confirmed"
                else:
                    state = "restored" if _restore_snapshot(path, compressed) else "local_data"
        except Exception as error:
            with self._condition:
                self._restore_state = "blocked"
                self._record_error("restore", error)
            if self._upgrade:
                raise _SyncError("upgrade snapshot verification failed") from None
            return False
        with self._condition:
            self._restore_state = state
            self._last_error = None
        return state == "restored"

    def check_handover(self) -> bool:
        # New instances may be staged without traffic while the old service
        # is still accepting writes. Refuse a stale handover before any use.
        if not self._upgrade:
            return True
        with self._first_request_lock:
            if not self._copy_verified or self._restore_state != "restored":
                return False
            if self._restored_hash is None:
                return True
            try:
                current = _download(self.config)
            except Exception as error:
                self._record_error("handover", error)
                return False
            with self._condition:
                if not current or hashlib.sha256(current).digest() != self._restored_hash:
                    self._restore_state = "blocked"
                    self._last_error = "cloud snapshot changed during handover"
                    return False
                self._restored_hash = None
                self._last_error = None
            return True

    def _start_worker(self) -> None:
        if self._running:
            return
        try:
            threading.Thread(target=self._run, name="cloudrun-db-sync", daemon=True).start()
            self._running = True
        except RuntimeError as error:
            self._record_error("worker startup", error)

    def schedule(self, db_path: str | Path) -> None:
        if not self.config.enabled:
            return
        path = Path(db_path).absolute()
        with self._condition:
            if path != self._restore_path or self._restore_state not in {"local_data", "restored", "empty_confirmed"}:
                return
            now = time.monotonic()
            if self._first_pending_at is None:
                self._first_pending_at = now
            self._pending_path = path
            self._retry_count = 0
            self._due_at = min(now + _DEBOUNCE_SECONDS, self._first_pending_at + _MAX_DEBOUNCE_LAG_SECONDS)
            self._start_worker()
            self._condition.notify_all()

    def _run(self) -> None:
        while True:
            with self._condition:
                while self._pending_path is not None and self._due_at is not None:
                    delay = self._due_at - time.monotonic()
                    if delay <= 0:
                        break
                    self._condition.wait(delay)
                db_path = self._pending_path
                if db_path is None or self._due_at is None:
                    self._running = False
                    self._condition.notify_all()
                    return
                self._pending_path = None
                self._first_pending_at = None
                expected_hash = self._expected_remote_hash if (self._upgrade and self._sync_count == 0) else None
                last_attempted_hash = self._last_attempted_upload_hash

            try:
                blob = _snapshot(db_path)
                blob_hash = hashlib.sha256(blob).digest()
                if expected_hash is not None:
                    remote = _download(self.config)
                    remote_hash = hashlib.sha256(remote).digest() if remote else None
                    del remote
                    allowed_hashes = {h for h in (expected_hash, last_attempted_hash) if h is not None}
                    if remote_hash is None or remote_hash not in allowed_hashes:
                        with self._condition:
                            self._restore_state = "blocked"
                            self._last_error = "cloud snapshot changed before first upload"
                            # Retain _pending_path (with _due_at=None) so flush() returns False
                            # and callers/health checks see unsynced blocked state.
                            self._pending_path = db_path
                            self._due_at = None
                            self._running = False
                            self._condition.notify_all()
                        _LOG.warning("SQLite snapshot upload aborted: cloud snapshot changed before first upload")
                        return
                with self._condition:
                    self._last_attempted_upload_hash = blob_hash
                _upload(self.config, blob)
            except Exception as error:
                with self._condition:
                    # A write during the upload already queued a fresh snapshot with its own retries.
                    if self._pending_path is None:
                        self._pending_path = db_path
                        if self._retry_count < len(_RETRY_DELAYS):
                            self._due_at = time.monotonic() + _RETRY_DELAYS[self._retry_count]
                            self._retry_count += 1
                        else:
                            self._due_at = None
                    self._record_error("upload", error)
                    self._condition.notify_all()
            else:
                with self._condition:
                    self._sync_count += 1
                    self._expected_remote_hash = None
                    self._last_attempted_upload_hash = None
                    self._last_sync_at = datetime.now(timezone.utc).isoformat()
                    self._last_error = None

    def flush(self, timeout: float = 12.0) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._condition:
            while True:
                if self._pending_path is not None and self._due_at is not None:
                    if self._retry_count == 0 and self._due_at > 0:
                        self._due_at = 0.0
                        self._condition.notify_all()
                    self._start_worker()
                if not self._running:
                    return self._pending_path is None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)

    def status(self) -> dict[str, bool | int | str | None]:
        with self._condition:
            return {
                "enabled": self.config.enabled,
                "env_configured": bool(self.config.env_id),
                "cloud_path": self.config.cloud_path,
                "restored": self._restore_state == "restored",
                "restore_state": self._restore_state,
                **({"backup_verified": self._copy_verified,
                    "handover_checked": self._copy_verified and self._restored_hash is None} if self._upgrade else {}),
                "sync_count": self._sync_count,
                "pending": self._running or self._pending_path is not None,
                "last_sync_at": self._last_sync_at,
                "last_error": self._last_error,
            }


_sync = _DatabaseSync(_Config.from_env())


def restore_if_needed(db_path: str | Path) -> bool:
    return _sync.restore(db_path)


def schedule_sync(db_path: str | Path) -> None:
    _sync.schedule(db_path)


def flush_sync(timeout: float = 12.0) -> bool:
    return _sync.flush(timeout)


def guarded_upgrade() -> bool:
    return bool(_sync._upgrade)


def needs_handover() -> bool:
    return guarded_upgrade() and (_sync._restored_hash is not None or _sync._restore_state != "restored")


def check_handover() -> bool:
    return _sync.check_handover()


def get_sync_status() -> dict[str, bool | int | str | None]:
    return _sync.status()
