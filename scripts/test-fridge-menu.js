const assert = require('node:assert/strict')
const test = require('node:test')
const { readFileSync } = require('node:fs')
const { generatePlan, swapPlanDish } = require('../miniprogram/utils/meal-planner')
const { allRecipes, getIngredientInfo } = require('../miniprogram/utils/planner-recipes')
const { isPantryIngredient } = require('../miniprogram/utils/shopping')
const { normalizeIngredients } = require('../miniprogram/utils/ingredients')

const stock = '牛奶 豆浆 气泡水 生菜 白萝卜 老豆腐 鸡蛋 鸡腿肉 鸡胸肉 猪里脊 包子馒头 饺子 牛肋条 梅干菜饼'.split(' ')
const titles = dishes => dishes.map(dish => dish.title)
const foods = dish => normalizeIngredients(dish.ingredients).map(i => i.name).filter(n => !isPantryIngredient(n))
const protein = dish => foods(dish).find(n => /鸡(?!蛋)|猪|里脊|牛|排骨/.test(n))

// Load the registered Page, including the actual fridge, planner and local day-menu methods.
let page
global.Page = value => { page = value }
global.wx = { showToast() {} }
require('../miniprogram/pages/index/index')

function menu(planOptions = {}, names = stock, saved = []) {
  return {
    ...page,
    data: {
      ...page.data, tab: 'menu', menuDate: 'today', isToday: true,
      planOptions: { ...page.data.planOptions, ...planOptions },
      fridgeItems: names.map(name => ({ name, status: 'fresh' }))
    },
    local: { dayMenus: { today: saved } },
    setData(patch) { Object.assign(this.data, patch) },
    saveLocal(patch) { Object.assign(this.local, patch); return true },
    applyDishes(dishes) { this.setData({ dishes }) }
  }
}

function checkDinner(dishes, count) {
  assert.equal(dishes.length, count, titles(dishes).join(' / '))
  const seen = new Set()
  for (const dish of dishes) {
    assert.doesNotMatch(dish.title, /空气炸锅|电饭煲|伪炒饭|啫啫|爆汁/)
    for (const name of new Set(foods(dish))) {
      const key = /鸡(?!蛋)/.test(name) ? '鸡肉' : /豆腐$/.test(name) ? '豆腐' : name
      assert.ok(!seen.has(key), key + ' 重复 ' + titles(dishes).join(' / '))
      seen.add(key)
    }
  }
}

test('首页拜托冰箱连续换批，2 人一主一蔬一汤或蛋豆，3 人再加一道', async () => {
  const wxml = readFileSync(require.resolve('../miniprogram/pages/index/index.wxml'), 'utf8')
  assert.match(wxml, /bindtap="planFromFridge"/)
  for (const servings of [2, 3]) {
    const p = menu({ servings })
    const batches = new Set()
    const mains = new Set()
    let last = []
    for (let i = 0; i < 14; i++) {
      assert.equal(await p.planFromFridge(), true)
      const { dishes } = p.data
      checkDinner(dishes, servings + 1)
      const names = titles(dishes)
      assert.ok(stock.includes(protein(dishes[0])), names.join(' / '))
      assert.ok(dishes.some(d => !protein(d) && !/蛋|豆腐|汤|羹/.test(d.title)), names.join(' / '))
      assert.ok(dishes.some(d => /汤|羹|蛋|豆腐/.test(d.title)), names.join(' / '))
      assert.ok(names.filter(t => !last.includes(t)).length >= 2, [last, names].join(' -> '))
      assert.ok(dishes.filter(d => foods(d).some(n => stock.includes(n))).length >= servings)
      mains.add(names[0])
      batches.add(names.slice().sort().join('/'))
      last = names
    }
    assert.ok(mains.size >= 4)
    assert.ok(batches.size >= 7)
  }
})

test('人数、素食、忌口、偏荤和优先库存', async () => {
  for (const [index, count] of [2, 3, 4, 4, 5, 5, 6, 6].entries()) {
    const p = menu({ servings: index + 1 })
    await p.planFromFridge()
    checkDinner(p.data.dishes, count)
  }
  const vegan = menu({ meatRatio: 0 })
  await vegan.planFromFridge()
  checkDinner(vegan.data.dishes, 3)
  assert.ok(vegan.data.dishes.every(d => d.ingredients.every(i => !getIngredientInfo(i.name).animal)))
  const avoid = menu({ tasteAvoidText: '不吃鸡肉、鸡蛋、海鲜、葱蒜，不辣' })
  await avoid.planFromFridge()
  checkDinner(avoid.data.dishes, 3)
  for (const d of avoid.data.dishes) {
    assert.doesNotMatch(d.title + d.ingredients.map(i => i.name).join(' '), /鸡|鱼|虾|蚝|葱|蒜|辣|尖椒|青椒/)
  }
  const meat = menu({ meatRatio: 75 })
  meat.data.fridgeItems.find(i => i.name === '猪里脊').status = 'priority'
  await meat.planFromFridge()
  assert.equal(protein(meat.data.dishes[0]), '猪里脊')
  assert.equal(meat.data.dishes.filter(protein).length, 2)
})

test('锁定的菜占一个位置，同类主料不再推荐', async () => {
  const pin = { id: 'mine', pinned: true, title: '自制鸡排', ingredients: [{ name: '鸡胸肉' }] }
  const p = menu({}, stock, [pin])
  for (let i = 0; i < 3; i++) {
    await p.planFromFridge()
    checkDinner(p.data.dishes, 3)
    assert.equal(p.data.dishes[0], pin)
    assert.equal(p.data.dishes.filter(protein).length, 1)
  }
})

test('缺货通过菜单备注提示，严格库存模式不引入缺料', async () => {
  const p = menu({}, ['鸡胸肉', '土鸡蛋'])
  await p.planFromFridge()
  checkDinner(p.data.dishes, 3)
  assert.ok(p.data.dishes.some(d => d.remark?.includes('补买')))
  for (const d of p.data.dishes) {
    for (const item of foods(d).filter(n => !['鸡胸肉', '鸡蛋'].includes(n))) {
      assert.ok(d.remark?.includes(item), d.title + ' 缺 ' + item)
    }
  }
  const [strict] = generatePlan({ recipeSource: 'all', fridgeNames: stock, fridgeOnly: true })
  assert.ok(strict.dishes.length > 0)
  assert.ok(strict.dishes.every(d => foods(d).every(n => stock.includes(n))))
})

test('同步中、待复核或只有饮料时，不覆盖菜单', async () => {
  const saved = [{ title: '昨日推荐', planned: true }]
  const p = menu({}, ['气泡水', '鸡腿肉'], saved)
  p.data.fridgeStatus = 'loading'
  await p.planFromFridge()
  assert.equal(p.activeMenuDishes(), saved)
  p.data.fridgeStatus = 'ready'
  p.data.fridgeItems[1].status = 'review'
  await p.planFromFridge()
  assert.equal(p.activeMenuDishes(), saved)
})

test('普通推荐、周菜单和换菜仍兼容原接口', async () => {
  const p = menu({}, [])
  await p.planNormally()
  assert.equal(p.data.dishes.length, 3)
  const opts = { mode: 'weekly', recipeSource: 'classic', seed: 32 }
  const days = generatePlan(opts)
  assert.equal(days.length, 5)
  assert.deepEqual(generatePlan(opts), days)
  const [day] = days
  const [old] = day.dishes
  const [next] = swapPlanDish(days, day.id, old.id, opts)
  assert.notEqual(next.dishes[0].title, old.title)
  assert.ok(allRecipes.length > 0)
})

test('生活用品可入库，普通和优先做菜推荐均排除它们', () => {
  const household = '水杯 杯子 保温杯 吸管杯 马克杯 玻璃杯 热水壶 电热水壶 保温壶 茶壶 咖啡壶 纸巾 洗洁精 保鲜膜 保鲜盒 垃圾袋 牙膏 洗衣液 洗发水 沐浴露 护肤品 面膜 药品 餐盒 抹布 洗碗海绵 电饭煲 空气炸锅 咖啡机 榨汁机 厨房秤'.split(' ')
  const p = menu({}, [...household, '苹果', '鸡蛋'])
  p.data.fridgeItems.forEach(row => { row.status = 'priority' })
  assert.deepEqual(p.fridgePlanInputs(), { fridgeNames: ['苹果', '鸡蛋'], priorityFridgeNames: ['苹果', '鸡蛋'] })
})

test('按名称后缀识别生活用品，保留同后缀食品和明确的生活用品分类', () => {
  const supplies = '恒温壶 随行杯 收纳盒 奶锅 汤碗 水果盘 牛奶袋 塑料膜 吸油纸 豆浆机 养生煲 电子秤 清洁刷 调料架 储米桶'.split(' ')
  const food = ['肉盒', '蛋盒', '鸡架', '糯米纸', '鸡蛋']
  const p = menu({}, [...supplies, ...food])
  p.data.fridgeItems.push({ name: '未知物品', category: '生活用品' })
  p.setData(p.fridgeDateData('2026-12-13'))
  assert.deepEqual(p.data.fridgeItems.filter(i => i.category === '生活用品').map(i => i.name), [...supplies, '未知物品'])
  for (const row of p.data.fridgeItems) row.status = 'priority'
  p.data.fridgeItems.push({ name: '旧款暖奶壶', status: 'priority' })
  assert.deepEqual(p.fridgePlanInputs(), { fridgeNames: food, priorityFridgeNames: food })
})

test('冰箱插画先匹配具体肉类，编辑器不自动聚焦，继续添加下方无署名', () => {
  const groups = {
    chicken: '鸡腿肉 鸡胸肉 鸭肉 鹅肉 鸽肉 琵琶腿 鸡肉丝',
    pork: '猪里脊 五花肉 肉末 肉片 肉馅 培根 腊肉 瘦肉 肉',
    beef: '牛腩 牛里脊 羊肉', ribs: '排骨 猪排骨 羊排', sausage: '香肠 牛肉丸',
    egg: '鸡蛋 鸭蛋', fish: '鱼肉', shrimp: '虾肉'
  }
  const expected = new Map(Object.entries(groups).flatMap(([art, names]) => names.split(' ').map(name => [name, art])))
  const { fridgeItems } = menu({}, [...expected.keys()]).fridgeDateData('2026-12-15')
  for (const { name, art } of fridgeItems) assert.equal(art, '/assets/fridge/' + expected.get(name) + '.jpg', name)
  const fridge = readFileSync(require.resolve('../miniprogram/pages/index/fridge.wxml'), 'utf8')
  assert.match(fridge, /继续添加/)
  assert.doesNotMatch(fridge, /fridge-art-credit|農民イラスト/)
  const index = readFileSync(require.resolve('../miniprogram/pages/index/index.wxml'), 'utf8')
  const inputs = index.match(/<(?:textarea|input)\b[^>]*\bclass="[^"]*(?:capture-fridge-input|dish-name-input)[^"]*"[^>]*>/g)
  assert.equal(inputs.length, 3)
  for (const tag of inputs) assert.doesNotMatch(tag, /\s(?:auto-)?focus\s*=/)
})

test('文字新增和旧默认图使用插画，真实照片保留且可重新载入', async t => {
  const rooms = require('../miniprogram/utils/room-client')
  const media = require('../miniprogram/utils/media-sync')
  const p = menu()
  const today = '2026-12-13'
  p.data.fridgeStoredDate = p.data.todayKey = today
  await p.addFridgeItems([{ name: '鸡蛋', amount: 2, unit: '个' }])
  assert.equal(p.local.fridgeItems[0].photo, undefined)
  assert.equal(p.data.fridgeItems[0].art, '/assets/fridge/egg.jpg')
  const old = 'collab-media://ing_tomato'
  const ref = 'collab-media://m_1234567890abcdee'
  const fresh = { name: '土豆', storedDate: today, photo: ref }
  const updated = rooms.applyFridgeChange([fresh], { added: [{ name: '土豆', storedDate: today, amount: 4 }] })
  assert.equal(updated[0].photo, ref)
  wx.env = { USER_DATA_PATH: 'wxfile://usr' }
  wx.getFileSystemManager = () => ({ accessSync() {} })
  t.after(() => { delete wx.getFileSystemManager; delete wx.env })
  const { fridgeItems } = p.fridgeDateData(today, [
    { name: '番茄', photo: old }, { name: '生菜', photoRef: old, photo: 'old-icon.png' }, fresh
  ])
  const item = name => fridgeItems.find(row => row.name === name)
  for (const [name, art] of [['番茄', 'tomato'], ['生菜', 'lettuce']]) {
    assert.equal(item(name).photo, undefined)
    assert.equal(item(name).photoRef, undefined)
    assert.equal(item(name).art, '/assets/fridge/' + art + '.jpg')
  }
  assert.equal(item('土豆').photoRef, ref)
  assert.equal(item('土豆').photo, media.getCachedPath(ref))
  assert.match(item('土豆').photo, /\.png$/)
})

test('保留双列插画、手绘引导、底栏图标与 Emoji，按分包目录计算主包体积', () => {
  const fs = require('node:fs')
  const { join } = require('node:path')
  const root = join(__dirname, '../miniprogram')
  const read = file => readFileSync(join(root, file), 'utf8')
  const styles = read('pages/index/index.wxss')
  assert.match(styles, /\.page-title \{[^}]*font-size: 52rpx/)
  assert.match(styles, /\.fridge-card-list \{[^}]*grid-template-columns: repeat\(2,/)
  assert.match(styles, /border-image-source: url\("data:image\/png/)
  assert.match(read('pages/index/onboarding.wxml'), /onboarding-mascot.png/)
  const index = read('pages/index/index.wxml')
  for (const name of ['bowl', 'fridge', 'recipes']) assert.ok(index.includes('tab-' + name + '-active.png'))
  assert.equal(fs.readdirSync(join(root, 'assets/fridge')).filter(n => n.endsWith('.jpg')).length, 33)
  assert.equal(require('../miniprogram/utils/fridge').readFridgeText('🍅番茄')[0].name, '🍅番茄')
  const packages = JSON.parse(read('app.json')).subPackages.map(entry => entry.root)
  function size(directory) {
    return fs.readdirSync(directory, { withFileTypes: true }).reduce((total, file) => {
      if (directory === root && packages.includes(file.name)) return total
      const path = join(directory, file.name)
      return total + (file.isDirectory() ? size(path) : fs.statSync(path).size)
    }, 0)
  }
  const bytes = size(root)
  assert.ok(bytes < 2 * 1024 * 1024, 'main package: ' + bytes + ' bytes')
  for (const dir of packages) {
    const sub = size(join(root, dir))
    assert.ok(sub < 2 * 1024 * 1024, dir + ' package: ' + sub + ' bytes')
  }
})

test('轮询增量短路、卸载版本守卫与访客邀请登录拦截', async t => {
  const rooms = require('../miniprogram/utils/room-client')

  // 1. refreshRoom & refreshFridge send knownRevision and short-circuit on { unchanged: true }
  const p = menu()
  p.active = true
  p.roomVersion = 3
  p.fridgeScope = {}
  p.fridgeRevision = 7
  p.data.signedIn = true
  p.data.room = { code: 'ABCDEFGH', selfId: 'u1', revision: 5, memberCount: 2, canEdit: true, members: [] }
  p.data.fridgeStatus = 'ready'
  p.usesCloudFridge = () => true
  let roomApplied = 0
  let fridgeApplied = 0
  p.applyRoom = () => { roomApplied += 1 }
  p.applyFridgeSnapshot = () => { fridgeApplied += 1 }

  const roomStub = t.mock.method(rooms, 'getRoom', async (code, extra) => {
    assert.equal(code, 'ABCDEFGH')
    assert.equal(extra.knownRevision, 5)
    assert.equal(extra.knownMemberCount, 2)
    assert.equal(extra.knownCanEdit, true)
    return { unchanged: true, code, revision: 5, selfId: 'u1', canEdit: true, memberCount: 2 }
  })
  const fridgeStub = t.mock.method(rooms, 'getFridge', async data => {
    assert.equal(data.code, 'ABCDEFGH')
    assert.equal(data.knownRevision, 7)
    return { unchanged: true, revision: 7 }
  })
  await p.refreshRoom()
  await p.refreshFridge()
  assert.equal(roomStub.mock.callCount(), 1)
  assert.equal(fridgeStub.mock.callCount(), 1)
  assert.equal(roomApplied, 0)
  assert.equal(fridgeApplied, 0)

  // 2. onUnload invalidates roomVersion so a late enterRoom never writes saveLocal or applyRoom
  const p2 = menu()
  p2.active = true
  p2.roomVersion = 1
  p2.data.signedIn = true
  let savedLocal = 0
  let appliedAfterUnload = 0
  p2.saveLocal = () => { savedLocal += 1; return true }
  p2.applyRoom = () => { appliedAfterUnload += 1 }
  let resolveJoin
  const pendingEnter = p2.enterRoom(() => new Promise(resolve => { resolveJoin = resolve }))
  const versionBeforeUnload = p2.roomVersion
  p2.onUnload()
  assert.ok(p2.roomVersion > versionBeforeUnload)
  resolveJoin({ code: 'ABCDEFGH', name: '旧房', selfId: 'u1', revision: 1, members: [{ id: 'u1', name: '旧名' }] })
  assert.equal(await pendingEnter, false)
  assert.equal(savedLocal, 0)
  assert.equal(appliedAfterUnload, 0)

  // 3. Guest (signedIn=false) invite link stores pendingJoinInvite instead of calling joinRoom
  const p3 = menu()
  p3.data.signedIn = false
  p3.data.invite = 'ABCDEFGH'
  p3.data.invitePreview = { code: 'ABCDEFGH', name: '共享菜单', alreadyMember: false }
  const joinStub = t.mock.method(rooms, 'joinRoom', async () => { throw new Error('guest must not join') })
  assert.equal(await p3.acceptInviteAndJoin(), false)
  assert.equal(joinStub.mock.callCount(), 0)
  assert.equal(p3.pendingJoinInvite, 'ABCDEFGH')
})

test('移除冰箱照片保留生活用品标签且 ensureFridgeSafetyAnalysis 透传输入文本', async t => {
  const api = require('../miniprogram/utils/backend-client')
  const p = menu()
  p.active = true
  p.fridgeScope = {}
  p.data.editor = true
  p.data.editorTarget = 'fridge'
  p.data.fridgeText = '漂白剂 2 瓶'
  p.captureDraft = { ref: 'collab-media://m_1234567890abcdef', household: new Set(['漂白剂']) }
  p.clearFridgePhoto()
  assert.ok(p.householdNames?.has('漂白剂'))

  const analyzeStub = t.mock.method(api, 'analyzeCollabPhoto', async payload => {
    assert.equal(payload.media_id, 'm_1234567890abcdef')
    assert.equal(payload.mode, 'fridge')
    assert.equal(payload.text, '漂白剂 2 瓶')
    return { ingredients: [{ name: '漂白剂', kind: '生活用品' }] }
  })
  const draft = { ref: 'collab-media://m_1234567890abcdef' }
  p.captureDraft = draft
  await p.ensureFridgeSafetyAnalysis(draft, p.fridgeScope, p.data.fridgeText.trim())
  assert.equal(analyzeStub.mock.callCount(), 1)
  assert.ok(draft.household?.has('漂白剂'))
})

test('hydratePhotoItems 限并发分批渐进回填且 Agent 更新后保留 review 与生活用品过滤', async t => {
  const api = require('../miniprogram/utils/backend-client')
  const media = require('../miniprogram/utils/media-sync')
  const { buildAgentContext, filterAgentFridgeItems } = require('../miniprogram/agent/helper')

  // 1. Progressive flush + max 4 concurrency in hydratePhotoItems
  const refs = Array.from({ length: 6 }, (_, i) => 'collab-media://m_' + String(i + 1).padStart(16, 'a'))
  const cached = new Map()
  let inflight = 0
  let maxInflight = 0
  let releaseSlow
  const slowGate = new Promise(resolve => { releaseSlow = resolve })
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'getCollabMedia', async id => {
    inflight += 1
    maxInflight = Math.max(maxInflight, inflight)
    if (id.endsWith('1')) await slowGate
    inflight -= 1
    return { mime: 'image/png', data_base64: Buffer.from('png').toString('base64') }
  })
  const prevFs = wx.getFileSystemManager
  const prevEnv = wx.env
  wx.env = { USER_DATA_PATH: 'wxfile://usr' }
  wx.getFileSystemManager = () => ({
    accessSync(path) { if (!cached.has(path)) throw new Error('ENOENT') },
    writeFileSync(path) { cached.set(path, true) },
    readdirSync: () => [],
    unlinkSync(path) { cached.delete(path) }
  })
  t.after(() => {
    wx.getFileSystemManager = prevFs
    wx.env = prevEnv
  })
  const flushes = []
  let resolveFirstFlush
  const firstFlush = new Promise(resolve => { resolveFirstFlush = resolve })
  media.hydratePhotoItems(refs.map((ref, idx) => ({ name: 'i' + idx, photo: ref })), updated => {
    flushes.push(updated.filter(item => item.photo).length)
    resolveFirstFlush()
  })
  await firstFlush
  assert.ok(maxInflight <= 4, 'concurrency exceeded 4: ' + maxInflight)
  assert.ok(flushes[0] >= 1 && flushes[0] < refs.length, 'should flush fast images before slow image finishes')
  releaseSlow()
  await new Promise(resolve => setTimeout(resolve, 90))
  assert.equal(flushes.at(-1), refs.length)

  // 2. Agent context & filter preserve review/household exclusion
  const ctx = buildAgentContext({
    rawFridgeItems: [
      { name: '番茄', amount: 2, unit: '个' },
      { name: '鸡蛋', amount: 3, unit: '个', status: 'review' },
      { name: '漂白剂', amount: 1, unit: '瓶', kind: '生活用品' }
    ]
  })
  assert.deepEqual(ctx.fridgeItems.map(i => i.name), ['番茄'])
  assert.deepEqual(filterAgentFridgeItems([
    { name: '青菜', amount: 1, unit: '把' },
    { name: '鸡蛋', amount: 3, unit: '个', status: 'review' },
    { name: '洗洁精', amount: 1, unit: '瓶' }
  ]).map(i => i.name), ['青菜'])
})

test('Codex Ultra 终审回归：混合过敏、无照片待分类保存、删除房间解锁、忌口失败锁、带文字二次核验与 saveDish 消费队列', async t => {
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding')
  const api = require('../miniprogram/utils/backend-client')
  const rooms = require('../miniprogram/utils/room-client')

  // 1. Mixed allergy + non-allergy in one clause still extracts the allergen
  const mixed = parseTasteAvoidText('鸡蛋过敏、牛奶不过敏')
  assert.ok(mixed.avoidKeywords.includes('鸡蛋'))
  assert.ok(!mixed.avoidKeywords.includes('牛奶'))
  assert.ok(parseTasteAvoidText('我吃了花生会过敏').avoidKeywords.includes('花生'))

  // 2. Text-only unclassified ingredient (captureDraft === null) saves without crashing on draft.nameOnly
  const pText = menu()
  pText.active = true
  pText.fridgeScope = {}
  pText.captureDraft = null
  pText.data.editor = true
  pText.data.editorTarget = 'fridge'
  pText.data.fridgeText = '鸡蛋、藜麦'
  pText.data.fridgeStoredDate = pText.data.todayKey = '2026-12-26'
  await pText.persistFridgeCapture()
  assert.deepEqual(pText.local.fridgeItems.map(i => i.name), ['鸡蛋', '藜麦'])

  // 3. restoreRoom on ROOM_DELETED clears roomBusy and falls back to mainRoom
  const prevGet = wx.getStorageSync
  const prevSet = wx.setStorageSync
  const prevRm = wx.removeStorageSync
  wx.getStorageSync = () => ''
  wx.setStorageSync = () => {}
  wx.removeStorageSync = () => {}
  t.after(() => {
    wx.getStorageSync = prevGet
    wx.setStorageSync = prevSet
    wx.removeStorageSync = prevRm
  })
  const pRoom = menu()
  pRoom.active = true
  pRoom.roomVersion = 1
  pRoom.skippedIngredients = new Set()
  pRoom.data.signedIn = true
  pRoom.data.room = { code: 'DELETED1', name: '旧菜单', selfId: 'u1', revision: 1, members: [] }
  pRoom.data.savedRooms = [
    { code: 'DELETED1', name: '旧菜单', accountMenu: false },
    { code: 'MAIN0001', name: '默认菜单', accountMenu: true, owned: true, independent: false }
  ]
  pRoom.data.mainRoom = pRoom.data.savedRooms[1]
  pRoom.local.roomCode = 'DELETED1'
  pRoom.local.accountCode = 'MAIN0001'
  t.after(() => pRoom.stopPolling())
  let calls = []
  t.mock.method(rooms, 'getRoom', async code => {
    calls.push(code)
    if (code === 'DELETED1') {
      const err = new Error('已删除')
      err.code = 'ROOM_DELETED'
      throw err
    }
    return { code: 'MAIN0001', name: '默认菜单', selfId: 'u1', ownerId: 'u1', canEdit: true, revision: 1, accountMenu: true, members: [{ id: 'u1', name: '我' }], dishes: [], recipes: [], dayMenus: {} }
  })
  await pRoom.restoreRoom('DELETED1')
  assert.equal(pRoom.data.roomBusy, false)
  assert.equal(pRoom.data.room?.code, 'MAIN0001')
  assert.deepEqual(calls, ['DELETED1', 'MAIN0001'])

  // 4. Failed taste-draft persistence retains _hasPendingTasteDraft and blocks stale usePlanDay
  const pTaste = menu({ mode: 'weekly', seed: 0 })
  pTaste.refreshPlan({}, true)
  pTaste.editPlanTasteText({ detail: { value: '鸡蛋过敏' } })
  let allowSave = false
  pTaste.saveLocal = patch => { if (!allowSave) return false; Object.assign(pTaste.local, patch); return true }
  assert.equal(pTaste.commitPlanTasteText(), false)
  assert.equal(pTaste._hasPendingTasteDraft, true)
  let appliedPlan = 0
  pTaste.applyMenuPlan = () => { appliedPlan += 1; return true }
  pTaste.usePlanDay()
  assert.equal(appliedPlan, 0)
  allowSave = true
  pTaste.usePlanDay()
  assert.equal(appliedPlan, 1)
  assert.equal(pTaste._hasPendingTasteDraft, false)
  assert.ok(pTaste.data.planOptions.avoidKeywords.includes('鸡蛋'))

  // 5. After empty-text analysis returns empty, persistFridgeCapture re-checks with latest typed manual text
  const pSafety = menu()
  pSafety.active = true
  pSafety.fridgeScope = {}
  pSafety.data.editor = true
  pSafety.data.editorTarget = 'fridge'
  pSafety.data.fridgeText = '漂白剂 2 瓶'
  pSafety.data.fridgeStoredDate = pSafety.data.todayKey = '2026-12-26'
  pSafety.captureDraft = {
    ref: 'collab-media://m_9999999999abcdef',
    manual: true,
    analysis: { ingredients: [] },
    safetyText: ''
  }
  const analyzeCalls = []
  t.mock.method(api, 'analyzeCollabPhoto', async payload => {
    analyzeCalls.push(payload.text)
    return { ingredients: [{ name: '漂白剂', kind: '生活用品' }] }
  })
  await pSafety.persistFridgeCapture()
  assert.deepEqual(analyzeCalls, ['漂白剂 2 瓶'])
  assert.equal(pSafety.local.fridgeItems[0].kind, '生活用品')

  // 6. saveDish drains pendingAgentDelta right after closing editor
  const pDish = menu()
  pDish.active = true
  pDish.editorRoomCode = ''
  pDish.data.editor = true
  pDish.data.editorTarget = 'menu'
  pDish.data.draft = { title: '手拍黄瓜', notes: '', remark: '', ingredients: [] }
  pDish.pendingAgentDelta = true
  let deltaDrained = 0
  pDish.applyPendingAgentDelta = () => { deltaDrained += 1 }
  await pDish.saveDish()
  assert.equal(pDish.data.editor, false)
  assert.equal(pDish.pendingAgentDelta, false)
  assert.equal(deltaDrained, 1)
})
