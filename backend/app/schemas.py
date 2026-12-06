from __future__ import annotations

import math
from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, PrivateAttr, StringConstraints, field_validator, model_validator


class DishCategory(str, Enum):
    MEAT = "meat"
    MIXED = "mixed"
    VEG = "veg"
    SOUP = "soup"
    STAPLE = "staple"


class ScalingType(str, Enum):
    LINEAR = "linear"
    STEP = "step"
    LOG = "log"


class StepPhase(str, Enum):
    PREP = "prep"
    PARALLEL_COOK = "parallel_cook"
    ACTIVE_FRY = "active_fry"


class SourceType(str, Enum):
    OSS = "oss"
    PRIVATE = "private"


class PlanMode(str, Enum):
    DAILY = "daily"
    WEEKLY = "weekly"


ShoppingPlatformId = Literal["xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo"]
_PlatformCouponAmount = Annotated[float, Field(ge=0.0, le=50.0, allow_inf_nan=False)]
PricePlatformId = Literal["xiaoxiang", "dingdong", "hema", "pupu", "qixian", "duoduo", "general"]
FulfillmentMode = Literal["instant", "next_day_pickup"]
BuyBatchId = Literal["buy_now", "midweek_topup"]
PlatformJumpMode = Literal["wx_miniprogram", "app_scheme_or_clipboard"]
RecommendationSource = Literal["xiaohongshu", "dianping", "xiachufang", "howtocook", "laoxiangji", "cook"]
RecommendSourceId = Literal["xiaohongshu", "dianping", "xiachufang"]
NoteSourcePlatform = Literal["xiaohongshu", "dianping", "xiachufang", "private"]
BlindBoxTheme = Literal["budget_challenge", "quick_15m", "high_protein", "xiaohongshu_hot", "fridge_clear"]
DietaryGoal = Literal["all", "high_protein", "low_carb", "gentle_family", "solo_quick"]
RecipeSortBy = Literal["default", "fastest", "tastiest", "cheapest", "high_protein"]


class PlatformRecommendation(BaseModel):
    source: RecommendationSource
    source_name: str
    score: FiniteFloat
    heat_label: str = ""
    highlight_tag: str = ""


class DishValueDetails(BaseModel):
    value_score: float = 0.0
    value_label: str = ""
    cheapest_platform_id: str | None = None
    cheapest_platform_name: str = ""
    cheapest_dish_cost: float | None = None
    social_ratings: list[PlatformRecommendation] = Field(default_factory=list)
    estimated_protein_grams: float = 0.0
    protein_per_rmb: float = 0.0
    dietary_tags: list[str] = Field(default_factory=list)
    seasonal_tag: str = ""


class IngredientItem(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    ingredient_id: str
    name: str
    category: Literal["肉禽蛋", "水产海鲜", "新鲜蔬菜", "豆制品与菌菇", "厨房常备调料"]
    amount: float = Field(..., gt=0)
    unit: str = "g"
    scaling_type: ScalingType = ScalingType.LINEAR
    is_optional: bool = False
    is_pantry_staple: bool = False
    substitutes: list[str] = Field(default_factory=list)
    ref_price_per_unit: float = Field(default=0.0, ge=0.0)


class CookingStep(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    step_no: int
    phase: StepPhase
    instruction: str
    duration_minutes: float = Field(default=2.0, gt=0)
    is_marinate: bool = False
    timer_seconds: int | None = None


class ReadyToCookOption(BaseModel):
    sku_keyword: str
    estimated_price: float = Field(..., gt=0, allow_inf_nan=False)
    platforms: list[str] = Field(default_factory=lambda: ["小象超市", "叮咚买菜", "盒马鲜生"])
    saves_minutes: int = 10


class Recipe(DishValueDetails):
    model_config = ConfigDict(allow_inf_nan=False)

    id: str
    name: str
    cuisine: str
    category: DishCategory
    source_type: SourceType = SourceType.OSS
    base_servings: int = Field(default=2, ge=1)
    taste_score: float = Field(default=4.6, ge=1.0, le=5.0)
    prep_complexity: int = Field(default=2, ge=1, le=5)
    cook_complexity: int = Field(default=2, ge=1, le=5)
    lunchbox_friendly: bool = True
    flavor_tags: list[str] = Field(default_factory=list)
    calories_per_base_serving: int = 280
    family_tip: str | None = None
    ingredients: list[IngredientItem]
    steps: list[CookingStep]
    ready_to_cook: ReadyToCookOption | None = None
    tips: str | None = None
    catalog_category: str = ""
    source_url: str | None = None
    source_label: str = ""


class ScaledIngredient(IngredientItem):
    scaled_amount: float
    estimated_cost: float
    in_fridge: bool = False


class RecipeDetailPlatformRating(BaseModel):
    platform: str
    score: float
    badge: str = ""
    reason: str = ""


class RecipeDetailResponse(BaseModel):
    recipe_id: str
    name: str
    cuisine: str
    category: str
    catalog_category: str
    servings: int
    base_servings: int
    total_minutes: int
    taste_score: float
    difficulty_label: str
    lunchbox_friendly: bool
    calories_per_serving: int
    estimated_protein_grams: float
    flavor_tags: list[str] = Field(default_factory=list)
    dietary_tags: list[str] = Field(default_factory=list)
    tips: str = ""
    source_label: str = ""
    source_type: str = "oss"
    wok_warning: str | None = None
    scaled_ingredients: list[ScaledIngredient] = Field(default_factory=list)
    fridge_matched_names: list[str] = Field(default_factory=list)
    steps: list[CookingStep] = Field(default_factory=list)
    platform_ratings: list[RecipeDetailPlatformRating] = Field(default_factory=list)
    cheapest_platform_name: str = ""
    estimated_dish_cost: float = 0.0
    fridge_coverage_ratio: float = 0.0
    seasonal_tag: str = ""


class FavoriteUpsertRequest(BaseModel):
    is_signature: bool = False
    note: str = Field(default="", max_length=120)


class FavoriteRecipeItem(BaseModel):
    recipe_id: str
    name: str
    cuisine: str
    catalog_category: str
    total_minutes: int
    is_signature: bool = False
    note: str = ""
    cooked_count: int = 0
    estimated_dish_cost: float = 0.0
    cheapest_platform_name: str = ""
    created_at: str
    updated_at: str


class PlannedDish(DishValueDetails):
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
    use_ready_to_cook: bool = False
    ready_to_cook: ReadyToCookOption | None = None
    wok_warning: str | None = None
    family_tip: str | None = None
    tips: str | None = None
    fridge_matched_items: list[str] = Field(default_factory=list)
    fridge_coverage_ratio: float = 0.0
    missing_core_ingredients: list[str] = Field(default_factory=list)
    ingredients: list[ScaledIngredient]
    steps: list[CookingStep]
    catalog_category: str = ""
    source_url: str | None = None
    source_label: str = ""
    recommend_reasons: list[str] = Field(default_factory=list)


class PrivateRecipeCreate(Recipe):
    steps: list[CookingStep] = Field(min_length=1)


class RecipeNoteImportRequest(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=6, max_length=6000)]
    source_platform: NoteSourcePlatform = "xiaohongshu"
    servings: int = Field(default=2, ge=1, le=8)
    save_to_private: bool = True
    add_to_menu_id: str | None = None


class RecipeNoteImportResponse(BaseModel):
    recipe: Recipe
    dish: PlannedDish
    saved: bool = False
    added_to_menu: bool = False
    dispatch_mode: Literal["live_llm", "smart_fallback", "rule_parser"] = "rule_parser"
    message: str = ""


class BestValueDishItem(DishValueDetails):
    recipe_id: str = ""
    name: str = ""
    cuisine: str = ""
    category: DishCategory = DishCategory.VEG
    taste_score: float = 0.0
    source_label: str = ""
    source_url: str | None = None
    fridge_coverage_ratio: float = 0.0
    estimated_checkout_payable_total: float = 0.0
    savings_vs_highest: float = 0.0


class BestValueDishesResponse(BaseModel):
    city_name: str = ""
    servings: int = 2
    source_filter: RecommendationSource | None = None
    items: list[BestValueDishItem] = Field(default_factory=list)
    dietary_goal: DietaryGoal = "all"


class SeasonalHighlightsResponse(BaseModel):
    month: int
    season_name: str
    season_icon: str
    tagline: str
    produce_names: list[str]
    recommended_dishes: list[BestValueDishItem] = Field(default_factory=list)


class ScenePreset(BaseModel):
    id: str
    name: str
    icon: str
    tagline: str
    servings: int
    meat_ratio: float
    max_prep_complexity: int
    max_cook_complexity: int
    budget_per_meal: float
    lunchbox_only: bool = False
    preferred_flavors: list[str] = Field(default_factory=list)


class UserPreferences(BaseModel):
    default_servings: int = Field(default=2, ge=1, le=8)
    meat_ratio: float = Field(default=0.5, ge=0.0, le=1.0)
    max_complexity: int = Field(default=3, ge=1, le=5)
    budget_per_meal: float = Field(default=65.0, gt=0, allow_inf_nan=False)
    excluded_ingredients: list[str] = Field(default_factory=list)
    liked_recipe_ids: list[str] = Field(default_factory=list)
    pantry_ingredients: list[str] = Field(default_factory=list, description="冰箱现有食材名称列表")
    city_factor: float = Field(default=1.0, ge=0.7, le=1.5)
    city_name: str = "标准城市生活圈"


class ProfileDataClearRequest(BaseModel):
    confirm: bool = False

    @field_validator("confirm", mode="before")
    @classmethod
    def require_explicit_confirmation(cls, value: object) -> bool:
        return value is True


class ProfileDataClearResponse(BaseModel):
    status: Literal["cleared"] = "cleared"
    deleted_counts: dict[str, int]


class MealPlanRequest(BaseModel):
    preset_id: str | None = None
    menu_id: str | None = None
    mode: PlanMode = PlanMode.DAILY
    days: int = Field(default=1, ge=1, le=7)
    servings: int = Field(default=2, ge=1, le=8)
    meat_ratio: float = Field(default=0.5, ge=0.0, le=1.0)
    max_prep_complexity: int = Field(default=3, ge=1, le=5)
    max_cook_complexity: int = Field(default=3, ge=1, le=5)
    min_taste_score: float = Field(default=4.2, ge=1.0, le=5.0)
    budget_per_meal: float | None = Field(default=65.0, gt=0, allow_inf_nan=False)
    lunchbox_only: bool = False
    fridge_only: bool = False
    pantry_ingredients: list[str] = Field(default_factory=list, description="优先消耗的冰箱现有食材")
    preferred_flavors: list[str] = Field(default_factory=list)
    liked_recipe_ids: list[str] = Field(default_factory=list)
    excluded_ingredients: list[str] = Field(default_factory=list)
    city_tier_factor: float = Field(default=1.0, ge=0.7, le=1.5)
    city: str | None = None
    poi_name: str | None = None
    district: str | None = None
    lat: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    weather_temp_c: FiniteFloat | None = None
    variation_seed: int | None = None
    dietary_goal: DietaryGoal = "all"


class DailyMealPlan(BaseModel):
    day_index: int
    day_label: str
    dishes: list[PlannedDish]
    total_estimated_cost: float
    cost_per_person: float
    total_calories: int
    calories_per_person: int
    serial_time_minutes: float
    orchestrated_time_minutes: float
    fridge_hits: list[str] = Field(default_factory=list)
    algorithm_summary: str = ""
    weather_context: str | None = None


class WeeklyDayEstimate(BaseModel):
    day_index: int = Field(ge=1, le=7)
    day_label: str
    dish_names: list[str] = Field(default_factory=list)
    estimated_cost: float = 0.0
    total_minutes: int = 0


class WeeklyBudgetSummary(BaseModel):
    total_days: int
    total_dishes: int
    unique_cuisines_count: int
    cuisine_variety_label: str = ""
    estimated_week_checkout_total: float = 0.0
    estimated_per_meal_cost: float = 0.0
    estimated_per_person_per_meal: float = 0.0
    estimated_savings_vs_takeout: float = 0.0
    best_platform_name: str = ""
    buy_now_count: int = 0
    buy_now_total: float = 0.0
    buy_now_preview: list[str] = Field(default_factory=list)
    midweek_topup_count: int = 0
    midweek_topup_total: float = 0.0
    midweek_topup_preview: list[str] = Field(default_factory=list)
    daily_estimates: list[WeeklyDayEstimate] = Field(default_factory=list)
    weekly_share_plan_text: str = ""


class MealPlanResponse(BaseModel):
    servings: int
    mode: PlanMode
    applied_preset: str | None = None
    days: list[DailyMealPlan]
    total_estimated_cost: float
    weekly_budget_summary: WeeklyBudgetSummary | None = None


class BlindBoxRequest(BaseModel):
    budget: float = Field(default=30.0, ge=10.0, le=300.0, allow_inf_nan=False)
    servings: int = Field(default=2, ge=1, le=8)
    theme: BlindBoxTheme = "budget_challenge"
    city: str | None = None
    poi_name: str | None = None
    district: str | None = None
    lat: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    menu_id: str | None = None
    seed: int | None = None
    disabled_platforms: list[ShoppingPlatformId] = Field(default_factory=list)
    preferred_platforms: list[ShoppingPlatformId] = Field(default_factory=list)
    member_platforms: list[ShoppingPlatformId] = Field(default_factory=list)
    platform_coupons: dict[ShoppingPlatformId, _PlatformCouponAmount] = Field(default_factory=dict)


class TakeoutComparison(BaseModel):
    self_cook_cost: float
    estimated_takeout_cost: float
    saved_vs_takeout: float
    saved_pct: int
    fun_equivalent: str = ""
    self_cook_calories: int = 0
    estimated_takeout_calories: int = 0


class BlindBoxResponse(BaseModel):
    theme: BlindBoxTheme
    theme_label: str
    budget: float
    servings: int
    within_budget: bool
    budget_remaining: float
    fun_tagline: str
    dishes: list[PlannedDish]
    cheapest_platform_id: ShoppingPlatformId | None = None
    cheapest_platform_name: str = ""
    cheapest_payable_total: float = 0.0
    savings_vs_highest_platform: float = 0.0
    takeout_comparison: TakeoutComparison


class SwapDishRequest(BaseModel):
    current_recipe_id: str
    menu_id: str | None = None
    exclude_recipe_ids: list[str] = Field(default_factory=list)
    target_category: DishCategory | None = None
    servings: int = Field(default=2, ge=1, le=8)
    max_prep_complexity: int = Field(default=4, ge=1, le=5)
    max_cook_complexity: int = Field(default=4, ge=1, le=5)
    lunchbox_only: bool = False
    pantry_ingredients: list[str] = Field(default_factory=list)
    preferred_flavors: list[str] = Field(default_factory=list)
    excluded_ingredients: list[str] = Field(default_factory=list)
    city_tier_factor: FiniteFloat = 1.0


class TimelineRequest(BaseModel):
    recipe_ids: list[str] = Field(..., min_length=1, max_length=40)
    servings: int = Field(default=2, ge=1, le=8)
    ready_to_cook_recipe_ids: list[str] = Field(default_factory=list)
    menu_id: str | None = None


class TimelineNode(BaseModel):
    order: int
    start_minute: float
    end_minute: float
    phase: StepPhase
    phase_label: str
    recipe_id: str
    dish_name: str
    action: str
    parallel_hint: str | None = None
    timer_seconds: int | None = None


class OrchestratedTimelineResponse(BaseModel):
    servings: int
    dish_count: int
    serial_total_minutes: float
    orchestrated_total_minutes: float
    saved_minutes: float
    keep_screen_on_recommended: bool = True
    nodes: list[TimelineNode]


MenuMemberRole = Literal["owner", "editor"]


class MenuMember(BaseModel):
    openid: str
    nickname: str
    role: MenuMemberRole
    joined_at: str
    is_me: bool = False


class MenuActivity(BaseModel):
    id: int
    actor_name: str
    action: str
    created_at: str


class MenuDishEntry(BaseModel):
    recipe_id: str
    position: int
    added_by_openid: str
    added_by_name: str
    votes: list[str] = Field(default_factory=list)
    vote_count: int = 0
    voted_by_me: bool = False
    dish_note: str = ""
    added_at: str
    dish: PlannedDish


class MenuSummary(BaseModel):
    id: str
    title: str
    owner_openid: str
    is_default: bool = False
    my_role: MenuMemberRole
    servings: int
    note: str = ""
    invite_code: str
    member_count: int
    dish_count: int
    fridge_item_count: int = 0
    version: int
    updated_at: str


class MenuDetail(MenuSummary):
    members: list[MenuMember] = Field(default_factory=list)
    dishes: list[MenuDishEntry] = Field(default_factory=list)
    activities: list[MenuActivity] = Field(default_factory=list)
    total_estimated_cost: float = 0.0
    cost_per_person: float = 0.0
    total_calories: int = 0
    calories_per_person: int = 0
    serial_time_minutes: float = 0.0
    orchestrated_time_minutes: float = 0.0
    fridge_hits: list[str] = Field(default_factory=list)
    fridge_items: list[FridgeItem] = Field(default_factory=list)


_MenuTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
_MenuServings = Annotated[int, Field(ge=1, le=8)]
_MenuNote = Annotated[str, StringConstraints(max_length=120)]


class MenuCreateRequest(BaseModel):
    title: _MenuTitle
    servings: _MenuServings = 2
    note: _MenuNote = ""
    nickname: str | None = None
    recipe_ids: list[str] = Field(default_factory=list, max_length=40)


class MenuUpdateRequest(BaseModel):
    title: _MenuTitle | None = None
    servings: _MenuServings | None = None
    note: _MenuNote | None = None
    recipe_ids: list[str] | None = Field(default=None, max_length=40)
    nickname: str | None = None
    expected_version: int | None = None


class MenuJoinRequest(BaseModel):
    invite_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=4, max_length=16)]
    nickname: str | None = None


class MenuDishAddRequest(BaseModel):
    recipe_id: str
    dish_note: str = ""
    nickname: str | None = None
    expected_version: int | None = None


class MenuDishSwapRequest(BaseModel):
    current_recipe_id: str
    new_recipe_id: str | None = None
    lunchbox_only: bool = False
    nickname: str | None = None
    expected_version: int | None = None


class MenuDishVoteRequest(BaseModel):
    nickname: str | None = None
    dish_note: str | None = None


class SavedBasketCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=36)]
    servings: int = Field(default=2, ge=1, le=8)
    recipe_ids: list[str] = Field(..., min_length=1, max_length=20)
    note: Annotated[str, StringConstraints(max_length=120)] = ""


class SavedBasketItem(BaseModel):
    id: str
    name: str
    servings: int
    recipe_ids: list[str]
    dish_names: list[str] = Field(default_factory=list)
    note: str = ""
    is_builtin: bool = False
    estimated_cost: float = 0.0
    created_at: str = ""


PriceSource = Literal["user_calibrated", "affiliate_api", "reference_estimate"]
_NonBlankString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
MIN_CALIBRATION_PACK_VALUE = 0.01
MAX_CALIBRATION_PACK_SIZE = 100_000
MAX_CALIBRATION_PACK_PRICE = 10_000


class PriceObservationCreate(BaseModel):
    ingredient_name: _NonBlankString
    ingredient_id: _NonBlankString | None = None
    platform_id: PricePlatformId = "general"
    pack_size: float = Field(ge=MIN_CALIBRATION_PACK_VALUE, le=MAX_CALIBRATION_PACK_SIZE, allow_inf_nan=False)
    pack_unit: _NonBlankString = "g"
    pack_price: float = Field(ge=MIN_CALIBRATION_PACK_VALUE, le=MAX_CALIBRATION_PACK_PRICE, allow_inf_nan=False)
    source: _NonBlankString = "manual"

    @model_validator(mode="after")
    def validate_unit_price(self) -> PriceObservationCreate:
        unit_price = self.pack_price / self.pack_size
        if not math.isfinite(unit_price) or unit_price <= 0:
            raise ValueError("包装规格与金额无法计算有效单价")
        return self


class PriceObservation(PriceObservationCreate):
    id: int
    unit_price: float = Field(
        ge=MIN_CALIBRATION_PACK_VALUE / MAX_CALIBRATION_PACK_SIZE,
        le=MAX_CALIBRATION_PACK_PRICE / MIN_CALIBRATION_PACK_VALUE,
        allow_inf_nan=False,
    )
    observed_at: str
    prev_pack_price: float | None = None
    min_pack_price: float | None = None
    max_pack_price: float | None = None
    sample_count: int = 1
    price_delta: float | None = None
    is_historical_low: bool = False
    price_trend_label: str = ""


class PriceRadarItem(BaseModel):
    ingredient_name: str
    signal_type: Literal["calibrated_drop", "calibrated_low", "seasonal_value"]
    signal_badge: str
    current_pack_price: float
    pack_label: str
    unit_price_label: str
    reference_high_price: float
    drop_amount: float
    drop_percent: int
    cheapest_platform_id: str | None = None
    cheapest_platform_name: str = ""
    is_calibrated: bool = False
    trend_points: list[float] = Field(default_factory=list)
    recommended_recipe_ids: list[str] = Field(default_factory=list)
    recommended_recipe_names: list[str] = Field(default_factory=list)
    tip: str = ""


class PriceRadarResponse(BaseModel):
    city: str
    month: int
    calibrated_count: int
    items: list[PriceRadarItem] = Field(default_factory=list)
    disclaimer: str = "实测降价来自您的个人校准记录，当季低价风向为同城多平台参考价与包装估算，以各买菜小程序实时结算页为准。"


PriceCalibrationRequest = PriceObservationCreate
PriceCalibrationResponse = PriceObservation


class BatchPriceCalibrationRequest(BaseModel):
    items: list[PriceCalibrationRequest] = Field(..., min_length=1, max_length=40)


class BatchPriceCalibrationResponse(BaseModel):
    calibrated_count: int
    items: list[PriceCalibrationResponse]


class ReceiptParseRequest(BaseModel):
    text: Annotated[_NonBlankString, Field(max_length=10000)]
    platform_id: PricePlatformId | None = None
    auto_save: bool = True


class ReceiptParseResponse(BaseModel):
    platform_id: PricePlatformId
    parsed: list[PriceObservationCreate]
    saved: list[PriceObservation]
    message: str


class DishIngredientCost(BaseModel):
    ingredient_id: str
    name: str
    amount: float
    unit: str
    usage_cost: float
    pack_label: str = ""
    pack_cost: float = 0.0
    in_fridge: bool = False
    price_source: PriceSource = "reference_estimate"


class DishCostBreakdown(BaseModel):
    recipe_id: str
    dish_name: str
    servings: int
    usage_cost: float
    checkout_cost: float
    fridge_saved: float = 0.0
    calibrated_items_count: int = 0
    ingredients: list[DishIngredientCost] = Field(default_factory=list)


class PlatformDishQuote(BaseModel):
    recipe_id: str
    dish_name: str
    estimated_usage_cost: float
    estimated_checkout_cost: float


class MergedGroceryItem(BaseModel):
    ingredient_id: str
    name: str
    category: str
    total_amount: float
    unit: str
    is_pantry_staple: bool
    is_optional: bool
    in_fridge: bool = False
    fridge_deducted_amount: float = 0.0
    used_in_dishes: list[str]
    dish_buy_amounts: dict[str, float] = Field(default_factory=dict)
    substitutes: list[str]
    estimated_cost: float
    search_keyword: str
    substituted_from: str = ""
    unit_price_ref: float = 0.0
    unit_price_per_500g: float = 0.0
    unit_price_label: str = ""
    platform_unit_prices_per_500g: dict[PricePlatformId, float] = Field(default_factory=dict)
    aisle_id: str = "pantry_other"
    aisle_label: str = "🧂 粮油调料"
    aisle_order: int = 5
    price_source: PriceSource = "reference_estimate"
    pack_size: float = 0.0
    pack_unit: str = ""
    pack_label: str = ""
    packs_needed: int = 0
    estimated_pack_cost: float = 0.0
    platform_pack_prices: dict[PricePlatformId, float] = Field(default_factory=dict)
    platform_pack_costs: dict[PricePlatformId, float] = Field(default_factory=dict)
    next_day_pack_cost: float = 0.0
    cheapest_platform_id: str | None = None
    cheapest_platform_name: str = ""
    cheapest_pack_price: float = Field(default=0.0, description="已覆盖即时达平台的最低整包装总价")
    max_pack_price: float = Field(default=0.0, description="已覆盖即时达平台的最高整包装总价")
    prev_pack_price: float | None = None
    price_delta: float | None = None
    is_historical_low: bool = False
    price_trend_label: str = ""
    seasonal_tag: str = ""
    shelf_life_days: int = 4
    storage_tip: str = ""
    buy_batch: BuyBatchId = Field(default="buy_now", description="最早需要购买的批次，各批数量见 procurement_batches.items")
    _platform_packs: dict[PricePlatformId, tuple[str, int]] = PrivateAttr(default_factory=dict)


class ProcurementBatchItem(BaseModel):
    ingredient_id: str
    name: str
    amount: float
    unit: str
    packs_needed: int
    estimated_pack_cost: float


class ProcurementBatch(BaseModel):
    batch_id: BuyBatchId
    title: str
    subtitle: str = ""
    item_names: list[str] = Field(default_factory=list)
    items: list[ProcurementBatchItem] = Field(default_factory=list)
    estimated_checkout_total: float = 0.0
    recommended_channel_hint: str = ""


class FreeShippingFiller(BaseModel):
    name: str
    search_keyword: str
    pack_label: str
    estimated_price: float
    fee_saved: float
    net_extra_cost: float
    reason: str = ""


class PlatformRelayConfig(BaseModel):
    platform_id: ShoppingPlatformId
    platform_name: str
    jump_mode: PlatformJumpMode
    wx_app_id: str | None = None
    wx_path: str | None = None
    delivery_threshold: float
    base_delivery_fee: float
    estimated_basket_total: float
    estimated_payable_total: float
    free_shipping_gap: float = 0.0
    relay_instruction: str
    estimated_checkout_basket_total: float = 0.0
    estimated_checkout_payable_total: float = 0.0
    checkout_free_shipping_gap: float = 0.0
    pricing_mode: Literal["reference_estimate", "mixed_calibrated", "affiliate_api"] = "reference_estimate"
    calibrated_item_count: int = 0
    total_buy_item_count: int = 0
    dish_quotes: list[PlatformDishQuote] = Field(default_factory=list)
    is_covered_in_city: bool = True
    covers_full_order: bool = True
    is_disabled: bool = False
    is_preferred: bool = False
    coverage_note: str = ""
    estimated_delivery_minutes: int = 35
    fulfillment_mode: FulfillmentMode = "instant"
    delivery_eta_label: str = ""
    promo_tag: str = ""
    filler_suggestions: list[str] = Field(default_factory=list)
    smart_fillers: list[FreeShippingFiller] = Field(default_factory=list)
    savings_vs_highest: float = 0.0
    member_benefit_applied: bool = False
    coupon_discount_amount: float = 0.0
    benefit_summary: str = ""


class SplitOrderLeg(BaseModel):
    platform_id: ShoppingPlatformId = "xiaoxiang"
    platform_name: str = ""
    jump_mode: PlatformJumpMode = "wx_miniprogram"
    wx_app_id: str | None = None
    wx_path: str | None = None
    item_names: list[str] = Field(default_factory=list)
    clipboard_text: str = ""
    estimated_checkout_basket_total: float = 0.0
    delivery_fee: float = 0.0
    estimated_checkout_payable_total: float = 0.0
    free_shipping_gap: float = 0.0
    relay_instruction: str = ""
    _pack_count: int = PrivateAttr(default=0)


class BestBuyStrategy(BaseModel):
    recommended_mode: Literal["single_platform", "split_order"] = "single_platform"
    headline: str = ""
    reason: str = ""
    best_single_platform_id: ShoppingPlatformId | None = None
    best_single_platform_name: str = ""
    best_single_payable_total: float = 0.0
    highest_single_payable_total: float = 0.0
    savings_vs_highest: float = 0.0
    split_total_payable: float = 0.0
    split_saves_vs_single: float = 0.0
    split_legs: list[SplitOrderLeg] = Field(default_factory=list)
    next_day_platform_id: ShoppingPlatformId | None = None
    next_day_platform_name: str = ""
    next_day_payable_total: float = 0.0
    next_day_extra_savings: float = 0.0


_SubstitutionName = Annotated[str, StringConstraints(min_length=1, max_length=40, pattern=r"\S")]
_MAX_GROCERY_RECIPES = 60


class GroceryListRequest(BaseModel):
    recipe_ids: list[str] = Field(max_length=_MAX_GROCERY_RECIPES)
    menu_id: str | None = None
    ready_to_cook_recipe_ids: list[str] = Field(default_factory=list)
    servings: int = Field(default=2, ge=1, le=8)
    plan_days: int = Field(default=1, ge=1, le=7)
    recipe_day_map: dict[str, Annotated[int, Field(strict=True, ge=1, le=7)]] = Field(default_factory=dict, max_length=_MAX_GROCERY_RECIPES)
    recipe_days: list[Annotated[int, Field(strict=True, ge=1, le=7)]] | None = Field(default=None, max_length=_MAX_GROCERY_RECIPES)
    exclude_pantry_staples: bool = True
    include_next_day: bool = True
    disabled_platforms: list[ShoppingPlatformId] = Field(default_factory=list)
    preferred_platforms: list[ShoppingPlatformId] = Field(default_factory=list)
    member_platforms: list[ShoppingPlatformId] = Field(default_factory=list)
    platform_coupons: dict[ShoppingPlatformId, _PlatformCouponAmount] = Field(default_factory=dict)
    pantry_ingredients: list[str] = Field(default_factory=list, description="冰箱已有食材自动标记免买")
    excluded_ingredient_ids: list[str] = Field(default_factory=list)
    ingredient_substitutions: dict[_SubstitutionName, _SubstitutionName] = Field(default_factory=dict, max_length=20)
    lunchbox_only: bool = False
    city_tier_factor: float = Field(default=1.0, ge=0.7, le=1.5)
    city: str | None = None
    poi_name: str | None = None
    district: str | None = None
    lat: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_recipe_days(self) -> GroceryListRequest:
        if self.recipe_days is not None and len(self.recipe_days) != len(self.recipe_ids):
            raise ValueError("recipe_days length must match recipe_ids")
        return self


class MealBudgetOptimizeRequest(GroceryListRequest):
    recipe_ids: list[str] = Field(..., min_length=1, max_length=12)
    max_swaps: int = Field(default=2, ge=1, le=3)
    target_budget: float | None = Field(default=None, gt=0, le=2000, allow_inf_nan=False)
    include_next_day: bool = False


class MealBudgetSwapItem(BaseModel):
    from_recipe_id: str
    from_name: str
    to_recipe_id: str
    to_name: str
    to_cuisine: str = ""
    to_total_minutes: int = 0
    shared_ingredients: list[str] = Field(default_factory=list)
    swap_reason: str = ""


class MealBudgetOptimizeResponse(BaseModel):
    city: str
    servings: int
    current_recipe_ids: list[str]
    optimized_recipe_ids: list[str]
    current_payable_total: float
    optimized_payable_total: float
    estimated_savings: float
    savings_percent: int
    current_pack_count: int
    optimized_pack_count: int
    packs_saved: int
    current_best_platform_name: str = ""
    optimized_best_platform_name: str = ""
    shared_ingredients_reused: list[str] = Field(default_factory=list)
    swaps: list[MealBudgetSwapItem] = Field(default_factory=list)
    already_optimal: bool = False
    summary_note: str = ""


class WetMarketBenchmark(BaseModel):
    loose_weight_total: float = 0.0
    best_instant_payable_total: float = 0.0
    saves_vs_best_instant: float = 0.0
    worth_walking: bool = False
    advice: str = ""
    tip: str = "菜市场按实际用量散称，免凑整盒与运费，适合鲜肉与绿叶菜现买现做。"


class FrequentGroceryItem(BaseModel):
    ingredient_name: str
    aisle_id: str
    aisle_label: str
    frequency_count: int = 1
    in_fridge_now: bool = False
    fridge_quantity_hint: str = ""
    restock_priority: Literal["restock_now", "running_low", "stocked"] = "restock_now"
    restock_badge: str = "🔁 建议补货"
    pack_label: str = ""
    cheapest_platform_id: str | None = None
    cheapest_platform_name: str = ""
    estimated_pack_price: float = 0.0
    unit_price_label: str = ""
    search_keyword: str = ""
    source_hint: str = ""


class FrequentGroceryResponse(BaseModel):
    city: str
    personalized: bool = False
    restock_count: int = 0
    items: list[FrequentGroceryItem] = Field(default_factory=list)
    disclaimer: str = "补货建议结合您的历史做菜、收藏与冰箱库存生成，参考价以各买菜小程序实时结算页为准。"


class GroceryListResponse(BaseModel):
    servings: int
    items: list[MergedGroceryItem]
    pantry_staples_folded: list[MergedGroceryItem]
    ready_to_cook_items: list[ReadyToCookOption]
    clipboard_summary_text: str
    share_battle_report_text: str = ""
    estimated_ingredients_total: float
    saved_by_fridge_amount: float = 0.0
    applied_substitutions_savings: float = 0.0
    platform_quotes: list[PlatformRelayConfig]
    estimated_checkout_total: float = 0.0
    dish_cost_breakdowns: list[DishCostBreakdown] = Field(default_factory=list)
    calibrated_items_count: int = 0
    pricing_disclaimer: str = "当前为参考价与零售包装规格估算；录入买菜小票/实测价后自动切换为实测校准价。"
    location_summary: str = ""
    market_index_note: str = ""
    best_buy_strategy: BestBuyStrategy = Field(default_factory=BestBuyStrategy)
    takeout_comparison: TakeoutComparison | None = None
    procurement_batches: list[ProcurementBatch] = Field(default_factory=list)
    wet_market_benchmark: WetMarketBenchmark | None = None


class DishCompareRequest(BaseModel):
    servings: int = Field(default=2, ge=1, le=8)
    menu_id: str | None = None
    menu_recipe_ids: list[str] = Field(default_factory=list, max_length=40)
    city: str | None = None
    poi_name: str | None = None
    district: str | None = None
    lat: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    city_tier_factor: float = Field(default=1.0, ge=0.7, le=1.5)
    disabled_platforms: list[ShoppingPlatformId] = Field(default_factory=list)
    preferred_platforms: list[ShoppingPlatformId] = Field(default_factory=list)
    member_platforms: list[ShoppingPlatformId] = Field(default_factory=list)
    platform_coupons: dict[ShoppingPlatformId, _PlatformCouponAmount] = Field(default_factory=dict)


class DishPlatformCompareItem(BaseModel):
    platform_id: ShoppingPlatformId
    platform_name: str
    is_covered_in_city: bool = True
    is_disabled: bool = False
    is_preferred: bool = False
    coverage_note: str = ""
    estimated_delivery_minutes: int = 35
    fulfillment_mode: FulfillmentMode = "instant"
    delivery_eta_label: str = ""
    promo_tag: str = ""
    estimated_usage_cost: float = 0.0
    estimated_checkout_cost: float = 0.0
    estimated_payable_total: float = 0.0
    savings_vs_highest: float = 0.0
    member_benefit_applied: bool = False
    coupon_discount_amount: float = 0.0
    benefit_summary: str = ""
    jump_mode: PlatformJumpMode
    wx_app_id: str | None = None
    wx_path: str | None = None
    relay_instruction: str = ""
    clipboard_text: str = ""


class SubstituteSavingsOption(BaseModel):
    from_ingredient_id: str
    from_name: str
    from_cost: float
    to_name: str
    to_cost: float
    estimated_savings: float
    similarity_pct: int = 88
    shared_in_menu: bool = False
    in_fridge: bool = False
    reason: str = ""
    search_keyword: str = ""


class DishCompareResponse(BaseModel):
    recipe_id: str
    dish_name: str
    servings: int
    city_name: str = "标准城市生活圈"
    value_score: float = 0.0
    value_label: str = ""
    cheapest_platform_id: ShoppingPlatformId | None = None
    cheapest_platform_name: str = ""
    cheapest_checkout_cost: float = 0.0
    highest_checkout_cost: float = 0.0
    savings_vs_highest: float = 0.0
    social_ratings: list[PlatformRecommendation] = Field(default_factory=list)
    platform_quotes: list[DishPlatformCompareItem] = Field(default_factory=list)
    substitute_options: list[SubstituteSavingsOption] = Field(default_factory=list)
    total_potential_substitute_savings: float = 0.0


class BudgetSwapOption(BaseModel):
    recipe_id: str
    name: str
    cuisine: str
    catalog_category: str
    total_minutes: int
    minutes_delta: int
    estimated_cost: float
    estimated_savings: float = Field(gt=0)
    savings_percent: int
    cheapest_platform_id: str | None = None
    cheapest_platform_name: str = ""
    value_score: float = 0.0
    social_rating: float = 0.0
    social_badge: str = ""
    swap_reason: str = ""
    dietary_tags: list[str] = Field(default_factory=list)


class BudgetSwapResponse(BaseModel):
    original_recipe_id: str
    original_name: str
    original_cost: float
    original_minutes: int
    city: str
    servings: int
    swaps: list[BudgetSwapOption] = Field(default_factory=list)
    fallback_note: str = ""


class CityProfile(BaseModel):
    code: str
    name: str
    region: str
    lat: float
    lng: float
    city_factor: float
    platform_multipliers: dict[str, float]
    strength_note: str


class LocationPOIItem(BaseModel):
    id: str
    name: str
    address: str = ""
    province: str = ""
    city: str = ""
    district: str = ""
    business_area: str = ""
    lat: float
    lng: float
    coord_system: str = "GCJ-02"
    source: str = "amap"


class NearbyMarketItem(BaseModel):
    id: str
    name: str
    address: str = ""
    district: str = ""
    city: str = ""
    distance_meters: int | None = None
    lat: float
    lng: float
    coord_system: str = "GCJ-02"
    market_type: str = "农贸菜市场"
    source: str = "amap_around"


class AMapConfigUpdate(BaseModel):
    api_key: str = ""


class AMapConfigStatus(BaseModel):
    has_api_key: bool
    masked_key: str = ""
    provider_mode: Literal["amap_official", "amap_compatible_poi"] = "amap_compatible_poi"


class LocationContextResponse(BaseModel):
    city_name: str
    district_name: str = ""
    region: str = ""
    lat: float | None = None
    lng: float | None = None
    city_factor: float = 1.0
    city_tier_factor: float = 1.0
    weather_temp_c: float | None = None
    apparent_temp_c: float | None = None
    weather_label: str = ""
    is_rainy_or_cold: bool = False
    season_tag: str = ""
    platform_multipliers: dict[str, float] = Field(default_factory=dict)
    delivery_weather_note: str = ""
    live_weather_source: str = "builtin"
    poi_name: str = ""
    street_name: str = ""
    formatted_address: str = ""
    adcode: str = ""
    coord_system: str = "GCJ-02"
    micro_area_factor: float = 1.0
    effective_price_factor: float = 1.0
    location_provider: str = "高德地图兼容定位"


class CategoryPlatformWinner(BaseModel):
    category_id: str
    category_label: str
    best_instant_platform_id: str
    best_instant_platform_name: str
    sample_items: list[str] = Field(default_factory=list)
    avg_unit_price_per_500g: float = 0.0
    next_day_savings_percent: int = 0
    tip: str = ""


class CityPlatformSummary(BaseModel):
    platform_id: str
    platform_name: str
    fulfillment_mode: str
    is_covered_in_city: bool
    free_shipping_threshold: float
    delivery_fee: float
    delivery_eta_label: str
    strength_tag: str = ""


class CityPriceIndexResponse(BaseModel):
    city: str
    district: str = ""
    poi_name: str = ""
    price_index: int
    index_label: str
    combined_factor: float
    covered_instant_count: int
    platforms: list[CityPlatformSummary] = Field(default_factory=list)
    category_winners: list[CategoryPlatformWinner] = Field(default_factory=list)
    mix_match_strategy: str = ""
    disclaimer: str = "同城菜价指数与品类省钱攻略基于平台参考价与覆盖信息估算，以各买菜小程序实时结算页为准。"


class MarketBenchmarkItem(BaseModel):
    commodity_code: str
    commodity_name: str
    category: str
    latest_price: float
    unit: str
    change_pct: float
    price_multiplier: float
    source: str
    observed_at: str


class SyncDataRequest(BaseModel):
    sync_recipes: bool = True
    max_recipes: int = Field(default=1150, ge=6, le=2500)
    categories: list[str] | None = None
    sync_market: bool = True
    sources: list[str] | None = None


class DynamicDataStatus(BaseModel):
    total_recipes: int
    seed_recipes: int
    synced_oss_recipes: int
    private_recipes: int
    category_counts: dict[str, int]
    source_counts: dict[str, int] = Field(default_factory=dict)
    last_recipe_sync_at: str | None = None
    market_benchmarks: list[MarketBenchmarkItem] = Field(default_factory=list)
    cpi_yoy_pct: float | None = None
    cpi_period: str | None = None
    last_market_sync_at: str | None = None


class DynamicSyncResponse(BaseModel):
    synced_recipes_added_or_updated: int
    total_recipes: int
    market_items_updated: int
    message: str
    status: DynamicDataStatus


class AgentCartItem(BaseModel):
    ingredient_id: str
    name: str
    search_keyword: str
    required_amount: float
    unit: str
    pack_label: str
    packs_needed: int
    max_acceptable_pack_price: float
    substitutes: list[str] = Field(default_factory=list)
    used_in_dishes: list[str] = Field(default_factory=list)


class AgentCartTaskRequest(GroceryListRequest):
    target_platform: ShoppingPlatformId = "xiaoxiang"
    price_tolerance_ratio: float = Field(default=1.25, gt=0, allow_inf_nan=False)


class AgentCartTaskExport(BaseModel):
    schema_version: Literal["wanfan-local-cart-agent/v1"] = "wanfan-local-cart-agent/v1"
    usage_scope: Literal["personal_self_use_only"] = "personal_self_use_only"
    target_platform: ShoppingPlatformId
    platform_name: str
    servings: int
    stop_before_payment: Literal[True] = True
    safety_notice: str
    estimated_checkout_payable_total: float
    items: list[AgentCartItem]
    ready_to_cook_items: list[ReadyToCookOption] = Field(default_factory=list)


# ==================== 我的冰箱库存管理契约 ====================

FridgeCategory = Literal["蔬果生鲜", "肉禽海鲜", "蛋奶豆品", "熟食冷冻"]


class GroceryCheckinItem(BaseModel):
    name: _NonBlankString = Field(max_length=40)
    amount: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    unit: str = Field(default="份", max_length=10)
    category: FridgeCategory | None = None


class GroceryCheckinRequest(BaseModel):
    menu_id: str | None = None
    nickname: str | None = None
    items: list[GroceryCheckinItem] = Field(min_length=1, max_length=50)


class FridgeItemCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    amount: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    unit: str = Field(default="份", max_length=10)
    category: FridgeCategory | None = None
    stored_at: str | None = Field(default=None, description="存入日期 YYYY-MM-DD，默认今天")
    shelf_life_days: int | None = Field(default=None, ge=1, le=180)
    menu_id: str | None = None
    nickname: str | None = None


class FridgeItemPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    amount: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    expected_amount: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    expected_version: int | None = Field(default=None, ge=1)
    expected_unit: str | None = None
    unit: str | None = Field(default=None, max_length=10)
    category: FridgeCategory | None = None
    stored_at: str | None = None
    shelf_life_days: int | None = Field(default=None, ge=1, le=180)
    menu_id: str | None = None
    nickname: str | None = None


class FridgeItem(BaseModel):
    id: int
    name: str
    category: FridgeCategory
    amount: float
    unit: str
    stored_at: str
    shelf_life_days: int
    days_stored: int
    days_left: int
    freshness: Literal["urgent", "soon", "fresh"]
    menu_id: str | None = None
    added_by_openid: str = ""
    added_by_name: str = ""
    version: int = 1


class FridgeBatchUpsertRequest(BaseModel):
    items: list[FridgeItemCreate] = Field(min_length=1, max_length=30)


class FridgeBatchUpsertResponse(BaseModel):
    added_count: int
    items: list[FridgeItem]


class FridgeTextParseRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500, description="如: 昨天买的嫩豆腐1盒，番茄3颗，五花肉300g")
    menu_id: str | None = None
    nickname: str | None = None


class FridgeScanImageRequest(BaseModel):
    image_base64: str | None = Field(default=None, max_length=8_000_000)
    note: str = ""
    auto_save: bool = True
    menu_id: str | None = None
    nickname: str | None = None


class FridgeBatchResponse(BaseModel):
    added: list[FridgeItem]
    items: list[FridgeItem]
    dispatch_mode: Literal["live_llm", "smart_fallback", "rule_parser"] = "rule_parser"
    message: str = ""


MAX_COOKING_LOG_COST = 100_000


class FridgeDeductionItem(BaseModel):
    item_id: int = Field(gt=0)
    deduct_amount: float = Field(gt=0, allow_inf_nan=False)
    expected_amount: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    expected_version: int | None = Field(default=None, ge=1)
    expected_unit: str | None = None


class CookingLogBase(BaseModel):
    servings: int = Field(default=2, ge=1, le=8)
    dish_names: list[str] = Field(..., min_length=1)
    recipe_ids: list[str] = Field(default_factory=list)
    total_cost: float = Field(default=0.0, ge=0.0, le=MAX_COOKING_LOG_COST, allow_inf_nan=False)
    total_calories: int = Field(default=0, ge=0)
    rating: int = Field(default=5, ge=1, le=5)
    note: str = ""
    consume_fridge: bool = True
    menu_id: str | None = None


class CookingLogCreate(CookingLogBase):
    client_request_id: str | None = Field(default=None, max_length=128)
    fridge_deductions: list[FridgeDeductionItem] | None = None


class CookingLog(CookingLogBase):
    id: int
    created_at: str


class SavingsBadge(BaseModel):
    id: str
    icon: str
    title: str
    desc: str
    unlocked: bool
    progress_text: str = ""


class CookingLogSummary(BaseModel):
    total_meals: int
    total_spent: float
    estimated_takeout_saved: float
    avg_calories_per_meal: int
    logs: list[CookingLog]
    rank_title: str = "精打细算新手"
    calibrated_prices_count: int = 0
    fridge_items_count: int = 0
    share_summary_text: str = ""
    badges: list[SavingsBadge] = Field(default_factory=list)


class DailySavingsPoint(BaseModel):
    date: str
    label: str
    meals: int = 0
    self_cook_cost: float = 0.0
    estimated_takeout_cost: float = 0.0
    saved_amount: float = 0.0


class TopCookedDish(BaseModel):
    dish_name: str
    count: int
    avg_rating: float = 5.0


class SavingsReportResponse(BaseModel):
    days: int = 7
    weekly_meals: int = 0
    weekly_spent: float = 0.0
    weekly_saved: float = 0.0
    monthly_meals: int = 0
    monthly_spent: float = 0.0
    monthly_saved: float = 0.0
    avg_cost_per_meal: float = 0.0
    fun_headline: str = ""
    daily_points: list[DailySavingsPoint] = Field(default_factory=list)
    top_cooked_dishes: list[TopCookedDish] = Field(default_factory=list)


# ==================== 大模型统一调度网关契约 ====================

class LLMProviderPreset(BaseModel):
    provider_id: str
    name: str
    base_url: str
    default_fast_model: str
    default_vision_model: str


class LLMConfigUpdate(BaseModel):
    provider_id: str = "deepseek"
    base_url: str | None = None
    fast_model: str | None = None
    api_key: str | None = None


class LLMConfigStatus(BaseModel):
    active_provider: str
    base_url: str
    fast_model: str
    vision_model: str
    has_api_key: bool
    dispatch_mode: Literal["live_llm", "smart_fallback"]
    available_providers: list[LLMProviderPreset]


class AIInspireRequest(BaseModel):
    prompt: str = Field(..., min_length=2, max_length=500, description="用户一句话自然语言点菜需求")
    city_tier_factor: FiniteFloat = 1.0
    menu_id: str | None = None
    city: str | None = None
    poi_name: str | None = None
    district: str | None = None
    lat: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    member_platforms: list[ShoppingPlatformId] = Field(default_factory=list)
    platform_coupons: dict[ShoppingPlatformId, _PlatformCouponAmount] = Field(default_factory=dict)


class AIInspireResponse(BaseModel):
    chef_message: str
    parsed_request: MealPlanRequest
    plan: MealPlanResponse
    provider_used: str
    dispatch_mode: Literal["live_llm", "smart_fallback", "cache_hit"]
    latency_ms: float
    preferred_platform_id: ShoppingPlatformId | None = None
    preferred_platform_name: str = ""
    estimated_best_platform_summary: str = ""


class AIFridgeRecipeRequest(BaseModel):
    ingredients: list[str] = Field(..., min_length=1)
    servings: int = Field(default=2, ge=1, le=8)
    taste_hint: str = "家常快手"
    save_to_private: bool = False


class AIFridgeRecipeResponse(BaseModel):
    chef_tip: str
    dish: PlannedDish
    provider_used: str
    dispatch_mode: Literal["live_llm", "smart_fallback", "cache_hit"]
    latency_ms: float


class AIChefAskRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=400)
    context_dishes: list[str] = Field(default_factory=list)


class AIChefAskResponse(BaseModel):
    answer: str
    quick_tips: list[str]
    provider_used: str
    dispatch_mode: Literal["live_llm", "smart_fallback", "cache_hit"]
    latency_ms: float


class RuntimeMetrics(BaseModel):
    status: str = "healthy"
    uptime_seconds: float
    total_requests: int
    error_requests: int
    avg_latency_ms: float
    recipe_count: int
    cooking_logs_count: int
    llm_stats: dict[str, int | str | float]
