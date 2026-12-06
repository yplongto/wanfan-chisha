<template>
  <view v-if="open" class="sheet-layer">
    <view class="sheet-backdrop" @tap="requestClose" @touchmove.stop.prevent />
    <view class="sheet">
      <view class="sheet-header row-between">
        <text class="section-title">🎰 今晚盲盒 & 预算挑战</text>
        <button class="sheet-close" aria-label="关闭" :disabled="!!blindBoxApplying || closeDisabled" @tap="requestClose">×</button>
      </view>
      <scroll-view scroll-y class="sheet-scroll">
        <view class="blind-box-content">
          <text class="label block">挑个主题</text>
          <view class="row-wrap blind-box-options">
            <button
              v-for="theme in blindBoxThemes"
              :key="theme.id"
              class="pill blind-box-option"
              :class="{ selected: blindBoxTheme === theme.id }"
              :aria-pressed="blindBoxTheme === theme.id"
              :disabled="blindBoxDrawing || !!blindBoxApplying"
              @tap="blindBoxTheme = theme.id"
            >{{ theme.label }}</button>
          </view>
          <view class="row-between">
            <text class="label">整桌预算</text>
            <text class="muted-text">{{ store.servings }} 人份</text>
          </view>
          <view class="row-wrap blind-box-options">
            <button
              v-for="budget in blindBoxBudgets"
              :key="budget"
              class="pill blind-box-option"
              :class="{ selected: blindBoxBudget === budget }"
              :aria-pressed="blindBoxBudget === budget"
              :disabled="blindBoxDrawing || !!blindBoxApplying"
              @tap="blindBoxBudget = budget"
            >¥{{ budget }}</button>
          </view>
          <button class="primary blind-box-draw" :disabled="blindBoxBusy" :loading="blindBoxDrawing" @tap="drawBlindBox">
            {{ blindBoxDrawing ? '拆盒中…' : blindBoxResult ? '🎲 再抽一桌' : '🎲 拆开盲盒' }}
          </button>
          <text v-if="blindBoxError" class="blind-box-error block">{{ blindBoxError }}</text>

          <view v-if="blindBoxResult" class="blind-box-result">
            <view class="row-wrap blind-box-summary">
              <text class="label">{{ blindBoxResult.theme_label }} · {{ blindBoxResult.servings }} 人</text>
              <text v-if="blindBoxResult.dishes.length" class="blind-box-status" :class="{ 'over-budget': !blindBoxResult.within_budget }">
                {{ blindBoxBudgetStatus }}
              </text>
            </view>
            <text class="blind-box-tagline block">{{ blindBoxResult.fun_tagline }}</text>
            <text v-if="!blindBoxResult.cheapest_platform_name && store.disabledPlatforms.length > 0" class="muted-text block">
              当前已屏蔽部分买菜平台，可到买菜页调整偏好后重抽
            </text>
            <view v-for="dish in blindBoxResult.dishes" :key="dish.recipe_id" class="blind-box-dish">
              <button
                class="blind-box-dish-toggle row-between"
                :aria-expanded="expandedRecipeId === dish.recipe_id"
                :disabled="blindBoxDrawing"
                @tap="expandedRecipeId = expandedRecipeId === dish.recipe_id ? null : dish.recipe_id"
              >
                <text>{{ dishIcons[dish.category] }} {{ dish.name }}</text>
                <view class="blind-box-dish-meta">
                  <text class="muted-text">{{ dish.total_time_minutes }}分 · 估{{ formatYuan(dish.estimated_dish_cost) }}</text>
                  <text class="blind-box-ratio-label">{{ expandedRecipeId === dish.recipe_id ? '收起 ▴' : '配比 ▾' }}</text>
                </view>
              </button>
              <view v-if="expandedRecipeId === dish.recipe_id" class="blind-box-ratios">
                <view v-for="group in blindBoxIngredientGroups" :key="group.label">
                  <text class="label block">{{ group.label }}</text>
                  <text class="block" :class="{ 'muted-text': !group.items.length }">{{ group.items.join('、') || '暂无' }}</text>
                </view>
                <view v-if="dish.tips">
                  <text class="label block">💡 窍门</text>
                  <text class="block">{{ dish.tips }}</text>
                </view>
              </view>
            </view>
            <template v-if="blindBoxResult.dishes.length">
              <view v-if="blindBoxResult.cheapest_platform_name" class="blind-box-platform">
                <text class="muted-text block">最省买菜平台 · 预估结算</text>
                <text class="label">{{ blindBoxResult.cheapest_platform_name }} {{ formatYuan(blindBoxResult.cheapest_payable_total) }}</text>
                <text v-if="blindBoxResult.savings_vs_highest_platform > 0">
                  · 较最高价平台预计省 {{ formatYuan(blindBoxResult.savings_vs_highest_platform) }}
                </text>
              </view>
              <view v-if="blindBoxTakeout" class="blind-box-savings">
                <text class="block">🍱 自制 {{ formatYuan(blindBoxTakeout.self_cook_cost) }} vs 外卖约 {{ formatYuan(blindBoxTakeout.estimated_takeout_cost) }}</text>
                <text v-if="blindBoxTakeout.saved_vs_takeout > 0" class="blind-box-saving-amount block">
                  预计省 {{ formatYuan(blindBoxTakeout.saved_vs_takeout) }}
                </text>
                <text v-if="blindBoxTakeout.fun_equivalent" class="block">{{ blindBoxTakeout.fun_equivalent }}</text>
              </view>
              <text v-if="!store.activeMenu" class="muted-text block">选择一个菜单后就能采用这桌。</text>
              <view class="blind-box-actions">
                <button
                  class="secondary"
                  :loading="blindBoxApplying === 'menu'"
                  :disabled="blindBoxBusy || !store.activeMenu"
                  @tap="adoptBlindBox('menu')"
                >✅ 采用这桌</button>
                <button
                  class="primary"
                  :loading="blindBoxApplying === 'grocery'"
                  :disabled="blindBoxBusy || !store.activeMenu"
                  @tap="adoptBlindBox('grocery')"
                >🛒 采纳并去买菜比价 ›</button>
              </view>
            </template>
            <text v-else class="muted-text block">这次没抽到菜，换个主题或预算再试试。</text>
          </view>
        </view>
      </scroll-view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useMealStore } from '@/stores/mealStore'
import type { BlindBoxResponse, BlindBoxTheme, DishCategory } from '@/types/api'
import { vibrateLight } from '@/utils/platform'

const props = defineProps<{ open: boolean; busy?: boolean; closeDisabled?: boolean }>()
const emit = defineEmits<{ close: []; applied: []; 'applied-and-buy': [] }>()
const store = useMealStore()

const dishIcons: Record<DishCategory, string> = {
  meat: '🍗',
  mixed: '🍲',
  veg: '🥬',
  soup: '🥣',
  staple: '🍚',
}
const blindBoxThemes: { id: BlindBoxTheme; label: string }[] = [
  { id: 'budget_challenge', label: '💰 预算省钱挑战' },
  { id: 'quick_15m', label: '⚡ 15分钟快手' },
  { id: 'high_protein', label: '🥗 高蛋白轻食' },
  { id: 'xiaohongshu_hot', label: '🔥 小红书爆款' },
  { id: 'fridge_clear', label: '🧊 冰箱清仓' },
]
const blindBoxBudgets = [20, 30, 50, 80]
const blindBoxTheme = ref<BlindBoxTheme>('budget_challenge')
const blindBoxBudget = ref(30)
const blindBoxResult = shallowRef<BlindBoxResponse | null>(null)
const expandedRecipeId = ref<string | null>(null)
const blindBoxIngredientGroups = computed(() => {
  const dish = blindBoxResult.value?.dishes.find((item) => item.recipe_id === expandedRecipeId.value)
  const main: string[] = []
  const seasoning: string[] = []
  for (const item of dish?.ingredients ?? []) {
    const group = item.is_pantry_staple || item.category === '厨房常备调料' ? seasoning : main
    group.push(`${item.name} ${item.scaled_amount}${item.unit}${item.is_optional ? '（可选）' : ''}`)
  }
  return [{ label: '🥬 主料配比', items: main }, { label: '🧂 调料配比', items: seasoning }]
})
const blindBoxTakeout = computed(() => blindBoxResult.value?.takeout_comparison)
const blindBoxBudgetStatus = computed(() => {
  const result = blindBoxResult.value
  if (!result) return ''
  if (result.within_budget) return `预算达标 · 余 ${formatYuan(result.budget_remaining)}`
  const overage = result.takeout_comparison.self_cook_cost - result.budget
  return overage > 0 ? `超预算 ${formatYuan(overage)}` : '超预算'
})
const blindBoxDrawing = ref(false)
const blindBoxApplying = ref<'menu' | 'grocery' | null>(null)
const blindBoxError = ref('')
const blindBoxBusy = computed(() => props.busy || store.loading || store.aiLoading || store.locating || blindBoxDrawing.value || !!blindBoxApplying.value)
let blindBoxSeed = Date.now()
let blindBoxRequest = 0

watch([blindBoxTheme, blindBoxBudget], () => {
  expandedRecipeId.value = null
  blindBoxResult.value = null
  blindBoxError.value = ''
})

watch(() => props.open, (open) => {
  if (open) return
  ++blindBoxRequest
  blindBoxDrawing.value = false
  expandedRecipeId.value = null
  blindBoxResult.value = null
  blindBoxError.value = ''
}, { flush: 'sync' })

onScopeDispose(() => { ++blindBoxRequest })

function requestClose(): void {
  if (!blindBoxApplying.value && !props.closeDisabled) emit('close')
}

function formatYuan(amount: number): string {
  return `¥${Number(amount.toFixed(2))}`
}

async function drawBlindBox(): Promise<void> {
  if (blindBoxBusy.value) return
  const request = ++blindBoxRequest
  blindBoxDrawing.value = true
  expandedRecipeId.value = null
  blindBoxError.value = ''
  vibrateLight()
  try {
    const result = await store.drawBlindBox({
      budget: blindBoxBudget.value,
      theme: blindBoxTheme.value,
      seed: ++blindBoxSeed,
    })
    if (request === blindBoxRequest) blindBoxResult.value = result
  } catch (error) {
    if (request === blindBoxRequest) {
      blindBoxError.value = error instanceof Error ? error.message : '拆盒失败，请重试'
    }
  } finally {
    if (request === blindBoxRequest) blindBoxDrawing.value = false
  }
}

async function adoptBlindBox(destination: 'menu' | 'grocery'): Promise<void> {
  const result = blindBoxResult.value
  if (!result?.dishes.length || blindBoxBusy.value || !store.activeMenu) return
  blindBoxApplying.value = destination
  try {
    if (!await store.applyBlindBoxToMenu(result.dishes)) return
    if (destination === 'grocery') {
      emit('applied-and-buy')
    } else {
      emit('applied')
    }
  } finally {
    blindBoxApplying.value = null
  }
}

defineExpose({ requestClose })
</script>

<style scoped>
.sheet-close,
.pill,
.primary,
.secondary,
.blind-box-dish-toggle {
  margin: 0;
  line-height: 1.4;
}
.sheet-close::after,
.pill::after,
.primary::after,
.secondary::after,
.blind-box-dish-toggle::after {
  border: 0;
}
.pill,
.primary,
.secondary {
  box-sizing: border-box;
  font-size: 24rpx;
  font-weight: 600;
  border-radius: 18rpx;
  padding: 15rpx 18rpx;
  white-space: nowrap;
}
.pill,
.secondary {
  background: #EFF5F1;
  color: #1E293B;
}
.selected {
  background: #F2FBF5;
  color: #2F855A;
}
.primary {
  background: #2F855A;
  color: #FFFFFF;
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
  color: #1E293B;
}

.muted-text {
  font-size: 24rpx;
  color: #64748B;
}
.block {
  display: block;
}
.label {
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
  background: #FFFFFF;
  border-radius: 32rpx 32rpx 0 0;
  padding-bottom: 28rpx;
  padding-bottom: calc(28rpx + env(safe-area-inset-bottom));
}
.sheet-header {
  padding: 16rpx 24rpx;
  border-bottom: 1rpx solid #E6ECE8;
}
.sheet-close {
  width: 62rpx;
  height: 62rpx;
  border-radius: 50%;
  padding: 0;
  background: #EFF5F1;
  color: #1E293B;
  font-size: 38rpx;
  line-height: 62rpx;
}
.sheet-scroll {
  height: 67vh;
}
.blind-box-content {
  padding: 12rpx 24rpx 26rpx;
}
.blind-box-options {
  gap: 10rpx;
  margin: 8rpx 0 20rpx;
}
.blind-box-option {
  min-height: 66rpx;
  border-radius: 999rpx;
}
.blind-box-option.selected {
  background: #2F855A;
  color: #FFFFFF;
}
.blind-box-draw {
  width: 100%;
  min-height: 84rpx;
  font-size: 28rpx;
}
.blind-box-error {
  margin-top: 12rpx;
  color: #1E293B;
}
.blind-box-result {
  margin-top: 24rpx;
  padding-top: 20rpx;
  border-top: 1rpx solid #E6ECE8;
}
.blind-box-summary {
  gap: 8rpx 12rpx;
}
.blind-box-status {
  padding: 4rpx 12rpx;
  border-radius: 999rpx;
  background: #F2FBF5;
  color: #2F855A;
  font-size: 23rpx;
  font-weight: 700;
}
.blind-box-status.over-budget {
  background: #EFF5F1;
  color: #1E293B;
}
.blind-box-tagline {
  margin: 12rpx 0;
  color: #1E293B;
  font-size: 32rpx;
  font-weight: 700;
}
.blind-box-dish {
  border-bottom: 1rpx solid #E6ECE8;
}
.blind-box-dish-toggle {
  width: 100%;
  min-height: 68rpx;
  gap: 12rpx;
  padding: 10rpx 0;
  background: transparent;
  color: #1E293B;
  font-size: 26rpx;
  text-align: left;
}
.blind-box-dish-meta {
  display: flex;
  align-items: center;
  gap: 12rpx;
  flex-shrink: 0;
  white-space: nowrap;
}
.blind-box-ratio-label {
  color: #2F855A;
  font-size: 24rpx;
}
.blind-box-ratios {
  display: grid;
  gap: 12rpx;
  margin-bottom: 12rpx;
  border-radius: 14rpx;
  padding: 12rpx 16rpx;
  background: #EFF5F1;
  color: #1E293B;
  font-size: 24rpx;
  overflow-wrap: break-word;
}
.blind-box-platform,
.blind-box-savings {
  margin-top: 14rpx;
  border-radius: 16rpx;
  padding: 14rpx 18rpx;
  font-size: 24rpx;
}
.blind-box-platform {
  background: #EFF5F1;
}
.blind-box-savings {
  background: #2F855A;
  color: #FFFFFF;
}
.blind-box-saving-amount {
  font-size: 34rpx;
  font-weight: 750;
}
.blind-box-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12rpx;
  margin-top: 18rpx;
}
.blind-box-actions .primary,
.blind-box-actions .secondary {
  flex: 1 0 auto;
  min-height: 76rpx;
}
</style>
