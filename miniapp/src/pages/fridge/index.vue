<template>
  <view class="page">
    <!-- 1. 极简录入区：支持一句话输入 + 拍照识菜 -->
    <view class="box">
      <view class="input-row">
        <input
          v-model="quickText"
          class="text-in"
          placeholder="输入菜名与数量，如：番茄 3颗，昨天买的豆腐 300g"
          confirm-type="done"
          @confirm="onSubmitText"
        />
        <view class="btn-dark" @tap="onSubmitText">放入</view>
      </view>

      <view class="action-bar">
        <view class="btn-photo" @tap="onTakePhoto">
          📷 {{ store.aiLoading ? '识别中...' : '拍照识别入库' }}
        </view>
        <scroll-view scroll-x class="quick-tags">
          <text
            v-for="q in quickOptions"
            :key="q.label"
            class="tag-chip"
            @tap="onTapQuick(q)"
          >+ {{ q.label }}</text>
        </scroll-view>
      </view>
    </view>

    <!-- 2. 冰箱库存列表（自动按临期紧急度排序） -->
    <view class="box">
      <view class="list-head">
        <text class="title">冰箱现有食材 ({{ store.fridgeItems.length }})</text>
        <text class="sub">按存放时间自动优先消耗临期菜</text>
      </view>

      <view v-if="!store.fridgeItems.length" class="empty">
        冰箱还是空的，拍张照或输几个字记一下吧
      </view>

      <view v-for="item in store.fridgeItems" :key="item.id" class="item-row">
        <view class="item-left">
          <view :class="['dot', item.freshness]" />
          <view>
            <view class="name-line">
              <text class="item-name">{{ item.name }}</text>
              <text class="item-qty">{{ item.amount }}{{ item.unit }}</text>
            </view>
            <text class="item-meta">
              {{ item.days_stored === 0 ? '今天存入' : `已存 ${item.days_stored} 天 (${item.stored_at})` }}
              · {{ freshnessLabel(item) }}
            </text>
          </view>
        </view>
        <text class="del-btn" @tap="store.removeFridgeItem(item.id)">用完</text>
      </view>
    </view>

    <!-- 3. 底部一键按冰箱排菜 -->
    <view v-if="store.fridgeItems.length" class="bottom-cta" @tap="goCookWithFridge">
      用冰箱这 {{ store.fridgeItems.length }} 样菜去排菜（临期优先）
    </view>
  </view>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { onShow } from '@dcloudio/uni-app'
import { useMealStore } from '@/stores/mealStore'
import type { FridgeItem } from '@/types/api'

const store = useMealStore()
const quickText = ref('')

const quickOptions = [
  { label: '鸡蛋 4个', name: '鸡蛋', amount: 4, unit: '个' },
  { label: '番茄 3颗', name: '番茄', amount: 3, unit: '颗' },
  { label: '嫩豆腐 300g', name: '嫩豆腐', amount: 300, unit: 'g' },
  { label: '五花肉 250g', name: '五花肉', amount: 250, unit: 'g' },
  { label: '包菜 300g', name: '包菜', amount: 300, unit: 'g' },
  { label: '土豆 2颗', name: '土豆', amount: 2, unit: '颗' },
]

onShow(() => {
  store.loadFridge()
})

function freshnessLabel(item: FridgeItem): string {
  if (item.freshness === 'urgent') return '建议今天优先吃完'
  if (item.freshness === 'soon') return `还剩约 ${item.days_left} 天保鲜`
  return '新鲜充足'
}

async function onSubmitText() {
  if (!quickText.value.trim()) return
  const ok = await store.addFridgeQuickText(quickText.value)
  if (ok) quickText.value = ''
}

async function onTapQuick(q: { name: string; amount: number; unit: string }) {
  await store.addFridgeSingle({ name: q.name, amount: q.amount, unit: q.unit })
}

function onTakePhoto() {
  uni.chooseImage({
    count: 1,
    sizeType: ['compressed'],
    sourceType: ['camera', 'album'],
    success: async () => {
      await store.scanFridgePhoto(undefined, '')
    },
    fail: async () => {
      await store.scanFridgePhoto(undefined, '')
    },
  })
}

async function goCookWithFridge() {
  await store.recommendFromFridge()
  uni.switchTab({ url: '/pages/index/index' })
}
</script>

<style scoped>
.page { padding: 24rpx; }
.box { background: #ffffff; border-radius: 20rpx; padding: 28rpx; margin-bottom: 24rpx; border: 1rpx solid #ebebea; }
.input-row { display: flex; gap: 16rpx; align-items: center; }
.text-in { flex: 1; background: #f7f7f5; border-radius: 14rpx; padding: 18rpx 22rpx; font-size: 26rpx; }
.btn-dark { background: #1f1f1f; color: #ffffff; padding: 18rpx 30rpx; border-radius: 14rpx; font-size: 26rpx; font-weight: 500; }
.action-bar { display: flex; align-items: center; gap: 16rpx; margin-top: 20rpx; }
.btn-photo { background: #f7f7f5; color: #1f1f1f; padding: 12rpx 22rpx; border-radius: 12rpx; font-size: 24rpx; flex-shrink: 0; border: 1rpx solid #e5e5e3; }
.quick-tags { white-space: nowrap; flex: 1; overflow: hidden; }
.tag-chip { display: inline-block; padding: 10rpx 18rpx; margin-right: 12rpx; background: #f7f7f5; border-radius: 999rpx; font-size: 23rpx; color: #555; }
.list-head { display: flex; justify-content: space-between; align-items: baseline; padding-bottom: 18rpx; border-bottom: 1rpx solid #f2f2f0; }
.title { font-size: 30rpx; font-weight: 600; color: #1f1f1f; }
.sub { font-size: 22rpx; color: #8e8e93; }
.empty { padding: 48rpx 0; text-align: center; color: #8e8e93; font-size: 26rpx; }
.item-row { display: flex; justify-content: space-between; align-items: center; padding: 22rpx 0; border-bottom: 1rpx solid #f5f5f3; }
.item-left { display: flex; align-items: center; gap: 18rpx; }
.dot { width: 16rpx; height: 16rpx; border-radius: 999rpx; flex-shrink: 0; }
.dot.urgent { background: #e05a33; }
.dot.soon { background: #d99b26; }
.dot.fresh { background: #2e7d5b; }
.name-line { display: flex; align-items: baseline; gap: 14rpx; }
.item-name { font-size: 29rpx; font-weight: 600; color: #1f1f1f; }
.item-qty { font-size: 26rpx; color: #1f1f1f; font-weight: 500; }
.item-meta { font-size: 22rpx; color: #8e8e93; margin-top: 4rpx; display: block; }
.del-btn { font-size: 24rpx; color: #666; padding: 8rpx 20rpx; background: #f7f7f5; border-radius: 10rpx; }
.bottom-cta { background: #1f1f1f; color: #ffffff; text-align: center; padding: 26rpx; border-radius: 18rpx; font-size: 28rpx; font-weight: 600; margin-top: 12rpx; }
</style>
