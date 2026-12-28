const test = require('node:test')
const assert = require('node:assert/strict')
const helper = require('../miniprogram/agent/helper')

test('buildAgentContext normalizes room, fridge, dishes, and plan options safely', () => {
  const ctx = helper.buildAgentContext({
    roomCode: '  ABCD2345 ',
    menuDate: '2026-12-24',
    menuName: '屁屁苏苏的菜单',
    planOptions: { servings: 3, meatRatio: 60, budget: 50, tasteAvoidText: '不吃香菜' },
    fridgeItems: [
      { name: '番茄', amount: 3, unit: '个', storedDate: '2026-12-20' },
      { name: '  ', amount: 1 }
    ],
    dishes: [{ title: '彩椒鸡腿肉', pinned: true, ingredients: [{ name: '鸡腿肉' }] }],
    recipes: [{ title: '红烧排骨' }]
  })

  assert.equal(ctx.roomCode, 'ABCD2345')
  assert.equal(ctx.planOptions.servings, 3)
  assert.equal(ctx.fridgeItems.length, 1)
  assert.equal(ctx.fridgeItems[0].name, '番茄')
  assert.equal(ctx.dishes.length, 1)
  assert.equal(ctx.recipes[0].title, '红烧排骨')
})

test('summarizeActionCard formats dishes, fridge updates, and saved recipes cleanly', () => {
  const dishCard = helper.summarizeActionCard({
    id: 'act_1',
    type: 'add_dishes',
    title: '加入菜单（1 道菜）',
    summary: '消耗临期番茄',
    payload: {
      date: '2026-12-24',
      dishes: [{ title: '番茄肥牛锅', reason: '酸甜下饭', ingredients: [{ name: '番茄' }, { name: '肥牛' }] }]
    }
  })
  assert.equal(dishCard.confirmLabel, '加入菜单')
  assert.equal(dishCard.previewRows.length, 1)
  assert.equal(dishCard.previewRows[0].head, '番茄肥牛锅')
  assert.equal(dishCard.applied, false)

  const fridgeCard = helper.summarizeActionCard({
    id: 'act_2',
    type: 'update_fridge',
    title: '更新冰箱',
    payload: {
      added: [{ name: '鲜牛奶', amount: 1, unit: '瓶', storedDate: '2026-12-24' }],
      removed_names: ['老豆腐']
    }
  })
  assert.equal(fridgeCard.confirmLabel, '同步到冰箱')
  assert.deepEqual(
    fridgeCard.previewRows.map(r => r.head),
    ['＋ 鲜牛奶 1瓶', '− 老豆腐']
  )

  const recipeCard = helper.summarizeActionCard({
    id: 'act_3',
    type: 'save_recipes',
    title: '收藏拿手菜',
    payload: {
      recipes: [{ title: '葱油鸡', ingredients: [{ name: '鸡腿' }], steps: [{ text: '腌制' }, { text: '焖熟' }] }]
    }
  })
  assert.equal(recipeCard.confirmLabel, '保存到拿手菜单')
  assert.equal(recipeCard.previewRows[0].sub, '1 项食材 · 2 步做法')
})

test('mergeLocalDishes preserves pinned and manual dishes when replacing planned dishes', () => {
  const existing = [
    { title: '手加红烧肉', planned: false },
    { title: '置顶蒸蛋', planned: true, pinned: true },
    { title: '旧推荐青菜', planned: true }
  ]
  const merged = helper.mergeLocalDishes(existing, [{ title: '番茄肥牛锅', planned: true }, { title: '手加红烧肉', planned: true }], true)
  assert.deepEqual(merged.map(d => d.title), ['手加红烧肉', '置顶蒸蛋', '番茄肥牛锅'])
})

test('P0-2: capture-mode accepts openai_vision dish/pet subjects and preserves cloud tip', () => {
  const { recipeSubject, captureModeControls } = require('../miniprogram/utils/capture-mode')

  const dish = recipeSubject({
    name: '糖醋排骨',
    kind: '食物',
    source: 'openai_vision',
    items: ['排骨', '白糖'],
    alternatives: ['红烧排骨'],
    tip: '色泽红亮，酸甜开胃，配米饭一绝！'
  })
  assert.ok(dish)
  assert.equal(dish.name, '糖醋排骨')
  assert.equal(dish.source, 'openai_vision')
  assert.equal(dish.tip, '色泽红亮，酸甜开胃，配米饭一绝！')
  assert.deepEqual(dish.items, ['排骨', '白糖'])

  const pet = recipeSubject({ name: '猫', kind: '宠物', source: 'openai_vision', tip: '可爱小猫不入菜哦' })
  assert.ok(pet)
  assert.equal(pet.kind, '宠物')
  assert.equal(pet.tip, '可爱小猫不入菜哦')

  // dishSuggestions upgrades a coarse local semantic guess to a confident openai_vision dish
  const page = {
    ...captureModeControls,
    data: { draft: { title: '', ingredients: [] } },
    suggestedIngredients: subj => (subj.items || []).map(name => ({ name, amount: null, unit: '' }))
  }
  const res = page.dishSuggestions(
    { name: '拔丝地瓜', kind: '食物', source: 'semantic', tentative: false },
    {
      engine: 'openai_vision',
      subject: { name: '糖醋排骨', kind: '食物', source: 'openai_vision', items: ['排骨'], tip: '酸甜可口' },
      ingredients: [{ name: '排骨', amount: 400, unit: '克', confidence: 0.95 }]
    }
  )
  assert.equal(res.localPhoto, false)
  assert.equal(res.subject.name, '糖醋排骨')
  assert.equal(res.subject.tip, '酸甜可口')
  assert.ok(res.dishPicks.some(r => r.name === '排骨'))
})

test('P1-1/2: mergeLocalFridgeItems updates and removes items cleanly', () => {
  const next = helper.mergeLocalFridgeItems(
    [{ name: '番茄', amount: 2, unit: '个', storedDate: '2026-12-20' }, { name: '老豆腐', amount: 1, unit: '盒', storedDate: '2026-12-21' }],
    [{ name: '鲜牛奶', amount: 1, unit: '瓶', storedDate: '2026-12-24' }, { name: '番茄', amount: 5, unit: '个', storedDate: '2026-12-24' }],
    ['老豆腐'],
    '2026-12-24'
  )
  assert.deepEqual(next.map(i => [i.name, i.amount, i.storedDate]), [
    ['番茄', 5, '2026-12-24'],
    ['鲜牛奶', 1, '2026-12-24']
  ])
})

test('P1-5: backend-client pins /api/v1/agent/* to cloudContainer even if a debug base URL is stored', async t => {
  const api = require('../miniprogram/utils/backend-client')
  const containerCalls = []
  const httpCalls = []
  global.wx = {
    getStorageSync: key => (key === 'wanfan_api_base_url' ? 'http://127.0.0.1:9999' : ''),
    setStorageSync() {},
    cloud: {
      callContainer(opts) {
        containerCalls.push(opts)
        opts.success({ statusCode: 200, data: { ready: true } })
      }
    },
    request(opts) {
      httpCalls.push(opts)
      opts.success({ statusCode: 200, data: { ok: true } })
    }
  }
  t.after(() => { delete global.wx })

  const status = await api.agentStatus()
  assert.equal(status.ready, true)
  assert.equal(containerCalls.length, 1)
  assert.equal(containerCalls[0].path, '/api/v1/agent/status')
  assert.equal(httpCalls.length, 0)
})

test('P1-3: planner-controls drops stale AI plan if menuDate changed mid-request', async t => {
  const api = require('../miniprogram/utils/backend-client')
  const { plannerControls } = require('../miniprogram/utils/planner-controls')
  let resolvePlan
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'agentPlan', () => new Promise(resolve => { resolvePlan = resolve }))
  let applied = 0
  const page = {
    ...plannerControls,
    data: {
      menuDate: '2026-12-24',
      planOptions: { servings: 2, meatRatio: 50, budget: 0, tasteAvoidText: '', avoidKeywords: [] },
      fridgeItems: [{ name: '番茄', status: 'priority' }, { name: '油壶', category: '生活用品' }],
      recipeLibrary: []
    },
    requireMenuEditor: () => true,
    currentMenuRoom: () => null,
    activeMenuDishes: () => [],
    fridgePlanItems: () => [{ name: '番茄', status: 'priority' }],
    applyMenuPlan: async () => { applied++; return true }
  }
  const run = page.planForMenu({ fridgeMenu: true })
  // User switches to next day while AI request is in flight!
  page.data.menuDate = '2026-12-25'
  resolvePlan({ engine: 'openai_agent', headline: 'old', dishes: [{ title: '番茄炒蛋' }] })
  await run
  assert.equal(applied, 0)
})

test('Phase 1: lazy subpackage facades expose complete data and control contracts', () => {
  const mp = require('../miniprogram/utils/menu-poster')
  const fc = require('../miniprogram/utils/fullstack-controls')
  assert.equal(typeof mp.menuShareControls.openMenuShare, 'function')
  assert.equal(typeof mp.menuShareControls.leaveSharePage, 'function')
  assert.equal(typeof fc.fullstackControls.probeBackendHealth, 'function')
  assert.equal(typeof fc.fullstackControls.releaseFullstack, 'function')
  assert.equal(typeof fc.fullstackControls.loadFullstackTimeline, 'function')
})

test('P1-11: applyAgentDeltaQueue enforces 80-item fridge cap, preserves order on save failure, and deduplicates actionId', () => {
  const { applyAgentDeltaQueue } = require('../miniprogram/utils/agent-delta')
  // 1. Strict 80-item cap rejects item #81 without dropping the queue entry
  const fullFridge = Array.from({ length: 80 }, (_, i) => ({ name: `食材${i}`, amount: 1, unit: '份', storedDate: '2026-12-24' }))
  const capRes = applyAgentDeltaQueue(
    [{ storageKey: 'k1', actionId: 'act_cap', type: 'update_fridge', added: [{ name: '第81项', amount: 1, unit: '份' }], removed: [] }],
    { storageKey: 'k1', todayKey: '2026-12-24', local: { fridgeItems: fullFridge }, saveLocal: () => true }
  )
  assert.equal(capRes.remaining.length, 1)
  assert.match(capRes.errorMessage, /80/)

  // 2. If earlier replace_planned_dishes fails saveLocal, subsequent same-target entry stays blocked (no out-of-order overwrite)
  let saveCalls = 0
  const orderRes = applyAgentDeltaQueue(
    [
      { storageKey: 'k1', actionId: 'act_1', type: 'replace_planned_dishes', date: '2026-12-24', dishes: [{ title: '旧菜' }] },
      { storageKey: 'k1', actionId: 'act_2', type: 'replace_planned_dishes', date: '2026-12-24', dishes: [{ title: '新菜' }] }
    ],
    {
      storageKey: 'k1',
      menuDate: '2026-12-24',
      local: { dayMenus: { '2026-12-24': [] } },
      saveLocal: () => { saveCalls++; return false }
    }
  )
  assert.equal(saveCalls, 1)
  assert.equal(orderRes.remaining.length, 2)

  // 3. Duplicate actionId is ignored idempotently
  let dupSaves = 0
  const dupRes = applyAgentDeltaQueue(
    [{ storageKey: 'k1', actionId: 'act_done', type: 'add_dishes', date: '2026-12-24', dishes: [{ title: '重复菜' }] }],
    { storageKey: 'k1', menuDate: '2026-12-24', local: { appliedAgentActions: ['act_done'], dayMenus: {} }, saveLocal: () => { dupSaves++; return true } }
  )
  assert.equal(dupSaves, 0)
  assert.equal(dupRes.remaining.length, 0)
})

test('P1-10 & P2-4: planner-controls blocks logout cross-session write, double-tap, and slices oversized lists', async t => {
  const api = require('../miniprogram/utils/backend-client')
  const { plannerControls } = require('../miniprogram/utils/planner-controls')
  let resolvePlan
  let sentPayload = null
  let planCalls = 0
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'agentPlan', payload => {
    planCalls++
    sentPayload = payload
    return new Promise(resolve => { resolvePlan = resolve })
  })
  let applied = 0
  const page = {
    ...plannerControls,
    storageKey: 'dinner-menu-v1',
    data: {
      signedIn: true,
      menuDate: '2026-12-24',
      planOptions: { servings: 2, meatRatio: 50, budget: 0, tasteAvoidText: '', avoidKeywords: [] },
      fridgeItems: [{ name: '番茄', status: 'priority' }],
      recipeLibrary: Array.from({ length: 150 }, (_, i) => ({ title: `菜谱${i}` }))
    },
    requireMenuEditor: () => true,
    currentMenuRoom: () => null,
    activeMenuDishes: () => [],
    fridgePlanItems: () => [{ name: '番茄', status: 'priority' }],
    applyMenuPlan: async () => { applied++; return true }
  }
  const run1 = page.planForMenu({ fridgeMenu: true })
  const run2 = page.planForMenu({ fridgeMenu: true }) // Double-tap while pending must be ignored
  await run2
  assert.equal(planCalls, 1)
  assert.equal(sentPayload.favorite_recipes.length, 120)

  // User signs out while request is in flight -> must NOT write into guest storage!
  page.storageKey = 'dinner-guest-v1'
  page.data.signedIn = false
  resolvePlan({ engine: 'openai_agent', headline: '为你挑好今晚的菜', dishes: [{ title: '番茄炒蛋' }] })
  await run1
  assert.equal(applied, 0)
})

test('P2-8: capture-mode rejects tentative conflicting openai_vision dish rows when local dish is confirmed', () => {
  const { captureModeControls } = require('../miniprogram/utils/capture-mode')
  const page = {
    ...captureModeControls,
    data: { draft: { ingredients: [] } },
    suggestedIngredients: subject => (subject?.items || []).map(name => ({ name, amount: null, unit: '', source: '本地识别' }))
  }
  const local = { name: '番茄炒蛋', kind: '食物', source: 'dish', tentative: false, items: ['番茄', '鸡蛋'] }
  const cloud = {
    engine: 'openai_vision',
    subject: { name: '清蒸鲈鱼', kind: '食物', source: 'openai_vision', tentative: true, items: ['鲈鱼'] },
    ingredients: [{ name: '鲈鱼', amount: 1, unit: '条' }]
  }
  const out = page.dishSuggestions(local, cloud)
  assert.equal(out.subject.name, '番茄炒蛋')
  assert.equal(out.dishPicks.some(r => r.name === '鲈鱼'), false)
})

test('P2-8: camera-preview zoom safety timer clears zoomPending when setZoom callback never fires', t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { cameraPreview } = require('../miniprogram/utils/camera-preview')
  global.wx = { createCameraContext: () => ({ setZoom() { /* dropped callback */ } }) }
  t.after(() => { delete global.wx })
  const page = {
    ...cameraPreview,
    active: true,
    data: { cameraMaxZoom: 3, cameraZoom: 1, cameraHint: '番茄' },
    setData(patch) { Object.assign(this.data, patch) }
  }
  page.applyCameraZoom(2)
  assert.equal(page.zoomPending, true)
  assert.equal(page.data.cameraHint, '')
  t.mock.timers.tick(1250)
  assert.equal(page.zoomPending, false)
})

test('Round-2: recipeSubject blocks vessels on openai_vision, fullstack sync getters stay sync, and delta isolates empty storageKey', () => {
  const { recipeSubject } = require('../miniprogram/utils/capture-mode')
  const { fullstackControls } = require('../miniprogram/utils/fullstack-controls')
  const { applyAgentDeltaQueue } = require('../miniprogram/utils/agent-delta')

  // Vessel/pet names must not slip in as food even from openai_vision
  assert.equal(recipeSubject({ name: '保鲜盒', kind: '食物', source: 'openai_vision' }), null)
  assert.equal(recipeSubject({ name: '猫', kind: '食物', source: 'openai_vision' }), null)
  assert.equal(recipeSubject({ name: '干锅花菜', kind: '食物', source: 'openai_vision' })?.name, '干锅花菜')

  // Pure sync getters stay synchronous even before lazy subpackage load
  const fakePage = {
    data: { backendCity: { code: 'hangzhou' }, area: '浙江省杭州市', menuDate: '2026-12-24' },
    storageKey: 'dinner-menu-v1',
    currentMenuRoom: () => ({ code: 'ROOM1234' })
  }
  assert.equal(fullstackControls.backendCityValue.call(fakePage), 'hangzhou')
  assert.equal(fullstackControls.backendMenuScope.call(fakePage), '["2026-12-24","ROOM1234"]')

  // Entry with empty storageKey must NOT apply to a non-empty storageKey account
  let writes = 0
  const res = applyAgentDeltaQueue(
    [{ storageKey: '', actionId: 'act_orphan', type: 'add_dishes', date: '2026-12-24', dishes: [{ title: '串户菜' }] }],
    { storageKey: 'dinner-menu-v1', menuDate: '2026-12-24', local: { dayMenus: {} }, saveLocal: () => { writes++; return true } }
  )
  assert.equal(writes, 0)
  assert.equal(res.remaining.length, 1)
})

test('Round-2: agent page cross-date routing, confirm serialization, deleteAccount epoch guard, and 80-item precheck', async t => {
  const api = require('../miniprogram/utils/backend-client')
  const { AGENT_CTX_KEY, AGENT_DELTA_KEY, AGENT_EPOCH_KEY, applyAgentDeltaQueue } = require('../miniprogram/agent/helper')

  const storage = new Map()
  const toasts = []
  let capturedPageDef = null
  const origPage = global.Page
  const origWx = global.wx
  const origApply = api.agentApplyAction

  global.Page = def => { capturedPageDef = def }
  global.wx = {
    getStorageSync: k => storage.get(k),
    setStorageSync: (k, v) => { storage.set(k, v) },
    removeStorageSync: k => { storage.delete(k) },
    showToast: opts => { toasts.push(opts) }
  }
  t.after(() => {
    global.Page = origPage
    global.wx = origWx
    api.agentApplyAction = origApply
    delete require.cache[require.resolve('../miniprogram/agent/index.js')]
  })

  delete require.cache[require.resolve('../miniprogram/agent/index.js')]
  require('../miniprogram/agent/index.js')
  assert.ok(capturedPageDef)

  function mountPage(ctx) {
    const inst = {
      ...capturedPageDef,
      data: JSON.parse(JSON.stringify(capturedPageDef.data)),
      setData(patch) {
        for (const [k, v] of Object.entries(patch)) {
          const m = k.match(/^messages\[(\d+)\]\.actions\[(\d+)\]\.(\w+)$/)
          if (m) {
            this.data.messages[Number(m[1])].actions[Number(m[2])][m[3]] = v
          } else if (k.startsWith('messages[')) {
            const idx = Number(k.match(/^messages\[(\d+)\]/)[1])
            this.data.messages[idx] = v
          } else {
            this.data[k] = v
          }
        }
      },
      loadStatus() {}
    }
    storage.set(AGENT_CTX_KEY, ctx)
    inst.onLoad()
    return inst
  }

  // 1. Non-accountMenu shared room: cross-date card routes to client_local (room_code undefined), today card routes to room
  const fmtDay = offsetDays => {
    const d = new Date()
    d.setDate(d.getDate() + offsetDays)
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  }
  const liveToday = fmtDay(0)
  const liveTomorrow = fmtDay(1)
  const calls = []
  api.agentApplyAction = async payload => {
    calls.push(payload)
    return payload.room_code
      ? { ok: true, applied_to: 'collab_room', dishes: payload.payload.dishes, summary: '已加入共享菜单' }
      : { ok: true, applied_to: 'client_local', date: payload.payload.date, dishes: payload.payload.dishes, summary: '已写入本地' }
  }
  storage.set(AGENT_EPOCH_KEY, 1)
  const p1 = mountPage({
    storageKey: 'dinner-menu-v1',
    sessionEpoch: 1,
    roomCode: 'LEGACY1',
    menuRoomCode: 'LEGACY1',
    menuRoomAccountMenu: false,
    todayKey: liveToday,
    menuDate: liveToday
  })
  const msgId1 = p1.appendMessage({
    role: 'assistant',
    content: '跨天菜单',
    actions: [
      { id: 'act_tomorrow', type: 'add_dishes', payload: { date: liveTomorrow, dishes: [{ title: '明天菜' }] }, applied: false, applying: false },
      { id: 'act_today', type: 'add_dishes', payload: { date: liveToday, dishes: [{ title: '今天菜' }] }, applied: false, applying: false }
    ]
  })
  await p1.confirmAction({ currentTarget: { dataset: { msgId: msgId1, cardIdx: 0 } } })
  assert.equal(calls[0].room_code, undefined)
  assert.equal(storage.get(AGENT_DELTA_KEY).length, 1)
  await p1.confirmAction({ currentTarget: { dataset: { msgId: msgId1, cardIdx: 1 } } })
  assert.equal(calls[1].room_code, 'LEGACY1')

  // 2. Concurrent confirmation of card B while card A is in flight must serialize (reject/defer second tap)
  let resolveA
  let concurrentCalls = 0
  api.agentApplyAction = () => new Promise(resolve => {
    concurrentCalls++
    resolveA = resolve
  })
  storage.delete(AGENT_DELTA_KEY)
  const p2 = mountPage({ storageKey: 'dinner-menu-v1', sessionEpoch: 1, todayKey: '2026-12-24', menuDate: '2026-12-24' })
  const msgId2 = p2.appendMessage({
    role: 'assistant',
    content: '两张卡',
    actions: [
      { id: 'act_a', type: 'add_dishes', payload: { date: '2026-12-24', dishes: [{ title: 'A菜' }] }, applied: false, applying: false },
      { id: 'act_b', type: 'add_dishes', payload: { date: '2026-12-24', dishes: [{ title: 'B菜' }] }, applied: false, applying: false }
    ]
  })
  const reqA = p2.confirmAction({ currentTarget: { dataset: { msgId: msgId2, cardIdx: 0 } } })
  await p2.confirmAction({ currentTarget: { dataset: { msgId: msgId2, cardIdx: 1 } } })
  assert.equal(concurrentCalls, 1)

  // 3. deleteAccount() bumps sessionEpoch while reqA is in flight -> late response must NOT enqueue delta!
  storage.set(AGENT_EPOCH_KEY, 2)
  resolveA({ ok: true, applied_to: 'client_local', date: '2026-12-24', dishes: [{ title: 'A菜' }], summary: '已写入' })
  await reqA
  assert.equal(storage.get(AGENT_DELTA_KEY), undefined)
  const cardA = p2.data.messages.find(m => m.id === msgId2).actions[0]
  assert.equal(cardA.applied, false)
  assert.match(cardA.error, /账号状态已变更/)

  // applyAgentDeltaQueue also discards entries from an older sessionEpoch
  let epochWrites = 0
  const dropped = applyAgentDeltaQueue(
    [{ storageKey: 'dinner-menu-v1', sessionEpoch: 1, actionId: 'act_old', type: 'add_dishes', date: '2026-12-24', dishes: [{ title: '幽灵菜' }] }],
    { storageKey: 'dinner-menu-v1', sessionEpoch: 2, menuDate: '2026-12-24', local: { dayMenus: {} }, saveLocal: () => { epochWrites++; return true } }
  )
  assert.equal(epochWrites, 0)
  assert.equal(dropped.remaining.length, 0)

  // 4. 80-item local fridge cap pre-check inside confirmAction prevents false applied=true
  api.agentApplyAction = async payload => ({
    ok: true,
    applied_to: 'client_local',
    added: payload.payload.added,
    removed: [],
    summary: '已准备更新'
  })
  const fullFridge = Array.from({ length: 80 }, (_, i) => ({ name: `食材${i}`, amount: 1, unit: '份' }))
  const p3 = mountPage({ storageKey: 'dinner-menu-v1', sessionEpoch: 2, fridgeScope: 'local', fridgeItems: fullFridge, todayKey: '2026-12-24', menuDate: '2026-12-24' })
  assert.equal(p3.ctx.fridgeItems.length, 80)
  const msgId3 = p3.appendMessage({
    role: 'assistant',
    content: '入库超上限',
    actions: [{ id: 'act_over_80', type: 'update_fridge', payload: { added: [{ name: '第81种食材' }] }, applied: false, applying: false }]
  })
  await p3.confirmAction({ currentTarget: { dataset: { msgId: msgId3, cardIdx: 0 } } })
  const cardOver = p3.data.messages.find(m => m.id === msgId3).actions[0]
  assert.equal(cardOver.applied, false)
  assert.match(cardOver.error, /80/)
  assert.equal(storage.get(AGENT_DELTA_KEY), undefined)
})

test('Round-2: planner fridge scope staleness, continuous pinch zoom, and invalid openai subject row blocking', async t => {
  const { plannerControls } = require('../miniprogram/utils/planner-controls')
  const { cameraPreview } = require('../miniprogram/utils/camera-preview')
  const { captureModeControls } = require('../miniprogram/utils/capture-mode')
  const api = require('../miniprogram/utils/backend-client')

  // 1. Planner drops stale response if room access / fridge scope is lost while request is in flight
  const origIsConfigured = api.isConfigured
  const origAgentPlan = api.agentPlan
  const origPhotoRequest = api.photoRequest
  let resolvePlan
  api.isConfigured = () => true
  api.agentPlan = () => 'req'
  api.photoRequest = () => new Promise(r => { resolvePlan = r })
  t.after(() => {
    api.isConfigured = origIsConfigured
    api.agentPlan = origAgentPlan
    api.photoRequest = origPhotoRequest
    delete global.wx
  })
  let applied = 0
  const plannerPage = {
    ...plannerControls,
    storageKey: 'dinner-menu-v1',
    data: {
      signedIn: true,
      menuDate: '2026-12-24',
      room: { code: 'ROOM1', canEdit: true },
      fridgeStatus: 'ready',
      planOptions: { servings: 2, meatRatio: 50, budget: 0, tasteAvoidText: '', avoidKeywords: [] },
      fridgeItems: [{ name: '番茄' }],
      recipeLibrary: []
    },
    requireMenuEditor: () => true,
    currentMenuRoom: () => null, // legacy non-today menu view
    activeMenuDishes: () => [],
    usesCloudFridge: () => true,
    applyMenuPlan: async () => { applied++; return true }
  }
  const run = plannerPage.planForMenu({ fridgeMenu: true })
  // Simulate losing room access mid-flight (ROOM_FORBIDDEN clears data.room)
  plannerPage.data.room = null
  resolvePlan({ engine: 'openai_agent', headline: '旧房间冰箱', dishes: [{ title: '番茄炒蛋' }] })
  await run
  assert.equal(applied, 0)

  // 2. Continuous pinch zoom preserves _pinch across zoom settle tracker restart
  let stopCalls = 0
  let readyCalls = 0
  global.wx = {
    createCameraContext: () => ({
      setZoom({ zoom, success }) { success({ zoom }) }
    })
  }
  const camPage = {
    ...cameraPreview,
    active: true,
    frameWatch: { tracker: { stop() { stopCalls++ } }, listener: { stop() {} } },
    data: { editor: true, editorTarget: 'fridge', editorMode: 'camera', cameraMaxZoom: 4, cameraZoom: 1, cameraHint: '' },
    setData(patch) { Object.assign(this.data, patch) },
    onCameraReady() { readyCalls++ }
  }
  camPage.onCameraTouchStart({ touches: [{ clientX: 0, clientY: 0 }, { clientX: 100, clientY: 0 }] })
  assert.ok(camPage._pinch)
  camPage.onCameraTouchMove({ touches: [{ clientX: 0, clientY: 0 }, { clientX: 200, clientY: 0 }] })
  assert.equal(camPage.data.cameraZoom, 2)
  assert.equal(stopCalls, 1)
  assert.equal(readyCalls, 1)
  assert.ok(camPage._pinch, '_pinch must stay active across tracker reset during continuous pinch')
  camPage.onCameraTouchEnd()
  assert.equal(camPage._pinch, null)

  // 3. Invalid openai_vision subject filtered to null by recipeSubject must NOT leak cloud ingredients
  const capPage = {
    ...captureModeControls,
    data: { draft: { ingredients: [] } },
    suggestedIngredients: subject => (subject?.items || []).map(name => ({ name, amount: null, unit: '', source: '本地识别' }))
  }
  const localDish = { name: '番茄炒蛋', kind: '食物', source: 'dish', tentative: false, items: ['番茄', '鸡蛋'] }
  const invalidCloud = {
    engine: 'openai_vision',
    subject: { name: '保鲜盒', kind: '食物', source: 'openai_vision', tentative: true, items: ['塑料'] },
    ingredients: [{ name: '塑料', amount: 1, unit: '个' }]
  }
  const sug = capPage.dishSuggestions(localDish, invalidCloud)
  assert.equal(sug.subject.name, '番茄炒蛋')
  assert.equal(sug.dishPicks.some(r => r.name === '塑料'), false)
})

test('Round-3: storage-failure epoch bump, cross-page out-of-order confirm drop, review-inclusive 80-item precheck, and post-midnight non-accountMenu guard', async t => {
  const api = require('../miniprogram/utils/backend-client')
  const delta = require('../miniprogram/utils/agent-delta')
  const { AGENT_CTX_KEY, AGENT_DELTA_KEY, AGENT_EPOCH_KEY } = require('../miniprogram/agent/helper')

  const storage = new Map()
  let failEpochWrite = false
  let capturedPageDef = null
  const origPage = global.Page
  const origWx = global.wx
  const origApply = api.agentApplyAction

  global.Page = def => { capturedPageDef = def }
  global.wx = {
    getStorageSync: k => storage.get(k),
    setStorageSync: (k, v) => {
      if (failEpochWrite && k === AGENT_EPOCH_KEY) throw new Error('storage full')
      storage.set(k, v)
    },
    removeStorageSync: k => { storage.delete(k) },
    showToast: () => {}
  }
  t.after(() => {
    global.Page = origPage
    global.wx = origWx
    api.agentApplyAction = origApply
    delete require.cache[require.resolve('../miniprogram/agent/index.js')]
  })

  delete require.cache[require.resolve('../miniprogram/agent/index.js')]
  require('../miniprogram/agent/index.js')

  function mountPage(ctx) {
    const inst = {
      ...capturedPageDef,
      data: JSON.parse(JSON.stringify(capturedPageDef.data)),
      setData(patch) {
        for (const [k, v] of Object.entries(patch)) {
          const m = k.match(/^messages\[(\d+)\]\.actions\[(\d+)\]\.(\w+)$/)
          if (m) {
            this.data.messages[Number(m[1])].actions[Number(m[2])][m[3]] = v
          } else if (k.startsWith('messages[')) {
            const idx = Number(k.match(/^messages\[(\d+)\]/)[1])
            this.data.messages[idx] = v
          } else {
            this.data[k] = v
          }
        }
      },
      loadStatus() {}
    }
    storage.set(AGENT_CTX_KEY, ctx)
    inst.onLoad()
    return inst
  }

  // 1. Even if wx.setStorageSync(AGENT_EPOCH_KEY) throws during deleteAccount, in-memory bumpSessionEpoch still blocks late confirm
  const baseEpoch = delta.getSessionEpoch()
  let resolveLate
  api.agentApplyAction = () => new Promise(r => { resolveLate = r })
  const pEpoch = mountPage({ storageKey: 'dinner-menu-v1', sessionEpoch: baseEpoch, todayKey: '2026-12-24', menuDate: '2026-12-24' })
  const mEpoch = pEpoch.appendMessage({
    role: 'assistant',
    content: '删号前确认',
    actions: [{ id: 'act_del_fail', type: 'add_dishes', payload: { date: '2026-12-24', dishes: [{ title: '旧菜' }] }, applied: false, applying: false }]
  })
  const reqEpoch = pEpoch.confirmAction({ currentTarget: { dataset: { msgId: mEpoch, cardIdx: 0 } } })
  failEpochWrite = true
  const bumped = delta.bumpSessionEpoch()
  failEpochWrite = false
  assert.equal(bumped.persisted, false)
  assert.equal(bumped.epoch, baseEpoch + 1)
  resolveLate({ ok: true, applied_to: 'client_local', date: '2026-12-24', dishes: [{ title: '旧菜' }], summary: '已写入' })
  await reqEpoch
  assert.equal(storage.get(AGENT_DELTA_KEY), undefined)

  // 2. Cross-page out-of-order confirm: confirm A -> leave page -> re-open -> confirm B -> B finishes, late A must be dropped
  const curEpoch = delta.getSessionEpoch()
  let resolveA, resolveB
  let callNum = 0
  api.agentApplyAction = () => new Promise(r => {
    callNum++
    if (callNum === 1) resolveA = r
    else resolveB = r
  })
  const pageA = mountPage({ storageKey: 'dinner-menu-v1', sessionEpoch: curEpoch, todayKey: '2026-12-24', menuDate: '2026-12-24' })
  const mA = pageA.appendMessage({
    role: 'assistant',
    content: '方案A',
    actions: [{ id: 'act_cross_a', type: 'replace_planned_dishes', payload: { date: '2026-12-24', dishes: [{ title: '菜A' }] }, applied: false, applying: false }]
  })
  const pReqA = pageA.confirmAction({ currentTarget: { dataset: { msgId: mA, cardIdx: 0 } } })
  pageA.onUnload()

  const pageB = mountPage({ storageKey: 'dinner-menu-v1', sessionEpoch: curEpoch, todayKey: '2026-12-24', menuDate: '2026-12-24' })
  const mB = pageB.appendMessage({
    role: 'assistant',
    content: '方案B',
    actions: [{ id: 'act_cross_b', type: 'replace_planned_dishes', payload: { date: '2026-12-24', dishes: [{ title: '菜B' }] }, applied: false, applying: false }]
  })
  const pReqB = pageB.confirmAction({ currentTarget: { dataset: { msgId: mB, cardIdx: 0 } } })
  resolveB({ ok: true, applied_to: 'client_local', date: '2026-12-24', dishes: [{ title: '菜B' }], summary: '已写入B' })
  await pReqB
  resolveA({ ok: true, applied_to: 'client_local', date: '2026-12-24', dishes: [{ title: '菜A' }], summary: '已写入A' })
  await pReqA
  const queued = storage.get(AGENT_DELTA_KEY) || []
  assert.deepEqual(queued.map(x => x.actionId), ['act_cross_b'])

  // 3. Review/household-inclusive 80-item precheck blocks 81st item even when edible fridgeItems only has 79 items
  storage.delete(AGENT_DELTA_KEY)
  api.agentApplyAction = async payload => ({
    ok: true,
    applied_to: 'client_local',
    added: payload.payload.added,
    removed: [],
    summary: '已更新'
  })
  const edible79 = Array.from({ length: 79 }, (_, i) => ({ name: `菜${i}`, amount: 1, unit: '份' }))
  const all80Names = [...edible79.map(x => x.name), '待复核旧菜']
  const pageCap = mountPage({
    storageKey: 'dinner-menu-v1',
    sessionEpoch: curEpoch,
    fridgeScope: 'local',
    fridgeItems: edible79,
    localFridgeNames: all80Names,
    todayKey: '2026-12-24',
    menuDate: '2026-12-24'
  })
  const mCap = pageCap.appendMessage({
    role: 'assistant',
    content: '新增第81项',
    actions: [{ id: 'act_81_review', type: 'update_fridge', payload: { added: [{ name: '第81项' }] }, applied: false, applying: false }]
  })
  await pageCap.confirmAction({ currentTarget: { dataset: { msgId: mCap, cardIdx: 0 } } })
  const card81 = pageCap.data.messages.find(m => m.id === mCap).actions[0]
  assert.equal(card81.applied, false)
  assert.match(card81.error, /80/)
  assert.equal(storage.get(AGENT_DELTA_KEY), undefined)

  // 4. Cross-midnight non-accountMenu shared room guard: opened yesterday, confirmed today -> must route to client_local (room_code undefined)
  const yd = new Date()
  yd.setDate(yd.getDate() - 1)
  const liveYesterday = `${yd.getFullYear()}-${String(yd.getMonth() + 1).padStart(2, '0')}-${String(yd.getDate()).padStart(2, '0')}`
  const sentCodes = []
  api.agentApplyAction = async payload => {
    sentCodes.push(payload.room_code)
    return { ok: true, applied_to: 'client_local', date: payload.payload.date, dishes: payload.payload.dishes, summary: '已写入本地' }
  }
  const pageMidnight = mountPage({
    storageKey: 'dinner-menu-v1',
    sessionEpoch: curEpoch,
    roomCode: 'OLDROOM1',
    menuRoomCode: 'OLDROOM1',
    menuRoomAccountMenu: false,
    todayKey: liveYesterday,
    menuDate: liveYesterday
  })
  const mMid = pageMidnight.appendMessage({
    role: 'assistant',
    content: '昨日卡',
    actions: [{ id: 'act_midnight', type: 'replace_planned_dishes', payload: { date: liveYesterday, dishes: [{ title: '昨日菜' }] }, applied: false, applying: false }]
  })
  await pageMidnight.confirmAction({ currentTarget: { dataset: { msgId: mMid, cardIdx: 0 } } })
  assert.equal(sentCodes[0], undefined)
})

test('P0-1: parseTasteAvoidText handles conjunctions, family subjects, action verbs, hypernyms, and saveLocal failure guard', () => {
  const {
    AVOID_CATEGORY_PATTERNS,
    parseTasteAvoidText,
    onboardingControls,
    onboardingData
  } = require('../miniprogram/utils/onboarding')
  const { generatePlan } = require('../miniprogram/utils/meal-planner')
  const { plannerData, plannerControls } = require('../miniprogram/utils/planner-controls')

  // 1. Conjunction splitting (且/并且/而且/同时) + excludeSeafood
  const c1 = parseTasteAvoidText('我对鸡蛋过敏且不吃海鲜')
  assert.deepEqual(c1.avoidKeywords, ['鸡蛋', '海鲜'])
  assert.equal(c1.excludeSeafood, true)

  const c2 = parseTasteAvoidText('我不吃葱蒜而且对坚果过敏，同时老公不要放香菜，并且牛奶不过敏')
  assert.deepEqual(c2.avoidKeywords, ['葱', '蒜', '坚果', '香菜'])
  assert.ok(!c2.avoidKeywords.includes('牛奶'))

  // 2. Subject & verb stripping with or without "对"
  const cases = [
    ['我鸡蛋过敏', ['鸡蛋']],
    ['我女儿对鸡蛋过敏', ['鸡蛋']],
    ['我家小朋友吃花生会过敏', ['花生']],
    ['不要放鸡蛋', ['鸡蛋']],
    ['我儿子一吃坚果就严重过敏', ['坚果']],
    ['小孩碰到牛奶就过敏', ['牛奶']],
    ['宝宝吃到大豆会过敏', ['大豆']],
    ['家里老人忌口内脏', ['内脏']],
    ['孕妇不要吃海鲜', ['海鲜']],
    ['爸妈不吃牛羊，妈妈不放胡萝卜，爸爸免放香菇', ['牛肉', '羊肉', '胡萝卜', '香菇']]
  ]
  for (const [raw, expected] of cases) {
    assert.deepEqual(parseTasteAvoidText(raw).avoidKeywords, expected, raw)
  }

  // 3. AVOID_CATEGORY_PATTERNS hypernyms (坚果 / 鸡蛋 / 牛奶 / 乳制品 / 大豆)
  for (const nut of ['花生', '花生酱', '腰果', '核桃', '杏仁', '巴旦木', '开心果', '榛子', '松子', '夏威夷果', '碧根果', '坚果']) {
    assert.ok(AVOID_CATEGORY_PATTERNS.坚果.test(nut), nut)
  }
  for (const eggTerm of ['鸡蛋', '蛋液', '蛋黄', '蛋白', '炒蛋', '煎蛋', '蒸蛋', '卤蛋', '荷包蛋', '蛋花', '蛋汤', '蛋羹']) {
    assert.ok(AVOID_CATEGORY_PATTERNS.鸡蛋.test(eggTerm), eggTerm)
  }
  assert.equal(AVOID_CATEGORY_PATTERNS.鸡蛋.test('皮蛋'), false)
  assert.equal(AVOID_CATEGORY_PATTERNS.鸡蛋.test('咸鸭蛋'), false)
  assert.ok(AVOID_CATEGORY_PATTERNS.牛奶.test('奶酪'))
  assert.ok(AVOID_CATEGORY_PATTERNS.乳制品.test('黄油'))
  assert.equal(AVOID_CATEGORY_PATTERNS.牛奶.test('椰奶'), false)
  assert.ok(AVOID_CATEGORY_PATTERNS.大豆.test('老豆腐'))
  assert.ok(AVOID_CATEGORY_PATTERNS.大豆.test('毛豆'))
  assert.equal(AVOID_CATEGORY_PATTERNS.大豆.test('土豆'), false)

  const nutFreePlan = generatePlan({ tasteAvoidText: '我对坚果过敏', mode: 'weekly', recipeSource: 'all', seed: 1 })
  for (const day of nutFreePlan) {
    for (const dish of day.dishes) {
      const hay = `${dish.title} ${dish.ingredients.map(i => i.name).join(' ')}`
      assert.equal(AVOID_CATEGORY_PATTERNS.坚果.test(hay), false, hay)
    }
  }

  // 4. finishOnboardingSurvey & skipOnboardingSurvey check saveLocal return value and avoid duplicate writes
  const toasts = []
  const origWx = global.wx
  global.wx = {
    pageScrollTo() {},
    showToast: opts => { toasts.push(opts) }
  }
  try {
    let saveCalls = 0
    let saveOk = false
    const surveyPage = {
      ...plannerControls,
      ...onboardingControls,
      local: {},
      data: {
        ...JSON.parse(JSON.stringify(plannerData)),
        ...JSON.parse(JSON.stringify(onboardingData)),
        tab: 'survey',
        surveyConfirmOpen: true,
        surveyPeople: '2人',
        surveyDiet: '偏素',
        surveyBudget: '20–40元',
        surveyTasteText: '我女儿对鸡蛋过敏'
      },
      setData(patch) { Object.assign(this.data, patch) },
      saveLocal(changes) {
        saveCalls++
        if (!saveOk) return false
        this.local = { ...this.local, ...changes }
        return true
      }
    }

    assert.equal(surveyPage.finishOnboardingSurvey(), false)
    assert.equal(saveCalls, 1)
    assert.equal(surveyPage.data.tab, 'survey')
    assert.equal(surveyPage.data.surveyConfirmOpen, true)
    assert.equal(toasts.length, 0)

    assert.equal(surveyPage.skipOnboardingSurvey(), false)
    assert.equal(surveyPage.data.tab, 'survey')

    saveCalls = 0
    saveOk = true
    assert.equal(surveyPage.finishOnboardingSurvey(), true)
    assert.equal(saveCalls, 1, 'must save once without duplicate write in refreshPlan')
    assert.equal(surveyPage.data.tab, 'menu')
    assert.equal(surveyPage.data.surveyConfirmOpen, false)
    assert.deepEqual(surveyPage.data.planOptions.avoidKeywords, ['鸡蛋'])
    assert.equal(toasts.length, 1)
    assert.equal(toasts[0].title, '已记住你的饮食偏好')
  } finally {
    global.wx = origWx
  }
})

test('P2-4: settings taste input updates draft lightly on bindinput and preserves valid manual/pinned weekly dishes on commit', () => {
  const fs = require('node:fs')
  const path = require('node:path')
  const { plannerData, plannerControls } = require('../miniprogram/utils/planner-controls')

  const wxml = fs.readFileSync(path.join(__dirname, '../miniprogram/pages/index/settings.wxml'), 'utf8')
  assert.match(wxml, /bindinput="editPlanTasteText"/)
  assert.match(wxml, /bindblur="commitPlanTasteText"/)
  assert.match(wxml, /bindconfirm="commitPlanTasteText"/)
  assert.match(wxml, /planTasteDraft !== null \? planTasteDraft : planOptions\.tasteAvoidText/)

  let saveCount = 0
  const setDataPatches = []
  const page = {
    ...plannerControls,
    local: {},
    data: {
      ...JSON.parse(JSON.stringify(plannerData)),
      tab: 'settings'
    },
    setData(patch) {
      setDataPatches.push(Object.keys(patch))
      Object.assign(this.data, patch)
    },
    saveLocal(changes) {
      saveCount++
      this.local = { ...this.local, ...changes }
      return true
    }
  }

  // Enter weekly mode and add two manual dishes (one clean, one containing 香菜)
  page.refreshPlan({ mode: 'weekly' }, true)
  assert.equal(page.data.planDays.length, 5)
  page.addCustomPlanDish({ id: 'manual-keep', title: '手加清炒时蔬', ingredients: [{ name: '上海青', amount: 300, unit: '克' }] })
  page.addCustomPlanDish({ id: 'manual-drop', title: '手加香菜牛肉', ingredients: [{ name: '牛肉', amount: 200, unit: '克' }, { name: '香菜', amount: 30, unit: '克' }] })
  assert.ok(page.data.planDays[0].dishes.some(d => d.id === 'manual-keep'))
  assert.ok(page.data.planDays[0].dishes.some(d => d.id === 'manual-drop'))

  const baselineSaves = saveCount
  setDataPatches.length = 0

  // Simulate per-character typing: must not call saveLocal or recompute planDays
  for (const partial of ['不', '不吃', '不吃香', '不吃香菜']) {
    page.editPlanTasteText({ detail: { value: partial } })
  }
  assert.equal(saveCount, baselineSaves)
  assert.equal(page.data.planTasteDraft, '不吃香菜')
  assert.equal(page.data.planTasteLabel, '不吃香菜')
  for (const keys of setDataPatches) {
    assert.equal(keys.includes('planDays'), false)
  }
  // Manual dishes remain untouched while typing
  assert.ok(page.data.planDays[0].dishes.some(d => d.id === 'manual-keep'))
  assert.ok(page.data.planDays[0].dishes.some(d => d.id === 'manual-drop'))

  // Commit on blur: saves once, keeps valid manual dish, drops conflicting manual dish
  page.commitPlanTasteText()
  assert.equal(saveCount, baselineSaves + 1)
  assert.equal(page.data.planTasteDraft, null)
  assert.equal(page.data.planOptions.tasteAvoidText, '不吃香菜')
  assert.ok(page.data.planDays[0].dishes.some(d => d.id === 'manual-keep'), 'non-conflicting manual dish must be retained')
  assert.equal(page.data.planDays[0].dishes.some(d => d.id === 'manual-drop'), false, 'conflicting manual dish must be filtered out')
})

test('P1-2(2): deductFridgeStock skips household supplies by kind or category alongside review items', () => {
  const { shoppingList, deductFridgeStock } = require('../miniprogram/utils/shopping')
  const list = shoppingList([
    {
      title: '番茄炒蛋',
      ingredients: [
        { name: '番茄', amount: 300, unit: '克' },
        { name: '鸡蛋', amount: 3, unit: '个' }
      ]
    }
  ])
  const deducted = deductFridgeStock(list, [
    { name: '番茄', amount: 300, unit: '克', kind: '生活用品' },
    { name: '鸡蛋', amount: 3, unit: '个', category: '生活用品' },
    { name: '番茄', amount: 100, unit: '克', status: 'review' },
    { name: '番茄', amount: 120, unit: '克', status: 'fresh' }
  ])
  const tomato = deducted.find(i => i.name === '番茄')
  const egg = deducted.find(i => i.name === '鸡蛋')
  assert.equal(tomato.amount, 180)
  assert.equal(tomato.deducted, '120克')
  assert.equal(tomato.stockCovered, false)
  assert.equal(egg.amount, 3)
  assert.equal(egg.deducted, '')
  assert.equal(egg.inFridge, false)
})

test('P2-1 & P1-7 & P2-9: fullstack-adapter lives in agent subpackage, maps built-in local recipes safely, and retries after sync subpackage load failure', async () => {
  const fs = require('node:fs')
  const path = require('node:path')
  const vm = require('node:vm')

  // 1. P2-1: utils/fullstack-adapter.js removed from main package; agent/fullstack-adapter.js exists
  const oldPath = path.join(__dirname, '../miniprogram/utils/fullstack-adapter.js')
  const newPath = path.join(__dirname, '../miniprogram/agent/fullstack-adapter.js')
  assert.equal(fs.existsSync(oldPath), false)
  assert.equal(fs.existsSync(newPath), true)

  // 2. P1-7: buildGroceryPayload maps local weekly dishes accurately without fuzzy-matching custom dishes
  const { buildGroceryPayload, resolveBackendRecipeId } = require(newPath)
  const { generatePlan } = require('../miniprogram/utils/meal-planner')
  const { plannerData, plannerControls } = require('../miniprogram/utils/planner-controls')

  assert.equal(resolveBackendRecipeId({ recipeId: 'braised-pork', title: '本帮红烧肉' }), 'oss_hongshaorou')
  assert.equal(resolveBackendRecipeId({ recipeId: 'tomato-eggs', title: '番茄炒蛋' }), 'oss_fanqiechaodan')
  assert.equal(resolveBackendRecipeId({ recipeId: 'cola-wings', title: '柠香可乐鸡翅' }), 'priv_kelejichi')
  assert.equal(resolveBackendRecipeId({ recipeId: 'oss_muxurou', title: '木须肉' }), 'oss_muxurou')
  assert.equal(resolveBackendRecipeId({ title: '蒜蓉粉丝蒸虾' }), 'oss_suanrongfensixia')
  assert.equal(resolveBackendRecipeId({ id: 'custom-1', title: '妈妈秘制乱炖', manual: true }), '')
  assert.equal(resolveBackendRecipeId({ recipeId: 'steamed-pumpkin', title: '清蒸南瓜' }), '')

  const origWx = global.wx
  global.wx = { pageScrollTo() {} }
  try {
    const weeklyPage = {
      ...plannerControls,
      local: {},
      data: { ...JSON.parse(JSON.stringify(plannerData)), planDays: generatePlan({ mode: 'weekly', seed: 7 }) },
      setData(patch) { Object.assign(this.data, patch) },
      saveLocal() { return true },
      activeMenuDishes: () => [],
      applyDishes() {},
      loadShoppingOffers() {}
    }
    weeklyPage.useWeekBasket()
    const payload = buildGroceryPayload(weeklyPage.weekDishes, { city: '杭州', servings: 2 })
    assert.ok(payload.recipe_ids.length > 0)
    assert.ok(payload.recipe_ids.every(id => /^(?:oss|priv)_/.test(id)))
    assert.equal(payload.plan_days, 5)
    assert.equal(payload.recipe_days.length, payload.recipe_ids.length)
  } finally {
    global.wx = origWx
  }

  // 3. P2-9: sync onFail callback in async subpackage require must NOT poison pendingLoad / pendingPosterLoad
  function loadFacadeWithMockRequire(relFile, mockRequire) {
    const fullPath = path.join(__dirname, '..', relFile)
    const code = fs.readFileSync(fullPath, 'utf8')
    const mod = { exports: {} }
    const wrapper = vm.runInNewContext(
      `(function (exports, require, module, __filename, __dirname) {\n${code}\n})`,
      { Promise, Error, Set, Object, Number, String, JSON, console }
    )
    wrapper(mod.exports, mockRequire, mod, fullPath, path.dirname(fullPath))
    return mod.exports
  }

  let fcAttempts = 0
  const fcFacade = loadFacadeWithMockRequire('miniprogram/utils/fullstack-controls.js', (_id, onOk, onFail) => {
    fcAttempts++
    if (fcAttempts === 1) {
      onFail(new Error('sync subpackage failure'))
      return undefined
    }
    onOk({
      fullstackControls: {
        openFullstack() { return 'opened-on-retry' }
      }
    })
    return undefined
  })
  const fcCtx = { data: {} }
  await fcFacade.fullstackControls.openFullstack.call(fcCtx)
  assert.equal(fcAttempts, 1)
  const retryRes = await fcFacade.fullstackControls.openFullstack.call(fcCtx)
  assert.equal(fcAttempts, 2, 'must retry require after sync onFail instead of caching rejected pendingLoad')
  assert.equal(retryRes, 'opened-on-retry')

  let mpAttempts = 0
  const mpFacade = loadFacadeWithMockRequire('miniprogram/utils/menu-poster.js', (_id, onOk, onFail) => {
    mpAttempts++
    if (mpAttempts === 1) {
      onFail(new Error('sync poster failure'))
      return undefined
    }
    onOk({
      menuShareControls: {
        saveMenuImage() { return 'saved-on-retry' }
      }
    })
    return undefined
  })
  const mpCtx = { data: { tab: 'recipes' } }
  await mpFacade.menuShareControls.saveMenuImage.call(mpCtx)
  assert.equal(mpAttempts, 1)
  const posterRetryRes = await mpFacade.menuShareControls.saveMenuImage.call(mpCtx)
  assert.equal(mpAttempts, 2, 'must retry poster require after sync onFail')
  assert.equal(posterRetryRes, 'saved-on-retry')
})

test('LLM speedup: agent chat uses single-hop inline JPEG when UTF-8 payload fits under 86 KiB and falls back to ephemeral chunk upload when large', async t => {
  const api = require('../miniprogram/utils/backend-client')
  const media = require('../miniprogram/utils/media-sync')
  const { AGENT_CTX_KEY } = require('../miniprogram/agent/helper')

  const storage = new Map()
  let capturedPageDef = null
  const origPage = global.Page
  const origWx = global.wx
  const origIsConfigured = api.isConfigured
  const origAgentChat = api.agentChat
  const origPreparePhoto = media.preparePhotoForSync

  let fakeBase64 = 'A'.repeat(20000)
  const sentPayloads = []
  let ephemeralUploadCalls = 0
  let compressImageCalls = 0

  global.Page = def => { capturedPageDef = def }
  global.wx = {
    getStorageSync: k => storage.get(k),
    setStorageSync: (k, v) => storage.set(k, v),
    removeStorageSync: k => storage.delete(k),
    showToast: () => {},
    compressImage: () => { compressImageCalls++ },
    createOffscreenCanvas: () => ({
      width: 0,
      height: 0,
      createImage() {
        const img = { width: 800, height: 600 }
        Object.defineProperty(img, 'src', {
          set() { setImmediate(() => img.onload && img.onload()) }
        })
        return img
      },
      getContext: () => ({ drawImage() {} }),
      toDataURL: () => `data:image/jpeg;base64,${fakeBase64}`
    })
  }
  api.isConfigured = () => true
  api.agentChat = async payload => {
    sentPayloads.push(payload)
    return { reply: '已识别', actions: [] }
  }
  media.preparePhotoForSync = async (_path, _remote, opts) => {
    ephemeralUploadCalls++
    assert.equal(opts.ephemeral, true)
    assert.equal(opts.removeBg, false)
    return 'collab-media://mt_0123456789abcdef'
  }
  t.after(() => {
    global.Page = origPage
    global.wx = origWx
    api.isConfigured = origIsConfigured
    api.agentChat = origAgentChat
    media.preparePhotoForSync = origPreparePhoto
    delete require.cache[require.resolve('../miniprogram/agent/index.js')]
  })

  delete require.cache[require.resolve('../miniprogram/agent/index.js')]
  require('../miniprogram/agent/index.js')

  const page = {
    ...capturedPageDef,
    data: JSON.parse(JSON.stringify(capturedPageDef.data)),
    setData(patch) {
      for (const [k, v] of Object.entries(patch)) {
        if (k.startsWith('messages[')) {
          const idx = Number(k.match(/^messages\[(\d+)\]/)[1])
          this.data.messages[idx] = v
        } else {
          this.data[k] = v
        }
      }
    },
    loadStatus() {}
  }
  storage.set(AGENT_CTX_KEY, { storageKey: 'k1', menuDate: '2026-12-27', fridgeItems: [{ name: '番茄' }] })
  page.onLoad()

  // 1. Small chat payload + compact JPEG -> inline data_base64 directly (0 extra upload round-trips!)
  await page.sendTextMessage('看看这张照片', 'wxfile://tmp/small.jpg')
  assert.equal(ephemeralUploadCalls, 0)
  assert.equal(compressImageCalls, 0)
  assert.equal(sentPayloads[0].data_base64, fakeBase64)
  assert.equal(sentPayloads[0].media_id, undefined)

  // 2. Oversized canvas output -> skips wx.compressImage fallback in preferInline and uses ephemeral chunk upload
  fakeBase64 = 'B'.repeat(80000)
  await page.sendTextMessage('再看一张大图', 'wxfile://tmp/big.jpg')
  assert.equal(compressImageCalls, 0)
  assert.equal(ephemeralUploadCalls, 1)
  assert.equal(sentPayloads[1].media_id, 'mt_0123456789abcdef')
  assert.equal(sentPayloads[1].data_base64, undefined)

  // 3. Large Chinese text payload (> 60 KiB UTF-8) leaves < 28 KiB inline room -> routes directly to ephemeral upload
  fakeBase64 = 'C'.repeat(20000)
  const heavyChinese = '中'.repeat(21000) // 63,000 UTF-8 bytes
  await page.sendTextMessage(heavyChinese, 'wxfile://tmp/heavy-text.jpg')
  assert.equal(ephemeralUploadCalls, 2)
  assert.equal(sentPayloads[2].media_id, 'mt_0123456789abcdef')
  assert.equal(sentPayloads[2].data_base64, undefined)

  // 4. If ephemeral upload fails AND fallback compressed image exceeds remaining UTF-8 budget,
  //    sendTextMessage must NEVER send a >100 KiB request body.
  media.preparePhotoForSync = async () => { throw new Error('network error') }
  global.wx.compressImage = opts => {
    compressImageCalls++
    opts.success({ tempFilePath: 'wxfile://tmp/compressed.jpg' })
  }
  global.wx.getFileSystemManager = () => ({
    readFileSync: () => 'D'.repeat(120000),
    unlink: () => {}
  })
  fakeBase64 = 'E'.repeat(120000)
  const beforeCount = sentPayloads.length
  await page.sendTextMessage('普通文字', 'wxfile://tmp/upload-fail-huge.jpg')
  assert.equal(sentPayloads.length, beforeCount)
  assert.match(page.data.messages[page.data.messages.length - 1].content, /过大|精简/)
})

test('UX & reliability: backend structured error/code parsing, agent offline banner & status recovery, and debounced market radar caching', async t => {
  const api = require('../miniprogram/utils/backend-client')
  const { fullstackControls, fullstackData } = require('../miniprogram/agent/fullstack-controls')
  const { AGENT_CTX_KEY } = require('../miniprogram/agent/helper')

  // 1. backend-client extracts structured detail.message/code and friendly 503/429 messages
  const origWx = global.wx
  const origPage = global.Page
  let nextResponse = { statusCode: 409, data: { detail: { code: 'FRIDGE_CONFLICT', message: '冰箱库存已被其他成员更新' } } }
  global.wx = {
    getStorageSync: () => '',
    setStorageSync() {},
    removeStorageSync() {},
    showToast() {},
    cloud: {
      callContainer(opts) {
        opts.success(nextResponse)
      }
    }
  }
  t.after(() => {
    global.wx = origWx
    global.Page = origPage
    delete require.cache[require.resolve('../miniprogram/agent/index.js')]
  })

  await assert.rejects(
    () => api.agentApplyAction({ action_id: 'a1' }),
    err => err.code === 'FRIDGE_CONFLICT' && err.status === 409 && err.message === '冰箱库存已被其他成员更新'
  )
  nextResponse = { statusCode: 503, data: '' }
  await assert.rejects(
    () => api.agentStatus(),
    err => err.status === 503 && /启动|繁忙/.test(err.message)
  )
  nextResponse = { statusCode: 429, data: '' }
  await assert.rejects(
    () => api.agentStatus(),
    err => err.status === 429 && /频繁/.test(err.message)
  )

  // 2. Agent page distinguishes roomOffline from readOnly and recovers status bar after transient failure
  let capturedDef = null
  global.Page = def => { capturedDef = def }
  delete require.cache[require.resolve('../miniprogram/agent/index.js')]
  require('../miniprogram/agent/index.js')

  let statusShouldFail = true
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'agentStatus', async () => {
    if (statusShouldFail) throw new Error('offline')
    return { ready: true, remaining_usd: 4.5, models: { main: 'gpt-5' } }
  })
  t.mock.method(api, 'agentChat', async () => ({
    reply: '今晚吃番茄炒蛋',
    actions: [],
    meta: { model: 'gpt-5', cache_hit: true, estimated_usd: 0, latency_ms: 420 }
  }))

  const storage = new Map()
  storage.set(AGENT_CTX_KEY, { storageKey: 'k1', roomCode: 'ROOM1234', canEdit: false, roomOffline: true, menuDate: '2026-12-27' })
  global.wx.getStorageSync = k => storage.get(k)
  global.wx.setStorageSync = (k, v) => storage.set(k, v)

  const page = {
    ...capturedDef,
    data: JSON.parse(JSON.stringify(capturedDef.data)),
    setData(patch) {
      for (const [k, v] of Object.entries(patch)) {
        const m = k.match(/^messages\[(\d+)\]\.(\w+)$/)
        if (m) this.data.messages[Number(m[1])][m[2]] = v
        else if (k.startsWith('messages[')) {
          const idx = Number(k.match(/^messages\[(\d+)\]/)[1])
          this.data.messages[idx] = v
        } else this.data[k] = v
      }
    }
  }
  page.onLoad()
  assert.equal(page.data.roomOffline, true)
  assert.equal(page.data.readOnly, true)
  await new Promise(r => setImmediate(r))
  assert.equal(page.data.statusReady, false)
  assert.match(page.data.statusText, /重试/)

  // When a live chat succeeds after transient status outage, status bar recovers immediately and refreshes quota
  statusShouldFail = false
  await page.sendTextMessage('推荐一道快手菜')
  await new Promise(r => setImmediate(r))
  assert.equal(page.data.statusReady, true)
  assert.match(page.data.statusText, /4\.50/)

  // 3. Fullstack market auto-load reuses cached radar on ingredient toggle, avoids zero-recipe refetch loop, and debounces rapid toggles
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let groceryCalls = 0
  let radarCalls = 0
  t.mock.method(api, 'getGrocery', async () => {
    groceryCalls++
    return { servings: 2, platform_quotes: [], pricing_disclaimer: '参考' }
  })
  t.mock.method(api, 'getPriceRadar', async () => {
    radarCalls++
    return { city: '杭州', items: [], disclaimer: '参考' }
  })
  const marketPage = {
    ...fullstackControls,
    storageKey: 'k1',
    data: {
      ...JSON.parse(JSON.stringify(fullstackData)),
      tab: 'compare',
      fridgeStatus: 'ready',
      basketScope: 'menu',
      area: '杭州',
      hidePantry: true,
      planOptions: { servings: 2 },
      shopping: [{ name: '番茄', alreadyHave: false }]
    },
    currentMenuRoom: () => null,
    activeMenuDishes: () => [{ id: 'd1', recipeId: 'tomato-eggs', title: '番茄炒蛋' }],
    setData(patch) { Object.assign(this.data, patch) }
  }
  // First automatic load fires immediately (1 grocery + 1 radar)
  await marketPage.loadBackendMarket({ automatic: true })
  assert.equal(groceryCalls, 1)
  assert.equal(radarCalls, 1)

  // Duplicate auto-load with identical basket is skipped
  await marketPage.loadBackendMarket({ automatic: true })
  assert.equal(groceryCalls, 1)
  assert.equal(radarCalls, 1)

  // Rapid ingredient toggles keep radar visible and debounce to 1 grocery call & 0 extra radar calls
  marketPage.data.shopping = [{ name: '番茄', alreadyHave: true }]
  marketPage.syncBackendMarket()
  assert.ok(marketPage.data.backendRadar, 'radar must stay visible across same-city basket toggles')
  marketPage.loadBackendMarket({ automatic: true })
  marketPage.data.shopping = [{ name: '番茄', alreadyHave: false }, { name: '鸡蛋', alreadyHave: true }]
  marketPage.syncBackendMarket()
  marketPage.loadBackendMarket({ automatic: true })
  assert.equal(groceryCalls, 1, 'rapid toggles should wait for debounce window')
  t.mock.timers.tick(260)
  await new Promise(r => setImmediate(r))
  assert.equal(marketPage.data.backendMarketLoading, false)
  assert.equal(groceryCalls, 2)
  assert.equal(radarCalls, 1, 'same-city automatic refresh must reuse cached radar')

  // Manual refresh refreshes both grocery and radar
  await marketPage.loadBackendMarket()
  assert.equal(groceryCalls, 3)
  assert.equal(radarCalls, 2)
})



test('本地同批次增删同义食材拒绝确认，历史队列只从变更前的库存解析删除', () => {
  for (const [added, removed] of [['番茄', '西红柿'], ['西红柿', '番茄'], ['马铃薯', '土豆'], ['奶酪', '芝士'], ['番茄', '番茄']]) {
    const incoming = [{ name: added, amount: 2, unit: '个' }]
    assert.throws(() => helper.normalizeLocalAction({ type: 'update_fridge' },
      { added: incoming, removed_names: [removed] }, '2026-12-27'), /同时放入和移除/)
    for (const existing of [[], [{ name: added, status: 'review' }], [{ name: removed }]]) {
      const result = helper.mergeLocalFridgeItems(existing, incoming, [removed], '2026-12-27')
      assert.deepEqual(result.map(row => [row.name, row.amount]), [[added, 2]])
      if (existing[0]?.status) assert.equal(result[0].status, 'review')
    }
  }
})

function dietPage(t, options = {}) {
  const api = require('../miniprogram/utils/backend-client')
  const original = { Page: global.Page, wx: global.wx }
  const modulePath = require.resolve('../miniprogram/agent/index')
  let def
  global.Page = value => { def = value }
  const storage = new Map()
  global.wx = {
    getStorageSync: key => storage.get(key), setStorageSync: (key, value) => storage.set(key, value),
    showToast() {}
  }
  t.after(() => { Object.assign(global, original); delete require.cache[modulePath] })
  delete require.cache[modulePath]
  require(modulePath)
  const page = {
    ...def, data: structuredClone(def.data), _cardPayloads: new Map(),
    setData(patch) {
      for (const [path, value] of Object.entries(patch)) {
        const keys = path.replace(/\[(\d+)\]/g, '.$1').split('.')
        const key = keys.pop()
        keys.reduce((parent, part) => parent[part], this.data)[key] = value
      }
    }
  }
  page.applyContext({ storageKey: 'k', sessionEpoch: helper.getSessionEpoch(), menuDate: '2026-12-27',
    fridgeScope: 'local', planOptions: options })
  const add = actions => page.appendMessage({ role: 'assistant', content: '方案', actions })
  const confirm = (msgId, cardIdx = 0) => page.confirmAction({ currentTarget: { dataset: { msgId, cardIdx } } })
  const actions = id => page.data.messages.find(m => m.id === id).actions
  return { api, page, add, confirm, actions, storage }
}

test('三类 AI 菜单和菜谱卡逐次核对过敏原与全素约束，阻止写入队列', async t => {
  const { page, add, confirm, actions, storage } = dietPage(t, { meatRatio: 50, tasteAvoidText: '纯素，忌口（花生、虾蟹、黄豆）' })
  assert.equal(page.ctx.planOptions.allVeg, true)
  assert.deepEqual(page.ctx.planOptions.avoidKeywords, ['花生', '虾', '蟹', '黄豆'])
  for (const type of ['add_dishes', 'replace_planned_dishes', 'save_recipes']) {
    const field = type === 'save_recipes' ? 'recipes' : 'dishes'
    for (const text of ['不能不放花生', '不可不放花生', '不含糖的花生酱', '不放葱再撒花生碎',
      '去皮花生', '花生去红衣', '去虾线', '加生抽', '加蟹黄', '加骨汤', '加瑶柱', '加蚝油', '淋蛋液', '拌芝士', '加猪肉']) {
      const id = add([{ id: type + text, type, payload: { [field]: [{ title: '拌菜', steps: [{ text }] }] } }])
      await confirm(id)
      assert.match(actions(id)[0].error, /忌口/, type + text)
      assert.equal(actions(id)[0].applied, undefined)
    }
  }
  assert.equal(storage.has(helper.AGENT_DELTA_KEY), false)
})

test('新增饮食约束立即复核历史卡片，安全卡保留，冲突与无法核实的卡片过期', async t => {
  const { api, page, add, confirm, actions, storage } = dietPage(t)
  const payloads = []
  let release
  t.mock.method(api, 'agentChat', payload => {
    payloads.push(payload)
    return new Promise(resolve => { release = resolve })
  })
  const dish = name => ({ title: '拌菜', ingredients: [{ name }] })
  const id = add([
    { id: 'menu', type: 'add_dishes', payload: { dishes: [dish('花生酱')] } },
    { id: 'plan', type: 'replace_planned_dishes', payload: { dishes: [dish('海米')] } },
    { id: 'unknown', type: 'save_recipes', payload: { recipes: [{ title: '秘制酱汁' }] } },
    { id: 'vegan', type: 'save_recipes', payload: { recipes: [dish('瑶柱')] } },
    { id: 'safe', type: 'add_dishes', payload: { dishes: [dish('青菜')] } },
    { id: 'done', type: 'add_dishes', applied: true, payload: { dishes: [dish('花生')] } },
    { id: 'stock', type: 'update_fridge', payload: { added: [{ name: '虾仁' }] } }
  ])
  const cards = actions(id)
  assert.ok(cards.every(c => c.dietVersion === 0 && !c.payload))
  let task = page.sendTextMessage('另外，我对花生过敏且不吃虾蟹')
  for (const i of [0, 1, 2, 6]) {
    assert.equal(cards[i].expired, true)
    assert.match(cards[i].error, /饮食要求/)
  }
  for (const i of [3, 4, 5]) assert.ok(!cards[i].expired)
  release({ reply: '收到' })
  await task
  assert.deepEqual(payloads[0].context.plan_options.avoidKeywords, ['花生', '虾', '蟹'])
  task = page.sendTextMessage('改成严格素食')
  assert.equal(cards[3].expired, true)
  assert.equal(payloads[1].context.plan_options.meatRatio, 0)
  assert.deepEqual(payloads[1].context.plan_options.avoidKeywords, ['花生', '虾', '蟹'])
  release({ reply: '更新菜单', actions: [{ id: 'bad-new', type: 'add_dishes', payload: { dishes: [dish('骨汤')] } }] })
  await task
  const fresh = page.data.messages.at(-1)
  assert.equal(fresh.actions[0].dietVersion, 2)
  await confirm(fresh.id)
  assert.equal(fresh.actions[0].expired, true)
  for (const i of [0, 1, 2, 3, 5, 6]) await confirm(id, i)
  assert.equal(storage.has(helper.AGENT_DELTA_KEY), false)
  await confirm(id, 4)
  assert.equal(cards[4].applied, true)
  assert.deepEqual(storage.get(helper.AGENT_DELTA_KEY).map(q => q.actionId), ['safe'])
})

test('聊天请求失败和上下文重复下发不能清除已声明的过敏要求', async t => {
  const { page, api, add, actions, confirm, storage } = dietPage(t)
  t.mock.method(api, 'agentChat', async () => { throw Error('offline') })
  const card = { id: 'soy', type: 'add_dishes', payload: { dishes: [{ title: '素鸡', ingredients: [{ name: '豆腐' }] }] } }
  const id = add([card])
  await page.sendTextMessage('我对黄豆过敏')
  assert.equal(actions(id)[0].expired, true)
  page.applyContext({ storageKey: 'k', sessionEpoch: helper.getSessionEpoch(), fridgeScope: 'local' })
  const again = add([card])
  await confirm(again)
  assert.equal(actions(again)[0].expired, true)
  assert.equal(storage.has(helper.AGENT_DELTA_KEY), false)
})

test('每日配额独立于月余额，旧状态请求和普通正余额回包都不能解除限制', async t => {
  const { api, page } = dietPage(t)
  let release
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'agentStatus', () => new Promise(resolve => { release = resolve }))
  const old = page.loadStatus()
  page.setData(page.quotaPatch({ remaining_usd: 25 }, { error_code: 'daily_limit_reached' }))
  assert.equal(page.dailyLimitReached, true)
  for (const meta of [{ remaining_usd: 20 }, { model: 'chef', cache_hit: true }, { estimated_usd: 0.01 }]) {
    page.setData(page.quotaPatch(meta))
    assert.equal(page.data.statusReady, false)
    assert.match(page.data.statusText, /今日 AI 配额/)
  }
  release({ ready: true, remaining_usd: 23, user_daily_calls: 1, user_daily_limit: 5 })
  await old
  assert.equal(page.data.statusReady, false)
  assert.match(page.data.statusText, /今日 AI 配额/)
  const fresh = page.loadStatus({ retry: true })
  release({ ready: true, remaining_usd: 23, user_daily_calls: 0, user_daily_limit: 5 })
  await fresh
  assert.equal(page.data.statusReady, true)
  const out = page.loadStatus()
  release({ ready: false, remaining_usd: 23, user_daily_calls: 5, user_daily_limit: 5 })
  await out
  assert.equal(page.data.statusReady, false)
  assert.match(page.data.statusText, /今日 AI 配额/)
})
