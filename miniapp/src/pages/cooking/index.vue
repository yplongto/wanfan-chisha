<template>
  <view class="page-wrap cooking-page">
    <view class="prep-header">
      <view class="row-between">
        <text class="page-title">🧂 食材与调料配比</text>
        <button class="copy-button" :disabled="!prepCards.length" @tap="copyRatios(prepCards)">📋 复制配比</button>
      </view>
      <view class="row-between prep-controls">
        <view class="row-wrap">
          <text class="muted-text">{{ weeklyDayLabel ? `${weeklyDayLabel} · ` : '' }}{{ prepCards.length }} 道菜</text>
          <view class="serving-stepper" aria-label="配比人数">
            <button :disabled="prepServings <= 1" aria-label="减少一人份" @tap="adjustServings(-1)">−</button>
            <text aria-live="polite">{{ prepServings }}人份</text>
            <button :disabled="prepServings >= 8" aria-label="增加一人份" @tap="adjustServings(1)">+</button>
          </view>
          <button v-if="servingOverride !== null" class="serving-reset" @tap="servingOverride = null">恢复默认</button>
        </view>
        <button class="wake-button" :class="{ 'wake-active': keepAwake }" :aria-pressed="keepAwake" @tap="toggleWakeLock">🔆 常亮</button>
      </view>
      <text class="muted-text spoon-guide">💡 1大勺≈15ml · 1小勺≈5g</text>
      <text v-if="prepCards.some((card) => card.estimated && (!card.readyPack || showRecipeRatios[card.id]))" class="muted-text spoon-guide">部分用量为估算</text>
    </view>
    <view v-if="store.isOfflineMode" class="row-between offline-banner">
      <text aria-live="polite">📡 弱网/离线兜底 · 展示缓存数据 ({{ store.offlineCacheTime }})</text>
      <button class="offline-retry" :disabled="store.retryingOnlineSync" @tap="store.retryOnlineSync()">
        {{ store.retryingOnlineSync ? '同步中…' : '重试同步' }}
      </button>
    </view>

    <view v-if="!prepCards.length" class="card muted-text">
      {{ store.loading ? '正在加载菜单…' : '先在菜单页选菜，配比单会自动更新。' }}
    </view>

    <view v-for="card in prepCards" :key="card.id" class="card">
      <view class="row-between">
        <view class="dish-heading">
          <text class="dish-title">{{ card.name }}</text>
          <text class="muted-text dish-time">⏱ {{ card.totalMinutes }}分钟</text>
        </view>
        <view class="dish-actions">
          <button
            v-if="hasPreparedItems(card)"
            class="prep-reset"
            role="button"
            tabindex="0"
            :aria-label="'重选' + card.name + '的备菜'"
            @tap="resetPreparedItems(card)"
            @keydown.enter.space.prevent="resetPreparedItems(card)"
          >重选</button>
          <button class="copy-button copy-dish" :aria-label="'复制' + card.name + '的配比'" @tap="copyRatios([card])">复制</button>
        </view>
      </view>

      <text v-if="card.readyPack" class="pack-note">📦 已选净菜包 · {{ card.readyPack }}（按包装说明烹制）</text>
      <button
        v-if="card.readyPack"
        class="pack-reference-toggle"
        :aria-expanded="!!showRecipeRatios[card.id]"
        @tap="showRecipeRatios[card.id] = !showRecipeRatios[card.id]"
      >{{ showRecipeRatios[card.id] ? '收起原菜谱参考配比 ▴' : '查看原菜谱参考配比 ▾' }}</button>

      <template v-if="!card.readyPack || showRecipeRatios[card.id]">
        <view class="prep-section">
          <text class="prep-label">🥬 主料配比</text>
          <button
            v-for="item in card.food"
            :key="item.prepKey"
            class="ratio-row"
            :class="{ 'ratio-row-checked': preparedKeys.has(item.prepKey) }"
            role="checkbox"
            aria-role="checkbox"
            :aria-checked="preparedKeys.has(item.prepKey)"
            tabindex="0"
            hover-class="none"
            @tap="togglePreparedItem(item.prepKey)"
            @keydown.enter.space.prevent="togglePreparedItem(item.prepKey)"
          >
            <text class="prep-check" aria-hidden="true">{{ preparedKeys.has(item.prepKey) ? '✓' : '' }}</text>
            <view class="row-between ratio-content">
              <view class="ingredient-name">
                <text>{{ item.name }}</text>
                <text v-if="item.inFridge" class="tag fridge-tag">冰箱已有</text>
                <text v-if="item.is_optional" class="tag">可选</text>
              </view>
              <text class="amount">{{ item.amountText }}</text>
            </view>
          </button>
          <text v-if="!card.food.length" class="muted-text">菜谱未列出主料</text>
        </view>

        <view class="prep-section seasoning-section">
          <text class="prep-label">🧂 调料配比</text>
          <button
            v-for="item in card.seasonings"
            :key="item.prepKey"
            class="ratio-row"
            :class="{ 'ratio-row-checked': preparedKeys.has(item.prepKey) }"
            role="checkbox"
            aria-role="checkbox"
            :aria-checked="preparedKeys.has(item.prepKey)"
            tabindex="0"
            hover-class="none"
            @tap="togglePreparedItem(item.prepKey)"
            @keydown.enter.space.prevent="togglePreparedItem(item.prepKey)"
          >
            <text class="prep-check" aria-hidden="true">{{ preparedKeys.has(item.prepKey) ? '✓' : '' }}</text>
            <view class="row-between ratio-content">
              <view class="ingredient-name">
                <text>{{ item.name }}</text>
                <text v-if="item.is_optional" class="tag">可选</text>
              </view>
              <view class="measure">
                <text class="amount">{{ item.amountText }}</text>
                <text v-if="item.spoon" class="muted-text"> · {{ item.spoon }}</text>
              </view>
            </view>
          </button>
          <text v-if="!card.seasonings.length" class="muted-text">菜谱未列出额外调料</text>
        </view>
      </template>

      <text v-if="card.tips" class="tip">💡 {{ card.tips }}</text>
      <text v-if="card.wokWarning && (!card.readyPack || showRecipeRatios[card.id])" class="tip">🍳 {{ card.wokWarning }}</text>
    </view>

    <view v-if="prepCards.length" class="card checkin-card">
      <button
        class="btn-primary checkin-button"
        :disabled="checkInDisabled"
        :loading="checkingIn && !stockReviewOpen"
        @tap="onCheckIn"
      >{{ checkInButtonLabel }}</button>
      <button
        v-if="!checkedIn"
        class="checkin-toggle"
        :disabled="checkingIn || !!pendingCheckIn"
        :aria-expanded="showCheckinFields"
        @tap="showCheckinFields = !showCheckinFields"
      >补充评分与心得 {{ showCheckinFields ? '▴' : '▾' }}</button>
      <view v-if="!checkedIn && showCheckinFields" class="checkin-fields">
        <view class="row-wrap checkin-stars" aria-label="晚餐评分">
          <button
            v-for="star in 5"
            :key="star"
            class="star"
            :aria-label="star + ' 星'"
            :aria-pressed="rating === star"
            :disabled="checkingIn || !!pendingCheckIn"
            @tap="rating = star"
          >{{ star <= rating ? '★' : '☆' }}</button>
        </view>
        <input v-model="checkinNote" :disabled="checkingIn || !!pendingCheckIn" class="field" placeholder="记录一句下厨心得（选填）" aria-label="打卡心得" />
      </view>
      <view v-if="checkedIn" class="checkin-signatures" :aria-busy="signatureLoading">
        <view v-for="dish in signatureDishes" :key="dish.id" class="signature-dish">
          <text class="signature-name">{{ dish.name }}</text>
          <text v-if="dish.favoriteUnavailable" aria-live="polite">{{ sharedPrivateFavoriteMessage }}</text>
          <text v-else-if="dish.isSignature" class="signature-status">🏅 已是拿手菜</text>
          <button
            v-else
            class="signature-action"
            :disabled="signatureLoading || signatureLoadError || !!savingSignatureId"
            :loading="savingSignatureId === dish.id"
            @tap="markSignatureDish(dish.id)"
          >⭐ 设为拿手菜</button>
        </view>
        <view v-if="signatureLoadError" class="row-wrap">
          <text class="muted-text">收藏状态加载失败</text>
          <button class="signature-action" @tap="loadCheckinFavorites">重试</button>
        </view>
      </view>
    </view>

    <view v-if="prepCards.length" class="reference-card">
      <button
        class="reference-toggle row-between"
        :aria-expanded="showReferenceSteps"
        @tap="showReferenceSteps = !showReferenceSteps"
      >
        <text>{{ showReferenceSteps ? '📖 参考做法步骤' : '📖 需要参考做法步骤？点击展开' }}</text>
        <text aria-hidden="true">{{ showReferenceSteps ? '▴' : '▾' }}</text>
      </button>
      <view v-if="showReferenceSteps" class="reference-content">
        <view v-for="card in prepCards" :key="card.id" class="reference-dish">
          <text class="prep-label">{{ card.name }}</text>
          <text v-if="card.baseServings !== undefined && prepServings !== card.baseServings" class="reference-serving-note">
            当前已按 {{ prepServings }} 人份缩放，用量以上方配比为准
          </text>
          <text v-if="!card.steps.length" class="muted-text">菜谱未提供做法</text>
          <view v-for="step in card.steps" :key="step.id" class="reference-step">
            <text class="step-number">{{ step.step_no }}.</text>
            <view class="step-content">
              <text>{{ step.instruction }}</text>
              <view v-if="step.timerSeconds > 0" class="timer-actions">
                <template v-if="timers[step.id]?.remainingSeconds > 0">
                  <text class="timer-clock">⏱ {{ timeLabel(timers[step.id].remainingSeconds) }}</text>
                  <button class="copy-button copy-dish" @tap="cancelTimer(step.id)">停止</button>
                </template>
                <template v-else>
                  <text v-if="timers[step.id]" class="timer-clock">已到点</text>
                  <button class="copy-button copy-dish" @tap="startTimer(step.id, step.timerSeconds)">
                    {{ timers[step.id] ? '重新计时' : '⏱ 计时 ' + timeLabel(step.timerSeconds) }}
                  </button>
                </template>
              </view>
            </view>
          </view>
        </view>
      </view>
    </view>

    <view v-if="stockReviewOpen && stockReview" class="stock-overlay">
      <view class="stock-backdrop" @tap="closeStockReview" @touchmove.stop.prevent />
      <view class="stock-sheet" role="dialog" aria-label="扣减冰箱库存确认">
        <view class="stock-sheet-header">
          <text class="dish-title">🎉 做好开饭！</text>
          <text class="stock-savings">预计比外卖省 ¥{{ takeoutSavings }}</text>
          <text class="muted-text">勾选本顿实际使用的库存。</text>
          <text v-if="servingOverride !== null" class="muted-text">库存用量按菜单的 {{ store.servings }} 人份计算。</text>
          <text v-if="stockUpdateMessage" class="stock-message" aria-live="polite">{{ stockUpdateMessage }}</text>
        </view>
        <scroll-view scroll-y class="stock-list" :style="{ height: Math.min(Math.max(stockReview.rows.length, 1) * 112, 440) + 'rpx' }">
          <checkbox-group @change="onStockSelection">
            <label v-for="row in stockReview.rows" :key="row.item.id" class="stock-row">
              <checkbox
                :value="String(row.item.id)"
                :checked="selectedStockIds.includes(String(row.item.id))"
                :disabled="checkingIn || !!pendingCheckIn || row.deductAmount <= 0"
                color="#16A34A"
              />
              <view class="stock-row-detail">
                <text class="prep-label">{{ row.item.name }}</text>
                <text class="muted-text">当前 {{ row.item.amount }}{{ row.item.unit }} · {{ stockUsageLabel(row) }}</text>
              </view>
            </label>
          </checkbox-group>
          <text v-if="!stockReview.rows.length" class="muted-text stock-empty">当前没有匹配的冰箱库存。</text>
        </scroll-view>
        <view class="stock-actions">
          <button class="btn-secondary stock-cancel" :disabled="checkingIn" @tap="closeStockReview">
            {{ pendingCheckIn ? '稍后重试' : '取消' }}
          </button>
          <button class="btn-primary stock-confirm" :disabled="checkingIn" :loading="checkingIn" @tap="confirmStockReview">
            {{ stockConfirmLabel }}
          </button>
        </view>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { onHide, onLoad, onShow, onUnload } from '@dcloudio/uni-app'
import { isFavoriteNotFound, sharedPrivateFavoriteMessage, useMealStore } from '@/stores/mealStore'
import type { CookingLog, CookingLogCreate, FavoriteRecipeItem, FridgeDeductionItem, FridgeItem, PlannedDish, RecipeDetailResponse, ScaledIngredient } from '@/types/api'
import { toggleCookingWakeLock, vibrateLight } from '@/utils/platform'
import { apiRequest, invalidateInflightGetRequests } from '@/utils/request'

const store = useMealStore()
const selectedDayIndex = ref(0)
const selectedMeal = computed(() => (store.mode === 'weekly' ? store.days[selectedDayIndex.value] : undefined) ?? store.days[0])
const selectedDishes = computed(() => selectedMeal.value?.dishes ?? [])
const weeklyDayLabel = computed(() => store.mode === 'weekly' ? selectedMeal.value?.day_label : undefined)
const servingOverride = ref<number | null>(null)
const prepServings = computed(() => servingOverride.value ?? store.servings)
const preparedKeys = ref(new Set<string>())
const keepAwake = ref(false)
let wakeRequestVersion = 0
const showRecipeRatios = ref<Record<string, boolean>>({})
const showReferenceSteps = ref(false)
const showCheckinFields = ref(false)
const rating = ref(5)
const checkinNote = ref('')
const checkingIn = ref(false)
const checkedIn = ref(false)
const pendingCheckIn = shallowRef<CookingLogCreate | null>(null)
const checkinFavorites = shallowRef<FavoriteRecipeItem[]>([])
const signatureLoading = ref(false)
const signatureLoadError = ref(false)
const savingSignatureId = ref('')
const signatureNotFoundIds = shallowRef<string[]>([])
let signatureRequestVersion = 0
const stockReviewOpen = ref(false)
const stockReview = ref<StockReview | null>(null)
const selectedStockIds = ref<string[]>([])
const stockUpdateMessage = ref('')

interface StockReviewRow {
  item: FridgeItem
  deductAmount: number
  remainingAmount: number
  comparable: boolean
}

interface StockReview {
  rows: StockReviewRow[]
}

const volumeInMl: Record<string, number> = {
  ml: 1, '毫升': 1, l: 1000, '升': 1000,
  tbsp: 15, '汤勺': 15, '汤匙': 15, '大勺': 15, '大匙': 15,
  tsp: 5, '茶匙': 5, '小勺': 5, '小匙': 5,
}
const weightInGrams: Record<string, number> = {
  g: 1, '克': 1, kg: 1000, '千克': 1000, '公斤': 1000, '斤': 500, '两': 50,
}
const gramsPerTeaspoon: Record<string, number> = {
  '盐': 6, '食盐': 6, '食用盐': 6,
  '白糖': 4, '白砂糖': 4, '砂糖': 4,
}
const spoonFractions = [
  [0, ''], [1 / 8, '1/8'], [1 / 4, '1/4'], [1 / 3, '1/3'], [1 / 2, '半'],
  [2 / 3, '2/3'], [3 / 4, '3/4'], [1, ''],
] as const

function adjustServings(change: number): void {
  const servings = Math.max(1, Math.min(8, prepServings.value + change))
  servingOverride.value = servings === store.servings ? null : servings
}

function toggleWakeLock(): void {
  if (keepAwake.value) {
    releaseWakeLock()
    return
  }
  const version = ++wakeRequestVersion
  const fail = () => {
    if (version !== wakeRequestVersion) return
    keepAwake.value = false
    uni.showToast({ title: '当前无法开启常亮', icon: 'none' })
  }
  keepAwake.value = true
  try {
    uni.setKeepScreenOn({ keepScreenOn: true, fail })
  } catch {
    fail()
  }
}

function releaseWakeLock(): void {
  if (!keepAwake.value) return
  ++wakeRequestVersion
  keepAwake.value = false
  toggleCookingWakeLock(false)
}

function scaleAmount(item: ScaledIngredient, ratio: number): number {
  // 与 engine._scale_factor 和 pricing._unit_info 一致，先换算到基础单位再取一位小数。
  let factor = ratio ** 0.92
  if (item.scaling_type === 'step') factor = ratio <= 1 ? 1 : ratio <= 1.5 ? 1.5 : ratio <= 2.5 ? 2 : 2.5
  if (item.scaling_type === 'log') factor = ratio >= 1 ? 1 + 0.65 * Math.log(ratio) : Math.max(0.65, ratio)
  const unit = item.unit.normalize('NFKC').trim().toLowerCase()
  const unitFactor = weightInGrams[unit] ?? (unit === 'l' || unit === '升' ? 1000 : 1)
  const amount = item.amount * factor * unitFactor
  // Python round 对可精确表示的半数采用就近取偶数，JS toFixed 则向上取整。
  const rounded = amount % 1 === 0.25 ? Math.floor(amount) + 0.2 : Number(amount.toFixed(1))
  return rounded / unitFactor
}

const recipeScales = computed(() => selectedDishes.value.map((dish: PlannedDish & { base_servings?: number }) => {
  const knownBase = dish.base_servings ?? store.privateRecipes.find(({ id }) => id === dish.recipe_id)?.base_servings
    ?? store.recipeCatalog.find(({ id }) => id === dish.recipe_id)?.base_servings
  if (knownBase) return { dish, baseServings: knownBase, exact: true }

  // 菜单只带原始用量和已缩放用量。离线时用两者反推最常见的原方人数。
  const matches = (base: number) => dish.ingredients.every((item) => scaleAmount(item, dish.servings / base) === item.scaled_amount)
  const base = [2, 1, 3, 4, 5, 6, 7, 8].find(matches)
  // 各规则随基准人数单调递减，相邻基准有相同用量时需要查原菜谱。
  const exact = base !== undefined && (base === 1 || !matches(base - 1)) && !matches(base + 1)
  return { dish, baseServings: base ?? 2, exact }
}))

const detailBases = ref(new Map<string, number>())
const missingBasesKey = computed(() => JSON.stringify([
  store.activeMenuId, recipeScales.value.filter(({ exact }) => !exact).map(({ dish }) => dish.recipe_id),
]))

watch(missingBasesKey, (_key, _previous, onCleanup) => {
  let current = true
  onCleanup(() => { current = false })
  detailBases.value.clear()
  const query = store.activeMenuId ? `?menu_id=${encodeURIComponent(store.activeMenuId)}` : ''
  for (const { dish, exact } of recipeScales.value) {
    if (exact) continue
    const id = dish.recipe_id
    void apiRequest<Pick<RecipeDetailResponse, 'base_servings'>>(`/api/v1/recipes/${encodeURIComponent(id)}${query}`)
      .then(({ base_servings }) => {
        if (current && base_servings > 0) detailBases.value.set(id, base_servings)
      })
      .catch(() => { /* 离线时继续用本地估算。 */ })
  }
}, { immediate: true })

function amountLabel(item: ScaledIngredient): string {
  const unit = item.unit.trim()
  if (item.scaled_amount <= 0 || unit === '适量' || unit === '少许') return unit === '少许' ? '少许' : '适量'
  const normalizedUnit = unit.toLowerCase()
  const volume = volumeInMl[normalizedUnit]
  if (volume) return `${Number((item.scaled_amount * volume).toPrecision(12))}ml`
  const weight = weightInGrams[normalizedUnit]
  if (weight) return `${Number((item.scaled_amount * weight).toPrecision(12))}g`
  return `${item.scaled_amount}${unit}`
}

function seasoningMeasure(item: ScaledIngredient): string {
  const unit = item.unit.trim().toLowerCase()
  const grams = item.scaled_amount * (weightInGrams[unit] ?? 0)
  const gramsPerSpoon = gramsPerTeaspoon[item.name]
  const ml = item.scaled_amount * (volumeInMl[unit] ?? 0) + (gramsPerSpoon ? grams / gramsPerSpoon * 5 : 0)
  if (ml <= 0) return ''

  const tablespoons = ml >= 7.5
  const spoons = ml / (tablespoons ? 15 : 5)
  if (spoons < 1 / 16) return '少许'

  const whole = Math.floor(spoons)
  const remainder = spoons - whole
  const [fraction, label] = spoonFractions.reduce((closest, candidate) => (
    Math.abs(candidate[0] - remainder) < Math.abs(closest[0] - remainder) ? candidate : closest
  ))
  const count = whole + Number(fraction === 1)
  const spoon = tablespoons ? '勺' : '小勺'
  if (count && label === '半') return `约${count}${spoon}半`
  const quantity = count ? (label ? `${count}又${label}` : String(count)) : label
  return `约${quantity || '1/8'}${spoon}`
}

function isSeasoning(item: ScaledIngredient): boolean {
  return item.category === '厨房常备调料' || item.is_pantry_staple
}

function matchesStock(ingredient: ScaledIngredient, item: FridgeItem): boolean {
  if (item.amount <= 0) return false
  const name = stockAliases.get(ingredient.name) ?? ingredient.name
  const stockedName = stockAliases.get(item.name) ?? item.name
  return ingredient.is_pantry_staple
    ? stockedName === name
    : stockedName.includes(name) || name.includes(stockedName)
}

function prepItemKey(dishId: string, ingredientId: string): string {
  return `${dishId}:${ingredientId}`
}

const prepCards = computed(() => recipeScales.value.map(({ dish, baseServings, exact }) => {
  const readyPack = dish.use_ready_to_cook ? dish.ready_to_cook : null
  const totalMinutes = readyPack
    ? Math.max(3, Number((dish.steps.reduce((sum, step) => sum + step.duration_minutes, 0) - readyPack.saves_minutes).toFixed(1)))
    : dish.total_time_minutes
  const servings = prepServings.value
  const detailBase = detailBases.value.get(dish.recipe_id)
  const recipeBaseServings = exact ? baseServings : detailBase
  const ratio = servings / (recipeBaseServings ?? baseServings)
  const adjusted = servingOverride.value !== null && servings !== dish.servings
  const ingredients = adjusted
    ? dish.ingredients.map((item) => ({ ...item, scaled_amount: scaleAmount(item, ratio) }))
    : dish.ingredients
  const wokWarning = adjusted
    ? (servings >= 5 && dish.steps.some(({ phase }) => phase === 'active_fry')
      ? `当前 ${servings} 人份食材量较大，建议「${dish.name}」分两锅猛火快炒以保持锅气。` : null)
    : dish.wok_warning

  return {
    id: dish.recipe_id,
    name: dish.name,
    baseServings: recipeBaseServings,
    totalMinutes,
    readyPack: readyPack?.sku_keyword,
    tips: dish.tips,
    wokWarning,
    estimated: adjusted && !exact && !detailBase,
    food: ingredients.filter((item) => !isSeasoning(item)).map((item) => ({
      ...item,
      prepKey: prepItemKey(dish.recipe_id, item.ingredient_id),
      amountText: amountLabel(item),
      inFridge: item.in_fridge || dish.fridge_matched_items.includes(item.name)
        || store.fridgeItems.some((stock) => matchesStock(item, stock)),
    })),
    seasonings: ingredients.filter(isSeasoning).map((item) => ({
      ...item,
      prepKey: prepItemKey(dish.recipe_id, item.ingredient_id),
      amountText: amountLabel(item),
      spoon: seasoningMeasure(item),
    })),
    steps: readyPack
      ? [{ id: `${dish.recipe_id}:pack`, step_no: 1, instruction: '拆封后，按包装注明的火候和时间烹制。', timerSeconds: 0 }]
      : [...dish.steps].sort((a, b) => a.step_no - b.step_no).map((step) => ({
        ...step,
        id: `${dish.recipe_id}:${step.step_no}`,
        timerSeconds: Math.ceil(step.timer_seconds || step.duration_minutes * 60),
      })),
  }
}))

type PrepCard = (typeof prepCards.value)[number]

function togglePreparedItem(key: string): void {
  if (!preparedKeys.value.delete(key)) preparedKeys.value.add(key)
  vibrateLight()
}

function hasPreparedItems(card: PrepCard): boolean {
  return [...card.food, ...card.seasonings].some(({ prepKey }) => preparedKeys.value.has(prepKey))
}

function resetPreparedItems(card: PrepCard): void {
  for (const { prepKey } of [...card.food, ...card.seasonings]) preparedKeys.value.delete(prepKey)
}

watch(() => selectedDishes.value.flatMap((dish) => (
  dish.ingredients.map((item) => prepItemKey(dish.recipe_id, item.ingredient_id))
)), (keys) => {
  const currentKeys = new Set(keys)
  for (const key of preparedKeys.value) {
    if (!currentKeys.has(key)) preparedKeys.value.delete(key)
  }
})

function copyRatios(cards: PrepCard[]): void {
  if (!cards.length) return
  const dishes = cards.map((card) => {
    const tip = card.tips && `💡 ${card.tips}`
    if (card.readyPack) {
      return [`${card.name}（净菜包：${card.readyPack} · 按包装说明烹制）`, tip].filter(Boolean).join('\n')
    }
    return [
      card.name,
      card.food.length > 0 && '🥬 主料',
      ...card.food.map((item) => `${item.name} ${item.amountText}${item.is_optional ? '（可选）' : ''}`),
      card.seasonings.length > 0 && '🧂 调料',
      ...card.seasonings.map((item) => `${item.name} ${item.amountText}${item.spoon ? ' · ' + item.spoon : ''}${item.is_optional ? '（可选）' : ''}`),
      tip,
      card.wokWarning && `🍳 ${card.wokWarning}`,
    ].filter(Boolean).join('\n')
  })
  if (cards.some((card) => !card.readyPack)) {
    const estimate = cards.some((card) => !card.readyPack && card.estimated) ? '（部分用量为估算）' : ''
    dishes.unshift(`食材与调料配比 · ${prepServings.value}人份${estimate}`)
  }

  uni.setClipboardData({
    data: dishes.join('\n\n'),
    fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
  })
}

const mealKey = computed(() => JSON.stringify([
  store.activeMenuId,
  store.mode,
  selectedMeal.value?.day_index,
  store.servings,
  selectedDishes.value.map((dish) => [dish.recipe_id, dish.use_ready_to_cook]),
]))

const timers = ref<Record<string, { endsAt: number; remainingSeconds: number }>>({})
let timerInterval: ReturnType<typeof setInterval> | undefined

watch(mealKey, () => {
  servingOverride.value = null
  showRecipeRatios.value = {}
  showReferenceSteps.value = false
  showCheckinFields.value = false
  timers.value = {}
  stopTimerInterval()
  checkedIn.value = false
  pendingCheckIn.value = null
  resetStockReview()
})

function stopTimerInterval(): void {
  clearInterval(timerInterval)
  timerInterval = undefined
}

function updateTimers(): void {
  const now = Date.now()
  let finished = false
  let active = false
  for (const timer of Object.values(timers.value)) {
    if (!timer.remainingSeconds) continue
    timer.remainingSeconds = Math.max(0, Math.ceil((timer.endsAt - now) / 1000))
    finished ||= timer.remainingSeconds === 0
    active ||= timer.remainingSeconds > 0
  }
  if (!active) stopTimerInterval()
  if (finished) {
    vibrateLight()
    uni.showToast({ title: '⏰ 计时到点', icon: 'none' })
  }
}

function startTimer(id: string, seconds: number): void {
  if (!Number.isFinite(seconds) || seconds <= 0 || timers.value[id]?.remainingSeconds > 0) return
  timers.value[id] = { endsAt: Date.now() + seconds * 1000, remainingSeconds: seconds }
  timerInterval ??= setInterval(updateTimers, 250)
}

function cancelTimer(id: string): void {
  delete timers.value[id]
  updateTimers()
}

function timeLabel(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

const stockAliases = new Map([['西红柿', '番茄'], ['马铃薯', '土豆'], ['圆白菜', '包菜']])
const countUnits = new Set(['个', '颗'])

function sameStockUnit(from: string, to: string): boolean {
  return from === to || (countUnits.has(from) && countUnits.has(to))
}

function stockUnitFactor(from: string, to: string): number {
  if (sameStockUnit(from, to)) return 1
  const a = from.trim().toLowerCase()
  const b = to.trim().toLowerCase()
  if (weightInGrams[a] && weightInGrams[b]) return weightInGrams[a] / weightInGrams[b]
  if (volumeInMl[a] && volumeInMl[b]) return volumeInMl[a] / volumeInMl[b]
  return 0
}

function buildStockReview(): StockReview {
  const rows = new Map<number, StockReviewRow>()
  const ingredients = selectedDishes.value.flatMap((dish) => dish.use_ready_to_cook && dish.ready_to_cook ? [] : dish.ingredients)
  for (const ingredient of ingredients) {
    if (ingredient.scaled_amount <= 0) continue
    let needed = ingredient.scaled_amount
    for (const item of store.fridgeItems) {
      if (!matchesStock(ingredient, item)) continue

      let row = rows.get(item.id)
      if (!row) {
        row = { item: { ...item }, comparable: false, deductAmount: 0, remainingAmount: item.amount }
        rows.set(item.id, row)
      }
      const factor = stockUnitFactor(ingredient.unit, item.unit)
      if (!factor) continue
      row.comparable = true
      if (needed <= 0 || row.remainingAmount <= 0) continue

      const amount = Math.min(needed, row.remainingAmount / factor)
      const remaining = Number(Math.max(0, row.remainingAmount - amount * factor).toFixed(1))
      if (remaining >= row.remainingAmount) continue
      const roundRemainingNeed = !ingredient.is_pantry_staple && sameStockUnit(ingredient.unit, item.unit)
      row.remainingAmount = remaining
      row.deductAmount = Number((item.amount - remaining).toFixed(1))
      needed = roundRemainingNeed ? Number((needed - amount).toFixed(1)) : needed - amount
    }
  }
  return { rows: Array.from(rows.values()) }
}

function stockUsageLabel(row: StockReviewRow): string {
  if (!row.comparable) return '单位不同，需手动处理'
  if (row.deductAmount === 0) return '预计保留'
  if (row.remainingAmount === 0) return '预计用完'
  return `预计扣减 ${row.deductAmount}${row.item.unit}`
}

const takeoutSavings = computed(() => {
  // 与烹饪打卡账本使用同一外卖估算口径。
  const cost = selectedMeal.value?.total_estimated_cost ?? 0
  return (Math.max(cost * 2.1, store.servings * 28) - cost).toFixed(2)
})
const checkInDisabled = computed(() => checkingIn.value || store.loading || checkedIn.value)
const checkInButtonLabel = computed(() => checkedIn.value ? '✓ 本顿已打卡' : '✅ 做好开饭打卡')
const signatureDishes = computed(() => {
  const signatureIds = new Set(checkinFavorites.value.filter((item) => item.is_signature).map((item) => item.recipe_id))
  return selectedDishes.value.map(({ recipe_id: id, name, source_type }) => ({
    id, name, isSignature: signatureIds.has(id),
    favoriteUnavailable: signatureNotFoundIds.value.includes(id) || (source_type === 'private' && store.isSharedPrivateRecipe(id)),
  }))
})
const stockConfirmLabel = computed(() => {
  if (pendingCheckIn.value) return '重试打卡'
  return selectedStockIds.value.length ? '确认打卡并更新冰箱' : '确认打卡'
})

watch(checkedIn, (saved) => {
  if (saved) {
    void loadCheckinFavorites()
  } else {
    ++signatureRequestVersion
    checkinFavorites.value = []
    signatureNotFoundIds.value = []
    signatureLoading.value = false
    signatureLoadError.value = false
  }
}, { flush: 'sync' })

async function loadCheckinFavorites(): Promise<void> {
  const version = ++signatureRequestVersion
  signatureLoading.value = true
  signatureLoadError.value = false
  try {
    const [items] = await Promise.all([
      apiRequest<FavoriteRecipeItem[]>(
        `/api/v1/favorites?city=${encodeURIComponent(store.cityName)}`, 'GET', undefined, { skipDedup: true },
      ),
      selectedDishes.value.some(({ source_type }) => source_type === 'private') && store.loadPrivateRecipes(),
    ])
    if (version === signatureRequestVersion) checkinFavorites.value = items
  } catch {
    if (version === signatureRequestVersion) signatureLoadError.value = true
  } finally {
    if (version === signatureRequestVersion) signatureLoading.value = false
  }
}

async function markSignatureDish(recipeId: string): Promise<void> {
  if (!checkedIn.value || signatureLoading.value || signatureLoadError.value || savingSignatureId.value) return
  const dish = signatureDishes.value.find(({ id }) => id === recipeId)
  if (!dish || dish.favoriteUnavailable || dish.isSignature) return
  const favorite = checkinFavorites.value.find((item) => item.recipe_id === recipeId)

  const version = signatureRequestVersion
  savingSignatureId.value = recipeId
  try {
    const updated = await apiRequest<FavoriteRecipeItem>(`/api/v1/favorites/${encodeURIComponent(recipeId)}`, 'POST',
      favorite ? { is_signature: true, note: favorite.note } : { is_signature: true },
    )
    if (version !== signatureRequestVersion) return
    checkinFavorites.value = [...checkinFavorites.value.filter((item) => item.recipe_id !== recipeId), updated]
    vibrateLight()
  } catch (failure) {
    if (version !== signatureRequestVersion) return
    const unavailable = isFavoriteNotFound(failure)
    if (unavailable) signatureNotFoundIds.value = [...signatureNotFoundIds.value, recipeId]
    uni.showToast({ title: unavailable ? sharedPrivateFavoriteMessage : '设置拿手菜失败，请重试', icon: 'none' })
  } finally {
    savingSignatureId.value = ''
  }
}

function resetStockReview(): void {
  stockReviewOpen.value = false
  stockReview.value = null
  selectedStockIds.value = []
  stockUpdateMessage.value = ''
}

function closeStockReview(): void {
  if (checkingIn.value) return
  if (pendingCheckIn.value) stockReviewOpen.value = false
  else resetStockReview()
}

function onStockSelection(event: Event | { detail?: { value?: string[] } }): void {
  if (checkingIn.value || pendingCheckIn.value) return
  selectedStockIds.value = (event as { detail?: { value?: string[] } }).detail?.value ?? []
}

async function saveCheckIn(key: string, fridgeDeductions: FridgeDeductionItem[] = []): Promise<void> {
  if (!pendingCheckIn.value) {
    const dishes = selectedDishes.value
    const checkInRequestId = `checkin_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`
    pendingCheckIn.value = {
      servings: store.servings,
      menu_id: store.activeMenuId,
      dish_names: dishes.map((dish) => dish.name),
      recipe_ids: dishes.map((dish) => dish.recipe_id),
      total_cost: selectedMeal.value?.total_estimated_cost ?? 0,
      total_calories: selectedMeal.value?.total_calories ?? 0,
      rating: rating.value,
      note: checkinNote.value.trim() || `完成 ${dishes.length} 道家常菜`,
      consume_fridge: false,
      client_request_id: checkInRequestId,
      fridge_deductions: fridgeDeductions,
    }
  }
  const payload = pendingCheckIn.value
  try {
    await apiRequest<CookingLog>('/api/v1/logs', 'POST', payload)
  } catch (error) {
    if (key !== mealKey.value || pendingCheckIn.value !== payload) return
    const message = error instanceof Error ? error.message : '打卡保存失败'
    const status = error as { status?: number; statusCode?: number } | null | undefined
    if (status?.status === 409 || status?.statusCode === 409
      || /更新|冲突|未找到待扣减的食材|\b409\b|\bconflict\b/i.test(message)) {
      await store.loadFridge(true)
      if (key !== mealKey.value || pendingCheckIn.value !== payload) return
      const latest = buildStockReview()
      const selectedIds = new Set(selectedStockIds.value)
      pendingCheckIn.value = null
      stockReview.value = latest
      selectedStockIds.value = latest.rows
        .filter((row) => row.deductAmount > 0 && selectedIds.has(String(row.item.id)))
        .map((row) => String(row.item.id))
      stockUpdateMessage.value = '库存已被其他成员更新，请核对最新余量后重新确认'
      stockReviewOpen.value = true
    } else {
      uni.showToast({ title: message, icon: 'none' })
    }
    return
  }

  invalidateInflightGetRequests('/api/v1/logs', '/api/v1/analytics/savings-report')
  await Promise.allSettled([store.loadFridge(true), store.loadCookingLogs(), store.loadSavingsReport()])
  if (key !== mealKey.value || pendingCheckIn.value !== payload) return
  pendingCheckIn.value = null
  resetStockReview()
  checkedIn.value = true
  checkinNote.value = ''
  uni.showToast({
    title: payload.fridge_deductions?.length ? '已打卡并更新冰箱' : '已完成烹饪打卡',
    icon: 'success',
  })
}

async function onCheckIn(): Promise<void> {
  if (checkInDisabled.value || !prepCards.value.length) return
  vibrateLight()
  if (stockReview.value) {
    stockReviewOpen.value = true
    return
  }

  const key = mealKey.value
  checkingIn.value = true
  try {
    if (!pendingCheckIn.value) {
      await store.loadFridge()
      if (key !== mealKey.value) return
      const review = buildStockReview()
      if (review.rows.length) {
        stockReview.value = review
        selectedStockIds.value = review.rows.filter((row) => row.deductAmount > 0).map((row) => String(row.item.id))
        stockReviewOpen.value = true
        return
      }
    }
    await saveCheckIn(key)
  } finally {
    checkingIn.value = false
  }
}

async function confirmStockReview(): Promise<void> {
  const review = stockReview.value
  if (checkingIn.value || !review || !prepCards.value.length) return
  vibrateLight()
  const key = mealKey.value
  const selected = review.rows.filter((row) => row.deductAmount > 0 && selectedStockIds.value.includes(String(row.item.id)))
  checkingIn.value = true
  stockUpdateMessage.value = ''
  try {
    await saveCheckIn(key, selected.map((row) => ({
      item_id: row.item.id,
      deduct_amount: row.deductAmount,
      expected_amount: row.item.amount,
    })))
  } finally {
    checkingIn.value = false
  }
}

onLoad((options) => {
  const dayIndex = options?.day_index ?? ''
  const index = /^\d+$/.test(dayIndex) ? Number(dayIndex) : 0
  selectedDayIndex.value = Number.isSafeInteger(index) ? index : 0
})

onShow(() => {
  uni.setNavigationBarTitle({ title: '食材与调料配比' })
  uni.setNavigationBarColor({ frontColor: '#000000', backgroundColor: '#F5F7F6' })
  updateTimers()
  if (Object.values(timers.value).some((timer) => timer.remainingSeconds > 0)) {
    timerInterval ??= setInterval(updateTimers, 250)
  }
  if (store.activeMenu && !store.loading) void store.refreshActiveMenu(true)
  else if (!store.days.length) void store.bootstrap()
  if (checkedIn.value && !savingSignatureId.value) void loadCheckinFavorites()
})

onHide(() => {
  releaseWakeLock()
  stopTimerInterval()
})
onUnload(() => {
  ++signatureRequestVersion
  releaseWakeLock()
  stopTimerInterval()
})
</script>

<style scoped>
.cooking-page {
  min-height: 100vh;
  box-sizing: border-box;
  background: #F5F7F6;
  color: #1E293B;
}
.cooking-page .card {
  border-color: #E5ECE8;
  box-shadow: none;
}
.cooking-page .muted-text { color: #64748B; }
.row-between { gap: 12rpx; }
.prep-header { margin: 4rpx 0 22rpx; }
.prep-controls { margin-top: 10rpx; }
.serving-stepper {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  border: 1rpx solid #E6ECE8;
  border-radius: 999rpx;
  background: #FFFFFF;
  color: #1E293B;
  font-size: 24rpx;
  font-weight: 600;
  white-space: nowrap;
}
.serving-stepper button,
.serving-reset,
.wake-button {
  margin: 0;
  padding: 0;
  border: 0;
  background: transparent;
  color: #2F855A;
  white-space: nowrap;
}
.serving-stepper button {
  width: 60rpx;
  border-radius: 999rpx;
  font-size: 30rpx;
  line-height: 58rpx;
}
.serving-reset {
  padding: 0 4rpx;
  font-size: 22rpx;
  line-height: 58rpx;
  text-decoration: underline;
}
.wake-button {
  flex-shrink: 0;
  padding: 0 14rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 999rpx;
  color: #64748B;
  font-size: 24rpx;
  line-height: 56rpx;
}
.wake-active { border-color: #2F855A; background: #EFF5F1; color: #2F855A; }
.spoon-guide { display: block; margin-top: 8rpx; }
.dish-heading,
.ingredient-name,
.stock-row-detail { min-width: 0; }
.stock-row-detail {
  display: flex;
  flex-direction: column;
}
.page-title { font-size: 35rpx; font-weight: 750; }
.dish-title { font-size: 32rpx; font-weight: 700; }
.dish-heading,
.ingredient-name,
.timer-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6rpx 12rpx;
}
.dish-time { flex-shrink: 0; }
.dish-actions { display: flex; flex-shrink: 0; align-items: center; gap: 8rpx; }
.prep-reset {
  margin: 0;
  padding: 8rpx 10rpx;
  border: 0;
  background: transparent;
  color: #64748B;
  font-size: 22rpx;
  line-height: 1.4;
}
.copy-button,
.offline-retry,
.signature-action,
.checkin-toggle,
.pack-reference-toggle,
.reference-toggle {
  flex-shrink: 0;
  margin: 0;
  padding: 12rpx 18rpx;
  border: 1rpx solid #DCFCE7;
  border-radius: 14rpx;
  background: #F2FBF5;
  color: #226C47;
  font-size: 25rpx;
  font-weight: 650;
  line-height: 1.4;
}
.cooking-page button::after { border: 0; }
.copy-dish { padding: 8rpx 16rpx; font-size: 24rpx; }
.cooking-page button[disabled] { opacity: 0.58; }
.offline-banner {
  margin-bottom: 20rpx;
  padding: 12rpx 16rpx;
  border-radius: 16rpx;
  background: #FFFFFF;
  color: #64748B;
  font-size: 24rpx;
}
.pack-note { display: block; margin-top: 10rpx; color: #226C47; font-weight: 600; }
.pack-reference-toggle { display: inline-block; margin-top: 10rpx; }
.prep-section { margin-top: 20rpx; }
.prep-label {
  display: block;
  margin-bottom: 6rpx;
  font-size: 27rpx;
  font-weight: 700;
}
.ratio-row {
  display: flex;
  align-items: center;
  gap: 10rpx;
  width: 100%;
  margin: 0;
  padding: 9rpx 0;
  border: 0;
  border-bottom: 1rpx solid #E5ECE8;
  border-radius: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
}
.ratio-row:last-child { border-bottom: 0; }
.ratio-row:focus-visible,
.prep-reset:focus-visible { outline: 2rpx solid #2F855A; outline-offset: 2rpx; }
.prep-check {
  display: flex;
  flex: 0 0 24rpx;
  align-items: center;
  justify-content: center;
  height: 24rpx;
  box-sizing: border-box;
  border: 1rpx solid #CBD5E1;
  border-radius: 50%;
  font-size: 20rpx;
  font-weight: 700;
  line-height: 1;
}
.ratio-row-checked .prep-check {
  border-color: #BDE5CF;
  background: #BDE5CF;
  color: #226C47;
}
.ratio-content { flex: 1; min-width: 0; transition: opacity 160ms ease; }
.ratio-row-checked .ratio-content { opacity: 0.45; }
.ratio-row-checked .ratio-content text { text-decoration: line-through; }
.amount { flex-shrink: 0; font-weight: 700; }
.tag {
  padding: 2rpx 9rpx;
  border-radius: 8rpx;
  background: #F1F5F3;
  color: #64748B;
  font-size: 21rpx;
  white-space: nowrap;
}
.fridge-tag { background: #E6F6EC; color: #226C47; }
.seasoning-section {
  padding: 16rpx 18rpx;
  border: 1rpx solid #DCFCE7;
  border-radius: 18rpx;
  background: #F2FBF5;
}
.seasoning-section .prep-label { color: #226C47; }
.seasoning-section .ratio-row { border-color: #DCFCE7; }
.measure { flex-shrink: 0; text-align: right; }
.tip {
  display: block;
  margin-top: 12rpx;
  color: #64748B;
  font-size: 24rpx;
  white-space: pre-line;
  word-break: break-word;
}
.cooking-page .checkin-card { padding: 20rpx; }
.cooking-page .btn-primary {
  margin: 0;
  border-radius: 18rpx;
  background: #16A34A;
  color: #FFFFFF;
  line-height: 1.4;
}
.checkin-button { width: 100%; }
.checkin-toggle {
  width: 100%;
  padding: 14rpx 8rpx 0;
  border: 0;
  background: transparent;
  color: #64748B;
  font-size: 24rpx;
  font-weight: 500;
}
.checkin-fields { margin-top: 12rpx; }
.checkin-stars { margin-bottom: 10rpx; gap: 4rpx; }
.star {
  margin: 0;
  padding: 4rpx 14rpx;
  background: transparent;
  color: #2F855A;
  font-size: 32rpx;
  line-height: 1.45;
}
.field {
  padding: 10rpx 14rpx;
  border: 1rpx solid #E5ECE8;
  border-radius: 12rpx;
  background: #F5F7F6;
  font-size: 26rpx;
}
.checkin-signatures { margin-top: 14rpx; }
.signature-dish {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 10rpx;
  padding: 8rpx 0;
}
.signature-name { font-weight: 650; }
.signature-status { color: #226C47; font-size: 24rpx; }
.reference-card {
  border: 1rpx solid #E5ECE8;
  border-radius: 18rpx;
  background: #FFFFFF;
}
.reference-toggle {
  width: 100%;
  padding: 20rpx;
  border: 0;
  background: transparent;
  color: #64748B;
  text-align: left;
}
.reference-content { padding: 0 20rpx 16rpx; }
.reference-dish {
  padding: 12rpx 0 2rpx;
  border-top: 1rpx solid #E5ECE8;
}
.reference-dish + .reference-dish { margin-top: 12rpx; }
.reference-serving-note {
  display: block;
  margin: 4rpx 0 8rpx;
  color: #387B5D;
  font-size: 24rpx;
}
.reference-step {
  display: flex;
  gap: 10rpx;
  padding: 8rpx 0;
  font-size: 26rpx;
}
.step-number,
.timer-clock { flex-shrink: 0; color: #226C47; font-weight: 700; }
.step-content { min-width: 0; }
.timer-actions { margin-top: 8rpx; }
.stock-overlay {
  position: fixed;
  z-index: 16;
  top: 0;
  right: 0;
  bottom: var(--window-bottom, 0px);
  left: 0;
  display: flex;
  align-items: flex-end;
}
.stock-backdrop {
  position: absolute;
  inset: 0;
  background: rgba(30, 41, 59, 0.38);
}
.stock-sheet {
  position: relative;
  width: 100%;
  padding: 24rpx 24rpx calc(24rpx + env(safe-area-inset-bottom));
  border-radius: 28rpx 28rpx 0 0;
  background: #FFFFFF;
  box-sizing: border-box;
}
.stock-sheet-header { display: flex; flex-direction: column; gap: 6rpx; }
.stock-savings,
.stock-message { color: #226C47; font-size: 26rpx; }
.stock-list { margin: 14rpx 0; max-height: 45vh; }
.stock-row {
  display: flex;
  align-items: center;
  gap: 8rpx;
  min-height: 112rpx;
  border-bottom: 1rpx solid #E5ECE8;
}
.stock-row .prep-label { margin-bottom: 0; }
.stock-empty { display: block; margin-top: 10rpx; }
.stock-actions { display: flex; gap: 12rpx; }
.stock-actions button {
  margin: 0;
  padding: 16rpx 12rpx;
  font-size: 26rpx;
  line-height: 1.4;
}
.stock-actions .stock-cancel {
  flex: 1;
  border: 1rpx solid #DCFCE7;
  border-radius: 18rpx;
  background: #F2FBF5;
  color: #226C47;
}
.stock-confirm { flex: 2; }
</style>
