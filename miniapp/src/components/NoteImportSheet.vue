<template>
  <view v-if="open" class="sheet-layer">
    <view class="sheet-backdrop" @tap="requestClose" @touchmove.stop.prevent />
    <view class="sheet">
      <view class="sheet-header row-between">
        <text class="section-title">📝 导入小红书/点评菜谱</text>
        <button class="sheet-close" aria-label="关闭" :disabled="closeDisabled" @tap="requestClose">×</button>
      </view>
      <scroll-view :key="noteResult ? 'preview' : 'form'" scroll-y class="note-scroll">
        <view class="sheet-content note-content">
          <view v-if="noteResult" class="note-preview">
            <view class="row-between note-preview-heading">
              <view class="note-preview-title">
                <text class="label block">{{ noteResult.recipe.name }}</text>
                <text class="muted-text block">
                  {{ noteResult.dish.servings }} 人份 · 参考估价 ¥{{ noteResult.dish.estimated_dish_cost.toFixed(2) }}
                </text>
              </view>
              <button class="pill" :disabled="!!noteApplyAction" @tap="resetNotePreview">
                {{ noteResult.saved ? '导入另一篇' : '返回编辑' }}
              </button>
            </view>
            <text v-if="noteResult.message" class="muted-text block">{{ noteResult.message }}</text>
            <view v-for="group in noteIngredientGroups" :key="group.label" class="note-preview-section">
              <text class="label block">{{ group.label }}</text>
              <text class="block" :class="{ 'muted-text': !group.items.length }">{{ group.items.join('、') || '暂无' }}</text>
            </view>
            <view v-if="noteResult.dish.steps.length" class="note-preview-section">
              <button class="pill note-steps-toggle" :aria-expanded="noteStepsExpanded" @tap="noteStepsExpanded = !noteStepsExpanded">
                {{ noteStepsExpanded ? '📖 收起参考步骤 ▴' : `📖 查看参考步骤（${noteResult.dish.steps.length} 步）▾` }}
              </button>
              <view v-if="noteStepsExpanded">
                <text v-for="step in noteResult.dish.steps" :key="step.step_no" class="note-step block">
                  {{ step.step_no }}. {{ step.instruction }}
                </text>
              </view>
            </view>
          </view>
          <template v-else>
            <view class="row-wrap note-source-options" aria-label="笔记来源">
              <button
                v-for="source in noteSources"
                :key="source.id"
                :class="['pill', { selected: noteSource === source.id }]"
                :aria-pressed="noteSource === source.id"
                :disabled="noteImporting || notePasting"
                @tap="noteSource = source.id"
              >{{ source.label }}</button>
            </view>
            <view class="row-wrap note-shortcuts">
              <button class="pill" :disabled="noteImporting || notePasting" @tap="pasteRecipeNote">📋 粘贴剪贴板</button>
              <button class="pill" :disabled="noteImporting || notePasting" @tap="fillRecipeNoteExample(recipeNoteExample)">
                ✨ 番茄肥牛示例
              </button>
              <button class="pill" :disabled="noteImporting || notePasting" @tap="fillRecipeNoteExample(coldSaladNoteExample)">
                🥗 万能凉拌汁示例
              </button>
            </view>
            <textarea
              v-model="noteText"
              class="field note-textarea"
              :maxlength="-1"
              :disabled="noteImporting || notePasting"
              aria-label="菜谱笔记内容"
              placeholder="粘贴笔记正文，包含菜名、食材和做法更容易解析。"
              @input="noteError = ''"
            />
            <text v-if="noteError" class="note-feedback block" aria-live="polite">{{ noteError }}</text>
            <text v-else-if="noteTextLength && !validNoteLength" class="note-feedback block">请填写 6–6000 字的笔记正文。</text>
          </template>
        </view>
      </scroll-view>
      <view class="sheet-footer note-actions">
        <template v-if="noteResult">
          <text v-if="!noteResult.saved" class="note-feedback block">菜谱尚未入库，请返回编辑后重试。</text>
          <text v-else-if="!store.activeMenu" class="muted-text block">请先新建或加入菜单。</text>
          <button
            class="secondary"
            :loading="noteApplyAction === 'menu'"
            :disabled="busy || !noteResult.saved || !store.activeMenu || noteInMenu"
            @tap="applyImportedNote('menu')"
          >{{ noteInMenu ? '✅ 已加入今晚菜单' : '✅ 加入今晚菜单' }}</button>
          <button
            class="primary"
            :loading="noteApplyAction === 'grocery'"
            :disabled="busy || !noteResult.saved || !store.activeMenu"
            @tap="applyImportedNote('grocery')"
          >{{ noteInMenu ? '🛒 去 6 平台比价 ›' : '🛒 加入并去 6 平台比价 ›' }}</button>
        </template>
        <button
          v-else
          class="primary"
          :loading="noteImporting"
          :disabled="!validNoteLength || busy || noteImporting || notePasting"
          @tap="parseRecipeNote"
        >{{ noteImporting ? '正在解析…' : '🪄 一键解析入库' }}</button>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useMealStore } from '@/stores/mealStore'
import type { NoteSourcePlatform, RecipeNoteImportResponse } from '@/types/api'

const props = defineProps<{
  open: boolean
  busy: boolean
  closeDisabled: boolean
  runAction: (action: () => Promise<void>) => Promise<void>
}>()
const emit = defineEmits<{
  close: []
  'applied-and-buy': []
}>()
const store = useMealStore()

const noteSources: { id: NoteSourcePlatform; label: string }[] = [
  { id: 'xiaohongshu', label: '📕 小红书笔记' },
  { id: 'dianping', label: '⭐ 大众点评复刻' },
  { id: 'xiachufang', label: '🍳 下厨房笔记' },
  { id: 'private', label: '📖 私房菜' },
]
const recipeNoteExample = `【番茄肥牛滑蛋】
份量：2 人份
食材：肥牛卷 200g、番茄 2 个、鸡蛋 3 个、蒜 2 瓣、葱 1 根、生抽 1 勺、盐 2g、食用油 10ml。
1. 番茄切块，鸡蛋打散，葱蒜切碎。肥牛卷焯水去浮沫，捞出沥干。
2. 热锅加油，倒入蛋液轻推至凝固，盛出备用。
3. 炒香蒜末，加入番茄炒出汁，加生抽和盐调味。
4. 放入肥牛煮熟，再倒回滑蛋拌匀，撒葱花就能开饭。`
const coldSaladNoteExample = `【万能料汁拍黄瓜木耳】
份量：2 人份
主料：黄瓜 300g、木耳 100g（泡发后称重）。
调料：生抽 3 勺、香醋 2 勺、蒜末 6g、香油 1 小勺、白糖 1 小勺。
1. 黄瓜拍碎切段，泡发的木耳用沸水煮熟，捞出沥干。
2. 把调料搅匀，淋到黄瓜和木耳上拌匀。`
const noteSource = ref<NoteSourcePlatform>('xiaohongshu')
const noteText = ref('')
const noteTextLength = computed(() => [...noteText.value.trim()].length)
const validNoteLength = computed(() => noteTextLength.value >= 6 && noteTextLength.value <= 6000)
const noteError = ref('')
const notePasting = ref(false)
const noteImporting = ref(false)
const noteApplyAction = ref<'menu' | 'grocery' | null>(null)
const noteResult = shallowRef<RecipeNoteImportResponse | null>(null)
const noteStepsExpanded = ref(false)
let noteSession = 0
const noteInMenu = computed(() => store.activeMenu?.dishes.some((entry) => entry.recipe_id === noteResult.value?.recipe.id) ?? false)
const noteIngredientGroups = computed(() => {
  const main: string[] = []
  const seasoning: string[] = []
  for (const item of noteResult.value?.dish.ingredients ?? []) {
    const group = item.is_pantry_staple || item.category === '厨房常备调料' ? seasoning : main
    group.push(`${item.name} ${item.scaled_amount}${item.unit}${item.is_optional ? '（可选）' : ''}`)
  }
  return [{ label: '🥬 主料配比', items: main }, { label: '🧂 调料配比', items: seasoning }]
})

watch(() => props.open, (open) => {
  noteStepsExpanded.value = false
  if (!open) {
    ++noteSession
    return
  }
  const result = noteResult.value
  if (result?.saved && !store.privateRecipes.some((recipe) => recipe.id === result.recipe.id)) noteResult.value = null
}, { immediate: true, flush: 'sync' })

onScopeDispose(() => { ++noteSession })

function requestClose(): void {
  if (props.closeDisabled) return
  ++noteSession
  emit('close')
}

function pasteRecipeNote(): void {
  if (noteImporting.value || notePasting.value) return
  notePasting.value = true
  noteError.value = ''
  uni.getClipboardData({
    success: ({ data }) => {
      if (data.trim()) noteText.value = data
      else noteError.value = '剪贴板没有文本，请先复制菜谱正文。'
    },
    fail: () => { noteError.value = '无法读取剪贴板，可以手动粘贴或填入示例。' },
    complete: () => { notePasting.value = false },
  })
}

function fillRecipeNoteExample(example: string): void {
  noteSource.value = 'xiaohongshu'
  noteText.value = example
  noteError.value = ''
}

async function parseRecipeNote(): Promise<void> {
  if (!validNoteLength.value || noteImporting.value || notePasting.value || props.busy) return
  noteImporting.value = true
  noteStepsExpanded.value = false
  noteError.value = ''
  try {
    noteResult.value = await store.importRecipeNote({
      text: noteText.value.trim(),
      source_platform: noteSource.value,
      servings: store.activeMenu?.servings ?? store.servings,
      save_to_private: true,
    })
  } catch (error) {
    noteError.value = error instanceof Error ? error.message : '笔记解析失败，请重试。'
  } finally {
    noteImporting.value = false
  }
}

function resetNotePreview(): void {
  noteStepsExpanded.value = false
  if (noteResult.value?.saved) noteText.value = ''
  noteResult.value = null
}

async function applyImportedNote(action: 'menu' | 'grocery'): Promise<void> {
  const result = noteResult.value
  if (!props.open || !result?.saved || !store.activeMenu || props.busy) return
  const session = noteSession
  const menuId = store.activeMenuId
  await props.runAction(async () => {
    noteApplyAction.value = action
    try {
      const { id, name } = result.recipe
      if (action === 'grocery') {
        const quoted = await store.quickSelectBestValueAndBuy(id, name, true, { navigate: false })
        if (!quoted || !props.open || session !== noteSession || menuId !== store.activeMenuId) return
        store.includeNextDayQuotes = true
        emit('applied-and-buy')
        uni.switchTab({
          url: '/pages/grocery/index',
          fail: () => uni.showToast({ title: '采购清单已生成，请打开买菜页', icon: 'none' }),
        })
      } else if (!noteInMenu.value && await store.addDishToActiveMenu(id)) {
        uni.showToast({ title: '已加入今晚菜单', icon: 'none' })
      }
    } finally {
      noteApplyAction.value = null
    }
  })
}
</script>

<style scoped>
.sheet-close,
.pill,
.primary,
.secondary {
  margin: 0;
  line-height: 1.4;
}
.sheet-close::after,
.pill::after,
.primary::after,
.secondary::after {
  border: 0;
}
.pill,
.primary,
.secondary {
  box-sizing: border-box;
  font-size: 24rpx;
  font-weight: 600;
  border-radius: 18rpx;
  padding: 15rpx 18rpx;
  white-space: nowrap;
}
.pill,
.secondary {
  background: #EFF5F1;
  color: #1E293B;
}
.selected {
  background: #2F855A;
  color: #FFFFFF;
}
.primary {
  background: #2F855A;
  color: #FFFFFF;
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
.muted-text {
  font-size: 24rpx;
  color: #64748B;
}
.label {
  font-size: 27rpx;
  font-weight: 600;
}
.block {
  display: block;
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
.sheet {
  position: absolute;
  z-index: 11;
  right: 0;
  bottom: 0;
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
  background: #EFF5F1;
  color: #1E293B;
  font-size: 38rpx;
  line-height: 62rpx;
}
.sheet-content {
  padding: 12rpx 24rpx 26rpx;
}
.field {
  padding: 14rpx 18rpx;
  height: 42rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 14rpx;
  background: #FFFFFF;
  font-size: 26rpx;
}
.sheet-footer {
  padding: 16rpx 24rpx;
  border-top: 1rpx solid #E6ECE8;
}
.sheet-footer .primary,
.sheet-footer .secondary {
  width: 100%;
  padding: 18rpx;
  font-size: 27rpx;
}
.note-scroll {
  height: 52vh;
}
.note-content {
  padding-top: 18rpx;
}
.note-source-options,
.note-shortcuts,
.note-actions {
  gap: 10rpx;
}
.note-source-options .pill {
  border-radius: 999rpx;
}
.note-shortcuts {
  margin: 20rpx 0 12rpx;
}
.field.note-textarea {
  box-sizing: border-box;
  width: 100%;
  height: 244rpx;
  line-height: 1.55;
}
.note-feedback {
  margin-top: 8rpx;
  color: #2F855A;
  font-size: 24rpx;
  overflow-wrap: break-word;
}
.note-preview {
  padding: 16rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 18rpx;
  background: #FFFFFF;
  font-size: 25rpx;
  overflow-wrap: break-word;
}
.note-preview-heading {
  gap: 12rpx;
  margin-bottom: 12rpx;
}
.note-preview-title {
  min-width: 0;
}
.note-preview-heading .pill {
  flex-shrink: 0;
}
.note-preview-section {
  margin-top: 12rpx;
  padding-top: 12rpx;
  border-top: 1rpx solid #E6ECE8;
}
.note-step {
  margin-top: 6rpx;
}
.note-steps-toggle {
  color: #2F855A;
}
.note-actions {
  display: grid;
}
</style>
