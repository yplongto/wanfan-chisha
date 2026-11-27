/**
 * 晚饭吃啥 V1.0 全栈契约类型定义
 * 100% 严格对齐 backend/app/schemas.py
 */

export type DishCategory = 'meat' | 'mixed' | 'veg' | 'soup'
export type ScalingType = 'linear' | 'step' | 'log'
export type StepPhase = 'prep' | 'parallel_cook' | 'active_fry'
export type SourceType = 'oss' | 'private'
export type PlanMode = 'daily' | 'weekly'
export type IngredientCategory =
  | '肉禽蛋'
  | '水产海鲜'
  | '新鲜蔬菜'
  | '豆制品与菌菇'
  | '厨房常备调料'

export interface IngredientItem {
  ingredient_id: string
  name: string
  category: IngredientCategory
  amount: number
  unit: string
  scaling_type: ScalingType
  is_optional: boolean
  is_pantry_staple: boolean
  substitutes: string[]
  ref_price_per_unit: number
}

export interface CookingStep {
  step_no: number
  phase: StepPhase
  instruction: string
  duration_minutes: number
  is_marinate: boolean
  timer_seconds: number | null
}

export interface ReadyToCookOption {
  sku_keyword: string
  estimated_price: number
  platforms: string[]
  saves_minutes: number
}

export interface ScaledIngredient extends IngredientItem {
  scaled_amount: number
  estimated_cost: number
  in_fridge: boolean
}

export interface PlannedDish {
  recipe_id: string
  name: string
  cuisine: string
  category: DishCategory
  source_type: SourceType
  taste_score: number
  prep_complexity: number
  cook_complexity: number
  lunchbox_friendly: boolean
  flavor_tags: string[]
  servings: number
  estimated_dish_cost: number
  total_calories: number
  total_time_minutes: number
  use_ready_to_cook: boolean
  ready_to_cook: ReadyToCookOption | null
  wok_warning: string | null
  family_tip: string | null
  tips: string | null
  fridge_matched_items: string[]
  ingredients: ScaledIngredient[]
  steps: CookingStep[]
}

export interface ScenePreset {
  id: string
  name: string
  icon: string
  tagline: string
  servings: number
  meat_ratio: number
  max_prep_complexity: number
  max_cook_complexity: number
  budget_per_meal: number
  lunchbox_only: boolean
  preferred_flavors: string[]
}

export interface UserPreferences {
  default_servings: number
  meat_ratio: number
  max_complexity: number
  budget_per_meal: number
  excluded_ingredients: string[]
  liked_recipe_ids: string[]
  pantry_ingredients: string[]
  city_factor: number
  city_name: string
}

export interface MealPlanRequest {
  preset_id?: string | null
  mode?: PlanMode
  days?: number
  servings?: number
  meat_ratio?: number
  max_prep_complexity?: number
  max_cook_complexity?: number
  min_taste_score?: number
  budget_per_meal?: number | null
  lunchbox_only?: boolean
  pantry_ingredients?: string[]
  preferred_flavors?: string[]
  liked_recipe_ids?: string[]
  excluded_ingredients?: string[]
  city_tier_factor?: number
}

export interface DailyMealPlan {
  day_index: number
  day_label: string
  dishes: PlannedDish[]
  total_estimated_cost: number
  cost_per_person: number
  total_calories: number
  calories_per_person: number
  serial_time_minutes: number
  orchestrated_time_minutes: number
  fridge_hits: string[]
}

export interface MealPlanResponse {
  servings: number
  mode: PlanMode
  applied_preset: string | null
  days: DailyMealPlan[]
  total_estimated_cost: number
}

export interface SwapDishRequest {
  current_recipe_id: string
  exclude_recipe_ids?: string[]
  target_category?: DishCategory | null
  servings?: number
  max_prep_complexity?: number
  max_cook_complexity?: number
  lunchbox_only?: boolean
  pantry_ingredients?: string[]
  preferred_flavors?: string[]
  excluded_ingredients?: string[]
  city_tier_factor?: number
}

export interface TimelineRequest {
  recipe_ids: string[]
  servings: number
  ready_to_cook_recipe_ids?: string[]
}

export interface TimelineNode {
  order: number
  start_minute: number
  end_minute: number
  phase: StepPhase
  phase_label: string
  recipe_id: string
  dish_name: string
  action: string
  parallel_hint: string | null
  timer_seconds: number | null
}

export interface OrchestratedTimelineResponse {
  servings: number
  dish_count: number
  serial_total_minutes: number
  orchestrated_total_minutes: number
  saved_minutes: number
  keep_screen_on_recommended: boolean
  nodes: TimelineNode[]
}

export interface MergedGroceryItem {
  ingredient_id: string
  name: string
  category: string
  total_amount: number
  unit: string
  is_pantry_staple: boolean
  is_optional: boolean
  in_fridge: boolean
  fridge_deducted_amount?: number
  used_in_dishes: string[]
  substitutes: string[]
  estimated_cost: number
  search_keyword: string
}

export type FridgeCategory = '蔬果生鲜' | '肉禽海鲜' | '蛋奶豆品' | '熟食冷冻'

export interface FridgeItemCreate {
  name: string
  amount?: number
  unit?: string
  category?: FridgeCategory | null
  stored_at?: string | null
  shelf_life_days?: number | null
}

export interface FridgeItem {
  id: number
  name: string
  category: FridgeCategory
  amount: number
  unit: string
  stored_at: string
  shelf_life_days: number
  days_stored: number
  days_left: number
  freshness: 'urgent' | 'soon' | 'fresh'
}

export interface FridgeBatchResponse {
  added: FridgeItem[]
  items: FridgeItem[]
  dispatch_mode: 'live_llm' | 'smart_fallback' | 'rule_parser'
  message: string
}

export interface PlatformRelayConfig {
  platform_id: 'xiaoxiang' | 'dingdong' | 'hema'
  platform_name: string
  jump_mode: 'wx_miniprogram' | 'app_scheme_or_clipboard'
  wx_app_id: string | null
  wx_path: string | null
  delivery_threshold: number
  base_delivery_fee: number
  estimated_basket_total: number
  estimated_payable_total: number
  free_shipping_gap: number
  relay_instruction: string
}

export interface GroceryListRequest {
  recipe_ids: string[]
  ready_to_cook_recipe_ids?: string[]
  servings?: number
  exclude_pantry_staples?: boolean
  pantry_ingredients?: string[]
  excluded_ingredient_ids?: string[]
  city_tier_factor?: number
}

export interface GroceryListResponse {
  servings: number
  items: MergedGroceryItem[]
  pantry_staples_folded: MergedGroceryItem[]
  ready_to_cook_items: ReadyToCookOption[]
  clipboard_summary_text: string
  estimated_ingredients_total: number
  saved_by_fridge_amount: number
  platform_quotes: PlatformRelayConfig[]
}

export interface CookingLogCreate {
  servings: number
  dish_names: string[]
  recipe_ids?: string[]
  total_cost: number
  total_calories: number
  rating: number
  note?: string
  consume_fridge?: boolean
}

export interface CookingLog extends CookingLogCreate {
  id: number
  created_at: string
}

export interface CookingLogSummary {
  total_meals: number
  total_spent: number
  estimated_takeout_saved: number
  avg_calories_per_meal: number
  logs: CookingLog[]
}

export interface LLMProviderPreset {
  provider_id: string
  name: string
  base_url: string
  default_fast_model: string
  default_vision_model: string
}

export interface LLMConfigUpdate {
  provider_id: string
  base_url?: string | null
  fast_model?: string | null
  api_key?: string | null
}

export interface LLMConfigStatus {
  active_provider: string
  base_url: string
  fast_model: string
  vision_model: string
  has_api_key: boolean
  dispatch_mode: 'live_llm' | 'smart_fallback'
  available_providers: LLMProviderPreset[]
}

export interface AIInspireRequest {
  prompt: string
  city_tier_factor?: number
}

export interface AIInspireResponse {
  chef_message: string
  parsed_request: MealPlanRequest
  plan: MealPlanResponse
  provider_used: string
  dispatch_mode: 'live_llm' | 'smart_fallback' | 'cache_hit'
  latency_ms: number
}

export interface AIFridgeRecipeRequest {
  ingredients: string[]
  servings?: number
  taste_hint?: string
  save_to_private?: boolean
}

export interface AIFridgeRecipeResponse {
  chef_tip: string
  dish: PlannedDish
  provider_used: string
  dispatch_mode: 'live_llm' | 'smart_fallback' | 'cache_hit'
  latency_ms: number
}

export interface AIChefAskRequest {
  question: string
  context_dishes?: string[]
}

export interface AIChefAskResponse {
  answer: string
  quick_tips: string[]
  provider_used: string
  dispatch_mode: 'live_llm' | 'smart_fallback' | 'cache_hit'
  latency_ms: number
}

export interface RuntimeMetrics {
  status: string
  uptime_seconds: number
  total_requests: number
  error_requests: number
  avg_latency_ms: number
  recipe_count: number
  cooking_logs_count: number
  llm_stats: Record<string, number | string>
}

export interface LocationFactorResponse {
  city_name: string
  city_tier_factor?: number
  city_factor?: number
}
