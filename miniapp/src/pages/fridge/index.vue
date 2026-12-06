<template>
  <view :class="['page-wrap', 'fridge-page', { 'with-batch-bar': showBatchBar }]">
    <view class="card">
      <text class="section-title">
        {{ store.activeMenu ? `「${store.activeMenu.title}」共享冰箱` : '个人冰箱' }}
      </text>
      <text v-if="store.activeMenu" class="muted-text binding-members">
        {{ store.activeMenu.member_count }} 位成员共同编辑
      </text>
      <scroll-view v-if="store.menus.length > 1" scroll-x class="menu-switcher">
        <button
          v-for="menu in store.menus"
          :key="menu.id"
          :class="['menu-chip', { selected: menu.id === store.activeMenuId }]"
          :disabled="fridgeBusy"
          :aria-pressed="menu.id === store.activeMenuId"
          @tap="switchMenu(menu.id)"
        >{{ menu.title }}</button>
      </scroll-view>
      <view class="inventory-stats">
        <view class="inventory-stat">
          <text class="stat-value">{{ store.fridgeItems.length }}</text>
          <text class="stat-label">存货总数</text>
        </view>
        <view :class="['inventory-stat', { 'expiring-stat': urgentItems.length > 0 }]">
          <text class="stat-value">{{ urgentItems.length }}</text>
          <text class="stat-label">临期/过期</text>
        </view>
        <view class="inventory-stat">
          <text class="stat-value">{{ categoryCount }}</text>
          <text class="stat-label">食材类别</text>
        </view>
      </view>
      <view v-if="urgentItems.length > 0" class="urgent-strip">
        <text class="urgent-count">临期/过期 {{ urgentItems.length }} 件</text>
        <text class="urgent-names">{{ urgentPreview }}</text>
        <button class="urgent-action" :disabled="actionsDisabled" @tap="goCookWithFridge">去清仓排菜 ›</button>
      </view>
    </view>

    <view class="card">
      <view class="input-row">
        <input
          v-model="quickText"
          class="text-in"
          placeholder="食材和数量，如 番茄 3 个"
          aria-label="录入食材和数量"
          :maxlength="500"
          :disabled="fridgeBusy"
          confirm-type="done"
          @confirm="onSubmitText('quick')"
        />
        <button class="btn-add" :disabled="fridgeBusy || !quickText.trim()" @tap="onSubmitText('quick')">放入</button>
      </view>

      <view class="quick-tools">
        <button
          v-for="tool in quickTools"
          :key="tool.key"
          :class="['tool-button', { selected: activeTool === tool.key }]"
          :aria-expanded="activeTool === tool.key"
          :disabled="tool.key === 'ideas' && !store.fridgeItems.length"
          @tap="activeTool = activeTool === tool.key ? null : tool.key"
        >
          {{ tool.label }}<text v-if="tool.key === 'batch' && selectedNames.length"> {{ selectedNames.length }}</text>
          <text class="tool-caret" aria-hidden="true">{{ activeTool === tool.key ? '▴' : '▾' }}</text>
        </button>
      </view>

      <view v-if="activeTool === 'photo'" class="tool-panel">
        <text class="muted-text block">选定照片后会上传用于识别食材，可能由视觉模型服务处理。请只拍食材。</text>
        <button
          class="soft-button"
          :disabled="actionsDisabled"
          :loading="store.aiLoading && !creatingRecipe"
          @tap="onTakePhoto"
        >{{ store.aiLoading && !creatingRecipe ? '识别中…' : '选择照片并识别' }}</button>
      </view>

      <view v-else-if="activeTool === 'batch'" class="tool-panel">
        <text class="preset-heading">文本批量入库</text>
        <textarea
          v-model="batchText"
          class="batch-text"
          placeholder="每行一种食材，如 番茄 3 个"
          aria-label="批量录入食材和数量"
          :maxlength="500"
          :disabled="fridgeBusy"
        />
        <button class="soft-button" :disabled="fridgeBusy || !batchText.trim()" @tap="onSubmitText('batch')">提交文本</button>
        <text id="fridge-batch-presets" class="preset-heading preset-title">批量快录常备菜</text>
        <view v-for="group in presetGroups" :key="group.label" class="preset-group">
          <text class="muted-text block">{{ group.label }}</text>
          <view class="preset-grid">
            <button
              v-for="preset in group.items"
              :key="preset.name"
              :class="['preset-chip', { selected: selectedNames.includes(preset.name) }]"
              :aria-pressed="selectedNames.includes(preset.name)"
              :disabled="fridgeBusy"
              @tap="togglePreset(preset.name)"
            >
              <text class="preset-name">{{ selectedNames.includes(preset.name) ? '✓ ' : '' }}{{ preset.name }}</text>
              <text class="preset-details">
                {{ preset.amount }}{{ preset.unit }} · {{ preset.category === '熟食冷冻' ? '冷冻' : '' }}{{ preset.shelf_life_days }}天
              </text>
            </button>
          </view>
        </view>
      </view>

      <view v-else-if="activeTool === 'ideas' && store.fridgeItems.length" class="tool-panel">
        <text v-if="expiringNames.length" class="rescue-note block">临期食材 · {{ expiringPreview }}</text>
        <view class="row-wrap">
          <button
            class="soft-button"
            :disabled="actionsDisabled"
            :loading="store.loading && store.fridgeOnly"
            @tap="goCookWithFridge"
          >{{ expiringNames.length ? '优先消耗临期食材' : '用冰箱排菜' }}</button>
          <button
            class="soft-button"
            :disabled="actionsDisabled"
            :loading="creatingRecipe"
            @tap="onCreateRecipe"
          >{{ creatingRecipe ? '正在创编…' : 'AI 创编新菜' }}</button>
        </view>
      </view>
    </view>

    <view class="card">
      <view class="list-head">
        <text class="section-title">冰箱存货</text>
        <text class="muted-text">按保鲜天数排序</text>
      </view>
      <view class="freshness-filters" aria-label="按保鲜状态筛选">
        <button
          v-for="filter in freshnessFilters"
          :key="filter.key"
          :class="['filter-chip', { selected: activeFilter === filter.key }]"
          :aria-pressed="activeFilter === filter.key"
          @tap="activeFilter = filter.key"
        >{{ filter.label }}</button>
      </view>
      <view v-if="!visibleItems.length" class="empty">
        <text class="block">{{ store.fridgeItems.length ? '这个状态下没有食材' : '冰箱还是空的，先放入几样食材吧。' }}</text>
        <button
          v-if="!store.fridgeItems.length"
          class="soft-button empty-action"
          :aria-expanded="activeTool === 'batch'"
          @tap="openBatchPresets"
        >✨ 快录常备食材</button>
      </view>

      <view v-for="item in visibleItems" :key="item.id" class="fridge-item">
        <view class="item-heading">
          <view class="name-line">
            <text class="item-name">{{ item.name }}</text>
            <text class="item-qty">{{ item.amount }}{{ item.unit }}</text>
          </view>
          <text :class="['freshness-badge', item.freshness]">{{ freshnessLabel(item) }}</text>
        </view>
        <view class="item-meta">
          <text>{{ item.days_stored === 0 ? '今天存入' : `已存 ${item.days_stored} 天 · ${item.stored_at}` }}</text>
          <text v-if="item.added_by_name">经手人 {{ item.added_by_name }}</text>
        </view>
        <view class="item-controls">
          <view class="quantity-controls">
            <button
              class="quantity-button"
              :aria-label="`减少 ${item.name} 1${item.unit}`"
              :disabled="fridgeBusy || item.amount <= 1 || editingId === item.id"
              @tap="adjustAmount(item, -1)"
            >−</button>
            <button
              class="quantity-button"
              :aria-label="`增加 ${item.name} 1${item.unit}`"
              :disabled="fridgeBusy || editingId === item.id"
              @tap="adjustAmount(item, 1)"
            >+</button>
          </view>
          <button
            class="item-button"
            :disabled="fridgeBusy || item.shelf_life_days >= maxShelfLife"
            @tap="extendShelfLife(item)"
          >{{ item.shelf_life_days >= maxShelfLife ? '已达续期上限' : `续期 +${extensionDays(item)} 天` }}</button>
          <button class="item-button" :disabled="fridgeBusy" @tap="startEdit(item)">编辑</button>
          <button class="item-button remove-button" :aria-label="`用完并移除 ${item.name}`" :disabled="fridgeBusy" @tap="removeItem(item.id)">用完</button>
        </view>
        <view v-if="editingId === item.id" class="item-editor">
          <view class="editor-field">
            <text>数量</text>
            <input v-model="editAmount" class="editor-input" type="digit" aria-label="数量" :disabled="fridgeBusy" />
          </view>
          <view class="editor-field">
            <text>单位</text>
            <input v-model="editUnit" class="editor-input" aria-label="单位" :maxlength="10" :disabled="fridgeBusy" />
          </view>
          <view class="item-controls">
            <button class="item-button edit-btn" :disabled="fridgeBusy" @tap="saveEdit(item.id)">保存</button>
            <button class="item-button" :disabled="fridgeBusy" @tap="editingId = null">取消</button>
          </view>
        </view>
      </view>
    </view>

    <view v-if="showBatchBar" class="batch-bar">
      <button
        class="batch-submit"
        :disabled="fridgeBusy"
        :loading="fridgeWrite === 'batch'"
        @tap="submitBatch"
      >{{ fridgeWrite === 'batch' ? '正在入库…' : `已选 ${selectedNames.length} 样 · 一键入冰箱` }}</button>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { onShow } from '@dcloudio/uni-app'
import { useMealStore } from '@/stores/mealStore'
import type { FridgeItem, FridgeItemCreate } from '@/types/api'

type FreshnessFilter = 'all' | FridgeItem['freshness']
type QuickTool = 'photo' | 'batch' | 'ideas'
type FridgePreset = Required<Pick<FridgeItemCreate, 'name' | 'amount' | 'unit' | 'shelf_life_days'>>
  & Pick<FridgeItemCreate, 'category'>

const maxShelfLife = 180
const freshnessFilters: { key: FreshnessFilter; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'urgent', label: '临期或过期' },
  { key: 'soon', label: '尽快吃' },
  { key: 'fresh', label: '新鲜' },
]
const quickTools: { key: QuickTool; label: string }[] = [
  { key: 'photo', label: '拍照入库' },
  { key: 'batch', label: '批量入库' },
  { key: 'ideas', label: '清冰箱想菜' },
]

const presetGroups: { label: string; items: FridgePreset[] }[] = [
  {
    label: '🥦 蔬菜',
    items: [
      { name: '番茄', amount: 3, unit: '个', shelf_life_days: 5 },
      { name: '生菜', amount: 300, unit: 'g', shelf_life_days: 3 },
      { name: '土豆', amount: 500, unit: 'g', shelf_life_days: 14 },
      { name: '黄瓜', amount: 2, unit: '根', shelf_life_days: 5 },
      { name: '胡萝卜', amount: 300, unit: 'g', shelf_life_days: 10 },
      { name: '西兰花', amount: 300, unit: 'g', shelf_life_days: 5 },
      { name: '青椒', amount: 200, unit: 'g', shelf_life_days: 5 },
      { name: '包菜', amount: 500, unit: 'g', shelf_life_days: 7 },
    ],
  },
  {
    label: '🥩 肉禽蛋',
    items: [
      { name: '鸡蛋', amount: 6, unit: '个', shelf_life_days: 14 },
      { name: '五花肉', amount: 400, unit: 'g', shelf_life_days: 3 },
      { name: '鸡胸肉', amount: 300, unit: 'g', shelf_life_days: 3 },
      { name: '鸡腿', amount: 400, unit: 'g', shelf_life_days: 3 },
      { name: '排骨', amount: 500, unit: 'g', shelf_life_days: 3 },
      { name: '猪肉末', amount: 250, unit: 'g', shelf_life_days: 2 },
      { name: '肥牛卷', amount: 300, unit: 'g', shelf_life_days: 30, category: '熟食冷冻' },
    ],
  },
  {
    label: '🧈 豆菌菇',
    items: [
      { name: '嫩豆腐', amount: 1, unit: '盒', shelf_life_days: 3 },
      { name: '豆干', amount: 200, unit: 'g', shelf_life_days: 4 },
      { name: '豆芽', amount: 250, unit: 'g', shelf_life_days: 2 },
      { name: '香菇', amount: 150, unit: 'g', shelf_life_days: 5 },
      { name: '杏鲍菇', amount: 200, unit: 'g', shelf_life_days: 5 },
      { name: '金针菇', amount: 150, unit: 'g', shelf_life_days: 4 },
    ],
  },
  {
    label: '🦐 水产海鲜',
    items: [
      { name: '基围虾', amount: 300, unit: 'g', shelf_life_days: 2 },
      { name: '鲫鱼', amount: 400, unit: 'g', shelf_life_days: 2 },
      { name: '鲈鱼', amount: 500, unit: 'g', shelf_life_days: 2 },
      { name: '花蛤', amount: 500, unit: 'g', shelf_life_days: 2 },
      { name: '虾仁', amount: 250, unit: 'g', shelf_life_days: 30, category: '熟食冷冻' },
    ],
  },
]

const store = useMealStore()
const quickText = ref('')
const batchText = ref('')
const creatingRecipe = ref(false)
const switchingMenu = ref(false)
const editingId = ref<number | null>(null)
const editAmount = ref('')
const editUnit = ref('')
const fridgeWrite = ref<'batch' | 'item' | null>(null)
const activeFilter = ref<FreshnessFilter>('all')
const activeTool = ref<QuickTool | null>(null)
const selectedNames = ref<string[]>([])
const showBatchBar = computed(() => activeTool.value === 'batch' && selectedNames.value.length > 0)
const fridgeBusy = computed(() => switchingMenu.value || fridgeWrite.value !== null || store.loading || store.aiLoading)
const actionsDisabled = computed(() => fridgeBusy.value || creatingRecipe.value || store.locating)
const categoryCount = computed(() => new Set(store.fridgeItems.map((item) => item.category)).size)
const urgentItems = computed(() => store.fridgeItems.filter((item) => item.freshness === 'urgent'))
const urgentPreview = computed(() => urgentItems.value.slice(0, 2).map((item) => item.name).join('、'))
const visibleItems = computed(() => {
  const filter = activeFilter.value
  if (filter === 'all') return store.fridgeItems
  if (filter === 'urgent') return urgentItems.value
  return store.fridgeItems.filter((item) => item.freshness === filter)
})
const expiringNames = computed(() => [...new Set(urgentItems.value
  .filter((item) => item.days_left >= 0)
  .map((item) => item.name))])
const expiringPreview = computed(() => {
  const names = expiringNames.value
  const preview = names.slice(0, 3).join('、')
  return names.length > 3 ? `${preview}等` : preview
})

onShow(async () => {
  if (fridgeWrite.value) return
  if (!store.activeMenu) {
    await store.bootstrap()
    return
  }
  await store.loadMenus(true)
  await store.refreshActiveMenu(true)
})

watch(() => store.activeMenuId, () => {
  editingId.value = null
  quickText.value = ''
  batchText.value = ''
  selectedNames.value = []
  activeTool.value = null
  activeFilter.value = 'all'
})

async function switchMenu(menuId: string) {
  if (fridgeBusy.value || menuId === store.activeMenuId) return
  switchingMenu.value = true
  try {
    await store.selectMenu(menuId)
  } finally {
    switchingMenu.value = false
  }
}

function freshnessLabel(item: FridgeItem): string {
  if (item.days_left < 0) return `已过期 ${-item.days_left} 天`
  if (item.days_left === 0) return '今天到期'
  return `约剩 ${item.days_left} 天`
}

async function onSubmitText(source: 'quick' | 'batch') {
  const draft = source === 'quick' ? quickText : batchText
  const text = draft.value
  if (fridgeBusy.value || !text.trim()) return
  const menuId = store.activeMenuId
  fridgeWrite.value = 'item'
  try {
    if (await store.addFridgeQuickText(text) && menuId === store.activeMenuId && draft.value === text) {
      draft.value = ''
      activeFilter.value = 'all'
      if (source === 'batch' && activeTool.value === 'batch' && !selectedNames.value.length) activeTool.value = null
    }
  } finally {
    fridgeWrite.value = null
  }
}

async function openBatchPresets() {
  activeTool.value = 'batch'
  await nextTick()
  uni.pageScrollTo({ selector: '#fridge-batch-presets', duration: 200 })
}

function togglePreset(name: string) {
  if (fridgeBusy.value) return
  selectedNames.value = selectedNames.value.includes(name)
    ? selectedNames.value.filter((selected) => selected !== name)
    : [...selectedNames.value, name]
}

async function submitBatch() {
  if (fridgeBusy.value || !selectedNames.value.length) return
  const items = presetGroups.flatMap((group) => group.items).filter((item) => selectedNames.value.includes(item.name))
  const menuId = store.activeMenuId
  let added = 0
  fridgeWrite.value = 'batch'
  try {
    try {
      const result = await store.addFridgeBatch(items)
      added = result.added.length
    } catch (error) {
      if (!(error instanceof Error) || !['Not Found', '接口请求异常 (404)'].includes(error.message)) throw error
      for (const item of items) {
        if (store.activeMenuId !== menuId || !await store.addFridgeSingle(item)) break
        added++
      }
    }
    if (!added) return
    if (store.activeMenuId === menuId) {
      selectedNames.value = items.slice(added).map((item) => item.name)
      activeFilter.value = 'all'
      if (added === items.length && activeTool.value === 'batch') activeTool.value = null
    }
    uni.showToast(added === items.length
      ? { title: `已放入 ${added} 样食材`, icon: 'success' }
      : { title: `已放入 ${added} 样，其余可重试`, icon: 'none' })
  } catch (error) {
    uni.showToast({ title: error instanceof Error ? error.message : '批量入库失败', icon: 'none' })
  } finally {
    fridgeWrite.value = null
  }
}

function startEdit(item: FridgeItem) {
  if (fridgeBusy.value) return
  editingId.value = item.id
  editAmount.value = String(item.amount)
  editUnit.value = item.unit
}

async function adjustAmount(item: FridgeItem, delta: -1 | 1) {
  if (fridgeBusy.value || editingId.value === item.id || item.amount + delta <= 0) return
  // Keep fractional stock legible after decimal arithmetic.
  const amount = Number((item.amount + delta).toPrecision(15))
  fridgeWrite.value = 'item'
  try {
    await store.updateFridgeItem(item.id, { amount })
  } finally {
    fridgeWrite.value = null
  }
}

async function saveEdit(id: number) {
  if (fridgeBusy.value || editingId.value !== id) return
  const amount = Number(editAmount.value)
  if (!editAmount.value.trim() || !Number.isFinite(amount) || amount < 0) {
    uni.showToast({ title: '请输入有效数量', icon: 'none' })
    return
  }
  fridgeWrite.value = 'item'
  try {
    if (await store.updateFridgeItem(id, { amount, unit: editUnit.value.trim() })) editingId.value = null
  } finally {
    fridgeWrite.value = null
  }
}

function extensionDays(item: FridgeItem): number {
  return Math.max(0, Math.min(3, maxShelfLife - item.shelf_life_days))
}

async function extendShelfLife(item: FridgeItem) {
  const days = extensionDays(item)
  if (fridgeBusy.value || !days) return
  fridgeWrite.value = 'item'
  try {
    if (await store.updateFridgeItem(item.id, { shelf_life_days: item.shelf_life_days + days })) {
      uni.showToast({ title: `已续期 ${days} 天`, icon: 'success' })
    }
  } finally {
    fridgeWrite.value = null
  }
}

async function removeItem(id: number) {
  if (fridgeBusy.value) return
  if (editingId.value === id) editingId.value = null
  fridgeWrite.value = 'item'
  try {
    await store.removeFridgeItem(id)
  } finally {
    fridgeWrite.value = null
  }
}

function onTakePhoto() {
  if (actionsDisabled.value) return
  const menuId = store.activeMenuId
  uni.chooseImage({
    count: 1,
    sizeType: ['compressed'],
    sourceType: ['camera', 'album'],
    success: ({ tempFilePaths }) => {
      if (menuId !== store.activeMenuId || actionsDisabled.value) return
      // #ifdef MP-WEIXIN
      uni.getFileSystemManager().readFile({
        filePath: tempFilePaths[0],
        encoding: 'base64',
        success: ({ data }) => {
          if (menuId === store.activeMenuId && !actionsDisabled.value && typeof data === 'string') {
            void store.scanFridgePhoto(data)
          }
        },
        fail: () => uni.showToast({ title: '照片读取失败', icon: 'none' }),
      })
      // #endif
      // #ifndef MP-WEIXIN
      void store.scanFridgePhoto()
      // #endif
    },
  })
}

async function goCookWithFridge() {
  if (actionsDisabled.value) return
  if (await store.recommendFromFridge()) {
    uni.switchTab({
      url: '/pages/index/index',
      fail: () => uni.showToast({ title: '排菜已完成，请打开菜单页', icon: 'none' }),
    })
  }
}

async function onCreateRecipe() {
  if (actionsDisabled.value) return
  creatingRecipe.value = true
  try {
    await store.createFridgeRecipe('家常快手', true)
    uni.switchTab({ url: '/pages/index/index' })
  } finally {
    creatingRecipe.value = false
  }
}
</script>

<style scoped>
.fridge-page {
  min-height: 100vh;
  box-sizing: border-box;
  padding-bottom: calc(36rpx + env(safe-area-inset-bottom));
  background: #F5F7F6;
}
.fridge-page.with-batch-bar {
  padding-bottom: calc(148rpx + env(safe-area-inset-bottom));
}
.fridge-page .card { padding: 22rpx 24rpx; margin-bottom: 18rpx; }
.fridge-page button { margin: 0; line-height: 1.4; }
.fridge-page button::after { border: 0; }
.fridge-page button[disabled] { opacity: 0.55; }
.block, .binding-members { display: block; }
.binding-members { margin-top: 4rpx; }
.menu-switcher { width: 100%; margin-top: 12rpx; white-space: nowrap; }
.fridge-page .menu-chip {
  display: inline-block;
  max-width: 80%;
  margin-right: 10rpx;
  padding: 10rpx 18rpx;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: middle;
}
.inventory-stats { display: flex; gap: 10rpx; margin-top: 16rpx; }
.inventory-stat {
  flex: 1;
  min-width: 0;
  padding: 10rpx 4rpx;
  border-radius: 18rpx;
  background: #F2FBF5;
  text-align: center;
}
.stat-value, .stat-label { display: block; }
.stat-value { color: #2F855A; font-size: 35rpx; font-weight: 700; line-height: 1.25; }
.stat-label { color: #64748B; font-size: 23rpx; }
.expiring-stat, .freshness-badge.urgent, .freshness-badge.soon {
  background: #FFF4E4;
  color: #924A06;
}
.expiring-stat .stat-value { color: #D97706; }
.expiring-stat .stat-label { color: #924A06; }
.urgent-strip {
  display: flex;
  align-items: center;
  gap: 10rpx;
  margin-top: 12rpx;
  padding: 0 10rpx 0 14rpx;
  border-radius: 14rpx;
  background: #EDF7F0;
  color: #1E293B;
  font-size: 23rpx;
  white-space: nowrap;
}
.urgent-names {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: #64748B;
  text-overflow: ellipsis;
}
.urgent-count, .urgent-action { flex-shrink: 0; }
.urgent-action { padding: 12rpx 4rpx; background: transparent; color: #2F855A; font-size: 24rpx; font-weight: 600; }
.input-row, .quick-tools, .list-head, .freshness-filters,
.item-heading, .name-line, .item-controls, .quantity-controls, .item-editor {
  display: flex;
  align-items: center;
  gap: 12rpx;
}
.text-in, .batch-text, .editor-input {
  box-sizing: border-box;
  padding: 12rpx 16rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 14rpx;
  background: #F5F7F6;
  color: #1E293B;
  font-size: 26rpx;
}
.text-in { flex: 1; min-width: 0; height: 70rpx; }
.btn-add, .batch-submit {
  border-radius: 999rpx;
  background: #2F855A;
  color: #FFFFFF;
  font-size: 27rpx;
  font-weight: 700;
}
.btn-add { flex-shrink: 0; padding: 16rpx 24rpx; }
.quick-tools { margin-top: 12rpx; }
.tool-button, .filter-chip { flex: 1; min-width: 0; padding: 10rpx 4rpx; }
.menu-chip, .tool-button, .filter-chip, .soft-button {
  border-radius: 999rpx;
  background: #EFF5F1;
  color: #475569;
  font-size: 24rpx;
}
.tool-button.selected, .filter-chip.selected, .menu-chip.selected, .preset-chip.selected {
  background: #DCF3E4;
  color: #226C47;
  font-weight: 700;
}
.tool-caret { margin-left: 4rpx; color: #64748B; }
.tool-panel { margin-top: 16rpx; padding-top: 16rpx; border-top: 1rpx solid #E6ECE8; }
.batch-text { width: 100%; height: 130rpx; margin-bottom: 10rpx; }
.soft-button { padding: 12rpx 20rpx; color: #226C47; font-weight: 600; }
.tool-panel > .muted-text { margin-bottom: 10rpx; }
.rescue-note { margin-bottom: 10rpx; color: #924A06; font-size: 24rpx; }
.preset-group, .preset-title { margin-top: 16rpx; }
.preset-heading { display: block; margin-bottom: 8rpx; font-size: 26rpx; font-weight: 600; }
.preset-grid { display: flex; flex-wrap: wrap; gap: 12rpx; margin-top: 8rpx; }
.preset-chip {
  box-sizing: border-box;
  width: calc(33.333% - 8rpx);
  min-height: 88rpx;
  padding: 10rpx 6rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 16rpx;
  background: #F5F7F6;
  color: #1E293B;
}
.preset-chip.selected { border-color: #BFE4CD; }
.preset-name { display: block; font-size: 25rpx; font-weight: 700; }
.preset-details { display: block; margin-top: 2rpx; font-size: 22rpx; }
.batch-bar {
  position: fixed;
  z-index: 5;
  right: 0;
  bottom: 0;
  left: 0;
  padding: 14rpx 24rpx calc(14rpx + env(safe-area-inset-bottom));
  border-top: 1rpx solid #E6ECE8;
  background: #FFFFFF;
  box-shadow: 0 -4rpx 16rpx rgba(30, 41, 59, 0.04);
}
.fridge-page .batch-submit { max-width: 750rpx; margin: 0 auto; padding: 18rpx 20rpx; }
.list-head, .item-heading { justify-content: space-between; }
.freshness-filters { margin: 12rpx 0 14rpx; }
.empty { padding: 24rpx 0; color: #64748B; font-size: 25rpx; text-align: center; }
.fridge-page .empty-action { margin: 12rpx auto 0; color: #2F855A; }
.fridge-item { padding: 16rpx 0; border-top: 1rpx solid #E6ECE8; }
.fridge-item:last-child { padding-bottom: 0; }
.item-heading { align-items: flex-start; }
.name-line { flex-wrap: wrap; min-width: 0; gap: 2rpx 12rpx; overflow-wrap: break-word; }
.item-name { font-size: 29rpx; font-weight: 700; }
.item-qty { color: #475569; font-size: 26rpx; }
.freshness-badge {
  flex-shrink: 0;
  padding: 4rpx 12rpx;
  border-radius: 999rpx;
  background: #F2FBF5;
  color: #226C47;
  font-size: 22rpx;
  white-space: nowrap;
}
.item-meta { display: flex; flex-wrap: wrap; gap: 2rpx 12rpx; color: #64748B; font-size: 22rpx; }
.item-controls { flex-wrap: wrap; gap: 4rpx 8rpx; margin-top: 8rpx; }
.quantity-controls { gap: 0; overflow: hidden; border-radius: 14rpx; background: #EFF5F1; }
.quantity-button, .item-button { min-height: 54rpx; padding: 8rpx 14rpx; font-size: 24rpx; }
.quantity-button {
  min-width: 60rpx;
  border-radius: 0;
  background: transparent;
  color: #226C47;
  font-size: 28rpx;
  font-weight: 600;
}
.quantity-button + .quantity-button { border-left: 1rpx solid #E6ECE8; }
.item-button { border-radius: 14rpx; background: transparent; color: #226C47; }
.remove-button { color: #475569; }
.item-editor { flex-wrap: wrap; align-items: flex-end; margin-top: 12rpx; }
.item-editor .item-controls { margin-top: 0; }
.editor-field { flex: 1; min-width: 110rpx; color: #64748B; font-size: 24rpx; }
.editor-input { width: 100%; height: 56rpx; }
.edit-btn { background: #EFF5F1; }
</style>
