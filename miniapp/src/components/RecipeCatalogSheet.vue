<template>
  <view class="sheet-layer">
    <view class="sheet-backdrop" @tap="emit('close')" @touchmove.stop.prevent />
    <view class="sheet">
      <view class="sheet-header row-between">
        <view class="sheet-heading">
          <text class="section-title">菜谱库</text>
          <text v-if="catalogTargetLabel" class="muted-text catalog-target">
            添加到{{ catalogTargetLabel }}
          </text>
        </view>
        <view class="sheet-actions">
          <button class="pill note-entry" @tap="emit('import-note')">📝 导入笔记</button>
          <button class="sheet-close" aria-label="关闭" :disabled="closeDisabled" @tap="emit('close')">×</button>
        </view>
      </view>
      <view v-if="!favoritesCatalogSelected" class="catalog-search">
        <view class="search-box">
          <input v-model="recipeSearch" class="field" placeholder="搜索菜名、口味或食材" aria-label="搜索菜谱" confirm-type="search" />
          <button v-if="recipeSearch" class="search-clear" aria-label="清空搜索" @tap="recipeSearch = ''">×</button>
        </view>
        <button
          :class="['pill', 'sort-toggle', { selected: recipeSortBy !== 'default' }]"
          :aria-label="`切换排序，当前${recipeSortOptions[recipeSortIndex].label}`"
          @tap="cycleRecipeSort"
        >{{ recipeSortOptions[recipeSortIndex].label }} <text aria-hidden="true">⇅</text></button>
      </view>
      <scroll-view scroll-x :show-scrollbar="false" class="catalog-tabs-scroll" aria-label="菜谱分类">
        <view class="catalog-tabs">
          <button
            v-for="category in catalogCategories"
            :key="category"
            :class="['pill', { selected: recipeCategory === category }]"
            :aria-pressed="recipeCategory === category"
            @tap="selectCategory(category)"
          >{{ category }}</button>
        </view>
      </scroll-view>
      <view v-if="!favoritesCatalogSelected" class="catalog-filters">
        <scroll-view scroll-x :show-scrollbar="false" class="catalog-filter-scroll" aria-label="快捷筛选">
          <view class="catalog-filter-pills">
            <button
              :class="['pill', { selected: quickRecipesOnly }]"
              :aria-pressed="quickRecipesOnly"
              @tap="quickRecipesOnly = !quickRecipesOnly"
            >⚡ ≤15分</button>
            <button
              v-for="budget in budgetOptions"
              :key="budget"
              :class="['pill', { selected: maxCost === budget }]"
              :aria-pressed="maxCost === budget"
              @tap="maxCost = maxCost === budget ? null : budget"
            >💰 ¥{{ budget }}内</button>
            <button
              :class="['pill', { selected: highProteinOnly }]"
              :aria-pressed="highProteinOnly"
              @tap="highProteinOnly = !highProteinOnly"
            >💪 高蛋白</button>
            <button
              v-for="option in sourceOptions"
              :key="option.id"
              :class="['pill', { selected: recommendSource === option.id }]"
              :aria-label="`${option.label}推荐度筛选`"
              :aria-pressed="recommendSource === option.id"
              @tap="recommendSource = recommendSource === option.id ? null : option.id"
            >{{ option.label }}</button>
          </view>
        </scroll-view>
        <button v-if="hasQuickFilters" class="pill filter-reset" aria-label="重置快捷筛选" @tap="resetQuickFilters">重置</button>
      </view>
      <scroll-view scroll-y class="catalog-scroll">
        <view class="sheet-content">
          <text v-if="menuPageLoading || (catalogLoading && !catalogEntries.length)" class="muted-text">
            {{ favoritesCatalogSelected ? '正在加载收藏…' : '正在加载菜谱…' }}
          </text>
          <view v-else-if="catalogError && !catalogEntries.length" class="row-between menu-line">
            <text class="muted-text catalog-line-label">{{ favoritesCatalogSelected ? '收藏加载失败。' : '菜谱加载失败。' }}</text>
            <button class="pill" @tap="loadCatalogPage()">重试</button>
          </view>
          <text v-else-if="!catalogEntries.length" class="muted-text">{{ catalogEmptyMessage }}</text>
          <template v-else>
            <text v-if="!catalogCanAdd" class="muted-text catalog-menu-hint">
              {{ store.mode === 'weekly' && targetMenuLabel !== undefined ? '生成一周菜单后可以添加菜谱。' : '新建或加入菜单后可以添加菜谱。' }}
            </text>
            <view class="catalog-list">
              <view v-for="{ id, name, summary } in catalogEntries" :key="id" class="row-between menu-line">
                <view class="catalog-recipe-info">
                  <button class="catalog-recipe-name" :aria-label="`看${name}的配比`" @tap="emit('open-detail', id, name)">
                    <text class="catalog-line-label">{{ name }}</text>
                    <text class="catalog-detail-link" aria-hidden="true">看配比 ›</text>
                  </button>
                  <text v-if="summary" class="muted-text catalog-summary">{{ summary }}</text>
                </view>
                <button
                  :class="['pill', 'catalog-add', { 'recipe-added': catalogRecipeIds.has(id) }]"
                  :disabled="!catalogCanAdd || catalogRecipeIds.has(id) || addBusy || store.loading || store.aiLoading"
                  @tap="emit('add-recipe', id)"
                >{{ catalogRecipeIds.has(id) ? '已添加' : catalogAddLabel }}</button>
              </view>
            </view>
            <view v-if="!favoritesCatalogSelected" class="catalog-more">
              <text class="muted-text">已显示 {{ catalogRecipes.length }} 道</text>
              <button v-if="catalogHasMore" class="pill" :loading="catalogLoading" :disabled="catalogLoading" @tap="loadCatalogPage()">
                {{ catalogError ? '重试加载' : '加载更多' }}
              </button>
            </view>
          </template>
        </view>
      </scroll-view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useMealStore } from '@/stores/mealStore'
import type { FavoriteRecipeItem, Recipe, RecipeSortBy, RecommendationSource } from '@/types/api'
import { apiRequest } from '@/utils/request'

const props = withDefaults(defineProps<{
  pageReady?: Promise<void>
  menuPageLoading: boolean
  addBusy: boolean
  closeDisabled: boolean
  formatCategory: (recipe: Recipe) => string
  formatSource: (recipe: Recipe) => string
  favoriteChange: { recipeId: string; item: FavoriteRecipeItem | null } | null
  targetMenuLabel?: string
  targetRecipeIds?: string[]
  canAddToTarget?: boolean
}>(), { canAddToTarget: undefined })
const emit = defineEmits<{
  close: []
  'import-note': []
  'add-recipe': [recipeId: string]
  'open-detail': [recipeId: string, recipeName: string]
}>()
const store = useMealStore()

const catalogLoading = ref(false)
const catalogError = ref(false)
const catalogHasMore = ref(false)
const catalogRecipes = shallowRef<Recipe[]>([])
const catalogFavorites = shallowRef<FavoriteRecipeItem[]>([])
let catalogRequestVersion = 0
let catalogOffset = 0
const recipeSearch = ref('')
const recipeQuery = computed(() => recipeSearch.value.trim())
const recipeCategory = ref('全部')
type CatalogSortBy = RecipeSortBy | 'high_protein'
type CommunitySource = Extract<RecommendationSource, 'xiaohongshu' | 'dianping' | 'xiachufang'>
const recipeSortBy = ref<CatalogSortBy>('default')
const quickRecipesOnly = ref(false)
const budgetOptions = [15, 20] as const
const maxCost = ref<(typeof budgetOptions)[number] | null>(null)
const highProteinOnly = ref(false)
const recommendSource = ref<CommunitySource | null>(null)
const sourceOptions: { id: CommunitySource; label: string }[] = [
  { id: 'xiaohongshu', label: '📕 小红书' },
  { id: 'dianping', label: '🍊 大众点评' },
  { id: 'xiachufang', label: '🍳 下厨房' },
]
const hasQuickFilters = computed(() => quickRecipesOnly.value || maxCost.value !== null || highProteinOnly.value || recommendSource.value !== null)
const recipePageSize = 30
const recipeSortOptions: { id: CatalogSortBy; label: string }[] = [
  { id: 'default', label: '默认排序' },
  { id: 'fastest', label: '最快' },
  { id: 'cheapest', label: '最省' },
  { id: 'tastiest', label: '高分' },
  { id: 'high_protein', label: '蛋白优先' },
]
const recipeSortIndex = computed(() => recipeSortOptions.findIndex(({ id }) => id === recipeSortBy.value))
const privateRecipeCategory = '📖 我的私房/导入'
const favoritesRecipeCategory = '⭐ 我的收藏'
const catalogCategories = ['全部', privateRecipeCategory, favoritesRecipeCategory, '荤菜硬菜', '水产海鲜', '快手小炒', '时令素菜', '暖心汤羹', '主食面饭', '早餐轻食']
const privateCatalogSelected = computed(() => recipeCategory.value === privateRecipeCategory)
const favoritesCatalogSelected = computed(() => recipeCategory.value === favoritesRecipeCategory)
const favoritesCity = computed(() => favoritesCatalogSelected.value ? store.cityName : null)
const catalogEntries = computed(() => favoritesCatalogSelected.value
  ? catalogFavorites.value.map((favorite) => ({ id: favorite.recipe_id, name: favorite.name, summary: favoriteSummary(favorite) }))
  : catalogRecipes.value.map((recipe) => ({ id: recipe.id, name: recipe.name, summary: recipeSummary(recipe) })),
)
const catalogTargetLabel = computed(() => props.targetMenuLabel ?? (store.mode === 'weekly' && store.activeMenu
  ? `单日菜单「${store.activeMenu.title}」`
  : ''))
const catalogRecipeIds = computed(() => new Set(props.targetRecipeIds ?? store.activeMenu?.dishes.map(({ recipe_id }) => recipe_id)))
const catalogCanAdd = computed(() => props.canAddToTarget ?? !!store.activeMenu)
const catalogAddLabel = computed(() => favoritesCatalogSelected.value && catalogCanAdd.value
  ? `+ 加入${store.mode === 'weekly' && props.targetMenuLabel ? props.targetMenuLabel : '今晚菜单'}`
  : '添加')
const catalogEmptyMessage = computed(() => {
  if (favoritesCatalogSelected.value) return '还没有收藏，可以在菜谱详情中收藏喜欢的菜。'
  if (privateCatalogSelected.value && !recipeQuery.value && !hasQuickFilters.value) return '还没有私房菜谱，可以先导入一篇笔记。'
  return '没有匹配的菜谱，试试调整筛选或搜索词。'
})

watch([recipeQuery, recipeCategory, recipeSortBy, quickRecipesOnly, maxCost, highProteinOnly, recommendSource, favoritesCity], (
  [query], [previousQuery], onCleanup,
) => {
  catalogRequestVersion++

  catalogOffset = 0
  catalogRecipes.value = []
  catalogFavorites.value = []
  catalogHasMore.value = false
  if (!favoritesCatalogSelected.value && previousQuery !== undefined && previousQuery !== query) {
    catalogLoading.value = true
    const timer = setTimeout(() => void loadCatalogPage(), 200)
    onCleanup(() => clearTimeout(timer))
    return
  }
  void loadCatalogPage()
}, { immediate: true })

watch(() => props.favoriteChange, (change) => {
  if (!change || !favoritesCatalogSelected.value) return
  const { recipeId, item } = change
  const favorites = catalogFavorites.value.filter((favorite) => favorite.recipe_id !== recipeId)
  if (item) favorites.push(item)
  catalogFavorites.value = favorites.sort((a, b) => Number(b.is_signature) - Number(a.is_signature)
    || b.updated_at.localeCompare(a.updated_at) || a.recipe_id.localeCompare(b.recipe_id))
  if (catalogLoading.value || catalogError.value) void loadCatalogPage()
})

onScopeDispose(() => { ++catalogRequestVersion })

function selectCategory(category: string): void {
  if (category === favoritesRecipeCategory && favoritesCatalogSelected.value && !catalogLoading.value) {
    void loadCatalogPage()
  }
  recipeCategory.value = category
}

function cycleRecipeSort(): void {
  const nextIndex = (recipeSortIndex.value + 1) % recipeSortOptions.length
  recipeSortBy.value = recipeSortOptions[nextIndex].id
}

function resetQuickFilters(): void {
  quickRecipesOnly.value = false
  maxCost.value = null
  highProteinOnly.value = false
  recommendSource.value = null
}

function recipeSummary(recipe: Recipe): string {
  const cost = recipe.ingredients.reduce((total, item) => (
    item.is_pantry_staple ? total : total + item.amount * item.ref_price_per_unit
  ), 0)
  const minutes = recipe.steps.reduce((total, step) => total + step.duration_minutes, 0)
  return [
    cost > 0 ? `约¥${Number(cost.toFixed(2))}` : '',
    recipe.steps.length ? `${Number(minutes.toFixed(1))}分钟` : '',
    recipe.value_label || recipe.cuisine || props.formatCategory(recipe) || props.formatSource(recipe),
  ].filter(Boolean).join(' · ')
}

function favoriteSummary(favorite: FavoriteRecipeItem): string {
  const details = favorite.is_signature
    ? ['🏅 拿手菜', favorite.cuisine || favorite.catalog_category]
    : [favorite.catalog_category, favorite.cuisine]
  return details.filter(Boolean).join(' · ')
}

async function loadCatalogPage(): Promise<void> {
  const version = ++catalogRequestVersion
  const city = favoritesCity.value
  // 额外取一道菜，用于判断是否还有下一页。
  const params = [`sort_by=${recipeSortBy.value}`, `limit=${recipePageSize + 1}`, `offset=${catalogOffset}`]
  if (quickRecipesOnly.value) params.push('max_minutes=15')
  if (maxCost.value !== null) params.push(`max_cost=${maxCost.value}`)
  if (highProteinOnly.value) params.push('dietary_goal=high_protein')
  if (recommendSource.value) params.push(`recommend_source=${recommendSource.value}`)
  if (recipeQuery.value) params.push(`q=${encodeURIComponent(recipeQuery.value)}`)
  if (privateCatalogSelected.value) params.push('source_type=private')
  else if (city === null && recipeCategory.value !== '全部') params.push(`catalog_category=${encodeURIComponent(recipeCategory.value)}`)

  catalogLoading.value = true
  catalogError.value = false
  try {
    await props.pageReady
    if (version !== catalogRequestVersion) return
    if (city !== null) {
      const favorites = await apiRequest<FavoriteRecipeItem[]>(
        `/api/v1/favorites?city=${encodeURIComponent(city)}`, 'GET', undefined, { skipDedup: true },
      )
      if (version === catalogRequestVersion) catalogFavorites.value = favorites
      return
    }
    const recipes = await apiRequest<Recipe[]>(`/api/v1/recipes?${params.join('&')}`)
    if (version !== catalogRequestVersion) return
    const page = recipes.slice(0, recipePageSize)
    const merged = [...catalogRecipes.value]
    const ids = new Set(merged.map(({ id }) => id))
    for (const recipe of page) {
      if (ids.has(recipe.id)) continue
      ids.add(recipe.id)
      merged.push(recipe)
    }
    // 重复项仍占用服务端的分页位置。
    catalogOffset += page.length
    catalogHasMore.value = recipes.length > recipePageSize && merged.length > catalogRecipes.value.length
    catalogRecipes.value = merged
  } catch {
    if (version === catalogRequestVersion) catalogError.value = true
  } finally {
    if (version === catalogRequestVersion) catalogLoading.value = false
  }
}
</script>

<style scoped>
.sheet-close,
.search-clear,
.catalog-recipe-name,
.pill {
  margin: 0;
}
.sheet-close::after,
.search-clear::after,
.catalog-recipe-name::after,
.pill::after {
  border: 0;
}
.pill {
  box-sizing: border-box;
  flex-shrink: 0;
  min-height: 48rpx;
  padding: 9rpx 14rpx;
  font-size: 22rpx;
  font-weight: 600;
  line-height: 30rpx;
  border-radius: 999rpx;
  white-space: nowrap;
  background: #FFFFFF;
  color: #1E293B;
}
.selected {
  background: #E6ECE8;
  box-shadow: inset 0 0 0 1rpx #16A34A;
}
.row-between {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.section-title {
  display: block;
  font-size: 34rpx;
  font-weight: 700;
  line-height: 1.2;
  color: #1E293B;
}
.muted-text {
  font-size: 22rpx;
  color: #64748B;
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
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  height: 80vh;
  max-height: 100%;
  background: #F5F7F6;
  border-radius: 32rpx 32rpx 0 0;
  padding-bottom: 12rpx;
  padding-bottom: calc(12rpx + env(safe-area-inset-bottom));
}
.sheet-header {
  flex-shrink: 0;
  gap: 12rpx;
  padding: 14rpx 24rpx;
}
.sheet-heading {
  flex: 1;
  min-width: 0;
}
.catalog-target {
  margin-top: 4rpx;
}
.sheet-actions {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 8rpx;
}
.note-entry {
  color: #2F855A;
}
.sheet-close,
.search-clear {
  flex-shrink: 0;
  width: 56rpx;
  border-radius: 50%;
  padding: 0;
  color: #64748B;
  font-size: 36rpx;
  line-height: 56rpx;
}
.sheet-close {
  background: #E6ECE8;
}
.catalog-search {
  display: flex;
  flex-shrink: 0;
  gap: 8rpx;
  padding: 0 24rpx 10rpx;
}
.search-box {
  display: flex;
  flex: 1;
  align-items: center;
  min-width: 0;
  box-sizing: border-box;
  height: 62rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 16rpx;
  background: #FFFFFF;
}
.field {
  flex: 1;
  min-width: 0;
  height: 100%;
  padding: 0 14rpx;
  font-size: 25rpx;
  color: #1E293B;
}
.search-clear {
  background: transparent;
}
.sort-toggle {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6rpx;
  min-width: 144rpx;
  height: 62rpx;
}
.catalog-tabs-scroll {
  flex-shrink: 0;
}
.catalog-tabs-scroll,
.catalog-filter-scroll {
  white-space: nowrap;
}
.catalog-tabs,
.catalog-filter-pills {
  display: inline-flex;
  gap: 8rpx;
  vertical-align: top;
}
.catalog-tabs {
  padding: 0 24rpx;
}
.catalog-filters {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 8rpx;
  padding: 8rpx 24rpx 2rpx;
}
.catalog-filter-scroll {
  flex: 1;
  min-width: 0;
}
.filter-reset {
  padding-right: 0;
  background: transparent;
  color: #2F855A;
}
.catalog-scroll {
  flex: 1;
  height: 0;
  min-height: 0;
}
.sheet-content {
  padding: 8rpx 24rpx;
}
.catalog-menu-hint {
  display: block;
  margin-bottom: 8rpx;
}
.catalog-list {
  overflow: hidden;
  border: 1rpx solid #E6ECE8;
  border-radius: 18rpx;
  background: #FFFFFF;
}
.menu-line {
  gap: 12rpx;
  padding: 11rpx 14rpx;
}
.menu-line + .menu-line {
  border-top: 1rpx solid #E6ECE8;
}
.catalog-recipe-info {
  flex: 1;
  min-width: 0;
}
.catalog-recipe-name {
  display: flex;
  align-items: baseline;
  gap: 10rpx;
  padding: 0;
  background: transparent;
  color: #1E293B;
  font-size: 28rpx;
  font-weight: 600;
  text-align: left;
  line-height: 1.35;
}
.catalog-line-label,
.catalog-target,
.catalog-summary {
  display: block;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.catalog-detail-link {
  flex-shrink: 0;
  color: #2F855A;
  font-size: 22rpx;
  font-weight: 400;
}
.catalog-summary {
  margin-top: 2rpx;
  line-height: 1.35;
}
.catalog-add {
  min-width: 92rpx;
  background: #2F855A;
  color: #FFFFFF;
}
.catalog-add[disabled] {
  background: #F5F7F6;
  color: #64748B;
}
.catalog-add.recipe-added {
  background: #E6ECE8;
}
.catalog-more {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12rpx;
  padding: 12rpx 0;
}
</style>
