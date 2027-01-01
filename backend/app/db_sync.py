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
import zlib
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO

import httpx


_LOG = logging.getLogger(__name__)
_DEBOUNCE_SECONDS = 2.0
_MAX_DEBOUNCE_LAG_SECONDS = 10.0
_IO_TIMEOUT = 10.0
# One shutdown budget shared by HTTP cleanup, pending usage writes and the final backup.
SHUTDOWN_TIMEOUT = 8.0
_RECOVERY_SECONDS = 60.0
_STALE_CACHE_WINDOW_SECONDS = 180.0
_RETRY_DELAYS = (2.0, 15.0, 15.0)
_SQLITE_HEADER = b"SQLite format 3\x00"


@dataclass(frozen=True)
class _Config:
    env_id: str | None
    enabled: bool
    cloud_path: str
    openapi_base: str
    digest_only: bool = False
    stream_snapshot: bool = False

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


@dataclass(frozen=True)
class _RemoteDigest:
    value: bytes


def _digest(snapshot: bytes | BinaryIO | _RemoteDigest) -> bytes:
    if isinstance(snapshot, _RemoteDigest):
        return snapshot.value
    if isinstance(snapshot, bytes):
        return hashlib.sha256(snapshot).digest()
    snapshot.seek(0)
    digest = hashlib.file_digest(snapshot, "sha256").digest()
    snapshot.seek(0)
    return digest


def _sqlite_digest(snapshot: bytes | BinaryIO) -> bytes:
    source = io.BytesIO(snapshot) if isinstance(snapshot, bytes) else snapshot
    source.seek(0)
    try:
        with gzip.GzipFile(fileobj=source) as raw:
            return hashlib.file_digest(raw, "sha256").digest()
    finally:
        source.seek(0)


def _scrub_and_compact_db(temp_path: Path, compact_path: Path, deadline: float) -> Path:
    snapshot_path = temp_path
    with closing(sqlite3.connect(temp_path)) as dest:
        dest.execute("PRAGMA synchronous = OFF")
        dest.execute("PRAGMA journal_mode = MEMORY")
        # Ephemeral Agent vision photos/chunks must never be baked into COS snapshots.
        dest.execute("PRAGMA secure_delete = ON")
        tables = {row[0] for row in dest.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "collab_media_temp" in tables:
            dest.execute("DELETE FROM collab_media_temp")
        if "collab_media_chunks" in tables:
            cols = {row[1] for row in dest.execute("PRAGMA table_info(collab_media_chunks)")}
            if "ephemeral" in cols and "remove_bg" in cols:
                # Never bake pending cutout or unset-remove_bg (-1) original chunks into COS snapshots.
                dest.execute("DELETE FROM collab_media_chunks WHERE ephemeral = 1 OR remove_bg != 0")
            elif "ephemeral" in cols:
                dest.execute("DELETE FROM collab_media_chunks WHERE ephemeral = 1")
            elif "remove_bg" in cols:
                dest.execute("DELETE FROM collab_media_chunks WHERE remove_bg != 0")
        if "collab_media_uploads" in tables:
            cols = {row[1] for row in dest.execute("PRAGMA table_info(collab_media_uploads)")}
            if "ephemeral" in cols:
                dest.execute("DELETE FROM collab_media_uploads WHERE ephemeral = 1")
        dest.commit()
        if tables.intersection({"collab_media_temp", "collab_media_chunks", "collab_media_uploads"}):
            # secure_delete cannot scrub chunks removed before backup, even
            # inside still-used pages. Rebuild only the disposable copy.
            dest.set_progress_handler(lambda: time.monotonic() >= deadline, 10_000)
            dest.execute("VACUUM INTO ?", (str(compact_path),))
            snapshot_path = compact_path
    return snapshot_path


def _legacy_sqlite_digests(config: _Config, remote: bytes | _RemoteDigest, expected: bytes) -> set[bytes]:
    # Fetch a file-backed copy only for an unknown compressed generation. Check
    # its identity again so a concurrent remote change cannot grant write access.
    source = _download(replace(config, stream_snapshot=True)) if isinstance(remote, _RemoteDigest) else remote
    if source is None or isinstance(source, _RemoteDigest):
        return set()
    try:
        if _digest(source) != expected:
            return set()
        raw_digest = _sqlite_digest(source)
        digests = {raw_digest}
        # Older releases uploaded uncompacted snapshots (with freelist pages).
        # Compare a scrubbed + compacted copy against the new compacted baseline
        # without ever mutating the local database.
        try:
            with tempfile.TemporaryDirectory() as folder:
                raw_path = Path(folder) / "remote.sqlite"
                stream_src = io.BytesIO(source) if isinstance(source, bytes) else source
                stream_src.seek(0)
                valid_header = False
                with gzip.GzipFile(fileobj=stream_src) as gz, raw_path.open("wb") as out:
                    header = gz.read(len(_SQLITE_HEADER))
                    if header == _SQLITE_HEADER:
                        valid_header = True
                        out.write(header)
                        shutil.copyfileobj(gz, out, length=65536)
                stream_src.seek(0)
                if valid_header:
                    # Only compare compacted copies for genuine, non-trailing-garbage SQLite snapshots
                    # that actually contain the tables scrubbed/compacted by _scrub_and_compact_db.
                    compactable = False
                    with closing(_read_only(raw_path, immutable=True)) as check_db:
                        page_size = int(check_db.execute("PRAGMA page_size").fetchone()[0] or 0)
                        page_count = int(check_db.execute("PRAGMA page_count").fetchone()[0] or 0)
                        exact_size = page_size > 0 and page_count > 0 and raw_path.stat().st_size == page_size * page_count
                        if exact_size and check_db.execute("PRAGMA quick_check").fetchone() == ("ok",):
                            tables = {row[0] for row in check_db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                            compactable = bool(tables.intersection({"collab_media_temp", "collab_media_chunks", "collab_media_uploads"}))
                    if compactable:
                        with closing(_snapshot(raw_path, stream=True)) as compacted:
                            digests.add(_sqlite_digest(compacted))
        except (OSError, sqlite3.Error, _SyncError):
            pass
        return digests
    except (gzip.BadGzipFile, EOFError, zlib.error):
        return set()
    finally:
        if not isinstance(source, bytes):
            source.close()


def _legacy_sqlite_digest(config: _Config, remote: bytes | _RemoteDigest, expected: bytes) -> bytes | None:
    digests = _legacy_sqlite_digests(config, remote, expected)
    return next(iter(digests)) if digests else None


def _download(config: _Config) -> bytes | BinaryIO | _RemoteDigest | None:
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
        request = httpx.Request(
            "GET",
            url,
            headers={"Cache-Control": "no-cache, no-store", "Pragma": "no-cache"},
            extensions={"timeout": httpx.Timeout(_IO_TIMEOUT).as_dict()},
        )
        with closing(transport.handle_request(request)) as response:
            if response.status_code == 404:
                return None
            if response.status_code != 200:
                raise _SyncError(f"snapshot download returned HTTP {response.status_code}")
            if config.stream_snapshot:
                snapshot = tempfile.TemporaryFile(suffix=".db.gz")
                try:
                    for chunk in response.iter_bytes():
                        snapshot.write(chunk)
                    snapshot.seek(0)
                    return snapshot
                except BaseException:
                    snapshot.close()
                    raise
            if not config.digest_only:
                return response.read()
            digest = hashlib.sha256()
            for chunk in response.iter_bytes():
                digest.update(chunk)
            return _RemoteDigest(digest.digest())


def _upload(config: _Config, compressed: bytes | BinaryIO) -> None:
    # Take ownership of the temporary file. Upgrade copies can also supply downloaded bytes.
    source = io.BytesIO(compressed) if isinstance(compressed, bytes) else compressed
    with closing(source), httpx.HTTPTransport() as transport:
        metadata = _openapi(transport, config, "uploadfile", path=config.cloud_path)
        url = _metadata_field(metadata, "url")
        fields = {
            "key": config.cloud_path,
            "Signature": _metadata_field(metadata, "authorization"),
            "x-cos-security-token": _metadata_field(metadata, "token"),
            "x-cos-meta-fileid": _metadata_field(metadata, "cos_file_id"),
        }
        response = _request(transport, "POST", url, data=fields, files={
            "file": (Path(config.cloud_path).name, source, "application/gzip"),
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


def _restore_snapshot(db_path: Path, compressed: bytes | BinaryIO) -> bool:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with _temporary_db(db_path) as temp_path:
        raw = io.BytesIO(compressed) if isinstance(compressed, bytes) else compressed
        raw.seek(0)
        with gzip.GzipFile(fileobj=raw) as source, temp_path.open("wb") as dest:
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


def _snapshot(db_path: Path, *, stream: bool = False) -> bytes | BinaryIO:
    """The worker transfers file ownership to _upload. Legacy direct callers receive bytes."""
    deadline = time.monotonic() + _IO_TIMEOUT

    def check_deadline(status: int, remaining: int, total: int) -> None:
        if status != sqlite3.SQLITE_DONE and time.monotonic() >= deadline:
            raise _SyncError("SQLite backup timed out")

    with _temporary_db(db_path) as temp_path, _temporary_db(db_path) as compact_path:
        with closing(_read_only(db_path)) as source, closing(sqlite3.connect(temp_path)) as dest:
            # Throwaway backup copy: disable temp-file fsyncs without affecting the live database.
            dest.execute("PRAGMA synchronous = OFF")
            dest.execute("PRAGMA journal_mode = MEMORY")
            source.backup(dest, pages=256, progress=check_deadline, sleep=0.05)
        snapshot_path = _scrub_and_compact_db(temp_path, compact_path, deadline)
        compressed = tempfile.TemporaryFile(suffix=".db.gz", dir=db_path.parent)
        try:
            with snapshot_path.open("rb") as src_file, gzip.GzipFile(fileobj=compressed, mode="wb", compresslevel=1, mtime=0) as gz:
                shutil.copyfileobj(src_file, gz, length=65536)
            compressed.seek(0)
            return compressed if stream else compressed.read()
        except BaseException:
            compressed.close()
            raise
        finally:
            if not stream:
                compressed.close()


@contextmanager
def _download_snapshot(config: _Config) -> Iterator[bytes | BinaryIO | None]:
    """Keep startup and recovery snapshots on disk, including when both are needed."""
    snapshot = _download(replace(config, stream_snapshot=True, digest_only=False))
    if isinstance(snapshot, _RemoteDigest):
        raise _SyncError("snapshot content unavailable")
    try:
        yield snapshot
    finally:
        if snapshot is not None and not isinstance(snapshot, bytes) and not snapshot.closed:
            snapshot.close()


def _preserve_before_upgrade(config: _Config, release: str, snapshot: bytes | BinaryIO) -> bytes:
    # A new object in the same private storage area. Never write to the
    # working snapshot during startup or replace an earlier recovery copy.
    key = hashlib.sha256(f"{config.cloud_path}:{release}".encode()).hexdigest()
    copy = replace(config, cloud_path=f"collab-state/backups/{key}.db.gz")
    if copy.cloud_path == config.cloud_path:
        raise _SyncError("invalid recovery path")
    # _digest rewinds the file. _upload takes ownership and closes it.
    expected = _digest(snapshot)
    with _download_snapshot(copy) as previous:
        if previous is None:
            _upload(copy, snapshot)
            verified = _download(replace(copy, digest_only=True, stream_snapshot=False))
            if verified is None or _digest(verified) != expected:
                raise _SyncError("snapshot copy verification failed")
        elif _digest(previous) != expected:
            # A restart may follow legitimate writes. Validate the original copy separately.
            with tempfile.TemporaryDirectory() as folder:
                db_path = Path(folder) / "verify.db"
                if not _restore_snapshot(db_path, previous) or not _has_local_data(db_path):
                    raise _SyncError("existing recovery copy is empty")
    return expected


def _baseline_scope(config: _Config, path: Path) -> bytes:
    # A sidecar from another target or a replaced local database is not authority to write.
    stat = path.stat()
    identity = (config.env_id, config.openapi_base, config.cloud_path, stat.st_dev, stat.st_ino,
                getattr(stat, "st_birthtime_ns", None))
    return hashlib.sha256(repr(identity).encode()).digest()


def _read_baseline(config: _Config, path: Path) -> bytes | None:
    try:
        with path.with_name(path.name + ".sync-sha256").open("rb") as source:
            record = source.read(65)
        if len(record) == 64 and record[:32] == _baseline_scope(config, path):
            return record[32:]
    except FileNotFoundError:
        pass
    except OSError as error:
        _LOG.warning("SQLite snapshot baseline unavailable (%s)", type(error).__name__)
    return None


def _write_baseline(config: _Config, path: Path, digest: bytes) -> None:
    try:
        target = path.with_name(path.name + ".sync-sha256")
        with _temporary_db(path) as tmp:
            with tmp.open("wb") as dest:
                dest.write(_baseline_scope(config, path) + digest)
                dest.flush()
                os.fsync(dest.fileno())
            os.replace(tmp, target)
    except OSError as error:
        # The upload succeeded. Keep its in-memory generation for subsequent writes.
        _LOG.warning("SQLite snapshot baseline not persisted (%s)", type(error).__name__)


class _DatabaseSync:
    def __init__(self, config: _Config) -> None:
        self.config = config
        self._condition = threading.Condition()
        self._upgrade = os.getenv("CLOUDRUN_SNAPSHOT_GUARD", "").strip()
        self._first_request_lock = threading.Lock()
        self._restored_hash: bytes | None = None
        self._last_remote_sha256: bytes | None = None
        self._startup_local_sha256: bytes | None = None
        self._startup_sqlite_sha256: bytes | None = None
        self._last_local_sha256: bytes | None = None
        self._loaded_baseline = False
        self._unconfirmed_upload_hashes: set[bytes] = set()
        self._prior_remote_hashes: dict[bytes, float] = {}
        self._copy_verified = False
        self._pending_path: Path | None = None
        self._first_pending_at: float | None = None
        self._pending_since: str | None = None
        self._recovering = False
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

    def _prune_prior_remote_hashes(self, now: float) -> None:
        cutoff = now - _STALE_CACHE_WINDOW_SECONDS
        expired = [key for key, ts in self._prior_remote_hashes.items() if ts < cutoff]
        for key in expired:
            del self._prior_remote_hashes[key]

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
                with _download_snapshot(self.config) as compressed:
                    if not compressed or not _restore_snapshot(path, compressed) or not _has_local_data(path):
                        raise _SyncError("required nonempty snapshot missing")
                    self._restored_hash = _preserve_before_upgrade(self.config, self._upgrade, compressed)
                self._copy_verified = True
                self._last_remote_sha256 = self._restored_hash
                state = "restored"
            elif _has_local_data(path):
                state = "local_data"
                self._last_remote_sha256 = _read_baseline(self.config, path)
                self._loaded_baseline = self._last_remote_sha256 is not None
                if not self._loaded_baseline:
                    # No network on local startup. Capture the pre-migration snapshot
                    # so a first write before the worker runs cannot hide equality.
                    with closing(_snapshot(path, stream=True)) as initial:
                        self._startup_local_sha256 = _digest(initial)
                        self._startup_sqlite_sha256 = _sqlite_digest(initial)
            else:
                with _download_snapshot(self.config) as compressed:
                    if compressed is None:
                        state = "empty_confirmed"
                    else:
                        state = "restored" if _restore_snapshot(path, compressed) else "local_data"
                        if state == "restored":
                            self._last_remote_sha256 = _digest(compressed)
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
                current = _download(replace(self.config, digest_only=True))
            except Exception as error:
                self._record_error("handover", error)
                return False
            with self._condition:
                if not current or _digest(current) != self._restored_hash:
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
            if self._pending_since is None:
                self._pending_since = datetime.now(timezone.utc).isoformat()
            self._pending_path = path
            self._retry_count = 0
            self._recovering = False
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
                expected_hash = self._last_remote_sha256
                unconfirmed_hashes = set(self._unconfirmed_upload_hashes)
                restore_state = self._restore_state
                startup_local_sha256 = self._startup_local_sha256
                startup_sqlite_sha256 = self._startup_sqlite_sha256
                last_local_sha256 = self._last_local_sha256
                loaded_baseline = self._loaded_baseline
                prior_hashes = dict(self._prior_remote_hashes)
                self._recovering = False

            try:
                blob = _snapshot(db_path, stream=True)
                try:
                    blob_hash = _digest(blob)
                    remote = _download(replace(self.config, digest_only=True))
                    remote_hash = _digest(remote) if remote is not None else None
                    # A timed-out PUT may have committed. Only our last confirmed generation,
                    # an unconfirmed upload attempt from this process, or a recently superseded
                    # generation served by a stale CDN edge can authorize overwriting an object.
                    stale_prior = False
                    if remote_hash is not None:
                        is_expected = expected_hash is not None and remote_hash == expected_hash
                        is_unconfirmed = remote_hash in unconfirmed_hashes
                        prior_ts = prior_hashes.get(remote_hash)
                        stale_prior = (
                            expected_hash is not None
                            and not is_expected
                            and not is_unconfirmed
                            and prior_ts is not None
                            and (time.monotonic() - prior_ts) <= _STALE_CACHE_WINDOW_SECONDS
                        )
                        same_local = restore_state == "local_data" and remote_hash in (blob_hash, startup_local_sha256)
                        if unconfirmed_hashes or stale_prior:
                            # Never skip uploading while an earlier attempt is unconfirmed or while
                            # remote returned a superseded generation (stale CDN edge or late commit).
                            unchanged = False
                        else:
                            unchanged = remote_hash == blob_hash or (is_expected and blob_hash == last_local_sha256)
                        conflict = not (is_expected or is_unconfirmed or stale_prior or same_local)
                        if conflict and expected_hash is None and startup_sqlite_sha256 is not None:
                            # Older gzip headers include mtime, and older snapshots may retain freelist pages.
                            # Compare both raw and scrubbed-compacted SQLite bytes against startup/current copies.
                            legacy_hashes = _legacy_sqlite_digests(self.config, remote, remote_hash)
                            if legacy_hashes:
                                unchanged = (not unconfirmed_hashes) and _sqlite_digest(blob) in legacy_hashes
                                conflict = not unchanged and startup_sqlite_sha256 not in legacy_hashes
                                if not conflict and not unchanged:
                                    _write_baseline(self.config, db_path, remote_hash)
                    else:
                        unchanged = False
                        conflict = expected_hash is not None and (
                            self._upgrade or restore_state == "restored" or loaded_baseline
                        )
                    if conflict:
                        with self._condition:
                            self._restore_state = "blocked"
                            self._last_error = "cloud snapshot changed before upload"
                            self._pending_path = db_path
                            self._due_at = None
                            self._running = False
                            self._condition.notify_all()
                        _LOG.warning("SQLite snapshot upload aborted: remote generation changed")
                        return
                    if stale_prior:
                        _LOG.warning("SQLite snapshot check observed stale cached generation; proceeding with upload")
                    if unchanged:
                        confirmed_hash = remote_hash
                    else:
                        with self._condition:
                            if expected_hash is None and remote_hash is not None and not is_unconfirmed:
                                self._last_remote_sha256 = remote_hash
                            self._unconfirmed_upload_hashes.add(blob_hash)
                        upload, blob = blob, None
                        _upload(self.config, upload)
                        del upload
                        confirmed_hash = blob_hash
                    _write_baseline(self.config, db_path, confirmed_hash)
                finally:
                    if blob is not None and not isinstance(blob, bytes):
                        blob.close()
            except Exception as error:
                with self._condition:
                    # A write during the upload already queued a fresh snapshot with its own retries.
                    if self._pending_path is None:
                        self._pending_path = db_path
                        if self._retry_count < len(_RETRY_DELAYS):
                            self._due_at = time.monotonic() + _RETRY_DELAYS[self._retry_count]
                            self._retry_count += 1
                        else:
                            self._recovering = True
                            self._due_at = time.monotonic() + _RECOVERY_SECONDS
                    self._record_error("upload", error)
                    self._condition.notify_all()
            else:
                with self._condition:
                    now = time.monotonic()
                    self._prune_prior_remote_hashes(now)
                    if confirmed_hash is not None:
                        self._prior_remote_hashes.pop(confirmed_hash, None)
                        for attempt_hash in self._unconfirmed_upload_hashes:
                            if attempt_hash != confirmed_hash:
                                self._prior_remote_hashes[attempt_hash] = now
                        if (not stale_prior or unconfirmed_hashes) and remote_hash is not None and remote_hash != confirmed_hash:
                            self._prior_remote_hashes[remote_hash] = now
                        if expected_hash is not None and confirmed_hash != expected_hash:
                            self._prior_remote_hashes[expected_hash] = now
                    self._unconfirmed_upload_hashes.clear()
                    self._sync_count += 1
                    self._last_remote_sha256 = confirmed_hash
                    self._last_local_sha256 = blob_hash
                    self._startup_local_sha256 = None
                    self._startup_sqlite_sha256 = None
                    if self._pending_path is None:
                        self._pending_since = None
                    self._last_sync_at = datetime.now(timezone.utc).isoformat()
                    self._last_error = None

    def flush(self, timeout: float = SHUTDOWN_TIMEOUT) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._condition:
            while True:
                if self._recovering:
                    return False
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
                **({"pending_since": self._pending_since} if self.config.enabled else {}),
                "last_sync_at": self._last_sync_at,
                "last_error": self._last_error,
            }


_sync = _DatabaseSync(_Config.from_env())


def restore_if_needed(db_path: str | Path) -> bool:
    return _sync.restore(db_path)


def schedule_sync(db_path: str | Path) -> None:
    _sync.schedule(db_path)


def flush_sync(timeout: float = SHUTDOWN_TIMEOUT) -> bool:
    return _sync.flush(timeout)


def guarded_upgrade() -> bool:
    return bool(_sync._upgrade)


def needs_handover() -> bool:
    return guarded_upgrade() and (_sync._restored_hash is not None or _sync._restore_state != "restored")


def check_handover() -> bool:
    return _sync.check_handover()


def get_sync_status() -> dict[str, bool | int | str | None]:
    return _sync.status()
