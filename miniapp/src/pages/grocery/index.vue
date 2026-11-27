<template>
  <view class="page-wrap">
    <!-- 1. 定位物价校准横幅 -->
    <view class="card row-between">
      <view>
        <text class="section-title">📍 {{ store.cityName }}</text>
        <text class="muted-text sub-line">
          当前物价校准系数 ×{{ store.cityTierFactor }} · 授权定位可匹配周边生鲜行情
        </text>
      </view>
      <text class="calibrate-btn" @tap="store.calibrateLocation">校准菜价</text>
    </view>

    <!-- 2. 冰箱已有食材省钱抵扣横幅（两端实时同步） -->
    <view class="card fridge-banner">
      <view class="row-between">
        <view>
          <text class="section-title">🧊 冰箱库存抵扣</text>
          <text class="fridge-saving">
            {{
              store.grocery && store.grocery.saved_by_fridge_amount > 0
                ? `本单已凭冰箱存货自动立省 ¥${store.grocery.saved_by_fridge_amount}`
                : '录入家中已有菜品，清单自动划除免买'
            }}
          </text>
        </view>
      </view>

      <view class="inline-fridge-form">
        <input
          v-model="fridgeQuickInput"
          class="fridge-input"
          placeholder="补充家中已有食材（如：鸡蛋、番茄）"
          confirm-type="done"
          @confirm="onAddFridgeFromGrocery"
        />
        <text class="fridge-add" @tap="onAddFridgeFromGrocery">+ 免买</text>
      </view>

      <view v-if="store.pantryIngredients.length" class="row-wrap fridge-tags">
        <text
          v-for="pItem in store.pantryIngredients"
          :key="pItem"
          class="fridge-chip"
          @tap="store.removePantryIngredient(pItem)"
        >✓ {{ pItem }} ×</text>
      </view>
    </view>

    <!-- 3. 小象超市 / 叮咚买菜 / 盒马 三大平台预估实付对比与免邮差额提示 -->
    <view v-if="store.grocery" class="card">
      <view class="row-between">
        <text class="section-title">🛒 三大平台预估实付比价</text>
        <text class="muted-text">点击复制清单并接力唤起</text>
      </view>

      <view
        v-for="(pf, pIdx) in store.grocery.platform_quotes"
        :key="pf.platform_id"
        :class="['platform-card', pIdx === cheapestPlatformIdx ? 'best-deal' : '']"
        @tap="onRelayPlatform(pf)"
      >
        <view class="row-between">
          <view class="row-wrap">
            <text class="pf-title">{{ pf.platform_name }}</text>
            <text v-if="pIdx === cheapestPlatformIdx" class="best-badge">本单最省</text>
            <text class="mode-tag">
              {{ pf.jump_mode === 'wx_miniprogram' ? '小程序直连' : '剪贴板接力' }}
            </text>
          </view>
          <text class="pf-payable">实付约 ¥{{ pf.estimated_payable_total }}</text>
        </view>

        <view class="row-between pf-meta">
          <text
            :class="['ship-tip', pf.free_shipping_gap > 0 ? 'gap' : 'free']"
          >
            {{
              pf.free_shipping_gap > 0
                ? `篮内 ¥${pf.estimated_basket_total} · 还差 ¥${pf.free_shipping_gap} 免 ¥${pf.base_delivery_fee} 基础运费`
                : `篮内 ¥${pf.estimated_basket_total} · 已满 ¥${pf.delivery_threshold} 免基础运费`
            }}
          </text>
          <text class="pf-cta">复制并前往 ›</text>
        </view>
      </view>
    </view>

    <!-- 快手净菜包专区 -->
    <view v-if="store.grocery?.ready_to_cook_items?.length" class="card">
      <text class="section-title">⚡ 已选快手净菜包 ({{ store.grocery.ready_to_cook_items.length }}份)</text>
      <view
        v-for="rtc in store.grocery.ready_to_cook_items"
        :key="rtc.sku_keyword"
        class="rtc-item-row"
      >
        <view>
          <text class="rtc-sku">{{ rtc.sku_keyword }}</text>
          <text class="muted-text">省去 {{ rtc.saves_minutes }} 分钟洗切 · {{ rtc.platforms.join('/') }}</text>
        </view>
        <view class="rtc-right">
          <text class="rtc-price">¥{{ rtc.estimated_price }}</text>
          <text class="copy-pill" @tap="copySingle(rtc.sku_keyword)">搜同款</text>
        </view>
      </view>
    </view>

    <!-- 4. 跨菜合并清单与剪贴板接力唤起 -->
    <view v-if="store.grocery" class="card">
      <view class="row-between">
        <text class="section-title">🥬 跨菜合并采购单 ({{ store.grocery.items.length }}项)</text>
        <text class="staple-toggle" @tap="onToggleStaples">
          {{ store.excludePantryStaples ? '显示常备调料' : '隐藏常备调料' }}
        </text>
      </view>

      <view
        v-for="item in store.grocery.items"
        :key="item.ingredient_id"
        :class="['grocery-row', isChecked(item.ingredient_id) || item.in_fridge ? 'checked' : '']"
      >
        <view class="g-main" @tap="toggleChecked(item.ingredient_id)">
          <view class="row-wrap">
            <text class="check-box">
              {{ isChecked(item.ingredient_id) || item.in_fridge ? '☑' : '☐' }}
            </text>
            <text class="g-name">{{ item.name }}</text>
            <text class="g-amount">{{ item.total_amount }}{{ item.unit }}</text>
            <text v-if="item.in_fridge" class="in-fridge-pill">冰箱已有免买</text>
            <text v-else-if="item.fridge_deducted_amount && item.fridge_deducted_amount > 0" class="in-fridge-pill">
              已抵冰箱{{ item.fridge_deducted_amount }}{{ item.unit }}
            </text>
            <text v-if="item.is_optional" class="opt-pill">可选</text>
          </view>
          <text class="g-dishes">用于：{{ item.used_in_dishes.join(' + ') }} · 约 ¥{{ item.estimated_cost }}</text>
          <text v-if="item.substitutes?.length" class="g-subs">
            平替建议：{{ item.substitutes.join('、') }}
          </text>
        </view>

        <text class="copy-pill" @tap="copySingle(item.search_keyword)">复制词</text>
      </view>

      <view v-if="store.grocery.pantry_staples_folded?.length" class="folded-staples">
        <text class="muted-text">
          🧂 已自动折叠厨房常备调料（{{ store.grocery.pantry_staples_folded.map((s) => s.name).join('、') }}）
        </text>
      </view>

      <view class="btn-primary copy-all-btn" @tap="copyFullList">
        📋 一键复制完整采购清单（微信群转发 / 备忘录）
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { onShow } from '@dcloudio/uni-app'
import type { PlatformRelayConfig } from '@/types/api'
import { useMealStore } from '@/stores/mealStore'
import { relayToGroceryPlatform } from '@/utils/platform'

const store = useMealStore()
const fridgeQuickInput = ref('')
const checkedIds = ref<string[]>([])

const cheapestPlatformIdx = computed<number>(() => {
  const quotes = store.grocery?.platform_quotes ?? []
  if (!quotes.length) return -1
  let bestIdx = 0
  let bestPrice = quotes[0].estimated_payable_total
  quotes.forEach((q, idx) => {
    if (q.estimated_payable_total < bestPrice) {
      bestPrice = q.estimated_payable_total
      bestIdx = idx
    }
  })
  return bestIdx
})

async function onAddFridgeFromGrocery(): Promise<void> {
  if (!fridgeQuickInput.value.trim()) return
  const val = fridgeQuickInput.value
  fridgeQuickInput.value = ''
  await store.addPantryIngredient(val)
}

async function onToggleStaples(): Promise<void> {
  store.excludePantryStaples = !store.excludePantryStaples
  await store.refreshTimelineAndGrocery()
}

function isChecked(id: string): boolean {
  return checkedIds.value.includes(id)
}

function toggleChecked(id: string): void {
  const pos = checkedIds.value.indexOf(id)
  if (pos >= 0) {
    checkedIds.value.splice(pos, 1)
  } else {
    checkedIds.value.push(id)
  }
}

function copySingle(keyword: string): void {
  uni.setClipboardData({
    data: keyword,
    success: () => {
      uni.showToast({ title: `已复制「${keyword}」`, icon: 'none' })
    },
  })
}

function copyFullList(): void {
  if (!store.grocery?.clipboard_summary_text) return
  uni.setClipboardData({
    data: store.grocery.clipboard_summary_text,
    success: () => {
      uni.showToast({ title: '完整买菜清单已复制', icon: 'none' })
    },
  })
}

function onRelayPlatform(pf: PlatformRelayConfig): void {
  if (!store.grocery) return
  relayToGroceryPlatform(pf, store.grocery.clipboard_summary_text)
}

onShow(() => {
  if (!store.days.length) {
    store.bootstrap()
  }
})
</script>

<style scoped>
.sub-line {
  display: block;
  margin-top: 6rpx;
}
.calibrate-btn {
  padding: 12rpx 26rpx;
  background: #fff4ee;
  color: #d65a31;
  border-radius: 999rpx;
  font-size: 24rpx;
  font-weight: 600;
  white-space: nowrap;
}

.fridge-banner {
  background: #f6fbf8;
  border-color: #cfe8d8;
}
.fridge-saving {
  display: block;
  font-size: 24rpx;
  color: #2d6a4f;
  font-weight: 600;
  margin-top: 6rpx;
}
.inline-fridge-form {
  display: flex;
  gap: 12rpx;
  margin-top: 16rpx;
}
.fridge-input {
  flex: 1;
  background: #ffffff;
  border: 1rpx solid #cfe8d8;
  border-radius: 14rpx;
  padding: 12rpx 18rpx;
  font-size: 25rpx;
}
.fridge-add {
  padding: 12rpx 24rpx;
  background: #2d6a4f;
  color: #ffffff;
  border-radius: 14rpx;
  font-size: 24rpx;
  font-weight: 600;
}
.fridge-tags {
  margin-top: 14rpx;
}
.fridge-chip {
  font-size: 22rpx;
  padding: 6rpx 18rpx;
  background: #ffffff;
  color: #1b4332;
  border: 1rpx solid #b7e4c7;
  border-radius: 999rpx;
  font-weight: 600;
}

.platform-card {
  margin-top: 18rpx;
  padding: 22rpx;
  border-radius: 18rpx;
  background: #faf8f4;
  border: 1rpx solid #e7e2d8;
}
.platform-card.best-deal {
  background: #fff9f5;
  border-color: #d65a31;
}
.pf-title {
  font-size: 29rpx;
  font-weight: 700;
}
.best-badge {
  font-size: 20rpx;
  padding: 4rpx 12rpx;
  background: #d65a31;
  color: #ffffff;
  border-radius: 8rpx;
  font-weight: 600;
}
.mode-tag {
  font-size: 20rpx;
  padding: 4rpx 12rpx;
  background: #ece8df;
  color: #57534e;
  border-radius: 8rpx;
}
.pf-payable {
  font-size: 30rpx;
  font-weight: 700;
  color: #d65a31;
}
.pf-meta {
  margin-top: 12rpx;
}
.ship-tip {
  font-size: 22rpx;
}
.ship-tip.gap {
  color: #b45309;
}
.ship-tip.free {
  color: #2d6a4f;
}
.pf-cta {
  font-size: 23rpx;
  color: #d65a31;
  font-weight: 600;
}

.rtc-item-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 18rpx 0;
  border-bottom: 1rpx solid #f0ece3;
}
.rtc-item-row:last-child {
  border-bottom: none;
}
.rtc-sku {
  display: block;
  font-size: 27rpx;
  font-weight: 600;
}
.rtc-right {
  display: flex;
  align-items: center;
  gap: 14rpx;
}
.rtc-price {
  font-size: 26rpx;
  font-weight: 700;
  color: #d65a31;
}

.staple-toggle {
  font-size: 23rpx;
  color: #d65a31;
  font-weight: 600;
}
.grocery-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 20rpx 0;
  border-bottom: 1rpx solid #f0ece3;
}
.grocery-row.checked {
  opacity: 0.55;
}
.g-main {
  flex: 1;
  padding-right: 16rpx;
}
.check-box {
  font-size: 28rpx;
  color: #d65a31;
}
.g-name {
  font-size: 28rpx;
  font-weight: 600;
}
.g-amount {
  font-size: 26rpx;
  font-weight: 700;
  color: #d65a31;
}
.in-fridge-pill {
  font-size: 20rpx;
  padding: 2rpx 10rpx;
  background: #e9f5ee;
  color: #2d6a4f;
  border-radius: 6rpx;
}
.opt-pill {
  font-size: 20rpx;
  padding: 2rpx 10rpx;
  background: #f5f2eb;
  color: #78716c;
  border-radius: 6rpx;
}
.g-dishes {
  display: block;
  font-size: 22rpx;
  color: #78716c;
  margin-top: 6rpx;
}
.g-subs {
  display: block;
  font-size: 22rpx;
  color: #2d6a4f;
  margin-top: 4rpx;
}
.copy-pill {
  font-size: 22rpx;
  padding: 8rpx 18rpx;
  background: #f5f2eb;
  color: #44403c;
  border-radius: 999rpx;
  white-space: nowrap;
}
.folded-staples {
  margin-top: 16rpx;
  padding: 14rpx 18rpx;
  background: #faf8f4;
  border-radius: 12rpx;
}
.copy-all-btn {
  margin-top: 22rpx;
}
</style>
