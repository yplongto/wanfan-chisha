<template>
  <view class="container">
    <!-- 顶部几人食与日/周排菜参数器 -->
    <view class="card">
      <view class="row-between">
        <text class="section-title">用餐场景设定</text>
        <view class="mode-switch">
          <text
            :class="['pill', store.mode === 'daily' ? 'active' : '']"
            @tap="store.mode = 'daily'; store.generatePlan()"
          >今日菜单</text>
          <text
            :class="['pill', store.mode === 'weekly' ? 'active' : '']"
            @tap="store.mode = 'weekly'; store.generatePlan()"
          >本周5日计划</text>
        </view>
      </view>

      <view class="param-row">
        <text class="label">用餐人数（非线性算量）：{{ store.servings }} 人食</text>
        <slider
          :value="store.servings"
          min="1"
          max="8"
          step="1"
          activeColor="#D95D39"
          @change="(e: any) => { store.servings = e.detail.value; store.generatePlan() }"
        />
      </view>

      <view class="param-row">
        <text class="label">荤素偏重比：{{ Math.round(store.meatRatio * 100) }}% 荤菜</text>
        <slider
          :value="Math.round(store.meatRatio * 100)"
          min="0"
          max="100"
          step="25"
          activeColor="#D95D39"
          @change="(e: any) => { store.meatRatio = e.detail.value / 100; store.generatePlan() }"
        />
      </view>

      <view class="param-row">
        <text class="label">最高做菜复杂度：{{ store.maxCookComplexity }} 星（1极简 ~ 5功夫菜）</text>
        <slider
          :value="store.maxCookComplexity"
          min="1"
          max="5"
          step="1"
          activeColor="#D95D39"
          @change="(e: any) => { store.maxCookComplexity = e.detail.value; store.generatePlan() }"
        />
      </view>

      <view class="btn-primary" @tap="store.generatePlan">
        {{ store.loading ? '正在智能编排...' : '重新生成推荐菜单' }}
      </view>
    </view>

    <!-- 生成的日/周菜单列表 -->
    <view v-for="(day, dIdx) in store.days" :key="day.day_index" class="card">
      <view class="row-between header-bar">
        <text class="day-title">{{ day.day_label }}</text>
        <text class="meta-badge">
          统筹仅需 {{ day.orchestrated_time_minutes }} 分钟 · 约 ¥{{ day.total_estimated_cost }}
        </text>
      </view>

      <view v-for="dish in day.dishes" :key="dish.recipe_id" class="dish-item">
        <view class="row-between">
          <view>
            <text class="dish-name">{{ dish.name }}</text>
            <text v-if="dish.source_type === 'private'" class="priv-tag">私域秘制</text>
          </view>
          <text class="swap-btn" @tap="store.swapDish(dIdx, dish.recipe_id)">换一换 ↻</text>
        </view>
        <text class="sub-meta">
          {{ dish.cuisine }} · 好吃度 {{ dish.taste_score }} · 约 ¥{{ dish.estimated_dish_cost }}
        </text>
        <text v-if="dish.wok_warning" class="warn-tip">{{ dish.wok_warning }}</text>

        <!-- 快手菜一键切换开关 -->
        <view v-if="dish.ready_to_cook" class="rtc-bar" @tap="store.toggleReadyToCook(dish.recipe_id)">
          <text>
            ⚡ {{ store.readyToCookIds.includes(dish.recipe_id) ? '已选快手净菜包（免切配）' : `可改买快手净菜包（省${dish.ready_to_cook.saves_minutes}分钟）` }}
          </text>
        </view>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { onMounted } from 'vue'
import { useMealPlanStore } from '@/stores/mealPlan'

const store = useMealPlanStore()

onMounted(() => {
  if (!store.days.length) {
    store.generatePlan()
  }
})
</script>

<style scoped>
.container { padding: 24rpx; }
.row-between { display: flex; justify-content: space-between; align-items: center; }
.section-title { font-size: 32rpx; font-weight: 700; }
.mode-switch { display: flex; gap: 12rpx; }
.pill { padding: 8rpx 22rpx; border-radius: 999rpx; background: #f5f5f4; font-size: 24rpx; }
.pill.active { background: #d95d39; color: #fff; }
.param-row { margin: 24rpx 0; }
.label { font-size: 26rpx; color: #57534e; }
.header-bar { padding-bottom: 16rpx; border-bottom: 1rpx solid #f5f5f4; margin-bottom: 16rpx; }
.day-title { font-size: 30rpx; font-weight: 700; }
.meta-badge { font-size: 24rpx; color: #d95d39; font-weight: 600; }
.dish-item { padding: 20rpx 0; border-bottom: 1rpx dashed #e7e5e4; }
.dish-name { font-size: 30rpx; font-weight: 600; }
.priv-tag { margin-left: 12rpx; font-size: 20rpx; background: #fef3c7; color: #92400e; padding: 4rpx 12rpx; border-radius: 8rpx; }
.swap-btn { font-size: 24rpx; color: #d95d39; padding: 6rpx 16rpx; background: #fff7ed; border-radius: 999rpx; }
.sub-meta { display: block; font-size: 24rpx; color: #78716c; margin-top: 6rpx; }
.warn-tip { display: block; font-size: 22rpx; color: #b45309; margin-top: 8rpx; }
.rtc-bar { margin-top: 12rpx; padding: 12rpx 18rpx; background: #f0fdf4; color: #166534; border-radius: 12rpx; font-size: 24rpx; }
</style>
