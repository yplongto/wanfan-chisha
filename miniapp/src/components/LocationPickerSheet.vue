<template>
  <view v-if="open" class="location-layer">
    <view class="location-backdrop" @tap="emit('close')" @touchmove.stop.prevent />
    <view class="location-sheet">
      <view class="location-header row-between">
        <text class="section-title">选择位置</text>
        <button class="location-close" aria-label="关闭" @tap="emit('close')">×</button>
      </view>
      <scroll-view scroll-y class="location-scroll">
        <view class="location-content">
          <view>
            <view class="location-search">
              <input
                v-model="locationKeyword"
                class="location-input"
                placeholder="搜索小区、街道或城市"
                placeholder-class="location-placeholder"
                aria-label="搜索全国小区、街道或城市"
                confirm-type="search"
                :maxlength="80"
                @confirm="confirmLocationSearch"
              />
              <button
                v-if="locationKeyword"
                class="location-search-clear"
                aria-label="清空搜索"
                @tap="locationKeyword = ''"
              >×</button>
            </view>
            <view v-if="cityMatches.length || locationSearch?.results.length" class="location-results">
              <button
                v-for="city in cityMatches"
                :key="city"
                class="location-result location-city-result row-between"
                :disabled="locationBusy"
                @tap="chooseCity(city)"
              >
                <text>切换到{{ city }}</text>
                <text aria-hidden="true">›</text>
              </button>
              <button
                v-for="poi in locationSearch?.results ?? []"
                :key="poi.id"
                class="location-result"
                :disabled="locationBusy"
                @tap="choosePoi(poi)"
              >
                <text class="block">{{ placeText(poi.name) }}</text>
                <text class="muted-text block">{{ poiAddress(poi) }}</text>
              </button>
            </view>
            <text v-if="locationSearch?.pending" class="location-feedback muted-text block">正在搜索全国地点…</text>
            <text v-else-if="locationSearch?.error" class="location-feedback muted-text block">{{ locationSearch.error }}</text>
            <text v-else-if="locationSearch && !cityMatches.length && !locationSearch.results.length" class="location-feedback muted-text block">
              未找到匹配地点，试试更完整的名称。
            </text>
          </view>

          <view class="location-current row-between">
            <view class="location-current-place">
              <text class="muted-text block">当前位置</text>
              <text class="location-heading block">{{ store.locationPlace }}</text>
            </view>
            <view class="location-actions">
              <button class="location-choice location-gps" :disabled="locationBusy" @tap="useGps">
                {{ store.locating ? '定位更新中…' : '🎯 GPS 一键定位' }}
              </button>
              <button class="location-choice" :disabled="locationBusy" @tap="pickMapPoint">🗺 地图选点</button>
            </view>
          </view>

          <view v-if="priceIndex" class="location-price-index">
            <button
              class="location-price-toggle row-between"
              :aria-expanded="priceIndexExpanded"
              @tap="priceIndexExpanded = !priceIndexExpanded"
            >
              <text class="location-price-summary">📊 同城菜价指数 <text class="location-price-value">{{ priceIndex.price_index }}</text> · 覆盖 {{ priceIndex.covered_instant_count }} 家即时达</text>
              <text class="location-price-arrow" aria-hidden="true">{{ priceIndexExpanded ? '▴' : '▾' }}</text>
            </button>
            <view v-if="priceIndexExpanded" class="location-price-details">
              <text
                class="location-price-badge"
                :class="{ 'location-price-low': priceIndex.price_index <= 98 }"
              >{{ priceIndexBadge }}</text>
              <view v-if="priceIndex.category_winners.length" class="location-price-grid">
                <view v-for="winner in priceIndex.category_winners.slice(0, 4)" :key="winner.category_id" class="location-price-category">
                  <text class="muted-text block">{{ winner.category_label }}</text>
                  <text class="location-price-platform block">{{ winner.best_instant_platform_name || '暂无即时达' }}</text>
                  <text
                    v-if="winner.best_instant_platform_name && Number.isFinite(winner.avg_unit_price_per_500g)"
                    class="location-unit-price block"
                  >
                    约 ¥{{ winner.avg_unit_price_per_500g.toFixed(1) }}/斤
                  </text>
                </view>
              </view>
              <view v-if="priceIndex.mix_match_strategy" class="location-price-strategy">
                <text class="location-price-platform">混搭建议 </text>
                <text>{{ priceIndex.mix_match_strategy }}</text>
              </view>
              <text class="location-price-disclaimer block">{{ priceIndex.disclaimer || '价格为估算，仅供参考，以平台结算页为准。' }}</text>
            </view>
          </view>

          <view>
            <view class="row-between">
              <text class="location-heading">全国城市</text>
              <text class="muted-text">{{ store.cities.length || 52 }} 城</text>
            </view>
            <scroll-view scroll-x class="location-region-scroll location-options">
              <view class="location-regions">
                <button
                  v-for="region in cityRegions"
                  :key="region"
                  class="location-region"
                  :class="{ 'location-region-active': region === activeRegion }"
                  :aria-pressed="region === activeRegion"
                  @tap="selectedRegion = region"
                >{{ region || '热门' }}</button>
              </view>
            </scroll-view>
            <view class="location-grid location-options">
              <button
                v-for="city in visibleCities"
                :key="city"
                class="location-choice"
                :class="{ 'location-chosen': !store.poiName && city === store.cityName }"
                :disabled="locationBusy"
                @tap="chooseCity(city)"
              >{{ city }}</button>
            </view>
          </view>

          <view>
            <view class="row-between">
              <text class="location-heading">最近选过的位置</text>
              <button v-if="store.recentLocations.length" class="location-clear" :disabled="locationBusy" @tap="store.clearRecentLocations()">清空</button>
            </view>
            <view v-if="store.recentLocations.length" class="row-wrap location-options">
              <button
                v-for="item in store.recentLocations"
                :key="item.label"
                class="location-choice location-recent"
                :disabled="locationBusy"
                @tap="chooseRecent(item)"
              >{{ item.label }}</button>
            </view>
            <text v-else class="muted-text block location-feedback">暂无最近位置</text>
          </view>
        </view>
      </scroll-view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { cityLabel, placeLabel, placeText, useMealStore, type RecentLocation } from '@/stores/mealStore'
import type { CityPriceIndexResponse, LocationPOIItem } from '@/types/api'
import { chooseMapLocation } from '@/utils/platform'
import { apiRequest } from '@/utils/request'

const props = defineProps<{ open: boolean; busy?: boolean }>()
const emit = defineEmits<{ close: []; updated: [] }>()
const store = useMealStore()
const popularCities = ['上海', '北京', '深圳', '广州', '杭州', '成都', '南京', '苏州', '武汉', '重庆', '西安', '天津']

interface LocationSearch {
  pending: boolean
  results: LocationPOIItem[]
  error: string
}

const locationKeyword = ref('')
const locationSearch = shallowRef<LocationSearch | null>(null)
const priceIndex = shallowRef<CityPriceIndexResponse | null>(null)
const priceIndexExpanded = ref(false)
const selectedRegion = ref('')
const cityRegions = computed(() => ['', ...new Set(store.cities.map(({ region }) => region).filter(Boolean))])
const activeRegion = computed(() => cityRegions.value.includes(selectedRegion.value) ? selectedRegion.value : '')
const visibleCities = computed(() => activeRegion.value
  ? store.cities.filter(({ region }) => region === activeRegion.value).map(({ name }) => name)
  : popularCities)
const locationBusy = computed(() => props.busy || store.locating || store.loading || store.aiLoading)
const cityMatches = computed(() => {
  const keyword = cityLabel(locationKeyword.value)
  if (!keyword) return []

  const exact: string[] = []
  const prefixes: string[] = []
  const includes: string[] = []
  const seen = new Set<string>()
  for (const city of [...store.cities.map(({ name }) => name), ...popularCities]) {
    const name = cityLabel(city)
    if (seen.has(name)) continue
    seen.add(name)
    if (name === keyword) exact.push(city)
    else if (name.startsWith(keyword)) prefixes.push(city)
    else if (name.includes(keyword)) includes.push(city)
  }
  return [...exact, ...prefixes, ...includes].slice(0, 4)
})
const priceIndexQuery = computed(() => Object.entries({
  city: store.cityName,
  district: store.districtName,
  poi_name: store.poiName,
  lat: store.locationCtx?.lat,
  lng: store.locationCtx?.lng,
}).filter(([, value]) => value != null && value !== '')
  .map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`).join('&'))
const priceIndexBadge = computed(() => {
  const value = priceIndex.value?.price_index ?? 100
  if (value <= 98) return '低于全国基准 · 平价'
  if (value >= 105) return '高于全国基准 · 略高'
  return '接近全国基准'
})
let searchTimer: ReturnType<typeof setTimeout> | undefined
let openVersion = 0
let priceIndexVersion = 0

async function loadCityPriceIndex(query: string): Promise<void> {
  const version = ++priceIndexVersion
  priceIndex.value = null
  try {
    const index = await apiRequest<CityPriceIndexResponse>(`/api/v1/location/city-price-index?${query}`)
    if (version === priceIndexVersion && query === priceIndexQuery.value
      && Number.isFinite(index?.price_index) && Array.isArray(index.category_winners)) {
      priceIndex.value = index
    }
  } catch {
    // 攻略不可用时仍可正常选城。
  }
}

watch([() => props.open, priceIndexQuery], ([open, query], [, previousQuery]) => {
  if (open || (priceIndexVersion > 0 && previousQuery !== query)) void loadCityPriceIndex(query)
}, { immediate: true })

function cancelDebounce(): void {
  clearTimeout(searchTimer)
}

async function searchNow(): Promise<void> {
  cancelDebounce()
  const value = locationKeyword.value.trim()
  if (!props.open || !value || locationSearch.value?.pending) return
  const request: LocationSearch = { pending: true, results: [], error: '' }
  locationSearch.value = request
  try {
    const results = await store.searchLocationPois(value)
    if (locationSearch.value === request) locationSearch.value = { pending: false, results, error: '' }
  } catch {
    if (locationSearch.value === request) locationSearch.value = { pending: false, results: [], error: '搜索失败，请按回车重试' }
  }
}

function confirmLocationSearch(event: { detail: { value: string } }): void {
  locationKeyword.value = event.detail.value
  void searchNow()
}

watch(() => locationKeyword.value.trim(), (value) => {
  cancelDebounce()
  locationSearch.value = null
  if (props.open && value) searchTimer = setTimeout(() => void searchNow(), 350)
}, { flush: 'sync' })

watch(() => props.open, (open) => {
  ++openVersion
  if (open) {
    if (!store.cities.length) void store.loadCities()
  } else {
    cancelDebounce()
    locationKeyword.value = ''
    locationSearch.value = null
    priceIndexExpanded.value = false
    selectedRegion.value = ''
  }
}, { flush: 'sync', immediate: true })
onScopeDispose(() => {
  ++openVersion
  ++priceIndexVersion
  cancelDebounce()
  locationSearch.value = null
})

async function applySelection(apply: () => Promise<boolean>, closeImmediately = false): Promise<void> {
  if (locationBusy.value) return
  const version = openVersion
  if (closeImmediately) emit('close')
  if (!await apply()) return
  if (!closeImmediately && props.open && version === openVersion) emit('close')
  emit('updated')
}

function chooseCity(city: string): void {
  void applySelection(() => store.selectCity(city), true)
}

function choosePoi(poi: LocationPOIItem): void {
  void applySelection(() => store.applyLocationPoi(poi), true)
}

function chooseRecent(item: RecentLocation): void {
  void applySelection(() => store.applyRecentLocation(item), true)
}

function useGps(): void {
  void applySelection(store.calibrateLocation)
}

function pickMapPoint(): void {
  void applySelection(() => store.updateLocation(chooseMapLocation))
}

function poiAddress(poi: LocationPOIItem): string {
  return placeLabel(poi.city, poi.district, poi.address)
}

defineExpose({ pickMapPoint })
</script>

<style scoped>
.location-close,
.location-search-clear,
.location-result,
.location-price-toggle,
.location-region,
.location-clear,
.location-choice {
  margin: 0;
  line-height: 1.4;
}
.location-close::after,
.location-search-clear::after,
.location-result::after,
.location-price-toggle::after,
.location-region::after,
.location-clear::after,
.location-choice::after {
  border: 0;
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
  color: #1e293b;
}
.muted-text {
  font-size: 24rpx;
  color: #64748b;
}
.block {
  display: block;
}
.location-layer,
.location-backdrop {
  position: fixed;
  top: 0;
  right: 0;
  bottom: var(--window-bottom, 0px);
  left: 0;
}
.location-layer {
  z-index: 10;
}
.location-backdrop {
  background: rgba(30, 41, 59, 0.38);
}
.location-sheet {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  border-radius: 32rpx 32rpx 0 0;
  overflow: hidden;
  background: #f5f7f6;
  padding-bottom: 16rpx;
  padding-bottom: calc(16rpx + env(safe-area-inset-bottom));
}
.location-header {
  padding: 14rpx 24rpx;
  border-bottom: 1rpx solid #e6ece8;
  background: #ffffff;
}
.location-close {
  width: 62rpx;
  height: 62rpx;
  border-radius: 50%;
  padding: 0;
  background: #f5f7f6;
  color: #64748b;
  font-size: 38rpx;
  line-height: 62rpx;
}
.location-scroll {
  height: 55vh;
}
.location-content {
  display: flex;
  flex-direction: column;
  gap: 16rpx;
  padding: 16rpx 24rpx;
}
.location-search {
  display: flex;
  align-items: center;
  border: 1rpx solid #e6ece8;
  border-radius: 16rpx;
  background: #ffffff;
}
.location-input {
  flex: 1;
  min-width: 0;
  height: 72rpx;
  padding: 0 16rpx;
  color: #1e293b;
  font-size: 26rpx;
}
.location-search-clear {
  flex: 0 0 60rpx;
  padding: 0;
  background: transparent;
  color: #64748b;
  font-size: 36rpx;
  line-height: 60rpx;
}
.location-placeholder {
  font-size: 24rpx;
  color: #64748b;
}
.location-results {
  margin-top: 8rpx;
  overflow: hidden;
  border: 1rpx solid #e6ece8;
  border-radius: 16rpx;
}
.location-result {
  width: 100%;
  padding: 14rpx 16rpx;
  border-radius: 0;
  background: #ffffff;
  color: #1e293b;
  text-align: left;
  font-size: 26rpx;
  font-weight: 600;
}
.location-result + .location-result {
  border-top: 1rpx solid #e6ece8;
}
.location-city-result {
  color: #2f855a;
}
.location-result .muted-text {
  margin-top: 4rpx;
  font-weight: 400;
}
.location-feedback {
  margin-top: 8rpx;
}
.location-current {
  gap: 16rpx;
  padding: 12rpx 16rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 16rpx;
  background: #ffffff;
}
.location-current-place {
  min-width: 0;
  overflow-wrap: anywhere;
}
.location-price-index {
  overflow: hidden;
  border: 1rpx solid #e6ece8;
  border-radius: 16rpx;
  background: #ffffff;
}
.location-price-toggle {
  width: 100%;
  gap: 10rpx;
  padding: 14rpx 16rpx;
  border-radius: 0;
  background: transparent;
  color: #1e293b;
  font-size: 24rpx;
  text-align: left;
}
.location-price-summary {
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.location-price-arrow {
  flex-shrink: 0;
  color: #64748b;
}
.location-price-details {
  padding: 12rpx 16rpx 16rpx;
  border-top: 1rpx solid #e6ece8;
  overflow-wrap: anywhere;
  line-height: 1.45;
}
.location-price-value {
  color: #2f855a;
  font-weight: 700;
}
.location-price-badge {
  padding: 4rpx 10rpx;
  border-radius: 999rpx;
  background: #f5f7f6;
  color: #64748b;
  font-size: 22rpx;
  font-weight: 600;
}
.location-price-low {
  background: #edf7f0;
  color: #2f855a;
}
.location-price-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8rpx;
  margin: 12rpx 0;
}
.location-price-category {
  padding: 10rpx 12rpx;
  border-radius: 12rpx;
  background: #f5f7f6;
}
.location-price-platform {
  color: #1e293b;
  font-size: 25rpx;
  font-weight: 700;
}
.location-unit-price {
  color: #2f855a;
  font-size: 23rpx;
}
.location-price-strategy {
  margin-top: 12rpx;
  color: #1e293b;
  font-size: 24rpx;
}
.location-price-disclaimer {
  margin-top: 6rpx;
  color: #64748b;
  font-size: 22rpx;
}
.location-heading {
  color: #1e293b;
  font-size: 26rpx;
  font-weight: 700;
}
.location-clear,
.location-choice,
.location-region {
  padding: 10rpx 14rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 14rpx;
  color: #1e293b;
  background: #ffffff;
  font-size: 24rpx;
  font-weight: 600;
}
.location-gps {
  background: #eff5f1;
  color: #2f855a;
}
.location-actions {
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  gap: 8rpx;
  white-space: nowrap;
}
.location-clear {
  background: transparent;
  border: 0;
  padding: 4rpx 0 4rpx 16rpx;
  color: #2f855a;
}
.location-options {
  margin-top: 10rpx;
}
.location-region-scroll {
  white-space: nowrap;
}
.location-regions {
  display: inline-flex;
  gap: 8rpx;
}
.location-region {
  flex-shrink: 0;
  padding: 9rpx 12rpx;
  border-radius: 999rpx;
  color: #64748b;
}
.location-region-active,
.location-chosen {
  border-color: #16a34a;
  background: #eff5f1;
  color: #2f855a;
}
.location-recent {
  max-width: 100%;
  white-space: normal;
}
.location-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8rpx;
}
.location-grid .location-choice {
  width: 100%;
}
</style>
