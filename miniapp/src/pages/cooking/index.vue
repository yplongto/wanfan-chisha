<template>
  <view class="container">
    <view class="card">
      <view class="row-between">
        <view>
          <text class="section-title">厨房多菜统筹时间轴</text>
          <text v-if="store.timeline" class="save-tip">
            串行需 {{ store.timeline.serial_total_minutes }} 分钟 -> 统筹并行仅需 {{ store.timeline.orchestrated_total_minutes }} 分钟（省 {{ store.timeline.saved_minutes }} 分钟）
          </text>
        </view>
        <switch :checked="keepAwake" color="#D95D39" @change="onToggleWake" />
      </view>
      <text class="wake-note">防息屏跟做模式已{{ keepAwake ? '开启（手油无需碰屏幕）' : '关闭' }}</text>
    </view>

    <view v-if="store.timeline" class="card">
      <view
        v-for="node in store.timeline.nodes"
        :key="node.order"
        class="timeline-node"
      >
        <view class="node-header">
          <text class="step-badge">第 {{ node.order }} 步 · {{ node.phase_label }}</text>
          <text class="time-span">{{ node.start_minute }}m - {{ node.end_minute }}m</text>
        </view>
        <text class="dish-ref">【{{ node.dish_name }}】</text>
        <text class="instruction">{{ node.action }}</text>
        <text v-if="node.parallel_hint" class="parallel-hint">💡 {{ node.parallel_hint }}</text>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { onShow, onHide } from '@dcloudio/uni-app'
import { useMealPlanStore } from '@/stores/mealPlan'
import { toggleCookingWakeLock } from '@/utils/platform'

const store = useMealPlanStore()
const keepAwake = ref(true)

function onToggleWake(e: any) {
  keepAwake.value = e.detail.value
  toggleCookingWakeLock(keepAwake.value)
}

onShow(() => {
  if (keepAwake.value) toggleCookingWakeLock(true)
})

onHide(() => {
  toggleCookingWakeLock(false)
})
</script>

<style scoped>
.container { padding: 24rpx; }
.row-between { display: flex; justify-content: space-between; align-items: center; }
.section-title { font-size: 32rpx; font-weight: 700; display: block; }
.save-tip { font-size: 24rpx; color: #15803d; margin-top: 6rpx; display: block; }
.wake-note { font-size: 22rpx; color: #78716c; margin-top: 12rpx; display: block; }
.timeline-node { padding: 22rpx 0; border-bottom: 1rpx solid #f5f5f4; }
.node-header { display: flex; justify-content: space-between; margin-bottom: 8rpx; }
.step-badge { font-size: 24rpx; font-weight: 700; color: #d95d39; }
.time-span { font-size: 22rpx; color: #78716c; font-family: monospace; }
.dish-ref { font-size: 26rpx; font-weight: 600; margin-right: 8rpx; }
.instruction { font-size: 28rpx; color: #1c1917; }
.parallel-hint { display: block; margin-top: 10rpx; padding: 10rpx 16rpx; background: #fffbeb; color: #92400e; border-radius: 10rpx; font-size: 23rpx; }
</style>
