import { defineStore } from 'pinia'
import { ref } from 'vue'
import { apiRequest } from '@/utils/request'
import { requestAuthorizedLocation } from '@/utils/platform'

export const useMealPlanStore = defineStore('mealPlan', () => {
  // 排菜参数状态
  const mode = ref<'daily' | 'weekly'>('daily')
  const servings = ref<number>(2)
  const meatRatio = ref<number>(0.5)
  const maxPrepComplexity = ref<number>(3)
  const maxCookComplexity = ref<number>(3)
  const budgetPerMeal = ref<number>(60)
  const cityTierFactor = ref<number>(1.0)
  const cityLabel = ref<string>('标准城市参考价')

  // 结果数据状态
  const days = ref<any[]>([])
  const timeline = ref<any | null>(null)
  const grocery = ref<any | null>(null)
  const readyToCookIds = ref<string[]>([])
  const excludePantryStaples = ref<boolean>(true)
  const loading = ref<boolean>(false)

  async function calibrateByLocation() {
    const loc = await requestAuthorizedLocation()
    if (!loc) return
    const res = await apiRequest<{ city_name: string; city_tier_factor: number }>(
      `/api/v1/location/price-factor?lat=${loc.lat}&lng=${loc.lng}`,
      'GET',
    )
    cityTierFactor.value = res.city_tier_factor
    cityLabel.value = res.city_name
    await generatePlan()
  }

  async function generatePlan() {
    loading.value = true
    try {
      const planRes = await apiRequest<any>('/api/v1/meal-plans/generate', 'POST', {
        mode: mode.value,
        days: mode.value === 'daily' ? 1 : 5,
        servings: servings.value,
        meat_ratio: meatRatio.value,
        max_prep_complexity: maxPrepComplexity.value,
        max_cook_complexity: maxCookComplexity.value,
        budget_per_meal: budgetPerMeal.value,
        city_tier_factor: cityTierFactor.value,
      })
      days.value = planRes.days || []
      await refreshTimelineAndGrocery()
    } finally {
      loading.value = false
    }
  }

  async function swapDish(dayIndex: number, currentRecipeId: string) {
    const day = days.value[dayIndex]
    if (!day) return
    const excludeIds = day.dishes.map((d: any) => d.recipe_id)
    const replacement = await apiRequest<any>('/api/v1/meal-plans/swap', 'POST', {
      current_recipe_id: currentRecipeId,
      exclude_recipe_ids: excludeIds,
      servings: servings.value,
      max_prep_complexity: maxPrepComplexity.value,
      max_cook_complexity: maxCookComplexity.value,
      city_tier_factor: cityTierFactor.value,
    })
    const idx = day.dishes.findIndex((d: any) => d.recipe_id === currentRecipeId)
    if (idx !== -1) {
      day.dishes.splice(idx, 1, replacement)
      await refreshTimelineAndGrocery()
    }
  }

  async function toggleReadyToCook(recipeId: string) {
    const pos = readyToCookIds.value.indexOf(recipeId)
    if (pos >= 0) {
      readyToCookIds.value.splice(pos, 1)
    } else {
      readyToCookIds.value.push(recipeId)
    }
    await refreshTimelineAndGrocery()
  }

  async function refreshTimelineAndGrocery() {
    const firstDayDishes = days.value[0]?.dishes || []
    if (!firstDayDishes.length) return
    const allRecipeIds = days.value.flatMap((d: any) => d.dishes.map((x: any) => x.recipe_id))
    const todayIds = firstDayDishes.map((x: any) => x.recipe_id)

    const [tlRes, grRes] = await Promise.all([
      apiRequest<any>('/api/v1/cooking/timeline', 'POST', {
        recipe_ids: todayIds,
        servings: servings.value,
        ready_to_cook_recipe_ids: readyToCookIds.value,
      }),
      apiRequest<any>('/api/v1/grocery-list/merge', 'POST', {
        recipe_ids: allRecipeIds,
        ready_to_cook_recipe_ids: readyToCookIds.value,
        servings: servings.value,
        exclude_pantry_staples: excludePantryStaples.value,
        city_tier_factor: cityTierFactor.value,
      }),
    ])
    timeline.value = tlRes
    grocery.value = grRes
  }

  return {
    mode,
    servings,
    meatRatio,
    maxPrepComplexity,
    maxCookComplexity,
    budgetPerMeal,
    cityTierFactor,
    cityLabel,
    days,
    timeline,
    grocery,
    readyToCookIds,
    excludePantryStaples,
    loading,
    calibrateByLocation,
    generatePlan,
    swapDish,
    toggleReadyToCook,
    refreshTimelineAndGrocery,
  }
})
