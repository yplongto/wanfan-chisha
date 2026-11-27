<template>
  <view class="page-wrap">
    <!-- 1. 串并行省时对比横幅 + 防息屏常亮开关 -->
    <view class="card banner-card">
      <view class="row-between">
        <view>
          <text class="section-title">⏱️ 多菜并行统筹时间轴</text>
          <text v-if="store.timeline" class="save-summary">
            传统串行 {{ store.timeline.serial_total_minutes }}m → 并行统筹仅 {{ store.timeline.orchestrated_total_minutes }}m（省时 {{ store.timeline.saved_minutes }} 分钟）
          </text>
          <text v-else class="muted-text">正在根据今日菜单编排最优灶台动线...</text>
        </view>
        <switch :checked="keepAwake" color="#D65A31" @change="onToggleWake" />
      </view>

      <view v-if="store.timeline" class="compare-bars">
        <view class="bar-row">
          <text class="bar-lbl">单灶串行</text>
          <view class="bar-track">
            <view class="bar-fill serial" style="width: 100%" />
          </view>
          <text class="bar-val">{{ store.timeline.serial_total_minutes }}m</text>
        </view>
        <view class="bar-row">
          <text class="bar-lbl">多线程统筹</text>
          <view class="bar-track">
            <view class="bar-fill parallel" :style="{ width: parallelRatioPercent + '%' }" />
          </view>
          <text class="bar-val highlight">{{ store.timeline.orchestrated_total_minutes }}m</text>
        </view>
      </view>

      <text class="wake-status">
        📱 厨房防息屏常亮已{{ keepAwake ? '开启（手湿手油无需触碰屏幕）' : '关闭' }}
      </text>
    </view>

    <!-- 2. 当前步骤大字跟做卡片与秒表倒计时 -->
    <view v-if="activeNode" class="card focus-step-card">
      <view class="row-between">
        <text class="focus-badge">
          当前跟做 · 第 {{ activeNode.order }} / {{ totalSteps }} 步 · {{ activeNode.phase_label }}
        </text>
        <text class="focus-window">{{ activeNode.start_minute }}m ~ {{ activeNode.end_minute }}m</text>
      </view>

      <text class="focus-dish">【{{ activeNode.dish_name }}】</text>
      <text class="focus-action">{{ activeNode.action }}</text>

      <view v-if="activeNode.parallel_hint" class="focus-parallel">
        <text>💡 并行提示：{{ activeNode.parallel_hint }}</text>
      </view>

      <!-- 秒表倒计时器 -->
      <view class="timer-panel">
        <view>
          <text class="timer-digits">{{ formattedTimer }}</text>
          <text class="timer-caption">
            {{ timerRunning ? '倒计时进行中...' : '本步建议计时' }}
          </text>
        </view>
        <view class="timer-btns">
          <text class="t-btn primary" @tap="toggleTimer">
            {{ timerRunning ? '⏸ 暂停' : '▶ 开始计时' }}
          </text>
          <text class="t-btn" @tap="resetTimer">↺ 重置</text>
        </view>
      </view>

      <view class="step-nav">
        <view
          :class="['btn-secondary', 'nav-half', activeStepIdx === 0 ? 'disabled' : '']"
          @tap="prevStep"
        >← 上一步</view>
        <view
          :class="['btn-primary', 'nav-half', activeStepIdx >= totalSteps - 1 ? 'disabled' : '']"
          @tap="nextStep"
        >下一步 →</view>
      </view>
    </view>

    <!-- 3. 完整统筹步骤全览列表 -->
    <view v-if="store.timeline?.nodes?.length" class="card">
      <view class="row-between">
        <text class="section-title">全流程动线（点击任意步骤切入跟做）</text>
        <text class="muted-text">共 {{ totalSteps }} 步</text>
      </view>

      <view
        v-for="(node, idx) in store.timeline.nodes"
        :key="node.order"
        :class="['node-item', idx === activeStepIdx ? 'current' : '', idx < activeStepIdx ? 'done' : '']"
        @tap="selectStep(idx)"
      >
        <view class="row-between">
          <text class="node-step">
            {{ idx < activeStepIdx ? '✓' : `Step ${node.order}` }} · {{ node.phase_label }}
          </text>
          <text class="node-time">{{ node.start_minute }}m - {{ node.end_minute }}m</text>
        </view>
        <text class="node-text">
          <text class="node-dish">【{{ node.dish_name }}】</text>{{ node.action }}
        </text>
      </view>
    </view>

    <!-- 4. AI 厨房急救问答框 -->
    <view class="card rescue-card">
      <text class="section-title">🆘 AI 厨房急救台</text>
      <text class="muted-text sub-block">缺调料平替、火候补救、去腥诀窍，随时秒回</text>

      <view class="rescue-bar">
        <input
          v-model="chefQuestion"
          class="rescue-input"
          placeholder="如：家里没有蒸鱼豉油用什么代替？"
          confirm-type="send"
          @confirm="onAskChef"
        />
        <view class="rescue-btn" @tap="onAskChef">
          {{ store.aiLoading ? '解答中' : '提问' }}
        </view>
      </view>

      <view class="row-wrap rescue-chips">
        <text
          v-for="q in quickQuestions"
          :key="q"
          class="q-chip"
          @tap="askQuick(q)"
        >{{ q }}</text>
      </view>

      <view v-if="store.lastChefAnswer" class="answer-box">
        <text class="answer-main">{{ store.lastChefAnswer.answer }}</text>
        <view v-if="store.lastChefAnswer.quick_tips?.length" class="tips-list">
          <text
            v-for="(tip, tIdx) in store.lastChefAnswer.quick_tips"
            :key="tIdx"
            class="tip-bullet"
          >• {{ tip }}</text>
        </view>
      </view>
    </view>

    <!-- 5. 底部“🎉 今日开饭打卡（计入开饭日志）” -->
    <view class="card checkin-card">
      <view class="row-between">
        <text class="section-title">🍚 开饭啦！记录今日晚餐</text>
        <view class="stars-row">
          <text
            v-for="s in [1, 2, 3, 4, 5]"
            :key="s"
            class="star-icon"
            @tap="rating = s"
          >{{ s <= rating ? '★' : '☆' }}</text>
        </view>
      </view>

      <input
        v-model="checkinNote"
        class="note-input"
        placeholder="记一句心得（可选）：如红烧肉软烂入味，比外卖省下40元！"
      />

      <view class="btn-primary checkin-btn" @tap="onCheckIn">
        🎉 今日开饭打卡（计入开饭日志）
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { onHide, onShow } from '@dcloudio/uni-app'
import type { TimelineNode } from '@/types/api'
import { useMealStore } from '@/stores/mealStore'
import { toggleCookingWakeLock } from '@/utils/platform'

const store = useMealStore()

const keepAwake = ref(true)
const activeStepIdx = ref(0)
const remainingSeconds = ref(120)
const timerRunning = ref(false)
let timerHandle: ReturnType<typeof setInterval> | null = null

const chefQuestion = ref('')
const rating = ref(5)
const checkinNote = ref('')

const quickQuestions = [
  '家里没生抽怎么替代？',
  '汤不小心放咸了怎么补救？',
  '肉丝怎么炒才嫩滑不粘锅？',
]

const totalSteps = computed(() => store.timeline?.nodes?.length ?? 0)
const activeNode = computed<TimelineNode | null>(() => {
  const nodes = store.timeline?.nodes ?? []
  return nodes[activeStepIdx.value] ?? nodes[0] ?? null
})

const parallelRatioPercent = computed(() => {
  if (!store.timeline || store.timeline.serial_total_minutes <= 0) return 65
  const pct = Math.round(
    (store.timeline.orchestrated_total_minutes / store.timeline.serial_total_minutes) * 100,
  )
  return Math.min(100, Math.max(25, pct))
})

const formattedTimer = computed(() => {
  const mins = Math.floor(remainingSeconds.value / 60)
  const secs = remainingSeconds.value % 60
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
})

function clearTimerInterval(): void {
  if (timerHandle) {
    clearInterval(timerHandle)
    timerHandle = null
  }
  timerRunning.value = false
}

function syncNodeDefaultSeconds(node: TimelineNode | null): void {
  clearTimerInterval()
  if (!node) {
    remainingSeconds.value = 120
    return
  }
  const fallbackSec = Math.max(30, Math.round((node.end_minute - node.start_minute) * 60))
  remainingSeconds.value = node.timer_seconds ?? fallbackSec
}

watch(activeNode, (node) => {
  syncNodeDefaultSeconds(node)
}, { immediate: true })

function selectStep(idx: number): void {
  activeStepIdx.value = idx
}

function prevStep(): void {
  if (activeStepIdx.value > 0) {
    activeStepIdx.value -= 1
  }
}

function nextStep(): void {
  if (activeStepIdx.value < totalSteps.value - 1) {
    activeStepIdx.value += 1
  }
}

function toggleTimer(): void {
  if (timerRunning.value) {
    clearTimerInterval()
    return
  }
  if (remainingSeconds.value <= 0) {
    syncNodeDefaultSeconds(activeNode.value)
  }
  timerRunning.value = true
  timerHandle = setInterval(() => {
    if (remainingSeconds.value > 1) {
      remainingSeconds.value -= 1
    } else {
      remainingSeconds.value = 0
      clearTimerInterval()
      try {
        uni.vibrateLong({ fail: () => {} })
      } catch {
        // H5 环境静默降级
      }
      uni.showToast({ title: '⏰ 当前步骤计时完成！', icon: 'none' })
    }
  }, 1000)
}

function resetTimer(): void {
  syncNodeDefaultSeconds(activeNode.value)
}

function onToggleWake(e: Event | { detail?: { value?: boolean } }): void {
  const detailVal = (e as { detail?: { value?: boolean } })?.detail?.value
  keepAwake.value = typeof detailVal === 'boolean' ? detailVal : !keepAwake.value
  toggleCookingWakeLock(keepAwake.value)
}

function onAskChef(): void {
  store.askChef(chefQuestion.value)
}

function askQuick(q: string): void {
  chefQuestion.value = q
  store.askChef(q)
}

async function onCheckIn(): Promise<void> {
  const ok = await store.checkInCookingLog(rating.value, checkinNote.value)
  if (ok) {
    checkinNote.value = ''
  }
}

onShow(() => {
  if (!store.days.length) {
    store.bootstrap()
  }
  if (keepAwake.value) {
    toggleCookingWakeLock(true)
  }
})

onHide(() => {
  toggleCookingWakeLock(false)
})

onUnmounted(() => {
  clearTimerInterval()
  toggleCookingWakeLock(false)
})
</script>

<style scoped>
.save-summary {
  display: block;
  font-size: 24rpx;
  color: #2d6a4f;
  font-weight: 600;
  margin-top: 6rpx;
}
.compare-bars {
  margin-top: 20rpx;
  padding: 18rpx 20rpx;
  background: #faf8f4;
  border-radius: 16rpx;
}
.bar-row {
  display: flex;
  align-items: center;
  gap: 14rpx;
  margin-bottom: 12rpx;
}
.bar-row:last-child {
  margin-bottom: 0;
}
.bar-lbl {
  width: 130rpx;
  font-size: 22rpx;
  color: #57534e;
}
.bar-track {
  flex: 1;
  height: 16rpx;
  background: #e7e2d8;
  border-radius: 999rpx;
  overflow: hidden;
}
.bar-fill.serial {
  height: 100%;
  background: #a8a29e;
  border-radius: 999rpx;
}
.bar-fill.parallel {
  height: 100%;
  background: #2d6a4f;
  border-radius: 999rpx;
}
.bar-val {
  width: 72rpx;
  text-align: right;
  font-size: 22rpx;
  color: #57534e;
}
.bar-val.highlight {
  color: #2d6a4f;
  font-weight: 700;
}
.wake-status {
  display: block;
  font-size: 22rpx;
  color: #78716c;
  margin-top: 14rpx;
}

.focus-step-card {
  background: #fffcf7;
  border-color: #e6ccb2;
}
.focus-badge {
  font-size: 23rpx;
  font-weight: 700;
  color: #d65a31;
  background: #fff4ee;
  padding: 6rpx 16rpx;
  border-radius: 999rpx;
}
.focus-window {
  font-size: 23rpx;
  color: #78716c;
  font-family: monospace;
}
.focus-dish {
  display: block;
  font-size: 32rpx;
  font-weight: 700;
  color: #1c1917;
  margin-top: 18rpx;
}
.focus-action {
  display: block;
  font-size: 36rpx;
  font-weight: 600;
  line-height: 1.5;
  color: #1c1917;
  margin-top: 10rpx;
}
.focus-parallel {
  margin-top: 16rpx;
  padding: 14rpx 18rpx;
  background: #fffbeb;
  color: #92400e;
  border-radius: 14rpx;
  font-size: 25rpx;
}

.timer-panel {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 24rpx;
  padding: 20rpx 24rpx;
  background: #1c1917;
  color: #faf8f4;
  border-radius: 20rpx;
}
.timer-digits {
  display: block;
  font-size: 48rpx;
  font-weight: 700;
  font-family: monospace;
  letter-spacing: 2rpx;
}
.timer-caption {
  display: block;
  font-size: 21rpx;
  color: #a8a29e;
}
.timer-btns {
  display: flex;
  gap: 14rpx;
}
.t-btn {
  padding: 14rpx 24rpx;
  border-radius: 999rpx;
  background: #332e2a;
  color: #faf8f4;
  font-size: 24rpx;
  font-weight: 600;
}
.t-btn.primary {
  background: #d65a31;
  color: #ffffff;
}

.step-nav {
  display: flex;
  gap: 18rpx;
  margin-top: 22rpx;
}
.nav-half {
  flex: 1;
}
.disabled {
  opacity: 0.4;
}

.node-item {
  padding: 20rpx 16rpx;
  border-bottom: 1rpx solid #f0ece3;
  border-radius: 14rpx;
}
.node-item.current {
  background: #fff4ee;
}
.node-item.done {
  opacity: 0.6;
}
.node-step {
  font-size: 24rpx;
  font-weight: 700;
  color: #d65a31;
}
.node-time {
  font-size: 22rpx;
  color: #78716c;
  font-family: monospace;
}
.node-text {
  display: block;
  font-size: 26rpx;
  color: #1c1917;
  margin-top: 6rpx;
}
.node-dish {
  font-weight: 700;
}

.sub-block {
  display: block;
  margin-top: 4rpx;
}
.rescue-bar {
  display: flex;
  gap: 14rpx;
  margin-top: 18rpx;
}
.rescue-input {
  flex: 1;
  background: #faf8f4;
  border: 1rpx solid #ded8cc;
  border-radius: 16rpx;
  padding: 16rpx 20rpx;
  font-size: 26rpx;
}
.rescue-btn {
  background: #2d6a4f;
  color: #ffffff;
  border-radius: 16rpx;
  padding: 0 28rpx;
  display: flex;
  align-items: center;
  font-size: 26rpx;
  font-weight: 600;
}
.rescue-chips {
  margin-top: 14rpx;
}
.q-chip {
  font-size: 22rpx;
  padding: 8rpx 16rpx;
  background: #f5f2eb;
  color: #57534e;
  border-radius: 999rpx;
}
.answer-box {
  margin-top: 18rpx;
  padding: 18rpx 22rpx;
  background: #f3faf6;
  border: 1rpx solid #cce6d6;
  border-radius: 16rpx;
}
.answer-main {
  display: block;
  font-size: 26rpx;
  color: #1b4332;
  line-height: 1.55;
}
.tips-list {
  margin-top: 10rpx;
}
.tip-bullet {
  display: block;
  font-size: 23rpx;
  color: #2d6a4f;
  margin-top: 4rpx;
}

.stars-row {
  display: flex;
  gap: 8rpx;
}
.star-icon {
  font-size: 36rpx;
  color: #d65a31;
}
.note-input {
  margin-top: 18rpx;
  background: #faf8f4;
  border: 1rpx solid #ded8cc;
  border-radius: 16rpx;
  padding: 16rpx 20rpx;
  font-size: 25rpx;
}
.checkin-btn {
  margin-top: 20rpx;
}
</style>
