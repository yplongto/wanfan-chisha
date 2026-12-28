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
const animalText = text => String(text).replace(/鱼香(?=肉丝|茄子|鸡蛋|豆腐|鸡丝|藕片|杏鲍菇|汁|酱)|杏鲍菇|蟹味菇|海鲜菇|鸡腿菇|鸡毛菜|贝贝南瓜|牛油果|素鸡|素鸭|素肉|素鹅|鱼腥草|羊肚菌|椰奶|豆奶|燕麦奶|奶白菜|植物蛋白|大豆蛋白|肉桂|贝果/g, ' ')
const animal = re => ({ source: re.source, test: text => re.test(animalText(text)) })
const soy = /大豆|豆制品|黄豆|毛豆|豆腐|豆浆|豆奶|豆皮|腐竹|豆干|香干|千张|百叶|豆豉|纳豆|生抽|老抽|酱油|豉油|素鸡|素鸭|素肉|豆花|豆油|豆瓣酱|味噌|腐乳/
const dairy = animal(/乳制品|奶制品|牛奶|牛乳|鲜奶|羊奶|酸奶|奶|乳清|炼乳|乳酪|芝士|黄油|干酪|起司/)
const shrimp = /鲜虾|大虾|虾|海米|开洋/
const crab = animal(/螃蟹|蟹/)
const fish = animal(/三文鱼|柴鱼|木鱼花|鱼|[鳗鳝鳕鲈鲫鲷鲳鳊鳜鳙]|石斑|龙利|多宝|比目|罗非|凤尾|竹荚/)
const shell = animal(/扇贝|干贝|贝|瑶柱|[蛤蚝蛏鲍螺蚬蚌]|牡蛎|青口|花甲|贻贝|海虹|西施舌/)
const sea = [shrimp, crab, fish, shell, /鱿|海鲜|海参|海蜇|八爪|乌贼/].map(p => p.source).join('|')
const egg = animal(/鸡蛋|鸭蛋|鹅蛋|鹌鹑蛋|蛋/)
const veganForbidden = animal(new RegExp([sea, dairy.source, egg.source,
 /[牛猪羊鸡鸭鹅]肉|肉|牛|猪|羊|鸡|鸭|鹅|排骨|大排|骨头?汤|高汤|肝|血|杂|肠|火腿|培根|腊|毛肚|蜂蜜|里脊|内脏|琵琶腿/.source].join('|')))
const compounds = { 虾蟹: ['虾','蟹'], 鱼虾: ['鱼','虾'], 牛羊: ['牛肉','羊肉'], 猪牛: ['猪肉','牛肉'], 葱姜蒜: ['葱','姜','蒜'], 葱蒜: ['葱','蒜'], 葱姜: ['葱','姜'], 姜蒜: ['姜','蒜'], 蛋奶: ['蛋','奶'] }
function splitAvoid(word) {
 const key = String(word || '').trim().replace(/^不吃/, '').trim()
 return Object.hasOwn(compounds, key) ? compounds[key] : [key]
}
const tomato = /番茄|西红柿|洋柿子/
const potato = /土豆|马铃薯|洋芋/
const seafood = animal(new RegExp(sea + '|海带|紫菜'))
const beef = animal(/牛(?!奶|乳)/)
const lamb = animal(/羊(?!奶|乳)/)
const pork = /猪|五花肉|排骨|大排|里脊|肉末|肉馅|肉丝|瘦肉|培根|火腿|腊肠|红烧肉/
const chicken = animal(/鸡(?!蛋)|琵琶腿/)
const duck = animal(/鸭(?!蛋)|老鸭|烤鸭/)
const AVOID_CATEGORY_PATTERNS = {
 香菜: /香菜|芫荽/, 葱蒜: /葱|蒜|韭/, 葱姜蒜: /葱|姜|蒜/,
 海鲜: seafood, 水产: seafood, 水产海鲜: seafood, 海产品: seafood,
 虾: shrimp, 鲜虾: shrimp, 虾仁: shrimp, 蟹: crab, 螃蟹: crab, 鱼: fish, 鱼肉: fish, 贝: shell, 贝类: shell,
 牛羊: animal(/牛|羊/), 牛肉: beef, 牛: beef, 羊肉: lamb, 羊: lamb,
 猪肉: pork, 猪: pork, 鸡肉: chicken, 鸡: chicken, 鸭肉: duck, 鸭: duck,
 内脏: animal(/内脏|肝|肚|肠|腰花|心脏|[鸡鸭鹅猪牛羊][心腰肾]|肺|脑|杂|血|胗/),
 菌菇: /菇|菌|口蘑|木耳/, 蘑菇: /菇|菌|口蘑/,
 坚果: /坚果|花生|腰果|核桃|杏仁|巴旦木|开心果|榛子|松子|夏威夷果|碧根果/,
 花生: /落花生|花生/, 糖: /糖/, 蛋: egg, 蛋类: egg,
 鸡蛋: /鸡蛋|蛋液|蛋黄|蛋白|蛋清|炒蛋|煎蛋|蒸蛋|卤蛋|荷包蛋|滑蛋|蛋花|蛋汤|蛋羹|蛋饼|蛋卷|蛋炒饭/,
 牛奶: dairy, 奶: dairy, 牛乳: dairy, 乳制品: dairy, 奶制品: dairy,
 大豆: soy, 黄豆: soy, 豆制品: soy, 大豆蛋白: soy, 番茄: tomato, 西红柿: tomato, 土豆: potato, 马铃薯: potato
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
function parseTasteAvoidText(rawText = '') {
 const text = String(rawText || '').trim().slice(0, 600)
 const allVeg = /全素|纯素|严格素食/.test(text)
 const flavors = new Set()
 const avoidSet = new Set()
 let avoidSpicy = false
 const applyFlavorToken = word => {
  if (/^(?:不限|无|无忌口|都可以|随便)$/.test(word)) return true
  if (/^(?:辣|辣椒|辛辣|太辣|很辣|太辛辣|不辣|免辣|忌辣|不要辣|不吃辣|不能吃辣)$/.test(word)) {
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
  .replace(/[（(]([^（）()]*)[）)]/g, (_, body) => {
   const foods = body.split(/[、,，；;\s]+/).filter(w => w && !/^(?:严重|重度|极度|轻微|高度|中度|轻度|需送医|会休克|过敏史?)$/.test(w))
   return foods.length ? '、' + foods.join('、').replace(/^(?:包括|例如|尤其是?|如)[:：]?/, '') + '、' : ''
  })
  .replace(/[（()）]|(?:我是|我要|只吃|改成|要求|想吃)?(?:全素|纯素|严格素食)者?/g, '、')
  .replace(/(?:严重|重度|极度|轻微(?!辣)|高度|中度|轻度)的?(?=[^，,。；;]*过敏)/g, '')
  .replace(/(不过敏|过敏(?!原)(?:反应|史|症状)?)([了的啊哦呢呀哈吧嘛啦哇哟耶]*)(?:[、\s/／]+|(?=[^\s、，,。；;！？\n:：了的啊哦呢呀哈吧嘛啦哇哟耶反应史原症状体质]))/g, '$1$2，')
  .replace(/(忌口|过敏原)([了的啊哦呢呀哈吧嘛啦哇哟耶]*)(?:[、\s/／]+|(?=而|但是|不过(?!敏)|却|只是|对))/g, '$1$2，')
  .replace(/[、\s/／]+(?=[^、，,。；;！？\n]{0,12}(?:不过敏|(?:没有|无|不)(?:其他|别的|任何)?忌口|(?:无|没有)(?:其他|别的|任何)?过敏原))/g, '，')
  .split(/(?:但是|不过(?!敏)|只是|并且|而且|同时|且|但|而|却|[,，。；;!！?？\r\n]+)/)
  .filter(Boolean)
 const subjectPrefixRe = /^(?:(?:我们家的|我们家|我们的|我家的|我家|我们|我的|我|家里的|家里人|家里|家人|宝宝|孩子|小孩|小朋友|儿子|女儿|老公|老婆|爸妈|爸爸|妈妈|老人|孕妇)(?:的)?)+/
 const actionPrefixRe = /^(?:(?:全都|全部|都|均|全|也|平时|一直)*(?:过敏原[:：]?|忌口[:：]?|有|对|一?吃(?:到|了|过)?|一?碰到|不能碰|不爱吃|不喜欢吃|不喜欢|不要放|不要加|不要吃|不要|别吃|别放|别加|别要|别用|别(?=辣|太|很)|不能吃|不吃|不放|不加|忌吃|忌口|忌|避开|少吃|少放|免放|去(?!皮|骨)|免(?!洗)|讨厌))+|^对+/
 const rawTokens = []
 for (const clause of clauses) {
  let prefer = false
  let preferFlavor = false
  let parallel = []
  let group = -1
  for (const word of clause.replace(/\s*[:：]\s*/g, '：').split(/以及|[、\s/／和与及或跟]+/).filter(Boolean)) {
   const token = word.replace(/^(?:请|麻烦|帮忙|帮我)+/, '').replace(subjectPrefixRe, '')
   if (/^对/.test(token)) group = rawTokens.length
   if (/不过敏|(?:无|没有|不)(?:其他|别的|任何)?忌口|(?:无|没有)(?:其他|别的|任何)?过敏原/.test(token)) {
    if (group >= 0) rawTokens.length = group
    group = -1
    continue
   }
   const restrictSuffix = /(?:过敏|不能吃|不能碰|不吃|不爱吃|不喜欢|不放|不要|不加|免放|别吃|别放|别加|忌口?|避开|讨厌|不行)/.test(token) ||
    /^(?:不辣|免辣|忌辣|不要辣|不吃辣|不能吃辣|别辣|别太辣|不要太辣)[了的啊哦呢呀哈吧嘛啦哇哟耶]*$/.test(token)
   if (actionPrefixRe.test(token) || /过敏/.test(token) || restrictSuffix) {
    if (prefer && (/过敏/.test(token) || (preferFlavor && restrictSuffix)) && !actionPrefixRe.test(token)) rawTokens.push(...parallel)
    prefer = false
    preferFlavor = false
   }
   if (/^(?:喜欢|爱吃|想吃|偏爱)/.test(token) && !/过敏/.test(token) && !restrictSuffix) {
    prefer = true
    parallel = []
    preferFlavor = applyFlavorToken(token) || applyFlavorToken(token.replace(/^(?:喜欢|爱吃|想吃|偏爱)(?:吃|喝)?/, ''))
   } else if (prefer) {
    if (/^(?:微辣|少辣|轻微辣|一点辣|嗜辣|重辣|爱吃辣|特辣|麻辣|香辣|中辣|爆辣|清淡|少油|少盐|不油腻|清淡口|酸甜|甜口|酸甜口|下饭|重口|浓油赤酱|咸鲜)$/.test(token)) applyFlavorToken(token)
    else parallel.push(token)
   }
   if (/过敏|不吃|不能吃|不能碰|忌|不放|不要|不加|免放|不行/.test(token)) group = -1
   if (!prefer) rawTokens.push(token)
  }
 }
 for (const token of rawTokens) {
  if (applyFlavorToken(token)) continue
  const part = token
   .replace(subjectPrefixRe, '')
   .replace(actionPrefixRe, '')
   .replace(subjectPrefixRe, '')
   .replace(actionPrefixRe, '')
   .replace(/(?:(?:全都|全部|都|均|全|也|就|总)*(?:严重|重度|极度|轻微|高度|容易|有点|稍微|会|很|非常|特别|就)*有?过敏(?:原|反应|症状|史)?|不能碰|不能吃|不爱吃|不喜欢|别吃|别放|别加|免放|忌口?|避开|讨厌|不行|不要|不吃|不放|不加|等|之类的|之类|类|[了的啊哦呢呀哈吧嘛啦哇哟耶~！!])+$/, '')
   .replace(/(?:全都|全部|都|均|全|也)+$/, '')
   .trim()
  if (!part) continue
  if (applyFlavorToken(part)) continue
  splitAvoid(part).forEach(word => avoidSet.add(word))
 }
 return {
  tasteAvoidText: text,
  avoidSpicy, allVeg,
  flavors: [...flavors],
  avoidKeywords: [...avoidSet],
  excludeSeafood: avoidSet.has('海鲜') || avoidSet.has('水产') || avoidSet.has('水产海鲜') || avoidSet.has('海产品')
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
 const budgetTier = state.surveyBudget || '不限'
 return {
  ...currentPlanOptions, ...parseTasteAvoidText(state.surveyTasteText),
  servings: ({ '1人': 1, '3–4人': 4, '5人+': 6 })[state.surveyPeople] || 2,
  meatRatio: meatRatioForLabel(state.surveyDiet),
  budgetTier, budget: budgetValueForTier(budgetTier), maxComp: 5
 }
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
  const nextState = { ...this.data, [key]: nextVal }
  this.setData({
   [key]: nextVal,
   ...buildSurveyDerived(nextState)
  })
 },
 editSurveyTasteText(event) {
  const surveyTasteText = event.detail.value
  const nextState = { ...this.data, surveyTasteText }
  this.setData({
   surveyTasteText,
   ...buildSurveyDerived(nextState)
  })
 },
 appendSurveyTasteChip(event) {
  const chip = event.currentTarget.dataset.chip
  const surveyTasteText = appendChipToTasteText(this.data.surveyTasteText, chip)
  const nextState = { ...this.data, surveyTasteText }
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
  const nextState = this.data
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
  const { isDishAllowedByOptions } = require('./meal-planner')
  const dayMenus = { ...this.local.dayMenus }
  for (const date in dayMenus) {
   dayMenus[date] = dayMenus[date].filter(d => !d.sample || isDishAllowedByOptions(d, mappedOptions))
  }
  if (!this.saveLocal({ onboarded: true, surveyPrefs, planOptions: mappedOptions, dayMenus })) return false
  this.applyDishes?.(this.activeMenuDishes())
  this.refreshPlan(mappedOptions, false, surveyPrefs, { saved: true })
  const fromSettings = this.surveyReturnTab === 'settings'
  this.setData({
   surveyConfirmOpen: false,
   tab: fromSettings ? 'settings' : 'menu',
   ...(fromSettings ? { settingsPanel: 'main', settingsTitle: '设置', settingsField: '' } : {})
  })
  wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  wx.showToast({ title: '已记住你的饮食偏好', icon: 'none' })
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
 AVOID_CATEGORY_PATTERNS, animalText, veganForbidden, splitAvoid, mapSurveyToPlanOptions,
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
