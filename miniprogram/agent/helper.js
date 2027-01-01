const review = require('../utils/photo-review')
const { isEdibleFridgeItem, isValidIsoDate, daysUntil } = require('../utils/fridge')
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
  fridgeExpiry,
  mergeFridgeSafety,
  pickStrongCat,
  strictFridgeKey,
  mergeLocalFridgeItems,
  applyAgentDeltaQueue,
  scrubRem,
  isHydratedStale,
  SPOILED_RE,
  HOUSEHOLD_CHEM_RE
} = require('../utils/agent-delta')

function cleanAgentRemark(remark, item, today) {
  const raw = clean(remark, 200)
  if (!raw) return ''
  const refDay = isValidIsoDate(today) ? today : currentWeek().todayKey
  const exp = fridgeExpiry(item)
  const hydratedStale = isHydratedStale(item?.name, raw, item?.storedDate, refDay)
  const spoiled = item?.status === 'review' || (Boolean(exp) && exp < refDay) || SPOILED_RE.test(raw, refDay) || SPOILED_RE.test(item?.name, refDay) || hydratedStale
  return scrubRem(raw, spoiled, refDay)
}

function isHouseholdFridgeItem(item) {
  if (!item || typeof item !== 'object') return false
  const name = String(item.name || '').trim()
  return item.kind === '生活用品' || item.category === '生活用品' || (Boolean(name) && (review.category(name) === '生活用品' || HOUSEHOLD_CHEM_RE.test(name)))
}

function isEligibleAgentFridgeItem(item, today = currentWeek().todayKey) {
  if (!item || typeof item !== 'object' || !String(item.name || '').trim()) return false
  return isEdibleFridgeItem(item.expiry_date === undefined ? item : { ...item, expiryDate: fridgeExpiry(item) }, today)
}

function normalizeAgentFridgeItem(item, today) {
  if (!item || typeof item !== 'object') return null
  const name = String(item.name || '').trim()
  if (!name) return null
  const refDay = isValidIsoDate(today) ? today : currentWeek().todayKey
  const safety = mergeFridgeSafety({}, item)
  if (isHouseholdFridgeItem(item)) {
    safety.kind = '生活用品'
    safety.category = '生活用品'
  }
  const exp = safety.expiryDate || fridgeExpiry(item)
  if (
    (Boolean(exp) && exp < refDay) ||
    SPOILED_RE.test(item.remark, refDay) ||
    SPOILED_RE.test(name, refDay) ||
    isHydratedStale(name, item.remark, item.storedDate, refDay)
  ) {
    safety.status = 'review'
  }
  const rc = typeof item.rawCategory === 'string' ? item.rawCategory.trim() : ''
  const category = safety.category || (rc && !/^(?:其他|其他食材|待分类|食材)$/.test(rc) ? pickStrongCat('', rc) : '') || pickStrongCat('', item.category)
  return {
    name,
    amount: item.amount ?? null,
    unit: String(item.unit || ''),
    storedDate: String(item.storedDate || ''),
    remark: cleanAgentRemark(item.remark, { ...item, ...safety }, refDay),
    ...(category ? { category } : {}),
    ...(item.fromScan === true ? { fromScan: true } : {}),
    ...(item.freshBatch === true ? { freshBatch: true } : {}),
    ...(item.freshness === 'review' || item.status === 'review' && item.rawStatus != null ? { freshness: 'review' } : {}),
    ...safety
  }
}

function filterAgentFridgeItems(items, today) {
  return (Array.isArray(items) ? items : [])
    .slice(0, MAX_LOCAL_FRIDGE_ITEMS)
    .map(item => normalizeAgentFridgeItem(item, today))
    .filter(item => isEligibleAgentFridgeItem(item, today))
}

const AGENT_CTX_KEY = 'wanfan_agent_ctx'
const AGENT_DELTA_KEY = 'wanfan_agent_delta'

const QUICK_PROMPTS = [
  { id: 'fridge', label: '🙏 清冰箱排菜', text: '优先消耗冰箱里放得比较久的食材，帮我安排今晚菜单并生成确认卡片。' },
  { id: 'dish_photo', label: '🍽️ 拍菜识谱', action: 'scan_dish_photo' },
  { id: 'scan', label: '📷 拍整箱入库', action: 'scan_fridge' },
  { id: 'text', label: '📝 文字入库', action: 'parse_fridge' },
  { id: 'recipe', label: '📋 粘贴菜谱', action: 'import_recipe' },
  { id: 'bento', label: '🍱 今晚+便当', text: '帮我安排今晚 2-3 道家常菜，顺便留一道适合明天带午饭便当的，控制在 35 元左右。' }
]

function expiringFridgeNames(items, today = currentWeek().todayKey, limit = 3, planOptions = null) {
  const scored = []
  const seen = new Set()
  for (const raw of Array.isArray(items) ? items : []) {
    const item = normalizeAgentFridgeItem(raw, today)
    if (!item || !isEligibleAgentFridgeItem(item, today) || seen.has(item.name)) continue
    if (planOptions && !isDishAllowedByOptions({ title: item.name, ingredients: [{ name: item.name }] }, planOptions)) continue
    const exp = fridgeExpiry(item)
    const days = isValidIsoDate(exp) ? daysUntil(exp, today) : null
    if (days !== null && days >= 0 && days <= 2) {
      seen.add(item.name)
      scored.push({ name: item.name, rank: days })
    } else if (raw?.freshness === 'priority' || raw?.status === 'priority') {
      seen.add(item.name)
      scored.push({ name: item.name, rank: 3 })
    }
  }
  return scored.sort((a, b) => a.rank - b.rank).slice(0, limit).map(x => x.name)
}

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
  const planDay = raw.menuDate && (!today || raw.menuDate > today) ? raw.menuDate : today
  if (Array.isArray(raw.rawFridgeItems) && Array.isArray(raw.fridgeItems)) {
    const eligible = new Set(filterAgentFridgeItems(raw.fridgeItems, planDay).map(item => item.name))
    for (const item of rawFridgeItems) if (!eligible.has(item.name)) item.freshness = 'review'
  }
  const fridgeItems = filterAgentFridgeItems(rawFridgeItems, planDay)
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
function chatDiet(text, prevHadAllergy = false) {
  if (typeof text !== 'string' || !text.trim()) return null
  const normalized = text.replace(/[（(][^）)]*[）)]/g, group => group.replace(/[,，]/g, '、'))
    .replace(/(不过敏|过敏(?!原)(?:反应|史|症状)?)([了的啊哦呢呀哈吧嘛啦哇哟耶]*)(?:[、\s/／]+|(?=[^\s、，,。；;！？\n:：了的啊哦呢呀哈吧嘛啦哇哟耶反应史原症状体质]))/g, '$1$2，')
    .replace(/(不能吃|不能碰|不行|忌口|过敏原(?:之一|的一种)?)([了的啊哦呢呀哈吧嘛啦哇哟耶]*)(?:[、\s/／]+|(?=而|但是|不过(?!敏)|却|只是|对))/g, '$1$2，')
    .replace(/[、\s/／]+(?=[^、，,。；;！？\n]{0,12}(?:不过敏|(?:没有|无|不)(?:其他|别的|任何)?忌口|(?:无|没有)(?:其他|别的|任何)?过敏原|(?:不是|并非)[^，,。；;！？!\n]{0,12}过敏原))/g, '，')
  const restrictions = []
  const subjDuiRe = /^(?:(?:我们?(?:家|的)?|家里(?:有人|的人|人)?|家中(?:有人|的人|人)?|家人|全家(?:人)?|有人|大家|宝宝|孩子|小孩|小朋友|儿子|女儿|老公|老婆|对象|伴侣|爱人|配偶|丈夫|妻子|先生|太太|男朋友|女朋友|爸妈|父母|爸爸|妈妈|爷爷|奶奶|外公|外婆|老人|长辈|孕妇|室友|朋友|同事|客人|他|她)对|对(?!虾))/
  const prefixRestrictRe = /(?:过敏原(?:(?:全都|全部|都|均|全|也|主要|常见|分别|基本|大多)?(?:就是|都是|也是|才是|是|为|有|包括|包含|含))?[:：]?|忌口[:：]?|不能吃|不能碰|不吃|不放|不加|避开|不要放|不要加|别放|别加)[^，,。；;！？!\n]+$/
  const shortPendingRe = /^(?:(?:我们?(?:家|的)?|家里人?|家中人?|家人|全家人?|孩子|小孩|宝宝|儿子|女儿|老公|老婆|对象|伴侣)?对)?[\u4e00-\u9fffA-Za-z0-9·、和与及跟或\s]{1,10}$/
  const nonPendingRe = /想吃|爱吃|喜欢|偏好|偏爱|可以|但是|不过|清淡|微辣|重辣|少油|少盐|请|帮|提醒|另外|今晚|今天|明天|做|排|菜单|推荐|预算|元/
  let hadAllergy = Boolean(prevHadAllergy)
  for (const sentence of normalized.split(/[。；;!！?？\n]+/).filter(Boolean)) {
    let pending = [], inPrefixList = false
    for (let rawClause of sentence.split(/(?:并且|而且|同时|但是|不过(?!敏)|只是|却|且|但|而|[,，]+)/).filter(Boolean)) {
      let clause = rawClause.trim()
      if (!clause) continue
      if (/不过敏|(?:没有|无|不)(?:其他|别的|任何)?忌口|(?:无|没有)(?:其他|别的|任何)?过敏原|(?:不是|并非)[^，,。；;！？!\n]{0,16}过敏原/.test(clause)) {
        pending = []; inPrefixList = false
        continue
      }
      const hasRestrict = /过敏|忌口|不能吃|不能碰|不吃|不放|不加|避开|不要放|不要加|别放|别加/.test(clause)
      if (!hasRestrict) {
        if (hadAllergy && (/^(?:还有|另外还有?|以及|外加|加上|再加|顺便还有?)\s*([^，,。；;！？!\n]{1,16})$/.test(clause) || /(?:也是|也一样|一样|也算|同样|同理|也不行|也不能吃|也不能碰|也不吃|也忌口)[了的啊哦呢呀吧嘛]*$/.test(clause)) && !/不过敏|没过敏|没有|无|非|想吃|爱吃|喜欢|偏好|菜单|冰箱|计划|安排|预算|晚饭|午饭|早饭|今天|明天|天气|价格|时间/.test(clause)) {
          const ellip = clause
            .replace(/^(?:还有|另外还有?|以及|外加|加上|再加|顺便还有?)\s*/, '')
            .replace(/(?:也是|也一样|一样|也算|同样|同理|也不行|也不能吃|也不能碰|也不吃|也忌口)[了的啊哦呢呀吧嘛]*$/, '')
            .replace(/^对(?!虾$)/, '')
            .trim()
          if (ellip && ellip.length <= 16) { restrictions.push(ellip + '过敏'); continue }
        }
        if (inPrefixList && shortPendingRe.test(clause) && !nonPendingRe.test(clause) && !subjDuiRe.test(clause) && restrictions.length) {
          restrictions[restrictions.length - 1] += '、' + clause
          continue
        }
        inPrefixList = false
        if (subjDuiRe.test(clause)) {
          pending = shortPendingRe.test(clause) && !nonPendingRe.test(clause) ? [clause] : []
        } else if (shortPendingRe.test(clause) && !nonPendingRe.test(clause)) {
          pending.push(clause)
        } else {
          pending = []
        }
        continue
      }
      if (pending.length && /过敏|不能吃|不能碰|忌口|不行/.test(clause) && !subjDuiRe.test(clause) && !/^(?:过敏原|忌口|不能吃|不能碰|不吃|不放|不加|避开|不要放|不要加|别放|别加)/.test(clause)) {
        clause = [...pending, clause].join('、')
      }
      pending = []
      inPrefixList = prefixRestrictRe.test(clause) && !/过敏(?!原)/.test(clause)
      hadAllergy = true
      clause = clause.replace(/^([^对]*?)对(.+过敏.*)$/, (m, pre, rest) =>
        !pre || /[不没非]$/.test(pre) || /(?:来说|而言|来讲)/.test(rest) || (rest.startsWith('虾') && !/^(?:我|我们|家里(?:有人|的人|人)?|家人|全家(?:人)?|有人|大家|宝宝|孩子|小孩|小朋友|儿子|女儿|老公|老婆|对象|伴侣|男朋友|女朋友|爸妈|父母|爸爸|妈妈|老人|长辈|孕妇|朋友|同事|客人|他|她|[、\s和与及跟的])+$/.test(pre) && (/[、\s和与及跟或/]|以及|还有|或者|或是/.test(pre) || /(?:白|南美白|南美|日本|中国|东方|明|斑节|黑虎|草|青|红|大|小|海|河|基围|野生|鲜|活|冻|冰鲜)$/.test(pre)))
          ? m : '对' + rest
      )
        .replace(/^[^过敏]*?(?=(?:忌口|不能吃|不能碰|不吃|不放|不加|避开|不要放|不要加|别放|别加)[^\s、，,。；;！？\n了的啊哦呢呀哈吧嘛啦哇哟耶~！!])/, '')
        .replace(/^(?:再提醒一下|提醒一下|忘了说|补充一下|另外|还有|其实|注意|今天|今晚)+/, '')
        .replace(/过敏(?!原)(?:反应|史|了)?(?:哦|哟|呢|请|麻烦|帮|所以|别|要|重新|换|给).*$/, '过敏')
      restrictions.push(clause)
    }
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
  if (!isValidIsoDate(day)) throw new Error('日期无效，请重新生成卡片。')
  return day
}

function checkedFridgeItem(item, isScan = false) {
  const { expiry_date, production_date, expiry_source, ...row } = item
  const out = { ...row }
  const scanMode = isScan || item?.fromScan === true
  if (production_date !== undefined || out.productionDate !== undefined) {
    const prod = out.productionDate === undefined ? production_date : out.productionDate
    if (prod === null) {
      if (!scanMode && out.productionDate === null) out.productionDate = ''
      else delete out.productionDate
    } else if (prod === '' || isValidIsoDate(prod)) out.productionDate = prod
    else throw new Error('到期日期无效，请重新生成卡片。')
  }
  const src = out.expirySource === undefined ? expiry_source : out.expirySource
  if (['printed', 'calculated', 'manual'].includes(src)) out.expirySource = src
  else delete out.expirySource
  if (expiry_date === undefined && out.expiryDate === undefined) return out
  const primary = out.expiryDate === undefined ? expiry_date : out.expiryDate
  if (primary === null) {
    if (expiry_date != null && expiry_date !== '') {
      throw new Error('到期日期无效，请重新生成卡片。')
    }
    delete out.expirySource
    if (!scanMode && out.expiryDate === null) {
      out.expiryDate = ''
      return out
    }
    delete out.expiryDate
    return out
  }
  const expiryDate = fridgeExpiry(item)
  if (expiryDate === undefined || (expiry_date != null && expiry_date !== '' && expiry_date !== expiryDate)) {
    throw new Error('到期日期无效，请重新生成卡片。')
  }
  if (!expiryDate) delete out.expirySource
  return { ...out, expiryDate }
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
    const cardFromScan = payload.fromScan === true || String(card.id || '').startsWith('act_scan_')
    const cardFreshBatch = !cardFromScan && payload.freshBatch === true
    result.added = added.map(raw => {
      const name = clean(raw?.name, 36)
      if (!name) throw new Error('缺少食材名称，请重新生成卡片。')
      const amount = raw.amount == null || raw.amount === '' ? null : raw.amount
      if (amount !== null && (!Number.isFinite(amount) || amount <= 0 || amount > 1000000)) {
        throw new Error('食材数量无效，请重新生成卡片。')
      }
      const isScan = cardFromScan || raw.fromScan === true
      const checked = checkedFridgeItem(raw, isScan)
      const item = normalizeAgentFridgeItem({
        ...checked, name, amount, unit: clean(raw.unit, 10), remark: clean(raw.remark, 200),
        storedDate: checkedDay(raw.storedDate || today),
        ...(isScan ? { fromScan: true } : (cardFreshBatch || raw.freshBatch === true ? { freshBatch: true } : {}))
      }, today)
      if (checked.expiryDate === '') item.expiryDate = ''
      if (checked.productionDate === '') item.productionDate = ''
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
      const isScanItem = payload.fromScan === true || String(card.id || '').startsWith('act_scan_') || item?.fromScan === true
      const expiry = fridgeExpiry(item, !isScanItem && item?.expiryDate === null)
      const label = expiry ? expiry + ' 到期' : expiry === '' ? '清除到期日' : ''
      const refToday = isValidIsoDate(date) && date > currentWeek().todayKey ? date : currentWeek().todayKey
      const note = cleanAgentRemark(item.remark, item, refToday) || (date ? '放入 ' + date : '')
      previewRows.push({ head: '＋ ' + name + qty, sub: [label, note].filter(Boolean).join(' · ') })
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

function filterQuickReplies(current, fridgeItems, today, planOptions) {
  const safeText = q => typeof q === 'string' && q.trim() && (!planOptions || isDishAllowedByOptions({ title: q }, planOptions))
  const expNames = expiringFridgeNames(fridgeItems, today, 3, planOptions)
  const expReply = expNames.length ? `清临期：优先用${expNames.join('、')}做晚饭` : ''
  const base = (Array.isArray(current) ? current : [])
    .filter(q => safeText(q) && !/^清临期：优先用/.test(String(q)))
  const out = expReply ? [expReply, ...base.filter(q => q !== expReply && q !== '清一下快过期的菜')] : [...base]
  for (const fallback of QUICK_PROMPTS) {
    if (out.length >= 3) break
    if (expReply && fallback === '清一下快过期的菜') continue
    if (!out.includes(fallback) && safeText(fallback)) out.push(fallback)
  }
  return out.slice(0, 4)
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
  filterQuickReplies,
  compactDishes,
  fitAgentChatPayload,
  utf8ByteLength,
  normalizeLocalAction,
  checkedFridgeItem,
  fridgeExpiry,
  allowedFridgeAddition,
  summarizeActionCard,
  cleanAgentRemark,
  isHouseholdFridgeItem,
  isEligibleAgentFridgeItem,
  normalizeAgentFridgeItem,
  filterAgentFridgeItems,
  expiringFridgeNames,
  mergeFridgeSafety,
  mergeLocalDishes,
  mergeLocalFridgeItems,
  applyAgentDeltaQueue
}
