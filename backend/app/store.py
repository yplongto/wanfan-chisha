from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from app.schemas import (
    CookingLog,
    CookingLogCreate,
    CookingLogSummary,
    FridgeCategory,
    FridgeItem,
    FridgeItemCreate,
    FridgeItemPatch,
    Recipe,
    UserPreferences,
)


def _default_db_path() -> str:
    return os.getenv(
        "DB_PATH",
        str(Path(__file__).resolve().parents[1] / "data" / "wanfan_chisha.db"),
    )


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def infer_fridge_defaults(name: str) -> tuple[FridgeCategory, str, int]:
    """根据食材名自动推断分区、默认单位与常规冷藏保鲜天数"""
    n = name.strip()
    if any(k in n for k in ("冻", "水饺", "汤圆", "火腿", "午餐肉", "培根", "腊肠")):
        return "熟食冷冻", "g", 30
    if any(k in n for k in ("鸡蛋", "鸭蛋", "鹌鹑蛋")):
        return "蛋奶豆品", "个", 15
    if any(k in n for k in ("牛奶", "酸奶", "奶酪")):
        return "蛋奶豆品", "盒", 7
    if any(k in n for k in ("豆腐", "豆干", "千张", "豆芽")):
        return "蛋奶豆品", "g", 3
    if any(k in n for k in ("鱼", "虾", "蟹", "蛤", "海鲜")):
        return "肉禽海鲜", "g", 2
    if any(k in n for k in ("猪", "五花", "牛", "羊", "鸡", "鸭", "排骨", "里脊", "肉")):
        return "肉禽海鲜", "g", 4
    if any(k in n for k in ("生菜", "青菜", "菠菜", "油麦菜", "菜心", "香菜", "小葱", "菌", "菇")):
        return "蔬果生鲜", "g", 3
    if any(k in n for k in ("番茄", "西红柿", "柠檬", "玉米")):
        return "蔬果生鲜", "颗", 7
    if any(k in n for k in ("土豆", "马铃薯", "胡萝卜", "洋葱", "莲藕", "山药", "包菜", "圆白菜")):
        return "蔬果生鲜", "g", 10
    return "蔬果生鲜", "g", 5


def _row_to_fridge_item(row: sqlite3.Row) -> FridgeItem:
    today = date.today()
    try:
        stored_date = date.fromisoformat(str(row["stored_at"])[:10])
    except ValueError:
        stored_date = today
    days_stored = max(0, (today - stored_date).days)
    shelf_life = int(row["shelf_life_days"])
    days_left = shelf_life - days_stored
    freshness = "urgent" if days_left <= 1 else ("soon" if days_left <= 3 else "fresh")
    return FridgeItem(
        id=int(row["id"]),
        name=str(row["name"]),
        category=row["category"],
        amount=round(float(row["amount"]), 1),
        unit=str(row["unit"]),
        stored_at=stored_date.isoformat(),
        shelf_life_days=shelf_life,
        days_stored=days_stored,
        days_left=days_left,
        freshness=freshness,  # type: ignore[arg-type]
    )


class Store:
    """Thread-safe SQLite persistence store (WAL mode) for wanfan-chisha V1.0."""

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
                CREATE TABLE IF NOT EXISTS fridge_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    openid TEXT NOT NULL,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    amount REAL NOT NULL,
                    unit TEXT NOT NULL,
                    stored_at TEXT NOT NULL,
                    shelf_life_days INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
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
                CREATE INDEX IF NOT EXISTS idx_fridge_openid
                    ON fridge_items(openid, stored_at ASC);
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ==================== My Fridge Inventory ====================

    def list_fridge_items(self, openid: str = "default") -> list[FridgeItem]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM fridge_items WHERE openid = ? AND amount > 0",
                (openid,),
            ).fetchall()
        items = [_row_to_fridge_item(r) for r in rows]
        # 按剩余保鲜天数升序排列：临期优先吃排最前
        items.sort(key=lambda x: (x.days_left, -x.days_stored, x.id))
        return items

    def upsert_fridge_item(self, openid: str, item_in: FridgeItemCreate) -> FridgeItem:
        clean_name = item_in.name.strip()
        def_cat, def_unit, def_life = infer_fridge_defaults(clean_name)
        cat = item_in.category or def_cat
        unit = (item_in.unit or def_unit).strip() or def_unit
        if unit == "份" and def_unit != "g":
            unit = def_unit
        stored_at = (item_in.stored_at or _today_str())[:10]
        shelf_life = item_in.shelf_life_days or def_life
        now = _utc_now_iso()

        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT id, amount FROM fridge_items WHERE openid = ? AND name = ? AND unit = ? AND stored_at = ?",
                (openid, clean_name, unit, stored_at),
            ).fetchone()
            if existing:
                new_amt = round(float(existing["amount"]) + item_in.amount, 1)
                self._conn.execute(
                    "UPDATE fridge_items SET amount = ?, updated_at = ? WHERE id = ?",
                    (new_amt, now, existing["id"]),
                )
                item_id = int(existing["id"])
            else:
                cur = self._conn.execute(
                    """
                    INSERT INTO fridge_items (openid, name, category, amount, unit, stored_at, shelf_life_days, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (openid, clean_name, cat, round(item_in.amount, 1), unit, stored_at, shelf_life, now),
                )
                item_id = int(cur.lastrowid or 0)
            row = self._conn.execute("SELECT * FROM fridge_items WHERE id = ?", (item_id,)).fetchone()
        return _row_to_fridge_item(row)

    def patch_fridge_item(self, openid: str, item_id: int, patch: FridgeItemPatch) -> FridgeItem | None:
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT * FROM fridge_items WHERE id = ? AND openid = ?",
                (item_id, openid),
            ).fetchone()
            if not row:
                return None
            if patch.amount is not None and patch.amount <= 0:
                self._conn.execute("DELETE FROM fridge_items WHERE id = ?", (item_id,))
                return None
            new_amt = round(patch.amount, 1) if patch.amount is not None else float(row["amount"])
            new_stored = patch.stored_at[:10] if patch.stored_at else str(row["stored_at"])
            self._conn.execute(
                "UPDATE fridge_items SET amount = ?, stored_at = ?, updated_at = ? WHERE id = ?",
                (new_amt, new_stored, _utc_now_iso(), item_id),
            )
            updated = self._conn.execute("SELECT * FROM fridge_items WHERE id = ?", (item_id,)).fetchone()
        return _row_to_fridge_item(updated) if updated else None

    def delete_fridge_item(self, openid: str, item_id: int) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "DELETE FROM fridge_items WHERE id = ? AND openid = ?",
                (item_id, openid),
            )
            return (cur.rowcount or 0) > 0

    def consume_fridge_ingredients(self, openid: str, usages: list[tuple[str, float, str]]) -> None:
        """做完打卡后按临期优先顺序自动扣减冰箱对应食材库存"""
        synonyms = {"西红柿": "番茄", "马铃薯": "土豆", "圆白菜": "包菜"}
        items = self.list_fridge_items(openid)
        if not items:
            return
        with self._lock, self._conn:
            for ing_name, used_amt, used_unit in usages:
                norm = synonyms.get(ing_name, ing_name)
                rem = used_amt
                for f in items:
                    if rem <= 0:
                        break
                    fn = synonyms.get(f.name, f.name)
                    if fn in norm or norm in fn:
                        same_unit = (f.unit == used_unit) or ({f.unit, used_unit} <= {"个", "颗"})
                        if same_unit:
                            deduct = min(f.amount, rem)
                            left = round(f.amount - deduct, 1)
                            f.amount = left
                            rem = round(rem - deduct, 1)
                            if left <= 0:
                                self._conn.execute("DELETE FROM fridge_items WHERE id = ?", (f.id,))
                            else:
                                self._conn.execute("UPDATE fridge_items SET amount = ? WHERE id = ?", (left, f.id))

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
        safe_data = {k: v for k, v in config_data.items() if k != "api_key" and v is not None}
        self.set_setting("llm_config", json.dumps(safe_data, ensure_ascii=False))
