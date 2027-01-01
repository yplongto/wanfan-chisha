const test = require('node:test')
const assert = require('node:assert/strict')

const { parseTasteAvoidText, mapSurveyToPlanOptions } = require('../miniprogram/utils/onboarding')
const { generatePlan, isDishAllowedByOptions } = require('../miniprogram/utils/meal-planner')
const { analyzeText, normalizeIngredients } = require('../miniprogram/utils/ingredients')
const { shoppingList, deductFridgeStock, isPantryIngredient } = require('../miniprogram/utils/shopping')
const { fridgeControls, readFridgeText } = require('../miniprogram/utils/fridge')
const { shoppingControls } = require('../miniprogram/utils/shopping-controls')
const { captureModeControls } = require('../miniprogram/utils/capture-mode')
const { buildAgentContext } = require('../miniprogram/agent/helper')

test('v3.1.0 P0 diet safety: allergy phrases, negation scoping, seafood whitelist, and vegan filtering', () => {
  assert.deepEqual(parseTasteAvoidText('对鸡蛋有过敏反应').avoidKeywords, ['鸡蛋'])
  assert.deepEqual(parseTasteAvoidText('我对花生过敏了').avoidKeywords, ['花生'])
  assert.deepEqual(parseTasteAvoidText('孩子有花生过敏史').avoidKeywords, ['花生'])
  assert.deepEqual(parseTasteAvoidText('过敏原：花生').avoidKeywords, ['花生'])
  assert.deepEqual(parseTasteAvoidText('不吃鸡蛋、牛奶不过敏').avoidKeywords, ['鸡蛋'])
  const positive = parseTasteAvoidText('喜欢清淡，不吃香菜')
  assert.deepEqual(positive.avoidKeywords, ['香菜'])
  assert.ok(positive.flavors.includes('清淡'))

  // Shrimp allergy must block shrimp meat & dried shrimp even though '虾' aliases to '鲜虾'
  const weekly = generatePlan({ tasteAvoidText: '虾过敏', mode: 'weekly', seed: 0 })
  for (const day of weekly) {
    for (const dish of day.dishes) {
      assert.doesNotMatch(dish.title, /虾/)
      assert.ok(!(dish.ingredients || []).some(i => /虾/.test(i.name)))
    }
  }
  const fridgeShrimp = generatePlan({
    tasteAvoidText: '不吃虾', fridgeMenu: true, fridgeNames: ['西兰花', '虾仁', '鸡蛋'], seed: 0
  })
  for (const dish of fridgeShrimp[0].dishes) {
    assert.doesNotMatch(dish.title, /虾/)
  }

  // Seafood avoidance must NOT false-positive on 鱼香肉丝 or 杏鲍菇
  assert.equal(isDishAllowedByOptions({ title: '鱼香肉丝', ingredients: [{ name: '猪里脊' }, { name: '木耳' }] }, { tasteAvoidText: '不吃海鲜' }), true)
  assert.equal(isDishAllowedByOptions({ title: '生菜炒杏鲍菇', ingredients: [{ name: '生菜' }, { name: '杏鲍菇' }] }, { tasteAvoidText: '不吃海鲜' }), true)
  assert.equal(isDishAllowedByOptions({ title: '凉拌豆腐', ingredients: [{ name: '嫩豆腐' }] }, { tasteAvoidText: '大豆过敏' }), false)

  // Vegan (meatRatio=0) blocks dairy/eggs/meat while allowing plant mushrooms & avocado
  assert.equal(isDishAllowedByOptions({ title: '芝士焗饭', ingredients: [{ name: '米饭' }, { name: '芝士' }] }, { meatRatio: 0 }), false)
  assert.equal(isDishAllowedByOptions({ title: '蒜蓉蟹味菇', ingredients: [{ name: '蟹味菇' }, { name: '大蒜' }] }, { meatRatio: 0 }), true)

  // Survey unchecking people & budget resets to defaults
  const reset = mapSurveyToPlanOptions({ surveyPeople: '', surveyDiet: '均衡', surveyBudget: '', surveyTasteText: '' }, { servings: 6, budget: 20, budgetTier: '20元内' })
  assert.equal(reset.servings, 2)
  assert.equal(reset.budget, 0)
  assert.equal(reset.budgetTier, '不限')
})

test('v3.1.0 P0 fridge & shopping: review state separation, 80-item entry, hypernym matching, and cross-unit deduction', () => {
  // 1. Freshness status is separated from rawStatus so updating storedDate to today restores fresh
  const fridgeHost = { ...fridgeControls, fridgeRawItems: [], data: {} }
  const aged = fridgeHost.fridgeDateData('2026-12-27', [{ name: '五花肉', amount: 300, unit: '克', storedDate: '2026-12-20' }]).fridgeItems
  assert.equal(aged[0].category, '肉禽')
  assert.equal(aged[0].freshness, 'review')
  assert.equal(aged[0].rawStatus, '')
  const refreshed = fridgeHost.fridgeDateData('2026-12-27', [{ ...aged[0], storedDate: '2026-12-27' }]).fridgeItems
  assert.equal(refreshed[0].freshness, 'fresh')
  assert.equal(refreshed[0].status, 'fresh')

  // Mushrooms must not be classified as 1-day meat
  const mushrooms = fridgeHost.fridgeDateData('2026-12-27', [
    { name: '蟹味菇', storedDate: '2026-12-25' },
    { name: '鸡腿菇', storedDate: '2026-12-25' },
    { name: '口蘑', storedDate: '2026-12-25' }
  ]).fridgeItems
  for (const m of mushrooms) {
    assert.equal(m.category, '蔬菜菌菇')
    assert.equal(m.freshness, 'fresh')
  }

  // 2. Fridge batch text supports up to 80 items (not silently truncated at 40) + ranges/approx/Chinese numerals
  const fortyFive = Array.from({ length: 45 }, (_, i) => `食材${i + 1} 1个`).join('、')
  assert.equal(readFridgeText(fortyFive).length, 45)
  assert.equal(normalizeIngredients(Array.from({ length: 50 }, (_, i) => ({ name: `菜${i}` })), 80).length, 50)
  const parsedRange = analyzeText('番茄 2-3个、约300克牛腩、鸡蛋两枚、牛奶一升')
  const byName = Object.fromEntries(parsedRange.map(i => [i.name, i]))
  assert.ok(byName['番茄']?.amount >= 2 && byName['番茄']?.amount <= 3)
  assert.equal(byName['牛腩']?.amount, 300)
  assert.equal(byName['鸡蛋']?.amount, 2)
  assert.equal(byName['牛奶']?.amount, 1)

  // 3. Cross-unit deduction (番茄3颗 deducts 320克) & 市斤=500g & pantry water/seasonings
  assert.equal(isPantryIngredient('清水'), true)
  assert.equal(isPantryIngredient('水淀粉'), true)
  assert.equal(isPantryIngredient('黄酒'), true)
  const list = shoppingList([{ title: '番茄炒蛋', ingredients: [{ name: '番茄', amount: 320, unit: '克' }] }])
  const deducted = deductFridgeStock(list, [{ name: '番茄', amount: 3, unit: '个', status: 'fresh' }])
  assert.equal(deducted[0].stockCovered, true)
  const jinDeducted = deductFridgeStock(
    shoppingList([{ title: '番茄汤', ingredients: [{ name: '番茄', amount: 500, unit: '克' }] }]),
    [{ name: '西红柿', amount: 1, unit: '市斤', status: 'fresh' }]
  )
  assert.equal(jinDeducted[0].stockCovered, true)

  // 4. Fridge hypernym matching: '豆腐' matches '老豆腐', '牛肉' matches '牛腩'
  const tofuPlan = generatePlan({ fridgeMenu: true, fridgeNames: ['豆腐', '大白菜'], seed: 0 })
  assert.ok(tofuPlan[0].dishes.length > 0)
  for (const dish of tofuPlan[0].dishes) {
    assert.doesNotMatch(dish.remark || '', /需补买.*老豆腐/)
  }
  const beefPlan = generatePlan({ fridgeMenu: true, fridgeNames: ['牛肉', '番茄', '土豆'], seed: 0 })
  assert.ok(beefPlan[0].dishes.some(d => /牛/.test(d.title) || (d.ingredients || []).some(i => /牛/.test(i.name))))
})

test('v3.1.0 P0/P1 UX & perf: lightweight setData room, scoped shopping skips, fallback safety, and agent context', () => {
  // 1. Shopping skips are isolated per scope (daily menu vs week basket, and across dates)
  const page = {
    ...shoppingControls,
    storageKey: 'local',
    skippedIngredients: new Set(),
    data: { room: null, menuDate: '2026-12-27', basketScope: 'menu', hidePantry: true, fridgeItems: [] }
  }
  const items = shoppingList([{ title: '番茄炒蛋', ingredients: [{ name: '番茄', amount: 200, unit: '克' }] }])
  page.skippedIngredients.add(items[0].key)
  let res = page.decorateShopping(items)
  assert.equal(res.shopping[0].alreadyHave, true)
  page.data.basketScope = 'week'
  res = page.decorateShopping(items)
  assert.equal(res.shopping[0].alreadyHave, false, 'week basket must not inherit daily skip')
  page.data.basketScope = 'menu'
  res = page.decorateShopping(items)
  assert.equal(res.shopping[0].alreadyHave, true, 'returning to original date restores skip')

  // 2. Capture mode: conflicting dish titles do not mix unrelated ingredients
  const capPage = {
    ...captureModeControls,
    data: { draft: { ingredients: [] } },
    suggestedIngredients: subject => (subject?.items || []).map(name => ({ name, amount: null, unit: '', source: '本机识别' }))
  }
  const mixed = capPage.dishSuggestions(
    { name: '宫保鸡丁', kind: '食物', source: 'dish', tentative: false, items: ['鸡胸肉', '花生'] },
    { engine: 'semantic', subject: { name: '鱼香肉丝', kind: '食物', source: 'semantic', tentative: false, items: ['猪里脊', '木耳'] }, ingredients: [{ name: '猪里脊' }, { name: '木耳' }] }
  )
  assert.equal(mixed.subject.name, '宫保鸡丁')
  assert.deepEqual(mixed.dishPicks.map(r => r.name), ['鸡胸肉', '花生'])

  // 3. Agent helper preserves full preferences, canEdit, and fridgeRevision
  const ctx = buildAgentContext({
    canEdit: false,
    fridgeRevision: 12,
    planOptions: { avoidSpicy: true, excludeSeafood: true, flavors: ['清淡'], tasteAvoidText: '不辣' }
  })
  assert.equal(ctx.canEdit, false)
  assert.equal(ctx.fridgeRevision, 12)
  assert.equal(ctx.planOptions.avoidSpicy, true)
  assert.equal(ctx.planOptions.excludeSeafood, true)
  assert.deepEqual(ctx.planOptions.flavors, ['清淡'])

  // 4. applyRoom strips heavy dayMenus/dishes/recipes from enumerable setData payload while preserving non-enumerable access
  let definition
  global.Page = p => { definition = p }
  global.wx = { getStorageSync: () => null, setStorageSync: () => {}, showToast: () => {} }
  delete require.cache[require.resolve('../miniprogram/pages/index/index')]
  require('../miniprogram/pages/index/index')
  delete global.Page
  delete global.wx
  const patches = []
  const idxPage = {
    ...definition,
    unloaded: false,
    active: false,
    local: { dishes: [], dayMenus: {}, savedRooms: [] },
    skippedIngredients: new Set(),
    data: { ...definition.data, todayKey: '2026-12-27', menuDate: '2026-12-27', savedRooms: [] },
    setData(patch) { patches.push(patch); Object.assign(this.data, patch) },
    resetFridge() {},
    applyDishes() {},
    startPolling() {}
  }
  const heavyDayMenus = Object.fromEntries(Array.from({ length: 60 }, (_, i) => [
    `2026-11-${String((i % 28) + 1).padStart(2, '0')}`,
    Array.from({ length: 5 }, (_, j) => ({ id: `d-${i}-${j}`, title: `测试菜${i}-${j}`, notes: '长步骤'.repeat(120) }))
  ]))
  idxPage.applyRoom({
    code: 'ABCDEFGH', name: '家庭菜单', accountMenu: true, revision: 3, selfId: 'm1', ownerId: 'm1',
    members: [{ id: 'm1', name: '甲', canEdit: true }],
    dishes: [], recipes: Array.from({ length: 40 }, (_, i) => ({ id: `r-${i}`, title: `拿手菜${i}`, notes: '说明'.repeat(120) })),
    dayMenus: heavyDayMenus
  })
  const roomPatch = patches.find(p => p.room)
  assert.ok(roomPatch)
  assert.ok(JSON.stringify(roomPatch.room).length < 2000, 'enumerable setData room payload must stay compact')
  assert.equal(idxPage.data.room.recipes.length, 40, 'non-enumerable recipes remain accessible')
  assert.equal(idxPage.fullRoom().recipes.length, 40)
})

const api = require('../miniprogram/utils/backend-client')
const rooms = require('../miniprogram/utils/room-client')
const media = require('../miniprogram/utils/media-sync')
const { currentWeek, selectedDay } = require('../miniprogram/utils/menu-calendar')
const { getSessionEpoch, mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
const event = (dataset, value) => ({ currentTarget: { dataset }, detail: { value } })
const gate = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

function pageDefinition(path) {
  let result
  global.Page = value => { result = value }
  try {
    delete require.cache[require.resolve(path)]
    require(path)
  } finally { delete global.Page }
  return result
}

function homePage(t) {
  const storage = new Map()
  const toasts = []
  const patches = []
  const original = global.wx
  global.wx = {
    getStorageSync: k => storage.get(k),
    setStorageSync: (k, v) => storage.set(k, structuredClone(v)),
    removeStorageSync: k => storage.delete(k),
    showToast: o => toasts.push(o.title),
    navigateTo() {}, pageScrollTo() {}
  }
  t.after(() => { global.wx = original })
  const definition = pageDefinition('../miniprogram/pages/index/index')
  const calendar = currentWeek()
  return {
    ...definition, storage, toasts, patches,
    data: { ...structuredClone(definition.data), ...calendar, ...selectedDay(calendar.todayKey, calendar),
      signedIn: true, area: '本地', savedRooms: [], tab: 'menu', cloudReady: false, fridgeStoredDate: calendar.todayKey },
    fridgeScope: {}, roomVersion: 0, skippedIngredients: new Set(), storageKey: 'dinner-menu-v1',
    local: { dishes: [], dayMenus: {}, savedRooms: [], fridgeItems: [] },
    setData(patch, done) { patches.push(patch); Object.assign(this.data, patch); done?.() },
    startPolling() {}, stopPolling() {}, syncBackendMarket() {}, loadShoppingOffers() {}
  }
}

function fixtureRoom(page, code = 'TESTROOM', revision = 3) {
  return {
    code, revision, name: '共享菜单', selfId: 'member', ownerId: 'owner', accountMenu: true,
    members: [{ id: 'owner', name: '甲' }, { id: 'member', name: '乙', canEdit: true }],
    dishes: [], dayMenus: { [page.data.todayKey]: [{ id: 'shared', title: '共享菜', version: 2 }] },
    recipes: [{ id: 'library', title: '拿手菜' }]
  }
}

function agentPage(home, card, context = {}) {
  const def = pageDefinition('../miniprogram/agent/index')
  const page = {
    ...def, patches: [], data: { ...def.data, messages: [{ id: 'm', actions: [card] }] },
    setData(patch) { this.patches.push(patch); Object.assign(this.data, patch) }
  }
  page.applyContext({ storageKey: home.storageKey, sessionEpoch: getSessionEpoch(), menuDate: home.data.todayKey,
    todayKey: home.data.todayKey, ...context })
  page.confirm = () => page.confirmAction(event({ msgId: 'm', cardIdx: 0 }))
  return page
}

test('过敏原并列、程度词、礼貌语和括号说明均不会漏过，步骤也参与校验', () => {
  for (const phrase of ['我对花生有严重过敏反应', '请不要加花生', '有严重的花生过敏史', '花生过敏（严重）',
    '麻烦不要放花生', '我对花生有轻微过敏反应', '花生高度过敏', '花生重度过敏(需送医)']) {
    assert.deepEqual(parseTasteAvoidText(phrase).avoidKeywords, ['花生'], phrase)
  }
  const opts = parseTasteAvoidText('喜欢清淡 花生和鸡蛋过敏')
  assert.deepEqual(opts.avoidKeywords, ['花生', '鸡蛋'])
  assert.deepEqual(opts.flavors, ['清淡'])
  assert.deepEqual(parseTasteAvoidText('喜欢清淡 花生、鸡蛋及牛奶都过敏').avoidKeywords, ['花生', '鸡蛋', '牛奶'])
  assert.equal(isDishAllowedByOptions({ title: '清炒芹菜', steps: [{ text: '加花生碎。' }] }, opts), false)
  assert.equal(isDishAllowedByOptions({ title: '拌面', steps: [{ text: '裹蛋液。' }] }, opts), false)
  for (const title of ['鱼香肉丝', '鱼香茄子', '鱼香鸡蛋', '鱼香豆腐', '鱼香鸡丝', '鱼香藕片', '鱼香杏鲍菇', '鱼香汁', '鱼香酱']) {
    assert.ok(isDishAllowedByOptions({ title }, { excludeSeafood: true }), title)
  }
  for (const title of ['三文鱼香肠', '烤鱼香肠']) {
    assert.equal(isDishAllowedByOptions({ title }, { excludeSeafood: true }), false, title)
  }
  for (const title of ['香辣鸡心', '爆炒猪腰', '鸭肾', '牛心']) {
    assert.equal(isDishAllowedByOptions({ title }, { tasteAvoidText: '不吃内脏' }), false, title)
  }
})

test('退出登录丢弃全量房间、成员、快照和旧照片回调，访客只能改本地菜单', async t => {
  const p = homePage(t)
  const room = fixtureRoom(p)
  p.applyRoom(room, { revision: 1, items: [] })
  assert.equal(p.activeMenuDishes()[0].title, '共享菜')
  const raw = p._roomPayload
  p.data.room = null
  assert.equal(p.fullRoom(), null)
  p.data.room = { ...room, code: 'NEWROOM1' }
  assert.notEqual(p.fullRoom(), raw)
  p.data.room = room
  p._pendingCloudSnapshot = { room }
  const writes = t.mock.method(rooms, 'setPinned', () => { throw Error('跨身份写入') })
  assert.ok(p.changeSession(false))
  assert.equal(p.fullRoom(), null)
  assert.equal(p._roomPayload, null)
  assert.equal(p._pendingCloudSnapshot, null)
  assert.deepEqual(p.data.recipeLibrary, [])
  assert.ok(!p.data.dishes.some(d => d.id === 'shared'))
  await p.toggleDishPin(event({ id: 'shared' }))
  assert.equal(writes.mock.callCount(), 0)
  p._roomPayload = raw
  p.data.room = room
  assert.equal(p.fullRoom(), null)
})

test('跨房间、成员、会话或存储区的快照不进入首页，低版本不会覆盖新数据', t => {
  const p = homePage(t)
  const room = fixtureRoom(p)
  p.applyRoom(room, { revision: 2, items: [] })
  const snap = {
    storageKey: p.storageKey, sessionEpoch: getSessionEpoch(), roomCode: room.code, selfId: room.selfId,
    room: { ...room, revision: 5 }, fridge: { revision: 4, items: [{ name: '苹果' }] }
  }
  for (const patch of [{ roomCode: 'ELSE' }, { selfId: 'other' }, { storageKey: 'other' },
    { sessionEpoch: getSessionEpoch() + 1 }, { room: { ...room, selfId: 'other' } }]) {
    p._pendingCloudSnapshot = { ...snap, ...patch }
    p.consumeSnapshot()
    assert.equal(p._pendingCloudSnapshot, null)
    assert.equal(p.data.room.revision, 3)
    assert.equal(p.fridgeRevision, 2)
  }
  p._pendingCloudSnapshot = snap
  p.consumeSnapshot()
  assert.equal(p.data.room.revision, 5)
  assert.equal(p.fridgeRevision, 4)
  p._pendingCloudSnapshot = snap
  p.applyRoom(fixtureRoom(p, 'NEXTROOM'), { revision: 0, items: [] })
  assert.equal(p._pendingCloudSnapshot, null)
  assert.deepEqual(p.data.fridgeItems, [])
})

test('首页和 AI 都只呈现可食用库存，保留完整库存，并以当前日期重算卡片结果', async t => {
  const p = homePage(t)
  const old = '2020-01-01'
  const items = [{ name: '番茄' }, { name: '猪肉', storedDate: old }, { name: '鸡蛋', status: 'review' },
    { name: '纸巾' }, { name: '牛奶', category: '生活用品' }]
  p.local.fridgeItems = items
  p.setData(p.fridgeDateData(p.data.todayKey, items))
  p.openAgentPage()
  const raw = p.storage.get('wanfan_agent_ctx')
  assert.deepEqual(raw.fridgeItems.map(i => i.name), ['番茄'])
  assert.equal(raw.rawFridgeItems.length, items.length)
  const ctx = buildAgentContext(raw)
  assert.deepEqual(ctx.fridgeItems.map(i => i.name), ['番茄'])
  assert.equal(ctx.rawFridgeItems.length, items.length)
  assert.deepEqual(buildAgentContext({ todayKey: p.data.todayKey, rawFridgeItems: [
    ...items, { name: '苹果', freshness: 'review' }, { name: '土豆', rawStatus: 'review' }
  ] }).fridgeItems.map(i => i.name), ['番茄'])
  const card = { id: 'edit', type: 'update_fridge', payload: { added: [
    { name: '青菜', storedDate: old }, { name: '猪肉', amount: 1, unit: '斤', storedDate: p.data.todayKey },
    { name: '鸡蛋', storedDate: p.data.todayKey }
  ] } }
  const a = agentPage(p, card, { ...raw, menuDate: old })
  await a.confirm()
  assert.equal(a.data['messages[0].actions[0].applied'], true)
  assert.deepEqual(a.ctx.fridgeItems.map(i => i.name).sort(), ['番茄', '猪肉'].sort())
  assert.equal(a.ctx.rawFridgeItems.find(i => i.name === '鸡蛋').status, 'review')
})

test('仅改放入日期不会解除显式复核，自动超龄可以重算', async t => {
  const p = homePage(t)
  const raw = [{ name: '鸡蛋', storedDate: '2020-01-01', status: 'review', amount: 2, unit: '个' }]
  p.local.fridgeItems = raw
  p.setData(p.fridgeDateData(p.data.todayKey, raw))
  p.editFridgeItem(event({ name: '鸡蛋' }))
  p.pickFridgeDate(event({}, p.data.todayKey))
  assert.equal(await p.saveEditedFridgeItem(), true)
  assert.equal(p.local.fridgeItems[0].status, 'review')
  assert.equal(p.data.fridgeItems[0].freshness, 'fresh')
  assert.deepEqual(p.fridgePlanItems(), [])
  const prev = [{ name: '鸡蛋', status: 'fresh', rawStatus: 'review' }]
  const changed = mergeLocalFridgeItems(prev, [{ name: '鸡蛋', storedDate: p.data.todayKey }], [], p.data.todayKey)
  assert.equal(changed[0].status, 'review')
  assert.equal(mergeLocalFridgeItems(changed, [{ name: '鸡蛋', status: 'verified' }])[0].status, undefined)
})

test('图片失败或缺分析时，未分类手填物品保持需检查', async t => {
  const p = homePage(t)
  for (const flags of [{ failed: true }, { uploadError: Error('offline') }, {}, { safetyState: 'failed' }]) {
    p.local.fridgeItems = []
    p.captureDraft = { manual: true, ...flags }
    Object.assign(p.data, { editor: true, editorTarget: 'fridge', fridgeText: '洁厕灵', fridgeStoredDate: p.data.todayKey })
    await p.persistFridgeCapture()
    assert.equal(p.local.fridgeItems[0].status, 'review')
  }
})

test('日期切换不传输拿手菜或重复访问媒体文件，库更新后单独刷新', t => {
  const p = homePage(t)
  const ref = 'collab-media://m_1234567890abcdef'
  p.local.dishes = Array.from({ length: 120 }, (_, i) => ({ id: String(i), title: '拿手菜' + i, photo: ref, notes: '说明'.repeat(220) }))
  const hits = t.mock.method(media, 'getCachedPath', () => '')
  p.applyDishes([])
  assert.equal(hits.mock.callCount(), 120)
  p.patches.length = 0
  for (const date of p.data.weekDates) p.selectMenuDate(date.key)
  assert.equal(hits.mock.callCount(), 120)
  assert.ok(p.patches.every(patch => !Object.hasOwn(patch, 'recipeLibrary')))
  p.local.dishes = [{ id: 'updated', title: '新菜' }]
  p.applyDishes([])
  assert.deepEqual(p.data.recipeLibrary.map(d => d.title), ['新菜'])
})

test('搜菜按需构建索引，双向别名检索结果一致，草稿和一键加入保留菜谱与步骤', async t => {
  const recipes = require('../miniprogram/utils/planner-recipes').searchRecipes
  const mapping = recipes.map = t.mock.fn(Array.prototype.map)
  t.after(() => { delete recipes.map })
  const p = homePage(t)
  assert.equal(mapping.mock.callCount(), 0)
  const search = value => {
    p.editDishSearch(event({}, value))
    return p.data.dishSearchResults.map(d => d.id)
  }
  for (const pair of [['马铃薯', '土豆'], ['番茄', '西红柿']]) {
    const ids = search(pair[0])
    assert.ok(ids.length)
    assert.deepEqual(ids, search(pair[1]))
  }
  assert.equal(mapping.mock.callCount(), 1)
  const recipe = recipes.find(d => d.steps.length)
  p.openAddDish()
  p.fillDishFromSearch(event({ id: recipe.id }))
  assert.equal(p.data.draft.recipeId, recipe.id)
  assert.deepEqual(p.data.draft.steps, recipe.steps)
  await p.quickAddDishFromSearch(event({ id: recipe.id }))
  assert.equal(p.local.dayMenus[p.data.menuDate][0].recipeId, recipe.id)
  assert.deepEqual(p.local.dayMenus[p.data.menuDate][0].steps, recipe.steps)
})

test('删除队列在版本冲突时整批停止，新增和编辑都有提示', async t => {
  const p = homePage(t)
  const items = [{ name: '鸡蛋', amount: 1, unit: '个' }, { name: '牛肉', amount: 500, unit: '克' }]
  const live = [{ ...items[1], amount: 700 }]
  p.data.cloudReady = true
  p.applyFridgeSnapshot({ revision: 2, items })
  const block = gate()
  const writes = t.mock.method(rooms, 'changeFridge', () => block.promise)
  t.mock.method(rooms, 'getFridge', async () => ({ revision: 3, items: live }))
  const first = p.removeFridgeItem(event({ name: '鸡蛋' }))
  const second = p.removeFridgeItem(event({ name: '牛肉' }))
  p.data.tab = 'fridge'
  p.openTabAdd()
  p.editFridgeItem(event({ name: '牛肉' }))
  assert.equal(p.toasts.filter(x => /移除/.test(x)).length, 2)
  assert.equal(p.data.editor, false)
  block.reject(Object.assign(Error('conflict'), { code: 'FRIDGE_CONFLICT' }))
  assert.deepEqual(await Promise.all([first, second]), [false, false])
  assert.equal(writes.mock.callCount(), 1)
  assert.equal(writes.mock.calls[0].arguments[0].expectedRevision, 2)
  assert.deepEqual(p.data.fridgeItems.map(i => [i.name, i.amount]), [['牛肉', 700]])
  assert.match(p.data.fridgeMessage, /核对/)
})

test('连续删除只沿用本队列成功响应的版本，结束后编辑不再受阻', async t => {
  const p = homePage(t)
  p.data.cloudReady = true
  const items = ['鸡蛋', '青菜', '番茄'].map(name => ({ name }))
  p.applyFridgeSnapshot({ revision: 1, items })
  let stock = items
  const writes = t.mock.method(rooms, 'changeFridge', async ({ removed, expectedRevision }) => {
    stock = stock.filter(item => item.name !== removed)
    return { revision: expectedRevision + 1, items: stock }
  })
  await Promise.all(['鸡蛋', '青菜'].map(name => p.removeFridgeItem(event({ name }))))
  assert.deepEqual(writes.mock.calls.map(c => c.arguments[0].expectedRevision), [1, 2])
  assert.deepEqual(p.data.fridgeItems.map(i => i.name), ['番茄'])
  p.editFridgeItem(event({ name: '番茄' }))
  assert.ok(p.data.editor)
})

for (const both of [false, true]) test('编辑冲突按字段合并，双方修改同一数量时停止覆盖 ' + both, async t => {
  const p = homePage(t)
  p.data.cloudReady = true
  const item = { name: '牛肉', amount: 300, unit: '克', remark: '旧', storedDate: p.data.todayKey }
  p.applyFridgeSnapshot({ revision: 1, items: [item] })
  p.editFridgeItem(event({ name: item.name }))
  p.data.fridgeRemark = '本地备注'
  if (both) p.data.fridgeText = '牛肉600克'
  const writes = t.mock.method(rooms, 'changeFridge', async ({ expectedRevision, updated }) => {
    if (expectedRevision === 1) throw Object.assign(Error('changed'), { code: 'FRIDGE_CONFLICT' })
    return { revision: 3, items: [updated.item] }
  })
  t.mock.method(rooms, 'getFridge', async () => ({ revision: 2, items: [{ ...item, amount: 500 }] }))
  const ok = await p.saveEditedFridgeItem()
  assert.equal(ok, !both)
  assert.equal(writes.mock.callCount(), both ? 1 : 2)
  assert.equal(p.data.fridgeItems[0].amount, 500)
  if (both) {
    assert.match(p.data.fridgeMessage, /修改|冲突/)
    assert.equal(await p.saveEditedFridgeItem(), false)
    assert.equal(writes.mock.callCount(), 1)
  } else {
    assert.equal(writes.mock.calls[1].arguments[0].expectedRevision, 2)
    assert.equal(p.data.fridgeItems[0].remark, '本地备注')
  }
})

test('录入和编辑斤两一致，插画先匹配准确词义', async t => {
  const p = homePage(t)
  for (const [text, name, amount] of [['牛肉1斤半', '牛肉', 750], ['猪肉1斤2两', '猪肉', 600], ['牛肉半斤', '牛肉', 250]]) {
    const expected = { name, amount, unit: '克' }
    assert.deepEqual(analyzeText(text), [expected])
    assert.deepEqual(readFridgeText(text), [expected])
    p.local.fridgeItems = [{ name, storedDate: p.data.todayKey }]
    p.setData(p.fridgeDateData(p.data.todayKey, p.local.fridgeItems))
    p.editFridgeItem(event({ name }))
    p.data.fridgeText = text
    assert.equal(await p.saveEditedFridgeItem(), true)
    assert.deepEqual(p.local.fridgeItems[0], { ...expected, storedDate: p.data.todayKey })
  }
  const items = ['南瓜', '西瓜', '奶白菜', '鱼腥草'].map(name => ({ name }))
  const icons = p.fridgeDateData(p.data.todayKey, items).fridgeItems.map(row => row.art.split('/').pop())
  assert.deepEqual(icons, ['pumpkin.jpg', 'strawberry.jpg', 'bokchoy.jpg', 'lettuce.jpg'])
})

test('免买保留确认时的原始需求，增加后重开，兼容旧标记与适量', t => {
  const p = homePage(t)
  const list = amounts => shoppingList(amounts.map((amount, i) => ({
    title: '菜' + i, ingredients: [{ name: '番茄', amount, unit: '克' }]
  })))
  const item = list([200])[0]
  const result = amounts => p.decorateShopping(list(amounts)).shopping[0]
  p.data.fridgeItems = [{ name: '番茄', amount: 100, unit: '克' }]
  p.skippedIngredients.add(item.key)
  assert.equal(result([200]).alreadyHave, true)
  assert.equal(result([180]).alreadyHave, true)
  assert.equal(result([200]).alreadyHave, true)
  assert.equal(result([200, 50]).picked, true)
  p.skippedIngredients.add(item.key)
  assert.equal(result([null]).alreadyHave, true)
  assert.equal(result([null, null]).picked, true)
  p.haveIngredients.set(p.shoppingScope, new Map([[item.key, true]]))
  p.shoppingScope = 'week'
  assert.equal(result([100, 100]).alreadyHave, true)
  assert.equal(result([100, 120]).picked, true)
})

test('冷启动复用房间恢复请求，晚到的低版本不会把有效房间置为离线', async t => {
  const p = homePage(t)
  const room = fixtureRoom(p)
  p.applyRoom(room, { revision: 5, items: [] }, true)
  const gateRoom = gate()
  const calls = t.mock.method(rooms, 'getRoom', () => gateRoom.promise)
  const fridge = t.mock.method(rooms, 'getFridge', async () => ({ revision: 1, items: [] }))
  const first = p.restoreRoom(room.code)
  p.onShow()
  const second = p.restoreRoom(room.code)
  assert.equal(calls.mock.callCount(), 1)
  assert.equal(fridge.mock.callCount(), 1)
  p.applyRoom({ ...room, revision: 7 })
  gateRoom.resolve({ ...room, revision: 4 })
  assert.deepEqual(await Promise.all([first, second]), [true, true])
  assert.equal(p.data.room.revision, 7)
  assert.equal(p.fridgeRevision, 5)
  assert.equal(p.data.roomOffline, '')
})

for (const op of ['pin', 'delete']) test('乐观操作失败后不得把旧菜回滚到另一日期 ' + op, async t => {
  const p = homePage(t)
  const room = fixtureRoom(p)
  const date = p.data.weekDates.find(day => !day.today).key
  room.dayMenus[date] = [{ id: 'new', title: '另一日' }]
  p.applyRoom(room, { revision: 1, items: [] })
  const block = gate()
  t.mock.method(rooms, op === 'pin' ? 'setPinned' : 'removeDish', () => block.promise)
  const e = event({ list: 'menu', id: 'shared' })
  p.data.swipeOpen = 'menu:shared'
  const action = op === 'pin' ? p.toggleDishPin(e) : p.deleteListedDish(e)
  p.selectMenuDate(date)
  block.reject(Error('offline'))
  await action
  assert.deepEqual(p.data.dishes.map(d => d.title), ['另一日'])
})

test('排菜期间可切换日期，新请求生效，旧响应不解除新锁，偏好传入后端', async t => {
  const p = homePage(t)
  const calls = []
  p.data.planOptions = { servings: 2, meatRatio: 50, avoidSpicy: true, excludeSeafood: true, flavors: ['清淡'] }
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'agentPlan', payload => {
    const request = { ...gate(), payload }
    calls.push(request)
    return request.promise
  })
  const old = p.planNormally()
  const date = p.data.weekDates.find(day => !day.today).key
  p.pickCalendarDate(event({ date }))
  const latest = p.planNormally()
  assert.equal(calls.length, 2)
  assert.equal(calls[1].payload.date, date)
  assert.deepEqual(calls[1].payload.plan_options, { avoidSpicy: true, excludeSeafood: true, flavors: ['清淡'] })
  assert.match(calls[1].payload.taste_avoid_text, /不辣.*不吃海鲜.*清淡/)
  calls[0].resolve({ engine: 'openai_agent', dishes: [{ title: '旧菜单' }] })
  await old
  await p.planNormally()
  assert.equal(calls.length, 2)
  calls[1].resolve({ engine: 'openai_agent', dishes: [{ title: '清炒芹菜' }] })
  await latest
  assert.deepEqual(p.data.dishes.map(d => d.title), ['清炒芹菜'])
  assert.equal(p.planPending, null)
})

test('跨午夜刷新在报价、编辑、房间写入与排菜结束后消费', async t => {
  const p = homePage(t)
  const today = currentWeek().todayKey
  for (const lock of ['quoteSheet', 'editor', 'roomBusy', 'planSaving']) {
    Object.assign(p.data, { todayKey: '2020-01-01', menuDate: '2020-01-01', isToday: true, [lock]: true })
    p.refreshCalendar()
    assert.ok(p._calendarRefreshPending)
    assert.equal(p.data.todayKey, '2020-01-01')
    if (lock === 'quoteSheet') p.closeQuoteSheet()
    else if (lock === 'editor') p.closeEditor()
    else p.finishView({ [lock]: false })
    assert.equal(p.data.menuDate, today)
    assert.equal(p._calendarRefreshPending, false)
  }
})

test('未稳定快门先同步出名称，再异步延迟贴纸与 JPEG，仍保留照片复核', async t => {
  const p = homePage(t)
  const classifier = require('../miniprogram/dishmodel/classifier')
  const view = { width: 96, height: 96, data: new Uint8Array(96 * 96 * 4) }
  const calls = []
  const fresh = {
    verified: false, at: Date.now(), view, match: { name: '旧标签' },
    encodeJpeg: () => { calls.push('jpeg'); return 'frame.jpg' }
  }
  t.mock.method(classifier, 'recognizeFrozenFrame', (frame, opts) => {
    calls.push('infer')
    assert.equal(frame, view)
    assert.equal(opts.fridge, true)
    return { match: { name: '青椒', source: 'pantry' }, sticker: () => { calls.push('png'); return 'frame.png' } }
  })
  p.frameWatch = { scope: p.fridgeScope, jpegReady: true, tracker: { grabFresh: () => fresh, stop() {} } }
  Object.assign(p.data, { editor: true, editorMode: 'camera', editorTarget: 'fridge', backendConfigured: false })
  p.scanLocalPhoto = () => { calls.push('check') }
  const pending = p.captureImage(() => assert.fail('不应拍第二张照片'), { inlineCamera: true })
  assert.equal(p.data.subject.name, '青椒')
  assert.equal(p.data.localSticker, '')
  assert.equal(p.captureDraft.precomputed, false)
  assert.deepEqual(calls, ['infer'])
  await pending
  assert.equal(p.data.localSticker, 'frame.png')
  assert.deepEqual(calls, ['infer', 'png', 'jpeg', 'check'])
})

test('AI 卡片在步骤中包含过敏原时阻止菜单和菜谱写入，缓存命中及零成本不扣余额', async t => {
  const p = homePage(t)
  const send = t.mock.method(api, 'agentApplyAction', () => assert.fail('不应提交'))
  for (const type of ['add_dishes', 'replace_planned_dishes', 'save_recipes']) {
    const field = type === 'save_recipes' ? 'recipes' : 'dishes'
    const a = agentPage(p, { id: type, type, payload: { [field]: [{ title: '拌菜', steps: [{ text: '撒上花生碎' }] }] } },
      { planOptions: { tasteAvoidText: '我对花生有严重过敏反应' } })
    await a.confirm()
    assert.match(a.data['messages[0].actions[0].error'], /忌口/)
    a.quotaPatch({ remaining_usd: 3 })
    a.quotaPatch({ cache_hit: true, estimated_usd: 1 })
    a.quotaPatch({ estimated_usd: 0 })
    assert.equal(a._remainingUsd, 3)
    a.quotaPatch({ estimated_usd: 1 })
    assert.equal(a._remainingUsd, 2)
  }
  assert.equal(send.mock.callCount(), 0)
  const wxml = require('node:fs').readFileSync(require.resolve('../miniprogram/agent/index.wxml'), 'utf8')
  assert.match(wxml, /value="{{fridgeText}}"\s+maxlength="1200"/)
})

test('AI 确认后立刻卸载，本地回执仍入队落盘且不再渲染已卸载页面', async t => {
  const p = homePage(t)
  global.getCurrentPages = () => [p]
  t.after(() => { delete global.getCurrentPages })
  const result = gate()
  t.mock.method(api, 'agentApplyAction', () => result.promise)
  const dishes = [{ title: '凉拌黄瓜' }]
  const a = agentPage(p, { id: 'late', type: 'add_dishes', payload: { dishes } })
  const task = a.confirm()
  a.onUnload()
  const before = a.patches.length
  result.resolve({ ok: true, applied_to: 'client_local', dishes })
  await task
  assert.equal(a.patches.length, before)
  assert.deepEqual(p.storage.get(p.storageKey).dayMenus[p.data.todayKey], dishes)
  assert.deepEqual(p.local.appliedAgentActions, ['late'])
  assert.equal(p.storage.has('wanfan_agent_delta'), false)
})

test('AI 变更只入队而菜单落盘失败时不标已应用，重试只写一次', async t => {
  const p = homePage(t)
  global.getCurrentPages = () => [p]
  t.after(() => { delete global.getCurrentPages })
  const save = wx.setStorageSync
  wx.setStorageSync = (key, value) => {
    if (key === p.storageKey) throw Error('full')
    return save(key, value)
  }
  const a = agentPage(p, { id: 'retry', type: 'add_dishes', payload: { dishes: [{ title: '拌面' }] } }, { fridgeScope: 'local' })
  await a.confirm()
  assert.notEqual(a.data['messages[0].actions[0].applied'], true)
  assert.match(a.data['messages[0].actions[0].error'], /保存|空间/)
  assert.equal(p.storage.get('wanfan_agent_delta').length, 1)
  assert.equal(p.applyPendingAgentDelta(), false)
  wx.setStorageSync = save
  await a.confirm()
  assert.equal(a.data['messages[0].actions[0].applied'], true)
  assert.equal(p.storage.get(p.storageKey).dayMenus[p.data.todayKey].length, 1)
  assert.equal(p.storage.has('wanfan_agent_delta'), false)
})

test('AI 云写回调晚到时不能写进同码另一成员的冰箱', async t => {
  const p = homePage(t)
  global.getCurrentPages = () => [p]
  t.after(() => { delete global.getCurrentPages })
  const room = fixtureRoom(p)
  p.applyRoom(room, { revision: 1, items: [] })
  const result = gate()
  t.mock.method(api, 'agentApplyAction', () => result.promise)
  const a = agentPage(p, { id: 'late-cloud', type: 'update_fridge', payload: { added: [{ name: '鸡蛋' }] } },
    { fridgeScope: 'room', roomCode: room.code, selfId: room.selfId })
  const task = a.confirm()
  p.applyRoom({ ...room, selfId: 'owner' }, { revision: 2, items: [] })
  result.resolve({ ok: true, applied_to: 'room', fridge: { revision: 5, items: [{ name: '鸡蛋' }] } })
  await task
  assert.equal(p.fridgeRevision, 2)
  assert.equal(p._pendingCloudSnapshot, null)
})

test('P0-1/P1-3: 后端排菜载荷不泄漏正则前瞻且编辑态确认 AI 卡片不误报未保存', async t => {
  const adapter = require('../miniprogram/agent/fullstack-adapter')
  const payload = adapter.buildGeneratePlanPayload({
    tasteAvoidText: '不吃牛肉、羊肉、鸡肉、内脏'
  })
  for (const req of ['牛肉', '羊肉', '鸡肉', '内脏']) {
    assert.ok(payload.excluded_ingredients.includes(req), `missing ${req}`)
  }
  assert.equal(payload.excluded_ingredients.some(s => /[()[\]?*+\\]/.test(s)), false)

  const p = homePage(t)
  p.data.editor = true
  global.getCurrentPages = () => [p]
  t.after(() => { delete global.getCurrentPages })
  t.mock.method(api, 'agentApplyAction', async () => ({ ok: true, applied_to: 'client_local', dishes: [{ title: '清炒西兰花' }] }))
  const a = agentPage(p, { id: 'ed-open', type: 'add_dishes', payload: { dishes: [{ title: '清炒西兰花' }] } })
  await a.confirm()
  assert.equal(a.data['messages[0].actions[0].applied'], true)
  assert.equal(a.data['messages[0].actions[0].error'] || '', '')
  assert.equal(p.pendingAgentDelta, true)
})

test('UX & perf polish: batched setData on date/tab/pin/area/fridge-reset, hypernym stock deduction, Chinese ranges, and planner mode switch', async t => {
  // 1. Chinese colloquial ranges parse as midpoint instead of concatenated two-digit numbers
  const ranged = Object.fromEntries(analyzeText('两三个番茄、一两个土豆、三四个鸡蛋').map(i => [i.name, i.amount]))
  assert.equal(ranged['番茄'], 2.5)
  assert.equal(ranged['土豆'], 1.5)
  assert.equal(ranged['鸡蛋'], 3.5)

  // 2. Shopping stock deduction supports hypernym parents (牛肉->牛腩, 豆腐->老豆腐) and count-unit variants (块/个/颗)
  const gap = deductFridgeStock(
    shoppingList([
      { title: '番茄牛腩', ingredients: [{ name: '牛腩', amount: 350, unit: '克' }] },
      { title: '葱烧老豆腐', ingredients: [{ name: '老豆腐', amount: 300, unit: '克' }] },
      { title: '拍黄瓜', ingredients: [{ name: '黄瓜', amount: 350, unit: '克' }] },
      { title: '清炒西兰花', ingredients: [{ name: '西兰花', amount: 300, unit: '克' }] }
    ]),
    [
      { name: '牛肉', amount: '500', unit: '克', status: 'fresh' },
      { name: '豆腐', amount: 1, unit: '块', status: 'fresh' },
      { name: '黄瓜', amount: 2, unit: '个', status: 'fresh' },
      { name: '西兰花', amount: 1, unit: '颗', status: 'fresh' }
    ]
  )
  for (const row of gap) {
    assert.equal(row.stockCovered, true, `${row.name} should be covered by fridge stock`)
    assert.equal(row.inFridge, true)
  }

  // 3. Natural taste/avoid phrases: parallel positive flavors & colloquial dislikes
  const pref = parseTasteAvoidText('喜欢清淡和酸甜，不要太辣，不爱吃香菜，不能碰花生')
  assert.deepEqual(pref.flavors.sort(), ['清淡', '酸甜'].sort())
  assert.equal(pref.avoidSpicy, true)
  assert.deepEqual(pref.avoidKeywords.sort(), ['花生', '香菜'].sort())
  assert.equal(parseTasteAvoidText('别太辣、别放葱').avoidSpicy, true)
  assert.deepEqual(parseTasteAvoidText('别太辣、别放葱').avoidKeywords, ['葱'])

  // 4. Batched setData on calendar date switch (1 patch instead of 3), recipes tab switch (1 patch, no empty {}), and local fridge remove
  const p = homePage(t)
  p.local.dishes = [{ id: 'r1', title: '手撕包菜' }]
  p.applyDishes([{ id: 'd1', title: '番茄炒蛋', ingredients: [{ name: '番茄', amount: 200, unit: '克' }] }])
  p.patches.length = 0
  const nextDate = p.data.weekDates.find(d => !d.today).key
  p.selectMenuDate(nextDate)
  assert.equal(p.patches.length, 1, 'date switch should batch into a single setData')
  assert.equal(p.patches[0].menuDate, nextDate)
  assert.equal(Object.hasOwn(p.patches[0], 'weekDates'), false)

  p.patches.length = 0
  p.switchTab(event({ tab: 'recipes' }))
  assert.equal(p.patches.length, 1, 'recipes tab switch should merge recipePatch into one setData')
  assert.equal(p.data.recipeLibrary.length, 1)
  p.patches.length = 0
  p.switchTab(event({ tab: 'menu' }))
  p.patches.length = 0
  p.switchTab(event({ tab: 'recipes' }))
  assert.equal(p.patches.length, 1)
  assert.equal(Object.hasOwn(p.patches[0], 'recipeLibrary'), false)

  // Local fridge remove should not re-render fridgeItems twice
  p.local.fridgeItems = [{ name: '番茄', storedDate: p.data.todayKey }, { name: '鸡蛋', storedDate: p.data.todayKey }]
  p.setData(p.fridgeDateData(p.data.todayKey, p.local.fridgeItems))
  p.patches.length = 0
  await p.removeFridgeItem(event({ name: '番茄' }))
  assert.equal(p.patches.filter(patch => Object.hasOwn(patch, 'fridgeItems')).length, 1)
  assert.deepEqual(p.data.fridgeItems.map(i => i.name), ['鸡蛋'])

  // Cloud resetFridge(snapshot) skips empty-fridge loading flash and skips redundant sync when called from applyRoom
  p.data.cloudReady = true
  p.patches.length = 0
  p.applyRoom(fixtureRoom(p, 'FASTROOM', 2), { revision: 4, items: [{ name: '土豆', storedDate: p.data.todayKey }] })
  assert.ok(!p.patches.some(patch => patch.fridgeStatus === 'loading'), 'cached/provided snapshot must not flash loading')
  assert.equal(p.data.fridgeItems[0].name, '土豆')

  // 5. Recipe search matches common synonyms (西蓝花/包菜/地瓜/青瓜)
  p.editDishSearch(event({}, '西蓝花'))
  assert.ok(p.data.dishSearchResults.length > 0)
  const broccoliIds = p.data.dishSearchResults.map(d => d.id)
  p.editDishSearch(event({}, '西兰花'))
  assert.deepEqual(p.data.dishSearchResults.map(d => d.id), broccoliIds)

  // 6. Confusable invite characters (0/1/I/O) produce an actionable hint
  p.data.invite = 'TABLE028'
  p.lookupInvitePreview()
  assert.match(p.data.invitePreviewError, /不含 0、1、I、O/)

  // 7. Switching planner mode (fridge <-> normal) on the same date cancels stale request and starts new mode
  const calls = []
  p.data.room = null
  p.data.cloudReady = false
  p.local.fridgeItems = [{ name: '番茄', storedDate: p.data.todayKey }, { name: '鸡蛋', storedDate: p.data.todayKey }]
  p.setData(p.fridgeDateData(p.data.todayKey, p.local.fridgeItems))
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'agentPlan', payload => {
    const req = { ...gate(), payload }
    calls.push(req)
    return req.promise
  })
  const firstRun = p.planFromFridge()
  const dupRun = p.planFromFridge()
  await dupRun
  assert.equal(calls.length, 1, 'same-mode double-tap remains deduplicated')
  const switchRun = p.planNormally()
  assert.equal(calls.length, 2, 'switching mode on same date must not be silently dropped')
  assert.equal(calls[0].payload.mode, 'fridge')
  assert.equal(calls[1].payload.mode, 'normal')
  calls[0].resolve({ engine: 'openai_agent', dishes: [{ title: '旧冰箱菜' }] })
  await firstRun
  calls[1].resolve({ engine: 'openai_agent', dishes: [{ title: '新推荐菜' }] })
  await switchRun
  assert.deepEqual(p.data.dishes.map(d => d.title), ['新推荐菜'])

  // 8. Invalid calendar date in fridge storedDate returns null age instead of rolling over
  const invalidAge = p.fridgeDateData(p.data.todayKey, [{ name: '番茄', storedDate: '2026-02-30' }]).fridgeItems[0]
  assert.equal(invalidAge.age, null)
  assert.equal(invalidAge.freshness, 'unknown')
})

test('Cross-stack polish: vegan meatRatio=0 exclusion, PLAN/ACTION conflict expiry, quotaPatch fallback guard, and local fridge synonym removal', async t => {
  // 1. buildGeneratePlanPayload includes 全素 when meatRatio === 0 so backend engine filters meat soups/eggs/dairy
  const adapter = require('../miniprogram/agent/fullstack-adapter')
  const veganPayload = adapter.buildGeneratePlanPayload({ meatRatio: 0 })
  assert.equal(veganPayload.meat_ratio, 0)
  assert.ok(veganPayload.excluded_ingredients.includes('全素'))
  assert.equal(adapter.buildGeneratePlanPayload({ meatRatio: 50 }).excluded_ingredients.includes('全素'), false)

  // 2. mergeLocalFridgeItems removes strict synonyms (番茄 -> 西红柿) while preferring exact match if both exist
  const removedAlias = mergeLocalFridgeItems(
    [{ name: '西红柿', amount: 2, unit: '个' }, { name: '鸡蛋', amount: 4, unit: '个' }],
    [],
    ['番茄'],
    '2026-12-27'
  )
  assert.deepEqual(removedAlias.map(i => i.name), ['鸡蛋'])
  const keptAliasWhenExact = mergeLocalFridgeItems(
    [{ name: '番茄', amount: 1, unit: '个' }, { name: '西红柿', amount: 2, unit: '个' }],
    [],
    ['番茄'],
    '2026-12-27'
  )
  assert.deepEqual(keptAliasWhenExact.map(i => i.name), ['西红柿'])

  // 3. Agent confirmAction expires cards on PLAN_CONFLICT and ACTION_CONFLICT (not only FRIDGE_CONFLICT)
  const p = homePage(t)
  const room = fixtureRoom(p)
  const planErr = Object.assign(new Error('菜单已被其他成员更新，请刷新后重新排菜。'), { code: 'PLAN_CONFLICT', status: 400 })
  t.mock.method(api, 'agentApplyAction', async () => { throw planErr })
  const aPlan = agentPage(p, {
    id: 'act_plan_stale', type: 'replace_planned_dishes',
    payload: { date: p.data.todayKey, dishes: [{ title: '清炒生菜' }], expectedRevision: 1 }
  }, { roomCode: room.code, menuRoomCode: room.code, menuRoomAccountMenu: true, selfId: room.selfId })
  await aPlan.confirm()
  assert.equal(aPlan.data['messages[0].actions[0].expired'], true)
  assert.match(aPlan.data['messages[0].actions[0].error'], /菜单已更新/)

  const actionErr = Object.assign(new Error('该操作编号已被用于其他目标或内容，请重新生成确认卡片。'), { code: 'ACTION_CONFLICT', status: 400 })
  t.mock.method(api, 'agentApplyAction', async () => { throw actionErr })
  const aDup = agentPage(p, {
    id: 'act_dup_conflict', type: 'add_dishes',
    payload: { date: p.data.todayKey, dishes: [{ title: '清炒生菜' }] }
  })
  await aDup.confirm()
  assert.equal(aDup.data['messages[0].actions[0].expired'], true)
  assert.match(aDup.data['messages[0].actions[0].error'], /已失效/)

  // 4. quotaPatch must never turn statusReady=true on daily_limit_reached, budget_exhausted, or unconfigured fallback
  const aStatus = agentPage(p, { id: 'q', type: 'add_dishes', payload: { dishes: [] } })
  const dailyPatch = aStatus.quotaPatch({ remaining_usd: 34.5 }, { engine: 'fallback', error_code: 'daily_limit_reached' })
  assert.equal(dailyPatch.statusReady, false)
  assert.match(dailyPatch.statusText, /今日 AI 配额/)
  const budgetPatch = aStatus.quotaPatch({ remaining_usd: 1.0 }, { engine: 'fallback', error_code: 'budget_exhausted' })
  assert.equal(budgetPatch.statusReady, false)
  assert.equal(aStatus._remainingUsd, 0)
  const aFresh = agentPage(p, { id: 'q2', type: 'add_dishes', payload: { dishes: [] } })
  assert.deepEqual(aFresh.quotaPatch({ remaining_usd: 35.0 }, { engine: 'fallback' }), {})
})

test('复合忌口拆分后覆盖括号食材、衍生品、旧设置和计划编辑器', t => {
  const p = homePage(t)
  const groups = {
    虾蟹: ['虾', '蟹'], 鱼虾: ['鱼', '虾'], 牛羊: ['牛肉', '羊肉'],
    葱姜蒜: ['葱', '姜', '蒜'], 葱蒜: ['葱', '蒜'], 蛋奶: ['蛋', '奶']
  }
  for (const [term, words] of Object.entries(groups)) {
    assert.deepEqual(parseTasteAvoidText('我对' + term + '过敏').avoidKeywords, words)
    p.refreshPlan({ tasteAvoidText: '忌口（' + term + '）' })
    assert.deepEqual(p.data.planOptions.avoidKeywords, words)
    for (const title of words) assert.equal(isDishAllowedByOptions({ title }, { avoidKeywords: [term] }), false)
  }
  assert.deepEqual(parseTasteAvoidText('忌口（花生、牛奶）').avoidKeywords, ['花生', '牛奶'])
  assert.deepEqual(parseTasteAvoidText('忌口（花生、重度、牛奶）').avoidKeywords, ['花生', '牛奶'])
  assert.deepEqual(parseTasteAvoidText('花生(重度)过敏，忌口(牛奶、鱼虾)').avoidKeywords, ['花生', '牛奶', '鱼', '虾'])
  const { buildGeneratePlanPayload } = require('../miniprogram/agent/fullstack-adapter')
  for (const options of [{ meatRatio: 0 }, { tasteAvoidText: '海鲜过敏且不吃葱姜蒜' }]) {
    const excluded = buildGeneratePlanPayload(options).excluded_ingredients
    assert.ok(excluded.length <= 48)
    assert.ok(excluded.every(term => !/[()[\]?*+\\]/.test(term)))
  }
  const terms = {
    黄豆: '大豆 豆腐 豆浆 生抽 老抽 酱油 豆奶 素鸡', 虾: '虾仁 虾皮 海米',
    鱼虾: '鱼露 鱼丸 海米 鳗鱼', 虾蟹: '蟹黄 螃蟹 海米', 贝类: '瑶柱 干贝 青口 蚝油 牡蛎 花甲',
    海鲜: '瑶柱 鱼露 蟹柳 蚝油 海米', 蘑菇: '杏鲍菇 海鲜菇 口蘑', 蛋奶: '皮蛋 蛋液 乳清 黄油 奶酪',
    牛羊: '牛腩 肥牛 羊排', 葱姜蒜: '小葱 姜片 蒜末', 葱蒜: '洋葱 蒜蓉'
  }
  for (const [allergen, foods] of Object.entries(terms)) for (const name of foods.split(' ')) {
    const dish = { title: '拌菜', ingredients: [{ name }] }
    assert.equal(isDishAllowedByOptions(dish, { tasteAvoidText: '忌口（' + allergen + '）' }), false, allergen + '/' + name)
    assert.equal(isDishAllowedByOptions({ title: '拌菜', notes: '加入' + name }, { avoidIngredients: [allergen] }), false)
  }
  p.refreshPlan({ tasteAvoidText: '全素，虾蟹过敏' })
  p.refreshPlan({ servings: 3 })
  assert.equal(p.data.planOptions.allVeg, true)
  p.refreshPlan({ tasteAvoidText: '' })
  assert.equal(p.data.planOptions.allVeg, false)
  assert.deepEqual(p.data.planOptions.avoidKeywords, [])
})

test('否定只约束紧邻成分，重复提及、转折、双重否定和备料都要逐次检查', () => {
  const opts = { tasteAvoidText: '忌口（花生、牛奶、虾）' }
  const allowed = text => isDishAllowedByOptions({ title: '拌菜', steps: [{ text }] }, opts)
  for (const text of ['不放花生', '不含牛奶', '已避开花生、牛奶', '免放虾仁', '不加花生碎，拌匀']) {
    assert.equal(allowed(text), true, text)
  }
  for (const text of ['不能不放花生', '不可不放花生', '不含糖的花生酱', '不放葱再撒花生碎', '不放花生但最后撒花生碎',
    '去皮花生', '去红衣花生', '去虾线', '不放蒜改用海米', '不含牛奶，用奶油调味', '不放花生。花生去红衣']) {
    assert.equal(allowed(text), false, text)
  }
  assert.equal(isDishAllowedByOptions({ title: '拌菜', remark: '不放花生', ingredients: [{ name: '花生油' }] }, opts), false)
})

test('自由文本全素独立于默认荤素比例，生成菜单过滤动物原料和汤底', () => {
  for (const word of ['全素', '纯素', '严格素食']) {
    const options = { tasteAvoidText: '我要' + word, meatRatio: 50, mode: 'weekly', recipeSource: 'all' }
    assert.equal(parseTasteAvoidText(options.tasteAvoidText).allVeg, true)
    for (const name of ['肉末', '牛腩', '蛋液', '奶粉', '虾皮', '骨汤', '骨头汤', '瑶柱', '蚝油', '鱼露']) {
      assert.equal(isDishAllowedByOptions({ title: '拌菜', steps: [{ text: '加入' + name }] }, options), false, name)
    }
    for (const title of ['素鸡', '杏鲍菇', '豆奶', '海鲜菇', '牛油果']) assert.ok(isDishAllowedByOptions({ title }, options))
    const dishes = generatePlan(options).flatMap(day => day.dishes)
    assert.ok(dishes.length)
    for (const dish of dishes) {
      assert.equal(isDishAllowedByOptions(dish, { meatRatio: 0 }), true)
      assert.doesNotMatch(dish.ingredients.map(i => i.name).join(' '), /骨汤|瑶柱|蚝油|鸡蛋|牛奶|鱼露|猪肉|海米/)
    }
  }
})

test('变质备注、待复核和生活用品在排菜、抵扣与 AI 上下文中统一排除', t => {
  const p = homePage(t)
  const { isEdibleFridgeItem } = require('../miniprogram/utils/fridge')
  const items = shoppingList([{ title: '炒蛋', ingredients: [{ name: '鸡蛋', amount: 2, unit: '个' }] }])
  const excluded = ['变质', '发霉', '腐烂', '发臭', '过期', '坏了', '不可食用', '不能吃'].map(word => ({ remark: '这袋' + word + '请清理' }))
  for (const fields of [...excluded, { rawStatus: 'review' }, { freshness: 'review' }, { status: 'review' }, { kind: '生活用品' }]) {
    const row = { name: '鸡蛋', amount: 3, unit: '个', storedDate: p.data.todayKey, ...fields }
    p.data.fridgeItems = [row]
    assert.equal(isEdibleFridgeItem(row), false)
    assert.deepEqual(p.fridgePlanInputs().fridgeNames, [])
    assert.equal(deductFridgeStock(items, [row])[0].inFridge, false)
    const ctx = buildAgentContext({ rawFridgeItems: [row], todayKey: p.data.todayKey })
    assert.deepEqual(ctx.fridgeItems, [])
    assert.equal(ctx.rawFridgeItems.length, 1)
  }
  assert.equal(isEdibleFridgeItem({ name: '纸巾' }), false)
  assert.equal(isEdibleFridgeItem({ name: '青菜', remark: '今天买的' }), true)
})

test('同名手工用量和原始识别合并时保留显式 review，不把候选当成可食用库存', async t => {
  const p = homePage(t)
  for (const raw of [false, true]) {
    p.local.fridgeItems = []
    const detected = { name: '西红柿', status: 'review', rawStatus: '' }
    p.captureDraft = raw ? { analysis: { ingredients: [detected] } } : null
    Object.assign(p.data, { editor: true, editorTarget: 'fridge', fridgeText: '番茄3个',
      fridgeCandidates: [raw ? { name: '番茄' } : detected, { name: '番茄', amount: 1, unit: '个' }] })
    await p.persistFridgeCapture()
    assert.equal(p.local.fridgeItems.length, 1)
    assert.equal(p.local.fridgeItems[0].amount, 3)
    assert.equal(p.local.fridgeItems[0].status, 'review')
    assert.deepEqual(p.fridgePlanInputs().fridgeNames, [])
  }
})

for (const op of ['数量与单位', '删除与换图', '仅改备注']) test('冰箱三方合并按完整用量和稳定照片引用判定冲突 ' + op, async t => {
  const p = homePage(t)
  p.data.cloudReady = true
  t.mock.method(api, 'isConfigured', () => false)
  const base = { name: '番茄', amount: 1, unit: '个', storedDate: p.data.todayKey, photo: 'collab-media://m_1234567890abcdef' }
  const live = { ...base, unit: '斤', photo: 'collab-media://m_fedcba0987654321' }
  p.applyFridgeSnapshot({ revision: 1, items: [base] })
  p.editFridgeItem(event({ name: base.name }))
  assert.equal(p.editBase.photo, base.photo)
  if (op === '数量与单位') p.data.fridgeText = '番茄2个'
  if (op === '删除与换图') p.clearFridgePhoto()
  if (op === '仅改备注') p.data.fridgeRemark = '先吃'
  t.mock.method(rooms, 'getFridge', async () => ({ revision: 2, items: [live] }))
  const writes = t.mock.method(rooms, 'changeFridge', async ({ expectedRevision, updated }) => {
    if (expectedRevision === 1) throw Object.assign(Error('conflict'), { code: 'FRIDGE_CONFLICT' })
    return { revision: 3, items: rooms.applyFridgeChange([live], { updated }) }
  })
  const safe = op === '仅改备注'
  assert.equal(await p.saveEditedFridgeItem(), safe)
  assert.equal(writes.mock.callCount(), safe ? 2 : 1)
  const next = p.data.fridgeItems[0]
  assert.deepEqual([next.amount, next.unit, next.photoRef], [1, '斤', live.photo])
  if (safe) {
    assert.equal(writes.mock.calls[1].arguments[0].updated.item.photo, undefined)
    assert.equal(next.remark, '先吃')
  } else assert.match(p.data.fridgeMessage, /同一字段/)
})

for (const target of ['fridge', 'menu']) test('默认共享菜单迟到时保护编辑草稿，关闭后才切换 ' + target, async t => {
  const p = homePage(t)
  const request = gate()
  const stock = t.mock.method(rooms, 'getFridge', async () => ({ revision: 3, items: [] }))
  t.mock.method(rooms, 'getOwnedMenu', () => request.promise)
  const task = p.restoreRoom()
  p.data.tab = target
  p.openTabAdd()
  const scope = p.fridgeScope
  p.data.fridgeText = '青菜300克'
  p.data.draft.title = '新菜'
  request.resolve(fixtureRoom(p))
  await task
  assert.equal(p.data.editor, true)
  assert.equal(p.data.fridgeText, '青菜300克')
  assert.equal(p.data.draft.title, '新菜')
  assert.equal(p.fridgeScope, scope)
  assert.equal(p.data.room, null)
  assert.equal(stock.mock.callCount(), 0)
  p.closeEditor()
  assert.equal(p.fullRoom().code, 'TESTROOM')
  assert.equal(p.local.roomCode, 'TESTROOM')
  assert.equal(stock.mock.callCount(), 1)
  assert.equal(p._pendingOwnedRoom, null)
})

test('切换身份或离开房间后，不消费旧编辑器暂存的默认菜单', async t => {
  const p = homePage(t)
  p.data.editor = true
  t.mock.method(rooms, 'getOwnedMenu', async () => fixtureRoom(p))
  await p.restoreRoom()
  p.roomVersion++
  p.closeEditor()
  assert.equal(p.data.room, null)
})

for (const first of ['pin', 'delete']) test('置顶和删除并发，成功快照不会被另一请求的迟到失败回滚 ' + first, async t => {
  const p = homePage(t)
  const room = fixtureRoom(p)
  const day = p.data.todayKey
  const other = { id: 'other', title: '另一道菜', version: 1 }
  room.dayMenus[day].push(other)
  p.applyRoom(room, { revision: 1, items: [] })
  const pin = gate(), del = gate()
  t.mock.method(rooms, 'setPinned', () => pin.promise)
  t.mock.method(rooms, 'removeDish', () => del.promise)
  const a = p.toggleDishPin(event({ id: 'shared' }))
  p.data.swipeOpen = 'menu:other'
  const b = p.deleteListedDish(event({ id: 'other', list: 'menu' }))
  const expected = first === 'pin' ? [{ ...room.dayMenus[day][0], pinned: true }, other] : [room.dayMenus[day][0]]
  const next = { ...room, revision: 6, dayMenus: { [day]: expected } }
  if (first === 'pin') { pin.resolve(next); await a; del.reject(Error('offline')) }
  else { del.resolve(next); await b; pin.reject(Error('offline')) }
  await Promise.all([a, b])
  assert.equal(p.data.room.revision, 6)
  assert.equal(p.fullRoom().revision, 6)
  assert.deepEqual(p.fullRoom().dayMenus[day], expected)
  assert.deepEqual(p.data.dishes.map(i => [i.id, !!i.pinned]), expected.map(i => [i.id, !!i.pinned]))
})

test('冰箱轮询遇到低版本合法快照只忽略，非法响应仍报错', async t => {
  const p = homePage(t)
  p.data.cloudReady = true
  p.applyFridgeSnapshot({ revision: 5, items: [{ name: '番茄' }] })
  const read = t.mock.method(rooms, 'getFridge', async () => ({ revision: '4', items: [] }))
  p.patches.length = 0
  await p.refreshFridge()
  assert.equal(p.fridgeRevision, 5)
  assert.equal(p.data.fridgeStatus, 'ready')
  assert.equal(p.data.fridgeItems[0].name, '番茄')
  assert.deepEqual(p.patches, [])
  read.mock.mockImplementation(async () => ({ revision: -1, items: [] }))
  await p.refreshFridge()
  assert.equal(p.data.fridgeStatus, 'error')
})

test('共享冰箱 loading 时不把缓存版本交给 AI，缺版本即使卡片自带版本也不提交', async t => {
  const p = homePage(t)
  const room = fixtureRoom(p)
  p.applyRoom(room, { revision: 5, items: [] })
  p.data.fridgeStatus = 'loading'
  p.openAgentPage()
  const raw = p.storage.get('wanfan_agent_ctx')
  assert.equal(raw.fridgeRevision, null)
  global.getCurrentPages = () => [p]
  t.after(() => { delete global.getCurrentPages })
  const send = t.mock.method(api, 'agentApplyAction', async () => ({ ok: true, applied_to: 'room' }))
  const card = { id: 'stock', type: 'update_fridge', payload: { added: [{ name: '番茄' }] } }
  for (const expectedRevision of [undefined, 8]) {
    const a = agentPage(p, { ...card, expectedRevision }, raw)
    await a.confirm()
    assert.match(a.data['messages[0].actions[0].error'], /刷新库存/)
  }
  assert.equal(send.mock.callCount(), 0)
  p.data.fridgeStatus = 'ready'
  const a = agentPage(p, card, { ...raw, fridgeRevision: 0 })
  await a.confirm()
  assert.equal(send.mock.calls[0].arguments[0].payload.expectedRevision, 0)
})

test('发版前P1回归：口味偏好不吞后缀忌口、水产/大豆蛋白端云对齐、混合过敏声明触发旧卡片复核', async t => {
  const { generatePlan, isDishAllowedByOptions } = require('../miniprogram/utils/meal-planner')
  const { chatDiet } = require('../miniprogram/agent/helper')
  // P1-1: preference + suffix avoid
  const parsed = parseTasteAvoidText('喜欢清淡、鸡蛋不能吃')
  assert.deepEqual(parsed.flavors, ['清淡'])
  assert.deepEqual(parsed.avoidKeywords, ['鸡蛋'])
  const weekEgg = generatePlan({ mode: 'weekly', seed: 0, tasteAvoidText: '喜欢清淡、鸡蛋不能吃' })
  assert.equal(weekEgg.length, 5)
  for (const day of weekEgg) {
    for (const dish of day.dishes) {
      assert.ok(!/蛋/.test(dish.title), `不应推荐含蛋菜品: ${dish.title}`)
    }
  }
  assert.deepEqual(parseTasteAvoidText('喜欢清淡、花生、鸡蛋不能吃').avoidKeywords, ['花生', '鸡蛋'])
  assert.deepEqual(parseTasteAvoidText('喜欢清淡、鸡蛋不能吃呀').avoidKeywords, ['鸡蛋'])
  assert.deepEqual(parseTasteAvoidText('喜欢吃番茄、土豆、鸡蛋不能吃').avoidKeywords, ['鸡蛋'])
  assert.equal(parseTasteAvoidText('喜欢清淡、不辣').avoidSpicy, true)

  // P1-3: client-server allergen category parity (水产 & 大豆蛋白, incl. 海米 & 百叶)
  const weekSea = generatePlan({ mode: 'weekly', seed: 0, tasteAvoidText: '我对水产过敏' })
  assert.equal(weekSea.length, 5)
  for (const day of weekSea) {
    for (const dish of day.dishes) {
      const names = (dish.ingredients || []).map(x => x.name).join(' ')
      const clean = (dish.title + ' ' + names).replace(/鱼香(?=肉丝|茄子|鸡蛋|豆腐|鸡丝|藕片|杏鲍菇|汁|酱)/g, '')
      assert.ok(!/虾|蟹|鱼|贝|蚝|海米/.test(clean), `不应推荐水产菜品: ${dish.title}`)
    }
  }
  const weekSoy = generatePlan({ mode: 'weekly', seed: 1, tasteAvoidText: '我对大豆蛋白过敏' })
  assert.equal(weekSoy.length, 5)
  for (const day of weekSoy) {
    for (const dish of day.dishes) {
      const names = (dish.ingredients || []).map(x => x.name).join(' ')
      assert.ok(!/豆腐|豆皮|腐竹|豆干|百叶|生抽|老抽|酱油/.test(dish.title + names), `不应推荐大豆菜品: ${dish.title}`)
    }
  }
  assert.equal(isDishAllowedByOptions({ title: '清炒百叶', ingredients: [{ name: '百叶' }] }, { avoidKeywords: ['大豆蛋白'] }), false)
  // Closed-noun negation list: dynamic avoid terms must NOT bypass static food-noun whitelist
  for (const step of ['不放辣椒只撒葱花和花生碎', '不放辣椒搁蒜和花生碎']) {
    assert.equal(
      isDishAllowedByOptions(
        { title: '凉拌黄瓜', ingredients: [{ name: '黄瓜' }], steps: [{ text: step }] },
        { tasteAvoidText: '花生过敏，不放辣椒搁蒜' }
      ),
      false,
      step
    )
  }

  // Survey/plan entry: mixed allergy statements with/without particles or separators
  for (const phrase of ['我对花生过敏而对牛奶不过敏', '我对花生过敏对牛奶不过敏', '我对花生过敏了对牛奶不过敏', '我对花生过敏牛奶不过敏']) {
    assert.deepEqual(parseTasteAvoidText(phrase).avoidKeywords, ['花生'], phrase)
    const week = generatePlan({ mode: 'weekly', seed: 11, tasteAvoidText: phrase })
    for (const day of week) {
      for (const dish of day.dishes) {
        const names = (dish.ingredients || []).map(x => x.name).join(' ')
        assert.ok(!/花生|宫保/.test(dish.title + names), `不应推荐含花生菜品: ${dish.title}`)
      }
    }
  }

  // P1-2 & P1-3 & P1-4: mixed allergy + modal particles in chatDiet invalidate old cards
  for (const msg of ['花生过敏、牛奶不过敏', '我对花生过敏而对牛奶不过敏', '我对花生过敏了对牛奶不过敏', '我对花生过敏牛奶不过敏']) {
    const mixed = chatDiet(msg)
    assert.ok(mixed, msg)
    assert.deepEqual(mixed.avoidKeywords, ['花生'], msg)
    assert.equal(mixed.uncertain, false, msg)
  }
  for (const msg of ['喜欢清淡、鸡蛋不能吃呀，花生过敏', '鸡蛋不能吃、花生过敏', '喜欢清淡、鸡蛋不能吃呀、我对花生过敏']) {
    assert.deepEqual(chatDiet(msg).avoidKeywords, ['鸡蛋', '花生'], msg)
  }
  assert.equal(chatDiet('牛奶不过敏'), null)
  assert.deepEqual(chatDiet('鸡蛋不能吃、牛奶不过敏').avoidKeywords, ['鸡蛋'])

  const p = homePage(t)
  const card = {
    id: 'peanut-card',
    type: 'replace_planned_dishes',
    payload: { dishes: [{ title: '宫保鸡丁', ingredients: [{ name: '鸡肉' }, { name: '花生米' }] }] }
  }
  const a = agentPage(p, card, { fridgeScope: 'local' })
  t.mock.method(api, 'agentChat', async () => ({ reply: '已记录花生过敏。', actions: [] }))
  await a.sendTextMessage('我对花生过敏了对牛奶不过敏')
  assert.equal(a.data['messages[0].actions[0].expired'], true)
  await a.confirm()
  assert.ok(!a.data['messages[0].actions[0].applied'])
  assert.match(a.data['messages[0].actions[0].error'], /忌口/)

  const eggCard = {
    id: 'egg-card',
    type: 'replace_planned_dishes',
    payload: { dishes: [{ title: '番茄炒蛋', ingredients: [{ name: '番茄' }, { name: '鸡蛋' }] }] }
  }
  const a2 = agentPage(p, eggCard, { fridgeScope: 'local' })
  await a2.sendTextMessage('喜欢清淡、鸡蛋不能吃呀，花生过敏')
  assert.equal(a2.data['messages[0].actions[0].expired'], true)
  await a2.confirm()
  assert.ok(!a2.data['messages[0].actions[0].applied'])
})
