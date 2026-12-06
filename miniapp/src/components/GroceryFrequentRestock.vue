<template>
  <view v-if="restock?.items.length" class="restock">
    <button class="restock-toggle" :aria-expanded="expanded" @tap="expanded = !expanded">
      <text class="restock-title">🔁 常购复购 · 智能补货（待补 {{ restock.restock_count }} 样）</text>
      <text class="restock-hint">{{ expanded ? '收起 ⌃' : '展开 ›' }}</text>
    </button>
    <view v-if="expanded">
      <scroll-view scroll-x class="restock-scroll" aria-label="左右滑动查看常购食材">
        <view class="restock-cards">
          <view v-for="item in restock.items" :key="item.ingredient_name" class="restock-card">
            <text class="restock-name">{{ item.ingredient_name }}</text>
            <text v-if="item.restock_badge" class="restock-badge" :class="{ 'restock-stocked': item.restock_priority === 'stocked' }">
              {{ item.restock_badge }}
            </text>
            <text v-if="item.fridge_quantity_hint" class="restock-hint">{{ item.fridge_quantity_hint }}</text>
            <text v-if="item.source_hint" class="restock-hint">{{ item.source_hint }}</text>
            <text class="restock-hint">{{ item.cheapest_platform_name ? `最低 · ${item.cheapest_platform_name}` : '暂无平台报价' }}</text>
            <text v-if="item.unit_price_label" class="restock-price">{{ item.unit_price_label }}</text>
            <button
              class="restock-copy"
              :aria-label="`复制 ${item.ingredient_name} 搜购词`"
              :disabled="!item.search_keyword"
              @tap="copyKeyword(item.search_keyword)"
            >📋 复制搜购词</button>
          </view>
        </view>
      </scroll-view>
      <text v-if="restock.disclaimer" class="restock-hint restock-disclaimer">{{ restock.disclaimer }}</text>
    </view>
  </view>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import type { FrequentGroceryResponse } from '@/types/api'
import { vibrateLight } from '@/utils/platform'

defineProps<{ restock: FrequentGroceryResponse | null }>()
const expanded = ref(false)

function copyKeyword(keyword: string): void {
  if (!keyword) return
  uni.setClipboardData({
    data: keyword,
    showToast: false,
    success: () => {
      vibrateLight()
      uni.showToast({ title: '搜购词已复制', icon: 'none' })
    },
    fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
  })
}
</script>

<style scoped>
.restock {
  margin-bottom: 24rpx;
  padding: 20rpx 24rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 24rpx;
  background: #FFFFFF;
}
.restock-toggle,
.restock-copy {
  margin: 0;
  line-height: 1.45;
}
.restock-toggle::after,
.restock-copy::after {
  border: 0;
}
.restock-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12rpx;
  width: 100%;
  min-height: 52rpx;
  padding: 0;
  background: transparent;
  text-align: left;
  color: #1E293B;
}
.restock-toggle .restock-hint {
  flex-shrink: 0;
}
.restock-title,
.restock-name {
  font-size: 28rpx;
  font-weight: 700;
}
.restock-scroll {
  width: 100%;
  margin-top: 16rpx;
}
.restock-cards {
  display: inline-flex;
  gap: 12rpx;
}
.restock-card {
  display: flex;
  flex: 0 0 248rpx;
  flex-direction: column;
  align-items: flex-start;
  gap: 6rpx;
  box-sizing: border-box;
  width: 248rpx;
  padding: 16rpx;
  border-radius: 18rpx;
  background: #F5F7F6;
  white-space: normal;
  overflow-wrap: break-word;
}
.restock-hint {
  color: #64748B;
  font-size: 22rpx;
}
.restock-badge {
  border-radius: 999rpx;
  padding: 2rpx 10rpx;
  background: #EDF7F0;
  color: #2F855A;
  font-size: 22rpx;
  font-weight: 700;
}
.restock-stocked {
  background: #EFF5F1;
  color: #64748B;
  font-weight: 600;
}
.restock-price {
  color: #2F855A;
  font-size: 25rpx;
  font-weight: 700;
}
.restock-copy {
  align-self: stretch;
  margin-top: auto;
  padding: 10rpx 4rpx;
  border-radius: 12rpx;
  background: #EFF5F1;
  color: #1E293B;
  font-size: 22rpx;
}
.restock-disclaimer {
  display: block;
  margin-top: 8rpx;
}
</style>
