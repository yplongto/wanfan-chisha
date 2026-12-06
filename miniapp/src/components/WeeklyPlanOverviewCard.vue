<template>
  <view class="weekly-overview">
    <text class="overview-title">本周省钱总览</text>
    <view class="overview-metrics">
      <view class="metric metric-total">
        <text class="metric-label">整周预估结算</text>
        <text class="metric-value">{{ formatYuan(summary.estimated_week_checkout_total, 2) }}</text>
      </view>
      <view class="metric">
        <text class="metric-label">人均每顿</text>
        <text class="metric-value">{{ formatYuan(summary.estimated_per_person_per_meal, 1) }}</text>
      </view>
      <view class="metric">
        <text class="metric-label">较外卖预计省</text>
        <text class="metric-value">{{ formatYuan(summary.estimated_savings_vs_takeout, 1) }}</text>
      </view>
    </view>
    <view class="weekdays" aria-label="工作日预估花费，选择要查看的工作日菜单">
      <button
        v-for="day in summary.daily_estimates"
        :key="day.day_index"
        :class="['weekday', { 'weekday-selected': selectedDay === day.day_index }]"
        :aria-pressed="selectedDay === day.day_index"
        @tap="emit('select-day', day.day_index)"
      >
        <text class="weekday-label">{{ day.day_label }}</text>
        <text class="weekday-cost">{{ formatYuan(day.estimated_cost, 1) }}</text>
        <text class="weekday-time">{{ day.total_minutes }} 分钟</text>
      </button>
    </view>
    <text v-if="selectedDaySummary" class="weekday-preview">
      {{ selectedDaySummary.day_label }}：{{ selectedDaySummary.dish_names.join(' · ') }}
    </text>
    <view v-if="summary.cuisine_variety_label || summary.best_platform_name" class="overview-meta">
      <text v-if="summary.cuisine_variety_label">{{ summary.cuisine_variety_label }}</text>
      <text v-if="summary.best_platform_name">参考优选 · {{ summary.best_platform_name }}</text>
    </view>

    <view class="batch-grid">
      <view v-for="batch in batches" :key="batch.title" :class="['batch-card', { 'fresh-batch': batch.fresh }]">
        <text class="batch-title">{{ batch.title }}</text>
        <text class="batch-hint">{{ batch.hint }}</text>
        <text v-if="batch.count != null" class="batch-amount">{{ batch.count }} 件 · {{ formatYuan(batch.total, 2) }}</text>
        <text class="batch-preview">{{ batch.preview }}</text>
      </view>
    </view>
    <text class="estimate-note">分批小计按包装估算，金额以实际结算为准</text>

    <view class="overview-actions">
      <button class="overview-action copy-action" :disabled="copying || !summary.weekly_share_plan_text" @tap="copyPlan">
        复制本周排班表
      </button>
      <button class="overview-action grocery-action" :disabled="groceryDisabled" @tap="emit('open-grocery')">
        去比价买本周菜
      </button>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import type { WeeklyBudgetSummary } from '@/types/api'
import { vibrateLight } from '@/utils/platform'

const props = defineProps<{
  summary: Partial<WeeklyBudgetSummary> & Pick<WeeklyBudgetSummary, 'daily_estimates' | 'weekly_share_plan_text'>
  selectedDay: number | null
  groceryDisabled: boolean
}>()
const emit = defineEmits<{
  'select-day': [dayIndex: number]
  'open-grocery': []
}>()
const copying = ref(false)

const selectedDaySummary = computed(() => props.summary.daily_estimates.find(
  ({ day_index, dish_names }) => day_index === props.selectedDay && dish_names?.length,
))

const batches = computed(() => {
  const summary = props.summary
  return [
    {
      title: '📦 周初先买', hint: '先备耐放食材和前几天要用的菜', fresh: false,
      count: summary.buy_now_count, total: summary.buy_now_total, names: summary.buy_now_preview,
    },
    {
      title: '🥬 周中补买', hint: '临近开做再买，鲜菜少放几天', fresh: true,
      count: summary.midweek_topup_count, total: summary.midweek_topup_total, names: summary.midweek_topup_preview,
    },
  ].map((batch) => {
    const names = batch.names?.slice(0, 3) ?? []
    let preview = '清单待估'
    if (names.length) preview = names.join('、') + ((batch.count ?? names.length) > names.length ? '等' : '')
    else if (batch.count === 0) preview = '这批无需采购'
    return { ...batch, preview }
  })
})

function formatYuan(value: number | undefined, digits: number): string {
  return value == null || !Number.isFinite(value) ? '待估' : `¥${value.toFixed(digits)}`
}

function copyPlan(): void {
  if (copying.value || !props.summary.weekly_share_plan_text) return
  copying.value = true
  uni.setClipboardData({
    data: props.summary.weekly_share_plan_text,
    showToast: false,
    success: () => {
      vibrateLight()
      uni.showToast({ title: '本周排班表已复制', icon: 'success' })
    },
    fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
    complete: () => { copying.value = false },
  })
}
</script>

<style scoped>
.weekly-overview {
  margin-bottom: 20rpx;
  padding: 20rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 24rpx;
  background: #FFFFFF;
  color: #1E293B;
  word-break: break-word;
  overflow-wrap: anywhere;
}
.overview-title {
  display: block;
  font-size: 32rpx;
  font-weight: 700;
  line-height: 1.35;
}
.overview-metrics,
.overview-meta,
.batch-grid,
.weekdays,
.overview-actions {
  display: flex;
  gap: 12rpx;
}
.overview-metrics {
  align-items: flex-end;
  margin-top: 12rpx;
}
.metric {
  flex: 1;
  min-width: 0;
}
.metric-total {
  flex: 1.3;
  color: #2F855A;
}
.metric-label,
.metric-value,
.batch-title,
.batch-hint,
.batch-amount,
.batch-preview {
  display: block;
}
.metric-label,
.overview-meta {
  color: #64748B;
  font-size: 22rpx;
  line-height: 1.4;
}
.metric-value {
  margin-top: 4rpx;
  font-size: 30rpx;
  font-weight: 600;
  line-height: 1.2;
}
.metric-total .metric-value {
  font-size: 40rpx;
  font-weight: 700;
}
.overview-meta {
  flex-wrap: wrap;
  gap: 4rpx 16rpx;
  margin-top: 12rpx;
}
.overview-meta text {
  max-width: 100%;
}
.batch-grid {
  gap: 0;
  margin-top: 14rpx;
  padding: 14rpx 0;
  border-radius: 16rpx;
  background: #F5F7F6;
}
.batch-card {
  flex: 1;
  min-width: 0;
  padding: 0 14rpx;
}
.fresh-batch {
  border-left: 1rpx solid #E6ECE8;
}
.batch-title,
.batch-amount {
  font-size: 24rpx;
  font-weight: 700;
}
.batch-hint,
.batch-preview,
.estimate-note,
.weekday-time {
  color: #64748B;
  font-size: 21rpx;
  line-height: 1.45;
}
.batch-amount {
  margin-top: 8rpx;
}
.batch-preview {
  margin-top: 2rpx;
}
.estimate-note {
  display: block;
  margin-top: 8rpx;
}
.weekdays {
  gap: 6rpx;
  margin-top: 16rpx;
}
.weekday,
.overview-action {
  flex: 1;
  min-width: 0;
  margin: 0;
  box-sizing: border-box;
}
.weekday::after,
.overview-action::after {
  border: 0;
}
.weekday {
  padding: 10rpx 3rpx;
  border: 2rpx solid #E6ECE8;
  border-radius: 14rpx;
  background: #FFFFFF;
  color: #1E293B;
  line-height: 1.35;
  white-space: normal;
}
.weekday text {
  display: block;
}
.weekday-label {
  font-size: 24rpx;
  font-weight: 600;
}
.weekday-cost {
  margin-top: 2rpx;
  font-size: 24rpx;
  font-weight: 600;
}
.weekday-selected {
  border-color: #16A34A;
  background: #EFF5F1;
}
.weekday-selected .weekday-label,
.weekday-selected .weekday-cost {
  font-weight: 700;
}
.weekday-preview {
  display: block;
  margin-top: 8rpx;
  padding: 6rpx 12rpx;
  border-radius: 8rpx;
  background: #EFF5F1;
  color: #2F855A;
  font-size: 22rpx;
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.overview-actions {
  margin-top: 16rpx;
}
.overview-action {
  padding: 16rpx 8rpx;
  border-radius: 16rpx;
  font-size: 23rpx;
  font-weight: 700;
  line-height: 1.4;
  white-space: normal;
}
.copy-action {
  background: #EFF5F1;
  color: #1E293B;
}
.grocery-action {
  background: #2F855A;
  color: #FFFFFF;
}
.overview-action[disabled] {
  opacity: 0.6;
}
</style>
