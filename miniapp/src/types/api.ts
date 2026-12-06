/**
 * 晚饭吃啥 V1.0 全栈契约类型定义
 * 100% 严格对齐 backend/app/schemas.py
 */

export type DishCategory = 'meat' | 'mixed' | 'veg' | 'soup' | 'staple'
export type ScalingType = 'linear' | 'step' | 'log'
export type StepPhase = 'prep' | 'parallel_cook' | 'active_fry'
export type SourceType = 'oss' | 'private'
export type RecipeSortBy = 'default' | 'fastest' | 'tastiest' | 'cheapest'
export type NoteSourcePlatform = 'xiaohongshu' | 'dianping' | 'xiachufang' | 'private'
export type PlanMode = 'daily' | 'weekly'
export type DietaryGoal = 'all' | 'high_protein' | 'low_carb' | 'gentle_family' | 'solo_quick'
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

export type RecommendationSource = 'xiaohongshu' | 'dianping' | 'xiachufang' | 'howtocook' | 'laoxiangji' | 'cook'

export interface PlatformRecommendation {
  source: RecommendationSource
  source_name: string
  score: number
  heat_label?: string
  highlight_tag?: string
}

interface DishValueDetails {
  value_score?: number
  value_label?: string
  cheapest_platform_id?: string | null
  cheapest_platform_name?: string
  cheapest_dish_cost?: number | null
  social_ratings?: PlatformRecommendation[]
  estimated_protein_grams?: number
  protein_per_rmb?: number
  dietary_tags?: string[]
  seasonal_tag?: string
}

export interface Recipe extends DishValueDetails {
  id: string
  name: string
  cuisine: string
  category: DishCategory
  source_type: SourceType
  base_servings: number
  taste_score: number
  prep_complexity: number
  cook_complexity: number
  lunchbox_friendly: boolean
  flavor_tags: string[]
  calories_per_base_serving: number
  family_tip: string | null
  ingredients: IngredientItem[]
  steps: CookingStep[]
  ready_to_cook: ReadyToCookOption | null
  tips: string | null
  catalog_category: string
  source_url: string | null
  source_label: string
}

export interface ScaledIngredient extends IngredientItem {
  scaled_amount: number
  estimated_cost: number
  in_fridge: boolean
}

export interface RecipeDetailPlatformRating {
  platform: string
  score: number
  badge: string
  reason: string
}

export interface RecipeDetailResponse {
  recipe_id: string
  name: string
  cuisine: string
  category: string
  catalog_category: string
  servings: number
  base_servings: number
  total_minutes: number
  taste_score: number
  difficulty_label: string
  lunchbox_friendly: boolean
  calories_per_serving: number
  estimated_protein_grams: number
  flavor_tags: string[]
  dietary_tags: string[]
  tips: string
  source_label: string
  source_type: string
  wok_warning?: string | null
  scaled_ingredients: ScaledIngredient[]
  fridge_matched_names: string[]
  steps: CookingStep[]
  platform_ratings: RecipeDetailPlatformRating[]
  cheapest_platform_name: string
  estimated_dish_cost: number
  fridge_coverage_ratio: number
  seasonal_tag: string
}

export interface FavoriteRecipeItem {
  recipe_id: string
  name: string
  cuisine: string
  catalog_category: string
  total_minutes: number
  is_signature: boolean
  note: string
  cooked_count: number
  estimated_dish_cost: number
  cheapest_platform_name: string
  created_at: string
  updated_at: string
}

export interface PlannedDish extends DishValueDetails {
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
  fridge_coverage_ratio: number
  missing_core_ingredients: string[]
  ingredients: ScaledIngredient[]
  steps: CookingStep[]
  catalog_category: string
  source_url: string | null
  source_label: string
  recommend_reasons: string[]
}

export interface RecipeNoteImportRequest {
  text: string
  source_platform?: NoteSourcePlatform
  servings?: number
  save_to_private?: boolean
  add_to_menu_id?: string | null
}

export interface RecipeNoteImportResponse {
  recipe: Recipe
  dish: PlannedDish
  saved: boolean
  added_to_menu: boolean
  dispatch_mode: 'live_llm' | 'smart_fallback' | 'rule_parser'
  message: string
}

export interface BestValueDishItem extends DishValueDetails {
  recipe_id: string
  name: string
  cuisine: string
  category: DishCategory
  taste_score: number
  source_label: string
  source_url: string | null
  fridge_coverage_ratio: number
  estimated_checkout_payable_total: number
  savings_vs_highest: number
  value_score: number
}

export interface BestValueDishesResponse {
  city_name: string
  servings: number
  source_filter: RecommendationSource | null
  dietary_goal?: DietaryGoal
  items: BestValueDishItem[]
}

export interface SeasonalHighlightsResponse {
  month: number
  season_name: string
  season_icon: string
  tagline: string
  produce_names: string[]
  recommended_dishes: BestValueDishItem[]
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

interface MealLocationParams {
  city_tier_factor?: number
  effective_price_factor?: number
  city?: string | null
  poi_name?: string | null
  district?: string | null
  lat?: number | null
  lng?: number | null
}

export interface MealPlanRequest extends MealLocationParams {
  preset_id?: string | null
  dietary_goal?: DietaryGoal
  menu_id?: string | null
  mode?: PlanMode
  days?: number
  servings?: number
  meat_ratio?: number
  max_prep_complexity?: number
  max_cook_complexity?: number
  min_taste_score?: number
  budget_per_meal?: number | null
  lunchbox_only?: boolean
  fridge_only?: boolean
  pantry_ingredients?: string[]
  preferred_flavors?: string[]
  liked_recipe_ids?: string[]
  excluded_ingredients?: string[]
  weather_temp_c?: number | null
  variation_seed?: number | null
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
  algorithm_summary: string
  weather_context: string | null
}

export interface WeeklyDayEstimate {
  day_index: number
  day_label: string
  dish_names: string[]
  estimated_cost: number
  total_minutes: number
}

export interface WeeklyBudgetSummary {
  total_days: number
  total_dishes: number
  unique_cuisines_count: number
  cuisine_variety_label: string
  estimated_week_checkout_total: number
  estimated_per_meal_cost: number
  estimated_per_person_per_meal: number
  estimated_savings_vs_takeout: number
  best_platform_name: string
  buy_now_count: number
  buy_now_total: number
  buy_now_preview: string[]
  midweek_topup_count: number
  midweek_topup_total: number
  midweek_topup_preview: string[]
  daily_estimates: WeeklyDayEstimate[]
  weekly_share_plan_text: string
}

export interface MealPlanResponse {
  servings: number
  mode: PlanMode
  applied_preset: string | null
  days: DailyMealPlan[]
  total_estimated_cost: number
  weekly_budget_summary?: WeeklyBudgetSummary | null
}

export type BlindBoxTheme = 'budget_challenge' | 'quick_15m' | 'high_protein' | 'xiaohongshu_hot' | 'fridge_clear'

export interface BlindBoxRequest extends Pick<MealLocationParams, 'city' | 'poi_name' | 'district' | 'lat' | 'lng'> {
  budget?: number
  servings?: number
  theme?: BlindBoxTheme
  menu_id?: string | null
  seed?: number | null
  member_platforms?: ShoppingPlatformId[]
  disabled_platforms?: ShoppingPlatformId[]
  preferred_platforms?: ShoppingPlatformId[]
  platform_coupons?: Partial<Record<ShoppingPlatformId, number>>
}

export interface TakeoutComparison {
  self_cook_cost: number
  estimated_takeout_cost: number
  saved_vs_takeout: number
  saved_pct: number
  fun_equivalent: string
  self_cook_calories: number
  estimated_takeout_calories: number
}

export interface BlindBoxResponse {
  theme: BlindBoxTheme
  theme_label: string
  budget: number
  servings: number
  within_budget: boolean
  budget_remaining: number
  fun_tagline: string
  dishes: PlannedDish[]
  cheapest_platform_id: ShoppingPlatformId | null
  cheapest_platform_name: string
  cheapest_payable_total: number
  savings_vs_highest_platform: number
  takeout_comparison: TakeoutComparison
}

export interface SwapDishRequest extends MealLocationParams {
  current_recipe_id: string
  menu_id?: string | null
  exclude_recipe_ids?: string[]
  target_category?: DishCategory | null
  servings?: number
  max_prep_complexity?: number
  max_cook_complexity?: number
  lunchbox_only?: boolean
  pantry_ingredients?: string[]
  preferred_flavors?: string[]
  excluded_ingredients?: string[]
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

export type MenuMemberRole = 'owner' | 'editor'

export interface MenuMember {
  openid: string
  nickname: string
  role: MenuMemberRole
  joined_at: string
  is_me: boolean
}

export interface MenuActivity {
  id: number
  actor_name: string
  action: string
  created_at: string
}

export interface MenuDishEntry {
  recipe_id: string
  position: number
  added_by_openid: string
  added_by_name: string
  votes: string[]
  vote_count: number
  voted_by_me: boolean
  dish_note: string
  added_at: string
  dish: PlannedDish
}

export interface MenuSummary {
  id: string
  title: string
  owner_openid: string
  is_default: boolean
  my_role: MenuMemberRole
  servings: number
  note: string
  invite_code: string
  member_count: number
  dish_count: number
  fridge_item_count?: number
  version: number
  updated_at: string
}

export interface MenuDetail extends MenuSummary {
  members: MenuMember[]
  dishes: MenuDishEntry[]
  activities: MenuActivity[]
  total_estimated_cost: number
  cost_per_person: number
  total_calories: number
  calories_per_person: number
  serial_time_minutes: number
  orchestrated_time_minutes: number
  fridge_hits: string[]
  fridge_items?: FridgeItem[]
}

export interface MenuCreateRequest {
  title: string
  servings?: number
  note?: string
  nickname?: string | null
  recipe_ids?: string[]
}

export interface MenuUpdateRequest {
  title?: string | null
  servings?: number | null
  note?: string | null
  recipe_ids?: string[] | null
  nickname?: string | null
  expected_version?: number | null
}

export interface MenuJoinRequest {
  invite_code: string
  nickname?: string | null
}

export interface SavedBasketCreate {
  name: string
  servings: number
  recipe_ids: string[]
  note?: string
}

export interface SavedBasketItem {
  id: string
  name: string
  servings: number
  recipe_ids: string[]
  dish_names: string[]
  note: string
  is_builtin: boolean
  estimated_cost: number
  created_at: string
}

export interface MenuDishAddRequest {
  recipe_id: string
  dish_note?: string
  nickname?: string | null
  expected_version?: number | null
}

export interface MenuDishSwapRequest {
  current_recipe_id: string
  new_recipe_id?: string | null
  lunchbox_only?: boolean
  nickname?: string | null
  expected_version?: number | null
}

export interface MenuDishVoteRequest {
  nickname?: string | null
  dish_note?: string | null
}

export type ShoppingPlatformId = 'xiaoxiang' | 'dingdong' | 'hema' | 'pupu' | 'qixian' | 'duoduo'
export type PricePlatformId = ShoppingPlatformId | 'general'
export type FulfillmentMode = 'instant' | 'next_day_pickup'
export type PriceSource = 'user_calibrated' | 'affiliate_api' | 'reference_estimate'

export interface PriceObservationCreate {
  ingredient_name: string
  ingredient_id?: string | null
  platform_id?: PricePlatformId
  pack_size: number
  pack_unit?: string
  pack_price: number
  source?: string
}

export interface PriceObservation extends Required<PriceObservationCreate> {
  id: number
  unit_price: number
  observed_at: string
  prev_pack_price?: number | null
  min_pack_price?: number | null
  max_pack_price?: number | null
  sample_count?: number
  price_delta?: number | null
  is_historical_low?: boolean
  price_trend_label?: string
}

export type PriceCalibrationRequest = PriceObservationCreate
export type PriceCalibrationResponse = PriceObservation

export interface BatchPriceCalibrationRequest {
  items: PriceCalibrationRequest[]
}

export interface BatchPriceCalibrationResponse {
  calibrated_count: number
  items: PriceCalibrationResponse[]
}

export interface PriceRadarItem {
  ingredient_name: string
  signal_type: 'calibrated_drop' | 'calibrated_low' | 'seasonal_value'
  signal_badge: string
  current_pack_price: number
  pack_label: string
  unit_price_label: string
  reference_high_price: number
  drop_amount: number
  drop_percent: number
  cheapest_platform_id: string | null
  cheapest_platform_name: string
  is_calibrated: boolean
  trend_points: number[]
  recommended_recipe_ids: string[]
  recommended_recipe_names: string[]
  tip: string
}

export interface PriceRadarResponse {
  city: string
  month: number
  calibrated_count: number
  items: PriceRadarItem[]
  disclaimer: string
}

export interface ReceiptParseRequest {
  text: string
  platform_id?: PricePlatformId | null
  auto_save?: boolean
}

export interface ReceiptParseResponse {
  platform_id: PricePlatformId
  parsed: PriceObservationCreate[]
  saved: PriceObservation[]
  message: string
}

export interface DishIngredientCost {
  ingredient_id: string
  name: string
  amount: number
  unit: string
  usage_cost: number
  pack_label: string
  pack_cost: number
  in_fridge: boolean
  price_source: PriceSource
}

export interface DishCostBreakdown {
  recipe_id: string
  dish_name: string
  servings: number
  usage_cost: number
  checkout_cost: number
  fridge_saved: number
  calibrated_items_count: number
  ingredients: DishIngredientCost[]
}

export interface PlatformDishQuote {
  recipe_id: string
  dish_name: string
  estimated_usage_cost: number
  estimated_checkout_cost: number
}

export interface DishCompareRequest extends Omit<MealLocationParams, 'effective_price_factor'> {
  servings?: number
  menu_recipe_ids?: string[]
  member_platforms?: ShoppingPlatformId[]
  disabled_platforms?: ShoppingPlatformId[]
  preferred_platforms?: ShoppingPlatformId[]
  platform_coupons?: Partial<Record<ShoppingPlatformId, number>>
}

export interface DishPlatformCompareItem extends Pick<PlatformRelayConfig,
  'platform_id' | 'platform_name' | 'jump_mode' | 'wx_app_id' | 'wx_path' | 'relay_instruction'
  | 'fulfillment_mode' | 'delivery_eta_label'
  | 'is_disabled' | 'is_preferred'
  | 'member_benefit_applied' | 'coupon_discount_amount' | 'benefit_summary'
> {
  is_covered_in_city: boolean
  coverage_note: string
  estimated_delivery_minutes: number
  promo_tag: string
  estimated_usage_cost: number
  estimated_checkout_cost: number
  estimated_payable_total: number
  savings_vs_highest: number
  clipboard_text: string
}

export interface SubstituteSavingsOption {
  from_ingredient_id: string
  from_name: string
  from_cost: number
  to_name: string
  to_cost: number
  estimated_savings: number
  similarity_pct: number
  shared_in_menu: boolean
  in_fridge: boolean
  reason: string
  search_keyword: string
}

export interface DishCompareResponse {
  recipe_id: string
  dish_name: string
  servings: number
  city_name: string
  value_score: number
  value_label: string
  cheapest_platform_id: ShoppingPlatformId | null
  cheapest_platform_name: string
  cheapest_checkout_cost: number
  highest_checkout_cost: number
  savings_vs_highest: number
  social_ratings: PlatformRecommendation[]
  platform_quotes: DishPlatformCompareItem[]
  substitute_options: SubstituteSavingsOption[]
  total_potential_substitute_savings: number
}

export interface BudgetSwapOption {
  recipe_id: string
  name: string
  cuisine: string
  catalog_category: string
  total_minutes: number
  minutes_delta: number
  estimated_cost: number
  estimated_savings: number
  savings_percent: number
  cheapest_platform_id: string | null
  cheapest_platform_name: string
  value_score: number
  social_rating: number
  social_badge: string
  swap_reason: string
  dietary_tags: string[]
}

export interface BudgetSwapResponse {
  original_recipe_id: string
  original_name: string
  original_cost: number
  original_minutes: number
  city: string
  servings: number
  swaps: BudgetSwapOption[]
  fallback_note: string
}

export interface MealBudgetOptimizeRequest extends GroceryListRequest {
  max_swaps?: number
  target_budget?: number | null
}

export interface MealBudgetSwapItem {
  from_recipe_id: string
  from_name: string
  to_recipe_id: string
  to_name: string
  to_cuisine: string
  to_total_minutes: number
  shared_ingredients: string[]
  swap_reason: string
}

export interface MealBudgetOptimizeResponse {
  city: string
  servings: number
  current_recipe_ids: string[]
  optimized_recipe_ids: string[]
  current_payable_total: number
  optimized_payable_total: number
  estimated_savings: number
  savings_percent: number
  current_pack_count: number
  optimized_pack_count: number
  packs_saved: number
  current_best_platform_name: string
  optimized_best_platform_name: string
  shared_ingredients_reused: string[]
  swaps: MealBudgetSwapItem[]
  already_optimal: boolean
  summary_note: string
}

export type BuyBatchId = 'buy_now' | 'midweek_topup'

export interface MergedGroceryItem {
  ingredient_id: string
  name: string
  category: string
  total_amount: number
  unit: string
  is_pantry_staple: boolean
  is_optional: boolean
  in_fridge: boolean
  fridge_deducted_amount: number
  used_in_dishes: string[]
  dish_buy_amounts?: Record<string, number>
  substitutes: string[]
  substituted_from?: string
  estimated_cost: number
  search_keyword: string
  unit_price_ref: number
  unit_price_per_500g?: number
  unit_price_label?: string
  platform_unit_prices_per_500g?: Record<string, number>
  aisle_id?: string
  aisle_label?: string
  aisle_order?: number
  price_source: PriceSource
  pack_size: number
  pack_unit: string
  pack_label: string
  packs_needed: number
  estimated_pack_cost: number
  platform_pack_prices: Partial<Record<PricePlatformId, number>>
  platform_pack_costs?: Record<string, number>
  next_day_pack_cost?: number
  cheapest_platform_id?: string | null
  cheapest_platform_name?: string
  cheapest_pack_price?: number
  max_pack_price?: number
  prev_pack_price?: number | null
  price_delta?: number | null
  is_historical_low?: boolean
  price_trend_label?: string
  shelf_life_days?: number
  storage_tip?: string
  buy_batch?: BuyBatchId
  seasonal_tag?: string
}

export type FridgeCategory = '蔬果生鲜' | '肉禽海鲜' | '蛋奶豆品' | '熟食冷冻'

export interface FridgeItemCreate {
  name: string
  amount?: number
  unit?: string
  category?: FridgeCategory | null
  stored_at?: string | null
  shelf_life_days?: number | null
  menu_id?: string | null
  nickname?: string | null
}

export interface FridgeItemUpdate {
  name?: string
  amount?: number
  expected_amount?: number
  unit?: string
  category?: FridgeCategory
  stored_at?: string
  shelf_life_days?: number
  menu_id?: string | null
  nickname?: string | null
}

export type FridgeItemPatch = FridgeItemUpdate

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
  menu_id?: string | null
  added_by_openid?: string
  added_by_name?: string
}

export interface FridgeBatchResponse {
  added: FridgeItem[]
  items: FridgeItem[]
  dispatch_mode: 'live_llm' | 'smart_fallback' | 'rule_parser'
  message: string
}

export interface GroceryCheckinItem {
  name: string
  amount: number
  unit: string
  category?: FridgeCategory | null
}

export interface GroceryCheckinRequest {
  menu_id?: string | null
  nickname?: string | null
  items: GroceryCheckinItem[]
}

export interface FreeShippingFiller {
  name: string
  search_keyword: string
  pack_label: string
  estimated_price: number
  fee_saved: number
  net_extra_cost: number
  reason: string
}

export interface PlatformRelayConfig {
  platform_id: ShoppingPlatformId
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
  estimated_checkout_basket_total: number
  estimated_checkout_payable_total: number
  checkout_free_shipping_gap: number
  pricing_mode: 'reference_estimate' | 'mixed_calibrated' | 'affiliate_api'
  calibrated_item_count: number
  total_buy_item_count: number
  dish_quotes: PlatformDishQuote[]
  is_covered_in_city?: boolean
  covers_full_order?: boolean
  is_disabled?: boolean
  is_preferred?: boolean
  coverage_note?: string
  fulfillment_mode?: FulfillmentMode
  delivery_eta_label?: string
  estimated_delivery_minutes?: number
  promo_tag?: string
  member_benefit_applied?: boolean
  coupon_discount_amount?: number
  benefit_summary?: string
  filler_suggestions?: string[]
  smart_fillers?: FreeShippingFiller[]
  savings_vs_highest?: number
}

export interface SplitOrderLeg {
  platform_id: ShoppingPlatformId
  platform_name: string
  jump_mode: PlatformRelayConfig['jump_mode']
  wx_app_id: string | null
  wx_path: string | null
  item_names: string[]
  clipboard_text: string
  estimated_checkout_basket_total: number
  delivery_fee: number
  estimated_checkout_payable_total: number
  free_shipping_gap: number
  relay_instruction: string
}

export interface BestBuyStrategy {
  recommended_mode: 'single_platform' | 'split_order'
  headline: string
  reason: string
  best_single_platform_id: ShoppingPlatformId | null
  best_single_platform_name: string
  best_single_payable_total: number
  highest_single_payable_total: number
  savings_vs_highest: number
  split_total_payable: number
  split_saves_vs_single: number
  split_legs: SplitOrderLeg[]
  next_day_platform_id?: ShoppingPlatformId | null
  next_day_platform_name?: string
  next_day_payable_total?: number
  next_day_extra_savings?: number
}

export interface ProcurementBatchItem {
  ingredient_id: string
  name: string
  amount: number
  unit: string
  packs_needed: number
  estimated_pack_cost: number
}

export interface ProcurementBatch {
  batch_id: BuyBatchId
  title: string
  subtitle?: string
  item_names: string[]
  items?: ProcurementBatchItem[]
  estimated_checkout_total: number
  recommended_channel_hint?: string
}

export interface GroceryListRequest extends MealLocationParams {
  recipe_ids: string[]
  recipe_days?: number[]
  menu_id?: string | null
  ready_to_cook_recipe_ids?: string[]
  servings?: number
  exclude_pantry_staples?: boolean
  include_next_day?: boolean
  pantry_ingredients?: string[]
  excluded_ingredient_ids?: string[]
  lunchbox_only?: boolean
  fridge_only?: boolean
  plan_days?: number
  recipe_day_map?: Record<string, number>
  member_platforms?: ShoppingPlatformId[]
  disabled_platforms?: ShoppingPlatformId[]
  preferred_platforms?: ShoppingPlatformId[]
  platform_coupons?: Partial<Record<ShoppingPlatformId, number>>
  ingredient_substitutions?: Record<string, string>
}

export interface WetMarketBenchmark {
  loose_weight_total: number
  best_instant_payable_total: number
  saves_vs_best_instant: number
  worth_walking: boolean
  advice: string
  tip?: string
}

export interface GroceryListResponse {
  servings: number
  items: MergedGroceryItem[]
  pantry_staples_folded: MergedGroceryItem[]
  ready_to_cook_items: ReadyToCookOption[]
  clipboard_summary_text: string
  share_battle_report_text?: string
  estimated_ingredients_total: number
  saved_by_fridge_amount: number
  applied_substitutions_savings?: number
  platform_quotes: PlatformRelayConfig[]
  best_buy_strategy?: BestBuyStrategy | null
  takeout_comparison?: TakeoutComparison | null
  wet_market_benchmark?: WetMarketBenchmark | null
  estimated_checkout_total: number
  dish_cost_breakdowns: DishCostBreakdown[]
  calibrated_items_count: number
  pricing_disclaimer: string
  location_summary: string
  market_index_note: string
  procurement_batches?: ProcurementBatch[]
}

export interface FrequentGroceryItem {
  ingredient_name: string
  aisle_id: string
  aisle_label: string
  frequency_count: number
  in_fridge_now: boolean
  fridge_quantity_hint: string
  restock_priority: 'restock_now' | 'running_low' | 'stocked'
  restock_badge: string
  pack_label: string
  cheapest_platform_id: string | null
  cheapest_platform_name: string
  estimated_pack_price: number
  unit_price_label: string
  search_keyword: string
  source_hint: string
}

export interface FrequentGroceryResponse {
  city: string
  personalized: boolean
  restock_count: number
  items: FrequentGroceryItem[]
  disclaimer: string
}

export interface CityProfile {
  code: string
  name: string
  region: string
  lat: number
  lng: number
  city_factor: number
  platform_multipliers: Record<string, number>
  strength_note: string
}

export interface LocationPOIItem {
  id: string
  name: string
  address: string
  province: string
  city: string
  district: string
  business_area: string
  lat: number
  lng: number
  coord_system: string
  source: string
}

export interface NearbyMarketItem {
  id: string
  name: string
  address: string
  district: string
  city: string
  distance_meters?: number | null
  lat: number
  lng: number
  coord_system: string
  market_type: string
  source: string
}

export interface AMapConfigUpdate {
  api_key?: string
}

export interface AMapConfigStatus {
  has_api_key: boolean
  masked_key: string
  provider_mode: 'amap_official' | 'amap_compatible_poi'
}

export interface LocationContextResponse {
  city_name: string
  district_name: string
  region: string
  lat: number | null
  lng: number | null
  city_factor: number
  city_tier_factor: number
  weather_temp_c: number | null
  apparent_temp_c: number | null
  weather_label: string
  is_rainy_or_cold: boolean
  season_tag: string
  platform_multipliers: Record<string, number>
  delivery_weather_note: string
  live_weather_source: string
  poi_name: string
  street_name: string
  formatted_address: string
  adcode: string
  coord_system: string
  micro_area_factor: number
  effective_price_factor: number
  location_provider: string
}

export interface CategoryPlatformWinner {
  category_id: string
  category_label: string
  best_instant_platform_id: string
  best_instant_platform_name: string
  sample_items: string[]
  avg_unit_price_per_500g: number
  next_day_savings_percent: number
  tip: string
}

export interface CityPlatformSummary {
  platform_id: string
  platform_name: string
  fulfillment_mode: string
  is_covered_in_city: boolean
  free_shipping_threshold: number
  delivery_fee: number
  delivery_eta_label: string
  strength_tag: string
}

export interface CityPriceIndexResponse {
  city: string
  district: string
  poi_name: string
  price_index: number
  index_label: string
  combined_factor: number
  covered_instant_count: number
  platforms: CityPlatformSummary[]
  category_winners: CategoryPlatformWinner[]
  mix_match_strategy: string
  disclaimer: string
}

export interface MarketBenchmarkItem {
  commodity_code: string
  commodity_name: string
  category: string
  latest_price: number
  unit: string
  change_pct: number
  price_multiplier: number
  source: string
  observed_at: string
}

export interface SyncDataRequest {
  sync_recipes?: boolean
  max_recipes?: number
  categories?: string[] | null
  sync_market?: boolean
  sources?: string[] | null
}

export interface DynamicDataStatus {
  total_recipes: number
  seed_recipes: number
  synced_oss_recipes: number
  private_recipes: number
  category_counts: Record<string, number>
  source_counts: Record<string, number>
  last_recipe_sync_at: string | null
  market_benchmarks: MarketBenchmarkItem[]
  cpi_yoy_pct: number | null
  cpi_period: string | null
  last_market_sync_at: string | null
}

export interface DynamicSyncResponse {
  synced_recipes_added_or_updated: number
  total_recipes: number
  market_items_updated: number
  message: string
  status: DynamicDataStatus
}

export interface FridgeDeductionItem {
  item_id: number
  deduct_amount: number
  expected_amount?: number
}

export interface CookingLogCreate {
  servings: number
  menu_id?: string | null
  dish_names: string[]
  recipe_ids?: string[]
  total_cost: number
  total_calories: number
  rating: number
  note?: string
  consume_fridge?: boolean
  client_request_id?: string
  fridge_deductions?: FridgeDeductionItem[]
}

export interface CookingLog extends Omit<CookingLogCreate, 'client_request_id' | 'fridge_deductions'> {
  id: number
  created_at: string
}

export interface SavingsBadge {
  id: string
  icon: string
  title: string
  desc: string
  unlocked: boolean
  progress_text?: string
}

export interface CookingLogSummary {
  total_meals: number
  total_spent: number
  estimated_takeout_saved: number
  avg_calories_per_meal: number
  logs: CookingLog[]
  rank_title?: string
  calibrated_prices_count?: number
  fridge_items_count?: number
  share_summary_text?: string
  badges?: SavingsBadge[]
}

export interface DailySavingsPoint {
  date: string
  label: string
  meals: number
  self_cook_cost: number
  estimated_takeout_cost: number
  saved_amount: number
}

export interface TopCookedDish {
  dish_name: string
  count: number
  avg_rating: number
}

export interface SavingsReportResponse {
  days: number
  weekly_meals: number
  weekly_spent: number
  weekly_saved: number
  monthly_meals: number
  monthly_spent: number
  monthly_saved: number
  avg_cost_per_meal: number
  fun_headline: string
  daily_points: DailySavingsPoint[]
  top_cooked_dishes: TopCookedDish[]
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

export interface AIInspireRequest extends Omit<MealLocationParams, 'effective_price_factor'> {
  prompt: string
  menu_id?: string | null
  member_platforms?: ShoppingPlatformId[]
  platform_coupons?: Partial<Record<ShoppingPlatformId, number>>
}

export interface AIInspireResponse {
  chef_message: string
  preferred_platform_id?: ShoppingPlatformId | null
  preferred_platform_name?: string
  estimated_best_platform_summary?: string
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
