import { computed, onScopeDispose, shallowRef, watch } from 'vue'
import type {
  GroceryListResponse, MergedGroceryItem, PlannedDish, PlatformRelayConfig, PriceRadarItem, PriceRadarResponse, ReadyToCookOption,
  Recipe, ShoppingPlatformId,
} from '@/types/api'
import { pricePlatformLabels, type useMealStore } from '@/stores/mealStore'
import { offlineCacheKeys, writeOfflineCache } from '@/utils/offlineCache'
import { vibrateLight } from '@/utils/platform'
import { apiRequest } from '@/utils/request'

export type GroceryShareMode = 'report' | 'relay'

export function estimateCopy(message: string): string {
  return message.replace(/自制实付/g, '自制预估')
    .replace(/(?:预估)?实付/g, '预估金额')
    .replace(/立省|已省|再省|倒省/g, '预计省')
    .replace(/净多付/g, '预计净增')
}

export function formatBattleReport(
  grocery: GroceryListResponse,
  plan: { label: string; total: number } | null,
  highestTotal: number,
  nextDayOffer: { platform: PlatformRelayConfig; total: number; savings: number } | null,
  takeoutSavings: GroceryListResponse['takeout_comparison'],
  substitutionSavings: number,
  aisleText: string,
): string {
  const lines = [`📊 家庭买菜比价战报（${grocery.servings}人份）`]

  if (plan) {
    lines.push(`${plan.label}，结算预估 ${formatMoney(plan.total)}`)
    const savings = Math.max(0, highestTotal - plan.total)
    if (savings > 0) lines.push(`💰 较最贵平台预计省 ${formatMoney(savings)}`)
  } else if (grocery.estimated_checkout_total > 0) {
    lines.push(`包装采购预估 ${formatMoney(grocery.estimated_checkout_total)}`)
  }
  if (nextDayOffer) {
    const { platform, total, savings } = nextDayOffer
    lines.push(`📦 ${platform.platform_name}约 ${formatMoney(total)}，较即时达一站购预计省 ${formatMoney(savings)}`)
  }
  if (takeoutSavings) {
    const { self_cook_cost, estimated_takeout_cost, saved_vs_takeout } = takeoutSavings
    lines.push(`自制预估 ${formatMoney(self_cook_cost)} · 外卖约 ${formatMoney(estimated_takeout_cost)} · 预计省 ${formatMoney(saved_vs_takeout)}`)
  }
  if (grocery.saved_by_fridge_amount > 0) lines.push(`🧊 冰箱食材预计省 ${formatMoney(grocery.saved_by_fridge_amount)}`)
  if (substitutionSavings > 0) lines.push(`🔄 食材平替预计省 ${formatMoney(substitutionSavings)}`)

  lines.push('', aisleText)
  return lines.join('\n')
}

function formatMoney(amount: number): string {
  return `¥${amount.toFixed(2)}`
}

export function formatShareAisles(
  groups: { label: string; items: MergedGroceryItem[] }[],
  readyToCook: ReadyToCookOption[],
  unitPriceLabel: (item: MergedGroceryItem) => string,
): string {
  let number = 0
  const sections = groups.map(({ label, items: aisleItems }) => [
    label,
    ...aisleItems.map((item) => {
      const pack = item.pack_label && item.packs_needed > 0
        ? `${item.pack_label} × ${item.packs_needed}`
        : `按需 ${item.total_amount}${item.unit}`
      return [`${++number}. ${item.name}`, pack, unitPriceLabel(item)].filter(Boolean).join(' · ')
    }),
  ].join('\n'))
  if (readyToCook.length) {
    sections.push(['🥗 净菜包', ...readyToCook.map((item) => `${++number}. ${item.sku_keyword}`)].join('\n'))
  }
  return sections.join('\n\n') || '本清单暂无待购食材。'
}

export function isNextDayPickup(platform: Pick<PlatformRelayConfig, 'platform_id' | 'fulfillment_mode'>): boolean {
  return platform.fulfillment_mode === 'next_day_pickup' || platform.platform_id === 'duoduo'
}

export const shoppingPlatforms: ShoppingPlatformId[] = ['xiaoxiang', 'dingdong', 'pupu', 'qixian', 'hema', 'duoduo']

export type PlatformBarQuote = Pick<PlatformRelayConfig,
  'platform_id' | 'fulfillment_mode' | 'estimated_checkout_payable_total' | 'checkout_free_shipping_gap' | 'base_delivery_fee' | 'covers_full_order'
>
type QuoteStore = Pick<ReturnType<typeof useMealStore>, 'grocery' | 'includeNextDayQuotes' | 'disabledPlatforms' | 'preferredPlatforms'>

export function useGroceryPlatformQuotes(store: QuoteStore) {
  function isPlatformDisabled(id: ShoppingPlatformId, quote?: PlatformRelayConfig): boolean {
    return store.disabledPlatforms.includes(id) || quote?.is_disabled === true
  }

  function platformPreferenceRank(id: ShoppingPlatformId, quote?: PlatformRelayConfig): number {
    if (store.preferredPlatforms.includes(id)) return 2
    return quote?.is_preferred === true ? 1 : 0
  }

  function hasCheckoutQuote(platform: PlatformRelayConfig): boolean {
    return !isPlatformDisabled(platform.platform_id, platform)
      && platform.is_covered_in_city !== false && platform.estimated_checkout_basket_total > 0
  }

  const platformQuotes = computed(() => store.grocery?.platform_quotes ?? [])
  const visiblePlatformQuotes = computed(() => platformQuotes.value.filter((quote) =>
    !isPlatformDisabled(quote.platform_id, quote) && quote.is_covered_in_city !== false
      && (store.includeNextDayQuotes || !isNextDayPickup(quote)),
  ))
  const platformBarQuotes = computed(() => visiblePlatformQuotes.value
    .filter((quote) => quote.is_covered_in_city !== false && (quote.estimated_checkout_basket_total > 0 || quote.covers_full_order === false)
      && Number.isFinite(quote.estimated_checkout_payable_total) && quote.estimated_checkout_payable_total >= 0)
    .map(({ platform_id, fulfillment_mode, estimated_checkout_payable_total, checkout_free_shipping_gap, base_delivery_fee, covers_full_order }): PlatformBarQuote => ({
      platform_id, fulfillment_mode, estimated_checkout_payable_total, checkout_free_shipping_gap, base_delivery_fee, covers_full_order,
    })))
  const allPlatformRows = computed(() => shoppingPlatforms.map((id) => {
    const quote = platformQuotes.value.find((platform) => platform.platform_id === id)
    const pickup = isNextDayPickup({ platform_id: id, fulfillment_mode: quote?.fulfillment_mode })
    const eta = deliveryEtaLabel(quote, pickup)
    const payable = quote && hasCheckoutQuote(quote) ? quote.estimated_checkout_payable_total : Number.MAX_VALUE
    return {
      id, name: quote?.platform_name || pricePlatformLabels[id], quote, pickup, eta, payable,
      unavailable: quote?.is_covered_in_city === false,
      disabled: isPlatformDisabled(id, quote),
      preferred: store.preferredPlatforms.includes(id),
    }
  }))
  const checkoutQuotes = computed(() => platformQuotes.value.filter((platform) =>
    platform.covers_full_order !== false && !isNextDayPickup(platform) && hasCheckoutQuote(platform))
    .sort((a, b) => a.estimated_checkout_payable_total - b.estimated_checkout_payable_total
      || platformPreferenceRank(b.platform_id, b) - platformPreferenceRank(a.platform_id, a)))

  return {
    platformQuotes, visiblePlatformQuotes, platformBarQuotes, allPlatformRows, checkoutQuotes,
    isPlatformDisabled, hasCheckoutQuote, platformPreferenceRank,
  }
}

export function deliveryEtaLabel(quote: PlatformRelayConfig | undefined, pickup = false): string {
  if (quote?.delivery_eta_label) return quote.delivery_eta_label
  if (pickup) return '次日自提'
  return quote?.estimated_delivery_minutes ? `约${quote.estimated_delivery_minutes}分钟达` : ''
}

export function coverageLabel(platform: PlatformRelayConfig, pickup: boolean): string {
  if (platform.is_covered_in_city === true) return pickup ? '城市可自提' : '城市可配送'
  if (platform.is_covered_in_city === false) return '当前城市未覆盖'
  return '覆盖待确认'
}

export function checkoutShippingText(platform: PlatformRelayConfig): string {
  if (platform.estimated_checkout_basket_total <= 0) return '该平台暂无计价包装商品'
  if (isNextDayPickup(platform)) return '0门槛免运费'
  if (platform.checkout_free_shipping_gap > 0) {
    return `还差 ¥${platform.checkout_free_shipping_gap.toFixed(2)} 免基础运费`
  }
  return '已达基础免运门槛'
}

export function useGroceryPriceRadar(store: ReturnType<typeof useMealStore>) {
  const radar = shallowRef<PriceRadarResponse | null>(null)
  let visible = false
  let radarVersion = 0
  let radarCity = ''

  async function loadPriceRadar(): Promise<void> {
    const version = ++radarVersion
    const city = store.cityName
    if (city !== radarCity || store.isOfflineMode) radar.value = null
    radarCity = city
    if (store.isOfflineMode) return
    try {
      const response = await apiRequest<PriceRadarResponse>(
        `/api/v1/prices/radar?city=${encodeURIComponent(city)}&limit=6`, 'GET', undefined, { skipDedup: true },
      )
      if (version === radarVersion && city === store.cityName) radar.value = response
    } catch {
      // 雷达是辅助信息，接口暂不可用时收起卡片。
      if (version === radarVersion) radar.value = null
    }
  }

  function showRadar(): void {
    visible = true
    void loadPriceRadar()
  }

  function hideRadar(): void {
    visible = false
    ++radarVersion
  }

  watch([() => store.cityName, () => store.isOfflineMode, () => store.priceCalibrations], () => {
    if (visible) void loadPriceRadar()
  })
  onScopeDispose(hideRadar)
  return { radar, showRadar, hideRadar }
}

export function getRadarMenuRecipeIds(store: ReturnType<typeof useMealStore>): string[] {
  return store.mode === 'daily' && store.activeMenu
    ? store.activeMenu.dishes.map(({ recipe_id }) => recipe_id)
    : store.days.flatMap(({ dishes }) => dishes.map(({ recipe_id }) => recipe_id))
}

export function pickNextRadarRecipe(item: PriceRadarItem, menuRecipeIds: string[]): { recipeId: string; recipeName: string } | null {
  const index = item.recommended_recipe_ids.findIndex((id) => id && !menuRecipeIds.includes(id))
  if (index === -1) return null
  return { recipeId: item.recommended_recipe_ids[index], recipeName: item.recommended_recipe_names[index] ?? '' }
}

export async function addRadarRecipe(
  store: ReturnType<typeof useMealStore>,
  item: PriceRadarItem,
  runAction: (action: () => Promise<void>) => Promise<void>,
): Promise<void> {
  const nextRecipe = pickNextRadarRecipe(item, getRadarMenuRecipeIds(store))
  if (!nextRecipe) return
  const { recipeId, recipeName } = nextRecipe
  const { activeMenuId: menuId, mode } = store
  const sharedMenu = mode === 'daily' && !!store.activeMenu
  if (mode === 'daily' && menuId && !sharedMenu) {
    uni.showToast({ title: '菜单暂未同步，请稍后再试', icon: 'none' })
    return
  }

  try {
    await runAction(async () => {
      const added = sharedMenu ? await store.addDishToActiveMenu(recipeId) : await addLocalRadarDish(store, recipeId, recipeName || item.ingredient_name)
      if (!added || menuId !== store.activeMenuId || mode !== store.mode) return
      const name = store.todayDishes.find(({ recipe_id }) => recipe_id === recipeId)?.name
        || recipeName || item.ingredient_name
      vibrateLight()
      uni.showToast({ title: `已加入「${name}」，正在重算6平台比价`, icon: 'none' })

      if (!store.includeNextDayQuotes) {
        store.groceryRecipe = null
        store.includeNextDayQuotes = true // 由 store 监听并刷新整桌采购报价。
      } else if (!sharedMenu || store.groceryRecipe || !store.grocery) {
        await store.setGroceryRecipe(null)
      }
    })
  } catch {
    if (menuId === store.activeMenuId && mode === store.mode) uni.showToast({ title: '加菜失败，请重试', icon: 'none' })
  }
}

async function addLocalRadarDish(store: ReturnType<typeof useMealStore>, recipeId: string, recipeName: string): Promise<boolean> {
  const { activeMenuId: menuId, mode, days, servings, cityName } = store
  const cachedRecipe = store.recipeCatalog.find(({ id }) => id === recipeId)
  const [recipe, grocery] = await Promise.all([
    cachedRecipe ?? apiRequest<Recipe[]>(`/api/v1/recipes?q=${encodeURIComponent(recipeName)}`)
      .then((recipes) => recipes.find(({ id }) => id === recipeId)),
    apiRequest<GroceryListResponse>('/api/v1/grocery', 'POST', {
      recipe_ids: [recipeId], menu_id: menuId, servings, city: cityName,
      district: store.districtName, poi_name: store.poiName, lat: store.locationCtx?.lat, lng: store.locationCtx?.lng,
      city_tier_factor: store.cityTierFactor, pantry_ingredients: menuId ? [] : store.pantryIngredients,
      include_next_day: false,
    }),
  ])
  if (menuId !== store.activeMenuId || mode !== store.mode || days !== store.days || servings !== store.servings
    || cityName !== store.cityName || getRadarMenuRecipeIds(store).includes(recipeId)) return false
  const quote = grocery.dish_cost_breakdowns.find(({ recipe_id }) => recipe_id === recipeId)
  if (!recipe || !quote) throw new Error('菜谱或报价暂不可用')

  const { id, ingredients: recipeIngredients, ...recipeDetails } = recipe
  const ingredients = recipeIngredients.map((ingredient, index) => {
    const line = quote.ingredients[index]
    if (line?.ingredient_id !== ingredient.ingredient_id) throw new Error('食材用量暂不可用')
    return { ...ingredient, scaled_amount: line.amount, estimated_cost: line.usage_cost, in_fridge: line.in_fridge }
  })
  const core = ingredients.filter(({ is_optional, is_pantry_staple, scaled_amount }) => !is_optional && !is_pantry_staple && scaled_amount > 0)
  const missing = core.filter(({ in_fridge }) => !in_fridge)
  const dish: PlannedDish = {
    ...recipeDetails, recipe_id: id, servings, ingredients, estimated_dish_cost: quote.usage_cost,
    total_calories: Math.round(recipe.calories_per_base_serving * servings),
    total_time_minutes: Number(recipe.steps.reduce((sum, step) => sum + step.duration_minutes, 0).toFixed(1)),
    use_ready_to_cook: false,
    wok_warning: servings >= 5 && recipe.steps.some(({ phase }) => phase === 'active_fry')
      ? `当前 ${servings} 人份食材量较大，建议分两锅快炒。` : null,
    fridge_matched_items: ingredients.filter(({ in_fridge }) => in_fridge).map(({ name }) => name),
    missing_core_ingredients: missing.map(({ name }) => name),
    fridge_coverage_ratio: core.length ? 1 - missing.length / core.length : 0,
    recommend_reasons: [],
  }
  const day = store.todayPlan
  const dishes = [...(day?.dishes ?? []), dish]
  const cost = dishes.reduce((sum, entry) => sum + entry.estimated_dish_cost, 0)
  const calories = dishes.reduce((sum, entry) => sum + entry.total_calories, 0)
  store.days = [{
    day_index: 0, day_label: '今日菜单', algorithm_summary: '', weather_context: null,
    serial_time_minutes: 0, orchestrated_time_minutes: 0, ...day, dishes,
    total_estimated_cost: Number(cost.toFixed(2)), cost_per_person: Number((cost / servings).toFixed(2)),
    total_calories: calories, calories_per_person: Math.round(calories / servings),
    fridge_hits: [...new Set(dishes.flatMap(({ fridge_matched_items }) => fridge_matched_items))],
  }, ...days.slice(1)]
  writeOfflineCache(offlineCacheKeys.menu, {
    menu: store.activeMenu, menus: store.menus, mode, days: store.days, servings,
    activePresetId: store.activePresetId, fridgeOnly: store.fridgeOnly, readyToCookIds: store.readyToCookIds,
  })
  return true
}
