import { defineStore } from 'pinia'
import { computed, ref, shallowRef, watch } from 'vue'
import type {
  AIChefAskResponse,
  AIFridgeRecipeResponse,
  AIInspireRequest,
  AIInspireResponse,
  BatchPriceCalibrationRequest,
  BatchPriceCalibrationResponse,
  BestValueDishItem,
  BestValueDishesResponse,
  BlindBoxRequest,
  BlindBoxResponse,
  BlindBoxTheme,
  CityProfile,
  CookingLog,
  CookingLogCreate,
  CookingLogSummary,
  DailyMealPlan,
  DietaryGoal,
  DishCompareRequest,
  DishCompareResponse,
  DynamicDataStatus,
  DynamicSyncResponse,
  FridgeBatchResponse,
  FridgeItem,
  FridgeItemCreate,
  FridgeItemPatch,
  GroceryCheckinItem,
  GroceryCheckinRequest,
  GroceryListRequest,
  GroceryListResponse,
  LLMConfigStatus,
  LLMConfigUpdate,
  LocationContextResponse,
  LocationPOIItem,
  MealPlanRequest,
  MealPlanResponse,
  MenuCreateRequest,
  MenuDetail,
  MenuDishAddRequest,
  MenuDishSwapRequest,
  MenuDishVoteRequest,
  MenuJoinRequest,
  MenuSummary,
  MenuUpdateRequest,
  NearbyMarketItem,
  OrchestratedTimelineResponse,
  PlanMode,
  PlannedDish,
  PriceCalibrationRequest,
  PriceObservation,
  PriceObservationCreate,
  PricePlatformId,
  ReceiptParseRequest,
  ReceiptParseResponse,
  Recipe,
  RecipeNoteImportRequest,
  RecipeNoteImportResponse,
  SavedBasketCreate,
  SavedBasketItem,
  SavingsReportResponse,
  ScenePreset,
  SeasonalHighlightsResponse,
  ShoppingPlatformId,
  SwapDishRequest,
  SyncDataRequest,
  TimelineRequest,
  UserPreferences,
} from '@/types/api'
import { apiRequest, invalidateInflightGetRequests } from '@/utils/request'
import { requestLocationCoordinates } from '@/utils/platform'
import { offlineCacheKeys, readCacheEntry, readOfflineCache, removeCacheByPrefix, writeOfflineCache } from '@/utils/offlineCache'

const FALLBACK_PRESETS: ScenePreset[] = [
  {
    id: 'best_value',
    name: '极致省钱',
    icon: '💰',
    tagline: '优先搭配预算内的家常菜',
    servings: 2,
    meat_ratio: 0.35,
    max_prep_complexity: 3,
    max_cook_complexity: 3,
    budget_per_meal: 35,
    lunchbox_only: false,
    preferred_flavors: ['下饭', '快手'],
  },
  {
    id: 'quick_workday',
    name: '工作日快手',
    icon: '⚡',
    tagline: '25分钟两菜一汤，下班开火不纠结',
    servings: 2,
    meat_ratio: 0.5,
    max_prep_complexity: 2,
    max_cook_complexity: 2,
    budget_per_meal: 45,
    lunchbox_only: false,
    preferred_flavors: ['快手', '下饭'],
  },
  {
    id: 'solo_quick',
    name: '一人食快手',
    icon: '🥢',
    tagline: '一人份快手晚餐',
    servings: 1,
    meat_ratio: 0.5,
    max_prep_complexity: 2,
    max_cook_complexity: 2,
    budget_per_meal: 22,
    lunchbox_only: false,
    preferred_flavors: ['快手', '下饭', '高性价比'],
  },
  {
    id: 'couple_dinner',
    name: '二人精致晚餐',
    icon: '🕯️',
    tagline: '仪式感拉满的双人烛光微醺食光',
    servings: 2,
    meat_ratio: 0.6,
    max_prep_complexity: 3,
    max_cook_complexity: 3,
    budget_per_meal: 88,
    lunchbox_only: false,
    preferred_flavors: ['精致晚餐', '鲜美'],
  },
  {
    id: 'lunchbox',
    name: '打工人带饭便当',
    icon: '🍱',
    tagline: '严选耐复热菜品，自动过滤易黄绿叶菜与蒸鱼',
    servings: 1,
    meat_ratio: 0.5,
    max_prep_complexity: 2,
    max_cook_complexity: 2,
    budget_per_meal: 35,
    lunchbox_only: true,
    preferred_flavors: ['耐复热便当', '下饭'],
  },
  {
    id: 'light_fit',
    name: '控卡高蛋白轻食',
    icon: '🥗',
    tagline: '高蛋白低热量，吃饱享瘦无负担',
    servings: 1,
    meat_ratio: 0.5,
    max_prep_complexity: 2,
    max_cook_complexity: 2,
    budget_per_meal: 45,
    lunchbox_only: false,
    preferred_flavors: ['减脂', '清淡', '高蛋白'],
  },
  {
    id: 'clear_fridge',
    name: '清冰箱防浪费',
    icon: '🧊',
    tagline: '优先匹配冰箱余料，免买直减买菜账单',
    servings: 2,
    meat_ratio: 0.5,
    max_prep_complexity: 3,
    max_cook_complexity: 3,
    budget_per_meal: 40,
    lunchbox_only: false,
    preferred_flavors: ['快手', '下饭'],
  },
]

const MENUS_URL = '/api/v1/menus'
const SAVED_BASKETS_URL = '/api/v1/baskets'
const PRIVATE_RECIPES_URL = '/api/v1/recipes/private'
const BEST_VALUE_URL = '/api/v1/recipes/best-value'
const SEASONAL_HIGHLIGHTS_URL = '/api/v1/seasonal/highlights'
const CACHE_DAY_MS = 24 * 60 * 60 * 1000
const RECOMMENDATION_CACHE_TTL_MS = 7 * CACHE_DAY_MS
const DEFAULT_CITY = '标准城市生活圈'
const RECENT_LOCATIONS_KEY = 'wanfan_recent_locations'
const SELECTED_LOCATION_CACHE_KEY = 'selected_location'
const DIETARY_GOAL_KEY = 'wf_dietary_goal'
const MEMBER_PLATFORMS_KEY = 'wf_member_platforms'
const DISABLED_PLATFORMS_KEY = 'wf_disabled_platforms'
const PREFERRED_PLATFORMS_KEY = 'wf_preferred_platforms'
const HIDE_UNAVAILABLE_PLATFORMS_KEY = 'wf_hide_unavailable_platforms'
const PLATFORM_COUPONS_KEY = 'wf_platform_coupons'

export const pricePlatformLabels: Record<PricePlatformId, string> = {
  xiaoxiang: '小象超市',
  dingdong: '叮咚买菜',
  pupu: '朴朴超市',
  qixian: '京东七鲜',
  hema: '盒马鲜生',
  duoduo: '多多买菜(次日自提)',
  general: '通用',
}

export interface RecentLocation {
  label: string
  query: string
}

type LocationSelection = string | { query: string; context: LocationContextResponse } | null

type OfflineCacheKey = typeof offlineCacheKeys[keyof typeof offlineCacheKeys]
type GroceryScope = { id: string; name: string } | null
type PlatformCoupons = Partial<Record<ShoppingPlatformId, number>>
type GroceryQuoteRequest = GroceryListRequest & { include_next_day: boolean }

export const sharedPrivateFavoriteMessage = '他人共享私房菜暂不支持个人收藏'

export function isFavoriteNotFound(error: unknown): boolean {
  return error instanceof Error
    && ['未找到该菜谱', '未找到该收藏', 'Not Found', '接口请求异常 (404)'].includes(error.message)
}

interface MenuSnapshot {
  menu: MenuDetail | null
  menus: MenuSummary[]
  mode: PlanMode
  days: DailyMealPlan[]
  servings: number
  activePresetId: string | null
  fridgeOnly: boolean
  readyToCookIds: string[]
}

interface GrocerySnapshot {
  menuId: string | null
  mode: PlanMode
  scope: GroceryScope
  recipeIds: string[]
  grocery: GroceryListResponse
  quoteKey: string
  weeklyPlanKey?: string
  ingredientSubstitutions?: Record<string, string>
  excludePantryStaples: boolean
}

interface FridgeSnapshot {
  menuId: string | null
  items: FridgeItem[]
}

interface BestValueSnapshot {
  query: string
  items: BestValueDishItem[]
}

function readDietaryGoal(): DietaryGoal {
  try {
    const goal: unknown = uni.getStorageSync(DIETARY_GOAL_KEY)
    if (goal === 'high_protein' || goal === 'low_carb' || goal === 'gentle_family' || goal === 'solo_quick') return goal
  } catch {
    // 本地存储不可用时使用默认饮食目标。
  }
  return 'all'
}

function readSelectedPlatforms(key: string): ShoppingPlatformId[] {
  try {
    const ids: unknown = uni.getStorageSync(key)
    if (Array.isArray(ids)) {
      const validIds = ids.filter((id): id is ShoppingPlatformId => (
        typeof id === 'string' && id !== 'general' && Object.prototype.hasOwnProperty.call(pricePlatformLabels, id)
      ))
      return [...new Set(validIds)]
    }
  } catch {
    // 本地存储不可用时从空的平台选项开始。
  }
  return []
}

function readHideUnavailablePlatforms(): boolean {
  try {
    return uni.getStorageSync(HIDE_UNAVAILABLE_PLATFORMS_KEY) !== false
  } catch {
    return true
  }
}

function savePlatformSetting(key: string, value: ShoppingPlatformId[] | boolean): void {
  try {
    uni.setStorageSync(key, value)
  } catch {
    // 本地存储不可用时仍在当前会话应用。
  }
}

function togglePlatformSelection(ids: ShoppingPlatformId[], id: ShoppingPlatformId): ShoppingPlatformId[] {
  return ids.includes(id) ? ids.filter((selected) => selected !== id) : [...ids, id]
}

function normalizeCouponAmount(amount: number): number {
  return Number.isFinite(amount) ? Math.round(Math.min(50, Math.max(0, amount)) * 100) / 100 : 0
}

function readPlatformCoupons(): PlatformCoupons {
  const coupons: PlatformCoupons = {}
  try {
    const stored: unknown = uni.getStorageSync(PLATFORM_COUPONS_KEY)
    if (stored && typeof stored === 'object' && !Array.isArray(stored)) {
      for (const [id, amount] of Object.entries(stored)) {
        if (id === 'general' || !Object.prototype.hasOwnProperty.call(pricePlatformLabels, id) || typeof amount !== 'number') continue
        const normalized = normalizeCouponAmount(amount)
        if (normalized > 0) coupons[id as ShoppingPlatformId] = normalized
      }
    }
  } catch {
    // 本地存储不可用时仍可在本次会话填写。
  }
  return coupons
}

function groceryQuoteKey(params: Omit<GroceryQuoteRequest, 'recipe_ids'>): string {
  return JSON.stringify([
    params.city ?? null,
    params.district ?? null,
    params.poi_name ?? null,
    [...(params.disabled_platforms ?? [])].sort(),
    params.preferred_platforms ?? [], // 后端按常用平台的顺序排序。
    [...(params.member_platforms ?? [])].sort(),
    Object.entries(params.platform_coupons ?? {}).sort(),
    params.include_next_day,
  ])
}

function ingredientSubstitutionsStorageKey(menuId: string | null): string {
  return `wf_ingredient_substitutions:${menuId ?? 'personal'}`
}

function readIngredientSubstitutions(menuId: string | null): Record<string, string> {
  try {
    const stored: unknown = uni.getStorageSync(ingredientSubstitutionsStorageKey(menuId))
    if (stored && typeof stored === 'object' && !Array.isArray(stored)) {
      return Object.fromEntries(Object.entries(stored).filter((entry): entry is [string, string] => typeof entry[1] === 'string'))
    }
  } catch {
    // 本地存储不可用时从空的平替方案开始。
  }
  return {}
}

function readRecentLocations(): RecentLocation[] {
  try {
    const items: unknown = uni.getStorageSync(RECENT_LOCATIONS_KEY)
    if (Array.isArray(items)) {
      return items.filter((item): item is RecentLocation => (
        typeof item?.label === 'string' && item.label.length > 0
        && typeof item.query === 'string' && item.query.length > 0
      )).slice(0, 5)
    }
  } catch {
    // 本地存储不可用时仍可选择地点。
  }
  return []
}

export function cityLabel(city: string): string {
  return city.trim().replace(/市$/, '')
}

export function placeText(value: string): string {
  return value.replace(/[\s·,，\-]*[（(]?\s*GCJ[-\s]?02\s*[）)]?\s*$/i, '').trim()
}

export function placeLabel(city: string, district: string, name: string): string {
  return Array.from(new Set([cityLabel(city), placeText(district), placeText(name)].filter(Boolean))).join(' · ')
}

function menuUrl(menuId: string): string {
  return `${MENUS_URL}/${encodeURIComponent(menuId)}`
}

function fridgeUrl(menuId: string | null): string {
  return menuId ? `${menuUrl(menuId)}/fridge` : '/api/v1/fridge'
}

function isOlderMenu(snapshot: MenuSummary, current: MenuSummary): boolean {
  return snapshot.version < current.version
    || (snapshot.version === current.version && snapshot.updated_at < current.updated_at)
}

function versionQuery(version: number | undefined): string {
  return version === undefined ? '' : `?expected_version=${version}`
}

function encodeQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  return Object.entries(params)
    .filter(([, value]) => value != null && value !== '')
    .map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`).join('&')
}

function bestValueCachePrefix(menuId: string | null): string {
  return `${offlineCacheKeys.bestValueSWR}${encodeURIComponent(menuId ?? '')}:`
}

export const useMealStore = defineStore('meal', () => {
  // 1. 场景预设与排菜核心参数
  const presets = ref<ScenePreset[]>(FALLBACK_PRESETS)
  const activePresetId = ref<string | null>(null)
  const mode = ref<PlanMode>('daily')
  const servings = ref<number>(2)
  const meatRatio = ref<number>(0.5)
  const maxPrepComplexity = ref<number>(3)
  const maxCookComplexity = ref<number>(3)
  const budgetPerMeal = ref<number>(65)
  const lunchboxOnly = ref<boolean>(false)
  const fridgeOnly = ref(false)
  const preferredFlavors = ref<string[]>([])

  // 2. 跨端共享偏好与冰箱食材状态（排菜页 <-> 买菜页 <-> 我的食账 实时联动）
  const dietaryGoal = ref<DietaryGoal>(readDietaryGoal())
  const fridgeItems = ref<FridgeItem[]>([])
  const personalPantryIngredients = ref<string[]>([])
  let fridgeLoadVersion = 0
  const excludedIngredients = ref<string[]>([])
  const likedRecipeIds = ref<string[]>([])
  const cityTierFactor = ref<number>(1.0)
  const cityName = ref<string>(DEFAULT_CITY)
  const poiName = ref('')
  const districtName = ref('')
  const recentLocations = ref<RecentLocation[]>(readRecentLocations())
  const cities = ref<CityProfile[]>([])
  let citiesLoadVersion = 0
  const recommendationLocation = computed(() => {
    const { city, district, poi_name, lat, lng } = locationParams()
    return encodeQuery({ city, district, poi_name, lat, lng, servings: servings.value })
  })
  const locationCtx = ref<LocationContextResponse | null>(null)
  const locationPlace = computed(() => placeLabel(cityName.value, districtName.value, poiName.value))
  const effectivePriceFactor = computed(() => locationCtx.value?.effective_price_factor ?? cityTierFactor.value)
  const locating = ref(false)
  const nearbyMarkets = ref<NearbyMarketItem[]>([])
  const nearbyMarketsStatus = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
  const nearbyMarketsQuery = computed(() => {
    const { city, district, lat, lng } = locationParams()
    return Object.entries({ city, district, lat, lng })
      .filter(([, value]) => value != null)
      .map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`)
      .join('&')
  })
  let nearbyMarketsLoadVersion = 0
  const dataStatus = ref<DynamicDataStatus | null>(null)
  const variationSeed = ref(0)
  const syncingData = ref(false)
  let dataStatusLoadVersion = 0
  let recipeCatalogLoadVersion = 0
  let privateRecipesLoadVersion = 0
  let locationRequest = 0
  let locationQuery = ''
  let locationSave = Promise.resolve(true)

  // 3. 排菜结果、统筹时间轴与买菜清单
  const days = ref<DailyMealPlan[]>([])
  const timeline = ref<OrchestratedTimelineResponse | null>(null)
  const grocery = ref<GroceryListResponse | null>(null)
  const groceryRecipe = ref<GroceryScope>(null)
  const ingredientSubstitutions = ref<Record<string, string>>({})
  const memberPlatforms = ref<ShoppingPlatformId[]>(readSelectedPlatforms(MEMBER_PLATFORMS_KEY))
  const disabledPlatforms = ref<ShoppingPlatformId[]>(readSelectedPlatforms(DISABLED_PLATFORMS_KEY))
  const preferredPlatforms = ref<ShoppingPlatformId[]>(readSelectedPlatforms(PREFERRED_PLATFORMS_KEY))
  const hideUnavailablePlatforms = ref(readHideUnavailablePlatforms())
  const platformCoupons = ref<PlatformCoupons>(readPlatformCoupons())
  const couponPricingPending = ref(false)
  let couponRefreshVersion = 0
  const includeNextDayQuotes = ref(false)
  const currentQuoteKey = computed(() => groceryQuoteKey({
    ...locationParams(),
    ...platformFilters(),
    ...platformBenefits(),
    include_next_day: includeNextDayQuotes.value,
  }))
  const pricedQuoteKey = ref('')
  const currentGrocery = computed(() => pricedQuoteKey.value === currentQuoteKey.value ? grocery.value : null)
  const weeklyQuotePlanKey = computed(() => mode.value === 'weekly' ? JSON.stringify([
    activeMenuId.value, servings.value, readyToCookIds.value, fridgeOnly.value, lunchboxOnly.value, excludePantryStaples.value,
    locationCtx.value?.lat, locationCtx.value?.lng, effectivePriceFactor.value, pantryIngredients.value,
    fridgeItems.value.map(({ id, name, amount, unit }) => [id, name, amount, unit]),
    days.value.map(({ day_index, dishes }) => [day_index, ...dishes.map(({ recipe_id }) => recipe_id)]),
  ]) : '')
  const pricedWeeklyPlanKey = ref('')
  const weeklyGrocery = computed(() => {
    const quote = currentGrocery.value
    if (!quote || groceryRecipe.value || !weeklyQuotePlanKey.value || pricedWeeklyPlanKey.value !== weeklyQuotePlanKey.value
      || quote.servings !== servings.value) return null
    const recipeIds = days.value.flatMap(({ dishes }) => dishes.map(({ recipe_id }) => recipe_id))
    const costs = quote.dish_cost_breakdowns
    return costs?.length === recipeIds.length && costs.every(({ recipe_id }, index) => recipe_id === recipeIds[index]) ? quote : null
  })
  const groceryQuoteFailed = ref(false)
  const groceryQuoteStale = computed(() => !currentGrocery.value && (groceryQuoteFailed.value || !!grocery.value))
  const bestValueDishes = shallowRef<BestValueDishItem[]>([])
  const bestValueLoading = ref(false)
  const bestValueError = ref(false)
  const bestValueRevision = ref(0)
  let bestValueLoadVersion = 0
  let bestValueKey = ''
  let bestValueSavedAt = ''
  let bestValueRequest: Promise<void> | undefined
  const bestValueSourceFilter = ref('')
  const bestValueDietaryGoal = ref<DietaryGoal>(dietaryGoal.value)
  const bestValueSeasonalOnly = ref(false)
  const seasonalHighlights = ref<SeasonalHighlightsResponse | null>(null)
  let seasonalHighlightsLoadVersion = 0
  let seasonalHighlightsKey = ''
  let seasonalHighlightsRequest: Promise<void> | undefined
  const priceCalibrations = ref<PriceObservation[]>([])
  const priceTrends = ref<PriceObservation[]>([])
  const priceTrendsLoading = ref(false)
  const readyToCookIds = ref<string[]>([])
  const excludePantryStaples = ref<boolean>(true)
  let priceCalibrationLoadVersion = 0
  let priceTrendLoadVersion = 0
  let timelineAndGroceryRefreshVersion = 0
  const pendingGroceryQuote = shallowRef<GroceryQuoteRequest>()
  const groceryQuoteLoading = computed(() => !!pendingGroceryQuote.value)
  watch(includeNextDayQuotes, () => { void refreshTimelineAndGrocery() })

  // 4. AI 灵感主厨、清冰箱创编、厨房急救与大模型配置状态
  const aiChefMessage = ref<string>('')
  const aiPreferredPlatformId = ref<ShoppingPlatformId | null>(null)
  const aiPreferredPlatformName = ref('')
  const aiPlatformSummary = ref('')
  const aiMeta = ref<{ provider: string; mode: string; latencyMs: number } | null>(null)
  const lastChefAnswer = ref<AIChefAskResponse | null>(null)
  const llmConfig = ref<LLMConfigStatus | null>(null)

  // 5. 食光打卡日志与加载状态
  const logSummary = ref<CookingLogSummary | null>(null)
  const savingsReport = ref<SavingsReportResponse | null>(null)
  const savingsReportLoading = ref(false)
  let savingsReportLoadVersion = 0
  const bootstrapLoading = ref(false)
  const planLoading = ref(false)
  const loading = computed(() => bootstrapLoading.value || planLoading.value)
  const aiLoading = ref<boolean>(false)
  const isOfflineMode = ref(false)
  const offlineCacheTime = ref('')
  const retryingOnlineSync = ref(false)
  const offlineCacheTimes = new Map<OfflineCacheKey, string>()
  const menus = ref<MenuSummary[]>([])
  const savedBaskets = ref<SavedBasketItem[]>([])
  const activeMenuId = ref<string | null>(null)
  const activeMenu = ref<MenuDetail | null>(null)
  const dishCompareContext = shallowRef<{ recipeId: string; servings: number; menuId: string | null } | null>(null)
  const pantryIngredients = computed(() => (
    activeMenuId.value ? fridgeItems.value.map((item) => item.name) : personalPantryIngredients.value
  ))
  const myNickname = ref('')
  const recipeCatalog = shallowRef<Recipe[]>([])
  const privateRecipes = ref<Recipe[]>([])
  const privateRecipesLoaded = ref(false)
  let bootstrapPromise: Promise<void> | null = null
  let snapshotsRestored = false
  let menuSelectionVersion = 0
  let menuListVersion = 0
  let savedBasketListVersion = 0
  let planRequestVersion = 0
  let accountDataVersion = 0
  let pendingPlanRequests = 0

  const todayPlan = computed<DailyMealPlan | null>(() => days.value[0] ?? null)
  const todayDishes = computed<PlannedDish[]>(() => todayPlan.value?.dishes ?? [])

  watch(activeMenuId, (menuId) => {
    ingredientSubstitutions.value = readIngredientSubstitutions(menuId)
  }, { immediate: true, flush: 'sync' })
  watch(activeMenuId, () => {
    void loadBestValueDishes(bestValueSourceFilter.value)
  })
  watch(recommendationLocation, () => {
    if (seasonalHighlightsKey) void loadSeasonalHighlights()
  })
  watch(nearbyMarketsQuery, () => {
    ++nearbyMarketsLoadVersion
    nearbyMarkets.value = []
    nearbyMarketsStatus.value = 'idle'
  }, { flush: 'sync' })

  function setOfflineCacheTime(key: OfflineCacheKey, savedAt?: string): void {
    offlineCacheTimes.delete(key)
    if (savedAt) offlineCacheTimes.set(key, savedAt)
    offlineCacheTime.value = Array.from(offlineCacheTimes.values()).pop() ?? ''
    isOfflineMode.value = offlineCacheTimes.size > 0
  }

  function cacheOnlineSnapshot<T>(key: OfflineCacheKey, data: T): void {
    writeOfflineCache(key, data)
    setOfflineCacheTime(key)
  }

  function saveMenuSnapshot(): void {
    cacheOnlineSnapshot<MenuSnapshot>(offlineCacheKeys.menu, {
      menu: activeMenu.value,
      menus: menus.value,
      mode: mode.value,
      days: days.value,
      servings: servings.value,
      activePresetId: activePresetId.value,
      fridgeOnly: fridgeOnly.value,
      readyToCookIds: readyToCookIds.value,
    })
  }

  function restoreMenuSnapshot(menuId = activeMenuId.value): boolean {
    const cached = readOfflineCache<MenuSnapshot>(offlineCacheKeys.menu)
    const snapshot = cached?.data
    if (!snapshot || !Array.isArray(snapshot.days) || !Array.isArray(snapshot.menus)
      || (menuId && snapshot.menu?.id !== menuId)) return false
    if (!activeMenu.value && !days.value.length) {
      activeMenu.value = snapshot.menu
      activeMenuId.value = snapshot.menu?.id ?? null
      if (!menus.value.length) menus.value = snapshot.menus
      mode.value = snapshot.mode
      days.value = snapshot.days
      servings.value = snapshot.servings
      activePresetId.value = snapshot.activePresetId
      fridgeOnly.value = snapshot.fridgeOnly
      readyToCookIds.value = snapshot.readyToCookIds
      const member = snapshot.menu?.members.find((entry) => entry.is_me)
      if (member && member.nickname !== member.openid) myNickname.value = member.nickname
      if (snapshot.menu?.fridge_items) applyFridgeItems(snapshot.menu.fridge_items)
    }
    setOfflineCacheTime(offlineCacheKeys.menu, cached.savedAt)
    return true
  }

  function restoreGrocerySnapshot(scope?: GroceryScope): boolean {
    const cached = readOfflineCache<GrocerySnapshot>(offlineCacheKeys.grocery)
    const snapshot = cached?.data
    if (!snapshot || !snapshot.grocery || !Array.isArray(snapshot.recipeIds)
      || snapshot.quoteKey !== currentQuoteKey.value
      || snapshot.menuId !== activeMenuId.value || snapshot.mode !== mode.value
      || snapshot.grocery.servings !== servings.value
      || (scope !== undefined && (snapshot.scope?.id !== scope?.id
        || snapshot.excludePantryStaples !== excludePantryStaples.value))) return false
    const cachedSubstitutions = snapshot.ingredientSubstitutions ?? {}
    const substitutions = Object.entries(ingredientSubstitutions.value)
    if (Object.keys(cachedSubstitutions).length !== substitutions.length
      || substitutions.some(([fromKey, toName]) => cachedSubstitutions[fromKey] !== toName)) return false
    const recipeIds = snapshot.scope ? [snapshot.scope.id] : days.value.flatMap((day) => day.dishes.map((dish) => dish.recipe_id))
    if (snapshot.recipeIds.length !== recipeIds.length
      || snapshot.recipeIds.some((id, index) => id !== recipeIds[index])) return false
    if (scope === undefined) excludePantryStaples.value = snapshot.excludePantryStaples
    groceryRecipe.value = snapshot.scope
    grocery.value = snapshot.grocery
    pricedQuoteKey.value = snapshot.quoteKey
    pricedWeeklyPlanKey.value = snapshot.scope ? '' : snapshot.weeklyPlanKey ?? weeklyQuotePlanKey.value
    groceryQuoteFailed.value = false
    setOfflineCacheTime(offlineCacheKeys.grocery, cached.savedAt)
    return true
  }

  function restoreFridgeSnapshot(): boolean {
    const cached = readOfflineCache<FridgeSnapshot>(offlineCacheKeys.fridge)
    if (!cached?.data || cached.data.menuId !== activeMenuId.value || !Array.isArray(cached.data.items)) return false
    applyFridgeItems(cached.data.items)
    setOfflineCacheTime(offlineCacheKeys.fridge, cached.savedAt)
    return true
  }

  async function requestPlanEndpoint(payload: MealPlanRequest): Promise<MealPlanResponse> {
    return apiRequest<MealPlanResponse>('/api/v1/plans/generate', 'POST', payload)
  }

  async function bootstrap(): Promise<void> {
    if (bootstrapPromise) return bootstrapPromise
    if (activeMenu.value) return
    bootstrapLoading.value = true
    if (!snapshotsRestored) {
      snapshotsRestored = true
      const location = readOfflineCache<{ context: LocationContextResponse; query: string }>(SELECTED_LOCATION_CACHE_KEY)?.data
      if (location?.context) {
        locationQuery = location.query
        setLocationContext(location.context)
      }
      restoreMenuSnapshot()
      restoreFridgeSnapshot()
      if (!restoreGrocerySnapshot()) groceryQuoteFailed.value = days.value.some((day) => day.dishes.length > 0)
    }
    bootstrapPromise = initialize().finally(() => {
      bootstrapPromise = null
      bootstrapLoading.value = false
    })
    return bootstrapPromise
  }

  async function initialize(): Promise<void> {
    const cityLoad = loadCities()
    const [menuList] = await Promise.allSettled([
      loadMenus(),
      loadPresets(),
      loadPreferences(),
      loadCookingLogs(),
      loadLLMConfig(),
      loadPriceCalibrations(),
      cities.value.length ? Promise.resolve() : cityLoad,
      loadDataStatus(),
    ])
    await loadLocationContext()
    await syncCurrentMenu(menuList.status === 'fulfilled' && menuList.value)
  }

  async function syncCurrentMenu(menusLoaded: boolean, retry = false): Promise<void> {
    const menuId = activeMenuId.value
    if (menuId) {
      if (menusLoaded && !menus.value.some((entry) => entry.id === menuId)) {
        await clearRemovedMenu(menuId)
      } else if (!await refreshActiveMenu(true) && retry && activeMenuId.value === menuId) {
        await Promise.all([loadFridge(), refreshTimelineAndGrocery()])
      }
      return
    }
    const menu = defaultMenu()
    if (menu && await selectMenu(menu.id)) return
    if (!activeMenu.value) {
      await loadFridge()
      if (!activeMenu.value && (!days.value.length || retry)) await generatePlan()
      else if (!activeMenu.value && !currentGrocery.value) await refreshTimelineAndGrocery()
    }
  }

  async function retryOnlineSync(): Promise<void> {
    if (retryingOnlineSync.value) return
    retryingOnlineSync.value = true
    try {
      if (bootstrapPromise) await bootstrapPromise
      if (!isOfflineMode.value) return
      await Promise.all([
        loadMenus(true).then((loaded) => syncCurrentMenu(loaded, true)),
        loadBestValueDishes(bestValueSourceFilter.value),
      ])
    } finally {
      retryingOnlineSync.value = false
    }
  }

  function defaultMenu(): MenuSummary | undefined {
    return menus.value.find((menu) => menu.is_default && menu.my_role === 'owner') ?? menus.value[0]
  }

  async function loadMenus(silent = false): Promise<boolean> {
    const requestVersion = ++menuListVersion
    try {
      const list = await apiRequest<MenuSummary[]>(MENUS_URL)
      if (requestVersion !== menuListVersion) return false
      menus.value = list
      return true
    } catch (error) {
      if (requestVersion !== menuListVersion) return false
      if (!restoreMenuSnapshot() && !silent) showMenuError(error, '菜单列表加载失败')
      return false
    }
  }

  async function loadSavedBaskets(): Promise<boolean> {
    const requestVersion = ++savedBasketListVersion
    try {
      const list = await apiRequest<SavedBasketItem[]>(SAVED_BASKETS_URL)
      if (requestVersion === savedBasketListVersion) savedBaskets.value = list
      return true
    } catch (error) {
      if (requestVersion === savedBasketListVersion) showMenuError(error, '菜篮加载失败')
      return false
    }
  }

  async function saveCurrentTableAsBasket(name: string, note?: string): Promise<boolean> {
    const cleanName = name.trim()
    if (!cleanName || Array.from(cleanName).length > 36) {
      uni.showToast({ title: '请输入 1～36 字的菜篮名称', icon: 'none' })
      return false
    }
    const recipeIds = todayDishes.value.map((dish) => dish.recipe_id)
    if (!recipeIds.length || recipeIds.length > 20) {
      uni.showToast({ title: '菜篮可收藏 1～20 道菜', icon: 'none' })
      return false
    }
    const payload: SavedBasketCreate = {
      name: cleanName,
      servings: servings.value,
      recipe_ids: recipeIds,
      note: note?.trim() || undefined,
    }
    try {
      const basket = await apiRequest<SavedBasketItem>(SAVED_BASKETS_URL, 'POST', payload)
      ++savedBasketListVersion
      savedBaskets.value = [basket, ...savedBaskets.value.filter((item) => item.id !== basket.id)]
      return true
    } catch (error) {
      showMenuError(error, '菜篮保存失败')
      return false
    }
  }

  async function deleteSavedBasket(basketId: string): Promise<boolean> {
    if (savedBaskets.value.some((basket) => basket.id === basketId && basket.is_builtin)) return false
    try {
      await apiRequest(`${SAVED_BASKETS_URL}/${encodeURIComponent(basketId)}`, 'DELETE')
      ++savedBasketListVersion
      savedBaskets.value = savedBaskets.value.filter((basket) => basket.id !== basketId)
      return true
    } catch (error) {
      showMenuError(error, '菜篮删除失败')
      return false
    }
  }

  function rememberMenu(detail: MenuDetail): void {
    const index = menus.value.findIndex((menu) => menu.id === detail.id)
    const current = menus.value[index]
    const { id, title, owner_openid, is_default, my_role, servings, note, invite_code, member_count, dish_count, version, updated_at } = detail
    const fridge_item_count = detail.fridge_items?.length ?? detail.fridge_item_count
    if (current && (isOlderMenu(detail, current) || (
      current.version === version && current.updated_at === updated_at && current.fridge_item_count === fridge_item_count
    ))) return
    const summary: MenuSummary = { id, title, owner_openid, is_default, my_role, servings, note, invite_code, member_count, dish_count, fridge_item_count, version, updated_at }
    ++menuListVersion
    if (index >= 0) menus.value.splice(index, 1, summary)
    else menus.value.push(summary)
  }

  async function applyMenuDetail(detail: MenuDetail, generatedDay?: DailyMealPlan): Promise<boolean> {
    const previous = activeMenu.value
    if (activeMenuId.value !== detail.id || (previous && isOlderMenu(detail, previous))) return false
    activeMenu.value = detail
    applyOnlineFridgeItems(detail.fridge_items ?? [])
    const member = detail.members.find((item) => item.is_me)
    if (member && member.nickname !== member.openid) myNickname.value = member.nickname
    const scopedRecipeId = groceryRecipe.value?.id
    if (generatedDay || (scopedRecipeId && previous?.dishes.some((entry) => entry.recipe_id === scopedRecipeId)
      && !detail.dishes.some((entry) => entry.recipe_id === scopedRecipeId))) groceryRecipe.value = null
    if (mode.value !== 'daily') {
      saveMenuSnapshot()
      return refreshTimelineAndGrocery()
    }

    const sameTable = previous?.servings === detail.servings && previous.dishes.length === detail.dishes.length
      && previous.dishes.every((entry, index) => entry.recipe_id === detail.dishes[index].recipe_id)
    const previousDay = sameTable ? days.value[0] : undefined
    const recommendation = generatedDay ?? (previousDay?.algorithm_summary || previousDay?.weather_context ? previousDay : undefined)
    const recommendedDishes = new Map(recommendation?.dishes.map((dish) => [dish.recipe_id, dish]))
    if (!sameTable) {
      timeline.value = null
      grocery.value = null
      setOfflineCacheTime(offlineCacheKeys.grocery)
    }
    servings.value = detail.servings
    readyToCookIds.value = generatedDay ? [] : readyToCookIds.value.filter((id) => (
      detail.dishes.some((entry) => entry.recipe_id === id && entry.dish.ready_to_cook)
    ))
    days.value = [{
      day_index: 0,
      day_label: detail.title,
      dishes: detail.dishes.map(({ recipe_id, dish }) => {
        const recommended = recommendedDishes.get(recipe_id)
        const generated = generatedDay ? recommended : undefined
        return {
          ...dish,
          catalog_category: dish.catalog_category || recommended?.catalog_category || '',
          source_label: dish.source_label || recommended?.source_label || '',
          source_url: dish.source_url ?? recommended?.source_url ?? null,
          value_score: generated?.value_score ?? dish.value_score ?? recommended?.value_score,
          value_label: generated?.value_label || dish.value_label || recommended?.value_label,
          cheapest_platform_id: generated?.cheapest_platform_id ?? dish.cheapest_platform_id,
          cheapest_platform_name: generated?.cheapest_platform_name ?? dish.cheapest_platform_name,
          cheapest_dish_cost: generated?.cheapest_dish_cost ?? dish.cheapest_dish_cost,
          social_ratings: dish.social_ratings?.length ? dish.social_ratings : recommended?.social_ratings,
          estimated_protein_grams: generated?.estimated_protein_grams ?? dish.estimated_protein_grams ?? recommended?.estimated_protein_grams,
          protein_per_rmb: generated?.protein_per_rmb ?? dish.protein_per_rmb ?? recommended?.protein_per_rmb,
          dietary_tags: generated?.dietary_tags ?? dish.dietary_tags ?? recommended?.dietary_tags,
          fridge_coverage_ratio: generated?.fridge_coverage_ratio ?? dish.fridge_coverage_ratio,
          missing_core_ingredients: generated?.missing_core_ingredients ?? dish.missing_core_ingredients,
          fridge_matched_items: generated?.fridge_matched_items ?? dish.fridge_matched_items,
          recommend_reasons: recommended?.recommend_reasons ?? dish.recommend_reasons ?? [],
          use_ready_to_cook: readyToCookIds.value.includes(recipe_id),
        }
      }),
      total_estimated_cost: detail.total_estimated_cost,
      cost_per_person: detail.cost_per_person,
      total_calories: detail.total_calories,
      calories_per_person: detail.calories_per_person,
      serial_time_minutes: detail.serial_time_minutes,
      orchestrated_time_minutes: detail.orchestrated_time_minutes,
      fridge_hits: detail.fridge_hits,
      algorithm_summary: recommendation?.algorithm_summary ?? '',
      weather_context: recommendation?.weather_context ?? null,
    }]
    saveMenuSnapshot()
    return refreshTimelineAndGrocery()
  }

  async function activateMenu(detail: MenuDetail, selectionVersion: number): Promise<boolean> {
    if (selectionVersion !== menuSelectionVersion) return false
    rememberMenu(detail)
    const current = activeMenu.value
    const snapshot = current?.id === detail.id && isOlderMenu(detail, current) ? current : detail
    const changed = activeMenuId.value !== detail.id || mode.value !== 'daily'
    if (changed) {
      activeMenu.value = null
      timeline.value = null
      grocery.value = null
      groceryRecipe.value = null
      readyToCookIds.value = []
    }
    activeMenuId.value = detail.id
    activePresetId.value = null
    mode.value = 'daily'
    await applyMenuDetail(snapshot)
    return true
  }

  async function selectMenu(menuId: string): Promise<boolean> {
    const selectionVersion = ++menuSelectionVersion
    try {
      const detail = await apiRequest<MenuDetail>(menuUrl(menuId))
      return await activateMenu(detail, selectionVersion)
    } catch (error) {
      if (selectionVersion === menuSelectionVersion && !restoreMenuSnapshot(menuId)) showMenuError(error, '菜单加载失败')
      return false
    }
  }

  async function refreshActiveMenu(silent = false): Promise<boolean> {
    const menuId = activeMenuId.value
    if (!menuId) return false
    const selectionVersion = menuSelectionVersion
    try {
      const detail = await apiRequest<MenuDetail>(menuUrl(menuId))
      if (selectionVersion !== menuSelectionVersion || activeMenuId.value !== menuId) return false
      rememberMenu(detail)
      await applyMenuDetail(detail)
      if (!silent) uni.showToast({ title: '菜单已同步', icon: 'none' })
      return true
    } catch (error) {
      if (selectionVersion !== menuSelectionVersion || activeMenuId.value !== menuId) return false
      const message = error instanceof Error ? error.message : ''
      if (message === '菜单不存在' || message === '你不是这个菜单的成员' || /\((403|404)\)$/.test(message)) {
        if (await loadMenus(silent) && selectionVersion === menuSelectionVersion && !menus.value.some((menu) => menu.id === menuId)) {
          await clearRemovedMenu(menuId)
        }
        if (!silent) showMenuError(error, '菜单同步失败')
      } else if (!restoreMenuSnapshot(menuId) && !silent) {
        showMenuError(error, '菜单同步失败')
      }
      return false
    }
  }

  function showMenuError(error: unknown, fallback: string): void {
    const message = error instanceof Error && typeof error.message === 'string' ? error.message : fallback
    uni.showToast({ title: message, icon: 'none' })
  }

  async function handleMenuWriteError(error: unknown, menuId: string, fallback: string): Promise<void> {
    // apiRequest 保留后端的 detail，只有缺少 detail 时才保留 HTTP 状态码。
    const message = error instanceof Error ? error.message : ''
    if (mode.value === 'daily' && activeMenu.value?.id === menuId) servings.value = activeMenu.value.servings
    if (message === '菜单已更新，请刷新后再试' || /\(409\)$/.test(message)) {
      uni.showToast({ title: '菜单刚有更新，正在同步，请稍后重试', icon: 'none' })
      if (activeMenuId.value === menuId) await refreshActiveMenu(true)
      else await loadMenus()
      return
    }
    showMenuError(error, fallback)
  }

  async function saveMenuChange(menuId: string, request: Promise<MenuDetail>, generatedDay?: DailyMealPlan): Promise<boolean> {
    try {
      const detail = await request
      rememberMenu(detail)
      await applyMenuDetail(detail, generatedDay)
      return true
    } catch (error) {
      await handleMenuWriteError(error, menuId, '菜单修改失败')
      return false
    }
  }

  async function createMenu(title: string, count?: number, note?: string): Promise<boolean> {
    const cleanTitle = title.trim()
    if (!cleanTitle || Array.from(cleanTitle).length > 32) {
      uni.showToast({ title: '请输入 1～32 字的菜单名称', icon: 'none' })
      return false
    }
    const payload: MenuCreateRequest = { title: cleanTitle, servings: count, note, nickname: myNickname.value.trim() || undefined }
    const selectionVersion = ++menuSelectionVersion
    try {
      const detail = await apiRequest<MenuDetail>(MENUS_URL, 'POST', payload)
      rememberMenu(detail)
      await activateMenu(detail, selectionVersion)
      return true
    } catch (error) {
      showMenuError(error, '菜单创建失败')
      return false
    }
  }

  async function joinMenuByCode(inviteCode: string, nickname?: string): Promise<string | false> {
    const cleanCode = inviteCode.trim().toUpperCase()
    if (cleanCode.length < 4 || cleanCode.length > 16) {
      uni.showToast({ title: '请输入有效的邀请码', icon: 'none' })
      return false
    }
    const payload: MenuJoinRequest = { invite_code: cleanCode, nickname: nickname?.trim() || myNickname.value.trim() || undefined }
    const selectionVersion = ++menuSelectionVersion
    try {
      const detail = await apiRequest<MenuDetail>(`${MENUS_URL}/join`, 'POST', payload)
      rememberMenu(detail)
      await activateMenu(detail, selectionVersion)
      if (selectionVersion !== menuSelectionVersion || activeMenuId.value !== detail.id) {
        uni.showToast({ title: '已加入该共享菜单，可在菜单列表切换', icon: 'none' })
        return false
      }
      return detail.id
    } catch (error) {
      if (selectionVersion === menuSelectionVersion) showMenuError(error, '加入菜单失败')
      return false
    }
  }

  async function clearRemovedMenu(menuId: string): Promise<void> {
    if (activeMenuId.value !== menuId) return
    ++menuSelectionVersion
    activeMenuId.value = null
    activeMenu.value = null
    ++fridgeLoadVersion
    fridgeItems.value = []
    ++timelineAndGroceryRefreshVersion
    timeline.value = null
    grocery.value = null
    groceryRecipe.value = null
    if (mode.value === 'daily') {
      days.value = []
      readyToCookIds.value = []
    }
    setOfflineCacheTime(offlineCacheKeys.fridge)
    setOfflineCacheTime(offlineCacheKeys.grocery)
    saveMenuSnapshot()
    const fallback = defaultMenu()
    if (fallback && await selectMenu(fallback.id)) return
    if (activeMenuId.value) return
    await loadFridge()
    if (!activeMenuId.value) await refreshTimelineAndGrocery()
  }

  async function dismissMenu(menuId: string, action: 'leave' | 'delete'): Promise<void> {
    const menu = activeMenu.value?.id === menuId ? activeMenu.value : menus.value.find((item) => item.id === menuId)
    const query = versionQuery(menu?.version)
    try {
      if (action === 'leave') await apiRequest(`${menuUrl(menuId)}/leave${query}`, 'POST')
      else await apiRequest(`${menuUrl(menuId)}${query}`, 'DELETE')
      ++menuListVersion
      menus.value = menus.value.filter((item) => item.id !== menuId)
      await clearRemovedMenu(menuId)
    } catch (error) {
      await handleMenuWriteError(error, menuId, action === 'leave' ? '退出菜单失败' : '删除菜单失败')
    }
  }

  function leaveMenu(menuId: string): Promise<void> {
    return dismissMenu(menuId, 'leave')
  }

  function deleteMenu(menuId: string): Promise<void> {
    return dismissMenu(menuId, 'delete')
  }

  async function resetActiveMenuInviteCode(): Promise<void> {
    const menu = activeMenu.value
    if (!menu) return
    await saveMenuChange(menu.id, apiRequest<MenuDetail>(`${menuUrl(menu.id)}/invite-code/reset${versionQuery(menu.version)}`, 'POST'))
  }

  async function removeActiveMenuMember(memberOpenid: string): Promise<void> {
    const menu = activeMenu.value
    if (!menu) return
    const path = `${menuUrl(menu.id)}/members/${encodeURIComponent(memberOpenid)}${versionQuery(menu.version)}`
    await saveMenuChange(menu.id, apiRequest<MenuDetail>(path, 'DELETE'))
  }

  async function addDishToActiveMenu(recipeId: string, dishNote?: string): Promise<boolean> {
    const menu = activeMenu.value
    if (!menu) return false
    const payload: MenuDishAddRequest = { recipe_id: recipeId, expected_version: menu.version }
    if (dishNote !== undefined) payload.dish_note = dishNote
    return saveMenuChange(menu.id, apiRequest<MenuDetail>(`${menuUrl(menu.id)}/dishes`, 'POST', payload))
  }

  async function removeDishFromActiveMenu(recipeId: string): Promise<void> {
    const menu = activeMenu.value
    if (!menu) return
    const path = `${menuUrl(menu.id)}/dishes/${encodeURIComponent(recipeId)}${versionQuery(menu.version)}`
    await saveMenuChange(menu.id, apiRequest<MenuDetail>(path, 'DELETE'))
  }

  async function voteDishInActiveMenu(recipeId: string, dishNote?: string): Promise<void> {
    const menu = activeMenu.value
    if (!menu) return
    const payload: MenuDishVoteRequest = { dish_note: dishNote }
    const path = `${menuUrl(menu.id)}/dishes/${encodeURIComponent(recipeId)}/vote${versionQuery(menu.version)}`
    await saveMenuChange(menu.id, apiRequest<MenuDetail>(path, 'POST', payload))
  }

  async function loadRecipeCatalog(): Promise<void> {
    const loadVersion = ++recipeCatalogLoadVersion
    try {
      const recipes = await apiRequest<Recipe[]>('/api/v1/recipes')
      if (loadVersion === recipeCatalogLoadVersion) recipeCatalog.value = recipes
    } catch (error) {
      if (loadVersion === recipeCatalogLoadVersion) showMenuError(error, '菜谱库加载失败')
    }
  }

  async function loadPrivateRecipes(): Promise<boolean> {
    const loadVersion = ++privateRecipesLoadVersion
    try {
      const recipes = await apiRequest<Recipe[]>('/api/v1/recipes?source_type=private')
      if (loadVersion === privateRecipesLoadVersion) {
        privateRecipes.value = recipes.filter((recipe) => recipe.source_type === 'private')
        privateRecipesLoaded.value = true
      }
      return true
    } catch {
      return false
    }
  }

  function isSharedPrivateRecipe(recipeId: string): boolean {
    // 个人菜谱目录与收藏接口使用相同的可见范围，不带共享菜单上下文。
    return privateRecipesLoaded.value && !privateRecipes.value.some(({ id }) => id === recipeId)
  }

  async function refreshRecipeCollections(): Promise<void> {
    invalidateInflightGetRequests('/api/v1/recipes')
    invalidateRecommendations()
    await Promise.all([
      loadPrivateRecipes(),
      loadRecipeCatalog(),
      loadBestValueDishes(bestValueSourceFilter.value),
    ])
  }

  async function importRecipeNote(payload: RecipeNoteImportRequest): Promise<RecipeNoteImportResponse> {
    const result = await apiRequest<RecipeNoteImportResponse>('/api/v1/recipes/import-note', 'POST', payload)
    let refreshGrocery = false
    if (result.saved) {
      privateRecipes.value = [result.recipe, ...privateRecipes.value.filter((recipe) => recipe.id !== result.recipe.id)]
      refreshGrocery = invalidateGroceryCache((_, recipeIds) => recipeIds.includes(result.recipe.id))
    }
    if (result.added_to_menu && payload.add_to_menu_id) {
      invalidateInflightGetRequests(menuUrl(payload.add_to_menu_id), MENUS_URL)
      invalidateGroceryCache((menuId) => menuId === payload.add_to_menu_id)
    }
    const refreshActive = result.added_to_menu && payload.add_to_menu_id === activeMenuId.value
    await Promise.all([
      result.saved && refreshRecipeCollections(),
      refreshActive ? refreshActiveMenu(true) : result.added_to_menu && loadMenus(true),
      refreshGrocery && !refreshActive && refreshTimelineAndGrocery(),
    ])
    return result
  }

  async function deletePrivateRecipe(recipeId: string): Promise<boolean> {
    try {
      await apiRequest(`${PRIVATE_RECIPES_URL}/${encodeURIComponent(recipeId)}`, 'DELETE')
    } catch (error) {
      showMenuError(error, '私房菜谱删除失败')
      return false
    }
    privateRecipes.value = privateRecipes.value.filter((recipe) => recipe.id !== recipeId)
    recipeCatalog.value = recipeCatalog.value.filter((recipe) => recipe.id !== recipeId)
    invalidateGroceryCache((_, recipeIds) => recipeIds.includes(recipeId))
    const wasGroceryRecipe = groceryRecipe.value?.id === recipeId
    if (wasGroceryRecipe) groceryRecipe.value = null
    const wasMenuDish = activeMenu.value?.dishes.some((entry) => entry.recipe_id === recipeId)
    if (wasMenuDish && activeMenuId.value) invalidateInflightGetRequests(menuUrl(activeMenuId.value))
    await Promise.all([
      refreshRecipeCollections(),
      wasMenuDish ? refreshActiveMenu(true) : wasGroceryRecipe && refreshTimelineAndGrocery(),
    ])
    return true
  }

  function invalidateRecommendations(menuIds?: (string | null)[]): void {
    invalidateInflightGetRequests(BEST_VALUE_URL)
    // 老版快照只保存最近一次查询，菜单范围在 query 中。
    if (menuIds) {
      for (const menuId of menuIds) removeCacheByPrefix(bestValueCachePrefix(menuId))
      const legacyQuery = readOfflineCache<BestValueSnapshot>(offlineCacheKeys.bestValue)?.data?.query
      if (typeof legacyQuery === 'string') {
        const legacyMenu = legacyQuery.split('&').find((part) => part.startsWith('menu_id='))
        if (menuIds.some((id) => legacyMenu === (id ? `menu_id=${encodeURIComponent(id)}` : undefined))) {
          removeCacheByPrefix(offlineCacheKeys.bestValue)
        }
      }
    } else {
      removeCacheByPrefix(offlineCacheKeys.bestValueSWR)
      removeCacheByPrefix(offlineCacheKeys.bestValue)
    }
    if (!menuIds || menuIds.includes(activeMenuId.value)) {
      ++bestValueLoadVersion
      bestValueKey = ''
      bestValueSavedAt = ''
      bestValueRequest = undefined
      setOfflineCacheTime(offlineCacheKeys.bestValue)
      bestValueDishes.value = []
      bestValueLoading.value = false
      bestValueError.value = false
      ++bestValueRevision.value
    }
    if (!menuIds || menuIds.includes(null)) {
      invalidateInflightGetRequests(SEASONAL_HIGHLIGHTS_URL)
      removeCacheByPrefix(offlineCacheKeys.seasonalHighlights)
      const reload = Boolean(seasonalHighlightsKey)
      ++seasonalHighlightsLoadVersion
      seasonalHighlightsKey = ''
      seasonalHighlightsRequest = undefined
      seasonalHighlights.value = null
      if (reload) void loadSeasonalHighlights()
    }
  }

  function invalidateGroceryCache(
    matches: (menuId: string | null, recipeIds: string[]) => boolean = () => true,
  ): boolean {
    const cached = readOfflineCache<GrocerySnapshot>(offlineCacheKeys.grocery)?.data
    if (cached && Array.isArray(cached.recipeIds) && matches(cached.menuId, cached.recipeIds)) {
      removeCacheByPrefix(offlineCacheKeys.grocery)
    }
    const recipeIds = groceryRecipe.value ? [groceryRecipe.value.id] : days.value.flatMap((day) => day.dishes.map((dish) => dish.recipe_id))
    const affectsCurrentQuote = matches(activeMenuId.value, recipeIds)
    if (affectsCurrentQuote) {
      grocery.value = null
      setOfflineCacheTime(offlineCacheKeys.grocery)
    }
    const pending = pendingGroceryQuote.value
    if (pending && matches(pending.menu_id ?? null, pending.recipe_ids)) {
      ++timelineAndGroceryRefreshVersion
      pendingGroceryQuote.value = undefined
    }
    return affectsCurrentQuote
  }

  function setDietaryGoal(goal: DietaryGoal): void {
    if (dietaryGoal.value !== goal) {
      dietaryGoal.value = goal
      try {
        uni.setStorageSync(DIETARY_GOAL_KEY, goal)
      } catch {
        // 本地存储不可用时仍在当前会话应用。
      }
    }
    if (bestValueDietaryGoal.value !== goal) void loadBestValueDishes(bestValueSourceFilter.value, goal)
  }

  function loadBestValueDishes(sourceFilter?: string, goal = bestValueDietaryGoal.value, seasonalOnly = bestValueSeasonalOnly.value): Promise<void> {
    const menuId = activeMenuId.value
    const location = recommendationLocation.value
    const filters = encodeQuery({
      source_filter: sourceFilter, menu_id: menuId,
      dietary_goal: goal === 'all' ? undefined : goal,
      seasonal_only: seasonalOnly ? true : undefined,
    })
    const query = filters ? `${location}&${filters}` : location
    const key = bestValueCachePrefix(menuId) + query
    if (bestValueKey === key && bestValueRequest) return bestValueRequest
    const loadVersion = ++bestValueLoadVersion
    const isCurrent = () => loadVersion === bestValueLoadVersion && menuId === activeMenuId.value
      && location === recommendationLocation.value
    if (bestValueKey !== key) {
      const cached = readCacheEntry<BestValueDishItem[]>(key, RECOMMENDATION_CACHE_TTL_MS)
      const legacy = cached ? null : readCacheEntry<BestValueSnapshot>(offlineCacheKeys.bestValue, RECOMMENDATION_CACHE_TTL_MS)
      if (cached && !cached.isExpired && Array.isArray(cached.data)) {
        bestValueDishes.value = cached.data
        bestValueSavedAt = cached.savedAt
      } else if (legacy && !legacy.isExpired && legacy.data?.query === query && Array.isArray(legacy.data.items)) {
        bestValueDishes.value = legacy.data.items
        bestValueSavedAt = legacy.savedAt
      } else {
        bestValueDishes.value = []
        bestValueSavedAt = ''
      }
      bestValueKey = key
      bestValueSourceFilter.value = sourceFilter ?? ''
      bestValueDietaryGoal.value = goal
      bestValueSeasonalOnly.value = seasonalOnly
      setOfflineCacheTime(offlineCacheKeys.bestValue)
    }
    bestValueError.value = false
    bestValueLoading.value = !bestValueSavedAt
    bestValueRequest = apiRequest<BestValueDishesResponse>(`${BEST_VALUE_URL}?${query}`)
      .then((response) => {
        if (!isCurrent()) return
        bestValueDishes.value = response.items
        bestValueSavedAt = writeOfflineCache(key, response.items)
        setOfflineCacheTime(offlineCacheKeys.bestValue)
      })
      .catch(() => {
        if (!isCurrent()) return
        if (bestValueSavedAt) setOfflineCacheTime(offlineCacheKeys.bestValue, bestValueSavedAt)
        else bestValueError.value = true
      })
      .finally(() => {
        if (loadVersion !== bestValueLoadVersion) return
        bestValueRequest = undefined
        bestValueLoading.value = false
      })
    return bestValueRequest
  }

  function loadSeasonalHighlights(): Promise<void> {
    const location = recommendationLocation.value
    const month = new Date(Date.now() + 8 * 60 * 60 * 1000).getUTCMonth() + 1
    const query = `month=${month}&${location}`
    const key = offlineCacheKeys.seasonalHighlights + query
    if (seasonalHighlightsKey === key && seasonalHighlightsRequest) return seasonalHighlightsRequest
    const loadVersion = ++seasonalHighlightsLoadVersion
    if (seasonalHighlightsKey !== key) {
      const cached = readCacheEntry<SeasonalHighlightsResponse>(key, RECOMMENDATION_CACHE_TTL_MS)
      seasonalHighlights.value = cached && !cached.isExpired && Array.isArray(cached.data?.produce_names) ? cached.data : null
      seasonalHighlightsKey = key
    }
    seasonalHighlightsRequest = apiRequest<SeasonalHighlightsResponse>(`${SEASONAL_HIGHLIGHTS_URL}?${query}`)
      .then((response) => {
        if (loadVersion !== seasonalHighlightsLoadVersion || location !== recommendationLocation.value) return
        seasonalHighlights.value = response
        writeOfflineCache(key, response)
      })
      .catch(() => {
        // 保留最近一次加载成功的应季提示。
      })
      .finally(() => {
        if (loadVersion === seasonalHighlightsLoadVersion) seasonalHighlightsRequest = undefined
      })
    return seasonalHighlightsRequest
  }

  function compareDish(recipeId: string): Promise<DishCompareResponse> {
    const table = days.value.find((day) => day.dishes.some((dish) => dish.recipe_id === recipeId)) ?? todayPlan.value
    const menuRecipeIds = (table?.dishes ?? activeMenu.value?.dishes ?? []).map((dish) => dish.recipe_id)
    const { city, district, poi_name, lat, lng, city_tier_factor } = locationParams()
    const menuId = activeMenu.value?.id ?? null
    const context = dishCompareContext.value
    const payload: DishCompareRequest & { menu_id?: string } = {
      servings: context?.recipeId === recipeId && context.menuId === menuId ? context.servings : servings.value,
      ...(menuId ? { menu_id: menuId } : {}),
      menu_recipe_ids: [...new Set(menuRecipeIds.filter((id) => id !== recipeId))],
      city, district, poi_name, lat, lng, city_tier_factor,
      ...platformBenefits(),
      ...platformFilters(),
    }
    return apiRequest<DishCompareResponse>(`/api/v1/recipes/${encodeURIComponent(recipeId)}/compare`, 'POST', payload)
  }

  async function loadCities(): Promise<void> {
    const loadVersion = ++citiesLoadVersion
    if (!cities.value.length) {
      const cached = readCacheEntry<CityProfile[]>(offlineCacheKeys.cities, 30 * CACHE_DAY_MS)
      if (cached && !cached.isExpired && Array.isArray(cached.data)) cities.value = cached.data
    }
    try {
      const list = await apiRequest<CityProfile[]>('/api/v1/location/cities')
      if (loadVersion !== citiesLoadVersion || !Array.isArray(list)) return
      cities.value = list
      writeOfflineCache(offlineCacheKeys.cities, list)
    } catch {
      // 保留已加载的城市，允许使用 GPS。
    }
  }

  async function loadDataStatus(): Promise<void> {
    if (syncingData.value) return
    const loadVersion = ++dataStatusLoadVersion
    try {
      const status = await apiRequest<DynamicDataStatus>('/api/v1/data/status')
      if (loadVersion === dataStatusLoadVersion) dataStatus.value = status
    } catch {
      // 保留最近一次数据状态。
    }
  }

  async function syncDynamicData(maxRecipes = 1200): Promise<DynamicSyncResponse | null> {
    if (syncingData.value) return null
    syncingData.value = true
    ++dataStatusLoadVersion
    try {
      const payload: SyncDataRequest = { sync_recipes: true, max_recipes: maxRecipes, sync_market: true }
      const result = await apiRequest<DynamicSyncResponse>('/api/v1/data/sync', 'POST', payload)
      dataStatus.value = result.status
      await Promise.all([loadRecipeCatalog(), refreshTimelineAndGrocery()])
      return result
    } finally {
      syncingData.value = false
    }
  }

  async function loadPresets(): Promise<void> {
    try {
      const data = await apiRequest<ScenePreset[]>('/api/v1/presets', 'GET')
      if (Array.isArray(data) && data.length > 0) {
        presets.value = data
      }
    } catch {
      // 保持内置预设兜底
    }
  }

  async function loadPreferences(): Promise<void> {
    const ticket = locationRequest
    const version = accountDataVersion
    try {
      const pref = await apiRequest<UserPreferences>('/api/v1/preferences', 'GET')
      if (version !== accountDataVersion) return
      if (!activeMenu.value && !days.value.length) servings.value = pref.default_servings ?? 2
      meatRatio.value = pref.meat_ratio ?? 0.5
      maxPrepComplexity.value = pref.max_complexity ?? 3
      maxCookComplexity.value = pref.max_complexity ?? 3
      budgetPerMeal.value = pref.budget_per_meal ?? 65
      excludedIngredients.value = pref.excluded_ingredients ?? []
      likedRecipeIds.value = pref.liked_recipe_ids ?? []
      personalPantryIngredients.value = pref.pantry_ingredients ?? []
      if (ticket === locationRequest && !locating.value) {
        const savedCity = pref.city_name || DEFAULT_CITY
        if (locationCtx.value && locationCtx.value.city_name !== savedCity) {
          locationCtx.value = null
          poiName.value = ''
          districtName.value = ''
          locationQuery = ''
          removeCacheByPrefix(SELECTED_LOCATION_CACHE_KEY)
        }
        cityTierFactor.value = pref.city_factor ?? 1.0
        cityName.value = savedCity
      }
    } catch {
      // 使用默认本地偏好
    }
  }

  async function savePreferences(partial?: Partial<UserPreferences>, locationTicket?: number): Promise<boolean> {
    if (locationTicket !== undefined && locationTicket !== locationRequest) return false
    const ticket = locationRequest
    const version = accountDataVersion
    const updateSavedCity = locationTicket === undefined && !locating.value
    const payload: UserPreferences = {
      default_servings: partial?.default_servings ?? servings.value,
      meat_ratio: partial?.meat_ratio ?? meatRatio.value,
      max_complexity: partial?.max_complexity ?? maxCookComplexity.value,
      budget_per_meal: partial?.budget_per_meal ?? budgetPerMeal.value,
      excluded_ingredients: partial?.excluded_ingredients ?? excludedIngredients.value,
      liked_recipe_ids: partial?.liked_recipe_ids ?? likedRecipeIds.value,
      pantry_ingredients: partial?.pantry_ingredients ?? personalPantryIngredients.value,
      city_factor: partial?.city_factor ?? cityTierFactor.value,
      city_name: partial?.city_name ?? cityName.value,
    }
    try {
      const saved = await apiRequest<UserPreferences>('/api/v1/preferences', 'PUT', payload)
      if (version !== accountDataVersion) return false
      if (locationTicket !== undefined && locationTicket !== locationRequest) return false
      servings.value = saved.default_servings
      budgetPerMeal.value = saved.budget_per_meal
      excludedIngredients.value = saved.excluded_ingredients
      likedRecipeIds.value = saved.liked_recipe_ids
      personalPantryIngredients.value = saved.pantry_ingredients
      if (updateSavedCity && ticket === locationRequest) {
        cityTierFactor.value = saved.city_factor
        cityName.value = saved.city_name
      }
      return true
    } catch {
      return false
    }
  }

  async function applyPreset(preset: ScenePreset): Promise<boolean> {
    if (loading.value || aiLoading.value || locating.value) return false
    const previous = {
      activePresetId: activePresetId.value, servings: servings.value, meatRatio: meatRatio.value,
      maxPrepComplexity: maxPrepComplexity.value, maxCookComplexity: maxCookComplexity.value,
      budgetPerMeal: budgetPerMeal.value, lunchboxOnly: lunchboxOnly.value, fridgeOnly: fridgeOnly.value,
      preferredFlavors: preferredFlavors.value,
    }
    activePresetId.value = preset.id
    servings.value = preset.servings
    meatRatio.value = preset.meat_ratio
    maxPrepComplexity.value = preset.max_prep_complexity
    maxCookComplexity.value = preset.max_cook_complexity
    budgetPerMeal.value = preset.budget_per_meal
    lunchboxOnly.value = preset.lunchbox_only
    fridgeOnly.value = preset.id === 'clear_fridge'
    preferredFlavors.value = [...preset.preferred_flavors]
    if (await generatePlan('daily')) return true
    activePresetId.value = previous.activePresetId
    servings.value = previous.servings
    meatRatio.value = previous.meatRatio
    maxPrepComplexity.value = previous.maxPrepComplexity
    maxCookComplexity.value = previous.maxCookComplexity
    budgetPerMeal.value = previous.budgetPerMeal
    lunchboxOnly.value = previous.lunchboxOnly
    fridgeOnly.value = previous.fridgeOnly
    preferredFlavors.value = previous.preferredFlavors
    return false
  }

  function applyScenePreset(presetId: string): Promise<boolean> {
    const preset = presets.value.find(({ id }) => id === presetId) ?? FALLBACK_PRESETS.find(({ id }) => id === presetId)
    return preset ? applyPreset(preset) : Promise.resolve(false)
  }

  function drawBlindBox(params: { budget: number; theme: BlindBoxTheme; seed: number }): Promise<BlindBoxResponse> {
    const { city, poi_name, district, lat, lng } = locationParams()
    const payload: BlindBoxRequest = {
      ...params, servings: servings.value, city, poi_name, district, lat, lng, menu_id: activeMenuId.value,
      ...platformBenefits(),
      ...platformFilters(),
    }
    return apiRequest<BlindBoxResponse>('/api/v1/plans/blind-box', 'POST', payload)
  }

  function applyBlindBoxToMenu(dishes: PlannedDish[]): Promise<boolean> {
    if (!dishes.length) return Promise.resolve(false)
    return applyTableToActiveMenu(
      dishes.map((dish) => dish.recipe_id),
      dishes[0].servings,
      dishes.filter((dish) => dish.use_ready_to_cook).map((dish) => dish.recipe_id),
      { saveFailed: '采用盲盒菜单失败', groceryFailed: '已采用这桌，采购清单刷新失败，请重试' },
    )
  }

  async function applySavedBasket(basket: SavedBasketItem): Promise<boolean> {
    const applied = await applyTableToActiveMenu(basket.recipe_ids, basket.servings, [], {
      saveFailed: '复用菜篮失败',
      groceryFailed: '菜篮已应用，采购清单刷新失败，请重试',
    })
    if (applied) includeNextDayQuotes.value = true
    return applied
  }

  async function applyTableToActiveMenu(
    recipeIds: string[],
    count: number,
    readyToCookRecipeIds: string[],
    messages: { saveFailed: string; groceryFailed: string },
  ): Promise<boolean> {
    if (!recipeIds.length || loading.value || aiLoading.value || locating.value) return false
    const menu = activeMenu.value
    if (!menu) {
      uni.showToast({ title: '请先选择菜单', icon: 'none' })
      return false
    }
    const selectionVersion = menuSelectionVersion
    const payload: MenuUpdateRequest = {
      recipe_ids: recipeIds,
      servings: count,
      expected_version: menu.version,
    }
    ++pendingPlanRequests
    planLoading.value = true
    try {
      const detail = await apiRequest<MenuDetail>(menuUrl(menu.id), 'PUT', payload)
      rememberMenu(detail)
      if (selectionVersion !== menuSelectionVersion || activeMenu.value?.id !== menu.id) return false
      if (isOlderMenu(detail, activeMenu.value)) {
        uni.showToast({ title: '菜单刚有更新，请重试', icon: 'none' })
        return false
      }
      mode.value = 'daily'
      activePresetId.value = null
      fridgeOnly.value = false
      readyToCookIds.value = readyToCookRecipeIds
      groceryRecipe.value = null
      grocery.value = null
      timeline.value = null
      if (await applyMenuDetail(detail)) {
        return selectionVersion === menuSelectionVersion && activeMenu.value?.id === menu.id
      }
      if (selectionVersion === menuSelectionVersion) {
        uni.showToast({ title: messages.groceryFailed, icon: 'none' })
      }
      return false
    } catch (error) {
      await handleMenuWriteError(error, menu.id, messages.saveFailed)
      return false
    } finally {
      planLoading.value = --pendingPlanRequests > 0
    }
  }

  async function applyGeneratedPlan(plan: MealPlanResponse, menu: MenuDetail | null): Promise<boolean> {
    const day = plan.days[0]
    if (menu && plan.mode === 'daily' && day) {
      const requestVersion = planRequestVersion
      const selectionVersion = menuSelectionVersion
      const payload: MenuUpdateRequest = {
        servings: plan.servings,
        recipe_ids: day.dishes.map((dish) => dish.recipe_id),
        expected_version: menu.version,
      }
      const saved = await saveMenuChange(menu.id, apiRequest<MenuDetail>(menuUrl(menu.id), 'PUT', payload), day)
      if (saved && mode.value === 'weekly' && requestVersion === planRequestVersion && selectionVersion === menuSelectionVersion
        && activeMenu.value?.id === menu.id) {
        mode.value = 'daily'
        await applyMenuDetail(activeMenu.value, day)
      }
      return saved
    }
    mode.value = plan.mode
    days.value = plan.days
    servings.value = plan.servings
    readyToCookIds.value = []
    groceryRecipe.value = null
    saveMenuSnapshot()
    await refreshTimelineAndGrocery()
    return true
  }

  async function generatePlan(planMode = mode.value): Promise<boolean> {
    const requestVersion = ++planRequestVersion
    const selectionVersion = menuSelectionVersion
    const menu = activeMenu.value
    const selectedMode = mode.value
    ++pendingPlanRequests
    planLoading.value = true
    try {
      const req: MealPlanRequest = {
        preset_id: activePresetId.value,
        dietary_goal: dietaryGoal.value === 'all' ? undefined : dietaryGoal.value,
        menu_id: activeMenuId.value || null,
        mode: planMode,
        days: planMode === 'daily' ? 1 : 5,
        servings: servings.value,
        meat_ratio: meatRatio.value,
        max_prep_complexity: maxPrepComplexity.value,
        max_cook_complexity: maxCookComplexity.value,
        budget_per_meal: budgetPerMeal.value,
        lunchbox_only: lunchboxOnly.value,
        fridge_only: fridgeOnly.value,
        // 菜单库存由后端按 menu_id 读取，避免已用完的食材被当成无数量限制的常备食材。
        pantry_ingredients: activeMenuId.value ? [] : pantryIngredients.value,
        preferred_flavors: preferredFlavors.value,
        liked_recipe_ids: likedRecipeIds.value,
        excluded_ingredients: excludedIngredients.value,
        ...locationParams(),
        weather_temp_c: locationCtx.value?.weather_temp_c ?? null,
        variation_seed: variationSeed.value || undefined,
      }
      const res = await requestPlanEndpoint(req)
      if (requestVersion !== planRequestVersion || selectionVersion !== menuSelectionVersion
        || activeMenuId.value !== (menu?.id ?? null) || selectedMode !== mode.value) return false
      if (req.fridge_only && planMode === 'daily' && !res.days[0]?.dishes.length) {
        const title = req.preset_id === 'clear_fridge'
          ? '暂无仅靠该临期食材的现成菜谱，已保留原菜单'
          : '冰箱现有食材暂无匹配菜谱，已保留原菜单'
        uni.showToast({ title, icon: 'none' })
        return false
      }
      return await applyGeneratedPlan(res, menu)
    } catch (err) {
      if (requestVersion !== planRequestVersion || selectionVersion !== menuSelectionVersion || activeMenuId.value !== (menu?.id ?? null)) return false
      if (mode.value === 'daily' && activeMenu.value) servings.value = activeMenu.value.servings
      if (!restoreMenuSnapshot()) showMenuError(err, '排菜请求失败')
      return false
    } finally {
      planLoading.value = --pendingPlanRequests > 0
    }
  }

  async function toggleFridgeOnly(enabled = !fridgeOnly.value, planMode = mode.value): Promise<boolean> {
    if (loading.value || aiLoading.value || locating.value) return false
    const previous = fridgeOnly.value
    fridgeOnly.value = enabled
    const applied = await generatePlan(planMode)
    if (!applied) fridgeOnly.value = previous
    return applied
  }

  async function refreshTableVariation(): Promise<void> {
    if (loading.value || aiLoading.value || locating.value) return
    ++variationSeed.value
    if (await generatePlan('daily')) {
      aiChefMessage.value = ''
      aiMeta.value = null
      clearAiPlatformDetails()
    }
  }

  function clearAiPlatformDetails(): void {
    aiPreferredPlatformId.value = null
    aiPreferredPlatformName.value = ''
    aiPlatformSummary.value = ''
  }

  async function inspireByPrompt(promptText: string): Promise<void> {
    const clean = promptText.trim()
    if (clean.length < 2) {
      uni.showToast({ title: '请至少输入 2 个字描述您的用餐想法', icon: 'none' })
      return
    }
    if (aiLoading.value) return
    const requestVersion = ++planRequestVersion
    const selectionVersion = menuSelectionVersion
    const menu = activeMenu.value
    aiLoading.value = true
    try {
      const { city, district, poi_name, lat, lng, city_tier_factor } = locationParams()
      const payload: AIInspireRequest = {
        prompt: clean,
        menu_id: activeMenuId.value || null,
        city, district, poi_name, lat, lng, city_tier_factor,
        ...platformBenefits(),
      }
      const res = await apiRequest<AIInspireResponse>('/api/v1/ai/inspire', 'POST', payload)
      if (requestVersion !== planRequestVersion || selectionVersion !== menuSelectionVersion || activeMenuId.value !== (menu?.id ?? null)) return
      activePresetId.value = null

      if (res.parsed_request) {
        meatRatio.value = res.parsed_request.meat_ratio ?? meatRatio.value
        lunchboxOnly.value = Boolean(res.parsed_request.lunchbox_only)
        if (!activeMenuId.value && res.parsed_request.pantry_ingredients?.length) {
          for (const ing of res.parsed_request.pantry_ingredients) {
            if (!personalPantryIngredients.value.includes(ing)) {
              personalPantryIngredients.value.push(ing)
            }
          }
        }
      }

      if (await applyGeneratedPlan(res.plan, menu) && requestVersion === planRequestVersion
        && selectionVersion === menuSelectionVersion && activeMenuId.value === (menu?.id ?? null)) {
        aiChefMessage.value = res.chef_message
        aiPreferredPlatformId.value = res.preferred_platform_id ?? null
        aiPreferredPlatformName.value = res.preferred_platform_name ?? ''
        aiPlatformSummary.value = res.estimated_best_platform_summary ?? ''
        aiMeta.value = {
          provider: res.provider_used,
          mode: res.dispatch_mode,
          latencyMs: Math.round(res.latency_ms),
        }
      }
    } catch (err) {
      if (requestVersion !== planRequestVersion || selectionVersion !== menuSelectionVersion) return
      const msg = err instanceof Error ? err.message : 'AI 灵感排菜暂时繁忙'
      uni.showToast({ title: msg, icon: 'none' })
    } finally {
      aiLoading.value = false
    }
  }

  async function createFridgeRecipe(tasteHint = '家常快手', saveToPrivate = true): Promise<void> {
    if (!pantryIngredients.value.length) {
      uni.showToast({ title: '请先添加至少 1 样冰箱现有食材', icon: 'none' })
      return
    }
    if (aiLoading.value) return
    const selectionVersion = menuSelectionVersion
    const menuId = activeMenuId.value
    const currentMode = mode.value
    aiLoading.value = true
    try {
      const res = await apiRequest<AIFridgeRecipeResponse>('/api/v1/ai/fridge-recipe', 'POST', {
        ingredients: pantryIngredients.value,
        servings: servings.value,
        taste_hint: tasteHint,
        save_to_private: saveToPrivate,
      })
      if (selectionVersion !== menuSelectionVersion || menuId !== activeMenuId.value || currentMode !== mode.value) return
      aiChefMessage.value = res.chef_tip
      clearAiPlatformDetails()
      aiMeta.value = {
        provider: res.provider_used,
        mode: res.dispatch_mode,
        latencyMs: Math.round(res.latency_ms),
      }

      if (mode.value === 'daily' && activeMenu.value && saveToPrivate) {
        if (await addDishToActiveMenu(res.dish.recipe_id)) uni.showToast({ title: `已创编：${res.dish.name}`, icon: 'none' })
        return
      }

      if (!days.value.length) {
        days.value = [
          {
            day_index: 0,
            day_label: '今日主厨清冰箱特调',
            dishes: [res.dish],
            total_estimated_cost: res.dish.estimated_dish_cost,
            cost_per_person: Number((res.dish.estimated_dish_cost / servings.value).toFixed(1)),
            total_calories: res.dish.total_calories,
            calories_per_person: Math.round(res.dish.total_calories / servings.value),
            serial_time_minutes: res.dish.total_time_minutes,
            orchestrated_time_minutes: res.dish.total_time_minutes,
            fridge_hits: [...pantryIngredients.value],
            algorithm_summary: '',
            weather_context: null,
          },
        ]
      } else {
        const d0 = days.value[0]
        d0.dishes.unshift(res.dish)
        recomputeDaySummary(d0)
      }
      saveMenuSnapshot()
      await refreshTimelineAndGrocery()
      uni.showToast({ title: `已创编：${res.dish.name}`, icon: 'none' })
    } catch (err) {
      const msg = err instanceof Error ? err.message : '清冰箱创编失败'
      uni.showToast({ title: msg, icon: 'none' })
    } finally {
      aiLoading.value = false
    }
  }

  async function askChef(question: string): Promise<void> {
    const clean = question.trim()
    if (clean.length < 2) {
      uni.showToast({ title: '请输入您的厨房疑问', icon: 'none' })
      return
    }
    aiLoading.value = true
    try {
      const contextDishes = todayDishes.value.map((d) => d.name)
      const res = await apiRequest<AIChefAskResponse>('/api/v1/ai/ask', 'POST', {
        question: clean,
        context_dishes: contextDishes,
      })
      lastChefAnswer.value = res
    } catch (err) {
      const msg = err instanceof Error ? err.message : '主厨急救问答请求失败'
      uni.showToast({ title: msg, icon: 'none' })
    } finally {
      aiLoading.value = false
    }
  }

  function recomputeDaySummary(day: DailyMealPlan): void {
    const totalCost = day.dishes.reduce((acc, item) => acc + item.estimated_dish_cost, 0)
    const totalCal = day.dishes.reduce((acc, item) => acc + item.total_calories, 0)
    const count = Math.max(1, servings.value)
    day.total_estimated_cost = Number(totalCost.toFixed(1))
    day.cost_per_person = Number((totalCost / count).toFixed(1))
    day.total_calories = Math.round(totalCal)
    day.calories_per_person = Math.round(totalCal / count)
  }

  async function swapDish(dayIndex: number, dish: PlannedDish): Promise<void> {
    const day = days.value[dayIndex]
    if (!day) return
    const menu = mode.value === 'daily' && dayIndex === 0 && activeMenu.value?.dishes.some((entry) => entry.recipe_id === dish.recipe_id)
      ? activeMenu.value : null
    const selectionVersion = menuSelectionVersion
    const menuId = activeMenuId.value
    const currentMode = mode.value
    const payload: SwapDishRequest = {
      current_recipe_id: dish.recipe_id,
      menu_id: activeMenuId.value || null,
      exclude_recipe_ids: day.dishes.map((d) => d.recipe_id),
      target_category: dish.category,
      servings: servings.value,
      max_prep_complexity: maxPrepComplexity.value,
      max_cook_complexity: maxCookComplexity.value,
      lunchbox_only: lunchboxOnly.value,
      pantry_ingredients: menuId ? [] : pantryIngredients.value,
      preferred_flavors: preferredFlavors.value,
      excluded_ingredients: excludedIngredients.value,
      ...locationParams(),
    }
    try {
      const replacement = await apiRequest<PlannedDish>('/api/v1/plans/swap', 'POST', payload)
      if (selectionVersion !== menuSelectionVersion || menuId !== activeMenuId.value || currentMode !== mode.value) return
      if (menu) {
        const change: MenuDishSwapRequest = {
          current_recipe_id: dish.recipe_id,
          new_recipe_id: replacement.recipe_id,
          lunchbox_only: payload.lunchbox_only,
          expected_version: menu.version,
        }
        await saveMenuChange(menu.id, apiRequest<MenuDetail>(`${menuUrl(menu.id)}/dishes/swap`, 'POST', change))
        return
      }
      if (day !== days.value[dayIndex]) return
      const idx = day.dishes.findIndex((d) => d.recipe_id === dish.recipe_id)
      if (idx !== -1) {
        day.dishes.splice(idx, 1, replacement)
        const rtcPos = readyToCookIds.value.indexOf(dish.recipe_id)
        if (rtcPos !== -1) readyToCookIds.value.splice(rtcPos, 1)
        recomputeDaySummary(day)
        saveMenuSnapshot()
        await refreshTimelineAndGrocery()
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : '暂无更多可替换的同类菜谱'
      uni.showToast({ title: msg, icon: 'none' })
    }
  }

  async function toggleReadyToCook(recipeId: string): Promise<void> {
    const pos = readyToCookIds.value.indexOf(recipeId)
    const enabled = pos === -1
    if (enabled) {
      readyToCookIds.value.push(recipeId)
    } else {
      readyToCookIds.value.splice(pos, 1)
    }
    for (const day of days.value) {
      for (const dish of day.dishes) {
        if (dish.recipe_id === recipeId) {
          dish.use_ready_to_cook = enabled
        }
      }
    }
    await refreshTimelineAndGrocery()
  }

  async function toggleLikeRecipe(recipeId: string): Promise<void> {
    const pos = likedRecipeIds.value.indexOf(recipeId)
    if (pos >= 0) {
      likedRecipeIds.value.splice(pos, 1)
      uni.showToast({ title: '已取消收藏', icon: 'none' })
    } else {
      likedRecipeIds.value.push(recipeId)
      uni.showToast({ title: '已加入私藏偏爱菜谱', icon: 'none' })
    }
    await savePreferences()
  }

  async function addPantryIngredient(rawName: string): Promise<void> {
    const items = rawName
      .split(/[,，、\s]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (!items.length) return

    let changed = false
    for (const item of items) {
      if (!personalPantryIngredients.value.includes(item)) {
        personalPantryIngredients.value.push(item)
        changed = true
      }
    }
    if (changed) {
      await Promise.allSettled([savePreferences(), refreshTimelineAndGrocery()])
    }
  }

  async function removePantryIngredient(name: string): Promise<void> {
    const pos = personalPantryIngredients.value.indexOf(name)
    if (pos >= 0) {
      personalPantryIngredients.value.splice(pos, 1)
      await Promise.allSettled([savePreferences(), refreshTimelineAndGrocery()])
    }
  }

  function locationParams() {
    return {
      city: cityName.value === DEFAULT_CITY ? null : cityName.value,
      poi_name: poiName.value || null,
      district: districtName.value || null,
      lat: locationCtx.value?.lat ?? null,
      lng: locationCtx.value?.lng ?? null,
      city_tier_factor: cityTierFactor.value,
      effective_price_factor: effectivePriceFactor.value,
    }
  }

  function platformBenefits() {
    return {
      member_platforms: [...memberPlatforms.value],
      platform_coupons: { ...platformCoupons.value },
    }
  }

  function platformFilters() {
    return {
      disabled_platforms: [...disabledPlatforms.value],
      preferred_platforms: [...preferredPlatforms.value],
    }
  }

  async function loadNearbyMarkets(): Promise<void> {
    const query = nearbyMarketsQuery.value
    if (!query || nearbyMarketsStatus.value === 'loading') return
    const loadVersion = ++nearbyMarketsLoadVersion
    nearbyMarketsStatus.value = 'loading'
    try {
      const markets = await apiRequest<NearbyMarketItem[]>(`/api/v1/location/nearby-markets?${query}`)
      if (loadVersion !== nearbyMarketsLoadVersion) return
      nearbyMarkets.value = markets
      nearbyMarketsStatus.value = 'ready'
    } catch {
      if (loadVersion === nearbyMarketsLoadVersion) nearbyMarketsStatus.value = 'error'
    }
  }

  function requestLocationContext(query: string): Promise<LocationContextResponse> {
    return apiRequest<LocationContextResponse>(`/api/v1/location/factor?${query}&live=true`)
  }

  function setLocationContext(context: LocationContextResponse): void {
    locationCtx.value = context
    cityName.value = context.city_name
    cityTierFactor.value = context.city_tier_factor ?? context.city_factor
    poiName.value = context.poi_name || ''
    districtName.value = context.district_name || ''
    writeOfflineCache(SELECTED_LOCATION_CACHE_KEY, { context, query: locationQuery })
  }

  function saveRecentLocations(items: RecentLocation[]): void {
    recentLocations.value = items
    try {
      uni.setStorageSync(RECENT_LOCATIONS_KEY, items)
    } catch {
      // 保留本次会话的历史记录。
    }
  }

  function clearRecentLocations(): boolean {
    recentLocations.value = []
    try {
      for (const key of uni.getStorageInfoSync().keys) {
        if (!key.startsWith(RECENT_LOCATIONS_KEY)) continue
        try { uni.removeStorageSync(key) } catch { /* 继续清除其他历史键。 */ }
      }
      return !uni.getStorageInfoSync().keys.some((key) => key.startsWith(RECENT_LOCATIONS_KEY))
    } catch {
      return false
    }
  }

  async function loadLocationContext(): Promise<void> {
    const savedCity = cityName.value
    if (locating.value || (!locationQuery && savedCity === DEFAULT_CITY)) return
    const ticket = locationRequest
    const previous = locationCtx.value
    const city = cities.value.find(({ name }) => savedCity.startsWith(name))?.name ?? savedCity
    const query = locationQuery || `city=${encodeURIComponent(city)}`
    try {
      const context = await requestLocationContext(query)
      if (ticket !== locationRequest || cityName.value !== savedCity || locationCtx.value !== previous) return
      locationQuery = query
      setLocationContext(context)
    } catch {
      // 保留已保存的城市和价格系数。
    }
  }

  async function applyLocation(context: LocationContextResponse, query: string, ticket: number): Promise<boolean> {
    // 定位偏好按顺序写入，避免较早的保存请求覆盖新地点。
    const save = locationSave.then(() => savePreferences({
      city_name: context.city_name, city_factor: context.city_tier_factor ?? context.city_factor,
    }, ticket))
    locationSave = save
    const saved = await save
    if (ticket !== locationRequest) return false
    if (!saved) {
      uni.showToast({ title: '城市偏好保存失败，请重试', icon: 'none' })
      return false
    }
    const previous = locationCtx.value
    locationQuery = query
    setLocationContext(context)
    grocery.value = null
    if (previous?.city_name !== context.city_name || previous.weather_temp_c !== context.weather_temp_c
      || previous.poi_name !== context.poi_name || previous.district_name !== context.district_name) {
      for (const day of days.value) {
        day.algorithm_summary = ''
        day.weather_context = null
        for (const dish of day.dishes) dish.recommend_reasons = []
      }
    }
    const label = locationPlace.value
    if (context.city_name !== DEFAULT_CITY || context.district_name || context.poi_name) {
      saveRecentLocations([{ label, query }, ...recentLocations.value.filter((item) => item.label !== label)].slice(0, 5))
    }
    uni.showToast({ title: `已切换至${label}`, icon: 'none' })
    if (days.value.length || groceryRecipe.value) await refreshTimelineAndGrocery()
    else await generatePlan()
    if (ticket !== locationRequest) return false
    if (!currentGrocery.value && (groceryRecipe.value || days.value.some((day) => day.dishes.length > 0))) {
      uni.showToast({ title: '地点已更新，菜价刷新失败', icon: 'none' })
    }
    return true
  }

  async function updateLocation(getSelection: () => LocationSelection | Promise<LocationSelection>): Promise<boolean> {
    const ticket = ++locationRequest
    locating.value = true
    try {
      const selection = await getSelection()
      if (!selection || ticket !== locationRequest) return false
      const query = typeof selection === 'string' ? selection : selection.query
      const context = typeof selection === 'string' ? await requestLocationContext(query) : selection.context
      if (ticket !== locationRequest) return false
      return await applyLocation(context, query, ticket)
    } catch (error) {
      if (ticket === locationRequest) showMenuError(error, '定位更新失败，请重试')
      return false
    } finally {
      if (ticket === locationRequest) locating.value = false
    }
  }

  function selectCity(city: string): Promise<boolean> {
    return updateLocation(() => `city=${encodeURIComponent(city)}`)
  }

  async function searchLocationPois(keyword: string): Promise<LocationPOIItem[]> {
    const keywords = keyword.trim()
    if (!keywords) return []
    // 当前城市供后端优先排序，跨城查找由搜索接口回退到全国。
    const city = cityName.value === DEFAULT_CITY ? '' : `&city=${encodeURIComponent(cityLabel(cityName.value))}`
    return apiRequest<LocationPOIItem[]>(`/api/v1/location/search-poi?keywords=${encodeURIComponent(keywords)}${city}`)
  }

  function applyLocationPoi(poi: LocationPOIItem): Promise<boolean> {
    return updateLocation(() => [
      `lat=${poi.lat}`, `lng=${poi.lng}`, `city=${encodeURIComponent(poi.city)}`,
      `poi_name=${encodeURIComponent(poi.name)}`, `district=${encodeURIComponent(poi.district)}`,
    ].join('&'))
  }

  function applyRecentLocation(item: RecentLocation): Promise<boolean> {
    return updateLocation(() => item.query)
  }

  function calibrateLocation(): Promise<boolean> {
    return updateLocation(async () => {
      const point = await requestLocationCoordinates()
      return point ? `lat=${point.latitude}&lng=${point.longitude}` : null
    })
  }

  function groceryPayload(
    recipeIds: string[],
    planDays = 1,
    useFridgeOnly = fridgeOnly.value,
    substitutions = ingredientSubstitutions.value,
  ): GroceryQuoteRequest {
    return {
      recipe_ids: recipeIds,
      menu_id: activeMenuId.value || null,
      ready_to_cook_recipe_ids: [...readyToCookIds.value],
      servings: servings.value,
      plan_days: planDays,
      exclude_pantry_staples: excludePantryStaples.value,
      include_next_day: includeNextDayQuotes.value,
      lunchbox_only: lunchboxOnly.value,
      fridge_only: useFridgeOnly,
      pantry_ingredients: activeMenuId.value ? [] : [...pantryIngredients.value],
      excluded_ingredient_ids: [...excludedIngredients.value],
      ...platformBenefits(),
      ...platformFilters(),
      ingredient_substitutions: { ...substitutions },
      ...locationParams(),
    }
  }

  async function requestGroceryList(payload: GroceryListRequest): Promise<GroceryListResponse> {
    try {
      return await apiRequest<GroceryListResponse>('/api/v1/grocery/list', 'POST', payload)
    } catch (error) {
      if (!(error instanceof Error) || !['Not Found', '接口请求异常 (404)'].includes(error.message)) throw error
      return apiRequest<GroceryListResponse>('/api/v1/grocery', 'POST', payload)
    }
  }

  async function quoteTodayGrocery(): Promise<GroceryListResponse | null> {
    const recipeIds = todayDishes.value.map((dish) => dish.recipe_id)
    if (!recipeIds.length) return null
    return requestGroceryList(groceryPayload(recipeIds))
  }

  async function refreshTimelineAndGrocery(
    scope = groceryRecipe.value,
    substitutions?: Record<string, string>,
  ): Promise<boolean> {
    const refreshVersion = ++timelineAndGroceryRefreshVersion
    const plannedRecipes = days.value.flatMap(({ day_index, dishes }) => (
      dishes.map(({ recipe_id }) => ({ id: recipe_id, day: day_index + 1 }))
    ))
    const allIds = plannedRecipes.map(({ id }) => id)
    groceryQuoteFailed.value = false
    if (!allIds.length && !scope) {
      pendingGroceryQuote.value = undefined
      timeline.value = null
      grocery.value = null
      groceryRecipe.value = null
      setOfflineCacheTime(offlineCacheKeys.grocery)
      if (substitutions) saveIngredientSubstitutions(substitutions)
      return true
    }
    const todayIds = todayDishes.value.map((dish) => dish.recipe_id)

    const tlPayload: TimelineRequest & { menu_id?: string } = {
      recipe_ids: todayIds,
      servings: servings.value,
      ready_to_cook_recipe_ids: [...readyToCookIds.value],
      menu_id: activeMenu.value?.id,
    }
    const grPayload = groceryPayload(
      scope ? [scope.id] : allIds,
      mode.value === 'weekly' ? Math.max(1, days.value.length) : 1,
      !scope && fridgeOnly.value,
      substitutions,
    )
    const quoteKey = groceryQuoteKey(grPayload)
    const quotedWeeklyPlanKey = scope ? '' : weeklyQuotePlanKey.value
    if (!currentGrocery.value) setOfflineCacheTime(offlineCacheKeys.grocery)
    if (mode.value === 'weekly') {
      const recipeDayMap = new Map<string, number>()
      for (const { id, day } of plannedRecipes) {
        if (scope && id !== scope.id) continue
        recipeDayMap.set(id, Math.min(recipeDayMap.get(id) ?? day, day))
      }
      grPayload.recipe_day_map = Object.fromEntries(recipeDayMap)
      if ((grPayload.plan_days ?? 1) > 1) {
        grPayload.recipe_days = scope ? [recipeDayMap.get(scope.id) ?? 1] : plannedRecipes.map(({ day }) => day)
      }
    }

    pendingGroceryQuote.value = grPayload
    const [tlRes, grRes] = await Promise.allSettled([
      todayIds.length ? apiRequest<OrchestratedTimelineResponse>('/api/v1/timeline', 'POST', tlPayload) : Promise.resolve(null),
      requestGroceryList(grPayload),
    ])

    if (pendingGroceryQuote.value === grPayload) pendingGroceryQuote.value = undefined
    if (refreshVersion !== timelineAndGroceryRefreshVersion || grPayload.menu_id !== activeMenuId.value) return false

    if (tlRes.status === 'fulfilled') {
      const result = tlRes.value
      const timedRecipes = new Set(result?.nodes.map(({ recipe_id }) => recipe_id))
      // 旧版接口可能遗漏房主私房菜，先保留共享菜单详情提供的耗时。
      const complete = todayDishes.value.every((dish) => (
        (!dish.steps.length && !(dish.use_ready_to_cook && dish.ready_to_cook)) || timedRecipes.has(dish.recipe_id)
      ))
      timeline.value = complete ? result : null
      if (timeline.value && days.value[0]) {
        days.value[0].orchestrated_time_minutes = timeline.value.orchestrated_total_minutes
        days.value[0].serial_time_minutes = timeline.value.serial_total_minutes
      }
    }
    if (quoteKey !== currentQuoteKey.value) {
      groceryQuoteFailed.value = true
      return false
    }
    if (grRes.status === 'fulfilled') {
      if (substitutions) saveIngredientSubstitutions(substitutions)
      groceryRecipe.value = scope
      grocery.value = grRes.value
      pricedQuoteKey.value = quoteKey
      pricedWeeklyPlanKey.value = quotedWeeklyPlanKey
      cacheOnlineSnapshot<GrocerySnapshot>(offlineCacheKeys.grocery, {
        menuId: grPayload.menu_id ?? null,
        mode: mode.value,
        scope,
        recipeIds: grPayload.recipe_ids,
        grocery: grRes.value,
        quoteKey,
        weeklyPlanKey: quotedWeeklyPlanKey,
        ingredientSubstitutions: grPayload.ingredient_substitutions,
        excludePantryStaples: grPayload.exclude_pantry_staples ?? true,
      })
      const costs = grRes.value.dish_cost_breakdowns
      if (!scope && locationCtx.value && costs?.length === allIds.length
        && costs.every((cost, index) => cost.recipe_id === allIds[index])) {
        let index = 0
        for (const day of days.value) {
          for (const dish of day.dishes) dish.estimated_dish_cost = costs[index++].usage_cost
          day.total_estimated_cost = Number(day.dishes.reduce((total, dish) => total + dish.estimated_dish_cost, 0).toFixed(2))
          day.cost_per_person = Number((day.total_estimated_cost / Math.max(1, servings.value)).toFixed(2))
        }
      }
    }
    if (grRes.status === 'fulfilled' || (!substitutions && restoreGrocerySnapshot(scope))) return true
    groceryQuoteFailed.value = true
    return false
  }

  function saveIngredientSubstitutions(substitutions: Record<string, string>): void {
    ingredientSubstitutions.value = substitutions
    try {
      uni.setStorageSync(ingredientSubstitutionsStorageKey(activeMenuId.value), substitutions)
    } catch {
      // 本地存储不可用时仍在当前会话应用。
    }
  }

  function toggleIngredientSubstitution(fromKey: string, toName: string): Promise<boolean> {
    if (ingredientSubstitutions.value[fromKey] === toName) return removeIngredientSubstitution(fromKey)
    return refreshTimelineAndGrocery(null, { ...ingredientSubstitutions.value, [fromKey]: toName })
  }

  function removeIngredientSubstitution(fromKey: string): Promise<boolean> {
    const substitutions = { ...ingredientSubstitutions.value }
    delete substitutions[fromKey]
    return refreshTimelineAndGrocery(null, substitutions)
  }

  function clearIngredientSubstitutions(): Promise<boolean> {
    return refreshTimelineAndGrocery(groceryRecipe.value, {})
  }

  async function toggleMemberPlatform(pid: ShoppingPlatformId): Promise<void> {
    memberPlatforms.value = togglePlatformSelection(memberPlatforms.value, pid)
    savePlatformSetting(MEMBER_PLATFORMS_KEY, memberPlatforms.value)
    const refresh = refreshTimelineAndGrocery()
    const refreshVersion = timelineAndGroceryRefreshVersion
    if (!await refresh && refreshVersion === timelineAndGroceryRefreshVersion) {
      uni.showToast({ title: '优惠后的预估结算刷新失败，请重试', icon: 'none' })
    }
  }

  function toggleDisabledPlatform(id: ShoppingPlatformId): Promise<boolean> {
    disabledPlatforms.value = togglePlatformSelection(disabledPlatforms.value, id)
    savePlatformSetting(DISABLED_PLATFORMS_KEY, disabledPlatforms.value)
    return refreshTimelineAndGrocery()
  }

  function togglePreferredPlatform(id: ShoppingPlatformId): Promise<boolean> {
    preferredPlatforms.value = togglePlatformSelection(preferredPlatforms.value, id)
    savePlatformSetting(PREFERRED_PLATFORMS_KEY, preferredPlatforms.value)
    return refreshTimelineAndGrocery()
  }

  function toggleHideUnavailablePlatforms(): void {
    hideUnavailablePlatforms.value = !hideUnavailablePlatforms.value
    savePlatformSetting(HIDE_UNAVAILABLE_PLATFORMS_KEY, hideUnavailablePlatforms.value)
  }

  async function refreshGroceryCoupons(): Promise<void> {
    const version = ++couponRefreshVersion
    couponPricingPending.value = true
    const refresh = refreshTimelineAndGrocery()
    const groceryVersion = timelineAndGroceryRefreshVersion
    try {
      const refreshed = await refresh
      if (groceryVersion === timelineAndGroceryRefreshVersion && !refreshed) {
        uni.showToast({ title: '红包报价刷新失败，请重试', icon: 'none' })
      }
    } finally {
      if (version === couponRefreshVersion) couponPricingPending.value = false
    }
  }

  function savePlatformCoupons(coupons: PlatformCoupons): Promise<void> {
    platformCoupons.value = coupons
    try {
      uni.setStorageSync(PLATFORM_COUPONS_KEY, coupons)
    } catch {
      // 本地存储不可用时仍在当前会话应用。
    }
    return refreshGroceryCoupons()
  }

  function setPlatformCoupon(pid: ShoppingPlatformId, amount: number): Promise<void> {
    const value = normalizeCouponAmount(amount)
    if (value === (platformCoupons.value[pid] ?? 0)) return Promise.resolve()
    const coupons = { ...platformCoupons.value }
    if (value > 0) coupons[pid] = value
    else delete coupons[pid]
    return savePlatformCoupons(coupons)
  }

  function clearPlatformCoupons(): Promise<void> {
    return Object.keys(platformCoupons.value).length ? savePlatformCoupons({}) : Promise.resolve()
  }

  async function setGroceryRecipe(scope: typeof groceryRecipe.value): Promise<boolean> {
    if (await refreshTimelineAndGrocery(scope)) return true
    uni.showToast({ title: '采购清单加载失败，请重试', icon: 'none' })
    return false
  }

  async function quickSelectBestValueAndBuy(
    recipeId: string, name: string, addToMenu = true, { navigate = true } = {},
  ): Promise<boolean> {
    if (loading.value || aiLoading.value || locating.value) return false
    const menu = activeMenu.value
    if (addToMenu && menu && !menu.dishes.some((entry) => entry.recipe_id === recipeId)) {
      if (!await addDishToActiveMenu(recipeId) || activeMenuId.value !== menu.id) return false
    }
    if (!await setGroceryRecipe({ id: recipeId, name })) return false
    if (navigate) {
      uni.switchTab({
        url: '/pages/grocery/index',
        fail: () => uni.showToast({ title: '采购清单已生成，请打开买菜页', icon: 'none' }),
      })
    }
    return true
  }

  async function loadPriceCalibrations(): Promise<void> {
    const loadVersion = ++priceCalibrationLoadVersion
    try {
      const observations = await apiRequest<PriceObservation[]>('/api/v1/prices/calibrations', 'GET')
      if (loadVersion === priceCalibrationLoadVersion) {
        priceCalibrations.value = observations
      }
    } catch {
      // 保留已确认的校准记录，避免刷新失败时丢失列表。
    }
  }

  async function loadPriceTrends(): Promise<void> {
    const loadVersion = ++priceTrendLoadVersion
    priceTrendsLoading.value = true
    try {
      const observations = await apiRequest<PriceObservation[]>('/api/v1/prices/trends', 'GET')
      if (loadVersion === priceTrendLoadVersion) priceTrends.value = observations
    } catch {
      // 刷新失败时保留上次加载的实价趋势。
    } finally {
      if (loadVersion === priceTrendLoadVersion) priceTrendsLoading.value = false
    }
  }

  function invalidatePriceCaches(): void {
    invalidateRecommendations()
    invalidateGroceryCache()
    invalidateInflightGetRequests('/api/v1/prices/calibrations', '/api/v1/prices/trends')
    priceTrends.value = []
  }

  async function savePriceObservation(payload: PriceObservationCreate): Promise<PriceObservation> {
    let saved: PriceObservation
    try {
      saved = await apiRequest<PriceObservation>('/api/v1/prices/observations', 'POST', payload)
    } catch (error) {
      if (!(error instanceof Error) || error.message !== 'Not Found') throw error
      saved = await apiRequest<PriceObservation>('/api/v1/prices/calibrations', 'POST', payload)
    }
    ++priceCalibrationLoadVersion
    priceCalibrations.value = [saved, ...priceCalibrations.value.filter((item) => item.id !== saved.id)]
    invalidatePriceCaches()
    await Promise.all([refreshTimelineAndGrocery(), loadPriceTrends()])
    return saved
  }

  async function batchCalibratePrices(items: PriceCalibrationRequest[]): Promise<number[]> {
    const batchSize = 40
    const savedIndexes: number[] = []
    const savedById = new Map<number, PriceObservation>()
    for (let start = 0; start < items.length; start += batchSize) {
      const batch = items.slice(start, start + batchSize)
      const payload: BatchPriceCalibrationRequest = { items: batch }
      try {
        const result = await apiRequest<BatchPriceCalibrationResponse>('/api/v1/prices/calibrate/batch', 'POST', payload)
        const saved = [...result.items]
        batch.forEach((item, index) => {
          const match = saved.findIndex((entry) =>
            (item.ingredient_id ? entry.ingredient_id === item.ingredient_id : entry.ingredient_name === item.ingredient_name.trim())
            && entry.platform_id === (item.platform_id ?? 'general')
            && entry.pack_size === item.pack_size && entry.pack_price === item.pack_price
            && entry.pack_unit === (item.pack_unit?.trim() ?? 'g'),
          )
          if (match < 0) return
          savedIndexes.push(start + index)
          const [entry] = saved.splice(match, 1)
          savedById.set(entry.id, entry)
        })
      } catch {
        // 本批暂无确认结果，其余批次继续提交。
      }
    }
    if (savedById.size) {
      ++priceCalibrationLoadVersion
      priceCalibrations.value = [...savedById.values(), ...priceCalibrations.value.filter(({ id }) => !savedById.has(id))]
      invalidatePriceCaches()
      await Promise.allSettled([refreshTimelineAndGrocery(), loadPriceTrends()])
    }
    return savedIndexes
  }

  async function parseReceiptPrices(text: string, platformId?: PricePlatformId | null): Promise<ReceiptParseResponse> {
    const payload: ReceiptParseRequest = { text: text.trim(), platform_id: platformId ?? null, auto_save: true }
    const result = await apiRequest<ReceiptParseResponse>('/api/v1/prices/receipt-parse', 'POST', payload)
    if (result.saved.length) {
      invalidatePriceCaches()
      const savedById = new Map(result.saved.map((item) => [item.id, item]))
      priceCalibrations.value = [
        ...savedById.values(),
        ...priceCalibrations.value.filter((item) => !savedById.has(item.id)),
      ]
      await Promise.all([loadPriceCalibrations(), refreshTimelineAndGrocery(), loadPriceTrends()])
    }
    return result
  }

  async function deletePriceCalibration(id: number): Promise<void> {
    await apiRequest<{ ok: boolean }>(`/api/v1/prices/calibrations/${id}`, 'DELETE')
    invalidatePriceCaches()
    priceCalibrations.value = priceCalibrations.value.filter((item) => item.id !== id)
    await Promise.all([loadPriceCalibrations(), refreshTimelineAndGrocery(), loadPriceTrends()])
  }

  async function loadCookingLogs(): Promise<void> {
    const version = accountDataVersion
    try {
      const summary = await apiRequest<CookingLogSummary>('/api/v1/logs', 'GET')
      if (version === accountDataVersion) logSummary.value = summary
    } catch {
      // 离线静默降级
    }
  }

  function resetAfterAccountClear(): boolean {
    invalidateInflightGetRequests(
      ...menus.value.flatMap(({ id }) => [menuUrl(id), fridgeUrl(id)]),
      MENUS_URL, fridgeUrl(null), SAVED_BASKETS_URL, '/api/v1/preferences', '/api/v1/logs',
      '/api/v1/analytics/savings-report', '/api/v1/recipes', '/api/v1/recipes/private',
    )
    ++accountDataVersion
    ++menuSelectionVersion
    ++menuListVersion
    ++fridgeLoadVersion
    ++planRequestVersion
    ++locationRequest
    ++savedBasketListVersion
    ++savingsReportLoadVersion
    ++recipeCatalogLoadVersion
    ++privateRecipesLoadVersion
    ++priceCalibrationLoadVersion
    ++priceTrendLoadVersion

    activeMenu.value = null
    activeMenuId.value = null
    dishCompareContext.value = null
    menus.value = []
    myNickname.value = ''
    mode.value = 'daily'
    days.value = []
    timeline.value = null
    groceryRecipe.value = null
    groceryQuoteFailed.value = false
    readyToCookIds.value = []
    fridgeItems.value = []
    logSummary.value = null
    savingsReport.value = null
    savingsReportLoading.value = false
    savedBaskets.value = []
    privateRecipes.value = []
    privateRecipesLoaded.value = false
    recipeCatalog.value = recipeCatalog.value.filter((recipe) => recipe.source_type !== 'private')
    priceCalibrations.value = []
    priceTrends.value = []
    priceTrendsLoading.value = false

    servings.value = 2
    meatRatio.value = 0.5
    maxPrepComplexity.value = maxCookComplexity.value = 3
    budgetPerMeal.value = 65
    activePresetId.value = null
    lunchboxOnly.value = false
    fridgeOnly.value = false
    preferredFlavors.value = []
    excludedIngredients.value = []
    likedRecipeIds.value = []
    personalPantryIngredients.value = []
    dietaryGoal.value = bestValueDietaryGoal.value = 'all'
    try { uni.removeStorageSync(DIETARY_GOAL_KEY) } catch { /* Storage may be unavailable. */ }
    cityName.value = DEFAULT_CITY
    cityTierFactor.value = 1
    locationCtx.value = null
    locationQuery = districtName.value = poiName.value = ''
    locating.value = false
    offlineCacheTimes.clear()
    setOfflineCacheTime(offlineCacheKeys.fridge)
    invalidatePriceCaches()
    return clearRecentLocations()
  }

  async function loadSavingsReport(days = 7): Promise<void> {
    const version = ++savingsReportLoadVersion
    savingsReportLoading.value = true
    try {
      const report = await apiRequest<SavingsReportResponse>(`/api/v1/analytics/savings-report?days=${days}`, 'GET')
      if (version === savingsReportLoadVersion) savingsReport.value = report
    } catch {
      // 请求失败时保留最近一次成功加载的周报。
    } finally {
      if (version === savingsReportLoadVersion) savingsReportLoading.value = false
    }
  }

  async function checkInCookingLog(rating = 5, note = '', clientRequestId?: string): Promise<boolean> {
    const dishes = todayDishes.value
    if (!dishes.length) {
      uni.showToast({ title: '今日还没有排菜方案哦', icon: 'none' })
      return false
    }
    const payload: CookingLogCreate = {
      servings: servings.value,
      menu_id: activeMenuId.value || null,
      dish_names: dishes.map((d) => d.name),
      recipe_ids: dishes.map((d) => d.recipe_id),
      total_cost: todayPlan.value?.total_estimated_cost ?? 0,
      total_calories: todayPlan.value?.total_calories ?? 0,
      rating,
      note: note.trim() || `完成 ${dishes.length} 道家常菜`,
      consume_fridge: true,
    }
    if (clientRequestId !== undefined) payload.client_request_id = clientRequestId
    try {
      await apiRequest<CookingLog | CookingLogSummary>('/api/v1/logs', 'POST', payload)
      await Promise.allSettled([
        loadCookingLogs(),
        loadSavingsReport(),
        refreshAfterFridgeWrite(payload.menu_id ?? null),
      ])
      uni.showToast({ title: '已打卡并自动扣减冰箱库存', icon: 'none' })
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : '打卡保存失败'
      uni.showToast({ title: msg, icon: 'none' })
      return false
    }
  }

  function applyFridgeItems(items: FridgeItem[]): void {
    ++fridgeLoadVersion
    fridgeItems.value = items
    if (!activeMenuId.value) {
      personalPantryIngredients.value = items.map((item) => item.name)
      return
    }
    const menu = activeMenu.value
    if (menu) {
      menu.fridge_items = items
      menu.fridge_item_count = items.length
    }
    const summary = menus.value.find((entry) => entry.id === activeMenuId.value)
    if (summary) summary.fridge_item_count = items.length
  }

  function applyOnlineFridgeItems(items: FridgeItem[]): void {
    applyFridgeItems(items)
    cacheOnlineSnapshot<FridgeSnapshot>(offlineCacheKeys.fridge, { menuId: activeMenuId.value, items })
  }

  async function loadFridge(fresh = false): Promise<void> {
    const menuId = activeMenuId.value
    const path = fridgeUrl(menuId)
    if (fresh) invalidateInflightGetRequests(path)
    const requestVersion = ++fridgeLoadVersion
    try {
      const list = await apiRequest<FridgeItem[]>(path)
      if (requestVersion === fridgeLoadVersion && menuId === activeMenuId.value) {
        applyOnlineFridgeItems(Array.isArray(list) ? list : [])
      }
    } catch {
      if (requestVersion === fridgeLoadVersion && menuId === activeMenuId.value) restoreFridgeSnapshot()
    }
  }

  function invalidateFridgeCaches(menuId: string | null): boolean {
    const defaultMenuId = menus.value.find((menu) => menu.is_default && menu.my_role === 'owner')?.id
    // 后端将个人冰箱映射到用户自己的默认菜单。
    const menuIds = menuId === null || menuId === defaultMenuId
      ? (defaultMenuId ? [null, defaultMenuId] : [null])
      : [menuId]
    invalidateInflightGetRequests(MENUS_URL, ...menuIds.flatMap((id) => id ? [fridgeUrl(id), menuUrl(id)] : [fridgeUrl(null)]))
    invalidateRecommendations(menuId === null && !defaultMenuId ? undefined : menuIds)
    invalidateGroceryCache((id) => menuIds.includes(id))
    const cached = readOfflineCache<FridgeSnapshot>(offlineCacheKeys.fridge)?.data
    if (cached && menuIds.includes(cached.menuId)) removeCacheByPrefix(offlineCacheKeys.fridge)
    const affectsActiveMenu = menuIds.includes(activeMenuId.value)
    if (affectsActiveMenu) {
      ++fridgeLoadVersion
      setOfflineCacheTime(offlineCacheKeys.fridge)
    }
    return affectsActiveMenu
  }

  async function refreshAfterFridgeWrite(menuId: string | null, items?: FridgeItem[]): Promise<void> {
    if (!invalidateFridgeCaches(menuId)) {
      await loadMenus(true)
      return
    }
    if (items) applyOnlineFridgeItems(items)
    const currentMenuId = activeMenuId.value
    if (currentMenuId && await refreshActiveMenu(true)) return
    if (!items && !currentMenuId) await loadFridge()
    if (activeMenuId.value === currentMenuId && (items || !currentMenuId)) await refreshTimelineAndGrocery()
  }

  async function addFridgeBatch(items: FridgeItemCreate[]): Promise<FridgeBatchResponse> {
    const menuId = activeMenuId.value
    const nickname = myNickname.value.trim() || undefined
    const result = await apiRequest<FridgeBatchResponse>(`${fridgeUrl(menuId)}/batch`, 'POST', {
      items: items.map((item) => ({ ...item, nickname })),
    })
    if (result.added.length) await refreshAfterFridgeWrite(menuId, result.items)
    return result
  }

  async function checkinPurchasedToFridge(items: GroceryCheckinItem[]): Promise<FridgeBatchResponse> {
    const menuId = activeMenuId.value
    const payload: GroceryCheckinRequest = { menu_id: menuId, nickname: myNickname.value.trim() || undefined, items }
    const result = await apiRequest<FridgeBatchResponse>('/api/v1/grocery/checkin-fridge', 'POST', payload)
    if (invalidateFridgeCaches(menuId)) {
      applyOnlineFridgeItems(result.items)
      await refreshTimelineAndGrocery()
    } else {
      await loadMenus(true)
    }
    return result
  }

  async function addFridgeQuickText(text: string): Promise<boolean> {
    if (!text.trim()) return false
    const menuId = activeMenuId.value
    try {
      const res = await apiRequest<FridgeBatchResponse>(`${fridgeUrl(menuId)}/quick-text`, 'POST', {
        text,
        nickname: myNickname.value.trim() || undefined,
      })
      uni.showToast({ title: res.message || '已放入冰箱', icon: 'none' })
      await refreshAfterFridgeWrite(menuId)
      return true
    } catch (error) {
      showMenuError(error, '冰箱食材录入失败')
      return false
    }
  }

  async function addFridgeSingle(item: FridgeItemCreate): Promise<boolean> {
    const menuId = activeMenuId.value
    try {
      await apiRequest<FridgeItem>(fridgeUrl(menuId), 'POST', {
        ...item,
        menu_id: menuId,
        nickname: myNickname.value.trim() || undefined,
      })
      await refreshAfterFridgeWrite(menuId)
      return true
    } catch (error) {
      showMenuError(error, '冰箱食材录入失败')
      return false
    }
  }

  async function updateFridgeItem(id: number, patch: FridgeItemPatch): Promise<boolean> {
    const menuId = activeMenuId.value
    try {
      const updated = await apiRequest<FridgeItem | null>(`${fridgeUrl(menuId)}/${id}`, 'PUT', {
        ...patch,
        menu_id: menuId,
        nickname: myNickname.value.trim() || undefined,
      })
      await refreshAfterFridgeWrite(menuId)
      if (updated || patch.amount === 0) return true
      uni.showToast({ title: '冰箱中未找到该食材', icon: 'none' })
      return false
    } catch (error) {
      showMenuError(error, '冰箱食材修改失败')
      return false
    }
  }

  async function scanFridgePhoto(imageBase64?: string, note = ''): Promise<boolean> {
    const menuId = activeMenuId.value
    aiLoading.value = true
    try {
      const res = await apiRequest<FridgeBatchResponse>(`${fridgeUrl(menuId)}/scan-image`, 'POST', {
        image_base64: imageBase64 || null,
        note,
        auto_save: true,
        nickname: myNickname.value.trim() || undefined,
      })
      uni.showToast({ title: res.message || '拍照识别完成', icon: 'none' })
      await refreshAfterFridgeWrite(menuId)
      return true
    } catch (error) {
      showMenuError(error, '冰箱食材识别失败')
      return false
    } finally {
      aiLoading.value = false
    }
  }

  async function removeFridgeItem(id: number): Promise<void> {
    const menuId = activeMenuId.value
    try {
      await apiRequest(`${fridgeUrl(menuId)}/${id}`, 'DELETE')
      await refreshAfterFridgeWrite(menuId)
    } catch (error) {
      showMenuError(error, '冰箱食材移除失败')
    }
  }

  async function recommendFromFridge(): Promise<boolean> {
    const previousPreset = activePresetId.value
    activePresetId.value = 'clear_fridge'
    if (await toggleFridgeOnly(true, 'daily')) return true
    activePresetId.value = previousPreset
    return false
  }

  async function loadLLMConfig(): Promise<void> {
    try {
      llmConfig.value = await apiRequest<LLMConfigStatus>('/api/v1/llm/config', 'GET')
    } catch {
      // 忽略网络离线
    }
  }

  async function updateLLMConfig(payload: LLMConfigUpdate): Promise<boolean> {
    try {
      llmConfig.value = await apiRequest<LLMConfigStatus>('/api/v1/llm/config', 'PUT', payload)
      uni.showToast({ title: '设置已保存', icon: 'none' })
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : '保存失败'
      uni.showToast({ title: msg, icon: 'none' })
      return false
    }
  }

  return {
    presets,
    activePresetId,
    mode,
    servings,
    meatRatio,
    maxPrepComplexity,
    maxCookComplexity,
    budgetPerMeal,
    lunchboxOnly,
    fridgeOnly,
    preferredFlavors,
    dietaryGoal,
    pantryIngredients,
    fridgeItems,
    excludedIngredients,
    likedRecipeIds,
    cityTierFactor,
    cityName,
    poiName,
    districtName,
    locationPlace,
    recentLocations,
    effectivePriceFactor,
    cities,
    locationCtx,
    locating,
    nearbyMarkets,
    nearbyMarketsStatus,
    dataStatus,
    variationSeed,
    syncingData,
    days,
    todayPlan,
    todayDishes,
    timeline,
    grocery: currentGrocery,
    weeklyGrocery,
    groceryRecipe,
    groceryQuoteLoading,
    groceryQuoteStale,
    ingredientSubstitutions,
    memberPlatforms,
    disabledPlatforms,
    preferredPlatforms,
    hideUnavailablePlatforms,
    platformCoupons,
    couponPricingPending,
    includeNextDayQuotes,
    bestValueDishes,
    bestValueLoading,
    bestValueError,
    bestValueRevision,
    bestValueSourceFilter,
    bestValueDietaryGoal,
    bestValueSeasonalOnly,
    seasonalHighlights,
    priceCalibrations,
    priceTrends,
    priceTrendsLoading,
    readyToCookIds,
    excludePantryStaples,
    aiChefMessage,
    aiPreferredPlatformId,
    aiPreferredPlatformName,
    aiPlatformSummary,
    aiMeta,
    lastChefAnswer,
    llmConfig,
    logSummary,
    savingsReport,
    savingsReportLoading,
    loading,
    aiLoading,
    isOfflineMode,
    offlineCacheTime,
    retryingOnlineSync,
    menus,
    savedBaskets,
    activeMenuId,
    activeMenu,
    myNickname,
    recipeCatalog,
    privateRecipes,
    bootstrap,
    retryOnlineSync,
    loadMenus,
    loadSavedBaskets,
    saveCurrentTableAsBasket,
    deleteSavedBasket,
    applySavedBasket,
    selectMenu,
    refreshActiveMenu,
    createMenu,
    joinMenuByCode,
    leaveMenu,
    deleteMenu,
    resetActiveMenuInviteCode,
    removeActiveMenuMember,
    addDishToActiveMenu,
    removeDishFromActiveMenu,
    voteDishInActiveMenu,
    loadRecipeCatalog,
    loadPrivateRecipes,
    isSharedPrivateRecipe,
    importRecipeNote,
    deletePrivateRecipe,
    loadBestValueDishes,
    loadSeasonalHighlights,
    compareDish,
    dishCompareContext,
    quickSelectBestValueAndBuy,
    loadCities,
    loadDataStatus,
    loadLocationContext,
    loadNearbyMarkets,
    selectCity,
    searchLocationPois,
    applyLocationPoi,
    applyRecentLocation,
    clearRecentLocations,
    syncDynamicData,
    refreshTableVariation,
    loadPresets,
    loadPreferences,
    savePreferences,
    resetAfterAccountClear,
    setDietaryGoal,
    applyPreset,
    applyScenePreset,
    drawBlindBox,
    applyBlindBoxToMenu,
    generatePlan,
    toggleFridgeOnly,
    inspireByPrompt,
    createFridgeRecipe,
    askChef,
    swapDish,
    toggleReadyToCook,
    toggleLikeRecipe,
    addPantryIngredient,
    removePantryIngredient,
    loadFridge,
    checkinPurchasedToFridge,
    addFridgeBatch,
    addFridgeQuickText,
    addFridgeSingle,
    updateFridgeItem,
    scanFridgePhoto,
    removeFridgeItem,
    recommendFromFridge,
    calibrateLocation,
    updateLocation,
    setGroceryRecipe,
    toggleIngredientSubstitution,
    removeIngredientSubstitution,
    clearIngredientSubstitutions,
    toggleMemberPlatform,
    toggleDisabledPlatform,
    togglePreferredPlatform,
    toggleHideUnavailablePlatforms,
    setPlatformCoupon,
    clearPlatformCoupons,
    refreshGroceryCoupons,
    quoteTodayGrocery,
    groceryPayload,
    refreshTimelineAndGrocery,
    loadPriceCalibrations,
    loadPriceTrends,
    savePriceObservation,
    batchCalibratePrices,
    parseReceiptPrices,
    deletePriceCalibration,
    loadCookingLogs,
    loadSavingsReport,
    checkInCookingLog,
    loadLLMConfig,
    updateLLMConfig,
  }
})
