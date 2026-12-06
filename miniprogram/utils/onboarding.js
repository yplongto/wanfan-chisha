const SURVEY_PEOPLE_OPTIONS = ['1人', '2人', '3–4人', '5人+']
const SURVEY_DIET_OPTIONS = ['不限', '均衡', '偏荤', '偏素', '全素']
const SURVEY_DIFFICULTY_OPTIONS = ['不限', '新手', '家常', '挑战']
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
  蘑菇: /香菇|口蘑|金针菇|杏鲍菇|平菇|茶树菇|鹿茸菇|蟹味菇|白玉菇|菇|菌/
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

  const rawTokens = text
    .split(/[,，、；;。\n\r\t/／]+/)
    .flatMap(seg => seg.trim().split(/\s+/))
    .map(s => s.trim())
    .filter(Boolean)

  for (const token of rawTokens) {
    if (/^(?:不限|无|无忌口|都可以|随便)$/.test(token)) continue
    if (/^(?:不辣|免辣|忌辣|不要辣|不吃辣|不能吃辣)$/.test(token)) {
      avoidSpicy = true
      continue
    }
    if (/^(?:微辣|少辣|轻微辣|一点辣)$/.test(token)) {
      flavors.add('微辣')
      continue
    }
    if (/^(?:嗜辣|重辣|爱吃辣|特辣|麻辣|香辣|中辣|爆辣)$/.test(token)) {
      flavors.add('微辣')
      flavors.add('下饭')
      continue
    }
    if (/^(?:清淡|少油|少盐|不油腻|清淡口)$/.test(token)) {
      flavors.add('清淡')
      continue
    }
    if (/^(?:酸甜|甜口|酸甜口)$/.test(token)) {
      flavors.add('酸甜')
      continue
    }
    if (/^(?:下饭|重口|浓油赤酱|咸鲜)$/.test(token)) {
      flavors.add('下饭')
      continue
    }

    // 拆解「不吃香菜和胡萝卜」「不吃葱蒜、海鲜」等忌口词
    const stripped = token
      .replace(/^(?:不吃|不要|不能吃|忌吃|忌口|忌|避开|不放|少吃|去|免|讨厌)+/, '')
      .replace(/(?:过敏|不行|不要|不吃|等|之类的|类)+$/, '')
      .trim()
    if (!stripped) continue

    const parts = stripped.split(/[和与及或跟]+/).map(s => s.trim()).filter(Boolean)
    for (const part of parts) {
      if (!part || /^(?:辣|辣椒)$/.test(part)) {
        if (/辣/.test(part)) avoidSpicy = true
        continue
      }
      avoidSet.add(part)
      if (/海鲜|鱼|虾|蟹/.test(part)) {
        if (part === '海鲜') excludeSeafood = true
      }
    }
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

function difficultyLabelFromComp(maxComp) {
  const num = Number(maxComp)
  if (num <= 2) return '新手'
  if (num === 3) return '家常'
  if (num >= 4) return '挑战'
  return ''
}

function buildSurveyDerived(state) {
  const people = state.surveyPeople || ''
  const diet = state.surveyDiet || '均衡'
  const tasteText = String(state.surveyTasteText || '').trim()
  const difficulty = state.surveyDifficulty || ''
  const budget = state.surveyBudget || ''
  const selectedCount = [people, diet, tasteText, difficulty, budget].filter(Boolean).length
  return {
    surveyTasteSummary: tasteText,
    surveySelectedCount: selectedCount,
    surveyConfirmSummary: {
      people: people || '不限',
      diet: diet || '均衡',
      taste: tasteText || '不限',
      difficulty: difficulty || '不限',
      budget: budget || '不限'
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
    surveyTasteText: tasteText,
    surveyDifficulty: saved.difficulty || (opts.maxComp != null ? difficultyLabelFromComp(opts.maxComp) : ''),
    surveyBudget: saved.budget || (opts.budgetTier ? normalizeBudgetTier(opts.budgetTier, opts.budget) : '')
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

  // 口味忌口（自由输入智能解析）
  const parsed = parseTasteAvoidText(state.surveyTasteText || '')
  next.tasteAvoidText = parsed.tasteAvoidText
  next.avoidSpicy = parsed.avoidSpicy
  next.flavors = parsed.flavors
  next.avoidKeywords = parsed.avoidKeywords
  next.excludeSeafood = parsed.excludeSeafood

  // 做菜难度
  if (state.surveyDifficulty === '新手') next.maxComp = 2
  else if (state.surveyDifficulty === '家常') next.maxComp = 3
  else if (state.surveyDifficulty === '挑战' || state.surveyDifficulty === '不限') next.maxComp = 5

  // 单餐预算
  if (state.surveyBudget) {
    next.budgetTier = state.surveyBudget
    next.budget = budgetValueForTier(state.surveyBudget)
  }

  return next
}

function syncSurveyPrefsFromPlan(planOptions = {}, existingPrefs = {}) {
  const nextBudget = normalizeBudgetTier(planOptions.budgetTier, planOptions.budget)
  const nextDiet = meatLabelForRatio(planOptions.meatRatio)
  const nextPeople = peopleLabelFromServings(planOptions.servings)
  const nextDifficulty = existingPrefs.difficulty === '不限' && planOptions.maxComp === 5
    ? '不限'
    : difficultyLabelFromComp(planOptions.maxComp)
  const nextTasteText = legacyTasteTextFromPlan(planOptions)
  return {
    people: nextPeople || existingPrefs.people || '',
    diet: nextDiet,
    tasteText: nextTasteText,
    difficulty: nextDifficulty || existingPrefs.difficulty || '',
    budget: nextBudget
  }
}

const onboardingData = {
  surveyPeopleOptions: SURVEY_PEOPLE_OPTIONS,
  surveyDietOptions: SURVEY_DIET_OPTIONS,
  surveyDifficultyOptions: SURVEY_DIFFICULTY_OPTIONS,
  surveyBudgetOptions: SURVEY_BUDGET_OPTIONS,
  tasteQuickChips: TASTE_QUICK_CHIPS,
  surveyPeople: '',
  surveyDiet: '均衡',
  surveyTasteText: '',
  surveyDifficulty: '',
  surveyBudget: '',
  surveyTasteSummary: '',
  surveySelectedCount: 1,
  surveyConfirmOpen: false,
  surveyConfirmSummary: {
    people: '不限',
    diet: '均衡',
    taste: '不限',
    difficulty: '不限',
    budget: '不限'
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
      difficulty: 'surveyDifficulty',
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
      surveyTasteText: this.data.surveyTasteText,
      surveyDifficulty: this.data.surveyDifficulty,
      surveyBudget: this.data.surveyBudget,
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
      surveyTasteText,
      surveyDifficulty: this.data.surveyDifficulty,
      surveyBudget: this.data.surveyBudget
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
      surveyTasteText,
      surveyDifficulty: this.data.surveyDifficulty,
      surveyBudget: this.data.surveyBudget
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
      surveyTasteText: '',
      surveyDifficulty: '',
      surveyBudget: ''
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
      surveyTasteText: this.data.surveyTasteText,
      surveyDifficulty: this.data.surveyDifficulty,
      surveyBudget: this.data.surveyBudget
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
      tasteText: String(this.data.surveyTasteText || '').trim(),
      difficulty: this.data.surveyDifficulty,
      budget: this.data.surveyBudget
    }
    const mappedOptions = mapSurveyToPlanOptions(this.data, this.data.planOptions)
    this.saveLocal({ onboarded: true, surveyPrefs, planOptions: mappedOptions })
    this.refreshPlan(mappedOptions, false, surveyPrefs)
    const fromSettings = this.surveyReturnTab === 'settings'
    this.setData({
      surveyConfirmOpen: false,
      tab: fromSettings ? 'settings' : 'menu',
      ...(fromSettings ? { settingsPanel: 'main', settingsTitle: '设置', settingsField: '' } : {})
    })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
    wx.showToast({ title: '已记住你的饮食偏好', icon: 'success' })
  },

  skipOnboardingSurvey() {
    this.saveLocal({ onboarded: true })
    const fromSettings = this.surveyReturnTab === 'settings'
    this.setData({
      surveyConfirmOpen: false,
      tab: fromSettings ? 'settings' : 'menu',
      ...(fromSettings ? { settingsPanel: 'main', settingsTitle: '设置', settingsField: '' } : {})
    })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  }
}

module.exports = {
  SURVEY_PEOPLE_OPTIONS,
  SURVEY_DIET_OPTIONS,
  SURVEY_DIFFICULTY_OPTIONS,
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
