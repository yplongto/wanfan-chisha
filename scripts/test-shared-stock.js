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

test('only Settings has rename actions and camera has no network mode', () => {
  const template = name => readFileSync(join(__dirname, '../miniprogram/pages/index', name + '.wxml'), 'utf8')
  assert.doesNotMatch(template('index') + template('fridge'), /bindtap="openRenameSheet"|联网抠图|photoOnline|enhancePhoto|TABLE628/)
  assert.match(template('settings'), /renameTargets.*bindtap="openRenameSheet"/)
  assert.deepEqual([...page.data.renameTargets].sort(), ['fridge', 'menu', 'recipes'])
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
  t.mock.method(review, 'subject', async () => ({ name: '苹果', kind: '食物' }))
  const phone = who => {
    user = who
    const fridgeItems = (who === 'owner'
      ? '牛奶 豆浆 气泡水 生菜 白萝卜 老豆腐 鸡蛋 鸡腿肉 鸡胸肉 猪里脊 包子馒头 饺子 牛肋条 梅干菜饼' : '私人食材')
      .split(' ').map(name => ({ name, storedDate: day, amount: 2, unit: '个', photo: 'wxfile://store_private', remark: '私人备注' }))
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
  await a.openCollabInviteSheet()
  assert.equal(a.data.fridgeItems.length, 14, a.data.roomMessage)
  const { code } = a.data.room
  const b = phone('friend')
  b.data.invite = code
  await b.previewInviteCode(code)
  await b.acceptInviteAndJoin()
  await idle(b)
  assert.equal(b.data.fridgeItems.length, 14)
  assert.equal(b.data.room.owned, false)
  assert.equal(b.data.offerStock, false)
  assert.equal(b.local.fridgeItems[0].name, '私人食材')
  Object.assign(b.data, { editor: true, editorMode: 'camera', editorTarget: 'fridge' })
  await b.captureImage(({ success }) => success('wxfile://tmp_test.jpg'))
  b.useFridgeSubject()
  await b.persistFridgeCapture()
  assert.equal(b.data.fridgeItems.length, 15, b.data.fridgeMessage)
  assert.doesNotMatch(JSON.stringify(writes), /wxfile|私人|data_base64/)
  user = 'owner'
  await a.refreshRoom()
  await a.refreshFridge()
  assert.equal(a.data.fridgeItems.length, 15)
  assert.equal(a.local.fridgeItems.length, 14)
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
