const review = require('../utils/photo-review')
const { isEdibleFridgeItem } = require('../utils/fridge')
const { parseTasteAvoidText, splitAvoid } = require('../utils/onboarding')
const { currentWeek } = require('../utils/menu-calendar')
const { isDishAllowedByOptions } = require('../utils/meal-planner')
const {
  AGENT_EPOCH_KEY,
  MAX_LOCAL_FRIDGE_ITEMS,
  getSessionEpoch,
  bumpSessionEpoch,
  deltaTargetKey,
  mergeLocalDishes,
  mergeFridgeSafety,
  strictFridgeKey,
  mergeLocalFridgeItems,
  applyAgentDeltaQueue
} = require('../utils/agent-delta')

function isHouseholdFridgeItem(item) {
  if (!item || typeof item !== 'object') return false
  const name = String(item.name || '').trim()
  return item.kind === '生活用品' || item.category === '生活用品' || (Boolean(name) && review.category(name) === '生活用品')
}

function isEligibleAgentFridgeItem(item, today = currentWeek().todayKey) {
  if (!item || typeof item !== 'object' || !String(item.name || '').trim()) return false
  return isEdibleFridgeItem(item, today)
}

function normalizeAgentFridgeItem(item) {
  if (!item || typeof item !== 'object') return null
  const name = String(item.name || '').trim()
  if (!name) return null
  const safety = mergeFridgeSafety({}, item)
  if (isHouseholdFridgeItem(item)) {
    safety.kind = '生活用品'
    safety.category = '生活用品'
  }
  return {
    name,
    amount: item.amount ?? null,
    unit: String(item.unit || ''),
    storedDate: String(item.storedDate || ''),
    remark: String(item.remark || ''),
    ...(item.freshness === 'review' || item.status === 'review' && item.rawStatus != null ? { freshness: 'review' } : {}),
    ...safety
  }
}

function filterAgentFridgeItems(items, today) {
  return (Array.isArray(items) ? items : [])
    .slice(0, MAX_LOCAL_FRIDGE_ITEMS)
    .map(normalizeAgentFridgeItem)
    .filter(item => isEligibleAgentFridgeItem(item, today))
}

const AGENT_CTX_KEY = 'wanfan_agent_ctx'
const AGENT_DELTA_KEY = 'wanfan_agent_delta'

const QUICK_PROMPTS = [
  { id: 'fridge', label: '🙏 清冰箱排菜', text: '优先消耗冰箱里放得比较久的食材，帮我安排今晚菜单并生成确认卡片。' },
  { id: 'scan', label: '📷 拍整箱入库', action: 'scan_fridge' },
  { id: 'text', label: '📝 文字入库', action: 'parse_fridge' },
  { id: 'recipe', label: '📋 粘贴菜谱', action: 'import_recipe' },
  { id: 'bento', label: '🍱 今晚+便当', text: '帮我安排今晚 2-3 道家常菜，顺便留一道适合明天带午饭便当的，控制在 35 元左右。' }
]

const list = value => Array.isArray(value) ? value : []
const clean = (value, max) => typeof value === 'string' ? value.trim().slice(0, max) : ''
const strings = value => list(value).filter(v => typeof v === 'string' && v.trim())

function compactDishes(dishes) {
  return list(dishes).map(dish => ({
    title: clean(dish?.title, 50),
    pinned: Boolean(dish?.pinned),
    planned: Boolean(dish?.planned),
    ingredients: list(dish?.ingredients).slice(0, 25)
      .map(i => ({ name: clean(i?.name, 32) })).filter(i => i.name)
  })).filter(dish => dish.title)
}

function utf8ByteLength(text) {
  let size = 0
  for (let i = 0; i < text.length; i++) {
    const code = text.codePointAt(i)
    size += code < 0x80 ? 1 : code < 0x800 ? 2 : code < 0x10000 ? 3 : 4
    if (code > 0xffff) i++
  }
  return size
}

// Count the serialized body, including JSON escapes. Never silently shorten the
// user's request or remove dietary restrictions to make room for an attachment.
function fitAgentChatPayload(payload) {
  const context = { ...payload.context }
  const body = { ...payload, context, history: list(payload.history).slice() }
  const fits = () => utf8ByteLength(JSON.stringify(body)) < 88 * 1024
  if (body.room_code || !fits()) {
    context.fridge_items = list(context.fridge_items).map(({ remark, ...item }) => item)
    context.dishes = list(context.dishes).map(({ title, pinned, planned }) => ({ title, pinned, planned }))
  }
  if (fits()) return body
  delete context.recipes
  if (fits()) return body
  while (body.history.length) {
    body.history.shift()
    if (fits()) return body
  }
  delete context.dishes
  if (fits()) return body
  delete context.fridge_items
  if (fits()) return body
  throw new Error('请求内容过大，请精简文字后重试。')
}

function buildAgentContext(raw = {}) {
  const planOptions = raw.planOptions && typeof raw.planOptions === 'object' ? raw.planOptions : {}
  const taste = parseTasteAvoidText(planOptions.tasteAvoidText)
  const roomCode = typeof raw.roomCode === 'string' ? raw.roomCode.trim() : ''
  const menuRoomCode = typeof raw.menuRoomCode === 'string'
    ? raw.menuRoomCode.trim()
    : (Object.prototype.hasOwnProperty.call(raw, 'menuRoomCode') ? '' : roomCode)
  const fridgeScope = ['local', 'personal_cloud', 'room'].includes(raw.fridgeScope)
    ? raw.fridgeScope
    : (roomCode ? 'room' : 'local')
  const baseRaw = Array.isArray(raw.rawFridgeItems)
    ? raw.rawFridgeItems
    : Array.isArray(raw.fridgeItems)
      ? raw.fridgeItems
      : []
  const rawByName = new Map()
  for (const entry of baseRaw) {
    const normalized = normalizeAgentFridgeItem(entry)
    if (normalized && !rawByName.has(normalized.name) && rawByName.size < MAX_LOCAL_FRIDGE_ITEMS) {
      rawByName.set(normalized.name, normalized)
    }
  }
  if (Array.isArray(raw.localFridgeNames)) {
    for (const rawName of raw.localFridgeNames) {
      const name = String(rawName || '').trim()
      if (name && !rawByName.has(name) && rawByName.size < MAX_LOCAL_FRIDGE_ITEMS) {
        rawByName.set(name, normalizeAgentFridgeItem({ name, status: 'review' }))
      }
    }
  }
  const rawFridgeItems = [...rawByName.values()]
  const today = raw.todayKey || raw.menuDate || undefined
  if (Array.isArray(raw.rawFridgeItems) && Array.isArray(raw.fridgeItems)) {
    const eligible = new Set(filterAgentFridgeItems(raw.fridgeItems, today).map(item => item.name))
    for (const item of rawFridgeItems) if (!eligible.has(item.name)) item.freshness = 'review'
  }
  const fridgeItems = filterAgentFridgeItems(rawFridgeItems, today)
  const localFridgeNames = rawFridgeItems.map(item => item.name)
  return {
    storageKey: typeof raw.storageKey === 'string' ? raw.storageKey.trim() : '',
    sessionEpoch: Number.isFinite(Number(raw.sessionEpoch)) ? Number(raw.sessionEpoch) : 0,
    fridgeScope,
    fridgeRevision: Number.isSafeInteger(raw.fridgeRevision) && raw.fridgeRevision >= 0 ? raw.fridgeRevision : null,
    canEdit: raw.canEdit !== false,
    roomOffline: Boolean(raw.roomOffline),
    roomCode,
    selfId: clean(raw.selfId, 120),
    menuRoomCode,
    menuRoomAccountMenu: Boolean(raw.menuRoomAccountMenu),
    todayKey: typeof raw.todayKey === 'string' ? raw.todayKey.trim() : '',
    menuDate: typeof raw.menuDate === 'string' ? raw.menuDate.trim() : '',
    menuName: typeof raw.menuName === 'string' && raw.menuName.trim() ? raw.menuName.trim() : '我的菜单',
    area: typeof raw.area === 'string' ? raw.area.trim() : '',
    planOptions: {
      servings: Number(planOptions.servings) || 2,
      meatRatio: Number.isFinite(Number(planOptions.meatRatio)) ? Number(planOptions.meatRatio) : 50,
      budget: Number(planOptions.budget) || 0,
      tasteAvoidText: typeof planOptions.tasteAvoidText === 'string' ? planOptions.tasteAvoidText : '',
      allVeg: planOptions.allVeg === true || taste.allVeg,
      avoidKeywords: [...new Set([...strings(planOptions.avoidKeywords), ...strings(planOptions.avoidIngredients), ...taste.avoidKeywords].flatMap(splitAvoid))],
      avoidSpicy: planOptions.avoidSpicy === true || taste.avoidSpicy,
      excludeSeafood: planOptions.excludeSeafood === true || taste.excludeSeafood,
      flavors: strings(planOptions.flavors)
    },
    fridgeItems,
    rawFridgeItems,
    localFridgeNames,
    dishes: compactDishes(list(raw.dishes).slice(0, 25)),
    recipes: list(raw.recipes).slice(0, 30).map(r => ({ title: clean(r?.title, 50) })).filter(r => r.title)
  }
}

// Only explicit restrictions belong to the conversation's diet, never ordinary menu requests.
function chatDiet(text) {
  const clauses = text.replace(/[（(][^）)]*[）)]/g, group => group.replace(/[,，]/g, '、'))
    .replace(/([^，,。；;！？\n]{1,10})[,，](?=[^，,。；;！？\n]{1,10}过敏)/g,
      (match, head) => /^(?:我对|对)?[\u4e00-\u9fff]{1,4}$/.test(head) && !/过敏|想吃|喜欢|请|帮|提醒|另外/.test(head) ? head + '、' : match)
    .replace(/(不过敏|过敏(?!原)(?:反应|史|症状)?)([了的啊哦呢呀哈吧嘛啦哇哟耶]*)(?:[、\s/／]+|(?=[^\s、，,。；;！？\n:：了的啊哦呢呀哈吧嘛啦哇哟耶反应史原症状体质]))/g, '$1$2，')
    .replace(/(不能吃|不能碰|不行|忌口|过敏原)([了的啊哦呢呀哈吧嘛啦哇哟耶]*)(?:[、\s/／]+|(?=而|但是|不过(?!敏)|却|只是|对))/g, '$1$2，')
    .replace(/[、\s/／]+(?=[^、，,。；;！？\n]{0,12}(?:不过敏|(?:没有|无|不)(?:其他|别的|任何)?忌口|(?:无|没有)(?:其他|别的|任何)?过敏原))/g, '，')
    .split(/(?:并且|而且|同时|但是|不过(?!敏)|只是|却|且|但|而|[,，。；;!！?？\n]+)/).filter(Boolean)
  const restrictions = []
  for (let clause of clauses) {
    if (!/过敏|忌口|不能吃|不能碰|不吃|不放|不加|避开|不要放|不要加|别放|别加/.test(clause)) continue
    if (/不过敏|(?:没有|无|不)(?:其他|别的|任何)?忌口|(?:无|没有)(?:其他|别的|任何)?过敏原/.test(clause)) continue
    clause = clause.replace(/^.*?对(?=.+过敏)/, '对')
      .replace(/^[^过敏]*?(?=(?:忌口|不能吃|不能碰|不吃|不放|不加|避开|不要放|不要加|别放|别加)[^\s、，,。；;！？\n了的啊哦呢呀哈吧嘛啦哇哟耶~！!])/, '')
      .replace(/^(?:再提醒一下|提醒一下|忘了说|补充一下|另外|还有|其实|注意|今天|今晚)+/, '')
      .replace(/过敏(?!原)(?:反应|史|了)?(?:哦|哟|呢|请|麻烦|帮|所以|别|要|重新|换|给).*$/, '过敏')
    restrictions.push(clause)
  }
  const allVeg = /全素|纯素|严格素食/.test(text)
  if (!restrictions.length && !allVeg) return null
  const parsed = parseTasteAvoidText(restrictions.join('，'))
  const uncertain = restrictions.length > 0 && !parsed.avoidKeywords.length && !parsed.avoidSpicy ||
    parsed.avoidKeywords.some(word => /过敏|忌口|有些|某些|不确定|不知道|食物|食材/.test(word))
  return { ...parsed, allVeg, uncertain }
}

function withDiet(options, extra) {
  return {
    ...options,
    allVeg: options.allVeg || extra.allVeg,
    avoidKeywords: [...new Set([...(options.avoidKeywords || []), ...extra.avoidKeywords])],
    avoidSpicy: options.avoidSpicy || extra.avoidSpicy,
    excludeSeafood: options.excludeSeafood || extra.excludeSeafood
  }
}

function cardFitsDiet(type, payload, options, recheck = false) {
  if (type === 'update_fridge') {
    const added = payload?.added ?? []
    return Array.isArray(added) && (added.length || list(payload?.removed_names ?? payload?.removed).length) &&
      added.every(item => isDishAllowedByOptions({ title: item?.name, remark: item?.remark }, options))
  }
  const rows = type === 'save_recipes' ? payload?.recipes : payload?.dishes
  return Array.isArray(rows) && rows.length > 0 && rows.every(dish => {
    if (!isDishAllowedByOptions(dish, options)) return false
    if (!recheck) return true
    const named = value => typeof value === 'string' && value.trim()
    return list(dish.ingredients).length > 0 && dish.ingredients.every(i => named(i?.name || i)) &&
      (dish.steps == null || Array.isArray(dish.steps) && dish.steps.every(s => named(s?.text || s)))
  })
}

function checkedDay(value) {
  const day = clean(value, 11)
  const time = Date.parse(day + 'T00:00:00Z')
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !Number.isFinite(time) || new Date(time).toISOString().slice(0, 10) !== day) {
    throw new Error('日期无效，请重新生成卡片。')
  }
  return day
}

function normalizeLocalDish(raw, id, planned) {
  const title = clean(raw?.title, 50)
  if (!title) throw new Error('缺少菜名，请重新生成卡片。')
  for (const items of [raw.ingredients, raw.steps]) {
    if (items != null && (!Array.isArray(items) || items.some(v => !v || typeof v !== 'object' || Array.isArray(v)))) {
      throw new Error('食材或步骤格式无效，请重新生成卡片。')
    }
  }
  const ingredients = list(raw.ingredients).slice(0, 25).map(item => ({
    name: clean(item.name, 32),
    amount: Number.isFinite(item.amount) && item.amount > 0 && item.amount <= 100000 ? item.amount : null,
    unit: clean(item.unit, 10)
  })).filter(i => i.name)
  const steps = list(raw.steps).slice(0, 12).map(step => {
    const minutes = Number.isFinite(step.minutes) ? Math.min(180, Math.max(1, Math.trunc(step.minutes))) : 5
    const phase = ['prep', 'marinate', 'active_fry', 'parallel_cook', 'wait'].includes(step.phase) ? step.phase : 'active_fry'
    return { text: clean(step.text, 240), phase, minutes, timer: minutes >= 3 ? minutes * 60 : 0 }
  }).filter(step => step.text)
  const lines = steps.map((step, i) => (i + 1) + '. ' + step.text)
  if (ingredients.length) {
    lines.unshift('食材：' + ingredients.map(i => i.name + (i.amount == null ? '' : i.amount + i.unit)).join('、'))
  }
  return {
    id, title, ingredients, notes: clean(raw.notes, 1400) || lines.join('\n').slice(0, 1400),
    remark: clean(raw.reason || raw.remark, 120), ...(steps.length ? { steps } : {}), ...(planned ? { planned } : {})
  }
}

function normalizeLocalAction(card, payload, today, menuDate) {
  const result = { applied_to: 'client_local' }
  if (card.type === 'update_fridge') {
    const added = payload.added ?? []
    const removed = payload.removed_names ?? payload.removed ?? []
    if (!Array.isArray(added) || !Array.isArray(removed) || !(added.length || removed.length)) {
      throw new Error('没有有效的冰箱变更，请重新生成卡片。')
    }
    if (added.length > 25 || removed.length > 25) throw new Error('一次最多放入或移除 25 项食材。')
    result.added = added.map(raw => {
      const name = clean(raw?.name, 36)
      if (!name) throw new Error('缺少食材名称，请重新生成卡片。')
      const amount = raw.amount == null || raw.amount === '' ? null : raw.amount
      if (amount !== null && (!Number.isFinite(amount) || amount <= 0 || amount > 1000000)) {
        throw new Error('食材数量无效，请重新生成卡片。')
      }
      const item = normalizeAgentFridgeItem({
        ...raw, name, amount, unit: clean(raw.unit, 10), remark: clean(raw.remark, 200),
        storedDate: checkedDay(raw.storedDate || today)
      })
      if (['ok', 'verified', ''].includes(raw.status)) item.status = raw.status
      return item
    })
    result.removed = removed.map(value => {
      const name = clean(value, 36)
      if (!name) throw new Error('移除的食材名称无效。')
      return name
    })
    const removedKeys = new Set(result.removed.map(strictFridgeKey))
    if (result.added.some(item => removedKeys.has(strictFridgeKey(item.name)))) {
      throw new Error('同一种食材不能同时放入和移除，请分开操作。')
    }
    return result
  }
  const save = card.type === 'save_recipes'
  const field = save ? 'recipes' : 'dishes'
  const dishes = list(payload[field])
  const max = save ? 5 : 10
  if (!dishes.length || dishes.length > max) throw new Error('请一次提交 1–' + max + ' 道菜。')
  if (!save) result.date = checkedDay(payload.date || menuDate || today)
  result[field] = dishes.map((raw, index) => normalizeLocalDish(
    raw, 'ag_' + card.id + '_' + index, card.type === 'replace_planned_dishes'
  ))
  return result
}

function allowedFridgeAddition(item, options) {
  const name = clean(item?.name, 36)
  return Boolean(name && isEligibleAgentFridgeItem(item) &&
    isDishAllowedByOptions({ title: name, ingredients: [{ name }] }, options))
}

let cardSeq = 0

function summarizeActionCard(card) {
  if (!card || typeof card !== 'object') return null
  const payload = card.payload && typeof card.payload === 'object' ? card.payload : {}
  const type = card.type
  const previewRows = []
  let confirmLabel

  if (type === 'add_dishes' || type === 'replace_planned_dishes') {
    const dishes = list(payload.dishes)
    if (dishes.length > 10) return null
    for (const dish of dishes) {
      const head = clean(dish?.title, 50)
      if (!head) return null
      const ings = list(dish.ingredients).slice(0, 4).map(i => clean(i?.name, 32)).filter(Boolean).join('、')
      previewRows.push({ head, sub: clean(dish.reason || dish.remark, 120) || ings })
    }
    confirmLabel = type === 'replace_planned_dishes' ? '更新推荐菜单' : '加入菜单'
  } else if (type === 'update_fridge') {
    const added = list(payload.added)
    const removed = list(payload.removed_names ?? payload.removed)
    if (added.length > 25 || removed.length > 25) return null
    for (const item of added) {
      const name = clean(item?.name, 36)
      if (!name) return null
      const qty = Number.isFinite(item.amount) ? ` ${item.amount}${clean(item.unit, 10)}` : ''
      const date = clean(item.storedDate, 10)
      previewRows.push({ head: '＋ ' + name + qty, sub: clean(item.remark, 200) || (date ? '放入 ' + date : '') })
    }
    for (const name of removed) {
      if (!clean(name, 36)) return null
      previewRows.push({ head: '− ' + clean(name, 36), sub: '标记用完' })
    }
    confirmLabel = '同步到冰箱'
  } else if (type === 'save_recipes') {
    const recipes = list(payload.recipes)
    if (recipes.length > 5) return null
    for (const rec of recipes) {
      const head = clean(rec?.title, 50)
      if (!head) return null
      previewRows.push({
        head, sub: clean(rec.remark, 120) || `${list(rec.ingredients).length} 项食材 · ${list(rec.steps).length} 步做法`
      })
    }
    confirmLabel = '保存到拿手菜单'
  }
  if (!previewRows.length) return null
  const expectedRevision = card.expectedRevision ?? payload.expectedRevision
  return {
    id: clean(card.id, 80) || ('act_' + Date.now() + '_' + ++cardSeq),
    type,
    title: clean(card.title, 100) || confirmLabel,
    summary: clean(card.summary, 400),
    ...(Number.isInteger(expectedRevision) ? { expectedRevision } : {}),
    confirmLabel,
    payload,
    previewRows,
    applied: false,
    applying: false,
    error: ''
  }
}

module.exports = {
  AGENT_CTX_KEY,
  AGENT_DELTA_KEY,
  AGENT_EPOCH_KEY,
  MAX_LOCAL_FRIDGE_ITEMS,
  QUICK_PROMPTS,
  getSessionEpoch,
  bumpSessionEpoch,
  deltaTargetKey,
  buildAgentContext,
  chatDiet, withDiet, cardFitsDiet,
  compactDishes,
  fitAgentChatPayload,
  utf8ByteLength,
  normalizeLocalAction,
  allowedFridgeAddition,
  summarizeActionCard,
  isHouseholdFridgeItem,
  isEligibleAgentFridgeItem,
  normalizeAgentFridgeItem,
  filterAgentFridgeItems,
  mergeFridgeSafety,
  mergeLocalDishes,
  mergeLocalFridgeItems,
  applyAgentDeltaQueue
}
