<template>
  <view class="guide-card">
    <view class="guide-heading">
      <text class="guide-title">{{ step.title }}</text>
      <view class="guide-progress">
        <view v-for="(_, index) in steps" :key="index" :class="['guide-dot', { 'guide-dot-active': index === stepIndex }]" aria-hidden="true" />
        <text class="guide-step-count" :aria-label="`第 ${stepIndex + 1} 步，共 ${steps.length} 步`">
          {{ stepIndex + 1 }}/{{ steps.length }}
        </text>
      </view>
    </view>
    <text class="guide-description">{{ step.description }}</text>
    <view class="guide-actions">
      <button class="guide-skip" @tap="emit('dismiss')">跳过</button>
      <button class="guide-next" @tap="advance">{{ isLastStep ? '开始省钱体验' : '下一步' }}</button>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = defineProps<{ replayVersion: number }>()
const emit = defineEmits<{ dismiss: [] }>()
const steps = [
  {
    title: '选好晚饭 & 分享菜单',
    description: '从 1,450+ 道家常菜选晚饭，支持工作周 5 天排菜、一键转发微信菜单卡片或生成薄荷绿菜单图。',
  },
  {
    title: '6 平台比价 & 最省买菜',
    description: '同城对比小象、叮咚、朴朴、七鲜、盒马、多多与附近菜市场，按货架分区逐词搜购，直达最省平台。',
  },
  {
    title: '看配比做菜 & 冰箱扣库存',
    description: '配比页直出主料、调料与勺量换算（步骤默认折叠），买完一键入库冰箱，下次排菜自动抵扣库存。',
  },
]
const stepIndex = ref(0)
const step = computed(() => steps[stepIndex.value])
const isLastStep = computed(() => stepIndex.value === steps.length - 1)

watch(() => props.replayVersion, () => { stepIndex.value = 0 })

function advance(): void {
  if (isLastStep.value) {
    emit('dismiss')
  } else {
    stepIndex.value += 1
  }
}
</script>

<style scoped>
.guide-card {
  margin-bottom: 20rpx;
  padding: 20rpx 24rpx 12rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 24rpx;
  background: #FFFFFF;
}
.guide-heading,
.guide-progress,
.guide-actions {
  display: flex;
  align-items: center;
}
.guide-heading,
.guide-actions {
  justify-content: space-between;
}
.guide-title {
  min-width: 0;
  color: #1E293B;
  font-size: 30rpx;
  font-weight: 700;
  line-height: 1.35;
}
.guide-progress {
  flex-shrink: 0;
  margin-left: 12rpx;
}
.guide-dot {
  width: 10rpx;
  height: 10rpx;
  margin-left: 7rpx;
  border-radius: 50%;
  background: #D1E3D8;
}
.guide-dot-active {
  background: #2F855A;
}
.guide-step-count {
  margin-left: 12rpx;
  color: #64748B;
  font-size: 24rpx;
}
.guide-description {
  display: block;
  margin-top: 10rpx;
  color: #64748B;
  font-size: 26rpx;
  line-height: 1.55;
}
.guide-actions {
  margin-top: 8rpx;
}
.guide-skip,
.guide-next {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 88rpx;
  margin: 0;
  padding: 0 24rpx;
  border-radius: 999rpx;
  font-size: 26rpx;
  font-weight: 600;
  line-height: 1.4;
}
.guide-skip::after,
.guide-next::after {
  border: 0;
}
.guide-skip {
  min-width: 88rpx;
  justify-content: flex-start;
  padding-left: 0;
  background: transparent;
  color: #64748B;
  text-decoration: underline;
}
.guide-next {
  background: #2F855A;
  color: #FFFFFF;
}
</style>
