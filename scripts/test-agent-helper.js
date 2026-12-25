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


