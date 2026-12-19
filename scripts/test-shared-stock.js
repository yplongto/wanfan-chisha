const test = require('node:test')
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { existsSync, readFileSync } = require('node:fs')
const { createInterface } = require('node:readline')
const { join } = require('node:path')
const rooms = require('../miniprogram/utils/room-client')
const api = require('../miniprogram/utils/backend-client')
const review = require('../miniprogram/utils/photo-review')
const media = require('../miniprogram/utils/media-sync')
const { currentWeek } = require('../miniprogram/utils/menu-calendar')
let page
global.Page = definition => { page = definition }
require('../miniprogram/pages/index/index')
delete global.Page

test('explicit invite wins over nickname, short input invalidates in-flight previews', async t => {
  assert.equal(rooms.extractInviteCode('ABCDEFGH邀请你共同编辑「周末」邀请码 ZYXT5678'), 'ZYXT5678')
  assert.equal(rooms.extractInviteCode('https://example.org/?code=zyxt5678'), 'ZYXT5678')
  const p = { ...page, data: {}, setData(x) { Object.assign(this.data, x) } }
  let finish
  t.mock.method(rooms, 'previewRoom', () => new Promise(resolve => { finish = resolve }))
  const pending = p.previewInviteCode('ABCDEFGH')
  p.editInviteInput({ detail: { value: 'AB' } })
  finish({ code: 'ABCDEFGH', members: [] })
  await pending
  assert.equal(p.data.invitePreview, null)
  assert.equal(p.data.invitePreviewLoading, false)
})

test('only Settings has rename actions and camera automatically uploads', () => {
  const template = name => readFileSync(join(__dirname, '../miniprogram/pages/index', name + '.wxml'), 'utf8')
  assert.doesNotMatch(template('index') + template('fridge'), /bindtap="openRenameSheet"|联网抠图|photoOnline|enhancePhoto|TABLE628/)
  assert.match(template('index'), /自动上传并抠图/)
  assert.match(template('settings'), /renameTargets.*bindtap="openRenameSheet"/)
  assert.deepEqual([...page.data.renameTargets].sort(), ['fridge', 'menu', 'recipes'])
})

const savedMenu = { code: 'ABCDEFGH', name: '旧共享菜单', owned: false }
const missingMenuMessage = '没有找到这个共享菜单，请确认邀请码。'

function savedMenuPage(t, local, availableRoom) {
  const storage = new Map([['dinner-menu-v1', { onboarded: true, dishes: [], dayMenus: {}, savedRooms: [savedMenu], ...local }]])
  const modals = []
  global.getApp = () => ({ globalData: { cloudReady: true } })
  global.wx = {
    showToast() {}, pageScrollTo() {}, showModal: options => modals.push(options),
    getStorageSync: key => structuredClone(storage.get(key)),
    setStorageSync: (key, value) => storage.set(key, structuredClone(value)),
    removeStorageSync: key => storage.delete(key)
  }
  t.after(() => { delete global.wx; delete global.getApp })
  t.mock.method(rooms, 'getRoom', async code => {
    if (availableRoom && code === availableRoom.code) return availableRoom
    throw Object.assign(new Error(missingMenuMessage), { code: 'ROOM_NOT_FOUND' })
  })
  const p = {
    ...page, data: structuredClone(page.data),
    setData(changes) { Object.assign(this.data, changes) },
    refreshPlan() {}, probeBackendHealth() {}, syncBackendMarket() {}, loadShoppingOffers() {}
  }
  return { p, storage, modals }
}

function editingPage(t) {
  const room = {
    ...savedMenu, ownerId: 'a', selfId: 'b', canEdit: true, revision: 1,
    members: [{ id: 'a', name: '甲' }, { id: 'b', name: '乙' }], memberCount: 2, dishes: [], recipes: []
  }
  const { p } = savedMenuPage(t, {}, room)
  const date = '2026-12-15'
  Object.assign(p, { active: true, roomVersion: 0, fridgeScope: {}, fridgeRevision: 1, skippedIngredients: new Set(),
    local: { dishes: [], dayMenus: {} }, applyDishes() {} })
  Object.assign(p.data, { room, todayKey: date, menuDate: date, fridgeStoredDate: date })
  t.mock.method(rooms, 'getFridge', async () => ({ items: [], revision: 1 }))
  t.after(() => p.stopPolling())
  return p
}

test('the 5s timer and direct refreshes skip an open editor, then resume after close', async t => {
  t.mock.timers.enable({ apis: ['setInterval'] })
  const p = editingPage(t)
  p.startPolling()
  p.openAddDish()
  const menu = t.mock.method(p, 'refreshRoom')
  const fridge = t.mock.method(p, 'refreshFridge')
  t.mock.timers.tick(10000)
  assert.equal(menu.mock.callCount() + fridge.mock.callCount(), 0)
  await Promise.all([p.refreshRoom(), p.refreshFridge()])
  p.onShow()
  assert.equal(rooms.getRoom.mock.callCount() + rooms.getFridge.mock.callCount(), 0)
  p.closeEditor()
  t.mock.timers.tick(5000)
  await Promise.all([menu.mock.calls.at(-1).result, fridge.mock.calls.at(-1).result])
  assert.equal(rooms.getRoom.mock.callCount(), 1)
  assert.equal(rooms.getFridge.mock.callCount(), 1)
})

test('late poll failures cannot lock an editor opened during the request', async t => {
  const p = editingPage(t)
  const fail = async () => { throw Error('timeout') }
  rooms.getRoom.mock.mockImplementation(fail)
  rooms.getFridge.mock.mockImplementation(fail)
  await p.refreshRoom()
  await p.refreshRoom()
  const pending = [p.refreshRoom(), p.refreshFridge()]
  p.data.tab = 'fridge'
  p.openTabAdd()
  await Promise.all(pending)
  assert.equal(p.data.editor, true)
  assert.equal(p.data.roomOffline, '')
  assert.equal(p.canEditFridge(), true)
})

test('only three consecutive transient room failures take a room offline, even for unchanged revisions', async t => {
  const p = editingPage(t)
  const failure = t.mock.method(p, 'roomFailure')
  for (const count of [2, 3]) {
    for (let i = 1; i <= count; i++) {
      rooms.getRoom.mock.mockImplementationOnce(async () => { throw Error('timeout') })
      await p.refreshRoom()
      assert.equal(failure.mock.callCount(), i === 3 ? 1 : 0)
      assert.equal(p.data.roomOffline, i === 3 ? 'ROOM_UNAVAILABLE' : '')
    }
    await p.refreshRoom()
    assert.equal(p.data.roomOffline, '')
  }
})

test('a brief outage of both polls keeps the last confirmed shared fridge editable', async t => {
  const p = editingPage(t)
  const timeout = async () => { throw Object.assign(Error('timeout'), { code: 'ROOM_UNAVAILABLE' }) }
  rooms.getRoom.mock.mockImplementationOnce(timeout)
  rooms.getFridge.mock.mockImplementationOnce(timeout)
  await Promise.all([p.refreshRoom(), p.refreshFridge()])
  assert.equal(p.canEditFridge(), true)
  await p.refreshFridge()
  rooms.getFridge.mock.mockImplementation(timeout)
  for (let i = 1; i <= 3; i++) {
    await p.refreshFridge()
    assert.equal(p.canEditFridge(), i < 3)
  }
  rooms.getFridge.mock.mockImplementationOnce(async () => ({ items: [], revision: 1 }))
  await p.refreshFridge()
  assert.equal(p.canEditFridge(), true)
  rooms.getFridge.mock.mockImplementationOnce(async () => { throw Object.assign(Error('forbidden'), { code: 'ROOM_FORBIDDEN' }) })
  await p.refreshFridge()
  assert.equal(p.canEditFridge(), false)
})

test('missing, deleted and forbidden rooms fail immediately and never auto-reconnect on save', async t => {
  const p = editingPage(t)
  const failure = t.mock.method(p, 'roomFailure', () => {})
  const write = t.mock.method(rooms, 'addDish', async () => p.data.room)
  const stock = t.mock.method(rooms, 'changeFridge', async () => ({ items: [], revision: 2 }))
  for (const code of ['ROOM_NOT_FOUND', 'ROOM_DELETED', 'ROOM_FORBIDDEN']) {
    rooms.getRoom.mock.mockImplementationOnce(async () => { throw Object.assign(Error(code), { code }) })
    await p.refreshRoom()
    assert.equal(failure.mock.calls.at(-1).arguments[1].code, code)
    const calls = rooms.getRoom.mock.callCount()
    for (const tab of ['menu', 'fridge']) {
      p.data.tab = tab
      p.openTabAdd()
      p.data.roomOffline = code
      p.data.fridgeText = p.data.draft.title = '番茄'
      await (tab === 'fridge' ? p.saveFridgeCapture() : p.saveDish())
      assert.equal(rooms.getRoom.mock.callCount(), calls)
      assert.equal(p.data.editor, true)
      p.closeEditor()
      p.data.roomOffline = ''
    }
  }
  assert.equal(write.mock.callCount() + stock.mock.callCount(), 0)
})

for (const tab of ['fridge', 'menu']) {
  test(tab + ' save reconnects once, keeps a failed draft and commits once on a double tap', async t => {
    const p = editingPage(t)
    p.data.tab = tab
    p.openTabAdd()
    p.data.fridgeText = p.data.draft.title = '鸡腿肉'
    p.roomFailure(savedMenu.code, Error('timeout'))
    const fridge = tab === 'fridge'
    const save = () => fridge ? p.saveFridgeCapture() : p.saveDish()
    const write = fridge
      ? t.mock.method(rooms, 'changeFridge', async ({ added }) => ({ items: added, revision: 2 }))
      : t.mock.method(rooms, 'addDish', async ({ dish }) => ({ ...p.data.room, dishes: [dish], revision: 2 }))
    rooms.getRoom.mock.mockImplementationOnce(async () => { throw Error('网络中断') })
    await save()
    assert.equal(p.data.editor, true)
    assert.match(fridge ? p.data.fridgeMessage : p.data.editorMessage, /网络中断/)
    assert.equal(write.mock.callCount(), 0)
    await Promise.all([save(), save()])
    assert.deepEqual(rooms.getRoom.mock.calls.map(call => call.arguments), [[savedMenu.code], [savedMenu.code]])
    assert.equal(rooms.getFridge.mock.callCount(), 0)
    assert.equal(p.data.roomOffline, '')
    assert.equal(p.data.editor, false)
    assert.equal(write.mock.callCount(), 1)
    const [payload] = write.mock.calls[0].arguments
    assert.equal(payload.code, savedMenu.code)
    assert.equal(fridge ? payload.added[0].name : payload.dish.title, '鸡腿肉')
  })
}

test('reconnection rechecks permissions before saving a shared dish', async t => {
  const p = editingPage(t)
  p.openAddDish()
  p.data.draft.title = '番茄'
  p.roomFailure(savedMenu.code, Error('timeout'))
  rooms.getRoom.mock.mockImplementationOnce(async () => ({ ...p.data.room, canEdit: false }))
  const write = t.mock.method(rooms, 'addDish', async () => p.data.room)
  await p.saveDish()
  assert.equal(p.data.room.canEdit, false)
  assert.equal(p.data.editor, true)
  assert.equal(write.mock.callCount(), 0)
})

test('removing a missing menu after member startup restores the default menu and editable fridge', async t => {
  const { p, storage } = savedMenuPage(t, { roomCode: savedMenu.code, personalMenuName: '我的晚餐' })
  const restore = t.mock.method(p, 'restoreRoom')
  const refresh = t.mock.method(p, 'refreshFridge')
  let fridgeAvailable = false
  t.mock.method(rooms, 'getFridge', async ({ code }) => {
    assert.equal(code, undefined)
    if (!fridgeAvailable) throw new Error('同步中断')
    return { items: [{ name: '牛奶', storedDate: p.data.todayKey }], revision: 1 }
  })
  p.onLoad()
  await restore.mock.calls[0].result
  await refresh.mock.calls[0].result
  assert.equal(p.data.roomOffline, 'ROOM_NOT_FOUND')
  assert.equal(p.data.pendingRoomCode, savedMenu.code)
  assert.equal(p.data.canRecoverRoom, false)
  assert.equal(p.data.fridgeItems.length, 0)
  p.switchTab({ currentTarget: { dataset: { tab: 'fridge' } } })

  fridgeAvailable = true
  p.removeUnavailableRoom()
  await refresh.mock.calls.at(-1).result
  assert.equal(p.data.roomOffline, '')
  assert.equal(p.data.pendingRoomCode, '')
  assert.equal(p.data.displayMenuName, '我的晚餐')
  assert.equal(p.data.tab, 'fridge')
  assert.deepEqual(p.data.extraRooms, [])
  assert.equal(storage.get(p.storageKey).roomCode, '')
  assert.deepEqual(storage.get(p.storageKey).savedRooms, [])
  assert.deepEqual(p.data.fridgeItems.map(item => item.name), ['牛奶'])
  assert.equal(p.canEditFridge(), true)
  p.openTabAdd()
  assert.equal(p.data.editor, true)
  assert.equal(p.data.editorTarget, 'fridge')
  const index = readFileSync(join(__dirname, '../miniprogram/pages/index/index.wxml'), 'utf8')
  const fridge = readFileSync(join(__dirname, '../miniprogram/pages/index/fridge.wxml'), 'utf8')
  assert.match(index, /bindtap="removeUnavailableRoom"[^>]*>移除失效菜单/)
  assert.match(fridge, /roomOffline && !fridgeItems.length/)
})

test('the menu switcher keeps a missing entry on cancel and removes it on confirmation', async t => {
  const { p, storage, modals } = savedMenuPage(t, {})
  const restore = t.mock.method(p, 'restoreRoom')
  t.mock.method(rooms, 'getOwnedMenu', async () => null)
  t.mock.method(rooms, 'getFridge', async () => ({ items: [], revision: 1 }))
  t.mock.method(rooms, 'listMenus', async () => [savedMenu])
  p.onLoad()
  await restore.mock.calls[0].result
  p.openMenuSwitcher()
  assert.equal(p.data.menuSheet, true)
  const event = { currentTarget: { dataset: { code: savedMenu.code } } }
  await p.openSavedRoom(event)
  assert.equal(p.data.roomMessage, missingMenuMessage)
  assert.equal(modals[0].content, '该共享菜单已失效或已重置，是否从菜单列表移除？')
  modals[0].success({ confirm: false })
  assert.deepEqual(p.data.extraRooms, [savedMenu])
  assert.deepEqual(storage.get(p.storageKey).savedRooms, [savedMenu])
  assert.equal(p.data.roomOffline, '')

  await p.openSavedRoom(event)
  modals[1].success({ confirm: true })
  assert.deepEqual(p.data.extraRooms, [])
  assert.deepEqual(storage.get(p.storageKey).savedRooms, [])
  assert.equal(p.data.roomMessage, '')
  assert.equal(p.data.menuSheet, true)
})

test('a missing default room with an owner backup keeps the recovery action', async t => {
  const owner = { id: 'owner', name: '甲' }
  const room = {
    ...savedMenu, owned: true, accountMenu: true, independent: false,
    ownerId: owner.id, selfId: owner.id, members: [owner], dishes: [], recipes: [], dayMenus: {}, revision: 1
  }
  const { p, storage, modals } = savedMenuPage(t, { roomCode: room.code, accountCode: room.code, savedRooms: [room] })
  const fridge = { items: [], revision: 1 }
  storage.set('dinner-shared-owner-v1', { room, fridge })
  t.mock.method(rooms, 'getFridge', async () => fridge)
  t.mock.method(rooms, 'getOwnedMenu', async () => room)
  const restore = t.mock.method(p, 'restoreRoom')
  p.onLoad()
  await restore.mock.calls[0].result
  assert.equal(p.data.roomOffline, 'ROOM_NOT_FOUND')
  assert.equal(p.data.canRecoverRoom, true)

  p.removeUnavailableRoom()
  await p.openSavedRoom({ currentTarget: { dataset: { code: room.code } } })
  assert.equal(modals.length, 0)
  assert.equal(p.data.canRecoverRoom, true)
  const recovery = p.recoverSharedRoom()
  assert.equal(modals[0].confirmText, '恢复共享')
  modals[0].success({ confirm: true })
  await recovery
  assert.equal(p.data.roomOffline, '')
  assert.equal(p.data.room.code, room.code)
  assert.equal(p.data.room.owned, true)
})

test('the owner can switch from an independent menu to a missing default menu and recover its stock', async t => {
  const owner = { id: 'owner', name: '甲' }
  const { todayKey: day } = currentWeek()
  const dish = { id: 'dinner', title: '蒸蛋' }
  const room = {
    ...savedMenu, name: '默认主菜单', owned: true, accountMenu: true, independent: false,
    ownerId: owner.id, selfId: owner.id, members: [owner], dishes: [], dayMenus: { [day]: [dish] }, revision: 1
  }
  const independent = {
    ...room, code: 'BCDEFGHJ', name: '独立菜单', accountMenu: false, independent: true,
    dishes: [{ id: 'other', title: '炒饭' }], dayMenus: {}
  }
  const item = { name: '鸡蛋', amount: 3, unit: '个', storedDate: day, remark: '晚餐' }
  const { p, storage, modals } = savedMenuPage(t, {
    roomCode: independent.code, accountCode: room.code, savedRooms: [room, independent]
  }, independent)
  storage.set('dinner-shared-owner-v1', { room, fridge: { items: [item], revision: 2 } })
  t.mock.method(rooms, 'listMenus', async () => [independent])
  t.mock.method(rooms, 'getFridge', async () => ({ items: [], revision: 0 }))
  t.mock.method(rooms, 'getOwnedMenu', async () => null)
  const newOwner = { ...owner, id: 'restored-owner' }
  t.mock.method(rooms, 'createRoom', async ({ name, accountMenu, dayMenus }) => ({
    ...room, name, accountMenu, dayMenus, ownerId: newOwner.id, selfId: newOwner.id, members: [newOwner]
  }))
  const restoreStock = t.mock.method(rooms, 'changeFridge', async ({ added }) => ({ items: added, revision: 1 }))
  const restore = t.mock.method(p, 'restoreRoom')
  const fetchMenus = t.mock.method(p, 'fetchSavedMenus')
  p.onLoad()
  await restore.mock.calls[0].result
  assert.equal(p.data.room.code, independent.code)
  assert.equal(p.data.canRecoverRoom, false)
  assert.deepEqual(p.data.dishes.map(dish => dish.title), ['炒饭'])

  p.openMenuSwitcher()
  await fetchMenus.mock.calls[0].result
  assert.equal(p.data.menuSheet, true)
  assert.equal(p.data.mainRoom.code, room.code)
  await p.openPersonalMenu()
  assert.equal(p.data.menuSheet, false)
  assert.equal(p.data.room.code, room.code)
  assert.equal(p.data.roomOffline, 'ROOM_NOT_FOUND')
  assert.equal(p.data.canRecoverRoom, true)
  assert.deepEqual(p.data.dishes.map(dish => dish.title), ['蒸蛋'])
  assert.deepEqual(p.data.fridgeItems.map(item => item.name), ['鸡蛋'])
  assert.equal(modals.length, 0)

  const recovery = p.recoverSharedRoom()
  assert.equal(modals[0].confirmText, '恢复共享')
  modals[0].success({ confirm: true })
  await recovery
  assert.equal(p.data.roomOffline, '')
  assert.equal(p.data.canRecoverRoom, false)
  assert.equal(p.data.room.selfId, newOwner.id)
  assert.deepEqual(p.data.dishes.map(dish => dish.title), ['蒸蛋'])
  assert.deepEqual(p.data.fridgeItems.map(item => item.name), ['鸡蛋'])
  assert.deepEqual(restoreStock.mock.calls[0].arguments, [{ code: room.code, added: [item], initializeOnly: true }])
  assert.equal(p.canEditFridge(), true)
})

// Use the real action handler and temporary SQLite files. No application DB or network.
async function backend(t) {
  const cwd = join(__dirname, '../backend')
  const venv = join(cwd, '.venv/bin/python')
  const child = spawn(existsSync(venv) ? venv : 'python3', ['-Bu', '-c', `
import json, sys, tempfile
from app.collab_rooms import handle_collab_action
with tempfile.TemporaryDirectory() as root:
    for line in sys.stdin:
        db, user, payload = json.loads(line)
        print(json.dumps(handle_collab_action(root + '/' + db, user, payload)))
`], { cwd, stdio: ['pipe', 'pipe', 'inherit'] })
  const queue = []
  createInterface({ input: child.stdout }).on('line', line => queue.shift().resolve(JSON.parse(line)))
  const done = new Promise(resolve => child.on('close', () => {
    for (const q of queue) q.reject(new Error('Python backend unavailable'))
    resolve()
  }))
  t.after(() => { child.stdin.end(); return done })
  return (...args) => new Promise((resolve, reject) => {
    queue.push({ resolve, reject })
    child.stdin.write(JSON.stringify(args) + '\n')
  })
}

test('two phones share stock once, save local recognition, retry after a missing room and recover from a fresh DB', async t => {
  const send = await backend(t)
  const day = '2026-12-13'
  let db = 'original', user = 'owner', approve = true
  const store = { owner: new Map(), friend: new Map() }
  const writes = []
  global.wx = {
    showToast() {}, showModal: o => o.success({ confirm: approve }),
    setStorageSync: (k, v) => store[user].set(k, structuredClone(v)),
    getStorageSync: k => structuredClone(store[user].get(k)),
    removeStorageSync: k => store[user].delete(k),
    getFileSystemManager: () => ({ unlink() {} })
  }
  t.after(() => { delete global.wx })
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'collabRoom', payload => {
    writes.push(payload)
    return send(db, user, payload)
  })
  t.mock.method(media, 'hydratePhotoItems', items => items)
  const ref = 'collab-media://m_1234567890abcdef'
  let finishUpload
  const pendingUpload = new Promise(resolve => { finishUpload = resolve })
  const upload = t.mock.method(media, 'preparePhotoForSync', async (_, remote, options) => {
    await pendingUpload
    options.onAnalysis({ engine: 'mobileclip', ingredients: ['香蕉', '梨'] })
    return ref
  })
  t.mock.method(media, 'resolveMediaRef', async () => 'wxfile://usr/preview.png')
  const analyze = t.mock.method(api, 'analyzeCollabPhoto', async () => ({ ingredients: [] }))
  const local = t.mock.method(review, 'subject', async () => ({ name: '苹果', kind: '食物' }))
  const phone = who => {
    user = who
    const fridgeItems = (who === 'owner'
      ? '牛奶 豆浆 气泡水 生菜 白萝卜 老豆腐 鸡蛋 鸡腿肉 鸡胸肉 猪里脊 包子馒头 饺子 牛肋条 梅干菜饼' : '私人食材')
      .split(' ').map(name => ({ name, storedDate: day, amount: 2, unit: '个', photo: 'wxfile://store_private', remark: '早餐备注' }))
    return {
      ...page, active: true, roomVersion: 0, skippedIngredients: new Set(), storageKey: 'local',
      local: wx.getStorageSync('local') || { fridgeItems, dayMenus: { [day]: [{ id: 'd', title: '蒸蛋' }] }, dishes: [{ id: 'r', title: '煎蛋' }] },
      data: { ...structuredClone(page.data), tab: 'menu', signedIn: true, nickname: who, todayKey: day,
        menuDate: day, savedRooms: wx.getStorageSync('local')?.savedRooms || [] },
      applyDishes() {}, loadShoppingOffers() {}, startPolling() {},
      setData(changes) { Object.assign(this.data, changes) }
    }
  }
  const idle = async p => {
    while (p.fridgeRead) await new Promise(resolve => setTimeout(resolve, 1))
  }
  let a = phone('owner')
  a.local.dayMenus[day][0].photo = ref
  a.local.dishes[0].photo = ref
  a.local.fridgeItems[0].photo = ref
  await a.openCollabInviteSheet()
  assert.equal(a.data.mainRoom.memberCount, 1)
  assert.equal(a.data.menuCount, 1)
  assert.equal(a.data.fridgeItems.length, 14, a.data.roomMessage)
  const { code } = a.data.room
  const b = phone('friend')
  b.data.invite = code
  await b.previewInviteCode(code)
  await b.acceptInviteAndJoin()
  await idle(b)
  assert.equal(b.data.fridgeItems.length, 14)
  assert.equal(b.data.fridgeItems[0].remark, '早餐备注')
  assert.equal(b.data.room.owned, false)
  assert.equal(b.data.menuCount, 2)
  assert.equal(b.data.extraRooms[0].code, code)
  assert.equal(b.data.offerStock, false)
  assert.equal(b.local.fridgeItems[0].name, '私人食材')
  Object.assign(b.data, { editor: true, editorMode: 'camera', editorTarget: 'fridge', backendConfigured: true })
  b.changePhotoMode({ currentTarget: { dataset: { method: 'cloud' } } })
  const capture = b.captureImage(({ success }) => success('wxfile://tmp_test.jpg'))
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(b.data.fridgeCandidates[0].name, '苹果')
  assert.equal(b.data.fridgePhotoRef, '')
  const save = b.saveFridgeCapture()
  assert.equal(b.data.fridgeBusy, true)
  finishUpload()
  await Promise.all([capture, save])
  assert.equal(local.mock.callCount(), 1)
  assert.equal(upload.mock.callCount(), 1)
  assert.equal(analyze.mock.callCount(), 0)
  assert.equal(b.data.fridgeItems.length, 15, b.data.fridgeMessage)
  assert.deepEqual(writes.at(-1).added.map(row => row.name), ['苹果'])
  assert.equal(writes.at(-1).added[0].photo, ref)
  assert.doesNotMatch(JSON.stringify(writes), /wxfile|私人|data_base64/)
  user = 'owner'
  await a.refreshRoom()
  await a.refreshFridge()
  assert.equal(a.data.fridgeItems.length, 15)
  assert.ok(a.data.fridgeItems.some(item => item.name === '苹果' && item.photo === ref))
  assert.equal(a.local.fridgeItems.length, 14)
  assert.equal(a.data.mainRoom.memberCount, 2)
  assert.equal(a.data.menuCount, 1)
  db = 'empty'
  await a.refreshFridge()
  await a.refreshRoom()
  await a.fetchSavedMenus()
  assert.equal(a.data.room.code, code)
  assert.equal(a.data.savedRooms[0].code, code)
  assert.equal(a.canEditFridge(), false)
  assert.equal(a.data.fridgeItems.length, 15)
  user = 'friend'
  await b.refreshRoom()
  assert.equal(b.data.roomOffline, 'ROOM_NOT_FOUND')
  assert.equal(b.data.canRecoverRoom, false)
  db = 'original'
  await b.retryRoom()
  await idle(b)
  assert.equal(b.canEditFridge(), true)
  db = 'empty'
  a = phone('owner')
  await a.restoreRoom(a.local.roomCode)
  assert.equal(a.data.canRecoverRoom, true)
  assert.equal(a.data.fridgeItems.length, 15)
  approve = false
  await a.recoverSharedRoom()
  assert.equal(await rooms.getOwnedMenu(), null)
  approve = true
  await a.recoverSharedRoom()
  await idle(a)
  assert.equal(a.data.roomOffline, '')
  assert.equal(a.data.room.members.length, 1)
  assert.equal(a.data.room.dayMenus[day][0].title, '蒸蛋')
  assert.equal(a.data.room.recipes[0].title, '煎蛋')
  const recovery = writes.filter(data => data.action === 'create').at(-1)
  assert.equal(recovery.recipes[0].photo, ref)
  assert.equal(recovery.dayMenus[day][0].photo, ref)
  assert.equal(writes.filter(data => data.initializeOnly).at(-1).added.find(x => x.name === '牛奶').photo, ref)
  assert.equal(a.data.fridgeItems.find(x => x.name === '牛奶').remark, '早餐备注')
  assert.equal(a.data.fridgeItems.length, 15)
  assert.equal(a.data.room.code, code)
  const fresh = phone('friend')
  fresh.data.invite = code
  await fresh.joinRoom()
  await idle(fresh)
  assert.equal(fresh.data.fridgeItems.length, 15)
  user = 'owner'
  await a.deleteManagedMenu(code)
  assert.equal(a.data.room, null)
  assert.equal(a.data.fridgeItems.length, 14)
  user = 'friend'
  await fresh.refreshRoom()
  assert.equal(fresh.data.room, null)
  assert.equal(fresh.data.savedRooms.length, 0)
})

test('two members see replacements survive text updates and removals survive refresh across all three editors', async t => {
  const send = await backend(t)
  let user = 'owner'
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'collabRoom', payload => send('photos', user, payload))
  const date = '2026-12-13'
  const original = 'collab-media://m_0123456789abcdef'
  const replacement = 'collab-media://m_fedcba9876543210'
  const dish = { id: 'dish', title: '煎蛋', photo: original }
  const item = { name: '鸡蛋', amount: 3, unit: '个', storedDate: date }
  const { code } = await rooms.createRoom({
    hostName: '甲', name: '共享菜单', accountMenu: true,
    dayMenus: { [date]: [dish] }, recipes: [{ ...dish, id: 'recipe' }]
  })
  await rooms.changeFridge({ code, added: [{ ...item, photo: original }] })
  user = 'friend'
  await rooms.joinRoom({ code, name: '乙' })
  async function edit(patch) {
    const room = await rooms.getRoom(code)
    // Editors can still hold the preview reference they opened with.
    const update = ({ id, version, title }) => ({ id, version, title, photoRef: original, ...patch })
    await rooms.updateDish({ code, date, dish: update(room.dayMenus[date][0]) })
    await rooms.updateRecipe({ code, dish: update(room.recipes[0]) })
    await rooms.changeFridge({ code, updated: { originalName: item.name, item: { ...item, photoRef: original, ...patch } } })
  }
  async function refresh(expected) {
    const room = await rooms.getRoom(code)
    const stock = await rooms.getFridge({ code })
    // A cleared fridge entry may carry a generated ingredient icon on the wire.
    if (expected) assert.equal(stock.items[0].photo, expected)
    else {
      const [row] = page.fridgeDateData(date, stock.items).fridgeItems
      assert.ok(!row.photo && !row.photoRef)
    }
    for (const record of [room.dayMenus[date][0], room.recipes[0]]) {
      assert.equal(record.photo || '', expected)
    }
  }
  await edit({ photo: replacement })
  user = 'owner'
  await refresh(replacement)
  await edit({ remark: '早餐' })
  user = 'friend'
  await refresh(replacement)
  await edit({ photo: '' })
  user = 'owner'
  await refresh('')
})

test('cancelling or a concurrent edit during confirmation never writes stock', async t => {
  const shared = require('../miniprogram/utils/shared-stock')
  const room = { code: 'ABCDEFGH', ownerId: 'a', selfId: 'a', accountMenu: true }
  const items = [{ name: '黄瓜', storedDate: '2026-12-13' }]
  let approve = false
  let current = { revision: 0, items: [] }
  const edited = { revision: 1, items: [{ name: '白菜' }] }
  global.wx = { showModal(o) {
    if (approve) current = edited
    o.success({ confirm: approve })
  } }
  t.after(() => { delete global.wx })
  t.mock.method(rooms, 'getFridge', async () => current)
  t.mock.method(rooms, 'changeFridge', assert.fail)
  assert.equal(await shared.initialize(room, items), current)
  approve = true
  assert.equal(await shared.initialize(room, items), edited)
  assert.equal(await shared.initialize({ ...room, selfId: 'b' }, items), undefined)
  assert.equal(rooms.changeFridge.mock.callCount(), 0)
})

test('recreating the same code retains a failed fridge restore until a real update', t => {
  const shared = require('../miniprogram/utils/shared-stock')
  let value
  global.wx = { getStorageSync: () => value, setStorageSync: (_, v) => { value = structuredClone(v) } }
  t.after(() => { delete global.wx })
  const room = { code: 'ABCDEFGH', ownerId: 'a', selfId: 'a', accountMenu: true }
  const next = { ...room, ownerId: 'b', selfId: 'b' }
  const p = { data: {}, local: { accountCode: room.code, fridgeItems: [] } }
  shared.cache(p, room, { revision: 1, items: [{ name: '菠菜', storedDate: '2026-12-13', photo: 'wxfile://local' }] })
  shared.cache(p, next)
  shared.cache(p, next, { revision: 0, items: [] })
  assert.equal(shared.source(p, next)[0].name, '菠菜')
  assert.equal(shared.source(p, next)[0].photo, undefined)
  shared.cache(p, next, { revision: 2, items: [] })
  assert.deepEqual(shared.source(p, next), [])
})

test('stale debug URL cannot send collaboration or media to another backend', async t => {
  const paths = []
  global.wx = {
    getStorageSync: key => key === 'wanfan_api_base_url' ? 'https://example.org' : '',
    request: assert.fail,
    cloud: { callContainer(o) {
      paths.push(o.path)
      o.success({ statusCode: 200, data: { room: [] } })
    } }
  }
  t.after(() => { delete global.wx })
  await rooms.listMenus()
  await api.getCollabMedia('example')
  assert.deepEqual(paths, ['/api/v1/collab/room', '/api/v1/collab/media/example'])
  delete wx.cloud
  await assert.rejects(rooms.listMenus(), { code: 'ROOM_UNAVAILABLE' })
})

test('stock copies preserve valid user references and remarks, never hydrated paths or default icons', () => {
  const shared = require('../miniprogram/utils/shared-stock')
  const ref = 'collab-media://m_aabbccddaabbccdd'
  const storedDate = '2026-12-13'
  const items = [
    { name: '水果', photoRef: ref, photo: 'wxfile://usr/cache.png', remark: '冷藏' },
    { name: '鸡蛋', photo: ref, remark: '早餐' },
    { name: '番茄', photo: 'collab-media://ing_tomato' },
    { name: '牛奶', photo: 'collab-media://m_invalid' }
  ].map(item => ({ ...item, storedDate }))
  const result = shared.source({ local: { fridgeItems: items } }, { code: 'ABCDEFGH' })
  assert.deepEqual(result.map(item => item.photo), [ref, ref, undefined, undefined])
  assert.deepEqual(result.map(item => item.remark), ['冷藏', '早餐', undefined, undefined])
})

test('default, legacy and intentionally same-name menus have one stable switcher entry each', () => {
  const name = '我的菜单'
  const legacy = { name, code: 'AAAAAAAA', owned: true }
  const main = { ...legacy, code: 'BBBBBBBB', accountMenu: true, independent: false, memberCount: 1 }
  const extra = { ...main, code: 'CCCCCCCC', independent: true }
  const joined = { ...main, code: 'DDDDDDDD', owned: false, memberCount: 2 }
  const oldShared = { ...main, code: 'EEEEEEEE', accountMenu: false }
  const ambiguous = { ...legacy, code: 'FFFFFFFF' }
  assert.equal(rooms.menuCatalog([], name).menuCount, 1)
  assert.equal(rooms.menuCatalog([legacy], name).mainRoom.code, legacy.code)
  assert.equal(rooms.menuCatalog([extra], name).mainRoom, null)
  assert.equal(rooms.menuCatalog([oldShared], name, oldShared.code).mainRoom, null)
  assert.equal(rooms.menuCatalog([legacy], '另一个菜单', legacy.code).mainRoom, null)
  const unresolved = rooms.menuCatalog([legacy, ambiguous, oldShared], name)
  assert.equal(unresolved.mainRoom, null)
  assert.deepEqual(unresolved.extraRooms, [legacy, ambiguous, oldShared])
  const catalog = rooms.menuCatalog([legacy, extra, joined, main, oldShared, extra, joined], name, extra.code)
  assert.equal(catalog.menuCount, 5)
  assert.equal(catalog.mainRoom.code, main.code)
  assert.deepEqual(catalog.extraRooms, [legacy, extra, joined, oldShared])
  const template = name => readFileSync(join(__dirname, '../miniprogram/pages/index', name + '.wxml'), 'utf8')
  assert.equal(page.data.buildLabel, 'v2.5.0')
  assert.match(template('index'), /wx:for="{{extraRooms}}"/)
  assert.doesNotMatch(template('index'), /wx:for="{{savedRooms}}"/)
  assert.match(template('index'), /mainRoom.memberCount > 1/)
  assert.match(template('index'), /＋ 新建菜单/)
  assert.match(template('settings'), /menuCount \+ ' 个菜单/)
})

test('only confirmed default rooms change the account code on entry, restore and refresh', async t => {
  const owner = { id: 'self', name: '甲' }
  const base = {
    code: 'AAAAAAAA', selfId: owner.id, ownerId: owner.id, members: [owner], name: '甲的菜单',
    dishes: [], dayMenus: {}, recipes: [], accountMenu: true, revision: 1
  }
  const p = {
    ...page, active: true, roomVersion: 0, skippedIngredients: new Set(),
    local: { nickname: '甲' }, data: { ...structuredClone(page.data), signedIn: true, nickname: '甲' },
    setData(patch) { Object.assign(this.data, patch) },
    saveLocal(patch) { Object.assign(this.local, patch) },
    applyDishes() {}, resetFridge() {}, startPolling() {}
  }
  let response = base
  t.mock.method(rooms, 'getRoom', async () => response)
  t.mock.method(rooms, 'getOwnedMenu', async () => response)
  await p.enterRoom(async () => base)
  assert.equal(p.local.accountCode, undefined)
  response = { ...base, independent: true }
  await p.restoreRoom()
  assert.equal(p.local.accountCode, undefined)
  assert.equal(p.data.mainRoom, null)
  assert.equal(p.data.extraRooms[0].code, base.code)
  const main = { ...base, code: 'BBBBBBBB', independent: false }
  await p.enterRoom(async () => main)
  assert.equal(p.local.accountCode, main.code)
  await p.restoreRoom(base.code)
  assert.equal(p.local.accountCode, main.code)
  assert.equal(p.data.mainRoom.code, main.code)
  response = { ...base, accountMenu: false, independent: false }
  await p.refreshRoom()
  assert.equal(p.data.extraRooms[0].accountMenu, false)
  assert.equal(p.local.accountCode, main.code)
  const joined = { ...main, code: 'CCCCCCCC', selfId: 'other' }
  await p.enterRoom(async () => joined)
  assert.equal(p.local.accountCode, main.code)
  assert.equal(p.data.menuCount, 3)
  const oldShared = { ...response, owned: true }
  const independent = { ...main, code: 'DDDDDDDD', owned: true, independent: true }
  const list = [oldShared, independent, { ...joined, owned: false }]
  t.mock.method(rooms, 'listMenus', async () => list)
  p.local.accountCode = independent.code
  await p.fetchSavedMenus()
  assert.equal(p.local.accountCode, '')
  assert.equal(p.data.mainRoom, null)
  assert.equal(p.data.menuCount, 4)
  list.push({ ...main, owned: true })
  await p.fetchSavedMenus()
  assert.equal(p.local.accountCode, main.code)
  assert.equal(p.data.mainRoom.code, main.code)
  assert.equal(p.data.menuCount, 4)
})

test('one local default becomes the invitation room, only explicit creation adds a menu, deletion restores the default', async t => {
  const config = require('../miniprogram/config')
  const container = config.cloudContainer
  config.cloudContainer = null
  const storage = new Map()
  global.wx = {
    pageScrollTo() {}, showToast() {},
    setStorageSync: (key, value) => storage.set(key, structuredClone(value)),
    getStorageSync: key => structuredClone(storage.get(key)),
    removeStorageSync: key => storage.delete(key)
  }
  t.after(() => { config.cloudContainer = container; delete global.wx })
  const day = '2026-12-13'
  function phone() {
    const p = {
      ...page, active: false, roomVersion: 0, skippedIngredients: new Set(), storageKey: 'local',
      local: wx.getStorageSync('local') || { nickname: '甲', dishes: [], dayMenus: {}, fridgeItems: [] },
      data: { ...structuredClone(page.data), tab: 'menu', signedIn: true, todayKey: day, menuDate: day },
      applyDishes() {}, loadShoppingOffers() {}, startPolling() {},
      setData(changes) { Object.assign(this.data, changes) }
    }
    p.setData(p.workspaceData())
    return p
  }
  let p = phone()
  await p.restoreRoom()
  await p.fetchSavedMenus()
  assert.equal(p.data.menuCount, 1)
  assert.equal(p.data.mainRoom, null)
  assert.deepEqual(await rooms.listMenus(), [])
  await p.openMenuInvitation()
  const main = p.data.mainRoom
  assert.equal(main.name, '甲的菜单')
  assert.equal(main.memberCount, 1)
  assert.equal(main.independent, false)
  assert.equal(main.accountMenu, true)
  await p.openMenuInvitation()
  assert.equal(p.data.room.code, main.code)
  assert.deepEqual(await rooms.listMenus(), [main])
  assert.equal(p.data.menuCount, 1)
  p.openCreateMenuFromSwitcher()
  assert.equal(p.data.tab, 'settings')
  assert.equal(p.data.settingsPanel, 'createMenu')
  assert.equal((await rooms.listMenus()).length, 1)
  p.data.roomName = main.name
  await p.createManagedMenu()
  const independent = p.data.room
  assert.equal(independent.independent, true)
  assert.equal(p.data.menuCount, 2)
  assert.deepEqual(p.data.extraRooms.map(item => item.code), [independent.code])
  assert.equal(p.local.accountCode, main.code)
  await p.openMenuInvitation()
  assert.equal(p.data.room.code, independent.code)
  p = phone()
  await p.restoreRoom(p.local.roomCode)
  assert.equal(p.data.room.code, independent.code)
  assert.equal(p.data.mainRoom.code, main.code)
  assert.equal(p.data.menuCount, 2)
  await p.openPersonalMenu()
  assert.equal(p.data.room.code, main.code)
  await p.openSavedRoom({ currentTarget: { dataset: { code: independent.code } } })
  await p.deleteManagedMenu(independent.code)
  assert.equal(p.data.room.code, main.code)
  assert.equal(p.data.menuCount, 1)
  await p.deleteManagedMenu(main.code)
  assert.equal(p.data.room, null)
  assert.equal(p.data.mainRoom, null)
  assert.equal(p.data.menuCount, 1)
  assert.equal(p.local.accountCode, '')
  assert.deepEqual(await rooms.listMenus(), [])
  const joined = await rooms.joinRoom({ code: rooms.DEMO_INVITE, name: '甲' })
  await p.fetchSavedMenus()
  assert.equal(p.data.menuCount, 2)
  assert.equal(p.data.extraRooms[0].code, joined.code)
  assert.equal(p.data.extraRooms[0].memberCount, 2)
  assert.equal(p.data.extraRooms[0].owned, false)
})
