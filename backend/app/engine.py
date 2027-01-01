from __future__ import annotations

import json
import math
import re
from bisect import bisect_left
from collections import Counter, OrderedDict, defaultdict, deque
from collections.abc import Iterable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import cached_property, lru_cache
from hashlib import blake2b
from itertools import combinations
from os import fstat
from pathlib import Path
from random import randrange
from statistics import mean, median_low
from threading import Lock
from time import monotonic
from typing import Literal, TypeGuard
from unicodedata import normalize

from pydantic import ValidationError

from app.collector import CHINA_CITIES, _DELIVERY_MINUTES, _city_profile, location_platform_multipliers, resolve_location_context
from app.pricing import (
    INSTANT_PLATFORM_CITIES, PLATFORM_CATEGORY_FACTORS, SHOPPING_PLATFORMS, STANDARD_CITY_NAME, STANDARD_CITY_PLATFORMS,
    _STOCK_GRAMS_PER_PIECE, _SUBSTITUTE_REFERENCES, AffiliatePriceAdapter, IngredientPricing, PackSpec, PriceOverrides, _stock_measure, _unit_info,
    available_on_platform, convert_amount, infer_pack_spec, ingredient_key, ingredient_search_keyword, needs_purchase, resolve_ingredient_pricing,
    resolve_summary_pricing, substitute_ingredients,
)
from app.schemas import (
    BestBuyStrategy, BestValueDishItem, BestValueDishesResponse, BlindBoxRequest, BlindBoxResponse, BlindBoxTheme, BudgetSwapOption, BudgetSwapResponse,
    BuyBatchId, CategoryPlatformWinner, CityPlatformSummary, CityPriceIndexResponse,
    CookingStep, DailyMealPlan, DishCategory, DishCompareRequest, DishCompareResponse, DishCostBreakdown, DishIngredientCost, DishPlatformCompareItem,
    DietaryGoal, DishValueDetails, FreeShippingFiller, FrequentGroceryItem, FrequentGroceryResponse, FridgeItem, GroceryListRequest, GroceryListResponse,
    IngredientItem, LocationContextResponse, MarketBenchmarkItem, MealBudgetOptimizeRequest, MealBudgetOptimizeResponse, MealBudgetSwapItem,
    MealPlanRequest, MealPlanResponse, MergedGroceryItem,
    OrchestratedTimelineResponse, PlanMode, PlannedDish,
    PlatformDishQuote, PlatformRecommendation, PlatformRelayConfig, PriceObservation, PricePlatformId, PriceRadarItem, PriceRadarResponse,
    ProcurementBatch, ProcurementBatchItem, ReadyToCookOption, Recipe, RecipeDetailPlatformRating, RecipeDetailResponse,
    RecommendationSource, ScaledIngredient, ScalingType, ScenePreset, SeasonalHighlightsResponse, ShoppingPlatformId, SourceType, SplitOrderLeg, StepPhase,
    SwapDishRequest, TimelineNode,
    SubstituteSavingsOption, TakeoutComparison, TimelineRequest, WeeklyBudgetSummary, WeeklyDayEstimate, WetMarketBenchmark,
)
from app.store import CacheVersions, MenuValidationError, Store, _food_lru_cache, _fridge_name_key

SEED_PATH = Path(__file__).resolve().parent / "data" / "seed_recipes.json"

SCENE_PRESETS: list[ScenePreset] = [
    ScenePreset(
        id="quick_workday", name="工作日快手", icon="⚡", tagline="25分钟两菜一汤，下班开火不纠结",
        servings=2, meat_ratio=0.5, max_prep_complexity=2, max_cook_complexity=2,
        budget_per_meal=45.0, lunchbox_only=False, preferred_flavors=["快手", "下饭"],
    ),
    ScenePreset(
        id="couple_dinner", name="二人精致晚餐", icon="🕯️", tagline="仪式感拉满的双人精致晚餐",
        servings=2, meat_ratio=0.6, max_prep_complexity=3, max_cook_complexity=3,
        budget_per_meal=88.0, lunchbox_only=False, preferred_flavors=["精致晚餐", "鲜美"],
    ),
    ScenePreset(
        id="lunchbox", name="打工人带饭便当", icon="🍱", tagline="严选耐复热菜品，自动过滤易黄绿叶菜与蒸鱼",
        servings=1, meat_ratio=0.5, max_prep_complexity=2, max_cook_complexity=2,
        budget_per_meal=35.0, lunchbox_only=True, preferred_flavors=["耐复热便当", "下饭"],
    ),
    ScenePreset(
        id="light_fit", name="控卡高蛋白轻食", icon="🥗", tagline="高蛋白低热量，吃饱享瘦无负担",
        servings=1, meat_ratio=0.5, max_prep_complexity=2, max_cook_complexity=2,
        budget_per_meal=45.0, lunchbox_only=False, preferred_flavors=["减脂", "清淡", "高蛋白"],
    ),
    ScenePreset(
        id="clear_fridge", name="清冰箱防浪费", icon="🧊", tagline="优先消耗冰箱临期食材，直减买菜账单",
        servings=2, meat_ratio=0.5, max_prep_complexity=3, max_cook_complexity=3,
        budget_per_meal=40.0, lunchbox_only=False, preferred_flavors=["快手", "下饭"],
    ),
    ScenePreset(
        id="best_value", name="极致省钱性价比", icon="💰", tagline="按本地买菜实付和冰箱库存优选好吃省钱的家常菜",
        servings=2, meat_ratio=0.35, max_prep_complexity=3, max_cook_complexity=3,
        budget_per_meal=35.0, preferred_flavors=["下饭", "快手"],
    ),
    ScenePreset(
        id="solo_quick", name="一人食快手", icon="🥢", tagline="1人份15分钟搞定，不剩菜不浪费",
        servings=1, meat_ratio=0.5, max_prep_complexity=2, max_cook_complexity=2,
        budget_per_meal=22.0, preferred_flavors=["快手", "下饭", "高性价比"],
    ),
]

_DAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
_CATEGORY_FRY_RANK = {DishCategory.VEG: 0, DishCategory.SOUP: 1, DishCategory.STAPLE: 1, DishCategory.MIXED: 2, DishCategory.MEAT: 3}
_CHINA_TIME = timezone(timedelta(hours=8))
_SOY = re.compile(r"豆腐|豆干|香干|豆皮|豆浆|豆制品|腐竹|千张|百叶|大豆|黄豆|豆豉|毛豆|素鸡|豆花|豆奶|味噌|腐乳")
_SUGARY_OR_STARCHY = re.compile(r"可乐|冰糖|土豆|马铃薯|粉丝|粉条|淀粉糊|水淀粉")
_SPICY_FLAVORS = ("辣", "川香", "泡菜", "椒麻")
_SPICY_RECIPE_HINTS = (*_SPICY_FLAVORS, "麻婆", "剁椒", "泡椒")
_SPICY_INGREDIENTS = re.compile(r"辣|剁椒|泡椒|野山椒|螺丝椒|尖椒|豆瓣酱|二荆条|朝天椒|线椒|小米椒|红油")
_DIETARY_GOAL_TAGS = {"low_carb": "控糖低碳", "gentle_family": "老少皆宜"}
_BLIND_BOX_LABELS: dict[BlindBoxTheme, str] = {
    "budget_challenge": "预算省钱挑战",
    "quick_15m": "15分钟极速开饭",
    "high_protein": "高蛋白轻食局",
    "xiaohongshu_hot": "小红书爆款盲盒",
    "fridge_clear": "冰箱清仓盲盒",
}


_SEASONAL_PRODUCE_NAMES = {"猪精肋排": "排骨", "嫩豆腐": "豆腐", "鲜香菇": "香菇", "肥牛卷": "肥牛"}


@dataclass(frozen=True)
class _Season:
    name: str
    icon: str
    tagline: str
    dish_tag: str
    produce_names: tuple[str, ...]

    @cached_property
    def produce_keys(self) -> frozenset[str]:
        return frozenset(ingredient_key(name) for name in self.produce_names)

    def includes(self, canonical_name: str) -> bool:
        return _canonical_key(_SEASONAL_PRODUCE_NAMES.get(canonical_name, canonical_name)) in self.produce_keys


_SEASONS = (
    _Season(
        "冬季", "❄️", "白萝卜、包菜和排骨，炖一锅热乎家常菜", "冬季应季平价",
        ("白萝卜", "娃娃菜", "包菜", "土豆", "胡萝卜", "莲藕", "冬瓜", "香菇", "金针菇", "白玉菇", "排骨", "五花肉", "肥牛", "豆腐"),
    ),
    _Season(
        "春季", "🌱", "韭菜、菜心和鲜虾，春天鲜嫩正当时", "春季鲜嫩应季",
        ("韭菜", "菜心", "油麦菜", "生菜", "荷兰豆", "菠菜", "鲜虾", "虾仁", "豆腐"),
    ),
    _Season(
        "夏季", "☀️", "丝瓜、黄瓜和番茄，凉拌快炒都清爽", "夏季清爽应季",
        ("丝瓜", "黄瓜", "茄子", "番茄", "豆角", "冬瓜", "青椒", "螺丝椒", "苦瓜"),
    ),
    _Season(
        "秋季", "🍂", "莲藕、玉米和香菇，煲汤鲜甜润燥", "秋季润燥应季",
        ("莲藕", "胡萝卜", "花菜", "杏鲍菇", "土豆", "玉米", "甜玉米", "包菜", "香菇"),
    ),
)


def _season_for_month(month: int | None = None) -> _Season:
    month = datetime.now(_CHINA_TIME).month if month is None else month
    return _SEASONS[(month % 12) // 3]


class LocatedSwapDishRequest(SwapDishRequest):
    city: str | None = None
    poi_name: str | None = None
    district: str | None = None
    lat: float | None = None
    lng: float | None = None


def _catalog_recipe(recipe: Recipe) -> Recipe:
    if recipe.catalog_category.strip():
        return recipe
    if recipe.category == DishCategory.SOUP:
        category = "暖心汤羹"
    elif recipe.category == DishCategory.STAPLE or recipe.name.endswith(("炒饭", "焖饭", "盖饭", "拌面", "炒面", "汤面", "粥")):
        category = "主食面饭"
    elif any(i.category == "水产海鲜" and not i.is_optional and not i.is_pantry_staple for i in recipe.ingredients):
        category = "水产海鲜"
    elif any(s.phase == StepPhase.ACTIVE_FRY for s in recipe.steps) and sum(s.duration_minutes for s in recipe.steps) <= 15 and (
        recipe.category in {DishCategory.MEAT, DishCategory.MIXED} or any(word in recipe.name for word in ("小炒", "快炒"))
    ):
        category = "快手小炒"
    elif recipe.category in {DishCategory.MEAT, DishCategory.MIXED}:
        category = "荤菜硬菜"
    else:
        category = "时令素菜"
    return recipe.model_copy(update={"catalog_category": category})


def _source_label(recipe: Recipe) -> str:
    return recipe.source_label or ("私房菜" if recipe.source_type == SourceType.PRIVATE else "精选家常")


type _SeedKey = tuple[Path, int, int, int, int]
type _CatalogScope = tuple[str, str | None] | None


class _SeedChanged(Exception):
    pass


@lru_cache(maxsize=2)
def _parse_seed_recipes(key: _SeedKey, season_name: str) -> tuple[Recipe, ...]:
    path, inode, ctime_ns, mtime_ns, size = key
    with path.open("rb") as handle:
        before = fstat(handle.fileno())
        raw = handle.read()
        after = fstat(handle.fileno())
    if any((stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size) != (inode, ctime_ns, mtime_ns, size) for stat in (before, after)):
        raise _SeedChanged
    recipes = (_catalog_recipe(Recipe.model_validate(entry)) for entry in json.loads(raw))
    return tuple(rate_recipe(recipe.model_copy(update={"source_label": _source_label(recipe)})) for recipe in recipes)


def _seed_catalog() -> tuple[_SeedKey, tuple[Recipe, ...]]:
    season_name = _season_for_month().name
    while True:
        path = SEED_PATH
        stat = path.stat()
        key = (path, stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size)
        try:
            return key, _parse_seed_recipes(key, season_name)
        except _SeedChanged:
            continue


def _load_seed_recipes() -> list[Recipe]:
    return [recipe.model_copy(deep=True) for recipe in _seed_catalog()[1]]


class _LRUCache[T]:
    def __init__(self, maxsize: int, ttl: float = math.inf) -> None:
        self._maxsize = maxsize
        self._ttl = ttl
        self._lock = Lock()
        self._entries: OrderedDict[tuple[object, ...], tuple[float, T]] = OrderedDict()
        self._next_expiry = math.inf

    def _prune(self, now: float) -> None:
        if now >= self._next_expiry:
            self._entries = OrderedDict((key, entry) for key, entry in self._entries.items() if entry[0] > now)
            self._next_expiry = min((entry[0] for entry in self._entries.values()), default=math.inf)

    def get(self, key: tuple[object, ...]) -> T | None:
        with self._lock:
            self._prune(monotonic())
            entry = self._entries.get(key)
            if entry is None:
                return None
            self._entries.move_to_end(key)
            return entry[1]

    def put(self, key: tuple[object, ...], value: T) -> None:
        with self._lock:
            now = monotonic()
            self._prune(now)
            expires = now + self._ttl
            self._next_expiry = min(self._next_expiry, expires)
            self._entries[key] = (expires, value)
            self._entries.move_to_end(key)
            if len(self._entries) > self._maxsize:
                self._entries.popitem(last=False)


_public_catalog_cache = _LRUCache[tuple[Recipe, ...]](maxsize=2, ttl=300)
_recipe_catalog_cache = _LRUCache[tuple[Recipe, ...]](maxsize=6, ttl=120)
_SCORE_CACHE = _LRUCache[DishValueDetails](maxsize=2048, ttl=300)
_best_value_cache = _LRUCache[BestValueDishesResponse](maxsize=12, ttl=60)
_budget_swap_cache = _LRUCache[BudgetSwapResponse](maxsize=16, ttl=60)
_price_radar_cache = _LRUCache[PriceRadarResponse](maxsize=16, ttl=60)
_city_price_index_cache = _LRUCache[CityPriceIndexResponse](maxsize=16, ttl=60)


def _catalog_from_snapshot(
    store: Store, seed_key: _SeedKey, seed: tuple[Recipe, ...], versions: CacheVersions | None, scope: _CatalogScope,
) -> tuple[Recipe, ...]:
    public_key = catalog_key = None
    base = None
    if versions is not None:
        public_key = (store.db_path, store.cache_identity, seed_key, versions.public_recipe_version, _season_for_month().name)
        menu_version = versions.menu_scope_version if scope is not None and scope[1] is not None else None
        catalog_key = (*public_key, versions.private_recipe_version, scope, menu_version)
        cached = _recipe_catalog_cache.get(catalog_key)
        if cached is not None:
            return cached
        base = _public_catalog_cache.get(public_key)

    if base is None:
        by_id = {recipe.id: recipe for recipe in seed}
        for synced in store.list_synced_recipes():
            if synced.id not in by_id:
                by_id[synced.id] = rate_recipe(_catalog_recipe(synced))
        base = tuple(by_id.values())
        if public_key is not None:
            _public_catalog_cache.put(public_key, base)

    custom_recipes = []
    if scope is None:
        custom_recipes = store.list_custom_recipes()
    elif scope[0]:
        custom_recipes = store.list_custom_recipes(scope[0], menu_id=scope[1])
    if custom_recipes:
        by_id = {recipe.id: recipe for recipe in base}
        for custom in custom_recipes:
            if custom.id not in by_id:
                item = _catalog_recipe(custom).model_copy(update={"source_label": custom.source_label or "私房菜"})
                by_id[custom.id] = rate_recipe(item)
        base = tuple(by_id.values())
    if catalog_key is not None:
        _recipe_catalog_cache.put(catalog_key, base)
    return base


def _recipe_catalog(store: Store | None = None) -> tuple[Recipe, ...]:
    """Borrow catalog models within the engine. Returned API models must own any mutable fields they expose."""
    seed_key, seed = _seed_catalog()
    if store is None:
        return seed
    with store.read_cache_snapshot() as versions:
        return _catalog_from_snapshot(store, seed_key, seed, versions, store.recipe_catalog_scope())


def get_all_recipes(store: Store | None = None) -> list[Recipe]:
    return [recipe.model_copy(deep=True) for recipe in _recipe_catalog(store)]


def _norm_kw(raw: str) -> str:
    return _fridge_name_key(raw)


_STOCK_KEY_ALIASES = {"葱": "小葱", "姜": "生姜", "蒜": "大蒜子"}


@_food_lru_cache(maxsize=2048)
def _canonical_key(name: str, ingredient_id: str | None = None) -> str:
    return ingredient_key(name, ingredient_id)


@_food_lru_cache(maxsize=2048)
def _stock_key(name: str, ingredient_id: str | None = None) -> str:
    key = _canonical_key(_norm_kw(name), ingredient_id)
    return _STOCK_KEY_ALIASES.get(key, key)


@_food_lru_cache(maxsize=256)
def _unit_info_cached(unit: str) -> tuple[str, int]:
    return _unit_info(unit)


@_food_lru_cache(maxsize=2048)
def _stock_measure_cached(canonical: str, unit: str) -> tuple[str, int]:
    return _stock_measure(canonical, unit)


def _untracked_pantry(pantry: list[str], fridge_items: list[FridgeItem]) -> set[str]:
    return {_stock_key(name) for name in pantry if name.strip()} - {_stock_key(item.name) for item in fridge_items}


def _matches_any(name: str, keywords: Sequence[str]) -> bool:
    for raw in keywords:
        kw = _norm_kw(raw)
        if kw and (kw in name or name in kw):
            return True
    return False


def _scale_factor(scaling_type: ScalingType, r: float) -> float:
    if scaling_type == ScalingType.LINEAR:
        return r ** 0.92
    if scaling_type == ScalingType.STEP:
        return 1.0 if r <= 1.0 else (1.5 if r <= 1.5 else (2.0 if r <= 2.5 else 2.5))
    return 1.0 + 0.65 * math.log(r) if r >= 1.0 else max(0.65, r)


def _core_coverage(ingredients: list[ScaledIngredient], stocked_amounts: list[float]) -> tuple[float, list[str], int]:
    covered = total = 0.0
    missing: list[str] = []
    unstocked = 0
    for ingredient, stocked in zip(ingredients, stocked_amounts):
        needed = ingredient.scaled_amount
        if ingredient.is_pantry_staple or ingredient.is_optional or needed <= 0:
            continue
        weight = ingredient.estimated_cost or 1.0
        total += weight
        covered += weight * (stocked / needed)
        if stocked < needed:
            if stocked:
                missing.append(f"{ingredient.name}差{needed - stocked:g}{ingredient.unit}")
            else:
                unstocked += 1
                missing.append(f"缺{ingredient.name}{needed:g}{ingredient.unit}")
    return min(1.0, covered / total) if total else 0.0, missing, unstocked


@dataclass(slots=True)
class _LiteIngredient:
    ingredient_id: str
    name: str
    category: str
    amount: float
    unit: str
    scaling_type: ScalingType
    is_optional: bool
    is_pantry_staple: bool
    substitutes: list[str]
    ref_price_per_unit: float
    scaled_amount: float
    estimated_cost: float
    in_fridge: bool = False

    def to_model(self, *, in_fridge: bool | None = None) -> ScaledIngredient:
        return ScaledIngredient.model_construct(
            ingredient_id=self.ingredient_id, name=self.name, category=self.category, amount=self.amount,
            unit=self.unit, scaling_type=self.scaling_type, is_optional=self.is_optional,
            is_pantry_staple=self.is_pantry_staple, substitutes=list(self.substitutes) if self.substitutes else [],
            ref_price_per_unit=self.ref_price_per_unit, scaled_amount=self.scaled_amount,
            estimated_cost=self.estimated_cost, in_fridge=self.in_fridge if in_fridge is None else in_fridge,
        )


@dataclass(slots=True)
class _LiteDish:
    recipe: Recipe
    recipe_id: str
    name: str
    cuisine: str
    category: DishCategory
    source_type: SourceType
    taste_score: float
    prep_complexity: int
    cook_complexity: int
    lunchbox_friendly: bool
    flavor_tags: list[str]
    servings: int
    estimated_dish_cost: float
    total_calories: int
    total_time_minutes: float
    use_ready_to_cook: bool
    ready_to_cook: ReadyToCookOption | None
    catalog_category: str
    source_url: str | None
    source_label: str
    ingredients: list[_LiteIngredient]
    steps: list[CookingStep]
    fridge_coverage_ratio: float = 0.0
    estimated_protein_grams: float = 0.0
    dietary_tags: list[str] = field(default_factory=list)
    cheapest_dish_cost: float | None = None


def _scale_recipe_lite(
    recipe: Recipe,
    servings: int,
    city_tier_factor: float = 1.0,
    price_overrides: PriceOverrides | None = None,
) -> _LiteDish:
    """Fast dataclass scaling for candidate ranking/scoring without Pydantic construction overhead."""
    r = servings / recipe.base_servings
    scaled_ings: list[_LiteIngredient] = []
    dish_cost = 0.0
    for ing in recipe.ingredients:
        _, unit_factor = _unit_info_cached(ing.unit)
        amt = round(ing.amount * _scale_factor(ing.scaling_type, r) * unit_factor, 1) / unit_factor
        cost = round(amt * ing.ref_price_per_unit * city_tier_factor, 2)
        if price_overrides:
            pricing = resolve_summary_pricing(ing, amt, city_tier_factor, price_overrides)
            if pricing.price_source == "user_calibrated":
                cost = round(amt * pricing.unit_price, 2)
        if not ing.is_pantry_staple:
            dish_cost += cost
        scaled_ings.append(_LiteIngredient(
            ing.ingredient_id, ing.name, ing.category, ing.amount, ing.unit, ing.scaling_type,
            ing.is_optional, ing.is_pantry_staple, ing.substitutes, ing.ref_price_per_unit, amt, cost, False,
        ))
    raw_minutes = round(sum(s.duration_minutes for s in recipe.steps), 1)
    dish = _LiteDish(
        recipe=recipe, recipe_id=recipe.id, name=recipe.name, cuisine=recipe.cuisine, category=recipe.category,
        source_type=recipe.source_type, taste_score=recipe.taste_score,
        prep_complexity=recipe.prep_complexity, cook_complexity=recipe.cook_complexity,
        lunchbox_friendly=recipe.lunchbox_friendly, flavor_tags=recipe.flavor_tags,
        servings=servings, estimated_dish_cost=round(dish_cost, 2),
        total_calories=round(recipe.calories_per_base_serving * servings),
        total_time_minutes=raw_minutes, use_ready_to_cook=False, ready_to_cook=recipe.ready_to_cook,
        catalog_category=recipe.catalog_category if recipe.catalog_category.strip() else _catalog_recipe(recipe).catalog_category,
        source_url=recipe.source_url, source_label=_source_label(recipe),
        ingredients=scaled_ings, steps=recipe.steps,
    )
    dish.estimated_protein_grams = _estimate_dish_protein(dish)  # type: ignore[arg-type]
    dish.dietary_tags = _dietary_tags(dish)  # type: ignore[arg-type]
    return dish


def _materialize_dish(
    lite: _LiteDish,
    *,
    stocked_amounts: list[float],
    net_cost: float,
    used: list[str],
    reasons: list[str],
    coverage: float,
    missing_core: list[str],
    value: DishValueDetails | None = None,
) -> PlannedDish:
    recipe = lite.recipe
    servings = lite.servings
    wok_warning = (
        f"当前 {servings} 人份食材量较大，建议「{recipe.name}」分两锅猛火快炒以保持锅气。"
        if servings >= 5 and any(s.phase == StepPhase.ACTIVE_FRY for s in recipe.steps)
        else None
    )
    ingredients = [
        ing.to_model(in_fridge=(matched > 0 and matched >= ing.scaled_amount))
        for ing, matched in zip(lite.ingredients, stocked_amounts)
    ]
    dish = PlannedDish.model_construct(
        value_score=value.value_score if value is not None else 0.0,
        value_label=value.value_label if value is not None else "",
        cheapest_platform_id=value.cheapest_platform_id if value is not None else None,
        cheapest_platform_name=value.cheapest_platform_name if value is not None else "",
        cheapest_dish_cost=value.cheapest_dish_cost if value is not None else None,
        social_ratings=[r.model_copy() for r in value.social_ratings] if value is not None else [],
        estimated_protein_grams=value.estimated_protein_grams if value is not None else lite.estimated_protein_grams,
        protein_per_rmb=value.protein_per_rmb if value is not None else 0.0,
        dietary_tags=list(value.dietary_tags) if value is not None else list(lite.dietary_tags),
        seasonal_tag=value.seasonal_tag if value is not None else "",
        recipe_id=lite.recipe_id, name=lite.name, cuisine=lite.cuisine, category=lite.category,
        source_type=lite.source_type, taste_score=lite.taste_score,
        prep_complexity=lite.prep_complexity, cook_complexity=lite.cook_complexity,
        lunchbox_friendly=lite.lunchbox_friendly, flavor_tags=list(lite.flavor_tags),
        servings=servings, estimated_dish_cost=round(net_cost, 2),
        total_calories=lite.total_calories, total_time_minutes=lite.total_time_minutes,
        use_ready_to_cook=False,
        ready_to_cook=recipe.ready_to_cook.model_copy(deep=True) if recipe.ready_to_cook is not None else None,
        wok_warning=wok_warning, family_tip=recipe.family_tip, tips=recipe.tips,
        fridge_matched_items=list(dict.fromkeys(used)),
        ingredients=ingredients, steps=[s.model_copy() for s in recipe.steps],
        catalog_category=lite.catalog_category, source_url=lite.source_url, source_label=lite.source_label,
        fridge_coverage_ratio=coverage, missing_core_ingredients=missing_core, recommend_reasons=reasons,
    )
    return dish


def _scale_recipe(
    recipe: Recipe,
    servings: int,
    city_tier_factor: float = 1.0,
    use_ready_to_cook: bool = False,
    pantry_ingredients: list[str] | None = None,
    price_overrides: PriceOverrides | None = None,
) -> PlannedDish:
    pantry_kws = tuple(kw for raw in pantry_ingredients if (kw := _norm_kw(raw))) if pantry_ingredients else ()
    r = servings / recipe.base_servings
    scaled_ings: list[ScaledIngredient] = []
    fridge_matched: list[str] = []

    for ing in recipe.ingredients:
        _, unit_factor = _unit_info_cached(ing.unit)
        amt = round(ing.amount * _scale_factor(ing.scaling_type, r) * unit_factor, 1) / unit_factor
        in_fridge = bool(pantry_kws) and any(kw in ing.name or ing.name in kw for kw in pantry_kws)
        cost = round(amt * ing.ref_price_per_unit * city_tier_factor, 2)
        if price_overrides:
            pricing = resolve_summary_pricing(ing, amt, city_tier_factor, price_overrides)
            if pricing.price_source == "user_calibrated":
                cost = round(amt * pricing.unit_price, 2)
        if in_fridge and ing.name not in fridge_matched:
            fridge_matched.append(ing.name)
        scaled_ings.append(ScaledIngredient.model_construct(
            ingredient_id=ing.ingredient_id, name=ing.name, category=ing.category, amount=ing.amount,
            unit=ing.unit, scaling_type=ing.scaling_type, is_optional=ing.is_optional,
            is_pantry_staple=ing.is_pantry_staple, substitutes=list(ing.substitutes) if ing.substitutes else [],
            ref_price_per_unit=ing.ref_price_per_unit, scaled_amount=amt, estimated_cost=cost, in_fridge=in_fridge,
        ))

    rtc_active = bool(use_ready_to_cook and recipe.ready_to_cook is not None)
    raw_minutes = round(sum(s.duration_minutes for s in recipe.steps), 1)
    if rtc_active and recipe.ready_to_cook is not None:
        dish_cost = round(recipe.ready_to_cook.estimated_price * max(1.0, r) * city_tier_factor, 2)
        total_minutes = round(max(3.0, raw_minutes - recipe.ready_to_cook.saves_minutes), 1)
    else:
        dish_cost = round(sum(i.estimated_cost for i in scaled_ings if not i.is_pantry_staple and not i.in_fridge), 2)
        total_minutes = raw_minutes

    coverage, missing_core, _ = _core_coverage(scaled_ings, [i.scaled_amount if i.in_fridge else 0.0 for i in scaled_ings])
    wok_warning = (
        f"当前 {servings} 人份食材量较大，建议「{recipe.name}」分两锅猛火快炒以保持锅气。"
        if servings >= 5 and any(s.phase == StepPhase.ACTIVE_FRY for s in recipe.steps)
        else None
    )
    dish = PlannedDish.model_construct(
        value_score=0.0, value_label="", cheapest_platform_id=None, cheapest_platform_name="",
        cheapest_dish_cost=None, social_ratings=[], estimated_protein_grams=0.0, protein_per_rmb=0.0,
        dietary_tags=[], seasonal_tag="",
        recipe_id=recipe.id, name=recipe.name, cuisine=recipe.cuisine, category=recipe.category,
        source_type=recipe.source_type, taste_score=recipe.taste_score,
        prep_complexity=recipe.prep_complexity, cook_complexity=recipe.cook_complexity,
        lunchbox_friendly=recipe.lunchbox_friendly, flavor_tags=recipe.flavor_tags,
        servings=servings, estimated_dish_cost=dish_cost,
        total_calories=round(recipe.calories_per_base_serving * servings),
        total_time_minutes=total_minutes, use_ready_to_cook=rtc_active,
        ready_to_cook=recipe.ready_to_cook, wok_warning=wok_warning,
        family_tip=recipe.family_tip, tips=recipe.tips,
        fridge_matched_items=fridge_matched, ingredients=scaled_ings, steps=recipe.steps,
        catalog_category=recipe.catalog_category if recipe.catalog_category.strip() else _catalog_recipe(recipe).catalog_category,
        source_url=recipe.source_url, source_label=_source_label(recipe),
        fridge_coverage_ratio=coverage, missing_core_ingredients=missing_core, recommend_reasons=[],
    )
    dish.estimated_protein_grams = _estimate_dish_protein(dish)
    dish.dietary_tags = _dietary_tags(dish)
    return dish


def _copy_recipe_fields(dish: Recipe | PlannedDish) -> dict:
    """Own mutable fields borrowed from cached catalog recipes without deep-copying the whole response."""
    return {
        "flavor_tags": list(dish.flavor_tags),
        "steps": [step.model_copy() for step in dish.steps],
        "ready_to_cook": dish.ready_to_cook.model_copy(deep=True) if dish.ready_to_cook is not None else None,
        "ingredients": [ing.model_copy(update={"substitutes": list(ing.substitutes)}) for ing in dish.ingredients],
        "social_ratings": [rating.model_copy() for rating in dish.social_ratings],
        "dietary_tags": list(dish.dietary_tags),
    }


def _detach_dish(dish: PlannedDish) -> PlannedDish:
    return dish.model_copy(update={
        **_copy_recipe_fields(dish),
        "fridge_matched_items": list(dish.fridge_matched_items),
        "missing_core_ingredients": list(dish.missing_core_ingredients),
        "recommend_reasons": list(dish.recommend_reasons),
    })


def scale_recipe(
    recipe: Recipe,
    servings: int,
    city_tier_factor: float = 1.0,
    use_ready_to_cook: bool = False,
    pantry_ingredients: list[str] | None = None,
    price_overrides: PriceOverrides | None = None,
) -> PlannedDish:
    dish = _scale_recipe(recipe, servings, city_tier_factor, use_ready_to_cook, pantry_ingredients, price_overrides)
    stocked = [ing.scaled_amount if ing.in_fridge else 0.0 for ing in dish.ingredients]
    prices = _ShoppingPrices(city_tier_factor, None, price_overrides or {}, [])
    return _detach_dish(dish.model_copy(update=dict(_dish_value(dish, stocked, prices)[0])))


_VALUE_FIELDS = frozenset(DishValueDetails.model_fields)


def rate_recipe(recipe: Recipe) -> Recipe:
    # Do not trust ratings submitted with a private recipe or reuse them across
    # edits. The key excludes derived fields so a rated catalog entry also hits.
    raw = recipe.model_dump_json(exclude=_VALUE_FIELDS)
    key = (blake2b(raw.encode(), digest_size=16).digest(), _season_for_month().name)
    value = _SCORE_CACHE.get(key)
    if value is None:
        dish = scale_recipe(recipe, recipe.base_servings)
        value = DishValueDetails(**{name: getattr(dish, name) for name in _VALUE_FIELDS})
        _SCORE_CACHE.put(key, value)
    return recipe.model_copy(update={
        **dict(value),
        "social_ratings": [rating.model_copy() for rating in value.social_ratings],
        "dietary_tags": list(value.dietary_tags),
    })


# Keep allergen derivatives separate from _SOY, which also estimates protein and prices.
SOY_AVOID_TERMS = (
    "大豆", "黄豆", "豆制品", "大豆蛋白", "豆腐", "豆干", "香干", "腐竹", "豆皮", "豆浆", "豆奶", "豆花", "千张",
    "素鸡", "素鸭", "素肉", "毛豆", "酱油", "生抽", "老抽", "豉油", "豆豉", "豆瓣酱", "味噌", "腐乳", "百叶", "纳豆", "豆油",
)
MUSHROOM_AVOID_TERMS = (
    "蘑菇", "香菇", "花菇", "冬菇", "口蘑", "金针菇", "平菇", "杏鲍菇", "白玉菇", "蟹味菇", "海鲜菇",
    "鸡腿菇", "茶树菇", "双孢菇", "白蘑菇", "菌菇", "猴头菇", "羊肚菌", "鹿茸菇",
)
SEAFOOD_AVOID_TERMS = (
    "蚝油", "瑶柱", "干贝", "鲍鱼", "蛤蜊", "虾仁", "虾皮", "虾酱", "海米", "开洋", "虾", "蟹", "鱼", "贝",
    "生蚝", "牡蛎", "扇贝", "青口", "海虹", "贻贝", "蛤", "花甲", "螺", "蚬", "蚌", "鱿鱼", "章鱼", "墨鱼",
    "八爪", "乌贼", "海参", "海鲜", "带鱼", "鲈鱼", "三文鱼", "柴鱼", "木鱼花", "海带", "紫菜", "蛏", "蛏子",
    "海蜇", "鱼露", "蚝", "鱿", "鲍", "鳗", "鳝", "鳕", "鲈", "鲫", "鲷", "鲳", "鳊", "鳜", "鳙",
    "石斑", "龙利", "多宝", "比目", "罗非", "凤尾", "竹荚",
)
_SEAFOOD = re.compile("|".join(SEAFOOD_AVOID_TERMS))
_NON_MEAT_NAMES = re.compile(
    r"植物蛋白|大豆蛋白|鱼香(?=肉丝|茄子|鸡蛋|豆腐|鸡丝|藕片|杏鲍菇|汁|酱)|牛心(?=包菜)|杏鲍(?=菇)|海鲜菇|鸡毛菜|鱼腥草|贝贝南瓜|蟹味菇|鸡腿菇|鸡枞菌|牛油果|素鸡肉?|素鸭肉?|素肉|素鹅肉?|蛋黄果|鸡蛋果|"
    r"椰奶(?!酪|油|茶|粉|昔|盖|精|皮|腐|片)|"
    r"(?<!土)(?<!红)(?<!绿)(?<!白)(?<!芸)(?<!鹰嘴)(?<!扁)(?<!毛)(?<!豌)(?<!四季)(?<!刀)(?<!豇)(?<!蚕)(?<!纳)豆奶(?!酪|油|茶|粉|昔|盖|精|皮|腐|片)|"
    r"燕麦奶(?!酪|油|茶|粉|昔|盖|精|皮|腐|片)|羊肚菌|猴头菇|鹿茸菇"
)
_DAIRY = re.compile(
    r"牛奶|鲜奶|纯奶|纯牛奶|鲜牛奶|牛乳|鲜牛乳|纯牛乳|巴氏(?:杀菌)?乳|调制乳|发酵乳|酸乳|酸奶|优酪乳|优格|酪乳|"
    r"奶酪|乳酪|干酪|再制干酪|芝士|起司|起士|吉士|黄油|酥油(?!条|炸)|奶油|淡奶油|稀奶油|鲜奶油|炼乳|炼奶|淡奶|"
    r"奶粉|乳粉|乳清|酪蛋白|奶皮|奶豆腐|奶片|奶砖|奶昔|奶盖|奶精|奶酥|奶冻|奶黄|乳脂|凝乳|含乳饮料|乳饮料|乳酸菌"
)
_ANIMAL_PARTS = frozenset(("鱼", "虾", "蟹", "贝", "鲍", "肉", "鹅", "鹿", "猴", "奶", "牛油", "鸡腿", "蛋黄"))
_ANIMAL_GROUPS = frozenset(("猪", "牛", "羊", "鸡", "鸭", "蛋", "奶", "水产", "内脏"))
_ANIMAL_BROTH = re.compile(r"骨汤|骨头汤|肉汤|鸡汤|鸭汤|鸡油|牛油")
_NUTS = re.compile(r"花生|核桃|腰果|杏仁|巴旦木|松子|开心果|榛子|夏威夷果|碧根果|芝麻|坚果")
_MUSHROOMS = re.compile("|".join(MUSHROOM_AVOID_TERMS))
_OFFAL = re.compile(r"猪肝|鸡肝|鸭肝|鹅肝|猪肚|牛肚|毛肚|肥肠|大肠|猪腰|腰花|鸭肠|鸡胗|鸭胗|鸭血|猪血|内脏")
_COMPOUND_AVOIDS: dict[str, tuple[str, ...]] = {
    "葱姜蒜": ("葱", "姜", "蒜"),
    "葱蒜": ("葱", "蒜"),
    "葱姜": ("葱", "姜"),
    "姜蒜": ("姜", "蒜"),
    "鱼虾": ("鱼", "虾"),
    "虾蟹": ("虾", "蟹"),
    "牛羊": ("牛肉", "羊肉"),
    "猪牛": ("猪肉", "牛肉"),
}
_EXCLUSION_GROUPS = {
    "猪肉": "猪", "猪": "猪", "鸡肉": "鸡", "鸡": "鸡", "牛肉": "牛", "牛": "牛",
    "羊肉": "羊", "羊": "羊", "鸭肉": "鸭", "鸭": "鸭",
    "鸡蛋": "蛋", "蛋": "蛋", "蛋类": "蛋",
    "海鲜": "水产", "水产": "水产", "水产海鲜": "水产",
    "大豆": "豆制品", "黄豆": "豆制品", "大豆蛋白": "豆制品", "豆制品": "豆制品",
    "辣": "辣", "辣椒": "辣", "不吃辣": "辣", "忌辣": "辣", "麻辣": "辣", "香辣": "辣", "微辣": "辣", "酸辣": "辣", "鲜辣": "辣",
    "牛奶": "奶", "奶制品": "奶", "乳制品": "奶",
    "坚果": "坚果",
    "蘑菇": "菌菇", "菌菇": "菌菇",
    "内脏": "内脏",
    "全素": "全素", "纯素": "全素", "素食": "全素",
}
_DIETARY_EXCLUSION_PATTERNS: dict[str, re.Pattern[str]] = {
    "水产": _SEAFOOD,
    "豆制品": re.compile("|".join(SOY_AVOID_TERMS)),
    "辣": _SPICY_INGREDIENTS,
    "奶": _DAIRY,
    "坚果": _NUTS,
    "菌菇": _MUSHROOMS,
    "内脏": _OFFAL,
}


@_food_lru_cache(maxsize=256)
def _compile_exclusions(excluded: tuple[str, ...]) -> tuple[frozenset[str], tuple[str, ...], frozenset[str]]:
    raw_ids = frozenset(raw for raw in excluded if raw)
    terms: list[str] = []
    seen_terms: set[str] = set()
    groups: set[str] = set()
    for raw in excluded:
        keyword = "".join(normalize("NFKC", raw).split()).casefold()
        if not keyword:
            continue
        expanded = _COMPOUND_AVOIDS.get(keyword, (keyword,))
        for part in expanded:
            for term in (part, _norm_kw(part), _canonical_key(part)):
                if term and term not in seen_terms:
                    seen_terms.add(term)
                    terms.append(term)
                    if group := _EXCLUSION_GROUPS.get(term):
                        groups.add(group)
    return raw_ids, tuple(terms), frozenset(groups)


@_food_lru_cache(maxsize=2048)
def _ingredient_food_forms(name: str) -> tuple[frozenset[str], tuple[str, ...]]:
    original = "".join(normalize("NFKC", name).split()).casefold()
    names = frozenset(filter(None, (original, _norm_kw(original), _canonical_key(original))))
    foods = tuple(dict.fromkeys(_NON_MEAT_NAMES.sub("", n) for n in names))
    return names, foods


def _is_excluded(recipe: Recipe, excluded: list[str]) -> bool:
    if not excluded:
        return False
    raw_ids, terms, groups = _compile_exclusions(tuple(excluded))
    if not terms and not raw_ids:
        return False
    check_all_veg = "全素" in groups
    if check_all_veg and getattr(recipe, "category", None) == DishCategory.MEAT:
        return True
    if "辣" in groups:
        recipe_name = getattr(recipe, "name", "") or ""
        flavor_tags = getattr(recipe, "flavor_tags", ()) or ()
        if any(word in text for text in (recipe_name, *flavor_tags) for word in _SPICY_RECIPE_HINTS):
            return True
    for ingredient in recipe.ingredients:
        if ingredient.ingredient_id in raw_ids:
            return True
        names, foods = _ingredient_food_forms(ingredient.name)
        for term in terms:
            # Category expansion must never replace an explicit ingredient match.
            # Guard reverse substring (`food in term`) to >=2 chars so 1-char aliases
            # like "葱" (from "小葱") never false-positive on unrelated "洋葱".
            candidates = foods if term in _ANIMAL_PARTS or _EXCLUSION_GROUPS.get(term) in _ANIMAL_GROUPS else names
            if term in names or any(food and (term in food or (len(food) >= 2 and food in term)) for food in candidates):
                return True
        if check_all_veg:
            if (ingredient.category in {"肉禽蛋", "水产海鲜"} and any(foods)) or any(
                pattern.search(food)
                for food in foods if food
                for pattern in (*_PROTEINS.values(), _SEAFOOD, _DAIRY, _OFFAL, _ANIMAL_BROTH)
            ):
                return True
        for group in groups:
            if group == "全素":
                continue
            if group == "水产":
                if any(_SEAFOOD.search(food) for food in foods) or (ingredient.category == "水产海鲜" and set(names) == set(foods)):
                    return True
            elif (pattern := _DIETARY_EXCLUSION_PATTERNS.get(group)) is not None:
                candidates = foods if group in _ANIMAL_GROUPS else names
                if any(pattern.search(food) for food in candidates):
                    return True
            elif (protein_pattern := _PROTEINS.get(group)) is not None:
                if any(protein_pattern.search(food) for food in foods):
                    return True
    return False


def _offline_location(
    store: Store | None, city: str | None, lat: float | None = None, lng: float | None = None,
    *, poi_name: str | None = None, district: str | None = None,
) -> LocationContextResponse | None:
    if not (city or poi_name or district) and (lat is None or lng is None):
        return None
    context = resolve_location_context(
        lat=lat, lng=lng, city=city, store=store, live_network=False, poi_name=poi_name, district=district, reuse_cached_weather=bool(poi_name or district),
    )
    # The collector writes this cache key after a successful location API lookup.
    if not (poi_name or district) and store is not None and context.lat is not None and context.lng is not None:
        city_hint = (city or "").strip()
        profile = _city_profile(city_hint) if lat is None or lng is None else None
        cache_lat, cache_lng = (profile.lat, profile.lng) if profile else (context.lat, context.lng)
        cached = store.get_cached_location(f"{cache_lat:.3f},{cache_lng:.3f}:{city_hint}")
        if cached is not None:
            try:
                legacy = LocationContextResponse.model_validate(cached)
                if "effective_price_factor" not in legacy.model_fields_set:
                    legacy.effective_price_factor = round(legacy.city_factor * legacy.micro_area_factor, 3)
                return legacy.model_copy(update={
                    "lat": context.lat, "lng": context.lng,
                    "platform_multipliers": {
                        **location_platform_multipliers(legacy.city_name, legacy.micro_area_factor), **legacy.platform_multipliers,
                    },
                })
            except ValidationError:
                pass
    return context


def get_cpi_metadata(store: Store) -> tuple[float | None, str | None]:
    raw = store.get_setting("cpi_meta")
    if not raw:
        return None, None
    try:
        meta = json.loads(raw)
        value, period = float(meta["cpi_yoy_pct"]), meta["cpi_period"]
    except (TypeError, ValueError, KeyError, OverflowError):
        return None, None
    return (value, period) if math.isfinite(value) and isinstance(period, str) and period else (None, None)


_PROTEINS = {
    "蛋": re.compile(r"鸡蛋|鸭蛋|鹅蛋|鹌鹑蛋|咸蛋|松花蛋|皮蛋|蛋黄|蛋清|蛋液|^蛋$"),
    "牛": re.compile(r"肥牛|牛肉|牛腩|牛排|牛腱|牛里脊|牛上脑|牛筋|牛肋"),
    "羊": re.compile(r"羊肉|羊排|羊腿|羊蝎子|羊腩"),
    "鸡": re.compile(r"鸡肉|鸡胸|鸡腿|鸡翅|鸡丁|鸡块|鸡爪|鸡胗|鸡中翅|童子鸡|三黄鸡|整鸡|乌鸡|^鸡$"),
    "鸭": re.compile(r"鸭肉|鸭胸|鸭腿|鸭翅|鸭掌|整鸭|^鸭$"),
    "猪": re.compile(r"猪|五花|(?<!牛)(?<!羊)排骨|(?<!牛)(?<!羊)(?<!鸡)(?<!鸭)里脊|火腿|培根|腊肠|午餐肉|(?<!牛)(?<!羊)(?<!鸡)(?<!鸭)肉馅|(?<!牛)(?<!羊)(?<!鸡)(?<!鸭)瘦肉|(?<!牛)(?<!羊)(?<!鸡)(?<!鸭)肉末"),
}
_PROTEIN_GRAMS_PER_100G = {"蛋": 13.0, "牛": 21.0, "羊": 20.0, "鸡": 20.0, "鸭": 18.0, "猪": 14.0, "水产": 19.0, "豆制品": 8.0}
_BENCHMARK_INGREDIENTS = {"cm": re.compile(r"玉米"), "am": _SOY, "pkm": re.compile(r"花生"), "srm": re.compile(r"白糖|砂糖|冰糖|^糖$"), "apm": re.compile(r"苹果")}
_BENCHMARK_PROTEINS = {"lhm": "猪", "jdm": "蛋"}


@_food_lru_cache(maxsize=2048)
def _protein_cached(name: str, ingredient_id: str | None, category: str) -> str:
    if category == "水产海鲜":
        return "水产"
    canonical = _canonical_key(name, ingredient_id)
    if _SOY.search(canonical):
        return "豆制品"
    if category == "肉禽蛋":
        return next((protein for protein, pattern in _PROTEINS.items() if pattern.search(canonical)), "")
    return ""


def _protein(ingredient: IngredientItem) -> str:
    return _protein_cached(ingredient.name, ingredient.ingredient_id, ingredient.category)


def _estimate_dish_protein(dish: PlannedDish) -> float:
    total = 0.0
    for ingredient in dish.ingredients:
        if ingredient.category == "厨房常备调料":
            continue
        name = _stock_key(ingredient.name, ingredient.ingredient_id)
        protein = _protein(ingredient)
        density = _PROTEIN_GRAMS_PER_100G.get(protein, 14.0 if ingredient.category == "肉禽蛋" else 2.0)
        if protein == "猪" and "里脊" in name:
            density = 21.0
        unit, factor = _stock_measure_cached(name, ingredient.unit)
        if unit == "个" and protein == "蛋":
            unit = "g"
            factor *= 9 if "鹌鹑蛋" in name else 50
        if unit == "g":
            total += ingredient.scaled_amount * factor * density / 100
    return round(total, 2)


def _is_quick_dish(dish: PlannedDish, max_minutes: float) -> bool:
    return dish.total_time_minutes <= max_minutes and dish.prep_complexity <= 2


def _dietary_tags(dish: PlannedDish) -> list[str]:
    tags = []
    if dish.estimated_protein_grams >= 25 or dish.estimated_protein_grams / dish.servings >= 14:
        tags.append("高蛋白")
    if (
        dish.category != DishCategory.STAPLE and dish.catalog_category != "主食面饭"
        and dish.total_calories / dish.servings <= 380
        and not _SUGARY_OR_STARCHY.search(dish.name)
        and not any(_SUGARY_OR_STARCHY.search(i.name) or _SUGARY_OR_STARCHY.search(_stock_key(i.name, i.ingredient_id)) for i in dish.ingredients)
    ):
        tags.append("控糖低碳")
    if not any(word in text for text in (dish.name, *dish.flavor_tags) for word in _SPICY_FLAVORS):
        tags.append("老少皆宜")
    if _is_quick_dish(dish, 15):
        tags.append("15分钟快手")
    return tags


def _matches_dietary_goal(dish: PlannedDish, goal: DietaryGoal) -> bool:
    if goal == "high_protein":
        return "高蛋白" in dish.dietary_tags or dish.estimated_protein_grams / dish.servings >= 12
    if goal == "solo_quick":
        return _is_quick_dish(dish, 18)
    tag = _DIETARY_GOAL_TAGS.get(goal)
    return tag is None or tag in dish.dietary_tags


def _market_benchmark(ingredient: IngredientItem, snapshots: list[MarketBenchmarkItem]) -> MarketBenchmarkItem | None:
    name = _canonical_key(ingredient.name, ingredient.ingredient_id)
    protein = _protein(ingredient)
    for item in snapshots:
        if item.commodity_code in _BENCHMARK_PROTEINS:
            applies = _BENCHMARK_PROTEINS[item.commodity_code] == protein
        elif item.commodity_code in _BENCHMARK_INGREDIENTS:
            applies = bool(_BENCHMARK_INGREDIENTS[item.commodity_code].search(name))
        else:
            applies = item.category == ingredient.category or (item.category == "蛋品" and protein == "蛋")
        if applies:
            return item
    return None


_WARMING = ("炖", "煲", "暖胃", "红烧", "焖", "浓油赤酱")
_REFRESHING = ("清爽", "清淡", "凉拌", "解腻", "爽脆", "少油烟", "清蒸", "白灼", "清甜")
_RICH = ("浓郁", "浓油赤酱", "红烧", "下饭", "麻辣", "香辣")
_FRESHNESS_POINTS = {"urgent": 39.0, "soon": 25.0, "fresh": 13.0}
_RECOMMENDATION_SUMMARY = "MMR v2 综合口味、库存、天气、时令、行情与下厨记录，并平衡整桌食材、浓淡和灶台安排。"


@dataclass(frozen=True)
class _ShoppingPrices:
    city_factor: float
    location: LocationContextResponse | None
    overrides: PriceOverrides
    snapshots: list[MarketBenchmarkItem]
    strictly_disabled_platforms: frozenset[ShoppingPlatformId] = frozenset()
    _benchmark_cache: dict[tuple[str, str, str], MarketBenchmarkItem | None] = field(
        default_factory=dict, init=False, repr=False, compare=False, hash=False,
    )
    _pack_cache: dict[tuple[str, str, str, str, float, float, ShoppingPlatformId, float], IngredientPricing] = field(
        default_factory=dict, init=False, repr=False, compare=False, hash=False,
    )
    _covered_cache: dict[bool, tuple[ShoppingPlatformId, ...]] = field(
        default_factory=dict, init=False, repr=False, compare=False, hash=False,
    )

    @property
    def dynamic(self) -> bool:
        return bool(self.location or self.snapshots)

    def covered_platforms(self, *, include_next_day: bool = False) -> tuple[ShoppingPlatformId, ...]:
        cached = self._covered_cache.get(include_next_day)
        if cached is not None:
            return cached
        result = tuple(
            pid for pid, platform in SHOPPING_PLATFORMS.items()
            if pid not in self.strictly_disabled_platforms
            and (include_next_day or platform.fulfillment_mode == "instant")
            and estimate_platform_service(pid, self.location)[0]
        )
        self._covered_cache[include_next_day] = result
        return result

    def benchmark(self, ingredient: IngredientItem) -> MarketBenchmarkItem | None:
        if not self.snapshots:
            return None
        key = (ingredient.ingredient_id, ingredient.name, ingredient.category)
        if key in self._benchmark_cache:
            return self._benchmark_cache[key]
        result = _market_benchmark(ingredient, self.snapshots)
        if len(self._benchmark_cache) < 2048:
            self._benchmark_cache[key] = result
        return result

    def multiplier(self, pid: ShoppingPlatformId) -> float:
        fallback = SHOPPING_PLATFORMS[pid].multiplier
        return self.location.platform_multipliers.get(pid, fallback) if self.location else fallback

    def pack(
        self, ingredient: IngredientItem, quantity: float, pid: ShoppingPlatformId, market_factor: float,
        affiliate_adapter: AffiliatePriceAdapter | None = None,
    ) -> IngredientPricing:
        if affiliate_adapter is None:
            cache_key = (
                ingredient.ingredient_id, ingredient.name, ingredient.category, ingredient.unit,
                ingredient.ref_price_per_unit, quantity, pid, market_factor,
            )
            cached = self._pack_cache.get(cache_key)
            if cached is not None:
                return cached
        multiplier = self.multiplier(pid)
        if self.dynamic or SHOPPING_PLATFORMS[pid].fulfillment_mode == "next_day_pickup":
            category = "蛋品" if _protein(ingredient) == "蛋" else ingredient.category
            multiplier *= PLATFORM_CATEGORY_FACTORS[pid].get(category, 1.0)
        result = resolve_ingredient_pricing(
            ingredient, quantity, self.city_factor, pid, multiplier, self.overrides, affiliate_adapter, market_category_factor=market_factor,
        )
        if affiliate_adapter is None and len(self._pack_cache) < 2048:
            self._pack_cache[cache_key] = result
        return result


def _social_ratings(dish: PlannedDish) -> list[PlatformRecommendation]:
    tags = " ".join(dish.flavor_tags)
    label = dish.source_label.strip().casefold()
    source_bonus = 8
    complexity = (dish.prep_complexity + dish.cook_complexity) / 2
    taste = dish.taste_score * 18
    eye_catching = any(word in tags for word in ("精致", "酸甜", "减脂", "高蛋白", "清爽"))
    savory = any(word in tags for word in ("下饭", "鲜美", "浓郁", "麻辣", "鲜香"))
    quick = "快手" in tags or dish.total_time_minutes <= 20
    restaurant_style = dish.category in {DishCategory.MEAT, DishCategory.MIXED}
    ratings = [
        PlatformRecommendation(
            source="xiaohongshu", source_name="小红书",
            score=round(min(100, taste + 5 * eye_catching + 4 * quick + source_bonus * label.startswith("小红书")), 1),
            heat_label="种草热度预估", highlight_tag="颜值与风味" if eye_catching else "家常灵感",
        ),
        PlatformRecommendation(
            source="dianping", source_name="大众点评",
            score=round(min(100, taste + 5 * restaurant_style + 4 * savory + source_bonus * label.startswith("大众点评")), 1),
            heat_label="必吃复刻推荐度", highlight_tag="餐厅风味" if restaurant_style else "家常风味",
        ),
        PlatformRecommendation(
            source="xiachufang", source_name="下厨房",
            score=round(min(100, taste + (5 - complexity) * 2 + 3 * quick + source_bonus * label.startswith("下厨房")), 1),
            heat_label="跟做评分预估", highlight_tag="快手好跟做" if quick else "步骤清晰",
        ),
    ]
    source = (dish.source_url or "").casefold()
    if "anduin2017/howtocook" in source or label == "howtocook":
        native_rating = PlatformRecommendation(source="howtocook", source_name="HowToCook", score=ratings[2].score, highlight_tag="开源菜谱")
    elif "gar-b-age/cooklikehoc" in source or label.startswith("老乡鸡"):
        native_rating = PlatformRecommendation(source="laoxiangji", source_name="老乡鸡", score=ratings[1].score, highlight_tag="开源溯源")
    elif "yunyoujun/cook" in source or label.startswith("食用手册"):
        native_rating = PlatformRecommendation(source="cook", source_name="食用手册", score=ratings[2].score, highlight_tag="开源食用手册")
    else:
        return ratings
    return [*ratings, native_rating]


def _dish_value(
    dish: PlannedDish, stocked_amounts: list[float], prices: _ShoppingPrices, affiliate_adapter: AffiliatePriceAdapter | None = None,
    *, season: _Season | None = None, include_next_day: bool = False,
) -> tuple[DishValueDetails, float]:
    quantities: dict[tuple[str, str], tuple[ScaledIngredient, float]] = {}
    for ing, stocked in zip(dish.ingredients, stocked_amounts):
        quantity = round(ing.scaled_amount - stocked, 9)
        if not ing.is_pantry_staple and quantity > 0:
            key = ing.ingredient_id, ing.unit
            previous = quantities.get(key)
            quantities[key] = (previous[0], round(previous[1] + quantity, 9)) if previous else (ing, quantity)

    option = dish.ready_to_cook if dish.use_ready_to_cook else None
    basket_lines = []
    for ing, quantity in quantities.values() if not option else ():
        benchmark = prices.benchmark(ing) if prices.snapshots else None
        basket_lines.append((ing, quantity, benchmark.price_multiplier if benchmark else 1.0))

    payable: dict[ShoppingPlatformId, float] = {}
    if basket_lines or option:
        for pid in prices.covered_platforms(include_next_day=include_next_day):
            if option and not available_on_platform(option, pid):
                continue
            platform = SHOPPING_PLATFORMS[pid]
            basket = (
                dish.estimated_dish_cost * prices.multiplier(pid) if option
                else sum(prices.pack(ing, qty, pid, factor, affiliate_adapter).pack_cost for ing, qty, factor in basket_lines)
            )
            payable[pid] = _delivery_amounts(round(basket, 2), platform.threshold, platform.fee)[1]

    cheapest = min(payable, key=payable.__getitem__) if payable else None
    if cheapest:
        cheapest_cost = payable[cheapest]
    elif option or (basket_lines and prices.strictly_disabled_platforms):
        cheapest_cost = None
    else:
        cheapest_cost = 0.0
    savings = round(max(payable.values()) - payable[cheapest], 2) if cheapest else 0.0
    value = _score_dish_value(dish, cheapest, cheapest_cost)
    season = season or _season_for_month()
    if any(season.includes(_stock_key(ing.name, ing.ingredient_id)) for ing in dish.ingredients if not ing.is_optional and not ing.is_pantry_staple):
        value.seasonal_tag = season.dish_tag
    return value, savings


def _score_dish_value(dish: PlannedDish, cheapest: ShoppingPlatformId | None, cheapest_cost: float | None) -> DishValueDetails:
    ratings = _social_ratings(dish)
    heat = sum(rating.score for rating in ratings[:3]) / 3
    cost_per_person = cheapest_cost / dish.servings if cheapest_cost is not None else math.inf
    affordability = 100 / (1 + cost_per_person / 10)
    value_score = round(dish.taste_score * 7 + heat * .15 + affordability * .4 + dish.fridge_coverage_ratio * 10, 1)
    if value_score >= 85:
        value_label = "极致性价比"
    elif cost_per_person <= 8:
        value_label = "闭眼省钱"
    elif "高蛋白" in dish.flavor_tags or (
        cost_per_person <= 15 and any(_protein(ing) for ing in dish.ingredients if not ing.is_pantry_staple and not ing.is_optional)
    ):
        value_label = "高蛋白划算"
    else:
        value_label = "下饭爆款"
    return DishValueDetails(
        value_score=value_score, value_label=value_label, cheapest_platform_id=cheapest,
        cheapest_platform_name=SHOPPING_PLATFORMS[cheapest].name if cheapest else "", cheapest_dish_cost=cheapest_cost, social_ratings=ratings,
        estimated_protein_grams=dish.estimated_protein_grams, protein_per_rmb=round(dish.estimated_protein_grams / max(cheapest_cost or 0.0, 1.0), 2),
        dietary_tags=dish.dietary_tags,
    )


@dataclass(frozen=True)
class _RecommendationContext:
    today: date
    temperature: float | None
    temperature_label: str
    weather_summary: str | None
    wet_weather: bool
    prices: _ShoppingPrices
    fridge_only: bool
    prefer_value: bool
    dietary_goal: DietaryGoal
    pantry: set[str]
    fridge: list[FridgeItem]
    fridge_by_key: dict[str, tuple[FridgeItem, ...]]
    fridge_keys: frozenset[str]
    excluded: list[str]
    liked: set[str]
    signatures: set[str]
    preferred_keywords: set[str]
    tag_weights: dict[str, float]
    tag_match_specs: tuple[tuple[str, float, str, bool], ...]
    recent: dict[str, float]
    value_cache: dict[tuple[str, tuple[float, ...]], DishValueDetails] = field(default_factory=dict)
    no_stock_gains: dict[tuple[str, bool, float | None], tuple[int, float, float, float, DishValueDetails | None]] = field(default_factory=dict)


def _recommendation_context(
    req: MealPlanRequest | SwapDishRequest, store: Store | None, openid: str, recipes: Sequence[Recipe], flavors: list[str],
    *, fridge_items: list[FridgeItem] | None = None, shopping_prices: _ShoppingPrices | None = None,
) -> _RecommendationContext:
    today = datetime.now(_CHINA_TIME).date()
    prefs = store.get_preferences(openid) if store is not None else None
    fields = req.model_fields_set
    factor = req.city_tier_factor if "city_tier_factor" in fields or prefs is None else prefs.city_factor
    city = prefs.city_name.removesuffix("核心生活圈").removesuffix("生活圈") if prefs and prefs.city_name != "标准城市生活圈" else None
    location = None
    temperature = None
    temperature_label = ""
    summary = None
    dietary_goal: DietaryGoal = "all"
    liked = set(prefs.liked_recipe_ids) if prefs else set()
    favorites = store.list_favorites(openid) if store else []
    liked.update(row["recipe_id"] for row in favorites)
    signatures = {row["recipe_id"] for row in favorites if row["is_signature"]}
    if shopping_prices is not None:
        location = shopping_prices.location
    elif isinstance(req, (MealPlanRequest, LocatedSwapDishRequest)):
        location = _offline_location(store, req.city, req.lat, req.lng, poi_name=req.poi_name, district=req.district)
    if isinstance(req, MealPlanRequest):
        temperature = req.weather_temp_c
        liked.update(req.liked_recipe_ids)
        dietary_goal = "solo_quick" if req.preset_id == "solo_quick" and req.dietary_goal == "all" else req.dietary_goal
    if location:
        factor = location.effective_price_factor
    elif shopping_prices is None:
        location = _offline_location(store, city)
    if temperature is not None and math.isfinite(temperature):
        temperature_label = f"{temperature:g}°C"
        summary = f"{location.city_name} · {temperature_label}" if location else temperature_label
    elif location and location.weather_temp_c is not None:
        temperature = location.weather_temp_c
        estimated = location.live_weather_source == "builtin"
        temperature_label = f"{'季节估温 ' if estimated else ''}{temperature:g}°C"
        summary = f"{location.city_name} · {location.weather_label} · {temperature:g}°C"
    else:
        temperature = None

    fridge = fridge_items if fridge_items is not None else (store.list_fridge_items(openid, menu_id=req.menu_id) if store else [])
    pantry = req.pantry_ingredients
    if "pantry_ingredients" not in fields and prefs is not None and (req.menu_id is None or store.is_default_menu(req.menu_id, openid)):
        pantry = prefs.pantry_ingredients
    untracked_pantry = _untracked_pantry(pantry, fridge)
    usable_fridge = [item for item in fridge if item.days_left >= 0]
    recent: dict[str, float] = defaultdict(float)
    high_ratings = set(liked)
    cutoff = datetime.combine(today - timedelta(days=29), datetime.min.time(), _CHINA_TIME).astimezone(timezone.utc)
    for log in store.list_cooking_logs(openid, limit=200, since=cutoff.strftime("%Y-%m-%dT%H:%M:%S")) if store else []:
        logged_at = datetime.fromisoformat(log.created_at)
        if logged_at.tzinfo is None:
            logged_at = logged_at.replace(tzinfo=timezone.utc)
        age = max(0, (today - logged_at.astimezone(_CHINA_TIME).date()).days)
        for recipe_id in set(log.recipe_ids):
            recent[recipe_id] += 2 ** (-age / 4)
        if log.rating >= 4:
            high_ratings.update(log.recipe_ids)
    tag_weights = Counter(tag for r in recipes if r.id in high_ratings for tag in set(r.flavor_tags))
    weights = {tag: min(7.0, 3.0 * count) for tag, count in sorted(tag_weights.items())}
    weights.update(dict.fromkeys(filter(None, flavors), 10.0))
    wet = bool(location and location.live_weather_source in {"open-meteo", "amap"} and any(word in location.weather_label for word in ("雨", "雪")))
    grouped_fridge: dict[str, list[FridgeItem]] = defaultdict(list)
    for item in usable_fridge:
        grouped_fridge[_stock_key(item.name)].append(item)
    fridge_by_key = {k: tuple(v) for k, v in grouped_fridge.items()}
    preferred_keywords = set(req.preferred_flavors)
    tag_match_specs = tuple((tag, weight, _norm_kw(tag), tag in preferred_keywords) for tag, weight in weights.items())
    return _RecommendationContext(
        today=today, temperature=temperature, temperature_label=temperature_label, weather_summary=summary, wet_weather=wet,
        prices=shopping_prices or _ShoppingPrices(
            factor, location, store.get_price_override_map(openid) if store else {}, store.list_market_snapshots() if store else [],
        ),
        fridge_only=isinstance(req, MealPlanRequest) and req.fridge_only and bool(fridge or untracked_pantry),
        prefer_value=isinstance(req, MealPlanRequest) and req.preset_id == "best_value",
        dietary_goal=dietary_goal,
        pantry=untracked_pantry, fridge=usable_fridge, fridge_by_key=fridge_by_key, fridge_keys=frozenset(fridge_by_key),
        excluded=list(dict.fromkeys([*req.excluded_ingredients, *(prefs.excluded_ingredients if prefs else [])])),
        liked=liked, signatures=signatures, preferred_keywords=preferred_keywords, tag_weights=weights,
        tag_match_specs=tag_match_specs, recent=dict(recent),
    )


@dataclass(frozen=True)
class _Candidate:
    dish: _LiteDish
    mains: frozenset[str]
    proteins: frozenset[str]
    fridge_touch_keys: frozenset[str]
    simmer: float
    quick_fry: float
    rich: bool
    light_veg: bool
    static_score: float
    reasons: list[str]
    unit_savings: dict[str, float]


def _prepare_candidate(recipe: Recipe, servings: int, ctx: _RecommendationContext) -> _Candidate:
    prices = ctx.prices
    dish = _scale_recipe_lite(recipe, servings, prices.city_factor, price_overrides=prices.overrides)
    unit_savings: dict[str, float] = {}
    if prices.snapshots:
        for ingredient in dish.ingredients:
            benchmark = prices.benchmark(ingredient)  # type: ignore[arg-type]
            if benchmark is None:
                continue
            pricing = resolve_summary_pricing(ingredient, ingredient.scaled_amount, prices.city_factor, prices.overrides)  # type: ignore[arg-type]
            if pricing.price_source == "reference_estimate":
                unit_price = pricing.unit_price * benchmark.price_multiplier
                ingredient.estimated_cost = round(ingredient.scaled_amount * unit_price, 2)
                unit_savings[ingredient.ingredient_id] = max(0.0, pricing.unit_price - unit_price)
        dish.estimated_dish_cost = round(sum(i.estimated_cost for i in dish.ingredients if not i.is_pantry_staple), 2)

    main = [i for i in dish.ingredients if not i.is_optional and not i.is_pantry_staple]
    names = [_canonical_key(i.name, i.ingredient_id) for i in main]
    mains = frozenset(
        "豆腐" if "豆腐" in name and "皮" not in name else "番茄" if "番茄" in name or "西红柿" in name else name for name in names
    )
    proteins = frozenset(filter(None, (_protein(i) for i in main)))  # type: ignore[arg-type]
    fridge_touch_keys = frozenset(
        _stock_key(i.name, i.ingredient_id) for i in dish.ingredients if not i.is_pantry_staple and i.scaled_amount > 0
    )
    simmer = sum(s.duration_minutes for s in recipe.steps if not s.is_marinate and s.phase == StepPhase.PARALLEL_COOK)
    fry = sum(s.duration_minutes for s in recipe.steps if not s.is_marinate and s.phase == StepPhase.ACTIVE_FRY)
    text = " ".join([recipe.name, *recipe.flavor_tags])
    refreshing = any(word in text for word in _REFRESHING)
    warming = recipe.category == DishCategory.SOUP or simmer >= 18 or any(word in text for word in _WARMING)
    score = recipe.taste_score * 10 + (5.0 if recipe.source_type == SourceType.PRIVATE else 0.0)
    reasons: list[str] = []
    if ctx.dietary_goal == "high_protein" and _matches_dietary_goal(dish, "high_protein"):  # type: ignore[arg-type]
        score += 25 + min(15.0, 0.5 * dish.estimated_protein_grams / servings)
        reasons.append("💪 高蛋白优选")
    elif ctx.dietary_goal == "solo_quick" and _matches_dietary_goal(dish, "solo_quick"):  # type: ignore[arg-type]
        score += 25 + 2 * (18 - dish.total_time_minutes) + 3 * (2 - dish.prep_complexity)
        reasons.append("⚡ 快手易备菜")
    if ctx.temperature is not None and ctx.temperature <= 12 and warming:
        score += 17 + (9 if simmer >= 18 else 0)
        reasons.append(f"🌡️ {ctx.temperature_label} 暖胃优选")
    elif ctx.wet_weather and ctx.temperature is not None and ctx.temperature < 26 and warming:
        score += 4
        reasons.append("🌧️ 雨雪天暖胃")
    if ctx.temperature is not None and ctx.temperature >= 26:
        if (refreshing or "酸甜" in text or "糖醋" in text) and simmer < 18:
            score += 24 if refreshing else 15
            reasons.append(f"🌡️ {ctx.temperature_label} 清爽开胃")
        if simmer >= 18:
            score -= 26
    season = _season_for_month(ctx.today.month)
    in_season = [i.name for i, name in zip(main, names) if season.includes(name)]
    score += 5 * len(in_season) / max(1, len(main))

    if ctx.tag_match_specs:
        norm_recipe_tags = tuple(nt for raw in recipe.flavor_tags if (nt := _norm_kw(raw)))
        matched_weight = 0.0
        best_tag = ""
        best_tag_weight = -1.0
        for tag, weight, _, is_pref in ctx.tag_match_specs:
            if any(nt in tag or tag in nt for nt in norm_recipe_tags) or (is_pref and (tag in recipe.name or tag in names)):
                matched_weight += weight
                if weight > best_tag_weight:
                    best_tag_weight = weight
                    best_tag = tag
        score += min(20.0, matched_weight)
    else:
        best_tag = ""
    if recipe.id in ctx.signatures:
        score += 24
        reasons.append("⭐ 你的拿手菜")
    elif recipe.id in ctx.liked:
        score += 17
        reasons.append("❤️ 你收藏过这道菜")
    elif best_tag:
        reasons.append(f"😋 符合你的{best_tag}口味偏好")
    score += 40.0 * math.expm1(-ctx.recent.get(recipe.id, 0.0))
    if in_season:
        reasons.append(f"🌱 {in_season[0]}正当季")
    return _Candidate(
        dish, mains, proteins, fridge_touch_keys, simmer, fry if 0 < fry <= 10 and simmer < 5 else 0.0,
        any(word in text for word in _RICH) and not refreshing, recipe.category == DishCategory.VEG and refreshing, score, reasons, unit_savings,
    )


def _stock_conversion(item: FridgeItem, ingredient: IngredientItem) -> float:
    canonical = _stock_key(ingredient.name, ingredient.ingredient_id)
    base, factor = _stock_measure_cached(canonical, ingredient.unit)
    stock_base, stock_factor = _stock_measure_cached(canonical, item.unit)
    if stock_base == base:
        return stock_factor / factor
    pack = infer_pack_spec(ingredient)
    pack_base, pack_factor = _stock_measure_cached(canonical, pack.unit)
    return pack.size * pack_factor / factor if item.unit == pack.container and pack_base == base else 0.0


def _take_fridge_stock(
    ingredient: ScaledIngredient, fridge: Sequence[FridgeItem], remaining: dict[int, float], pantry: set[str],
    *, days_until_use: int = 0, fridge_by_key: dict[str, tuple[FridgeItem, ...]] | None = None,
) -> tuple[float, list[tuple[FridgeItem, float]]]:
    key = _stock_key(ingredient.name, ingredient.ingredient_id)
    needed = ingredient.scaled_amount
    if key in pantry:
        return needed, []
    candidates = fridge_by_key.get(key, ()) if fridge_by_key is not None else fridge
    if not candidates:
        return 0.0, []
    matched = 0.0
    used: list[tuple[FridgeItem, float]] = []
    for item in candidates:
        if not remaining[item.id] or item.days_left < days_until_use:
            continue
        if fridge_by_key is None and _stock_key(item.name) != key:
            continue
        conversion = _stock_conversion(item, ingredient)
        amount = min(needed - matched, remaining[item.id] * conversion)
        if amount > 0:
            remaining[item.id] = max(0.0, remaining[item.id] - amount / conversion)
            matched += amount
            used.append((item, amount))
        if math.isclose(matched, needed, rel_tol=0, abs_tol=1e-9):
            return needed, used
    return matched, used


def _candidate_gain_fast(
    c: _Candidate, ctx: _RecommendationContext, remaining: dict[int, float], budget: float | None, *,
    evaluate_value: bool = False, days_until_use: int = 0,
) -> tuple[int, float, dict[int, float], float, float, DishValueDetails | None]:
    """Rank candidates without materializing Pydantic PlannedDish / ScaledIngredient objects."""
    touches_fridge = bool(ctx.fridge_keys) and not c.fridge_touch_keys.isdisjoint(ctx.fridge_keys)
    if not touches_fridge:
        gain_key = (c.dish.recipe_id, evaluate_value, budget)
        cached = ctx.no_stock_gains.get(gain_key)
        if cached is not None:
            tier, score, net_cost_r, coverage, value = cached
            return tier, score, remaining, net_cost_r, coverage, value
    stock = remaining.copy() if touches_fridge else remaining
    urgency = total_weight = net_cost = market_savings = 0.0
    stocked_amounts: list[float] = []
    for ing in c.dish.ingredients:
        needed = ing.scaled_amount
        matched = 0.0
        if not ing.is_pantry_staple and needed > 0:
            weight = ing.estimated_cost or 1.0
            matched, batches = _take_fridge_stock(
                ing, ctx.fridge, stock, ctx.pantry, days_until_use=days_until_use, fridge_by_key=ctx.fridge_by_key,  # type: ignore[arg-type]
            )
            fraction = matched / needed
            if not ing.is_optional:
                total_weight += weight
                if matched > 0 and not batches:
                    urgency += weight * _FRESHNESS_POINTS["fresh"]
                for item, amount in batches:
                    urgency += weight * amount / needed * _FRESHNESS_POINTS[item.freshness]
            net_cost += ing.estimated_cost * (1 - fraction)
            if not ing.is_optional:
                market_savings += c.unit_savings.get(ing.ingredient_id, 0.0) * (needed - matched)
        stocked_amounts.append(matched)

    coverage, missing_core, unstocked = _core_coverage(c.dish.ingredients, stocked_amounts)  # type: ignore[arg-type]
    score = c.static_score + 30 * coverage + urgency / (total_weight or 1) + min(10.0, market_savings * 4)
    if budget and net_cost > budget * 0.65:
        score -= 14
    tier = 0
    if ctx.fridge_only and coverage > 0:
        if not missing_core:
            score += 130
        elif not unstocked:
            tier = 1
            score += 95
        else:
            tier = 2 if len(missing_core) <= 2 else 3
            score += 75 * coverage - 20 * len(missing_core)
    net_cost_r = round(net_cost, 2)
    value: DishValueDetails | None = None
    if evaluate_value:
        key = (c.dish.recipe_id, tuple(stocked_amounts))
        value = ctx.value_cache.get(key)
        if value is None:
            c.dish.fridge_coverage_ratio = coverage
            value, _ = _dish_value(c.dish, stocked_amounts, ctx.prices, season=_season_for_month(ctx.today.month))  # type: ignore[arg-type]
            if len(ctx.value_cache) < 1536:
                ctx.value_cache[key] = value
        if ctx.prefer_value:
            score = score * .35 + value.value_score
    if not touches_fridge and len(ctx.no_stock_gains) < 2048:
        ctx.no_stock_gains[gain_key] = tier, score, net_cost_r, coverage, value
    return tier, score, stock, net_cost_r, coverage, value


def _candidate_gain(
    c: _Candidate, ctx: _RecommendationContext, remaining: dict[int, float], budget: float | None, *,
    evaluate_value: bool = False, days_until_use: int = 0,
) -> tuple[int, float, dict[int, float], PlannedDish]:
    touches_fridge = bool(ctx.fridge_keys) and not c.fridge_touch_keys.isdisjoint(ctx.fridge_keys)
    stock = remaining.copy() if touches_fridge else remaining
    urgency = total_weight = net_cost = market_savings = 0.0
    urgent: list[str] = []
    soon: list[str] = []
    used: list[str] = []
    first_core_hit = ""
    deal_name = ""
    stocked_amounts: list[float] = []
    for ing in c.dish.ingredients:
        needed = ing.scaled_amount
        matched = 0.0
        if not ing.is_pantry_staple and needed > 0:
            weight = ing.estimated_cost or 1.0
            matched, batches = _take_fridge_stock(
                ing, ctx.fridge, stock, ctx.pantry, days_until_use=days_until_use, fridge_by_key=ctx.fridge_by_key,  # type: ignore[arg-type]
            )
            fraction = matched / needed
            if not ing.is_optional:
                total_weight += weight
                if matched > 0:
                    first_core_hit = first_core_hit or _stock_key(ing.name, ing.ingredient_id)
                    if not batches:
                        urgency += weight * _FRESHNESS_POINTS["fresh"]
                for item, amount in batches:
                    urgency += weight * amount / needed * _FRESHNESS_POINTS[item.freshness]
                    if item.freshness == "urgent":
                        urgent.append(ing.name)
                    elif item.freshness == "soon":
                        soon.append(ing.name)
            if matched:
                used.append(ing.name)
            net_cost += ing.estimated_cost * (1 - fraction)
            if not ing.is_optional:
                savings = c.unit_savings.get(ing.ingredient_id, 0.0) * (needed - matched)
                market_savings += savings
                if savings > 0 and not deal_name:
                    deal_name = ing.name
        stocked_amounts.append(matched)

    coverage, missing_core, unstocked = _core_coverage(c.dish.ingredients, stocked_amounts)  # type: ignore[arg-type]
    score = c.static_score + 30 * coverage + urgency / (total_weight or 1) + min(10.0, market_savings * 4)
    if budget and net_cost > budget * 0.65:
        score -= 14
    reasons = c.reasons.copy()
    if urgent:
        reasons.insert(0, f"🧊 消耗临期{urgent[0]}")
    elif soon:
        reasons.insert(0, f"🧊 优先使用{soon[0]}")
    elif used:
        reasons.insert(0, f"🧊 利用冰箱里的{used[0]}")
    if deal_name:
        reasons.insert(1, f"📉 {deal_name}当期行情实惠")
    tier = 0
    if ctx.fridge_only and coverage > 0:
        if not missing_core:
            score += 130
            reasons.insert(0, "🧊 冰箱食材全齐·免买主料")
        elif not unstocked:
            tier = 1
            score += 95
            reasons.insert(0, f"🧊 用掉冰箱{first_core_hit}·仅补差额")
        else:
            tier = 2 if len(missing_core) <= 2 else 3
            score += 75 * coverage - 20 * len(missing_core)
            reasons.insert(0, f"🧊 用掉冰箱{first_core_hit}·另补{len(missing_core)}样食材")
    value: DishValueDetails | None = None
    if evaluate_value:
        key = (c.dish.recipe_id, tuple(stocked_amounts))
        value = ctx.value_cache.get(key)
        if value is None:
            c.dish.fridge_coverage_ratio = coverage
            value, _ = _dish_value(c.dish, stocked_amounts, ctx.prices, season=_season_for_month(ctx.today.month))  # type: ignore[arg-type]
            if len(ctx.value_cache) < 1536:
                ctx.value_cache[key] = value
        if ctx.prefer_value:
            score = score * .35 + value.value_score
    dish = _materialize_dish(
        c.dish, stocked_amounts=stocked_amounts, net_cost=net_cost, used=used, reasons=reasons,
        coverage=coverage, missing_core=missing_core, value=value,
    )
    return tier, score, stock, dish


def _cook_overlap(a: _Candidate, b: _Candidate) -> float:
    return max(min(max(0.0, a.simmer - 2), b.quick_fry), min(max(0.0, b.simmer - 2), a.quick_fry))


def _flavor_balance(a: _Candidate, b: _Candidate) -> bool:
    return (a.rich and b.light_veg) or (b.rich and a.light_veg)


def _marginal_gain(candidate: _Candidate, chosen: list[_Candidate], has_balance: bool, overlap: float) -> float:
    redundancy = 0.0
    for other in chosen:
        shared = candidate.mains & other.mains
        ingredient_penalty = 37 + 15 * len(shared) / len(candidate.mains | other.mains) if shared else 0.0
        redundancy = max(redundancy, ingredient_penalty + (15 if candidate.proteins & other.proteins else 0.0))
    extra_overlap = max(0.0, max((_cook_overlap(candidate, s) for s in chosen), default=0.0) - overlap)
    adds_balance = not has_balance and any(_flavor_balance(candidate, s) for s in chosen)
    return -redundancy + 1.4 * extra_overlap + (9.0 if adds_balance else 0.0)


def _table_reasons(chosen: list[_Candidate], dishes: list[PlannedDish]) -> list[PlannedDish]:
    for index, (candidate, dish) in enumerate(zip(chosen, dishes)):
        reasons = dish.recommend_reasons.copy()
        if any(_cook_overlap(candidate, other) > 0 for other in chosen if other is not candidate):
            reasons.insert(2, "⚡ 并行煲煮省时")
        if any(_flavor_balance(candidate, other) for other in chosen if other is not candidate):
            reasons.insert(2, "🥗 浓淡搭配")
        dishes[index] = dish.model_copy(update={"recommend_reasons": reasons[:3] or [f"⭐ 口味评分 {dish.taste_score:g}/5"]})
    return dishes


def describe_default_menu(
    recipes: list[Recipe], servings: int, store: Store, openid: str, catalog: list[Recipe], *, menu_id: str | None = None,
    fridge_items: list[FridgeItem] | None = None,
) -> list[PlannedDish]:
    ctx = _recommendation_context(MealPlanRequest(servings=servings, menu_id=menu_id), store, openid, catalog, [], fridge_items=fridge_items)
    stock = {item.id: item.amount for item in ctx.fridge}
    candidates = [_prepare_candidate(recipe, servings, ctx) for recipe in recipes]
    dishes: list[PlannedDish] = []
    for candidate in candidates:
        _, _, stock, dish = _candidate_gain(candidate, ctx, stock, None, evaluate_value=True)
        dishes.append(dish)
    return _table_reasons(candidates, dishes)


def _target_dish_count(servings: int, lunchbox_only: bool) -> int:
    if servings <= 2:
        return 2 if (servings == 1 or lunchbox_only) else 3
    return 4 if servings <= 4 else (5 if servings <= 6 else 6)


def _dish_group(category: DishCategory) -> str:
    if category == DishCategory.SOUP:
        return "soup"
    return "meat" if category in {DishCategory.MEAT, DishCategory.MIXED} else "veg"


def _choose_table(
    candidates: list[_Candidate], slots: dict[str, int], target: int, ctx: _RecommendationContext, budget: float | None,
    used_across_days: set[str], seed: int | None, day: int, existing: list[_Candidate] | None = None,
    stock: dict[int, float] | None = None,
) -> tuple[list[_Candidate], list[PlannedDish]]:
    chosen = list(existing or [])
    existing_count = len(chosen)
    dishes: list[PlannedDish] = []
    if stock is None:
        stock = {item.id: item.amount for item in ctx.fridge}
    for candidate in chosen:
        _, _, remaining, dish = _candidate_gain(candidate, ctx, stock, budget, days_until_use=day)
        stock.update(remaining)
        dishes.append(dish)
    available = {c.dish.recipe_id: c for c in candidates}
    variation = seed
    spent = sum(dish.estimated_dish_cost for dish in dishes)
    has_balance = any(_flavor_balance(a, b) for i, a in enumerate(chosen) for b in chosen[:i])
    overlap = max((_cook_overlap(a, b) for i, a in enumerate(chosen) for b in chosen[:i]), default=0.0)
    while available and len(chosen) - existing_count < target:
        needed = [c for c in available.values() if slots.get(_dish_group(c.dish.category), 0) > 0]
        if any(c.dish.category == DishCategory.VEG for c in needed):
            needed = [c for c in needed if c.dish.category != DishCategory.STAPLE or c.dish.recipe_id in ctx.liked]
        ranked = []
        pool = available.values() if ctx.fridge_only else needed or available.values()
        for candidate in pool:
            tier, score, remaining, dish_cost, coverage, _ = _candidate_gain_fast(
                candidate, ctx, stock, budget, evaluate_value=ctx.prefer_value, days_until_use=day,
            )
            if ctx.fridge_only and coverage <= 0:
                continue
            score += _marginal_gain(candidate, chosen, has_balance, overlap)
            if budget and spent + dish_cost > budget:
                score -= 16 + 40 * (spent + dish_cost - budget) / budget
            if candidate.dish.recipe_id in used_across_days:
                score -= 45.0
            ranked.append((tier, -score, candidate.dish.recipe_id, candidate, remaining))
        if not ranked:
            break
        ranked.sort(key=lambda entry: entry[:3])
        top = ranked[0]
        option = top
        group = _dish_group(top[3].dish.category)
        if variation is not None and (slots.get(group, 0) == 1 or len(dishes) - existing_count == target - 1):
            alternatives = [
                entry for entry in ranked[1:]
                if entry[0] == top[0] and entry[1] - top[1] <= 12 and _dish_group(entry[3].dish.category) == group
            ]
            prefix = f"{ctx.today.isoformat()}|{day}|{','.join(sorted(c.dish.recipe_id for c in chosen))}|"
            alternatives.sort(key=lambda entry: blake2b(f"{prefix}{entry[2]}".encode(), digest_size=8).digest())
            # Rotate the last seat of a group so a different seed changes a dish, even when selection order does not matter.
            variation, index = divmod(variation, len(alternatives) + 1)
            if index:
                option = alternatives[index - 1]
        _, _, recipe_id, candidate, _ = option
        _, _, remaining, dish = _candidate_gain(candidate, ctx, stock, budget, evaluate_value=True, days_until_use=day)
        if remaining is not stock:
            stock.update(remaining)
        del available[recipe_id]
        if chosen:
            if not has_balance:
                has_balance = any(_flavor_balance(candidate, prev) for prev in chosen)
            overlap = max(overlap, max(_cook_overlap(candidate, prev) for prev in chosen))
        chosen.append(candidate)
        dishes.append(dish)
        spent += dish.estimated_dish_cost
        group = _dish_group(dish.category)
        if slots.get(group, 0) > 0:
            slots[group] -= 1

    return chosen[existing_count:], _table_reasons(chosen, dishes)[existing_count:]


def generate_plan(
    req: MealPlanRequest, store: Store | None = None, openid: str = "default", *, prefer_value: bool | None = None,
) -> MealPlanResponse:
    fset = req.model_fields_set
    preset = next((p for p in SCENE_PRESETS if p.id == req.preset_id), None)
    servings = req.servings if "servings" in fset or not preset else preset.servings
    meat_ratio = req.meat_ratio if "meat_ratio" in fset or not preset else preset.meat_ratio
    max_prep = req.max_prep_complexity if "max_prep_complexity" in fset or not preset else preset.max_prep_complexity
    max_cook = req.max_cook_complexity if "max_cook_complexity" in fset or not preset else preset.max_cook_complexity
    budget = req.budget_per_meal if "budget_per_meal" in fset or not preset else preset.budget_per_meal
    lunchbox_only = bool(req.lunchbox_only or (preset.lunchbox_only if preset else False))
    flavors = list(dict.fromkeys([*(preset.preferred_flavors if preset else []), *req.preferred_flavors]))

    seed_key, seed = _seed_catalog()
    with store.read_cache_snapshot() if store is not None else nullcontext() as versions:
        recipes = _catalog_from_snapshot(store, seed_key, seed, versions, store.recipe_catalog_scope()) if store is not None else seed
        ctx = _recommendation_context(req, store, openid, recipes, flavors)
    if prefer_value is not None:
        ctx = replace(ctx, prefer_value=prefer_value)
    hard_pool = [r for r in recipes if (not lunchbox_only or r.lunchbox_friendly) and not _is_excluded(r, ctx.excluded)]
    strict_pool = [r for r in hard_pool if r.prep_complexity <= max_prep and r.cook_complexity <= max_cook and r.taste_score >= req.min_taste_score]
    dish_target = _target_dish_count(servings, lunchbox_only)
    pool = strict_pool if len(strict_pool) >= dish_target else hard_pool
    candidates = [_prepare_candidate(recipe, servings, ctx) for recipe in pool]
    if ctx.dietary_goal in _DIETARY_GOAL_TAGS:
        candidates = [candidate for candidate in candidates if _matches_dietary_goal(candidate.dish, ctx.dietary_goal)]
        if len(candidates) < dish_target and pool is strict_pool and len(hard_pool) > len(strict_pool):
            strict_ids = {r.id for r in strict_pool}
            extra = [
                cand for recipe in hard_pool if recipe.id not in strict_ids
                if _matches_dietary_goal((cand := _prepare_candidate(recipe, servings, ctx)).dish, ctx.dietary_goal)
            ]
            candidates.extend(extra)
            pool = hard_pool
    by_id = {recipe.id: recipe for recipe in pool}
    group_counts = Counter(_dish_group(c.dish.category) for c in candidates)
    soup_slots = int(dish_target >= 3 and not lunchbox_only and group_counts["soup"] > 0)
    main_slots = dish_target - soup_slots
    meat_slots = round(main_slots * meat_ratio)

    days_count = req.days if (req.mode == PlanMode.DAILY or req.days > 1) else 5
    used_across_days: set[str] = set()
    stock = {item.id: item.amount for item in ctx.fridge}
    daily_plans: list[DailyMealPlan] = []

    for day_idx in range(days_count):
        slots = {
            "soup": soup_slots, "meat": min(meat_slots, group_counts["meat"]), "veg": min(main_slots - meat_slots, group_counts["veg"]),
        }
        chosen, dishes = _choose_table(
            candidates, slots, dish_target, ctx, budget, used_across_days, req.variation_seed, day_idx, stock=stock,
        )
        used_across_days.update(c.dish.recipe_id for c in chosen)
        tl = None
        if dishes:
            ids = [d.recipe_id for d in dishes]
            tl = _build_timeline(TimelineRequest(recipe_ids=ids, servings=servings), [by_id[rid] for rid in ids])
        day_cost = round(sum(d.estimated_dish_cost for d in dishes), 2)
        day_cal = sum(d.total_calories for d in dishes)
        summary = _RECOMMENDATION_SUMMARY
        if ctx.fridge_only:
            used_core = {
                _stock_key(ing.name, ing.ingredient_id)
                for dish in dishes for ing in dish.ingredients
                if not ing.is_pantry_staple and not ing.is_optional and ing.name in dish.fridge_matched_items
            }
            if used_core:
                summary = f"只吃冰箱模式：已围绕冰箱 {len(used_core)} 样存菜排菜，缺口食材已自动转入买菜清单。"
            else:
                summary = "只吃冰箱模式：当前库存没有符合条件的菜谱。"
        elif req.fridge_only:
            summary = f"冰箱暂无可用食材，先往冰箱录入食材。{summary}"
        daily_plans.append(DailyMealPlan(
            day_index=day_idx, day_label="今日菜单" if days_count == 1 else _DAY_LABELS[day_idx % 7],
            dishes=[_detach_dish(d) for d in dishes], total_estimated_cost=day_cost, cost_per_person=round(day_cost / servings, 2),
            total_calories=day_cal, calories_per_person=round(day_cal / servings),
            serial_time_minutes=tl.serial_total_minutes if tl else 0.0,
            orchestrated_time_minutes=tl.orchestrated_total_minutes if tl else 0.0,
            fridge_hits=list(dict.fromkeys(item for d in dishes for item in d.fridge_matched_items)),
            algorithm_summary=summary, weather_context=ctx.weather_summary,
        ))

    weekly_budget = None
    if req.mode == PlanMode.WEEKLY:
        weekly_budget = _weekly_budget_summary(
            req, servings, daily_plans, ctx.prices, by_id, store, openid, stock_snapshot=(ctx.fridge, ctx.pantry),
        )
    return MealPlanResponse(
        servings=servings, mode=req.mode, applied_preset=preset.id if preset else None,
        days=daily_plans, total_estimated_cost=round(sum(d.total_estimated_cost for d in daily_plans), 2),
        weekly_budget_summary=weekly_budget,
    )


def _weekly_budget_summary(
    req: MealPlanRequest, servings: int, days: list[DailyMealPlan], prices: _ShoppingPrices,
    recipes: dict[str, Recipe], store: Store | None, openid: str,
    *, stock_snapshot: tuple[list[FridgeItem], set[str]] | None = None,
) -> WeeklyBudgetSummary:
    recipe_ids: list[str] = []
    recipe_day_map: dict[str, int] = {}
    recipe_days: list[int] = []
    for index, day in enumerate(days, start=1):
        for dish in day.dishes:
            recipe_ids.append(dish.recipe_id)
            recipe_day_map.setdefault(dish.recipe_id, index)
            recipe_days.append(index)

    fields = req.model_dump(include={"city", "poi_name", "district", "lat", "lng", "pantry_ingredients"}, exclude_unset=True)
    if prices.location and not (req.city or req.poi_name or req.district) and (req.lat is None or req.lng is None):
        fields["city"] = prices.location.city_name
    grocery_req = GroceryListRequest(
        recipe_ids=recipe_ids, recipe_day_map=recipe_day_map, menu_id=req.menu_id, servings=servings, plan_days=len(days),
        city_tier_factor=req.city_tier_factor if prices.location else prices.city_factor, **fields,
    )
    fridge, pantry = stock_snapshot if stock_snapshot is not None else _grocery_stock(grocery_req, store, openid)
    grocery = _merge_grocery(grocery_req, recipes, fridge, pantry, prices, store, None, recipe_days=recipe_days)
    checkout = _budget_checkout(grocery)
    assert grocery.takeout_comparison is not None
    takeout = grocery.takeout_comparison.estimated_takeout_cost
    savings = round(max(0.0, takeout - checkout.payable), 2)
    per_meal = round(checkout.payable / len(days), 2)
    per_person = round(checkout.payable / (len(days) * servings), 2)

    # Use the same per-dish allocation of merged costs (including rounding) on cards and in the budget.
    breakdowns = iter(grocery.dish_cost_breakdowns)
    daily_estimates = []
    for index, day in enumerate(days, start=1):
        for dish in day.dishes:
            dish.estimated_dish_cost = next(breakdowns).usage_cost
        day.total_estimated_cost = round(sum(dish.estimated_dish_cost for dish in day.dishes), 2)
        day.cost_per_person = round(day.total_estimated_cost / servings, 2)
        daily_estimates.append(WeeklyDayEstimate(
            day_index=index, day_label=day.day_label, dish_names=[dish.name for dish in day.dishes],
            estimated_cost=day.total_estimated_cost, total_minutes=round(day.orchestrated_time_minutes),
        ))
    cuisines = {dish.cuisine.strip() for day in days for dish in day.dishes if dish.cuisine.strip()}
    variety_label = f"{len(days)}天菜单"
    if all(day.dishes for day in days) and len(recipe_ids) == len(recipe_day_map):
        variety_label = f"{len(days)}天不重样"
    if cuisines:
        variety_label += f" · 覆盖{len(cuisines)}大菜系"

    batches = {batch.batch_id: batch for batch in grocery.procurement_batches}
    buy_now = batches.get("buy_now")
    midweek = batches.get("midweek_topup")
    share_lines = [
        f"【晚饭吃啥 · {len(days)}天晚饭排班表】",
        " · ".join(filter(None, (f"{servings}人份", variety_label, grocery.location_summary))),
    ]
    for day in daily_estimates:
        dishes = "、".join(day.dish_names) or "待安排"
        share_lines.append(f"{day.day_label}｜{dishes}｜约 {day.total_minutes} 分钟｜食材用量预估 ¥{day.estimated_cost:.2f}")
    platform = f" · {checkout.platform_name}" if checkout.platform_name else ""
    share_lines.extend((
        "", f"整周预估结算 ¥{checkout.payable:.2f}{platform}",
        f"每顿预估 ¥{per_meal:.2f} · 人均每顿预估 ¥{per_person:.2f} · 比外卖预计省 ¥{savings:.2f}",
    ))
    for batch_id, title in (("buy_now", "🛒 周初先买（耐放食材和前两天鲜品）"), ("midweek_topup", "🌿 周中补买（周三晚补买叶菜、水产等鲜品）")):
        batch = batches.get(batch_id)
        share_lines.extend(("", f"{title} · 包装预估 ¥{batch.estimated_checkout_total if batch else 0.0:.2f}"))
        items = [f"{item.name} {item.amount:g}{item.unit}" for item in batch.items] if batch else []
        share_lines.append("、".join(items) or "无需采购")
    share_lines.extend(("", "金额为食材参考价与包装估算。双批小计按包装参考价，整周比价含运费及冰箱抵扣，以各买菜小程序实时结算页为准。"))
    return WeeklyBudgetSummary(
        total_days=len(days), total_dishes=len(recipe_ids), unique_cuisines_count=len(cuisines), cuisine_variety_label=variety_label,
        estimated_week_checkout_total=checkout.payable, estimated_per_meal_cost=per_meal, estimated_per_person_per_meal=per_person,
        estimated_savings_vs_takeout=savings, best_platform_name=checkout.platform_name,
        buy_now_count=len(buy_now.item_names) if buy_now else 0, buy_now_total=buy_now.estimated_checkout_total if buy_now else 0.0,
        buy_now_preview=buy_now.item_names[:5] if buy_now else [],
        midweek_topup_count=len(midweek.item_names) if midweek else 0, midweek_topup_total=midweek.estimated_checkout_total if midweek else 0.0,
        midweek_topup_preview=midweek.item_names[:5] if midweek else [], daily_estimates=daily_estimates, weekly_share_plan_text="\n".join(share_lines),
    )


def swap_dish(req: SwapDishRequest, store: Store | None = None, openid: str = "default") -> PlannedDish:
    all_recipes = _recipe_catalog(store)
    by_id = {r.id: r for r in all_recipes}
    current = by_id.get(req.current_recipe_id)
    target_cat = req.target_category or (current.category if current else None)
    blocked = {req.current_recipe_id, *req.exclude_recipe_ids}
    ctx = _recommendation_context(req, store, openid, all_recipes, req.preferred_flavors)
    valid = [r for r in all_recipes if r.id not in blocked and (not req.lunchbox_only or r.lunchbox_friendly) and not _is_excluded(r, ctx.excluded)]
    if not valid:
        raise MenuValidationError("没有符合条件的替换菜品")
    same_category = [r for r in valid if target_cat is None or r.category == target_cat]
    within_complexity = [r for r in same_category if r.prep_complexity <= req.max_prep_complexity and r.cook_complexity <= req.max_cook_complexity]
    cands = within_complexity or same_category or valid
    candidates = [_prepare_candidate(recipe, req.servings, ctx) for recipe in cands]
    remaining_menu = [by_id[rid] for rid in dict.fromkeys(req.exclude_recipe_ids) if rid in by_id and rid != req.current_recipe_id]
    table = [_prepare_candidate(recipe, req.servings, ctx) for recipe in remaining_menu]
    return _detach_dish(_choose_table(candidates, {}, 1, ctx, None, set(), None, 0, table)[1][0])


def build_timeline(req: TimelineRequest, store: Store | None = None) -> OrchestratedTimelineResponse:
    by_id = {r.id: r for r in _recipe_catalog(store)}
    selected = [by_id[rid] for rid in req.recipe_ids if rid in by_id]
    return _build_timeline(req, selected)


def _build_timeline(req: TimelineRequest, selected: list[Recipe]) -> OrchestratedTimelineResponse:
    rtc_set = set(req.ready_to_cook_recipe_ids)
    chains: list[tuple[Recipe, deque[tuple[CookingStep, float]]]] = []
    serial_total = 0.0
    selected = list({recipe.id: recipe for recipe in selected if recipe.steps}.values())

    for recipe in selected:
        if recipe.id in rtc_set and recipe.ready_to_cook is not None:
            fast_dur = max(3.0, round(sum(step.duration_minutes for step in recipe.steps) - recipe.ready_to_cook.saves_minutes, 1))
            rtc_phase = StepPhase.PARALLEL_COOK if any(step.phase == StepPhase.PARALLEL_COOK for step in recipe.steps) else StepPhase.ACTIVE_FRY
            steps = [CookingStep(
                step_no=1, phase=rtc_phase, duration_minutes=fast_dur, is_marinate=False, timer_seconds=int(fast_dur * 60),
                instruction=f"拆封净菜/预制包【{recipe.ready_to_cook.sku_keyword}】快速下锅烹制出锅。",
            )]
        else:
            steps = sorted(recipe.steps, key=lambda step: step.step_no)
        serial_total += sum(step.duration_minutes for step in steps)
        chain: deque[tuple[CookingStep, float]] = deque()
        next_wait = 0.0
        for step in reversed(steps):
            if step.is_marinate or step.phase == StepPhase.PARALLEL_COOK:
                next_wait = step.duration_minutes
            chain.appendleft((step, next_wait))
        chains.append((recipe, chain))

    # Only each dish's next step is eligible, and it waits for the full end of its predecessor.
    ready_at = dict.fromkeys(range(len(chains)), 0.0)
    cook_available, max_end = 0.0, 0.0

    def priority(dish_index: int) -> tuple[float, bool, float, int, int]:
        recipe, chain = chains[dish_index]
        step, next_wait = chain[0]
        frying = step.phase == StepPhase.ACTIVE_FRY
        phase_rank = _CATEGORY_FRY_RANK[recipe.category] + 2 if frying else int(step.phase == StepPhase.PREP)
        return max(cook_available, ready_at[dish_index]), not step.is_marinate, -next_wait, phase_rank, step.step_no if frying else 0

    nodes: list[TimelineNode] = []
    while ready_at:
        dish_index = min(ready_at, key=priority)
        recipe, chain = chains[dish_index]
        step, _ = chain.popleft()
        start = max(cook_available, ready_at[dish_index])
        end = start + step.duration_minutes
        max_end = max(max_end, end)
        if chain:
            ready_at[dish_index] = end
        else:
            del ready_at[dish_index]

        hint: str | None = None
        hands_on = step.duration_minutes
        if step.is_marinate:
            label, hint = "提前腌泡", "静置腌泡期间可切配其他菜"
            hands_on *= 0.5
        elif step.phase == StepPhase.PARALLEL_COOK:
            label, hint = "并行煲蒸", "锅具后台煲蒸中，腾出双手同步备菜与快炒"
            hands_on = min(2.0, hands_on * 0.25)
        elif step.phase == StepPhase.PREP:
            label = "集中备菜"
        else:
            label = "猛火快炒"
        cook_available = start + hands_on
        action = step.instruction
        if req.servings >= 5 and step.phase == StepPhase.ACTIVE_FRY:
            action += f"（{req.servings}人份建议分两锅炒）"
        nodes.append(TimelineNode(
            order=len(nodes) + 1, start_minute=round(start, 1), end_minute=round(end, 1), phase=step.phase, phase_label=label,
            recipe_id=recipe.id, dish_name=recipe.name, action=action, parallel_hint=hint, timer_seconds=step.timer_seconds,
        ))

    serial_total, orchestrated_total = round(serial_total, 1), round(max_end, 1)
    return OrchestratedTimelineResponse(
        servings=req.servings, dish_count=len(selected), serial_total_minutes=serial_total,
        orchestrated_total_minutes=orchestrated_total, saved_minutes=round(max(0.0, serial_total - orchestrated_total), 1),
        keep_screen_on_recommended=True, nodes=nodes,
    )


@dataclass
class _GroceryIngredient:
    ingredient: ScaledIngredient
    key: tuple[str, str]
    factor: int
    stocked: float
    substituted_from: str = ""


@dataclass(frozen=True)
class _GroceryDish:
    recipe: Recipe
    ingredients: list[_GroceryIngredient]
    ready_to_cook: ReadyToCookOption | None = None
    day: int = 1


@dataclass(frozen=True)
class _GroceryCost:
    pricing: IngredientPricing
    usage: float
    fridge_saved: float


def _grocery_cost(item: MergedGroceryItem, pricing: IngredientPricing, fridge_saved: float, legacy_multiplier: float | None) -> _GroceryCost:
    if legacy_multiplier is not None and pricing.price_source == "reference_estimate":
        return _GroceryCost(pricing, item.estimated_cost * legacy_multiplier, fridge_saved * legacy_multiplier)
    return _GroceryCost(pricing, round(item.total_amount * pricing.unit_price, 2), round(item.fridge_deducted_amount * pricing.unit_price, 2))


def _allocate_cost(cost: float, previous: float, amount: float, total: float) -> float:
    if amount <= 0 or total <= 0:
        return 0.0
    cumulative = round(cost * min(round(previous + amount, 9), total) / total, 2)
    return round(cumulative - round(cost * previous / total, 2), 2)


def _dish_costs(
    dishes: list[_GroceryDish],
    merged: dict[tuple[str, str], MergedGroceryItem],
    costs: dict[tuple[str, str], _GroceryCost],
    servings: int,
    platform_id: PricePlatformId = "general",
    multiplier: float = 1.0,
) -> list[DishCostBreakdown]:
    fridge_remaining = {key: item.fridge_deducted_amount for key, item in merged.items()}
    bought_so_far: dict[tuple[str, str], float] = {}
    breakdowns: list[DishCostBreakdown] = []
    for dish in dishes:
        details: list[DishIngredientCost] = []
        calibrated_ids: set[str] = set()
        fridge_saved = 0.0
        unrounded_usage = 0.0
        for line in dish.ingredients:
            ing, key = line.ingredient, line.key
            item, cost = merged[key], costs[key]
            # Allocate in the merged unit while retaining the recipe's amount and unit in the response.
            factor = line.factor / _stock_measure(key[0], item.unit)[1]
            stocked = min(fridge_remaining[key], round(line.stocked * factor, 9))
            used_stock = round(item.fridge_deducted_amount - fridge_remaining[key], 9)
            fridge_saved += _allocate_cost(cost.fridge_saved, used_stock, stocked, item.fridge_deducted_amount)
            fridge_remaining[key] = round(fridge_remaining[key] - stocked, 9)
            amount_to_buy = round((ing.scaled_amount - line.stocked) * factor, 9) if needs_purchase(item) else 0.0
            bought = bought_so_far.get(key, 0.0)
            usage = _allocate_cost(cost.usage, bought, amount_to_buy, item.total_amount)
            checkout = _allocate_cost(cost.pricing.pack_cost, bought, amount_to_buy, item.total_amount)
            bought_so_far[key] = round(bought + amount_to_buy, 9)
            if amount_to_buy:
                unrounded_usage += cost.usage * amount_to_buy / item.total_amount
                if cost.pricing.price_source == "user_calibrated":
                    calibrated_ids.add(ing.ingredient_id)
            details.append(DishIngredientCost(
                ingredient_id=ing.ingredient_id, name=ing.name, amount=ing.scaled_amount, unit=ing.unit, usage_cost=usage,
                pack_label=cost.pricing.pack_spec.label, pack_cost=checkout,
                in_fridge=item.in_fridge or (line.stocked > 0 and line.stocked == ing.scaled_amount), price_source=cost.pricing.price_source,
            ))
        rtc_price = dish.ready_to_cook.estimated_price * multiplier if dish.ready_to_cook else 0.0
        rtc_checkout = rtc_price if dish.ready_to_cook and (platform_id == "general" or available_on_platform(dish.ready_to_cook, platform_id)) else 0.0
        usage_total = sum(ing.usage_cost for ing in details) if platform_id == "general" else unrounded_usage
        breakdowns.append(DishCostBreakdown(
            recipe_id=dish.recipe.id, dish_name=dish.recipe.name, servings=servings,
            usage_cost=round(usage_total + rtc_price, 2),
            checkout_cost=round(sum(ing.pack_cost for ing in details) + rtc_checkout, 2),
            fridge_saved=round(fridge_saved, 2), calibrated_items_count=len(calibrated_ids), ingredients=details,
        ))
    return breakdowns


def _delivery_amounts(basket: float, threshold: float, fee: float) -> tuple[float, float]:
    gap = round(max(0.0, threshold - basket), 2)
    payable = round(basket + fee, 2) if 0 < basket < threshold else basket
    return gap, payable


def _delivery_instruction(basket: float, gap: float, threshold: float, weather_note: str) -> str:
    if basket <= 0:
        return "冰箱与常备库已集齐全部食材，无需额外下单！"
    if threshold == 0:
        instruction = "已免基础运费，复制清单即可一键搜购。"
    elif basket >= threshold:
        instruction = f"已满 ¥{threshold:.0f} 免基础运费，复制清单即可一键搜购。"
    else:
        instruction = f"还差 ¥{gap:.1f} 免运费（可顺手补葱姜蒜/牛奶凑单）。"
    return f"{instruction} {weather_note}" if weather_note else instruction


_FREE_SHIPPING_FILLER_PACKS = (
    ("葱姜蒜组合", "葱姜蒜组合", "150g/份", 2.5),
    ("嫩豆腐", "嫩豆腐", "350g/盒", 2.8),
    ("金针菇", "金针菇", "150g/盒", 3.2),
    ("挂面", "挂面", "400g/袋", 4.5),
    ("鲜鸡蛋", "鲜鸡蛋", "6枚/盒", 5.9),
    ("纯牛奶", "纯牛奶", "250ml×2", 6.8),
    ("圣女果/水果黄瓜", "圣女果", "400g/盒", 7.8),
    ("鲜牛奶", "鲜牛奶", "950ml/盒", 11.9),
    ("鲜土鸡蛋", "土鸡蛋", "10枚/盒", 12.8),
    ("五常大米", "五常大米", "2.5kg/袋", 19.9),
)


def _smart_fillers(basket: float, pricing: _OrderPricing, multiplier: float, purchased_names: set[str]) -> list[FreeShippingFiller]:
    gap, payable = pricing.amounts(basket)
    effective_fee = pricing.shipping_fee(basket)
    # Staple packs vary less than the overall basket, so apply half of the local price adjustment.
    factor = (1.0 + multiplier) / 2
    fillers = []
    for name, keyword, pack_label, reference_price in _FREE_SHIPPING_FILLER_PACKS:
        estimated_price = round(reference_price * factor, 2)
        if estimated_price < gap or any(_stock_key(option) in purchased_names for option in (keyword, *name.split("/"))):
            continue
        _, payable_with_filler = pricing.amounts(round(basket + estimated_price, 2))
        net_extra_cost = round(payable_with_filler - payable, 2)
        if net_extra_cost <= 0:
            reason = f"凑单倒省 ¥{abs(net_extra_cost):.1f} · 白拿{name}还免 ¥{effective_fee:g} 运费！"
        else:
            reason = f"仅多花 ¥{net_extra_cost:.1f} 即可免 ¥{effective_fee:g} 运费"
        fillers.append(FreeShippingFiller(
            name=name, search_keyword=keyword, pack_label=pack_label, estimated_price=estimated_price,
            fee_saved=effective_fee, net_extra_cost=net_extra_cost, reason=reason,
        ))
    return sorted(fillers, key=lambda filler: filler.estimated_price)[:3]


@dataclass(frozen=True)
class _MemberBenefit:
    label: str
    price_percent: int = 100
    minimum_cents: int = 0
    rebate_cents: int = 0
    shipping_credit: float | None = 0.0  # None waives the entire basic shipping fee.


_MEMBER_BENEFITS: dict[ShoppingPlatformId, _MemberBenefit] = {
    "dingdong": _MemberBenefit("叮咚绿卡", 96, shipping_credit=None),
    "hema": _MemberBenefit("盒马X会员", 92, shipping_credit=None),
    "pupu": _MemberBenefit("朴朴会员", 97, shipping_credit=None),
    "xiaoxiang": _MemberBenefit("小象神券", minimum_cents=2900, rebate_cents=300, shipping_credit=None),
    "qixian": _MemberBenefit("七鲜PLUS", 95, shipping_credit=3.0),
    "duoduo": _MemberBenefit("多多平台券", minimum_cents=1500, rebate_cents=200),
}


@dataclass(frozen=True)
class _OrderPricing:
    threshold: float
    fee: float
    member: _MemberBenefit | None
    coupon_hundredths_of_cent: int

    @property
    def has_offer(self) -> bool:
        return self.member is not None or self.coupon_hundredths_of_cent > 0

    @property
    def price_percent(self) -> int:
        return self.member.price_percent if self.member else 100

    def shipping_terms(self, basket: float) -> tuple[float, float]:
        if self.member is None or basket <= 0:
            return self.threshold, self.fee
        credit = self.member.shipping_credit
        fee = 0.0 if credit is None else max(0.0, self.fee - credit)
        return (self.threshold if fee else 0.0), fee

    def shipping_fee(self, basket: float) -> float:
        threshold, fee = self.shipping_terms(basket)
        return fee if 0 < basket < threshold else 0.0

    def member_rebate(self, basket_cents: int) -> int:
        return self.member.rebate_cents if self.member and basket_cents >= self.member.minimum_cents else 0

    def payable_cents(self, basket_cents: int, include_coupon: bool = True) -> int:
        if basket_cents <= 0:
            return 0
        goods = basket_cents * self.price_percent - self.member_rebate(basket_cents) * 100
        if include_coupon:
            goods -= self.coupon_hundredths_of_cent
        # Round half-up once, after stacking discounts, and keep a one-cent goods minimum.
        return max(1, (goods + 50) // 100) + round(self.shipping_fee(basket_cents / 100) * 100)

    def amounts(self, basket: float) -> tuple[float, float]:
        if not self.has_offer or basket <= 0:
            return _delivery_amounts(basket, self.threshold, self.fee)
        threshold, _ = self.shipping_terms(basket)
        return round(max(0.0, threshold - basket), 2), self.payable_cents(round(basket * 100)) / 100

    def benefits(self, basket: float, payable: float) -> tuple[bool, float, str]:
        if not self.has_offer or basket <= 0:
            return False, 0.0, ""
        parts: list[str] = []
        cents = round(basket * 100)
        if self.member:
            if self.member.shipping_credit is None:
                parts.append("免邮")
            elif self.member.shipping_credit and basket < self.threshold:
                parts.append(f"运费减 ¥{self.member.shipping_credit:g}")
            if self.price_percent < 100:
                parts.append(f"{self.price_percent / 10:g}折")
            if rebate := self.member_rebate(cents):
                parts.append(f"满{self.member.minimum_cents / 100:g}减{rebate / 100:g}元")
            if parts:
                parts[0] = self.member.label + parts[0]
        member_applied = bool(parts)
        if self.coupon_hundredths_of_cent and self.payable_cents(cents, include_coupon=False) > round(payable * 100):
            parts.append("红包")
        _, baseline = _delivery_amounts(basket, self.threshold, self.fee)
        saved = round(baseline - payable, 2)
        return member_applied, saved, f"{'+'.join(parts)}已省 ¥{saved:.2f}" if parts else ""


@dataclass(frozen=True)
class _OrderLine:
    name: str
    clipboard_line: str
    pack_costs: dict[ShoppingPlatformId, float]
    pack_counts: dict[ShoppingPlatformId, int]


def _split_lines(
    lines: list[_OrderLine], pair: tuple[ShoppingPlatformId, ShoppingPlatformId], first: _OrderPricing, second: _OrderPricing,
    *, max_nodes: int = 8000,
) -> tuple[list[_OrderLine], list[_OrderLine]] | None:
    basket_a = basket_b = fixed_mask = 0
    has_a = has_b = False
    positive_line_costs = True
    choices: list[tuple[int, int, int]] = []
    for index, line in enumerate(lines):
        a, b = (line.pack_costs.get(pid) for pid in pair)
        positive_line_costs = positive_line_costs and all(cost is None or cost >= .01 for cost in (a, b))
        if a is None:
            if b is None:
                return None
            basket_b += round(b * 100)
            has_b = True
        elif b is None:
            basket_a += round(a * 100)
            fixed_mask |= 1 << index
            has_a = True
        else:
            choices.append((1 << index, round(a * 100), round(b * 100)))

    fixed = basket_a, basket_b, has_a, has_b, fixed_mask
    seed = _seed_split(choices, first, second, *fixed)
    if seed is None:
        return None
    best_total, best_mask = seed

    rate_a, rate_b = first.price_percent, second.price_percent
    # Try the cheaper percentage-adjusted assignment first. Branch on larger price differences first.
    choices.sort(key=lambda choice: abs(choice[1] * rate_a - choice[2] * rate_b), reverse=True)
    remaining = [(0, 0, 0, 0, 0)]
    for _, a, b in reversed(choices):
        max_a, max_b, cheap_a, cheap_b, maximum_goods = remaining[-1]
        adjusted_a, adjusted_b = a * rate_a, b * rate_b
        if adjusted_a <= adjusted_b:
            cheap_a += a
        else:
            cheap_b += b
        remaining.append((max_a + a, max_b + b, cheap_a, cheap_b, maximum_goods + max(adjusted_a, adjusted_b)))
    remaining.reverse()

    has_offers = first.has_offer or second.has_offer
    # Without discounts, basket amounts above the shipping thresholds only affect the combined goods cost.
    threshold_a, threshold_b = (math.ceil(Decimal(str(price.threshold)) * 100) for price in (first, second))
    terms_a, terms_b = (_split_price_terms(pricing) for pricing in (first, second))
    stack = [(0, *fixed)]
    visited: dict[tuple[int, int, int, bool, bool], int] = {}
    transfer_costs = None
    # _seed_split already found a feasible solution. Bound both work and visited states.
    while stack and max_nodes > 0:
        max_nodes -= 1
        index, basket_a, basket_b, has_a, has_b, mask = stack.pop()
        state_a, state_b = (basket_a, basket_b) if has_offers else (min(basket_a, threshold_a), min(basket_b, threshold_b))
        state = index, state_a, state_b, has_a, has_b
        goods_total = basket_a + basket_b
        if visited.get(state, math.inf) <= goods_total:
            continue
        visited[state] = goods_total
        if index == len(choices):
            if has_a and has_b:
                total = first.payable_cents(basket_a) + second.payable_cents(basket_b)
                if total < best_total:
                    best_total, best_mask = total, mask
            continue
        max_a, max_b, cheap_a, cheap_b, maximum_goods = remaining[index]
        max_a += basket_a
        max_b += basket_b
        # Even if both orders could claim every attainable discount, this much would still be payable.
        goods_a = basket_a * rate_a - first.member_rebate(max_a) * 100 - first.coupon_hundredths_of_cent
        goods_b = basket_b * rate_b - second.member_rebate(max_b) * 100 - second.coupon_hundredths_of_cent
        leg_min_a = max(1 if basket_a or positive_line_costs else 0, (goods_a + 50) // 100)
        leg_min_b = max(1 if basket_b or positive_line_costs else 0, (goods_b + 50) // 100)
        minimum_cents = max((goods_a + goods_b + cheap_a * rate_a + cheap_b * rate_b) // 100, leg_min_a + leg_min_b)
        minimum_cents += round((first.shipping_fee(max_a / 100) if basket_a or positive_line_costs else 0.0) * 100)
        minimum_cents += round((second.shipping_fee(max_b / 100) if basket_b or positive_line_costs else 0.0) * 100)
        if minimum_cents >= best_total:
            continue
        # Small orders are cheaper to search directly after the inexpensive bound above.
        if index == 0 and len(choices) > 12 and positive_line_costs:
            transfer_costs = _split_transfer_costs(choices, (rate_a, rate_b), (
                max(0, max(terms[0] for terms in terms_a) - basket_a), max(0, max(terms[0] for terms in terms_b) - basket_b),
            ))
        if transfer_costs is not None:
            costs_a, costs_b = transfer_costs[index]
            cheap_a += basket_a
            cheap_b += basket_b
            minimum_a = _split_leg_bounds(terms_a, rate_a, basket_a, cheap_a, costs_a)
            minimum_b = _split_leg_bounds(terms_b, rate_b, basket_b, cheap_b, costs_b)
            minimum_goods = cheap_a * rate_a + cheap_b * rate_b
            maximum_goods += basket_a * rate_a + basket_b * rate_b
            # The two carts draw their incoming transfers from disjoint sets of items.
            minimum_cents = best_total
            for need_a, extra_a, discount_a, floor_a, fee_a in minimum_a:
                for need_b, extra_b, discount_b, floor_b, fee_b in minimum_b:
                    required_goods = need_a + need_b
                    if required_goods > maximum_goods:
                        continue
                    goods = max(required_goods, minimum_goods + extra_a + extra_b)
                    lower_bound = max((goods - discount_a - discount_b) // 100, floor_a + floor_b) + fee_a + fee_b
                    minimum_cents = min(minimum_cents, lower_bound)
            if minimum_cents >= best_total:
                continue
        bit, a, b = choices[index]
        to_a = (index + 1, basket_a + a, basket_b, True, has_b, mask | bit)
        to_b = (index + 1, basket_a, basket_b + b, has_a, True, mask)
        stack.extend((to_b, to_a) if a * rate_a <= b * rate_b else (to_a, to_b))

    assigned_a, assigned_b = [], []
    for index, line in enumerate(lines):
        (assigned_a if best_mask & (1 << index) else assigned_b).append(line)
    return assigned_a, assigned_b


def _split_price_terms(pricing: _OrderPricing) -> list[tuple[int, int, int]]:
    # Each option describes the subtotal needed for its shipping fee and discount to apply.
    threshold, fee = pricing.shipping_terms(1.0)
    shipping = [(0, round(fee * 100)), (math.ceil(Decimal(str(threshold)) * 100), 0)] if fee else [(0, 0)]
    rebates = [(0, 0)]
    if pricing.member and pricing.member.rebate_cents:
        rebates.append((pricing.member.minimum_cents, pricing.member.rebate_cents * 100))
    return [(max(minimum, threshold), fee, rebate + pricing.coupon_hundredths_of_cent) for threshold, fee in shipping for minimum, rebate in rebates]


type _TransferCosts = list[tuple[int, int]]


def _split_transfer_costs(
    choices: list[tuple[int, int, int]], rates: tuple[int, int], limits: tuple[int, int],
) -> list[tuple[_TransferCosts, _TransferCosts]] | None:
    # Keep only non-dominated (subtotal, surcharge) pairs. Neighboring cents
    # with the same cost share a breakpoint instead of a row per cent.
    a_costs = b_costs = [(0, 0)]
    table = [(a_costs, b_costs)]
    points = 0
    for _, a, b in reversed(choices):
        difference = a * rates[0] - b * rates[1]
        costs, amount, limit = (a_costs, a, limits[0]) if difference > 0 else (b_costs, b, limits[1])
        combined = dict(costs)
        for subtotal, cost in costs:
            total = min(limit, subtotal + amount)
            extra = cost + abs(difference)
            if total not in combined or extra < combined[total]:
                combined[total] = extra
        frontier = []
        best = math.inf
        for total in sorted(combined, reverse=True):
            if combined[total] < best:
                best = combined[total]
                frontier.append((total, best))
        frontier.reverse()
        points += len(frontier)
        if points > 32000:
            # The simpler admissible bound in _split_lines still applies.
            return None
        if difference > 0:
            a_costs = frontier
        else:
            b_costs = frontier
        table.append((a_costs, b_costs))
    table.reverse()
    return table


def _split_leg_bounds(
    terms: list[tuple[int, int, int]], rate: int, assigned: int, cheapest: int, transfers: _TransferCosts,
) -> list[tuple[int, float, int, int, int]]:
    bounds = []
    for minimum, fee, discount in terms:
        index = bisect_left(transfers, (max(0, minimum - cheapest),))
        if index < len(transfers):
            extra = transfers[index][1]
            goods = max(minimum, assigned) * rate
            bounds.append((goods, extra, discount, max(1, (goods - discount + 50) // 100), fee))
    return bounds


def _seed_split(
    choices: list[tuple[int, int, int]], first: _OrderPricing, second: _OrderPricing,
    fixed_a: int, fixed_b: int, has_a: bool, has_b: bool, fixed_mask: int,
) -> tuple[int, int] | None:
    # Sweep by adjusted price difference and each basket price to seed an upper bound for the exact search.
    rate_a, rate_b = first.price_percent, second.price_percent
    orders = (
        sorted(choices, key=lambda item: item[1] * rate_a - item[2] * rate_b),
        sorted(choices, key=lambda item: item[1]),
        sorted(choices, key=lambda item: -item[2]),
    )
    initial_b = fixed_b + sum(b for _, _, b in choices)
    first_payable, second_payable = first.payable_cents, second.payable_cents
    best_total: int | None = None
    best_mask = 0
    for order in orders:
        a, b, mask = fixed_a, initial_b, fixed_mask
        if has_a and (has_b or order):
            total = first_payable(a) + second_payable(b)
            if best_total is None or total < best_total:
                best_total, best_mask = total, mask
        for count, (bit, cost_a, cost_b) in enumerate(order, 1):
            a, b, mask = a + cost_a, b - cost_b, mask | bit
            if count == len(order) and not has_b:
                break
            total = first_payable(a) + second_payable(b)
            if best_total is None or total < best_total:
                best_total, best_mask = total, mask
    return (best_total, best_mask) if best_total is not None else None


def _split_leg(quote: PlatformRelayConfig, lines: list[_OrderLine], weather_note: str, pricing: _OrderPricing) -> SplitOrderLeg:
    basket = round(sum(line.pack_costs[quote.platform_id] for line in lines), 2)
    gap, payable = pricing.amounts(basket)
    threshold, _ = pricing.shipping_terms(basket)
    _, _, benefit = pricing.benefits(basket, payable)
    instruction = _delivery_instruction(basket, gap, threshold, weather_note)
    leg = SplitOrderLeg(
        platform_id=quote.platform_id, platform_name=quote.platform_name, jump_mode=quote.jump_mode,
        wx_app_id=quote.wx_app_id, wx_path=quote.wx_path, item_names=[line.name for line in lines],
        clipboard_text=f"【晚饭吃啥·{quote.platform_name}买菜清单】\n" + "\n".join(line.clipboard_line for line in lines),
        estimated_checkout_basket_total=basket, delivery_fee=pricing.shipping_fee(basket), estimated_checkout_payable_total=payable,
        free_shipping_gap=gap, relay_instruction=f"{instruction} {benefit}" if benefit else instruction,
    )
    leg._pack_count = sum(line.pack_counts[quote.platform_id] for line in lines)
    return leg


_MISSING_PRICE_NOTE = "部分私房菜食材暂无参考价，请校准实价后再比价"


def _best_buy_strategy(
    quotes: list[PlatformRelayConfig], lines: list[_OrderLine], weather_note: str, order_prices: dict[ShoppingPlatformId, _OrderPricing],
    *, has_unpriced_items: bool,
) -> tuple[BestBuyStrategy, float]:
    if not lines:
        return BestBuyStrategy(headline="冰箱食材已集齐", reason="本次无需下单。"), 0.0
    if has_unpriced_items:
        return BestBuyStrategy(headline="部分食材待校价", reason=_MISSING_PRICE_NOTE), 0.0
    available = [quote for quote in quotes if quote.is_covered_in_city and not quote.is_disabled]
    covered = [quote for quote in available if quote.fulfillment_mode == "instant"]
    singles = [quote for quote in covered if quote.covers_full_order]
    next_day = next((quote for quote in available if quote.fulfillment_mode == "next_day_pickup" and quote.covers_full_order), None)
    cheapest_single = min(singles, key=lambda quote: quote.estimated_checkout_payable_total, default=None)
    lowest_total = cheapest_single.estimated_checkout_payable_total if cheapest_single else 0.0
    best_single = next((
        quote for quote in singles
        if quote.is_preferred and round(quote.estimated_checkout_payable_total - lowest_total, 2) <= 0.50
    ), cheapest_single)
    single_total = best_single.estimated_checkout_payable_total if best_single else 0.0
    highest_total = max((quote.estimated_checkout_payable_total for quote in singles), default=0.0)
    for quote in singles:
        quote.savings_vs_highest = round(highest_total - quote.estimated_checkout_payable_total, 2)
    next_day_total = next_day.estimated_checkout_payable_total if next_day else 0.0
    if next_day and best_single:
        next_day.savings_vs_highest = round(max(0.0, highest_total - next_day_total), 2)

    split_total, split_legs = 0.0, []
    for first, second in combinations(covered, 2):
        pair = first.platform_id, second.platform_id
        price_a, price_b = (order_prices[pid] for pid in pair)
        allocation = _split_lines(lines, pair, price_a, price_b)
        if allocation is None:
            continue
        legs = [_split_leg(quote, order, weather_note, pricing) for quote, order, pricing in zip((first, second), allocation, (price_a, price_b))]
        total = round(sum(leg.estimated_checkout_payable_total for leg in legs), 2)
        if not split_legs or total < split_total:
            split_total, split_legs = total, legs

    net_savings = round(single_total - split_total, 2) if best_single and split_legs else 0.0
    preferred_premium = round(single_total - lowest_total, 2)
    use_split = bool(split_legs) and (cheapest_single is None or round(lowest_total - split_total, 2) >= .5)
    if use_split:
        headline = " + ".join(leg.platform_name for leg in split_legs) + "智能拆单"
        if best_single:
            comparison = "偏好平台一站购" if preferred_premium else "最低价一站购"
            reason = f"双平台合计含运费比{comparison}净省 ¥{net_savings:.2f}。"
        else:
            reason = "两个平台合购可买齐所选商品。"
    elif best_single:
        headline = f"{best_single.platform_name}一站购"
        if preferred_premium:
            reason = f"偏好平台整单实付比最低价高 ¥{preferred_premium:.2f}，建议一站购。"
        elif not split_legs:
            reason = "已覆盖平台中整单实付最低。"
        elif net_savings < 0:
            reason = f"拆单含运费反贵 ¥{-net_savings:.2f}，一站购更划算。"
        elif net_savings > 0:
            reason = f"拆单含运费仅净省 ¥{net_savings:.2f}，低于 ¥0.50，建议一站购。"
        else:
            reason = "两种买法含运费实付相同，建议一站购。"
    else:
        headline = "暂无可买齐商品的一站购平台"
        reason = "可查看两平台合购清单。" if split_legs else "请核对所选商品的配送范围。"
    if best_single and split_legs:
        split_fee = sum(leg.delivery_fee for leg in split_legs)
        single_fee = order_prices[best_single.platform_id].shipping_fee(best_single.estimated_checkout_basket_total)
        extra_fee = round(split_fee - single_fee, 2)
        shipping = f"拆单合计运费 ¥{split_fee:.2f}"
        if extra_fee:
            shipping += f"，比一站购{'多付' if extra_fee > 0 else '少付'} ¥{abs(extra_fee):.2f} 运费。"
        else:
            shipping += "，与一站购运费相同。"
        reason = shipping + reason
    strategy = BestBuyStrategy(
        recommended_mode="split_order" if use_split else "single_platform", headline=headline, reason=reason,
        best_single_platform_id=best_single.platform_id if best_single else None,
        best_single_platform_name=best_single.platform_name if best_single else "",
        best_single_payable_total=single_total, highest_single_payable_total=highest_total, savings_vs_highest=round(highest_total - single_total, 2),
        split_total_payable=split_total, split_saves_vs_single=max(0.0, net_savings), split_legs=split_legs,
        next_day_platform_id=next_day.platform_id if next_day else None,
        next_day_platform_name=next_day.platform_name if next_day else "",
        next_day_payable_total=next_day_total,
        next_day_extra_savings=round(max(0.0, single_total - next_day_total), 2) if next_day and best_single else 0.0,
    )
    return strategy, split_total if use_split else lowest_total


def _grocery_stock(req: GroceryListRequest, store: Store | None, openid: str) -> tuple[list[FridgeItem], set[str]]:
    fridge_items = store.list_fridge_items(openid, menu_id=req.menu_id) if store else []
    pantry_names = req.pantry_ingredients
    if store and "pantry_ingredients" not in req.model_fields_set and (req.menu_id is None or store.is_default_menu(req.menu_id, openid)):
        pantry_names = store.get_preferences(openid).pantry_ingredients
    return [item for item in fridge_items if item.days_left >= 0], _untracked_pantry(pantry_names, fridge_items)


def _shopping_prices(req: GroceryListRequest, store: Store | None, openid: str, *, respect_disabled_platforms: bool = False) -> _ShoppingPrices:
    location = _offline_location(store, req.city, req.lat, req.lng, poi_name=req.poi_name, district=req.district)
    prices = _shopping_prices_at_location(req, store, openid, location)
    if respect_disabled_platforms:
        return replace(prices, strictly_disabled_platforms=frozenset(req.disabled_platforms))
    return prices


def _shopping_prices_at_location(
    req: GroceryListRequest, store: Store | None, openid: str, location: LocationContextResponse | None,
) -> _ShoppingPrices:
    return _ShoppingPrices(
        location.effective_price_factor if location else req.city_tier_factor, location,
        store.get_price_override_map(openid) if store else {}, store.list_market_snapshots() if store else [],
    )


def _takeout_meal_cost(self_cook_cost: float, servings: int, dish_count: int, city_factor: float) -> float:
    return round(max(24.0 * servings * city_factor, self_cook_cost * 1.95 + 6.0 * dish_count), 2) if dish_count else 0.0


def _estimate_takeout_cost(
    self_cook_cost: float, servings: int, city_factor: float, scheduled_dishes: Iterable[tuple[int, DishCostBreakdown]],
) -> float:
    dish_counts: Counter[int] = Counter()
    reference_costs: dict[int, float] = defaultdict(float)
    for day, dish in scheduled_dishes:
        dish_counts[day] += 1
        reference_costs[day] += dish.checkout_cost
    reference_total = sum(reference_costs.values())
    dish_count = sum(dish_counts.values())
    # Use each meal's share of the basket to apportion the weekly checkout, including delivery.
    total = 0.0
    for day, count in dish_counts.items():
        share = reference_costs[day] / reference_total if reference_total else count / dish_count
        total += _takeout_meal_cost(self_cook_cost * share, servings, count, city_factor)
    return round(total, 2)


def _build_takeout_comparison(
    self_cook_cost: float, servings: int, dish_count: int, total_calories: int, city_factor: float = 1.0,
    *, scheduled_dishes: Iterable[tuple[int, DishCostBreakdown]] | None = None,
) -> TakeoutComparison:
    takeout = (
        _estimate_takeout_cost(self_cook_cost, servings, city_factor, scheduled_dishes) if scheduled_dishes is not None
        else _takeout_meal_cost(self_cook_cost, servings, dish_count, city_factor)
    )
    saved = round(max(0.0, takeout - self_cook_cost), 2)
    equivalent = next((label for minimum, label in (
        (45, "相当于省下 1 张电影票"), (25, "相当于省下 2 杯奶茶"),
        (14, "相当于省下 1 杯咖啡/奶茶"), (0.01, "相当于省下明天早餐钱"),
    ) if saved >= minimum), "")
    calories = max(0, total_calories)
    return TakeoutComparison(
        self_cook_cost=self_cook_cost, estimated_takeout_cost=takeout, saved_vs_takeout=saved,
        saved_pct=round(saved * 100 / takeout) if takeout else 0, fun_equivalent=equivalent,
        self_cook_calories=calories, estimated_takeout_calories=round(calories * 1.32),
    )


def _budget_box_tables(
    candidates: list[_Candidate], ctx: _RecommendationContext, budget: float, grocery_req: GroceryListRequest, by_id: dict[str, Recipe],
    affiliate_adapter: AffiliatePriceAdapter | None,
) -> list[tuple[_Candidate, ...]]:
    stock = {item.id: item.amount for item in ctx.fridge}
    costs: dict[str, float] = {}
    groups: dict[str, list[_Candidate]] = defaultdict(list)
    for candidate in candidates:
        _, _, _, dish_cost, _, value = _candidate_gain_fast(candidate, ctx, stock, None, evaluate_value=True)
        costs[candidate.dish.recipe_id] = value.cheapest_dish_cost if value is not None and value.cheapest_dish_cost is not None else dish_cost
        groups[_dish_group(candidate.dish.category)].append(candidate)

    def estimate(table: tuple[_Candidate, ...]) -> float:
        return sum(costs[c.dish.recipe_id] for c in table)

    meat, veg, soup = (sorted(groups[name], key=lambda c: (costs[c.dish.recipe_id], -c.dish.taste_score))[:12] for name in ("meat", "veg", "soup"))
    triples = [(m, v, s) for m in meat for v in veg for s in soup]
    sides = [*veg, *soup]
    balanced = [(main, side) for main in meat for side in sides]
    fallback = [*combinations(meat, 2), *combinations(sides, 2)]
    quoted: list[tuple[float, tuple[_Candidate, ...]]] = []
    for pool in (triples, balanced, fallback):
        affordable = []
        # Standalone pack quotes narrow the search. Price shared packs and delivery on each finalist's full basket.
        for table in sorted(pool, key=estimate)[:48]:
            request = grocery_req.model_copy(update={"recipe_ids": [c.dish.recipe_id for c in table]})
            grocery = _merge_grocery(request, by_id, ctx.fridge, ctx.pantry, ctx.prices, None, affiliate_adapter)
            assert grocery.takeout_comparison is not None
            payable = grocery.takeout_comparison.self_cook_cost
            quoted.append((payable, table))
            if payable <= budget:
                affordable.append((payable, table))
                if len(affordable) == 8:
                    break
        if affordable:
            return [table for _, table in sorted(affordable, key=lambda quote: quote[0])]
    return [table for _, table in sorted(quoted, key=lambda quote: quote[0])[:8]]


def _themed_box_tables(candidates: list[_Candidate], ctx: _RecommendationContext, theme: BlindBoxTheme) -> list[tuple[_Candidate, ...]]:
    stock = {item.id: item.amount for item in ctx.fridge}

    def fridge_rank(table: tuple[_Candidate, ...]) -> tuple[bool, float]:
        remaining = stock
        rank = 0.0
        has_stock = False
        for candidate in table:
            _, score, remaining, _, coverage, _ = _candidate_gain_fast(candidate, ctx, remaining, None)
            has_stock |= coverage > 0
            rank += score - candidate.static_score
        return not has_stock, -rank

    def rank(table: tuple[_Candidate, ...]) -> tuple[float, ...]:
        if theme == "fridge_clear":
            return fridge_rank(table)
        if theme == "quick_15m":
            minutes = round(sum(c.dish.total_time_minutes for c in table), 1)
            return minutes > 15, minutes, sum(len(c.dish.steps) for c in table)
        if theme == "high_protein":
            return (
                -sum(bool(c.proteins) for c in table), -sum("高蛋白" in c.dish.flavor_tags for c in table),
                -len(frozenset().union(*(c.proteins for c in table))),
                sum(c.dish.total_calories for c in table),
            )
        return (-sum(next(r.score for r in _social_ratings(c.dish) if r.source == "xiaohongshu") for c in table),)

    shortlist = sorted(candidates, key=lambda candidate: rank((candidate,)))[:12]
    pairs = sorted(((rank(pair), pair) for pair in combinations(shortlist, 2)), key=lambda entry: entry[0])
    if theme in {"quick_15m", "fridge_clear"}:
        best_tier = pairs[0][0][0]
        pairs = [entry for entry in pairs if entry[0][0] == best_tier]
    return [pair for _, pair in pairs[:8]]


def draw_blind_box(
    req: BlindBoxRequest, store: Store, openid: str = "default", affiliate_adapter: AffiliatePriceAdapter | None = None,
) -> BlindBoxResponse:
    meal_context = req.model_dump(include={"city", "poi_name", "district", "lat", "lng", "menu_id", "servings"})
    grocery_req = GroceryListRequest(
        recipe_ids=[], disabled_platforms=req.disabled_platforms, preferred_platforms=req.preferred_platforms,
        member_platforms=req.member_platforms, platform_coupons=req.platform_coupons, **meal_context,
    )
    seed_key, seed = _seed_catalog()
    with store.read_cache_snapshot() as versions:
        recipes = _catalog_from_snapshot(store, seed_key, seed, versions, store.recipe_catalog_scope())
        prices = _shopping_prices(grocery_req, store, openid, respect_disabled_platforms=True)
        ctx = _recommendation_context(MealPlanRequest(**meal_context), store, openid, recipes, [], shopping_prices=prices)
    by_id = {recipe.id: recipe for recipe in recipes}
    candidates = [_prepare_candidate(recipe, req.servings, ctx) for recipe in sorted(recipes, key=lambda r: r.id) if not _is_excluded(recipe, ctx.excluded)]

    if len(candidates) < 2:
        tables = [tuple(candidates)]
    elif req.theme == "budget_challenge":
        tables = _budget_box_tables(candidates, ctx, req.budget, grocery_req, by_id, affiliate_adapter)
    else:
        tables = _themed_box_tables(candidates, ctx, req.theme)
    index = req.seed % len(tables) if req.seed is not None else randrange(len(tables))
    table = tables[index]
    stock = {item.id: item.amount for item in ctx.fridge}
    dishes = []
    for candidate in table:
        _, _, stock, dish = _candidate_gain(candidate, ctx, stock, None, evaluate_value=True)
        dishes.append(dish)

    grocery_req.recipe_ids = [dish.recipe_id for dish in dishes]
    grocery = _merge_grocery(grocery_req, by_id, ctx.fridge, ctx.pantry, ctx.prices, store, affiliate_adapter)
    strategy = grocery.best_buy_strategy
    comparison = grocery.takeout_comparison
    assert comparison is not None
    payable = comparison.self_cook_cost
    within_budget = bool(dishes) and payable <= req.budget
    remaining = round(max(0.0, req.budget - payable), 2)
    if not dishes:
        tagline = "暂时没有符合你忌口设置的菜，调整后再来开盒吧。"
    elif within_budget:
        tagline = f"开盒成功！这一桌吃完，预算还剩 ¥{remaining:.2f}。"
    else:
        tagline = f"这一桌超出预算 ¥{payable - req.budget:.2f}，换个盲盒试试？"
    if _best_instant_payable(grocery) is None:
        tagline = f"暂无即时达结算报价，按食材参考价估算。{tagline}"
    return BlindBoxResponse(
        theme=req.theme, theme_label=_BLIND_BOX_LABELS[req.theme], budget=req.budget, servings=req.servings,
        within_budget=within_budget, budget_remaining=remaining if dishes else 0.0, fun_tagline=tagline,
        dishes=[_detach_dish(d) for d in dishes],
        cheapest_platform_id=strategy.best_single_platform_id, cheapest_platform_name=strategy.best_single_platform_name,
        cheapest_payable_total=strategy.best_single_payable_total, savings_vs_highest_platform=strategy.savings_vs_highest,
        takeout_comparison=comparison,
    )


def build_recipe_detail(
    recipe_id: str, servings: int, city: str | None, menu_id: str | None, openid: str, store: Store,
) -> RecipeDetailResponse | None:
    req = GroceryListRequest(recipe_ids=[recipe_id], servings=servings, city=city, menu_id=menu_id, pantry_ingredients=[])
    seed_key, seed = _seed_catalog()
    with store.read_cache_snapshot() as versions:
        # The fridge lookup validates menu membership before the recipe lookup.
        fridge, pantry = _grocery_stock(req, store, openid)
        recipes = _catalog_from_snapshot(store, seed_key, seed, versions, (openid, menu_id))
        recipe = next((recipe for recipe in recipes if recipe.id == recipe_id), None)
        if recipe is None:
            return None
        prices = _shopping_prices(req, store, openid)

    dish = scale_recipe(recipe, servings, prices.city_factor, price_overrides=prices.overrides)
    remaining_stock = {item.id: item.amount for item in fridge}
    stocked = [_take_fridge_stock(ingredient, fridge, remaining_stock, pantry)[0] for ingredient in dish.ingredients]
    for ingredient, amount in zip(dish.ingredients, stocked):
        ingredient.in_fridge = amount > 0
    matched_names = list(dict.fromkeys(ingredient.name for ingredient in dish.ingredients if ingredient.in_fridge))
    dish.fridge_coverage_ratio = _core_coverage(dish.ingredients, stocked)[0]
    value, _ = _dish_value(dish, stocked, prices, include_next_day=True)
    ratings = [
        RecipeDetailPlatformRating(platform=rating.source_name, score=rating.score, badge=rating.highlight_tag, reason=rating.heat_label)
        for rating in value.social_ratings
        if rating.source in {"xiaohongshu", "dianping", "xiachufang"}
    ]
    difficulty_label = ("极简", "快手", "家常", "进阶", "功夫菜")[dish.cook_complexity - 1]
    return RecipeDetailResponse(
        recipe_id=recipe.id, name=recipe.name, cuisine=recipe.cuisine, category=recipe.category,
        catalog_category=dish.catalog_category, servings=dish.servings, base_servings=recipe.base_servings,
        total_minutes=round(dish.total_time_minutes), taste_score=recipe.taste_score, difficulty_label=difficulty_label,
        lunchbox_friendly=recipe.lunchbox_friendly, calories_per_serving=recipe.calories_per_base_serving,
        estimated_protein_grams=dish.estimated_protein_grams, flavor_tags=dish.flavor_tags, dietary_tags=dish.dietary_tags,
        tips=dish.tips or "", source_label=dish.source_label, source_type=recipe.source_type, wok_warning=dish.wok_warning,
        scaled_ingredients=dish.ingredients, fridge_matched_names=matched_names, steps=[step.model_copy() for step in dish.steps],
        platform_ratings=ratings, cheapest_platform_name=value.cheapest_platform_name, estimated_dish_cost=value.cheapest_dish_cost or 0.0,
        fridge_coverage_ratio=dish.fridge_coverage_ratio, seasonal_tag=value.seasonal_tag,
    )


def best_value_dishes(
    req: GroceryListRequest, budget_max: float | None, source_filter: RecommendationSource | None, limit: int,
    store: Store, openid: str, affiliate_adapter: AffiliatePriceAdapter | None = None,
    dietary_goal: DietaryGoal = "all", *, seasonal_only: bool = False, month: int | None = None,
) -> BestValueDishesResponse:
    month = datetime.now(_CHINA_TIME).month if month is None else month
    seed_key, seed = _seed_catalog()
    key = cached = None
    with store.read_cache_snapshot() as versions:
        # Resolve again on a hit because the underlying weather cache can expire independently of writes.
        location = _offline_location(store, req.city, req.lat, req.lng, poi_name=req.poi_name, district=req.district)
        if versions is not None and affiliate_adapter is None:
            key = (
                store.db_path, store.cache_identity, seed_key, versions, openid, date.today(), month,
                req.model_dump_json(), "pantry_ingredients" in req.model_fields_set,
                budget_max, source_filter, limit, dietary_goal, seasonal_only, location.model_dump_json() if location else None,
            )
            cached = _best_value_cache.get(key)
        if cached is None:
            fridge, pantry = _grocery_stock(req, store, openid)
            prices = _shopping_prices_at_location(req, store, openid, location)
            excluded = store.get_preferences(openid).excluded_ingredients
            recipes = _catalog_from_snapshot(store, seed_key, seed, versions, (openid, req.menu_id))
    if cached is not None:
        return cached.model_copy(deep=True)

    season = _season_for_month(month)
    grouped_fridge: dict[str, list[FridgeItem]] = defaultdict(list)
    for item in fridge:
        grouped_fridge[_stock_key(item.name)].append(item)
    fridge_by_key = {k: tuple(v) for k, v in grouped_fridge.items()}
    base_stock = {item.id: item.amount for item in fridge}
    items: list[BestValueDishItem] = []
    for recipe in recipes:
        if _is_excluded(recipe, excluded):
            continue
        dish = _scale_recipe_lite(recipe, req.servings, prices.city_factor, price_overrides=prices.overrides)
        if not _matches_dietary_goal(dish, dietary_goal):  # type: ignore[arg-type]
            continue
        stock = base_stock.copy() if fridge_by_key else base_stock
        stocked = [
            0.0 if ing.is_pantry_staple else _take_fridge_stock(ing, fridge, stock, pantry, fridge_by_key=fridge_by_key)[0]  # type: ignore[arg-type]
            for ing in dish.ingredients
        ]
        dish.fridge_coverage_ratio = _core_coverage(dish.ingredients, stocked)[0]  # type: ignore[arg-type]
        value, savings = _dish_value(dish, stocked, prices, affiliate_adapter, season=season)  # type: ignore[arg-type]
        if seasonal_only and not value.seasonal_tag:
            continue
        if source_filter and not any(
            rating.source == source_filter and (rating.source not in {"xiaohongshu", "dianping", "xiachufang"} or rating.score >= 85)
            for rating in value.social_ratings
        ):
            continue
        payable = value.cheapest_dish_cost
        if payable is None or (payable <= 0 and dish.fridge_coverage_ratio <= 0) or (budget_max is not None and payable > budget_max):
            continue
        items.append(BestValueDishItem(
            **dict(value), recipe_id=recipe.id, name=recipe.name, cuisine=recipe.cuisine, category=recipe.category,
            taste_score=recipe.taste_score, source_label=dish.source_label, source_url=dish.source_url,
            fridge_coverage_ratio=dish.fridge_coverage_ratio, estimated_checkout_payable_total=payable, savings_vs_highest=savings,
        ))
    items.sort(key=lambda item: (
        -item.protein_per_rmb if dietary_goal == "high_protein" else 0.0,
        -item.value_score, item.estimated_checkout_payable_total, item.recipe_id,
    ))
    response = BestValueDishesResponse(
        city_name=prices.location.city_name if prices.location else "标准城市生活圈",
        servings=req.servings, source_filter=source_filter, items=items[:limit], dietary_goal=dietary_goal,
    )
    # A live affiliate adapter has no revision signal and is deliberately evaluated on every call.
    if key is not None and len(response.items) <= 128:
        _best_value_cache.put(key, response)
        return response.model_copy(deep=True)
    return response


def find_budget_swaps(
    recipe_id: str, req: GroceryListRequest, store: Store, openid: str, *, exclude_recipe_ids: set[str] | None = None,
    limit: int = 3, affiliate_adapter: AffiliatePriceAdapter | None = None,
) -> BudgetSwapResponse | None:
    seed_key, seed = _seed_catalog()
    excluded_ids = frozenset(exclude_recipe_ids or ()) | {recipe_id}
    key = None
    with store.read_cache_snapshot() as versions:
        # Validate menu membership before looking up recipes or returning a fallback.
        fridge, pantry = _grocery_stock(req, store, openid)
        location = _offline_location(store, req.city, req.lat, req.lng, poi_name=req.poi_name, district=req.district)
        if versions is not None and affiliate_adapter is None:
            key = (
                store.db_path, store.cache_identity, seed_key, versions, openid, date.today(), recipe_id, excluded_ids, limit,
                req.model_dump_json(), "pantry_ingredients" in req.model_fields_set, location.model_dump_json() if location else None,
            )
            cached = _budget_swap_cache.get(key)
            if cached is not None:
                return cached.model_copy(deep=True)
        recipes = _catalog_from_snapshot(store, seed_key, seed, versions, (openid, req.menu_id))
        original = next((recipe for recipe in recipes if recipe.id == recipe_id), None)
        if original is None:
            return None
        prices = _shopping_prices_at_location(req, store, openid, location)
        excluded_ingredients = store.get_preferences(openid).excluded_ingredients

    season = _season_for_month()
    available_stock = {item.id: item.amount for item in fridge}
    grouped_fridge: dict[str, list[FridgeItem]] = defaultdict(list)
    for item in fridge:
        grouped_fridge[_stock_key(item.name)].append(item)
    fridge_by_key = {k: tuple(v) for k, v in grouped_fridge.items()}

    def quote(recipe: Recipe) -> tuple[_LiteDish, DishValueDetails, bool]:
        dish = _scale_recipe_lite(recipe, req.servings, prices.city_factor, price_overrides=prices.overrides)
        stock = available_stock.copy() if fridge_by_key else available_stock
        stocked = [
            0.0 if ing.is_pantry_staple else _take_fridge_stock(ing, fridge, stock, pantry, fridge_by_key=fridge_by_key)[0]  # type: ignore[arg-type]
            for ing in dish.ingredients
        ]
        dish.fridge_coverage_ratio = _core_coverage(dish.ingredients, stocked)[0]  # type: ignore[arg-type]
        value, _ = _dish_value(dish, stocked, prices, affiliate_adapter, season=season, include_next_day=True)  # type: ignore[arg-type]
        shopping_amounts = [
            (ing.scaled_amount, amount) for ing, amount in zip(dish.ingredients, stocked) if not ing.is_pantry_staple and ing.scaled_amount > 0
        ]
        fridge_covers_dish = bool(shopping_amounts) and all(round(needed - amount, 9) <= 0 for needed, amount in shopping_amounts)
        return dish, value, fridge_covers_dish

    original_dish, original_value, _ = quote(original)
    original_cost = original_value.cheapest_dish_cost or 0.0
    response = BudgetSwapResponse(
        original_recipe_id=original.id, original_name=original.name, original_cost=original_cost,
        original_minutes=round(original_dish.total_time_minutes), city=prices.location.city_name if prices.location else "标准城市生活圈",
        servings=req.servings, fallback_note="暂未找到更省钱的同类平替，保留这道菜也不错。",
    )
    if original_cost <= 0.50 or not original.steps:
        return response

    styles = ("蒸", "煎", "烤", "焖", "炖", "煮", "炒", "拌", "炸", "烩", "卤", "烧", "白灼")
    original_tags = set(original.flavor_tags)
    original_style_text = " ".join([original.name, *original.flavor_tags])
    original_styles = [style for style in styles if style in original_style_text]
    similarity_tiers: list[list[tuple[Recipe, str, int]]] = [[], [], []]
    for recipe in recipes:
        if recipe.id in excluded_ids or not recipe.steps or _is_excluded(recipe, excluded_ingredients):
            continue
        tag_overlap = len(original_tags.intersection(recipe.flavor_tags))
        style_text = " ".join([recipe.name, *recipe.flavor_tags])
        same_style = any(style in style_text for style in original_styles)
        same_cuisine = bool(original.cuisine) and recipe.cuisine == original.cuisine
        similarity_bonus = 5 * same_cuisine + 4 * same_style + min(tag_overlap, 4)
        if recipe.catalog_category == original.catalog_category:
            similarity_tiers[0].append((recipe, f"同属{original.catalog_category}", similarity_bonus))
        elif same_cuisine:
            similarity_tiers[1].append((recipe, f"同为{original.cuisine}", similarity_bonus))
        elif same_style or tag_overlap:
            similarity_tiers[2].append((recipe, "做法相近" if same_style else "风味相近", similarity_bonus))

    for tier in similarity_tiers:
        ranked: list[tuple[float, BudgetSwapOption]] = []
        for recipe, similarity_note, similarity_bonus in tier:
            dish, value, fridge_covers_dish = quote(recipe)
            cost = value.cheapest_dish_cost
            if cost is None or (cost <= 0 and not fridge_covers_dish):
                continue
            savings = round(original_cost - cost, 2)
            if savings < 0.50:
                continue
            savings_percent = round(100 * savings / original_cost)
            total_minutes = round(dish.total_time_minutes)
            minutes_delta = total_minutes - response.original_minutes
            ratings = value.social_ratings[:3]
            social_rating = round(sum(rating.score for rating in ratings) / len(ratings), 1)
            social_badge = f"{max(ratings, key=lambda rating: rating.score).source_name}推荐度预估"
            score = (
                similarity_bonus + 0.35 * savings_percent + 0.8 * min(savings, 25) + 0.25 * value.value_score
                + 0.12 * social_rating + 0.4 * min(max(-minutes_delta, 0), 20)
            )
            source = "冰箱食材已备齐" if cost == 0 else "同城平台"
            reason = f"{similarity_note} · {source}预计省 ¥{savings:.2f}"
            if minutes_delta < 0:
                reason += f"，还快 {-minutes_delta} 分钟"
            ranked.append((score, BudgetSwapOption(
                recipe_id=recipe.id, name=recipe.name, cuisine=recipe.cuisine, catalog_category=recipe.catalog_category,
                total_minutes=total_minutes, minutes_delta=minutes_delta, estimated_cost=cost, estimated_savings=savings,
                savings_percent=savings_percent, cheapest_platform_id=value.cheapest_platform_id, cheapest_platform_name=value.cheapest_platform_name,
                value_score=value.value_score, social_rating=social_rating, social_badge=social_badge, swap_reason=reason, dietary_tags=value.dietary_tags,
            )))
        ranked.sort(key=lambda item: (-item[0], item[1].recipe_id))
        response.swaps.extend(option for _, option in ranked[:limit - len(response.swaps)])
        if len(response.swaps) == limit:
            break
    if response.swaps:
        response.fallback_note = ""
    if key is not None:
        _budget_swap_cache.put(key, response)
        return response.model_copy(deep=True)
    return response


def get_seasonal_highlights(
    month: int | None, servings: int, city: str | None, district: str | None, poi_name: str | None, lat: float | None, lng: float | None,
    limit: int, store: Store, openid: str, *, affiliate_adapter: AffiliatePriceAdapter | None = None, menu_id: str | None = None,
) -> SeasonalHighlightsResponse:
    month = datetime.now(_CHINA_TIME).month if month is None else month
    season = _season_for_month(month)
    req = GroceryListRequest(recipe_ids=[], servings=servings, menu_id=menu_id, city=city, district=district, poi_name=poi_name, lat=lat, lng=lng)
    recommended = best_value_dishes(req, None, None, limit, store, openid, affiliate_adapter, seasonal_only=True, month=month)
    return SeasonalHighlightsResponse(
        month=month, season_name=season.name, season_icon=season.icon, tagline=season.tagline,
        produce_names=list(season.produce_names), recommended_dishes=recommended.items,
    )


def _positive_price(value: float | None) -> TypeGuard[float]:
    return value is not None and math.isfinite(value) and value > 0


def _radar_item(
    name: str, platform_id: PricePlatformId, pricing: IngredientPricing, points: list[float], tip: str,
) -> PriceRadarItem:
    calibrated = pricing.calibration
    if calibrated is None:
        signal, badge = "seasonal_value", "🌿 当季低价风向"
    elif calibrated.is_historical_low:
        signal, badge = "calibrated_low", "🔥 实测历史低价"
    else:
        signal, badge = "calibrated_drop", "📉 实测降价"
    high, current = points[0], pricing.pack_price
    drop = round(max(0.0, high - current), 2)
    unit_price = _pack_unit_price(pricing)
    return PriceRadarItem(
        ingredient_name=name, signal_type=signal, signal_badge=badge, current_pack_price=current,
        pack_label=pricing.pack_spec.label, unit_price_label=f"约 ¥{unit_price[0]:.2f}/{unit_price[1]}" if unit_price else "",
        reference_high_price=high, drop_amount=drop, drop_percent=round(drop / high * 100),
        cheapest_platform_id=platform_id if platform_id != "general" else None,
        cheapest_platform_name=SHOPPING_PLATFORMS[platform_id].name if platform_id != "general" else "",
        is_calibrated=calibrated is not None, trend_points=points, tip=tip,
    )


def _calibrated_radar_item(obs: PriceObservation) -> PriceRadarItem | None:
    if not (_positive_price(obs.pack_price) and _positive_price(obs.pack_size) and _positive_price(obs.unit_price)):
        return None
    delta = obs.price_delta
    if not obs.is_historical_low and not (delta is not None and math.isfinite(delta) and delta < 0):
        return None
    current = obs.pack_price
    previous = obs.prev_pack_price if _positive_price(obs.prev_pack_price) else current
    minimum = obs.min_pack_price if _positive_price(obs.min_pack_price) else current
    maximum = obs.max_pack_price if _positive_price(obs.max_pack_price) else current
    high = max(current, previous, minimum, maximum)
    early = minimum if minimum < current else high / 2 + previous / 2
    points = [high, early, previous, previous / 2 + current / 2, current]
    pricing = IngredientPricing(obs.unit_price, PackSpec(obs.pack_size, obs.pack_unit), current, 1, current, "user_calibrated", obs)
    return _radar_item(obs.ingredient_name, obs.platform_id, pricing, points, "个人校准单价按当前包装折算，差价对比个人最高记录。走势为校准价格锚点示意。")


_CITY_INDEX_CATEGORIES = (
    ("produce", "🥦 蔬菜果蔬", ("tomato", "potato", "bok_choy")),
    ("meat_egg", "🥩 肉禽蛋奶", ("pork_belly", "chicken_breast", "egg")),
    ("seafood", "🦐 水产海鲜", ("grass_carp", "basa_fillet", "shrimp_meat")),
    ("tofu_mushroom", "🧈 豆菌菇类", ("soft_tofu", "shiitake", "enoki_mushroom")),
)
_CITY_INDEX_SAMPLE_IDS = frozenset(ingredient_id for _, _, items in _CITY_INDEX_CATEGORIES for ingredient_id in items)
_CITY_INDEX_WEATHER_FACTOR = 1.03

_PICKUP_CITIES = frozenset(profile.name for profile in CHINA_CITIES.values()).union(*INSTANT_PLATFORM_CITIES.values())
def estimate_platform_service(platform_id: ShoppingPlatformId, location: LocationContextResponse | None) -> tuple[bool, str, int]:
    city = location.city_name.strip().removesuffix("市") if location else STANDARD_CITY_NAME
    pickup = SHOPPING_PLATFORMS[platform_id].fulfillment_mode == "next_day_pickup"
    if location is None:
        covered = platform_id in STANDARD_CITY_PLATFORMS
    else:
        covered = city in (_PICKUP_CITIES if pickup else INSTANT_PLATFORM_CITIES[platform_id])
    if not covered:
        return False, f"{city}暂无覆盖估算，配送范围以平台地址校验为准。", 0
    if pickup:
        return True, f"{city}支持次日自提，具体自提点以平台为准。", 24 * 60
    minutes = _DELIVERY_MINUTES[platform_id]
    if location and any(word in f"{location.weather_label} {location.delivery_weather_note}" for word in ("雨", "雪", "冰雹")):
        minutes += 15
    return True, f"{city}城市级覆盖估算，具体地址以平台为准。", minutes


_CITY_INDEX_STRENGTHS = {
    "xiaoxiang": "家常蔬菜和蛋品", "dingdong": "鲜活水产与豆菌菇", "hema": "海鲜品类丰富",
    "pupu": "蔬菜与豆菌菇", "qixian": "肉禽与水产", "duoduo": "耐放蔬菜与豆制品可次日自提",
}


def _city_index_platforms(location: LocationContextResponse) -> dict[ShoppingPlatformId, CityPlatformSummary]:
    platforms = {}
    for pid, platform in SHOPPING_PLATFORMS.items():
        covered, _, minutes = estimate_platform_service(pid, location)
        eta = platform.delivery_eta_label or f"约{minutes}分钟送达"
        platforms[pid] = CityPlatformSummary(
            platform_id=pid, platform_name=platform.name, fulfillment_mode=platform.fulfillment_mode, is_covered_in_city=covered,
            free_shipping_threshold=platform.threshold, delivery_fee=platform.fee,
            delivery_eta_label=eta if covered else "暂无覆盖记录", strength_tag=_CITY_INDEX_STRENGTHS[pid],
        )
    return platforms


def _city_index_category_winners(
    seed: tuple[Recipe, ...], prices: _ShoppingPrices, instant: list[ShoppingPlatformId], pickup_covered: bool,
) -> list[CategoryPlatformWinner]:
    samples: dict[str, IngredientItem] = {}
    for recipe in seed:
        for item in recipe.ingredients:
            if item.ingredient_id in _CITY_INDEX_SAMPLE_IDS and _positive_price(item.ref_price_per_unit):
                samples.setdefault(item.ingredient_id, item)
        if len(samples) == len(_CITY_INDEX_SAMPLE_IDS):
            break

    winners = []
    quoted_platforms: list[ShoppingPlatformId] = [*instant, "duoduo"] if pickup_covered else instant
    for category_id, label, sample_ids in _CITY_INDEX_CATEGORIES:
        basket = []
        for ingredient_id in sample_ids:
            item = samples.get(ingredient_id)
            if item is not None:
                name = _stock_key(item.name, item.ingredient_id)
                if _stock_measure(name, item.unit)[0] == "g":
                    benchmark = _market_benchmark(item, prices.snapshots)
                    basket.append((item, name, benchmark.price_multiplier if benchmark else 1.0))
        if not basket:
            continue

        averages = {}
        for pid in quoted_platforms:
            unit_prices = []
            for item, name, market_factor in basket:
                quote = prices.pack(item, 1, pid, market_factor)
                _, grams_per_unit = _stock_measure(name, quote.pack_spec.unit)
                unit_prices.append(quote.pack_price * 500 / (quote.pack_spec.size * grams_per_unit))
            averages[pid] = mean(unit_prices)

        best = min(instant, key=averages.__getitem__)
        best_price = averages[best]
        pickup_price = averages.get("duoduo", best_price)
        savings = round(max(0.0, 1 - pickup_price / best_price) * 100) if best_price > 0 else 0
        tip = f"同样的食材按斤比价，次日自提预估可省 {savings}%。" if savings else "选购时把运费也算进这一单的总价。"
        winners.append(CategoryPlatformWinner(
            category_id=category_id, category_label=label, best_instant_platform_id=best, best_instant_platform_name=SHOPPING_PLATFORMS[best].name,
            sample_items=[name for _, name, _ in basket], avg_unit_price_per_500g=round(best_price, 2), next_day_savings_percent=savings, tip=tip,
        ))
    return winners


def build_city_price_index(
    city: str | None, district: str | None, poi_name: str | None, lat: float | None, lng: float | None, openid: str, store: Store,
) -> CityPriceIndexResponse:
    location = _offline_location(store, (city or "").strip(), lat, lng, poi_name=(poi_name or "").strip(), district=(district or "").strip())
    location = location or resolve_location_context(live_network=False)
    weather_factor = _CITY_INDEX_WEATHER_FACTOR if location.lat is not None and location.is_rainy_or_cold else 1.0
    factor = round(location.effective_price_factor * weather_factor, 3)
    index = round(factor * 100)
    if index > 100:
        label = f"高于全国基准 +{index - 100}%"
    elif index < 100:
        label = f"平价友好 {index - 100}%"
    else:
        label = "接近全国基准"

    seed_key, seed = _seed_catalog()
    key = None
    with store.read_cache_snapshot() as versions:
        if versions is not None:
            key = (store.cache_identity, versions.price_version, seed_key, openid, location.model_dump_json())
            cached = _city_price_index_cache.get(key)
            if cached is not None:
                return cached.model_copy(deep=True)
        overrides = store.get_price_override_map(openid)
        snapshots = [snapshot for snapshot in store.list_market_snapshots() if _positive_price(snapshot.price_multiplier)]

    platforms = _city_index_platforms(location)
    instant = [pid for pid, platform in platforms.items() if platform.is_covered_in_city and platform.fulfillment_mode == "instant"]
    prices = _ShoppingPrices(factor, location, overrides, snapshots)
    winners = _city_index_category_winners(seed, prices, instant, platforms["duoduo"].is_covered_in_city) if instant else []
    strategy = "先确认所在城市的配送范围，再比较含运费的到手价。"
    if winners:
        names = "、".join(dict.fromkeys(winner.best_instant_platform_name for winner in winners))
        strategy = f"今晚急用先比{names}的含运费总价"
        pickup = max(winners, key=lambda winner: winner.next_day_savings_percent)
        if pickup.next_day_savings_percent:
            strategy += f"，{pickup.category_label.split(' ', 1)[1]}不急就看看多多买菜次日自提"
        strategy += "。"

    response = CityPriceIndexResponse(
        city=location.city_name, district=location.district_name, poi_name=location.poi_name, price_index=index, index_label=label,
        combined_factor=factor, covered_instant_count=len(instant), platforms=list(platforms.values()), category_winners=winners, mix_match_strategy=strategy,
    )
    if key is not None:
        _city_price_index_cache.put(key, response)
        return response.model_copy(deep=True)
    return response


def build_price_radar(city: str | None, openid: str, store: Store, month: int | None = None, limit: int = 8) -> PriceRadarResponse:
    city = (city or "").strip()
    month = datetime.now(_CHINA_TIME).month if month is None else month
    seed_key, seed = _seed_catalog()
    key = None
    with store.read_cache_snapshot() as versions:
        if versions is not None:
            key = (
                store.db_path, store.cache_identity, seed_key, versions.recipe_version, versions.price_version, versions.preferences_version,
                openid, city, month, limit,
            )
            cached = _price_radar_cache.get(key)
            if cached is not None:
                return cached.model_copy(deep=True)
        observations = store.list_price_observations(openid)
        recipes = _catalog_from_snapshot(store, seed_key, seed, versions, (openid, None))
        snapshots = [snapshot for snapshot in store.list_market_snapshots() if _positive_price(snapshot.price_multiplier)]
        excluded = store.get_preferences(openid).excluded_ingredients

    calibrated = []
    for obs in observations:
        item = _calibrated_radar_item(obs)
        if item is not None:
            calibrated.append((_stock_key(obs.ingredient_name, obs.ingredient_id), item))
    calibrated.sort(key=lambda entry: (entry[1].signal_type != "calibrated_low", -entry[1].drop_percent, -entry[1].drop_amount))
    items: dict[str, PriceRadarItem] = {}
    for canonical, item in calibrated:
        if len(items) >= limit:
            break
        items.setdefault(canonical, item)
    calibrated_count = len(items)

    location = resolve_location_context(city=city, live_network=False)
    prices = _ShoppingPrices(location.effective_price_factor, location if city else None, {}, snapshots)
    season = _season_for_month(month)
    seasonal = []
    if len(items) < limit:
        platforms = [
            pid for pid, platform in SHOPPING_PLATFORMS.items()
            if platform.fulfillment_mode == "instant" and estimate_platform_service(pid, prices.location)[0]
        ]
        references: dict[str, IngredientItem] = {}
        for recipe in recipes:
            for ing in recipe.ingredients:
                if ing.is_optional or ing.is_pantry_staple or not _positive_price(ing.ref_price_per_unit):
                    continue
                canonical = _stock_key(ing.name, ing.ingredient_id)
                if canonical not in items and season.includes(canonical):
                    references.setdefault(canonical, ing)

        for canonical, ing in references.items():
            benchmark = prices.benchmark(ing)
            quotes = [(pid, prices.pack(ing, 1, pid, benchmark.price_multiplier if benchmark else 1.0)) for pid in platforms]
            quotes = sorted(((pid, quote) for pid, quote in quotes if _positive_price(quote.pack_price)), key=lambda entry: entry[1].pack_price)
            if not quotes:
                continue
            platform_id, cheapest = quotes[0]
            low, high = cheapest.pack_price, quotes[-1][1].pack_price
            middle = median_low(quote.pack_price for _, quote in quotes)
            points = [high, high / 2 + middle / 2, middle, middle / 2 + low / 2, low]
            name = _SEASONAL_PRODUCE_NAMES.get(canonical, canonical)
            tip = f"{season.name}食材，同城即时达平台同规格预估包装价。差价与走势均为跨平台参考。"
            seasonal.append((canonical, _radar_item(name, platform_id, cheapest, points, tip)))
        seasonal.sort(key=lambda entry: (-entry[1].drop_percent, entry[1].current_pack_price, entry[0]))

    candidates = items.keys() | {canonical for canonical, _ in seasonal}
    recommended: dict[str, list[tuple[float, float, str, str]]] = defaultdict(list)
    for recipe in recipes:
        matches = {_stock_key(ing.name, ing.ingredient_id) for ing in recipe.ingredients} & candidates
        if not matches or _is_excluded(recipe, excluded):
            continue
        if any(not math.isfinite(ing.amount) or not math.isfinite(ing.ref_price_per_unit) for ing in recipe.ingredients):
            continue
        dish = _scale_recipe_lite(recipe, 2, prices.city_factor)
        value, _ = _dish_value(dish, [0.0] * len(dish.ingredients), prices, season=season)  # type: ignore[arg-type]
        if _positive_price(value.cheapest_dish_cost):
            rank = (-value.value_score, value.cheapest_dish_cost, recipe.id, recipe.name)
            for canonical in matches:
                recommended[canonical].append(rank)
    eligible = [(canonical, item) for canonical, item in seasonal if canonical in recommended]
    items.update(eligible[:limit - len(items)])
    for canonical, item in items.items():
        choices = sorted(recommended[canonical])[:2]
        item.recommended_recipe_ids = [choice[2] for choice in choices]
        item.recommended_recipe_names = [choice[3] for choice in choices]

    response = PriceRadarResponse(city=location.city_name, month=month, calibrated_count=calibrated_count, items=list(items.values()))
    if key is not None:
        _price_radar_cache.put(key, response)
        return response.model_copy(deep=True)
    return response


def merge_grocery(
    req: GroceryListRequest, store: Store | None = None, openid: str = "default", affiliate_adapter: AffiliatePriceAdapter | None = None,
    *, recipe_catalog: dict[str, Recipe] | None = None, recipe_days: Sequence[int] | None = None, respect_disabled_platforms: bool = False,
) -> GroceryListResponse:
    if recipe_catalog is None:
        recipes = _recipe_catalog(store)
        recipe_catalog = {r.id: r for r in recipes}
        # Offline callers may supply a catalog provider for non-seed recipe IDs.
        if store is None and any(rid not in recipe_catalog for rid in req.recipe_ids):
            recipe_catalog = {r.id: r for r in get_all_recipes(store)}
    by_id = recipe_catalog
    fridge, pantry = _grocery_stock(req, store, openid)
    prices = _shopping_prices(req, store, openid, respect_disabled_platforms=respect_disabled_platforms)
    grocery = _merge_grocery(req, by_id, fridge, pantry, prices, store, affiliate_adapter, recipe_days=recipe_days)
    if req.ingredient_substitutions and any(item.substituted_from for item in (*grocery.items, *grocery.pantry_staples_folded)):
        baseline_req = req.model_copy(update={"ingredient_substitutions": {}, "include_next_day": False})
        baseline = _merge_grocery(baseline_req, by_id, fridge, pantry, prices, None, affiliate_adapter, recipe_days=recipe_days)
        before, after = _best_instant_payable(baseline), _best_instant_payable(grocery)
        if before is not None and after is not None:
            savings = round(max(0.0, before - after), 2)
            grocery.applied_substitutions_savings = savings
            if savings > 0:
                grocery.clipboard_summary_text += f"\n🔄 食材平替再省 ¥{savings:.2f}"
    grocery.share_battle_report_text = _grocery_share_battle_report(grocery, req.plan_days)
    return grocery


def _best_instant_payable(grocery: GroceryListResponse) -> float | None:
    strategy = grocery.best_buy_strategy
    if grocery.wet_market_benchmark is not None and (strategy.best_single_platform_id is not None or strategy.split_legs):
        best_instant = grocery.wet_market_benchmark.best_instant_payable_total
        return min(best_instant, strategy.split_total_payable) if strategy.split_legs else best_instant
    if grocery.ready_to_cook_items or any(needs_purchase(item) for item in grocery.items):
        return None
    return 0.0


@dataclass(frozen=True)
class _BudgetCheckout:
    payable: float
    pack_count: int
    platform_name: str


def _budget_checkout(grocery: GroceryListResponse) -> _BudgetCheckout:
    strategy = grocery.best_buy_strategy
    assert grocery.takeout_comparison is not None
    payable = grocery.takeout_comparison.self_cook_cost
    split = strategy.recommended_mode == "split_order"
    if strategy.next_day_platform_id and (strategy.next_day_payable_total < payable or (not split and not strategy.best_single_platform_id)):
        payable = strategy.next_day_payable_total
        platform_id = strategy.next_day_platform_id
        name = strategy.next_day_platform_name
    elif split:
        return _BudgetCheckout(payable, sum(leg._pack_count for leg in strategy.split_legs), " + ".join(leg.platform_name for leg in strategy.split_legs))
    else:
        platform_id = strategy.best_single_platform_id
        name = strategy.best_single_platform_name
    packs = sum(item._platform_packs[platform_id][1] if platform_id else item.packs_needed for item in grocery.items if needs_purchase(item))
    return _BudgetCheckout(payable, packs + len(grocery.ready_to_cook_items), name)


def optimize_meal_budget(
    req: MealBudgetOptimizeRequest, openid: str, store: Store | None = None, *, affiliate_adapter: AffiliatePriceAdapter | None = None,
) -> MealBudgetOptimizeResponse:
    """Search a bounded set of compatible swaps against one grocery pricing and inventory snapshot."""
    fields = req.model_dump(exclude_unset=True, exclude={"max_swaps", "target_budget"})
    fields["include_next_day"] = req.include_next_day
    grocery_req = GroceryListRequest(**fields)
    seed_key, recipes = _seed_catalog()
    with store.read_cache_snapshot() if store is not None else nullcontext() as versions:
        fridge, pantry = _grocery_stock(grocery_req, store, openid)
        prices = _shopping_prices(grocery_req, store, openid)
        if store is not None:
            recipes = _catalog_from_snapshot(store, seed_key, recipes, versions, (openid, req.menu_id))
        excluded = store.get_preferences(openid).excluded_ingredients if store else []
    by_id = {recipe.id: recipe for recipe in recipes}
    current_slots = [index for index, rid in enumerate(req.recipe_ids) if rid in by_id]
    current_ids = [req.recipe_ids[index] for index in current_slots]
    if not current_ids:
        raise MenuValidationError("未找到可用于优化的菜谱")
    recipe_days = req.recipe_days
    current_days = [recipe_days[index] for index in current_slots] if recipe_days is not None else None

    def quote(ids: list[str]) -> GroceryListResponse:
        request = grocery_req.model_copy(update={"recipe_ids": ids, "recipe_days": current_days})
        return _merge_grocery(request, by_id, fridge, pantry, prices, None, affiliate_adapter)

    baseline = quote(current_ids)
    current = optimized = _budget_checkout(baseline)
    optimized_ids = current_ids.copy()
    swaps: list[MealBudgetSwapItem] = []
    reused: list[str] = []
    target = req.target_budget
    already_within_budget = target is not None and current.payable <= target
    if current.payable >= 1 and not already_within_budget:
        # The baseline allocations already include the merged packs and fridge deductions.
        slots = sorted(range(len(current_ids)), key=lambda slot: -baseline.dish_cost_breakdowns[slot].checkout_cost)[:req.max_swaps]
        original_set = set(current_ids)
        candidates = [
            recipe for recipe in recipes
            if recipe.id not in original_set and recipe.steps and (not grocery_req.lunchbox_only or recipe.lunchbox_friendly is True)
            and not _is_excluded(recipe, excluded)
        ]
        fridge_by_key: dict[str, list[FridgeItem]] = defaultdict(list)
        for item in fridge:
            fridge_by_key[_stock_key(item.name)].append(item)

        mains: dict[str, dict[tuple[str, str], IngredientItem]] = {}
        for recipe in [*candidates, *(by_id[rid] for rid in current_ids)]:
            mains[recipe.id] = {}
            for ing in recipe.ingredients:
                if not (ing.is_pantry_staple or ing.is_optional):
                    key = _stock_key(ing.name, ing.ingredient_id)
                    mains[recipe.id][key, _stock_measure(key, ing.unit)[0]] = ing

        stocked = {
            rid: {
                key for key, ing in ingredients.items()
                if key[0] in pantry or any(_stock_conversion(item, ing) for item in fridge_by_key.get(key[0], ()))
            }
            for rid, ingredients in mains.items()
        }
        costs = {
            recipe.id: {
                key: ing.amount * _scale_factor(ing.scaling_type, req.servings / recipe.base_servings) * ing.ref_price_per_unit
                for key, ing in mains[recipe.id].items()
            }
            for recipe in candidates
        }
        # Large baskets and offer-aware split orders cost more to quote. Re-rank a smaller shortlist after each accepted swap.
        quote_budget = 18 if req.member_platforms or any(req.platform_coupons.values()) else 28
        limit = min(8, max(2, quote_budget // len(current_ids)))
        while slots:
            best = None
            for slot in slots:
                original = by_id[current_ids[slot]]
                other_keys = set().union(*(mains[rid] for index, rid in enumerate(optimized_ids) if index != slot))
                tags = set(original.flavor_tags)
                ranked = []
                for recipe in candidates:
                    if recipe.id in optimized_ids:
                        continue
                    same_category = recipe.catalog_category == original.catalog_category
                    overlap = len(tags.intersection(recipe.flavor_tags))
                    if not same_category and not (recipe.category == original.category and (recipe.cuisine == original.cuisine or overlap)):
                        continue
                    stock_keys = stocked[recipe.id]
                    shared = mains[recipe.id].keys() & (other_keys | stock_keys)
                    marginal_cost = sum(value * (0.4 if key in shared else 1) for key, value in costs[recipe.id].items())
                    affinity = 2 * same_category + 2 * min(len(shared), 3) + 0.5 * overlap
                    rank = (not same_category and not shared, marginal_cost - affinity - 3 * recipe.taste_score, recipe.id)
                    ranked.append(rank)

                for _, _, rid in sorted(ranked)[:limit]:
                    trial_ids = optimized_ids.copy()
                    trial_ids[slot] = rid
                    checkout = _budget_checkout(quote(trial_ids))
                    if round(optimized.payable - checkout.payable, 2) < 1:
                        continue
                    score = (checkout.payable, checkout.pack_count)
                    if best is None or score < best[0]:
                        best = score, slot, rid, checkout
            if best is None:
                break
            _, slot, rid, checkout = best
            original, replacement = by_id[current_ids[slot]], by_id[rid]
            savings = round(optimized.payable - checkout.payable, 2)
            swaps.append(MealBudgetSwapItem(
                from_recipe_id=original.id, from_name=original.name, to_recipe_id=rid, to_name=replacement.name, to_cuisine=replacement.cuisine,
                to_total_minutes=round(sum(step.duration_minutes for step in replacement.steps)), swap_reason=f"更换这道菜后，整桌预计省 ¥{savings:.2f}。",
            ))
            optimized_ids[slot] = rid
            optimized = checkout
            slots.remove(slot)
            limit = max(2, limit // 2)
            if optimized.payable < 1 or (target is not None and optimized.payable <= target):
                break

        before = Counter(key for rid in current_ids for key in mains[rid])
        after = Counter(key for rid in optimized_ids for key in mains[rid])
        new_reuse: set[str] = set()
        for swap in swaps:
            rid = swap.to_recipe_id
            shared = {key: ing.name for key, ing in mains[rid].items() if after[key] > 1 or key in stocked[rid]}
            swap.shared_ingredients = sorted(set(shared.values()))
            new_reuse.update(name for key, name in shared.items() if after[key] > before[key])
        reused = sorted(new_reuse)

    savings = round(current.payable - optimized.payable, 2)
    already_optimal = not swaps and (current.payable < 1 or not already_within_budget)
    if swaps:
        summary = f"整桌预估结算 ¥{optimized.payable:.2f}，预计省 ¥{savings:.2f}。"
    elif already_optimal:
        summary = f"整桌预估结算 ¥{current.payable:.2f}，本次未找到预计可再省 ¥1.00 的换菜方案。"
    else:
        summary = f"整桌预估结算 ¥{current.payable:.2f}。"
    if target is not None:
        summary += f"已满足目标预算 ¥{target:.2f}。" if optimized.payable <= target else f"距目标预算还差 ¥{optimized.payable - target:.2f}。"
    return MealBudgetOptimizeResponse(
        city=prices.location.city_name if prices.location else "标准城市生活圈", servings=req.servings,
        current_recipe_ids=current_ids, optimized_recipe_ids=optimized_ids, current_payable_total=current.payable, optimized_payable_total=optimized.payable,
        estimated_savings=savings, savings_percent=round(100 * savings / current.payable) if current.payable else 0,
        current_pack_count=current.pack_count, optimized_pack_count=optimized.pack_count, packs_saved=max(0, current.pack_count - optimized.pack_count),
        current_best_platform_name=current.platform_name, optimized_best_platform_name=optimized.platform_name, shared_ingredients_reused=reused,
        swaps=swaps, already_optimal=already_optimal, summary_note=summary,
    )


def _substitution_catalog(recipes: dict[str, Recipe]) -> dict[str, IngredientItem]:
    catalog: dict[str, IngredientItem] = {}
    for recipe in recipes.values():
        for ingredient in recipe.ingredients:
            if ingredient.ref_price_per_unit > 0:
                catalog.setdefault(_stock_key(ingredient.name, ingredient.ingredient_id), ingredient)
    return catalog


def _replace_grocery_ingredient(
    ingredient: ScaledIngredient, source_key: str, target: IngredientItem, city_factor: float,
) -> ScaledIngredient:
    target_key = _stock_key(target.name, target.ingredient_id)
    source_dimension, source_factor = _stock_measure(target_key, ingredient.unit)
    target_dimension, target_factor = _stock_measure(target_key, target.unit)
    if source_key == target_key or source_dimension != target_dimension:
        return ingredient
    ratio = source_factor / target_factor
    scaled_amount = ingredient.scaled_amount * ratio
    return ingredient.model_copy(update={
        "ingredient_id": target.ingredient_id, "name": target.name, "category": target.category, "unit": target.unit,
        "amount": ingredient.amount * ratio, "scaled_amount": scaled_amount, "substitutes": target.substitutes,
        "ref_price_per_unit": target.ref_price_per_unit, "estimated_cost": round(scaled_amount * target.ref_price_per_unit * city_factor, 2),
    })


_GROCERY_AISLES = {
    "新鲜蔬菜": ("produce", "🥦 蔬菜果蔬", 1),
    "肉禽蛋": ("meat_egg", "🥩 肉禽蛋奶", 2),
    "水产海鲜": ("seafood", "🦐 水产海鲜", 3),
    "豆制品与菌菇": ("tofu_mushroom", "🧈 豆菌菇类", 4),
    "厨房常备调料": ("pantry_other", "🧂 粮油调料", 5),
}
_AISLE_CATEGORY_OVERRIDES = {
    "garlic": "新鲜蔬菜", "scallion": "新鲜蔬菜", "ginger": "新鲜蔬菜", "butter": "肉禽蛋",
    "vermicelli": "厨房常备调料", "fried_peanuts": "厨房常备调料", "seaweed": "厨房常备调料",
}


def _grocery_share_battle_report(grocery: GroceryListResponse, plan_days: int) -> str:
    strategy = grocery.best_buy_strategy
    comparison = grocery.takeout_comparison
    dishes = "、".join(dish.dish_name for dish in grocery.dish_cost_breakdowns)
    menu_label = "今日菜单" if plan_days == 1 else f"{plan_days}天菜单"
    location = grocery.location_summary or "标准城市生活圈"
    lines = [
        "【晚饭吃啥 · 家庭买菜比价战报】",
        f"📍 {location} · {grocery.servings}人份",
        f"🍽 {menu_label} · {dishes or '待选菜品'}",
        "",
        f"💰 {len(grocery.platform_quotes)} 大平台比价 · 推荐 {strategy.headline}",
    ]
    if strategy.best_single_platform_id:
        lines.append(f"一站购预估结算 ¥{strategy.best_single_payable_total:.2f} · {strategy.best_single_platform_name}")
    elif grocery.wet_market_benchmark:
        lines.append("一站购 · 暂无可买齐的即时达平台")
    if strategy.split_legs:
        split_names = " + ".join(leg.platform_name for leg in strategy.split_legs)
        lines.append(f"双平台拆单预估结算 ¥{strategy.split_total_payable:.2f} · {split_names}")
    elif grocery.wet_market_benchmark:
        lines.append("双平台拆单 · 暂无报价")
    if strategy.next_day_platform_id:
        lines.append(f"次日自提预估结算 ¥{strategy.next_day_payable_total:.2f} · {strategy.next_day_platform_name}")
    if comparison and dishes:
        savings = [f"比外卖预计省 ¥{comparison.saved_vs_takeout:.2f}"]
        if strategy.highest_single_payable_total > 0:
            saved = max(0.0, strategy.highest_single_payable_total - comparison.self_cook_cost)
            savings.insert(0, f"比最贵平台预计省 ¥{saved:.2f}")
        lines.append(" · ".join(savings))
    available_quotes = [quote for quote in grocery.platform_quotes if quote.is_covered_in_city and not quote.is_disabled]
    for quote in available_quotes:
        if quote.benefit_summary:
            benefit = "会员优惠" if quote.member_benefit_applied else "红包优惠"
            lines.append(f"{quote.platform_name}{benefit} · {quote.benefit_summary.replace('已省', '预计省')}")
        if quote.platform_id == strategy.best_single_platform_id and quote.smart_fillers:
            filler = min(quote.smart_fillers, key=lambda item: item.net_extra_cost)
            effect = f"预计省 ¥{-filler.net_extra_cost:.2f}" if filler.net_extra_cost < 0 else f"预计多付 ¥{filler.net_extra_cost:.2f}"
            lines.append(f"{quote.platform_name}凑单 · 加 {filler.name} {filler.pack_label}，{effect}")
    if grocery.saved_by_fridge_amount > 0:
        lines.append(f"🧊 冰箱抵扣 ¥{grocery.saved_by_fridge_amount:.2f}")
    if market := grocery.wet_market_benchmark:
        extra = f" · 比即时达预计省 ¥{market.saves_vs_best_instant:.2f}" if market.saves_vs_best_instant > 0 else ""
        lines.append(f"🧺 菜市场散称约 ¥{market.loose_weight_total:.2f}{extra}")

    aisle_lines: dict[str, list[str]] = defaultdict(list)
    for item in grocery.items:
        if item.in_fridge or item.total_amount <= 0:
            continue
        pack_label, packs_needed = item._platform_packs.get(item.cheapest_platform_id, (item.pack_label, item.packs_needed))
        parts = [f"□ {item.name} {item.total_amount:g}{item.unit}"]
        if packs_needed:
            parts.append(f"建议 {pack_label} ×{packs_needed}")
        if item.cheapest_platform_name:
            parts.append(f"即时达整包最低 {item.cheapest_platform_name} ¥{item.cheapest_pack_price:.2f}")
        if item.unit_price_label:
            unit_price = f"最低折算 {item.unit_price_label}"
            if item.platform_unit_prices_per_500g.get(item.cheapest_platform_id) != item.unit_price_per_500g:
                unit_quote = next((
                    quote for quote in available_quotes if item.platform_unit_prices_per_500g.get(quote.platform_id) == item.unit_price_per_500g
                ), None)
                if unit_quote:
                    unit_price += f"（{unit_quote.platform_name}）"
            parts.append(unit_price)
        aisle_lines[item.aisle_id].append(" · ".join(parts))

    lines.extend(("", "🛒 货架分区接龙 · 认领请在食材后填名字"))
    for aisle_id, label, _ in _GROCERY_AISLES.values():
        lines.extend(("", label))
        lines.extend(aisle_lines.get(aisle_id) or ["常备调料请核对库存" if aisle_id == "pantry_other" else "本区无需采购"])
    if grocery.ready_to_cook_items:
        lines.extend(("", "净菜 / 预制食材"))
        lines.extend(f"□ {item.sku_keyword} · 参考价 ¥{item.estimated_price:.2f}" for item in grocery.ready_to_cook_items)
    lines.extend(("", "温馨提示 · 金额为参考价与包装估算，以各买菜小程序实时结算页为准。"))
    return "\n".join(lines)


def _pack_unit_price(pricing: IngredientPricing) -> tuple[float, str] | None:
    pack = pricing.pack_spec
    if pack.size <= 0 or pricing.pack_price <= 0:
        return None
    base, factor = _unit_info(pack.unit)
    if base in {"g", "ml"}:
        price = (pricing.pack_price / pack.size) * (500 / factor)
        label = "斤" if base == "g" else "500ml"
    else:
        price = pricing.pack_price / pack.size
        label = pack.unit.strip()
    return (round(price, 2), label) if math.isfinite(price) else None


_FREQUENT_GROCERY_DEFAULTS = ("鸡蛋", "番茄", "五花肉", "嫩豆腐", "土豆", "生菜", "鸡胸肉", "大白菜", "胡萝卜", "青尖椒", "包菜", "黄瓜")
_RESTOCK_BADGES = {"restock_now": "🔁 建议补货", "running_low": "⏳ 余量少或临期", "stocked": "✅ 库存充足"}
_RESTOCK_ORDER = {priority: index for index, priority in enumerate(_RESTOCK_BADGES)}


def _frequent_grocery_stock(
    ingredient: IngredientItem, stock: list[FridgeItem],
) -> tuple[Literal["restock_now", "running_low", "stocked"], str]:
    if not stock:
        return "restock_now", ""
    quantities: dict[str, float] = defaultdict(float)
    fresh = []
    unknown_quantity = False
    for item in stock:
        quantities[item.unit] += item.amount
        conversion = _stock_conversion(item, ingredient)
        unknown_quantity |= conversion == 0
        if item.freshness == "fresh":
            fresh.append(item.amount * conversion)
    hint = "、".join(f"{amount:g}{unit}" for unit, amount in quantities.items())
    canonical = _stock_key(ingredient.name, ingredient.ingredient_id)
    pack = infer_pack_spec(ingredient)
    half_pack = pack.size * _stock_measure(canonical, pack.unit)[1] / _stock_measure(canonical, ingredient.unit)[1] / 2
    if sum(fresh) >= half_pack:
        return "stocked", hint
    if unknown_quantity:
        return "running_low", f"{hint}（部分库存单位无法换算，请核对实际余量）"
    return "running_low", hint


def build_frequent_grocery_items(city: str | None, menu_id: str | None, openid: str, store: Store, limit: int = 12) -> FrequentGroceryResponse:
    seed_key, seed = _seed_catalog()
    with store.read_cache_snapshot() as versions:
        fridge = store.list_fridge_items(openid, menu_id=menu_id)
        city = (city or "").strip() or store.get_preferences(openid).city_name
        recipes = _catalog_from_snapshot(store, seed_key, seed, versions, (openid, menu_id))
        cooked_counts = store.get_cooked_recipe_counts(openid)
        favorites = {row["recipe_id"]: bool(row["is_signature"]) for row in store.list_favorites(openid)}
        observations = store.list_price_observations(openid)
        snapshots = [snapshot for snapshot in store.list_market_snapshots() if _positive_price(snapshot.price_multiplier)]

    references: dict[str, IngredientItem] = {}
    cooked: Counter[str] = Counter()
    saved: Counter[str] = Counter()
    signature: Counter[str] = Counter()
    for recipe in recipes:
        core = set()
        for ingredient in recipe.ingredients:
            name = _stock_key(ingredient.name, ingredient.ingredient_id)
            if not name:
                continue
            reference = references.get(name)
            if reference is None or (not _positive_price(reference.ref_price_per_unit) and _positive_price(ingredient.ref_price_per_unit)):
                references[name] = ingredient
            if not ingredient.is_optional and not ingredient.is_pantry_staple and ingredient.category != "厨房常备调料":
                core.add(name)
        if count := cooked_counts.get(recipe.id, 0):
            for name in core:
                cooked[name] += count
        if recipe.id in favorites:
            (signature if favorites[recipe.id] else saved).update(core)

    calibrated: Counter[str] = Counter()
    overrides: dict[tuple[PricePlatformId, str], PriceObservation] = {}
    for observation in observations:
        name = _stock_key(observation.ingredient_name, observation.ingredient_id)
        calibrated[name] += max(1, observation.sample_count)
        overrides.setdefault((observation.platform_id, name), observation)
        if observation.ingredient_id:
            overrides.setdefault((observation.platform_id, observation.ingredient_id), observation)
        if name not in references:
            references[name] = _SUBSTITUTE_REFERENCES.get(name) or IngredientItem(
                ingredient_id=name, name=name, category="厨房常备调料", amount=1, unit=observation.pack_unit,
            )

    frequency = cooked + saved + signature + calibrated
    ordered = sorted(frequency, key=lambda name: (-(frequency[name] + 2 * signature[name]), -frequency[name], name))
    fridge_by_name: dict[str, list[FridgeItem]] = defaultdict(list)
    for item in fridge:
        if item.amount > 0 and item.days_left >= 0:
            fridge_by_name[_stock_key(item.name)].append(item)

    ranked = [(name, *_frequent_grocery_stock(references[name], fridge_by_name[name])) for name in ordered or _FREQUENT_GROCERY_DEFAULTS]
    ranked.sort(key=lambda entry: _RESTOCK_ORDER[entry[1]])

    location = _offline_location(store, city) or resolve_location_context(live_network=False)
    prices = _ShoppingPrices(location.effective_price_factor, location, overrides, snapshots)
    covered = [
        pid for pid, platform in SHOPPING_PLATFORMS.items() if platform.fulfillment_mode == "instant" and estimate_platform_service(pid, location)[0]
    ]
    items = []
    for name, priority, quantity_hint in ranked[:limit]:
        ingredient = references[name]
        aisle_id, aisle_label, _ = _GROCERY_AISLES[_AISLE_CATEGORY_OVERRIDES.get(ingredient.ingredient_id, ingredient.category)]
        hints = (
            f"做过 {cooked[name]} 次用到" if cooked[name] else "",
            "拿手菜高频主材" if signature[name] else "",
            "收藏菜谱主材" if saved[name] else "",
            "常购校价" if calibrated[name] else "",
        )
        display_name = "青椒" if name == "青尖椒" else name
        item = FrequentGroceryItem(
            ingredient_name=display_name, aisle_id=aisle_id, aisle_label=aisle_label, frequency_count=frequency.get(name, 1),
            in_fridge_now=priority != "restock_now", fridge_quantity_hint=quantity_hint, restock_priority=priority, restock_badge=_RESTOCK_BADGES[priority],
            pack_label=infer_pack_spec(ingredient).label, search_keyword=ingredient_search_keyword(display_name),
            source_hint=" · ".join(filter(None, hints)) or "中国家庭常购",
        )
        benchmark = _market_benchmark(ingredient, snapshots)
        quotes = ((pid, prices.pack(ingredient, 0, pid, benchmark.price_multiplier if benchmark else 1.0)) for pid in covered)
        winner = min(((pid, quote) for pid, quote in quotes if _positive_price(quote.pack_price)), key=lambda entry: entry[1].pack_price, default=None)
        if winner is not None:
            pid, quote = winner
            pack = quote.pack_spec
            base, factor = _stock_measure(name, pack.unit)
            per_unit = (quote.pack_price * 500 / (pack.size * factor), "斤") if base == "g" else _pack_unit_price(quote)
            item.pack_label = pack.label
            item.cheapest_platform_id = pid
            item.cheapest_platform_name = SHOPPING_PLATFORMS[pid].name
            item.estimated_pack_price = quote.pack_price
            if per_unit is not None:
                price, unit = per_unit
                item.unit_price_label = f"约 ¥{price:.2f}/{unit}"
        items.append(item)
    return FrequentGroceryResponse(
        city=location.city_name, personalized=bool(frequency), restock_count=sum(item.restock_priority != "stocked" for item in items), items=items,
    )


def _ingredient_storage(ingredient: IngredientItem) -> tuple[int, str]:
    name = ingredient_key(ingredient.name, ingredient.ingredient_id)
    category = ingredient.category
    if any(word in name for word in ("土豆", "胡萝卜", "包菜", "娃娃菜", "冬瓜", "莲藕", "山药", "洋葱")):
        return 10, "阴凉或冷藏可存 10 天+"
    if any(word in name for word in ("鸡蛋", "鸭蛋", "鹌鹑蛋", "粉丝", "粉条", "木耳", "紫菜", "挂面", "可乐", "虾皮", "虾米", "干贝", "鱼干")):
        return 14, "阴凉或冷藏可存 10 天+"
    if any(word in name for word in (
        "生菜", "油麦菜", "油菜", "菠菜", "韭菜", "香菜", "上海青", "菜心", "青菜", "小白菜", "茼蒿", "空心菜", "芥蓝", "苋菜", "芹菜", "小葱",
    )):
        return 2, "冷藏 1-2 天尽早吃"
    if category == "水产海鲜" and "冻" in ingredient.name:
        return 7, "按顿分装冷冻可存 14 天"
    if category == "水产海鲜" or any(word in name for word in ("鲈鱼", "鲜虾", "基围虾", "罗氏虾")):
        return 1, "建议当天烹制，未用需冷冻"
    if category == "豆制品与菌菇" or any(word in name for word in ("豆腐", "黄瓜", "金针菇", "白玉菇", "荷兰豆")):
        return 3, "冷藏 3-4 天保鲜"
    if category == "肉禽蛋":
        return 7, "按顿分装冷冻可存 14 天"
    if category == "厨房常备调料":
        return 14, "阴凉或冷藏可存 10 天+"
    return 4, "冷藏 3-4 天保鲜"


def _procurement_batches(
    purchases: Iterable[tuple[MergedGroceryItem, IngredientPricing, tuple[float, float] | None]], weekly: bool,
) -> list[ProcurementBatch]:
    buy_now = ProcurementBatch(
        batch_id="buy_now", title="🛒 今日先买 / 耐放囤货",
        recommended_channel_hint="耐放与肉蛋走多多买菜次日自提更省钱" if weekly else "",
    )
    batches = {"buy_now": buy_now}
    if weekly:
        batches["midweek_topup"] = ProcurementBatch(
            batch_id="midweek_topup", title="🌿 周中补买鲜菜（防发黄）",
            recommended_channel_hint="周三下班走即时达补买新鲜绿叶与鲜品，零浪费",
        )
    for item, price, split in purchases:
        portions = zip(("buy_now", "midweek_topup"), split) if split else ((item.buy_batch, item.total_amount),)
        for batch_id, amount in portions:
            batches[batch_id].items.append(ProcurementBatchItem(
                ingredient_id=item.ingredient_id, name=item.name, amount=amount, unit=item.unit,
                packs_needed=price.packs_for_quantity(amount, item.unit), estimated_pack_cost=price.cost_for_quantity(amount, item.unit),
            ))
    if weekly and not any(batch.items for batch in batches.values()):
        return []
    for batch in batches.values():
        batch.item_names = [item.name for item in batch.items]
        batch.estimated_checkout_total = round(sum(item.estimated_pack_cost for item in batch.items), 2)
    return list(batches.values())


def _merge_grocery(
    req: GroceryListRequest, by_id: dict[str, Recipe], fridge: list[FridgeItem], pantry: set[str], prices: _ShoppingPrices,
    store: Store | None, affiliate_adapter: AffiliatePriceAdapter | None, *, recipe_days: Sequence[int] | None = None,
) -> GroceryListResponse:
    rtc_ids, excluded_ids = set(req.ready_to_cook_recipe_ids), set(req.excluded_ingredient_ids)
    stock = {item.id: item.amount for item in fridge}
    location, city_factor = prices.location, prices.city_factor
    dynamic_prices = prices.dynamic
    season = _season_for_month()
    ingredient_uses: dict[tuple[str, str], list[tuple[str, _GroceryIngredient]]] = defaultdict(list)
    rtc_items: list[ReadyToCookOption] = []
    dishes: list[_GroceryDish] = []
    substitutions: dict[str, IngredientItem] = {}
    if req.ingredient_substitutions:
        catalog = _substitution_catalog(by_id)
        for source, name in req.ingredient_substitutions.items():
            target_key = _stock_key(name)
            target = catalog.get(target_key) or _SUBSTITUTE_REFERENCES.get(target_key)
            if target is not None and math.isfinite(target.ref_price_per_unit):
                substitutions[_stock_key(source)] = target.model_copy(update={"name": name.strip()})

    if recipe_days is None:
        recipe_days = req.recipe_days
    scheduled = req.plan_days > 1 and (recipe_days is not None or bool(req.recipe_day_map))
    weekly = req.plan_days >= 3
    if recipe_days is None:
        recipe_days = [req.recipe_day_map.get(rid, 1) if scheduled else 1 for rid in req.recipe_ids]
    for rid, day in zip(req.recipe_ids, recipe_days, strict=True):
        recipe = by_id.get(rid)
        if not recipe:
            continue
        if rid in rtc_ids and recipe.ready_to_cook is not None:
            factor = max(1.0, req.servings / recipe.base_servings) * city_factor
            option = ReadyToCookOption(
                sku_keyword=recipe.ready_to_cook.sku_keyword, platforms=recipe.ready_to_cook.platforms,
                estimated_price=round(recipe.ready_to_cook.estimated_price * factor, 2), saves_minutes=recipe.ready_to_cook.saves_minutes,
            )
            rtc_items.append(option)
            dishes.append(_GroceryDish(recipe, [], option, day=day))
            continue
        scaled = _scale_recipe(recipe, req.servings, city_factor)
        ingredients: list[_GroceryIngredient] = []
        for si in scaled.ingredients:
            if si.ingredient_id in excluded_ids:
                continue
            canonical = _stock_key(si.name, si.ingredient_id)
            substituted_from = ""
            if substitutions:
                target = substitutions.get(_stock_key(si.ingredient_id)) or substitutions.get(canonical) or substitutions.get(_stock_key(si.name))
                if target is not None:
                    replaced = _replace_grocery_ingredient(si, canonical, target, city_factor)
                    if replaced is not si:
                        substituted_from, si = si.name, replaced
                        canonical = _stock_key(si.name, si.ingredient_id)
            dimension, factor = _stock_measure(canonical, si.unit)
            key = canonical, dimension
            line = _GroceryIngredient(si, key, factor, 0.0, substituted_from)
            ingredient_uses[key].append((rid, line))
            ingredients.append(line)
        dishes.append(_GroceryDish(recipe, ingredients, day=day))

    # Use stock in cooking order and keep dish breakdowns in request order.
    grouped_fridge: dict[str, list[FridgeItem]] = defaultdict(list)
    for item in fridge:
        grouped_fridge[_stock_key(item.name)].append(item)
    fridge_by_key = {k: tuple(v) for k, v in grouped_fridge.items()}
    midweek_demand: dict[tuple[str, str], float] = defaultdict(float)
    for dish in sorted(dishes, key=lambda dish: dish.day):
        for line in dish.ingredients:
            if not line.ingredient.is_pantry_staple:
                line.stocked, _ = _take_fridge_stock(
                    line.ingredient, fridge, stock, pantry, days_until_use=dish.day - 1, fridge_by_key=fridge_by_key,
                )
            if weekly and dish.day >= 3:
                midweek_demand[line.key] += (line.ingredient.scaled_amount - line.stocked) * line.factor

    merged: dict[tuple[str, str], MergedGroceryItem] = {}
    ingredient_specs: dict[tuple[str, str], ScaledIngredient] = {}
    for key, uses in ingredient_uses.items():
        canonical, dimension = key
        first = next((line for _, line in uses if line.substituted_from), uses[0][1])
        spec = first.ingredient
        unit = spec.unit
        mixed_units = any(line.ingredient.unit != unit for _, line in uses)
        if mixed_units:
            unit = dimension
            if dimension == "g" and canonical in _STOCK_GRAMS_PER_PIECE:
                # Count-based catalog packs (such as eggs) have a container. The generic one-piece fallback has none.
                if infer_pack_spec(spec.model_copy(update={"unit": "个"})).container:
                    unit = "个"
        unit_factor = _stock_measure(canonical, unit)[1]
        total = round(sum(line.ingredient.scaled_amount * line.factor for _, line in uses) / unit_factor, 9)
        stocked = round(sum(line.stocked * line.factor for _, line in uses) / unit_factor, 9)
        dish_shortages: dict[str, float] = defaultdict(float)
        for rid, line in uses:
            dish_shortages[by_id[rid].name] += (line.ingredient.scaled_amount - line.stocked) * line.factor
        dish_buy_amounts = {dish: buy for dish, amount in dish_shortages.items() if (buy := round(amount / unit_factor, 9)) > 0}
        if mixed_units:
            reference_value = sum(line.ingredient.scaled_amount * line.ingredient.ref_price_per_unit for _, line in uses)
            spec = spec.model_copy(update={
                "unit": unit, "amount": spec.amount * first.factor / unit_factor, "scaled_amount": total,
                "ref_price_per_unit": reference_value / total if total else 0.0,
            })
        ingredient_specs[key] = spec
        shelf_life_days, storage_tip = _ingredient_storage(spec)
        aisle_id, aisle_label, aisle_order = _GROCERY_AISLES[_AISLE_CATEGORY_OVERRIDES.get(spec.ingredient_id, spec.category)]
        merged[key] = MergedGroceryItem(
            ingredient_id=spec.ingredient_id, name=spec.name, category=spec.category, total_amount=total, unit=unit,
            is_pantry_staple=all(line.ingredient.is_pantry_staple for _, line in uses),
            is_optional=all(line.ingredient.is_optional for _, line in uses),
            fridge_deducted_amount=stocked, used_in_dishes=list(dish_shortages), dish_buy_amounts=dish_buy_amounts,
            substitutes=list(dict.fromkeys(substitute for _, line in uses for substitute in line.ingredient.substitutes)),
            estimated_cost=round(sum(line.ingredient.estimated_cost for _, line in uses), 2),
            search_keyword=spec.name.split("/")[0].split("(")[0], shelf_life_days=shelf_life_days, storage_tip=storage_tip,
            substituted_from=first.substituted_from, seasonal_tag="当季平价" if season.includes(canonical) else "",
            aisle_id=aisle_id, aisle_label=aisle_label, aisle_order=aisle_order,
        )

    # 按我的冰箱真实克重/颗数执行全额免买或差额补买扣减
    reference_fridge_savings: dict[tuple[str, str], float] = {}
    for key, item in merged.items():
        if not item.fridge_deducted_amount or not item.total_amount:
            continue
        item.fridge_deducted_amount = min(round(item.fridge_deducted_amount, 9), item.total_amount)
        deduct_cost = round(item.estimated_cost * item.fridge_deducted_amount / item.total_amount, 2)
        reference_fridge_savings[key] = deduct_cost
        item.in_fridge = item.fridge_deducted_amount == item.total_amount
        if not item.in_fridge:
            item.total_amount = round(item.total_amount - item.fridge_deducted_amount, 9)
            item.estimated_cost = round(max(0.0, item.estimated_cost - deduct_cost), 2)

    all_items = list(merged.values())
    staples_folded = [i for i in all_items if i.is_pantry_staple] if req.exclude_pantry_staples else []
    item_keys = sorted(
        (key for key, item in merged.items() if not req.exclude_pantry_staples or not item.is_pantry_staple),
        key=lambda key: (merged[key].is_pantry_staple, merged[key].in_fridge, merged[key].category),
    )
    items = [merged[key] for key in item_keys]
    buy_keys = [key for key in item_keys if needs_purchase(merged[key])]
    buy_items = [merged[key] for key in buy_keys]
    split_purchases: dict[tuple[str, str], tuple[float, float]] = {}
    if weekly:
        early_recipes = {dish.recipe.id for dish in dishes if dish.day <= 2}
        # Three-day ingredients in a repeat on day four or later need a fresh midweek purchase.
        repeated_after_day_three = early_recipes & {dish.recipe.id for dish in dishes if dish.day > 3}
        for key in buy_keys:
            item = merged[key]
            if item.shelf_life_days > 3:
                continue
            late = round(midweek_demand[key] / _stock_measure(key[0], item.unit)[1], 9) if scheduled else item.total_amount
            early = round(item.total_amount - late, 9)
            if early <= 0:
                item.buy_batch = "midweek_topup"
            elif late > 0 and (item.shelf_life_days <= 2 or any(rid in repeated_after_day_three for rid, _ in ingredient_uses[key])):
                split_purchases[key] = early, late
    purchased_names = {_stock_key(item.name) for item in buy_items}
    purchased_names.update(_stock_key(item.name, item.ingredient_id) for item in buy_items)
    purchased_names.update(_stock_key(option.sku_keyword) for option in rtc_items)
    rtc_total = sum(option.estimated_price for option in rtc_items)
    reference_ingredients_total = round(sum(i.estimated_cost for i in buy_items) + rtc_total, 2)
    reference_usage = {key: merged[key].estimated_cost for key in buy_keys}

    summary_costs: dict[tuple[str, str], _GroceryCost] = {}
    platforms = {pid: platform for pid, platform in SHOPPING_PLATFORMS.items() if req.include_next_day or platform.fulfillment_mode == "instant"}
    platform_costs: dict[ShoppingPlatformId, dict[tuple[str, str], _GroceryCost]] = {pid: {} for pid in platforms}
    coverage = {pid: estimate_platform_service(pid, location) for pid in platforms}
    covered = [pid for pid, (is_covered, _, _) in coverage.items() if is_covered]
    covered_instant = [pid for pid in covered if platforms[pid].fulfillment_mode == "instant"]
    disabled = set(req.disabled_platforms)
    # Grocery keeps its all-disabled fallback unless the caller requires strict exclusions.
    if not prices.strictly_disabled_platforms and disabled.issuperset(covered_instant):
        disabled.difference_update(covered_instant)
    enabled_covered = set(covered) - disabled
    covered_instant = [pid for pid in covered_instant if pid in enabled_covered]
    next_day = next((pid for pid in covered if pid in enabled_covered and platforms[pid].fulfillment_mode == "next_day_pickup"), None)
    preference_rank = {pid: rank for rank, pid in enumerate(dict.fromkeys(req.preferred_platforms))}
    applied_benchmarks: dict[str, MarketBenchmarkItem] = {}
    for key, item in merged.items():
        spec = ingredient_specs[key]
        split = split_purchases.get(key)
        buying = needs_purchase(item)
        quantity = item.total_amount if buying else 0.0
        fridge_saved = reference_fridge_savings.get(key, 0.0)
        benchmark = _market_benchmark(spec, prices.snapshots) if prices.snapshots else None
        market_factor = benchmark.price_multiplier if benchmark else 1.0
        best_unit_price: tuple[float, str] | None = None
        for pid, platform in platforms.items():
            price = prices.pack(spec, quantity, pid, market_factor, affiliate_adapter if buying and coverage[pid][0] else None)
            if split:
                price = price.for_split_purchase(*split, item.unit)
            legacy_multiplier = platform.multiplier if not dynamic_prices and platform.fulfillment_mode == "instant" else None
            platform_costs[pid][key] = _grocery_cost(item, price, fridge_saved, legacy_multiplier)
            if benchmark and buying and price.price_source == "reference_estimate":
                applied_benchmarks[benchmark.commodity_code] = benchmark
            item._platform_packs[pid] = (price.pack_spec.label, price.packs_needed)
            if buying and not price.is_priced:
                continue
            item.platform_pack_prices[pid] = price.pack_price
            item.platform_pack_costs[pid] = price.pack_cost
            unit_price = _pack_unit_price(price)
            if unit_price is not None:
                item.platform_unit_prices_per_500g[pid] = unit_price[0]
                if pid in enabled_covered and (best_unit_price is None or unit_price[0] < best_unit_price[0]):
                    best_unit_price = unit_price
        if best_unit_price is not None:
            item.unit_price_per_500g, unit_label = best_unit_price
            item.unit_price_label = f"约 ¥{item.unit_price_per_500g:.2f}/{unit_label}"
        instant_quotes = [pid for pid in covered_instant if pid in item.platform_pack_costs] if buying else []
        cheapest = min(instant_quotes, key=item.platform_pack_costs.__getitem__, default=None)
        if cheapest is not None:
            item.cheapest_platform_id = cheapest
            item.cheapest_platform_name = platforms[cheapest].name
            item.cheapest_pack_price = item.platform_pack_costs[cheapest]
            item.max_pack_price = max(item.platform_pack_costs[pid] for pid in instant_quotes)
        if next_day is not None and next_day in item.platform_pack_costs:
            item.next_day_pack_cost = item.platform_pack_costs[next_day]
        price = resolve_ingredient_pricing(spec, quantity, city_factor, overrides=prices.overrides, market_category_factor=market_factor)
        if split:
            price = price.for_split_purchase(*split, item.unit)
        if price.price_source == "reference_estimate":
            price = next(
                (costs[key].pricing for source in ("user_calibrated", "affiliate_api") for pid, costs in platform_costs.items()
                 if pid in enabled_covered and costs[key].pricing.price_source == source),
                price,
            )
        summary = _grocery_cost(item, price, fridge_saved, None if dynamic_prices else 1.0)
        summary_costs[key] = summary
        item.estimated_cost = summary.usage
        item.unit_price_ref = price.unit_price
        item.price_source = price.price_source
        item.pack_size = price.pack_spec.size
        item.pack_unit = price.pack_spec.unit
        item.pack_label = price.pack_spec.label
        item.packs_needed = price.packs_needed
        item.estimated_pack_cost = price.pack_cost
        observation = (platform_costs[cheapest][key].pricing.calibration if cheapest is not None else None) or price.calibration
        if observation is not None:
            item.prev_pack_price = observation.prev_pack_price
            item.price_delta = observation.price_delta
            item.is_historical_low = observation.is_historical_low
            item.price_trend_label = observation.price_trend_label

    ingredients_total = round(sum(i.estimated_cost for i in buy_items) + rtc_total, 2)
    checkout_total = round(sum(i.estimated_pack_cost for i in buy_items) + rtc_total, 2)
    procurement_batches = _procurement_batches(
        ((merged[key], summary_costs[key].pricing, split_purchases.get(key)) for key in buy_keys), weekly,
    )
    saved_by_fridge = round(sum(cost.fridge_saved for cost in summary_costs.values()), 2)
    dish_breakdowns = _dish_costs(dishes, merged, summary_costs, req.servings)
    weather_note = location.delivery_weather_note if location else ""
    quotes: list[PlatformRelayConfig] = []
    member_set = set(req.member_platforms)
    order_prices: dict[ShoppingPlatformId, _OrderPricing] = {}
    for pid, platform in platforms.items():
        mult = prices.multiplier(pid)
        coupon = req.platform_coupons.get(pid, 0.0)
        # At this precision, rounding the rebate up preserves half-up rounding of the final cents.
        coupon_units = math.ceil(Decimal(str(coupon)) * 10000) if coupon else 0
        member = _MEMBER_BENEFITS[pid] if pid in member_set else None
        pricing = order_prices[pid] = _OrderPricing(platform.threshold, platform.fee, member, coupon_units)
        pickup = platform.fulfillment_mode == "next_day_pickup"
        costs = platform_costs[pid]
        buy_costs = [costs[key] for key in buy_keys]
        calibrated_count = sum(cost.pricing.price_source == "user_calibrated" for cost in buy_costs)
        has_affiliate_price = any(cost.pricing.price_source == "affiliate_api" for cost in buy_costs)
        if dynamic_prices or pickup:
            basket = round(sum(cost.usage for cost in buy_costs) + rtc_total * mult, 2)
        else:
            # Round the baseline basket once, with calibrated and affiliate lines substituted at their measured prices.
            usage_adjustment = sum(
                costs[key].usage - ref_usage * mult
                for key, ref_usage in reference_usage.items() if costs[key].pricing.price_source != "reference_estimate"
            )
            basket = round(reference_ingredients_total * mult + usage_adjustment, 2)
        gap, payable = pricing.amounts(basket)
        dish_costs = _dish_costs(dishes, merged, costs, req.servings, pid, mult)
        if dish_costs:
            # Preserve the basket's aggregate rounding when the per-dish amounts round differently.
            usage_residual = round(basket - sum(dish.usage_cost for dish in dish_costs), 2)
            for dish in sorted(dish_costs, key=lambda dish: dish.usage_cost, reverse=True):
                if not usage_residual:
                    break
                adjustment = max(-dish.usage_cost, usage_residual)
                dish.usage_cost = round(dish.usage_cost + adjustment, 2)
                usage_residual = round(usage_residual - adjustment, 2)
        checkout_basket = round(sum(dish.checkout_cost for dish in dish_costs), 2)
        checkout_gap, checkout_payable = pricing.amounts(checkout_basket)
        threshold, fee = pricing.shipping_terms(checkout_basket)
        member_applied, savings, benefit = pricing.benefits(checkout_basket, checkout_payable)
        delivery_basket, delivery_gap = (checkout_basket, checkout_gap) if dynamic_prices or pricing.has_offer else (basket, gap)
        is_covered, coverage_note, delivery_minutes = coverage[pid]
        has_missing_price = any(not cost.pricing.is_priced for cost in buy_costs)
        covers_full_order = not has_missing_price and all(available_on_platform(option, pid) for option in rtc_items)
        effective_fee = pricing.shipping_fee(checkout_basket)
        smart_fillers = []
        if is_covered and not pickup and checkout_gap > 0 and effective_fee > 0:
            smart_fillers = _smart_fillers(checkout_basket, pricing, city_factor * mult, purchased_names)
        if not is_covered:
            instr = coverage_note
        elif has_missing_price:
            instr = _MISSING_PRICE_NOTE
        elif not covers_full_order:
            instr = "本平台缺少所选净菜，当前结算估算未计入这些净菜。"
        elif pickup and checkout_basket > 0:
            instr = f"{platform.delivery_eta_label}，无需运费，复制清单即可搜购。"
        else:
            instr = _delivery_instruction(delivery_basket, delivery_gap, threshold, weather_note)
        quotes.append(PlatformRelayConfig(
            platform_id=pid, platform_name=platform.name, jump_mode=platform.jump_mode, wx_app_id=platform.wx_app_id, wx_path=platform.wx_path,
            delivery_threshold=threshold, base_delivery_fee=fee, estimated_basket_total=basket,
            estimated_payable_total=payable, free_shipping_gap=gap, relay_instruction=instr,
            estimated_checkout_basket_total=checkout_basket, estimated_checkout_payable_total=checkout_payable, checkout_free_shipping_gap=checkout_gap,
            pricing_mode="mixed_calibrated" if calibrated_count else "affiliate_api" if has_affiliate_price else "reference_estimate",
            calibrated_item_count=calibrated_count, total_buy_item_count=len(buy_items),
            is_covered_in_city=is_covered, covers_full_order=covers_full_order, coverage_note=coverage_note,
            estimated_delivery_minutes=delivery_minutes, promo_tag=platform.promo_tag,
            is_disabled=pid in disabled, is_preferred=pid in preference_rank,
            fulfillment_mode=platform.fulfillment_mode,
            delivery_eta_label=platform.delivery_eta_label or (f"约{delivery_minutes}分钟送达" if is_covered else ""),
            filler_suggestions=["葱姜蒜组合 ¥2.9", "鲜鸡蛋6枚 ¥5.9", "嫩豆腐1盒 ¥2.5"] if checkout_gap > 0 else [],
            smart_fillers=smart_fillers,
            member_benefit_applied=member_applied, coupon_discount_amount=savings, benefit_summary=benefit,
            dish_quotes=[PlatformDishQuote(
                recipe_id=dish.recipe_id, dish_name=dish.dish_name,
                estimated_usage_cost=dish.usage_cost, estimated_checkout_cost=dish.checkout_cost,
            ) for dish in dish_costs],
        ))
    quotes.sort(key=lambda quote: (
        quote.is_disabled, not quote.is_covered_in_city, quote.fulfillment_mode != "instant",
        preference_rank.get(quote.platform_id, len(preference_rank)), quote.estimated_checkout_payable_total,
    ))
    order_lines = [
        _OrderLine(
            item.name, f"□ {item.name} {item.total_amount:g}{item.unit}",
            item.platform_pack_costs, {pid: item._platform_packs[pid][1] for pid in item.platform_pack_costs},
        )
        for item in buy_items
    ]
    comparison_platforms = enabled_covered or platforms.keys()
    has_unpriced_items = any(not (comparison_platforms & line.pack_costs.keys()) for line in order_lines)
    order_lines.extend(
        _OrderLine(
            option.sku_keyword, f"□ [净菜] {option.sku_keyword}",
            {pid: round(option.estimated_price * prices.multiplier(pid), 2) for pid in covered if available_on_platform(option, pid)},
            dict.fromkeys(covered, 1),
        )
        for option in rtc_items
    )
    strategy, best_instant = _best_buy_strategy(quotes, order_lines, weather_note, order_prices, has_unpriced_items=has_unpriced_items)
    wet_market_benchmark = None
    if (buy_items or rtc_items) and not has_unpriced_items:
        loose_weight_total = round(sum(item.estimated_cost for item in buy_items) * 0.88 + rtc_total, 2)
        saves = round(max(0.0, best_instant - loose_weight_total), 2)
        worth_walking = saves >= 4.0
        if best_instant <= 0:
            advice = f"当前城市暂无可买齐的即时达报价，可参考菜市场散称预估 ¥{loose_weight_total:.1f}"
        elif worth_walking:
            advice = f"下班顺路菜市场散称约 ¥{loose_weight_total:.1f}，比线上即时达再省 ¥{saves:.1f}（免凑整盒与运费）"
        else:
            advice = f"菜市场散称约 ¥{loose_weight_total:.1f}，线上即时达仅差 ¥{saves:.1f}，直接送上门更省时间"
        wet_market_benchmark = WetMarketBenchmark(
            loose_weight_total=loose_weight_total, best_instant_payable_total=best_instant,
            saves_vs_best_instant=saves, worth_walking=worth_walking, advice=advice,
        )

    buy_lines = [f"□ {i.name} {i.total_amount:g}{i.unit}" for i in items if not i.in_fridge] + [f"□ [净菜] {x.sku_keyword}" for x in rtc_items]
    summary = f"【晚饭吃啥·买菜清单 ({req.servings}人份)】\n" + ("\n".join(buy_lines) or "全部食材冰箱已有！")
    if saved_by_fridge > 0:
        summary += f"\n✨ 冰箱消纳立省 ¥{saved_by_fridge:.2f}"

    location_summary = ""
    if location:
        if req.poi_name or req.district:
            location_summary = " · ".join(filter(None, (
                location.city_name, location.district_name, location.poi_name, f"商圈系数 ×{city_factor:.3f}",
            )))
        else:
            location_summary = f"{location.city_name} · 城市系数 {city_factor:.2f}"
    if location and location.delivery_weather_note:
        location_summary += f" · {location.delivery_weather_note}"
    notes = []
    if applied_benchmarks:
        prices = "、".join(f"{b.commodity_name} ×{b.price_multiplier:g}" for b in applied_benchmarks.values())
        notes.append(f"行情参考系数 {prices}")
    if store:
        cpi, period = get_cpi_metadata(store)
        if cpi is not None:
            notes.append(f"{period} 全国 CPI 同比 {cpi:+g}%")
    self_cook_cost = ingredients_total
    if strategy.recommended_mode == "split_order":
        self_cook_cost = strategy.split_total_payable
    elif strategy.best_single_platform_id:
        self_cook_cost = strategy.best_single_payable_total
    total_calories = sum(dish.recipe.calories_per_base_serving * req.servings for dish in dishes)
    return GroceryListResponse(
        servings=req.servings, items=items, pantry_staples_folded=staples_folded,
        ready_to_cook_items=rtc_items, clipboard_summary_text=summary,
        estimated_ingredients_total=ingredients_total, saved_by_fridge_amount=saved_by_fridge,
        platform_quotes=quotes, estimated_checkout_total=checkout_total, dish_cost_breakdowns=dish_breakdowns,
        calibrated_items_count=sum(i.price_source == "user_calibrated" for i in buy_items),
        location_summary=location_summary, market_index_note=" · ".join(notes), best_buy_strategy=strategy,
        takeout_comparison=_build_takeout_comparison(
            self_cook_cost, req.servings, len(dishes), total_calories, city_factor,
            scheduled_dishes=zip((dish.day for dish in dishes), dish_breakdowns, strict=True) if scheduled else None,
        ),
        procurement_batches=procurement_batches,
        wet_market_benchmark=wet_market_benchmark,
    )


def _dish_substitute_options(
    grocery: GroceryListResponse, recipes: dict[str, Recipe], menu_recipe_ids: set[str], prices: _ShoppingPrices,
    fridge: list[FridgeItem], remaining_stock: dict[int, float], affiliate_adapter: AffiliatePriceAdapter | None,
) -> list[SubstituteSavingsOption]:
    buy_items = [item for item in grocery.items if needs_purchase(item)]
    if not buy_items:
        return []
    catalog = _substitution_catalog(recipes)
    menu_quantities: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for recipe in recipes.values():
        if recipe.id not in menu_recipe_ids:
            continue
        scale = grocery.servings / recipe.base_servings
        for ingredient in recipe.ingredients:
            if not (ingredient.is_optional or ingredient.is_pantry_staple):
                key = _stock_key(ingredient.name, ingredient.ingredient_id)
                menu_quantities[key][ingredient.unit] += round(ingredient.amount * _scale_factor(ingredient.scaling_type, scale), 1)

    platform = grocery.best_buy_strategy.best_single_platform_id
    options: list[SubstituteSavingsOption] = []
    for item in buy_items:
        from_cost = item.platform_pack_costs[platform] if platform else item.estimated_pack_cost
        if from_cost <= 0:
            continue
        for target in substitute_ingredients(item, catalog):
            quantity = convert_amount(item.total_amount, item.unit, target.unit)
            if not quantity:
                continue
            key = _stock_key(target.name, target.ingredient_id)
            shared_quantity = sum(
                convert_amount(amount, unit, target.unit) or 0.0 for unit, amount in menu_quantities.get(key, {}).items()
            )
            shared = shared_quantity > 0
            stock = remaining_stock.copy()
            # Reserve stock already needed by the other dishes before assigning it to this replacement.
            candidate = ScaledIngredient(**target.model_dump(), scaled_amount=quantity, estimated_cost=0)
            shared_stocked = _take_fridge_stock(candidate.model_copy(update={"scaled_amount": shared_quantity}), fridge, stock, set())[0] if shared else 0.0
            shared_buy = round(shared_quantity - shared_stocked, 9)
            stocked = _take_fridge_stock(candidate, fridge, stock, set())[0]
            missing = round(quantity - stocked, 9)
            in_fridge = missing == 0
            to_cost = 0.0
            if not in_fridge:
                benchmark = _market_benchmark(target, prices.snapshots)
                market_factor = benchmark.price_multiplier if benchmark else 1.0
                combined = round(missing + shared_buy, 9)
                price = (
                    prices.pack(target, combined, platform, market_factor, affiliate_adapter)
                    if platform else resolve_ingredient_pricing(
                        target, combined, prices.city_factor, overrides=prices.overrides, market_category_factor=market_factor,
                    )
                )
                if price.unit_price <= 0:
                    continue
                to_cost = round(price.pack_cost - price.cost_for_quantity(shared_buy, target.unit), 2)
            savings = round(from_cost - to_cost, 2)
            if savings <= (0 if shared or in_fridge else 0.3):
                continue
            if in_fridge:
                reason = f"冰箱已有，替换立省 ¥{savings:.1f}"
            elif shared:
                reason = "同桌其他菜复用主料，少买一盒更省钱"
            else:
                label = "平价高蛋白替代" if _protein(target) else "家常食材平替"
                reason = f"{label}，替换立省 ¥{savings:.1f}"
            if in_fridge and shared:
                reason += "。同桌其他菜复用主料，少买一盒更省钱"
            options.append(SubstituteSavingsOption(
                from_ingredient_id=item.ingredient_id, from_name=item.name, from_cost=from_cost, to_name=target.name,
                to_cost=to_cost, estimated_savings=savings, shared_in_menu=shared, in_fridge=in_fridge,
                reason=reason, search_keyword=ingredient_search_keyword(target.name),
            ))

    options.sort(key=lambda option: (option.in_fridge, option.shared_in_menu, option.estimated_savings), reverse=True)
    unique: dict[str, SubstituteSavingsOption] = {}
    for option in options:
        unique.setdefault(_stock_key(option.from_name, option.from_ingredient_id), option)
    return list(unique.values())


def compare_dish_across_platforms(
    recipe_id: str, req: DishCompareRequest, store: Store | None = None, openid: str = "default",
    affiliate_adapter: AffiliatePriceAdapter | None = None,
) -> DishCompareResponse | None:
    grocery_req = GroceryListRequest(recipe_ids=[recipe_id], include_next_day=True, **req.model_dump(exclude={"menu_recipe_ids"}))
    seed_key, catalog = _seed_catalog()
    with store.read_cache_snapshot() if store is not None else nullcontext() as versions:
        # Reading the shared fridge validates membership before looking up any recipe.
        fridge, pantry = _grocery_stock(grocery_req, store, openid)
        if store is not None:
            catalog = _catalog_from_snapshot(store, seed_key, catalog, versions, (openid, req.menu_id))
        recipes = {recipe.id: recipe for recipe in catalog}
        recipe = recipes.get(recipe_id)
        if recipe is None:
            return None
        prices = _shopping_prices(grocery_req, store, openid)
    grocery = _merge_grocery(grocery_req, recipes, fridge, pantry, prices, store, affiliate_adapter)
    strategy = grocery.best_buy_strategy
    clipboard = "\n".join(dict.fromkeys(ingredient_search_keyword(item.name) for item in grocery.items if needs_purchase(item)))
    weather_note = prices.location.delivery_weather_note if prices.location else ""
    quotes = [
        DishPlatformCompareItem(
            platform_id=quote.platform_id, platform_name=quote.platform_name, is_covered_in_city=quote.is_covered_in_city,
            is_disabled=quote.is_disabled, is_preferred=quote.is_preferred,
            coverage_note=quote.coverage_note, estimated_delivery_minutes=quote.estimated_delivery_minutes, promo_tag=quote.promo_tag,
            fulfillment_mode=quote.fulfillment_mode, delivery_eta_label=quote.delivery_eta_label,
            estimated_usage_cost=quote.estimated_basket_total, estimated_checkout_cost=quote.estimated_checkout_basket_total,
            estimated_payable_total=quote.estimated_checkout_payable_total, savings_vs_highest=quote.savings_vs_highest,
            member_benefit_applied=quote.member_benefit_applied, coupon_discount_amount=quote.coupon_discount_amount, benefit_summary=quote.benefit_summary,
            jump_mode=quote.jump_mode, wx_app_id=quote.wx_app_id, wx_path=quote.wx_path, clipboard_text=clipboard,
            relay_instruction=_delivery_instruction(
                quote.estimated_checkout_basket_total, quote.checkout_free_shipping_gap, quote.delivery_threshold, weather_note,
            ) if quote.is_covered_in_city and quote.covers_full_order and quote.fulfillment_mode == "instant" else quote.relay_instruction,
        )
        for quote in grocery.platform_quotes
    ]
    dish = _scale_recipe(recipe, req.servings, prices.city_factor, price_overrides=prices.overrides)
    stock = {item.id: item.amount for item in fridge}
    stocked = [0.0 if ing.is_pantry_staple else _take_fridge_stock(ing, fridge, stock, pantry)[0] for ing in dish.ingredients]
    dish.fridge_coverage_ratio = _core_coverage(dish.ingredients, stocked)[0]
    value = _score_dish_value(dish, strategy.best_single_platform_id, strategy.best_single_payable_total)
    substitutes = _dish_substitute_options(grocery, recipes, set(req.menu_recipe_ids) - {recipe_id}, prices, fridge, stock, affiliate_adapter)
    return DishCompareResponse(
        recipe_id=recipe.id, dish_name=recipe.name, servings=req.servings,
        city_name=prices.location.city_name if prices.location else "标准城市生活圈",
        value_score=value.value_score, value_label=value.value_label, social_ratings=value.social_ratings,
        cheapest_platform_id=strategy.best_single_platform_id, cheapest_platform_name=strategy.best_single_platform_name,
        cheapest_checkout_cost=strategy.best_single_payable_total, highest_checkout_cost=strategy.highest_single_payable_total,
        savings_vs_highest=strategy.savings_vs_highest, platform_quotes=quotes, substitute_options=substitutes,
        total_potential_substitute_savings=round(sum(option.estimated_savings for option in substitutes), 2),
    )
