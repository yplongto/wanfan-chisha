const SURVEY_PEOPLE_OPTIONS = ['1人', '2人', '3–4人', '5人+']
const SURVEY_DIET_OPTIONS = ['不限', '均衡', '偏荤', '偏素', '全素']
const SURVEY_BUDGET_OPTIONS = ['不限', '20元内', '20–40元', '40元+']
const TASTE_QUICK_CHIPS = ['不辣', '微辣', '不吃香菜', '不吃葱蒜', '不吃海鲜', '不吃内脏', '不吃香菇', '不吃胡萝卜']

const MEAT_CHOICES = [
  { key: 'any', value: -1, label: '不限' },
  { key: 'balanced', value: 50, label: '均衡' },
  { key: 'meat', value: 75, label: '偏荤' },
  { key: 'veg', value: 25, label: '偏素' },
  { key: 'vegan', value: 0, label: '全素' }
]

const BUDGET_CHOICES = [
  { label: '不限', budget: 0 },
  { label: '20元内', budget: 20 },
  { label: '20–40元', budget: 40 },
  { label: '40元+', budget: 0 }
]

const AVOID_CATEGORY_PATTERNS = {
  香菜: /香菜|芫荽/,
  葱蒜: /葱|蒜|洋葱|韭/,
  海鲜: /虾|蟹|鱼|蛤|贝|蚝|鱿|海鲜|花甲|蛏|螺|鲍|鳗|鳝|海带|紫菜|海参/,
  牛羊: /牛|羊/,
  内脏: /肝|肚|肠|腰|心|肺|脑|杂|血|鸭血|猪血|毛肚|肥肠|腰花|鸡胗|鸭胗|胗/,
  菌菇: /香菇|口蘑|金针菇|杏鲍菇|平菇|木耳|茶树菇|鹿茸菇|蟹味菇|白玉菇|菇|菌/,
  蘑菇: /香菇|口蘑|金针菇|杏鲍菇|平菇|茶树菇|鹿茸菇|蟹味菇|白玉菇|菇|菌/,
  坚果: /坚果|花生|花生酱|腰果|核桃|杏仁|巴旦木|开心果|榛子|松子|夏威夷果|碧根果/,
  鸡蛋: /鸡蛋|鲜鸡蛋|土鸡蛋|鸡蛋干|蛋液|蛋黄|蛋白|蛋清|炒蛋|煎蛋|蒸蛋|卤蛋|荷包蛋|滑蛋|蛋花|蛋汤|蛋羹|蛋饼|蛋卷/,
  牛奶: /牛奶|鲜奶|纯牛奶|奶粉|炼乳|奶酪|芝士|黄油|奶油|酸奶/,
  乳制品: /乳制品|牛奶|鲜奶|纯牛奶|羊奶|奶粉|炼乳|奶酪|乳酪|芝士|黄油|奶油|酸奶/,
  大豆: /大豆|黄豆|毛豆|豆腐|豆浆|豆皮|腐竹|豆干|香干|千张|豆豉|黄豆酱|纳豆/
}

function normalizeMeatRatio(value) {
  const num = Number(value)
  if (num === -1 || num === 0 || num === 25 || num === 50 || num === 75) return num
  if (num === 100) return 75
  return 50
}

function meatLabelForRatio(value) {
  const normalized = normalizeMeatRatio(value)
  return MEAT_CHOICES.find(item => item.value === normalized)?.label || '均衡'
}

function meatRatioForLabel(label) {
  return MEAT_CHOICES.find(item => item.label === label)?.value ?? 50
}

function normalizeBudgetTier(tier, fallbackBudget) {
  if (SURVEY_BUDGET_OPTIONS.includes(tier)) return tier
  const num = Number(fallbackBudget)
  if (!Number.isFinite(num) || num <= 0 || num === 65 || num >= 120) return '不限'
  if (num <= 25) return '20元内'
  if (num <= 45) return '20–40元'
  return '40元+'
}

function budgetValueForTier(tier) {
  return BUDGET_CHOICES.find(item => item.label === tier)?.budget ?? 0
}

/**
 * 解析用户自由输入的口味忌口文本（如「微辣，不吃香菜，不吃内脏，不吃香菇，胡萝卜」）
 * 返回：tasteAvoidText、avoidSpicy、flavors、avoidKeywords、excludeSeafood
 */
function parseTasteAvoidText(rawText = '') {
  const text = String(rawText || '').trim().slice(0, 120)
  if (!text) {
    return {
      tasteAvoidText: '',
      avoidSpicy: false,
      flavors: [],
      avoidKeywords: [],
      excludeSeafood: false
    }
  }
  const flavors = new Set()
  const avoidSet = new Set()
  let avoidSpicy = false
  let excludeSeafood = false

  const applyFlavorToken = word => {
    if (/^(?:不限|无|无忌口|都可以|随便)$/.test(word)) return true
    if (/^(?:辣|辣椒|辛辣|不辣|免辣|忌辣|不要辣|不吃辣|不能吃辣)$/.test(word)) {
      avoidSpicy = true
      return true
    }
    if (/^(?:微辣|少辣|轻微辣|一点辣)$/.test(word)) {
      flavors.add('微辣')
      return true
    }
    if (/^(?:嗜辣|重辣|爱吃辣|特辣|麻辣|香辣|中辣|爆辣)$/.test(word)) {
      flavors.add('微辣')
      flavors.add('下饭')
      return true
    }
    if (/^(?:清淡|少油|少盐|不油腻|清淡口)$/.test(word)) {
      flavors.add('清淡')
      return true
    }
    if (/^(?:酸甜|甜口|酸甜口)$/.test(word)) {
      flavors.add('酸甜')
      return true
    }
    if (/^(?:下饭|重口|浓油赤酱|咸鲜)$/.test(word)) {
      flavors.add('下饭')
      return true
    }
    return false
  }

  const clauses = text
    .split(/(?:但是|不过(?!敏)|只是|但|并且|而且|同时|且|[,，。；;!！?？\r\n]+)/)
    .filter(Boolean)
  const rawTokens = []
  const negAvoidRe = /不过敏|(?:无|没有|不)忌口|(?:无|没有)过敏原/
  for (const clause of clauses) {
    const parts = clause.split(/以及|[、\s/／和与及或跟]+/).filter(Boolean)
    const hasPositiveAllergy = parts.some(part => /过敏/.test(part) && !negAvoidRe.test(part))
    if (negAvoidRe.test(clause) && !hasPositiveAllergy) continue
    for (const part of parts) {
      if (negAvoidRe.test(part)) continue
      rawTokens.push(part)
    }
  }

  const subjectPrefixRe = /^(?:(?:我们家的|我们家|我们的|我家的|我家|我们|我的|我|家里的|家里人|家里|家人|宝宝|孩子|小孩|小朋友|儿子|女儿|老公|老婆|爸妈|爸爸|妈妈|老人|孕妇)(?:的)?)+/
  const actionPrefixRe = /^(?:(?:全都|全部|都|均|全|也|平时|一直)*(?:对|一?吃(?:到|了|过)?|一?碰到|不要放|不要加|不要吃|不要|不能吃|不吃|不放|不加|忌吃|忌口|忌|避开|少吃|少放|免放|去(?!皮|骨)|免(?!洗)|讨厌))+|^对+/

  for (const token of rawTokens) {
    if (applyFlavorToken(token)) continue

    // 拆解「不吃香菜和胡萝卜」「我鸡蛋过敏」「我女儿对鸡蛋过敏」「我家小朋友吃花生会过敏」「不要放鸡蛋」等忌口词
    const part = token
      .replace(subjectPrefixRe, '')
      .replace(actionPrefixRe, '')
      .replace(subjectPrefixRe, '')
      .replace(actionPrefixRe, '')
      .replace(/(?:(?:全都|全部|都|均|全|也|就|总)*(?:严重|重度|极度|轻微|高度|容易|有点|稍微|会|很|非常|特别|就)*(?:过敏原|过敏)|不行|不要|不吃|不能吃|不放|不加|等|之类的|之类|类)+$/, '')
      .replace(/(?:全都|全部|都|均|全|也)+$/, '')
      .trim()
    if (!part) continue
    if (applyFlavorToken(part)) continue
    avoidSet.add(part)
    if (part === '海鲜') excludeSeafood = true
  }

  return {
    tasteAvoidText: text,
    avoidSpicy,
    flavors: [...flavors],
    avoidKeywords: [...avoidSet],
    excludeSeafood
  }
}

function legacyTasteTextFromPlan(planOptions = {}) {
  if (typeof planOptions.tasteAvoidText === 'string') return planOptions.tasteAvoidText.trim()
  const parts = []
  if (planOptions.taste && planOptions.taste !== '不限') parts.push(planOptions.taste)
  else if (planOptions.avoidSpicy) parts.push('不辣')
  else if (Array.isArray(planOptions.flavors) && planOptions.flavors.length) parts.push(...planOptions.flavors)
  if (Array.isArray(planOptions.avoidIngredients) && planOptions.avoidIngredients.length) {
    parts.push(...planOptions.avoidIngredients.filter(item => item && item !== '无忌口'))
  } else if (planOptions.excludeSeafood) {
    parts.push('不吃海鲜')
  }
  return [...new Set(parts)].join('，')
}

function appendChipToTasteText(currentText, chip) {
  const cleanChip = String(chip || '').trim()
  if (!cleanChip) return String(currentText || '').trim()
  const current = String(currentText || '').trim()
  const parts = current ? current.split(/[,，、；;\n]+/).map(s => s.trim()).filter(Boolean) : []
  if (parts.includes(cleanChip)) {
    return parts.filter(item => item !== cleanChip).join('，')
  }
  return [...parts, cleanChip].join('，')
}

function peopleLabelFromServings(servings) {
  const num = Number(servings)
  if (num === 1) return '1人'
  if (num === 2) return '2人'
  if (num === 3 || num === 4) return '3–4人'
  if (num >= 5) return '5人+'
  return ''
}

function buildSurveyDerived(state) {
  const people = state.surveyPeople || ''
  const diet = state.surveyDiet || '均衡'
  const budget = state.surveyBudget || ''
  const tasteText = String(state.surveyTasteText || '').trim()
  const selectedCount = [people, diet, budget, tasteText].filter(Boolean).length
  return {
    surveyTasteSummary: tasteText,
    surveySelectedCount: selectedCount,
    surveyConfirmSummary: {
      people: people || '不限',
      diet: diet || '均衡',
      budget: budget || '不限',
      taste: tasteText || '不限'
    }
  }
}

function surveyFromLocal(local = {}) {
  const saved = local.surveyPrefs || {}
  const opts = local.planOptions || {}
  const tasteText = typeof saved.tasteText === 'string'
    ? saved.tasteText
    : legacyTasteTextFromPlan(opts)
  const base = {
    surveyPeople: saved.people || (opts.servings != null ? peopleLabelFromServings(opts.servings) : ''),
    surveyDiet: saved.diet || (opts.meatRatio != null ? meatLabelForRatio(opts.meatRatio) : '均衡'),
    surveyBudget: saved.budget || (opts.budgetTier ? normalizeBudgetTier(opts.budgetTier, opts.budget) : ''),
    surveyTasteText: tasteText
  }
  return {
    ...base,
    ...buildSurveyDerived(base),
    surveyConfirmOpen: false
  }
}

function mapSurveyToPlanOptions(state, currentPlanOptions = {}) {
  const next = { ...currentPlanOptions }
  // 几人食
  if (state.surveyPeople === '1人') next.servings = 1
  else if (state.surveyPeople === '2人') next.servings = 2
  else if (state.surveyPeople === '3–4人') next.servings = 4
  else if (state.surveyPeople === '5人+') next.servings = 6

  // 荤素偏好（默认均衡）
  next.meatRatio = meatRatioForLabel(state.surveyDiet || '均衡')

  // 单餐预算
  if (state.surveyBudget) {
    next.budgetTier = state.surveyBudget
    next.budget = budgetValueForTier(state.surveyBudget)
  }

  // 口味忌口（选填，自由输入智能解析）
  const parsed = parseTasteAvoidText(state.surveyTasteText || '')
  next.tasteAvoidText = parsed.tasteAvoidText
  next.avoidSpicy = parsed.avoidSpicy
  next.flavors = parsed.flavors
  next.avoidKeywords = parsed.avoidKeywords
  next.excludeSeafood = parsed.excludeSeafood

  // 已移除做菜难度筛选，统一不限复杂度
  next.maxComp = 5

  return next
}

function syncSurveyPrefsFromPlan(planOptions = {}, existingPrefs = {}) {
  const nextBudget = normalizeBudgetTier(planOptions.budgetTier, planOptions.budget)
  const nextDiet = meatLabelForRatio(planOptions.meatRatio)
  const nextPeople = peopleLabelFromServings(planOptions.servings)
  const nextTasteText = legacyTasteTextFromPlan(planOptions)
  return {
    people: nextPeople || existingPrefs.people || '',
    diet: nextDiet,
    budget: nextBudget,
    tasteText: nextTasteText
  }
}

const onboardingData = {
  surveyPeopleOptions: SURVEY_PEOPLE_OPTIONS,
  surveyDietOptions: SURVEY_DIET_OPTIONS,
  surveyBudgetOptions: SURVEY_BUDGET_OPTIONS,
  tasteQuickChips: TASTE_QUICK_CHIPS,
  surveyPeople: '',
  surveyDiet: '均衡',
  surveyBudget: '',
  surveyTasteText: '',
  surveyTasteSummary: '',
  surveySelectedCount: 1,
  surveyConfirmOpen: false,
  surveyConfirmSummary: {
    people: '不限',
    diet: '均衡',
    budget: '不限',
    taste: '不限'
  }
}

const onboardingControls = {
  openWelcomePage() {
    this.cancelDishSwipe()
    this.setData({
      tab: 'welcome',
      swipeOpen: '',
      menuSheet: false,
      surveyConfirmOpen: false
    })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  },

  startFromWelcome() {
    this.surveyReturnTab = 'welcome'
    this.setData({
      tab: 'survey',
      ...surveyFromLocal(this.local)
    })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  },

  openSurveyFromSettings() {
    this.surveyReturnTab = 'settings'
    this.setData({
      tab: 'survey',
      swipeOpen: '',
      menuSheet: false,
      ...surveyFromLocal(this.local)
    })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  },

  leaveSurveyPage() {
    if (this.data.surveyConfirmOpen) {
      return this.closeSurveyConfirm()
    }
    const target = this.surveyReturnTab === 'settings' ? 'settings' : 'welcome'
    this.setData({
      tab: target,
      ...(target === 'settings' ? { settingsPanel: 'main', settingsTitle: '设置', settingsField: '' } : {})
    })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  },

  pickSurveyOption(event) {
    const { field, value } = event.currentTarget.dataset
    const map = {
      people: 'surveyPeople',
      diet: 'surveyDiet',
      budget: 'surveyBudget'
    }
    const key = map[field]
    if (!key) return
    const nextVal = key === 'surveyDiet'
      ? value
      : (this.data[key] === value ? '' : value)
    const nextState = {
      surveyPeople: this.data.surveyPeople,
      surveyDiet: this.data.surveyDiet,
      surveyBudget: this.data.surveyBudget,
      surveyTasteText: this.data.surveyTasteText,
      [key]: nextVal
    }
    this.setData({
      [key]: nextVal,
      ...buildSurveyDerived(nextState)
    })
  },

  editSurveyTasteText(event) {
    const surveyTasteText = event.detail.value
    const nextState = {
      surveyPeople: this.data.surveyPeople,
      surveyDiet: this.data.surveyDiet,
      surveyBudget: this.data.surveyBudget,
      surveyTasteText
    }
    this.setData({
      surveyTasteText,
      ...buildSurveyDerived(nextState)
    })
  },

  appendSurveyTasteChip(event) {
    const chip = event.currentTarget.dataset.chip
    const surveyTasteText = appendChipToTasteText(this.data.surveyTasteText, chip)
    const nextState = {
      surveyPeople: this.data.surveyPeople,
      surveyDiet: this.data.surveyDiet,
      surveyBudget: this.data.surveyBudget,
      surveyTasteText
    }
    this.setData({
      surveyTasteText,
      ...buildSurveyDerived(nextState)
    })
  },

  resetSurvey() {
    const blank = {
      surveyPeople: '',
      surveyDiet: '均衡',
      surveyBudget: '',
      surveyTasteText: ''
    }
    this.setData({
      ...blank,
      ...buildSurveyDerived(blank)
    })
  },

  submitSurvey() {
    const nextState = {
      surveyPeople: this.data.surveyPeople,
      surveyDiet: this.data.surveyDiet,
      surveyBudget: this.data.surveyBudget,
      surveyTasteText: this.data.surveyTasteText
    }
    this.setData({
      ...buildSurveyDerived(nextState),
      surveyConfirmOpen: true
    })
  },

  closeSurveyConfirm() {
    this.setData({ surveyConfirmOpen: false })
  },

  finishOnboardingSurvey() {
    const surveyPrefs = {
      people: this.data.surveyPeople,
      diet: this.data.surveyDiet || '均衡',
      budget: this.data.surveyBudget,
      tasteText: String(this.data.surveyTasteText || '').trim()
    }
    const mappedOptions = mapSurveyToPlanOptions(this.data, this.data.planOptions)
    if (!this.saveLocal({ onboarded: true, surveyPrefs, planOptions: mappedOptions })) return false
    this.refreshPlan(mappedOptions, false, surveyPrefs, { saved: true })
    const fromSettings = this.surveyReturnTab === 'settings'
    this.setData({
      surveyConfirmOpen: false,
      tab: fromSettings ? 'settings' : 'menu',
      ...(fromSettings ? { settingsPanel: 'main', settingsTitle: '设置', settingsField: '' } : {})
    })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
    wx.showToast({ title: '已记住你的饮食偏好', icon: 'success' })
    return true
  },

  skipOnboardingSurvey() {
    if (!this.saveLocal({ onboarded: true })) return false
    const fromSettings = this.surveyReturnTab === 'settings'
    this.setData({
      surveyConfirmOpen: false,
      tab: fromSettings ? 'settings' : 'menu',
      ...(fromSettings ? { settingsPanel: 'main', settingsTitle: '设置', settingsField: '' } : {})
    })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
    return true
  }
}

module.exports = {
  SURVEY_PEOPLE_OPTIONS,
  SURVEY_DIET_OPTIONS,
  SURVEY_BUDGET_OPTIONS,
  TASTE_QUICK_CHIPS,
  MEAT_CHOICES,
  BUDGET_CHOICES,
  AVOID_CATEGORY_PATTERNS,
  normalizeMeatRatio,
  meatLabelForRatio,
  meatRatioForLabel,
  normalizeBudgetTier,
  budgetValueForTier,
  parseTasteAvoidText,
  legacyTasteTextFromPlan,
  appendChipToTasteText,
  syncSurveyPrefsFromPlan,
  onboardingData,
  onboardingControls,
  surveyFromLocal
}
