<template>
  <view v-if="open" class="budget-layer">
    <view class="budget-backdrop" @tap="requestClose" @touchmove.stop.prevent />
    <view class="budget-sheet">
      <view class="budget-header">
        <view class="budget-heading">
          <text class="budget-title">整桌省钱</text>
          <text class="budget-note budget-context">{{ groceryRequest.city || '当前城市' }} · {{ groceryRequest.servings || 2 }} 人份</text>
        </view>
        <button class="budget-close" aria-label="关闭" :disabled="applying" @tap="requestClose">×</button>
      </view>
      <view class="budget-options">
        <button
          v-for="limit in [1, 2]"
          :key="limit"
          class="budget-option"
          :class="{ 'budget-option-selected': maxSwaps === limit }"
          :aria-pressed="maxSwaps === limit"
          :disabled="applying"
          @tap="maxSwaps = limit"
        >最多换 {{ limit }} 道</button>
      </view>

      <scroll-view scroll-y class="budget-scroll">
        <view v-if="loading" class="budget-status" aria-live="polite">正在计算整桌预估结算…</view>
        <view v-else-if="error" class="budget-status" aria-live="polite">
          <text>{{ error }}</text>
          <button v-if="canOptimize" class="budget-option budget-retry" :disabled="applying" @tap="loadOptimization()">重试</button>
        </view>
        <view v-else-if="result" class="budget-content">
          <view class="budget-board">
            <view v-if="result.estimated_savings > 0" class="budget-savings">
              <text>换这几道菜预计省</text>
              <text class="budget-savings-amount">¥{{ result.estimated_savings.toFixed(2) }}</text>
              <text class="budget-note">(-{{ result.savings_percent }}%)</text>
            </view>
            <view class="budget-prices">
              <view class="budget-price">
                <text class="budget-price-label">原整桌预估结算</text>
                <text class="budget-amount">¥{{ result.current_payable_total.toFixed(2) }}</text>
              </view>
              <text class="budget-arrow" aria-hidden="true">→</text>
              <view class="budget-price budget-price-after">
                <text class="budget-price-label">优化后预估结算</text>
                <text class="budget-amount">¥{{ result.optimized_payable_total.toFixed(2) }}</text>
              </view>
            </view>
            <text v-if="result.packs_saved > 0" class="budget-note budget-packs">少买 {{ result.packs_saved }} 份独立包装</text>
          </view>
          <text v-if="result.shared_ingredients_reused.length" class="budget-note budget-reuse">
            复用主材：{{ result.shared_ingredients_reused.join('、') }}
          </text>

          <view v-if="result.already_optimal" class="budget-status budget-optimal">
            <text class="budget-status-title">本桌已是同城高性价比组合</text>
            <text v-if="result.summary_note" class="budget-note">{{ result.summary_note }}</text>
          </view>
          <template v-else-if="result.swaps.length">
            <view v-for="swap in result.swaps" :key="swap.from_recipe_id" class="budget-swap">
              <view class="budget-swap-names">
                <text class="budget-swap-name">{{ swap.from_name }}</text>
                <text class="budget-arrow" aria-hidden="true">→</text>
                <text class="budget-swap-name budget-swap-to">{{ swap.to_name }}</text>
              </view>
              <text v-if="swap.swap_reason" class="budget-note">{{ swap.swap_reason }}</text>
              <text v-if="swap.shared_ingredients.length" class="budget-note budget-swap-ingredients">
                共享主材：{{ swap.shared_ingredients.join('、') }}
              </text>
            </view>
          </template>
          <text v-else class="budget-note budget-empty-note">{{ result.summary_note || '暂未找到可应用的换菜组合。' }}</text>
        </view>
      </scroll-view>
      <view v-if="result && !result.already_optimal && result.swaps.length" class="budget-footer">
        <button class="budget-apply" :loading="applying" :disabled="busy || applying" @tap="applySwaps">
          一键应用省钱组合
        </button>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import type { GroceryListRequest, MealBudgetOptimizeRequest, MealBudgetOptimizeResponse, MealBudgetSwapItem } from '@/types/api'
import { apiRequest } from '@/utils/request'

const props = defineProps<{ open: boolean; groceryRequest: GroceryListRequest; busy: boolean; applying: boolean }>()
const emit = defineEmits<{
  close: []
  'apply-swaps': [swaps: MealBudgetSwapItem[], estimate: MealBudgetOptimizeResponse]
}>()
const maxSwaps = ref(2)
const loading = ref(false)
const error = ref('')
const result = shallowRef<MealBudgetOptimizeResponse | null>(null)
const canOptimize = computed(() => props.groceryRequest.recipe_ids.length > 0 && props.groceryRequest.recipe_ids.length <= 12)
const request = computed<MealBudgetOptimizeRequest | null>(() => {
  if (!props.open || !canOptimize.value) return null
  return { ...props.groceryRequest, max_swaps: maxSwaps.value }
})
let requestVersion = 0
let resultRequest: MealBudgetOptimizeRequest | null = null

watch([() => props.open, request], () => { void loadOptimization() }, { immediate: true })
onScopeDispose(() => { ++requestVersion })

async function loadOptimization(): Promise<void> {
  const version = ++requestVersion
  const payload = request.value
  result.value = null
  resultRequest = null
  loading.value = !!payload
  error.value = ''
  if (!payload) {
    if (props.open) error.value = props.groceryRequest.recipe_ids.length ? '最多支持 12 道菜一起计算。' : '菜单暂无可优化菜品。'
    return
  }

  try {
    const estimate = await apiRequest<MealBudgetOptimizeResponse>('/api/v1/plans/optimize-budget', 'POST', payload)
    if (version === requestVersion && payload === request.value) {
      resultRequest = payload
      result.value = estimate
    }
  } catch {
    if (version === requestVersion) error.value = '整桌预估暂不可用，请重试。'
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

function requestClose(): void {
  if (!props.applying) emit('close')
}

function applySwaps(): void {
  const estimate = result.value
  if (estimate?.swaps.length && !estimate.already_optimal && !props.busy && !props.applying && resultRequest === request.value) {
    emit('apply-swaps', estimate.swaps, estimate)
  }
}
</script>

<style scoped>
.budget-layer,
.budget-backdrop {
  position: fixed;
  z-index: 10;
  top: 0;
  right: 0;
  bottom: var(--window-bottom, 0px);
  left: 0;
}
.budget-backdrop {
  background: rgba(30, 41, 59, 0.38);
}
.budget-sheet {
  position: absolute;
  z-index: 11;
  right: 0;
  bottom: 0;
  left: 0;
  padding-bottom: 24rpx;
  padding-bottom: calc(24rpx + env(safe-area-inset-bottom));
  background: #FFFFFF;
  border-radius: 32rpx 32rpx 0 0;
  color: #1E293B;
}
.budget-header,
.budget-options,
.budget-content,
.budget-footer {
  padding: 0 28rpx;
}
.budget-header,
.budget-options,
.budget-prices,
.budget-savings,
.budget-swap-names {
  display: flex;
  align-items: center;
  gap: 12rpx;
}
.budget-header {
  justify-content: space-between;
  padding-top: 18rpx;
  padding-bottom: 16rpx;
}
.budget-heading {
  min-width: 0;
  overflow-wrap: anywhere;
}
.budget-title {
  display: block;
  font-size: 34rpx;
  font-weight: 700;
}
.budget-context {
  margin-top: 4rpx;
}
.budget-close,
.budget-option,
.budget-apply {
  margin: 0;
  border-radius: 999rpx;
  line-height: 1.35;
}
.budget-close::after,
.budget-option::after,
.budget-apply::after {
  border: 0;
}
.budget-close {
  flex-shrink: 0;
  width: 60rpx;
  height: 60rpx;
  padding: 0;
  background: #F5F7F6;
  color: #1E293B;
  font-size: 38rpx;
  line-height: 60rpx;
}
.budget-options {
  margin-bottom: 18rpx;
}
.budget-option {
  padding: 12rpx 24rpx;
  border: 1rpx solid #E6ECE8;
  background: #EFF5F1;
  color: #1E293B;
  font-size: 24rpx;
  font-weight: 600;
}
.budget-option-selected {
  border-color: #2F855A;
  background: #2F855A;
  color: #FFFFFF;
}
.budget-scroll {
  height: 50vh;
}
.budget-content {
  padding-bottom: 16rpx;
  word-break: break-word;
  overflow-wrap: anywhere;
}
.budget-board {
  padding: 20rpx 22rpx;
  border-radius: 20rpx;
  background: #EFF5F1;
}
.budget-savings {
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4rpx 12rpx;
  margin-bottom: 14rpx;
  color: #2F855A;
  font-size: 29rpx;
  font-weight: 700;
  line-height: 1.25;
}
.budget-savings-amount {
  max-width: 100%;
  font-size: 46rpx;
}
.budget-prices {
  align-items: flex-start;
}
.budget-price,
.budget-swap-name {
  flex: 1;
  min-width: 0;
}
.budget-price-label,
.budget-amount,
.budget-note {
  display: block;
}
.budget-price-label,
.budget-note {
  font-size: 24rpx;
  color: #64748B;
  font-weight: 400;
  line-height: 1.45;
}
.budget-amount {
  margin-top: 4rpx;
  font-size: 30rpx;
  font-weight: 600;
}
.budget-arrow {
  flex: none;
  align-self: center;
  color: #2F855A;
  font-size: 28rpx;
}
.budget-price-after,
.budget-swap-to {
  color: #2F855A;
}
.budget-packs {
  margin-top: 8rpx;
}
.budget-reuse,
.budget-empty-note {
  margin-top: 14rpx;
}
.budget-swap {
  margin-top: 12rpx;
  padding: 14rpx 16rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 16rpx;
  background: #FFFFFF;
}
.budget-swap-names {
  font-size: 28rpx;
  font-weight: 600;
  line-height: 1.4;
}
.budget-swap .budget-arrow,
.budget-swap-ingredients {
  padding: 2rpx 10rpx;
  border-radius: 12rpx;
  background: #EDF7F0;
}
.budget-swap .budget-note,
.budget-optimal .budget-note {
  margin-top: 6rpx;
}
.budget-swap-ingredients {
  display: inline-block;
  box-sizing: border-box;
  max-width: 100%;
  color: #2F855A;
}
.budget-status {
  padding: 34rpx 28rpx;
  text-align: center;
  color: #64748B;
  font-size: 26rpx;
}
.budget-optimal {
  padding: 24rpx 0 12rpx;
}
.budget-status-title {
  display: block;
  color: #1E293B;
  font-size: 28rpx;
  font-weight: 600;
}
.budget-retry {
  width: 150rpx;
  margin: 20rpx auto 0;
}
.budget-footer {
  padding-top: 16rpx;
  border-top: 1rpx solid #E6ECE8;
}
.budget-apply {
  box-sizing: border-box;
  width: 100%;
  padding: 20rpx;
  background: #2F855A;
  color: #FFFFFF;
  font-size: 28rpx;
  font-weight: 700;
}
</style>
