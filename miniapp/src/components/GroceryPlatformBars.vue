<template>
  <view v-if="!stale" class="price-board">
    <view class="price-board-heading">
      <text>预估结算</text>
      <text v-if="hasPickup">多多买菜 · 次日自提</text>
    </view>
    <view v-for="row in rows" :key="row.id" :class="['price-board-row', { 'price-board-muted': !row.amount || row.partial }]">
      <view class="price-board-brand">
        <text>{{ row.label }}</text>
        <text v-if="row.champion" class="price-board-badge">最省</text>
      </view>
      <view class="price-board-track" aria-hidden="true">
        <view v-if="row.amount" :class="['price-board-fill', { 'price-board-winner': row.champion }]" :style="{ width: row.width }" />
      </view>
      <text v-if="row.amount" class="price-board-total">{{ row.amount }}</text>
      <text v-if="row.partial" class="price-board-status">部分暂缺</text>
      <button
        v-else-if="row.amount"
        :class="['price-board-buy', { 'price-board-selected': activePlatformId === row.id }]"
        :aria-label="'复制清单去' + row.label + '买菜'"
        @tap="emit('select-platform', row.id)"
      >去买 ›</button>
      <text v-else class="price-board-status">—</text>
    </view>
    <text v-if="rows.some((row) => !row.amount && !row.partial)" class="price-board-note">灰色平台暂无当前报价</text>
  </view>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { ShoppingPlatformId } from '@/types/api'
import { pricePlatformLabels } from '@/stores/mealStore'
import { isNextDayPickup, shoppingPlatforms, type PlatformBarQuote } from '@/utils/groceryHelpers'

defineOptions({
  options: { virtualHost: true },
})

const props = defineProps<{
  quotes: PlatformBarQuote[]
  activePlatformId: ShoppingPlatformId | null
  stale: boolean
}>()
const emit = defineEmits<{
  'select-platform': [id: ShoppingPlatformId]
}>()

const rows = computed(() => {
  // 即时达、次日自提和缺货报价分别处理，避免把未买齐的价格当作整单最低价。
  const offers = props.quotes.map((quote) => ({
    id: quote.platform_id,
    pickup: isNextDayPickup(quote),
    partial: quote.covers_full_order === false,
    total: quote.estimated_checkout_payable_total,
  })).sort((a, b) => Number(a.partial) - Number(b.partial) || Number(a.pickup) - Number(b.pickup) || a.total - b.total)
  const champion = offers.find(({ pickup, partial }) => !pickup && !partial)
  const maxPrice = Math.max(0, ...offers.map(({ total }) => total))

  return [
    ...offers.map((offer) => ({
      id: offer.id,
      label: pricePlatformLabels[offer.id],
      champion: offer === champion,
      partial: offer.partial,
      amount: offer.partial && offer.total === 0 ? '' : `¥${offer.total.toFixed(2)}`,
      width: maxPrice > 0 ? `${offer.total / maxPrice * 100}%` : '0%',
    })),
    ...shoppingPlatforms.filter((id) => !offers.some((offer) => offer.id === id)).map((id) => ({
      id, label: pricePlatformLabels[id], champion: false, partial: false, amount: '', width: '0%',
    })),
  ]
})
const hasPickup = computed(() => props.quotes.some(isNextDayPickup))
</script>

<style scoped>
.price-board {
  margin: 20rpx 0;
  color: #1e293b;
}
.price-board-heading,
.price-board-note {
  color: #64748b;
  font-size: 22rpx;
}
.price-board-heading {
  display: flex;
  justify-content: space-between;
  padding-bottom: 6rpx;
}
.price-board-row {
  display: grid;
  grid-template-columns: 174rpx minmax(0, 1fr) 104rpx 86rpx;
  align-items: center;
  gap: 10rpx;
  min-height: 59rpx;
  border-top: 1rpx solid #edf2ef;
}
.price-board-brand {
  display: flex;
  align-items: center;
  gap: 6rpx;
  font-size: 24rpx;
  white-space: nowrap;
}
.price-board-badge {
  padding: 2rpx 8rpx;
  border-radius: 999rpx;
  background: #e8f7ee;
  color: #166534;
  font-size: 19rpx;
  line-height: 1.3;
}
.price-board-track {
  overflow: hidden;
  border-radius: 999rpx;
  background: #edf2ef;
}
.price-board-fill {
  height: 10rpx;
  border-radius: 999rpx;
  background: #9fcab0;
  transition: width 0.25s ease;
}
.price-board-winner {
  background: #16a34a;
}
.price-board-total {
  font-size: 25rpx;
  font-weight: 650;
  text-align: right;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.price-board-buy,
.price-board-status {
  grid-column: 4;
  text-align: right;
  white-space: nowrap;
}
.price-board-buy {
  width: 100%;
  margin: 0;
  padding: 13rpx 0;
  border-radius: 10rpx;
  background: transparent;
  color: #2f855a;
  font-size: 23rpx;
  font-weight: 600;
  line-height: 1.4;
}
.price-board-buy::after {
  border: 0;
}
.price-board-selected {
  background: #e8f7ee;
  color: #166534;
}
.price-board-muted,
.price-board-status {
  color: #64748b;
}
.price-board-status {
  font-size: 20rpx;
}
.price-board-muted .price-board-fill {
  background: #cbd5d1;
}
.price-board-muted .price-board-track {
  min-height: 10rpx;
}
@media (prefers-reduced-motion: reduce) {
  .price-board-fill { transition: none; }
}
</style>
