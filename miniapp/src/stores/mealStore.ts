import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import type {
  AIChefAskResponse,
  AIFridgeRecipeResponse,
  AIInspireResponse,
  CookingLog,
  CookingLogCreate,
  CookingLogSummary,
  DailyMealPlan,
  GroceryListRequest,
  GroceryListResponse,
  LLMConfigStatus,
  LLMConfigUpdate,
  MealPlanRequest,
  MealPlanResponse,
  OrchestratedTimelineResponse,
  PlanMode,
  PlannedDish,
  ScenePreset,
  SwapDishRequest,
  TimelineRequest,
  UserPreferences,
} from '@/types/api'
import { requestAuthorizedLocation } from '@/utils/platform'
import { apiRequest } from '@/utils/request'

const FALLBACK_PRESETS: ScenePreset[] = [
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
  const preferredFlavors = ref<string[]>([])

  // 2. 跨端共享偏好与冰箱食材状态（排菜页 <-> 买菜页 <-> 我的食账 实时联动）
  const pantryIngredients = ref<string[]>([])
  const excludedIngredients = ref<string[]>([])
  const likedRecipeIds = ref<string[]>([])
  const cityTierFactor = ref<number>(1.0)
  const cityName = ref<string>('标准城市生活圈')

  // 3. 排菜结果、统筹时间轴与买菜清单
  const days = ref<DailyMealPlan[]>([])
  const timeline = ref<OrchestratedTimelineResponse | null>(null)
  const grocery = ref<GroceryListResponse | null>(null)
  const readyToCookIds = ref<string[]>([])
  const excludePantryStaples = ref<boolean>(true)

  // 4. AI 灵感主厨、清冰箱创编、厨房急救与大模型配置状态
  const aiChefMessage = ref<string>('')
  const aiMeta = ref<{ provider: string; mode: string; latencyMs: number } | null>(null)
  const lastChefAnswer = ref<AIChefAskResponse | null>(null)
  const llmConfig = ref<LLMConfigStatus | null>(null)

  // 5. 食光打卡日志与加载状态
  const logSummary = ref<CookingLogSummary | null>(null)
  const loading = ref<boolean>(false)
  const aiLoading = ref<boolean>(false)
  const initialized = ref<boolean>(false)

  const todayPlan = computed<DailyMealPlan | null>(() => days.value[0] ?? null)
  const todayDishes = computed<PlannedDish[]>(() => todayPlan.value?.dishes ?? [])

  async function requestPlanEndpoint(payload: MealPlanRequest): Promise<MealPlanResponse> {
    return apiRequest<MealPlanResponse>('/api/v1/plans/generate', 'POST', payload)
  }

  async function bootstrap(): Promise<void> {
    if (initialized.value && days.value.length > 0) return
    initialized.value = true

    await Promise.allSettled([
      loadPresets(),
      loadPreferences(),
      loadFridge(),
      loadCookingLogs(),
      loadLLMConfig(),
    ])
    await generatePlan()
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
    try {
      const pref = await apiRequest<UserPreferences>('/api/v1/preferences', 'GET')
      servings.value = pref.default_servings ?? 2
      meatRatio.value = pref.meat_ratio ?? 0.5
      maxPrepComplexity.value = pref.max_complexity ?? 3
      maxCookComplexity.value = pref.max_complexity ?? 3
      budgetPerMeal.value = pref.budget_per_meal ?? 65
      excludedIngredients.value = pref.excluded_ingredients ?? []
      likedRecipeIds.value = pref.liked_recipe_ids ?? []
      pantryIngredients.value = pref.pantry_ingredients ?? []
      cityTierFactor.value = pref.city_factor ?? 1.0
      cityName.value = pref.city_name || '标准城市生活圈'
    } catch {
      // 使用默认本地偏好
    }
  }

  async function savePreferences(partial?: Partial<UserPreferences>): Promise<boolean> {
    const payload: UserPreferences = {
      default_servings: partial?.default_servings ?? servings.value,
      meat_ratio: partial?.meat_ratio ?? meatRatio.value,
      max_complexity: partial?.max_complexity ?? maxCookComplexity.value,
      budget_per_meal: partial?.budget_per_meal ?? budgetPerMeal.value,
      excluded_ingredients: partial?.excluded_ingredients ?? excludedIngredients.value,
      liked_recipe_ids: partial?.liked_recipe_ids ?? likedRecipeIds.value,
      pantry_ingredients: partial?.pantry_ingredients ?? pantryIngredients.value,
      city_factor: partial?.city_factor ?? cityTierFactor.value,
      city_name: partial?.city_name ?? cityName.value,
    }
    try {
      const saved = await apiRequest<UserPreferences>('/api/v1/preferences', 'PUT', payload)
      servings.value = saved.default_servings
      budgetPerMeal.value = saved.budget_per_meal
      excludedIngredients.value = saved.excluded_ingredients
      likedRecipeIds.value = saved.liked_recipe_ids
      pantryIngredients.value = saved.pantry_ingredients
      cityTierFactor.value = saved.city_factor
      cityName.value = saved.city_name
      return true
    } catch {
      return false
    }
  }

  async function applyPreset(preset: ScenePreset): Promise<void> {
    activePresetId.value = preset.id
    mode.value = 'daily'
    servings.value = preset.servings
    meatRatio.value = preset.meat_ratio
    maxPrepComplexity.value = preset.max_prep_complexity
    maxCookComplexity.value = preset.max_cook_complexity
    budgetPerMeal.value = preset.budget_per_meal
    lunchboxOnly.value = preset.lunchbox_only
    preferredFlavors.value = [...preset.preferred_flavors]
    await generatePlan()
  }

  async function generatePlan(): Promise<void> {
    loading.value = true
    try {
      const req: MealPlanRequest = {
        preset_id: activePresetId.value,
        mode: mode.value,
        days: mode.value === 'daily' ? 1 : 5,
        servings: servings.value,
        meat_ratio: meatRatio.value,
        max_prep_complexity: maxPrepComplexity.value,
        max_cook_complexity: maxCookComplexity.value,
        budget_per_meal: budgetPerMeal.value,
        lunchbox_only: lunchboxOnly.value,
        pantry_ingredients: pantryIngredients.value,
        preferred_flavors: preferredFlavors.value,
        liked_recipe_ids: likedRecipeIds.value,
        excluded_ingredients: excludedIngredients.value,
        city_tier_factor: cityTierFactor.value,
      }
      const res = await requestPlanEndpoint(req)
      days.value = res.days || []
      readyToCookIds.value = []
      await refreshTimelineAndGrocery()
    } catch (err) {
      const msg = err instanceof Error ? err.message : '排菜请求失败'
      uni.showToast({ title: msg, icon: 'none' })
    } finally {
      loading.value = false
    }
  }

  async function inspireByPrompt(promptText: string): Promise<void> {
    const clean = promptText.trim()
    if (clean.length < 2) {
      uni.showToast({ title: '请至少输入 2 个字描述您的用餐想法', icon: 'none' })
      return
    }
    aiLoading.value = true
    try {
      const res = await apiRequest<AIInspireResponse>('/api/v1/ai/inspire', 'POST', {
        prompt: clean,
        city_tier_factor: cityTierFactor.value,
      })
      aiChefMessage.value = res.chef_message
      aiMeta.value = {
        provider: res.provider_used,
        mode: res.dispatch_mode,
        latencyMs: Math.round(res.latency_ms),
      }

      if (res.parsed_request) {
        servings.value = res.parsed_request.servings ?? servings.value
        meatRatio.value = res.parsed_request.meat_ratio ?? meatRatio.value
        lunchboxOnly.value = Boolean(res.parsed_request.lunchbox_only)
        if (res.parsed_request.pantry_ingredients?.length) {
          for (const ing of res.parsed_request.pantry_ingredients) {
            if (!pantryIngredients.value.includes(ing)) {
              pantryIngredients.value.push(ing)
            }
          }
        }
      }

      days.value = res.plan.days || []
      readyToCookIds.value = []
      await refreshTimelineAndGrocery()
    } catch (err) {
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
    aiLoading.value = true
    try {
      const res = await apiRequest<AIFridgeRecipeResponse>('/api/v1/ai/fridge-recipe', 'POST', {
        ingredients: pantryIngredients.value,
        servings: servings.value,
        taste_hint: tasteHint,
        save_to_private: saveToPrivate,
      })
      aiChefMessage.value = res.chef_tip
      aiMeta.value = {
        provider: res.provider_used,
        mode: res.dispatch_mode,
        latencyMs: Math.round(res.latency_ms),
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
          },
        ]
      } else {
        const d0 = days.value[0]
        d0.dishes.unshift(res.dish)
        recomputeDaySummary(d0)
      }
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
    const payload: SwapDishRequest = {
      current_recipe_id: dish.recipe_id,
      exclude_recipe_ids: day.dishes.map((d) => d.recipe_id),
      target_category: dish.category,
      servings: servings.value,
      max_prep_complexity: maxPrepComplexity.value,
      max_cook_complexity: maxCookComplexity.value,
      lunchbox_only: lunchboxOnly.value,
      pantry_ingredients: pantryIngredients.value,
      preferred_flavors: preferredFlavors.value,
      excluded_ingredients: excludedIngredients.value,
      city_tier_factor: cityTierFactor.value,
    }
    try {
      const replacement = await apiRequest<PlannedDish>('/api/v1/plans/swap', 'POST', payload)
      const idx = day.dishes.findIndex((d) => d.recipe_id === dish.recipe_id)
      if (idx !== -1) {
        day.dishes.splice(idx, 1, replacement)
        const rtcPos = readyToCookIds.value.indexOf(dish.recipe_id)
        if (rtcPos !== -1) readyToCookIds.value.splice(rtcPos, 1)
        recomputeDaySummary(day)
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
      if (!pantryIngredients.value.includes(item)) {
        pantryIngredients.value.push(item)
        changed = true
      }
    }
    if (changed) {
      await Promise.allSettled([savePreferences(), refreshTimelineAndGrocery()])
    }
  }

  async function removePantryIngredient(name: string): Promise<void> {
    const pos = pantryIngredients.value.indexOf(name)
    if (pos >= 0) {
      pantryIngredients.value.splice(pos, 1)
      await Promise.allSettled([savePreferences(), refreshTimelineAndGrocery()])
    }
  }

  async function calibrateLocation(): Promise<void> {
    const calibrated = await requestAuthorizedLocation()
    if (!calibrated) return
    cityTierFactor.value = calibrated.city_tier_factor
    cityName.value = calibrated.city_name
    await savePreferences()
    await generatePlan()
    uni.showToast({
      title: `已切换至${calibrated.city_name} (系数 ${calibrated.city_tier_factor})`,
      icon: 'none',
    })
  }

  async function refreshTimelineAndGrocery(): Promise<void> {
    const firstDayDishes = days.value[0]?.dishes ?? []
    if (!firstDayDishes.length) {
      timeline.value = null
      grocery.value = null
      return
    }
    const todayIds = firstDayDishes.map((d) => d.recipe_id)
    const allIds = days.value.flatMap((d) => d.dishes.map((item) => item.recipe_id))

    const tlPayload: TimelineRequest = {
      recipe_ids: todayIds,
      servings: servings.value,
      ready_to_cook_recipe_ids: readyToCookIds.value,
    }
    const grPayload: GroceryListRequest = {
      recipe_ids: allIds,
      ready_to_cook_recipe_ids: readyToCookIds.value,
      servings: servings.value,
      exclude_pantry_staples: excludePantryStaples.value,
      pantry_ingredients: pantryIngredients.value,
      excluded_ingredient_ids: excludedIngredients.value,
      city_tier_factor: cityTierFactor.value,
    }

    const [tlRes, grRes] = await Promise.allSettled([
      apiRequest<OrchestratedTimelineResponse>('/api/v1/timeline', 'POST', tlPayload),
      apiRequest<GroceryListResponse>('/api/v1/grocery', 'POST', grPayload),
    ])

    if (tlRes.status === 'fulfilled') {
      timeline.value = tlRes.value
      if (days.value[0]) {
        days.value[0].orchestrated_time_minutes = tlRes.value.orchestrated_total_minutes
        days.value[0].serial_time_minutes = tlRes.value.serial_total_minutes
      }
    }
    if (grRes.status === 'fulfilled') {
      grocery.value = grRes.value
    }
  }

  async function loadCookingLogs(): Promise<void> {
    try {
      logSummary.value = await apiRequest<CookingLogSummary>('/api/v1/logs', 'GET')
    } catch {
      // 离线静默降级
    }
  }

  async function checkInCookingLog(rating = 5, note = ''): Promise<boolean> {
    const dishes = todayDishes.value
    if (!dishes.length) {
      uni.showToast({ title: '今日还没有排菜方案哦', icon: 'none' })
      return false
    }
    const payload: CookingLogCreate = {
      servings: servings.value,
      dish_names: dishes.map((d) => d.name),
      recipe_ids: dishes.map((d) => d.recipe_id),
      total_cost: todayPlan.value?.total_estimated_cost ?? 0,
      total_calories: todayPlan.value?.total_calories ?? 0,
      rating,
      note: note.trim() || `完成 ${dishes.length} 道家常菜`,
      consume_fridge: true,
    }
    try {
      await apiRequest<CookingLog | CookingLogSummary>('/api/v1/logs', 'POST', payload)
      await Promise.allSettled([loadCookingLogs(), loadFridge()])
      uni.showToast({ title: '已打卡并自动扣减冰箱库存', icon: 'none' })
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : '打卡保存失败'
      uni.showToast({ title: msg, icon: 'none' })
      return false
    }
  }

  // 我的冰箱库存管理
  const fridgeItems = ref<import('@/types/api').FridgeItem[]>([])

  async function loadFridge(): Promise<void> {
    try {
      const list = await apiRequest<import('@/types/api').FridgeItem[]>('/api/v1/fridge', 'GET')
      fridgeItems.value = Array.isArray(list) ? list : []
      pantryIngredients.value = fridgeItems.value.map((x) => x.name)
    } catch {
      // 离线静默降级
    }
  }

  async function addFridgeQuickText(text: string): Promise<boolean> {
    if (!text.trim()) return false
    try {
      const res = await apiRequest<import('@/types/api').FridgeBatchResponse>('/api/v1/fridge/quick-text', 'POST', { text })
      fridgeItems.value = res.items
      pantryIngredients.value = res.items.map((x) => x.name)
      uni.showToast({ title: res.message || '已放入冰箱', icon: 'none' })
      await refreshTimelineAndGrocery()
      return true
    } catch {
      return false
    }
  }

  async function addFridgeSingle(item: import('@/types/api').FridgeItemCreate): Promise<boolean> {
    try {
      await apiRequest<import('@/types/api').FridgeItem>('/api/v1/fridge', 'POST', item)
      await loadFridge()
      await refreshTimelineAndGrocery()
      return true
    } catch {
      return false
    }
  }

  async function scanFridgePhoto(imageBase64?: string, note = ''): Promise<boolean> {
    aiLoading.value = true
    try {
      const res = await apiRequest<import('@/types/api').FridgeBatchResponse>('/api/v1/fridge/scan-image', 'POST', {
        image_base64: imageBase64 || null,
        note,
        auto_save: true,
      })
      fridgeItems.value = res.items
      pantryIngredients.value = res.items.map((x) => x.name)
      uni.showToast({ title: res.message || '拍照识别完成', icon: 'none' })
      await refreshTimelineAndGrocery()
      return true
    } finally {
      aiLoading.value = false
    }
  }

  async function removeFridgeItem(id: number): Promise<void> {
    try {
      await apiRequest(`/api/v1/fridge/${id}`, 'DELETE')
      await loadFridge()
      await refreshTimelineAndGrocery()
    } catch {
      fridgeItems.value = fridgeItems.value.filter((x) => x.id !== id)
    }
  }

  async function recommendFromFridge(): Promise<void> {
    activePresetId.value = 'clear_fridge'
    pantryIngredients.value = fridgeItems.value.map((x) => x.name)
    await generatePlan()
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
    preferredFlavors,
    pantryIngredients,
    fridgeItems,
    excludedIngredients,
    likedRecipeIds,
    cityTierFactor,
    cityName,
    days,
    todayPlan,
    todayDishes,
    timeline,
    grocery,
    readyToCookIds,
    excludePantryStaples,
    aiChefMessage,
    aiMeta,
    lastChefAnswer,
    llmConfig,
    logSummary,
    loading,
    aiLoading,
    bootstrap,
    loadPresets,
    loadPreferences,
    savePreferences,
    applyPreset,
    generatePlan,
    inspireByPrompt,
    createFridgeRecipe,
    askChef,
    swapDish,
    toggleReadyToCook,
    toggleLikeRecipe,
    addPantryIngredient,
    removePantryIngredient,
    loadFridge,
    addFridgeQuickText,
    addFridgeSingle,
    scanFridgePhoto,
    removeFridgeItem,
    recommendFromFridge,
    calibrateLocation,
    refreshTimelineAndGrocery,
    loadCookingLogs,
    checkInCookingLog,
    loadLLMConfig,
    updateLLMConfig,
  }
})
