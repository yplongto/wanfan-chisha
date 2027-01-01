from __future__ import annotations

import json
import math
import os
import secrets
import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import lru_cache, wraps
from pathlib import Path
from typing import Any, NamedTuple
from unicodedata import normalize
from uuid import uuid4

from pydantic import ValidationError

from app.db_sync import schedule_sync
from app.pricing import _stock_measure, convert_amount, ingredient_key
from app.schemas import (
    CookingLog,
    CookingLogCreate,
    CookingLogSummary,
    FridgeCategory,
    FridgeDeductionItem,
    FridgeItem,
    FridgeItemCreate,
    FridgeItemPatch,
    MAX_CALIBRATION_PACK_PRICE,
    MAX_CALIBRATION_PACK_SIZE,
    MAX_COOKING_LOG_COST,
    MIN_CALIBRATION_PACK_VALUE,
    MarketBenchmarkItem,
    MenuActivity,
    MenuCreateRequest,
    MenuDishAddRequest,
    MenuDishSwapRequest,
    MenuDishVoteRequest,
    MenuJoinRequest,
    MenuMember,
    MenuSummary,
    MenuUpdateRequest,
    PriceObservation,
    PriceObservationCreate,
    PricePlatformId,
    Recipe,
    SavedBasketCreate,
    SavedBasketItem,
    SavingsBadge,
    SourceType,
    UserPreferences,
)


class MenuError(Exception):
    """A collaborative menu operation could not be completed."""


class MenuNotFoundError(MenuError):
    pass


class MenuPermissionError(MenuError):
    pass


class MenuValidationError(MenuError):
    pass


class FridgeItemValidationError(MenuError):
    pass


class MenuConflictError(MenuError):
    pass


class CustomRecipePermissionError(PermissionError):
    pass


@dataclass
class MenuSnapshot:
    summary: MenuSummary
    members: list[MenuMember]
    dishes: list[dict[str, Any]]
    activities: list[MenuActivity]


class CacheVersions(NamedTuple):
    recipe_version: int
    price_version: int
    fridge_version: int
    menu_scope_version: int
    preferences_version: int
    public_recipe_version: int
    private_recipe_version: int


_MENU_INVITE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_RECIPE_CATALOG_SCOPE: ContextVar[tuple[str, str | None] | None] = ContextVar("recipe_catalog_scope", default=None)
# Equivalent package prices can span the full size range and the kg/g or l/ml conversion factor.
_MAX_COMPARABLE_PACK_PRICE = MAX_CALIBRATION_PACK_PRICE * MAX_CALIBRATION_PACK_SIZE * 1000 / MIN_CALIBRATION_PACK_VALUE


def _menu_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _require_menu_recipe(recipes: dict[str, Recipe], recipe_id: str) -> Recipe:
    recipe = recipes.get(recipe_id)
    if recipe is None:
        raise MenuValidationError(f"菜谱不存在：{recipe_id}")
    return recipe


def _require_fridge_expectations(row: sqlite3.Row, change: FridgeItemPatch | FridgeDeductionItem) -> None:
    if change.expected_amount is not None and not math.isfinite(change.expected_amount):
        raise FridgeItemValidationError("预期库存数量必须为有限数值")
    if (
        (change.expected_version is not None and row["version"] != change.expected_version)
        or (change.expected_unit is not None and row["unit"] != change.expected_unit)
        or (change.expected_amount is not None and abs(row["amount"] - change.expected_amount) > 1e-6)
    ):
        raise MenuConflictError("库存已被其他成员更新，请刷新核对后再扣减")


def _default_db_path() -> str:
    return os.getenv(
        "DB_PATH",
        str(Path(__file__).resolve().parents[1] / "data" / "wanfan_chisha.db"),
    )


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


_STRICT_FRIDGE_SYNONYMS = {
    "西红柿": "番茄", "马铃薯": "土豆", "圆白菜": "包菜", "卷心菜": "包菜", "芝士": "奶酪",
}


def strict_fridge_key(name: str) -> str:
    """Only interchangeable names qualify for destructive edits and verified matches."""
    key = "".join(normalize("NFKC", name).split()).casefold()
    return _STRICT_FRIDGE_SYNONYMS.get(key, key)


# Broader aliases are useful for recipe suggestions and estimates.
_FRIDGE_SYNONYMS = {
    **_STRICT_FRIDGE_SYNONYMS,
    "小葱": "葱", "香葱": "葱", "生姜": "姜", "大蒜": "蒜", "大蒜子": "蒜",
    "土鸡蛋": "鸡蛋", "鲜鸡蛋": "鸡蛋", "绿彩椒": "青椒", "青尖椒": "青椒",
    "带皮五花肉": "五花肉", "去皮五花肉": "五花肉", "猪五花肉": "五花肉",
}


MAX_FOOD_NAME_LENGTH = 128
MAX_EXCLUSIONS = 48


def _food_lru_cache(maxsize: int):
    """Bypass process-wide retention for large user input without truncating matches."""
    def decorate(func):
        cached = lru_cache(maxsize=maxsize)(func)

        @wraps(func)
        def bounded(*args, **kwargs):
            for value in (args if not kwargs else (*args, *kwargs.values())):
                if isinstance(value, tuple):
                    if len(value) > MAX_EXCLUSIONS or any(len(term) > MAX_FOOD_NAME_LENGTH for term in value):
                        return func(*args, **kwargs)
                elif isinstance(value, str) and len(value) > MAX_FOOD_NAME_LENGTH:
                    return func(*args, **kwargs)
            return cached(*args, **kwargs)

        bounded.cache_info = cached.cache_info
        bounded.cache_clear = cached.cache_clear
        bounded.cache_parameters = cached.cache_parameters
        return bounded
    return decorate


@_food_lru_cache(maxsize=2048)
def _fridge_name_key(name: str) -> str:
    key = "".join(normalize("NFKC", name).split()).casefold()
    return _FRIDGE_SYNONYMS.get(key, key)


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


def _row_to_fridge_item(row: sqlite3.Row, *, today: date | None = None) -> FridgeItem:
    today = today or date.today()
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
        amount=float(row["amount"]),
        unit=str(row["unit"]),
        stored_at=stored_date.isoformat(),
        shelf_life_days=shelf_life,
        days_stored=days_stored,
        days_left=days_left,
        freshness=freshness,  # type: ignore[arg-type]
        menu_id=row["menu_id"],
        added_by_openid=row["added_by_openid"],
        added_by_name=row["added_by_name"],
        version=row["version"],
    )


def _comparable_pack_prices(obs: PriceObservationCreate, previous: sqlite3.Row | None) -> tuple[float | None, float, float]:
    if previous is None or not MIN_CALIBRATION_PACK_VALUE <= previous["pack_price"] <= MAX_CALIBRATION_PACK_PRICE:
        return None, obs.pack_price, obs.pack_price
    previous_size = previous["pack_size"]
    if not MIN_CALIBRATION_PACK_VALUE <= previous_size <= MAX_CALIBRATION_PACK_SIZE:
        return None, obs.pack_price, obs.pack_price
    comparable_size = convert_amount(previous_size, previous["pack_unit"], obs.pack_unit)
    if comparable_size is None:
        return None, obs.pack_price, obs.pack_price

    ratio = obs.pack_size / comparable_size
    previous_price = previous["pack_price"] * ratio
    anchors = [previous_price, obs.pack_price]
    # Older rows retain the most recent package size only. Earlier prices cannot be converted reliably.
    if previous["pack_history_normalized"]:
        for field in ("min_pack_price", "max_pack_price"):
            anchor = previous[field]
            if anchor is not None and 0 < anchor <= _MAX_COMPARABLE_PACK_PRICE:
                anchors.append(anchor * ratio)
    return previous_price, min(anchors), max(anchors)


def _row_to_price_observation(row: sqlite3.Row) -> PriceObservation:
    observation = PriceObservation.model_validate(dict(row))
    pack_price = observation.pack_price
    comparable = bool(row["pack_history_normalized"])
    lower, upper = (0, _MAX_COMPARABLE_PACK_PRICE) if comparable else (MIN_CALIBRATION_PACK_VALUE, MAX_CALIBRATION_PACK_PRICE)
    for field in ("prev_pack_price", "min_pack_price", "max_pack_price"):
        value = getattr(observation, field)
        if value is not None and (value == 0 or not lower <= value <= upper):
            setattr(observation, field, None)
    prev_price, min_price = observation.prev_pack_price, observation.min_pack_price
    delta = round(pack_price - prev_price, 2) if comparable and prev_price is not None else None
    is_low = comparable and prev_price is not None and min_price is not None and observation.sample_count >= 2 and pack_price <= min(min_price, prev_price)
    if delta is None:
        label = "已校准实价"
    elif delta:
        amount = f"{abs(delta):.2f}".rstrip("0").rstrip(".")
        if delta < 0:
            label = f"历史低价 · 降¥{amount}" if is_low else f"较上次降¥{amount}"
        else:
            label = f"较上次涨¥{amount}"
    else:
        label = "历史低价" if is_low else "价格平稳"
    return observation.model_copy(update={"price_delta": delta, "is_historical_low": is_low, "price_trend_label": label})


class Store:
    """Thread-safe SQLite persistence store (WAL mode) for wanfan-chisha V1.0."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = str(db_path) if db_path is not None else _default_db_path()
        self.cache_identity = object()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        try:
            self._init_schema()
        except Exception:
            self.close()
            raise

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            for pragma in ("temp_store=MEMORY", "cache_size=-8000", "mmap_size=4194304"):
                try:
                    self._conn.execute(f"PRAGMA {pragma};").fetchall()
                except sqlite3.DatabaseError:
                    continue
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
                    updated_at TEXT NOT NULL,
                    menu_id TEXT DEFAULT NULL REFERENCES collab_menus(id) ON DELETE CASCADE,
                    added_by_openid TEXT NOT NULL DEFAULT '',
                    added_by_name TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS custom_recipes (
                    id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    owner_openid TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS cooking_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    openid TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cooking_log_idempotency (
                    openid TEXT NOT NULL,
                    client_request_id TEXT NOT NULL,
                    log_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (openid, client_request_id)
                );
                CREATE TABLE IF NOT EXISTS user_favorites (
                    openid TEXT NOT NULL,
                    recipe_id TEXT NOT NULL,
                    is_signature INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (openid, recipe_id)
                );
                CREATE INDEX IF NOT EXISTS idx_user_favorites_openid
                    ON user_favorites(openid, is_signature DESC, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_user_favorites_recipe_id ON user_favorites(recipe_id);
                CREATE TABLE IF NOT EXISTS saved_baskets (
                    id TEXT PRIMARY KEY,
                    openid TEXT NOT NULL,
                    name TEXT NOT NULL,
                    servings INTEGER NOT NULL,
                    recipe_ids_json TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_saved_baskets_openid
                    ON saved_baskets(openid, created_at DESC);
                CREATE TABLE IF NOT EXISTS llm_cache (
                    cache_key TEXT PRIMARY KEY,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    openid TEXT
                );
                CREATE TABLE IF NOT EXISTS kv_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS synced_recipes (
                    id TEXT PRIMARY KEY,
                    catalog_category TEXT NOT NULL,
                    source_repo TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    synced_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS market_price_snapshots (
                    commodity_code TEXT PRIMARY KEY,
                    commodity_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    latest_price REAL NOT NULL,
                    unit TEXT NOT NULL,
                    change_pct REAL NOT NULL,
                    price_multiplier REAL NOT NULL,
                    source TEXT NOT NULL,
                    observed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS location_weather_cache (
                    loc_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    openid TEXT
                );
                CREATE TABLE IF NOT EXISTS price_observations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    openid TEXT NOT NULL,
                    ingredient_key TEXT NOT NULL,
                    ingredient_id TEXT,
                    ingredient_name TEXT NOT NULL,
                    platform_id TEXT NOT NULL,
                    pack_size REAL NOT NULL,
                    pack_unit TEXT NOT NULL,
                    pack_price REAL NOT NULL,
                    unit_price REAL NOT NULL,
                    source TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    prev_pack_price REAL,
                    min_pack_price REAL,
                    max_pack_price REAL,
                    pack_history_normalized INTEGER NOT NULL DEFAULT 0,
                    sample_count INTEGER NOT NULL DEFAULT 1,
                    UNIQUE (openid, ingredient_key, platform_id)
                );
                CREATE INDEX IF NOT EXISTS idx_cooking_logs_openid
                    ON cooking_logs(openid, id DESC);
                CREATE INDEX IF NOT EXISTS idx_fridge_openid
                    ON fridge_items(openid, stored_at ASC);
                CREATE INDEX IF NOT EXISTS idx_price_obs_openid
                    ON price_observations(openid, observed_at DESC, id DESC);
                CREATE TABLE IF NOT EXISTS collab_menus (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    owner_openid TEXT NOT NULL,
                    is_default INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
                    servings INTEGER NOT NULL CHECK (servings BETWEEN 1 AND 8),
                    note TEXT NOT NULL DEFAULT '',
                    invite_code TEXT NOT NULL UNIQUE,
                    version INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS collab_menu_members (
                    menu_id TEXT NOT NULL REFERENCES collab_menus(id) ON DELETE CASCADE,
                    openid TEXT NOT NULL,
                    nickname TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('owner', 'editor')),
                    joined_at TEXT NOT NULL,
                    PRIMARY KEY (menu_id, openid)
                );
                CREATE TABLE IF NOT EXISTS collab_menu_dishes (
                    menu_id TEXT NOT NULL REFERENCES collab_menus(id) ON DELETE CASCADE,
                    recipe_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    added_by_openid TEXT NOT NULL,
                    added_by_name TEXT NOT NULL,
                    votes_json TEXT NOT NULL DEFAULT '[]',
                    dish_note TEXT NOT NULL DEFAULT '',
                    added_at TEXT NOT NULL,
                    PRIMARY KEY (menu_id, recipe_id)
                );
                CREATE TABLE IF NOT EXISTS collab_menu_activities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    menu_id TEXT NOT NULL REFERENCES collab_menus(id) ON DELETE CASCADE,
                    actor_openid TEXT NOT NULL,
                    actor_name TEXT NOT NULL,
                    action TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_collab_default_menu_owner
                    ON collab_menus(owner_openid) WHERE is_default = 1;
                CREATE INDEX IF NOT EXISTS idx_collab_menu_members_openid
                    ON collab_menu_members(openid, menu_id);
                CREATE INDEX IF NOT EXISTS idx_collab_menu_activities_menu
                    ON collab_menu_activities(menu_id, id DESC);
                """
            )
        with self._menu_transaction(sync=False):
            columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(custom_recipes)")}
            if "owner_openid" not in columns:
                self._conn.execute("ALTER TABLE custom_recipes ADD COLUMN owner_openid TEXT NOT NULL DEFAULT ''")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_custom_recipes_owner ON custom_recipes(owner_openid)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_cooking_logs_created ON cooking_logs(openid, created_at)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_collab_menu_dishes_menu_pos ON collab_menu_dishes(menu_id, position)")
            self._conn.execute("DROP INDEX IF EXISTS idx_collab_menu_dishes_position")
            columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(fridge_items)")}
            if "menu_id" not in columns:
                self._conn.execute("ALTER TABLE fridge_items ADD COLUMN menu_id TEXT DEFAULT NULL REFERENCES collab_menus(id) ON DELETE CASCADE")
            if "added_by_openid" not in columns:
                self._conn.execute("ALTER TABLE fridge_items ADD COLUMN added_by_openid TEXT NOT NULL DEFAULT ''")
            if "added_by_name" not in columns:
                self._conn.execute("ALTER TABLE fridge_items ADD COLUMN added_by_name TEXT NOT NULL DEFAULT ''")
            if "version" not in columns:
                self._conn.execute("ALTER TABLE fridge_items ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_fridge_menu_id ON fridge_items(menu_id, stored_at ASC)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_fridge_openid_menu ON fridge_items(openid, menu_id, stored_at)")
            for table in ("llm_cache", "location_weather_cache"):
                columns = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
                if "openid" not in columns:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN openid TEXT")
                    # Legacy cached prompts and precise locations cannot be attributed to an account.
                    self._conn.execute(f"DELETE FROM {table}")
                self._conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_openid ON {table}(openid)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_cache_created ON llm_cache(created_at)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_location_weather_cache_updated ON location_weather_cache(updated_at)")
            columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(price_observations)")}
            for column, definition in (
                ("prev_pack_price", "REAL"), ("min_pack_price", "REAL"), ("max_pack_price", "REAL"),
                ("pack_history_normalized", "INTEGER NOT NULL DEFAULT 0"),
                ("sample_count", "INTEGER NOT NULL DEFAULT 1"),
            ):
                if column not in columns:
                    self._conn.execute(f"ALTER TABLE price_observations ADD COLUMN {column} {definition}")
            self._init_cache_versions()

    def _init_cache_versions(self) -> None:
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS cache_versions (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                recipe_version INTEGER NOT NULL DEFAULT 1,
                price_version INTEGER NOT NULL DEFAULT 1,
                fridge_version INTEGER NOT NULL DEFAULT 1,
                menu_scope_version INTEGER NOT NULL DEFAULT 1,
                preferences_version INTEGER NOT NULL DEFAULT 1
            )
        """)
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(cache_versions)")}
        for column in ("public_recipe_version", "private_recipe_version"):
            if column not in columns:
                self._conn.execute(f"ALTER TABLE cache_versions ADD COLUMN {column} INTEGER NOT NULL DEFAULT 1")
        self._conn.execute("INSERT OR IGNORE INTO cache_versions (id) VALUES (1)")
        # SQLite rolls these increments back with their writes and exposes them to every connection on commit.
        tables = (
            ("custom_recipes", "recipe_version", "UPDATE"),
            ("synced_recipes", "recipe_version", "UPDATE"),
            ("synced_recipes", "public_recipe_version", "UPDATE"),
            ("custom_recipes", "private_recipe_version", "UPDATE"),
            ("price_observations", "price_version", "UPDATE"),
            ("market_price_snapshots", "price_version", "UPDATE"),
            ("fridge_items", "fridge_version", "UPDATE"),
            ("user_preferences", "preferences_version", "UPDATE"),
            ("collab_menus", "menu_scope_version", "UPDATE OF id, owner_openid, is_default"),
            ("collab_menu_members", "menu_scope_version", "UPDATE OF menu_id, openid"),
            ("collab_menu_dishes", "menu_scope_version", "UPDATE OF menu_id, recipe_id"),
        )
        for table, version, update_event in tables:
            for event in ("INSERT", update_event, "DELETE"):
                action = event.split()[0].lower()
                suffix = f"_{version}" if version in {"public_recipe_version", "private_recipe_version"} else ""
                self._conn.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS cache_version_{table}_{action}{suffix}
                    AFTER {event} ON {table} BEGIN
                        UPDATE cache_versions SET {version} = {version} + 1 WHERE id = 1;
                    END
                """)

    def _cache_versions(self) -> CacheVersions:
        with self._lock:
            row = self._conn.execute("""
                SELECT recipe_version, price_version, fridge_version, menu_scope_version, preferences_version,
                       public_recipe_version, private_recipe_version
                FROM cache_versions WHERE id = 1
            """).fetchone()
        return CacheVersions(*row)

    @property
    def recipe_version(self) -> int:
        return self._cache_versions().recipe_version

    @property
    def price_version(self) -> int:
        return self._cache_versions().price_version

    @property
    def fridge_version(self) -> int:
        return self._cache_versions().fridge_version

    @contextmanager
    def read_cache_snapshot(self) -> Iterator[CacheVersions | None]:
        with self._lock:
            if self._conn.in_transaction:
                # A caller-owned transaction can still roll back. Its contents cannot populate or use a cache.
                yield None
            else:
                with self._menu_transaction(write=False):
                    yield self._cache_versions()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def check_readable(self) -> None:
        with self._lock:
            self._conn.execute("SELECT 1 FROM user_preferences LIMIT 1").fetchone()

    def clear_user_data(self, openid: str) -> dict[str, int]:
        with self._menu_transaction():
            recipes = self._conn.execute("SELECT id FROM custom_recipes WHERE owner_openid = ? AND owner_openid <> ''", (openid,)).fetchall()
            self._conn.execute("DELETE FROM cooking_log_idempotency WHERE openid = ?", (openid,))
            counts = {
                "fridge_items": self._conn.execute("DELETE FROM fridge_items WHERE openid = ? AND menu_id IS NULL", (openid,)).rowcount,
                "cooking_logs": self._conn.execute("DELETE FROM cooking_logs WHERE openid = ?", (openid,)).rowcount,
                "price_observations": self._conn.execute("DELETE FROM price_observations WHERE openid = ?", (openid,)).rowcount,
                "saved_baskets": self._conn.execute("DELETE FROM saved_baskets WHERE openid = ?", (openid,)).rowcount,
                "favorites": self._conn.execute("DELETE FROM user_favorites WHERE openid = ?", (openid,)).rowcount,
                "preferences": self._conn.execute("DELETE FROM user_preferences WHERE openid = ?", (openid,)).rowcount,
                "custom_recipes": sum(self.delete_custom_recipe(recipe["id"], openid) for recipe in recipes),
                "collab_menus": 0,
            }
            for table in ("llm_cache", "location_weather_cache"):
                cached = self._conn.execute(f"DELETE FROM {table} WHERE openid = ?", (openid,)).rowcount
                if cached:
                    counts[table] = cached
            from app import openai_agent as _oa
            _oa.purge_user_data_on_conn(self._conn, openid)
            menus = self._conn.execute(
                """
                SELECT id, owner_openid FROM collab_menus
                 WHERE owner_openid = ? OR id IN (SELECT menu_id FROM collab_menu_members WHERE openid = ?)
                """, (openid, openid),
            ).fetchall()
            counts["collab_menu_members"] = self._conn.execute("DELETE FROM collab_menu_members WHERE openid = ?", (openid,)).rowcount
            now = _menu_now()
            for menu in menus:
                menu_id = menu["id"]
                if menu["owner_openid"] == openid:
                    successor = self._conn.execute(
                        "SELECT openid FROM collab_menu_members WHERE menu_id = ? ORDER BY joined_at, openid LIMIT 1", (menu_id,),
                    ).fetchone()
                    if successor is None:
                        counts["fridge_items"] += self._conn.execute("DELETE FROM fridge_items WHERE menu_id = ?", (menu_id,)).rowcount
                        counts["collab_menus"] += self._conn.execute("DELETE FROM collab_menus WHERE id = ?", (menu_id,)).rowcount
                        continue
                    self._conn.execute("UPDATE collab_menus SET owner_openid = ?, is_default = 0 WHERE id = ?", (successor["openid"], menu_id))
                    self._conn.execute(
                        "UPDATE collab_menu_members SET role = 'owner' WHERE menu_id = ? AND openid = ?", (menu_id, successor["openid"]),
                    )
                self._rotate_menu_invite_code(menu_id)
                self._conn.execute("UPDATE collab_menus SET version = version + 1, updated_at = ? WHERE id = ?", (now, menu_id))

            # Triggers cover changed rows. Also invalidate scopes with no rows to delete.
            self._conn.execute("""
                UPDATE cache_versions SET recipe_version = recipe_version + 1, price_version = price_version + 1,
                    fridge_version = fridge_version + 1, menu_scope_version = menu_scope_version + 1 WHERE id = 1
            """)
        return counts

    # ==================== Collaborative Menus ====================

    @contextmanager
    def _commit(self, *, sync: bool = True) -> Iterator[None]:
        before = self._conn.total_changes
        with self._conn:
            yield
        if sync and self._conn.total_changes != before:
            schedule_sync(self.db_path)

    @contextmanager
    def _menu_transaction(self, *, write: bool = True, join_existing: bool = False, sync: bool = True) -> Iterator[None]:
        with self._lock:
            if join_existing and self._conn.in_transaction:
                yield
                return
            with self._commit(sync=write and sync):
                self._conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield

    def _require_menu_member(
        self, menu_id: str, openid: str, expected_version: int | None = None, *, owner_only: bool = False,
    ) -> sqlite3.Row:
        row = self._conn.execute(
            """
            SELECT menu.*, member.role AS my_role, member.nickname
              FROM collab_menus AS menu
              LEFT JOIN collab_menu_members AS member ON member.menu_id = menu.id AND member.openid = ?
             WHERE menu.id = ?
            """,
            (openid, menu_id),
        ).fetchone()
        if row is None:
            raise MenuNotFoundError("菜单不存在")
        if row["my_role"] is None:
            raise MenuPermissionError("你不是这个菜单的成员")
        if owner_only and row["my_role"] != "owner":
            raise MenuPermissionError("只有房主可以执行此操作")
        if expected_version is not None and row["version"] != expected_version:
            raise MenuConflictError("菜单已更新，请刷新后再试")
        return row

    def _menu_snapshot(self, menu_id: str, openid: str) -> MenuSnapshot:
        menu = self._require_menu_member(menu_id, openid)
        member_rows = self._conn.execute(
            "SELECT * FROM collab_menu_members WHERE menu_id = ? ORDER BY (role = 'owner') DESC, joined_at, openid", (menu_id,),
        ).fetchall()
        members = [MenuMember(**dict(row), is_me=row["openid"] == openid) for row in member_rows]
        dishes = []
        dish_rows = self._conn.execute(
            """
            SELECT recipe_id, position, added_by_openid, added_by_name, votes_json, dish_note, added_at
              FROM collab_menu_dishes WHERE menu_id = ? ORDER BY position
            """, (menu_id,),
        ).fetchall()
        for row in dish_rows:
            entry = dict(row)
            votes = json.loads(entry.pop("votes_json"))
            dishes.append(dict(entry, votes=votes, vote_count=len(votes), voted_by_me=openid in votes))
        activities = self._conn.execute(
            "SELECT id, actor_name, action, created_at FROM collab_menu_activities WHERE menu_id = ? ORDER BY id DESC LIMIT 20", (menu_id,),
        ).fetchall()
        fridge_item_count = self._conn.execute("SELECT COUNT(*) FROM fridge_items WHERE menu_id = ? AND amount > 0", (menu_id,)).fetchone()[0]
        return MenuSnapshot(
            summary=MenuSummary(**dict(menu), member_count=len(members), dish_count=len(dishes), fridge_item_count=fridge_item_count),
            members=members,
            dishes=dishes,
            activities=[MenuActivity(**dict(row)) for row in activities],
        )

    def list_user_menus(self, openid: str) -> list[MenuSummary]:
        needs_bind = False
        with self._menu_transaction(write=False):
            default = self._conn.execute(
                "SELECT id FROM collab_menus WHERE owner_openid = ? AND is_default = 1", (openid,),
            ).fetchone()
            if default is not None:
                needs_bind = self._conn.execute(
                    "SELECT 1 FROM fridge_items WHERE openid = ? AND menu_id IS NULL LIMIT 1", (openid,),
                ).fetchone() is not None
            if not needs_bind:
                rows = self._conn.execute(
                    """
                    SELECT menu.*, member.role AS my_role,
                           (SELECT COUNT(*) FROM collab_menu_members WHERE menu_id = menu.id) AS member_count,
                           (SELECT COUNT(*) FROM collab_menu_dishes WHERE menu_id = menu.id) AS dish_count,
                           (SELECT COUNT(*) FROM fridge_items WHERE menu_id = menu.id AND amount > 0) AS fridge_item_count
                      FROM collab_menu_members AS member
                      JOIN collab_menus AS menu ON menu.id = member.menu_id
                     WHERE member.openid = ?
                     ORDER BY (member.role = 'owner' AND menu.is_default = 1) DESC,
                              (member.role = 'owner') DESC, menu.updated_at DESC, menu.id
                    """, (openid,),
                ).fetchall()
        if needs_bind:
            with self._menu_transaction():
                self._resolve_fridge_menu(openid, None)
                rows = self._conn.execute(
                    """
                    SELECT menu.*, member.role AS my_role,
                           (SELECT COUNT(*) FROM collab_menu_members WHERE menu_id = menu.id) AS member_count,
                           (SELECT COUNT(*) FROM collab_menu_dishes WHERE menu_id = menu.id) AS dish_count,
                           (SELECT COUNT(*) FROM fridge_items WHERE menu_id = menu.id AND amount > 0) AS fridge_item_count
                      FROM collab_menu_members AS member
                      JOIN collab_menus AS menu ON menu.id = member.menu_id
                     WHERE member.openid = ?
                     ORDER BY (member.role = 'owner' AND menu.is_default = 1) DESC,
                              (member.role = 'owner') DESC, menu.updated_at DESC, menu.id
                    """, (openid,),
                ).fetchall()
        return [MenuSummary(**dict(row)) for row in rows]

    def get_user_menu(self, menu_id: str, openid: str) -> MenuSnapshot:
        with self._menu_transaction(write=False):
            return self._menu_snapshot(menu_id, openid)

    def is_default_menu(self, menu_id: str, openid: str) -> bool:
        with self._lock:
            return bool(self._require_menu_member(menu_id, openid)["is_default"])

    def _new_invite_code(self) -> str:
        while True:
            code = "".join(secrets.choice(_MENU_INVITE_CHARS) for _ in range(6))
            if self._conn.execute("SELECT 1 FROM collab_menus WHERE invite_code = ?", (code,)).fetchone() is None:
                return code

    def _rotate_menu_invite_code(self, menu_id: str) -> None:
        self._conn.execute("UPDATE collab_menus SET invite_code = ? WHERE id = ?", (self._new_invite_code(), menu_id))

    def _add_menu_activity(self, menu_id: str, openid: str, actor_name: str, action: str, now: str) -> None:
        self._conn.execute(
            "INSERT INTO collab_menu_activities (menu_id, actor_openid, actor_name, action, created_at) VALUES (?, ?, ?, ?, ?)",
            (menu_id, openid, actor_name, action, now),
        )

    def _record_menu_edit(self, menu_id: str, openid: str, actor_name: str, action: str) -> None:
        now = _menu_now()
        self._conn.execute("UPDATE collab_menus SET version = version + 1, updated_at = ? WHERE id = ?", (now, menu_id))
        self._add_menu_activity(menu_id, openid, actor_name, action, now)

    def _update_menu_nickname(self, menu_id: str, openid: str, current: str, nickname: str | None) -> str:
        actor_name = (nickname or "").strip() or current
        if actor_name != current:
            self._conn.execute(
                "UPDATE collab_menu_members SET nickname = ? WHERE menu_id = ? AND openid = ?", (actor_name, menu_id, openid),
            )
        return actor_name

    def _put_menu_dish(
        self, menu_id: str, recipe: Recipe, position: int, openid: str, actor_name: str, now: str, dish_note: str = "",
        *, share_new_unowned: bool = False,
    ) -> None:
        custom = self._conn.execute(
            """
            SELECT owner_openid, EXISTS (
                SELECT 1 FROM collab_menu_dishes WHERE menu_id = ? AND recipe_id = custom_recipes.id
            ) AS shared
            FROM custom_recipes WHERE id = ?
            """,
            (menu_id, recipe.id),
        ).fetchone()
        if custom is not None or recipe.source_type == SourceType.PRIVATE:
            allowed = custom is not None and (
                custom["shared"] or (bool(openid) and custom["owner_openid"] == openid) or (share_new_unowned and not custom["owner_openid"])
            )
            if not allowed and not self._has_recipe_outside_custom(recipe.id, matching=recipe):
                raise MenuValidationError(f"菜谱不存在：{recipe.id}")
        self._conn.execute(
            """
            INSERT INTO collab_menu_dishes (menu_id, recipe_id, position, added_by_openid, added_by_name, dish_note, added_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (menu_id, recipe_id) DO UPDATE SET position = excluded.position
            """,
            (menu_id, recipe.id, position, openid, actor_name, dish_note, now),
        )

    def _replace_menu_dishes(
        self, menu_id: str, recipe_ids: list[str], openid: str, actor_name: str, recipes: dict[str, Recipe],
    ) -> None:
        ordered = {recipe_id: _require_menu_recipe(recipes, recipe_id) for recipe_id in dict.fromkeys(recipe_ids)}
        existing = self._conn.execute("SELECT recipe_id FROM collab_menu_dishes WHERE menu_id = ?", (menu_id,)).fetchall()
        self._conn.executemany(
            "DELETE FROM collab_menu_dishes WHERE menu_id = ? AND recipe_id = ?",
            ((menu_id, row["recipe_id"]) for row in existing if row["recipe_id"] not in ordered),
        )
        now = _menu_now()
        for position, recipe in enumerate(ordered.values()):
            self._put_menu_dish(menu_id, recipe, position, openid, actor_name, now)

    def _insert_menu(self, openid: str, req: MenuCreateRequest, recipes: dict[str, Recipe], *, is_default: bool = False) -> str:
        menu_id, now = uuid4().hex, _menu_now()
        actor_name = (req.nickname or "").strip() or openid
        self._conn.execute(
            """
            INSERT INTO collab_menus (id, title, owner_openid, is_default, servings, note, invite_code, version, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (menu_id, req.title, openid, is_default, req.servings, req.note, self._new_invite_code(), now, now),
        )
        self._conn.execute(
            "INSERT INTO collab_menu_members (menu_id, openid, nickname, role, joined_at) VALUES (?, ?, ?, 'owner', ?)",
            (menu_id, openid, actor_name, now),
        )
        self._replace_menu_dishes(menu_id, req.recipe_ids, openid, actor_name, recipes)
        self._add_menu_activity(menu_id, openid, actor_name, "创建了菜单", now)
        return menu_id

    def ensure_default_menu(self, openid: str, req: MenuCreateRequest, recipes: dict[str, Recipe]) -> None:
        with self._menu_transaction():
            existing = self._conn.execute(
                "SELECT id FROM collab_menus WHERE owner_openid = ? AND is_default = 1", (openid,),
            ).fetchone()
            menu_id = existing["id"] if existing is not None else self._insert_menu(openid, req, recipes, is_default=True)
            self._bind_legacy_fridge(openid, menu_id)

    def create_menu(self, openid: str, req: MenuCreateRequest, recipes: dict[str, Recipe]) -> MenuSnapshot:
        with self._menu_transaction():
            menu_id = self._insert_menu(openid, req, recipes)
            return self._menu_snapshot(menu_id, openid)

    def update_menu(self, menu_id: str, openid: str, req: MenuUpdateRequest, recipes: dict[str, Recipe]) -> MenuSnapshot:
        with self._menu_transaction():
            menu = self._require_menu_member(menu_id, openid, req.expected_version)
            fields = {
                "title": req.title if req.title is not None else menu["title"],
                "servings": req.servings if req.servings is not None else menu["servings"],
                "note": req.note if req.note is not None else menu["note"],
            }
            labels = {"title": "标题", "servings": "用餐人数", "note": "菜单备注"}
            changes = [labels[key] for key, value in fields.items() if value != menu[key]]
            if changes:
                self._conn.execute(
                    "UPDATE collab_menus SET title = :title, servings = :servings, note = :note WHERE id = :menu_id",
                    dict(fields, menu_id=menu_id),
                )
            actor_name = self._update_menu_nickname(menu_id, openid, menu["nickname"], req.nickname)
            if actor_name != menu["nickname"]:
                changes.append("昵称")
            if req.recipe_ids is not None:
                self._replace_menu_dishes(menu_id, req.recipe_ids, openid, actor_name, recipes)
                changes.append("菜品")
            if changes:
                self._record_menu_edit(menu_id, openid, actor_name, "修改了" + "、".join(changes))
            return self._menu_snapshot(menu_id, openid)

    def delete_menu(self, menu_id: str, openid: str, expected_version: int | None = None) -> None:
        with self._menu_transaction():
            menu = self._require_menu_member(menu_id, openid, expected_version, owner_only=True)
            if menu["is_default"]:
                raise MenuValidationError("不能删除默认菜单")
            self._conn.execute("DELETE FROM fridge_items WHERE menu_id = ?", (menu_id,))
            self._conn.execute("DELETE FROM collab_menus WHERE id = ?", (menu_id,))

    def join_menu(self, openid: str, req: MenuJoinRequest) -> MenuSnapshot:
        with self._menu_transaction():
            menu = self._conn.execute("SELECT id FROM collab_menus WHERE invite_code = ?", (req.invite_code.upper(),)).fetchone()
            if menu is None:
                raise MenuNotFoundError("邀请码无效")
            menu_id = menu["id"]
            actor_name = (req.nickname or "").strip() or openid
            inserted = self._conn.execute(
                """
                INSERT INTO collab_menu_members (menu_id, openid, nickname, role, joined_at) VALUES (?, ?, ?, 'editor', ?)
                ON CONFLICT (menu_id, openid) DO NOTHING
                """,
                (menu_id, openid, actor_name, _menu_now()),
            )
            if inserted.rowcount:
                self._record_menu_edit(menu_id, openid, actor_name, "加入了菜单")
            return self._menu_snapshot(menu_id, openid)

    def leave_menu(self, menu_id: str, openid: str, expected_version: int | None = None) -> None:
        with self._menu_transaction():
            menu = self._require_menu_member(menu_id, openid, expected_version)
            if menu["my_role"] == "owner":
                raise MenuValidationError("房主不能退出自己的菜单")
            self._conn.execute("DELETE FROM collab_menu_members WHERE menu_id = ? AND openid = ?", (menu_id, openid))
            self._rotate_menu_invite_code(menu_id)
            self._record_menu_edit(menu_id, openid, menu["nickname"], "退出了菜单")

    def remove_menu_member(self, menu_id: str, openid: str, member_openid: str, expected_version: int | None = None) -> MenuSnapshot:
        with self._menu_transaction():
            menu = self._require_menu_member(menu_id, openid, expected_version, owner_only=True)
            if member_openid == openid:
                raise MenuValidationError("不能移除房主")
            member = self._conn.execute(
                "DELETE FROM collab_menu_members WHERE menu_id = ? AND openid = ? RETURNING nickname", (menu_id, member_openid),
            ).fetchone()
            if member is None:
                raise MenuNotFoundError("菜单成员不存在")
            self._rotate_menu_invite_code(menu_id)
            self._record_menu_edit(menu_id, openid, menu["nickname"], f"移除了成员「{member['nickname']}」并已轮换邀请码")
            return self._menu_snapshot(menu_id, openid)

    def reset_menu_invite_code(self, menu_id: str, openid: str, expected_version: int | None = None) -> MenuSnapshot:
        with self._menu_transaction():
            menu = self._require_menu_member(menu_id, openid, expected_version, owner_only=True)
            self._rotate_menu_invite_code(menu_id)
            self._record_menu_edit(menu_id, openid, menu["nickname"], "重置了邀请码")
            return self._menu_snapshot(menu_id, openid)

    def _get_menu_dish(self, menu_id: str, recipe_id: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM collab_menu_dishes WHERE menu_id = ? AND recipe_id = ?", (menu_id, recipe_id),
        ).fetchone()

    def _require_menu_dish(self, menu_id: str, recipe_id: str) -> sqlite3.Row:
        row = self._get_menu_dish(menu_id, recipe_id)
        if row is None:
            raise MenuNotFoundError("菜单中没有这道菜")
        return row

    def add_menu_dish(
        self, menu_id: str, openid: str, req: MenuDishAddRequest, recipes: dict[str, Recipe], *, _share_new_unowned: bool = False,
    ) -> MenuSnapshot:
        with self._menu_transaction(join_existing=True):
            menu = self._require_menu_member(menu_id, openid, req.expected_version)
            recipe = _require_menu_recipe(recipes, req.recipe_id)
            dish = self._get_menu_dish(menu_id, req.recipe_id)
            if dish is None:
                actor_name = self._update_menu_nickname(menu_id, openid, menu["nickname"], req.nickname)
                position = self._conn.execute("SELECT COUNT(*) FROM collab_menu_dishes WHERE menu_id = ?", (menu_id,)).fetchone()[0]
                self._put_menu_dish(menu_id, recipe, position, openid, actor_name, _menu_now(), req.dish_note, share_new_unowned=_share_new_unowned)
                self._record_menu_edit(menu_id, openid, actor_name, f"添加了「{recipe.name}」")
            elif "dish_note" in req.model_fields_set and req.dish_note != dish["dish_note"]:
                actor_name = self._update_menu_nickname(menu_id, openid, menu["nickname"], req.nickname)
                self._conn.execute(
                    "UPDATE collab_menu_dishes SET dish_note = ? WHERE menu_id = ? AND recipe_id = ?", (req.dish_note, menu_id, req.recipe_id),
                )
                self._record_menu_edit(menu_id, openid, actor_name, f"更新了「{recipe.name}」的备注")
            return self._menu_snapshot(menu_id, openid)

    def swap_menu_dish(
        self, menu_id: str, openid: str, req: MenuDishSwapRequest, recipes: dict[str, Recipe], recommend: Callable[[int, list[str]], str],
    ) -> MenuSnapshot:
        new_id = req.new_recipe_id
        expected = req.expected_version
        if new_id is None:
            with self._menu_transaction(write=False):
                menu = self._require_menu_member(menu_id, openid, expected)
                self._require_menu_dish(menu_id, _require_menu_recipe(recipes, req.current_recipe_id).id)
                existing = [row[0] for row in self._conn.execute("SELECT recipe_id FROM collab_menu_dishes WHERE menu_id = ?", (menu_id,))]
                expected = menu["version"]
                catalog_version = self.recipe_version
            new_id = recommend(menu["servings"], existing)
        with self._menu_transaction():
            menu = self._require_menu_member(menu_id, openid, expected)
            if req.new_recipe_id is None and self.recipe_version != catalog_version:
                raise MenuConflictError("菜谱已更新，请刷新后再试")
            current = _require_menu_recipe(recipes, req.current_recipe_id)
            dish = self._require_menu_dish(menu_id, current.id)
            replacement = _require_menu_recipe(recipes, new_id)
            if self._get_menu_dish(menu_id, new_id) or (req.lunchbox_only and not replacement.lunchbox_friendly):
                raise MenuValidationError("没有符合条件的替换菜品" if req.new_recipe_id is None else "该菜品已在菜单中或不符合替换条件")
            actor_name = self._update_menu_nickname(menu_id, openid, menu["nickname"], req.nickname)
            self._conn.execute("DELETE FROM collab_menu_dishes WHERE menu_id = ? AND recipe_id = ?", (menu_id, current.id))
            self._put_menu_dish(menu_id, replacement, dish["position"], openid, actor_name, _menu_now())
            self._record_menu_edit(menu_id, openid, actor_name, f"将「{current.name}」换成了「{replacement.name}」")
            return self._menu_snapshot(menu_id, openid)

    def delete_menu_dish(
        self, menu_id: str, openid: str, recipe_id: str, recipes: dict[str, Recipe], expected_version: int | None = None,
    ) -> MenuSnapshot:
        with self._menu_transaction():
            menu = self._require_menu_member(menu_id, openid, expected_version)
            recipe = _require_menu_recipe(recipes, recipe_id)
            dish = self._require_menu_dish(menu_id, recipe_id)
            self._conn.execute("DELETE FROM collab_menu_dishes WHERE menu_id = ? AND recipe_id = ?", (menu_id, recipe_id))
            self._conn.execute(
                "UPDATE collab_menu_dishes SET position = position - 1 WHERE menu_id = ? AND position > ?", (menu_id, dish["position"]),
            )
            self._record_menu_edit(menu_id, openid, menu["nickname"], f"删除了「{recipe.name}」")
            return self._menu_snapshot(menu_id, openid)

    def vote_menu_dish(
        self, menu_id: str, openid: str, recipe_id: str, req: MenuDishVoteRequest, recipes: dict[str, Recipe], expected_version: int | None = None,
    ) -> MenuSnapshot:
        with self._menu_transaction():
            menu = self._require_menu_member(menu_id, openid, expected_version)
            recipe = _require_menu_recipe(recipes, recipe_id)
            dish = self._require_menu_dish(menu_id, recipe_id)
            votes = json.loads(dish["votes_json"])
            if openid in votes:
                votes.remove(openid)
                action = f"取消了「{recipe.name}」的想吃投票"
            else:
                votes.append(openid)
                action = f"投票想吃「{recipe.name}」"
            note = dish["dish_note"] if req.dish_note is None else req.dish_note
            if note != dish["dish_note"]:
                action += "，更新了菜品备注"
            self._conn.execute(
                "UPDATE collab_menu_dishes SET votes_json = ?, dish_note = ? WHERE menu_id = ? AND recipe_id = ?",
                (json.dumps(votes, ensure_ascii=False), note, menu_id, recipe_id),
            )
            actor_name = self._update_menu_nickname(menu_id, openid, menu["nickname"], req.nickname)
            self._record_menu_edit(menu_id, openid, actor_name, action)
            return self._menu_snapshot(menu_id, openid)

    def list_price_observations(self, openid: str, limit: int | None = None) -> list[PriceObservation]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM price_observations WHERE openid = ? ORDER BY observed_at DESC, id DESC LIMIT ?",
                (openid, -1 if limit is None else limit),
            ).fetchall()
        observations = []
        for row in rows:
            try:
                observations.append(_row_to_price_observation(row))
            except ValidationError:
                continue  # Historical rows predate the current calibration bounds.
        return observations

    def upsert_price_observation(self, openid: str, obs_in: PriceObservationCreate) -> PriceObservation:
        return self.upsert_price_observations(openid, [obs_in])[0]

    def _upsert_price_observation_row(self, openid: str, obs: PriceObservationCreate, now: str) -> PriceObservation:
        key = ingredient_key(obs.ingredient_name, obs.ingredient_id)
        previous = self._conn.execute(
            "SELECT * FROM price_observations WHERE openid = ? AND ingredient_key = ? AND platform_id = ?",
            (openid, key, obs.platform_id),
        ).fetchone()
        previous_price, minimum_price, maximum_price = _comparable_pack_prices(obs, previous)
        row = self._conn.execute(
            """
            INSERT INTO price_observations (
                openid, ingredient_key, ingredient_id, ingredient_name, platform_id,
                pack_size, pack_unit, pack_price, unit_price, source, observed_at,
                prev_pack_price, min_pack_price, max_pack_price, pack_history_normalized
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT (openid, ingredient_key, platform_id) DO UPDATE SET
                ingredient_id = COALESCE(excluded.ingredient_id, price_observations.ingredient_id),
                ingredient_name = excluded.ingredient_name,
                pack_size = excluded.pack_size,
                pack_unit = excluded.pack_unit,
                pack_price = excluded.pack_price,
                unit_price = excluded.unit_price,
                source = excluded.source,
                observed_at = excluded.observed_at,
                prev_pack_price = excluded.prev_pack_price,
                min_pack_price = excluded.min_pack_price,
                max_pack_price = excluded.max_pack_price,
                pack_history_normalized = excluded.pack_history_normalized,
                sample_count = price_observations.sample_count + 1
            RETURNING *
            """,
            (
                openid, key, obs.ingredient_id, obs.ingredient_name,
                obs.platform_id, obs.pack_size, obs.pack_unit, obs.pack_price, obs.pack_price / obs.pack_size, obs.source, now,
                previous_price, minimum_price, maximum_price,
            ),
        ).fetchone()
        return _row_to_price_observation(row)

    def upsert_price_observations(self, openid: str, observations: list[PriceObservationCreate]) -> list[PriceObservation]:
        now = _utc_now_iso()
        saved: list[PriceObservation] = []
        with self._menu_transaction(join_existing=True):
            for obs in observations:
                saved.append(self._upsert_price_observation_row(openid, obs, now))
        return saved

    def upsert_price_observations_best_effort(
        self, openid: str, observations: list[PriceObservationCreate],
        *, on_error: Callable[[int, Exception], None] | None = None,
    ) -> list[PriceObservation]:
        """Batch-upsert calibrations in one transaction while isolating per-item errors via SAVEPOINT."""
        if not observations:
            return []
        saved: list[PriceObservation] = []
        with self._menu_transaction():
            for index, obs in enumerate(observations):
                sp = f"sp_price_{index}"
                self._conn.execute(f"SAVEPOINT {sp}")
                try:
                    saved.append(self.upsert_price_observation(openid, obs))
                except (sqlite3.Error, ValueError) as exc:
                    self._conn.execute(f"ROLLBACK TO SAVEPOINT {sp}")
                    self._conn.execute(f"RELEASE SAVEPOINT {sp}")
                    if on_error is not None:
                        on_error(index, exc)
                else:
                    self._conn.execute(f"RELEASE SAVEPOINT {sp}")
        return saved

    def delete_price_observation(self, openid: str, obs_id: int) -> bool:
        with self._lock, self._commit():
            result = self._conn.execute("DELETE FROM price_observations WHERE openid = ? AND id = ?", (openid, obs_id))
            return result.rowcount > 0

    def get_price_override_map(self, openid: str) -> dict[tuple[PricePlatformId, str], PriceObservation]:
        overrides: dict[tuple[PricePlatformId, str], PriceObservation] = {}
        for obs in self.list_price_observations(openid):
            overrides.setdefault((obs.platform_id, ingredient_key(obs.ingredient_name, obs.ingredient_id)), obs)
            if obs.ingredient_id:
                overrides.setdefault((obs.platform_id, obs.ingredient_id), obs)
        return overrides

    # ==================== My Fridge Inventory ====================

    def _bind_legacy_fridge(self, openid: str, menu_id: str) -> None:
        self._conn.execute("UPDATE fridge_items SET menu_id = ? WHERE openid = ? AND menu_id IS NULL", (menu_id, openid))

    def _resolve_fridge_menu(self, openid: str, menu_id: str | None, *, bind_legacy: bool = True) -> sqlite3.Row | None:
        if menu_id is None:
            default = self._conn.execute("SELECT id FROM collab_menus WHERE owner_openid = ? AND is_default = 1", (openid,)).fetchone()
            if default is None:
                return None
            menu_id = default["id"]
        menu = self._require_menu_member(menu_id, openid)
        if bind_legacy and menu["is_default"]:
            self._bind_legacy_fridge(menu["owner_openid"], menu_id)
        return menu

    @staticmethod
    def _fridge_scope(openid: str, menu: sqlite3.Row | None) -> tuple[str, str]:
        if menu is None:
            return "openid = ? AND menu_id IS NULL", openid
        return "menu_id = ?", menu["id"]

    def _fridge_items(self, openid: str, menu: sqlite3.Row | None) -> list[FridgeItem]:
        if menu is not None and menu["is_default"]:
            # Include legacy stock in the default menu while keeping read transactions read-only.
            rows = self._conn.execute(
                "SELECT * FROM fridge_items WHERE (menu_id = ? OR (openid = ? AND menu_id IS NULL)) AND amount > 0",
                (menu["id"], menu["owner_openid"]),
            ).fetchall()
        else:
            scope, scope_id = self._fridge_scope(openid, menu)
            rows = self._conn.execute(f"SELECT * FROM fridge_items WHERE {scope} AND amount > 0", (scope_id,)).fetchall()
        today = date.today()
        items = [_row_to_fridge_item(row, today=today) for row in rows]
        if menu is not None:
            for item in items:
                item.menu_id = menu["id"]
        # 按剩余保鲜天数升序排列：临期优先吃排最前
        items.sort(key=lambda x: (x.days_left, -x.days_stored, x.id))
        return items

    def list_fridge_items(self, openid: str = "default", menu_id: str | None = None) -> list[FridgeItem]:
        with self._menu_transaction(write=False, join_existing=True):
            menu = self._resolve_fridge_menu(openid, menu_id, bind_legacy=False)
            return self._fridge_items(openid, menu)

    def _record_fridge_edit(self, menu: sqlite3.Row | None, openid: str, actor_name: str, action: str) -> None:
        if menu is not None:
            now = _menu_now()
            self._conn.execute("UPDATE collab_menus SET updated_at = ? WHERE id = ?", (now, menu["id"]))
            self._add_menu_activity(menu["id"], openid, actor_name or menu["nickname"], action, now)

    def upsert_fridge_item(self, openid: str, item_in: FridgeItemCreate, menu_id: str | None = None) -> FridgeItem:
        with self._menu_transaction():
            menu = self._resolve_fridge_menu(openid, menu_id if menu_id is not None else item_in.menu_id)
            return self._upsert_fridge_item(openid, item_in, menu)

    def upsert_fridge_batch(
        self, openid: str, items: list[FridgeItemCreate], menu_id: str | None = None,
    ) -> tuple[list[FridgeItem], list[FridgeItem]]:
        with self._menu_transaction():
            menu = self._resolve_fridge_menu(openid, menu_id)
            added = [self._upsert_fridge_item(openid, item, menu) for item in items]
            if menu_id is not None and added:
                self._conn.execute("UPDATE cache_versions SET menu_scope_version = menu_scope_version + 1 WHERE id = 1")
            return added, self._fridge_items(openid, menu)

    def _upsert_fridge_item(self, openid: str, item_in: FridgeItemCreate, menu: sqlite3.Row | None) -> FridgeItem:
        clean_name = item_in.name.strip()
        if not clean_name:
            raise FridgeItemValidationError("食材名称不能为空")
        if not math.isfinite(item_in.amount):
            raise FridgeItemValidationError("食材数量必须为有限数值")
        if round(item_in.amount, 1) <= 0:
            raise FridgeItemValidationError("食材数量舍入后必须大于 0")
        def_cat, def_unit, def_life = infer_fridge_defaults(clean_name)
        cat = item_in.category or def_cat
        unit = (item_in.unit or def_unit).strip() or def_unit
        if unit == "份" and def_unit != "g":
            unit = def_unit
        stored_at = (item_in.stored_at or _today_str())[:10]
        shelf_life = item_in.shelf_life_days or def_life
        now = _utc_now_iso()

        scope, scope_id = self._fridge_scope(openid, menu)
        actor_name = (item_in.nickname or "").strip() or (menu["nickname"] if menu is not None else "")
        existing = self._conn.execute(
            f"SELECT id, amount, shelf_life_days FROM fridge_items WHERE {scope} AND name = ? AND unit = ? AND stored_at = ? ORDER BY id LIMIT 1",
            (scope_id, clean_name, unit, stored_at),
        ).fetchone()
        amount = round((float(existing["amount"]) if existing else 0.0) + item_in.amount, 1)
        if not math.isfinite(amount):
            raise MenuValidationError("食材数量超出可存储范围")
        if existing:
            next_life = min(int(existing["shelf_life_days"] or def_life), int(shelf_life))
            self._conn.execute(
                "UPDATE fridge_items SET amount = ?, shelf_life_days = ?, updated_at = ?, added_by_openid = ?, added_by_name = ?, version = version + 1 WHERE id = ?",
                (amount, next_life, now, openid, actor_name, existing["id"]),
            )
            item_id = int(existing["id"])
        else:
            cur = self._conn.execute(
                """
                INSERT INTO fridge_items (openid, name, category, amount, unit, stored_at, shelf_life_days, updated_at,
                                          menu_id, added_by_openid, added_by_name)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (openid, clean_name, cat, amount, unit, stored_at, shelf_life, now,
                 menu["id"] if menu is not None else None, openid, actor_name),
            )
            item_id = int(cur.lastrowid or 0)
        row = self._conn.execute("SELECT * FROM fridge_items WHERE id = ?", (item_id,)).fetchone()
        self._record_fridge_edit(menu, openid, actor_name, f"放入了冰箱食材「{clean_name} {item_in.amount:g}{unit}」")
        return _row_to_fridge_item(row)

    def _delete_fridge_item(self, menu: sqlite3.Row | None, openid: str, row: sqlite3.Row, actor_name: str = "") -> None:
        self._conn.execute("DELETE FROM fridge_items WHERE id = ?", (row["id"],))
        self._record_fridge_edit(menu, openid, actor_name, f"用完了冰箱食材「{row['name']}」")

    def patch_fridge_item(self, openid: str, item_id: int, patch: FridgeItemPatch, menu_id: str | None = None) -> FridgeItem | None:
        with self._menu_transaction():
            menu = self._resolve_fridge_menu(openid, menu_id if menu_id is not None else patch.menu_id)
            scope, scope_id = self._fridge_scope(openid, menu)
            row = self._conn.execute(f"SELECT * FROM fridge_items WHERE id = ? AND {scope}", (item_id, scope_id)).fetchone()
            if not row:
                if patch.expected_amount is not None or patch.expected_version is not None or patch.expected_unit is not None:
                    raise MenuConflictError("冰箱中未找到待更新的食材，请刷新核对后再试")
                return None
            _require_fridge_expectations(row, patch)
            amount = round(patch.amount, 1) if patch.amount is not None else row["amount"]
            if not math.isfinite(amount):
                raise FridgeItemValidationError("食材数量必须为有限数值")
            actor_name = (patch.nickname or "").strip() or (menu["nickname"] if menu is not None else "")
            if patch.amount is not None and patch.amount <= 0:
                self._delete_fridge_item(menu, openid, row, actor_name)
                return None
            name = (patch.name or "").strip() or row["name"]
            unit = patch.unit.strip() if patch.unit is not None else row["unit"]
            category = patch.category or row["category"]
            stored_at = patch.stored_at[:10] if patch.stored_at else row["stored_at"]
            shelf_life = patch.shelf_life_days or row["shelf_life_days"]
            values = (name, amount, unit, category, stored_at, shelf_life)
            if values == tuple(row[key] for key in ("name", "amount", "unit", "category", "stored_at", "shelf_life_days")):
                return _row_to_fridge_item(row)
            self._conn.execute(
                """
                UPDATE fridge_items SET name = ?, amount = ?, unit = ?, category = ?, stored_at = ?, shelf_life_days = ?,
                                        updated_at = ?, added_by_openid = ?, added_by_name = ?, version = version + 1 WHERE id = ?
                """,
                (*values, _utc_now_iso(), openid, actor_name, item_id),
            )
            updated = self._conn.execute("SELECT * FROM fridge_items WHERE id = ?", (item_id,)).fetchone()
            if (name, amount, unit) != (row["name"], row["amount"], row["unit"]):
                label = f"{name} " if name != row["name"] else ""
                action = f"将冰箱食材「{row['name']}」调整为 {label}{amount:g}{unit}"
            else:
                action = f"更新了冰箱食材「{name}」的存放信息"
            self._record_fridge_edit(menu, openid, actor_name, action)
            return _row_to_fridge_item(updated)

    def delete_fridge_item(self, openid: str, item_id: int, menu_id: str | None = None) -> bool:
        with self._menu_transaction():
            menu = self._resolve_fridge_menu(openid, menu_id)
            scope, scope_id = self._fridge_scope(openid, menu)
            row = self._conn.execute(f"SELECT id, name FROM fridge_items WHERE id = ? AND {scope}", (item_id, scope_id)).fetchone()
            if row is None:
                return False
            self._delete_fridge_item(menu, openid, row)
            return True

    def consume_fridge_ingredients(self, openid: str, usages: list[tuple[str, float, str]], menu_id: str | None = None) -> None:
        """做完打卡后按临期优先顺序自动扣减冰箱对应食材库存"""
        with self._menu_transaction(join_existing=True):
            menu = self._resolve_fridge_menu(openid, menu_id)
            if not usages:
                return
            batches: dict[str, list[FridgeItem]] = {}
            for item in self._fridge_items(openid, menu):
                if item.days_left >= 0:
                    batches.setdefault(_fridge_name_key(item.name), []).append(item)
            changed = False
            now = _utc_now_iso()
            for ing_name, used_amt, used_unit in usages:
                name_key = _fridge_name_key(ing_name)
                matching = batches.get(name_key)
                if not matching:
                    continue
                canonical = ingredient_key(name_key)
                target, target_factor = _stock_measure(canonical, used_unit)
                rem = used_amt
                # Stable ordering preserves earliest expiry within each match tier.
                strict_key = strict_fridge_key(ing_name)
                for f in sorted(matching, key=lambda item: (item.name != ing_name, strict_fridge_key(item.name) != strict_key)):
                    if rem <= 0:
                        break
                    if f.amount <= 0:
                        continue
                    # Both varieties can fulfil generic 青椒, but are not interchangeable.
                    if name_key == "青椒" and strict_key != name_key and strict_fridge_key(f.name) not in (strict_key, name_key):
                        continue
                    source, source_factor = _stock_measure(canonical, f.unit)
                    if source != target:
                        continue
                    factor = source_factor / target_factor
                    deduct = min(rem, f.amount * factor)
                    left = round(f.amount - deduct / factor, 9)
                    if left == f.amount:
                        continue
                    changed = True
                    f.amount = left
                    rem = round(rem - deduct, 9)
                    if left <= 0:
                        self._conn.execute("DELETE FROM fridge_items WHERE id = ?", (f.id,))
                    else:
                        self._conn.execute(
                            "UPDATE fridge_items SET amount = ?, updated_at = ?, version = version + 1 WHERE id = ?",
                            (left, now, f.id),
                        )
            if changed:
                self._record_fridge_edit(menu, openid, "", "下厨打卡消耗了冰箱食材")

    def _deduct_fridge_items(self, openid: str, menu: sqlite3.Row | None, deductions: list[FridgeDeductionItem]) -> None:
        scope, scope_id = self._fridge_scope(openid, menu)
        remaining_by_id: dict[int, float] = {}
        for deduction in deductions:
            item_id = deduction.item_id
            row = self._conn.execute(f"SELECT * FROM fridge_items WHERE id = ? AND {scope}", (item_id, scope_id)).fetchone()
            if row is None:
                raise MenuConflictError("冰箱中未找到待扣减的食材，请刷新核对后再扣减")
            if _row_to_fridge_item(row).days_left < 0:
                raise MenuConflictError("待扣减食材已过期，请刷新核对后再扣减")
            current = row["amount"]
            _require_fridge_expectations(row, deduction)
            remaining_by_id[item_id] = remaining_by_id.get(item_id, current) - deduction.deduct_amount

        now = _utc_now_iso()
        for item_id, remaining in remaining_by_id.items():
            remaining = round(remaining, 2)
            if remaining <= 0:
                self._conn.execute("DELETE FROM fridge_items WHERE id = ?", (item_id,))
            else:
                self._conn.execute("UPDATE fridge_items SET amount = ?, updated_at = ?, version = version + 1 WHERE id = ?", (remaining, now, item_id))
        self._record_fridge_edit(menu, openid, "", "下厨打卡消耗了冰箱食材")

    # ==================== Saved Baskets ====================

    def list_saved_baskets(self, openid: str) -> list[SavedBasketItem]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, name, servings, recipe_ids_json, note, created_at
                  FROM saved_baskets WHERE openid = ? ORDER BY created_at DESC, rowid DESC
                """,
                (openid,),
            ).fetchall()
        return [
            SavedBasketItem(
                id=row["id"], name=row["name"], servings=row["servings"], recipe_ids=json.loads(row["recipe_ids_json"]),
                note=row["note"], created_at=row["created_at"],
            )
            for row in rows
        ]

    def create_saved_basket(self, openid: str, req: SavedBasketCreate) -> SavedBasketItem:
        with self._lock, self._commit():
            basket = SavedBasketItem(id=uuid4().hex, created_at=_utc_now_iso(), **req.model_dump())
            self._conn.execute(
                """
                INSERT INTO saved_baskets (id, openid, name, servings, recipe_ids_json, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (basket.id, openid, basket.name, basket.servings, json.dumps(basket.recipe_ids, ensure_ascii=False), basket.note, basket.created_at),
            )
        return basket

    def delete_saved_basket(self, openid: str, basket_id: str) -> bool:
        with self._lock, self._commit():
            result = self._conn.execute("DELETE FROM saved_baskets WHERE openid = ? AND id = ?", (openid, basket_id))
            return result.rowcount > 0

    # ==================== Favorites ====================

    def list_favorites(self, openid: str) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(
                """
                SELECT recipe_id, is_signature, note, created_at, updated_at FROM user_favorites
                WHERE openid = ? ORDER BY is_signature DESC, updated_at DESC, recipe_id
                """,
                (openid,),
            ).fetchall()

    def upsert_favorite(self, openid: str, recipe_id: str, is_signature: bool, note: str) -> sqlite3.Row:
        with self._menu_transaction(join_existing=True):
            now = _menu_now()
            return self._conn.execute(
                """
                INSERT INTO user_favorites (openid, recipe_id, is_signature, note, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (openid, recipe_id) DO UPDATE SET
                    is_signature = excluded.is_signature,
                    note = excluded.note,
                    updated_at = CASE WHEN excluded.is_signature = user_favorites.is_signature AND excluded.note = user_favorites.note
                                      THEN user_favorites.updated_at ELSE excluded.updated_at END
                RETURNING recipe_id, is_signature, note, created_at, updated_at
                """,
                (openid, recipe_id, is_signature, note, now, now),
            ).fetchone()

    def delete_favorite(self, openid: str, recipe_id: str) -> bool:
        with self._lock, self._commit():
            deleted = self._conn.execute("DELETE FROM user_favorites WHERE openid = ? AND recipe_id = ?", (openid, recipe_id))
        return deleted.rowcount > 0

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
        with self._lock, self._commit():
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

    def set_recipe_catalog_scope(self, openid: str, menu_id: str | None = None) -> None:
        """Scope implicit catalog reads by the engine to the current request's identity and menu."""
        _RECIPE_CATALOG_SCOPE.set((openid, menu_id))

    def recipe_catalog_scope(self) -> tuple[str, str | None] | None:
        return _RECIPE_CATALOG_SCOPE.get()

    def list_custom_recipes(self, openid: str | None = None, *, menu_id: str | None = None) -> list[Recipe]:
        scope = self.recipe_catalog_scope() if openid is None else (openid, menu_id)
        with self._lock:
            if scope is None:
                rows = self._conn.execute("SELECT payload FROM custom_recipes ORDER BY created_at DESC").fetchall()
            elif scope[1] is None:
                rows = self._conn.execute(
                    "SELECT payload FROM custom_recipes WHERE owner_openid = ? AND owner_openid <> '' ORDER BY created_at DESC",
                    (scope[0],),
                ).fetchall()
            else:
                actor, menu_id = scope
                rows = self._conn.execute(
                    """
                    SELECT payload FROM custom_recipes
                     WHERE (owner_openid = ? AND owner_openid <> '') OR id IN (
                        SELECT dish.recipe_id FROM collab_menu_dishes AS dish
                          JOIN collab_menu_members AS member ON member.menu_id = dish.menu_id
                         WHERE dish.menu_id = ? AND member.openid = ?
                     )
                     ORDER BY created_at DESC
                    """, (actor, menu_id, actor),
                ).fetchall()
        recipes: list[Recipe] = []
        for row in rows:
            try:
                recipes.append(Recipe.model_validate_json(row["payload"]))
            except ValidationError:
                continue
        return recipes

    def _has_recipe_outside_custom(self, recipe_id: str, *, matching: Recipe | None = None) -> bool:
        from app.engine import _catalog_recipe, _recipe_catalog

        seed = next((recipe for recipe in _recipe_catalog() if recipe.id == recipe_id), None)
        if seed is not None:
            return matching is None or seed == matching
        synced = self._conn.execute("SELECT payload FROM synced_recipes WHERE id = ?", (recipe_id,)).fetchone()
        if synced is None:
            return False
        return matching is None or _catalog_recipe(Recipe.model_validate_json(synced["payload"])) == matching

    def save_custom_recipe(self, recipe: Recipe, owner_openid: str = "", *, menu_id: str | None = None, openid: str | None = None) -> Recipe:
        if not recipe.steps:
            raise ValueError("私房菜至少需要一个做法步骤")
        now = _utc_now_iso()
        payload = Recipe.model_validate(recipe.model_dump()).model_dump_json()
        actor = openid or owner_openid or "default"
        with self._menu_transaction():
            share_new_unowned = False
            if menu_id is not None:
                self._require_menu_member(menu_id, actor)
                # Legacy imports can share a newly created unowned recipe in the same transaction.
                if not owner_openid:
                    share_new_unowned = self._conn.execute("SELECT 1 FROM custom_recipes WHERE id = ?", (recipe.id,)).fetchone() is None
            result = self._conn.execute(
                """
                INSERT INTO custom_recipes (id, payload, created_at, owner_openid)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET payload = excluded.payload, owner_openid = excluded.owner_openid
                WHERE custom_recipes.owner_openid = excluded.owner_openid
                """,
                (recipe.id, payload, now, owner_openid),
            )
            if not result.rowcount:
                raise CustomRecipePermissionError("无权修改该私房菜谱")
            if menu_id is not None:
                if share_new_unowned:
                    self.add_menu_dish(menu_id, actor, MenuDishAddRequest(recipe_id=recipe.id), {recipe.id: recipe}, _share_new_unowned=True)
                else:
                    self.add_menu_dish(menu_id, actor, MenuDishAddRequest(recipe_id=recipe.id), {recipe.id: recipe})
        return recipe

    def delete_custom_recipe(self, recipe_id: str, openid: str | None = None) -> bool:
        with self._menu_transaction(join_existing=True):
            deleted = self._conn.execute(
                "DELETE FROM custom_recipes WHERE id = ? AND (? IS NULL OR (owner_openid <> '' AND owner_openid = ?))",
                (recipe_id, openid, openid),
            )
            if not deleted.rowcount:
                return False
            if self._has_recipe_outside_custom(recipe_id):
                return True
            self._conn.execute("DELETE FROM user_favorites WHERE recipe_id = ?", (recipe_id,))
            entries = self._conn.execute("SELECT menu_id, position FROM collab_menu_dishes WHERE recipe_id = ?", (recipe_id,)).fetchall()
            if entries:
                self._conn.execute("DELETE FROM collab_menu_dishes WHERE recipe_id = ?", (recipe_id,))
                for entry in entries:
                    self._conn.execute(
                        "UPDATE collab_menu_dishes SET position = position - 1 WHERE menu_id = ? AND position > ?",
                        (entry["menu_id"], entry["position"]),
                    )
                    self._conn.execute(
                        "UPDATE collab_menus SET version = version + 1, updated_at = ? WHERE id = ?", (_menu_now(), entry["menu_id"]),
                    )
        return True

    # ==================== Synced Recipes, Market Snapshots & Weather ====================

    def list_synced_recipes(self) -> list[Recipe]:
        with self._lock:
            rows = self._conn.execute("SELECT payload FROM synced_recipes ORDER BY catalog_category, id").fetchall()
        return [Recipe.model_validate_json(row["payload"]) for row in rows]

    def count_synced_recipes_by_source(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute("SELECT source_repo, COUNT(*) FROM synced_recipes GROUP BY source_repo").fetchall()
        return {repo: count for repo, count in rows}

    def upsert_synced_recipes(self, recipes_with_meta: Iterable[tuple[Recipe, str, str]]) -> int:
        """Write a batch of (recipe, source_repo, source_path) records."""
        records = {
            recipe.id: (recipe.id, recipe.catalog_category, source_repo, source_path, recipe.model_dump_json())
            for recipe, source_repo, source_path in recipes_with_meta
        }
        if not records:
            return 0
        with self._lock, self._commit():
            synced_at = _utc_now_iso()
            cursor = self._conn.executemany(
                """
                INSERT INTO synced_recipes (id, catalog_category, source_repo, source_path, payload, synced_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    catalog_category = excluded.catalog_category,
                    source_repo = excluded.source_repo,
                    source_path = excluded.source_path,
                    payload = excluded.payload,
                    synced_at = excluded.synced_at
                """,
                ((*record, synced_at) for record in records.values()),
            )
            return cursor.rowcount

    def last_recipe_sync_time(self) -> str | None:
        with self._lock:
            return self._conn.execute("SELECT MAX(synced_at) FROM synced_recipes").fetchone()[0]

    def list_market_snapshots(self) -> list[MarketBenchmarkItem]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM market_price_snapshots ORDER BY commodity_code").fetchall()
        return [MarketBenchmarkItem.model_validate(dict(row)) for row in rows]

    def upsert_market_snapshots(self, items: Iterable[MarketBenchmarkItem]) -> int:
        with self._lock, self._commit():
            cursor = self._conn.executemany(
                """
                INSERT INTO market_price_snapshots
                    (commodity_code, commodity_name, category, latest_price, unit, change_pct, price_multiplier, source, observed_at)
                VALUES
                    (:commodity_code, :commodity_name, :category, :latest_price, :unit, :change_pct, :price_multiplier, :source, :observed_at)
                ON CONFLICT(commodity_code) DO UPDATE SET
                    commodity_name = excluded.commodity_name,
                    category = excluded.category,
                    latest_price = excluded.latest_price,
                    unit = excluded.unit,
                    change_pct = excluded.change_pct,
                    price_multiplier = excluded.price_multiplier,
                    source = excluded.source,
                    observed_at = excluded.observed_at
                WHERE excluded.observed_at >= market_price_snapshots.observed_at
                """,
                (item.model_dump() for item in items),
            )
            return cursor.rowcount

    def last_market_sync_time(self) -> str | None:
        with self._lock:
            return self._conn.execute("SELECT MAX(observed_at) FROM market_price_snapshots").fetchone()[0]

    def get_cached_location(self, loc_key: str, ttl_seconds: int = 900) -> dict[str, Any] | None:
        key, actor = self._personal_cache_scope(loc_key)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT payload, updated_at FROM location_weather_cache
                 WHERE (loc_key = ? AND openid IS ?) OR (loc_key = ? AND openid IS NULL)
                 ORDER BY openid IS NULL LIMIT 1
                """,
                (key, actor, loc_key),
            ).fetchone()
        if row:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(row["updated_at"])
            if 0 <= age.total_seconds() < ttl_seconds:
                return json.loads(row["payload"])
        return None

    def set_cached_location(self, loc_key: str, data_dict: dict[str, Any]) -> None:
        key, actor = self._personal_cache_scope(loc_key)
        payload = json.dumps(data_dict, ensure_ascii=False)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO location_weather_cache (loc_key, payload, updated_at, openid)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(loc_key) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at
                WHERE location_weather_cache.openid IS excluded.openid
                """,
                (key, payload, _utc_now_iso(), actor),
            )
            count = self._conn.execute("SELECT COUNT(*) FROM location_weather_cache").fetchone()[0]
            if count > 500:
                self._conn.execute(
                    """
                    DELETE FROM location_weather_cache WHERE loc_key IN (
                        SELECT loc_key FROM location_weather_cache ORDER BY updated_at ASC LIMIT ?
                    )
                    """,
                    (min(count - 500, 100),),
                )

    # ==================== Cooking Logs & Summary ====================

    def _saved_cooking_log(self, openid: str, request_id: str) -> CookingLog | None:
        if not request_id:
            return None
        saved = self._conn.execute(
            """SELECT log.id, log.payload, log.created_at
               FROM cooking_log_idempotency AS request
               JOIN cooking_logs AS log ON log.id = request.log_id AND log.openid = request.openid
               WHERE request.openid = ? AND request.client_request_id = ?""", (openid, request_id),
        ).fetchone()
        if saved is not None:
            return CookingLog(id=saved["id"], created_at=saved["created_at"], **json.loads(saved["payload"]))
        return None

    def add_cooking_log(
        self, openid: str, log_in: CookingLogCreate, usages: list[tuple[str, float, str]] | None = None,
        *, resolve_usages: Callable[[], list[tuple[str, float, str]]] | None = None,
    ) -> CookingLog:
        request_id = (log_in.client_request_id or "").strip()
        menu_id = log_in.menu_id
        catalog_version = menu_version = None
        if log_in.fridge_deductions is None and log_in.consume_fridge and resolve_usages is not None:
            with self._menu_transaction(write=False):
                if saved := self._saved_cooking_log(openid, request_id):
                    return saved
                if menu_id is not None:
                    menu_version = self._require_menu_member(menu_id, openid)["version"]
                catalog_version = self.recipe_version
            usages = resolve_usages()

        with self._menu_transaction():
            # Another check-in may have committed while scaling the recipe.
            if saved := self._saved_cooking_log(openid, request_id):
                return saved
            if catalog_version is not None:
                if menu_id is not None:
                    self._require_menu_member(menu_id, openid, menu_version)
                if self.recipe_version != catalog_version:
                    raise MenuConflictError("菜谱已更新，请刷新核对后再打卡")
            if log_in.fridge_deductions:
                menu = self._resolve_fridge_menu(openid, menu_id)
                self._deduct_fridge_items(openid, menu, log_in.fridge_deductions)
            elif log_in.fridge_deductions is None and log_in.consume_fridge:
                if usages or menu_id is not None:
                    self.consume_fridge_ingredients(openid, usages or [], menu_id=menu_id)
            elif menu_id is not None:
                self._require_menu_member(menu_id, openid)

            now = _utc_now_iso()
            data = log_in.model_dump(exclude={"client_request_id", "fridge_deductions"})
            cur = self._conn.execute(
                "INSERT INTO cooking_logs (openid, payload, created_at) VALUES (?, ?, ?)",
                (openid, json.dumps(data, ensure_ascii=False), now),
            )
            log_id = int(cur.lastrowid or 0)
            if request_id:
                self._conn.execute(
                    "INSERT INTO cooking_log_idempotency (openid, client_request_id, log_id, created_at) VALUES (?, ?, ?, ?)",
                    (openid, request_id, log_id, now),
                )
        return CookingLog(id=log_id, created_at=now, **data)

    def list_cooking_logs(self, openid: str = "default", limit: int = 50, *, since: str | None = None) -> list[CookingLog]:
        query = "SELECT id, payload, created_at FROM cooking_logs WHERE openid = ?"
        params: list[Any] = [openid]
        if since is not None:
            query += " AND created_at >= ?"
            params.append(since)
        with self._lock:
            rows = self._conn.execute(query + " ORDER BY id DESC LIMIT ?", (*params, limit)).fetchall()
        logs: list[CookingLog] = []
        for r in rows:
            data = json.loads(r["payload"])
            try:
                logs.append(CookingLog(id=r["id"], created_at=r["created_at"], **data))
            except ValidationError:
                continue  # Keep historical costs outside the current bounds out of the reports.
        return logs

    def get_cooked_recipe_counts(self, openid: str) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT dish.value AS recipe_id, COUNT(DISTINCT log.id) AS cooked_count
                FROM cooking_logs AS log
                JOIN json_each(CASE WHEN json_valid(log.payload) THEN log.payload END, '$.recipe_ids') AS dish
                WHERE log.openid = ? AND dish.type = 'text' AND typeof(dish.key) = 'integer'
                GROUP BY dish.value
                """,
                (openid,),
            ).fetchall()
        return {row["recipe_id"]: row["cooked_count"] for row in rows}

    def get_cooking_summary(self, openid: str = "default") -> CookingLogSummary:
        with self._menu_transaction(write=False):
            totals = self._conn.execute(
                """
                WITH meals AS (
                    SELECT CASE WHEN json_type(payload, '$.total_cost') IS NULL THEN 0.0
                                ELSE json_extract(payload, '$.total_cost') END AS cost,
                           COALESCE(json_extract(payload, '$.servings'), 2) AS servings,
                           COALESCE(json_extract(payload, '$.total_calories'), 0) AS calories
                    FROM cooking_logs WHERE openid = ? AND json_valid(payload)
                )
                SELECT COUNT(*) AS meals, COALESCE(SUM(cost), 0.0) AS spent,
                       COALESCE(SUM(MAX(cost * 2.1, servings * 28.0) - cost), 0.0) AS saved,
                       COALESCE(AVG(calories), 0.0) AS calories
                FROM meals WHERE cost BETWEEN 0.0 AND ?
                """,
                (openid, MAX_COOKING_LOG_COST),
            ).fetchone()
            raw_log_rows = self._conn.execute(
                "SELECT id, payload, created_at FROM cooking_logs WHERE openid = ? ORDER BY id DESC LIMIT 200",
                (openid,),
            ).fetchall()
            calibrated_count = self._conn.execute("SELECT COUNT(*) FROM price_observations WHERE openid = ?", (openid,)).fetchone()[0]
            fridge_count = self._conn.execute(
                """
                SELECT COUNT(*) FROM fridge_items
                WHERE amount > 0 AND (
                    (openid = ? AND menu_id IS NULL)
                    OR menu_id = (SELECT id FROM collab_menus WHERE owner_openid = ? AND is_default = 1)
                )
                """,
                (openid, openid),
            ).fetchone()[0]
        logs: list[CookingLog] = []
        for r in raw_log_rows:
            data = json.loads(r["payload"])
            try:
                logs.append(CookingLog(id=r["id"], created_at=r["created_at"], **data))
            except ValidationError:
                continue
        total_meals = totals["meals"]
        saved = round(totals["saved"], 2)
        ranks = ((500, "家庭省钱CEO"), (200, "精明主厨"), (50, "社区省钱达人"))
        rank = next((title for minimum, title in ranks if saved >= minimum), "精打细算新手")
        milestones = (
            ("first_cook", "🔥", "首次开火", "完成首次下厨打卡", total_meals, 1, "次"),
            ("saved_100", "💰", "省钱破百", "累计比外卖省满 100 元", saved, 100, "元"),
            ("savings_ceo", "🏆", "省钱CEO", "累计比外卖省满 500 元", saved, 500, "元"),
            ("price_hunter", "🔍", "比价猎手", "录入 3 条实测菜价", calibrated_count, 3, "条"),
            ("zero_waste", "🥬", "零浪费管家", "冰箱在库食材达到 3 项", fridge_count, 3, "项"),
            ("regular_cook", "🍳", "坚持自炊", "累计完成 7 次下厨打卡", total_meals, 7, "次"),
        )
        badges = [
            SavingsBadge(id=id_, icon=icon, title=title, desc=desc, unlocked=current >= target, progress_text=f"{min(current, target):g}/{target}{unit}")
            for id_, icon, title, desc, current, target, unit in milestones
        ]
        return CookingLogSummary(
            total_meals=total_meals,
            total_spent=round(totals["spent"], 2),
            estimated_takeout_saved=saved,
            avg_calories_per_meal=round(totals["calories"]),
            logs=logs,
            rank_title=rank,
            calibrated_prices_count=calibrated_count,
            fridge_items_count=fridge_count,
            share_summary_text=f"我在「晚饭吃啥」累计开饭 {total_meals} 次，买菜比价+自炊比外卖立省 ¥{saved:.2f}，解锁「{rank}」段位！",
            badges=badges,
        )

    def get_recent_cooked_recipe_ids(self, openid: str = "default", limit: int = 5) -> set[str]:
        logs = self.list_cooking_logs(openid=openid, limit=limit)
        return {rid for log in logs for rid in log.recipe_ids}

    def count_all_cooking_logs(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM cooking_logs").fetchone()
        return int(row["cnt"]) if row else 0

    # ==================== LLM Response Cache ====================

    def _personal_cache_scope(self, cache_key: str, openid: str | None = None) -> tuple[str, str | None]:
        # API requests set the active account. Prompt and location keys can repeat across accounts.
        scope = self.recipe_catalog_scope()
        actor = (scope[0] if openid is None and scope is not None else openid) or None
        return (json.dumps((actor, cache_key), ensure_ascii=False), actor) if actor is not None else (cache_key, None)

    def _llm_cache_scope(self, cache_key: str, openid: str | None) -> tuple[str, str | None]:
        return self._personal_cache_scope(cache_key, openid)

    def get_llm_cache(self, cache_key: str, openid: str | None = None) -> dict[str, Any] | None:
        key, actor = self._llm_cache_scope(cache_key, openid)
        with self._lock:
            row = self._conn.execute(
                "SELECT response_json FROM llm_cache WHERE cache_key = ? AND openid IS ?",
                (key, actor),
            ).fetchone()
        if not row:
            return None
        return json.loads(row["response_json"])

    def set_llm_cache(self, cache_key: str, response_data: dict[str, Any], openid: str | None = None) -> None:
        key, actor = self._llm_cache_scope(cache_key, openid)
        now = _utc_now_iso()
        payload = json.dumps(response_data, ensure_ascii=False)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO llm_cache (cache_key, response_json, created_at, openid)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    response_json = excluded.response_json,
                    created_at = excluded.created_at
                WHERE llm_cache.openid IS excluded.openid
                """,
                (key, payload, now, actor),
            )
            count = self._conn.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
            if count > 500:
                self._conn.execute(
                    """
                    DELETE FROM llm_cache WHERE cache_key IN (
                        SELECT cache_key FROM llm_cache ORDER BY created_at ASC LIMIT ?
                    )
                    """,
                    (min(count - 500, 100),),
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
        with self._lock, self._commit():
            self._conn.execute(
                """
                INSERT INTO kv_settings (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def get_amap_api_key(self) -> str:
        return (
            os.getenv("AMAP_WEB_SERVICE_KEY", "").strip()
            or os.getenv("AMAP_API_KEY", "").strip()
            or (self.get_setting("amap_api_key") or "").strip()
        )

    def set_amap_api_key(self, api_key: str) -> None:
        self.set_setting("amap_api_key", api_key.strip())

    def get_llm_overrides(self) -> dict[str, Any]:
        raw = self.get_setting("llm_config")
        return json.loads(raw) if raw else {}

    def save_llm_overrides(self, config_data: dict[str, Any]) -> None:
        safe_data = {k: v for k, v in config_data.items() if k != "api_key" and v is not None}
        self.set_setting("llm_config", json.dumps(safe_data, ensure_ascii=False))
