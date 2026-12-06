<template>
  <view v-if="open" class="sheet-layer">
    <view class="sheet-backdrop" @tap="emit('close')" @touchmove.stop.prevent />
    <view class="share-sheet">
      <view class="sheet-header row-between">
        <text class="section-title">买菜清单分享</text>
        <button class="sheet-close" aria-label="关闭分享预览" @tap="emit('close')">×</button>
      </view>
      <view class="share-body">
        <view class="row-wrap share-modes">
          <button
            :class="['pill', { 'share-selected': previewMode === 'report' }]"
            :aria-pressed="previewMode === 'report'"
            @tap="selectShareMode('report')"
          >📊 省钱战报版</button>
          <button
            :class="['pill', { 'share-selected': previewMode === 'relay' }]"
            :aria-pressed="previewMode === 'relay'"
            @tap="selectShareMode('relay')"
          >📋 群接龙精简版</button>
          <button
            :class="['pill', { 'share-selected': previewMode === 'accounting' }]"
            :aria-pressed="previewMode === 'accounting'"
            @tap="showAccounting = true"
          >📊 记账表格</button>
        </view>
        <scroll-view :key="previewMode" scroll-y class="share-preview">
          <text class="share-preview-text">{{ shareText }}</text>
        </scroll-view>
        <button class="primary share-copy" :disabled="stale || !shareText" @tap="copyShareText">
          {{ showAccounting ? '复制 Markdown 表格' : '复制发微信群' }}
        </button>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { GroceryShareMode } from '@/utils/groceryHelpers'

defineOptions({
  options: { virtualHost: true },
})

const props = defineProps<{
  open: boolean
  mode: GroceryShareMode
  reportText: string
  relayText: string
  markdownTableText: string
  stale: boolean
}>()
const emit = defineEmits<{
  close: []
  'change-mode': [mode: GroceryShareMode]
  copy: []
}>()

const showAccounting = ref(false)
const previewMode = computed(() => showAccounting.value ? 'accounting' : props.mode)
const shareText = computed(() => {
  if (showAccounting.value) return props.markdownTableText
  return props.mode === 'relay' ? props.relayText : props.reportText
})

watch(() => props.open, (open) => {
  if (!open) showAccounting.value = false
})

function selectShareMode(mode: GroceryShareMode): void {
  showAccounting.value = false
  emit('change-mode', mode)
}

function copyShareText(): void {
  if (!props.open || props.stale || !shareText.value) return
  const title = showAccounting.value ? '记账表格已复制' : '已复制，可粘贴到微信群'
  uni.setClipboardData({
    data: shareText.value,
    showToast: false,
    success: () => {
      emit('copy')
      uni.showToast({ title, icon: 'none' })
    },
    fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
  })
}
</script>

<style scoped>
.sheet-close,
.pill,
.primary {
  margin: 0;
  line-height: 1.4;
}
.sheet-close::after,
.pill::after,
.primary::after {
  border: 0;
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
.pill,
.primary {
  padding: 12rpx 16rpx;
  border-radius: 16rpx;
  font-size: 24rpx;
  font-weight: 600;
  white-space: nowrap;
}
.pill {
  background: #F2FBF5;
  color: #2F855A;
}
.primary {
  background: #2F855A;
  color: #FFFFFF;
  font-size: 27rpx;
  padding: 17rpx 20rpx;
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
.share-sheet {
  position: fixed;
  z-index: 11;
  right: 0;
  bottom: var(--window-bottom, 0px);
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
  color: #1E293B;
  background: #EFF5F1;
  font-size: 38rpx;
  line-height: 62rpx;
}
.share-body {
  padding: 16rpx 24rpx 0;
}
.share-modes .pill {
  flex: 1 0 auto;
  padding: 12rpx 10rpx;
  border-radius: 999rpx;
  font-size: 23rpx;
}
.share-preview {
  box-sizing: border-box;
  height: 38vh;
  margin: 16rpx 0;
  border: 1rpx solid #E6ECE8;
  border-radius: 16rpx;
  background: #F5F7F6;
}
.share-preview-text {
  display: block;
  padding: 18rpx 20rpx;
  color: #1E293B;
  font-size: 26rpx;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}
.share-copy {
  width: 100%;
}
.share-modes .share-selected {
  background: #2F855A;
  color: #FFFFFF;
}
</style>
