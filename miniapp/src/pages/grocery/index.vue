<template>
  <view class="container">
    <!-- 合规授权定位校准参考菜价 -->
    <view class="card row-between">
      <view>
        <text class="section-title">📍 {{ store.cityLabel }}</text>
        <text class="sub-note">授权定位可校准您所在城市生鲜参考价</text>
      </view>
      <text class="loc-btn" @tap="store.calibrateByLocation">校准菜价</text>
    </view>

    <!-- 三大生鲜平台预估报价与合规剪贴板接力跳转 -->
    <view v-if="store.grocery" class="card">
      <text class="section-title">各大平台预估总价与一键接力买菜</text>
      <view
        v-for="pf in store.grocery.platform_quotes"
        :key="pf.platform_id"
        class="pf-card"
        @tap="onJumpPlatform(pf)"
      >
        <view class="row-between">
          <text class="pf-name">{{ pf.platform_name }}</text>
          <text class="pf-price">预计实付 ¥{{ pf.estimated_payable_total }}</text>
        </view>
        <view class="row-between pf-sub">
          <text>
            {{ pf.free_shipping_gap > 0 ? `还差 ¥${pf.free_shipping_gap} 免基础运费` : '已达免基础配送费门槛' }}
          </text>
          <text class="jump-cta">复制清单并前往 ›</text>
        </view>
      </view>
    </view>

    <!-- 跨菜合并去重采购清单 -->
    <view v-if="store.grocery" class="card">
      <view class="row-between">
        <text class="section-title">合并去重采购清单 ({{ store.grocery.items.length }}项)</text>
        <view class="row-center" @tap="togglePantry">
          <text class="sub-note">{{ store.excludePantryStaples ? '已隐藏常备油盐葱姜蒜' : '显示全部调料' }}</text>
        </view>
      </view>

      <view v-for="item in store.grocery.items" :key="item.ingredient_id" class="ing-row">
        <view>
          <text class="ing-name">{{ item.name }} {{ item.total_amount }}{{ item.unit }}</text>
          <text class="ing-used">用于：{{ item.used_in_dishes.join(' / ') }}</text>
          <text v-if="item.substitutes?.length" class="ing-sub">
            可选平替：{{ item.substitutes.join('、') }}
          </text>
        </view>
        <text class="copy-chip" @tap="copyKeyword(item.search_keyword)">复制搜词</text>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { useMealPlanStore } from '@/stores/mealPlan'
import { relayToGroceryPlatform } from '@/utils/platform'

const store = useMealPlanStore()

async function togglePantry() {
  store.excludePantryStaples = !store.excludePantryStaples
  await store.refreshTimelineAndGrocery()
}

function copyKeyword(kw: string) {
  uni.setClipboardData({ data: kw })
}

function onJumpPlatform(pf: any) {
  if (!store.grocery) return
  relayToGroceryPlatform(pf, store.grocery.clipboard_summary_text)
}
</script>

<style scoped>
.container { padding: 24rpx; }
.row-between { display: flex; justify-content: space-between; align-items: center; }
.section-title { font-size: 30rpx; font-weight: 700; display: block; }
.sub-note { font-size: 23rpx; color: #78716c; }
.loc-btn { padding: 10rpx 24rpx; background: #fff7ed; color: #d95d39; border-radius: 999rpx; font-size: 24rpx; font-weight: 600; }
.pf-card { margin-top: 20rpx; padding: 22rpx; border-radius: 18rpx; background: #fafaf9; border: 1rpx solid #e7e5e4; }
.pf-name { font-size: 28rpx; font-weight: 700; }
.pf-price { font-size: 30rpx; font-weight: 700; color: #d95d39; }
.pf-sub { margin-top: 10rpx; font-size: 23rpx; color: #78716c; }
.jump-cta { color: #d95d39; font-weight: 600; }
.ing-row { display: flex; justify-content: space-between; align-items: center; padding: 20rpx 0; border-bottom: 1rpx solid #f5f5f4; }
.ing-name { font-size: 28rpx; font-weight: 600; display: block; }
.ing-used { font-size: 22rpx; color: #78716c; display: block; margin-top: 4rpx; }
.ing-sub { font-size: 22rpx; color: #0f766e; display: block; margin-top: 4rpx; }
.copy-chip { font-size: 22rpx; padding: 8rpx 18rpx; background: #f5f5f4; border-radius: 999rpx; color: #44403c; }
</style>
