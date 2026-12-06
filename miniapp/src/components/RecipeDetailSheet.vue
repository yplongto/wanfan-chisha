<template>
  <view v-if="open" class="detail-layer">
    <view class="detail-backdrop" @tap="emit('close')" @touchmove.stop.prevent />
    <view class="detail-sheet" role="dialog" aria-label="菜谱详情">
      <view class="detail-header row-between">
        <text class="dish-title">{{ detail?.name || recipeName }}</text>
        <button class="detail-close" aria-label="关闭菜谱详情" @tap="emit('close')">×</button>
      </view>

      <view class="favorite-actions">
        <text v-if="favoriteUnavailable" class="muted" aria-live="polite">{{ sharedPrivateFavoriteMessage }}</text>
        <template v-else>
          <button
            class="favorite-pill"
            :class="{ selected: !!favorite }"
            :aria-pressed="!!favorite"
            :disabled="favoriteLoading || favoriteSaving || privateLookupPending || !detail"
            @tap="favoriteError ? loadFavorite() : updateFavorite('favorite')"
          >{{ favoriteError ? '重试收藏同步' : favorite ? '⭐ 已收藏' : '☆ 收藏' }}</button>
          <button
            v-if="favorite"
            class="favorite-pill"
            :class="{ selected: favorite.is_signature }"
            :aria-pressed="favorite.is_signature"
            :disabled="favoriteSaving || privateLookupPending || !detail"
            @tap="updateFavorite('signature')"
          >🏅 拿手菜</button>
        </template>
        <button class="favorite-pill copy-ratios" :disabled="!detail" @tap="copyRatios">📋 复制配比</button>
      </view>

      <view class="portion-bar row-between">
        <text class="section-title">用餐人数</text>
        <view class="portion-control">
          <button class="portion-button" aria-label="减少一人份" :disabled="servings <= minServings" @tap="changeServings(-1)">−</button>
          <text class="portion-count" aria-live="polite">{{ servings }}人份</text>
          <button class="portion-button" aria-label="增加一人份" :disabled="servings >= maxServings" @tap="changeServings(1)">+</button>
        </view>
      </view>

      <scroll-view scroll-y class="detail-scroll">
        <view class="detail-content">
          <template v-if="detail">
            <view class="dish-meta">
              <text v-if="detail.cuisine">{{ detail.cuisine }} · </text>
              <text>{{ detail.total_minutes }}分钟 · 预估 ¥{{ detail.estimated_dish_cost.toFixed(2) }}</text>
              <text v-if="detail.cheapest_platform_name"> · 最省 {{ detail.cheapest_platform_name }}</text>
              <text v-if="detail.seasonal_tag" class="seasonal"> · {{ detail.seasonal_tag }}</text>
            </view>

            <view class="detail-section">
              <text class="section-title block">🥬 主料配比</text>
              <view v-for="item in mainIngredients" :key="item.ingredient_id" class="row-between detail-line">
                <view class="line-copy">
                  <view class="ingredient-name">
                    <text class="line-title">{{ item.name }}</text>
                    <text v-if="item.in_fridge || fridgeMatched.has(item.name)" class="tag green-tag">冰箱已有</text>
                    <text v-if="item.is_optional" class="tag">可选</text>
                  </view>
                  <text v-if="item.substitutes.length" class="muted block substitute">平替建议 · {{ item.substitutes.join('、') }}</text>
                </view>
                <text class="amount">{{ item.amountText }}</text>
              </view>
              <text v-if="!mainIngredients.length" class="muted">菜谱未列出主料</text>
            </view>

            <view class="detail-section seasoning-section">
              <text class="section-title block">🧂 调料配比</text>
              <view v-for="item in seasonings" :key="item.ingredient_id" class="row-between detail-line">
                <view class="ingredient-name line-copy">
                  <text class="line-title">{{ item.name }}</text>
                  <text v-if="item.is_optional" class="tag">可选</text>
                </view>
                <view class="measure">
                  <text class="amount">{{ item.amountText }}</text>
                  <text v-if="item.spoon" class="muted"> · {{ item.spoon }}</text>
                </view>
              </view>
              <text v-if="!seasonings.length" class="muted">菜谱未列出额外调料</text>
            </view>

            <text v-if="detail.tips" class="note-box block">💡 {{ detail.tips }}</text>
            <text v-if="detail.wok_warning" class="note-box block">🍳 {{ detail.wok_warning }}</text>

            <text v-if="servings !== detail.base_servings" class="note-box steps-scale-note block">当前已按 {{ servings }} 人份缩放，用量以上方配比为准</text>
            <view class="fold-section">
              <button class="fold-toggle row-between" :aria-expanded="showSteps" @tap="showSteps = !showSteps">
                <text>📖 参考做法步骤（{{ detail.steps.length }}步）</text>
                <text aria-hidden="true">{{ showSteps ? '▴' : '▾' }}</text>
              </button>
              <view v-if="showSteps" class="fold-content">
                <text v-if="!detail.steps.length" class="muted block">暂无参考做法</text>
                <view v-for="step in detail.steps" :key="step.step_no" class="step">
                  <text class="step-number">{{ step.step_no }}.</text>
                  <text>{{ step.instruction }}</text>
                </view>
              </view>
            </view>

            <view v-if="detail.platform_ratings.length" class="fold-section">
              <button class="fold-toggle row-between" :aria-expanded="showRatings" @tap="showRatings = !showRatings">
                <text>⭐ 社区推荐度参考</text>
                <text aria-hidden="true">{{ showRatings ? '▴' : '▾' }}</text>
              </button>
              <view v-if="showRatings" class="fold-content">
                <view v-for="rating in detail.platform_ratings" :key="rating.platform" class="rating-card">
                  <view class="row-between">
                    <view class="ingredient-name line-copy">
                      <text class="line-title">{{ rating.platform }}</text>
                      <text v-if="rating.badge" class="tag">{{ rating.badge }}</text>
                    </view>
                    <text class="rating-score">{{ rating.score }} 分</text>
                  </view>
                  <text v-if="rating.reason" class="muted block">{{ rating.reason }}</text>
                </view>
              </view>
            </view>
          </template>
          <view v-else class="row-between detail-state" aria-live="polite">
            <text class="muted">{{ error || '正在加载菜谱详情…' }}</text>
            <button v-if="error" class="retry-button" @tap="loadDetail">重试</button>
          </view>
        </view>
      </scroll-view>

      <view class="detail-actions">
        <button
          class="add-button"
          :loading="addBusy && !inMenu"
          :disabled="inMenu || !canAdd || addBusy"
          @tap="emit('add-recipe', recipeId)"
        >{{ inMenu ? `已在${targetLabel || '菜单'}` : `+ 加入${targetLabel || '今晚菜单'}` }}</button>
        <button
          class="compare-button"
          :disabled="compareDisabled"
          @tap="emit('open-compare', recipeId, detail?.name || recipeName, servings)"
        >📊 单菜比价</button>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { isFavoriteNotFound, sharedPrivateFavoriteMessage, useMealStore } from '@/stores/mealStore'
import type { FavoriteRecipeItem, RecipeDetailResponse, ScaledIngredient } from '@/types/api'
import { vibrateLight } from '@/utils/platform'
import { apiRequest } from '@/utils/request'

defineOptions({ options: { virtualHost: true } })

const props = withDefaults(defineProps<{
  open: boolean
  recipeId: string
  recipeName: string
  initialServings: number
  city: string
  menuId: string | null
  canAdd: boolean
  inMenu: boolean
  targetLabel?: string
  addBusy: boolean
  compareDisabled: boolean
}>(), { targetLabel: '' })
const emit = defineEmits<{
  close: []
  'add-recipe': [recipeId: string]
  'open-compare': [recipeId: string, name: string, servings: number]
  'favorite-changed': [recipeId: string, item: FavoriteRecipeItem | null]
}>()
const store = useMealStore()

const minServings = 1
const maxServings = 8
const servings = ref(props.initialServings)
const detail = shallowRef<RecipeDetailResponse | null>(null)
const error = ref('')
const showSteps = ref(false)
const showRatings = ref(false)
let requestVersion = 0
const favorite = shallowRef<FavoriteRecipeItem | null>(null)
const favoriteLoading = ref(false)
const favoriteSaving = ref(false)
const favoriteError = ref(false)
let favoriteVersion = 0
const favoriteContext = computed(() => props.open && props.recipeId ? JSON.stringify([props.recipeId, props.city, props.menuId]) : '')
const privateDetailContext = ref('')
const privateLookupPending = ref(false)
const favoriteNotFound = ref(false)
const privateContext = computed(() => {
  const context = favoriteContext.value
  return context && (privateDetailContext.value === context || store.activeMenu?.dishes.some(({ recipe_id, dish }) => (
    recipe_id === props.recipeId && dish.source_type === 'private'
  ))) ? context : ''
})
const favoriteUnavailable = computed(() => favoriteNotFound.value
  || (!!privateContext.value && store.isSharedPrivateRecipe(props.recipeId)))

watch(favoriteContext, () => { favoriteNotFound.value = false }, { flush: 'sync' })
watch(privateContext, async (context, _, onCleanup) => {
  privateLookupPending.value = !!context
  if (!context) return
  let current = true
  onCleanup(() => { current = false })
  await store.loadPrivateRecipes()
  if (current) privateLookupPending.value = false
}, { immediate: true })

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

const mainIngredients = computed(() => (detail.value?.scaled_ingredients ?? [])
  .filter((item) => !isSeasoning(item))
  .map((item) => ({ ...item, amountText: amountLabel(item) })))
const seasonings = computed(() => (detail.value?.scaled_ingredients ?? [])
  .filter(isSeasoning)
  .map((item) => ({ ...item, amountText: amountLabel(item), spoon: seasoningMeasure(item) })))

function copyRatios(): void {
  const recipe = detail.value
  if (!recipe) return
  const lines = [
    recipe.name + ' · ' + recipe.servings + '人份',
    mainIngredients.value.length > 0 && '',
    mainIngredients.value.length > 0 && '🥬 主料',
    ...mainIngredients.value.map((item) => item.name + ' ' + item.amountText + (item.is_optional ? '（可选）' : '')),
    seasonings.value.length > 0 && '',
    seasonings.value.length > 0 && '🧂 调料',
    ...seasonings.value.map((item) => (
      item.name + ' ' + item.amountText + (item.spoon ? ' · ' + item.spoon : '') + (item.is_optional ? '（可选）' : '')
    )),
  ]
  uni.setClipboardData({
    data: lines.filter((line) => typeof line === 'string').join('\n'),
    fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
  })
}

const fridgeMatched = computed(() => new Set(detail.value?.fridge_matched_names))

watch(() => props.open ? props.recipeId : null, () => {
  servings.value = Math.min(maxServings, Math.max(minServings, props.initialServings))
  showSteps.value = false
  showRatings.value = false
}, { immediate: true })

const detailPath = computed(() => {
  if (!props.open || !props.recipeId) return null
  const params = [`servings=${servings.value}`]
  if (props.city) params.push(`city=${encodeURIComponent(props.city)}`)
  if (props.menuId) params.push(`menu_id=${encodeURIComponent(props.menuId)}`)
  return `/api/v1/recipes/${encodeURIComponent(props.recipeId)}?${params.join('&')}`
})

function changeServings(delta: number): void {
  servings.value = Math.min(maxServings, Math.max(minServings, servings.value + delta))
}

async function loadDetail(): Promise<void> {
  const version = ++requestVersion
  const path = detailPath.value
  detail.value = null
  error.value = ''
  if (!path) return

  try {
    const response = await apiRequest<RecipeDetailResponse>(path, 'GET', undefined, { skipDedup: true })
    if (version === requestVersion && path === detailPath.value) {
      privateDetailContext.value = response.source_type === 'private' ? favoriteContext.value : ''
      detail.value = response
    }
  } catch (failure) {
    if (version === requestVersion && path === detailPath.value) {
      error.value = failure instanceof Error ? failure.message : '菜谱详情加载失败'
    }
  }
}

watch(detailPath, loadDetail, { immediate: true })

async function loadFavorite(): Promise<void> {
  const version = ++favoriteVersion
  const { recipeId, city } = props
  const context = favoriteContext.value
  const isCurrent = () => version === favoriteVersion && context === favoriteContext.value
  favorite.value = null
  favoriteError.value = false
  favoriteLoading.value = Boolean(context)
  if (!favoriteLoading.value || favoriteSaving.value) return

  try {
    const items = await apiRequest<FavoriteRecipeItem[]>(
      `/api/v1/favorites?city=${encodeURIComponent(city)}`, 'GET', undefined, { skipDedup: true },
    )
    if (isCurrent()) favorite.value = items.find((item) => item.recipe_id === recipeId) ?? null
  } catch {
    if (isCurrent()) favoriteError.value = true
  } finally {
    if (isCurrent()) favoriteLoading.value = false
  }
}

async function updateFavorite(action: 'favorite' | 'signature'): Promise<void> {
  if (favoriteLoading.value || favoriteSaving.value || favoriteError.value || favoriteUnavailable.value
    || privateLookupPending.value || !detail.value || !props.open || !props.recipeId) return
  const { recipeId } = props
  const previous = favorite.value
  if (action === 'signature' && !previous) return
  const removing = action === 'favorite' && previous !== null
  const version = favoriteVersion
  const context = favoriteContext.value
  const isCurrent = () => version === favoriteVersion && context === favoriteContext.value
  const path = `/api/v1/favorites/${encodeURIComponent(recipeId)}`
  let refresh = false
  favoriteSaving.value = true
  try {
    let updated: FavoriteRecipeItem | null = null
    if (removing) {
      try {
        const result = await apiRequest<{ ok: boolean }>(path, 'DELETE')
        if (!result.ok) throw new Error('取消收藏失败')
      } catch (failure) {
        if (!isFavoriteNotFound(failure)) throw failure
      }
    } else {
      updated = await apiRequest<FavoriteRecipeItem>(path, 'POST', previous
        ? { is_signature: !previous.is_signature, note: previous.note }
        : {})
    }
    emit('favorite-changed', recipeId, updated)
    if (!isCurrent()) return
    favorite.value = updated
    if (removing) favoriteNotFound.value = false
    vibrateLight()
    uni.showToast({
      title: action === 'signature' ? (updated?.is_signature ? '已设为拿手菜' : '已取消拿手菜标记')
        : (updated ? '已收藏' : '已取消收藏'),
      icon: 'none',
    })
  } catch (failure) {
    if (isCurrent()) {
      if (!removing && isFavoriteNotFound(failure)) {
        favoriteNotFound.value = true
        favorite.value = null
        uni.showToast({ title: sharedPrivateFavoriteMessage, icon: 'none' })
      } else {
        refresh = true
        uni.showToast({ title: '收藏操作失败，请重试', icon: 'none' })
      }
    }
  } finally {
    favoriteSaving.value = false
    if (refresh || (version !== favoriteVersion && favoriteLoading.value)) void loadFavorite()
  }
}

watch(favoriteContext, loadFavorite, { immediate: true })
onScopeDispose(() => {
  ++requestVersion
  ++favoriteVersion
  favoriteLoading.value = false
})
</script>


<style scoped>
.detail-layer {
  position: fixed;
  z-index: 12;
  top: 0;
  right: 0;
  bottom: var(--window-bottom, 0px);
  left: 0;
}
.detail-backdrop {
  position: absolute;
  inset: 0;
  background: rgba(30, 41, 59, 0.38);
}
.detail-sheet {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  display: flex;
  flex-direction: column;
  max-height: 100%;
  overflow: hidden;
  border-radius: 28rpx 28rpx 0 0;
  background: #FFFFFF;
  color: #1E293B;
}
.row-between {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12rpx;
}
.block { display: block; }
.detail-header,
.portion-bar,
.detail-actions {
  flex-shrink: 0;
  padding: 14rpx 24rpx;
}
.dish-title {
  min-width: 0;
  font-size: 36rpx;
  font-weight: 700;
  word-break: break-word;
}
.favorite-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  flex-shrink: 0;
  gap: 8rpx;
  padding: 0 24rpx;
}
.detail-sheet button { margin: 0; }
.detail-sheet button::after { border: 0; }
.favorite-pill,
.retry-button {
  padding: 8rpx 16rpx;
  border: 1rpx solid #E5ECE8;
  border-radius: 14rpx;
  background: #F5F7F6;
  color: #475569;
  font-size: 24rpx;
  font-weight: 600;
  line-height: 1.45;
}
.favorite-pill.selected,
.copy-ratios {
  border-color: #DCFCE7;
  background: #F2FBF5;
  color: #226C47;
}
.favorite-actions .copy-ratios { margin-left: auto; }
.detail-close,
.portion-button {
  flex-shrink: 0;
  width: 58rpx;
  height: 58rpx;
  padding: 0;
  border-radius: 12rpx;
  background: #F5F7F6;
  color: #2F855A;
  font-size: 34rpx;
  font-weight: 600;
  line-height: 58rpx;
}
.detail-close { border-radius: 50%; color: #64748B; }
.portion-control,
.ingredient-name {
  display: flex;
  align-items: center;
  gap: 8rpx;
}
.portion-count {
  min-width: 92rpx;
  text-align: center;
  font-size: 26rpx;
  font-weight: 600;
}
.section-title { color: #1E293B; font-size: 28rpx; font-weight: 700; }
.detail-scroll { height: 59vh; min-height: 0; }
.detail-content { padding: 0 24rpx 22rpx; }
.dish-meta {
  overflow: hidden;
  padding: 10rpx 14rpx;
  border-radius: 12rpx;
  background: #F5F7F6;
  color: #64748B;
  font-size: 24rpx;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.seasonal { color: #226C47; }
.detail-section { margin-top: 18rpx; font-size: 27rpx; }
.detail-line { padding: 9rpx 0; border-bottom: 1rpx solid #E5ECE8; }
.detail-line:last-child { border-bottom: 0; }
.ingredient-name { flex-wrap: wrap; }
.line-copy { min-width: 0; word-break: break-word; }
.line-title { font-weight: 600; }
.amount { flex-shrink: 0; font-weight: 700; }
.tag {
  padding: 2rpx 9rpx;
  border-radius: 8rpx;
  background: #F1F5F3;
  color: #64748B;
  font-size: 21rpx;
  white-space: nowrap;
}
.green-tag { background: #E6F6EC; color: #226C47; }
.muted { color: #64748B; font-size: 24rpx; }
.substitute { margin-top: 4rpx; }
.seasoning-section {
  padding: 14rpx 16rpx;
  border: 1rpx solid #DCFCE7;
  border-radius: 18rpx;
  background: #F2FBF5;
}
.seasoning-section .section-title { color: #226C47; }
.seasoning-section .detail-line { border-color: #DCFCE7; }
.measure { flex-shrink: 0; text-align: right; }
.note-box {
  margin-top: 12rpx;
  color: #64748B;
  font-size: 24rpx;
  white-space: pre-line;
  word-break: break-word;
}
.steps-scale-note {
  padding: 8rpx 12rpx;
  border-radius: 8rpx;
  background: #EDF7F0;
  color: #1E293B;
}
.fold-section { margin-top: 12rpx; border-top: 1rpx solid #E5ECE8; }
.fold-toggle {
  width: 100%;
  padding: 13rpx 0 3rpx;
  background: transparent;
  color: #64748B;
  text-align: left;
  font-size: 25rpx;
  font-weight: 600;
  line-height: 1.45;
}
.fold-content { padding-top: 8rpx; }
.step {
  display: flex;
  gap: 10rpx;
  padding: 6rpx 0;
  font-size: 26rpx;
}
.step-number,
.rating-score { flex-shrink: 0; color: #226C47; font-weight: 700; }
.rating-card {
  padding: 10rpx 12rpx;
  border-radius: 12rpx;
  background: #F5F7F6;
  font-size: 25rpx;
}
.rating-card + .rating-card { margin-top: 8rpx; }
.detail-state { padding-top: 12rpx; }
.detail-actions {
  display: flex;
  gap: 12rpx;
  padding-bottom: calc(14rpx + env(safe-area-inset-bottom));
  border-top: 1rpx solid #E5ECE8;
}
.detail-actions button {
  flex: 1;
  min-width: 0;
  padding: 16rpx 6rpx;
  border: 1rpx solid transparent;
  border-radius: 16rpx;
  font-size: 26rpx;
  font-weight: 650;
  line-height: 1.4;
}
.detail-actions .add-button { background: #16A34A; color: #FFFFFF; }
.detail-actions .compare-button {
  border-color: #BBE8CA;
  background: #FFFFFF;
  color: #226C47;
}
.detail-sheet button[disabled] { opacity: 0.58; }
</style>
