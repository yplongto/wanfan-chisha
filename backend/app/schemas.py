from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class DishCategory(str, Enum):
    MEAT = "meat"
    MIXED = "mixed"
    VEG = "veg"
    SOUP = "soup"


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


class IngredientItem(BaseModel):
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
    step_no: int
    phase: StepPhase
    instruction: str
    duration_minutes: float = Field(default=2.0, gt=0)
    is_marinate: bool = False
    timer_seconds: int | None = None


class ReadyToCookOption(BaseModel):
    sku_keyword: str
    estimated_price: float = Field(..., gt=0)
    platforms: list[str] = Field(default_factory=lambda: ["小象超市", "叮咚买菜", "盒马鲜生"])
    saves_minutes: int = 10


class Recipe(BaseModel):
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


class ScaledIngredient(IngredientItem):
    scaled_amount: float
    estimated_cost: float
    in_fridge: bool = False


class PlannedDish(BaseModel):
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
    ingredients: list[ScaledIngredient]
    steps: list[CookingStep]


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
    budget_per_meal: float = Field(default=65.0, gt=0)
    excluded_ingredients: list[str] = Field(default_factory=list)
    liked_recipe_ids: list[str] = Field(default_factory=list)
    pantry_ingredients: list[str] = Field(default_factory=list, description="冰箱现有食材名称列表")
    city_factor: float = Field(default=1.0, ge=0.7, le=1.5)
    city_name: str = "标准城市生活圈"


class MealPlanRequest(BaseModel):
    preset_id: str | None = None
    mode: PlanMode = PlanMode.DAILY
    days: int = Field(default=1, ge=1, le=7)
    servings: int = Field(default=2, ge=1, le=8)
    meat_ratio: float = Field(default=0.5, ge=0.0, le=1.0)
    max_prep_complexity: int = Field(default=3, ge=1, le=5)
    max_cook_complexity: int = Field(default=3, ge=1, le=5)
    min_taste_score: float = Field(default=4.2, ge=1.0, le=5.0)
    budget_per_meal: float | None = Field(default=65.0, gt=0)
    lunchbox_only: bool = False
    pantry_ingredients: list[str] = Field(default_factory=list, description="优先消耗的冰箱现有食材")
    preferred_flavors: list[str] = Field(default_factory=list)
    liked_recipe_ids: list[str] = Field(default_factory=list)
    excluded_ingredients: list[str] = Field(default_factory=list)
    city_tier_factor: float = Field(default=1.0, ge=0.7, le=1.5)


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


class MealPlanResponse(BaseModel):
    servings: int
    mode: PlanMode
    applied_preset: str | None = None
    days: list[DailyMealPlan]
    total_estimated_cost: float


class SwapDishRequest(BaseModel):
    current_recipe_id: str
    exclude_recipe_ids: list[str] = Field(default_factory=list)
    target_category: DishCategory | None = None
    servings: int = Field(default=2, ge=1, le=8)
    max_prep_complexity: int = Field(default=4, ge=1, le=5)
    max_cook_complexity: int = Field(default=4, ge=1, le=5)
    lunchbox_only: bool = False
    pantry_ingredients: list[str] = Field(default_factory=list)
    preferred_flavors: list[str] = Field(default_factory=list)
    excluded_ingredients: list[str] = Field(default_factory=list)
    city_tier_factor: float = 1.0


class TimelineRequest(BaseModel):
    recipe_ids: list[str] = Field(..., min_length=1)
    servings: int = Field(default=2, ge=1, le=8)
    ready_to_cook_recipe_ids: list[str] = Field(default_factory=list)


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
    substitutes: list[str]
    estimated_cost: float
    search_keyword: str


class PlatformRelayConfig(BaseModel):
    platform_id: Literal["xiaoxiang", "dingdong", "hema"]
    platform_name: str
    jump_mode: Literal["wx_miniprogram", "app_scheme_or_clipboard"]
    wx_app_id: str | None = None
    wx_path: str | None = None
    delivery_threshold: float
    base_delivery_fee: float
    estimated_basket_total: float
    estimated_payable_total: float
    free_shipping_gap: float = 0.0
    relay_instruction: str


class GroceryListRequest(BaseModel):
    recipe_ids: list[str]
    ready_to_cook_recipe_ids: list[str] = Field(default_factory=list)
    servings: int = Field(default=2, ge=1, le=8)
    exclude_pantry_staples: bool = True
    pantry_ingredients: list[str] = Field(default_factory=list, description="冰箱已有食材自动标记免买")
    excluded_ingredient_ids: list[str] = Field(default_factory=list)
    city_tier_factor: float = Field(default=1.0, ge=0.7, le=1.5)


class GroceryListResponse(BaseModel):
    servings: int
    items: list[MergedGroceryItem]
    pantry_staples_folded: list[MergedGroceryItem]
    ready_to_cook_items: list[ReadyToCookOption]
    clipboard_summary_text: str
    estimated_ingredients_total: float
    saved_by_fridge_amount: float = 0.0
    platform_quotes: list[PlatformRelayConfig]


# ==================== 我的冰箱库存管理契约 ====================

FridgeCategory = Literal["蔬果生鲜", "肉禽海鲜", "蛋奶豆品", "熟食冷冻"]


class FridgeItemCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    amount: float = Field(default=1.0, gt=0)
    unit: str = Field(default="份", max_length=10)
    category: FridgeCategory | None = None
    stored_at: str | None = Field(default=None, description="存入日期 YYYY-MM-DD，默认今天")
    shelf_life_days: int | None = Field(default=None, ge=1, le=180)


class FridgeItemPatch(BaseModel):
    amount: float | None = Field(default=None, ge=0)
    stored_at: str | None = None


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


class FridgeTextParseRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500, description="如: 昨天买的嫩豆腐1盒，番茄3颗，五花肉300g")


class FridgeScanImageRequest(BaseModel):
    image_base64: str | None = None
    note: str = ""
    auto_save: bool = True


class FridgeBatchResponse(BaseModel):
    added: list[FridgeItem]
    items: list[FridgeItem]
    dispatch_mode: Literal["live_llm", "smart_fallback", "rule_parser"] = "rule_parser"
    message: str = ""


class CookingLogCreate(BaseModel):
    servings: int = Field(default=2, ge=1, le=8)
    dish_names: list[str] = Field(..., min_length=1)
    recipe_ids: list[str] = Field(default_factory=list)
    total_cost: float = Field(default=0.0, ge=0.0)
    total_calories: int = Field(default=0, ge=0)
    rating: int = Field(default=5, ge=1, le=5)
    note: str = ""
    consume_fridge: bool = True


class CookingLog(CookingLogCreate):
    id: int
    created_at: str


class CookingLogSummary(BaseModel):
    total_meals: int
    total_spent: float
    estimated_takeout_saved: float
    avg_calories_per_meal: int
    logs: list[CookingLog]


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
    city_tier_factor: float = 1.0


class AIInspireResponse(BaseModel):
    chef_message: str
    parsed_request: MealPlanRequest
    plan: MealPlanResponse
    provider_used: str
    dispatch_mode: Literal["live_llm", "smart_fallback", "cache_hit"]
    latency_ms: float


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
