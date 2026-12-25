const MAX_LOCAL_FRIDGE_ITEMS = 80
const MAX_APPLIED_ACTION_IDS = 50
const AGENT_EPOCH_KEY = 'wanfan_session_epoch'

let memorySessionEpoch = 0

function getSessionEpoch() {
  let stored = 0
  try {
    if (typeof wx !== 'undefined' && typeof wx.getStorageSync === 'function') {
      stored = Number(wx.getStorageSync(AGENT_EPOCH_KEY)) || 0
    }
  } catch (_) {}
  if (stored > memorySessionEpoch) memorySessionEpoch = stored
  return memorySessionEpoch
}

function bumpSessionEpoch() {
  const next = getSessionEpoch() + 1
  memorySessionEpoch = next
  let persisted = false
  try {
    if (typeof wx !== 'undefined' && typeof wx.setStorageSync === 'function') {
      wx.setStorageSync(AGENT_EPOCH_KEY, next)
      persisted = true
    }
  } catch (_) {}
  return { epoch: next, persisted }
}

function mergeLocalDishes(existing = [], incoming = [], replacePlanned = false) {
  const base = replacePlanned
    ? existing.filter(d => d && (d.pinned === true || (!d.sample && !d.planned)))
    : existing.filter(Boolean)
  const seen = new Set(base.map(d => d.title))
  const appended = incoming.filter(d => d && d.title && !seen.has(d.title))
  if (replacePlanned && !appended.length) return existing.filter(Boolean)
  return [...base, ...appended]
}

// Keep the same explicit acknowledgements as the shared fridge. Quantities
// and computed freshness labels cannot resolve a review.
function mergeFridgeSafety(previous = {}, incoming = {}) {
  const flags = {}
  for (const key of ['kind', 'category']) {
    if (previous[key] === '生活用品' || incoming[key] === '生活用品') flags[key] = '生活用品'
  }
  if (incoming.status === 'review' || (previous.status === 'review' && !['ok', 'verified', ''].includes(incoming.status))) {
    flags.status = 'review'
  }
  return flags
}

function mergeLocalFridgeItems(existing = [], added = [], removed = [], todayKey = '', { strictLimit = false } = {}) {
  const byName = new Map()
  for (const item of Array.isArray(existing) ? existing : []) {
    if (item && typeof item.name === 'string' && item.name.trim()) {
      byName.set(item.name.trim(), item)
    }
  }
  for (const raw of Array.isArray(added) ? added : []) {
    const name = String(raw?.name || '').trim().slice(0, 36)
    if (!name) continue
    const previous = byName.get(name) || {}
    const { status, ...prev } = previous
    const hasAmount = raw.amount != null && raw.amount !== ''
    const safety = mergeFridgeSafety(previous, raw)
    if (safety.kind) safety.category = safety.kind
    byName.set(name, {
      ...prev,
      name,
      amount: hasAmount ? raw.amount : (prev.amount ?? null),
      unit: hasAmount ? String(raw.unit || '').trim().slice(0, 10) : (prev.unit || String(raw.unit || '').trim().slice(0, 10)),
      storedDate: String(raw.storedDate || prev.storedDate || todayKey || '').trim().slice(0, 10),
      ...(raw.remark || prev.remark ? { remark: String(raw.remark || prev.remark).trim().slice(0, 200) } : {}),
      ...safety
    })
  }
  for (const rawName of Array.isArray(removed) ? removed : []) {
    const name = String(rawName || '').trim()
    if (name) byName.delete(name)
  }
  const items = [...byName.values()]
  if (strictLimit) {
    if (items.length > MAX_LOCAL_FRIDGE_ITEMS) {
      return { ok: false, error: `冰箱最多记录 ${MAX_LOCAL_FRIDGE_ITEMS} 种食材，请先移除部分食材后再放入。`, items: items.slice(0, MAX_LOCAL_FRIDGE_ITEMS) }
    }
    return { ok: true, error: '', items }
  }
  return items.slice(0, MAX_LOCAL_FRIDGE_ITEMS)
}

function deltaTargetKey(entry, defaultDate = '') {
  if (!entry || typeof entry !== 'object') return ''
  if (entry.type === 'add_dishes' || entry.type === 'replace_planned_dishes') {
    return `menu:${entry.date || defaultDate}`
  }
  if (entry.type === 'save_recipes') return 'recipes'
  if (entry.type === 'update_fridge') return 'fridge'
  return ''
}

function applyAgentDeltaQueue(queue, {
  storageKey = '',
  sessionEpoch = null,
  menuDate = '',
  todayKey = '',
  local = {},
  saveLocal
}) {
  const remaining = []
  const blockedTargets = new Set()
  const appliedIds = new Set(Array.isArray(local?.appliedAgentActions) ? local.appliedAgentActions : [])
  let currentLocal = local || {}
  let dishesChanged = false
  let fridgeChanged = false
  let errorMessage = ''

  const commit = (changes, actionId) => {
    const nextChanges = { ...changes }
    if (actionId) {
      const nextIds = [...appliedIds, actionId].slice(-MAX_APPLIED_ACTION_IDS)
      nextChanges.appliedAgentActions = nextIds
    }
    const ok = saveLocal(nextChanges)
    if (ok) {
      currentLocal = { ...currentLocal, ...nextChanges }
      if (actionId) appliedIds.add(actionId)
    }
    return ok
  }

  for (const entry of Array.isArray(queue) ? queue : []) {
    if (!entry || typeof entry !== 'object') continue
    if (typeof sessionEpoch === 'number' && typeof entry.sessionEpoch === 'number' && entry.sessionEpoch !== sessionEpoch) {
      // Stale delta from before an account deletion/reset must be discarded, never replayed.
      continue
    }
    if ((entry.storageKey || storageKey) && entry.storageKey !== storageKey) {
      remaining.push(entry)
      continue
    }
    const aid = typeof entry.actionId === 'string' && entry.actionId.trim() ? entry.actionId.trim() : ''
    if (aid && appliedIds.has(aid)) continue
    const target = deltaTargetKey(entry, menuDate)
    if (target && blockedTargets.has(target)) {
      remaining.push(entry)
      continue
    }
    let ok = true
    if ((entry.type === 'add_dishes' || entry.type === 'replace_planned_dishes') && Array.isArray(entry.dishes) && entry.dishes.length) {
      const dayKey = entry.date || menuDate
      const existing = Array.isArray(currentLocal?.dayMenus?.[dayKey]) ? currentLocal.dayMenus[dayKey] : []
      const next = mergeLocalDishes(existing, entry.dishes, entry.type === 'replace_planned_dishes')
      ok = commit({ dayMenus: { ...(currentLocal.dayMenus || {}), [dayKey]: next } }, aid)
      if (ok) dishesChanged = true
    } else if (entry.type === 'save_recipes' && Array.isArray(entry.recipes) && entry.recipes.length) {
      const existing = Array.isArray(currentLocal?.dishes) ? currentLocal.dishes : []
      const next = mergeLocalDishes(existing, entry.recipes, false)
      ok = commit({ dishes: next }, aid)
      if (ok) dishesChanged = true
    } else if (entry.type === 'update_fridge' && ((Array.isArray(entry.added) && entry.added.length) || (Array.isArray(entry.removed) && entry.removed.length))) {
      const merged = mergeLocalFridgeItems(currentLocal?.fridgeItems, entry.added, entry.removed, todayKey, { strictLimit: true })
      if (!merged.ok) {
        ok = false
        errorMessage = merged.error
      } else {
        ok = commit({ fridgeItems: merged.items }, aid)
        if (ok) fridgeChanged = true
      }
    }
    if (!ok) {
      if (target) blockedTargets.add(target)
      remaining.push(entry)
    }
  }
  return { remaining, dishesChanged, fridgeChanged, errorMessage }
}

module.exports = {
  MAX_LOCAL_FRIDGE_ITEMS,
  AGENT_EPOCH_KEY,
  getSessionEpoch,
  bumpSessionEpoch,
  deltaTargetKey,
  mergeLocalDishes,
  mergeFridgeSafety,
  mergeLocalFridgeItems,
  applyAgentDeltaQueue
}
