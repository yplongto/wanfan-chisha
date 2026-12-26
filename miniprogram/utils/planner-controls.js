const { generatePlan, swapPlanDish, isDishAllowedByOptions } = require('./meal-planner')
const { money, readCents } = require('./shopping')
const rooms = require('./room-client')
const api = require('./backend-client')
const {
  MEAT_CHOICES,
  BUDGET_CHOICES,
  TASTE_QUICK_CHIPS,
  normalizeMeatRatio,
  meatLabelForRatio,
  normalizeBudgetTier,
  budgetValueForTier,
  parseTasteAvoidText,
  legacyTasteTextFromPlan,
  appendChipToTasteText,
  syncSurveyPrefsFromPlan,
  surveyFromLocal
} = require('./onboarding')

const defaultOptions = {
  mode: 'daily',
  servings: 2,
  meatRatio: 50,
  maxComp: 5,
  budget: 0,
  budgetTier: '不限',
  tasteAvoidText: '',
  flavors: [],
  avoidSpicy: false,
  avoidKeywords: [],
  excludeSeafood: false,
  seed: 0
}

const limits = { servings: [1, 8], maxComp: [1, 5], budget: [20, 180] }

function normalizePlanOptions(raw = {}) {
  const meatRatio = normalizeMeatRatio(raw.meatRatio)
  const budgetTier = normalizeBudgetTier(raw.budgetTier, raw.budget)
  const budget = budgetValueForTier(budgetTier)
  const rawTasteText = legacyTasteTextFromPlan(raw)
  const parsed = parseTasteAvoidText(rawTasteText)
  return {
    ...defaultOptions,
    ...raw,
    meatRatio,
    maxComp: 5,
    budgetTier,
    budget,
    tasteAvoidText: parsed.tasteAvoidText,
    avoidSpicy: parsed.avoidSpicy,
    flavors: parsed.flavors,
    avoidKeywords: parsed.avoidKeywords,
    excludeSeafood: parsed.excludeSeafood
  }
}

function asMenuDish(dish) {
  const { title, remark, notes, ingredients, steps, quickPack, backendRecipeId, recipeId } = dish
  const photo = dish.photoRef || dish.photo
  const identity = {
    ...(backendRecipeId ? { backendRecipeId } : {}),
    ...(recipeId ? { recipeId } : {})
  }
  if (!quickPack?.selected) return { title, ...identity, ...(photo ? { photo } : {}), ...(remark ? { remark } : {}), notes, ingredients, steps }
  const instruction = '核对净菜包的配料和有效期，按包装说明烹饪。'
  return {
    title,
    ...identity,
    ...(photo ? { photo } : {}),
    ...(remark ? { remark } : {}),
    notes: '1. ' + instruction,
    ingredients: [{ name: quickPack.keyword, amount: quickPack.amount, unit: quickPack.unit }],
    steps: [{ text: instruction, phase: 'prep' }]
  }
}

function pricePlanWithPacks(day, budget) {
  const costCents = day.dishes.reduce((sum, dish) => sum + (
    dish.quickPack?.selected ? readCents(dish.quickPack.priceText.slice(1)) ?? dish.costCents : dish.costCents
  ), 0)
  return { ...day, costCents, costText: '¥' + money(costCents), overBudget: Number(budget) > 0 && costCents > budget * 100 }
}

function mergeRetainedPlanDays(generatedDays, prevDays, planOptions) {
  if (!Array.isArray(prevDays) || !prevDays.length) return generatedDays
  return generatedDays.map(day => {
    const prev = prevDays.find(item => item && item.id === day.id)
    const kept = (prev?.dishes || []).filter(dish =>
      (dish?.manual === true || dish?.pinned === true) && isDishAllowedByOptions(dish, planOptions)
    )
    if (!kept.length) return day
    const keptTitles = new Set(kept.map(dish => dish.title))
    const pinnedKept = kept.filter(dish => dish.pinned === true && !dish.manual)
    const manualKept = kept.filter(dish => dish.manual === true)
    const autoDishes = day.dishes.filter(dish => !keptTitles.has(dish.title))
    return pricePlanWithPacks({
      ...day,
      dishes: [...pinnedKept, ...autoDishes, ...manualKept]
    }, planOptions.budget)
  })
}

const plannerData = {
  planOptions: defaultOptions,
  planTasteDraft: null,
  planBudgetLabel: '不限',
  budgetChoices: BUDGET_CHOICES,
  planMeatLabel: '均衡',
  planTasteLabel: '不限',
  tasteQuickChips: TASTE_QUICK_CHIPS,
  meatChoices: MEAT_CHOICES,
  planDays: [],
  activePlanDay: null,
  planMessage: '',
  planSaving: false,
  basketScope: 'menu'
}

const plannerControls = {
  refreshPlan(changes = {}, forceFirst = false, explicitSurveyPrefs = null, options = {}) {
    if (this._planTasteTimer) {
      clearTimeout(this._planTasteTimer)
      this._planTasteTimer = null
    }
    const effectiveChanges = (
      this._hasPendingTasteDraft &&
      !Object.hasOwn(changes, 'tasteAvoidText') &&
      this.data.planTasteDraft !== null &&
      this.data.planTasteDraft !== undefined
    )
      ? { tasteAvoidText: this.data.planTasteDraft, ...changes }
      : changes
    const planOptions = normalizePlanOptions({ ...this.data.planOptions, ...effectiveChanges })
    const hasChanges = Object.keys(effectiveChanges).length > 0
    if (hasChanges && !options?.saved) {
      const surveyPrefs = explicitSurveyPrefs || syncSurveyPrefsFromPlan(planOptions, this.local?.surveyPrefs || {})
      if (!this.saveLocal({ planOptions, surveyPrefs })) return false
    }
    this._hasPendingTasteDraft = false
    const sameIdentity = this._planStorageKey === this.storageKey
    this._planStorageKey = this.storageKey
    const prevDays = !options?.resetPlan && sameIdentity && Array.isArray(this.data.planDays) ? this.data.planDays : []
    const planDays = planOptions.mode === 'weekly'
      ? mergeRetainedPlanDays(generatePlan(planOptions), prevDays, planOptions)
      : []
    const oldId = this.data.activePlanDay?.id
    const activePlanDay = (!forceFirst && planDays.find(day => day.id === oldId)) || planDays[0] || null
    const tasteLabel = planOptions.tasteAvoidText || '不限'
    const surveySync = hasChanges && this.data.tab !== 'survey' ? surveyFromLocal(this.local) : {}
    this.setData({
      planOptions,
      planTasteDraft: null,
      planBudgetLabel: planOptions.budgetTier || '不限',
      planMeatLabel: meatLabelForRatio(planOptions.meatRatio),
      planTasteLabel: tasteLabel,
      planDays,
      activePlanDay,
      swipeOpen: '',
      planMessage: '',
      ...surveySync
    })
    return true
  },

  adjustPlanNumber(event) {
    const { key, delta } = event.currentTarget.dataset
    const [minimum, maximum] = limits[key]
    const value = Math.min(maximum, Math.max(minimum, this.data.planOptions[key] + Number(delta)))
    this.refreshPlan({ [key]: value })
  },

  pickBudgetTier(event) {
    const label = event.currentTarget.dataset.value
    if (!label) return
    this.refreshPlan({ budgetTier: label, budget: budgetValueForTier(label) })
  },

  pickMeat(event) {
    this.refreshPlan({ meatRatio: normalizeMeatRatio(event.currentTarget.dataset.value) })
  },

  editPlanTasteText(event) {
    const value = String(event?.detail?.value ?? '').slice(0, 120)
    if (this._planTasteTimer) clearTimeout(this._planTasteTimer)
    this._hasPendingTasteDraft = true
    this.setData({
      planTasteDraft: value,
      planTasteLabel: value.trim() || '不限'
    })
    const timer = setTimeout(() => {
      this._planTasteTimer = null
      if (!this.unloaded && this._hasPendingTasteDraft) {
        this.commitPlanTasteText()
      }
    }, 600)
    if (timer && typeof timer.unref === 'function') timer.unref()
    this._planTasteTimer = timer
  },

  commitPlanTasteText(event) {
    if (this._planTasteTimer) {
      clearTimeout(this._planTasteTimer)
      this._planTasteTimer = null
    }
    const hasEventVal = Boolean(event?.detail && typeof event.detail.value === 'string')
    if (!hasEventVal && !this._hasPendingTasteDraft) return
    const raw = hasEventVal
      ? event.detail.value
      : (this.data.planTasteDraft !== null && this.data.planTasteDraft !== undefined
          ? this.data.planTasteDraft
          : (this.data.planOptions?.tasteAvoidText || ''))
    const nextTrimmed = String(raw || '').trim().slice(0, 120)
    const prevTrimmed = String(this.data.planOptions?.tasteAvoidText || '').trim()
    if (nextTrimmed === prevTrimmed) {
      this._hasPendingTasteDraft = false
      if (this.data.planTasteDraft !== null) {
        this.setData({ planTasteDraft: null, planTasteLabel: prevTrimmed || '不限' })
      }
      return true
    }
    this._hasPendingTasteDraft = true
    return this.refreshPlan({ tasteAvoidText: nextTrimmed })
  },

  appendPlanTasteChip(event) {
    if (this._planTasteTimer) {
      clearTimeout(this._planTasteTimer)
      this._planTasteTimer = null
    }
    const chip = event.currentTarget.dataset.chip
    const baseText = (this._hasPendingTasteDraft && this.data.planTasteDraft !== null && this.data.planTasteDraft !== undefined)
      ? this.data.planTasteDraft
      : (this.data.planOptions.tasteAvoidText || '')
    const nextText = appendChipToTasteText(baseText, chip)
    this.refreshPlan({ tasteAvoidText: nextText })
  },

  pickPlanDay(event) {
    const day = this.data.planDays.find(item => item.id === event.currentTarget.dataset.id)
    if (day) this.setData({ activePlanDay: day, swipeOpen: '', planMessage: '' })
  },

  removePlannedDish(id) {
    const { activePlanDay, planOptions, planDays } = this.data
    if (!activePlanDay) return
    const day = pricePlanWithPacks({
      ...activePlanDay,
      dishes: activePlanDay.dishes.filter(dish => dish.id !== id)
    }, planOptions.budget)
    this.setData({
      activePlanDay: day,
      planDays: planDays.map(item => item.id === day.id ? day : item),
      swipeOpen: ''
    })
  },

  addCustomPlanDish(dish) {
    const { activePlanDay, planOptions, planDays } = this.data
    if (!activePlanDay) return false
    const customDish = {
      ...dish,
      costCents: Number(dish.costCents) || 0,
      priceText: dish.priceText || '¥0.00',
      category: dish.category || 'mixed',
      categoryLabel: dish.categoryLabel || '自选菜',
      manual: true
    }
    const day = pricePlanWithPacks({
      ...activePlanDay,
      dishes: [...activePlanDay.dishes, customDish]
    }, planOptions.budget)
    this.setData({
      activePlanDay: day,
      planDays: planDays.map(item => item.id === day.id ? day : item),
      swipeOpen: '',
      planMessage: ''
    })
    return true
  },

  swapPlannerDish(event) {
    const { planDays, activePlanDay, planOptions } = this.data
    const next = swapPlanDish(planDays, activePlanDay.id, event.currentTarget.dataset.id, planOptions)
    if (next === planDays) {
      this.setData({ planMessage: '当前条件下没有更多合适的同类菜。' })
    } else {
      const updated = next.map(day => pricePlanWithPacks(day, planOptions.budget))
      this.setData({
        planDays: updated,
        activePlanDay: updated.find(day => day.id === activePlanDay.id),
        swipeOpen: '',
        planMessage: ''
      })
    }
  },

  toggleQuickPack(event) {
    const { activePlanDay, planOptions } = this.data
    const id = event.currentTarget.dataset.id
    const dishes = activePlanDay.dishes.map(dish => {
      if (dish.id !== id || !dish.quickPack) return dish
      return { ...dish, quickPack: { ...dish.quickPack, selected: !dish.quickPack.selected } }
    })
    const day = pricePlanWithPacks({ ...activePlanDay, dishes }, planOptions.budget)
    this.setData({
      activePlanDay: day,
      planDays: this.data.planDays.map(item => item.id === day.id ? day : item),
      planMessage: ''
    })
  },

  planNormally() {
    return this.planForMenu({ recipeSource: 'hz' })
  },

  planFromFridge() {
    if (this.data.fridgeStatus !== 'ready') {
      const title = this.data.fridgeStatus === 'loading' ? '正在同步冰箱，请稍候。' : '冰箱暂时无法同步，请到冰箱页重试。'
      return wx.showToast({ title, icon: 'none' })
    }
    const fridge = this.fridgePlanInputs()
    if (!fridge.fridgeNames.length) {
      const title = this.data.fridgeItems.length ? '请先检查库存，或放入新食材。' : '冰箱还没记录食材，先放几样吧。'
      return wx.showToast({ title, icon: 'none' })
    }
    return this.planForMenu({ ...fridge, fridgeMenu: true, recipeSource: 'all' }, '库存里暂时凑不出符合条件的菜。')
  },

  async planForMenu(overrides, emptyMessage) {
    if (!this.requireMenuEditor()) return
    if (this._hasPendingTasteDraft && !this.commitPlanTasteText()) return
    const { planSaving, roomBusy, saving, deletingDish } = this.data
    if (this.planPending || planSaving || roomBusy || saving || deletingDish) return
    const room = this.currentMenuRoom()
    const targetDate = this.data.menuDate
    const targetRoomCode = room?.code || ''
    const targetFridgeRoomCode = this.data.room?.code || ''
    const targetStorageKey = this.storageKey || ''
    const targetSignedIn = Boolean(this.data.signedIn)
    const resolveFridgeScope = () => (
      this.data.room ? 'room' : (typeof this.usesCloudFridge === 'function' && this.usesCloudFridge() ? 'personal_cloud' : 'local')
    )
    const fridgeScope = resolveFridgeScope()
    const reqId = (this.planRequestId = (this.planRequestId || 0) + 1)
    this.planPending = reqId
    const isCurrent = () =>
      !this.unloaded &&
      this.planRequestId === reqId &&
      (this.storageKey || '') === targetStorageKey &&
      Boolean(this.data.signedIn) === targetSignedIn &&
      this.data.menuDate === targetDate &&
      (this.currentMenuRoom()?.code || '') === targetRoomCode &&
      (this.data.room?.code || '') === targetFridgeRoomCode &&
      resolveFridgeScope() === fridgeScope &&
      (!overrides.fridgeMenu || !this.data.fridgeStatus || this.data.fridgeStatus === 'ready')
    const dishes = this.activeMenuDishes()
    const kept = dishes.filter(dish => dish.pinned === true || (room
      ? dish.authorId !== room.selfId || !dish.planned
      : !dish.sample && !dish.planned))
    const currentPlanned = dishes.filter(dish => dish.planned && dish.pinned !== true).map(dish => dish.title)
    const recent = Array.isArray(this.recentRecommended) ? this.recentRecommended : []
    this.recommendStep = (this.recommendStep || 0) + 1
    const options = {
      ...this.data.planOptions, ...overrides, mode: 'daily',
      seed: `${Date.now().toString(36)}-${this.recommendStep}`,
      kept,
      pinnedTitles: kept.filter(dish => overrides.fridgeMenu || dish.pinned === true).map(dish => dish.title),
      excludedTitles: kept.map(dish => dish.title),
      previousTitles: overrides.fridgeMenu ? currentPlanned : [...currentPlanned, ...recent],
      recent
    }
    const eligibleFridge = typeof this.fridgePlanItems === 'function'
      ? this.fridgePlanItems()
      : (this.data.fridgeItems || []).filter(item => item && item.status !== 'review' && item.category !== '生活用品')
    let picked = null
    let headline = ''
    try {
      if (api.isConfigured()) {
        const hasLoading = typeof wx !== 'undefined' && typeof wx.showLoading === 'function'
        if (hasLoading) wx.showLoading({ title: overrides.fridgeMenu ? 'AI 盘冰箱中…' : 'AI 挑菜中…', mask: true })
        try {
          const res = await api.photoRequest(api.agentPlan({
            mode: overrides.fridgeMenu ? 'fridge' : 'normal',
            room_code: targetRoomCode || undefined,
            fridge_room_code: fridgeScope === 'room' ? (this.data.room?.code || undefined) : undefined,
            fridge_scope: fridgeScope,
            date: targetDate,
            servings: options.servings,
            meat_ratio: options.meatRatio,
            budget: options.budget || undefined,
            taste_avoid_text: String(options.tasteAvoidText || '').slice(0, 300),
            avoid_keywords: (options.avoidKeywords || []).slice(0, 30),
            fridge_items: eligibleFridge.slice(0, 80).map(i => ({ name: i.name, amount: i.amount ?? null, unit: i.unit || '', storedDate: i.storedDate || '', remark: i.remark || '' })),
            favorite_recipes: (this.data.recipeLibrary || []).map(r => r.title).filter(Boolean).slice(0, 120),
            kept_titles: (options.excludedTitles || []).slice(0, 50),
            recent_titles: (options.previousTitles || []).slice(0, 60)
          }), 16000)
          if (!isCurrent()) return
          if (res?.engine === 'openai_agent' && Array.isArray(res.dishes) && res.dishes.length) {
            picked = res.dishes
            headline = res.headline || ''
          }
        } catch (_) {
          // Fallback smoothly to deterministic local planner
        } finally {
          if (hasLoading && this.planRequestId === reqId && typeof wx.hideLoading === 'function') wx.hideLoading()
        }
      }
      if (!isCurrent()) return
      if (!picked) picked = generatePlan(options)[0]?.dishes
      const saved = await this.applyMenuPlan(picked, emptyMessage, headline)
      if (saved) {
        this.recentRecommended = [...recent, ...picked.map(d => d.title)].slice(-30)
      }
      return saved
    } finally {
      if (this.planPending === reqId) this.planPending = null
    }
  },

  usePlanDay() {
    if (this._hasPendingTasteDraft && !this.commitPlanTasteText()) return
    return this.applyMenuPlan(this.data.activePlanDay?.dishes)
  },

  async applyMenuPlan(choices, emptyMessage = '没有符合当前设置的菜品。', successTitle = '菜单已更新') {
    if (!this.requireMenuEditor()) return
    const { tab, planSaving, roomBusy, saving, deletingDish } = this.data
    if (planSaving || roomBusy || saving || deletingDish) return
    if (!choices?.length) {
      wx.showToast({ title: emptyMessage, icon: 'none' })
      return
    }
    const room = this.currentMenuRoom()
    const planned = choices.map(dish => ({
      ...asMenuDish(dish),
      id: 'planned-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 9),
      planned: true
    }))
    this.setData({ planSaving: true, ...(room ? { roomBusy: true } : {}) })
    try {
      if (room) {
        await this.mutateRoom(() => rooms.applyPlan({ code: room.code, date: this.data.menuDate, dishes: planned }))
      } else {
        const personal = this.personalDayDishes().filter(dish => dish.pinned === true || !dish.sample && !dish.planned)
        const names = new Set(personal.map(dish => dish.title))
        if (!this.saveDayMenu([...personal, ...planned.filter(dish => !names.has(dish.title))])) return
      }
      this.setData({ basketScope: 'menu', planMessage: '', swipeOpen: '' })
      this.applyDishes(this.activeMenuDishes())
      if (tab !== 'menu' && this.data.tab === tab) {
        this.switchTab({ currentTarget: { dataset: { tab: 'menu' } } })
      }
      const toastTitle = successTitle || '菜单已更新'
      wx.showToast({ title: toastTitle, icon: toastTitle.length > 7 ? 'none' : 'success' })
      return true
    } catch (error) {
      wx.showToast({ title: error.message || '本次排菜未保存，请重试。', icon: 'none' })
    } finally {
      this.setData({ planSaving: false, ...(room ? { roomBusy: false } : {}) })
    }
  },

  useWeekBasket() {
    if (this._hasPendingTasteDraft && !this.commitPlanTasteText()) return
    this.weekDishes = this.data.planDays.flatMap((day, index) =>
      day.dishes.map(dish => ({ ...asMenuDish(dish), recipeDay: dish.recipeDay ?? index + 1 }))
    )
    this.setData({ basketScope: 'week', tab: 'compare' })
    this.applyDishes(this.activeMenuDishes())
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
    this.loadShoppingOffers()
  },

  useMenuBasket() {
    this.setData({ basketScope: 'menu' })
    this.applyDishes(this.activeMenuDishes())
  }
}

module.exports = { plannerData, plannerControls }
