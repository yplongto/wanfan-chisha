<template>
  <view class="page-wrap">
    <!-- 1. AI 灵感主厨一句话点菜框 -->
    <view class="card chef-card">
      <view class="row-between">
        <text class="section-title">👨‍🍳 AI 灵感主厨 · 一句话点菜</text>
        <text v-if="store.aiMeta" class="dispatch-badge">
          {{ store.aiMeta.mode === 'live_llm' ? '实时大模型' : '语义引擎' }} · {{ store.aiMeta.latencyMs }}ms
        </text>
      </view>
      <text class="muted-text sub-lead">直接说出人数、口味、忌口或冰箱剩菜，自动生成整餐方案</text>

      <view class="prompt-bar">
        <input
          v-model="inspirePrompt"
          class="prompt-input"
          placeholder="例如：今晚2人吃，有番茄和鸡蛋，想吃暖胃快手菜，预算50元"
          confirm-type="send"
          @confirm="onInspireSubmit"
        />
        <view class="prompt-btn" @tap="onInspireSubmit">
          {{ store.aiLoading ? '思考中...' : 'AI 点菜' }}
        </view>
      </view>

      <view class="row-wrap quick-prompts">
        <text
          v-for="sample in samplePrompts"
          :key="sample"
          class="sample-chip"
          @tap="useSamplePrompt(sample)"
        >{{ sample }}</text>
      </view>

      <view v-if="store.aiChefMessage" class="chef-reply">
        <text class="chef-reply-text">💬 主厨建议：{{ store.aiChefMessage }}</text>
      </view>
    </view>

    <!-- 2. 5大一键场景预设芯片 -->
    <view class="card">
      <view class="row-between">
        <text class="section-title">一键生活场景预设</text>
        <text class="muted-text">自动匹配人数与火候</text>
      </view>
      <scroll-view scroll-x class="preset-scroll" show-scrollbar="false">
        <view class="preset-track">
          <view
            v-for="preset in store.presets"
            :key="preset.id"
            :class="['preset-chip', store.activePresetId === preset.id ? 'active' : '']"
            @tap="store.applyPreset(preset)"
          >
            <text class="preset-title">{{ preset.icon }} {{ preset.name }}</text>
            <text class="preset-desc">{{ preset.tagline }}</text>
          </view>
        </view>
      </scroll-view>
    </view>

    <!-- 3. 冰箱现有食材快捷输入（排菜页 <-> 买菜页 两端实时联动） -->
    <view class="card">
      <view class="row-between">
        <text class="section-title">🧊 冰箱现有食材（优先消耗 & 免买抵扣）</text>
        <text class="muted-text">已录 {{ store.pantryIngredients.length }} 样</text>
      </view>

      <view class="pantry-input-row">
        <input
          v-model="pantryInput"
          class="pantry-input"
          placeholder="输入食材如：土豆、牛腩、鸡蛋"
          confirm-type="done"
          @confirm="onAddPantry"
        />
        <text class="add-btn" @tap="onAddPantry">+ 添加</text>
      </view>

      <view class="row-wrap quick-fridge-row">
        <text class="muted-text">常备速选：</text>
        <text
          v-for="quick in quickFridgeItems"
          :key="quick"
          :class="['mini-tag', store.pantryIngredients.includes(quick) ? 'selected' : '']"
          @tap="toggleQuickPantry(quick)"
        >{{ quick }}</text>
      </view>

      <view v-if="store.pantryIngredients.length" class="active-pantry-area">
        <view class="row-wrap">
          <view
            v-for="item in store.pantryIngredients"
            :key="item"
            class="pantry-pill"
            @tap="store.removePantryIngredient(item)"
          >
            <text>{{ item }} ×</text>
          </view>
        </view>
        <view class="fridge-ai-bar" @tap="onCreateFridgeDish">
          <text>✨ {{ store.aiLoading ? '主厨正在创编新菜...' : '用冰箱现有食材 AI 创编一道专属新菜' }}</text>
        </view>
      </view>
    </view>

    <!-- 4. 几人食 / 荤素比 / 复杂度 / 预算 折叠面板 -->
    <view class="card">
      <view class="row-between fold-header" @tap="paramsExpanded = !paramsExpanded">
        <view>
          <text class="section-title">精细化排菜调节器</text>
          <text class="fold-summary">
            {{ store.servings }}人食 · {{ Math.round(store.meatRatio * 100) }}%荤 · ≤{{ store.maxCookComplexity }}星难度 · 预算¥{{ store.budgetPerMeal }}
          </text>
        </view>
        <text class="fold-toggle">{{ paramsExpanded ? '收起 ▲' : '展开 ▼' }}</text>
      </view>

      <view v-if="paramsExpanded" class="fold-body">
        <view class="row-between param-top">
          <text class="param-label">排菜周期模式</text>
          <view class="mode-switch">
            <text
              :class="['mode-pill', store.mode === 'daily' ? 'active' : '']"
              @tap="switchMode('daily')"
            >今日一餐</text>
            <text
              :class="['mode-pill', store.mode === 'weekly' ? 'active' : '']"
              @tap="switchMode('weekly')"
            >工作周5日</text>
          </view>
        </view>

        <view class="param-block">
          <view class="row-between">
            <text class="param-label">用餐人数（调料非线性缩放）</text>
            <text class="param-val">{{ store.servings }} 人食</text>
          </view>
          <slider
            :value="store.servings"
            min="1"
            max="8"
            step="1"
            activeColor="#D65A31"
            @change="onServingsChange"
          />
        </view>

        <view class="param-block">
          <view class="row-between">
            <text class="param-label">荤素配比偏重</text>
            <text class="param-val">{{ Math.round(store.meatRatio * 100) }}% 荤菜</text>
          </view>
          <slider
            :value="Math.round(store.meatRatio * 100)"
            min="0"
            max="100"
            step="25"
            activeColor="#D65A31"
            @change="onMeatRatioChange"
          />
        </view>

        <view class="param-block">
          <view class="row-between">
            <text class="param-label">最高烹饪复杂度上限</text>
            <text class="param-val">{{ store.maxCookComplexity }} 星（1极简~5功夫菜）</text>
          </view>
          <slider
            :value="store.maxCookComplexity"
            min="1"
            max="5"
            step="1"
            activeColor="#D65A31"
            @change="onComplexityChange"
          />
        </view>

        <view class="param-block">
          <view class="row-between">
            <text class="param-label">单餐食材预算上限</text>
            <text class="param-val">¥{{ store.budgetPerMeal }}</text>
          </view>
          <slider
            :value="store.budgetPerMeal"
            min="25"
            max="200"
            step="5"
            activeColor="#D65A31"
            @change="onBudgetChange"
          />
        </view>

        <view class="row-between param-top">
          <text class="param-label">🍱 仅推荐耐复热次日便当菜（过滤绿叶菜）</text>
          <switch :checked="store.lunchboxOnly" color="#D65A31" @change="onLunchboxChange" />
        </view>

        <view class="btn-primary regen-btn" @tap="store.generatePlan">
          {{ store.loading ? '正在智能计算配伍...' : '重新生成推荐菜单' }}
        </view>
      </view>
    </view>

    <!-- 5. 每日菜单卡片流 + 整餐热量与人均花费简报 -->
    <view v-for="(day, dIdx) in store.days" :key="day.day_index" class="card day-card">
      <view class="day-brief">
        <view class="row-between">
          <text class="day-title">{{ day.day_label }}（{{ store.servings }}人份）</text>
          <text class="time-pill">⏱️ 统筹 {{ day.orchestrated_time_minutes }} 分钟出锅</text>
        </view>

        <view class="brief-metrics">
          <view class="metric-box">
            <text class="metric-num">¥{{ day.total_estimated_cost }}</text>
            <text class="metric-lbl">整餐预估 · 人均 ¥{{ day.cost_per_person }}</text>
          </view>
          <view class="metric-divider" />
          <view class="metric-box">
            <text class="metric-num">{{ day.total_calories }} kcal</text>
            <text class="metric-lbl">整餐热量 · 人均 {{ day.calories_per_person }} kcal</text>
          </view>
        </view>

        <view v-if="day.fridge_hits?.length" class="fridge-hit-banner">
          <text>🧊 已优先消耗冰箱食材：{{ day.fridge_hits.join('、') }}</text>
        </view>
      </view>

      <!-- 单道菜品卡片 -->
      <view v-for="dish in day.dishes" :key="dish.recipe_id" class="dish-card">
        <view class="row-between dish-top">
          <view class="dish-title-group">
            <text class="dish-name">{{ dish.name }}</text>
            <text v-if="dish.source_type === 'private'" class="badge-private">私房秘制</text>
            <text v-if="dish.lunchbox_friendly" class="badge-lunchbox">🍱 带饭友好</text>
          </view>

          <view class="dish-actions">
            <text
              :class="['icon-btn', isLiked(dish.recipe_id) ? 'liked' : '']"
              @tap="store.toggleLikeRecipe(dish.recipe_id)"
            >{{ isLiked(dish.recipe_id) ? '❤️ 已藏' : '🤍 收藏' }}</text>
            <text class="swap-btn" @tap="store.swapDish(dIdx, dish)">↻ 换一换</text>
          </view>
        </view>

        <view class="dish-meta-row">
          <text>{{ dish.cuisine }} · ★{{ dish.taste_score }}</text>
          <text>约 ¥{{ dish.estimated_dish_cost }}</text>
          <text>{{ dish.total_calories }} kcal</text>
          <text>耗时 {{ dish.total_time_minutes }}m</text>
        </view>

        <view v-if="dish.flavor_tags?.length" class="row-wrap tag-list">
          <text v-for="tag in dish.flavor_tags" :key="tag" class="flavor-tag">#{{ tag }}</text>
        </view>

        <!-- 一菜两做贴士 & 灶具冲突提醒 -->
        <view v-if="dish.family_tip" class="family-tip-box">
          <text>👨‍👩‍👧 一菜两做贴士：{{ dish.family_tip }}</text>
        </view>
        <view v-if="dish.wok_warning" class="wok-warn-box">
          <text>🔥 {{ dish.wok_warning }}</text>
        </view>

        <!-- 快手净菜切换 -->
        <view
          v-if="dish.ready_to_cook"
          :class="['rtc-switch', isRtcSelected(dish.recipe_id) ? 'active' : '']"
          @tap="store.toggleReadyToCook(dish.recipe_id)"
        >
          <text>
            ⚡ {{
              isRtcSelected(dish.recipe_id)
                ? `已启用「${dish.ready_to_cook.sku_keyword}」免洗免切（立省 ${dish.ready_to_cook.saves_minutes} 分钟）`
                : `切换快手净菜包（约 ¥${dish.ready_to_cook.estimated_price} · 省下 ${dish.ready_to_cook.saves_minutes} 分钟切配）`
            }}
          </text>
        </view>

        <!-- 非线性配料展开明细 -->
        <view class="ing-fold-trigger" @tap="toggleDishExpand(dish.recipe_id)">
          <text class="ing-fold-text">
            📐 非线性精准配料表（{{ dish.ingredients.length }} 项食材按 {{ dish.servings }} 人食折算）
          </text>
          <text class="ing-fold-arrow">{{ isDishExpanded(dish.recipe_id) ? '收起 ▲' : '展开明细 ▼' }}</text>
        </view>

        <view v-if="isDishExpanded(dish.recipe_id)" class="ing-detail-panel">
          <view
            v-for="ing in dish.ingredients"
            :key="ing.ingredient_id"
            class="ing-line"
          >
            <view class="ing-left">
              <text class="ing-item-name">{{ ing.name }}</text>
              <text :class="['scale-tag', ing.scaling_type]">
                {{ scalingLabel(ing.scaling_type) }}
              </text>
              <text v-if="ing.in_fridge" class="fridge-badge">冰箱已有</text>
            </view>
            <view class="ing-right">
              <text class="ing-amt">{{ ing.scaled_amount }}{{ ing.unit }}</text>
              <text v-if="ing.substitutes?.length" class="ing-sub-hint">
                可替：{{ ing.substitutes[0] }}
              </text>
            </view>
          </view>
          <text v-if="dish.tips" class="dish-tip-foot">💡 关键火候：{{ dish.tips }}</text>
        </view>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import type { PlanMode, ScalingType } from '@/types/api'
import { useMealStore } from '@/stores/mealStore'

const store = useMealStore()

const inspirePrompt = ref('')
const pantryInput = ref('')
const paramsExpanded = ref(false)
const expandedDishIds = ref<string[]>([])

const samplePrompts = [
  '今晚2人吃，清淡暖胃一荤一素一汤',
  '明天带饭便当，耐微波复热不发黄',
  '4人周末聚餐，来道浓油赤酱硬菜',
]

const quickFridgeItems = ['番茄', '鸡蛋', '土豆', '牛腩', '嫩豆腐', '包菜', '鸡翅']

function onInspireSubmit(): void {
  store.inspireByPrompt(inspirePrompt.value)
}

function useSamplePrompt(sample: string): void {
  inspirePrompt.value = sample
  store.inspireByPrompt(sample)
}

async function onAddPantry(): Promise<void> {
  if (!pantryInput.value.trim()) return
  const text = pantryInput.value
  pantryInput.value = ''
  await store.addPantryIngredient(text)
}

async function toggleQuickPantry(item: string): Promise<void> {
  if (store.pantryIngredients.includes(item)) {
    await store.removePantryIngredient(item)
  } else {
    await store.addPantryIngredient(item)
  }
}

function onCreateFridgeDish(): void {
  store.createFridgeRecipe('家常快手下饭', true)
}

function switchMode(nextMode: PlanMode): void {
  store.mode = nextMode
  store.activePresetId = null
  store.generatePlan()
}

function onServingsChange(e: { detail: { value: number } }): void {
  store.servings = Number(e.detail.value)
  store.activePresetId = null
  store.generatePlan()
}

function onMeatRatioChange(e: { detail: { value: number } }): void {
  store.meatRatio = Number(e.detail.value) / 100
  store.activePresetId = null
  store.generatePlan()
}

function onComplexityChange(e: { detail: { value: number } }): void {
  const val = Number(e.detail.value)
  store.maxCookComplexity = val
  store.maxPrepComplexity = val
  store.activePresetId = null
  store.generatePlan()
}

function onBudgetChange(e: { detail: { value: number } }): void {
  store.budgetPerMeal = Number(e.detail.value)
  store.activePresetId = null
  store.generatePlan()
}

function onLunchboxChange(e: Event | { detail?: { value?: boolean } }): void {
  const detailVal = (e as { detail?: { value?: boolean } })?.detail?.value
  store.lunchboxOnly = typeof detailVal === 'boolean' ? detailVal : !store.lunchboxOnly
  store.activePresetId = null
  store.generatePlan()
}

function isLiked(recipeId: string): boolean {
  return store.likedRecipeIds.includes(recipeId)
}

function isRtcSelected(recipeId: string): boolean {
  return store.readyToCookIds.includes(recipeId)
}

function isDishExpanded(recipeId: string): boolean {
  return expandedDishIds.value.includes(recipeId)
}

function toggleDishExpand(recipeId: string): void {
  const idx = expandedDishIds.value.indexOf(recipeId)
  if (idx >= 0) {
    expandedDishIds.value.splice(idx, 1)
  } else {
    expandedDishIds.value.push(recipeId)
  }
}

function scalingLabel(st: ScalingType): string {
  if (st === 'log') return '调料对数降权'
  if (st === 'step') return '辅料阶梯折算'
  return '主料线性等比'
}

onMounted(() => {
  store.bootstrap()
})
</script>

<style scoped>
.chef-card {
  background: linear-gradient(180deg, #fffcf7 0%, #ffffff 100%);
  border-color: #eadfce;
}
.sub-lead {
  display: block;
  margin-top: 6rpx;
}
.dispatch-badge {
  font-size: 21rpx;
  padding: 4rpx 14rpx;
  border-radius: 999rpx;
  background: #e9f5ee;
  color: #2d6a4f;
  font-weight: 600;
}
.prompt-bar {
  display: flex;
  gap: 14rpx;
  margin-top: 20rpx;
}
.prompt-input {
  flex: 1;
  background: #faf8f4;
  border: 1rpx solid #ded8cc;
  border-radius: 18rpx;
  padding: 18rpx 22rpx;
  font-size: 26rpx;
}
.prompt-btn {
  background: #d65a31;
  color: #ffffff;
  border-radius: 18rpx;
  padding: 0 28rpx;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 26rpx;
  font-weight: 600;
  white-space: nowrap;
}
.quick-prompts {
  margin-top: 16rpx;
}
.sample-chip {
  font-size: 22rpx;
  color: #57534e;
  background: #f5f2eb;
  padding: 8rpx 18rpx;
  border-radius: 999rpx;
}
.chef-reply {
  margin-top: 18rpx;
  padding: 18rpx 22rpx;
  background: #fff7ed;
  border-radius: 16rpx;
  border: 1rpx solid #fed7aa;
}
.chef-reply-text {
  font-size: 25rpx;
  color: #9a3412;
  line-height: 1.5;
}

.preset-scroll {
  width: 100%;
  white-space: nowrap;
  margin-top: 18rpx;
}
.preset-track {
  display: inline-flex;
  gap: 16rpx;
}
.preset-chip {
  display: inline-flex;
  flex-direction: column;
  padding: 18rpx 24rpx;
  border-radius: 20rpx;
  background: #faf8f4;
  border: 1rpx solid #e7e2d8;
  min-width: 250rpx;
}
.preset-chip.active {
  background: #fff4ee;
  border-color: #d65a31;
}
.preset-title {
  font-size: 27rpx;
  font-weight: 700;
  color: #1c1917;
}
.preset-desc {
  font-size: 22rpx;
  color: #78716c;
  margin-top: 6rpx;
  white-space: normal;
}

.pantry-input-row {
  display: flex;
  gap: 14rpx;
  margin-top: 18rpx;
}
.pantry-input {
  flex: 1;
  background: #faf8f4;
  border: 1rpx solid #ded8cc;
  border-radius: 16rpx;
  padding: 14rpx 20rpx;
  font-size: 26rpx;
}
.add-btn {
  padding: 14rpx 26rpx;
  background: #2d6a4f;
  color: #ffffff;
  border-radius: 16rpx;
  font-size: 25rpx;
  font-weight: 600;
}
.quick-fridge-row {
  margin-top: 16rpx;
}
.mini-tag {
  font-size: 22rpx;
  padding: 6rpx 16rpx;
  border-radius: 999rpx;
  background: #f5f2eb;
  color: #57534e;
}
.mini-tag.selected {
  background: #e9f5ee;
  color: #2d6a4f;
  font-weight: 600;
}
.active-pantry-area {
  margin-top: 18rpx;
  padding-top: 16rpx;
  border-top: 1rpx dashed #e7e2d8;
}
.pantry-pill {
  font-size: 24rpx;
  padding: 8rpx 20rpx;
  background: #e9f5ee;
  color: #1b4332;
  border-radius: 999rpx;
  font-weight: 600;
}
.fridge-ai-bar {
  margin-top: 16rpx;
  padding: 16rpx 22rpx;
  border-radius: 16rpx;
  background: #fef3c7;
  color: #92400e;
  font-size: 25rpx;
  font-weight: 600;
  text-align: center;
}

.fold-header {
  padding: 4rpx 0;
}
.fold-summary {
  display: block;
  font-size: 23rpx;
  color: #78716c;
  margin-top: 6rpx;
}
.fold-toggle {
  font-size: 24rpx;
  color: #d65a31;
  font-weight: 600;
}
.fold-body {
  margin-top: 22rpx;
  padding-top: 20rpx;
  border-top: 1rpx solid #f0ece3;
}
.param-top {
  margin-bottom: 20rpx;
}
.param-block {
  margin-bottom: 18rpx;
}
.param-label {
  font-size: 26rpx;
  color: #44403c;
  font-weight: 500;
}
.param-val {
  font-size: 25rpx;
  color: #d65a31;
  font-weight: 700;
}
.mode-switch {
  display: flex;
  gap: 12rpx;
}
.mode-pill {
  padding: 8rpx 22rpx;
  border-radius: 999rpx;
  background: #f5f2eb;
  font-size: 24rpx;
  color: #57534e;
}
.mode-pill.active {
  background: #d65a31;
  color: #ffffff;
  font-weight: 600;
}
.regen-btn {
  margin-top: 16rpx;
}

.day-brief {
  background: #faf8f4;
  border-radius: 18rpx;
  padding: 20rpx 22rpx;
  margin-bottom: 16rpx;
}
.day-title {
  font-size: 30rpx;
  font-weight: 700;
}
.time-pill {
  font-size: 23rpx;
  padding: 6rpx 16rpx;
  background: #e9f5ee;
  color: #2d6a4f;
  border-radius: 999rpx;
  font-weight: 600;
}
.brief-metrics {
  display: flex;
  align-items: center;
  margin-top: 16rpx;
  padding-top: 14rpx;
  border-top: 1rpx solid #ece8df;
}
.metric-box {
  flex: 1;
}
.metric-divider {
  width: 1rpx;
  height: 48rpx;
  background: #ded8cc;
  margin: 0 24rpx;
}
.metric-num {
  display: block;
  font-size: 30rpx;
  font-weight: 700;
  color: #d65a31;
}
.metric-lbl {
  display: block;
  font-size: 22rpx;
  color: #78716c;
  margin-top: 2rpx;
}
.fridge-hit-banner {
  margin-top: 14rpx;
  padding: 10rpx 16rpx;
  background: #e9f5ee;
  color: #1b4332;
  border-radius: 12rpx;
  font-size: 23rpx;
}

.dish-card {
  padding: 24rpx 0;
  border-bottom: 1rpx solid #f0ece3;
}
.dish-card:last-child {
  border-bottom: none;
  padding-bottom: 4rpx;
}
.dish-top {
  align-items: flex-start;
}
.dish-title-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10rpx;
  flex: 1;
  padding-right: 12rpx;
}
.dish-name {
  font-size: 31rpx;
  font-weight: 700;
  color: #1c1917;
}
.badge-private {
  font-size: 20rpx;
  padding: 4rpx 12rpx;
  border-radius: 8rpx;
  background: #fef3c7;
  color: #b45309;
  font-weight: 600;
}
.badge-lunchbox {
  font-size: 20rpx;
  padding: 4rpx 12rpx;
  border-radius: 8rpx;
  background: #e9f5ee;
  color: #2d6a4f;
  font-weight: 600;
}
.dish-actions {
  display: flex;
  align-items: center;
  gap: 12rpx;
}
.icon-btn {
  font-size: 23rpx;
  padding: 6rpx 16rpx;
  border-radius: 999rpx;
  background: #f5f2eb;
  color: #57534e;
}
.icon-btn.liked {
  background: #ffe4e6;
  color: #be123c;
}
.swap-btn {
  font-size: 23rpx;
  padding: 6rpx 18rpx;
  border-radius: 999rpx;
  background: #fff4ee;
  color: #d65a31;
  font-weight: 600;
}
.dish-meta-row {
  display: flex;
  flex-wrap: wrap;
  gap: 20rpx;
  font-size: 24rpx;
  color: #57534e;
  margin-top: 10rpx;
}
.tag-list {
  margin-top: 10rpx;
}
.flavor-tag {
  font-size: 21rpx;
  color: #78716c;
  background: #f7f5f0;
  padding: 4rpx 12rpx;
  border-radius: 6rpx;
}
.family-tip-box {
  margin-top: 14rpx;
  padding: 12rpx 18rpx;
  background: #fffbeb;
  color: #92400e;
  border-radius: 12rpx;
  font-size: 23rpx;
}
.wok-warn-box {
  margin-top: 10rpx;
  padding: 10rpx 18rpx;
  background: #fff1f2;
  color: #be123c;
  border-radius: 12rpx;
  font-size: 23rpx;
}
.rtc-switch {
  margin-top: 14rpx;
  padding: 14rpx 18rpx;
  border-radius: 14rpx;
  background: #f5f2eb;
  color: #44403c;
  font-size: 24rpx;
}
.rtc-switch.active {
  background: #e9f5ee;
  color: #1b4332;
  font-weight: 600;
}
.ing-fold-trigger {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 14rpx;
  padding: 12rpx 16rpx;
  background: #faf8f4;
  border-radius: 12rpx;
}
.ing-fold-text {
  font-size: 23rpx;
  color: #57534e;
}
.ing-fold-arrow {
  font-size: 22rpx;
  color: #d65a31;
  font-weight: 600;
}
.ing-detail-panel {
  margin-top: 10rpx;
  padding: 16rpx 20rpx;
  background: #faf8f4;
  border-radius: 14rpx;
}
.ing-line {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10rpx 0;
  border-bottom: 1rpx dashed #e7e2d8;
}
.ing-line:last-child {
  border-bottom: none;
}
.ing-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10rpx;
}
.ing-item-name {
  font-size: 25rpx;
  font-weight: 600;
  color: #1c1917;
}
.scale-tag {
  font-size: 20rpx;
  padding: 2rpx 10rpx;
  border-radius: 6rpx;
  background: #ece8df;
  color: #57534e;
}
.scale-tag.log {
  background: #fef3c7;
  color: #b45309;
}
.scale-tag.step {
  background: #e0f2fe;
  color: #0369a1;
}
.fridge-badge {
  font-size: 20rpx;
  padding: 2rpx 10rpx;
  border-radius: 6rpx;
  background: #e9f5ee;
  color: #2d6a4f;
}
.ing-right {
  text-align: right;
}
.ing-amt {
  font-size: 25rpx;
  font-weight: 700;
  color: #1c1917;
  display: block;
}
.ing-sub-hint {
  font-size: 20rpx;
  color: #78716c;
  display: block;
}
.dish-tip-foot {
  display: block;
  margin-top: 12rpx;
  font-size: 22rpx;
  color: #b45309;
}
</style>
