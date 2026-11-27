<template>
  <view class="page-wrap">
    <!-- 1. 我的食账统计看板 -->
    <view class="card hero-stats-card">
      <view class="row-between">
        <text class="section-title">📖 我的食账账本</text>
        <text class="compliance-pill">
          {{ isIOS ? 'iOS 合规纯净版' : '全功能版' }}
        </text>
      </view>

      <view class="stats-grid">
        <view class="stat-cell">
          <text class="stat-val">{{ store.logSummary?.total_meals ?? 0 }} 次</text>
          <text class="stat-lbl">累计下厨打卡</text>
        </view>
        <view class="stat-cell">
          <text class="stat-val">¥{{ store.logSummary?.total_spent ?? 0 }}</text>
          <text class="stat-lbl">累计买菜花费</text>
        </view>
        <view class="stat-cell">
          <text class="stat-val sage">¥{{ store.logSummary?.estimated_takeout_saved ?? 0 }}</text>
          <text class="stat-lbl">预计比外卖省下</text>
        </view>
        <view class="stat-cell">
          <text class="stat-val">{{ store.logSummary?.avg_calories_per_meal ?? 0 }}</text>
          <text class="stat-lbl">餐均热量 (kcal)</text>
        </view>
      </view>
    </view>

    <!-- 2. 忌口与默认人数偏好保存 -->
    <view class="card">
      <view class="row-between">
        <text class="section-title">🥗 家庭饮食与忌口偏好</text>
        <text class="muted-text">跨端记忆同步</text>
      </view>

      <view class="pref-row">
        <text class="pref-label">默认开饭人数：{{ store.servings }} 人食</text>
        <slider
          :value="store.servings"
          min="1"
          max="8"
          step="1"
          activeColor="#D65A31"
          @change="onDefaultServingsChange"
        />
      </view>

      <view class="pref-row">
        <text class="pref-label">单餐默认预算：¥{{ store.budgetPerMeal }}</text>
        <slider
          :value="store.budgetPerMeal"
          min="25"
          max="200"
          step="5"
          activeColor="#D65A31"
          @change="onDefaultBudgetChange"
        />
      </view>

      <view class="pref-row">
        <text class="pref-label">严格忌口与过敏源过滤</text>
        <view class="row-wrap tag-select-area">
          <text
            v-for="item in commonExclusions"
            :key="item"
            :class="['excl-chip', store.excludedIngredients.includes(item) ? 'active' : '']"
            @tap="toggleExclusion(item)"
          >{{ store.excludedIngredients.includes(item) ? `🚫 ${item}` : item }}</text>
        </view>

        <view class="custom-excl-bar">
          <input
            v-model="customExclude"
            class="excl-input"
            placeholder="自定义忌口词（如：苦瓜、羊肉）"
            confirm-type="done"
            @confirm="addCustomExclusion"
          />
          <text class="excl-add-btn" @tap="addCustomExclusion">+ 添加</text>
        </view>

        <view v-if="store.excludedIngredients.length" class="row-wrap current-excls">
          <text class="muted-text">当前忌口：</text>
          <text
            v-for="ex in store.excludedIngredients"
            :key="ex"
            class="active-excl-pill"
            @tap="toggleExclusion(ex)"
          >{{ ex }} ×</text>
        </view>
      </view>

      <view class="btn-primary save-pref-btn" @tap="onSavePreferences">
        保存偏好并同步排菜规则
      </view>
    </view>

    <!-- 3. 大模型调度引擎切换面板 (DeepSeek / 通义千问 / 豆包 / 本地兜底) -->
    <view class="card">
      <view class="row-between">
        <text class="section-title">🧠 大模型统一调度网关</text>
        <text
          :class="['llm-status-badge', store.llmConfig?.dispatch_mode === 'live_llm' ? 'live' : 'fallback']"
        >
          {{
            store.llmConfig?.dispatch_mode === 'live_llm'
              ? '🟢 实时云端模型已就绪'
              : '🛡️ 本地语义兜底零中断'
          }}
        </text>
      </view>
      <text class="muted-text sub-note">
        支持 OpenAI 兼容协议一键热切换厂商；未填密钥时自动降级本地语义规则引擎
      </text>

      <view class="provider-list">
        <view
          v-for="pv in providerOptions"
          :key="pv.provider_id"
          :class="['pv-item', selectedProviderId === pv.provider_id ? 'selected' : '']"
          @tap="selectProvider(pv)"
        >
          <view class="row-between">
            <text class="pv-name">{{ pv.name }}</text>
            <text class="pv-model">{{ pv.default_fast_model }}</text>
          </view>
          <text class="pv-url">{{ pv.base_url }}</text>
        </view>
      </view>

      <view class="llm-field">
        <text class="field-lbl">主力对话模型 (Fast Model)</text>
        <input v-model="fastModelInput" class="field-input" placeholder="如 deepseek-chat / qwen-plus" />
      </view>

      <view class="llm-field">
        <text class="field-lbl">API Key（留空则保持服务端现有密钥或本地兜底）</text>
        <input
          v-model="apiKeyInput"
          password
          class="field-input"
          placeholder="sk-...（仅运行时内存/环境态调度）"
        />
      </view>

      <view class="btn-sage save-llm-btn" @tap="onSaveLLMConfig">
        切换并应用模型网关配置
      </view>
    </view>

    <!-- 4. 最近用餐打卡记录列表 -->
    <view class="card">
      <view class="row-between">
        <text class="section-title">🍽️ 最近开饭打卡记录</text>
        <text class="muted-text">共 {{ store.logSummary?.logs?.length ?? 0 }} 条</text>
      </view>

      <view v-if="!store.logSummary?.logs?.length" class="empty-logs">
        <text class="muted-text">完成统筹跟做后点击「今日开饭打卡」，这里会自动生成您的美食省钱手账 ✨</text>
      </view>

      <view
        v-for="log in store.logSummary?.logs ?? []"
        :key="log.id"
        class="log-item"
      >
        <view class="row-between">
          <text class="log-date">{{ formatTime(log.created_at) }} · {{ log.servings }}人食</text>
          <text class="log-stars">{{ '★'.repeat(log.rating) }}</text>
        </view>
        <text class="log-dishes">{{ log.dish_names.join(' · ') }}</text>
        <view class="row-between log-foot">
          <text class="muted-text">食材花费 ¥{{ log.total_cost }} · {{ log.total_calories }} kcal</text>
          <text v-if="log.note" class="log-note">“{{ log.note }}”</text>
        </view>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { onShow } from '@dcloudio/uni-app'
import type { LLMProviderPreset } from '@/types/api'
import { useMealStore } from '@/stores/mealStore'
import { isIOSPlatform } from '@/utils/platform'

const store = useMealStore()
const isIOS = isIOSPlatform()

const customExclude = ref('')
const commonExclusions = ['香菜', '折耳根', '芹菜', '海鲜', '花生', '内脏']

const defaultProviders: LLMProviderPreset[] = [
  {
    provider_id: 'agy_pool',
    name: 'AGY 号池反代网关',
    base_url: 'http://127.0.0.1:8317/v1',
    default_fast_model: 'gemini-2.5-flash',
    default_vision_model: 'gemini-2.5-pro',
  },
  {
    provider_id: 'codex_pool',
    name: 'Codex 号池反代网关',
    base_url: 'http://127.0.0.1:8318/v1',
    default_fast_model: 'codex-mini-latest',
    default_vision_model: 'gpt-4o',
  },
  {
    provider_id: 'deepseek',
    name: 'DeepSeek 官方',
    base_url: 'https://api.deepseek.com/v1',
    default_fast_model: 'deepseek-chat',
    default_vision_model: 'deepseek-chat',
  },
  {
    provider_id: 'qwen',
    name: '阿里云百炼通义千问',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    default_fast_model: 'qwen-plus',
    default_vision_model: 'qwen-vl-plus',
  },
  {
    provider_id: 'doubao',
    name: '火山方舟豆包',
    base_url: 'https://ark.cn-beijing.volces.com/api/v3',
    default_fast_model: 'doubao-pro-32k',
    default_vision_model: 'doubao-vision-pro-32k',
  },
]

const providerOptions = computed<LLMProviderPreset[]>(() => {
  return store.llmConfig?.available_providers?.length
    ? store.llmConfig.available_providers
    : defaultProviders
})

const selectedProviderId = ref('deepseek')
const selectedBaseUrl = ref('https://api.deepseek.com/v1')
const fastModelInput = ref('deepseek-chat')
const apiKeyInput = ref('')

watch(
  () => store.llmConfig,
  (cfg) => {
    if (!cfg) return
    selectedProviderId.value = cfg.active_provider || 'deepseek'
    selectedBaseUrl.value = cfg.base_url
    fastModelInput.value = cfg.fast_model
  },
  { immediate: true },
)

function onDefaultServingsChange(e: { detail: { value: number } }): void {
  store.servings = Number(e.detail.value)
}

function onDefaultBudgetChange(e: { detail: { value: number } }): void {
  store.budgetPerMeal = Number(e.detail.value)
}

function toggleExclusion(name: string): void {
  const pos = store.excludedIngredients.indexOf(name)
  if (pos >= 0) {
    store.excludedIngredients.splice(pos, 1)
  } else {
    store.excludedIngredients.push(name)
  }
}

function addCustomExclusion(): void {
  const val = customExclude.value.trim()
  if (!val) return
  if (!store.excludedIngredients.includes(val)) {
    store.excludedIngredients.push(val)
  }
  customExclude.value = ''
}

async function onSavePreferences(): Promise<void> {
  const ok = await store.savePreferences()
  if (ok) {
    await store.generatePlan()
    uni.showToast({ title: '饮食偏好已保存并生效', icon: 'none' })
  } else {
    uni.showToast({ title: '偏好已在本地生效', icon: 'none' })
  }
}

function selectProvider(pv: LLMProviderPreset): void {
  selectedProviderId.value = pv.provider_id
  selectedBaseUrl.value = pv.base_url
  fastModelInput.value = pv.default_fast_model
}

async function onSaveLLMConfig(): Promise<void> {
  await store.updateLLMConfig({
    provider_id: selectedProviderId.value,
    base_url: selectedBaseUrl.value,
    fast_model: fastModelInput.value.trim() || undefined,
    api_key: apiKeyInput.value.trim() || undefined,
  })
  apiKeyInput.value = ''
}

function formatTime(iso: string): string {
  if (!iso) return '刚刚'
  return iso.replace('T', ' ').slice(0, 16)
}

onShow(() => {
  store.loadCookingLogs()
  store.loadLLMConfig()
})
</script>

<style scoped>
.hero-stats-card {
  background: linear-gradient(180deg, #fffcf7 0%, #ffffff 100%);
  border-color: #eadfce;
}
.compliance-pill {
  font-size: 20rpx;
  padding: 4rpx 14rpx;
  border-radius: 999rpx;
  background: #f5f2eb;
  color: #57534e;
}
.stats-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 18rpx;
  margin-top: 22rpx;
}
.stat-cell {
  background: #faf8f4;
  border-radius: 18rpx;
  padding: 20rpx;
  border: 1rpx solid #ece8df;
}
.stat-val {
  display: block;
  font-size: 34rpx;
  font-weight: 700;
  color: #d65a31;
}
.stat-val.sage {
  color: #2d6a4f;
}
.stat-lbl {
  display: block;
  font-size: 22rpx;
  color: #78716c;
  margin-top: 6rpx;
}

.pref-row {
  margin-top: 22rpx;
}
.pref-label {
  display: block;
  font-size: 26rpx;
  font-weight: 600;
  color: #44403c;
  margin-bottom: 10rpx;
}
.tag-select-area {
  margin-top: 10rpx;
}
.excl-chip {
  font-size: 23rpx;
  padding: 8rpx 20rpx;
  border-radius: 999rpx;
  background: #f5f2eb;
  color: #57534e;
}
.excl-chip.active {
  background: #ffe4e6;
  color: #be123c;
  font-weight: 600;
}
.custom-excl-bar {
  display: flex;
  gap: 12rpx;
  margin-top: 16rpx;
}
.excl-input {
  flex: 1;
  background: #faf8f4;
  border: 1rpx solid #ded8cc;
  border-radius: 14rpx;
  padding: 12rpx 18rpx;
  font-size: 25rpx;
}
.excl-add-btn {
  padding: 12rpx 24rpx;
  background: #44403c;
  color: #ffffff;
  border-radius: 14rpx;
  font-size: 24rpx;
}
.current-excls {
  margin-top: 14rpx;
}
.active-excl-pill {
  font-size: 22rpx;
  padding: 4rpx 16rpx;
  background: #ffe4e6;
  color: #be123c;
  border-radius: 999rpx;
}
.save-pref-btn {
  margin-top: 24rpx;
}

.sub-note {
  display: block;
  margin-top: 8rpx;
}
.llm-status-badge {
  font-size: 21rpx;
  padding: 6rpx 16rpx;
  border-radius: 999rpx;
  font-weight: 600;
}
.llm-status-badge.live {
  background: #e9f5ee;
  color: #2d6a4f;
}
.llm-status-badge.fallback {
  background: #fef3c7;
  color: #b45309;
}
.provider-list {
  margin-top: 18rpx;
  display: flex;
  flex-direction: column;
  gap: 14rpx;
}
.pv-item {
  padding: 18rpx 22rpx;
  border-radius: 16rpx;
  background: #faf8f4;
  border: 1rpx solid #e7e2d8;
}
.pv-item.selected {
  background: #f3faf6;
  border-color: #2d6a4f;
}
.pv-name {
  font-size: 27rpx;
  font-weight: 700;
}
.pv-model {
  font-size: 22rpx;
  color: #2d6a4f;
  font-family: monospace;
}
.pv-url {
  display: block;
  font-size: 21rpx;
  color: #78716c;
  margin-top: 4rpx;
}
.llm-field {
  margin-top: 18rpx;
}
.field-lbl {
  display: block;
  font-size: 23rpx;
  color: #57534e;
  margin-bottom: 8rpx;
}
.field-input {
  background: #faf8f4;
  border: 1rpx solid #ded8cc;
  border-radius: 14rpx;
  padding: 14rpx 18rpx;
  font-size: 25rpx;
}
.save-llm-btn {
  margin-top: 22rpx;
}

.empty-logs {
  padding: 28rpx 0;
}
.log-item {
  padding: 20rpx 0;
  border-bottom: 1rpx solid #f0ece3;
}
.log-item:last-child {
  border-bottom: none;
}
.log-date {
  font-size: 23rpx;
  color: #78716c;
}
.log-stars {
  font-size: 26rpx;
  color: #d65a31;
}
.log-dishes {
  display: block;
  font-size: 28rpx;
  font-weight: 700;
  color: #1c1917;
  margin-top: 8rpx;
}
.log-foot {
  margin-top: 8rpx;
}
.log-note {
  font-size: 23rpx;
  color: #2d6a4f;
  max-width: 55%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
