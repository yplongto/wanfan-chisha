<template>
  <view v-if="radar?.items.length" class="card price-radar">
    <button class="row-between radar-toggle" :aria-expanded="expanded" @tap="emit('toggle')">
      <text class="section-title">📉 同城降价与历史低价雷达</text>
      <text class="muted-text">{{ expanded ? '收起 ⌃' : '展开 ›' }}</text>
    </button>
    <view v-if="expanded">
      <scroll-view scroll-x class="radar-scroll" aria-label="左右滑动查看食材价格">
        <view class="radar-cards">
          <view v-for="{ item, bars, nextRecipe } in radarCards" :key="item.ingredient_name" class="radar-card">
            <text class="detail-name">{{ item.ingredient_name }}</text>
            <text :class="['badge', 'radar-signal', { 'best-badge': item.is_calibrated }]">
              {{ radarSignals[item.signal_type] || item.signal_badge }}
            </text>
            <view class="radar-trend" aria-hidden="true">
              <view
                v-for="(bar, index) in bars"
                :key="index"
                :class="['radar-bar', { 'radar-low': bar.low, 'radar-empty': bar.empty }]"
                :style="{ height: bar.height }"
              />
            </view>
            <text class="radar-price">{{ item.unit_price_label }}</text>
            <text class="muted-text">{{ radarSourceLabel(item) }}</text>
            <text v-if="item.recommended_recipe_names.length" class="muted-text">可做 {{ item.recommended_recipe_names.join('、') }}</text>
            <text v-if="item.tip" class="muted-text">{{ item.tip }}</text>
            <button
              v-if="item.recommended_recipe_ids.length"
              :class="['radar-add', { 'radar-added': !nextRecipe }]"
              :disabled="!nextRecipe || addBusy"
              @tap="emit('add-recipe', item)"
            >{{ nextRecipe ? `+ 加入${nextRecipe.recipeName || '今晚菜单'}` : '均已在菜单' }}</button>
          </view>
        </view>
      </scroll-view>
      <text class="muted-text block radar-disclaimer">{{ radar.disclaimer || '价格为参考，实际价格以购买时的平台结算为准。' }}</text>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { PriceRadarItem, PriceRadarResponse } from '@/types/api'
import { pickNextRadarRecipe } from '@/utils/groceryHelpers'

defineOptions({
  options: { virtualHost: true },
})

const props = defineProps<{
  expanded: boolean
  addedRecipeIds: string[]
  addBusy: boolean
  radar: PriceRadarResponse | null
}>()
const emit = defineEmits<{
  toggle: []
  'add-recipe': [item: PriceRadarItem]
}>()

const radarSignals: Record<PriceRadarItem['signal_type'], string> = {
  calibrated_drop: '📉 实测降价',
  calibrated_low: '🔥 实测历史低价',
  seasonal_value: '🌿 当季低价风向',
}

function radarSourceLabel(item: PriceRadarItem): string {
  const platform = item.cheapest_platform_name
  if (item.signal_type === 'calibrated_low') return platform ? `实测历史低 · ${platform}` : '个人实测历史低'
  if (item.is_calibrated || item.signal_type === 'calibrated_drop') {
    return platform ? `记录来源：${platform}` : '个人实测记录'
  }
  // 当季报价由雷达接口从当前城市覆盖的平台中选出。
  if (item.signal_type === 'seasonal_value' && item.cheapest_platform_id && platform
    && Number.isFinite(item.current_pack_price) && item.current_pack_price > 0) {
    return `同城最低 · ${platform}`
  }
  return '暂无同城报价'
}

const radarCards = computed(() => (props.radar?.items ?? []).map((item) => {
  const points = item.trend_points.slice(-5)
  const prices = points.filter((point) => Number.isFinite(point) && point > 0)
  const highest = Math.max(0, ...prices)
  const lowest = Math.min(...prices)
  const bars = Array.from({ length: 5 }, (_, index) => {
    const price = points[index - (5 - points.length)]
    const valid = Number.isFinite(price) && price > 0
    return { height: `${valid ? Math.max(18, price / highest * 100) : 18}%`, low: valid && price === lowest, empty: !valid }
  })
  return { item, bars, nextRecipe: pickNextRadarRecipe(item, props.addedRecipeIds) }
}))
</script>

<style scoped>
.radar-toggle,
.radar-add {
  margin: 0;
  line-height: 1.4;
}
.radar-toggle::after,
.radar-add::after {
  border: 0;
}

.price-radar {
  padding: 16rpx;
  background: #F5F7F6;
  border-radius: 24rpx;
  margin-bottom: 24rpx;
  border: 1rpx solid #E6ECE8;
  box-shadow: 0 6rpx 24rpx rgba(30, 41, 59, 0.04);
}
.row-between {
  display: flex;
  justify-content: space-between;
  align-items: center;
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
.badge {
  border-radius: 8rpx;
  padding: 3rpx 9rpx;
  background: #EFF5F1;
  color: #64748B;
  font-size: 20rpx;
  white-space: nowrap;
}
.best-badge {
  background: #F2FBF5;
  color: #2F855A;
}
.detail-name {
  font-weight: 600;
}
.radar-toggle {
  width: 100%;
  min-height: 58rpx;
  gap: 10rpx;
  padding: 0;
  background: transparent;
  text-align: left;
}
.radar-toggle .section-title {
  font-size: 27rpx;
}
.radar-toggle .muted-text {
  flex-shrink: 0;
}
.radar-scroll {
  width: 100%;
  margin-top: 10rpx;
}
.radar-cards {
  display: inline-flex;
  gap: 12rpx;
  align-items: stretch;
}
.radar-card {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  align-items: flex-start;
  gap: 6rpx;
  box-sizing: border-box;
  width: 242rpx;
  min-width: 0;
  padding: 14rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 16rpx;
  background: #FFFFFF;
  overflow-wrap: anywhere;
}
.radar-card .muted-text,
.radar-signal {
  font-size: 22rpx;
}
.radar-trend {
  display: flex;
  align-items: flex-end;
  gap: 6rpx;
  width: 100%;
  height: 48rpx;
  padding-bottom: 4rpx;
  border-bottom: 1rpx solid #E6ECE8;
}
.radar-bar {
  flex: 1;
  border-radius: 6rpx 6rpx 0 0;
  background: rgba(47, 133, 90, 0.38);
}
.radar-bar.radar-low {
  background: #16A34A;
}
.radar-bar.radar-empty {
  background: #E6ECE8;
}
.radar-price {
  color: #2F855A;
  font-size: 27rpx;
  font-weight: 700;
}
.radar-add {
  box-sizing: border-box;
  max-width: 100%;
  min-height: 52rpx;
  margin-top: auto;
  padding: 8rpx 14rpx;
  border-radius: 999rpx;
  background: #F2FBF5;
  color: #2F855A;
  font-size: 22rpx;
  font-weight: 700;
  white-space: normal;
  overflow-wrap: anywhere;
}
.radar-added {
  background: #EFF5F1;
  color: #64748B;
}
.radar-disclaimer {
  margin-top: 10rpx;
  font-size: 22rpx;
}
</style>
