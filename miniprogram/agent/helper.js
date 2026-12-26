const review = require('../utils/photo-review')
const {
  AGENT_EPOCH_KEY,
  MAX_LOCAL_FRIDGE_ITEMS,
  getSessionEpoch,
  bumpSessionEpoch,
  deltaTargetKey,
  mergeLocalDishes,
  mergeFridgeSafety,
  mergeLocalFridgeItems,
  applyAgentDeltaQueue
} = require('../utils/agent-delta')

function isHouseholdFridgeItem(item) {
  if (!item || typeof item !== 'object') return false
  const name = String(item.name || '').trim()
  return item.kind === '生活用品' || item.category === '生活用品' || (Boolean(name) && review.category(name) === '生活用品')
}

function isEligibleAgentFridgeItem(item) {
  if (!item || typeof item !== 'object' || !String(item.name || '').trim()) return false
  return item.status !== 'review' && !isHouseholdFridgeItem(item)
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
    ...safety
  }
}

function filterAgentFridgeItems(items) {
  return (Array.isArray(items) ? items : [])
    .slice(0, MAX_LOCAL_FRIDGE_ITEMS)
    .map(normalizeAgentFridgeItem)
    .filter(item => item && isEligibleAgentFridgeItem(item))
    .map(({ status: _s, kind: _k, category: _c, ...clean }) => clean)
}

const AGENT_CTX_KEY = 'wanfan_agent_ctx'
const AGENT_DELTA_KEY = 'wanfan_agent_delta'

const QUICK_PROMPTS = [
  { id: 'fridge', label: '🙏 清冰箱排菜', text: '优先消耗冰箱里放得比较久的食材，帮我安排今晚菜单并生成确认卡片。' },
  { id: 'scan', label: '📷 拍整箱入库', action: 'scan_fridge' },
  { id: 'recipe', label: '📋 粘贴菜谱', action: 'import_recipe' },
  { id: 'bento', label: '🍱 今晚+便当', text: '帮我安排今晚 2-3 道家常菜，顺便留一道适合明天带午饭便当的，控制在 35 元左右。' }
]

function buildAgentContext(raw = {}) {
  const planOptions = raw.planOptions && typeof raw.planOptions === 'object' ? raw.planOptions : {}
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
  const fridgeItems = filterAgentFridgeItems(rawFridgeItems)
  const localFridgeNames = rawFridgeItems.map(item => item.name)
  return {
    storageKey: typeof raw.storageKey === 'string' ? raw.storageKey.trim() : '',
    sessionEpoch: Number.isFinite(Number(raw.sessionEpoch)) ? Number(raw.sessionEpoch) : 0,
    fridgeScope,
    roomCode,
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
      avoidKeywords: Array.isArray(planOptions.avoidKeywords) ? planOptions.avoidKeywords : []
    },
    fridgeItems,
    rawFridgeItems,
    localFridgeNames,
    dishes: Array.isArray(raw.dishes)
      ? raw.dishes.slice(0, 25).map(dish => ({
        title: String(dish.title || '').trim(),
        pinned: Boolean(dish.pinned),
        planned: Boolean(dish.planned),
        ingredients: Array.isArray(dish.ingredients)
          ? dish.ingredients.map(i => ({ name: String(i.name || '').trim() })).filter(i => i.name)
          : []
      })).filter(dish => dish.title)
      : [],
    recipes: Array.isArray(raw.recipes)
      ? raw.recipes.slice(0, 30).map(r => ({ title: String(r.title || '').trim() })).filter(r => r.title)
      : []
  }
}

function summarizeActionCard(card) {
  if (!card || typeof card !== 'object') return null
  const payload = card.payload && typeof card.payload === 'object' ? card.payload : {}
  const type = String(card.type || '')
  const previewRows = []
  let confirmLabel = '确认应用'

  if (type === 'add_dishes' || type === 'replace_planned_dishes') {
    const dishes = Array.isArray(payload.dishes) ? payload.dishes : []
    for (const dish of dishes) {
      const ings = Array.isArray(dish.ingredients)
        ? dish.ingredients.slice(0, 4).map(i => i.name).filter(Boolean).join('、')
        : ''
      previewRows.push({
        head: dish.title || '家常菜',
        sub: dish.reason || dish.remark || ings || ''
      })
    }
    confirmLabel = type === 'replace_planned_dishes' ? '更新推荐菜单' : '加入菜单'
  } else if (type === 'update_fridge') {
    const added = Array.isArray(payload.added) ? payload.added : []
    const removed = Array.isArray(payload.removed_names) ? payload.removed_names : []
    for (const item of added) {
      const qty = item.amount != null && item.amount !== '' ? ` ${item.amount}${item.unit || ''}` : ''
      previewRows.push({
        head: `＋ ${item.name}${qty}`,
        sub: item.remark || (item.storedDate ? `放入 ${item.storedDate}` : '')
      })
    }
    for (const name of removed) {
      previewRows.push({ head: `− ${name}`, sub: '标记用完' })
    }
    confirmLabel = '同步到冰箱'
  } else if (type === 'save_recipes') {
    const recipes = Array.isArray(payload.recipes) ? payload.recipes : []
    for (const rec of recipes) {
      const stepCount = Array.isArray(rec.steps) ? rec.steps.length : 0
      const ingCount = Array.isArray(rec.ingredients) ? rec.ingredients.length : 0
      previewRows.push({
        head: rec.title || '新拿手菜',
        sub: rec.remark || `${ingCount} 项食材 · ${stepCount} 步做法`
      })
    }
    confirmLabel = '保存到拿手菜单'
  }

  return {
    id: String(card.id || ('act_' + Date.now())),
    type,
    title: String(card.title || confirmLabel),
    summary: String(card.summary || ''),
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
