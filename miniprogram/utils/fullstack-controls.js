// Thin main-package facade; fullstack sheets & backend controllers live in the `agent` subpackage.
const fullstackData = {
  backendAddress: '', backendConfigured: false, backendHealth: null, backendChecking: false, backendCity: null,
  fullstackSheet: '', fullstackTitle: '', fullstackBusy: false, fullstackWriting: false, fullstackError: '',
  fullstackQuery: '', fullstackCategory: 0, fullstackCategories: ['全部', '荤菜', '荤素搭配', '素菜', '汤煲', '主食'],
  fullstackRecipes: [], fullstackHasMore: false, fullstackCatalogLoaded: false,
  fullstackRecipe: null, fullstackServings: 2,
  fullstackBudget: '30', fullstackBox: null, fullstackOptimization: null,
  fullstackNote: '', fullstackNotePreview: null,
  fullstackTimeline: null, fullstackRating: 5, fullstackLogNote: '', fullstackLogged: false,
  fullstackRegion: 0, fullstackCities: [], fullstackRegions: [],
  backendMarketLoading: false, backendMarketError: '', backendGrocery: null, backendRadar: null,
  backendReportsLoading: false, backendReportError: '', backendHistory: null, backendReport: null
}

let controlsImpl = null
let pendingLoad = null

function loadControlsImpl() {
  if (controlsImpl) return Promise.resolve(controlsImpl)
  if (pendingLoad) return pendingLoad
  let settled = false
  let failed = false
  let task = null
  task = new Promise((resolve, reject) => {
    const onFail = err => {
      if (settled) return
      settled = true
      failed = true
      if (pendingLoad === task) pendingLoad = null
      reject(err || new Error('后端面板模块加载失败'))
    }
    try {
      const syncMod = require('../agent/fullstack-controls.js', mod => {
        if (settled) return
        settled = true
        controlsImpl = mod
        if (pendingLoad === task) pendingLoad = null
        resolve(mod)
      }, onFail)
      if (!settled && syncMod && typeof syncMod === 'object') {
        settled = true
        controlsImpl = syncMod
        if (pendingLoad === task) pendingLoad = null
        resolve(syncMod)
      }
    } catch (err) {
      onFail(err)
    }
  })
  if (!settled && !failed && !controlsImpl) pendingLoad = task
  return task
}

const USER_VISIBLE_METHODS = new Set([
  'openFullstack', 'showFullstack', 'saveBackendAddress', 'drawFullstackBox',
  'optimizeFullstackBudget', 'parseFullstackNote', 'loadFullstackTimeline', 'submitFullstackLog'
])

const DELEGATED_METHODS = [
  'probeBackendHealth', 'editBackendAddress', 'saveBackendAddress',
  'openFullstack', 'showFullstack', 'closeFullstack', 'runFullstack',
  'editFullstackQuery', 'pickFullstackCategory',
  'searchFullstackRecipes', 'moreFullstackRecipes', 'fetchFullstackRecipes',
  'openFullstackRecipe', 'backFullstackCatalog', 'loadFullstackRecipe',
  'stepFullstackServings', 'useFullstackDraft', 'saveFullstackRecipe',
  'editFullstackBudget', 'drawFullstackBox', 'applyFullstackBox',
  'optimizeFullstackBudget', 'applyFullstackOptimization',
  'editFullstackNote', 'parseFullstackNote', 'confirmFullstackNote',
  'loadFullstackTimeline', 'pickFullstackRating', 'editFullstackLogNote',
  'submitFullstackLog', 'loadBackendCities', 'pickFullstackRegion',
  'pickFullstackCity', 'backendMarketInput', 'resetBackendMarket',
  'syncBackendMarket', 'loadBackendMarket', 'loadBackendReports'
]

const fullstackControls = {
  backendCityValue() {
    if (controlsImpl) return controlsImpl.fullstackControls.backendCityValue.call(this)
    return this.data.backendCity?.code || this.data.area?.trim() || undefined
  },

  backendMenuScope() {
    if (controlsImpl) return controlsImpl.fullstackControls.backendMenuScope.call(this)
    return JSON.stringify([this.data.menuDate, this.currentMenuRoom()?.code || this.storageKey])
  },

  releaseFullstack() {
    this.fullstackReleased = true
    if (controlsImpl) return controlsImpl.fullstackControls.releaseFullstack.call(this)
    this.backendHealthToken = null
    this.fullstackRequest = null
    this.backendMarketRequest = null
    this.backendReportRequest = null
  }
}

for (const name of DELEGATED_METHODS) {
  fullstackControls[name] = function delegatedFullstackMethod(...args) {
    if (this.unloaded || this.fullstackReleased) return
    if (controlsImpl) return controlsImpl.fullstackControls[name].apply(this, args)
    return loadControlsImpl().then(
      mod => {
        if (this.unloaded || this.fullstackReleased) return
        return mod.fullstackControls[name].apply(this, args)
      },
      () => {
        if (!this.unloaded && !this.fullstackReleased && USER_VISIBLE_METHODS.has(name) &&
            typeof wx !== 'undefined' && typeof wx.showToast === 'function') {
          wx.showToast({ title: '后端模块加载失败，请重试。', icon: 'none' })
        }
      }
    )
  }
}

module.exports = { fullstackData, fullstackControls }
