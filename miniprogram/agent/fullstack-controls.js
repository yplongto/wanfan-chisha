const api = require('../utils/backend-client')
const {
  adaptRecipeListItem, adaptRecipeDetail, adaptBlindBoxResponse, adaptBudgetOptimizeResponse,
  adaptGroceryResponse, adaptCitiesByRegion, adaptPriceRadar, adaptTimelineResponse,
  adaptSavingsReport, buildGroceryPayload, hashSeedToInt, resolveBackendRecipeId
} = require('./fullstack-adapter')
const { deductFridgeStock, money, shoppingList } = require('../utils/shopping')
const rooms = require('../utils/room-client')

const pageSize = 20
const categories = ['', 'meat', 'mixed', 'veg', 'soup', 'staple']
const sheetTitles = {
  connection: '全栈后端连接与健康检查',
  catalog: '精选 250+ 菜谱', recipe: '菜谱详情',
  budget: '预算盲盒与整桌省钱', note: '笔记导入', cooking: '开始做菜',
  cities: '选择比价城市', reports: '烹饪打卡与 7 日省钱周报'
}
const yuan = cents => '¥' + money(cents)
const message = error => error?.message || '服务暂不可用，请稍后重试。'
const notify = (title, icon = 'none') => wx.showToast({ title, icon })
const menuLocked = ({ saving, planSaving, roomBusy, deletingDish }) => saving || planSaving || roomBusy || deletingDish
const servingsOf = value => Math.max(1, Math.min(8, Math.round(Number(value) || 2)))
const idsOf = dishes => dishes.map(resolveBackendRecipeId).filter(Boolean)
const outcome = promise => promise.then(value => ({ value }), error => ({ error: message(error) }))

function groupsOfCities(cities) {
  return adaptCitiesByRegion(cities).map(({ region, cities }) => ({
    region, cities: cities.map(({ code, name }) => ({ code, name }))
  }))
}

function recipeDetail(raw) {
  const dish = adaptRecipeDetail(raw)
  const isSeasoning = item => item.pantry || item.category === '厨房常备调料'
  return {
    ...dish,
    mainIngredients: dish.ingredients.filter(item => !isSeasoning(item)),
    seasonings: dish.ingredients.filter(isSeasoning)
  }
}

function draftFromDish(dish) {
  return {
    title: dish.title,
    remark: '',
    notes: dish.notes,
    steps: dish.steps,
    ingredients: dish.ingredients.map(({ name, amount, unit }, index) => ({
      rowId: 'backend-' + index, name, amount: amount || '', unit
    })),
    ...(dish.backendRecipeId ? { backendRecipeId: dish.backendRecipeId } : {})
  }
}

function menuSignature(dishes) {
  return JSON.stringify(dishes.map(dish => [
    dish.id, resolveBackendRecipeId(dish), dish.title, dish.version, dish.pinned, dish.ingredients,
    dish.quickPack?.selected ?? dish.quickPackSelected
  ]))
}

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

const fullstackControls = {
  async probeBackendHealth(force = false) {
    const base = api.getApiBaseUrl()
    const ok = api.isConfigured()
    if (!force && this.data.backendChecking && this.data.backendAddress === base) return
    const token = {}
    this.backendHealthToken = token
    this.setData({ backendAddress: base, backendConfigured: ok, backendHealth: null, backendChecking: ok })
    if (!ok) return
    const health = await api.checkHealth(force).catch(error => ({ ok: false, error: message(error) }))
    if (token !== this.backendHealthToken) return
    const llmLabel = health.llmReady === true ? (health.llmModel ? '在线 · ' + health.llmModel : '在线')
      : health.llmReady === false ? '本地解析' : '未知'
    this.setData({ backendHealth: { ...health, llmLabel }, backendChecking: false })
  },

  editBackendAddress(event) {
    this.setData({ backendAddress: event.detail.value, fullstackError: '' })
  },

  saveBackendAddress(event) {
    try {
      api.setApiBaseUrl(event.currentTarget.dataset.clear ? '' : this.data.backendAddress)
    } catch (error) {
      return this.setData({ fullstackError: message(error) })
    }
    this.backendCityGroups = null
    this.backendReportToken = null
    this.setData({ fullstackError: '', backendHistory: null, backendReport: null, backendReportError: '', backendReportsLoading: false })
    this.resetBackendMarket()
    void this.probeBackendHealth(true)
  },

  releaseFullstack() {
    if (this._backendMarketTimer) {
      clearTimeout(this._backendMarketTimer)
      this._backendMarketTimer = null
    }
    this.fullstackRequest = null
    this.backendHealthToken = null
    this.backendMarketRequest = null
    this.backendReportToken = null
  },

  openFullstack(event) {
    const { sheet } = event.currentTarget.dataset
    if (!sheetTitles[sheet] || this.data.fullstackWriting) return
    const start = servingsOf(this.data.planOptions.servings)
    this.showFullstack(sheet, {
      ...(sheet === 'catalog' ? { fullstackRecipes: [], fullstackCatalogLoaded: false, fullstackHasMore: false } : {}),
      ...(sheet === 'budget' ? { fullstackBox: null, fullstackOptimization: null, fullstackServings: start,
        fullstackBudget: String(this.data.planOptions.budget || 30) } : {}),
      ...(sheet === 'note' ? { fullstackNote: '', fullstackNotePreview: null } : {}),
      ...(sheet === 'cooking' ? { fullstackTimeline: null, fullstackLogNote: '', fullstackRating: 5,
        fullstackLogged: false, fullstackServings: start } : {})
    })
    if (sheet === 'catalog') return this.searchFullstackRecipes()
    if (sheet === 'cities') return this.loadBackendCities()
    if (sheet === 'cooking') return this.loadFullstackTimeline()
    if (sheet === 'reports') return this.loadBackendReports()
  },

  showFullstack(sheet, extra = {}) {
    this.fullstackRequest = null
    this.setData({
      fullstackSheet: sheet, fullstackTitle: sheetTitles[sheet],
      fullstackBusy: false, fullstackError: '', ...extra
    })
  },

  closeFullstack() {
    if (this.data.fullstackWriting) return
    this.fullstackRequest = null
    this.fullstackOptimizationContext = null
    this.fullstackCookingContext = null
    this.setData({ fullstackSheet: '', fullstackBusy: false, fullstackError: '' })
  },

  async runFullstack(work) {
    if (!api.isConfigured()) return
    const token = {}
    this.fullstackRequest = token
    this.setData({ fullstackBusy: true, fullstackError: '' })
    try {
      const update = await work(() => this.fullstackRequest === token)
      if (this.fullstackRequest === token) this.setData(update)
    } catch (error) {
      if (this.fullstackRequest === token) this.setData({ fullstackError: message(error) })
    } finally {
      if (this.fullstackRequest === token) this.setData({ fullstackBusy: false })
    }
  },

  backendCityValue() {
    return this.data.backendCity?.code || this.data.area?.trim() || undefined
  },

  editFullstackQuery(event) {
    this.setData({ fullstackQuery: event.detail.value })
  },

  pickFullstackCategory(event) {
    this.setData({ fullstackCategory: Number(event.detail.value) })
    return this.searchFullstackRecipes()
  },

  searchFullstackRecipes() {
    this.fullstackSearch = {
      q: this.data.fullstackQuery.trim() || undefined,
      category: categories[this.data.fullstackCategory] || undefined
    }
    this.setData({ fullstackRecipes: [], fullstackCatalogLoaded: false, fullstackHasMore: false })
    return this.fetchFullstackRecipes(0)
  },

  moreFullstackRecipes() {
    if (!this.data.fullstackBusy && this.data.fullstackHasMore) {
      return this.fetchFullstackRecipes(this.data.fullstackRecipes.length)
    }
  },

  fetchFullstackRecipes(offset) {
    const previous = this.data.fullstackRecipes
    return this.runFullstack(async () => {
      const raw = await api.listRecipes({ ...this.fullstackSearch, limit: pageSize, offset })
      const recipes = raw.map(adaptRecipeListItem).map(({ backendRecipeId, title, categoryLabel, totalMinutes }) =>
        ({ backendRecipeId, title, categoryLabel, totalMinutes }))
      return {
        fullstackRecipes: [...previous, ...recipes],
        fullstackHasMore: raw.length === pageSize,
        fullstackCatalogLoaded: true
      }
    })
  },

  openFullstackRecipe(event) {
    const { id } = event.currentTarget.dataset
    this.fullstackRecipeId = id
    const servings = servingsOf(this.data.planOptions.servings)
    this.showFullstack('recipe', { fullstackRecipe: null, fullstackServings: servings })
    return this.loadFullstackRecipe()
  },

  backFullstackCatalog() {
    this.showFullstack('catalog')
  },

  loadFullstackRecipe() {
    const { fullstackServings: servings } = this.data
    const params = { servings, city: this.backendCityValue() }
    return this.runFullstack(async () => ({
      fullstackRecipe: recipeDetail(await api.getRecipeDetail(this.fullstackRecipeId, params))
    }))
  },

  stepFullstackServings(event) {
    const { fullstackSheet: sheet, fullstackServings: previous, fullstackWriting, fullstackBusy } = this.data
    if (fullstackWriting || (sheet === 'budget' && fullstackBusy)) return
    const servings = servingsOf(previous + Number(event.currentTarget.dataset.delta))
    if (servings === previous) return
    this.setData({ fullstackServings: servings, fullstackError: '', ...(sheet === 'recipe' ? { fullstackRecipe: null } : { fullstackBox: null }) })
    if (sheet === 'recipe') return this.loadFullstackRecipe()
  },

  useFullstackDraft(dish, menuOnly) {
    if (!this.requireMenuEditor() || menuLocked(this.data)) return false
    this.closeFullstack()
    if (menuOnly && this.data.room && !this.data.room.accountMenu && !this.data.isToday) this.selectMenuDate(this.data.todayKey)
    this.openAddDish({ currentTarget: { dataset: { menuOnly } } })
    this.setData({ draft: draftFromDish(dish) })
    return true
  },

  saveFullstackRecipe(event) {
    const { fullstackRecipe: recipe, fullstackBusy } = this.data
    if (!recipe || fullstackBusy) return
    const menuOnly = event.currentTarget.dataset.menu === true
    if (!this.useFullstackDraft(recipe, menuOnly)) return
    if (!menuOnly) this.setData({ editorTarget: 'recipes' })
    return this.saveDish()
  },

  editFullstackBudget(event) {
    this.setData({ fullstackBudget: event.detail.value, fullstackBox: null, fullstackError: '' })
  },

  drawFullstackBox() {
    const { fullstackBudget, fullstackServings: servings, fullstackBusy } = this.data
    if (fullstackBusy) return
    const budget = Number(fullstackBudget)
    if (!Number.isFinite(budget) || budget < 10 || budget > 300) {
      return this.setData({ fullstackError: '请输入 10–300 元的整桌预算。' })
    }
    this.fullstackBoxSeed = (this.fullstackBoxSeed ?? hashSeedToInt(Date.now())) + 1
    return this.runFullstack(async () => ({
      fullstackBox: adaptBlindBoxResponse(await api.generateBlindBox({
        budget, servings, city: this.backendCityValue(), seed: this.fullstackBoxSeed
      }))
    }))
  },

  async applyFullstackBox() {
    if (!this.requireMenuEditor()) return
    const { fullstackBox, fullstackBusy, fullstackWriting } = this.data
    if (fullstackBusy || fullstackWriting || menuLocked(this.data) || !fullstackBox?.dishes.length) return
    this.setData({ fullstackWriting: true })
    let applied
    try {
      if (this.data.room && !this.data.room.accountMenu && !this.data.isToday) this.selectMenuDate(this.data.todayKey)
      applied = await this.applyMenuPlan(fullstackBox.dishes)
    } finally {
      this.setData({ fullstackWriting: false })
    }
    if (applied) this.closeFullstack()
  },

  backendMenuScope() {
    return JSON.stringify([this.data.menuDate, this.currentMenuRoom()?.code || this.storageKey])
  },

  optimizeFullstackBudget() {
    if (this.data.fullstackBusy || this.data.fullstackWriting) return
    const dishes = this.activeMenuDishes()
    const eligible = dishes.map(dish => ({ ...dish, backendRecipeId: resolveBackendRecipeId(dish) }))
      .filter(dish => dish.backendRecipeId)
    this.fullstackOptimizationContext = null
    this.setData({ fullstackOptimization: null })
    if (!eligible.length || eligible.length > 12) {
      return this.setData({ fullstackError: '请在当前菜单加入 1–12 道精选菜后再试。' })
    }

    const scope = this.backendMenuScope()
    const signature = menuSignature(dishes)
    const city = this.backendCityValue()
    const payload = buildGroceryPayload(eligible, {
      city, servings: this.data.planOptions.servings, includeNextDay: false,
      pantryIngredients: deductFridgeStock(shoppingList(eligible), this.data.fridgeItems)
        .filter(item => item.stockCovered).map(item => item.name)
    })
    return this.runFullstack(async isCurrent => {
      const result = adaptBudgetOptimizeResponse(await api.optimizeBudget(payload))
      if (result.optimizedRecipeIds.length !== eligible.length || result.currentRecipeIds.length !== eligible.length ||
        result.currentRecipeIds.some((id, i) => id !== eligible[i].backendRecipeId)) {
        throw new Error('菜单中有菜谱已下架，请检查后重试。')
      }
      const entries = eligible.map((dish, index) => ({ dish, to: result.optimizedRecipeIds[index] }))
      if (isCurrent()) this.fullstackOptimizationContext = { scope, signature, city, servings: result.servings, entries }
      const { swaps } = result
      return { fullstackOptimization: {
        canApply: swaps.length > 0, before: entries.map(({ dish }) => dish.title).join('、'),
        after: entries.map(({ dish, to }) => swaps.find(swap => swap.toRecipeId === to)?.toName || dish.title).join('、'),
        currentPrice: yuan(result.currentPayableTotalCents), optimizedPrice: yuan(result.optimizedPayableTotalCents),
        savings: yuan(result.estimatedSavingsCents), uncovered: dishes.length - eligible.length
      } }
    })
  },

  async applyFullstackOptimization() {
    if (!this.requireMenuEditor()) return
    const context = this.fullstackOptimizationContext
    if (!context || this.data.fullstackBusy || this.data.fullstackWriting || menuLocked(this.data)) return
    const entries = context.entries.filter(({ dish, to }) => dish.backendRecipeId !== to)
    if (!entries.length) return
    const checkMenu = () => {
      if (context.scope !== this.backendMenuScope() || (!context.pending && context.signature !== menuSignature(this.activeMenuDishes()))) {
        throw new Error('菜单已变动，请重新计算换菜方案。')
      }
    }
    const room = this.currentMenuRoom()
    const date = this.data.menuDate
    this.setData({ fullstackWriting: true, fullstackError: '', ...(room ? { roomBusy: true } : { planSaving: true }) })
    let applied = false
    try {
      checkMenu()
      if (!context.pending) {
        const replacements = await Promise.all(entries.map(async ({ dish, to }) => {
          const detail = adaptRecipeDetail(await api.getRecipeDetail(to, { servings: context.servings, city: context.city }))
          const { title, notes, ingredients, steps, backendRecipeId } = detail
          const { id, pinned, planned, remark, version } = dish
          return {
            id, title, notes, steps, backendRecipeId,
            ...(pinned ? { pinned } : {}), ...(planned ? { planned } : {}),
            ...(remark ? { remark } : {}), ...(version != null ? { version } : {}),
            ingredients: ingredients.map(({ name, amount, unit }) => ({ name, amount, unit }))
          }
        }))
        checkMenu()
        context.pending = replacements
      }

      if (room) {
        while (context.pending.length) {
          const dish = context.pending[0]
          // 本地协作会保留未传的字段，换菜时清除原菜照片。
          await this.mutateRoom(() => rooms.updateDish({ code: room.code, date, dish: { ...dish, photo: '' } }))
          context.pending.shift()
        }
      } else {
        const byId = new Map(context.pending.map(dish => [dish.id, dish]))
        if (!this.saveDayMenu(this.personalDayDishes().map(dish => byId.get(dish.id) || dish))) {
          context.pending = null
          return
        }
        this.applyDishes(this.activeMenuDishes())
      }
      applied = true
    } catch (error) {
      this.setData({ fullstackError: message(error) })
    } finally {
      this.setData({ fullstackWriting: false, ...(room ? { roomBusy: false } : { planSaving: false }) })
    }
    if (applied) {
      this.closeFullstack()
      notify('已应用省钱方案', 'success')
    }
  },

  editFullstackNote(event) {
    this.setData({ fullstackNote: event.detail.value, fullstackNotePreview: null, fullstackError: '' })
  },

  parseFullstackNote() {
    const text = this.data.fullstackNote.trim()
    if (text.length < 6) return this.setData({ fullstackError: '请粘贴至少 6 个字符的做菜笔记。' })
    return this.runFullstack(async () => {
      const parsed = await api.importNote({ text, servings: servingsOf(this.data.planOptions.servings), save_to_private: false })
      const dish = recipeDetail(parsed.dish || parsed.recipe)
      if (!parsed.saved) delete dish.backendRecipeId
      return { fullstackNotePreview: { ...dish, message: parsed.message } }
    })
  },

  confirmFullstackNote() {
    if (this.data.fullstackNotePreview && !this.data.fullstackBusy) this.useFullstackDraft(this.data.fullstackNotePreview, false)
  },

  loadFullstackTimeline() {
    const dishes = this.activeMenuDishes()
    const recipeIds = [...new Set(idsOf(dishes))]
    const servings = this.data.fullstackServings
    const scope = this.backendMenuScope()
    const signature = menuSignature(dishes)
    this.fullstackCookingContext = { scope, signature, dishes, recipeIds, servings }
    if (!recipeIds.length || recipeIds.length > 40) {
      return this.setData({ fullstackTimeline: { nodes: [] }, fullstackError: recipeIds.length > 40 ? '时间轴最多支持 40 道精选菜。' : '' })
    }
    return this.runFullstack(async () => ({
      fullstackTimeline: adaptTimelineResponse(await api.getTimeline({ recipe_ids: recipeIds, servings }))
    }))
  },

  pickFullstackRating(event) {
    this.setData({ fullstackRating: Number(event.currentTarget.dataset.rating) })
  },

  editFullstackLogNote(event) {
    this.setData({ fullstackLogNote: event.detail.value })
  },

  async submitFullstackLog() {
    const context = this.fullstackCookingContext
    if (!context?.dishes.length || this.data.fullstackBusy || this.data.fullstackLogged || this.data.fullstackWriting || !api.isConfigured()) return
    const { scope, signature, dishes, recipeIds, servings } = context
    if (scope !== this.backendMenuScope() || signature !== menuSignature(this.activeMenuDishes())) {
      return this.setData({ fullstackError: '菜单已变动，请重新打开开始做菜。' })
    }
    const cents = deductFridgeStock(shoppingList(dishes), []).reduce((sum, item) => sum + (item.estimate || 0), 0)
    const dishIds = dishes.map(dish => dish.id).sort()
    const requestId = 'meal-' + this.data.menuDate + '-' + hashSeedToInt(JSON.stringify([scope, dishIds])).toString(36)
    this.setData({ fullstackWriting: true, fullstackError: '' })
    try {
      await api.createCookingLog({
        recipe_ids: recipeIds, dish_names: dishes.map(dish => dish.title), servings,
        rating: this.data.fullstackRating, note: this.data.fullstackLogNote.trim(),
        total_cost: cents / 100, consume_fridge: false, client_request_id: requestId
      })
      this.setData({ fullstackLogged: true })
      notify('烹饪打卡成功', 'success')
    } catch (error) {
      this.setData({ fullstackError: message(error) })
    } finally {
      this.setData({ fullstackWriting: false })
    }
  },

  loadBackendCities() {
    return this.runFullstack(async isCurrent => {
      const groups = this.backendCityGroups || groupsOfCities(await api.listCities())
      if (isCurrent()) this.backendCityGroups = groups
      const code = this.data.backendCity?.code
      const region = Math.max(0, groups.findIndex(group => group.cities.some(city => city.code === code)))
      return { fullstackRegions: groups.map(group => group.region), fullstackRegion: region, fullstackCities: groups[region]?.cities || [] }
    })
  },

  pickFullstackRegion(event) {
    const region = Number(event.detail.value)
    this.setData({ fullstackRegion: region, fullstackCities: this.backendCityGroups?.[region]?.cities || [] })
  },

  pickFullstackCity(event) {
    const city = this.data.fullstackCities.find(item => item.code === event.currentTarget.dataset.code)
    if (!city || !this.saveLocal({ backendCity: city })) return
    if (this._backendMarketTimer) {
      clearTimeout(this._backendMarketTimer)
      this._backendMarketTimer = null
    }
    this.backendMarketRequest = null
    this._backendMarketAttemptedKey = null
    this._backendRadarCity = null
    this.fullstackRequest = null
    this.fullstackOptimizationContext = null
    this.fullstackCookingContext = null
    this.setData({
      backendCity: city,
      fullstackSheet: '', fullstackBusy: false, fullstackError: '',
      backendMarketLoading: false, backendMarketError: '', backendGrocery: null, backendRadar: null
    })
    return this.loadBackendMarket()
  },

  backendMarketInput() {
    const { basketScope, planOptions, hidePantry, shopping } = this.data
    const dishes = basketScope === 'week' ? this.weekDishes || [] : this.activeMenuDishes()
    const city = this.backendCityValue()
    const options = {
      city, servings: planOptions.servings, excludePantryStaples: hidePantry,
      pantryIngredients: shopping.filter(item => item.alreadyHave).map(item => item.name)
    }
    const payload = buildGroceryPayload(dishes, options)
    return { payload, city, uncovered: dishes.length - payload.recipe_ids.length }
  },

  resetBackendMarket({ keepRadar = false } = {}) {
    if (this._backendMarketTimer) {
      clearTimeout(this._backendMarketTimer)
      this._backendMarketTimer = null
    }
    this.backendMarketRequest = null
    this._backendMarketAttemptedKey = null
    if (!keepRadar) this._backendRadarCity = null
    const patch = {}
    if (this.data.backendMarketLoading) patch.backendMarketLoading = false
    if (this.data.backendMarketError) patch.backendMarketError = ''
    if (this.data.backendGrocery) patch.backendGrocery = null
    if (!keepRadar && this.data.backendRadar) patch.backendRadar = null
    if (Object.keys(patch).length) this.setData(patch)
  },

  syncBackendMarket() {
    if (this.data.tab !== 'compare') this._backendMarketHasRun = false
    if (!this.backendMarketRequest && !this._backendMarketAttemptedKey) return
    const input = this.backendMarketInput()
    const key = JSON.stringify(input)
    if ((this.backendMarketRequest && this.backendMarketRequest.key !== key) ||
        (this._backendMarketAttemptedKey && this._backendMarketAttemptedKey !== key)) {
      const keepRadar = Boolean(this.data.backendRadar && this._backendRadarCity === (input.city || ''))
      this.resetBackendMarket({ keepRadar })
    }
  },

  async loadBackendMarket(opts) {
    if (!api.isConfigured()) return
    const automatic = opts?.automatic === true
    const input = this.backendMarketInput()
    const key = JSON.stringify(input)
    if (automatic && this._backendMarketAttemptedKey === key) return
    if (this.data.backendMarketLoading && this.backendMarketRequest?.key === key) return
    if (this._backendMarketTimer) {
      clearTimeout(this._backendMarketTimer)
      this._backendMarketTimer = null
    }
    if (automatic && this._backendMarketHasRun && !opts?._debounced) {
      const timer = setTimeout(() => {
        this._backendMarketTimer = null
        if (!this.unloaded && !this.fullstackReleased && this.data.tab === 'compare' && this.data.fridgeStatus === 'ready') {
          void this.loadBackendMarket({ automatic: true, _debounced: true })
        }
      }, 250)
      if (timer && typeof timer.unref === 'function') timer.unref()
      this._backendMarketTimer = timer
      return
    }
    const request = { key }
    this.backendMarketRequest = request
    this._backendMarketAttemptedKey = key
    this._backendMarketHasRun = true
    const { payload, city, uncovered } = input
    const cityKey = city || ''
    const reuseRadar = automatic && Boolean(this.data.backendRadar && this._backendRadarCity === cityKey)
    const count = payload.recipe_ids.length
    if (!count && reuseRadar) {
      this.setData({
        backendMarketLoading: false,
        backendMarketError: '加入精选菜谱后可查看同城比价。',
        backendGrocery: null
      })
      return
    }
    this.setData({
      backendMarketLoading: true,
      backendMarketError: '',
      backendGrocery: null,
      ...(reuseRadar ? {} : { backendRadar: null })
    })
    const [quote, radar] = await Promise.all([
      count && count <= 60 ? outcome(api.getGrocery(payload).then(adaptGroceryResponse)) : {},
      reuseRadar ? {} : outcome(api.getPriceRadar({ city }).then(adaptPriceRadar))
    ])
    if (this.backendMarketRequest !== request) return
    const strategy = quote.value?.bestBuyStrategy
    if (radar.value) this._backendRadarCity = cityKey
    this.setData({
      backendMarketLoading: false,
      backendMarketError: [
        quote.error && '同城比价：' + quote.error,
        !count && '加入精选菜谱后可查看同城比价。',
        count > 60 && '同城比价一次最多支持 60 道精选菜。',
        radar.error && '降价雷达：' + radar.error
      ].filter(Boolean).join('\n'),
      backendGrocery: quote.value ? {
        servings: quote.value.servings, uncovered, quotes: quote.value.platformQuotes,
        disclaimer: quote.value.pricing_disclaimer,
        strategy: strategy && {
          headline: strategy.headline, reason: strategy.reason, splitTotal: yuan(strategy.splitTotalPayableCents),
          splitLegs: strategy.splitLegs.map(leg => ({
            key: leg.key, name: leg.name, items: leg.itemNames.join('、'), total: yuan(leg.totalCents)
          }))
        }
      } : null,
      ...(reuseRadar ? {} : {
        backendRadar: radar.value ? {
          disclaimer: radar.value.disclaimer,
          items: radar.value.items.map(item => ({
            ...item, price: yuan(item.currentPackPriceCents), drop: yuan(item.dropAmountCents)
          }))
        } : null
      })
    })
  },

  async loadBackendReports() {
    // Older home pages still call this when opening settings. Fetch only for the report sheet.
    if (this.data.fullstackSheet !== 'reports' || !api.isConfigured() || this.data.backendReportsLoading) return
    const token = {}
    this.backendReportToken = token
    this.setData({ backendReportsLoading: true, backendReportError: '' })
    const formatLogDate = value => {
      const ts = typeof value === 'string' || typeof value === 'number' ? Date.parse(value) : NaN
      if (!Number.isFinite(ts)) return ''
      return new Date(ts + 8 * 3600000).toISOString().slice(0, 10)
    }
    try {
      const [history, report] = await Promise.all([
        outcome(api.getCookingLogs()),
        outcome(api.getSavingsReport(7).then(adaptSavingsReport))
      ])
      if (this.backendReportToken !== token) return
      const log = history.value
      const week = report.value
      this.setData({
        backendReportsLoading: false,
        backendReportError: [history.error && '打卡历史：' + history.error, report.error && '省钱周报：' + report.error].filter(Boolean).join('\n'),
        ...(log ? { backendHistory: {
          meals: log.total_meals,
          logs: (log.logs || []).map(item => ({
            id: item.id,
            date: formatLogDate(item.created_at),
            dishes: Array.isArray(item.dish_names) ? item.dish_names.join('、') : '',
            rating: item.rating,
            note: item.note || ''
          }))
        } } : {}),
        ...(week ? { backendReport: {
          weeklyMeals: week.weeklyMeals, spent: yuan(week.weeklySpentCents), saved: yuan(week.weeklySavedCents),
          dailyPoints: (week.dailyPoints || []).map(({ date, label, meals, savedAmountCents }) => ({ date, label, meals, saved: yuan(savedAmountCents) }))
        } } : {})
      })
    } catch (error) {
      if (this.backendReportToken !== token) return
      this.setData({
        backendReportsLoading: false,
        backendReportError: error?.message || '周报与打卡记录加载失败。'
      })
    }
  }
}

module.exports = { fullstackData, fullstackControls }
