<template>
  <view v-if="open && recipeId" class="sheet-layer">
    <view class="sheet-backdrop" @tap="emit('close')" @touchmove.stop.prevent />
    <view class="sheet">
      <view class="sheet-header row-between">
        <view class="sheet-title">
          <text class="section-title block">{{ dishComparison?.dish_name || recipeName }}</text>
          <text v-if="dishComparison" class="muted-text block">{{ dishComparison.city_name }} · {{ dishComparison.servings }} 人份</text>
        </view>
        <button class="sheet-close" aria-label="关闭单菜比价" @tap="emit('close')">×</button>
      </view>
      <scroll-view scroll-y class="compare-scroll">
        <view v-if="dishComparison" class="compare-content">
          <text class="section-title block compare-heading">今晚即时达比价</text>
          <view class="compare-summary">
            <view class="row-wrap compare-tags">
              <text class="dish-tag value-badge">{{ valueBadge(dishComparison) }}</text>
              <text v-if="compareInstant.savings > 0" class="value-savings">
                较最高预估价，预计省 ¥{{ compareInstant.savings.toFixed(2) }}
              </text>
            </view>
            <view v-if="compareInstant.lowest">
              <text class="compare-lowest block">{{ compareInstant.lowest.platform_name }} 预估结算最低</text>
              <text class="muted-text block">{{ comparePriceText(compareInstant.lowest) }}</text>
            </view>
            <text v-else-if="compareHasPurchases" class="muted-text block">
              {{ compareInstant.allDisabled ? '即时达平台已全部屏蔽，可在买菜页恢复' : '当前城市暂无可用即时达报价' }}
            </text>
            <text v-else class="muted-text block">预计无需采购</text>
          </view>

          <view v-for="{ quote, width, cheapest, priced, disabled, eta } in compareInstant.rows" :key="quote.platform_id" class="compare-row">
            <view class="row-between compare-row-head">
              <view class="row-wrap compare-tags">
                <text class="label">{{ quote.platform_name }}</text>
                <text v-if="cheapest" class="dish-tag value-badge">最省</text>
              </view>
              <view v-if="priced" class="compare-quote">
                <text class="muted-text">预估结算 </text>
                <text :class="['compare-price', { 'compare-price-best': cheapest }]">¥{{ quote.estimated_payable_total.toFixed(2) }}</text>
                <text class="muted-text block">含运费 · 包装 ¥{{ quote.estimated_checkout_cost.toFixed(2) }}</text>
              </view>
              <text v-else class="muted-text">—</text>
            </view>
            <view class="compare-track" aria-hidden="true">
              <view :class="['compare-bar', { 'compare-bar-best': cheapest }]" :style="{ width }" />
            </view>
            <view class="row-between compare-row-foot">
              <view class="row-wrap compare-tags">
                <text v-if="disabled" class="dish-tag">已屏蔽</text>
                <text v-else :class="['dish-tag', { 'value-badge': quote.is_covered_in_city }]">
                  {{ quote.is_covered_in_city ? '可配送' : '未覆盖' }}
                </text>
                <text v-if="!disabled && eta" class="dish-tag">{{ eta }}</text>
              </view>
              <button
                class="pill compare-button"
                :class="{ 'compare-button-disabled': disabled }"
                :disabled="!canPurchaseQuote(quote)"
                @tap="onPurchaseQuote(quote)"
              >{{ relayButtonText(quote) }}</button>
            </view>
            <view v-if="!disabled && quote.benefit_summary" class="row-wrap compare-benefit">
              <text class="dish-tag">🎫 {{ quote.benefit_summary }}</text>
            </view>
          </view>

          <view class="compare-pickup">
            <text class="section-title block compare-heading">次日自提（0 门槛）</text>
            <template v-if="comparePickup && (hasDishQuote(comparePickup) || isQuoteDisabled(comparePickup))">
              <view class="row-between compare-row-head">
                <text class="label">{{ comparePickup.platform_name }}</text>
                <text v-if="isQuoteDisabled(comparePickup)" class="dish-tag">已屏蔽</text>
                <view v-else class="compare-quote">
                  <text class="muted-text">预估结算 </text>
                  <text class="compare-price">¥{{ comparePickup.estimated_payable_total.toFixed(2) }}</text>
                  <text class="muted-text block">含运费 · 包装 ¥{{ comparePickup.estimated_checkout_cost.toFixed(2) }}</text>
                </view>
              </view>
              <view class="row-between compare-row-foot">
                <text v-if="pickupPriceDifference != null" class="muted-text">
                  {{ pickupPriceDifference === 0 ? '与今晚最低预估价相同' : `较今晚最低预估价${pickupPriceDifference > 0 ? '预计省' : '预计贵'} ¥${Math.abs(pickupPriceDifference).toFixed(2)}` }}
                </text>
                <button
                  class="pill compare-button"
                  :class="{ 'compare-button-disabled': isQuoteDisabled(comparePickup) }"
                  :disabled="!canPurchaseQuote(comparePickup)"
                  @tap="onPurchaseQuote(comparePickup)"
                >{{ relayButtonText(comparePickup) }}</button>
              </view>
              <view v-if="!isQuoteDisabled(comparePickup) && comparePickup.benefit_summary" class="row-wrap compare-benefit">
                <text class="dish-tag">🎫 {{ comparePickup.benefit_summary }}</text>
              </view>
            </template>
            <text v-else class="muted-text block">{{ compareHasPurchases ? (comparePickup?.coverage_note || '多多买菜暂无报价') : '预计无需采购' }}</text>
          </view>

          <view class="compare-substitutes">
            <view class="row-wrap compare-tags">
              <text class="section-title">食材平替</text>
              <text v-if="dishComparison.total_potential_substitute_savings > 0" class="dish-tag value-badge">
                预计省 ¥{{ dishComparison.total_potential_substitute_savings.toFixed(1) }}
              </text>
            </view>
            <text v-if="!dishComparison.substitute_options.length" class="muted-text block">这道菜暂无可用的省钱平替。</text>
            <text v-else-if="!isInCurrentMenu" class="muted-text block">加入当前菜单后可一键平替，也可先复制平替词。</text>
            <view v-for="option in dishComparison.substitute_options" :key="option.from_ingredient_id" class="substitute-card">
              <view class="substitute-pair">
                <view class="substitute-before">
                  <text class="muted-text block">原食材 · ¥{{ option.from_cost.toFixed(1) }}</text>
                  <text class="label">{{ option.from_name }}</text>
                </view>
                <text aria-hidden="true">→</text>
                <view class="substitute-after">
                  <text class="muted-text block">平替 · ¥{{ option.to_cost.toFixed(1) }}</text>
                  <text class="label">{{ option.to_name }}</text>
                </view>
              </view>
              <view class="row-wrap compare-tags">
                <text class="value-savings">预计省 ¥{{ option.estimated_savings.toFixed(1) }}</text>
                <text class="dish-tag">口感相似 {{ option.similarity_pct }}%</text>
                <text v-if="option.in_fridge" class="dish-tag value-badge">冰箱已有</text>
                <text v-if="option.shared_in_menu" class="dish-tag value-badge">同桌复用</text>
              </view>
              <view class="row-wrap">
                <button
                  v-if="isInCurrentMenu"
                  :class="['pill', 'substitute-apply', { 'substitute-applied': isSubstitutionApplied(option) }]"
                  :aria-pressed="isSubstitutionApplied(option)"
                  :disabled="compareActionBusy"
                  @tap="onToggleIngredientSubstitution(option)"
                >{{ isSubstitutionApplied(option) ? '✓ 已平替 · 撤销' : '一键平替' }}</button>
                <button class="pill compare-button" @tap="copySubstitute(option)">复制平替词</button>
              </view>
            </view>
            <button v-if="isInCurrentMenu && hasAppliedSubstitutions" class="pill substitute-grocery-link" :disabled="compareActionBusy" @tap="emit('go-grocery')">
              去买菜页看新账单 ›
            </button>
          </view>
        </view>
        <view v-else class="compare-content row-between" aria-live="polite">
          <text class="muted-text">{{ compareError || '正在获取单菜比价与平替…' }}</text>
          <button v-if="compareError" class="pill" @tap="loadComparison">重试</button>
        </view>

        <view class="compare-content">
          <text class="section-title block compare-heading">同类省钱菜</text>
          <view v-if="budgetSwapError" class="row-between">
            <text class="muted-text">暂时无法获取省钱菜</text>
            <button class="pill compare-button" @tap="loadBudgetSwaps">重试</button>
          </view>
          <text v-else-if="!budgetSwaps" class="muted-text block">正在查找同类省钱菜…</text>
          <text v-else-if="!budgetSwaps.swaps.length" class="muted-text block">
            {{ budgetSwaps.fallback_note || '这道菜本身已是同城高性价比之选' }}
          </text>
          <template v-else>
            <text v-if="!canSwapRecipe" class="muted-text block">原菜加入当前菜单后即可替换。</text>
            <view v-for="option in budgetSwaps.swaps.slice(0, 3)" :key="option.recipe_id" class="substitute-card budget-swap-card">
              <view class="row-wrap compare-tags">
                <text class="label">{{ option.name }}</text>
                <text v-if="option.cuisine" class="dish-tag">{{ option.cuisine }}</text>
                <text v-if="option.social_badge" class="dish-tag value-badge">{{ option.social_badge }}</text>
              </view>
              <view class="row-wrap compare-tags">
                <text class="value-savings">预计省 ¥{{ option.estimated_savings.toFixed(1) }} (-{{ Math.abs(option.savings_percent).toFixed(0) }}%)</text>
                <text v-if="option.minutes_delta < 0" class="dish-tag">快 {{ Math.abs(option.minutes_delta) }} 分钟</text>
              </view>
              <text class="muted-text">{{ option.swap_reason }}</text>
              <view class="row-between budget-swap-footer">
                <text class="muted-text">{{ option.cheapest_platform_name }} 预估结算 ¥{{ option.estimated_cost.toFixed(1) }}</text>
                <button
                  class="pill budget-swap-button"
                  :disabled="!canSwapRecipe || compareActionBusy || !!swappingRecipeId"
                  :loading="swappingRecipeId === option.recipe_id"
                  @tap="chooseBudgetSwap(option)"
                >{{ swappingRecipeId === option.recipe_id ? '替换中…' : '一键换成这道' }}</button>
              </view>
            </view>
          </template>
        </view>
      </scroll-view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useMealStore } from '@/stores/mealStore'
import type { BudgetSwapOption, BudgetSwapResponse, DishCompareResponse, DishPlatformCompareItem, PlannedDish, SubstituteSavingsOption } from '@/types/api'
import { relayToGroceryPlatform, vibrateLight } from '@/utils/platform'
import { apiRequest } from '@/utils/request'

const props = withDefaults(defineProps<{
  open: boolean
  recipeId: string | null
  recipeName: string
  menuRecipeIds: string[]
  canSwapRecipe: boolean
  swappingRecipeId: string | null
  busy?: boolean
  runAction?: (action: () => Promise<void>) => Promise<void>
}>(), {
  runAction: (action: () => Promise<void>) => action(),
})
const emit = defineEmits<{
  close: []
  'go-grocery': []
  'swap-recipe': [swap: { fromRecipeId: string; toRecipeId: string; toName: string; estimatedSavings: number }]
  substituted: [option: SubstituteSavingsOption, applied: boolean]
}>()
const store = useMealStore()

const dishComparison = shallowRef<DishCompareResponse | null>(null)
const compareError = ref('')
let compareVersion = 0
const budgetSwaps = shallowRef<BudgetSwapResponse | null>(null)
const budgetSwapError = ref(false)
let budgetSwapVersion = 0
const budgetSwapPath = computed(() => {
  if (!props.open || !props.recipeId) return null
  const params = Object.entries({
    servings: store.servings,
    city: store.cityName,
    district: store.districtName,
    poi_name: store.poiName,
    lat: store.locationCtx?.lat,
    lng: store.locationCtx?.lng,
    menu_id: store.activeMenuId,
    exclude_recipe_ids: props.menuRecipeIds.join(','),
    limit: 3,
  }).filter(([, value]) => value != null && value !== '')
    .map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`)
  return `/api/v1/recipes/${encodeURIComponent(props.recipeId)}/budget-swaps?${params.join('&')}`
})
const substituting = ref(false)
const compareActionBusy = computed(() => props.busy || substituting.value || store.loading || store.aiLoading || store.locating)
const isInCurrentMenu = computed(() => props.recipeId !== null && props.menuRecipeIds.includes(props.recipeId))
const hasAppliedSubstitutions = computed(() => Object.keys(store.ingredientSubstitutions).length > 0)
const compareQuotes = computed(() => dishComparison.value?.platform_quotes ?? [])
const compareHasPurchases = computed(() => compareQuotes.value.some((quote) => Boolean(quote.clipboard_text)))
const compareInstant = computed(() => {
  const instantQuotes = compareQuotes.value.filter((quote) => !isPickupQuote(quote))
  const available = instantQuotes.filter(hasDishQuote).sort((a, b) => a.estimated_payable_total - b.estimated_payable_total)
  const unpriced = instantQuotes.filter((quote) => !isQuoteDisabled(quote) && !hasDishQuote(quote))
  const disabledQuotes = instantQuotes.filter(isQuoteDisabled)
  const lowest = available[0]
  const highest = available[available.length - 1]?.estimated_payable_total ?? 0
  return {
    lowest,
    allDisabled: disabledQuotes.length > 0 && disabledQuotes.length === instantQuotes.length,
    savings: highest - (lowest?.estimated_payable_total ?? 0),
    rows: [...available, ...unpriced, ...disabledQuotes].map((quote) => {
      const priced = hasDishQuote(quote)
      return {
        quote,
        priced,
        disabled: isQuoteDisabled(quote),
        cheapest: priced && quote.estimated_payable_total === lowest?.estimated_payable_total,
        width: priced && highest > 0 ? `${quote.estimated_payable_total / highest * 100}%` : '0%',
        eta: quote.delivery_eta_label || (quote.estimated_delivery_minutes > 0 ? `约${quote.estimated_delivery_minutes}分钟达` : ''),
      }
    }),
  }
})
const comparePickup = computed(() => compareQuotes.value.find((quote) => quote.platform_id === 'duoduo'))
const pickupPriceDifference = computed(() => {
  const pickup = comparePickup.value
  const instant = compareInstant.value.lowest
  if (!pickup || !hasDishQuote(pickup) || !instant) return null
  return Math.round((instant.estimated_payable_total - pickup.estimated_payable_total) * 100) / 100
})

function isPickupQuote(quote: DishPlatformCompareItem): boolean {
  return quote.fulfillment_mode === 'next_day_pickup' || quote.platform_id === 'duoduo'
}

function isQuoteDisabled(quote: DishPlatformCompareItem): boolean {
  return quote.is_disabled === true || store.disabledPlatforms.includes(quote.platform_id)
}

function hasDishQuote(quote: DishPlatformCompareItem): boolean {
  return !isQuoteDisabled(quote) && quote.is_covered_in_city && quote.estimated_checkout_cost > 0
}

function canPurchaseQuote(quote: DishPlatformCompareItem): boolean {
  return hasDishQuote(quote) && Boolean(quote.clipboard_text)
}

function onPurchaseQuote(quote: DishPlatformCompareItem): void {
  if (!canPurchaseQuote(quote)) return
  relayToGroceryPlatform(quote, quote.clipboard_text, 'keyword')
}

function relayButtonText(quote: DishPlatformCompareItem): string {
  if (isQuoteDisabled(quote)) return '采购不可用'
  let canJump = false
  // #ifdef MP-WEIXIN
  canJump = quote.jump_mode === 'wx_miniprogram' && Boolean(quote.wx_app_id)
  // #endif
  if (!canJump) return '复制搜购词'
  return quote.platform_id === 'duoduo' ? '去多多买菜 ›' : '去买这道菜 ›'
}

function comparePriceText(quote: DishPlatformCompareItem): string {
  return `包装 ¥${quote.estimated_checkout_cost.toFixed(2)} · 预估结算 ¥${quote.estimated_payable_total.toFixed(2)}（含运费）`
}

function valueBadge(dish: Pick<PlannedDish, 'value_label' | 'value_score'>): string {
  const label = dish.value_label || '性价比'
  return dish.value_score == null ? label : `${label} · ${dish.value_score.toFixed(1)} 分`
}

async function loadComparison(): Promise<void> {
  const { open, recipeId } = props
  if (!open || !recipeId) return
  const version = ++compareVersion
  dishComparison.value = null
  compareError.value = ''
  try {
    const result = await store.compareDish(recipeId)
    if (version === compareVersion) dishComparison.value = result
  } catch (error) {
    if (version === compareVersion) compareError.value = error instanceof Error ? error.message : '单菜比价加载失败'
  }
}

watch(() => props.open ? props.recipeId : null, (recipeId) => {
  if (recipeId) {
    void loadComparison()
  } else {
    ++compareVersion
    dishComparison.value = null
    compareError.value = ''
  }
}, { immediate: true })

async function loadBudgetSwaps(): Promise<void> {
  const path = budgetSwapPath.value
  const version = ++budgetSwapVersion
  budgetSwaps.value = null
  budgetSwapError.value = false
  if (!path) return
  try {
    const response = await apiRequest<BudgetSwapResponse>(path, 'GET', undefined, { skipDedup: true })
    if (version === budgetSwapVersion && path === budgetSwapPath.value) budgetSwaps.value = response
  } catch {
    if (version === budgetSwapVersion && path === budgetSwapPath.value) budgetSwapError.value = true
  }
}

watch(budgetSwapPath, loadBudgetSwaps, { immediate: true })

onScopeDispose(() => {
  ++compareVersion
  ++budgetSwapVersion
})

function chooseBudgetSwap(option: BudgetSwapOption): void {
  if (!props.open || !props.recipeId || !props.canSwapRecipe || props.swappingRecipeId || compareActionBusy.value) return
  emit('swap-recipe', {
    fromRecipeId: props.recipeId,
    toRecipeId: option.recipe_id,
    toName: option.name,
    estimatedSavings: option.estimated_savings,
  })
}

function copySubstitute(option: SubstituteSavingsOption): void {
  uni.setClipboardData({
    data: option.search_keyword || option.to_name,
    showToast: false,
    success: () => {
      vibrateLight()
      uni.showToast({ title: '平替词已复制', icon: 'none' })
    },
    fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
  })
}

function isSubstitutionApplied(option: SubstituteSavingsOption): boolean {
  return store.ingredientSubstitutions[option.from_ingredient_id] === option.to_name
}

function onToggleIngredientSubstitution(option: SubstituteSavingsOption): void {
  if (!props.open || !isInCurrentMenu.value || compareActionBusy.value) return
  const recipeId = props.recipeId
  const menuId = store.activeMenuId
  void props.runAction(async () => {
    if (!props.open || props.recipeId !== recipeId || store.activeMenuId !== menuId || !isInCurrentMenu.value) return
    const undo = isSubstitutionApplied(option)
    substituting.value = true
    vibrateLight()
    try {
      if (!await store.toggleIngredientSubstitution(option.from_ingredient_id, option.to_name)) {
        uni.showToast({ title: '平替账单刷新失败，请重试', icon: 'none' })
        return
      }
      uni.showToast({
        title: undo ? '已恢复原食材，买菜页 6 平台账单已重算' : `已平替为「${option.to_name}」，买菜页 6 平台账单已重算`,
        icon: 'none',
      })
      emit('substituted', option, !undo)
    } finally {
      substituting.value = false
    }
  })
}
</script>

<style scoped>
.sheet-close,
.pill {
  margin: 0;
  line-height: 1.4;
}
.sheet-close::after,
.pill::after {
  border: 0;
}
.pill {
  box-sizing: border-box;
  font-size: 24rpx;
  font-weight: 600;
  border-radius: 999rpx;
  padding: 12rpx 18rpx;
  white-space: nowrap;
  background: #f5f7f6;
  color: #1e293b;
}
.row-between {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.row-wrap {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12rpx;
}

.section-title {
  font-size: 31rpx;
  font-weight: 700;
  color: #1e293b;
}

.muted-text {
  font-size: 24rpx;
  color: #64748b;
}
.block {
  display: block;
}
.label {
  color: #1e293b;
  font-size: 27rpx;
  font-weight: 600;
}
.sheet-layer,
.sheet-backdrop {
  position: fixed;
  z-index: 10;
  top: 0;
  right: 0;
  bottom: var(--window-bottom, 0px);
  left: 0;
}
.sheet-backdrop {
  background: rgba(30, 41, 59, 0.38);
}
.sheet {
  position: absolute;
  z-index: 11;
  right: 0;
  bottom: 0;
  left: 0;
  border-radius: 32rpx 32rpx 0 0;
  overflow: hidden;
  background: #f5f7f6;
  padding-bottom: 16rpx;
  padding-bottom: calc(16rpx + env(safe-area-inset-bottom));
}
.sheet-header {
  gap: 14rpx;
  padding: 14rpx 24rpx;
  border-bottom: 1rpx solid #e6ece8;
  background: #ffffff;
}
.sheet-title {
  min-width: 0;
  overflow-wrap: anywhere;
}
.sheet-close {
  flex-shrink: 0;
  width: 62rpx;
  height: 62rpx;
  border-radius: 50%;
  padding: 0;
  background: #f5f7f6;
  color: #64748b;
  font-size: 38rpx;
  line-height: 62rpx;
}
.dish-tag {
  padding: 4rpx 12rpx;
  border-radius: 999rpx;
  background: #f5f7f6;
  color: #64748b;
  font-size: 22rpx;
}
.dish-tag.value-badge {
  background: #edf7f0;
  color: #2f855a;
  font-weight: 700;
}
.value-savings {
  border-radius: 999rpx;
  padding: 4rpx 12rpx;
  background: #edf7f0;
  color: #2f855a;
  font-size: 23rpx;
  font-weight: 700;
}
.compare-scroll {
  height: 66vh;
}
.compare-content {
  padding: 18rpx 24rpx;
}
.compare-heading {
  margin-bottom: 14rpx;
}
.compare-summary {
  margin-bottom: 14rpx;
  padding: 16rpx 18rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 18rpx;
  background: #ffffff;
}
.compare-tags {
  gap: 6rpx 10rpx;
}
.compare-benefit {
  margin-top: 8rpx;
}
.compare-benefit .dish-tag {
  background: #edf7f0;
  color: #2f855a;
}
.compare-lowest {
  margin-top: 8rpx;
  color: #2f855a;
  font-size: 29rpx;
  font-weight: 700;
}
.compare-row {
  margin-top: 10rpx;
  padding: 14rpx 16rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 18rpx;
  background: #ffffff;
}
.compare-row-head,
.compare-row-foot {
  gap: 10rpx;
}
.compare-quote {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.compare-price {
  color: #1e293b;
  font-size: 30rpx;
  font-weight: 700;
}
.compare-price-best {
  color: #2f855a;
}
.compare-track {
  height: 8rpx;
  margin: 10rpx 0 12rpx;
  overflow: hidden;
  border-radius: 999rpx;
  background: #e6ece8;
}
.compare-bar {
  height: 100%;
  border-radius: inherit;
  background: rgba(47, 133, 90, 0.4);
}
.compare-bar-best {
  background: #16a34a;
}
.compare-button {
  flex-shrink: 0;
  background: #edf7f0;
  color: #2f855a;
}
.compare-button-disabled {
  background: #f5f7f6;
  color: #64748b;
}
.compare-row-foot .compare-button {
  margin-left: auto;
}
.compare-pickup {
  margin-top: 18rpx;
  padding: 16rpx 18rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 18rpx;
  background: #ffffff;
}
.compare-pickup .compare-row-foot {
  margin-top: 8rpx;
}
.compare-substitutes {
  margin-top: 24rpx;
}
.compare-substitutes > .muted-text {
  margin-top: 8rpx;
}
.substitute-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 12rpx;
  margin-top: 12rpx;
  padding: 16rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 18rpx;
  background: #ffffff;
}
.substitute-pair {
  display: flex;
  align-items: center;
  gap: 10rpx;
  width: 100%;
  color: #64748b;
}
.substitute-before,
.substitute-after {
  flex: 1;
  min-width: 0;
  padding: 12rpx;
  border-radius: 12rpx;
  background: #f5f7f6;
  overflow-wrap: anywhere;
}
.substitute-after {
  background: #edf7f0;
}
.substitute-after .label {
  color: #2f855a;
}
.substitute-card .substitute-apply,
.budget-swap-button {
  background: #2f855a;
  color: #ffffff;
}
.substitute-card .substitute-applied,
.compare-substitutes .substitute-grocery-link {
  background: #edf7f0;
  color: #2f855a;
}
.compare-substitutes .substitute-grocery-link {
  margin-top: 14rpx;
}
.budget-swap-footer {
  align-self: stretch;
  gap: 12rpx;
}
.budget-swap-button {
  flex-shrink: 0;
  margin-left: auto;
}
</style>
