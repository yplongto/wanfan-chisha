from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.schemas import (
    CookingLog,
    CookingLogCreate,
    CookingLogSummary,
    Recipe,
    UserPreferences,
)


def _default_db_path() -> str:
    return os.getenv(
        "DB_PATH",
        str(Path(__file__).resolve().parents[1] / "data" / "jiren_shiguang.db"),
    )


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    """Thread-safe SQLite persistence store (WAL mode) for jiren-shiguang V1.0."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = str(db_path) if db_path is not None else _default_db_path()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_preferences (
                    openid TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS custom_recipes (
                    id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cooking_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    openid TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS llm_cache (
                    cache_key TEXT PRIMARY KEY,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS kv_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cooking_logs_openid
                    ON cooking_logs(openid, id DESC);
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ==================== User Preferences ====================

    def get_preferences(self, openid: str = "default") -> UserPreferences:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM user_preferences WHERE openid = ?",
                (openid,),
            ).fetchone()
        if not row:
            return UserPreferences()
        return UserPreferences.model_validate_json(row["payload"])

    def has_preferences(self, openid: str = "default") -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM user_preferences WHERE openid = ?",
                (openid,),
            ).fetchone()
        return row is not None

    def save_preferences(self, openid: str, prefs: UserPreferences) -> UserPreferences:
        payload = prefs.model_dump_json()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO user_preferences (openid, payload)
                VALUES (?, ?)
                ON CONFLICT(openid) DO UPDATE SET payload = excluded.payload
                """,
                (openid, payload),
            )
        return prefs

    # ==================== Custom / Private Recipes ====================

    def list_custom_recipes(self) -> list[Recipe]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM custom_recipes ORDER BY created_at DESC"
            ).fetchall()
        return [Recipe.model_validate_json(r["payload"]) for r in rows]

    def save_custom_recipe(self, recipe: Recipe) -> Recipe:
        now = _utc_now_iso()
        payload = recipe.model_dump_json()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO custom_recipes (id, payload, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET payload = excluded.payload
                """,
                (recipe.id, payload, now),
            )
        return recipe

    # ==================== Cooking Logs & Summary ====================

    def add_cooking_log(self, openid: str, log_in: CookingLogCreate) -> CookingLog:
        now = _utc_now_iso()
        payload = log_in.model_dump_json()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO cooking_logs (openid, payload, created_at) VALUES (?, ?, ?)",
                (openid, payload, now),
            )
            log_id = int(cur.lastrowid or 0)
        return CookingLog(id=log_id, created_at=now, **log_in.model_dump())

    def list_cooking_logs(self, openid: str = "default", limit: int = 50) -> list[CookingLog]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, payload, created_at FROM cooking_logs WHERE openid = ? ORDER BY id DESC LIMIT ?",
                (openid, limit),
            ).fetchall()
        logs: list[CookingLog] = []
        for r in rows:
            data = json.loads(r["payload"])
            logs.append(CookingLog(id=r["id"], created_at=r["created_at"], **data))
        return logs

    def get_cooking_summary(self, openid: str = "default") -> CookingLogSummary:
        logs = self.list_cooking_logs(openid=openid, limit=200)
        total_meals = len(logs)
        total_spent = round(sum(item.total_cost for item in logs), 2)
        saved = round(
            sum(
                max(item.total_cost * 2.1, item.servings * 28.0) - item.total_cost
                for item in logs
            ),
            2,
        )
        avg_cal = (
            round(sum(item.total_calories for item in logs) / total_meals)
            if total_meals > 0
            else 0
        )
        return CookingLogSummary(
            total_meals=total_meals,
            total_spent=total_spent,
            estimated_takeout_saved=saved,
            avg_calories_per_meal=avg_cal,
            logs=logs,
        )

    def get_recent_cooked_recipe_ids(self, openid: str = "default", limit: int = 5) -> set[str]:
        logs = self.list_cooking_logs(openid=openid, limit=limit)
        return {rid for log in logs for rid in log.recipe_ids}

    def count_all_cooking_logs(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM cooking_logs").fetchone()
        return int(row["cnt"]) if row else 0

    # ==================== LLM Response Cache ====================

    def get_llm_cache(self, cache_key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT response_json FROM llm_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if not row:
            return None
        return json.loads(row["response_json"])

    def set_llm_cache(self, cache_key: str, response_data: dict[str, Any]) -> None:
        now = _utc_now_iso()
        payload = json.dumps(response_data, ensure_ascii=False)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO llm_cache (cache_key, response_json, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    response_json = excluded.response_json,
                    created_at = excluded.created_at
                """,
                (cache_key, payload, now),
            )

    # ==================== Runtime KV Settings ====================

    def get_setting(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM kv_settings WHERE key = ?",
                (key,),
            ).fetchone()
        return str(row["value"]) if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO kv_settings (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def get_llm_overrides(self) -> dict[str, Any]:
        raw = self.get_setting("llm_config")
        return json.loads(raw) if raw else {}

    def save_llm_overrides(self, config_data: dict[str, Any]) -> None:
        # Persist non-secret provider routing config across restarts
        safe_data = {k: v for k, v in config_data.items() if k != "api_key" and v is not None}
        self.set_setting("llm_config", json.dumps(safe_data, ensure_ascii=False))
