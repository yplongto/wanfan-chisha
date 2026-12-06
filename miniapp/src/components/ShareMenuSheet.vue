<template>
  <view v-if="open" class="share-layer">
    <view class="share-backdrop" @tap="closeShare" @touchmove.stop.prevent />
    <view class="share-panel">
      <view class="share-heading">
        <text class="section-title">📤 分享菜单</text>
        <button class="share-close" aria-label="关闭分享菜单" @tap="closeShare">×</button>
      </view>
      <view class="share-summary muted-text">
        <text v-if="summaryNames" class="share-summary-names">{{ summaryNames }}</text>
        <text>{{ summaryCount }} · {{ servings }}人份</text>
      </view>
      <text v-if="privateDishCount" class="share-private-hint">
        含 {{ privateDishCount }} 道个人私房菜，直接发微信卡片好友暂无法一键采纳，推荐发菜单图或点菜单协同邀请
      </text>

      <!-- #ifdef MP-WEIXIN -->
      <button open-type="share" class="share-wechat-btn">💬 转发菜单给微信好友</button>
      <!-- #endif -->

      <view class="share-tabs" aria-label="分享文案版式">
        <button
          v-for="tab in tabs"
          :key="tab.id"
          :class="{ 'share-tab-selected': format === tab.id }"
          :aria-pressed="format === tab.id"
          @tap="format = tab.id"
        >{{ tab.label }}</button>
      </view>
      <scroll-view scroll-y class="share-preview" :scroll-top="previewScrollTop" aria-label="分享文案预览" @scroll="onPreviewScroll">
        <text class="preview-text" selectable>{{ preview }}</text>
      </scroll-view>
      <button v-if="format === 'shopping' && !shoppingReady && !shoppingLoading" class="share-retry" @tap="emit('retryShopping')">重试核算</button>

      <view v-if="inviteCode" class="share-invite">
        <text>一起点菜邀请码 · {{ inviteCode }}</text>
        <button :disabled="copying" @tap="copyText(inviteCode, '邀请码已复制')">复制</button>
      </view>
      <view class="share-actions">
        <button class="share-copy" :disabled="copyDisabled" @tap="copyMenu">📋 一键复制发微信</button>
        <button class="poster-generate" :disabled="!hasPosterDishes || generatingPoster" @tap="generatePoster">
          {{ generatingPoster ? '生成中…' : '🖼️ 生成菜单图' }}
        </button>
      </view>
    </view>

    <!-- #ifdef MP-WEIXIN -->
    <canvas
      type="2d"
      id="shareMenuPosterCanvas"
      canvas-id="shareMenuPosterCanvas"
      class="poster-canvas"
      :style="{ width: posterCssWidth + 'px', height: posterCssHeight + 'px' }"
    />
    <view v-if="posterPath" class="poster-layer">
      <view class="share-backdrop" @tap="setPosterPath('')" @touchmove.stop.prevent />
      <view class="poster-panel">
        <view class="share-heading">
          <text class="section-title">菜单图片</text>
          <button class="share-close" aria-label="关闭菜单图片" @tap="setPosterPath('')">×</button>
        </view>
        <image :src="posterPath" mode="widthFix" class="poster-image" :style="{ width: posterPreviewWidth }" />
        <view class="share-actions">
          <button class="share-copy" :disabled="savingPoster" @tap="savePoster">💾 保存到相册</button>
          <button class="poster-generate" @tap="previewPoster">👁 全屏预览/长按转发</button>
        </view>
      </view>
    </view>
    <!-- #endif -->
  </view>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
// #ifdef MP-WEIXIN
import { getCurrentInstance, onScopeDispose } from 'vue'
// #endif
import { useMealStore } from '@/stores/mealStore'
import type { DailyMealPlan, PlanMode, PlannedDish, ScaledIngredient } from '@/types/api'

defineOptions({ options: { virtualHost: true } })

type ShoppingItem = { name: string; amount: number; unit: string }

const props = defineProps<{
  open: boolean
  menuTitle: string
  servings: number
  mode: PlanMode
  dishes: PlannedDish[]
  estimatedTotal: number
  cheapestPlatformName?: string
  inviteCode?: string | null
  days?: DailyMealPlan[]
  shoppingItems: ShoppingItem[]
  shoppingReady: boolean
  shoppingLoading: boolean
}>()
const emit = defineEmits<{ close: []; shoppingChange: [selected: boolean]; retryShopping: [] }>()
const store = useMealStore()

const tabs = [
  { id: 'recipe', label: '🍽️ 菜单+配比' },
  { id: 'shopping', label: '🛒 菜单+买菜' },
] as const
const format = ref<(typeof tabs)[number]['id']>('recipe')
const copying = ref(false)
const copyDisabled = computed(() => copying.value || (format.value === 'shopping' && (!props.shoppingReady || props.shoppingLoading)))
const previewScrollTop = ref(0)
const generatingPoster = ref(false)
let currentPreviewScroll = 0

// #ifdef MP-WEIXIN
const posterComponent = getCurrentInstance()?.proxy
const posterCssWidth = 375
const posterCssHeight = ref(1)
const posterListTop = 118
const posterRowHeight = 52
const posterDayHeight = 78
const posterOverflowHeight = 24
const posterFooterHeight = 76
const posterPath = ref('')
const posterPreviewWidth = ref('')
const savingPoster = ref(false)
let posterGeneration = 0

function setPosterPath(path: string): void {
  posterGeneration += 1
  posterPath.value = path
  generatingPoster.value = false
  savingPoster.value = false
}

watch(() => props.open, (open) => {
  if (!open) setPosterPath('')
}, { flush: 'sync' })
onScopeDispose(() => { ++posterGeneration })
// #endif

function closeShare(): void {
  // #ifdef MP-WEIXIN
  setPosterPath('')
  // #endif
  emit('close')
}

watch(() => props.open, (open) => {
  if (open) format.value = 'recipe'
  else emit('shoppingChange', false)
})
watch(format, (value) => {
  emit('shoppingChange', value === 'shopping')
  // 同一个 scroll-view 切换版式时回到预览开头。
  previewScrollTop.value = currentPreviewScroll
  void nextTick(() => { previewScrollTop.value = 0 })
})

function onPreviewScroll(event: { detail: { scrollTop: number } }): void {
  currentPreviewScroll = event.detail.scrollTop
}

const weeklyMealDays = computed(() => props.mode === 'weekly' && props.days?.length ? props.days : undefined)
const mealDays = computed(() => weeklyMealDays.value ?? [{ day_label: '', dishes: props.dishes }])
const hasPosterDishes = computed(() => weeklyMealDays.value?.some(({ dishes }) => dishes.length > 0) ?? props.dishes.length > 0)
// 这三道内置菜使用 priv_ 编号，好友仍可从公开菜谱库读取。
const publicPrivateRecipeIds = new Set(['priv_kelejichi', 'priv_huotuichaofan', 'priv_yumipaigutang'])
const privateDishCount = computed(() => {
  const ownIds = new Set(store.privateRecipes.map(({ id }) => id))
  const privateIds = new Set<string>()
  for (const { dishes } of mealDays.value) {
    for (const { recipe_id, source_type } of dishes) {
      if (!publicPrivateRecipeIds.has(recipe_id)
        && (recipe_id.startsWith('priv_') || source_type === 'private' || ownIds.has(recipe_id))) {
        privateIds.add(recipe_id)
      }
    }
  }
  return privateIds.size
})
// #ifdef MP-WEIXIN
const posterMenuSignature = computed(() => JSON.stringify([
  props.mode, props.servings, props.menuTitle, store.activeMenuId,
  weeklyMealDays.value?.map(({ day_index, day_label, dishes }) => [day_index, day_label, dishes.map(({ recipe_id }) => recipe_id)])
    ?? props.dishes.map(({ recipe_id }) => recipe_id),
]))
watch(posterMenuSignature, () => setPosterPath(''), { flush: 'sync' })
// #endif
const summaryNames = computed(() => props.dishes.slice(0, 2).map(({ name }) => name).join('、'))
const summaryCount = computed(() => {
  const count = props.dishes.length
  const prefix = count > 2 ? '等 ' : count ? '· ' : ''
  return `${prefix}${count} 道菜`
})

function isSeasoning(item: ScaledIngredient): boolean {
  return item.category === '厨房常备调料' || item.is_pantry_staple
}

function amountText(amount: number, unit: string): string {
  return `${Number(amount.toPrecision(6))}${unit}`
}

// 与配比页和菜谱详情的度量换算保持一致。
const volumeInMl: Record<string, number> = {
  ml: 1, '毫升': 1, l: 1000, '升': 1000,
  tbsp: 15, '汤勺': 15, '汤匙': 15, '大勺': 15, '大匙': 15,
  tsp: 5, '茶匙': 5, '小勺': 5, '小匙': 5,
}
const weightInGrams: Record<string, number> = {
  g: 1, '克': 1, kg: 1000, '千克': 1000, '公斤': 1000, '斤': 500, '两': 50,
}
const gramsPerTeaspoon: Record<string, number> = {
  '盐': 6, '食盐': 6, '食用盐': 6,
  '白糖': 4, '白砂糖': 4, '砂糖': 4,
}
const spoonFractions = [
  [0, ''], [1 / 8, '1/8'], [1 / 4, '1/4'], [1 / 3, '1/3'], [1 / 2, '半'],
  [2 / 3, '2/3'], [3 / 4, '3/4'], [1, ''],
] as const

function amountLabel(item: ScaledIngredient): string {
  const unit = item.unit.trim()
  if (item.scaled_amount <= 0 || unit === '适量' || unit === '少许') return unit === '少许' ? '少许' : '适量'
  const normalizedUnit = unit.toLowerCase()
  const volume = volumeInMl[normalizedUnit]
  if (volume) return `${Number((item.scaled_amount * volume).toPrecision(12))}ml`
  const weight = weightInGrams[normalizedUnit]
  if (weight) return `${Number((item.scaled_amount * weight).toPrecision(12))}g`
  return `${item.scaled_amount}${unit}`
}

function seasoningMeasure(item: ScaledIngredient): string {
  const unit = item.unit.trim().toLowerCase()
  const grams = item.scaled_amount * (weightInGrams[unit] ?? 0)
  const gramsPerSpoon = gramsPerTeaspoon[item.name]
  const ml = item.scaled_amount * (volumeInMl[unit] ?? 0) + (gramsPerSpoon ? grams / gramsPerSpoon * 5 : 0)
  if (ml <= 0) return ''

  const tablespoons = ml >= 7.5
  const spoons = ml / (tablespoons ? 15 : 5)
  if (spoons < 1 / 16) return '少许'

  const whole = Math.floor(spoons)
  const remainder = spoons - whole
  const [fraction, label] = spoonFractions.reduce((closest, candidate) => (
    Math.abs(candidate[0] - remainder) < Math.abs(closest[0] - remainder) ? candidate : closest
  ))
  const count = whole + Number(fraction === 1)
  const spoon = tablespoons ? '勺' : '小勺'
  if (count && label === '半') return `约${count}${spoon}半`
  const quantity = count ? (label ? `${count}又${label}` : String(count)) : label
  return `约${quantity || '1/8'}${spoon}`
}

function ingredientText(ingredients: ScaledIngredient[], withSpoons = false): string {
  return ingredients.map((item) => {
    const spoon = withSpoons ? seasoningMeasure(item) : ''
    return `${item.name} ${amountLabel(item)}${spoon ? `（${spoon}）` : ''}${item.is_optional ? '（可选）' : ''}`
  }).join('、') || '—'
}

function recipeText(dish: PlannedDish): string {
  const tip = (dish.tips || dish.family_tip || dish.wok_warning)?.trim().split(/[。！？\r\n]/, 1)[0]
  const readyPack = dish.use_ready_to_cook && dish.ready_to_cook
  return [
    dish.name,
    `🥬 主料：${readyPack ? readyPack.sku_keyword + '（按包装说明烹制）' : ingredientText(dish.ingredients.filter((item) => !isSeasoning(item)))}`,
    `🧂 调料配比：${readyPack ? '按包装说明' : ingredientText(dish.ingredients.filter(isSeasoning), true)}`,
    tip ? `💡 窍门：${tip}` : '',
  ].filter(Boolean).join('\n')
}

const preview = computed(() => {
  const heading = `【${props.menuTitle}】\n${props.servings} 人份`
  const days = mealDays.value
  if (format.value === 'recipe') {
    const recipes = days.map(({ day_label, dishes }) => [
      day_label,
      dishes.length ? dishes.map(recipeText).join('\n\n') : '暂无菜品',
    ].filter(Boolean).join('\n'))
    return [heading, ...recipes].join('\n\n')
  }

  const menu = days.map(({ day_label, dishes }) => {
    const names = dishes.map(({ name }) => name).join('、') || '暂无菜品'
    return day_label ? `${day_label} · ${names}` : names
  }).join('\n')
  if (props.shoppingLoading || !props.shoppingReady) {
    const status = props.shoppingLoading ? '正在核算扣除冰箱后的待购清单…' : '待购清单暂不可用，请重试'
    return [heading, menu, status].join('\n\n')
  }
  const items = props.shoppingItems.map(({ name, amount, unit }) => `□ ${name} ${amountText(amount, unit)}`)
  const price = `¥${Number(props.estimatedTotal.toFixed(2))}`
  const estimate = props.cheapestPlatformName ? `最省预估 ${price} · ${props.cheapestPlatformName}` : `参考预估 ${price}`
  return [heading, menu, ['🛒 待购主料', ...(items.length ? items : ['暂无待购主料'])].join('\n'), estimate].join('\n\n')
})

function copyMenu(): void {
  if (!copyDisabled.value) copyText(preview.value, '菜单已复制')
}

function copyText(data: string, title: string): void {
  if (!data || copying.value) return
  copying.value = true
  uni.setClipboardData({
    data,
    showToast: false,
    success: () => uni.showToast({ title, icon: 'success' }),
    fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
    complete: () => { copying.value = false },
  })
}

async function generatePoster(): Promise<void> {
  if (!props.open || !hasPosterDishes.value || generatingPoster.value) return
  // #ifndef MP-WEIXIN
  uni.showToast({ title: '请在微信小程序中保存菜单图片', icon: 'none' })
  // #endif
  // #ifdef MP-WEIXIN
  const generation = posterGeneration
  const signature = posterMenuSignature.value
  const week = weeklyMealDays.value
  const isActive = () => props.open && generation === posterGeneration && signature === posterMenuSignature.value
  generatingPoster.value = true
  try {
    const days = week?.slice(0, 7)
    const totalDishes = week?.reduce((total, day) => total + day.dishes.length, 0) ?? props.dishes.length
    const dishes = days ? [] : props.dishes.slice(0, 6)
    const width = posterCssWidth
    const listHeight = days ? days.length * posterDayHeight
      : dishes.length * posterRowHeight + (totalDishes > dishes.length ? posterOverflowHeight : 0)
    const height = posterListTop + listHeight + posterFooterHeight
    posterCssHeight.value = height
    await nextTick()
    if (!isActive()) return

    const canvas = await new Promise<HTMLCanvasElement>((resolve, reject) => {
      uni.createSelectorQuery().in(posterComponent).select('#shareMenuPosterCanvas')
        .node((result) => {
          if (result?.node) resolve(result.node)
          else reject(new Error('未找到菜单画布'))
        }).exec()
    })
    if (!isActive() || !hasPosterDishes.value) return
    drawPoster(canvas, width, height, dishes, totalDishes, days)
    const path = await new Promise<string>((resolve, reject) => {
      // Canvas 2D 使用节点导出，uni 类型仍把旧版 canvasId 标为必填。
      const options = {
        canvas,
        x: 0,
        y: 0,
        width,
        height,
        destWidth: canvas.width,
        destHeight: canvas.height,
        fileType: 'png',
        success: ({ tempFilePath }: UniNamespace.CanvasToTempFilePathRes) => resolve(tempFilePath),
        fail: reject,
      } as UniNamespace.CanvasToTempFilePathOptions
      uni.canvasToTempFilePath(options)
    })
    if (isActive()) {
      posterPreviewWidth.value = `${54 * width / height}vh`
      setPosterPath(path)
    }
  } catch {
    if (isActive()) uni.showToast({ title: '菜单图生成失败，请重试', icon: 'none' })
  } finally {
    if (generation === posterGeneration) generatingPoster.value = false
  }
  // #endif
}

// #ifdef MP-WEIXIN
function drawPoster(
  canvas: HTMLCanvasElement, width: number, height: number, dishes: PlannedDish[], totalDishes: number, days?: DailyMealPlan[],
): void {
  const footerTop = height - posterFooterHeight
  const dpr = (typeof uni.getWindowInfo === 'function' ? uni.getWindowInfo() : uni.getSystemInfoSync()).pixelRatio || 1
  const scale = Math.min(dpr, 2)
  canvas.width = Math.round(width * scale)
  canvas.height = Math.round(height * scale)

  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('无法使用菜单画布')
  ctx.fillStyle = '#F5F7F6'
  ctx.fillRect(0, 0, canvas.width, canvas.height)
  ctx.save()
  ctx.scale(scale, scale)
  ctx.textBaseline = 'top'
  const left = 36
  const textWidth = width - left * 2
  const dishLeft = left + 42

  const line = (text: string, y: number, font: string, color: string, x = left, maxWidth = width - left - x): void => {
    ctx.font = font
    ctx.fillStyle = color
    let label = text.replace(/\s+/g, ' ').trim()
    if (ctx.measureText(label).width > maxWidth) {
      let prefix = ''
      for (const character of label) {
        if (ctx.measureText(`${prefix}${character}…`).width > maxWidth) break
        prefix += character
      }
      label = `${prefix}…`
    }
    ctx.fillText(label, x, y)
  }

  const roundedPath = (x: number, y: number, right: number, bottom: number, radius: number): void => {
    ctx.beginPath()
    ctx.moveTo(x + radius, y)
    ctx.arcTo(right, y, right, bottom, radius)
    ctx.arcTo(right, bottom, x, bottom, radius)
    ctx.arcTo(x, bottom, x, y, radius)
    ctx.arcTo(x, y, right, y, radius)
    ctx.closePath()
  }

  const inset = 16
  ctx.save()
  roundedPath(inset, inset, width - inset, height - inset, 22)
  ctx.clip()
  ctx.fillStyle = '#FFFFFF'
  ctx.fillRect(inset, inset, width - inset * 2, height - inset * 2)
  ctx.fillStyle = '#2F855A'
  ctx.fillRect(inset, inset, width - inset * 2, 84)
  line(`晚饭吃啥 · ${days ? '本周菜单' : props.menuTitle}`, 35, 'bold 21px sans-serif', '#FFFFFF')
  line(`${props.servings}人份${days ? ` · 共 ${totalDishes} 道菜` : ''}`, 69, '14px sans-serif', '#EAF5EE')
  ctx.restore()

  days?.forEach((day, index) => {
    const y = posterListTop + index * posterDayHeight
    roundedPath(left, y + 16, left + 46, y + 42, 9)
    ctx.fillStyle = '#EAF5EE'
    ctx.fill()
    ctx.save()
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    line(day.day_label, y + 29, 'bold 13px sans-serif', '#226449', left + 23, 40)
    ctx.restore()

    const nameX = left + 58
    const nameFont = 'bold 14px sans-serif'
    ctx.font = nameFont
    const rows: string[] = []
    let row = ''
    for (const dish of day.dishes) {
      const name = dish.name.replace(/\s+/g, ' ').trim()
      const joined = row ? `${row} · ${name}` : name
      if (row && rows.length < 2 && ctx.measureText(joined).width > width - left - nameX) {
        rows.push(row)
        row = name
      } else row = joined
    }
    rows.push(row || '暂无菜品')
    const namesY = y + (3 - rows.length) * 9
    rows.forEach((names, rowIndex) => line(names, namesY + rowIndex * 18, nameFont, '#1E293B', nameX))
    const minutes = Math.round(day.orchestrated_time_minutes)
    const cost = Number(day.total_estimated_cost.toFixed(2))
    line(`约 ${minutes} 分钟 · 用量预估 ¥${cost}`, namesY + rows.length * 18 + 2, '12px sans-serif', '#64748B', nameX)
    if (index < days.length - 1) {
      ctx.fillStyle = '#E6ECE8'
      ctx.fillRect(left, y + posterDayHeight - 6, textWidth, 1)
    }
  })

  dishes.forEach((dish, index) => {
    const y = posterListTop + index * posterRowHeight
    const readyPack = dish.use_ready_to_cook && dish.ready_to_cook
    const main = dish.ingredients.filter((item) => !isSeasoning(item)).slice(0, 2)
    const seasoning = dish.ingredients.find((item) => isSeasoning(item) && !item.is_optional)
    const ingredients = readyPack
      ? `${readyPack.sku_keyword} · 按包装说明烹制`
      : ingredientText(seasoning ? [...main, seasoning] : main)
    ctx.beginPath()
    ctx.arc(left + 14, y + 17, 14, 0, Math.PI * 2)
    ctx.fillStyle = '#EAF5EE'
    ctx.fill()
    ctx.save()
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    line(String(index + 1).padStart(2, '0'), y + 17, 'bold 12px sans-serif', '#226449', left + 14)
    ctx.restore()
    line(dish.name, y, 'bold 17px sans-serif', '#1E293B', dishLeft)
    line(ingredients, y + 23, '13px sans-serif', '#64748B', dishLeft)
  })
  if (!days && totalDishes > dishes.length) line(`等共 ${totalDishes} 道菜`, footerTop - posterOverflowHeight, '13px sans-serif', '#64748B')

  ctx.fillStyle = '#E6ECE8'
  ctx.fillRect(left, footerTop, textWidth, 1)
  const price = `${days ? '整周预估' : '预计'} ¥${Number(props.estimatedTotal.toFixed(2))}`
  const estimate = props.cheapestPlatformName ? `${price} · ${props.cheapestPlatformName}` : price
  line(estimate, footerTop + 13, 'bold 15px sans-serif', '#226449')
  line('晚饭吃啥 · 清爽做饭不纠结', footerTop + 36, '12px sans-serif', '#64748B')
  ctx.restore()
}

function previewPoster(): void {
  if (!posterPath.value) return
  uni.previewImage({
    urls: [posterPath.value],
    fail: () => uni.showToast({ title: '图片预览失败，请重试', icon: 'none' }),
  })
}

function isActivePosterSave(generation: number, path: string): boolean {
  return props.open && posterGeneration === generation && posterPath.value === path
}

async function savePoster(): Promise<void> {
  const filePath = posterPath.value
  if (!props.open || !filePath || savingPoster.value) return
  const generation = posterGeneration
  const isActive = () => isActivePosterSave(generation, filePath)
  savingPoster.value = true
  try {
    if (!await requestPosterAlbumPermission(isActive) || !isActive()) return
    await new Promise<void>((resolve, reject) => {
      uni.saveImageToPhotosAlbum({ filePath, success: () => resolve(), fail: reject })
    })
    if (isActive()) uni.showToast({ title: '已保存到相册', icon: 'success' })
  } catch {
    if (isActive()) uni.showToast({ title: '保存失败，请重试', icon: 'none' })
  } finally {
    if (isActive()) savingPoster.value = false
  }
}

async function requestPosterAlbumPermission(isActive: () => boolean): Promise<boolean> {
  const scope = 'scope.writePhotosAlbum'
  const { authSetting } = await new Promise<UniNamespace.GetSettingSuccessResult>((resolve, reject) => {
    uni.getSetting({ success: resolve, fail: reject })
  })
  if (!isActive()) return false
  if (authSetting[scope]) return true
  if (authSetting[scope] !== false) {
    const granted = await new Promise<boolean>((resolve) => {
      uni.authorize({ scope, success: () => resolve(true), fail: () => resolve(false) })
    })
    if (granted) return isActive()
  }

  if (!isActive()) return false
  return new Promise<boolean>((resolve, reject) => {
    uni.showModal({
      title: '允许保存到相册',
      content: '请在设置中开启相册权限，也可以全屏预览后长按转发。',
      confirmText: '去设置',
      success: ({ confirm }) => {
        if (!isActive() || !confirm) {
          resolve(false)
          return
        }
        uni.openSetting({
          success: ({ authSetting }) => resolve(isActive() && authSetting[scope] === true),
          fail: reject,
        })
      },
      fail: reject,
    })
  })
}
// #endif
</script>

<style scoped>
.share-layer,
.share-backdrop {
  position: fixed;
  inset: 0 0 var(--window-bottom, 0px);
}
.share-layer {
  z-index: 30;
}
.share-backdrop {
  background: rgba(30, 41, 59, 0.32);
}
.share-panel {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  padding: 24rpx 28rpx;
  padding-bottom: calc(24rpx + env(safe-area-inset-bottom));
  border-radius: 32rpx 32rpx 0 0;
  background: #fff;
  color: #1e293b;
}
.share-panel button,
.poster-panel button {
  margin: 0;
  line-height: inherit;
}
.share-panel button::after,
.poster-panel button::after {
  border: 0;
}
.share-panel button[disabled],
.poster-panel button[disabled] {
  opacity: 0.55;
}
.share-heading,
.share-tabs,
.share-invite {
  display: flex;
  align-items: center;
}
.share-heading,
.share-invite {
  justify-content: space-between;
}
.share-heading {
  margin-bottom: 6rpx;
}
.share-summary {
  display: flex;
  gap: 6rpx;
  margin-bottom: 16rpx;
  white-space: nowrap;
}
.share-summary-names {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.share-private-hint {
  display: block;
  margin-bottom: 16rpx;
  padding: 10rpx 14rpx;
  border-radius: 12rpx;
  background: #EAF5EE;
  color: #2F855A;
  font-size: 24rpx;
  line-height: 1.45;
}
.share-close {
  display: grid;
  place-items: center;
  width: 62rpx;
  height: 62rpx;
  padding: 0;
  border-radius: 50%;
  background: #f5f7f6;
  color: #64748b;
  font-size: 36rpx;
}
.share-wechat-btn,
.share-copy,
.poster-generate {
  width: 100%;
  padding: 18rpx 12rpx;
  border-radius: 16rpx;
  font-size: 28rpx;
  font-weight: 650;
}
.share-panel .share-wechat-btn {
  margin-bottom: 16rpx;
  background: #2f855a;
  color: #fff;
}
.share-copy {
  background: #eaf5ee;
  color: #226449;
}
.share-actions {
  display: flex;
  gap: 12rpx;
}
.share-actions button {
  flex: 1;
  min-width: 0;
  font-size: 25rpx;
}
.poster-generate {
  background: #f5f7f6;
  color: #226449;
}
.poster-canvas {
  position: fixed;
  left: -9999px;
  top: -9999px;
}
.poster-layer {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  z-index: 1;
}
.poster-panel {
  position: relative;
  box-sizing: border-box;
  width: calc(100% - 64rpx);
  max-width: 640rpx;
  padding: 20rpx;
  border-radius: 28rpx;
  background: #fff;
  color: #1e293b;
}
.poster-image {
  display: block;
  max-width: 100%;
  margin: 12rpx auto 20rpx;
  border-radius: 16rpx;
  background: #f5f7f6;
}
.share-panel .share-retry {
  margin: 0 auto 14rpx;
  padding: 8rpx 20rpx;
  border-radius: 10rpx;
  background: #f5f7f6;
  color: #226449;
  font-size: 24rpx;
}
.share-tabs {
  gap: 8rpx;
  padding: 6rpx;
  border-radius: 16rpx;
  background: #f5f7f6;
}
.share-tabs button {
  flex: 1;
  padding: 10rpx 0;
  border-radius: 12rpx;
  background: transparent;
  color: #64748b;
  font-size: 25rpx;
}
.share-tabs .share-tab-selected {
  background: #fff;
  color: #226449;
  font-weight: 650;
}
.share-preview {
  box-sizing: border-box;
  height: 31vh;
  margin: 14rpx 0;
  border: 1rpx solid #e6ece8;
  border-radius: 16rpx;
  background: #f5f7f6;
}
.preview-text {
  display: block;
  padding: 18rpx 20rpx;
  font-size: 25rpx;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.share-invite {
  gap: 12rpx;
  margin-bottom: 14rpx;
  padding: 8rpx 16rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 14rpx;
  color: #64748b;
  font-size: 24rpx;
}
.share-invite button {
  flex-shrink: 0;
  padding: 8rpx 14rpx;
  border-radius: 10rpx;
  background: #f5f7f6;
  color: #226449;
  font-size: 24rpx;
}
</style>
