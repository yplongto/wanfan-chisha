const test = require('node:test')
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const { createRequire } = require('node:module')
const { compileFunction } = require('node:vm')
const api = require('../miniprogram/utils/backend-client')
const media = require('../miniprogram/utils/media-sync')
const review = require('../miniprogram/utils/photo-review')
const rooms = require('../miniprogram/utils/room-client')
const nosh = require('../miniprogram/dishmodel/nosh-capture')
const { inventoryDisplay, isEdibleFridgeItem } = require('../miniprogram/utils/fridge')
const { deductFridgeStock } = require('../miniprogram/utils/shopping')
const delta = require('../miniprogram/utils/agent-delta')
const helper = require('../miniprogram/agent/helper')

const today = '2028-02-28'
const tomorrow = '2028-02-29'
const later = '2028-03-02'
const milk = { name: '牛奶', amount: 2, unit: '盒', storedDate: today }
const event = (dataset, value) => ({ currentTarget: { dataset }, detail: { value } })
const flush = () => new Promise(resolve => setImmediate(resolve))
function gate() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

// Exercise real CommonJS entry points with only the platform dependencies replaced.
function loadModule(path, dependencies) {
  const filename = require.resolve(path)
  const localRequire = createRequire(filename)
  const mod = { exports: {} }
  const load = (id, ...args) => Object.hasOwn(dependencies, id) ? dependencies[id](...args) : localRequire(id)
  compileFunction(readFileSync(filename, 'utf8'), ['require', 'module', 'exports'], { filename })(load, mod, mod.exports)
  return mod.exports
}

function storage(t) {
  const values = new Map()
  global.wx = {
    getStorageSync: key => structuredClone(values.get(key)),
    setStorageSync: (key, value) => values.set(key, structuredClone(value)),
    getFileSystemManager: () => ({ unlink() {} }), showToast() {}
  }
  t.after(() => { delete global.wx })
  return values
}

function offlineRooms(load) {
  return loadModule('../miniprogram/utils/room-client', {
    '../config': () => ({}), './backend-client': () => ({ isConfigured: () => false }),
    '../agent/local-room.js': load
  })
}

test('room client keeps all 30 exports and shares one lazy load across concurrent offline calls', async t => {
  storage(t)
  const pending = []
  const client = offlineRooms((ready, fail) => { pending.push({ ready, fail }) })
  const names = [
    'DEMO_INVITE', 'READ_ONLY', 'applyFridgeChange', 'extractInviteCode', 'isCloudEnabled', 'isRemoteEnabled',
    'confirmedMainRoom', 'menuCatalog', 'sharedDish', 'createRoom', 'createMenu', 'listMenus', 'renameMenu',
    'setMemberPermission', 'deleteMenu', 'previewRoom', 'joinRoom', 'getOwnedMenu', 'deleteAccount', 'getRoom',
    'getFridge', 'changeFridge', 'addDish', 'updateDish', 'addRecipe', 'updateRecipe', 'removeRecipe',
    'setPinned', 'applyPlan', 'removeDish'
  ]
  assert.deepEqual(Object.keys(client).sort(), names.slice().sort())
  assert.deepEqual(Object.keys(rooms).sort(), names.slice().sort())
  for (const key of names.slice(2)) assert.equal(typeof client[key], 'function', key)
  assert.equal(client.extractInviteCode(client.DEMO_INVITE), 'TABLE628')
  assert.equal(pending.length, 0)
  const first = client.listMenus(), second = client.getOwnedMenu()
  assert.equal(pending.length, 1)
  pending[0].fail(Error('offline package'))
  await Promise.all([assert.rejects(first, /offline package/), assert.rejects(second, /offline package/)])
  const retry = client.listMenus()
  assert.equal(pending.length, 2)
  pending[1].ready({})
  await assert.rejects(retry, /加载失败/)
  const create = client.createRoom({ accountMenu: true, name: '周末' })
  assert.equal(pending.length, 3)
  pending[2].ready(require('../miniprogram/agent/local-room'))
  const { code } = await create
  assert.equal((await client.getOwnedMenu()).code, code)
  assert.equal((await client.getRoom(code)).name, '周末')
  assert.deepEqual((await client.listMenus()).map(row => row.code), [code])
  const result = await client.changeFridge({ code, added: [{ ...milk, expiryDate: tomorrow }] })
  result.items[0].name = '不能写回缓存'
  const saved = await client.getFridge({ code })
  assert.deepEqual(saved.items, [{ ...milk, expiryDate: tomorrow }])
  assert.deepEqual(await client.getFridge({ code, knownRevision: saved.revision }), { unchanged: true, revision: 1 })
  assert.deepEqual((await client.getFridge({})).items, [])
  assert.equal(pending.length, 3)
})

test('a synchronous local package load also recovers from a thrown require', async t => {
  storage(t)
  let attempts = 0
  const client = offlineRooms(() => {
    if (++attempts === 1) throw Error('load failed')
    return require('../miniprogram/agent/local-room')
  })
  await assert.rejects(client.listMenus(), /load failed/)
  assert.deepEqual(await client.listMenus(), [])
  assert.equal(attempts, 2)
})

test('detected objects retain distinct identities, valid dates and boxes, with legacy ingredient fallback', () => {
  const rows = nosh.normalizeDetectedItems({ items: [
    { name: ' 西红柿 ', item_id: 'a', box: [20, 30, 240, 470], expiry_date: tomorrow,
      expiry_source: 'calculated', production_date: today, amount: 2, unit: '个' },
    { name: '番茄', itemId: 'a', box: [20, 30, 40, 300], expiryDate: '2027-02-29', productionDate: 'bad' },
    null, { name: 1 }, '  ', '鸡蛋'
  ], ingredients: ['不应回退'] })
  assert.deepEqual(rows.map(row => row.name), ['番茄', '番茄', '鸡蛋'])
  assert.equal(new Set(rows.map(row => row.itemId)).size, 3)
  assert.ok(rows.every(row => row.itemId))
  assert.equal(rows[0].itemId, 'a')
  assert.deepEqual(rows[0].box, [20, 30, 240, 470])
  assert.deepEqual([rows[0].expiryDate, rows[0].expirySource, rows[0].productionDate], [tomorrow, 'calculated', today])
  assert.deepEqual([rows[1].expiryDate, rows[1].productionDate, rows[1].box], ['', '', null])
  assert.equal(nosh.normalizeDetectedItems({ items: [], ingredients: [milk] })[0].name, milk.name)
  assert.equal(nosh.normalizeDetectedItems({ items: Array(50).fill('鸡蛋') }).length, 40)
  assert.deepEqual(nosh.normalizeDetectedItems(null), [])
})

test('aspectFit maps letterboxed anchors in both orientations, clamps edges and separates nearby tags', () => {
  const item = { itemId: 'a', name: '牛奶', amount: 2, unit: '盒', box: [100, 200, 300, 600] }
  const [wide] = nosh.layoutItemTags([item], 800, 400, 400, 400)
  const [tall] = nosh.layoutItemTags([{ ...item, expiryTag: '今天到期' }], 400, 800, 400, 400)
  assert.deepEqual([wide.left, wide.top, wide.sublabel], [20, 35, '2盒'])
  assert.deepEqual([tall.left, tall.top, tall.sublabel], [35, 20, '今天到期'])
  const tags = nosh.layoutItemTags([
    ...['a', 'b', 'c'].map(itemId => ({ ...item, itemId, box: [0, 0, 60, 80] })),
    { ...item, box: [940, 950, 1000, 1000] }, { ...item, box: null }
  ], 300, 300, 200, 200)
  assert.equal(tags.length, 4)
  assert.deepEqual(tags.map(tag => tag.left), [10, 10, 10, 90])
  assert.equal(tags[0].top, 10)
  assert.equal(tags[3].top, 90)
  for (const [index, tag] of tags.entries()) {
    assert.ok(tag.top >= 10 && tag.top <= 90)
    for (const other of tags.slice(0, index)) {
      assert.ok(Math.abs(other.left - tag.left) >= 32 || Math.abs(other.top - tag.top) >= 16)
    }
  }
  assert.deepEqual(nosh.layoutItemTags([item], 0, 1, 1, 1), [])
  assert.deepEqual(nosh.layoutItemTags([item], 1, 1, NaN, 1), [])
})

test('cutout requests serialize integer box coordinates only and reject malformed or unbound regions', () => {
  const valid = [0, 1, 40, 1000]
  for (const mode of ['recipe', 'fridge']) {
    const request = nosh.buildCutoutRequest('id', 'token', mode, [0.2, 1.2, 40.4, 999.8])
    assert.deepEqual(request, { media_id: 'id', source_token: 'token', mode: 'cutout', cutout_mode: mode, subject_box: valid })
    assert.ok(request.subject_box.every(Number.isInteger))
  }
  for (const box of [null, [], [1, 2, 3], [0, 0, 40, 40, 5], [0, , 60, 60], [0, '1', 80, 100],
    [NaN, 0, 100, 100], [0, 0, Infinity, 100], [-1, 0, 100, 100], [0, 100, 100, 1001],
    [0, 0, 39.9, 100], [0, 20, 100, 59], [600, 0, 200, 400]]) {
    assert.equal(nosh.buildCutoutRequest('id', 'token', 'recipe', box), null)
  }
  for (const args of [[' ', 'token', 'fridge'], ['id', '', 'recipe'], ['id', 'token', 'other']]) {
    assert.equal(nosh.buildCutoutRequest(...args, valid), null)
  }
})

test('expiry tags distinguish printed and estimated dates across leap day and the seven-day threshold', () => {
  for (const [day, label] of [['2028-02-30', ''], ['2028-02-27', '已过期'], [today, '今天到期'],
    [tomorrow, '剩1天'], ['2028-03-06', '剩7天'], ['2028-03-07', '03-07到期']]) {
    assert.equal(nosh.formatExpiryTag(day, 'printed', today), label)
  }
  for (const source of ['calculated', 'estimated', 'inferred', 'derived']) {
    assert.equal(nosh.formatExpiryTag(tomorrow, source, today), '剩1天 · 估算')
  }
})

function definition(path) {
  let page
  global.Page = value => { page = value }
  try { require(path) } finally { delete global.Page }
  return page
}
const home = definition('../miniprogram/pages/index/index')
const agent = definition('../miniprogram/agent/index')
function setData(patch, done) {
  for (const [key, value] of Object.entries(patch)) {
    const keys = key.replace(/\[(\d+)\]/g, '.$1').split('.')
    const last = keys.pop()
    keys.reduce((obj, k) => obj[k], this.data)[last] = value
  }
  done?.()
}

function editor(t, target = 'fridge') {
  storage(t)
  const p = {
    ...home, active: true, editorRoomCode: '', fridgeScope: {}, storageKey: 'test',
    local: { dishes: [], dayMenus: {}, fridgeItems: [] },
    data: { ...structuredClone(home.data), editor: true, editorTarget: target, editorMode: 'camera',
      todayKey: today, menuDate: today, fridgeStoredDate: today, fridgeStatus: 'ready', cloudReady: false,
      signedIn: true, backendConfigured: true, deviceOnly: false },
    setData, syncShoppingView() {}, warmupCamera: t.mock.fn(),
    saveLocal: t.mock.fn(changes => { Object.assign(p.local, changes); return true }),
    createSelectorQuery: () => ({
      select() { return this },
      boundingClientRect(cb) { cb({ width: 300, height: 300 }); return this },
      exec() {}
    })
  }
  t.after(() => p.releaseCapture())
  return p
}

const jpeg = 'data:image/jpeg;base64,/9j/AAAA'
const base = 'collab-media://m_1111111111111111'
const refined = 'collab-media://m_2222222222222222'
const single = 'collab-media://m_3333333333333333'
const uploadResult = { ref: base, media_id: base.slice(15), cutout: true, source_token: 'frame-token' }
const objects = [
  { item_id: 'milk', name: '牛奶', box: [50, 80, 450, 700], expiry_date: tomorrow, expiry_source: 'printed' },
  { item_id: 'egg', name: '鸡蛋', box: [500, 230, 900, 760], amount: 3, unit: '个', expiry_date: later }
]
const deepResult = { engine: 'openai_vision', items: objects, refined_ref: refined }
const paths = new Map([[base, 'fast.png'], [refined, 'refined.png'], [single, 'egg.png']])

// Hold responses at the transport boundary so the page, upload, timeout and error adapters all run.
function camera(t, target = 'fridge', local = null) {
  const p = editor(t, target)
  const requests = []
  wx.cloud = { callContainer: request => { requests.push(request) } }
  wx.getImageInfo = ({ success }) => success({ width: 600, height: 300 })
  const scan = t.mock.method(review, 'subject', async () => local)
  const download = t.mock.method(media, 'resolveMediaRef', async ref => paths.get(ref))
  const capture = () => p.captureImage(({ success }) => success(jpeg))
  const reply = (index, data, statusCode = 200) => requests[index].success({ statusCode, data })
  async function uploaded(text = '') {
    assert.equal(requests.length, 1)
    const upload = requests[0]
    assert.equal(upload.method, 'POST')
    assert.equal(upload.path, '/api/v1/collab/media')
    assert.deepEqual(upload.data, { mime: 'image/jpeg', data_base64: '/9j/AAAA', photo_flow: 2, remove_bg: true })
    reply(0, uploadResult)
    await flush()
    assert.equal(requests.length, 2)
    const deep = requests[1]
    assert.equal(deep.method, 'POST')
    assert.equal(deep.path, '/api/v1/collab/analyze-photo')
    assert.equal(deep.timeout, 22000)
    assert.deepEqual(deep.data, {
      media_id: uploadResult.media_id, source_token: uploadResult.source_token,
      mode: target === 'fridge' ? 'fridge' : 'recipe', text, refine_cutout: true
    })
  }
  return { p, requests, scan, download, capture, reply, uploaded }
}

test('the fast sticker is visible during deep analysis, then item dates, tags and refined media arrive together', async t => {
  const { p, capture, uploaded, reply, requests } = camera(t)
  p.data.fridgeText = '  豆腐  '
  const done = capture()
  await uploaded('豆腐')
  assert.equal(p.data.deepAnalyzing, true)
  assert.equal(p.data.cloudPhoto, true)
  assert.equal(p.data.fridgePhotoRef, base)
  assert.equal(p.data.fridgePhoto, 'fast.png')
  assert.deepEqual(p.data.fridgeCandidates, [])
  reply(1, deepResult)
  await done
  await flush()
  assert.equal(p.data.deepAnalyzing, false)
  assert.equal(p.data.fridgePhoto, 'refined.png')
  assert.equal(p.data.fridgePhotoRef, refined)
  assert.deepEqual(p.data.fridgeCandidates.map(i => [i.itemId, i.name, i.expiryDate, i.expiryTag]), [
    ['milk', '牛奶', tomorrow, '剩1天'], ['egg', '鸡蛋', later, '剩3天']
  ])
  assert.deepEqual(p.data.detectedTags.map(i => [i.itemId, i.selected, i.sublabel]), [
    ['milk', true, '剩1天'], ['egg', false, '剩3天']
  ])
  assert.equal(requests.length, 2)
})

test('displaySeq prevents a late fast sticker download from rolling back a refined photo', async t => {
  const { p, capture, uploaded, reply, download } = camera(t)
  const slow = gate()
  download.mock.mockImplementationOnce(() => slow.promise)
  const done = capture()
  await uploaded()
  assert.equal(p.data.fridgePhoto, jpeg)
  assert.equal(p.data.fridgePhotoRef, base)
  reply(1, deepResult)
  await done
  await flush()
  assert.deepEqual(download.mock.calls.map(c => c.arguments[0]), [base, refined])
  assert.equal(p.data.fridgePhoto, 'refined.png')
  const before = structuredClone(p.data)
  slow.resolve('late.png')
  await flush()
  assert.deepEqual(p.data, before)
  assert.equal(p.captureDraft.cloudPath, 'refined.png')
  assert.equal(p.captureDraft.ref, refined)
})

for (const target of ['recipes', 'fridge']) {
  test(target + ' local match does not suppress deep analysis or cause a second upload', async t => {
    const fridge = target === 'fridge'
    const local = fridge ? { name: '苹果', kind: '食物', source: 'grocery' }
      : { name: '番茄炒蛋', kind: '食物', source: 'dish', items: ['鸡蛋'] }
    const { p, capture, uploaded, reply, requests, scan } = camera(t, target, local)
    const done = capture()
    await flush()
    assert.equal(p.data.subject.name, local.name)
    assert.equal(p.data.processingPhoto, false)
    assert.equal(p.data.localPhoto, true)
    await uploaded()
    assert.equal(p.data.deepAnalyzing, true)
    reply(1, fridge ? deepResult : { engine: 'dish', ingredients: ['番茄'], refined_ref: refined })
    await done
    assert.equal(p.data.deepAnalyzing, false)
    if (fridge) assert.deepEqual(p.data.fridgeCandidates.map(i => i.name), ['牛奶', '鸡蛋'])
    else {
      assert.equal(p.data.subject.name, local.name)
      assert.deepEqual(p.data.dishPicks.map(i => i.name), ['鸡蛋', '番茄'])
      assert.equal(p.data.photoRef, refined)
      assert.equal(p.data.draft.title, '')
    }
    assert.equal(requests.length, 2)
    assert.equal(scan.mock.callCount(), 1)
  })
}

for (const finishInArea of [false, true]) {
  test('area selection defers upload paints and resumes only the original photo, deep finished=' + finishInArea, async t => {
    const { p, capture, uploaded, reply, requests } = camera(t, 'recipes')
    const done = capture()
    p.chooseDishArea()
    assert.equal(p.data.tablePhoto, true)
    await uploaded()
    const result = { ingredients: ['鸡蛋'], refined_ref: refined }
    if (finishInArea) { reply(1, result); await done }
    assert.equal(p.data.photoRef, '')
    assert.equal(p.data.photo, jpeg)
    assert.equal(p.data.fridgePhotoRef, '')
    assert.equal(p.data.deepAnalyzing, false)
    p.cancelChooseArea()
    assert.equal(p.data.tablePhoto, false)
    assert.equal(p.data.photoRef, finishInArea ? refined : base)
    if (!finishInArea) {
      assert.equal(p.data.deepAnalyzing, true)
      reply(1, result)
      await done
    }
    await flush()
    assert.equal(p.data.photoRef, refined)
    assert.equal(p.data.photo, 'refined.png')
    assert.equal(p.data.fridgePhotoRef, '')
    assert.equal(p.data.deepAnalyzing, false)
    assert.deepEqual(p.data.dishPicks.map(row => row.name), ['鸡蛋'])
    assert.equal(requests.length, 2)
  })
}

test('a removed photo cannot start deep analysis when its upload returns', async t => {
  const { p, capture, requests, reply, download } = camera(t)
  const done = capture()
  assert.equal(requests.length, 1)
  p.removePhoto()
  const before = structuredClone(p.data)
  reply(0, uploadResult)
  await done
  assert.deepEqual(p.data, before)
  assert.equal(requests.length, 1)
  assert.equal(download.mock.callCount(), 0)
})

test('a retake ignores the first analysis and its completion cannot end the second progress indicator', async t => {
  const { p, capture, uploaded, requests, reply, download } = camera(t)
  const first = capture()
  await uploaded()
  const second = capture()
  reply(2, { ref: single, source_token: 'second-frame', cutout: true })
  await flush()
  assert.equal(requests[3].data.source_token, 'second-frame')
  assert.equal(p.data.fridgePhotoRef, single)
  assert.equal(p.data.deepAnalyzing, true)
  const before = structuredClone(p.data)
  reply(1, deepResult)
  await first
  await flush()
  assert.deepEqual(p.data, before)
  assert.deepEqual(download.mock.calls.map(c => c.arguments[0]), [base, single])
  reply(3, { engine: 'openai_vision', items: ['苹果'] })
  await second
  assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), ['苹果'])
  assert.equal(p.data.deepAnalyzing, false)
  assert.equal(requests.length, 4)
})

test('a deep timeout at 22s keeps an uncut upload editable and ignores late refinement', async t => {
  const { p, capture, requests, reply } = camera(t, 'recipes')
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const done = capture()
  reply(0, { ...uploadResult, cutout: false })
  await flush()
  assert.equal(requests[1].timeout, 22000)
  t.mock.timers.tick(21999)
  await flush()
  assert.equal(p.data.deepAnalyzing, true)
  t.mock.timers.tick(1)
  await done
  assert.equal(p.data.deepAnalyzing, false)
  assert.equal(p.data.cloudPhoto, false)
  assert.equal(p.data.photoRef, base)
  assert.match(p.data.photoTiming, /手动填写.*照片已上传$/)
  assert.doesNotMatch(p.data.photoTiming, /抠图完成/)
  const before = structuredClone(p.data)
  reply(1, deepResult)
  await flush()
  assert.deepEqual(p.data, before)
  assert.equal(requests.length, 2)
})

test('a deep response after manual typing or erasure cannot repopulate the candidate list', async t => {
  const { p, capture, uploaded, reply } = camera(t)
  const done = capture()
  await uploaded()
  p.editFridgeText(event({}, '手写内容'))
  p.editFridgeText(event({}, ''))
  reply(1, deepResult)
  await done
  assert.equal(p.data.fridgeText, '')
  assert.deepEqual(p.data.fridgeCandidates, [])
  assert.equal(p.data.subject, null)
  assert.equal(p.data.deepAnalyzing, false)
})

test('saving freezes the selected rows and photo even if deep analysis finishes before the write', async t => {
  const { p, capture, uploaded, reply, download } = camera(t, 'fridge', { name: '苹果', kind: '食物' })
  const done = capture()
  await uploaded()
  const write = gate()
  const change = t.mock.method(p, 'changeFridge', () => write.promise)
  const save = p.saveFridgeCapture()
  await flush()
  assert.equal(p.captureDraft.saveFrozen, true)
  assert.equal(change.mock.callCount(), 1)
  const submitted = structuredClone(change.mock.calls[0].arguments[0])
  assert.deepEqual(submitted.added.map(row => [row.name, row.photo]), [['苹果', base]])
  reply(1, deepResult)
  await done
  await flush()
  assert.deepEqual(change.mock.calls[0].arguments[0], submitted)
  assert.equal(p.data.fridgePhotoRef, base)
  assert.equal(p.data.fridgePhoto, 'fast.png')
  assert.deepEqual(p.data.fridgeCandidates.map(i => i.name), ['苹果'])
  assert.deepEqual(p.data.detectedTags, [])
  assert.equal(download.mock.callCount(), 1)
  write.resolve(true)
  assert.equal(await save, true)
  assert.equal(change.mock.callCount(), 1)
})

async function taggedCamera(t) {
  const scene = camera(t)
  const { p, capture, uploaded, reply } = scene
  const done = capture()
  await uploaded()
  reply(1, deepResult)
  await done
  await flush()
  p.showOriginal()
  assert.equal(p.data.showFrameSource, true)
  assert.equal(p.data.fridgePhoto, jpeg)
  p.selectDetectedItem(event({ id: 'egg' }))
  assert.deepEqual(p.data.detectedTags.map(i => [i.itemId, i.selected]), [['milk', false], ['egg', true]])
  return scene
}

test('explicit cutout sends only the focused box and atomically saves the other item with its group photo', async t => {
  const { p, requests, reply } = await taggedCamera(t)
  assert.equal(requests.length, 2, 'selecting a bubble alone must not start a cutout')
  const cutting = p.cutoutDetectedItem()
  assert.equal(p.data.itemCutting, true)
  p.selectDetectedItem(event({ id: 'milk' }))
  await p.cutoutDetectedItem()
  await p.saveFridgeCapture()
  assert.equal(p.saveLocal.mock.callCount(), 0)
  assert.equal(requests.length, 3)
  assert.equal(requests[2].method, 'POST')
  assert.equal(requests[2].path, '/api/v1/collab/analyze-photo')
  assert.equal(requests[2].timeout, 22000)
  assert.deepEqual(requests[2].data, {
    media_id: uploadResult.media_id, source_token: uploadResult.source_token,
    mode: 'cutout', cutout_mode: 'fridge', subject_box: objects[1].box
  })
  reply(2, { ref: single, cutout: true })
  await cutting
  await flush()
  assert.equal(p.data.itemCutting, false)
  assert.equal(p.data.showFrameSource, false)
  assert.equal(p.data.fridgePhoto, 'egg.png')
  assert.equal(p.data.fridgePhotoRef, single)
  assert.deepEqual(p.data.fridgeCandidates.map(i => [i.itemId, i.photo]), [['milk', undefined], ['egg', single]])
  t.mock.method(media, 'hydratePhotoItems', rows => rows)
  await p.saveFridgeCapture()
  assert.equal(p.saveLocal.mock.callCount(), 1)
  assert.deepEqual(p.local.fridgeItems.map(i => [i.name, i.photo, i.expiryDate]), [
    ['牛奶', base, tomorrow], ['鸡蛋', single, later]
  ])
  assert.equal(requests.length, 3)
})

test('409 ORIGINAL_UNAVAILABLE retires the token and tags without losing editable rows or the last good photo', async t => {
  const { p, requests, reply } = await taggedCamera(t)
  const before = structuredClone(p.data.fridgeCandidates)
  const cutting = p.cutoutDetectedItem()
  reply(2, { detail: { code: 'ORIGINAL_UNAVAILABLE' } }, 409)
  await cutting
  assert.equal(p.data.itemCutting, false)
  assert.match(p.data.photoTiming, /原图已过期.*重拍.*手动/)
  assert.equal(p.captureDraft.sourceToken, '')
  assert.deepEqual(p.data.detectedTags, [])
  assert.deepEqual(p.data.fridgeCandidates, before)
  assert.equal(p.data.fridgePhotoRef, refined)
  await p.cutoutDetectedItem()
  assert.equal(requests.length, 3)
})

test('candidate expiry edits update only the matching bubble and survive persistence, including an explicit clear', async t => {
  const { p } = await taggedCamera(t)
  p.pickCandidateExpiry(event({ index: 1 }, '2028-02-30'))
  assert.equal(p.data.fridgeCandidates[1].expiryDate, later)
  p.pickCandidateExpiry(event({ index: 1 }, today))
  assert.equal(p.data.fridgeCandidates[1].expirySource, 'manual')
  assert.deepEqual(p.data.detectedTags.map(tag => tag.sublabel), ['剩1天', '今天到期'])
  p.clearCandidateExpiry(event({ index: 0 }))
  assert.equal(p.data.detectedTags[0].sublabel, '')
  assert.equal(p.data.fridgeCandidates[0].expiryDate, '')
  t.mock.method(media, 'hydratePhotoItems', rows => rows)
  await p.saveFridgeCapture()
  assert.deepEqual(p.local.fridgeItems.map(i => [i.name, i.expiryDate]), [['牛奶', undefined], ['鸡蛋', today]])
})

const yesterday = '2028-02-27'
test('expiry overrides storage age across leap day without persisting a computed review status', () => {
  for (const [expiryDate, status] of [[yesterday, 'review'], [today, 'priority'], [tomorrow, 'priority'],
    ['2028-03-01', 'priority'], [later, 'fresh']]) {
    const row = { ...milk, storedDate: '2028-01-01', expiryDate }
    const [display] = inventoryDisplay([row], today)
    assert.equal(display.status, status, expiryDate)
    assert.equal(display.freshness, status)
    assert.equal(display.rawStatus, '')
    assert.equal(display.shelfLabel, display.expiryLabel)
    assert.equal(isEdibleFridgeItem(row, today), expiryDate !== yesterday)
    assert.equal(isEdibleFridgeItem(display, today), expiryDate !== yesterday)
  }
  const [expired] = inventoryDisplay([{ ...milk, expiryDate: yesterday }], today)
  assert.match(expired.expiryLabel, /已过期 1 天/)
  const [fixed] = inventoryDisplay([{ ...expired, expiryDate: later }], today)
  assert.equal(fixed.status, 'fresh')
  assert.equal(fixed.rawStatus, '')
  assert.equal(isEdibleFridgeItem(fixed, today), true)
  for (const risk of [{ status: 'review' }, { remark: '已变质' }, { kind: '生活用品' }]) {
    const [unsafe] = inventoryDisplay([{ ...milk, ...risk, expiryDate: later }], today)
    assert.equal(unsafe.status, 'review')
    assert.equal(isEdibleFridgeItem(unsafe, today), false)
  }
})

function editMilk(p, expiryDate) {
  p.local.fridgeItems = [{ ...milk, expiryDate }]
  p.data.fridgeItems = inventoryDisplay(p.local.fridgeItems, today)
  p.editFridgeItem(event({ name: milk.name }))
  assert.equal(p.data.fridgeExpiryDate, expiryDate)
}

test('fridge editor corrects a computed expiry warning and persists a subsequent clear', async t => {
  const p = editor(t)
  editMilk(p, yesterday)
  p.pickFridgeExpiry(event({}, later))
  await p.saveFridgeCapture()
  assert.equal(p.data.editor, false)
  assert.equal(p.local.fridgeItems[0].expiryDate, later)
  assert.equal(p.local.fridgeItems[0].status, undefined)
  assert.equal(p.data.fridgeItems[0].status, 'fresh')
  assert.equal(p.data.fridgeItems[0].rawStatus, '')
  p.editFridgeItem(event({ name: milk.name }))
  p.clearFridgeExpiry()
  await p.saveFridgeCapture()
  assert.ok(!Object.hasOwn(p.local.fridgeItems[0], 'expiryDate'))
  assert.equal(p.data.fridgeItems[0].expiryLabel, '')
})

for (const conflicting of [false, true]) {
  test('three-way fridge edit handles a concurrent expiry change, same-field conflict=' + conflicting, async t => {
    const p = editor(t)
    editMilk(p, tomorrow)
    p.editFridgeRemark(event({}, '早餐用'))
    if (conflicting) p.clearFridgeExpiry()
    p.local.fridgeItems = [{ ...milk, expiryDate: later }]
    p.data.fridgeItems = inventoryDisplay(p.local.fridgeItems, today)
    await p.saveFridgeCapture()
    assert.equal(p.local.fridgeItems[0].expiryDate, later)
    if (conflicting) {
      assert.equal(p.data.editor, true)
      assert.match(p.data.fridgeMessage, /同一字段已被修改/)
      assert.equal(p.data.fridgeExpiryDate, '')
      assert.equal(p.saveLocal.mock.callCount(), 0)
    } else {
      assert.equal(p.data.editor, false)
      assert.equal(p.local.fridgeItems[0].remark, '早餐用')
    }
  })
}

test('expired stock cannot offset a purchase or mark it as available, including a mixed batch', () => {
  const stock = { ...milk, expiryDate: yesterday }
  const [missing] = deductFridgeStock([milk], [stock], today)
  assert.deepEqual([missing.amount, missing.inFridge, missing.stockCovered, missing.deducted], [2, false, false, ''])
  const [partial] = deductFridgeStock([milk], [stock, { ...milk, amount: 1, expiryDate: today }], today)
  assert.deepEqual([partial.amount, partial.inFridge, partial.stockCovered, partial.deducted], [1, true, false, '1盒'])
})

test('an expiry-only change invalidates in-flight planning and the next request carries the corrected date', async t => {
  const p = editor(t)
  p.data.editor = false
  p.data.fridgeItems = [{ ...milk, expiryDate: later }, { name: '鸡蛋', expiryDate: yesterday }]
  const first = gate()
  const result = { engine: 'openai_agent', dishes: [{ title: '牛奶燕麦', ingredients: [{ name: '牛奶' }] }] }
  t.mock.method(api, 'isConfigured', () => true)
  const plan = t.mock.method(api, 'agentPlan', async () => result)
  plan.mock.mockImplementationOnce(() => first.promise)
  const apply = t.mock.method(p, 'applyMenuPlan', async () => true)
  const pending = p.planForMenu({ fridgeMenu: true })
  assert.deepEqual(plan.mock.calls[0].arguments[0].fridge_items.map(i => [i.name, i.expiryDate]), [['牛奶', later]])
  p.data.fridgeItems[0].expiryDate = tomorrow
  first.resolve(result)
  await pending
  assert.equal(apply.mock.callCount(), 0)
  await p.planForMenu({ fridgeMenu: true })
  assert.equal(plan.mock.calls[1].arguments[0].fridge_items[0].expiryDate, tomorrow)
  assert.equal(apply.mock.callCount(), 1)
  assert.equal(apply.mock.calls[0].arguments[0][0].title, '牛奶燕麦')
})

test('agent dates survive aliases, card previews and context filtering while invalid or contradictory days are rejected', () => {
  const row = { ...milk, expiry_date: tomorrow }
  assert.deepEqual(helper.checkedFridgeItem(row), { ...milk, expiryDate: tomorrow })
  assert.ok(!Object.hasOwn(helper.checkedFridgeItem({ ...milk, expiry_date: null }), 'expiryDate'))
  assert.equal(helper.checkedFridgeItem({ ...milk, expiryDate: '' }).expiryDate, '')
  for (const invalid of [{ expiryDate: '2027-02-29' }, { expiry_date: '2028-3-2' },
    { expiry_date: later, expiryDate: tomorrow }, { expiryDate: 20280301 }]) {
    assert.throws(() => helper.checkedFridgeItem({ ...milk, ...invalid }), /到期日期无效/)
  }
  const card = helper.summarizeActionCard({ type: 'update_fridge', payload: {
    added: [row, { name: '鸡蛋', expiryDate: '' }]
  } })
  assert.match(card.previewRows[0].sub, /2028-02-29 到期/)
  assert.match(card.previewRows[1].sub, /清除到期日/)
  const ctx = helper.buildAgentContext({ todayKey: today, fridgeItems: [row, { name: '鸡蛋', expiry_date: yesterday }] })
  assert.deepEqual(ctx.rawFridgeItems.map(i => i.expiryDate), [tomorrow, yesterday])
  assert.deepEqual(ctx.fridgeItems.map(i => [i.name, i.expiryDate]), [['牛奶', tomorrow]])
})

test('local stock and agent deltas combine differing batches conservatively in either order', () => {
  for (const [oldDate, newDate] of [[tomorrow, later], [later, tomorrow], [tomorrow, tomorrow]]) {
    const previous = { ...milk, expiryDate: oldDate }
    const added = { name: milk.name, storedDate: today, expiryDate: newDate }
    for (const [result] of [
      rooms.applyFridgeChange([previous], { added: [added] }),
      delta.mergeLocalFridgeItems([previous], [{ name: milk.name, expiry_date: newDate }], [], today)
    ]) {
      assert.equal(result.expiryDate, tomorrow)
      assert.equal(result.status, oldDate === newDate ? undefined : 'review')
      assert.equal(result.amount, milk.amount)
      assert.equal(isEdibleFridgeItem(result, today), oldDate === newDate)
    }
  }
})

function chef(t, fridgeScope, rows) {
  const values = storage(t)
  t.mock.timers.enable({ apis: ['Date'], now: new Date(2028, 1, 28, 12).getTime() })
  const a = { ...agent, data: structuredClone(agent.data), setData }
  a.applyContext({ storageKey: 'test', sessionEpoch: delta.getSessionEpoch(), todayKey: today, menuDate: today,
    fridgeScope, fridgeItems: rows })
  async function confirm(id, added) {
    const msgId = a.appendMessage({ role: 'assistant', actions: [{ type: 'update_fridge', id, payload: { added } }] })
    await a.confirmAction(event({ msgId, cardIdx: 0 }))
    return a.data.messages.at(-1).actions[0]
  }
  return { a, values, confirm }
}

test('local agent confirmation queues the real expiry and replay keeps the earlier batch under review', async t => {
  const existing = [{ ...milk, expiryDate: later }]
  const { a, values, confirm } = chef(t, 'local', existing)
  const send = t.mock.method(api, 'agentApplyAction', async () => { throw Error('unexpected remote call') })
  const card = await confirm('local-date', [{ name: milk.name, expiry_date: tomorrow }])
  assert.equal(card.applied, true, card.error)
  assert.equal(send.mock.callCount(), 0)
  const queue = values.get(helper.AGENT_DELTA_KEY)
  assert.equal(queue.length, 1)
  assert.equal(queue[0].added[0].expiryDate, tomorrow)
  assert.deepEqual(a.ctx.rawFridgeItems.map(i => [i.expiryDate, i.status]), [[tomorrow, 'review']])
  assert.deepEqual(a.ctx.fridgeItems, [])
  const local = { fridgeItems: existing }
  const result = delta.applyAgentDeltaQueue(queue, {
    storageKey: 'test', sessionEpoch: delta.getSessionEpoch(), todayKey: today, local,
    saveLocal(changes) { Object.assign(local, changes); return true }
  })
  assert.deepEqual(result.remaining, [])
  assert.equal(result.fridgeChanged, true)
  assert.deepEqual(local.fridgeItems.map(i => [i.expiryDate, i.status]), [[tomorrow, 'review']])
})

test('agent cloud actions normalize the outgoing date, recover missing receipt dates and respect snapshot clears', async t => {
  const { a, confirm } = chef(t, 'personal_cloud', [])
  const send = t.mock.method(api, 'agentApplyAction', async () => ({
    ok: true, applied_to: 'personal_cloud', added: [{ name: '鸡蛋', expiry_date: later }],
    fridge: { revision: 2, items: [milk, { name: '鸡蛋', expiry_date: later }] }
  }))
  send.mock.mockImplementationOnce(async () => ({
    ok: true, applied_to: 'personal_cloud', added: [milk], fridge: { revision: 1, items: [milk] }
  }))
  const first = await confirm('cloud-date', [{ ...milk, expiry_date: tomorrow }])
  assert.equal(first.applied, true, first.error)
  assert.deepEqual(send.mock.calls[0].arguments[0].payload.added, [{ ...milk, expiryDate: tomorrow }])
  assert.equal(a.ctx.fridgeItems[0].expiryDate, tomorrow)
  const second = await confirm('cloud-snapshot', [{ name: '鸡蛋', expiryDate: later }])
  assert.equal(second.applied, true, second.error)
  assert.deepEqual(a.ctx.rawFridgeItems.map(i => [i.name, i.expiryDate]), [['牛奶', undefined], ['鸡蛋', later]])
  const invalid = await confirm('bad-date', [{ ...milk, expiryDate: '2028-02-30' }])
  assert.match(invalid.error, /到期日期无效/)
  assert.equal(send.mock.callCount(), 2)
})

// Run the public cloud function against an in-memory document only.
function menuRoom() {
  let stored
  const document = {
    get: async () => ({ data: structuredClone(stored) }),
    set: async ({ data }) => { stored = structuredClone(data) }
  }
  const db = {
    runTransaction: fn => fn(db),
    collection(name) {
      assert.equal(name, 'menu_fridges')
      return { doc: () => document }
    }
  }
  const cloud = { init() {}, database: () => db, getWXContext: () => ({ OPENID: 'test' }) }
  const { main } = loadModule('../cloudfunctions/menuRoom/index', { 'wx-server-sdk': () => cloud })
  return change => main(change?.action ? change : (change ? { action: 'changeFridge', ...change } : { action: 'getFridge' }))
}

test('menuRoom validates actual calendar dates and the supported range before any batch write', async () => {
  const call = menuRoom()
  for (const field of ['expiryDate', 'productionDate']) {
    for (const value of ['2027-02-29', '2028-04-31', '2028-2-28', '1999-12-31', '2100-01-01', 20280229]) {
      const bad = await call({ added: [milk, { ...milk, name: '鸡蛋', [field]: value }] })
      assert.equal(bad.code, 'INVALID_INPUT')
      assert.equal(bad.room, null)
    }
  }
  assert.deepEqual((await call()).room, { items: [], revision: 0 })
  const saved = await call({ added: [{ ...milk, productionDate: '2000-01-01', expiryDate: '2099-12-31' }] })
  assert.equal(saved.room.items[0].expiryDate, '2099-12-31')
  assert.equal(saved.room.items[0].productionDate, '2000-01-01')
})

test('menuRoom preserves missing dates, flags mixed batches, and distinguishes manual correction from clear', async () => {
  for (const [first, second] of [[later, tomorrow], [tomorrow, later]]) {
    const call = menuRoom()
    const add = item => call({ added: [{ name: milk.name, storedDate: today, ...item }] })
    const edit = item => call({ updated: { originalName: milk.name, item: { ...milk, ...item } } })
    await add({ ...milk, expiryDate: first, productionDate: yesterday })
    const mixed = (await add({ expiryDate: second })).room.items[0]
    assert.deepEqual([mixed.expiryDate, mixed.status, mixed.productionDate, mixed.amount], [tomorrow, 'review', yesterday, 2])
    const kept = (await edit({ remark: '早餐' })).room.items[0]
    assert.deepEqual([kept.expiryDate, kept.status], [tomorrow, 'review'])
    const fixed = (await edit({ expiryDate: later, status: 'verified' })).room.items[0]
    assert.deepEqual([fixed.expiryDate, fixed.status], [later, undefined])
    assert.equal((await edit({ expiryDate: '2028-02-31' })).code, 'INVALID_INPUT')
    assert.equal((await call()).room.items[0].expiryDate, later)
    await edit({ expiryDate: '' })
    assert.ok(!Object.hasOwn((await call()).room.items[0], 'expiryDate'))
  }
})

function fillCapture(p) {
  p.captureDraft = { path: jpeg, ref: base }
  p.setData({
    fridgeText: '鸡蛋 3 个', fridgeRemark: '早餐', fridgeStoredDate: yesterday, fridgeExpiryDate: later,
    fridgeCandidates: [{ ...milk, expiryDate: tomorrow }], fridgePhoto: 'fast.png', fridgePhotoRef: base,
    cameraDenied: true
  })
}

test('save and next commits only once, clears all inputs and reopens the fridge camera', async t => {
  const p = editor(t)
  t.mock.method(media, 'hydratePhotoItems', rows => rows)
  fillCapture(p)
  await Promise.all([p.saveAndNextFridgeCapture(), p.saveAndNextFridgeCapture()])
  assert.equal(p.saveLocal.mock.callCount(), 1)
  assert.deepEqual(p.local.fridgeItems.map(i => [i.name, i.amount, i.remark, i.photo, i.storedDate, i.expiryDate]), [
    ['牛奶', 2, '早餐', base, yesterday, tomorrow], ['鸡蛋', 3, '早餐', base, yesterday, later]
  ])
  assert.equal(p.captureDraft, null)
  assert.equal(p.data.editor, true)
  assert.equal(p.data.editorTarget, 'fridge')
  assert.equal(p.data.editorMode, 'camera')
  assert.equal(p.data.cameraDenied, false)
  assert.deepEqual(p.warmupCamera.mock.calls.map(c => c.arguments), [[false]])
  for (const key of ['fridgeText', 'fridgeRemark', 'fridgeExpiryDate', 'fridgePhoto', 'fridgePhotoRef']) {
    assert.equal(p.data[key], '', key)
  }
  assert.equal(p.data.fridgeStoredDate, today)
  assert.deepEqual(p.data.fridgeCandidates, [])
})

test('save and next preserves the complete draft on write failure and permits a retry', async t => {
  const p = editor(t)
  fillCapture(p)
  const draft = p.captureDraft
  const before = structuredClone(p.data)
  p.saveLocal.mock.mockImplementationOnce(() => false)
  await p.saveAndNextFridgeCapture()
  assert.equal(p.saveLocal.mock.callCount(), 1)
  assert.deepEqual(p.local.fridgeItems, [])
  assert.equal(p.captureDraft, draft)
  assert.equal(p.captureDraft.path, jpeg)
  assert.deepEqual(p.data, before)
  assert.equal(p.warmupCamera.mock.callCount(), 0)
  t.mock.method(media, 'hydratePhotoItems', rows => rows)
  await p.saveAndNextFridgeCapture()
  assert.equal(p.saveLocal.mock.callCount(), 2)
  assert.equal(p.local.fridgeItems.length, 2)
  assert.equal(p.warmupCamera.mock.callCount(), 1)
})

test('save and next cannot submit an edit or reopen the camera after a fridge scope change', async t => {
  const p = editor(t)
  editMilk(p, tomorrow)
  const pending = gate()
  const save = t.mock.method(p, 'saveFridgeCapture', () => pending.promise)
  await p.saveAndNextFridgeCapture()
  assert.equal(save.mock.callCount(), 0)
  p.data.editingFridgeName = ''
  const done = p.saveAndNextFridgeCapture()
  assert.equal(save.mock.callCount(), 1)
  p.fridgeScope = {}
  p.data.editor = false
  pending.resolve(true)
  await done
  assert.equal(p.data.editor, false)
  assert.equal(p.warmupCamera.mock.callCount(), 0)
})

test('audit M-1: batch scan with expiry_date:null preserves existing expired date and review exclusion', async t => {
  const existing = [{ ...milk, expiryDate: yesterday }]
  const { a, values, confirm } = chef(t, 'local', existing)
  t.mock.method(api, 'agentApplyAction', async () => { throw Error('unexpected remote call') })
  const card = await confirm('batch-null', [{ name: milk.name, amount: 1, unit: '盒', expiry_date: null }])
  assert.equal(card.applied, true, card.error)
  const queue = values.get(helper.AGENT_DELTA_KEY)
  assert.ok(!Object.hasOwn(queue[0].added[0], 'expiryDate'))
  const local = { fridgeItems: existing }
  delta.applyAgentDeltaQueue(queue, {
    storageKey: 'test', sessionEpoch: delta.getSessionEpoch(), todayKey: today, local,
    saveLocal(changes) { Object.assign(local, changes); return true }
  })
  assert.equal(local.fridgeItems[0].expiryDate, yesterday)
  assert.equal(isEdibleFridgeItem(local.fridgeItems[0], today), false)
  const [deducted] = deductFridgeStock([{ name: '牛奶', amount: 1, unit: '盒' }], local.fridgeItems, today)
  assert.equal(deducted.stockCovered, false)
})

test('audit M-2: typing item before photo preserves detected expiry while honoring manual quantity and explicit clear', async t => {
  const p = editor(t)
  t.mock.method(media, 'hydratePhotoItems', rows => rows)
  p.setData({ fridgeText: '牛奶 2盒', fridgePhoto: 'fast.png', fridgePhotoRef: base })
  const draft = p.captureDraft = {
    path: jpeg, ref: base, baseRef: base, nosh,
    detected: nosh.normalizeDetectedItems({ items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒', expiry_date: tomorrow, expiry_source: 'printed' },
      { item_id: 'it_1', name: '鸡蛋', amount: 6, unit: '个', expiry_date: later, expiry_source: 'printed' }
    ] }, 'c1:'),
    current: () => true
  }
  p.setData({ fridgeCandidates: [draft.detected[1]] })
  await p.saveFridgeCapture()
  const byName = new Map(p.local.fridgeItems.map(i => [i.name, i]))
  assert.equal(byName.get('牛奶').amount, 2)
  assert.equal(byName.get('牛奶').expiryDate, tomorrow)
  assert.equal(byName.get('鸡蛋').expiryDate, later)
})

test('audit M-3: replacing photo detaches prior candidate itemIds so new single-item cutout cannot bind wrong item', async t => {
  const p = editor(t)
  p.captureDraft = { path: jpeg, ref: base, baseRef: base, sessionPrefix: 'c1:', nosh, current: () => true }
  p.setData({
    fridgeCandidates: [
      { name: '牛奶', itemId: 'it_0', captureSession: 'c1:', box: [50, 80, 450, 700] },
      { name: '鸡蛋', itemId: 'it_1', captureSession: 'c1:', box: [500, 230, 900, 760] }
    ]
  })
  p.releaseCapture({ keepCandidates: true })
  assert.equal(p.data.fridgeCandidates.length, 2)
  assert.ok(p.data.fridgeCandidates.every(row => row.itemId === undefined && row.captureSession === undefined && row.box === undefined))
  // Photo 2 detects bread with item_id 'it_1' in session 'c2:'; cutoutItem must refuse to bind onto old egg!
  const draft2 = p.captureDraft = {
    path: jpeg, ref: base, baseRef: base, mediaId: 'm_photo2', sourceToken: 'tok2',
    sourceExpiresAt: Date.now() + 60000, sessionPrefix: 'c2:', nosh,
    objects: [{ itemId: 'it_1', captureSession: 'c2:', name: '面包', box: [500, 200, 900, 800] }],
    focusedItem: 'it_1', current: () => true, paint: fn => fn()
  }
  p.setData({ showFrameSource: true })
  const analyze = t.mock.method(api, 'analyzeCollabPhoto', async () => ({ refined_ref: 'collab-media://m_bread' }))
  await nosh.cutoutItem(p)
  assert.equal(analyze.mock.callCount(), 0)
  assert.equal(p.data.fridgeCandidates[1].photo, undefined)
  assert.match(p.data.photoTiming, /已不在候选中/)
})

test('audit M-4: ROOM_FORBIDDEN cancels in-flight recipe capture selection and blocks upload/deep analysis', async t => {
  const p = editor(t, 'menu')
  p.roomVersion = 3
  p.skippedIngredients = new Set()
  p.cancelPlan = () => {}
  p.applyDishes = () => {}
  p.activeMenuDishes = () => []
  p.setData({
    room: { code: 'ROOM1234', name: '共享菜单', canEdit: true, selfId: 'u1', revision: 1 },
    backendConfigured: true
  })
  let resolvePhoto
  p.selectImage = ({ success }) => { resolvePhoto = success }
  const upload = t.mock.method(media, 'preparePhotoForSync', async () => 'collab-media://m_should_not_upload')
  const analyze = t.mock.method(api, 'analyzeCollabPhoto', async () => ({}))
  p.choosePhoto(['camera'])
  assert.ok(p.captureSelection)
  // Background poll fails with ROOM_FORBIDDEN -> clearActiveRoom runs before shutter callback arrives.
  p.clearActiveRoom()
  assert.equal(p.captureSelection, null)
  resolvePhoto('/tmp/stale-recipe.jpg')
  await flush()
  assert.equal(upload.mock.callCount(), 0)
  assert.equal(analyze.mock.callCount(), 0)
  assert.equal(p.captureDraft, null)
})

test('audit B-7 JS: menuRoom and local merge never adopt newer production batch expiry onto older unknown batch', async () => {
  const oldBeef = { name: '牛肉', amount: 500, unit: '克', storedDate: yesterday, productionDate: '2028-02-01' }
  const newBeef = { name: '牛肉', amount: null, unit: '', storedDate: today, productionDate: '2028-02-25', expiryDate: later }
  const [localMerged] = delta.mergeLocalFridgeItems([oldBeef], [newBeef], [], today)
  assert.equal(localMerged.amount, 500)
  assert.equal(localMerged.productionDate, '2028-02-01')
  assert.equal(localMerged.expiryDate, undefined)
  assert.equal(localMerged.status, 'review')

  const call = menuRoom()
  await call({ added: [oldBeef] })
  const merged = (await call({ added: [newBeef] })).room.items[0]
  assert.equal(merged.amount, 500)
  assert.equal(merged.productionDate, '2028-02-01')
  assert.equal(merged.expiryDate, undefined)
  assert.equal(merged.status, 'review')

  // Reverse order (R2-B7): newer prod w/ expiry first, older prod without expiry second must ALSO drop newer expiry!
  const [localRev] = delta.mergeLocalFridgeItems([newBeef], [oldBeef], [], today)
  assert.equal(localRev.productionDate, '2028-02-01')
  assert.equal(localRev.expiryDate, undefined)
  assert.equal(localRev.status, 'review')
  const callRev = menuRoom()
  await callRev({ added: [newBeef] })
  const cloudRev = (await callRev({ added: [oldBeef] })).room.items[0]
  assert.equal(cloudRev.productionDate, '2028-02-01')
  assert.equal(cloudRev.expiryDate, undefined)
  assert.equal(cloudRev.status, 'review')
})

test('audit R2-M1/M2/M3: local candidate, same-photo dual batches and room-client serialization preserve safety', async t => {
  // R2-M1 + R2-M2: typed milk + dateless local candidate + cloud dual boxes (one today, one undetected) keeps today's expiry!
  const p = editor(t)
  t.mock.method(media, 'hydratePhotoItems', rows => rows)
  p.setData({ fridgeText: '牛奶 2盒', fridgePhoto: 'fast.png', fridgePhotoRef: base, fridgeCandidates: [{ name: '牛奶' }] })
  p.captureDraft = {
    path: jpeg, ref: base, baseRef: base, nosh,
    detected: nosh.normalizeDetectedItems({ items: [
      { item_id: 'it_0', name: '牛奶', expiry_date: today, expiry_source: 'printed' },
      { item_id: 'it_1', name: '牛奶', expiry_date: null }
    ] }, 'c1:'),
    current: () => true
  }
  await p.saveFridgeCapture()
  const savedMilk = p.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(savedMilk.amount, 2)
  assert.equal(savedMilk.expiryDate, today)
  assert.equal(isEdibleFridgeItem(savedMilk, tomorrow), false)

  // R2-M2 part 2: mixed production batches in same photo never leak dropped newer expiry back!
  const p2 = editor(t)
  t.mock.method(media, 'hydratePhotoItems', rows => rows)
  p2.setData({ fridgeText: '牛肉', fridgePhoto: 'fast.png', fridgePhotoRef: base })
  p2.captureDraft = {
    path: jpeg, ref: base, baseRef: base, nosh,
    detected: nosh.normalizeDetectedItems({ items: [
      { item_id: 'it_0', name: '牛肉', production_date: '2028-02-01', expiry_date: null },
      { item_id: 'it_1', name: '牛肉', production_date: '2028-02-25', expiry_date: later }
    ] }, 'c2:'),
    current: () => true
  }
  await p2.saveFridgeCapture()
  const savedBeef = p2.local.fridgeItems.find(i => i.name === '牛肉')
  assert.equal(savedBeef.productionDate, '2028-02-01')
  assert.equal(savedBeef.expiryDate, undefined)
  assert.equal(savedBeef.status, 'review')

  // R2-M3: room-client forwards productionDate and expirySource to remote room/cloud function.
  const sent = []
  const remoteClient = loadModule('../miniprogram/utils/room-client', {
    '../config': () => ({}),
    './backend-client': () => ({
      isConfigured: () => true,
      collabRoom: payload => { sent.push(payload); return Promise.resolve({ room: { items: [], revision: 1 } }) }
    })
  })
  await remoteClient.changeFridge({
    added: [{ name: '牛肉', amount: 1, unit: '斤', storedDate: today, productionDate: '2028-02-01', expiryDate: later, expirySource: 'calculated' }]
  })
  assert.equal(sent[0].added[0].productionDate, '2028-02-01')
  assert.equal(sent[0].added[0].expirySource, 'calculated')

  // R2-B8 local fridge.js: calculated expiry still enforces storage-age review!
  assert.equal(isEdibleFridgeItem({
    name: '鸡胸肉', storedDate: '2028-02-18', expiryDate: later, expirySource: 'calculated'
  }, today), false)
})

test('audit R2-M4/M5/M6: receipt never revives dropped mixed-batch expiry, hidden/edit poll & analyzeDishPhoto enforce eviction', async t => {
  // R2-M4: authoritative backend review/mixed-batch snapshot omitting expiryDate must NOT get source expiry re-injected!
  const { a, confirm } = chef(t, 'personal_cloud', [])
  t.mock.method(api, 'agentApplyAction', async () => ({
    ok: true, applied_to: 'personal_cloud',
    added: [{ name: '牛肉', productionDate: '2028-02-01', status: 'review' }],
    fridge: { revision: 2, items: [{ name: '牛肉', amount: 500, unit: '克', storedDate: yesterday, productionDate: '2028-02-01', status: 'review' }] }
  }))
  const card = await confirm('mixed-batch-drop', [{
    name: '牛肉', production_date: '2028-02-25', expiry_date: later
  }])
  assert.equal(card.applied, true, card.error)
  assert.equal(a.ctx.rawFridgeItems[0].expiryDate, undefined)
  assert.equal(a.ctx.rawFridgeItems[0].status, 'review')

  // R2-M5 + R2-M6: hidden poll ROOM_FORBIDDEN (even on saveLocal failure) closes room editor, clears photoRef & blocks analyzeDishPhoto!
  const p = editor(t, 'menu')
  p.roomVersion = 5
  p.active = false
  p.skippedIngredients = new Set()
  p.cancelPlan = () => {}
  p.applyDishes = () => {}
  p.activeMenuDishes = () => []
  p.saveLocal.mock.mockImplementation(() => false)
  p.setData({
    room: { code: 'ROOM9999', name: '共享菜单', canEdit: true, selfId: 'u1', revision: 1, members: [{ id: 'u1', name: '我', canEdit: true }] },
    savedRooms: [{ code: 'ROOM9999', name: '共享菜单' }],
    photo: 'local.jpg', photoRef: base, backendConfigured: true
  })
  const analyzeMock = t.mock.method(api, 'analyzeCollabPhoto', async () => ({ subject: { name: '番茄炒蛋', kind: '食物' } }))
  p.roomFailure('ROOM9999', Object.assign(new Error('无权限'), { code: 'ROOM_FORBIDDEN' }))
  assert.equal(p.data.room, null)
  assert.equal(p.data.editor, false)
  assert.equal(p.data.photoRef, '')
  await p.analyzeDishPhoto()
  assert.equal(analyzeMock.mock.callCount(), 0)
})

test('audit R3-M1..M5: shared copy, edit category retention, pre-upload edit check, fridge ROOM_FORBIDDEN & ROOM_NOT_FOUND', async t => {
  // R3-M1: shared-stock source()/stockOf preserves productionDate and expirySource.
  const sharedStock = require('../miniprogram/utils/shared-stock')
  const [copied] = sharedStock.source({ local: {} }, { code: 'COPY1234' }, [{
    name: '鸡胸肉', amount: 300, unit: '克', storedDate: '2028-02-18',
    productionDate: '2028-02-18', expiryDate: later, expirySource: 'calculated', category: '肉禽'
  }])
  assert.equal(copied.productionDate, '2028-02-18')
  assert.equal(copied.expirySource, 'calculated')
  assert.equal(isEdibleFridgeItem(copied, today), false)

  // R3-M2: local edit preserves category so calculated storage-age review stays active!
  const p = editor(t)
  p.local.fridgeItems = [{
    name: '鲜牛乳', amount: 1, unit: '瓶', storedDate: '2028-02-18',
    expiryDate: later, expirySource: 'calculated', category: '蛋奶豆品'
  }]
  p.data.fridgeItems = inventoryDisplay(p.local.fridgeItems, today)
  assert.equal(isEdibleFridgeItem(p.local.fridgeItems[0], today), false)
  p.editFridgeItem(event({ name: '鲜牛乳' }))
  p.editFridgeRemark(event({}, '冷藏'))
  await p.saveFridgeCapture()
  assert.equal(p.local.fridgeItems[0].category, '蛋奶豆品')
  assert.equal(p.local.fridgeItems[0].expirySource, 'calculated')
  assert.equal(isEdibleFridgeItem(p.local.fridgeItems[0], today), false)

  // R3-M3 + R3-M5: pre-upload verifySharedEdit catches revoked canEdit & ROOM_NOT_FOUND clears capture/photoRef!
  const p2 = editor(t, 'menu')
  t.after(() => p2.stopPolling())
  p2.roomVersion = 7
  p2.skippedIngredients = new Set()
  p2.cancelPlan = () => {}
  p2.applyDishes = () => {}
  p2.activeMenuDishes = () => []
  p2.setData({
    room: { code: 'ROOM8888', name: '共享菜单', owned: false, canEdit: true, selfId: 'u1', revision: 1, members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: true }] },
    backendConfigured: true
  })
  t.mock.method(rooms, 'isRemoteEnabled', () => true)
  t.mock.method(rooms, 'getRoom', async () => ({
    code: 'ROOM8888', name: '共享菜单', canEdit: false, selfId: 'u1', revision: 2, dishes: [],
    members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: false }]
  }))
  const upMock = t.mock.method(media, 'preparePhotoForSync', async () => 'collab-media://m_blocked')
  p2.captureDraft = { path: jpeg, ref: '', current: () => true }
  await p2.cutoutCapture(jpeg)
  assert.equal(upMock.mock.callCount(), 0)
  assert.equal(p2.data.room.canEdit, false)
  assert.equal(p2.captureDraft, null)

  // R3-M5: ROOM_NOT_FOUND cancels active captureSelection and clears photoRef.
  const p3 = editor(t, 'fridge')
  p3.roomVersion = 2
  p3.setData({
    room: { code: 'ROOM7777', name: '共享菜单', canEdit: true, selfId: 'u1', revision: 1 },
    fridgePhoto: 'local.jpg', fridgePhotoRef: base
  })
  p3.captureSelection = { started: Date.now() }
  p3.roomFailure('ROOM7777', Object.assign(new Error('菜单不存在'), { code: 'ROOM_NOT_FOUND' }))
  assert.equal(p3.captureSelection, null)
  assert.equal(p3.data.fridgePhotoRef, '')
  assert.equal(p3.data.roomOffline, 'ROOM_NOT_FOUND')
})

test('audit R4-M1..M5: A5和牛 remark edit, mid-upload revoke, conflict->ROOM_FORBIDDEN, busy unlock, stale room A isolation', async t => {
  // R4-M1: "A5和牛" without quantity keeps name & category on remark edit so calculated age protection stays active!
  const p = editor(t)
  p.local.fridgeItems = [{
    name: 'A5和牛', amount: null, unit: '', storedDate: '2028-02-18',
    expiryDate: later, expirySource: 'calculated', category: '肉禽'
  }]
  p.data.fridgeItems = inventoryDisplay(p.local.fridgeItems, today)
  p.editFridgeItem(event({ name: 'A5和牛' }))
  p.editFridgeRemark(event({}, '解冻'))
  await p.saveFridgeCapture()
  assert.equal(p.local.fridgeItems[0].name, 'A5和牛')
  assert.equal(p.local.fridgeItems[0].category, '肉禽')
  assert.equal(isEdibleFridgeItem(p.local.fridgeItems[0], today), false)

  // R4-M1b: "A5和牛" with quantity also preserves name, quantity & category on remark edit!
  p.local.fridgeItems = [{
    name: 'A5和牛', amount: 200, unit: 'g', storedDate: '2028-02-18',
    expiryDate: later, expirySource: 'calculated', category: '肉禽'
  }]
  p.data.fridgeItems = inventoryDisplay(p.local.fridgeItems, today)
  p.editFridgeItem(event({ name: 'A5和牛' }))
  p.editFridgeRemark(event({}, '冷藏'))
  await p.saveFridgeCapture()
  assert.equal(p.local.fridgeItems[0].name, 'A5和牛')
  assert.equal(p.local.fridgeItems[0].amount, 200)
  assert.equal(p.local.fridgeItems[0].unit, 'g')
  assert.equal(p.local.fridgeItems[0].category, '肉禽')
  assert.equal(isEdibleFridgeItem(p.local.fridgeItems[0], today), false)

  // R4-M2: permission revoked during photo upload blocks onUploaded deep analyze!
  const pMid = editor(t, 'fridge')
  t.after(() => pMid.stopPolling())
  pMid.roomVersion = 3
  pMid.skippedIngredients = new Set()
  pMid.cancelPlan = () => {}
  pMid.applyDishes = () => {}
  pMid.activeMenuDishes = () => []
  pMid.setData({
    room: { code: 'ROOMMID1', name: '共享菜单', owned: false, canEdit: true, selfId: 'u1', revision: 1,
      members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: true }], memberCount: 2 },
    backendConfigured: true
  })
  t.mock.method(rooms, 'isRemoteEnabled', () => true)
  let roomChecks = 0
  t.mock.method(rooms, 'getRoom', async () => {
    roomChecks += 1
    return roomChecks === 1
      ? { unchanged: true }
      : { code: 'ROOMMID1', name: '共享菜单', canEdit: false, selfId: 'u1', revision: 2, dishes: [],
        members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: false }] }
  })
  const deepMock = t.mock.method(api, 'analyzeCollabPhoto', async () => ({ items: [{ name: '番茄' }] }))
  t.mock.method(media, 'preparePhotoForSync', async (_photo, _rm, opts) => {
    opts.onUploaded({ ref: base, mediaId: 'm_mid1', sourceToken: 'tok_mid1', cutout: true })
    return base
  })
  t.mock.method(media, 'resolveMediaRef', async () => jpeg)
  pMid.captureDraft = { path: jpeg, ref: '', current: () => true }
  await pMid.cutoutCapture(jpeg)
  await new Promise(r => setImmediate(r))
  assert.equal(roomChecks, 2)
  assert.equal(deepMock.mock.callCount(), 0)
  assert.equal(pMid.captureDraft, null)

  // R4-M3: FRIDGE_CONFLICT -> forced refreshFridge(true) -> ROOM_FORBIDDEN clears room & captureDraft!
  const pConf = editor(t, 'fridge')
  t.after(() => pConf.stopPolling())
  pConf.roomVersion = 4
  pConf.skippedIngredients = new Set()
  pConf.cancelPlan = () => {}
  pConf.applyDishes = () => {}
  pConf.activeMenuDishes = () => []
  pConf.setData({
    signedIn: true, cloudReady: true, fridgeStatus: 'ready',
    room: { code: 'ROOMCNF1', name: '共享菜单', owned: false, canEdit: true, selfId: 'u1', revision: 1,
      members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: true }], memberCount: 2 },
    savedRooms: [{ code: 'ROOMCNF1', name: '共享菜单' }],
    fridgePhoto: 'local.jpg', fridgePhotoRef: base,
    detectedTags: [{ itemId: 'i1', label: '鸡蛋', selected: true }]
  })
  pConf.captureDraft = { path: jpeg, ref: base, mediaId: 'm_cnf', sourceToken: 'tok_cnf', objects: [{ itemId: 'i1', name: '鸡蛋', box: [0, 0, 500, 500] }], focusedItem: 'i1', current: () => true }
  t.mock.method(rooms, 'changeFridge', async () => { throw Object.assign(new Error('conflict'), { code: 'FRIDGE_CONFLICT' }) })
  t.mock.method(rooms, 'getFridge', async () => { throw Object.assign(new Error('forbidden'), { code: 'ROOM_FORBIDDEN' }) })
  const savedConf = await pConf.changeFridge({ added: [{ name: '鸡蛋' }] }, 1)
  assert.equal(savedConf, false)
  assert.equal(pConf.data.room, null)
  assert.equal(pConf.captureDraft, null)
  assert.deepEqual(pConf.data.detectedTags, [])

  // R4-M5: late ROOM_NOT_FOUND from room A never cancels or dirties active room B or personal menu!
  const pSwitch = editor(t, 'menu')
  pSwitch.roomVersion = 10
  pSwitch.setData({
    room: { code: 'ROOMBBBB', name: '新菜单B', canEdit: true, selfId: 'u1', revision: 1 },
    roomOffline: '', pendingRoomCode: ''
  })
  pSwitch.captureSelection = { started: Date.now() }
  pSwitch.roomFailure('ROOMAAAA', Object.assign(new Error('旧房间不存在'), { code: 'ROOM_NOT_FOUND' }))
  assert.ok(pSwitch.captureSelection)
  assert.equal(pSwitch.data.room.code, 'ROOMBBBB')
  assert.equal(pSwitch.data.roomOffline, '')
  assert.equal(pSwitch.data.pendingRoomCode, '')
  pSwitch.setData({ room: null, pendingRoomCode: '', roomOffline: '' })
  pSwitch.roomFailure('ROOMAAAA', Object.assign(new Error('旧房间不存在'), { code: 'ROOM_NOT_FOUND' }))
  assert.equal(pSwitch.data.roomOffline, '')
  assert.equal(pSwitch.data.pendingRoomCode, '')

  // R4-M4: releaseCapture mid-save never leaves fridgeBusy deadlocked at true!
  const pBusy = editor(t, 'fridge')
  pBusy.setData({ fridgeBusy: true, fridgePhoto: 'local.jpg', fridgePhotoRef: base })
  pBusy.captureDraft = { path: jpeg, ref: base }
  pBusy.releaseCapture()
  assert.equal(pBusy.data.fridgeBusy, false)
})

test('audit R5-M1..M3 & CloudFunction seed/calculated merge', async t => {
  // R5-M1: clicking save mid-upload while permission revoked still runs verifySharedEdit in ensureFridgeSafetyAnalysis!
  const p1 = editor(t, 'fridge')
  t.after(() => p1.stopPolling())
  p1.roomVersion = 1
  p1.skippedIngredients = new Set()
  p1.cancelPlan = () => {}
  p1.applyDishes = () => {}
  p1.activeMenuDishes = () => []
  p1.setData({
    room: { code: 'ROOMR501', name: '共享菜单', owned: false, canEdit: true, selfId: 'u1', revision: 1,
      members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: true }], memberCount: 2 },
    backendConfigured: true
  })
  t.mock.method(rooms, 'isRemoteEnabled', () => true)
  t.mock.method(rooms, 'getRoom', async () => ({
    code: 'ROOMR501', name: '共享菜单', canEdit: false, selfId: 'u1', revision: 2, dishes: [],
    members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: false }]
  }))
  const safetyAnalyze = t.mock.method(api, 'analyzeCollabPhoto', async () => ({ items: [{ name: '鲜牛乳' }] }))
  p1.captureDraft = { path: jpeg, ref: base, saveFrozen: true, current: () => true }
  await p1.ensureFridgeSafetyAnalysis(p1.captureDraft, p1.fridgeScope, '鲜牛乳', base)
  assert.equal(safetyAnalyze.mock.callCount(), 0)
  assert.equal(p1.captureDraft, null)

  // R5-M2: numbered names keep category & parse 半斤 / 1/2斤 / 约200g / 牛肉 1斤半 cleanly without silent rename!
  const p2 = editor(t)
  for (const [text, expName, expAmt, expUnit] of [
    ['A5和牛 半斤', 'A5和牛', 250, '克'],
    ['A5和牛 1/2斤', 'A5和牛', 0.5, '斤'],
    ['A5和牛 约200g', 'A5和牛', 200, 'g'],
    ['A5和牛 2份', 'A5和牛', 2, '份'],
  ]) {
    p2.local.fridgeItems = [{
      name: 'A5和牛', amount: 200, unit: 'g', storedDate: '2028-02-18',
      expiryDate: later, expirySource: 'calculated', category: '肉禽'
    }]
    p2.data.fridgeItems = inventoryDisplay(p2.local.fridgeItems, today)
    p2.editFridgeItem(event({ name: 'A5和牛' }))
    p2.data.fridgeText = text
    assert.equal(await p2.saveEditedFridgeItem(), true, text)
    assert.equal(p2.local.fridgeItems[0].name, expName, text)
    assert.equal(p2.local.fridgeItems[0].amount, expAmt, text)
    assert.equal(p2.local.fridgeItems[0].unit, expUnit, text)
    assert.equal(p2.local.fridgeItems[0].category, '肉禽', text)
    assert.equal(isEdibleFridgeItem(p2.local.fridgeItems[0], today), false, text)
  }
  // Spaced "牛肉 1斤半" keeps 750克 (no regression!)
  p2.local.fridgeItems = [{ name: '牛肉', storedDate: today }]
  p2.data.fridgeItems = inventoryDisplay(p2.local.fridgeItems, today)
  p2.editFridgeItem(event({ name: '牛肉' }))
  p2.data.fridgeText = '牛肉 1斤半'
  assert.equal(await p2.saveEditedFridgeItem(), true)
  assert.equal(p2.local.fridgeItems[0].amount, 750)
  assert.equal(p2.local.fridgeItems[0].unit, '克')
  // Unparseable quantity suffix after space rejects instead of silently renaming!
  p2.local.fridgeItems = [{ name: 'A5和牛', amount: 200, unit: 'g', storedDate: '2028-02-18', expiryDate: later, expirySource: 'calculated', category: '肉禽' }]
  p2.data.fridgeItems = inventoryDisplay(p2.local.fridgeItems, today)
  p2.editFridgeItem(event({ name: 'A5和牛' }))
  p2.data.fridgeText = 'A5和牛 1/0斤'
  await p2.saveEditedFridgeItem()
  assert.match(p2.data.fridgeMessage, /请填写/)
  assert.equal(p2.local.fridgeItems[0].name, 'A5和牛')

  // R5-M3: revoking edit permission AFTER tags generated blocks cutoutItem()!
  const p3 = editor(t, 'fridge')
  t.after(() => p3.stopPolling())
  p3.roomVersion = 5
  p3.skippedIngredients = new Set()
  p3.cancelPlan = () => {}
  p3.applyDishes = () => {}
  p3.activeMenuDishes = () => []
  p3.setData({
    showFrameSource: true, fridgeStatus: 'ready',
    room: { code: 'ROOMR503', name: '共享菜单', owned: false, canEdit: true, selfId: 'u1', revision: 1,
      members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: true }], memberCount: 2 },
    fridgeCandidates: [{ itemId: 'i1', name: '鸡蛋', captureSession: 'c1:' }],
    detectedTags: [{ itemId: 'i1', label: '鸡蛋', selected: true }]
  })
  p3.captureDraft = {
    path: jpeg, ref: base, mediaId: 'm_r503', sourceToken: 'tok_r503', sessionPrefix: 'c1:',
    objects: [{ itemId: 'i1', name: '鸡蛋', box: [10, 10, 500, 500] }], focusedItem: 'i1',
    current: () => p3.captureDraft !== null
  }
  t.mock.method(rooms, 'getRoom', async () => ({
    code: 'ROOMR503', name: '共享菜单', canEdit: false, selfId: 'u1', revision: 2, dishes: [],
    members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: false }]
  }))
  const cutoutMock = t.mock.method(api, 'analyzeCollabPhoto', async () => ({ ref: base }))
  await nosh.cutoutItem(p3)
  assert.equal(cutoutMock.mock.callCount(), 0)
  assert.equal(p3.captureDraft, null)

  // R5-B5/B6 CloudFunction & local applyFridgeChange: calculated storedDate & seed spoiled remark preserved!
  const localMerged = rooms.applyFridgeChange([{
    name: '鸡胸肉', amount: 300, unit: '克', storedDate: '2026-12-20',
    expiryDate: '2027-01-10', expirySource: 'calculated', category: '肉禽'
  }], { added: [{ name: '鸡胸肉', storedDate: '2026-12-30' }] })
  assert.equal(localMerged[0].storedDate, '2026-12-20')

  const cfMain = menuRoom()
  const seeded = await cfMain({
    action: 'getFridge',
    seed: [
      { name: '鲜牛乳', amount: 1, unit: '瓶', remark: '已变质', expiryDate: '2026-12-31' },
      { name: '鲜牛乳', expiryDate: '2027-01-05' },
      { name: '鲜牛乳' }
    ]
  })
  assert.match(seeded.room.items[0].remark || '', /已变质/)
  assert.equal(seeded.room.items[0].status, 'review')
  const readded = await cfMain({
    added: [{ name: '鸡胸肉', amount: 300, unit: '克', storedDate: '2026-12-20', expiryDate: '2027-01-10', expirySource: 'calculated', category: '肉禽' }]
  })
  const readded2 = await cfMain({
    added: [{ name: '鸡胸肉', storedDate: '2026-12-30' }]
  })
  const cfChicken = readded2.room.items.find(it => it.name === '鸡胸肉')
  assert.equal(cfChicken.storedDate, '2026-12-20')
  assert.equal(cfChicken.expirySource, 'calculated')
  assert.ok(readded.room.revision >= 1)
})

test('audit R6-M1..M4 & CloudFunction category whitelist', async t => {
  // R6-M1a: Deleting focused tag mid-verifySharedEdit still applies valid revocation response!
  const p1 = editor(t, 'fridge')
  t.after(() => p1.stopPolling())
  p1.roomVersion = 5
  p1.skippedIngredients = new Set()
  p1.cancelPlan = () => {}
  p1.applyDishes = () => {}
  p1.activeMenuDishes = () => []
  p1.setData({
    showFrameSource: true, fridgeStatus: 'ready',
    room: { code: 'ROOMR601', name: '共享菜单', owned: false, canEdit: true, selfId: 'u1', revision: 5,
      members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: true }], memberCount: 2 },
    fridgeCandidates: [{ itemId: 'i1', name: '牛奶', captureSession: 'c1:' }, { itemId: 'i2', name: '鸡蛋', captureSession: 'c1:' }],
    detectedTags: [{ itemId: 'i1', label: '牛奶', selected: false }, { itemId: 'i2', label: '鸡蛋', selected: true }]
  })
  p1.captureDraft = {
    path: jpeg, ref: base, mediaId: 'm_r601', sourceToken: 'tok_r601', sessionPrefix: 'c1:',
    objects: [{ itemId: 'i1', name: '牛奶', box: [10, 10, 300, 300] }, { itemId: 'i2', name: '鸡蛋', box: [400, 10, 800, 300] }],
    focusedItem: 'i2', current: () => p1.captureDraft !== null
  }
  let resolveRoom
  t.mock.method(rooms, 'isRemoteEnabled', () => true)
  t.mock.method(rooms, 'getRoom', () => new Promise(r => { resolveRoom = r }))
  const cutoutMock = t.mock.method(api, 'analyzeCollabPhoto', async () => ({ ref: base }))
  const pendingCutout = nosh.cutoutItem(p1)
  // User deletes focused candidate '鸡蛋' while getRoom is still in flight -> current() turns false!
  p1.captureDraft.focusedItem = 'i1'
  resolveRoom({
    code: 'ROOMR601', name: '共享菜单', canEdit: false, selfId: 'u1', revision: 6, dishes: [],
    members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: false }]
  })
  await pendingCutout
  assert.equal(p1.data.room.canEdit, false)
  assert.equal(p1.data.room.revision, 6)
  assert.equal(p1.captureDraft, null)
  assert.equal(cutoutMock.mock.callCount(), 0)

  // R6-M1b: HTTP 503 on verifySharedEdit blocks cutout (does not leak analyze-photo)!
  const p1b = editor(t, 'fridge')
  t.after(() => p1b.stopPolling())
  p1b.roomVersion = 2
  p1b.setData({
    showFrameSource: true, fridgeStatus: 'ready',
    room: { code: 'ROOMR602', name: '共享菜单', owned: false, canEdit: true, selfId: 'u1', revision: 1,
      members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: true }], memberCount: 2 },
    fridgeCandidates: [{ itemId: 'i1', name: '牛奶', captureSession: 'c1:' }],
    detectedTags: [{ itemId: 'i1', label: '牛奶', selected: true }]
  })
  p1b.captureDraft = {
    path: jpeg, ref: base, mediaId: 'm_r602', sourceToken: 'tok_r602', sessionPrefix: 'c1:',
    objects: [{ itemId: 'i1', name: '牛奶', box: [10, 10, 300, 300] }], focusedItem: 'i1',
    current: () => p1b.captureDraft !== null
  }
  rooms.getRoom.mock.mockImplementationOnce(async () => { throw Object.assign(new Error('503'), { status: 503 }) })
  await nosh.cutoutItem(p1b)
  assert.equal(cutoutMock.mock.callCount(), 0)
  assert.match(p1b.data.photoTiming, /权限校验暂时失败/)

  // R6-M2: Numbered name WITHOUT space ("A5和牛1/0斤" rejected, "A5和牛两份" parsed cleanly keeping category)!
  const p2 = editor(t)
  p2.local.fridgeItems = [{
    name: 'A5和牛', amount: 200, unit: 'g', storedDate: '2028-02-18',
    expiryDate: later, expirySource: 'calculated', category: '肉禽'
  }]
  p2.data.fridgeItems = inventoryDisplay(p2.local.fridgeItems, today)
  p2.editFridgeItem(event({ name: 'A5和牛' }))
  p2.data.fridgeText = 'A5和牛1/0斤'
  await p2.saveEditedFridgeItem()
  assert.match(p2.data.fridgeMessage, /请填写/)
  assert.equal(p2.local.fridgeItems[0].name, 'A5和牛')
  p2.data.fridgeText = 'A5和牛两份'
  assert.equal(await p2.saveEditedFridgeItem(), true)
  assert.equal(p2.local.fridgeItems[0].name, 'A5和牛')
  assert.equal(p2.local.fridgeItems[0].amount, 2)
  assert.equal(p2.local.fridgeItems[0].unit, '份')
  assert.equal(p2.local.fridgeItems[0].category, '肉禽')
  assert.equal(isEdibleFridgeItem(p2.local.fridgeItems[0], today), false)

  // R6-M3 & R6-M4: mergeLocalFridgeItems preserves calculated storedDate & agent helper preserves ordinary category!
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { normalizeAgentFridgeItem, filterAgentFridgeItems } = require('../miniprogram/agent/helper')
  const merged = mergeLocalFridgeItems([{
    name: '鸡胸肉', amount: 300, unit: '克', storedDate: '2028-02-18',
    expiryDate: later, expirySource: 'calculated', category: '肉禽'
  }], [{ name: '鸡胸肉', storedDate: today }], [], today)
  assert.equal(merged[0].storedDate, '2028-02-18')
  assert.equal(merged[0].category, '肉禽')
  const norm = normalizeAgentFridgeItem({
    name: 'A5和牛', amount: 200, unit: 'g', storedDate: '2028-02-25',
    expiryDate: later, expirySource: 'calculated', category: '肉禽'
  })
  assert.equal(norm.category, '肉禽')
  assert.equal(filterAgentFridgeItems([norm], today).length, 0)

  // R6-B3: CloudFunction menuRoom preserves whitelisted category & kind on seed, add, and edit!
  const cfMain = menuRoom()
  const seeded = await cfMain({
    action: 'getFridge',
    seed: [{ name: 'A5和牛', amount: 200, unit: 'g', storedDate: '2028-02-18', expiryDate: later, expirySource: 'calculated', category: '肉禽' }]
  })
  assert.equal(seeded.room.items[0].category, '肉禽')
  assert.equal(isEdibleFridgeItem(seeded.room.items[0], today), false)
  const edited = await cfMain({
    updated: { originalName: 'A5和牛', item: { name: 'A5和牛', amount: 200, unit: 'g', storedDate: '2028-02-18', remark: '冷藏' } }
  })
  assert.equal(edited.room.items[0].category, '肉禽')
})

test('audit R7-M1..M5 & CloudFunction rename/household edits', async t => {
  // R7-M1: HTTP 503 on verifySharedEdit during ensureFridgeSafetyAnalysis marks safetyState='failed' so unverified item gets review!
  const p1 = editor(t, 'fridge')
  t.after(() => p1.stopPolling())
  p1.roomVersion = 1
  p1.setData({
    room: { code: 'ROOMR701', name: '共享菜单', owned: false, canEdit: true, selfId: 'u1', revision: 1,
      members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: true }], memberCount: 2 },
    backendConfigured: true
  })
  t.mock.method(rooms, 'isRemoteEnabled', () => true)
  t.mock.method(rooms, 'getRoom', async () => { throw Object.assign(new Error('503'), { status: 503 }) })
  const analyzeSpy = t.mock.method(api, 'analyzeCollabPhoto', async () => ({ items: [{ name: '洁厕灵', kind: '生活用品' }] }))
  p1.captureDraft = { path: jpeg, ref: base, analysis: { items: [{ name: '鸡蛋' }] }, safetyText: '', current: () => true }
  await p1.ensureFridgeSafetyAnalysis(p1.captureDraft, p1.fridgeScope, '洁厕灵', base).catch(() => {})
  assert.equal(analyzeSpy.mock.callCount(), 0)
  assert.equal(p1.captureDraft.safetyState, 'failed')

  // R7-M2: Fullwidth digits & non-standard suffixes on digit-containing names reject cleanly without silent rename!
  const p2 = editor(t)
  for (const [orig, input, ok, expAmt, expUnit] of [
    ['A5和牛', 'A5和牛壹磅', false],
    ['A5和牛', 'A5和牛½磅', false],
    ['A５和牛', 'A５和牛两份', true, 2, '份'],
    ['A５和牛', 'A５和牛1/0斤', false],
  ]) {
    p2.local.fridgeItems = [{
      name: orig, amount: 200, unit: 'g', storedDate: '2028-02-18',
      expiryDate: later, expirySource: 'calculated', category: '肉禽'
    }]
    p2.data.fridgeItems = inventoryDisplay(p2.local.fridgeItems, today)
    p2.editFridgeItem(event({ name: orig }))
    p2.data.fridgeText = input
    const res = await p2.saveEditedFridgeItem()
    assert.equal(Boolean(res), ok, input)
    assert.equal(p2.local.fridgeItems[0].name, orig, input)
    assert.equal(p2.local.fridgeItems[0].category, '肉禽', input)
    if (ok) {
      assert.equal(p2.local.fridgeItems[0].amount, expAmt, input)
      assert.equal(p2.local.fridgeItems[0].unit, expUnit, input)
    }
    assert.equal(isEdibleFridgeItem(p2.local.fridgeItems[0], today), false, input)
  }

  // R7-M3: Weak category ('食材'/'待分类') cannot overwrite '肉禽', and aliases ('肉禽水产','肉类') map to meat age!
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { filterAgentFridgeItems } = require('../miniprogram/agent/helper')
  const keptCat = mergeLocalFridgeItems([{
    name: 'A5和牛', amount: 200, unit: 'g', storedDate: '2028-02-25',
    expiryDate: later, expirySource: 'calculated', category: '肉禽'
  }], [{ name: 'A5和牛', storedDate: today, category: '食材' }], [], today)
  assert.equal(keptCat[0].category, '肉禽')
  assert.equal(filterAgentFridgeItems(keptCat, today).length, 0)
  for (const aliasCat of ['肉禽水产', '肉禽海鲜', '肉类']) {
    assert.equal(isEdibleFridgeItem({
      name: 'A5和牛', storedDate: '2028-02-25', expiryDate: later, expirySource: 'calculated', category: aliasCat
    }, today), false, aliasCat)
  }

  // R7-M4 + R7-M5: Long spoiled remark past 80 chars survives slimFridge + local applyFridgeChange preserves spoiled remark!
  const longSpoiled = '冷藏'.repeat(40) + '已变质'
  const localAdd = rooms.applyFridgeChange([{ name: '牛奶', storedDate: today, remark: longSpoiled }], {
    added: [{ name: '牛奶', storedDate: today, remark: '新购' }]
  })
  assert.match(localAdd[0].remark, /已变质/)
  const pHome = editor(t)
  pHome.local.fridgeItems = [{ name: '牛奶', storedDate: today, remark: longSpoiled }]
  pHome.data.fridgeItems = inventoryDisplay(pHome.local.fridgeItems, today)
  let savedCtx
  global.wx.setStorageSync = (k, v) => { if (k === 'wanfan_agent_ctx') savedCtx = v }
  global.wx.navigateTo = () => {}
  pHome.openAgentPage()
  assert.match(savedCtx.rawFridgeItems[0].remark, /已变质/)
  const afterMerge = mergeLocalFridgeItems(savedCtx.rawFridgeItems, [{ name: '牛奶', storedDate: today, remark: '新购' }], [], today)
  assert.equal(filterAgentFridgeItems(afterMerge, today).length, 0)

  // R7-B4 CloudFunction: rename without category preserves category; household kind kept when category='其他' sent!
  const cfMain = menuRoom()
  await cfMain({
    added: [
      { name: 'A5和牛', storedDate: '2028-02-25', expiryDate: later, expirySource: 'calculated', category: '肉禽' },
      { name: '神秘瓶子', storedDate: '2028-02-25', kind: '生活用品', category: '其他' }
    ]
  })
  const cfRen = await cfMain({
    updated: { originalName: 'A5和牛', item: { name: '和牛薄切', storedDate: '2028-02-25' } }
  })
  assert.equal(cfRen.room.items.find(i => i.name === '和牛薄切').category, '肉禽')
  const cfHh = await cfMain({
    updated: { originalName: '神秘瓶子', item: { name: '神秘瓶子', storedDate: '2028-02-25', category: '其他' } }
  })
  const hhRow = cfHh.room.items.find(i => i.name === '神秘瓶子')
  assert.equal(hhRow.kind, '生活用品')
  assert.equal(hhRow.category, '生活用品')
})

test('audit R8-M1..M4 & CloudFunction spoiled remark edit', async t => {
  // R8-M1: Renaming candidate to unverified '洁厕灵' triggers verify + review on 503 OR when analysis omits it!
  const p1 = editor(t, 'fridge')
  t.after(() => p1.stopPolling())
  p1.roomVersion = 1
  p1.setData({
    room: { code: 'ROOMR801', name: '共享菜单', owned: false, canEdit: true, selfId: 'u1', revision: 1,
      members: [{ id: 'u0', name: '管', canEdit: true }, { id: 'u1', name: '我', canEdit: true }], memberCount: 2 },
    backendConfigured: true,
    fridgeCandidates: [{ name: '牛奶' }, { name: '鸡蛋' }],
    fridgeText: ''
  })
  p1.captureDraft = { path: jpeg, ref: base, analysis: { items: [{ name: '牛奶' }, { name: '鸡蛋' }] }, safetyText: '', current: () => true }
  p1.editFridgeCandidate({ currentTarget: { dataset: { index: 1, field: 'name' } }, detail: { value: '洁厕灵' } })
  t.mock.method(rooms, 'isRemoteEnabled', () => true)
  let getRoomCalls = 0
  t.mock.method(rooms, 'getRoom', async () => { getRoomCalls++; throw Object.assign(new Error('503'), { status: 503 }) })
  const saved1 = t.mock.method(p1, 'addFridgeItems', async items => { p1._lastSaved = items; return true })
  await p1.persistFridgeCapture()
  assert.equal(getRoomCalls, 1)
  assert.equal(saved1.mock.callCount(), 1)
  const toilet = p1._lastSaved.find(i => i.name === '洁厕灵')
  assert.equal(toilet.status, 'review')

  // R8-M2: enrichTypedFridgeItems merges round-2 analysis expiry even when draft.detected is non-empty!
  const enriched = nosh.enrichTypedFridgeItems(
    { detected: [{ name: '牛奶' }, { name: '鸡蛋' }] },
    { items: [{ name: '鲜牛乳', expiry_date: '2028-02-27', expiry_source: 'printed' }] },
    [{ name: '牛奶' }, { name: '鸡蛋' }],
    [{ name: '鲜牛乳' }]
  )
  const freshMilk = enriched.typedRows.find(r => r.name === '鲜牛乳')
  assert.equal(freshMilk.expiryDate, '2028-02-27')
  assert.equal(freshMilk.expirySource, 'printed')

  // R8-M3: Explicit meat category overrides name weak keyword ('黑椒牛柳', '藤椒鸡', '香菇鸡肉') while keeping pure eggs 3d!
  for (const [name, cat] of [['黑椒牛柳', '肉禽蛋'], ['藤椒鸡', '肉禽'], ['香菇鸡肉', '肉禽水产'], ['火腿炒鸡蛋', '肉禽蛋']]) {
    assert.equal(isEdibleFridgeItem({
      name, category: cat, storedDate: '2028-02-25', expiryDate: later, expirySource: 'calculated'
    }, today), false, name)
  }
  assert.equal(isEdibleFridgeItem({
    name: '鸡蛋', category: '肉禽蛋', storedDate: '2028-02-25', expiryDate: later, expirySource: 'calculated'
  }, today), true)

  // R8-M4: Mixed fullwidth/halfwidth quantities reject invalid fractions and parse 'A５和牛1０份' as 10 份!
  const p4 = editor(t)
  for (const [input, ok, expAmt, expUnit] of [
    ['A５和牛1/０斤', false],
    ['A５和牛1/0斤半', false],
    ['A５和牛1０份', true, 10, '份'],
  ]) {
    p4.local.fridgeItems = [{ name: 'A５和牛', amount: 200, unit: 'g', storedDate: '2028-02-18', expiryDate: later, expirySource: 'calculated', category: '肉禽' }]
    p4.data.fridgeItems = inventoryDisplay(p4.local.fridgeItems, today)
    p4.editFridgeItem(event({ name: 'A５和牛' }))
    p4.data.fridgeText = input
    const res = await p4.saveEditedFridgeItem()
    assert.equal(Boolean(res), ok, input)
    if (ok) {
      assert.equal(p4.local.fridgeItems[0].amount, expAmt, input)
      assert.equal(p4.local.fridgeItems[0].unit, expUnit, input)
    }
  }

  // R8-B4 CloudFunction & local replaceFridgeItem: rename omitting remark keeps spoiled remark + review!
  const cfMain = menuRoom()
  await cfMain({ added: [{ name: '面包', storedDate: today, remark: '已发霉' }] })
  const cfRen = await cfMain({ updated: { originalName: '面包', item: { name: '全麦面包', storedDate: today } } })
  const cfBread = cfRen.room.items.find(i => i.name === '全麦面包')
  assert.match(cfBread.remark || '', /已发霉/)
  assert.equal(cfBread.status, 'review')
})

test('audit R9-M1..M5, R9-B2 & R9-B4 CloudFunction', async t => {
  // R9-M1: Typed-echo ingredient in ingredients[] when absent from items[] cannot verify '洁厕灵'!
  const p1 = editor(t, 'fridge')
  p1.setData({
    fridgeCandidates: [{ name: '牛奶' }, { name: '洁厕灵' }],
    fridgeText: ''
  })
  p1.captureDraft = {
    path: jpeg, ref: base, manual: true, safetyState: 'ok', safetyText: '洁厕灵',
    analysis: {
      engine: 'openai_vision',
      ingredients: [{ name: '牛奶', kind: '食材' }, { name: '洁厕灵', kind: '食材', from_text: true }],
      items: [{ name: '牛奶', kind: '食材' }]
    },
    current: () => true
  }
  const spy1 = t.mock.method(p1, 'addFridgeItems', async items => { p1._saved = items; return true })
  await p1.persistFridgeCapture()
  assert.equal(spy1.mock.callCount(), 1)
  assert.equal(p1._saved.find(i => i.name === '洁厕灵').status, 'review')

  // R9-M2: Auto-detected candidate expiry merges round-2 earlier expiry (flags review & adopts 2028-02-27)!
  const enr = nosh.enrichTypedFridgeItems(
    { detected: [{ name: '牛奶', expiryDate: '2028-02-29', expirySource: 'printed' }] },
    { items: [{ name: '牛奶', expiry_date: '2028-02-27', expiry_source: 'printed' }] },
    [{ name: '牛奶', expiryDate: '2028-02-29', expirySource: 'printed' }],
    []
  )
  assert.equal(enr.candidateRows[0].expiryDate, '2028-02-27')
  assert.equal(enr.candidateRows[0].status, 'review')

  // R9-M3 & R9-M4: Photo meat items without category & pure eggs under 肉禽蛋 classify accurately!
  for (const name of ['黑椒牛柳', '藤椒鸡', '香菇鸡肉', '火腿炒鸡蛋']) {
    assert.equal(isEdibleFridgeItem({
      name, storedDate: '2028-02-25', expiryDate: later, expirySource: 'calculated'
    }, today), false, name)
  }
  for (const egg of ['茶叶蛋', '五香茶叶蛋', '鹅蛋', '鸽子蛋', '松花蛋', '蛋液']) {
    assert.equal(isEdibleFridgeItem({
      name: egg, category: '肉禽蛋', storedDate: '2028-02-18', expiryDate: later, expirySource: 'calculated'
    }, today), false, egg + ' 10d')
    assert.equal(isEdibleFridgeItem({
      name: egg, category: '肉禽蛋', storedDate: '2028-02-25', expiryDate: later, expirySource: 'calculated'
    }, today), true, egg + ' 3d')
  }

  // R9-M5: Unspaced normal names & mixed fullwidth/halfwidth/spaced fractions reject bad input cleanly,
  // while valid renames like '牛肉半成品'/'牛肉百叶'/'A5和牛肉' succeed!
  const p5 = editor(t)
  for (const [orig, input, ok, expName, expAmt, expUnit] of [
    ['牛肉', '牛肉1/0斤', false],
    ['牛肉', '牛肉1／０斤半', false],
    ['猪肉', '牛肉1/ 2斤半', false],
    ['牛肉', '牛肉1０份', true, '牛肉', 10, '份'],
    ['牛肉', '牛肉半成品', true, '牛肉半成品', null, ''],
    ['牛肉', '牛肉百叶', true, '牛肉百叶', null, ''],
    ['A5和牛', 'A5和牛肉', true, 'A5和牛肉', null, ''],
    ['A５和牛', 'A５和牛1/ 2斤半', false],
  ]) {
    p5.local.fridgeItems = [{ name: orig, storedDate: today, category: '肉禽' }]
    p5.data.fridgeItems = inventoryDisplay(p5.local.fridgeItems, today)
    p5.editFridgeItem(event({ name: orig }))
    p5.data.fridgeText = input
    const res = await p5.saveEditedFridgeItem()
    assert.equal(Boolean(res), ok, input)
    if (ok) {
      assert.equal(p5.local.fridgeItems[0].name, expName, input)
      assert.equal(p5.local.fridgeItems[0].amount ?? null, expAmt, input)
      assert.equal(p5.local.fridgeItems[0].unit || '', expUnit, input)
    }
  }

  // R9-B4 CloudFunction: accepts category='肉类' and preserves it over '其他' on re-add!
  const cfMain = menuRoom()
  const cfMeat = await cfMain({ added: [{ name: '黑椒牛柳', storedDate: today, category: '肉类' }] })
  assert.equal(cfMeat.room.items[0].category, '肉类')
  const cfMeat2 = await cfMain({ added: [{ name: '黑椒牛柳', storedDate: today, category: '其他' }] })
  assert.equal(cfMeat2.room.items[0].category, '肉类')

  // R10-B3 CloudFunction: accepts '乳品饮品' and '蔬菜菌菇' and flags review symmetrically across sequential adds!
  for (const [c1, c2] of [['乳品饮品', '肉禽蛋'], ['肉禽蛋', '乳品饮品'], ['蔬菜菌菇', '肉禽'], ['肉禽', '蔬菜菌菇']]) {
    const nm = `布丁_${c1}_${c2}`
    await cfMain({ added: [{ name: nm, storedDate: today, category: c1 }] })
    const r = await cfMain({ added: [{ name: nm, storedDate: today, category: c2 }] })
    const it = r.room.items.find(x => x.name === nm)
    assert.equal(it.status, 'review', `${c1}->${c2}`)
    assert.ok(['肉禽蛋', '肉禽'].includes(it.category), `${c1}->${c2}`)
  }
})

test('audit R10-B1/B2 & R10-M1/M2/M3 fixes', async t => {
  // R10-B1 & R10-B2: Weak rawCategory='其他' serializes as '肉禽', and future-date fallback plan + shopping exclude expired chicken!
  const pf = editor(t)
  pf.skippedIngredients = new Set()
  pf.data.todayKey = '2026-12-30'
  pf.data.menuDate = '2027-01-02'
  pf.data.fridgeStatus = 'ready'
  pf.data.fridgeItems = inventoryDisplay([
    { name: '鸡胸肉', amount: 300, unit: '克', storedDate: '2026-12-30', expiryDate: '2026-12-31', expirySource: 'printed', category: '肉禽' },
    { name: '黑椒牛柳', amount: 200, unit: '克', storedDate: '2026-12-30', expiryDate: '2027-01-14', expirySource: 'calculated', category: '其他' }
  ], '2026-12-30')
  assert.deepEqual(pf.fridgePlanInputs('2027-01-02').fridgeNames, [])
  const shop = pf.decorateShopping([{ key: '["鸡胸肉","克"]', name: '鸡胸肉', amount: 300, unit: '克', quantity: '300克', pantry: false }])
  assert.equal(shop.shopping[0].stockCovered, false)
  assert.equal(shop.shopping[0].picked, true)

  // R10-M1: Removing photo after text-echo analysis STILL preserves review on unverified '洁厕灵'!
  const p1 = editor(t, 'fridge')
  p1.setData({
    fridgeCandidates: [{ name: '牛奶' }, { name: '洁厕灵' }],
    fridgeText: ''
  })
  p1.captureDraft = {
    path: jpeg, ref: base, manual: true, safetyState: 'ok', safetyText: '洁厕灵',
    analysis: {
      engine: 'openai_vision',
      ingredients: [{ name: '牛奶', kind: '食材' }, { name: '洁厕灵', kind: '食材', confidence: 1 }],
      items: [{ name: '牛奶', kind: '食材' }]
    },
    current: () => true
  }
  p1.clearFridgePhoto()
  assert.equal(p1.captureDraft, null)
  const spy1 = t.mock.method(p1, 'addFridgeItems', async items => { p1._saved = items; return true })
  await p1.persistFridgeCapture()
  assert.equal(spy1.mock.callCount(), 1)
  assert.equal(p1._saved.find(i => i.name === '洁厕灵').status, 'review')
  assert.equal(p1._saved.find(i => i.name === '牛奶').status, undefined)

  // R10-M2: Removing or clearing one duplicate-name milk candidate (it_1) does NOT block earlier expiry merge on surviving it_0!
  for (const op of ['remove', 'clear']) {
    const p2 = editor(t, 'fridge')
    p2.setData({
      fridgeCandidates: [
        { itemId: 'it_0', name: '牛奶', expiryDate: '2028-03-02', expirySource: 'printed' },
        { itemId: 'it_1', name: '牛奶', expiryDate: '2028-03-02', expirySource: 'printed' }
      ],
      fridgeText: ''
    })
    p2.captureDraft = {
      path: jpeg, ref: base, nosh, safetyState: 'ok',
      detected: [
        { itemId: 'it_0', name: '牛奶', expiryDate: '2028-03-02', expirySource: 'printed' },
        { itemId: 'it_1', name: '牛奶', expiryDate: '2028-03-02', expirySource: 'printed' }
      ],
      analysis: {
        engine: 'openai_vision',
        items: [{ item_id: 'it_0', name: '牛奶', expiry_date: '2028-02-29', expiry_source: 'printed' }]
      },
      current: () => true
    }
    if (op === 'remove') p2.removeFridgeCandidate({ currentTarget: { dataset: { index: 1 } } })
    else p2.clearCandidateExpiry({ currentTarget: { dataset: { index: 1 } } })
    t.mock.method(p2, 'addFridgeItems', async items => { p2._saved = items; return true })
    await p2.persistFridgeCapture()
    assert.equal(p2._saved[0].expiryDate, '2028-02-29', op)
    assert.equal(p2._saved[0].status, 'review', op)
  }

  // R10-M3: Saving before upload finishes (draft.nosh unloaded, saveFrozen=true) still loads nosh & enriches printed expiry!
  const p3 = editor(t, 'fridge')
  p3.setData({ fridgeCandidates: [], fridgeText: '牛奶 2盒、洁厕灵', backendConfigured: true })
  let resolveUpload
  p3.captureDraft = {
    path: jpeg, ref: '', manual: true,
    upload: new Promise(r => { resolveUpload = r }),
    current: () => true
  }
  t.mock.method(api, 'analyzeCollabPhoto', async () => ({
    engine: 'openai_vision',
    items: [{ name: '牛奶', expiry_date: '2028-02-29', expiry_source: 'printed', kind: '食材' }],
    ingredients: [
      { name: '牛奶', expiry_date: '2028-02-29', expiry_source: 'printed', kind: '食材' },
      { name: '洁厕灵', kind: '食材', confidence: 1 }
    ]
  }))
  t.mock.method(p3, 'addFridgeItems', async items => { p3._saved = items; return true })
  const pendingSave = p3.persistFridgeCapture()
  p3.captureDraft.ref = base
  resolveUpload(base)
  await pendingSave
  const milk = p3._saved.find(i => i.name === '牛奶')
  const cleaner = p3._saved.find(i => i.name === '洁厕灵')
  assert.equal(milk.expiryDate, '2028-02-29')
  assert.equal(milk.expirySource, 'printed')
  assert.equal(cleaner.status, 'review')
})

test('audit R11 all 7 fixes (remove-photo dates, known-food pre-upload save, nosh timeout, future AI, 5-day basket, dairy pudding)', async t => {
  // R11-B3: 牛奶布丁 / 酸奶布丁 with strong category='乳品饮品' obey 3-day dairy age threshold (5d old excluded)!
  for (const nm of ['牛奶布丁', '酸奶布丁']) {
    assert.equal(isEdibleFridgeItem({
      name: nm, storedDate: '2026-12-28', expiryDate: '2027-01-10', expirySource: 'calculated', category: '乳品饮品'
    }, '2027-01-02'), false, nm)
  }

  // R11-M1: Removing photo preserves detected expiry on typed '牛奶 2盒' AND review on '洁厕灵'!
  const p1 = editor(t, 'fridge')
  p1.setData({ fridgeCandidates: [], fridgeText: '牛奶 2盒、洁厕灵' })
  p1.captureDraft = {
    path: jpeg, ref: base, manual: true, safetyState: 'ok', safetyText: '牛奶 2盒、洁厕灵',
    analysis: {
      engine: 'openai_vision',
      items: [{ name: '牛奶', expiry_date: '2028-02-29', expiry_source: 'printed', kind: '食材' }],
      ingredients: [
        { name: '牛奶', expiry_date: '2028-02-29', expiry_source: 'printed', kind: '食材' },
        { name: '洁厕灵', kind: '食材', confidence: 1 }
      ]
    },
    current: () => true
  }
  p1.clearFridgePhoto()
  t.mock.method(p1, 'addFridgeItems', async items => { p1._saved = items; return true })
  await p1.persistFridgeCapture()
  assert.equal(p1._saved.find(i => i.name === '牛奶').expiryDate, '2028-02-29')
  assert.equal(p1._saved.find(i => i.name === '洁厕灵').status, 'review')

  // R11-M2 & R11-M3: Known-food-only ('牛奶 2盒') pre-upload save triggers analysis AND enriches printed expiry even if loadNosh fails/times out!
  const p2 = editor(t, 'fridge')
  p2.setData({ fridgeCandidates: [], fridgeText: '牛奶 2盒', backendConfigured: true })
  let resUp
  p2.captureDraft = { path: jpeg, ref: '', manual: true, upload: new Promise(r => { resUp = r }), current: () => true }
  p2.loadNosh = async () => null
  const anSpy = t.mock.method(api, 'analyzeCollabPhoto', async () => ({
    engine: 'openai_vision',
    items: [{ name: '牛奶', expiry_date: '2028-02-29', expiry_source: 'printed', kind: '食材' }]
  }))
  t.mock.method(p2, 'addFridgeItems', async items => { p2._saved = items; return true })
  const save2 = p2.persistFridgeCapture()
  p2.captureDraft.ref = base
  resUp(base)
  await save2
  assert.equal(anSpy.mock.callCount(), 1)
  assert.equal(p2._saved[0].expiryDate, '2028-02-29')
  assert.equal(p2._saved[0].expirySource, 'printed')

  // R11-M4: Future menuDate ('2028-03-01') excludes milk expiring '2028-02-29' in buildAgentContext!
  const { buildAgentContext } = require('../miniprogram/agent/helper')
  const aCtx = buildAgentContext({
    todayKey: '2028-02-28', menuDate: '2028-03-01',
    rawFridgeItems: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2028-02-28', expiryDate: '2028-02-29', expirySource: 'printed' }]
  })
  assert.equal(aCtx.fridgeItems.length, 0)

  // R11-B2 & R11-M5: 5-day week basket deducts per weekday so Friday ('2028-03-03') does NOT use milk expiring '2028-02-29'!
  const pw = editor(t)
  pw.syncShoppingView = home.syncShoppingView
  pw.skippedIngredients = new Set()
  pw.loadShoppingOffers = () => {}
  pw.syncBackendMarket = () => {}
  pw.data.todayKey = '2028-02-28'
  pw.data.menuDate = '2028-02-28'
  pw.data.fridgeItems = inventoryDisplay([
    { name: '牛奶', amount: 1, unit: '盒', storedDate: '2028-02-28', expiryDate: '2028-02-29', expirySource: 'printed' }
  ], '2028-02-28')
  pw.data.planDays = [
    { id: 'dinner-1', label: '周一', dishes: [] },
    { id: 'dinner-2', label: '周二', dishes: [] },
    { id: 'dinner-3', label: '周三', dishes: [] },
    { id: 'dinner-4', label: '周四', dishes: [] },
    { id: 'dinner-5', label: '周五', dishes: [{ title: '牛奶燕麦', ingredients: [{ name: '牛奶', amount: 1, unit: '盒' }] }] }
  ]
  const origScroll = global.wx.pageScrollTo
  global.wx.pageScrollTo = () => {}
  try {
    pw.useWeekBasket()
  } finally {
    global.wx.pageScrollTo = origScroll
  }
  const milkBuy = pw.data.shopping.find(i => i.name === '牛奶')
  assert.equal(milkBuy.stockCovered, false)
  assert.equal(milkBuy.picked, true)
  assert.equal(pw.data.selectedCount, 1)
})

test('audit R12 all 5 fixes (cross-week basket, CF expectedRevision, multi-round failed nosh, dairy capture category)', async t => {
  // R12-B1: Cross-week stale day.date ('2026-12-27' Sunday) restored on Monday '2026-12-28' uses current Friday '2027-01-01'!
  const pw = editor(t)
  pw.syncShoppingView = home.syncShoppingView
  pw.skippedIngredients = new Set()
  pw.loadShoppingOffers = () => {}
  pw.syncBackendMarket = () => {}
  pw.data.todayKey = '2026-12-28'
  pw.data.menuDate = '2026-12-28'
  pw.data.fridgeItems = inventoryDisplay([
    { name: '鸡胸肉', amount: 300, unit: '克', storedDate: '2026-12-28', expiryDate: '2026-12-31', expirySource: 'printed', category: '肉禽' }
  ], '2026-12-28')
  pw.data.planDays = [
    { id: 'dinner-1', label: '周一', date: '2026-12-27', dishes: [] },
    { id: 'dinner-2', label: '周二', date: '2026-12-27', dishes: [] },
    { id: 'dinner-3', label: '周三', date: '2026-12-27', dishes: [] },
    { id: 'dinner-4', label: '周四', date: '2026-12-27', dishes: [] },
    { id: 'dinner-5', label: '周五', date: '2026-12-27', dishes: [{ title: '手撕鸡', ingredients: [{ name: '鸡胸肉', amount: 300, unit: '克' }] }] }
  ]
  const origScroll = global.wx.pageScrollTo
  global.wx.pageScrollTo = () => {}
  try { pw.useWeekBasket() } finally { global.wx.pageScrollTo = origScroll }
  const chk = pw.data.shopping.find(i => i.name === '鸡胸肉')
  assert.equal(chk.stockCovered, false)
  assert.equal(chk.picked, true)

  // R12-B3: CloudFunction changeFridge enforces expectedRevision and rejects stale edits with FRIDGE_CONFLICT!
  const cfMain = menuRoom()
  const r1 = await cfMain({ added: [{ name: '鸡胸肉', amount: 300, unit: '克', storedDate: '2026-12-30' }] })
  assert.equal(r1.room.revision, 1)
  const r2 = await cfMain({
    expectedRevision: 1,
    updated: { originalName: '鸡胸肉', item: { name: '鸡胸肉', amount: 100, unit: '克', storedDate: '2026-12-30' } }
  })
  assert.equal(r2.room.revision, 2)
  const conflict = await cfMain({
    expectedRevision: 1,
    updated: { originalName: '鸡胸肉', item: { name: '鸡胸肉', amount: 300, unit: '克', storedDate: '2026-12-30', expiryDate: '2027-01-10' } }
  })
  assert.ok(!conflict.ok)
  assert.equal(conflict.code, 'FRIDGE_CONFLICT')

  // R12-M1: When dishmodel fails (no draft.detected) AND round-2 safety analysis omits milk expiry, round-1 printed expiry survives via draft.analyses!
  const pm1 = editor(t, 'fridge')
  pm1.setData({ fridgeCandidates: [], fridgeText: '牛奶 2盒、洁厕灵', backendConfigured: true })
  const round1 = {
    engine: 'openai_vision',
    items: [{ name: '牛奶', expiry_date: '2028-02-29', expiry_source: 'printed', kind: '食材' }]
  }
  pm1.captureDraft = {
    path: jpeg, ref: base, manual: true, analysis: round1, analyses: [round1], safetyText: '', current: () => true
  }
  t.mock.method(api, 'analyzeCollabPhoto', async () => ({
    engine: 'openai_vision',
    items: [{ name: '牛奶', kind: '食材' }],
    ingredients: [{ name: '牛奶', kind: '食材' }, { name: '洁厕灵', kind: '食材', confidence: 1 }]
  }))
  t.mock.method(pm1, 'addFridgeItems', async items => { pm1._saved = items; return true })
  await pm1.persistFridgeCapture()
  const m1 = pm1._saved.find(i => i.name === '牛奶')
  assert.equal(m1.expiryDate, '2028-02-29')
  assert.equal(m1.expirySource, 'printed')
  assert.equal(pm1._saved.find(i => i.name === '洁厕灵').status, 'review')

  // R12-M2: Photo capture of '牛奶布丁 1盒' with category='乳品饮品' preserves category on save so 5d-old item is excluded!
  const pm2 = editor(t, 'fridge')
  pm2.data.todayKey = '2028-02-28'
  pm2.data.fridgeStoredDate = '2028-02-28'
  pm2.setData({
    fridgeCandidates: [{
      name: '牛奶布丁', amount: 1, unit: '盒', category: '乳品饮品',
      expiryDate: '2028-03-15', expirySource: 'calculated'
    }],
    fridgeText: ''
  })
  pm2.captureDraft = { path: jpeg, ref: base, safetyState: 'ok', current: () => true }
  await pm2.persistFridgeCapture()
  const savedPudding = pm2.local.fridgeItems.find(i => i.name === '牛奶布丁')
  assert.equal(savedPudding.category, '乳品饮品')
  assert.equal(isEdibleFridgeItem(savedPudding, '2028-03-04'), false)
})

test('audit R13 all 4 fixes (cross-week onShow basket, plant false-positives & 羊角蜜, CF conflict photo, commitCrop carry)', async t => {
  // R13-B1: Cross-week onShow/syncShoppingView refreshes cached weekDishes.planDate from 2026-12-27 to 2027-01-01!
  const pw = editor(t)
  pw.syncShoppingView = home.syncShoppingView
  pw.skippedIngredients = new Set()
  pw.loadShoppingOffers = () => {}
  pw.syncBackendMarket = () => {}
  pw.data.todayKey = '2026-12-28'
  pw.data.menuDate = '2026-12-28'
  pw.data.basketScope = 'week'
  pw.data.fridgeItems = inventoryDisplay([
    { name: '鸡胸肉', amount: 300, unit: '克', storedDate: '2026-12-28', expiryDate: '2026-12-31', expirySource: 'printed', category: '肉禽' }
  ], '2026-12-28')
  pw.weekDishes = [{ title: '手撕鸡', recipeDay: 5, planDate: '2026-12-27', ingredients: [{ name: '鸡胸肉', amount: 300, unit: '克' }] }]
  pw.syncShoppingView([])
  const chk = pw.data.shopping.find(i => i.name === '鸡胸肉')
  assert.equal(chk.stockCovered, false)
  assert.equal(chk.picked, true)
  assert.equal(pw.data.selectedCount, 1)

  // R13-B2: Plant false positives (核桃肉/果肉/椰肉/素肉/羊角蜜/羊肚菌) are edible on day 3 (2027-01-02) and excluded on day 5 (2027-01-04)!
  for (const nm of ['核桃肉', '果肉', '椰肉', '素肉', '羊角蜜', '羊肚菌']) {
    const itNoExp = { name: nm, storedDate: '2026-12-30', category: '其他' }
    const itCalc = { name: nm, storedDate: '2026-12-30', expiryDate: '2027-01-10', expirySource: 'calculated', category: '其他' }
    assert.equal(isEdibleFridgeItem(itNoExp, '2027-01-02'), true, nm + ' d3 noExp')
    assert.equal(isEdibleFridgeItem(itCalc, '2027-01-02'), true, nm + ' d3 calc')
    assert.equal(isEdibleFridgeItem(itNoExp, '2027-01-04'), false, nm + ' d5 noExp')
    assert.equal(isEdibleFridgeItem(itCalc, '2027-01-04'), false, nm + ' d5 calc')
  }

  // R13-B3: CloudFunction update omitting photo preserves collaborator's uploaded photo after FRIDGE_CONFLICT retry!
  const cfMain = menuRoom()
  await cfMain({ added: [{ name: '鸡胸肉', amount: 300, unit: '克', storedDate: '2026-12-30' }] })
  const photoB = 'cloud://env.bucket/photo_b.jpg'
  const r2 = await cfMain({
    expectedRevision: 1,
    updated: { originalName: '鸡胸肉', item: { name: '鸡胸肉', amount: 100, unit: '克', storedDate: '2026-12-30', photo: photoB } }
  })
  assert.equal(r2.room.items[0].photo, photoB)
  const r3 = await cfMain({
    expectedRevision: 2,
    updated: { originalName: '鸡胸肉', item: { name: '鸡胸肉', amount: 100, unit: '克', storedDate: '2026-12-30', expiryDate: '2027-01-05', expirySource: 'manual' } }
  })
  assert.equal(r3.room.revision, 3)
  assert.equal(r3.room.items[0].photo, photoB)

  // R13-M1: commitCrop carries prior analyses so round-2 recrop without expiry/乳品饮品 preserves both!
  const pc = editor(t, 'fridge')
  pc.data.todayKey = '2028-02-28'
  pc.data.fridgeStoredDate = '2028-02-28'
  pc.data.backendConfigured = false
  pc.scanLocalPhoto = () => {}
  const firstAnalysis = {
    engine: 'openai_vision',
    items: [
      { name: '牛奶', amount: 2, unit: '盒', expiry_date: '2028-02-29', expiry_source: 'printed', kind: '食材' },
      { name: '牛奶布丁', amount: 1, unit: '盒', category: '乳品饮品', expiry_date: '2028-03-15', expiry_source: 'calculated', kind: '食材' }
    ]
  }
  pc.captureDraft = { path: jpeg, origPath: jpeg, analysis: firstAnalysis, analyses: [firstAnalysis], manual: false }
  pc.commitCrop(jpeg)
  assert.equal(pc.captureDraft.analyses.length, 1)
  pc.setData({
    fridgePhotoRef: base,
    fridgeCandidates: [
      { name: '牛奶', amount: 2, unit: '盒' },
      { name: '牛奶布丁', amount: 1, unit: '盒', expiryDate: '2028-03-15', expirySource: 'calculated' }
    ],
    fridgeText: ''
  })
  pc.captureDraft.analysis = { engine: 'openai_vision', items: [{ name: '牛奶' }, { name: '牛奶布丁' }] }
  pc.captureDraft.analyses.push(pc.captureDraft.analysis)
  pc.captureDraft.safetyState = 'ok'
  pc.captureDraft.current = () => true
  await pc.persistFridgeCapture()
  const milk = pc.local.fridgeItems.find(i => i.name === '牛奶')
  const pud = pc.local.fridgeItems.find(i => i.name === '牛奶布丁')
  assert.equal(milk.expiryDate, '2028-02-29')
  assert.equal(milk.expirySource, 'printed')
  assert.equal(pud.category, '乳品饮品')
  assert.equal(isEdibleFridgeItem(milk, '2028-03-01'), false)
  assert.equal(isEdibleFridgeItem(pud, '2028-03-04'), false)
})

test('audit R14 all 6 fixes (default 3d reminder, plant false positives, swapped itemId, clear expiry keeps cat, 8+ recrops, replaceFridgePhoto)', async t => {
  // R14-B1: Unlisted/produce items (香干/上海青/韭黄/茭白/未知蔬菜) obey 3-day threshold -> excluded at day 5 (2027-01-04)!
  for (const nm of ['香干', '上海青', '韭黄', '茭白', '某种未知鲜菜']) {
    for (const extra of [{}, { expiryDate: '2027-01-10', expirySource: 'calculated' }]) {
      const it = { name: nm, storedDate: '2026-12-30', category: '其他', ...extra }
      assert.equal(isEdibleFridgeItem(it, '2027-01-02'), true, nm + ' d3')
      assert.equal(isEdibleFridgeItem(it, '2027-01-04'), false, nm + ' d5')
    }
  }
  // R14-B2: Plant items (素鹅（豆腐皮）, 秋葵（羊角豆）, 素鹅, 羊角豆, 山楂肉) are NOT meat (edible day 3, excluded day 5)!
  for (const nm of ['素鹅（豆腐皮）', '秋葵（羊角豆）', '素鹅', '羊角豆', '山楂肉']) {
    const it = { name: nm, storedDate: '2026-12-30', category: '其他' }
    assert.equal(isEdibleFridgeItem(it, '2027-01-02'), true, nm + ' d3')
    assert.equal(isEdibleFridgeItem(it, '2027-01-04'), false, nm + ' d5')
  }

  // R14-M1: Swapped itemId (it_0/it_1) across rounds: deleting pudding (it_0) does NOT drop milk's round-1 expiry (it_0)!
  const pm1 = editor(t, 'fridge')
  pm1.data.todayKey = '2028-02-28'
  pm1.data.fridgeStoredDate = '2028-02-28'
  const r1 = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 2, unit: '盒', expiry_date: '2028-02-29', expiry_source: 'printed' },
      { item_id: 'it_1', name: '牛奶布丁', amount: 1, unit: '盒', category: '乳品饮品', expiry_date: '2028-03-15', expiry_source: 'calculated' }
    ]
  }
  const r2 = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶布丁', amount: 1, unit: '盒' },
      { item_id: 'it_1', name: '牛奶', amount: 2, unit: '盒' }
    ]
  }
  pm1.captureDraft = { path: jpeg, ref: base, analysis: r2, analyses: [r1, r2], safetyState: 'ok', current: () => true }
  pm1.setData({
    fridgePhotoRef: base,
    fridgeCandidates: [
      { itemId: 'it_0', name: '牛奶布丁', amount: 1, unit: '盒' },
      { itemId: 'it_1', name: '牛奶', amount: 2, unit: '盒' }
    ],
    fridgeText: ''
  })
  pm1.removeFridgeCandidate({ currentTarget: { dataset: { index: 0 } } })
  await pm1.persistFridgeCapture()
  assert.equal(pm1.local.fridgeItems[0].name, '牛奶')
  assert.equal(pm1.local.fridgeItems[0].expiryDate, '2028-02-29')
  assert.equal(pm1.local.fridgeItems[0].expirySource, 'printed')

  // R14-M2: Clearing pudding's estimated expiry after recrop STILL preserves category='乳品饮品'!
  const pm2 = editor(t, 'fridge')
  pm2.data.todayKey = '2028-02-28'
  pm2.data.fridgeStoredDate = '2028-02-28'
  pm2.captureDraft = { path: jpeg, ref: base, analysis: r2, analyses: [r1, r2], safetyState: 'ok', current: () => true }
  pm2.setData({
    fridgePhotoRef: base,
    fridgeCandidates: [{ itemId: 'it_0', name: '牛奶布丁', amount: 1, unit: '盒', expiryDate: '2028-03-15', expirySource: 'calculated' }],
    fridgeText: ''
  })
  pm2.clearCandidateExpiry({ currentTarget: { dataset: { index: 0 } } })
  await pm2.persistFridgeCapture()
  assert.equal(pm2.local.fridgeItems[0].expiryDate, undefined)
  assert.equal(pm2.local.fridgeItems[0].category, '乳品饮品')
  assert.equal(isEdibleFridgeItem(pm2.local.fridgeItems[0], '2028-03-04'), false)

  // R14-M3: 10 consecutive recrops fold old analyses losslessly without evicting round-1 expiry or category!
  const pm3 = editor(t, 'fridge')
  pm3.data.todayKey = '2028-02-28'
  pm3.data.fridgeStoredDate = '2028-02-28'
  pm3.data.backendConfigured = false
  pm3.scanLocalPhoto = () => {}
  pm3.captureDraft = { path: jpeg, origPath: jpeg, analysis: r1, analyses: [r1], manual: false }
  for (let i = 0; i < 10; i++) {
    pm3.commitCrop(jpeg)
    pm3.captureDraft.analysis = { engine: 'openai_vision', items: [{ name: '牛奶' }, { name: '牛奶布丁' }] }
  }
  pm3.setData({
    fridgePhotoRef: base,
    fridgeCandidates: [{ name: '牛奶', amount: 2, unit: '盒' }, { name: '牛奶布丁', amount: 1, unit: '盒', expiryDate: '2028-03-15', expirySource: 'calculated' }],
    fridgeText: ''
  })
  pm3.captureDraft.safetyState = 'ok'
  pm3.captureDraft.current = () => true
  await pm3.persistFridgeCapture()
  assert.equal(pm3.local.fridgeItems.find(i => i.name === '牛奶').expiryDate, '2028-02-29')
  assert.equal(pm3.local.fridgeItems.find(i => i.name === '牛奶布丁').category, '乳品饮品')

  // R14-M4: Switching text->replaceFridgePhoto without manual edits clears old photo's unedited printed candidate!
  const pm4 = editor(t, 'fridge')
  pm4.data.todayKey = '2028-02-28'
  pm4.data.backendConfigured = false
  pm4.scanLocalPhoto = () => {}
  pm4.captureDraft = { path: jpeg, manual: false }
  pm4.setData({
    editorMode: 'text',
    fridgeCandidates: [{ name: '牛奶', amount: 1, unit: '盒', expiryDate: '2028-03-15', expirySource: 'printed' }],
    fridgeText: ''
  })
  pm4.selectImage = ({ success }) => success(jpeg)
  pm4.replaceFridgePhoto()
  assert.deepEqual(pm4.data.fridgeCandidates, [])
})

test('audit R15 all 6 fixes (面条菜/花椒芽, pantry categories, 鸡枞菌/素牛肉/素鸡肉, switchEditorMode->replaceFridgePhoto, commitCrop removedIds, folded itemId isolation)', async t => {
  // R15-B1: 面条菜 & 花椒芽 obey 3-day fresh threshold (excluded day 5 = 2027-01-04)!
  for (const nm of ['面条菜', '花椒芽']) {
    assert.equal(isEdibleFridgeItem({ name: nm, storedDate: '2026-12-30', category: '其他' }, '2027-01-04'), false, nm)
    assert.equal(isEdibleFridgeItem({ name: nm, storedDate: '2026-12-30', expiryDate: '2027-01-10', expirySource: 'calculated', category: '其他' }, '2027-01-04'), false, nm + ' calc')
  }

  // R15-B2: Pantry categories (粮油干货/调味品/干货) survive inventoryDisplay & save & stay edible on day 5!
  const dispPantry = inventoryDisplay([
    { name: '面粉', storedDate: '2026-12-30', category: '粮油干货' },
    { name: '孜然粒', storedDate: '2026-12-30', category: '调味品' },
    { name: '干香菇', storedDate: '2026-12-30', category: '干货' },
    { name: '干木耳', storedDate: '2026-12-30', expiryDate: '2027-01-10', expirySource: 'calculated', category: '干货' }
  ], '2027-01-04')
  for (const it of dispPantry) {
    assert.equal(it.status, 'fresh', it.name)
    assert.equal(isEdibleFridgeItem(it, '2027-01-04'), true, it.name)
  }

  // R15-B3: 鸡枞菌, 素牛肉, 素鸡肉 are NOT meat (edible day 3 = 2027-01-02, excluded day 5 = 2027-01-04)!
  for (const nm of ['鸡枞菌', '素牛肉', '素鸡肉']) {
    const it = { name: nm, storedDate: '2026-12-30', category: '其他' }
    assert.equal(isEdibleFridgeItem(it, '2027-01-02'), true, nm + ' d3')
    assert.equal(isEdibleFridgeItem(it, '2027-01-04'), false, nm + ' d5')
  }

  // R15-M1: Real switchEditorMode('text') -> replaceFridgePhoto() without actual edit clears old photo's candidates!
  const pm1 = editor(t, 'fridge')
  pm1.data.todayKey = '2028-02-28'
  pm1.data.backendConfigured = false
  pm1.scanLocalPhoto = () => {}
  pm1.captureDraft = { path: jpeg, manual: false }
  pm1.setData({
    editorMode: 'camera',
    fridgeCandidates: [
      { name: '牛奶', amount: 2, unit: '盒', expiryDate: '2028-03-15', expirySource: 'printed' },
      { name: '牛奶布丁', amount: 1, unit: '盒', category: '乳品饮品' }
    ],
    fridgeText: ''
  })
  pm1.switchEditorMode(event({ mode: 'text' }))
  assert.equal(pm1.captureDraft.manual, true)
  assert.ok(!pm1.captureDraft.edited)
  pm1.selectImage = ({ success }) => success(jpeg)
  pm1.replaceFridgePhoto()
  assert.deepEqual(pm1.data.fridgeCandidates, [])

  // R15-M2: Deleting duplicate-name it_1 (printed 2028-03-15) then recropping keeps it_1 removed!
  const pm2 = editor(t, 'fridge')
  pm2.data.todayKey = '2028-02-28'
  pm2.data.fridgeStoredDate = '2028-02-28'
  pm2.data.backendConfigured = false
  pm2.scanLocalPhoto = () => {}
  const dupR1 = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒' },
      { item_id: 'it_1', name: '牛奶', amount: 1, unit: '盒', expiry_date: '2028-03-15', expiry_source: 'printed' }
    ]
  }
  pm2.captureDraft = { path: jpeg, origPath: jpeg, analysis: dupR1, analyses: [dupR1], manual: false }
  pm2.setData({
    fridgeCandidates: [
      { itemId: 'it_0', name: '牛奶', amount: 1, unit: '盒' },
      { itemId: 'it_1', name: '牛奶', amount: 1, unit: '盒', expiryDate: '2028-03-15', expirySource: 'printed' }
    ],
    fridgeText: ''
  })
  pm2.removeFridgeCandidate({ currentTarget: { dataset: { index: 1 } } })
  pm2.commitCrop(jpeg)
  pm2.setData({ fridgePhotoRef: base, fridgeCandidates: [{ itemId: 'it_0', name: '牛奶', amount: 1, unit: '盒' }], fridgeText: '' })
  pm2.captureDraft.safetyState = 'ok'
  pm2.captureDraft.current = () => true
  await pm2.persistFridgeCapture()
  assert.equal(pm2.local.fridgeItems[0].expiryDate, undefined)

  // R15-M3: 10 same-photo analyses with duplicate-name it_0 (printed 2028-02-29) & it_1 (no date) fold cleanly and deleting it_1 keeps it_0's date!
  const { recordDraftAnalysis } = require('../miniprogram/utils/agent-delta')
  const pm3 = editor(t, 'fridge')
  pm3.data.todayKey = '2028-02-28'
  pm3.data.fridgeStoredDate = '2028-02-28'
  pm3.data.backendConfigured = false
  pm3.scanLocalPhoto = () => {}
  const dupR1b = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒', expiry_date: '2028-02-29', expiry_source: 'printed' },
      { item_id: 'it_1', name: '牛奶', amount: 1, unit: '盒' }
    ]
  }
  pm3.captureDraft = { path: jpeg, origPath: jpeg, analysis: dupR1b, analyses: [dupR1b], manual: false }
  for (let i = 0; i < 10; i++) {
    const nextA = { engine: 'openai_vision', items: [{ item_id: 'it_0', name: '牛奶' }, { item_id: 'it_1', name: '牛奶' }] }
    pm3.captureDraft.analysis = nextA
    recordDraftAnalysis(pm3.captureDraft, nextA)
  }
  pm3.setData({
    fridgePhotoRef: base,
    fridgeCandidates: [{ itemId: 'it_0', name: '牛奶', amount: 1, unit: '盒' }, { itemId: 'it_1', name: '牛奶', amount: 1, unit: '盒' }],
    fridgeText: ''
  })
  pm3.removeFridgeCandidate({ currentTarget: { dataset: { index: 1 } } })
  pm3.captureDraft.safetyState = 'ok'
  pm3.captureDraft.current = () => true
  await pm3.persistFridgeCapture()
  assert.equal(pm3.local.fridgeItems[0].expiryDate, '2028-02-29')
  assert.equal(pm3.local.fridgeItems[0].expirySource, 'printed')
})

test('audit R16 all 6 fixes (idempotent rawCategory, shared stockOf rawCategory, keepItemIds on recrop, multi-replace manual expiry, bindfocus not edited, dupNames strict itemId)', async t => {
  // R16-B1: Double inventoryDisplay (cross-day onShow refresh) preserves rawCategory='干货'/'粮油干货'/'调味品'!
  const pantryRaw = [
    { name: '面粉', storedDate: '2026-12-30', category: '粮油干货' },
    { name: '孜然粒', storedDate: '2026-12-30', category: '调味品' },
    { name: '干香菇', storedDate: '2026-12-30', category: '干货' },
    { name: '干木耳', storedDate: '2026-12-30', expiryDate: '2027-01-10', expirySource: 'calculated', category: '干货' }
  ]
  const day4 = inventoryDisplay(pantryRaw, '2027-01-03')
  const day5 = inventoryDisplay(day4, '2027-01-04')
  for (const it of day5) {
    assert.equal(it.status, 'fresh', it.name)
    assert.equal(isEdibleFridgeItem(it, '2027-01-04'), true, it.name)
  }
  assert.equal(day5.find(i => i.name === '干香菇').rawCategory, '干货')
  assert.equal(day5.find(i => i.name === '面粉').rawCategory, '粮油干货')

  // R16-B2: shared-stock.stockOf preserves rawCategory instead of display category!
  const sharedStock = require('../miniprogram/utils/shared-stock')
  const copied = sharedStock.source({ local: {} }, { code: 'R1' }, day5)
  assert.equal(copied.find(i => i.name === '面粉').category, '粮油干货')
  assert.equal(copied.find(i => i.name === '孜然粒').category, '调味品')
  assert.equal(copied.find(i => i.name === '干香菇').category, '干货')
  assert.equal(copied.find(i => i.name === '干木耳').category, '干货')

  // R16-M1: Switch text->camera, recrop (keepItemIds), delete kept it_1, recrop again -> it_1 printed date stays dead!
  const pm1 = editor(t, 'fridge')
  pm1.data.todayKey = '2028-02-28'
  pm1.data.fridgeStoredDate = '2028-02-28'
  pm1.data.backendConfigured = false
  pm1.scanLocalPhoto = () => {}
  const dupR1 = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒' },
      { item_id: 'it_1', name: '牛奶', amount: 1, unit: '盒', expiry_date: '2028-03-15', expiry_source: 'printed' }
    ]
  }
  pm1.captureDraft = { path: jpeg, origPath: jpeg, analysis: dupR1, analyses: [dupR1], manual: false }
  pm1.setData({
    editorMode: 'camera',
    fridgeCandidates: [
      { itemId: 'it_0', name: '牛奶', amount: 1, unit: '盒' },
      { itemId: 'it_1', name: '牛奶', amount: 1, unit: '盒', expiryDate: '2028-03-15', expirySource: 'printed' }
    ],
    fridgeText: ''
  })
  pm1.switchEditorMode(event({ mode: 'text' }))
  pm1.switchToCameraMode()
  pm1.commitCrop(jpeg)
  assert.equal(pm1.data.fridgeCandidates[1].itemId, 'it_1')
  pm1.removeFridgeCandidate({ currentTarget: { dataset: { index: 1 } } })
  pm1.commitCrop(jpeg)
  pm1.setData({ fridgePhotoRef: base })
  pm1.captureDraft.safetyState = 'ok'
  pm1.captureDraft.current = () => true
  await pm1.persistFridgeCapture()
  assert.equal(pm1.local.fridgeItems[0].expiryDate, undefined)

  // R16-M2: Manual expiry survives TWO consecutive replaceFridgePhoto calls!
  const pm2 = editor(t, 'fridge')
  pm2.data.todayKey = '2028-02-28'
  pm2.data.backendConfigured = false
  pm2.scanLocalPhoto = () => {}
  pm2.captureDraft = { path: jpeg, manual: false }
  pm2.setData({
    editorMode: 'camera',
    fridgeCandidates: [{ name: '牛奶', amount: 1, unit: '盒' }],
    fridgeText: ''
  })
  pm2.pickCandidateExpiry({ currentTarget: { dataset: { index: 0 } }, detail: { value: '2028-02-29' } })
  pm2.switchEditorMode(event({ mode: 'text' }))
  pm2.selectImage = ({ success }) => success(jpeg)
  pm2.replaceFridgePhoto()
  assert.equal(pm2.data.fridgeCandidates[0].expiryDate, '2028-02-29')
  assert.equal(pm2.captureDraft.edited, true)
  pm2.replaceFridgePhoto()
  assert.equal(pm2.data.fridgeCandidates[0].expiryDate, '2028-02-29')
  assert.equal(pm2.data.fridgeCandidates[0].expirySource, 'manual')

  // R16-M3: Focusing empty textarea (bindfocus event) does NOT mark draft.edited=true!
  const pm3 = editor(t, 'fridge')
  pm3.data.todayKey = '2028-02-28'
  pm3.data.backendConfigured = false
  pm3.scanLocalPhoto = () => {}
  pm3.captureDraft = { path: jpeg, manual: false }
  pm3.setData({
    editorMode: 'camera',
    fridgeCandidates: [{ name: '牛奶', amount: 2, unit: '盒' }, { name: '牛奶布丁', amount: 1, unit: '盒', category: '乳品饮品' }],
    fridgeText: ''
  })
  pm3.switchEditorMode(event({ mode: 'text' }))
  pm3.keepFridgeEdits({ type: 'focus', detail: { value: '' } })
  assert.ok(!pm3.captureDraft.edited)
  pm3.selectImage = ({ success }) => success(jpeg)
  pm3.replaceFridgePhoto()
  assert.deepEqual(pm3.data.fridgeCandidates, [])

  // R16-M4: Shrinking duplicate-name recrop from [it_0(no date), it_1(printed)] to [it_0] (1..10x) & removing photo then deleting it_1 NEVER contaminates it_0!
  const pm4 = editor(t, 'fridge')
  pm4.data.todayKey = '2028-02-28'
  pm4.data.fridgeStoredDate = '2028-02-28'
  pm4.data.backendConfigured = false
  pm4.scanLocalPhoto = () => {}
  pm4.captureDraft = { path: jpeg, origPath: jpeg, analysis: dupR1, analyses: [dupR1], manual: false }
  for (let i = 0; i < 10; i++) {
    pm4.commitCrop(jpeg)
    pm4.captureDraft.analysis = { engine: 'openai_vision', items: [{ item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒' }] }
  }
  pm4.setData({ fridgePhotoRef: base, fridgeCandidates: [{ itemId: 'it_0', name: '牛奶', amount: 1, unit: '盒' }], fridgeText: '' })
  pm4.captureDraft.safetyState = 'ok'
  pm4.captureDraft.current = () => true
  await pm4.persistFridgeCapture()
  assert.equal(pm4.local.fridgeItems[0].expiryDate, undefined)

  const pm4b = editor(t, 'fridge')
  pm4b.data.todayKey = '2028-02-28'
  pm4b.data.fridgeStoredDate = '2028-02-28'
  pm4b.captureDraft = { path: jpeg, ref: base, analysis: dupR1, analyses: [dupR1], safetyState: 'ok', current: () => true }
  pm4b.setData({
    fridgeCandidates: [
      { itemId: 'it_0', name: '牛奶', amount: 1, unit: '盒' },
      { itemId: 'it_1', name: '牛奶', amount: 1, unit: '盒', expiryDate: '2028-03-15', expirySource: 'printed' }
    ],
    fridgeText: ''
  })
  pm4b.clearFridgePhoto()
  pm4b.removeFridgeCandidate({ currentTarget: { dataset: { index: 1 } } })
  await pm4b.persistFridgeCapture()
  assert.equal(pm4b.local.fridgeItems[0].expiryDate, undefined)
})

test('v3.4 Nosh Pro multi-dish recipe tags, selectItem switch, steps/flavor, pickAllIngredients, and AI Chef expiring/dish-photo helpers', async t => {
  const nosh = require('../miniprogram/dishmodel/nosh-capture')
  const { recipeSubject } = require('../miniprogram/utils/capture-mode')
  const agentHelper = require('../miniprogram/agent/helper')

  // 1. recipeSubject preserves flavor, cookTimeMin, and steps; dishSuggestions ignores dish-table items[] as ingredients
  const subj = recipeSubject({
    name: '葱油饼', kind: '食物', source: 'openai_vision',
    flavor: '酥脆咸香', cook_time_min: 20, steps: ['和面醒发', '抹油撒葱卷起煎至金黄'],
    items: ['面粉', '小葱'], alternatives: ['手抓饼']
  })
  assert.equal(subj.flavor, '酥脆咸香')
  assert.equal(subj.cookTimeMin, 20)
  assert.deepEqual(subj.steps, ['和面醒发', '抹油撒葱卷起煎至金黄'])
  const multiResult = {
    engine: 'openai_vision',
    subject: subj,
    ingredients: [{ name: '面粉', amount: 200, unit: '克', confidence: 0.9 }],
    items: [
      { item_id: 'dish_0', name: '葱油饼', kind: '食物', box: [100, 120, 520, 620], ingredients: ['面粉', '小葱'], flavor: '酥脆咸香', tip: '趁热吃更香' },
      { item_id: 'dish_1', name: '菠菜炒鸡蛋', kind: '食物', box: [540, 140, 920, 640], ingredients: ['菠菜', '鸡蛋'], flavor: '清淡鲜香', tip: '菠菜先焯水去涩' }
    ]
  }
  const p = editor(t, 'recipes')
  p.setData({ editorMode: 'camera', showFrameSource: true, draft: { title: '', notes: '', remark: '', ingredients: [] } })
  assert.deepEqual(p.dishSuggestions(null, { engine: 'openai_vision', items: multiResult.items }).dishPicks, [])
  assert.deepEqual(p.dishSuggestions(null, multiResult).dishPicks.map(r => r.name), ['面粉', '小葱'])

  // 2. Multi-dish applyAnalysis -> detectedTags -> selectItem updates subject, dishPicks, and auto-filled title (never overwrites manual title)
  const draft = p.captureDraft = {
    path: jpeg, origPath: jpeg, mediaId: 'm_dish_1', sourceToken: 'tok_dish_1',
    sourceExpiresAt: Date.now() + 60000, current: () => true, paint: fn => fn()
  }
  const detected = nosh.applyAnalysis(p, draft, multiResult)
  assert.equal(detected.length, 2)
  assert.deepEqual(detected[1].ingredients, ['菠菜', '鸡蛋'])
  await new Promise(r => setTimeout(r, 30))
  assert.equal(p.data.detectedTags.length, 2)
  nosh.selectItem(p, 'dish_1')
  assert.equal(p.data.subject.name, '菠菜炒鸡蛋')
  assert.equal(p.data.subject.flavor, '清淡鲜香')
  assert.equal(p.data.subject.tip, '菠菜先焯水去涩')
  assert.deepEqual(p.data.dishPicks.map(r => r.name), ['菠菜', '鸡蛋'])
  assert.equal(p.data.draft.title, '菠菜炒鸡蛋')
  assert.equal(p.autoFilledTitle, '菠菜炒鸡蛋')

  // Switching back to dish_0 updates auto-filled title, but manually editing title locks it against tag switch!
  nosh.selectItem(p, 'dish_0')
  assert.equal(p.data.draft.title, '葱油饼')
  p.editDraft({ currentTarget: { dataset: { field: 'title' } }, detail: { value: '我的秘制葱油饼' } })
  assert.equal(p.autoFilledTitle, '')
  nosh.selectItem(p, 'dish_1')
  assert.equal(p.data.draft.title, '我的秘制葱油饼')
  assert.equal(p.data.subject.name, '菠菜炒鸡蛋')

  // 3. useSubject populates draft.steps and allows alternative switch while auto-filled; pickAllIngredients adds all in one tap
  const p2 = editor(t, 'recipes')
  p2.setData({
    subject: subj,
    dishPicks: [
      { name: '面粉', amount: 200, unit: '克', source: '云端识别' },
      { name: '小葱', amount: 1, unit: '把', source: '云端识别' },
      { name: '面粉', amount: 100, unit: '克', source: '云端识别' }
    ],
    draft: { title: '', notes: '', remark: '', ingredients: [] }
  })
  p2.useSubject()
  assert.equal(p2.data.draft.title, '葱油饼')
  assert.deepEqual(p2.data.draft.steps, [{ text: '和面醒发' }, { text: '抹油撒葱卷起煎至金黄' }])
  p2.pickAllIngredients()
  assert.deepEqual(p2.data.draft.ingredients.map(i => i.name), ['面粉', '小葱'])
  assert.deepEqual(p2.data.dishPicks, [])
  p2.useSubject(event({ food: '手抓饼' }))
  assert.equal(p2.data.draft.title, '手抓饼')
  assert.deepEqual(p2.data.draft.steps, [])

  // 4. AI Chef QUICK_PROMPTS has dish_photo & expiringFridgeNames prioritizes soonest edible non-expired items
  assert.ok(agentHelper.QUICK_PROMPTS.some(x => x.id === 'dish_photo' && x.action === 'scan_dish_photo'))
  const exp = agentHelper.expiringFridgeNames([
    { name: '过期牛奶', expiryDate: '2026-12-29' },
    { name: '油壶', kind: '生活用品', expiryDate: '2026-12-30' },
    { name: '番茄', expiryDate: '2027-01-01' },
    { name: '鲜牛奶', expiryDate: '2026-12-30' },
    { name: '菠菜', freshness: 'priority' },
    { name: '牛肉', expiryDate: '2026-12-31' },
    { name: '土豆', expiryDate: '2027-01-20' }
  ], '2026-12-30')
  assert.deepEqual(exp, ['鲜牛奶', '牛肉', '番茄'])
})

test('audit v3.4 R1 all 6 frontend P1s + B-P1-4/B-P1-5 client & CloudFunction parity', async t => {
  const nosh = require('../miniprogram/dishmodel/nosh-capture')
  const { recipeSubject } = require('../miniprogram/utils/capture-mode')
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const live = require('../miniprogram/vision/live')
  const matte = require('../miniprogram/utils/frame-matte')
  const review = require('../miniprogram/utils/photo-review')

  // F-P1-1: useSubject fills { text } steps -> room-client sharedDish -> CloudFunction menuRoom addRecipe succeeds!
  const p1 = editor(t, 'recipes')
  const subj1 = recipeSubject({
    name: '葱油饼', kind: '食物', source: 'openai_vision',
    steps: ['和面醒发', '抹油撒葱卷起煎至金黄'], items: ['面粉', '小葱']
  })
  p1.setData({ subject: subj1, draft: { title: '', notes: '', remark: '', ingredients: [] } })
  p1.useSubject()
  assert.deepEqual(p1.data.draft.steps, [{ text: '和面醒发' }, { text: '抹油撒葱卷起煎至金黄' }])
  const sentRoom = []
  const remoteRooms = loadModule('../miniprogram/utils/room-client', {
    '../config': () => ({}),
    './backend-client': () => ({
      isConfigured: () => true,
      collabRoom: payload => { sentRoom.push(payload); return Promise.resolve({ room: { recipes: [], revision: 1 } }) }
    })
  })
  await remoteRooms.addRecipe({ code: 'ROOMSTEP', dish: { id: 'd_step_1', title: p1.data.draft.title, notes: '', ingredients: [], steps: p1.data.draft.steps } })
  assert.deepEqual(sentRoom[0].dish.steps, [{ text: '和面醒发' }, { text: '抹油撒葱卷起煎至金黄' }])
  // Legacy string steps also survive sharedDish() AND CloudFunction menuRoom!
  await remoteRooms.addRecipe({ code: 'ROOMSTEP', dish: { id: 'd_step_2', title: '手抓饼', notes: '', ingredients: [], steps: ['小火煎香'] } })
  assert.deepEqual(sentRoom[1].dish.steps, [{ text: '小火煎香' }])
  const docs = new Map()
  const cfDb = {
    runTransaction: fn => fn(cfDb),
    collection(col) {
      return {
        doc: id => ({
          get: async () => { const d = docs.get(col + ':' + id); if (!d) throw Object.assign(new Error('not found'), { errCode: -1 }); return { data: structuredClone(d) } },
          set: async ({ data }) => { docs.set(col + ':' + id, structuredClone(data)) },
          update: async ({ data }) => { const cur = docs.get(col + ':' + id) || {}; docs.set(col + ':' + id, structuredClone({ ...cur, ...data })) }
        }),
        add: async ({ data }) => { const id = data._id || ('id_' + docs.size); docs.set(col + ':' + id, structuredClone({ ...data, _id: id })); return { _id: id } },
        where: () => ({ limit: () => ({ get: async () => ({ data: [] }) }), get: async () => ({ data: [] }) })
      }
    }
  }
  const { main: cfRoomMain } = loadModule('../cloudfunctions/menuRoom/index', {
    'wx-server-sdk': () => ({ init() {}, database: () => cfDb, getWXContext: () => ({ OPENID: 'test' }) })
  })
  const created = await cfRoomMain({ action: 'create', hostName: '测试' })
  assert.ok(created.room?.code, created.error)
  const savedCf1 = await cfRoomMain({ action: 'addRecipe', code: created.room.code, dish: sentRoom[0].dish })
  assert.ok(!savedCf1.error && savedCf1.room.recipes[0].steps.length === 2)
  const savedCf2 = await cfRoomMain({ action: 'addRecipe', code: created.room.code, dish: { id: 'd_step_3', title: '煎饼', steps: ['摊匀翻面'] } })
  assert.ok(!savedCf2.error && savedCf2.room.recipes[1].steps[0].text === '摊匀翻面')

  // F-P1-2: Recropping right expired milk (it_1 -> renumbered it_0) NEVER steals left milk's future date!
  // Case A: With boxes + cropBox proving right milk -> inherits 2028-02-27 (expired, edible=false)!
  const p2a = editor(t, 'fridge')
  p2a.data.todayKey = '2028-02-28'
  p2a.data.fridgeStoredDate = '2028-02-28'
  p2a.data.backendConfigured = false
  p2a.scanLocalPhoto = () => {}
  const dualBoxes = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒', box: [50, 100, 420, 800], expiry_date: '2028-03-15', expiry_source: 'printed' },
      { item_id: 'it_1', name: '牛奶', amount: 1, unit: '盒', box: [560, 100, 940, 800], expiry_date: '2028-02-27', expiry_source: 'printed' }
    ]
  }
  p2a.captureDraft = { path: jpeg, origPath: jpeg, analysis: dualBoxes, analyses: [dualBoxes], imageSize: { width: 1000, height: 1000 }, box: [540, 80, 430, 760], manual: false }
  p2a.commitCrop(jpeg)
  p2a.captureDraft.current = () => true
  const cropResA = { engine: 'openai_vision', items: [{ item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒' }] }
  p2a.captureDraft.analysis = cropResA
  const itemsA = nosh.applyAnalysis(p2a, p2a.captureDraft, cropResA)
  p2a.setData({ fridgePhotoRef: base, fridgeCandidates: itemsA, fridgeText: '' })
  p2a.captureDraft.safetyState = 'ok'
  await p2a.persistFridgeCapture()
  assert.equal(p2a.local.fridgeItems[0].expiryDate, '2028-02-27')
  assert.equal(isEdibleFridgeItem(p2a.local.fridgeItems[0], '2028-02-28'), false)

  // Case B: Without boxes / ambiguous recrop -> never steals 2028-03-15, marks status='review', edible=false!
  const p2b = editor(t, 'fridge')
  p2b.data.todayKey = '2028-02-28'
  p2b.data.fridgeStoredDate = '2028-02-28'
  p2b.data.backendConfigured = false
  p2b.scanLocalPhoto = () => {}
  const dualNoBox = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒', expiry_date: '2028-03-15', expiry_source: 'printed' },
      { item_id: 'it_1', name: '牛奶', amount: 1, unit: '盒', expiry_date: '2028-02-27', expiry_source: 'printed' }
    ]
  }
  p2b.captureDraft = { path: jpeg, origPath: jpeg, analysis: dualNoBox, analyses: [dualNoBox], manual: false }
  p2b.commitCrop(jpeg)
  p2b.captureDraft.current = () => true
  const cropResB = { engine: 'openai_vision', items: [{ item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒' }] }
  p2b.captureDraft.analysis = cropResB
  const itemsB = nosh.applyAnalysis(p2b, p2b.captureDraft, cropResB)
  p2b.setData({ fridgePhotoRef: base, fridgeCandidates: itemsB, fridgeText: '' })
  p2b.captureDraft.safetyState = 'ok'
  await p2b.persistFridgeCapture()
  assert.notEqual(p2b.local.fridgeItems[0].expiryDate, '2028-03-15')
  assert.equal(p2b.local.fridgeItems[0].status, 'review')
  assert.equal(isEdibleFridgeItem(p2b.local.fridgeItems[0], '2028-02-28'), false)

  // F-P1-3: Tapping Dish #2 bubble cancels in-flight local scan & cloud supplement so late results never overwrite Dish #2!
  const p3 = editor(t, 'recipes')
  let resolveLocal, resolveSupp
  t.mock.method(review, 'subject', () => new Promise(r => { resolveLocal = r }))
  t.mock.method(api, 'analyzeCollabPhoto', () => new Promise(r => { resolveSupp = r }))
  p3.captureDraft = {
    path: jpeg, ref: base, baseRef: base, mediaId: 'm_f3', sourceToken: 'tok_f3',
    current: () => p3.captureDraft !== null, paint: fn => fn()
  }
  const multiDishRes = {
    engine: 'openai_vision',
    subject: { name: '葱油饼', kind: '食物' },
    items: [
      { item_id: 'dish_0', name: '葱油饼', box: [40, 80, 450, 820], ingredients: ['面粉', '小葱'] },
      { item_id: 'dish_1', name: '菠菜炒鸡蛋', box: [520, 80, 950, 820], ingredients: ['菠菜', '鸡蛋'] }
    ]
  }
  p3.captureDraft.objects = nosh.normalizeDetectedItems(multiDishRes, 'c_f3:')
  p3.captureDraft.focusedItem = 'dish_0'
  p3.setData({
    showFrameSource: true, photo: jpeg, photoRef: base,
    detectedTags: [{ itemId: 'dish_0', label: '葱油饼', selected: true }, { itemId: 'dish_1', label: '菠菜炒鸡蛋', selected: false }]
  })
  const pendingLocal = p3.scanLocalPhoto(jpeg)
  nosh.selectItem(p3, 'dish_1')
  assert.equal(p3.data.subject.name, '菠菜炒鸡蛋')
  assert.deepEqual(p3.data.dishPicks.map(x => x.name), ['菠菜', '鸡蛋'])
  resolveLocal({ name: '葱油饼', kind: '食物', source: 'semantic', items: ['面粉', '小葱'] })
  await pendingLocal
  assert.equal(p3.data.subject.name, '菠菜炒鸡蛋')
  assert.deepEqual(p3.data.dishPicks.map(x => x.name), ['菠菜', '鸡蛋'])
  // Now start analyzeDishPhoto supplement, then switch to Dish #0 while supplement is in flight!
  const pendingSupp = p3.analyzeDishPhoto()
  nosh.selectItem(p3, 'dish_0')
  assert.equal(p3.data.subject.name, '葱油饼')
  resolveSupp({ subject: { name: '菠菜炒鸡蛋', kind: '食物' }, ingredients: [{ name: '菠菜' }] })
  await pendingSupp
  assert.equal(p3.data.subject.name, '葱油饼')
  assert.deepEqual(p3.data.dishPicks.map(x => x.name), ['面粉', '小葱'])

  // F-P1-4: Retake / releaseCapture clears stale auto-filled title & steps (preserving manual title/steps); re-tapping same dish keeps auto steps!
  const p4 = editor(t, 'recipes')
  p4.setData({ subject: subj1, draft: { title: '', notes: '', remark: '', ingredients: [] }, showFrameSource: true })
  p4.useSubject()
  assert.equal(p4.autoFilledStepTitle, '葱油饼')
  assert.equal(p4.data.draft.steps.length, 2)
  // Re-tapping the SAME main dish bubble keeps autoFilledStepTitle & steps
  p4.captureDraft = {
    path: jpeg, ref: base, baseRef: base, objects: nosh.normalizeDetectedItems(multiDishRes, 'c_f4:'),
    focusedItem: 'dish_0', current: () => p4.captureDraft !== null
  }
  p4.setData({ detectedTags: [{ itemId: 'dish_0', label: '葱油饼', selected: true }, { itemId: 'dish_1', label: '菠菜炒鸡蛋', selected: false }] })
  nosh.selectItem(p4, 'dish_0')
  assert.equal(p4.data.draft.steps.length, 2)
  assert.equal(p4.autoFilledStepTitle, '葱油饼')
  // Retake / releaseCapture clears BOTH auto-filled title AND stale auto-filled steps so next dish fills cleanly!
  p4.releaseCapture()
  assert.equal(p4.data.draft.title, '')
  assert.deepEqual(p4.data.draft.steps, [])
  assert.equal(p4.autoFilledStepTitle, '')
  p4.setData({
    subject: recipeSubject({ name: '红烧肉', kind: '食物', source: 'openai_vision', steps: ['焯水炒糖色', '小火慢炖40分钟'] })
  })
  p4.useSubject()
  assert.equal(p4.data.draft.title, '红烧肉')
  assert.deepEqual(p4.data.draft.steps, [{ text: '焯水炒糖色' }, { text: '小火慢炖40分钟' }])
  // Manual title edit clears mismatched auto-filled steps while keeping user's manual title on releaseCapture!
  p4.editDraft({ currentTarget: { dataset: { field: 'title' } }, detail: { value: '菠菜炒鸡蛋' } })
  assert.equal(p4.data.draft.title, '菠菜炒鸡蛋')
  assert.deepEqual(p4.data.draft.steps, [])
  assert.equal(p4.autoFilledStepTitle, '')
  // Manual/loaded steps (autoFilledStepTitle='') and manual title are NEVER cleared by releaseCapture!
  p4.setData({ 'draft.steps': [{ text: '自创秘方步骤' }] })
  p4.releaseCapture()
  assert.equal(p4.data.draft.title, '菠菜炒鸡蛋')
  assert.deepEqual(p4.data.draft.steps, [{ text: '自创秘方步骤' }])

  // F-P1-5: Single-dish cutout awaits media download before unlocking itemCutting, and switching to Dish B detaches Dish A's cutout ref!
  const p5 = editor(t, 'recipes')
  const refDishA = 'collab-media://m_aaaa1111bbbb2222'
  let resolveImgA
  t.mock.method(api, 'analyzeCollabPhoto', async () => ({ refined_ref: refDishA }))
  t.mock.method(media, 'resolveMediaRef', () => new Promise(r => { resolveImgA = r }))
  p5.captureDraft = {
    path: jpeg, ref: base, baseRef: base, mediaId: 'm_f5', sourceToken: 'tok_f5',
    objects: nosh.normalizeDetectedItems(multiDishRes, 'c_f5:'), focusedItem: 'dish_0',
    current: () => p5.captureDraft !== null, paint: fn => fn()
  }
  p5.setData({
    showFrameSource: true, photo: jpeg, photoRef: base,
    detectedTags: [{ itemId: 'dish_0', label: '葱油饼', selected: true }, { itemId: 'dish_1', label: '菠菜炒鸡蛋', selected: false }]
  })
  const cuttingP = nosh.cutoutItem(p5)
  await new Promise(r => setImmediate(r))
  // While resolveMediaRef is still downloading, itemCutting remains true & selectItem is blocked & photoRef is not bound prematurely!
  assert.equal(p5.data.itemCutting, true)
  assert.equal(p5.data.photoRef, base)
  nosh.selectItem(p5, 'dish_1')
  assert.equal(p5.captureDraft.focusedItem, 'dish_0')
  resolveImgA('wxfile://usr/dishA_sticker.png')
  await cuttingP
  assert.equal(p5.data.itemCutting, false)
  assert.equal(p5.data.photoRef, refDishA)
  assert.equal(p5.captureDraft.cutoutItemId, 'dish_0')
  // Now user returns to whole-table tags and switches to Dish B -> Dish A's single-cutout ref is detached back to baseRef!
  p5.setData({ showFrameSource: true })
  nosh.selectItem(p5, 'dish_1')
  assert.equal(p5.captureDraft.focusedItem, 'dish_1')
  assert.equal(p5.data.photoRef, base)
  assert.equal(p5.captureDraft.ref, base)
  assert.equal(p5.captureDraft.cutoutItemId, '')

  // F-P1-6: Live camera stable table:true runs whole-table cloud multi-dish recognition online (instead of skipping to manual crop)!
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 2000 })
  t.mock.method(matte, 'original', () => jpeg)
  t.mock.method(matte, 'preview', () => 'data:image/png;base64,iVBORw0KGgo=')
  t.mock.method(require('../miniprogram/vision/quick'), 'match', () => null)
  const tracker = live.tracking({}, () => {}, false, async () => ({ table: true }))
  const frameBuf = { width: 160, height: 160, data: new Uint8Array(160 * 160 * 4).fill(88).buffer }
  await tracker.frame(frameBuf)
  t.mock.timers.tick(130)
  await tracker.frame(frameBuf)
  const snap = tracker.snapshot()
  assert.ok(snap && snap.match?.table === true)
  const p6 = editor(t, 'recipes')
  p6.data.editorMode = 'camera'
  p6.data.backendConfigured = true
  p6.frameWatch = { scope: p6.fridgeScope, target: 'recipes', tracker, jpegReady: true }
  const uploadCalls = []
  p6.cutoutCapture = async photo => {
    uploadCalls.push(photo)
    p6.captureDraft.analysis = multiDishRes
    return base
  }
  const pendingShot = p6.captureWithCamera()
  t.mock.timers.tick(10)
  await pendingShot
  await new Promise(r => setImmediate(r))
  assert.equal(uploadCalls.length, 1)
  assert.equal(p6.data.tablePhoto, false)
  assert.equal(p6.data.subject.name, '葱油饼')
  t.mock.timers.reset()

  // B-P1-4 client & CloudFunction parity: re-scanning stale 鸡胸肉 300g with amount=null preserves storedDate='2026-12-24'!
  const localMerged = mergeLocalFridgeItems(
    [{ name: '鸡胸肉', amount: 300, unit: 'g', storedDate: '2026-12-24', category: '肉禽' }],
    [{ name: '鸡胸肉', amount: null, unit: '', storedDate: '2026-12-31', category: '肉禽' }],
    [], '2026-12-31'
  )
  assert.equal(localMerged[0].amount, 300)
  assert.equal(localMerged[0].storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(localMerged[0], '2026-12-31'), false)
  const roomMerged = rooms.applyFridgeChange(
    [{ name: '鸡胸肉', amount: 300, unit: 'g', storedDate: '2026-12-24', category: '肉禽' }],
    { added: [{ name: '鸡胸肉', amount: null, unit: '', storedDate: '2026-12-31', category: '肉禽' }] }
  )
  assert.equal(roomMerged[0].storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(roomMerged[0], '2026-12-31'), false)
  const cfFridge = menuRoom()
  await cfFridge({ added: [{ name: '鸡胸肉', amount: 300, unit: 'g', storedDate: '2026-12-24', category: '肉禽' }] })
  const cfRescan = await cfFridge({ added: [{ name: '鸡胸肉', amount: null, unit: '', storedDate: '2026-12-31', category: '肉禽' }] })
  const cfChicken = cfRescan.room.items.find(i => i.name === '鸡胸肉')
  assert.equal(cfChicken.amount, 300)
  assert.equal(cfChicken.storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(cfChicken, '2026-12-31'), false)

  // B-P1-5 frontend parity: weak category '其他' still catches all 8 meat/seafood items while sparing plant lookalikes!
  for (const name of ['牛仔骨', '牛舌', '青口', '海虹', '贻贝', '乌贼', '花螺', '鲜贝']) {
    assert.equal(isEdibleFridgeItem({ name, category: '其他', storedDate: '2026-12-27' }, '2026-12-31'), false, name)
    assert.equal(isEdibleFridgeItem({ name, category: '其他', storedDate: '2026-12-27', expiryDate: '2027-01-05', expirySource: 'calculated' }, '2026-12-31'), false, name)
  }
  for (const safe of ['牛肝菌', '牛油果', '牛角包', '贝贝南瓜', '螺蛳粉']) {
    assert.equal(isEdibleFridgeItem({ name: safe, category: '其他', storedDate: '2026-12-27' }, '2026-12-31'), true, safe)
  }
})

test('audit v3.4 R2 all 8 frontend & parity P1 fixes', async t => {
  const nosh = require('../miniprogram/dishmodel/nosh-capture')
  const { recipeSubject } = require('../miniprogram/utils/capture-mode')
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')

  // R2-F1: Consecutive recrops (right expired milk gen=1, edit amount -> recrop left gen=2) uses gen=1 cropBox, NOT gen=2!
  const pr1 = editor(t, 'fridge')
  pr1.data.todayKey = '2028-02-28'
  pr1.data.fridgeStoredDate = '2028-02-28'
  pr1.data.backendConfigured = false
  pr1.scanLocalPhoto = () => {}
  const dualR2 = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒', box: [50, 100, 420, 800], expiry_date: '2028-03-15', expiry_source: 'printed' },
      { item_id: 'it_1', name: '牛奶', amount: 1, unit: '盒', box: [560, 100, 940, 800], expiry_date: '2028-02-27', expiry_source: 'printed' }
    ]
  }
  pr1.captureDraft = { path: jpeg, origPath: jpeg, analysis: dualR2, analyses: [dualR2], imageSize: { width: 1000, height: 1000 }, box: [540, 80, 430, 760], manual: false }
  pr1.commitCrop(jpeg)
  pr1.captureDraft.current = () => true
  const rightCropRes = { engine: 'openai_vision', items: [{ item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒' }] }
  pr1.captureDraft.analysis = rightCropRes
  const cands1 = nosh.applyAnalysis(pr1, pr1.captureDraft, rightCropRes)
  pr1.setData({ fridgeCandidates: cands1, fridgeText: '' })
  // User edits amount (manual=true) so candidate (cropGen=1) is kept across a 2nd crop onto the LEFT milk!
  pr1.captureDraft.manual = true
  pr1.captureDraft.imageSize = { width: 1000, height: 1000 }
  pr1.captureDraft.box = [30, 80, 410, 760]
  pr1.commitCrop(jpeg)
  pr1.captureDraft.current = () => true
  pr1.captureDraft.safetyState = 'ok'
  pr1.setData({ fridgePhotoRef: base })
  await pr1.persistFridgeCapture()
  assert.equal(pr1.local.fridgeItems[0].expiryDate, '2028-02-27')
  assert.equal(isEdibleFridgeItem(pr1.local.fridgeItems[0], '2028-02-28'), false)

  // R2-F2: Dateless candidate WITHOUT itemId AND typed '牛奶' after recrop never steal left milk's 2028-03-15!
  const pr2 = editor(t, 'fridge')
  pr2.data.todayKey = '2028-02-28'
  pr2.data.fridgeStoredDate = '2028-02-28'
  pr2.data.backendConfigured = false
  pr2.scanLocalPhoto = () => {}
  const dualHalf = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒', expiry_date: '2028-03-15', expiry_source: 'printed' },
      { item_id: 'it_1', name: '牛奶', amount: 1, unit: '盒' }
    ]
  }
  pr2.captureDraft = { path: jpeg, origPath: jpeg, analysis: dualHalf, analyses: [dualHalf], manual: false }
  pr2.commitCrop(jpeg)
  pr2.captureDraft.current = () => true
  pr2.captureDraft.safetyState = 'ok'
  pr2.setData({ fridgePhotoRef: base, fridgeCandidates: [{ name: '牛奶', amount: 1, unit: '盒' }], fridgeText: '牛奶 1盒' })
  await pr2.persistFridgeCapture()
  assert.notEqual(pr2.local.fridgeItems[0].expiryDate, '2028-03-15')
  assert.equal(pr2.local.fridgeItems[0].status, 'review')
  assert.equal(isEdibleFridgeItem(pr2.local.fridgeItems[0], '2028-02-28'), false)

  // R2-F3 & R2-F4: 杏鲍菇/牛心包菜/quantity-less 鸡胸肉/misclassified 粮油 牛里脊 preserve 2026-12-24, AND strong-category conflict flags review!
  const cfFridge = menuRoom()
  const seedPerish = [
    { name: '鸡胸肉', amount: null, unit: '', storedDate: '2026-12-24', category: '肉禽' },
    { name: '牛里脊', amount: 300, unit: 'g', storedDate: '2026-12-24', category: '其他' },
    { name: '杏鲍菇', amount: 100, unit: 'g', storedDate: '2026-12-24', category: '其他' },
    { name: '牛心包菜', amount: 1, unit: '颗', storedDate: '2026-12-24', category: '其他' },
    { name: '肉末豆腐', amount: 100, unit: 'g', storedDate: '2026-12-30', category: '蛋奶豆品' }
  ]
  const rescanPerish = [
    { name: '鸡胸肉', amount: null, unit: '', storedDate: '2026-12-31', category: '肉禽' },
    { name: '牛里脊', amount: null, unit: '', storedDate: '2026-12-31', category: '粮油' },
    { name: '杏鲍菇', amount: null, unit: '', storedDate: '2026-12-31', category: '其他' },
    { name: '牛心包菜', amount: null, unit: '', storedDate: '2026-12-31', category: '其他' },
    { name: '肉末豆腐', amount: null, unit: '', storedDate: '2026-12-31', category: '肉禽' }
  ]
  const locM = mergeLocalFridgeItems(seedPerish, rescanPerish, [], '2026-12-31')
  const roomM = rooms.applyFridgeChange(seedPerish, { added: rescanPerish })
  await cfFridge({ added: seedPerish })
  const cfM = (await cfFridge({ added: rescanPerish })).room.items
  for (const list of [locM, roomM, cfM]) {
    const byName = Object.fromEntries(list.map(i => [i.name, i]))
    for (const n of ['鸡胸肉', '牛里脊', '杏鲍菇', '牛心包菜']) {
      assert.equal(byName[n].storedDate, '2026-12-24', n)
      assert.equal(isEdibleFridgeItem(byName[n], '2026-12-31'), false, n)
    }
    assert.equal(byName['肉末豆腐'].status, 'review')
    assert.equal(isEdibleFridgeItem(byName['肉末豆腐'], '2026-12-31'), false)
  }

  // R2-F6: Slow single-dish cutout download (>16s timeout) invalidates displaySeq so late resolution CANNOT overwrite photoRef!
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const pr6 = editor(t, 'recipes')
  const lateRef = 'collab-media://m_deadbeef11112222'
  let resolveLate
  t.mock.method(api, 'analyzeCollabPhoto', async () => ({ refined_ref: lateRef }))
  t.mock.method(media, 'resolveMediaRef', () => new Promise(r => { resolveLate = r }))
  pr6.captureDraft = {
    path: jpeg, ref: base, baseRef: base, mediaId: 'm_r2f6', sourceToken: 'tok_r2f6',
    objects: [{ itemId: 'd0', name: '葱油饼', box: [40, 80, 450, 820] }], focusedItem: 'd0',
    current: () => pr6.captureDraft !== null, paint: fn => fn()
  }
  pr6.setData({ showFrameSource: true, photo: jpeg, photoRef: base, detectedTags: [{ itemId: 'd0', label: '葱油饼', selected: true }] })
  const slowCut = nosh.cutoutItem(pr6)
  await new Promise(r => setImmediate(r))
  // Still locked at 10s (past old 8s timeout!)
  t.mock.timers.tick(10000)
  await new Promise(r => setImmediate(r))
  assert.equal(pr6.data.itemCutting, true)
  // Times out at 16s and invalidates displaySeq
  t.mock.timers.tick(7000)
  await slowCut
  assert.equal(pr6.data.itemCutting, false)
  assert.equal(pr6.data.photoRef, base)
  // Late resolve AFTER timeout MUST NOT write lateRef or overwrite photo!
  resolveLate('wxfile://usr/late_sticker.png')
  await new Promise(r => setImmediate(r))
  assert.equal(pr6.data.photoRef, base)
  assert.equal(pr6.captureDraft.ref, base)
  t.mock.timers.reset()

  // R2-F7: Alternative dish name in useSubject detaches Dish A cutout, AND selectItem->showOriginal never displays Dish A's cloudPath!
  const pr7 = editor(t, 'recipes')
  const refA = 'collab-media://m_aaaa9999bbbb8888'
  pr7.captureDraft = {
    path: jpeg, ref: refA, baseRef: base, baseCloudPath: 'wxfile://usr/table_cutout.png', baseCutout: true,
    cloudPath: 'wxfile://usr/dishA_only.png', cutout: true, cutoutItemId: 'd0', nosh,
    objects: [
      { itemId: 'd0', name: '葱油饼', box: [40, 80, 450, 820], ingredients: ['面粉'] },
      { itemId: 'd1', name: '菠菜炒鸡蛋', box: [520, 80, 950, 820], ingredients: ['菠菜'] }
    ],
    focusedItem: 'd0', current: () => pr7.captureDraft !== null
  }
  pr7.setData({
    showFrameSource: true, photo: jpeg, photoRef: refA, cloudPhoto: true,
    detectedTags: [{ itemId: 'd0', label: '葱油饼', selected: true }, { itemId: 'd1', label: '菠菜炒鸡蛋', selected: false }],
    subject: recipeSubject({ name: '葱油饼', kind: '食物', source: 'openai_vision', alternatives: ['手抓饼'] }),
    draft: { title: '', notes: '', remark: '', ingredients: [] }
  })
  // Switch via bubble to Dish B, then toggle showOriginal ("看抠图") -> shows table_cutout, NEVER dishA_only!
  nosh.selectItem(pr7, 'd1')
  assert.equal(pr7.data.photoRef, base)
  assert.equal(pr7.captureDraft.cloudPath, 'wxfile://usr/table_cutout.png')
  pr7.showOriginal()
  assert.equal(pr7.data.photo, 'wxfile://usr/table_cutout.png')
  // Now re-bind Dish A cutout and switch via useSubject alternative ('手抓饼') -> detaches Dish A ref too!
  pr7.captureDraft.cutoutItemId = 'd0'
  pr7.captureDraft.ref = refA
  pr7.setData({
    photoRef: refA, 'draft.title': '',
    subject: recipeSubject({ name: '葱油饼', kind: '食物', source: 'openai_vision', alternatives: ['手抓饼'] })
  })
  pr7.useSubject(event({ food: '手抓饼' }))
  assert.equal(pr7.data.draft.title, '手抓饼')
  assert.equal(pr7.data.photoRef, base)
  assert.equal(pr7.captureDraft.cutoutItemId, '')

  // R2-F8: Online table:true receiving unusable fallback guesses falls back to chooseDishArea() (tablePhoto=true)!
  const pr8 = editor(t, 'recipes')
  pr8.data.editorMode = 'camera'
  pr8.data.backendConfigured = true
  pr8.cutoutCapture = async () => {
    pr8.captureDraft.analysis = { engine: 'fallback', ingredients: [{ name: '米饭', confidence: 0.25 }] }
    return base
  }
  await pr8.captureFrame({ match: { table: true }, verified: true, jpeg }, Date.now())
  await new Promise(r => setImmediate(r))
  assert.equal(pr8.data.tablePhoto, true)
  assert.equal(pr8.data.subject, null)
})

test('audit v3.4 R3 all 6 frontend P1s + B3 client/CF parity', async t => {
  const nosh = require('../miniprogram/dishmodel/nosh-capture')
  const { recipeSubject } = require('../miniprogram/utils/capture-mode')
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const review = require('../miniprogram/utils/photo-review')

  // R3-F1: Consecutive recrops with NO-itemId local candidate & typed text keep gen=1 cropBox (2028-02-27), NEVER 2028-03-15!
  const dualBoxes = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒', box: [50, 100, 420, 800], expiry_date: '2028-03-15', expiry_source: 'printed' },
      { item_id: 'it_1', name: '牛奶', amount: 1, unit: '盒', box: [560, 100, 940, 800], expiry_date: '2028-02-27', expiry_source: 'printed' }
    ]
  }
  const f1a = editor(t, 'fridge')
  f1a.data.todayKey = '2028-02-28'
  f1a.data.fridgeStoredDate = '2028-02-28'
  f1a.data.backendConfigured = false
  f1a.scanLocalPhoto = () => {}
  f1a.captureDraft = { path: jpeg, origPath: jpeg, analysis: dualBoxes, analyses: [dualBoxes], imageSize: { width: 1000, height: 1000 }, box: [540, 80, 430, 760], manual: false }
  f1a.commitCrop(jpeg)
  // Simulate local candidate created at gen=1 (NO itemId!), edited -> manual=true -> 2nd crop onto LEFT milk!
  f1a.setData({ fridgeCandidates: [{ name: '牛奶', amount: 1, unit: '盒', cropGen: 1 }], fridgeText: '' })
  f1a.captureDraft.manual = true
  f1a.captureDraft.imageSize = { width: 1000, height: 1000 }
  f1a.captureDraft.box = [30, 80, 410, 760]
  f1a.commitCrop(jpeg)
  f1a.captureDraft.current = () => true
  f1a.captureDraft.safetyState = 'ok'
  f1a.setData({ fridgePhotoRef: base })
  await f1a.persistFridgeCapture()
  assert.equal(f1a.local.fridgeItems[0].expiryDate, '2028-02-27')
  assert.equal(isEdibleFridgeItem(f1a.local.fridgeItems[0], '2028-02-28'), false)

  // Typed text entered at gen=1 before cropping left at gen=2 also resolves against gen=1 right box!
  const f1b = editor(t, 'fridge')
  f1b.data.todayKey = '2028-02-28'
  f1b.data.fridgeStoredDate = '2028-02-28'
  f1b.data.backendConfigured = false
  f1b.scanLocalPhoto = () => {}
  f1b.captureDraft = { path: jpeg, origPath: jpeg, analysis: dualBoxes, analyses: [dualBoxes], imageSize: { width: 1000, height: 1000 }, box: [540, 80, 430, 760], manual: false }
  f1b.commitCrop(jpeg)
  f1b.editFridgeText({ detail: { value: '牛奶 1盒' } })
  f1b.captureDraft.imageSize = { width: 1000, height: 1000 }
  f1b.captureDraft.box = [30, 80, 410, 760]
  f1b.commitCrop(jpeg)
  f1b.captureDraft.current = () => true
  f1b.captureDraft.safetyState = 'ok'
  f1b.setData({ fridgePhotoRef: base })
  await f1b.persistFridgeCapture()
  assert.equal(f1b.local.fridgeItems[0].expiryDate, '2028-02-27')
  assert.equal(isEdibleFridgeItem(f1b.local.fridgeItems[0], '2028-02-28'), false)

  // R3-F2: Original detects ONLY left milk (box left, 2028-03-15); recropping disjoint right milk NEVER inherits 2028-03-15!
  const f2 = editor(t, 'fridge')
  f2.data.todayKey = '2028-02-28'
  f2.data.fridgeStoredDate = '2028-02-28'
  f2.data.backendConfigured = false
  f2.scanLocalPhoto = () => {}
  const singleLeft = {
    engine: 'openai_vision',
    items: [{ item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒', box: [50, 100, 420, 800], expiry_date: '2028-03-15', expiry_source: 'printed' }]
  }
  f2.captureDraft = { path: jpeg, origPath: jpeg, analysis: singleLeft, analyses: [singleLeft], imageSize: { width: 1000, height: 1000 }, box: [560, 100, 380, 700], manual: false }
  f2.commitCrop(jpeg)
  f2.captureDraft.current = () => true
  f2.captureDraft.safetyState = 'ok'
  f2.setData({ fridgePhotoRef: base, fridgeCandidates: [{ name: '牛奶', amount: 1, unit: '盒', cropGen: 1 }], fridgeText: '牛奶 1盒' })
  await f2.persistFridgeCapture()
  assert.notEqual(f2.local.fridgeItems[0].expiryDate, '2028-03-15')
  assert.equal(f2.local.fridgeItems[0].status, 'review')
  assert.equal(isEdibleFridgeItem(f2.local.fridgeItems[0], '2028-02-28'), false)

  // R3-F3: clearFridgePhoto() after recrop preserves cross-crop isolation (typed '牛奶' stays review, NEVER steals 2028-03-15)!
  const f3 = editor(t, 'fridge')
  f3.data.todayKey = '2028-02-28'
  f3.data.fridgeStoredDate = '2028-02-28'
  f3.data.backendConfigured = false
  f3.scanLocalPhoto = () => {}
  const dualNoBox = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒', expiry_date: '2028-03-15', expiry_source: 'printed' },
      { item_id: 'it_1', name: '牛奶', amount: 1, unit: '盒' }
    ]
  }
  f3.captureDraft = { path: jpeg, origPath: jpeg, analysis: dualNoBox, analyses: [dualNoBox], manual: false }
  f3.commitCrop(jpeg)
  f3.editFridgeText({ detail: { value: '牛奶 1盒' } })
  f3.clearFridgePhoto()
  await f3.persistFridgeCapture()
  assert.notEqual(f3.local.fridgeItems[0].expiryDate, '2028-03-15')
  assert.equal(f3.local.fridgeItems[0].status, 'review')
  assert.equal(isEdibleFridgeItem(f3.local.fridgeItems[0], '2028-02-28'), false)

  // R3-F4: Photo capture save preserves strong category '蛋奶豆品' on '素鸡肉' so conflict against existing '肉禽' flags review!
  const f4 = editor(t, 'fridge')
  f4.data.todayKey = '2028-02-28'
  f4.data.fridgeStoredDate = '2028-02-28'
  f4.local.fridgeItems = [{ name: '素鸡肉', amount: 100, unit: 'g', storedDate: '2028-02-28', category: '肉禽' }]
  f4.captureDraft = { path: jpeg, ref: base, safetyState: 'ok', current: () => true }
  f4.setData({ fridgePhotoRef: base, fridgeCandidates: [{ name: '素鸡肉', amount: null, unit: '', category: '蛋奶豆品' }], fridgeText: '' })
  await f4.persistFridgeCapture()
  assert.equal(f4.local.fridgeItems[0].status, 'review')
  assert.equal(isEdibleFridgeItem(f4.local.fridgeItems[0], '2028-02-28'), false)

  // R3-F5: Selecting alternative dish in useSubject WHILE Dish A single-cutout download is in flight cancels late sticker bind!
  const f5 = editor(t, 'recipes')
  const refDishA = 'collab-media://m_cccc1111dddd2222'
  let resolveA
  t.mock.method(api, 'analyzeCollabPhoto', async () => ({ refined_ref: refDishA }))
  t.mock.method(media, 'resolveMediaRef', () => new Promise(r => { resolveA = r }))
  f5.captureDraft = {
    path: jpeg, ref: base, baseRef: base, mediaId: 'm_f5r3', sourceToken: 'tok_f5r3', nosh,
    objects: [{ itemId: 'd0', name: '葱油饼', box: [40, 80, 450, 820] }], focusedItem: 'd0',
    current: () => f5.captureDraft !== null, paint: fn => fn()
  }
  f5.setData({
    showFrameSource: true, photo: jpeg, photoRef: base,
    detectedTags: [{ itemId: 'd0', label: '葱油饼', selected: true }],
    subject: recipeSubject({ name: '葱油饼', kind: '食物', source: 'openai_vision', alternatives: ['菠菜炒鸡蛋'] }),
    draft: { title: '', notes: '', remark: '', ingredients: [] }
  })
  const pendingCut = nosh.cutoutItem(f5)
  await new Promise(r => setImmediate(r))
  assert.equal(f5.data.itemCutting, true)
  // User taps alternative dish name BEFORE Dish A's download resolves!
  f5.useSubject(event({ food: '菠菜炒鸡蛋' }))
  assert.equal(f5.data.draft.title, '菠菜炒鸡蛋')
  resolveA('wxfile://usr/dishA_late.png')
  await pendingCut
  assert.equal(f5.data.photoRef, base)
  assert.equal(f5.captureDraft.ref, base)
  assert.notEqual(f5.data.photo, 'wxfile://usr/dishA_late.png')

  // R3-F6: Cloud finishes FIRST with unusable fallback guess, THEN local scan returns table:true -> still enters chooseDishArea()!
  const f6 = editor(t, 'recipes')
  f6.data.editorMode = 'camera'
  f6.data.backendConfigured = true
  let resolveLocalF6
  t.mock.method(review, 'subject', () => new Promise(r => { resolveLocalF6 = r }))
  f6.cutoutCapture = async () => {
    f6.captureDraft.analysis = { engine: 'fallback', ingredients: [{ name: '米饭', confidence: 0.25 }] }
    f6.setData({ cloudPhoto: true })
    return base
  }
  f6.captureDraft = { path: jpeg, started: Date.now(), ready: Date.now(), table: false }
  const procP = f6.processCapture(jpeg)
  await new Promise(r => setImmediate(r))
  resolveLocalF6({ table: true })
  await procP
  assert.equal(f6.data.tablePhoto, true)

  // R3-B3 client & CF parity: 牛肝/牛心/杏鲍菇/牛心包菜/牛奶 (其他->粮油) keep storedDate='2026-12-24'!
  const cfR3 = menuRoom()
  const seedR3 = ['牛肝', '牛心', '杏鲍菇', '牛心包菜', '牛奶'].map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-24', category: '其他' }))
  const rescanR3 = ['牛肝', '牛心', '杏鲍菇', '牛心包菜', '牛奶'].map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-31', category: '粮油' }))
  const locR3 = mergeLocalFridgeItems(seedR3, rescanR3, [], '2026-12-31')
  const roomR3 = rooms.applyFridgeChange(seedR3, { added: rescanR3 })
  await cfR3({ added: seedR3 })
  const cfResR3 = (await cfR3({ added: rescanR3 })).room.items
  for (const list of [locR3, roomR3, cfResR3]) {
    for (const it of list) {
      assert.equal(it.storedDate, '2026-12-24', it.name)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, it.name)
    }
  }
})

test('audit v3.4 R4 all 3 frontend P1s (per-item typedGens, future-gen isolation, post-clear remove) + B3 fresh produce parity', async t => {
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem } = require('../miniprogram/utils/fridge')
  const rooms = require('../miniprogram/utils/room-client')
  const seedOldMilk = () => [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', category: '蛋奶豆品' }]

  // R4-P1-1: Gen-1 types '鸡蛋 2个' on left box; Gen-2 crops disjoint right box and APPENDS '、牛奶' -> '牛奶' gets gen=2, refuses gen=0 left date, marks review!
  for (const removeBeforeSave of [false, true]) {
    const p1 = editor(t, 'fridge')
    p1.data.todayKey = '2026-12-31'
    p1.data.fridgeStoredDate = '2026-12-31'
    p1.data.backendConfigured = false
    p1.scanLocalPhoto = () => {}
    p1.local.fridgeItems = seedOldMilk()
    const g0Left = {
      engine: 'openai_vision',
      items: [{ item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒', box: [50, 100, 420, 800], expiry_date: '2027-01-15', expiry_source: 'printed' }]
    }
    p1.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0Left, analyses: [g0Left], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
    p1.commitCrop(jpeg) // gen=1 (left)
    p1.editFridgeText({ detail: { value: '鸡蛋 2个' } })
    p1.captureDraft.imageSize = { width: 1000, height: 1000 }
    p1.captureDraft.box = [560, 100, 380, 700]
    p1.commitCrop(jpeg) // gen=2 (right)
    p1.captureDraft.analysis = { engine: 'openai_vision', items: [{ item_id: 'r0', name: '牛奶', amount: 1, unit: '盒' }] }
    p1.captureDraft.analyses.push({ ...p1.captureDraft.analysis, _cropGen: 2 })
    p1.editFridgeText({ detail: { value: '鸡蛋 2个、牛奶' } })
    p1.captureDraft.current = () => true
    p1.captureDraft.safetyState = 'ok'
    p1.setData({ fridgePhotoRef: base })
    if (removeBeforeSave) p1.clearFridgePhoto()
    await p1.persistFridgeCapture()
    const m1 = p1.local.fridgeItems.find(i => i.name === '牛奶')
    assert.notEqual(m1.expiryDate, '2027-01-15', String(removeBeforeSave))
    assert.equal(m1.storedDate, '2026-12-24', String(removeBeforeSave))
    assert.equal(m1.status, 'review', String(removeBeforeSave))
    assert.equal(isEdibleFridgeItem(m1, '2026-12-31'), false, String(removeBeforeSave))
  }

  // R4-P1-2: Gen-1 kept candidate (with or without itemId) NEVER inherits future Gen-2 crop's expiry date!
  for (const withId of [true, false]) {
    const p2 = editor(t, 'fridge')
    p2.data.todayKey = '2026-12-31'
    p2.data.fridgeStoredDate = '2026-12-31'
    p2.data.backendConfigured = false
    p2.scanLocalPhoto = () => {}
    p2.local.fridgeItems = seedOldMilk()
    const g0Right = {
      engine: 'openai_vision',
      items: [{ item_id: 'r0', name: '牛奶', amount: 1, unit: '盒', box: [560, 100, 940, 800] }]
    }
    p2.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0Right, analyses: [g0Right], imageSize: { width: 1000, height: 1000 }, box: [560, 100, 380, 700], manual: false }
    p2.commitCrop(jpeg) // gen=1 (right)
    p2.setData({
      fridgeCandidates: [{ ...(withId ? { itemId: 'c1' } : {}), name: '牛奶', amount: null, unit: '盒', cropGen: 1 }],
      fridgeText: ''
    })
    p2.captureDraft.manual = true
    p2.captureDraft.edited = true
    p2.captureDraft.imageSize = { width: 1000, height: 1000 }
    p2.captureDraft.box = [50, 100, 370, 700]
    p2.commitCrop(jpeg) // gen=2 (left)
    const g2Left = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'l2', name: '牛奶', amount: 1, unit: '盒', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
    p2.captureDraft.analysis = g2Left
    p2.captureDraft.analyses.push(g2Left)
    p2.captureDraft.current = () => true
    p2.captureDraft.safetyState = 'ok'
    p2.setData({ fridgePhotoRef: base })
    await p2.persistFridgeCapture()
    const m2 = p2.local.fridgeItems.find(i => i.name === '牛奶')
    assert.notEqual(m2.expiryDate, '2027-01-15', String(withId))
    assert.equal(m2.storedDate, '2026-12-24', String(withId))
    assert.equal(isEdibleFridgeItem(m2, '2026-12-31'), false, String(withId))
  }

  // R4-P1-3: Gen-1 dual milk (it_0 no date, it_1 2027-01-15): clearFridgePhoto() THEN removeFridgeCandidate(it_1) NEVER revives 2027-01-15!
  const p3 = editor(t, 'fridge')
  p3.data.todayKey = '2026-12-31'
  p3.data.fridgeStoredDate = '2026-12-31'
  p3.data.backendConfigured = false
  p3.scanLocalPhoto = () => {}
  p3.local.fridgeItems = seedOldMilk()
  const g1Dual = {
    engine: 'openai_vision',
    _cropGen: 1,
    items: [
      { item_id: 'it_0', name: '牛奶', amount: 1, unit: '盒' },
      { item_id: 'it_1', name: '牛奶', amount: 1, unit: '盒', expiry_date: '2027-01-15', expiry_source: 'printed' }
    ]
  }
  p3.captureDraft = { path: jpeg, origPath: jpeg, cropGen: 1, analysis: g1Dual, analyses: [g1Dual], safetyState: 'ok', current: () => true }
  p3.setData({
    fridgePhotoRef: base,
    fridgeCandidates: [
      { itemId: 'it_0', name: '牛奶', amount: null, unit: '盒', cropGen: 1 },
      { itemId: 'it_1', name: '牛奶', amount: null, unit: '盒', cropGen: 1, expiryDate: '2027-01-15', expirySource: 'printed' }
    ],
    fridgeText: ''
  })
  p3.clearFridgePhoto()
  p3.removeFridgeCandidate({ currentTarget: { dataset: { index: 1 } } })
  await p3.persistFridgeCapture()
  const m3 = p3.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m3.expiryDate, undefined)
  assert.equal(m3.storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(m3, '2026-12-31'), false)

  // R4-P1-4 client & CF parity: 西兰花/马铃薯/甘蓝/鲜木耳 (其他->粮油 & 粮油->粮油) keep storedDate='2026-12-24' & inedible; 干木耳/干香菇/鲜酱油 stay edible!
  for (const startCat of ['其他', '粮油']) {
    const cfR4 = menuRoom()
    const seedR4 = ['西兰花', '马铃薯', '甘蓝', '鲜木耳'].map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-24', category: startCat }))
    const rescanR4 = ['西兰花', '马铃薯', '甘蓝', '鲜木耳'].map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-31', category: '粮油' }))
    const locR4 = mergeLocalFridgeItems(seedR4, rescanR4, [], '2026-12-31')
    const roomR4 = rooms.applyFridgeChange(seedR4, { added: rescanR4 })
    await cfR4({ added: seedR4 })
    const cfResR4 = (await cfR4({ added: rescanR4 })).room.items
    for (const list of [locR4, roomR4, cfResR4]) {
      for (const it of list) {
        assert.equal(it.storedDate, '2026-12-24', `${startCat}:${it.name}`)
        assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `${startCat}:${it.name}`)
      }
    }
  }
  for (const [name, category] of [['干木耳', '干货'], ['干香菇', '干货'], ['鲜酱油', '调味品']]) {
    assert.equal(isEdibleFridgeItem({ name, storedDate: '2026-12-24', category }, '2026-12-31'), true, name)
  }
})

test('audit v3.4 R5 all 7 frontend P1 fixes (typed edit/dup provenance, fast-shot/replace cropGen, mid-gen expiry, wide-crop multi-item, rename+remove/clear, dup strong cat, staple freshness)', async t => {
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const rooms = require('../miniprogram/utils/room-client')
  const seedOldMilk = () => [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', category: '蛋奶豆品' }]

  // R5-F-P1-1a: Editing '牛奶 1盒' -> '牛奶 1' -> '牛奶 1瓶' in gen2 preserves gen1 expired date (2026-12-30) even after clearFridgePhoto!
  for (const rmPhoto of [false, true]) {
    const p = editor(t, 'fridge')
    p.data.todayKey = '2026-12-31'
    p.data.fridgeStoredDate = '2026-12-31'
    p.data.backendConfigured = false
    p.scanLocalPhoto = () => {}
    const g0 = {
      engine: 'openai_vision',
      items: [
        { item_id: 'l0', name: '牛奶', box: [50, 100, 420, 800], expiry_date: '2027-01-15', expiry_source: 'printed' },
        { item_id: 'r0', name: '牛奶', box: [560, 100, 940, 800], expiry_date: '2026-12-30', expiry_source: 'printed' }
      ]
    }
    p.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0, analyses: [g0], imageSize: { width: 1000, height: 1000 }, box: [560, 100, 380, 700], manual: false }
    p.commitCrop(jpeg) // gen=1 (right, expired 12-30)
    p.editFridgeText({ detail: { value: '牛奶 1盒' } })
    p.captureDraft.imageSize = { width: 1000, height: 1000 }
    p.captureDraft.box = [50, 100, 370, 700]
    p.commitCrop(jpeg) // gen=2 (left, 01-15)
    p.editFridgeText({ detail: { value: '牛奶 1' } })
    p.editFridgeText({ detail: { value: '牛奶 1瓶' } })
    p.captureDraft.current = () => true
    p.captureDraft.safetyState = 'ok'
    p.setData({ fridgePhotoRef: base })
    if (rmPhoto) p.clearFridgePhoto()
    await p.persistFridgeCapture()
    const m = p.local.fridgeItems.find(i => i.name === '牛奶')
    assert.equal(m.expiryDate, '2026-12-30', String(rmPhoto))
    assert.equal(isEdibleFridgeItem(m, '2026-12-31'), false, String(rmPhoto))
  }

  // R5-F-P1-1b: Appending same-name entry '、牛奶 1瓶' in gen2 preserves BOTH gen1 & gen2 conservatively (12-30 + review)!
  const p1b = editor(t, 'fridge')
  p1b.data.todayKey = '2026-12-31'
  p1b.data.fridgeStoredDate = '2026-12-31'
  p1b.data.backendConfigured = false
  p1b.scanLocalPhoto = () => {}
  const g0b = {
    engine: 'openai_vision',
    items: [
      { item_id: 'l0', name: '牛奶', box: [50, 100, 420, 800], expiry_date: '2027-01-15', expiry_source: 'printed' },
      { item_id: 'r0', name: '牛奶', box: [560, 100, 940, 800], expiry_date: '2026-12-30', expiry_source: 'printed' }
    ]
  }
  p1b.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0b, analyses: [g0b], imageSize: { width: 1000, height: 1000 }, box: [560, 100, 380, 700], manual: false }
  p1b.commitCrop(jpeg) // gen=1 (right)
  p1b.editFridgeText({ detail: { value: '牛奶 1盒' } })
  p1b.captureDraft.imageSize = { width: 1000, height: 1000 }
  p1b.captureDraft.box = [50, 100, 370, 700]
  p1b.commitCrop(jpeg) // gen=2 (left)
  p1b.editFridgeText({ detail: { value: '牛奶 1盒、牛奶 1瓶' } })
  p1b.captureDraft.current = () => true
  p1b.captureDraft.safetyState = 'ok'
  p1b.setData({ fridgePhotoRef: base })
  await p1b.persistFridgeCapture()
  const m1b = p1b.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m1b.expiryDate, '2026-12-30')
  assert.equal(m1b.status, 'review')

  // R5-F-P1-2: Fast-shot candidate without cropGen gets stamped at commitCrop (gen=0) and NEVER inherits gen=1 future date;
  // AND releaseCapture({ clearAutoExpiry: true }) strips stale cropGen=1 when replacing photo!
  const p2 = editor(t, 'fridge')
  p2.data.todayKey = '2026-12-31'
  p2.data.fridgeStoredDate = '2026-12-31'
  p2.data.backendConfigured = false
  p2.scanLocalPhoto = () => {}
  p2.local.fridgeItems = seedOldMilk()
  p2.captureDraft = { path: jpeg, origPath: jpeg, edited: true, manual: true, imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700] }
  p2.setData({ fridgeCandidates: [{ name: '牛奶', amount: null, unit: '盒' }], fridgeText: '' })
  p2.commitCrop(jpeg)
  assert.equal(p2.data.fridgeCandidates[0].cropGen, 0)
  const g1Future = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'f1', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p2.captureDraft.analysis = g1Future
  p2.captureDraft.analyses = [g1Future]
  p2.captureDraft.current = () => true
  p2.captureDraft.safetyState = 'ok'
  p2.setData({ fridgePhotoRef: base })
  await p2.persistFridgeCapture()
  const m2 = p2.local.fridgeItems.find(i => i.name === '牛奶')
  assert.notEqual(m2.expiryDate, '2027-01-15')
  assert.equal(m2.storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(m2, '2026-12-31'), false)
  // Stale cropGen stripped on photo replacement:
  p2.setData({ fridgeCandidates: [{ name: '牛奶', amount: null, unit: '盒', cropGen: 1 }] })
  p2.releaseCapture({ keepCandidates: true, clearAutoExpiry: true })
  assert.equal(p2.data.fridgeCandidates[0].cropGen, undefined)

  // R5-F-P1-3: Intermediate gen=1 expired date (2026-12-30, review) is NOT skipped when gen=0 box (no date) uniquely matches gen=2!
  const p3 = editor(t, 'fridge')
  p3.data.todayKey = '2026-12-31'
  p3.data.fridgeStoredDate = '2026-12-31'
  p3.data.backendConfigured = false
  p3.scanLocalPhoto = () => {}
  const g0NoDate = { engine: 'openai_vision', items: [{ item_id: 'g0m', name: '牛奶', box: [50, 100, 420, 800] }] }
  p3.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0NoDate, analyses: [g0NoDate], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p3.commitCrop(jpeg) // gen=1
  const g1Exp = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'g1m', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  p3.captureDraft.analysis = g1Exp
  p3.captureDraft.analyses.push(g1Exp)
  p3.captureDraft.imageSize = { width: 1000, height: 1000 }
  p3.captureDraft.box = [30, 80, 430, 760]
  p3.commitCrop(jpeg) // gen=2 (expanded box covering same milk)
  const g2Empty = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'g2m', name: '牛奶' }] }
  p3.captureDraft.analysis = g2Empty
  p3.captureDraft.analyses.push(g2Empty)
  p3.captureDraft.current = () => true
  p3.captureDraft.safetyState = 'ok'
  p3.setData({ fridgePhotoRef: base, fridgeCandidates: [{ itemId: 'g2m', name: '牛奶', amount: 1, unit: '盒', cropGen: 2 }], fridgeText: '' })
  await p3.persistFridgeCapture()
  const m3 = p3.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m3.expiryDate, '2026-12-30')
  assert.equal(m3.status, 'review')
  assert.equal(isEdibleFridgeItem(m3, '2026-12-31'), false)

  // R5-F-P1-4: Wide gen=1 crop covering BOTH left & right milks -> clearFridgePhoto -> delete left -> right NEVER steals left's 2027-01-15!
  const p4 = editor(t, 'fridge')
  p4.data.todayKey = '2026-12-31'
  p4.data.fridgeStoredDate = '2026-12-31'
  p4.data.backendConfigured = false
  p4.scanLocalPhoto = () => {}
  p4.local.fridgeItems = seedOldMilk()
  const g0LeftOnly = { engine: 'openai_vision', items: [{ item_id: 'l0', name: '牛奶', box: [50, 100, 420, 800], expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p4.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0LeftOnly, analyses: [g0LeftOnly], imageSize: { width: 1000, height: 1000 }, box: [30, 80, 920, 760], manual: false }
  p4.commitCrop(jpeg) // gen=1 (wide crop covering both left & right)
  const g1Both = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'a1', name: '牛奶' }, { item_id: 'b1', name: '牛奶' }] }
  p4.captureDraft.analysis = g1Both
  p4.captureDraft.analyses.push(g1Both)
  p4.captureDraft.current = () => true
  p4.captureDraft.safetyState = 'ok'
  p4.setData({
    fridgePhotoRef: base,
    fridgeCandidates: [
      { itemId: 'a1', name: '牛奶', amount: null, unit: '盒', cropGen: 1 },
      { itemId: 'b1', name: '牛奶', amount: null, unit: '盒', cropGen: 1 }
    ],
    fridgeText: ''
  })
  p4.clearFridgePhoto()
  p4.removeFridgeCandidate({ currentTarget: { dataset: { index: 0 } } })
  await p4.persistFridgeCapture()
  const m4 = p4.local.fridgeItems.find(i => i.name === '牛奶')
  assert.notEqual(m4.expiryDate, '2027-01-15')
  assert.equal(m4.storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(m4, '2026-12-31'), false)

  // R5-F-P1-5: clearFridgePhoto -> rename it_1 (牛奶 2027-01-15) to 酸奶 -> delete (or clear) -> type 牛奶 NEVER steals 2027-01-15!
  for (const op of ['remove', 'clear']) {
    const p5 = editor(t, 'fridge')
    p5.data.todayKey = '2026-12-31'
    p5.data.fridgeStoredDate = '2026-12-31'
    p5.data.backendConfigured = false
    p5.scanLocalPhoto = () => {}
    p5.local.fridgeItems = seedOldMilk()
    const g0Dual = {
      engine: 'openai_vision',
      items: [
        { item_id: 'it_0', name: '牛奶' },
        { item_id: 'it_1', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }
      ]
    }
    p5.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0Dual, analyses: [g0Dual], safetyState: 'ok', current: () => true }
    p5.setData({
      fridgePhotoRef: base,
      fridgeCandidates: [
        { itemId: 'it_0', name: '牛奶', amount: null, unit: '盒', cropGen: 0 },
        { itemId: 'it_1', name: '牛奶', amount: null, unit: '盒', cropGen: 0, expiryDate: '2027-01-15', expirySource: 'printed' }
      ],
      fridgeText: ''
    })
    p5.clearFridgePhoto()
    p5.editFridgeCandidate({ currentTarget: { dataset: { index: 1, field: 'name' } }, detail: { value: '酸奶' } })
    if (op === 'remove') p5.removeFridgeCandidate({ currentTarget: { dataset: { index: 1 } } })
    else p5.clearCandidateExpiry({ currentTarget: { dataset: { index: 1 } } })
    p5.editFridgeText({ detail: { value: '牛奶' } })
    await p5.persistFridgeCapture()
    const m5 = p5.local.fridgeItems.find(i => i.name === '牛奶')
    assert.notEqual(m5.expiryDate, '2027-01-15', op)
    assert.equal(m5.storedDate, '2026-12-24', op)
    assert.equal(isEdibleFridgeItem(m5, '2026-12-31'), false, op)
  }

  // R5-F-P1-6: Duplicate branch preserves gen=0 strong category '蛋奶豆品' over gen=1 weak '粮油' after delete + clear + clearFridgePhoto!
  const p6 = editor(t, 'fridge')
  p6.data.todayKey = '2026-12-31'
  p6.data.fridgeStoredDate = '2026-12-31'
  p6.data.backendConfigured = false
  p6.scanLocalPhoto = () => {}
  p6.local.fridgeItems = [{ name: '豆皮', amount: null, unit: '', storedDate: '2026-12-24', category: '其他' }]
  const g0Dp = { engine: 'openai_vision', items: [{ item_id: 'd0', name: '豆皮', category: '蛋奶豆品' }] }
  p6.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0Dp, analyses: [g0Dp], manual: false }
  p6.commitCrop(jpeg) // gen=1
  const g1Dp = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'd1', name: '豆皮', category: '粮油' }, { item_id: 'd2', name: '豆皮', category: '粮油' }] }
  p6.captureDraft.analysis = g1Dp
  p6.captureDraft.analyses.push(g1Dp)
  p6.captureDraft.safetyState = 'ok'
  p6.captureDraft.current = () => true
  p6.setData({
    fridgePhotoRef: base,
    fridgeCandidates: [
      { itemId: 'd1', name: '豆皮', amount: null, unit: '', category: '粮油', cropGen: 1 },
      { itemId: 'd2', name: '豆皮', amount: null, unit: '', category: '粮油', cropGen: 1 }
    ],
    fridgeText: ''
  })
  p6.removeFridgeCandidate({ currentTarget: { dataset: { index: 1 } } })
  p6.clearCandidateExpiry({ currentTarget: { dataset: { index: 0 } } })
  p6.clearFridgePhoto()
  await p6.persistFridgeCapture()
  const dp = p6.local.fridgeItems.find(i => i.name === '豆皮')
  assert.equal(dp.category, '蛋奶豆品')
  assert.equal(dp.storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(dp, '2026-12-31'), false)

  // R5-F-P1-7: 7-day-old 蛋糕/面包/饺子/鲜面条/年糕 + 西蓝花/鲜奶油/鲜面/有机鲜木耳 rescanned as 粮油 keep 2026-12-24, review & inedible!
  const namesR5 = ['蛋糕', '面包', '饺子', '鲜面条', '年糕', '西蓝花', '鲜奶油', '鲜面', '有机鲜木耳']
  const cfR5 = menuRoom()
  const seedR5 = namesR5.map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-24', category: '粮油' }))
  const rescanR5 = namesR5.map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-31', category: '粮油' }))
  const locR5 = mergeLocalFridgeItems(seedR5, rescanR5, [], '2026-12-31')
  const roomR5 = rooms.applyFridgeChange(seedR5, { added: rescanR5 })
  await cfR5({ added: seedR5 })
  const cfResR5 = (await cfR5({ added: rescanR5 })).room.items
  for (const list of [locR5, roomR5, cfResR5]) {
    const disp = inventoryDisplay(list, '2026-12-31')
    for (const it of disp) {
      assert.equal(it.storedDate, '2026-12-24', it.name)
      assert.equal(it.freshness, 'review', it.name)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, it.name)
    }
  }
  for (const [name, category] of [['挂面', '粮油'], ['大米', '粮油'], ['辣椒面', '调味品'], ['干木耳', '干货'], ['鲜酱油', '调味品']]) {
    assert.equal(isEdibleFridgeItem({ name, storedDate: '2026-12-24', category }, '2026-12-31'), true, name)
  }
})

test('audit v3.4 R6 all 7 frontend P1 fixes (typed delete/edit alignment, single-in-gen typed match, auto-date mid-gen review, overlapping mid-gen dup, gen-scoped manual/clear, empty-name delete, 鲜河粉/鲜豆干)', async t => {
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const rooms = require('../miniprogram/utils/room-client')
  const seedOldMilk = () => [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', category: '蛋奶豆品' }]

  // R6-F-P1-1: Gen1 left ('牛奶 1盒', 01-15) + Gen2 right ('牛奶 1瓶', 12-30) -> delete item 1 keeps gen2 (12-30);
  // AND in Gen3 editing item 2 '牛奶 1瓶' -> '牛奶 1' -> '牛奶 1罐' STILL keeps [1, 2] (not [1, 3])!
  const g0LR = {
    engine: 'openai_vision',
    items: [
      { item_id: 'l0', name: '牛奶', box: [50, 100, 420, 800], expiry_date: '2027-01-15', expiry_source: 'printed' },
      { item_id: 'r0', name: '牛奶', box: [560, 100, 940, 800], expiry_date: '2026-12-30', expiry_source: 'printed' }
    ]
  }
  const p1a = editor(t, 'fridge')
  p1a.data.todayKey = '2026-12-31'
  p1a.data.fridgeStoredDate = '2026-12-31'
  p1a.data.backendConfigured = false
  p1a.scanLocalPhoto = () => {}
  p1a.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0LR, analyses: [g0LR], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p1a.commitCrop(jpeg) // gen1 left
  p1a.editFridgeText({ detail: { value: '牛奶 1盒' } })
  p1a.captureDraft.imageSize = { width: 1000, height: 1000 }
  p1a.captureDraft.box = [560, 100, 380, 700]
  p1a.commitCrop(jpeg) // gen2 right
  p1a.editFridgeText({ detail: { value: '牛奶 1盒、牛奶 1瓶' } })
  p1a.editFridgeText({ detail: { value: '牛奶 1瓶' } }) // delete item 1!
  p1a.captureDraft.current = () => true
  p1a.captureDraft.safetyState = 'ok'
  p1a.setData({ fridgePhotoRef: base })
  await p1a.persistFridgeCapture()
  assert.equal(p1a.local.fridgeItems[0].expiryDate, '2026-12-30')
  assert.equal(isEdibleFridgeItem(p1a.local.fridgeItems[0], '2026-12-31'), false)

  const p1b = editor(t, 'fridge')
  p1b.data.todayKey = '2026-12-31'
  p1b.data.fridgeStoredDate = '2026-12-31'
  p1b.data.backendConfigured = false
  p1b.scanLocalPhoto = () => {}
  p1b.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0LR, analyses: [g0LR], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p1b.commitCrop(jpeg) // gen1 left
  p1b.editFridgeText({ detail: { value: '牛奶 1盒' } })
  p1b.captureDraft.imageSize = { width: 1000, height: 1000 }
  p1b.captureDraft.box = [560, 100, 380, 700]
  p1b.commitCrop(jpeg) // gen2 right
  p1b.editFridgeText({ detail: { value: '牛奶 1盒、牛奶 1瓶' } })
  p1b.captureDraft.imageSize = { width: 1000, height: 1000 }
  p1b.captureDraft.box = [50, 100, 370, 700]
  p1b.commitCrop(jpeg) // gen3 left
  p1b.editFridgeText({ detail: { value: '牛奶 1盒、牛奶 1' } })
  p1b.editFridgeText({ detail: { value: '牛奶 1盒、牛奶 1罐' } })
  p1b.captureDraft.current = () => true
  p1b.captureDraft.safetyState = 'ok'
  p1b.setData({ fridgePhotoRef: base })
  await p1b.persistFridgeCapture()
  assert.equal(p1b.local.fridgeItems[0].expiryDate, '2026-12-30')
  assert.equal(p1b.local.fridgeItems[0].status, 'review')

  // R6-F-P1-2: Historical dup in gen=0 does NOT hide gen=1's unique expired milk (2026-12-30) from dateless typed row!
  const p2 = editor(t, 'fridge')
  p2.data.todayKey = '2026-12-31'
  p2.data.fridgeStoredDate = '2026-12-31'
  p2.data.backendConfigured = false
  p2.scanLocalPhoto = () => {}
  p2.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0LR, analyses: [g0LR], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p2.commitCrop(jpeg) // gen1 left
  p2.editFridgeText({ detail: { value: '牛奶 1盒' } })
  const g1Exp = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'g1_0', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed' }] }
  p2.captureDraft.analysis = g1Exp
  p2.captureDraft.analyses.push(g1Exp)
  p2.captureDraft.current = () => true
  p2.captureDraft.safetyState = 'ok'
  p2.setData({ fridgePhotoRef: base })
  await p2.persistFridgeCapture()
  assert.equal(p2.local.fridgeItems[0].expiryDate, '2026-12-30')
  assert.equal(isEdibleFridgeItem(p2.local.fridgeItems[0], '2026-12-31'), false)

  // R6-F-P1-3: Auto-detected future date in gen=2 on SAME box still checks gen=1 expired/review!
  const p3 = editor(t, 'fridge')
  p3.data.todayKey = '2026-12-31'
  p3.data.fridgeStoredDate = '2026-12-31'
  p3.data.backendConfigured = false
  p3.scanLocalPhoto = () => {}
  const g0Empty = { engine: 'openai_vision', items: [{ item_id: 'e0', name: '牛奶', box: [50, 100, 420, 800] }] }
  p3.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0Empty, analyses: [g0Empty], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p3.commitCrop(jpeg) // gen1
  const g1Bad = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'b1', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  p3.captureDraft.analysis = g1Bad
  p3.captureDraft.analyses.push(g1Bad)
  p3.captureDraft.imageSize = { width: 1000, height: 1000 }
  p3.captureDraft.box = [50, 100, 370, 700]
  p3.commitCrop(jpeg) // gen2 same box
  const g2Fut = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'f2', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p3.captureDraft.analysis = g2Fut
  p3.captureDraft.analyses.push(g2Fut)
  p3.captureDraft.current = () => true
  p3.captureDraft.safetyState = 'ok'
  p3.setData({ fridgePhotoRef: base, fridgeCandidates: [{ itemId: 'f2', name: '牛奶', amount: 1, unit: '盒', cropGen: 2, expiryDate: '2027-01-15', expirySource: 'printed' }], fridgeText: '' })
  await p3.persistFridgeCapture()
  assert.equal(p3.local.fridgeItems[0].expiryDate, '2026-12-30')
  assert.equal(p3.local.fridgeItems[0].status, 'review')
  assert.equal(isEdibleFridgeItem(p3.local.fridgeItems[0], '2026-12-31'), false)

  // R6-F-P1-4: Overlapping gen=1 wide crop with dup items (one expired+review) forces review on gen=2 tight left crop!
  const p4 = editor(t, 'fridge')
  p4.data.todayKey = '2026-12-31'
  p4.data.fridgeStoredDate = '2026-12-31'
  p4.data.backendConfigured = false
  p4.scanLocalPhoto = () => {}
  const g0LeftFut = { engine: 'openai_vision', items: [{ item_id: 'l0', name: '牛奶', box: [50, 100, 420, 800], expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p4.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0LeftFut, analyses: [g0LeftFut], imageSize: { width: 1000, height: 1000 }, box: [30, 80, 920, 760], manual: false }
  p4.commitCrop(jpeg) // gen1 wide
  const g1Wide = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'w1', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }, { item_id: 'w2', name: '牛奶' }] }
  p4.captureDraft.analysis = g1Wide
  p4.captureDraft.analyses.push(g1Wide)
  p4.captureDraft.imageSize = { width: 1000, height: 1000 }
  p4.captureDraft.box = [50, 100, 370, 700]
  p4.commitCrop(jpeg) // gen2 tight left
  const g2Tight = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 't2', name: '牛奶' }] }
  p4.captureDraft.analysis = g2Tight
  p4.captureDraft.analyses.push(g2Tight)
  p4.captureDraft.current = () => true
  p4.captureDraft.safetyState = 'ok'
  p4.setData({ fridgePhotoRef: base, fridgeCandidates: [{ itemId: 't2', name: '牛奶', amount: 1, unit: '盒', cropGen: 2 }], fridgeText: '' })
  await p4.persistFridgeCapture()
  assert.equal(p4.local.fridgeItems[0].status, 'review')
  assert.equal(isEdibleFridgeItem(p4.local.fridgeItems[0], '2026-12-31'), false)

  // R6-F-P1-5: Manual date or clear on gen=0 candidate does NOT block gen=1 typed '牛奶 1瓶' from preserving gen=1's 2026-12-30!
  for (const mode of ['manual', 'clear']) {
    const p5 = editor(t, 'fridge')
    p5.data.todayKey = '2026-12-31'
    p5.data.fridgeStoredDate = '2026-12-31'
    p5.data.backendConfigured = false
    p5.scanLocalPhoto = () => {}
    p5.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0LeftFut, analyses: [g0LeftFut], imageSize: { width: 1000, height: 1000 }, box: [560, 100, 380, 700], manual: true, edited: true }
    p5.setData({ fridgeCandidates: [{ itemId: 'l0', name: '牛奶', amount: 1, unit: '盒', cropGen: 0 }], fridgeText: '' })
    p5.pickCandidateExpiry({ currentTarget: { dataset: { index: 0 } }, detail: { value: mode === 'manual' ? '2027-01-20' : '' } })
    p5.commitCrop(jpeg) // gen1 right
    const g1RightExp = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'r1', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed' }] }
    p5.captureDraft.analysis = g1RightExp
    p5.captureDraft.analyses.push(g1RightExp)
    p5.editFridgeText({ detail: { value: '牛奶 1瓶' } })
    p5.captureDraft.current = () => true
    p5.captureDraft.safetyState = 'ok'
    p5.setData({ fridgePhotoRef: base })
    await p5.persistFridgeCapture()
    const m5 = p5.local.fridgeItems.find(i => i.name === '牛奶')
    assert.equal(m5.expiryDate, '2026-12-30', mode)
    assert.equal(isEdibleFridgeItem(m5, '2026-12-31'), false, mode)
  }

  // R6-F-P1-6: Clearing candidate name to '' then deleting STILL removes origName+itemId so 2027-01-15 never revives!
  const p6 = editor(t, 'fridge')
  p6.data.todayKey = '2026-12-31'
  p6.data.fridgeStoredDate = '2026-12-31'
  p6.data.backendConfigured = false
  p6.scanLocalPhoto = () => {}
  p6.local.fridgeItems = seedOldMilk()
  const g0Dual6 = {
    engine: 'openai_vision',
    items: [
      { item_id: 'it_0', name: '牛奶' },
      { item_id: 'it_1', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }
    ]
  }
  p6.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0Dual6, analyses: [g0Dual6], safetyState: 'ok', current: () => true }
  p6.setData({
    fridgePhotoRef: base,
    fridgeCandidates: [
      { itemId: 'it_0', name: '牛奶', amount: null, unit: '盒', cropGen: 0 },
      { itemId: 'it_1', name: '牛奶', amount: null, unit: '盒', cropGen: 0, expiryDate: '2027-01-15', expirySource: 'printed' }
    ],
    fridgeText: ''
  })
  p6.editFridgeCandidate({ currentTarget: { dataset: { index: 1, field: 'name' } }, detail: { value: '' } })
  p6.removeFridgeCandidate({ currentTarget: { dataset: { index: 1 } } })
  p6.editFridgeText({ detail: { value: '牛奶' } })
  await p6.persistFridgeCapture()
  const m6 = p6.local.fridgeItems.find(i => i.name === '牛奶')
  assert.notEqual(m6.expiryDate, '2027-01-15')
  assert.equal(m6.storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(m6, '2026-12-31'), false)

  // R6-F-P1-7: 鲜河粉/鲜豆干/新鲜豆干/鲜豆腐干/鲜玉米粒 under 粮油 keep 2026-12-24, review & inedible across all 3 JS merge paths!
  const namesR6 = ['鲜河粉', '鲜豆干', '新鲜豆干', '鲜豆腐干', '鲜玉米粒']
  const cfR6 = menuRoom()
  const seedR6 = namesR6.map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-24', category: '粮油' }))
  const rescanR6 = namesR6.map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-31', category: '粮油' }))
  const locR6 = mergeLocalFridgeItems(seedR6, rescanR6, [], '2026-12-31')
  const roomR6 = rooms.applyFridgeChange(seedR6, { added: rescanR6 })
  await cfR6({ added: seedR6 })
  const cfResR6 = (await cfR6({ added: rescanR6 })).room.items
  for (const list of [locR6, roomR6, cfResR6]) {
    const disp = inventoryDisplay(list, '2026-12-31')
    for (const it of disp) {
      assert.equal(it.storedDate, '2026-12-24', it.name)
      assert.equal(it.freshness, 'review', it.name)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, it.name)
    }
  }
})

test('audit v3.4 R7 all 6 frontend P1 fixes (gen-scoped updateTag remove, cursor-aware identical seg delete, qty-first edit, preset typedGens, multiInGen typed safety, overlapping multiInGen auto-date review) + 鲜米粉/鲜乳 parity', async t => {
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const rooms = require('../miniprogram/utils/room-client')

  // R7-F-P1-1: Deleting gen-0 unique milk via removeFridgeCandidate (nosh.updateTag) does NOT erase gen-1 expired milk!
  const p1 = editor(t, 'fridge')
  p1.data.todayKey = '2026-12-31'
  p1.data.fridgeStoredDate = '2026-12-31'
  p1.data.backendConfigured = false
  p1.scanLocalPhoto = () => {}
  const g0Single = { engine: 'openai_vision', items: [{ item_id: 'g0m', name: '牛奶', amount: 1, unit: '盒' }] }
  p1.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0Single, analyses: [g0Single], objects: [{ itemId: 'g0m', name: '牛奶', cropGen: 0 }], safetyState: 'ok', current: () => true }
  p1.setData({ fridgePhotoRef: base, fridgeCandidates: [{ itemId: 'g0m', name: '牛奶', amount: 1, unit: '盒', cropGen: 0 }], detectedTags: [{ itemId: 'g0m', label: '牛奶', selected: true }], fridgeText: '' })
  p1.removeFridgeCandidate({ currentTarget: { dataset: { index: 0 } } })
  p1.captureDraft.imageSize = { width: 1000, height: 1000 }
  p1.captureDraft.box = [50, 100, 370, 700]
  p1.commitCrop(jpeg) // gen1
  const g1Exp1 = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'g1m', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  p1.captureDraft.analysis = g1Exp1
  p1.captureDraft.analyses.push(g1Exp1)
  p1.editFridgeText({ detail: { value: '牛奶 1盒' } })
  p1.captureDraft.imageSize = { width: 1000, height: 1000 }
  p1.captureDraft.box = [560, 100, 380, 700]
  p1.commitCrop(jpeg) // gen2 tomato
  const g2Tom = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'g2t', name: '番茄' }] }
  p1.captureDraft.analysis = g2Tom
  p1.captureDraft.analyses.push(g2Tom)
  p1.captureDraft.current = () => true
  p1.captureDraft.safetyState = 'ok'
  p1.setData({ fridgePhotoRef: base })
  await p1.persistFridgeCapture()
  const m1 = p1.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m1.expiryDate, '2026-12-30')
  assert.equal(m1.status, 'review')
  assert.equal(isEdibleFridgeItem(m1, '2026-12-31'), false)

  // R7-F-P1-2: Identical segments '牛奶 1盒、牛奶 1盒' (gen1 future, gen2 expired): deleting first with cursor:0 keeps gen2 (2026-12-30)!
  const p2 = editor(t, 'fridge')
  p2.data.todayKey = '2026-12-31'
  p2.data.fridgeStoredDate = '2026-12-31'
  p2.data.backendConfigured = false
  p2.scanLocalPhoto = () => {}
  p2.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p2.commitCrop(jpeg) // gen1 future
  const g1Fut2 = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'm1', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p2.captureDraft.analysis = g1Fut2
  p2.captureDraft.analyses.push(g1Fut2)
  p2.editFridgeText({ detail: { value: '牛奶 1盒', cursor: 5 } })
  p2.captureDraft.imageSize = { width: 1000, height: 1000 }
  p2.captureDraft.box = [560, 100, 380, 700]
  p2.commitCrop(jpeg) // gen2 expired
  const g2Exp2 = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'm2', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  p2.captureDraft.analysis = g2Exp2
  p2.captureDraft.analyses.push(g2Exp2)
  p2.editFridgeText({ detail: { value: '牛奶 1盒、牛奶 1盒', cursor: 11 } })
  p2.editFridgeText({ detail: { value: '牛奶 1盒', cursor: 0 } }) // delete first!
  p2.captureDraft.imageSize = { width: 1000, height: 1000 }
  p2.captureDraft.box = [50, 820, 300, 150]
  p2.commitCrop(jpeg) // gen3 tomato
  p2.captureDraft.analysis = { engine: 'openai_vision', _cropGen: 3, items: [{ item_id: 't3', name: '番茄' }] }
  p2.captureDraft.analyses.push(p2.captureDraft.analysis)
  p2.captureDraft.current = () => true
  p2.captureDraft.safetyState = 'ok'
  p2.setData({ fridgePhotoRef: base })
  await p2.persistFridgeCapture()
  const m2 = p2.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m2.expiryDate, '2026-12-30')
  assert.equal(m2.status, 'review')
  assert.equal(isEdibleFridgeItem(m2, '2026-12-31'), false)

  // R7-F-P1-3: Quantity-first edit '1盒牛奶' -> '1牛奶' -> '1瓶牛奶' in gen2 preserves gen1 expired date (2026-12-30)!
  const p3 = editor(t, 'fridge')
  p3.data.todayKey = '2026-12-31'
  p3.data.fridgeStoredDate = '2026-12-31'
  p3.data.backendConfigured = false
  p3.scanLocalPhoto = () => {}
  p3.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [560, 100, 380, 700], manual: false }
  p3.commitCrop(jpeg) // gen1 expired
  const g1Exp3 = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'e1', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  p3.captureDraft.analysis = g1Exp3
  p3.captureDraft.analyses.push(g1Exp3)
  p3.editFridgeText({ detail: { value: '1盒牛奶' } })
  p3.captureDraft.imageSize = { width: 1000, height: 1000 }
  p3.captureDraft.box = [50, 100, 370, 700]
  p3.commitCrop(jpeg) // gen2 future
  const g2Fut3 = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'f2', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p3.captureDraft.analysis = g2Fut3
  p3.captureDraft.analyses.push(g2Fut3)
  p3.editFridgeText({ detail: { value: '1牛奶' } })
  p3.editFridgeText({ detail: { value: '1瓶牛奶' } })
  p3.captureDraft.current = () => true
  p3.captureDraft.safetyState = 'ok'
  p3.setData({ fridgePhotoRef: base })
  await p3.persistFridgeCapture()
  const m3 = p3.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m3.expiryDate, '2026-12-30')
  assert.equal(isEdibleFridgeItem(m3, '2026-12-31'), false)

  // R7-F-P1-4: appendFridgePreset ('番茄3颗') in gen2 synchronizes typedGens to [1, 2] and preserves gen2's earlier expiry + review!
  const p4 = editor(t, 'fridge')
  p4.data.todayKey = '2026-12-31'
  p4.data.fridgeStoredDate = '2026-12-31'
  p4.data.backendConfigured = false
  p4.scanLocalPhoto = () => {}
  p4.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p4.commitCrop(jpeg) // gen1 tomato 2027-01-15
  const g1Tom4 = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 't1', name: '番茄', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p4.captureDraft.analysis = g1Tom4
  p4.captureDraft.analyses.push(g1Tom4)
  p4.editFridgeText({ detail: { value: '番茄 1颗' } })
  p4.captureDraft.imageSize = { width: 1000, height: 1000 }
  p4.captureDraft.box = [560, 100, 380, 700]
  p4.commitCrop(jpeg) // gen2 tomato 2026-12-31
  const g2Tom4 = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 't2', name: '番茄', expiry_date: '2026-12-31', expiry_source: 'printed' }] }
  p4.captureDraft.analysis = g2Tom4
  p4.captureDraft.analyses.push(g2Tom4)
  p4.appendFridgePreset({ currentTarget: { dataset: { food: '番茄3颗' } } })
  assert.deepEqual(p4.captureDraft.typedGens['番茄'], [1, 2])
  p4.captureDraft.current = () => true
  p4.captureDraft.safetyState = 'ok'
  p4.setData({ fridgePhotoRef: base })
  await p4.persistFridgeCapture()
  const tom4 = p4.local.fridgeItems.find(i => i.name === '番茄')
  assert.equal(tom4.expiryDate, '2026-12-31')
  assert.equal(tom4.status, 'review')
  assert.equal(isEdibleFridgeItem(tom4, '2027-01-01'), false)

  // R7-F-P1-5: Gen-1 wide crop with 2 expired review milks + typed '牛奶 1瓶' + gen-2 tomato crop preserves 2026-12-30 & review!
  const p5 = editor(t, 'fridge')
  p5.data.todayKey = '2026-12-31'
  p5.data.fridgeStoredDate = '2026-12-31'
  p5.data.backendConfigured = false
  p5.scanLocalPhoto = () => {}
  p5.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [30, 80, 920, 760], manual: false }
  p5.commitCrop(jpeg) // gen1 wide
  const g1Wide5 = {
    engine: 'openai_vision', _cropGen: 1,
    items: [
      { item_id: 'w1', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' },
      { item_id: 'w2', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }
    ]
  }
  p5.captureDraft.analysis = g1Wide5
  p5.captureDraft.analyses.push(g1Wide5)
  p5.editFridgeText({ detail: { value: '牛奶 1瓶' } })
  p5.captureDraft.imageSize = { width: 1000, height: 1000 }
  p5.captureDraft.box = [50, 820, 300, 150]
  p5.commitCrop(jpeg) // gen2 tomato
  p5.captureDraft.analysis = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 't2', name: '番茄' }] }
  p5.captureDraft.analyses.push(p5.captureDraft.analysis)
  p5.captureDraft.current = () => true
  p5.captureDraft.safetyState = 'ok'
  p5.setData({ fridgePhotoRef: base })
  await p5.persistFridgeCapture()
  const m5 = p5.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m5.expiryDate, '2026-12-30')
  assert.equal(m5.status, 'review')
  assert.equal(isEdibleFridgeItem(m5, '2026-12-31'), false)

  // R7-F-P1-6: Gen-1 wide crop with 2 expired review milks + gen-2 overlapping crop with 2 auto-detected 2027-01-15 milks keeps review & inedible!
  const p6 = editor(t, 'fridge')
  p6.data.todayKey = '2026-12-31'
  p6.data.fridgeStoredDate = '2026-12-31'
  p6.data.backendConfigured = false
  p6.scanLocalPhoto = () => {}
  p6.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [30, 80, 920, 760], manual: false }
  p6.commitCrop(jpeg) // gen1 wide
  const g1Wide6 = {
    engine: 'openai_vision', _cropGen: 1,
    items: [
      { item_id: 'a1', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' },
      { item_id: 'a2', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }
    ]
  }
  p6.captureDraft.analysis = g1Wide6
  p6.captureDraft.analyses.push(g1Wide6)
  p6.captureDraft.imageSize = { width: 1000, height: 1000 }
  p6.captureDraft.box = [40, 90, 900, 740]
  p6.commitCrop(jpeg) // gen2 overlapping wide
  const g2Wide6 = {
    engine: 'openai_vision', _cropGen: 2,
    items: [
      { item_id: 'b1', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' },
      { item_id: 'b2', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }
    ]
  }
  p6.captureDraft.analysis = g2Wide6
  p6.captureDraft.analyses.push(g2Wide6)
  p6.captureDraft.current = () => true
  p6.captureDraft.safetyState = 'ok'
  p6.setData({
    fridgePhotoRef: base,
    fridgeCandidates: [
      { itemId: 'b1', name: '牛奶', amount: 1, unit: '盒', cropGen: 2, expiryDate: '2027-01-15', expirySource: 'printed' },
      { itemId: 'b2', name: '牛奶', amount: 1, unit: '盒', cropGen: 2, expiryDate: '2027-01-15', expirySource: 'printed' }
    ],
    fridgeText: ''
  })
  await p6.persistFridgeCapture()
  const m6 = p6.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m6.status, 'review')
  assert.equal(isEdibleFridgeItem(m6, '2026-12-31'), false)

  // R7-B-P1-4 parity: 鲜米粉/鲜湿米粉/新鲜豆皮/鲜乳 under 粮油 preserve 2026-12-24, review & inedible across all 3 JS merge paths!
  const namesR7 = ['鲜米粉', '鲜湿米粉', '新鲜豆皮', '鲜乳']
  const cfR7 = menuRoom()
  const seedR7 = namesR7.map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-24', category: '粮油' }))
  const rescanR7 = namesR7.map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-31', category: '粮油' }))
  const locR7 = mergeLocalFridgeItems(seedR7, rescanR7, [], '2026-12-31')
  const roomR7 = rooms.applyFridgeChange(seedR7, { added: rescanR7 })
  await cfR7({ added: seedR7 })
  const cfResR7 = (await cfR7({ added: rescanR7 })).room.items
  for (const list of [locR7, roomR7, cfResR7]) {
    const disp = inventoryDisplay(list, '2026-12-31')
    for (const it of disp) {
      assert.equal(it.storedDate, '2026-12-24', it.name)
      assert.equal(it.freshness, 'review', it.name)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, it.name)
    }
  }
})

test('audit v3.4 R8 all 4 frontend P1 fixes (backspace through sep, front insert, alias qty-first edit, multi-box wide crop auto-date review, fresh produce/dairy parity)', async t => {
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const rooms = require('../miniprogram/utils/room-client')

  // R8-F-P1-1a: Backspacing through separator '、' then char-by-char deleting first '牛奶 1盒' preserves gen2 (2026-12-30, review)!
  const p1a = editor(t, 'fridge')
  p1a.data.todayKey = '2026-12-31'
  p1a.data.fridgeStoredDate = '2026-12-31'
  p1a.data.backendConfigured = false
  p1a.scanLocalPhoto = () => {}
  p1a.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p1a.commitCrop(jpeg) // gen1 future
  const g1F = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'm1', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p1a.captureDraft.analysis = g1F; p1a.captureDraft.analyses.push(g1F)
  p1a.editFridgeText({ detail: { value: '牛奶 1盒', cursor: 5 } })
  p1a.captureDraft.imageSize = { width: 1000, height: 1000 }; p1a.captureDraft.box = [560, 100, 380, 700]
  p1a.commitCrop(jpeg) // gen2 expired
  const g2E = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'm2', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  p1a.captureDraft.analysis = g2E; p1a.captureDraft.analyses.push(g2E)
  p1a.editFridgeText({ detail: { value: '牛奶 1盒、牛奶 1盒', cursor: 11 } })
  // Backspace '、', then '盒', '1', ' ', '奶', '牛'
  p1a.editFridgeText({ detail: { value: '牛奶 1盒牛奶 1盒', cursor: 5 } })
  p1a.editFridgeText({ detail: { value: '牛奶 1牛奶 1盒', cursor: 4 } })
  p1a.editFridgeText({ detail: { value: '牛奶 牛奶 1盒', cursor: 3 } })
  p1a.editFridgeText({ detail: { value: '牛奶牛奶 1盒', cursor: 2 } })
  p1a.editFridgeText({ detail: { value: '牛牛奶 1盒', cursor: 1 } })
  p1a.editFridgeText({ detail: { value: '牛奶 1盒', cursor: 0 } })
  p1a.captureDraft.imageSize = { width: 1000, height: 1000 }; p1a.captureDraft.box = [50, 820, 300, 150]
  p1a.commitCrop(jpeg) // gen3 tomato
  p1a.captureDraft.analysis = { engine: 'openai_vision', _cropGen: 3, items: [{ item_id: 't3', name: '番茄' }] }
  p1a.captureDraft.analyses.push(p1a.captureDraft.analysis)
  p1a.captureDraft.current = () => true; p1a.captureDraft.safetyState = 'ok'; p1a.setData({ fridgePhotoRef: base })
  await p1a.persistFridgeCapture()
  const m1a = p1a.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m1a.expiryDate, '2026-12-30')
  assert.equal(m1a.status, 'review')
  assert.equal(isEdibleFridgeItem(m1a, '2026-12-31'), false)

  // R8-F-P1-1b: Inserting '牛奶 1盒、' at the front in gen2 then deleting the trailing item keeps gen2 (2026-12-30, review)!
  const p1b = editor(t, 'fridge')
  p1b.data.todayKey = '2026-12-31'
  p1b.data.fridgeStoredDate = '2026-12-31'
  p1b.data.backendConfigured = false
  p1b.scanLocalPhoto = () => {}
  p1b.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p1b.commitCrop(jpeg) // gen1 future
  p1b.captureDraft.analysis = g1F; p1b.captureDraft.analyses.push(g1F)
  p1b.editFridgeText({ detail: { value: '牛奶 1盒', cursor: 5 } })
  p1b.captureDraft.imageSize = { width: 1000, height: 1000 }; p1b.captureDraft.box = [560, 100, 380, 700]
  p1b.commitCrop(jpeg) // gen2 expired
  p1b.captureDraft.analysis = g2E; p1b.captureDraft.analyses.push(g2E)
  p1b.editFridgeText({ detail: { value: '牛奶 1盒、牛奶 1盒', cursor: 6 } }) // inserted at front!
  p1b.editFridgeText({ detail: { value: '牛奶 1盒', cursor: 5 } }) // deleted trailing item!
  p1b.captureDraft.current = () => true; p1b.captureDraft.safetyState = 'ok'; p1b.setData({ fridgePhotoRef: base })
  await p1b.persistFridgeCapture()
  const m1b = p1b.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m1b.expiryDate, '2026-12-30')
  assert.equal(m1b.status, 'review')
  assert.equal(isEdibleFridgeItem(m1b, '2026-12-31'), false)

  // R8-F-P1-2: Alias quantity-first edit '1颗西红柿' -> '1西红柿' -> '1个西红柿' in gen2 preserves gen1 expired date (2026-12-30)!
  const p2 = editor(t, 'fridge')
  p2.data.todayKey = '2026-12-31'
  p2.data.fridgeStoredDate = '2026-12-31'
  p2.data.backendConfigured = false
  p2.scanLocalPhoto = () => {}
  p2.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p2.commitCrop(jpeg) // gen1 expired tomato
  const g1Tom = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 't1', name: '番茄', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  p2.captureDraft.analysis = g1Tom; p2.captureDraft.analyses.push(g1Tom)
  p2.editFridgeText({ detail: { value: '1颗西红柿' } })
  p2.captureDraft.imageSize = { width: 1000, height: 1000 }; p2.captureDraft.box = [560, 100, 380, 700]
  p2.commitCrop(jpeg) // gen2 future tomato
  const g2Tom = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 't2', name: '番茄', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p2.captureDraft.analysis = g2Tom; p2.captureDraft.analyses.push(g2Tom)
  p2.editFridgeText({ detail: { value: '1西红柿' } })
  p2.editFridgeText({ detail: { value: '1个西红柿' } })
  p2.captureDraft.current = () => true; p2.captureDraft.safetyState = 'ok'; p2.setData({ fridgePhotoRef: base })
  await p2.persistFridgeCapture()
  const tom2 = p2.local.fridgeItems.find(i => i.name === '番茄')
  assert.equal(tom2.expiryDate, '2026-12-30')
  assert.equal(tom2.status, 'review')
  assert.equal(isEdibleFridgeItem(tom2, '2026-12-31'), false)

  // R8-F-P1-3: gen0 has 2 expired review milks with boxes; gen1 wide crop overlapping BOTH detects 1 milk with auto 2027-01-15 -> MUST stay review & inedible!
  const p3 = editor(t, 'fridge')
  p3.data.todayKey = '2026-12-31'
  p3.data.fridgeStoredDate = '2026-12-31'
  p3.data.backendConfigured = false
  p3.scanLocalPhoto = () => {}
  const g0Two = {
    engine: 'openai_vision',
    items: [
      { item_id: 'm0a', name: '牛奶', box: [130, 180, 455, 815], expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' },
      { item_id: 'm0b', name: '牛奶', box: [545, 180, 870, 815], expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }
    ]
  }
  p3.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0Two, analyses: [g0Two], imageSize: { width: 1000, height: 1000 }, box: [110, 110, 670, 670], manual: false }
  p3.commitCrop(jpeg) // gen1 wide crop [110, 110, 780, 780] overlapping both!
  const g1OneFut = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'm1a', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p3.captureDraft.analysis = g1OneFut; p3.captureDraft.analyses.push(g1OneFut)
  p3.captureDraft.current = () => true; p3.captureDraft.safetyState = 'ok'
  p3.setData({ fridgePhotoRef: base, fridgeCandidates: [{ itemId: 'm1a', name: '牛奶', amount: 1, unit: '盒', cropGen: 1, expiryDate: '2027-01-15', expirySource: 'printed' }], fridgeText: '' })
  await p3.persistFridgeCapture()
  const m3 = p3.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m3.status, 'review')
  assert.equal(isEdibleFridgeItem(m3, '2026-12-31'), false)

  // R8-F-P1-4 + R8-B-P1-6 parity: 芥蓝/茭白/青柠/金桔/黄油/玉米/湿米粉/纯奶/低脂奶/全脂乳 under empty cat OR 粮油 keep 2026-12-24, review & inedible across all 3 JS merge paths!
  const namesR8 = ['芥蓝', '茭白', '青柠', '金桔', '黄油', '玉米', '湿米粉', '纯奶', '低脂奶', '全脂乳']
  for (const cat of ['', '粮油']) {
    const cfR8 = menuRoom()
    const seedR8 = namesR8.map(name => ({ name, amount: 1, unit: '份', storedDate: '2026-12-24', ...(cat ? { category: cat } : {}) }))
    const rescanR8 = namesR8.map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-31', ...(cat ? { category: cat } : {}) }))
    const locR8 = mergeLocalFridgeItems(seedR8, rescanR8, [], '2026-12-31')
    const roomR8 = rooms.applyFridgeChange(seedR8, { added: rescanR8 })
    await cfR8({ added: seedR8 })
    const cfResR8 = (await cfR8({ added: rescanR8 })).room.items
    for (const list of [locR8, roomR8, cfResR8]) {
      const disp = inventoryDisplay(list, '2026-12-31')
      for (const it of disp) {
        assert.equal(it.storedDate, '2026-12-24', `${cat}:${it.name}`)
        assert.equal(it.freshness, 'review', `${cat}:${it.name}`)
        assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `${cat}:${it.name}`)
      }
    }
  }
  for (const [dryN, dryC] of [['米粉', '粮油'], ['玉米油', '粮油'], ['玉米粉', '粮油'], ['玉米淀粉', '粮油'], ['干木耳', '干货'], ['鲜酱油', '调味品'], ['辣椒面', '调味品']]) {
    assert.equal(isEdibleFridgeItem({ name: dryN, storedDate: '2026-12-24', category: dryC }, '2026-12-31'), true, dryN)
  }
})

test('audit v3.4 R9 all 4 frontend P1 fixes (+/space/和 multi-item gen, leading-space preset, boxless dup auto-date review, 豆芽菜/口蘑/番薯/有机奶 & empty-cat dry parity)', async t => {
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const rooms = require('../miniprogram/utils/room-client')

  // R9-F-P1-1: Appending '+牛奶 1盒', ' 牛奶 1盒', or '和牛奶 1盒' in gen2 assigns gen2 (2026-12-30) to 牛奶 while keeping gen1 on 鸡蛋!
  for (const sep of ['+', ' ', '和']) {
    const p1 = editor(t, 'fridge')
    p1.data.todayKey = '2026-12-31'
    p1.data.fridgeStoredDate = '2026-12-31'
    p1.data.backendConfigured = false
    p1.scanLocalPhoto = () => {}
    p1.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
    p1.commitCrop(jpeg) // gen1 egg
    p1.editFridgeText({ detail: { value: '鸡蛋 1个', cursor: 5 } })
    p1.captureDraft.imageSize = { width: 1000, height: 1000 }; p1.captureDraft.box = [560, 100, 380, 700]
    p1.commitCrop(jpeg) // gen2 expired milk
    const g2M = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'm2', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed' }] }
    p1.captureDraft.analysis = g2M; p1.captureDraft.analyses.push(g2M)
    const nextVal = `鸡蛋 1个${sep}牛奶 1盒`
    p1.editFridgeText({ detail: { value: nextVal, cursor: nextVal.length } })
    assert.deepEqual(p1.captureDraft.typedGens['鸡蛋'], [1], sep)
    assert.deepEqual(p1.captureDraft.typedGens['牛奶'], [2], sep)
    p1.captureDraft.current = () => true; p1.captureDraft.safetyState = 'ok'; p1.setData({ fridgePhotoRef: base })
    await p1.persistFridgeCapture()
    const mk = p1.local.fridgeItems.find(i => i.name === '牛奶')
    assert.equal(mk.expiryDate, '2026-12-30', sep)
    assert.equal(isEdibleFridgeItem(mk, '2026-12-31'), false, sep)
  }

  // R9-F-P1-2: Leading whitespace ' 牛奶 1盒' + appendFridgePreset('番茄3颗') in gen2 preserves gen1 expired review milk!
  const p2 = editor(t, 'fridge')
  p2.data.todayKey = '2026-12-31'
  p2.data.fridgeStoredDate = '2026-12-31'
  p2.data.backendConfigured = false
  p2.scanLocalPhoto = () => {}
  p2.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p2.commitCrop(jpeg) // gen1 expired review milk
  const g1Exp = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'm1', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  p2.captureDraft.analysis = g1Exp; p2.captureDraft.analyses.push(g1Exp)
  p2.editFridgeText({ detail: { value: ' 牛奶 1盒', cursor: 6 } })
  p2.captureDraft.imageSize = { width: 1000, height: 1000 }; p2.captureDraft.box = [560, 100, 380, 700]
  p2.commitCrop(jpeg) // gen2 future milk
  const g2Fut = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'm2', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p2.captureDraft.analysis = g2Fut; p2.captureDraft.analyses.push(g2Fut)
  p2.appendFridgePreset({ currentTarget: { dataset: { food: '番茄3颗' } } })
  assert.deepEqual(p2.captureDraft.typedGens['牛奶'], [1])
  assert.deepEqual(p2.captureDraft.typedGens['番茄'], [2])
  p2.captureDraft.current = () => true; p2.captureDraft.safetyState = 'ok'; p2.setData({ fridgePhotoRef: base })
  await p2.persistFridgeCapture()
  const m2 = p2.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m2.expiryDate, '2026-12-30')
  assert.equal(m2.status, 'review')
  assert.equal(isEdibleFridgeItem(m2, '2026-12-31'), false)

  // R9-F-P1-3: gen0 2 expired review milks where 2nd is MISSING box + gen1 wide crop auto 2027-01-15 STILL stays review & inedible!
  const p3 = editor(t, 'fridge')
  p3.data.todayKey = '2026-12-31'
  p3.data.fridgeStoredDate = '2026-12-31'
  p3.data.backendConfigured = false
  p3.scanLocalPhoto = () => {}
  const g0OneBoxless = {
    engine: 'openai_vision',
    items: [
      { item_id: 'm0a', name: '牛奶', box: [130, 180, 455, 815], expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' },
      { item_id: 'm0b', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }
    ]
  }
  p3.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0OneBoxless, analyses: [g0OneBoxless], imageSize: { width: 1000, height: 1000 }, box: [110, 110, 670, 670], manual: false }
  p3.commitCrop(jpeg) // gen1 wide crop
  const g1Auto = { engine: 'openai_vision', _cropGen: 1, items: [{ item_id: 'm1a', name: '牛奶', expiry_date: '2027-01-15', expiry_source: 'printed' }] }
  p3.captureDraft.analysis = g1Auto; p3.captureDraft.analyses.push(g1Auto)
  p3.captureDraft.current = () => true; p3.captureDraft.safetyState = 'ok'
  p3.setData({ fridgePhotoRef: base, fridgeCandidates: [{ itemId: 'm1a', name: '牛奶', amount: 1, unit: '盒', cropGen: 1, expiryDate: '2027-01-15', expirySource: 'printed' }], fridgeText: '' })
  await p3.persistFridgeCapture()
  const m3 = p3.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m3.status, 'review')
  assert.equal(isEdibleFridgeItem(m3, '2026-12-31'), false)

  // R9-F-P1-4 + R9-B-P1-7 parity: 绿豆芽菜/黄豆芽菜/口蘑/番薯/甘薯/有机奶/早餐奶/高钙乳/舒化奶/有机乳/调制乳/发酵乳 keep 2026-12-24 & review/false,
  // AND empty-cat dry items (米粉/玉米油/玉米粉/玉米淀粉/米/干木耳/鲜酱油/辣椒面) stay fresh/true, AND 未过保质期 is NOT false-flagged!
  const freshR9 = ['绿豆芽菜', '黄豆芽菜', '口蘑', '番薯', '甘薯', '有机奶', '早餐奶', '高钙乳', '舒化奶', '有机乳', '调制乳', '发酵乳']
  for (const cat of ['', '粮油']) {
    const cfR9 = menuRoom()
    const seedR9 = freshR9.map(name => ({ name, amount: 1, unit: '份', storedDate: '2026-12-24', ...(cat ? { category: cat } : {}) }))
    const rescanR9 = freshR9.map(name => ({ name, amount: null, unit: '', storedDate: '2026-12-31', ...(cat ? { category: cat } : {}) }))
    const locR9 = mergeLocalFridgeItems(seedR9, rescanR9, [], '2026-12-31')
    const roomR9 = rooms.applyFridgeChange(seedR9, { added: rescanR9 })
    await cfR9({ added: seedR9 })
    const cfResR9 = (await cfR9({ added: rescanR9 })).room.items
    for (const list of [locR9, roomR9, cfResR9]) {
      const disp = inventoryDisplay(list, '2026-12-31')
      for (const it of disp) {
        assert.equal(it.storedDate, '2026-12-24', `${cat}:${it.name}`)
        assert.equal(it.freshness, 'review', `${cat}:${it.name}`)
        assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `${cat}:${it.name}`)
      }
    }
  }
  for (const dryN of ['米粉', '玉米油', '玉米粉', '玉米淀粉', '米', '干木耳', '鲜酱油', '辣椒面']) {
    for (const cat of ['', '粮油']) {
      assert.equal(isEdibleFridgeItem({ name: dryN, storedDate: '2026-12-24', ...(cat ? { category: cat } : {}) }, '2026-12-31'), true, `${cat}:${dryN}`)
    }
  }
  assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', remark: '未过保质期' }, '2026-12-31'), true)
  assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', remark: '保质期已过' }, '2026-12-31'), false)
})

test('audit v3.4 R10 all 4 frontend P1 fixes (same-name +/space/和 append, amount-less multi append, qty-only food swap, 牛蒡/羊角豆/干锅/amount=1 rescan parity)', async t => {
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const rooms = require('../miniprogram/utils/room-client')

  // R10-F-P1-1: Same-name cross-crop append '牛奶 1盒+牛奶 1瓶', '牛奶 1盒 牛奶 1瓶', '牛奶 1盒和牛奶 1瓶' preserves earlier expired 2026-12-30 & review!
  const g0Dual = {
    engine: 'openai_vision',
    items: [
      { item_id: 'l0', name: '牛奶', box: [50, 100, 420, 800], expiry_date: '2027-01-15', expiry_source: 'printed' },
      { item_id: 'r0', name: '牛奶', box: [560, 100, 940, 800], expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }
    ]
  }
  for (const sep of ['+', ' ', '和']) {
    const p1 = editor(t, 'fridge')
    p1.data.todayKey = '2026-12-31'
    p1.data.fridgeStoredDate = '2026-12-31'
    p1.data.backendConfigured = false
    p1.scanLocalPhoto = () => {}
    p1.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0Dual, analyses: [g0Dual], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
    p1.commitCrop(jpeg) // gen1 left
    p1.editFridgeText({ detail: { value: '牛奶 1盒', cursor: 5 } })
    p1.captureDraft.imageSize = { width: 1000, height: 1000 }; p1.captureDraft.box = [560, 100, 380, 700]
    p1.commitCrop(jpeg) // gen2 right
    const val = `牛奶 1盒${sep}牛奶 1瓶`
    p1.editFridgeText({ detail: { value: val, cursor: val.length } })
    assert.deepEqual(p1.captureDraft.typedGens['牛奶'], [1, 2], sep)
    p1.captureDraft.current = () => true; p1.captureDraft.safetyState = 'ok'; p1.setData({ fridgePhotoRef: base })
    await p1.persistFridgeCapture()
    const m1 = p1.local.fridgeItems.find(i => i.name === '牛奶')
    assert.equal(m1.expiryDate, '2026-12-30', sep)
    assert.equal(m1.status, 'review', sep)
    assert.equal(isEdibleFridgeItem(m1, '2026-12-31'), false, sep)
  }

  // R10-F-P1-2: Amount-less append '鸡蛋+牛奶', '鸡蛋 牛奶', '鸡蛋和牛奶' splits into 2 items and preserves 牛奶 expired review!
  for (const sep of ['+', ' ', '和']) {
    const p2 = editor(t, 'fridge')
    p2.data.todayKey = '2026-12-31'
    p2.data.fridgeStoredDate = '2026-12-31'
    p2.data.backendConfigured = false
    p2.scanLocalPhoto = () => {}
    p2.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
    p2.commitCrop(jpeg) // gen1
    p2.editFridgeText({ detail: { value: '鸡蛋', cursor: 2 } })
    p2.captureDraft.imageSize = { width: 1000, height: 1000 }; p2.captureDraft.box = [560, 100, 380, 700]
    p2.commitCrop(jpeg) // gen2 expired milk
    const g2M = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'm2', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
    p2.captureDraft.analysis = g2M; p2.captureDraft.analyses.push(g2M)
    const val = `鸡蛋${sep}牛奶`
    p2.editFridgeText({ detail: { value: val, cursor: val.length } })
    p2.captureDraft.current = () => true; p2.captureDraft.safetyState = 'ok'; p2.setData({ fridgePhotoRef: base })
    await p2.persistFridgeCapture()
    const m2 = p2.local.fridgeItems.find(i => i.name === '牛奶')
    assert.ok(m2, sep)
    assert.equal(m2.expiryDate, '2026-12-30', sep)
    assert.equal(m2.status, 'review', sep)
    assert.equal(isEdibleFridgeItem(m2, '2026-12-31'), false, sep)
  }

  // R10-F-P1-3: Keeping quantity while swapping food name ('1盒鸡蛋' -> '1盒鸡' -> '1盒' -> '1盒牛奶') assigns gen2 to 牛奶!
  const p3 = editor(t, 'fridge')
  p3.data.todayKey = '2026-12-31'
  p3.data.fridgeStoredDate = '2026-12-31'
  p3.data.backendConfigured = false
  p3.scanLocalPhoto = () => {}
  p3.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  p3.commitCrop(jpeg) // gen1 egg
  p3.editFridgeText({ detail: { value: '1盒鸡蛋', cursor: 4 } })
  p3.captureDraft.imageSize = { width: 1000, height: 1000 }; p3.captureDraft.box = [560, 100, 380, 700]
  p3.commitCrop(jpeg) // gen2 expired milk
  const g2M3 = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'm2', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  p3.captureDraft.analysis = g2M3; p3.captureDraft.analyses.push(g2M3)
  p3.editFridgeText({ detail: { value: '1盒鸡', cursor: 3 } })
  p3.editFridgeText({ detail: { value: '1盒', cursor: 2 } })
  p3.editFridgeText({ detail: { value: '1盒牛奶', cursor: 4 } })
  assert.deepEqual(p3.captureDraft.typedGens['牛奶'], [2])
  p3.captureDraft.imageSize = { width: 1000, height: 1000 }; p3.captureDraft.box = [50, 820, 300, 150]
  p3.commitCrop(jpeg) // gen3 tomato
  p3.captureDraft.analysis = { engine: 'openai_vision', _cropGen: 3, items: [{ item_id: 't3', name: '番茄' }] }
  p3.captureDraft.analyses.push(p3.captureDraft.analysis)
  p3.captureDraft.current = () => true; p3.captureDraft.safetyState = 'ok'; p3.setData({ fridgePhotoRef: base })
  await p3.persistFridgeCapture()
  const m3 = p3.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(m3.expiryDate, '2026-12-30')
  assert.equal(m3.status, 'review')
  assert.equal(isEdibleFridgeItem(m3, '2026-12-31'), false)

  // R10-F-P1-4 + R10-B-P1-7 + R10-B-P1-8 parity: 牛蒡/羊角豆/羊角蜜/椰肉/山楂/素鸡肉/干锅花菜/干煸四季豆/干炒河粉/自制西瓜汁/喝剩的奶茶
  // preserve 2026-12-24 & review/false across all 3 JS merge paths (both amount=null AND amount=1)!
  const freshR10 = ['牛蒡', '羊角豆', '羊角蜜', '椰肉', '山楂', '素鸡肉', '干锅花菜', '干煸四季豆', '干炒河粉', '自制西瓜汁', '喝剩的奶茶']
  for (const rescanAmt of [null, 1]) {
    const cfR10 = menuRoom()
    const seedR10 = freshR10.map(name => ({ name, amount: 1, unit: '份', storedDate: '2026-12-24', category: '粮油' }))
    const rescanR10 = freshR10.map(name => ({ name, amount: rescanAmt, unit: rescanAmt ? '份' : '', storedDate: '2026-12-31', category: '粮油' }))
    const locR10 = mergeLocalFridgeItems(seedR10, rescanR10, [], '2026-12-31')
    const roomR10 = rooms.applyFridgeChange(seedR10, { added: rescanR10 })
    await cfR10({ added: seedR10 })
    const cfResR10 = (await cfR10({ added: rescanR10 })).room.items
    for (const list of [locR10, roomR10, cfResR10]) {
      const disp = inventoryDisplay(list, '2026-12-31')
      for (const it of disp) {
        assert.equal(it.storedDate, '2026-12-24', `${rescanAmt}:${it.name}`)
        assert.equal(it.freshness, 'review', `${rescanAmt}:${it.name}`)
        assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `${rescanAmt}:${it.name}`)
      }
    }
  }
  assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', remark: '保质期已经过了' }, '2026-12-31'), false)
})

test('audit v3.4 R11 all 4 frontend P1 fixes (fromScan real call chains, mixed-qty/conjunction splitting, qty-units & shared-char provenance, cooked/dairy freshness parity)', async t => {
  const { mergeLocalFridgeItems, applyAgentDeltaQueue } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay, readFridgeText } = require('../miniprogram/utils/fridge')
  const { normalizeLocalAction } = require('../miniprogram/agent/helper')
  const rooms = require('../miniprogram/utils/room-client')

  // R11-F-P1-1: fromScan survives roomPayload/fridgeEntry -> menuRoom CF, photo capture save, AND local agent batch scan + delta replay!
  const fresh11 = ['牛蒡', '羊角豆', '羊角蜜', '椰肉', '山楂', '素鸡肉', '干锅花菜', '干煸四季豆', '干炒河粉', '自制西瓜汁', '喝剩的奶茶']
  const cfScan = menuRoom()
  const seed11 = fresh11.map(name => ({ name, amount: 1, unit: '份', storedDate: '2026-12-24', category: '粮油' }))
  const rescan11 = fresh11.map(name => ({ name, amount: 2, unit: '份', storedDate: '2026-12-31', category: '粮油', fromScan: true }))
  await cfScan({ added: seed11 })
  // Route through room-client fridgeEntry / roomPayload serializer into menuRoom CF:
  const cfPayload = rooms.roomPayload ? rooms.roomPayload('changeFridge', { added: rescan11 }) : { added: rescan11 }
  // Also test real rooms.changeFridge -> wx.cloud.callFunction -> menuRoom CF!
  const origWx = global.wx
  const cfLive = menuRoom()
  await cfLive({ added: seed11 })
  global.wx = {
    ...(origWx || {}),
    cloud: {
      callFunction: async ({ data }) => ({ result: { ok: true, ...(await cfLive(data)) } })
    }
  }
  const origGetApp = global.getApp
  global.getApp = () => ({ globalData: { cloudReady: true } })
  try {
    const snap = await rooms.changeFridge({ added: rescan11 })
    for (const it of snap.items) {
      assert.equal(it.storedDate, '2026-12-24', `rooms.changeFridge:${it.name}`)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `rooms.changeFridge:${it.name}`)
    }
  } finally {
    global.wx = origWx
    global.getApp = origGetApp
  }
  // Real photo capture candidate save (local) preserves 2026-12-24 even when vision estimates amount=2:
  const pScan = editor(t, 'fridge')
  pScan.data.todayKey = '2026-12-31'
  pScan.data.fridgeStoredDate = '2026-12-31'
  pScan.data.backendConfigured = false
  pScan.local.fridgeItems = [{ name: '牛蒡', amount: 1, unit: '份', storedDate: '2026-12-24', category: '粮油' }]
  pScan.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [{ name: '牛蒡', amount: 2, unit: '份', category: '粮油' }] }, analyses: [], current: () => true, safetyState: 'ok' }
  pScan.setData({ fridgePhotoRef: base, fridgeCandidates: [{ itemId: 'nb1', name: '牛蒡', amount: 2, unit: '份', category: '粮油' }], fridgeText: '' })
  await pScan.persistFridgeCapture()
  const nb = pScan.local.fridgeItems.find(i => i.name === '牛蒡')
  assert.equal(nb.storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(nb, '2026-12-31'), false)

  // Local Agent batch scan confirm & delta queue replay preserves fromScan and 2026-12-24:
  const scanCard = { id: 'act_scan_r11', type: 'update_fridge' }
  const norm = normalizeLocalAction(scanCard, { added: [{ name: '牛蒡', amount: 2, unit: '份', storedDate: '2026-12-31', category: '粮油' }], removed_names: [], fromScan: true }, '2026-12-31', '2026-12-31')
  assert.equal(norm.added[0].fromScan, true)
  let savedLocal = { fridgeItems: [{ name: '牛蒡', amount: 1, unit: '份', storedDate: '2026-12-24', category: '粮油' }] }
  const qRes = applyAgentDeltaQueue([{
    storageKey: 'k1', sessionEpoch: 1, actionId: 'act_scan_r11', type: 'update_fridge',
    fromScan: true, added: norm.added, removed: []
  }], { storageKey: 'k1', sessionEpoch: 1, todayKey: '2026-12-31', local: savedLocal, saveLocal: ch => { savedLocal = { ...savedLocal, ...ch }; return true } })
  assert.equal(qRes.fridgeChanged, true)
  assert.equal(savedLocal.fridgeItems[0].storedDate, '2026-12-24')
  assert.equal(savedLocal.fridgeItems[0].fromScan, undefined)
  assert.equal(isEdibleFridgeItem(savedLocal.fridgeItems[0], '2026-12-31'), false)

  // R11-B-P1-7 JS/CF parity: explicit non-scan fresh restock ('今天新购', same amount=1) updates storedDate to 2026-12-31!
  const seedMilk = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
  const freshBuy = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: '今天新购' }]
  const cfBuy = menuRoom()
  await cfBuy({ added: seedMilk })
  for (const list of [
    mergeLocalFridgeItems(seedMilk, freshBuy, [], '2026-12-31'),
    rooms.applyFridgeChange(seedMilk, { added: freshBuy }),
    (await cfBuy({ added: freshBuy })).room.items
  ]) {
    assert.equal(list[0].storedDate, '2026-12-31')
    assert.equal(isEdibleFridgeItem(list[0], '2026-12-31'), true)
  }

  // R11-F-P1-2: '牛奶 1盒和牛奶', '鸡蛋 和 牛奶', '牛蒡和牛奶' split cleanly without renaming 牛奶 and preserve gen2 expiry/review!
  assert.deepEqual(readFridgeText('牛奶 1盒和牛奶').map(r => r.name), ['牛奶', '牛奶'])
  assert.deepEqual(readFridgeText('鸡蛋 和 牛奶').map(r => r.name), ['鸡蛋', '牛奶'])
  assert.deepEqual(readFridgeText('牛蒡和牛奶').map(r => r.name), ['牛蒡', '牛奶'])
  const g0Dual11 = {
    engine: 'openai_vision',
    items: [
      { item_id: 'l0', name: '牛奶', box: [50, 100, 420, 800], expiry_date: '2027-01-15', expiry_source: 'printed' },
      { item_id: 'r0', name: '牛奶', box: [560, 100, 940, 800], expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }
    ]
  }
  const pMix = editor(t, 'fridge')
  pMix.data.todayKey = '2026-12-31'; pMix.data.fridgeStoredDate = '2026-12-31'; pMix.data.backendConfigured = false; pMix.scanLocalPhoto = () => {}
  pMix.captureDraft = { path: jpeg, origPath: jpeg, analysis: g0Dual11, analyses: [g0Dual11], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  pMix.commitCrop(jpeg)
  pMix.editFridgeText({ detail: { value: '牛奶 1盒', cursor: 5 } })
  pMix.captureDraft.imageSize = { width: 1000, height: 1000 }; pMix.captureDraft.box = [560, 100, 380, 700]
  pMix.commitCrop(jpeg)
  pMix.editFridgeText({ detail: { value: '牛奶 1盒和牛奶', cursor: 8 } })
  assert.deepEqual(pMix.captureDraft.typedGens['牛奶'], [1, 2])
  pMix.captureDraft.current = () => true; pMix.captureDraft.safetyState = 'ok'; pMix.setData({ fridgePhotoRef: base })
  await pMix.persistFridgeCapture()
  const mixM = pMix.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(pMix.local.fridgeItems.some(i => i.name === '和牛奶'), false)
  assert.equal(mixM.expiryDate, '2026-12-30')
  assert.equal(mixM.status, 'review')
  assert.equal(isEdibleFridgeItem(mixM, '2026-12-31'), false)

  for (const [first, full] of [['鸡蛋', '鸡蛋 和 牛奶'], ['牛蒡', '牛蒡和牛奶']]) {
    const pC = editor(t, 'fridge')
    pC.data.todayKey = '2026-12-31'; pC.data.fridgeStoredDate = '2026-12-31'; pC.data.backendConfigured = false; pC.scanLocalPhoto = () => {}
    pC.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
    pC.commitCrop(jpeg)
    pC.editFridgeText({ detail: { value: first, cursor: first.length } })
    pC.captureDraft.imageSize = { width: 1000, height: 1000 }; pC.captureDraft.box = [560, 100, 380, 700]
    pC.commitCrop(jpeg)
    const g2M = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'm2', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
    pC.captureDraft.analysis = g2M; pC.captureDraft.analyses.push(g2M)
    pC.editFridgeText({ detail: { value: full, cursor: full.length } })
    pC.captureDraft.current = () => true; pC.captureDraft.safetyState = 'ok'; pC.setData({ fridgePhotoRef: base })
    await pC.persistFridgeCapture()
    const mm = pC.local.fridgeItems.find(i => i.name === '牛奶')
    assert.ok(mm, full)
    assert.equal(mm.expiryDate, '2026-12-30', full)
    assert.equal(mm.status, 'review', full)
    assert.equal(isEdibleFridgeItem(mm, '2026-12-31'), false, full)
  }

  // R11-F-P1-3: Qty units ('1杯', '1公斤', '1kg', '１盒', '1/2盒') AND shared-char residue ('牛肉' -> '牛' -> '牛奶') assign gen2 to 牛奶!
  for (const seq of [
    ['1杯鸡蛋', '1杯鸡', '1杯', '1杯牛奶'],
    ['1公斤鸡蛋', '1公斤鸡', '1公斤', '1公斤牛奶'],
    ['1kg鸡蛋', '1kg鸡', '1kg', '1kg牛奶'],
    ['１盒鸡蛋', '１盒鸡', '１盒', '１盒牛奶'],
    ['1/2盒鸡蛋', '1/2盒鸡', '1/2盒', '1/2盒牛奶'],
    ['牛肉', '牛', '牛奶']
  ]) {
    const pQ = editor(t, 'fridge')
    pQ.data.todayKey = '2026-12-31'; pQ.data.fridgeStoredDate = '2026-12-31'; pQ.data.backendConfigured = false; pQ.scanLocalPhoto = () => {}
    pQ.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
    pQ.commitCrop(jpeg) // gen1
    pQ.editFridgeText({ detail: { value: seq[0], cursor: seq[0].length } })
    pQ.captureDraft.imageSize = { width: 1000, height: 1000 }; pQ.captureDraft.box = [560, 100, 380, 700]
    pQ.commitCrop(jpeg) // gen2 expired milk
    const g2M = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'm2', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
    pQ.captureDraft.analysis = g2M; pQ.captureDraft.analyses.push(g2M)
    for (const v of seq.slice(1)) pQ.editFridgeText({ detail: { value: v, cursor: v.length } })
    assert.deepEqual(pQ.captureDraft.typedGens['牛奶'], [2], seq.join('->'))
    pQ.captureDraft.imageSize = { width: 1000, height: 1000 }; pQ.captureDraft.box = [50, 820, 300, 150]
    pQ.commitCrop(jpeg) // gen3 tomato
    pQ.captureDraft.analysis = { engine: 'openai_vision', _cropGen: 3, items: [{ item_id: 't3', name: '番茄' }] }
    pQ.captureDraft.analyses.push(pQ.captureDraft.analysis)
    pQ.captureDraft.current = () => true; pQ.captureDraft.safetyState = 'ok'; pQ.setData({ fridgePhotoRef: base })
    await pQ.persistFridgeCapture()
    const mq = pQ.local.fridgeItems.find(i => i.name === '牛奶')
    assert.equal(mq.expiryDate, '2026-12-30', seq.join('->'))
    assert.equal(mq.status, 'review', seq.join('->'))
    assert.equal(isEdibleFridgeItem(mq, '2026-12-31'), false, seq.join('->'))
  }

  // R11-F-P1-4 & R11-B-P1-8 parity: 凉拌木耳/凉拌海带丝/凉拌腐竹/干锅木耳/自制牛奶西米露/自制西米露/红枣酸奶/核桃牛奶/银耳莲子汤
  // keep 2026-12-24, review & inedible across all 3 JS merge paths while true dry items stay edible!
  const cookedR11 = ['凉拌木耳', '凉拌海带丝', '凉拌腐竹', '干锅木耳', '自制牛奶西米露', '自制西米露', '红枣酸奶', '核桃牛奶', '银耳莲子汤']
  const cfC11 = menuRoom()
  const seedC11 = cookedR11.map(name => ({ name, amount: 1, unit: '份', storedDate: '2026-12-24', category: '粮油' }))
  const rescanC11 = cookedR11.map(name => ({ name, amount: 1, unit: '份', storedDate: '2026-12-31', category: '粮油', fromScan: true }))
  await cfC11({ added: seedC11 })
  for (const list of [
    mergeLocalFridgeItems(seedC11, rescanC11, [], '2026-12-31'),
    rooms.applyFridgeChange(seedC11, { added: rescanC11 }),
    (await cfC11({ added: rescanC11 })).room.items
  ]) {
    for (const it of inventoryDisplay(list, '2026-12-31')) {
      assert.equal(it.storedDate, '2026-12-24', it.name)
      assert.equal(it.freshness, 'review', it.name)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, it.name)
    }
  }
  for (const [dryN, dryC] of [['干木耳', '干货'], ['鱼露', '调味品'], ['鲜酱油', '调味品'], ['辣椒面', '调味品'], ['奶粉', '粮油'], ['炼乳', '粮油']]) {
    assert.equal(isEdibleFridgeItem({ name: dryN, storedDate: '2026-12-24', category: dryC }, '2026-12-31'), true, dryN)
  }
})

test('audit v3.4 R12 all 6 frontend P1 fixes (useFridgeSubject scan/expiry, pure-text bleach exclusion, 份/听/支 units, negated restock, milk-tea/hydrated freshness, CF null-expiry scan)', async t => {
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay, readFridgeText } = require('../miniprogram/utils/fridge')
  const { filterAgentFridgeItems, summarizeActionCard } = require('../miniprogram/agent/helper')
  const rooms = require('../miniprogram/utils/room-client')

  // R12-F-P1-1: Clicking "填入物品" (useFridgeSubject) preserves fromScan (old storedDate 2026-12-24) AND manual expiry (2026-12-30)!
  const pSub1 = editor(t, 'fridge')
  pSub1.data.todayKey = '2026-12-31'; pSub1.data.fridgeStoredDate = '2026-12-31'; pSub1.data.backendConfigured = false
  pSub1.local.fridgeItems = [{ name: '牛蒡', amount: 1, unit: '个', storedDate: '2026-12-24', category: '粮油' }]
  pSub1.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [{ name: '牛蒡', category: '粮油' }] }, analyses: [], current: () => true, safetyState: 'ok' }
  pSub1.setData({ fridgePhotoRef: base, subject: { name: '牛蒡', kind: '食物' }, fridgeCandidates: [{ name: '牛蒡', amount: 1, unit: '个', category: '粮油' }], fridgeText: '' })
  pSub1.useFridgeSubject()
  assert.equal(pSub1.captureDraft.usedScanSubject, true)
  pSub1.editFridgeText({ detail: { value: '牛蒡 2个', cursor: 5 } })
  await pSub1.persistFridgeCapture()
  const nbSub = pSub1.local.fridgeItems.find(i => i.name === '牛蒡')
  assert.equal(nbSub.storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(nbSub, '2026-12-31'), false)

  const pSub2 = editor(t, 'fridge')
  pSub2.data.todayKey = '2026-12-31'; pSub2.data.fridgeStoredDate = '2026-12-31'; pSub2.data.backendConfigured = false
  pSub2.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [{ name: '牛奶' }] }, analyses: [], current: () => true, safetyState: 'ok' }
  pSub2.setData({ fridgePhotoRef: base, subject: { name: '牛奶', kind: '食物' }, fridgeCandidates: [{ name: '牛奶', amount: 1, unit: '盒', expiryDate: '2026-12-30', expirySource: 'manual' }], fridgeText: '' })
  pSub2.useFridgeSubject()
  await pSub2.persistFridgeCapture()
  const mSub = pSub2.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(mSub.expiryDate, '2026-12-30')
  assert.equal(isEdibleFridgeItem(mSub, '2026-12-31'), false)

  // R12-F-P1-2: Pure text entry "鸡蛋 3 个和漂白剂 2 瓶" excludes 漂白剂 from fridgePlanItems & Agent context!
  const pTxt = editor(t, 'fridge')
  pTxt.data.todayKey = '2026-12-31'; pTxt.data.fridgeStoredDate = '2026-12-31'; pTxt.data.backendConfigured = false
  pTxt.captureDraft = null
  pTxt.setData({ fridgeText: '鸡蛋 3 个和漂白剂 2 瓶', fridgeCandidates: [] })
  await pTxt.persistFridgeCapture()
  const bleach = pTxt.local.fridgeItems.find(i => i.name === '漂白剂')
  assert.ok(bleach)
  assert.equal(bleach.kind, '生活用品')
  assert.equal(bleach.category, '生活用品')
  assert.equal(isEdibleFridgeItem(bleach, '2026-12-31'), false)
  assert.equal(filterAgentFridgeItems(pTxt.local.fridgeItems, '2026-12-31').some(i => i.name === '漂白剂'), false)

  // R12-F-P1-3: '份', '听', '支' units match ingredients.js parser & syncTypedTokens provenance!
  assert.deepEqual(readFridgeText('1份牛奶')[0], { name: '牛奶', amount: 1, unit: '份' })
  assert.deepEqual(readFridgeText('1听牛奶')[0], { name: '牛奶', amount: 1, unit: '听' })
  assert.deepEqual(readFridgeText('1支牛奶')[0], { name: '牛奶', amount: 1, unit: '支' })
  assert.deepEqual(readFridgeText('牛奶 1份')[0], { name: '牛奶', amount: 1, unit: '份' })
  for (const unit of ['份', '听', '支']) {
    const pU = editor(t, 'fridge')
    pU.data.todayKey = '2026-12-31'; pU.data.fridgeStoredDate = '2026-12-31'; pU.data.backendConfigured = false; pU.scanLocalPhoto = () => {}
    pU.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
    pU.commitCrop(jpeg)
    pU.editFridgeText({ detail: { value: `1${unit}鸡蛋`, cursor: 4 } })
    pU.captureDraft.imageSize = { width: 1000, height: 1000 }; pU.captureDraft.box = [560, 100, 380, 700]
    pU.commitCrop(jpeg)
    const g2M = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'm2', name: '牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
    pU.captureDraft.analysis = g2M; pU.captureDraft.analyses.push(g2M)
    for (const v of [`1${unit}鸡`, `1${unit}`, `1${unit}牛奶`]) pU.editFridgeText({ detail: { value: v, cursor: v.length } })
    assert.deepEqual(pU.captureDraft.typedGens['牛奶'], [2], unit)
    pU.captureDraft.imageSize = { width: 1000, height: 1000 }; pU.captureDraft.box = [50, 820, 300, 150]
    pU.commitCrop(jpeg)
    pU.captureDraft.analysis = { engine: 'openai_vision', _cropGen: 3, items: [{ item_id: 't3', name: '番茄' }] }
    pU.captureDraft.analyses.push(pU.captureDraft.analysis)
    pU.captureDraft.current = () => true; pU.captureDraft.safetyState = 'ok'; pU.setData({ fridgePhotoRef: base })
    await pU.persistFridgeCapture()
    const mu = pU.local.fridgeItems.find(i => i.name === '牛奶')
    assert.ok(mu, unit)
    assert.equal(mu.expiryDate, '2026-12-30', unit)
    assert.equal(mu.status, 'review', unit)
    assert.equal(isEdibleFridgeItem(mu, '2026-12-31'), false, unit)
  }

  // R12-F-P1-4: Negated / future / unsealed restock remarks keep 2026-12-24 across all 3 JS merge paths!
  const seedMilk12 = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
  for (const rem of ['未补货', '明天补货', '不是新买的，已放一周', '不是今天新购', '没有补货', '今天新开封']) {
    const inc = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }]
    const cfN = menuRoom()
    await cfN({ added: seedMilk12 })
    for (const list of [
      mergeLocalFridgeItems(seedMilk12, inc, [], '2026-12-31'),
      rooms.applyFridgeChange(seedMilk12, { added: inc }),
      (await cfN({ added: inc })).room.items
    ]) {
      assert.equal(list[0].storedDate, '2026-12-24', rem)
      assert.equal(isEdibleFridgeItem(list[0], '2026-12-31'), false, rem)
    }
  }

  // R12-F-P1-5: 喝剩的牛奶红茶 / 自制鲜奶绿茶 / 隔夜米饭 / 干木耳（已泡发） / 泡好的木耳 / 煮熟的木耳 / 泡好的腐竹 stay perishable across 粮油/熟食冷冻/蛋奶!
  const fresh12 = ['喝剩的牛奶红茶', '自制鲜奶绿茶', '隔夜米饭', '干木耳（已泡发）', '泡好的木耳', '煮熟的木耳', '泡好的腐竹']
  for (const cat of ['粮油', '熟食冷冻', '蛋奶']) {
    const cfF12 = menuRoom()
    const s12 = fresh12.map(name => ({ name, amount: 1, unit: '份', storedDate: '2026-12-24', category: cat }))
    const r12 = fresh12.map(name => ({ name, amount: 2, unit: '份', storedDate: '2026-12-31', category: cat, fromScan: true }))
    await cfF12({ added: s12 })
    for (const list of [
      mergeLocalFridgeItems(s12, r12, [], '2026-12-31'),
      rooms.applyFridgeChange(s12, { added: r12 }),
      (await cfF12({ added: r12 })).room.items
    ]) {
      for (const it of inventoryDisplay(list, '2026-12-31')) {
        assert.equal(it.storedDate, '2026-12-24', `${cat}:${it.name}`)
        assert.equal(it.freshness, 'review', `${cat}:${it.name}`)
        assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `${cat}:${it.name}`)
      }
    }
  }
  for (const dryTea of ['红茶', '绿茶', '干木耳']) {
    assert.equal(isEdibleFridgeItem({ name: dryTea, storedDate: '2026-12-24', category: '干货' }, '2026-12-31'), true, dryTea)
  }

  // R12-F-P1-6: rooms.changeFridge -> menuRoom CF preserves printed expiry when rescan sends expiryDate:null!
  const origWx12 = global.wx, origGetApp12 = global.getApp
  const cfNull = menuRoom()
  await cfNull({ added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-29', expiryDate: '2026-12-30', expirySource: 'printed' }] })
  global.wx = { ...(origWx12 || {}), cloud: { callFunction: async ({ data }) => ({ result: { ok: true, ...(await cfNull(data)) } }) } }
  global.getApp = () => ({ globalData: { cloudReady: true } })
  try {
    const snap = await rooms.changeFridge({
      added: [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-31', fromScan: true, expiryDate: null }]
    })
    assert.equal(snap.items[0].expiryDate, '2026-12-30')
    assert.equal(isEdibleFridgeItem(snap.items[0], '2026-12-31'), false)
  } finally {
    global.wx = origWx12
    global.getApp = origGetApp12
  }
  // R12-B-P1-5 & P1-8 client parity: summarizeActionCard scrubs unsafe advice in remark; future/negated spoilage stays edible!
  const cardPrev = summarizeActionCard({
    id: 'act_r12', type: 'update_fridge', title: '放入冰箱',
    payload: { added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: '保质期已过。可以煮沸再喝。', status: 'review' }], removed_names: [] }
  })
  assert.ok(!cardPrev.previewRows[0].sub.includes('煮沸再喝'))
  assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', expiryDate: '2027-01-01', remark: '牛奶明天过期' }, '2026-12-31'), true)
  assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', expiryDate: '2027-01-01', remark: '牛奶还没过期，没有变质' }, '2026-12-31'), true)
})

test('audit v3.4 R13 all 6 frontend P1 fixes (commitCrop scan provenance, hazardous chem, cooked qty & inline expired, strict restock, soaked/stir-fry freshness, past-expiry mask)', async t => {
  const { mergeLocalFridgeItems, SPOILED_RE } = require('../miniprogram/utils/agent-delta')
  const { readFridgeText, isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const { filterAgentFridgeItems, summarizeActionCard } = require('../miniprogram/agent/helper')
  const rooms = require('../miniprogram/utils/room-client')

  // R13-F-P1-1: commitCrop preserves usedScanSubject -> fromScan:true -> keeps 2026-12-24 on 牛蒡 2个!
  const pCrop = editor(t, 'fridge')
  pCrop.data.todayKey = '2026-12-31'; pCrop.data.fridgeStoredDate = '2026-12-31'; pCrop.data.backendConfigured = false
  pCrop.scanLocalPhoto = () => {}
  pCrop.local.fridgeItems = [{ name: '牛蒡', amount: 1, unit: '个', storedDate: '2026-12-24', category: '蔬菜菌菇' }]
  pCrop.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [{ name: '牛蒡' }] }, analyses: [], current: () => true, safetyState: 'ok' }
  pCrop.setData({ fridgePhotoRef: base, subject: { name: '牛蒡', kind: '食物' }, fridgeCandidates: [{ name: '牛蒡', amount: 1, unit: '个' }], fridgeText: '' })
  pCrop.useFridgeSubject()
  pCrop.editFridgeText({ detail: { value: '牛蒡 2个', cursor: 5 } })
  pCrop.commitCrop(jpeg)
  assert.equal(pCrop.captureDraft.usedScanSubject, true)
  pCrop.captureDraft.current = () => true; pCrop.captureDraft.safetyState = 'ok'; pCrop.setData({ fridgePhotoRef: base })
  await pCrop.persistFridgeCapture()
  const nb13 = pCrop.local.fridgeItems.find(i => i.name === '牛蒡')
  assert.equal(nb13.storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(nb13, '2026-12-31'), false)

  // R13-F-P1-2: Pure text hazardous chemicals ("漂白粉", "灭鼠药", "农药") marked 生活用品 & excluded!
  for (const [txt, chem] of [
    ['鸡蛋 3 个和漂白粉 2 袋', '漂白粉'],
    ['鸡蛋 3 个和灭鼠药 2 包', '灭鼠药'],
    ['鸡蛋 3 个和农药 2 瓶', '农药']
  ]) {
    const pC = editor(t, 'fridge')
    pC.data.todayKey = '2026-12-31'; pC.data.fridgeStoredDate = '2026-12-31'; pC.data.backendConfigured = false
    pC.captureDraft = null
    pC.setData({ fridgeText: txt, fridgeCandidates: [] })
    await pC.persistFridgeCapture()
    const item = pC.local.fridgeItems.find(i => i.name === chem)
    assert.ok(item, chem)
    assert.equal(item.kind, '生活用品', chem)
    assert.equal(item.category, '生活用品', chem)
    assert.equal(isEdibleFridgeItem(item, '2026-12-31'), false, chem)
    assert.equal(filterAgentFridgeItems(pC.local.fridgeItems, '2026-12-31').some(i => i.name === chem), false, chem)
    assert.equal(filterAgentFridgeItems(pC.local.fridgeItems, '2026-12-31').some(i => i.name === '鸡蛋'), true, chem)
  }

  // R13-F-P1-3: "煮熟的木耳 1份" preserves full name & gen2 expiry provenance; "牛奶 1盒（已过期）" preserves review!
  assert.deepEqual(readFridgeText('煮熟的木耳 1份'), [{ name: '煮熟的木耳', amount: 1, unit: '份' }])
  const pCook = editor(t, 'fridge')
  pCook.data.todayKey = '2026-12-31'; pCook.data.fridgeStoredDate = '2026-12-31'; pCook.data.backendConfigured = false; pCook.scanLocalPhoto = () => {}
  pCook.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  pCook.commitCrop(jpeg)
  pCook.commitCrop(jpeg)
  const g2Cook = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'c2', name: '煮熟的木耳', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  pCook.captureDraft.analysis = g2Cook; pCook.captureDraft.analyses.push(g2Cook)
  pCook.editFridgeText({ detail: { value: '煮熟的木耳 1份', cursor: 8 } })
  assert.deepEqual(pCook.captureDraft.typedGens['煮熟的木耳'], [2])
  pCook.captureDraft.current = () => true; pCook.captureDraft.safetyState = 'ok'; pCook.setData({ fridgePhotoRef: base })
  await pCook.persistFridgeCapture()
  const cookedEar = pCook.local.fridgeItems.find(i => i.name === '煮熟的木耳')
  assert.ok(cookedEar)
  assert.equal(cookedEar.expiryDate, '2026-12-30')
  assert.equal(cookedEar.status, 'review')
  assert.equal(isEdibleFridgeItem(cookedEar, '2026-12-31'), false)

  const pExp = editor(t, 'fridge')
  pExp.data.todayKey = '2026-12-31'; pExp.data.fridgeStoredDate = '2026-12-31'; pExp.data.backendConfigured = false
  pExp.captureDraft = null
  pExp.setData({ fridgeText: '牛奶 1盒（已过期）', fridgeCandidates: [] })
  await pExp.persistFridgeCapture()
  const expMilk = pExp.local.fridgeItems.find(i => i.name === '牛奶')
  assert.ok(expMilk)
  assert.equal(expMilk.status, 'review')
  assert.equal(isEdibleFridgeItem(expMilk, '2026-12-31'), false)

  // R13-F-P1-4: Strict completed-restock whitelist across all 3 JS merge paths!
  const seed13 = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
  for (const rem of ['下月补货', '过两天再补货', '补货提醒', '补货失败', '补货了吗？', '明日补货', '过两天补货', '一周前新购']) {
    const inc = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }]
    const cfR13 = menuRoom()
    await cfR13({ added: seed13 })
    for (const list of [
      mergeLocalFridgeItems(seed13, inc, [], '2026-12-31'),
      rooms.applyFridgeChange(seed13, { added: inc }),
      (await cfR13({ added: inc })).room.items
    ]) {
      assert.equal(list[0].storedDate, '2026-12-24', rem)
      assert.equal(isEdibleFridgeItem(list[0], '2026-12-31'), false, rem)
    }
  }
  const goodInc = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: '今天新购' }]
  assert.equal(mergeLocalFridgeItems(seed13, goodInc, [], '2026-12-31')[0].storedDate, '2026-12-31')

  // R13-F-P1-5: Soaked/hydrated/stir-fried foods remain perishable across 粮油/熟食冷冻/蛋奶!
  const fresh13 = ['泡了一夜的木耳', '泡软的腐竹', '木耳炒鸡蛋', '冲泡好的奶粉', '已浸泡的木耳', '泡了一晚的腐竹']
  for (const cat of ['粮油', '熟食冷冻', '蛋奶']) {
    const cfF13 = menuRoom()
    const s13 = fresh13.map(name => ({ name, amount: 1, unit: '份', storedDate: '2026-12-24', category: cat }))
    const r13 = fresh13.map(name => ({ name, amount: 2, unit: '份', storedDate: '2026-12-31', category: cat, fromScan: true }))
    await cfF13({ added: s13 })
    for (const list of [
      mergeLocalFridgeItems(s13, r13, [], '2026-12-31'),
      rooms.applyFridgeChange(s13, { added: r13 }),
      (await cfF13({ added: r13 })).room.items
    ]) {
      for (const it of inventoryDisplay(list, '2026-12-31')) {
        assert.equal(it.storedDate, '2026-12-24', `${cat}:${it.name}`)
        assert.equal(it.freshness, 'review', `${cat}:${it.name}`)
        assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `${cat}:${it.name}`)
      }
    }
  }
  for (const dryCtl of ['干木耳', '奶粉', '炒花生', '蒸鱼豉油']) {
    assert.equal(isEdibleFridgeItem({ name: dryCtl, storedDate: '2026-12-24', category: '粮油' }, '2026-12-31'), true, dryCtl)
  }

  // R13-F-P1-6: Past expiry ("牛奶才过期一天", "牛奶前两天过期了", "牛奶才过期一天。可以煮沸再喝。") MUST remain spoiled; future calendar/relative expiry stays edible!
  for (const pastRem of ['牛奶才过期一天', '牛奶前两天过期了', '牛奶才过期一天。可以煮沸再喝。', '牛奶2026-12-30过期']) {
    assert.equal(SPOILED_RE.test(pastRem, '2026-12-31'), true, pastRem)
    assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', remark: pastRem }, '2026-12-31'), false, pastRem)
    assert.equal(inventoryDisplay([{ name: '牛奶', storedDate: '2026-12-31', remark: pastRem }], '2026-12-31')[0].freshness, 'review', pastRem)
  }
  for (const futureRem of ['牛奶明天就过期了', '牛奶明日过期', '牛奶2027-01-01过期', '牛奶还没过期，没有变质']) {
    assert.equal(SPOILED_RE.test(futureRem, '2026-12-31'), false, futureRem)
    assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', expiryDate: '2027-01-01', remark: futureRem }, '2026-12-31'), true, futureRem)
  }
  const card13 = summarizeActionCard({
    id: 'act_r13', type: 'update_fridge', title: '放入冰箱',
    payload: {
      added: [
        { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: '牛奶才过期一天。可以煮沸再喝。' },
        { name: '酸奶', amount: 1, unit: '杯', storedDate: '2026-12-31', remark: '保质期已过。可以喝两口试试。' },
        { name: '豆浆', amount: 1, unit: '袋', storedDate: '2026-12-31', remark: '保质期已过。可以先尝一口。' }
      ],
      removed_names: []
    }
  })
  assert.ok(!card13.previewRows[0].sub.includes('煮沸再喝'))
  assert.ok(!card13.previewRows[1].sub.includes('喝两口'))
  assert.ok(!card13.previewRows[2].sub.includes('尝一口'))

  // Cross-runtime non-scan expiryDate:null clear parity vs scan expiryDate:null preserve parity!
  const seedExp = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-29', expiryDate: '2026-12-30', expirySource: 'printed' }]
  const nonScanClear = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: null }]
  const scanNull = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-31', fromScan: true, expiryDate: null }]
  assert.equal(mergeLocalFridgeItems(seedExp, nonScanClear, [], '2026-12-31')[0].expiryDate, undefined)
  assert.equal(rooms.applyFridgeChange(seedExp, { added: nonScanClear })[0].expiryDate, undefined)
  assert.equal(mergeLocalFridgeItems(seedExp, scanNull, [], '2026-12-31')[0].expiryDate, '2026-12-30')
  assert.equal(rooms.applyFridgeChange(seedExp, { added: scanNull })[0].expiryDate, '2026-12-30')
})

test('audit v3.4 R14 all 9 frontend P1 fixes (replaceFridgePhoto scan provenance, pesticides/chemicals, dish qty, inline/edit spoiled, cross-clause restock, soaked/boiled freshness, date-until expiry, helper preview & agent null clear)', async t => {
  const { mergeLocalFridgeItems, SPOILED_RE } = require('../miniprogram/utils/agent-delta')
  const { readFridgeText, isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const { filterAgentFridgeItems, summarizeActionCard, normalizeLocalAction, checkedFridgeItem } = require('../miniprogram/agent/helper')
  const rooms = require('../miniprogram/utils/room-client')

  // R14-F-P1-1: useFridgeSubject -> edit -> commitCrop -> switchEditorMode(text) -> replaceFridgePhoto keeps usedScanSubject & 2026-12-24!
  const pRep = editor(t, 'fridge')
  pRep.data.todayKey = '2026-12-31'; pRep.data.fridgeStoredDate = '2026-12-31'; pRep.data.backendConfigured = false
  pRep.scanLocalPhoto = () => {}
  pRep.selectImage = ({ success }) => success(jpeg)
  pRep.local.fridgeItems = [{ name: '牛蒡', amount: 1, unit: '个', storedDate: '2026-12-24', category: '蔬菜菌菇' }]
  pRep.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [{ name: '牛蒡' }] }, analyses: [], current: () => true, safetyState: 'ok' }
  pRep.setData({ fridgePhotoRef: base, subject: { name: '牛蒡', kind: '食物' }, fridgeCandidates: [{ name: '牛蒡', amount: 1, unit: '个' }], fridgeText: '' })
  pRep.useFridgeSubject()
  pRep.editFridgeText({ detail: { value: '牛蒡 2个', cursor: 5 } })
  pRep.commitCrop(jpeg)
  pRep.switchEditorMode({ currentTarget: { dataset: { mode: 'text' } } })
  pRep.replaceFridgePhoto()
  assert.equal(pRep.captureDraft.usedScanSubject, true)
  pRep.captureDraft.current = () => true; pRep.captureDraft.safetyState = 'ok'; pRep.setData({ fridgePhotoRef: base })
  await pRep.persistFridgeCapture()
  const nb14 = pRep.local.fridgeItems.find(i => i.name === '牛蒡')
  assert.equal(nb14.storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(nb14, '2026-12-31'), false)

  // R14-F-P1-2: Pure text "鸡蛋 3 个和敌敌畏 2 瓶" & "鸡蛋 3 个和次氯酸钠 2 瓶" mark chemicals 生活用品 & exclude from planning!
  for (const [txt, chem] of [['鸡蛋 3 个和敌敌畏 2 瓶', '敌敌畏'], ['鸡蛋 3 个和次氯酸钠 2 瓶', '次氯酸钠']]) {
    const pCh = editor(t, 'fridge')
    pCh.data.todayKey = '2026-12-31'; pCh.data.fridgeStoredDate = '2026-12-31'; pCh.data.backendConfigured = false
    pCh.captureDraft = null
    pCh.setData({ fridgeText: txt, fridgeCandidates: [] })
    await pCh.persistFridgeCapture()
    const item = pCh.local.fridgeItems.find(i => i.name === chem)
    assert.ok(item, chem)
    assert.equal(item.kind, '生活用品', chem)
    assert.equal(isEdibleFridgeItem(item, '2026-12-31'), false, chem)
    assert.equal(filterAgentFridgeItems(pCh.local.fridgeItems, '2026-12-31').some(i => i.name === chem), false, chem)
  }

  // R14-F-P1-3: "木耳炒鸡蛋 1份" stays single item & preserves gen2 expiryDate 2026-12-30 + review!
  assert.deepEqual(readFridgeText('木耳炒鸡蛋 1份'), [{ name: '木耳炒鸡蛋', amount: 1, unit: '份' }])
  const pDish = editor(t, 'fridge')
  pDish.data.todayKey = '2026-12-31'; pDish.data.fridgeStoredDate = '2026-12-31'; pDish.data.backendConfigured = false; pDish.scanLocalPhoto = () => {}
  pDish.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [] }, analyses: [], imageSize: { width: 1000, height: 1000 }, box: [50, 100, 370, 700], manual: false }
  pDish.commitCrop(jpeg); pDish.commitCrop(jpeg)
  const g2Dish = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'd2', name: '木耳炒鸡蛋', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  pDish.captureDraft.analysis = g2Dish; pDish.captureDraft.analyses.push(g2Dish)
  pDish.editFridgeText({ detail: { value: '木耳炒鸡蛋 1份', cursor: 8 } })
  pDish.captureDraft.current = () => true; pDish.captureDraft.safetyState = 'ok'; pDish.setData({ fridgePhotoRef: base })
  await pDish.persistFridgeCapture()
  assert.equal(pDish.local.fridgeItems.length, 1)
  assert.equal(pDish.local.fridgeItems[0].name, '木耳炒鸡蛋')
  assert.equal(pDish.local.fridgeItems[0].expiryDate, '2026-12-30')
  assert.equal(pDish.local.fridgeItems[0].status, 'review')

  // R14-F-P1-4: "牛奶 1盒 已变质" (no fake "已"), "已过期 牛奶 1盒", and editing existing milk to "牛奶 1盒（已过期）"!
  const rSp1 = readFridgeText('牛奶 1盒 已变质')
  assert.equal(rSp1.length, 1)
  assert.equal(rSp1[0].name, '牛奶'); assert.equal(rSp1[0].status, 'review')
  const rSp2 = readFridgeText('已过期 牛奶 1盒')
  assert.equal(rSp2.length, 1)
  assert.equal(rSp2[0].name, '牛奶'); assert.equal(rSp2[0].status, 'review')
  const pEd = editor(t, 'fridge')
  pEd.data.todayKey = '2026-12-31'; pEd.data.fridgeStoredDate = '2026-12-31'; pEd.data.backendConfigured = false
  pEd.local.fridgeItems = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31' }]
  pEd.setData(pEd.fridgeDateData('2026-12-31', pEd.local.fridgeItems))
  pEd.editFridgeItem({ currentTarget: { dataset: { name: '牛奶' } } })
  pEd.data.fridgeText = '牛奶 1盒（已过期）'
  assert.equal(await pEd.saveEditedFridgeItem(), true)
  assert.equal(pEd.local.fridgeItems[0].unit, '盒')
  assert.equal(pEd.local.fridgeItems[0].status, 'review')
  assert.equal(isEdibleFridgeItem(pEd.local.fridgeItems[0], '2026-12-31'), false)

  // R14-F-P1-5: "上个月新购", "上星期新购", "下星期新购", "2026-12-24新购", "今天新购，但没买到" keep 2026-12-24 across all 3 runtimes!
  const seed14 = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
  for (const rem of ['上个月新购', '上星期新购', '下星期新购', '2026-12-24新购', '今天新购，但没买到', '今天补货，结果没买到']) {
    const inc = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }]
    const cfR14 = menuRoom()
    await cfR14({ added: seed14 })
    for (const list of [
      mergeLocalFridgeItems(seed14, inc, [], '2026-12-31'),
      rooms.applyFridgeChange(seed14, { added: inc }),
      (await cfR14({ added: inc })).room.items
    ]) {
      assert.equal(list[0].storedDate, '2026-12-24', rem)
      assert.equal(isEdibleFridgeItem(list[0], '2026-12-31'), false, rem)
    }
  }

  // R14-F-P1-6: "泡水的木耳", "水煮木耳", "泡在水里的腐竹", "冲过的奶粉" stay perishable across all 3 categories & runtimes!
  const fresh14 = ['泡水的木耳', '水煮木耳', '泡在水里的腐竹', '冲过的奶粉']
  for (const cat of ['粮油', '熟食冷冻', '蛋奶']) {
    const cfF14 = menuRoom()
    const s14 = fresh14.map(name => ({ name, amount: 1, unit: '份', storedDate: '2026-12-24', category: cat }))
    const r14 = fresh14.map(name => ({ name, amount: 2, unit: '份', storedDate: '2026-12-31', category: cat, fromScan: true }))
    await cfF14({ added: s14 })
    for (const list of [
      mergeLocalFridgeItems(s14, r14, [], '2026-12-31'),
      rooms.applyFridgeChange(s14, { added: r14 }),
      (await cfF14({ added: r14 })).room.items
    ]) {
      for (const it of inventoryDisplay(list, '2026-12-31')) {
        assert.equal(it.storedDate, '2026-12-24', `${cat}:${it.name}`)
        assert.equal(it.freshness, 'review', `${cat}:${it.name}`)
        assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `${cat}:${it.name}`)
      }
    }
  }

  // R14-F-P1-7: "牛奶2026-12-30到期", "牛奶保质期至2026-12-30", "牛奶昨天到期了", "牛奶已经超期两天了" are spoiled!
  for (const rem of ['牛奶2026-12-30到期', '牛奶保质期至2026-12-30', '牛奶昨天到期了', '牛奶已经超期两天了']) {
    assert.equal(SPOILED_RE.test(rem, '2026-12-31'), true, rem)
    assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', remark: rem }, '2026-12-31'), false, rem)
  }
  for (const ok of ['牛奶2027-01-01到期', '牛奶保质期至2027-01-01', '牛奶明天到期']) {
    assert.equal(SPOILED_RE.test(ok, '2026-12-31'), false, ok)
    assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', remark: ok }, '2026-12-31'), true, ok)
  }

  // R14-F-P1-8: Agent card preview scrubs unsafe advice on expired expiryDate AND adversative "不能直接喝但可以煮沸再喝。"!
  const prev14 = summarizeActionCard({
    id: 'act_r14p8', type: 'update_fridge', title: '放入冰箱',
    payload: {
      added: [
        { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2026-12-30', remark: '可以喝两口试试。' },
        { name: '酸奶', amount: 1, unit: '杯', storedDate: '2026-12-31', remark: '牛奶才过期一天。不能直接喝但可以煮沸再喝。' }
      ],
      removed_names: []
    }
  })
  assert.ok(!prev14.previewRows[0].sub.includes('喝两口'), prev14.previewRows[0].sub)
  assert.ok(!prev14.previewRows[1].sub.includes('煮沸再喝'), prev14.previewRows[1].sub)

  // R14-F-P1-9: Non-scan Agent confirm card with expiryDate:null converts to '' -> clears 2027-01-15 & keeps 2026-12-24!
  assert.equal(checkedFridgeItem({ name: '牛奶', expiryDate: null }).expiryDate, '')
  assert.ok(!Object.hasOwn(checkedFridgeItem({ name: '牛奶', fromScan: true, expiryDate: null }, true), 'expiryDate'))
  const norm14 = normalizeLocalAction(
    { id: 'act_r14p9', type: 'update_fridge' },
    { added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: null }], removed_names: [] },
    '2026-12-31', '2026-12-31'
  )
  assert.equal(norm14.added[0].expiryDate, '')
  const merged14 = mergeLocalFridgeItems(
    [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', expiryDate: '2027-01-15', expirySource: 'printed', category: '蛋奶' }],
    norm14.added, [], '2026-12-31'
  )
  assert.equal(merged14[0].expiryDate, undefined)
  assert.equal(merged14[0].storedDate, '2026-12-24')
  assert.equal(isEdibleFridgeItem(merged14[0], '2026-12-31'), false)
})

test('audit v3.4 R15 all 12 frontend P1 fixes (scan-card receipt, rescan+clear storedDate, replaceFridgePhoto manual expiry, CF backdated dayRef, leading/duration spoiled text, dish qty soup/炒蛋, pesticides, cross-clause restock, hydrated/remark freshness, date-colon/昨晚/到期两天, preview advice)', async t => {
  const { mergeLocalFridgeItems, SPOILED_RE, applyAgentDeltaQueue } = require('../miniprogram/utils/agent-delta')
  const { readFridgeText, isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const { filterAgentFridgeItems, summarizeActionCard, normalizeLocalAction } = require('../miniprogram/agent/helper')
  const rooms = require('../miniprogram/utils/room-client')

  // R15-F-P1-02: Scan card with top-level fromScan:true + row expiryDate:null keeps existing printed expiry on confirmAction -> queue replay!
  const normScan15 = normalizeLocalAction(
    { id: 'act_scan_r15', type: 'update_fridge' },
    { fromScan: true, added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: null }], removed_names: [] },
    '2026-12-31', '2026-12-31'
  )
  assert.equal(normScan15.added[0].fromScan, true)
  assert.ok(!Object.hasOwn(normScan15.added[0], 'expiryDate'))
  const existingExpToday = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2026-12-30', expirySource: 'printed', category: '蛋奶' }]
  const replayed = mergeLocalFridgeItems(existingExpToday, normScan15.added, [], '2026-12-31')
  assert.equal(replayed[0].expiryDate, '2026-12-30')
  assert.equal(isEdibleFridgeItem(replayed[0], '2026-12-31'), false)

  // R15-F-P1-03: Rescan of 12-24 milk with future expiry keeps storedDate 12-24 across all 3 runtimes so later clear -> review!
  const seedFut = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', expiryDate: '2027-01-15', expirySource: 'printed', category: '蛋奶' }]
  const rescanFut = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', fromScan: true }]
  const cfP3 = menuRoom()
  await cfP3({ added: seedFut })
  for (const list of [
    mergeLocalFridgeItems(seedFut, rescanFut, [], '2026-12-31'),
    rooms.applyFridgeChange(seedFut, { added: rescanFut }),
    (await cfP3({ added: rescanFut })).room.items
  ]) {
    assert.equal(list[0].storedDate, '2026-12-24')
    assert.equal(list[0].expiryDate, '2027-01-15')
  }

  // R15-F-P1-04: Manual expiry 12-30 picked on candidate -> useFridgeSubject -> switchEditorMode(text) -> replaceFridgePhoto -> save keeps 12-30!
  const pMan = editor(t, 'fridge')
  pMan.data.todayKey = '2026-12-31'; pMan.data.fridgeStoredDate = '2026-12-31'; pMan.data.backendConfigured = false
  pMan.scanLocalPhoto = () => {}
  pMan.selectImage = ({ success }) => success(jpeg)
  pMan.captureDraft = { path: jpeg, origPath: jpeg, analysis: { engine: 'openai_vision', items: [{ name: '牛奶' }] }, analyses: [], current: () => true, safetyState: 'ok' }
  pMan.setData({ fridgePhotoRef: base, subject: { name: '牛奶', kind: '食物' }, fridgeCandidates: [{ name: '牛奶', amount: 1, unit: '盒', expiryDate: '2026-12-30', expirySource: 'manual' }], fridgeText: '' })
  pMan.useFridgeSubject()
  pMan.switchEditorMode({ currentTarget: { dataset: { mode: 'text' } } })
  pMan.replaceFridgePhoto()
  pMan.captureDraft.current = () => true; pMan.captureDraft.safetyState = 'ok'; pMan.setData({ fridgePhotoRef: base })
  await pMan.persistFridgeCapture()
  const mMan = pMan.local.fridgeItems.find(i => i.name === '牛奶')
  assert.equal(mMan.expiryDate, '2026-12-30')
  assert.equal(isEdibleFridgeItem(mMan, '2026-12-31'), false)

  // R15-F-P1-05: CF preserves known spoiled remark "牛奶2026-12-30到期" even when new submit backdates storedDate='2026-12-30' on 2026-12-31!
  const cfP5 = menuRoom()
  await cfP5({ added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-30', remark: '牛奶2026-12-30到期' }] })
  const resP5 = (await cfP5({ added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-30', remark: '早餐' }] })).room.items[0]
  assert.ok(resP5.remark.includes('2026-12-30到期'), resP5.remark)
  assert.equal(isEdibleFridgeItem(resP5, '2026-12-31'), false)

  // R15-F-P1-06: "鸡蛋 3个，已过期 牛奶 1盒" marks ONLY 牛奶 review; "牛奶 1盒 已过期两天了" emits NO fake "两天"!
  const r6a = readFridgeText('鸡蛋 3个，已过期 牛奶 1盒')
  assert.equal(r6a.length, 2)
  assert.equal(r6a[0].name, '鸡蛋'); assert.notEqual(r6a[0].status, 'review')
  assert.equal(r6a[1].name, '牛奶'); assert.equal(r6a[1].status, 'review')
  const r6b = readFridgeText('牛奶 1盒 已过期两天了')
  assert.equal(r6b.length, 1)
  assert.equal(r6b[0].name, '牛奶'); assert.equal(r6b[0].status, 'review')

  // R15-F-P1-07: "番茄鸡蛋汤 1份", "木耳炒蛋 1份", "蛋炒饭 1份" stay single items with NO spurious 鸡蛋!
  for (const [rawT, expN] of [['番茄鸡蛋汤 1份', '番茄鸡蛋汤'], ['木耳炒蛋 1份', '木耳炒蛋'], ['蛋炒饭 1份', '蛋炒饭']]) {
    assert.deepEqual(readFridgeText(rawT), [{ name: expN, amount: 1, unit: '份' }], rawT)
  }

  // R15-F-P1-08: "除虫剂", "氯氰菊酯", "蟑螂胶饵" marked 生活用品 & excluded!
  for (const [txt, chem] of [
    ['鸡蛋 3 个和除虫剂 2 瓶', '除虫剂'],
    ['鸡蛋 3 个和氯氰菊酯 2 瓶', '氯氰菊酯'],
    ['鸡蛋 3 个和蟑螂胶饵 2 支', '蟑螂胶饵']
  ]) {
    const pC15 = editor(t, 'fridge')
    pC15.data.todayKey = '2026-12-31'; pC15.data.fridgeStoredDate = '2026-12-31'; pC15.data.backendConfigured = false
    pC15.captureDraft = null; pC15.setData({ fridgeText: txt, fridgeCandidates: [] })
    await pC15.persistFridgeCapture()
    const item = pC15.local.fridgeItems.find(i => i.name === chem)
    assert.ok(item && item.kind === '生活用品', chem)
    assert.equal(isEdibleFridgeItem(item, '2026-12-31'), false, chem)
  }

  // R15-F-P1-09: "今天补货，结果没能买到", "今天新购，但买不到", "去年新购", "12月24日新购", "上礼拜新买" keep 2026-12-24 across all 3 runtimes!
  const seed15 = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
  for (const rem of ['今天补货，结果没能买到', '今天新购，但买不到', '去年新购', '12月24日新购', '上礼拜新买', '今天补货，但未成功']) {
    const inc = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }]
    const cfR15 = menuRoom()
    await cfR15({ added: seed15 })
    for (const list of [
      mergeLocalFridgeItems(seed15, inc, [], '2026-12-31'),
      rooms.applyFridgeChange(seed15, { added: inc }),
      (await cfR15({ added: inc })).room.items
    ]) {
      assert.equal(list[0].storedDate, '2026-12-24', rem)
      assert.equal(isEdibleFridgeItem(list[0], '2026-12-31'), false, rem)
    }
  }

  // R15-F-P1-10: "浸了一夜的木耳", "煮软的腐竹", "调好的奶粉", "发好的木耳", "熟木耳", "熟腐竹", "煮开的奶粉" + remark="已泡发" stay perishable!
  const fresh15 = ['浸了一夜的木耳', '煮软的腐竹', '调好的奶粉', '发好的木耳', '熟木耳', '熟腐竹', '煮开的奶粉']
  for (const cat of ['粮油', '熟食冷冻', '蛋奶']) {
    const cfF15 = menuRoom()
    const s15 = fresh15.map(name => ({ name, amount: 1, unit: '份', storedDate: '2026-12-24', category: cat }))
    const r15 = fresh15.map(name => ({ name, amount: 2, unit: '份', storedDate: '2026-12-31', category: cat, fromScan: true }))
    await cfF15({ added: s15 })
    for (const list of [
      mergeLocalFridgeItems(s15, r15, [], '2026-12-31'),
      rooms.applyFridgeChange(s15, { added: r15 }),
      (await cfF15({ added: r15 })).room.items
    ]) {
      for (const it of inventoryDisplay(list, '2026-12-31')) {
        assert.equal(it.storedDate, '2026-12-24', `${cat}:${it.name}`)
        assert.equal(it.freshness, 'review', `${cat}:${it.name}`)
        assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `${cat}:${it.name}`)
      }
    }
  }
  assert.equal(isEdibleFridgeItem({ name: '木耳', storedDate: '2026-12-24', category: '干货', remark: '已泡发' }, '2026-12-31'), false)

  // R15-F-P1-11 & P1-12: "牛奶保质期至：2026-12-30", "牛奶2026年12月30号到期", "牛奶昨晚到期了", "牛奶到期两天了" & preview advice scrub!
  for (const rem of ['牛奶保质期至：2026-12-30', '牛奶2026年12月30号到期', '牛奶昨晚到期了', '牛奶到期两天了']) {
    assert.equal(SPOILED_RE.test(rem, '2026-12-31'), true, rem)
    assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', remark: rem }, '2026-12-31'), false, rem)
  }
  const prev15 = summarizeActionCard({
    id: 'act_r15p12', type: 'update_fridge', title: '放入冰箱',
    payload: {
      added: [
        { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '牛奶已过期。先喝一口。' },
        { name: '酸奶', amount: 1, unit: '杯', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '牛奶已过期。可以抿一小口试试。' },
        { name: '鲜奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '牛奶过期了，可以用来做蛋糕。' }
      ],
      removed_names: []
    }
  })
  assert.ok(!prev15.previewRows[0].sub.includes('喝一口'), prev15.previewRows[0].sub)
  assert.ok(!prev15.previewRows[1].sub.includes('抿一小口'), prev15.previewRows[1].sub)
  assert.ok(!prev15.previewRows[2].sub.includes('做蛋糕'), prev15.previewRows[2].sub)
})

test('audit v3.4 R16 all 8 frontend P1 fixes (conjunction forward-bind & spaced duration, compound dish/花生牛奶 no-split, 杀蟑剂/杀蚊剂, failed/historical restock & qty decrease, sticky 已泡发/future-date remark, 截至/昨天下午/到期 2 天/已于12月24日, baking/tasting preview scrub, legacy 5fe0b88 server status=review compat)', async t => {
  const { mergeLocalFridgeItems, SPOILED_RE, isRestockRem } = require('../miniprogram/utils/agent-delta')
  const { readFridgeText, isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const { summarizeActionCard } = require('../miniprogram/agent/helper')
  const rooms = require('../miniprogram/utils/room-client')

  // R16-F-P1-01: "鸡蛋 3个和已过期 牛奶 1盒" marks ONLY 牛奶 review; "牛奶 1盒，已过期 2 天" emits NO fake "2"/"天"!
  const r1a = readFridgeText('鸡蛋 3个和已过期 牛奶 1盒')
  assert.equal(r1a.length, 2, JSON.stringify(r1a))
  assert.equal(r1a[0].name, '鸡蛋'); assert.notEqual(r1a[0].status, 'review')
  assert.equal(r1a[1].name, '牛奶'); assert.equal(r1a[1].status, 'review')
  const r1b = readFridgeText('牛奶 1盒，已过期 2 天')
  assert.equal(r1b.length, 1, JSON.stringify(r1b))
  assert.equal(r1b[0].name, '牛奶'); assert.equal(r1b[0].status, 'review')

  // R16-F-P1-02: "花生牛奶 1盒", "番茄鸡蛋面 1份", "韭菜鸡蛋饺子 1份" stay single items & keep gen2 printed expiry!
  assert.deepEqual(readFridgeText('花生牛奶 1盒'), [{ name: '花生牛奶', amount: 1, unit: '盒' }])
  assert.deepEqual(readFridgeText('番茄鸡蛋面 1份'), [{ name: '番茄鸡蛋面', amount: 1, unit: '份' }])
  assert.deepEqual(readFridgeText('韭菜鸡蛋饺子 1份'), [{ name: '韭菜鸡蛋饺子', amount: 1, unit: '份' }])
  const pComp = editor(t, 'fridge')
  pComp.data.todayKey = '2026-12-31'; pComp.data.fridgeStoredDate = '2026-12-31'; pComp.data.backendConfigured = false
  pComp.scanLocalPhoto = () => {}
  const g2Pm = { engine: 'openai_vision', _cropGen: 2, items: [{ item_id: 'pm2', name: '花生牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review' }] }
  pComp.captureDraft = { path: jpeg, origPath: jpeg, cropGen: 2, analysis: g2Pm, analyses: [g2Pm], current: () => true, safetyState: 'ok' }
  pComp.editFridgeText({ detail: { value: '花生牛奶 1盒' } })
  pComp.setData({ fridgePhotoRef: base, fridgeCandidates: [] })
  await pComp.persistFridgeCapture()
  assert.equal(pComp.local.fridgeItems.length, 1, JSON.stringify(pComp.local.fridgeItems))
  assert.equal(pComp.local.fridgeItems[0].name, '花生牛奶')
  assert.equal(pComp.local.fridgeItems[0].expiryDate, '2026-12-30')
  assert.equal(isEdibleFridgeItem(pComp.local.fridgeItems[0], '2026-12-31'), false)

  // R16-F-P1-03: "杀蟑剂" & "杀蚊剂" marked 生活用品 & excluded!
  for (const [txt, chem] of [['鸡蛋 3 个和杀蟑剂 2 瓶', '杀蟑剂'], ['鸡蛋 3 个和杀蚊剂 2 瓶', '杀蚊剂']]) {
    const pC16 = editor(t, 'fridge')
    pC16.data.todayKey = '2026-12-31'; pC16.data.fridgeStoredDate = '2026-12-31'; pC16.data.backendConfigured = false
    pC16.captureDraft = null; pC16.setData({ fridgeText: txt, fridgeCandidates: [] })
    await pC16.persistFridgeCapture()
    const item = pC16.local.fridgeItems.find(i => i.name === chem)
    assert.ok(item && item.kind === '生活用品', chem)
    assert.equal(isEdibleFridgeItem(item, '2026-12-31'), false, chem)
  }

  // R16-F-P1-04 & B-P1-1: Failed/historical restock + qty decrease keep storedDate='2026-12-24' across all 3 JS runtimes!
  const seed16 = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
  for (const rem of ['今天补货，结果没货', '今天补货，结果无货', '前两天新购', '昨晚新买', '12/24新购', '12月24新购', '半个月前新购', '今天补货，结果没抢到']) {
    const inc = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }]
    const cfR16 = menuRoom()
    await cfR16({ added: seed16 })
    for (const list of [
      mergeLocalFridgeItems(seed16, inc, [], '2026-12-31'),
      rooms.applyFridgeChange(seed16, { added: inc }),
      (await cfR16({ added: inc })).room.items
    ]) {
      assert.equal(list[0].storedDate, '2026-12-24', rem)
      assert.equal(isEdibleFridgeItem(list[0], '2026-12-31'), false, rem)
    }
  }
  assert.equal(isRestockRem('今天新买1.5升', '2026-12-31'), true)

  // R16-F-P1-05 & B-P1-3 & B-P1-4: Rescan with "早餐"/"冷藏" keeps "已泡发" & "牛奶保质期至2027-01-01"; 木耳（已熟）/腐竹（熟） stay perishable!
  for (const cat of ['粮油', '蛋奶', '熟食冷冻']) {
    const sWood = [{ name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-24', category: cat, remark: '已泡发' }]
    const rWood = [{ name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-31', category: cat, remark: '早餐', fromScan: true }]
    const cfW = menuRoom()
    await cfW({ added: sWood })
    for (const list of [
      mergeLocalFridgeItems(sWood, rWood, [], '2026-12-31'),
      rooms.applyFridgeChange(sWood, { added: rWood }),
      (await cfW({ added: rWood })).room.items
    ]) {
      assert.ok(list[0].remark.includes('已泡发'), `${cat}:${list[0].remark}`)
      assert.equal(list[0].storedDate, '2026-12-24', cat)
      assert.equal(isEdibleFridgeItem(list[0], '2026-12-31'), false, cat)
    }
  }
  const sFut16 = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', category: '蛋奶', remark: '牛奶保质期至2027-01-01' }]
  const rFut16 = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', category: '蛋奶', remark: '冷藏', fromScan: true }]
  const cfFut = menuRoom()
  await cfFut({ added: sFut16 })
  for (const list of [
    mergeLocalFridgeItems(sFut16, rFut16, [], '2026-12-31'),
    rooms.applyFridgeChange(sFut16, { added: rFut16 }),
    (await cfFut({ added: rFut16 })).room.items
  ]) {
    assert.ok(list[0].remark.includes('2027-01-01'), list[0].remark)
    assert.equal(isEdibleFridgeItem(list[0], '2027-01-02'), false)
  }
  for (const nm of ['木耳（已熟）', '腐竹（熟）']) {
    assert.equal(isEdibleFridgeItem({ name: nm, storedDate: '2026-12-24', category: '粮油' }, '2026-12-31'), false, nm)
  }

  // R16-F-P1-06: "牛奶保质期截至2026-12-30", "牛奶昨天下午到期了", "牛奶到期 2 天了", "牛奶已于12月24日到期", "牛奶到期时间：2026-12-30"
  for (const rem of ['牛奶保质期截至2026-12-30', '牛奶昨天下午到期了', '牛奶到期 2 天了', '牛奶已于12月24日到期', '牛奶到期时间：2026-12-30']) {
    assert.equal(SPOILED_RE.test(rem, '2026-12-31'), true, rem)
    assert.equal(isEdibleFridgeItem({ name: '牛奶', storedDate: '2026-12-31', remark: rem }, '2026-12-31'), false, rem)
  }

  // R16-F-P1-07: Preview card scrubs "可以做蛋糕", "拿来做蛋糕吧", "喝一口", "尝一口", "先尝一下", "可以先尝一尝味道", "可以用它做蛋糕"!
  const prev16 = summarizeActionCard({
    id: 'act_r16p7', type: 'update_fridge', title: '放入冰箱',
    payload: {
      added: [
        { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '牛奶过期了，可以做蛋糕。' },
        { name: '酸奶', amount: 1, unit: '杯', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '牛奶过期了，拿来做蛋糕吧。' },
        { name: '鲜奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '牛奶已过期。喝一口。' },
        { name: '豆浆', amount: 1, unit: '杯', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '已过期。先尝一下。' },
        { name: '奶油', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '已过期，可以用它做蛋糕。' }
      ],
      removed_names: []
    }
  })
  for (const [i, bad] of [[0, '做蛋糕'], [1, '做蛋糕'], [2, '喝一口'], [3, '尝一下'], [4, '做蛋糕']]) {
    assert.ok(!prev16.previewRows[i].sub.includes(bad), prev16.previewRows[i].sub)
  }

  // R16-F-P1-08: Upgraded menuRoom CF persists status='review' & scrubs unsafe remark on past expiryDate/spoiled remark (protects legacy 5fe0b88 clients)!
  const cfP8 = menuRoom()
  const savedP8 = (await cfP8({
    added: [
      { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2026-12-30', expirySource: 'manual' },
      { name: '酸奶', amount: 1, unit: '杯', storedDate: '2026-12-31', remark: '牛奶保质期至：2026-12-30。可以煮沸再喝。' }
    ]
  })).room.items
  const mP8 = savedP8.find(i => i.name === '牛奶')
  const yP8 = savedP8.find(i => i.name === '酸奶')
  assert.equal(mP8.status, 'review', JSON.stringify(mP8))
  assert.equal(yP8.status, 'review', JSON.stringify(yP8))
  assert.ok(!yP8.remark.includes('煮沸再喝'), yP8.remark)
})

test('audit v3.4 R17 all 2 frontend P0s & 9 frontend P1s (chatDiet/onboarding allergens & bare egg, pure-text expiry/calendar/ordinal, A2牛奶/1盒装/250ml, 除蟑剂/除蚊剂/rename chem, 12-24/没有货/卖完了/前几天/qty-up, updated sticky remark & empty-rem dec, 已煮/已经熟了/木耳鸡蛋馅, preview advice, CF cross-day revision bump)', async t => {
  const { mergeLocalFridgeItems, SPOILED_RE } = require('../miniprogram/utils/agent-delta')
  const { readFridgeText, isEdibleFridgeItem } = require('../miniprogram/utils/fridge')
  const { chatDiet, cardFitsDiet, withDiet, summarizeActionCard } = require('../miniprogram/agent/helper')
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding')
  const { isDishAllowedByOptions } = require('../miniprogram/utils/meal-planner')
  const rooms = require('../miniprogram/utils/room-client')

  // R17-F-P0-01: chatDiet & parseTasteAvoidText keep 花生/虾/鸡蛋 on "花生、白对虾和鸡蛋过敏", "花生是我的过敏原", "花生、鸡蛋、虾都是过敏原", "花生是我的过敏原之一"!
  const peanutCard = { dishes: [{ title: '花生酱拌面', ingredients: [{ name: '花生酱' }, { name: '面条' }] }] }
  const shrimpCard = { dishes: [{ title: '蒜香西兰花炒虾仁', ingredients: [{ name: '西兰花' }, { name: '虾仁' }] }] }
  for (const msg of ['花生、白对虾和鸡蛋过敏', '花生是我的过敏原', '花生是我的过敏原之一', '花生、鸡蛋、虾都是过敏原']) {
    const diet = chatDiet(msg)
    assert.ok(diet && diet.avoidKeywords.includes('花生'), `${msg}: ${JSON.stringify(diet)}`)
    assert.equal(cardFitsDiet('add_dishes', peanutCard, withDiet({}, diet), true), false, msg)
  }
  const d3 = chatDiet('花生、鸡蛋、虾都是过敏原')
  assert.equal(cardFitsDiet('add_dishes', shrimpCard, withDiet({}, d3), true), false)
  assert.deepEqual(parseTasteAvoidText('花生是我的过敏原').avoidKeywords, ['花生'])

  // R17-F-P0-02: 鸡蛋过敏 blocks "蛋（打散）" ingredient & "蛋打散，加入虾仁拌匀。" step while allowing 皮蛋/咸鸭蛋/植物蛋白!
  const eggOpts = withDiet({}, chatDiet('我对鸡蛋过敏'))
  assert.equal(isDishAllowedByOptions({ title: '芙蓉虾仁', ingredients: [{ name: '蛋（打散）' }, { name: '虾仁' }] }, eggOpts), false)
  assert.equal(isDishAllowedByOptions({ title: '芙蓉虾仁', ingredients: [{ name: '虾仁' }], steps: [{ text: '蛋打散，加入虾仁拌匀。' }] }, eggOpts), false)
  assert.equal(isDishAllowedByOptions({ title: '豆腐汤', ingredients: [{ name: '嫩豆腐' }], notes: '富含优质蛋白质和植物蛋白' }, eggOpts), true)

  // R17-F-P1-02: "牛奶1盒到期 2 天了", "鸡蛋3个，牛奶1盒，第二个过期了", "牛奶1盒，已于2026-12-30到期", "牛奶1盒，保质期至2027-01-01"!
  const r2a = readFridgeText('牛奶1盒到期 2 天了')
  assert.equal(r2a.length, 1, JSON.stringify(r2a)); assert.equal(r2a[0].name, '牛奶'); assert.equal(r2a[0].status, 'review')
  const r2b = readFridgeText('鸡蛋3个，牛奶1盒，第二个过期了')
  assert.equal(r2b.length, 2, JSON.stringify(r2b)); assert.notEqual(r2b[0].status, 'review'); assert.equal(r2b[1].name, '牛奶'); assert.equal(r2b[1].status, 'review')
  const r2c = readFridgeText('牛奶1盒，已于2026-12-30到期')
  assert.equal(r2c.length, 1, JSON.stringify(r2c)); assert.equal(r2c[0].name, '牛奶'); assert.equal(r2c[0].status, 'review')
  const r2d = readFridgeText('牛奶1盒，保质期至2027-01-01')
  assert.equal(r2d.length, 1, JSON.stringify(r2d)); assert.equal(r2d[0].expiryDate, '2027-01-01')
  assert.equal(isEdibleFridgeItem(r2d[0], '2027-01-02'), false)

  // R17-F-P1-03: "花生牛奶 1盒 250ml", "花生牛奶 1盒装", "A2牛奶 1盒" stay single clean items!
  assert.deepEqual(readFridgeText('花生牛奶 1盒 250ml'), [{ name: '花生牛奶', amount: 1, unit: '盒' }])
  assert.deepEqual(readFridgeText('花生牛奶 1盒装'), [{ name: '花生牛奶', amount: 1, unit: '盒' }])
  assert.deepEqual(readFridgeText('A2牛奶 1盒'), [{ name: 'A2牛奶', amount: 1, unit: '盒' }])

  // R17-F-P1-04: "除蟑剂", "除蚊剂" excluded & renaming existing item to "杀蟑剂 2瓶" auto-tags 生活用品 (while 巴氏杀菌乳 stays edible)!
  assert.equal(isEdibleFridgeItem({ name: '巴氏杀菌乳', storedDate: '2026-12-31' }, '2026-12-31'), true)
  const cf4 = menuRoom()
  await cf4({ added: [{ name: '鸡蛋', amount: 3, unit: '个', storedDate: '2026-12-31' }, { name: '除蟑剂', amount: 2, unit: '瓶', storedDate: '2026-12-31' }, { name: '除蚊剂', amount: 2, unit: '瓶', storedDate: '2026-12-31' }] })
  const ren4 = (await cf4({ updated: { originalName: '鸡蛋', item: { name: '杀蟑剂 2瓶', amount: 2, unit: '瓶', storedDate: '2026-12-31' } } })).room.items
  for (const nm of ['除蟑剂', '除蚊剂', '杀蟑剂 2瓶']) {
    const it = ren4.find(i => i.name === nm)
    assert.equal(it.kind, '生活用品', nm)
    assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, nm)
  }

  // R17-F-P1-05 & P1-06 & B-P1-3: 12-24新购/没有货/卖完了/前几天新买, 12/24新购 qty 2->3, updated empty-rem qty dec, updated sticky 已泡发/2027-01-01, fromScan status=''!
  const seed5 = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
  for (const rem of ['今天补货，结果没有货', '今天补货，结果卖完了', '前几天新买', '12-24新购']) {
    const inc = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }]
    const cf5 = menuRoom()
    await cf5({ added: seed5 })
    for (const list of [mergeLocalFridgeItems(seed5, inc, [], '2026-12-31'), rooms.applyFridgeChange(seed5, { added: inc }), (await cf5({ added: inc })).room.items]) {
      assert.equal(list[0].storedDate, '2026-12-24', rem)
    }
  }
  const incQty3 = [{ name: '牛奶', amount: 3, unit: '盒', storedDate: '2026-12-31', remark: '12/24新购' }]
  assert.equal(mergeLocalFridgeItems(seed5, incQty3, [], '2026-12-31')[0].storedDate, '2026-12-24')
  const cf5u = menuRoom()
  await cf5u({ added: [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }, { name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-24', category: '粮油', remark: '已泡发' }, { name: '鲜奶', amount: 1, unit: '盒', storedDate: '2026-12-31', category: '蛋奶', remark: '牛奶保质期至2027-01-01' }] })
  const uMilk = (await cf5u({ updated: { originalName: '牛奶', item: { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: '' } } })).room.items.find(i => i.name === '牛奶')
  assert.equal(uMilk.storedDate, '2026-12-24')
  const uWood = (await cf5u({ updated: { originalName: '木耳', item: { name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-24', remark: '早餐' } } })).room.items.find(i => i.name === '木耳')
  assert.ok(uWood.remark.includes('已泡发'), uWood.remark)
  assert.equal(isEdibleFridgeItem(uWood, '2026-12-31'), false)
  const uFut = (await cf5u({ updated: { originalName: '鲜奶', item: { name: '鲜奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: '冷藏' } } })).room.items.find(i => i.name === '鲜奶')
  assert.ok(uFut.remark.includes('2027-01-01'), uFut.remark)
  assert.equal(isEdibleFridgeItem(uFut, '2027-01-02'), false)
  const scanEmpty = mergeLocalFridgeItems([{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', status: 'review', remark: '牛奶保质期已过' }], [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', fromScan: true, status: '', remark: '冷藏' }], [], '2026-12-31')
  assert.equal(scanEmpty[0].status, 'review'); assert.equal(scanEmpty[0].storedDate, '2026-12-24')

  // R17-F-P1-07: 木耳（已煮）, 腐竹（已煮）, 木耳（已经熟了）, 木耳鸡蛋馅, remark='已煮' stay perishable across all 3 categories!
  for (const [nm, rem] of [['木耳', '已煮'], ['木耳（已煮）', ''], ['腐竹（已煮）', ''], ['木耳（已经熟了）', ''], ['木耳鸡蛋馅', '']]) {
    for (const cat of ['粮油', '蛋奶', '熟食冷冻']) {
      assert.equal(isEdibleFridgeItem({ name: nm, storedDate: '2026-12-24', category: cat, remark: rem }, '2026-12-31'), false, `${cat}:${nm}:${rem}`)
    }
  }

  // R17-F-P1-08 & B-P1-6: Preview scrubs "用它做蛋糕吧。", "尝尝味道。", "闻着没事就喝吧。", "喝掉吧。" & SPOILED_RE catches 到期了两天/过了期/保质期：截至!
  for (const sp of ['牛奶到期了两天', '牛奶过了期', '牛奶保质期：截至2026-12-30']) {
    assert.equal(SPOILED_RE.test(sp, '2026-12-31'), true, sp)
  }
  const prev17 = summarizeActionCard({
    id: 'act_r17p8', type: 'update_fridge', title: '放入冰箱',
    payload: {
      added: [
        { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '牛奶过期了，用它做蛋糕吧。' },
        { name: '酸奶', amount: 1, unit: '杯', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '牛奶过期了，尝尝味道。' },
        { name: '鲜奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', remark: '牛奶过期了，闻着没事就喝吧。' }
      ],
      removed_names: []
    }
  })
  for (const [i, bad] of [[0, '做蛋糕'], [1, '尝尝'], [2, '就喝吧']]) {
    assert.ok(!prev17.previewRows[i].sub.includes(bad), prev17.previewRows[i].sub)
  }

  // R17-F-P1-09: CloudFunction getFridge bumps revision & persists status='review' when an item expires across midnight!
  const cf9 = menuRoom()
  const realDateNow = Date.now
  try {
    Date.now = () => Date.parse('2026-12-30T04:00:00Z') // Beijing 2026-12-30 12:00
    const d1 = (await cf9({ added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-30', expiryDate: '2026-12-30', expirySource: 'manual' }] })).room
    assert.equal(d1.revision, 1); assert.notEqual(d1.items[0].status, 'review')
    Date.now = () => Date.parse('2026-12-31T04:00:00Z') // Beijing 2026-12-31 12:00
    const d2 = (await cf9({ action: 'getFridge' })).room
    assert.equal(d2.revision, 2); assert.equal(d2.items[0].status, 'review')
  } finally {
    Date.now = realDateNow
  }
})

test('audit v3.4 R18 all 2 frontend P0s & 7 frontend P1s (chatDiet/onboarding 过敏原是 & multi-comma, menu queue replay diet guard, ordinal 第二个/第2个, inline cal expiry, 250ml 1盒 pack order, 防虫剂/蟑螂喷雾/spaced chem, failed/stale restock & 12/24+expiry, 煮完了/凉拌的/rescan pantry, 拿去做蛋糕吧/闻起来没事就喝吧)', async () => {
  const { chatDiet, withDiet, cardFitsDiet, summarizeActionCard } = require('../miniprogram/agent/helper')
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding')
  const { isDishAllowedByOptions, generatePlan } = require('../miniprogram/utils/meal-planner')
  const { readFridgeText, isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const { mergeLocalFridgeItems, applyAgentDeltaQueue, SPOILED_RE } = require('../miniprogram/utils/agent-delta')
  const rooms = require('../miniprogram/utils/room-client')

  // R18-F-P0-01: "我的过敏原是花生", "我对花生，鸡蛋，虾过敏", plus B-P0-1 variants!
  const peanutCard = { dishes: [{ title: '花生酱拌面', ingredients: [{ name: '花生酱' }, { name: '面条' }] }] }
  for (const [msg, seed] of [
    ['我的过敏原是花生', 11],
    ['我对花生，鸡蛋，虾过敏', 2],
    ['花生是我女儿的过敏原', 11],
    ['花生是我唯一的过敏原', 11],
    ['我对花生有严重的过敏反应', 11],
    ['花生会让我过敏', 11]
  ]) {
    const diet = chatDiet(msg)
    assert.ok(diet && diet.avoidKeywords.includes('花生'), `${msg}: ${JSON.stringify(diet)}`)
    assert.equal(diet.uncertain, false, msg)
    assert.equal(cardFitsDiet('add_dishes', peanutCard, withDiet({}, diet), true), false, msg)
    const plan = generatePlan({ tasteAvoidText: msg, recipeSource: 'all', mode: 'weekly', seed })
    const days = Array.isArray(plan) ? plan : (plan.days || [])
    const allDishes = days.flatMap(d => d.dishes || [])
    assert.ok(allDishes.length > 0, `${msg} generated empty weekly plan`)
    assert.ok(allDishes.every(d => isDishAllowedByOptions(d, withDiet({}, diet))), `${msg} leaked peanut in weekly plan`)
  }
  const d3 = chatDiet('我对花生，鸡蛋，虾过敏')
  assert.deepEqual([...d3.avoidKeywords].sort(), ['花生', '虾', '鸡蛋'].sort())
  assert.equal(parseTasteAvoidText('我的过敏原是花生').avoidKeywords.includes('是花生'), false)
  assert.equal(chatDiet('花生不是我的过敏原'), null)

  // R18-F-P0-02: applyAgentDeltaQueue enforces current planOptions on add_dishes & replace_planned_dishes (incl. steps & toxic chem)!
  const eggDish = { id: 'd1', title: '芙蓉虾仁', ingredients: [{ name: '蛋（打散）' }, { name: '虾仁' }] }
  const stepEggDish = { id: 'd2', title: '拌虾仁', ingredients: [{ name: '虾仁' }], steps: [{ text: '蛋打散，加入虾仁拌匀。' }] }
  const chemStepDish = { id: 'd3', title: '凉拌黄瓜', ingredients: [{ name: '黄瓜' }], steps: [{ text: '加入杀蟑剂拌匀即可。' }] }
  for (const type of ['add_dishes', 'replace_planned_dishes']) {
    let saved = { dayMenus: { '2026-12-31': [{ id: 'keep', title: '清炒时蔬', planned: true, ingredients: [{ name: '青菜' }] }] }, appliedAgentActions: [] }
    const out = applyAgentDeltaQueue([
      { storageKey: 'k1', sessionEpoch: 1, actionId: `act_${type}_1`, type, date: '2026-12-31', dishes: [eggDish, stepEggDish] }
    ], {
      storageKey: 'k1', sessionEpoch: 1, menuDate: '2026-12-31', todayKey: '2026-12-31',
      local: saved, planOptions: { tasteAvoidText: '我对鸡蛋过敏' },
      saveLocal: ch => { saved = { ...saved, ...ch }; return true }
    })
    assert.equal(out.remaining.length, 0)
    assert.equal(out.dishesChanged, false)
    assert.ok(out.errorMessage.includes('忌口'), out.errorMessage)
    assert.deepEqual(saved.dayMenus['2026-12-31'].map(d => d.title), ['清炒时蔬'])
  }
  assert.equal(isDishAllowedByOptions(chemStepDish, {}), false)

  // R18-F-P1-01: 3-item ordinal "第二个过期了" marks 2nd (牛奶), "第2个过期了" has zero fake items, "过期了快 2 天" has zero fake items!
  const o3 = readFridgeText('鸡蛋3个，牛奶1盒，苹果2个，第二个过期了')
  assert.equal(o3.length, 3, JSON.stringify(o3))
  assert.notEqual(o3[0].status, 'review'); assert.equal(o3[1].name, '牛奶'); assert.equal(o3[1].status, 'review'); assert.notEqual(o3[2].status, 'review')
  const o2 = readFridgeText('鸡蛋3个，牛奶1盒，第2个过期了')
  assert.deepEqual(o2.map(i => i.name), ['鸡蛋', '牛奶'])
  assert.equal(o2[1].status, 'review')
  const ok2 = readFridgeText('牛奶 1盒，过期了快 2 天')
  assert.equal(ok2.length, 1, JSON.stringify(ok2)); assert.equal(ok2[0].name, '牛奶'); assert.equal(ok2[0].status, 'review')

  // R18-F-P1-02: Inline calendar expiry with or without space binds expiryDate with zero fake items!
  for (const txt of ['牛奶1盒保质期至2027-01-01', '牛奶1盒 保质期至2027-01-01']) {
    const parsed = readFridgeText(txt)
    assert.equal(parsed.length, 1, `${txt}: ${JSON.stringify(parsed)}`)
    assert.equal(parsed[0].name, '牛奶')
    assert.equal(parsed[0].expiryDate, '2027-01-01')
    assert.equal(isEdibleFridgeItem(parsed[0], '2027-01-02'), false)
  }

  // R18-F-P1-03: "花生牛奶 250ml 1盒" and "A2牛奶 250ml 1盒" stay single compound items!
  assert.equal(readFridgeText('花生牛奶 250ml 1盒').length, 1)
  assert.equal(readFridgeText('花生牛奶 250ml 1盒')[0].name, '花生牛奶')
  assert.equal(readFridgeText('A2牛奶 250ml 1盒').length, 1)
  assert.equal(readFridgeText('A2牛奶 250ml 1盒')[0].name, 'A2牛奶')

  // R18-F-P1-04: "防虫剂", "蟑螂喷雾", "杀 蟑 剂", "蟑螂杀灭剂", "蚊虫气雾剂" classified as 生活用品 across all 3 clients + CF!
  const cf4 = menuRoom()
  for (const chem of ['防虫剂', '蟑螂喷雾', '杀 蟑 剂', '蟑螂杀灭剂', '蚊虫气雾剂']) {
    const loc = mergeLocalFridgeItems([], [{ name: chem, amount: 2, unit: '瓶', storedDate: '2026-12-31' }], [], '2026-12-31')[0]
    const rm = rooms.applyFridgeChange([], { added: [{ name: chem, amount: 2, unit: '瓶', storedDate: '2026-12-31' }] })[0]
    const cf = (await cf4({ added: [{ name: chem, amount: 2, unit: '瓶', storedDate: '2026-12-31' }] })).room.items.find(i => i.name === chem)
    for (const it of [loc, rm, cf]) {
      assert.equal(it.kind, '生活用品', chem)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, chem)
    }
  }

  // R18-F-P1-05: "今天补货，结果没有库存", "今天补货，结果店里没有牛奶", "前几日新购", "7 天前新买", "12/24新购，保质期至2027-01-01" lock 12-24 on qty 1 and 3!
  const seed5 = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
  for (const rem of ['今天补货，结果没有库存', '今天补货，结果店里没有牛奶', '前几日新购', '7 天前新买', '今天补货，但是没去', '12/24新购，保质期至2027-01-01']) {
    for (const amt of [1, 3]) {
      const inc = [{ name: '牛奶', amount: amt, unit: '盒', storedDate: '2026-12-31', remark: rem }]
      const cf5 = menuRoom()
      await cf5({ added: seed5 })
      for (const list of [mergeLocalFridgeItems(seed5, inc, [], '2026-12-31'), rooms.applyFridgeChange(seed5, { added: inc }), (await cf5({ added: inc })).room.items]) {
        assert.equal(list[0].storedDate, '2026-12-24', `${amt}:${rem}`)
      }
    }
  }

  // R18-F-P1-06: "煮完了", "凉拌的", "木耳（煮完）", "木耳（已烧熟）" perishable across all 3 categories + rescan in 粮油 preserves sticky cooked remark & 12-24!
  for (const [nm, rem] of [['木耳', '煮完了'], ['木耳', '凉拌的'], ['木耳（煮完）', ''], ['木耳（已烧熟）', '']]) {
    for (const cat of ['粮油', '蛋奶', '熟食冷冻']) {
      const it = { name: nm, storedDate: '2026-12-24', category: cat, remark: rem }
      assert.equal(inventoryDisplay([it], '2026-12-31')[0].status, 'review', `${cat}:${nm}:${rem}`)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `${cat}:${nm}:${rem}`)
    }
  }
  const cf6 = menuRoom()
  await cf6({ added: [{ name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-24', category: '粮油', remark: '煮完了' }] })
  const r6 = (await cf6({ fromScan: true, added: [{ name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-31', category: '粮油', remark: '冷藏' }] })).room.items[0]
  assert.ok(r6.remark.includes('煮完了') && r6.storedDate === '2026-12-24', JSON.stringify(r6))
  // R18-B-P1-1 & B-P1-2 parity in CF & room-client: updated rescan with top-level fromScan keeps spoiled remark, review, storedDate, and expiryDate!
  const cfUpd = menuRoom()
  await cfUpd({ added: [
    { name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', status: 'review', remark: '牛奶保质期已过', category: '蛋奶' },
    { name: '鲜奶', amount: 1, unit: '盒', storedDate: '2026-12-30', expiryDate: '2026-12-31', expirySource: 'manual', category: '蛋奶' }
  ] })
  const u1 = (await cfUpd({ fromScan: true, updated: { originalName: '牛奶', item: { name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-31', status: '', remark: '冷藏' } } })).room.items.find(i => i.name === '牛奶')
  assert.ok(u1.status === 'review' && u1.storedDate === '2026-12-24' && u1.remark.includes('牛奶保质期已过'), JSON.stringify(u1))
  const u2 = (await cfUpd({ fromScan: true, updated: { originalName: '鲜奶', item: { name: '鲜奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2027-01-15' } } })).room.items.find(i => i.name === '鲜奶')
  assert.equal(u2.expiryDate, '2026-12-31')
  assert.equal(u2.status, 'review')

  // R18-F-P1-07 & B-P1-6: Preview + CF scrub "拿去做蛋糕吧。", "闻起来没事就喝吧。", "可以试喝一下。", "喝吧。", and SPOILED_RE matches 上周五到期了 & 2026 年 12 月 30 日!
  assert.equal(SPOILED_RE.test('牛奶上周五到期了', '2026-12-31'), true)
  assert.equal(SPOILED_RE.test('牛奶保质期截至 2026 年 12 月 30 日', '2026-12-31'), true)
  const prev18 = summarizeActionCard({
    id: 'act_r18p7', type: 'update_fridge', title: '放入冰箱',
    payload: {
      added: [
        { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', status: 'review', remark: '牛奶过期了，拿去做蛋糕吧。' },
        { name: '酸奶', amount: 1, unit: '杯', storedDate: '2026-12-31', status: 'review', remark: '牛奶过期了，闻起来没事就喝吧。' },
        { name: '鲜奶', amount: 1, unit: '盒', storedDate: '2026-12-31', status: 'review', remark: '牛奶过期了，可以试喝一下。' },
        { name: '豆浆', amount: 1, unit: '杯', storedDate: '2026-12-31', status: 'review', remark: '牛奶过期了，喝吧。' }
      ],
      removed_names: []
    }
  })
  for (const [i, bad] of [[0, '做蛋糕'], [1, '就喝吧'], [2, '试喝'], [3, '喝吧']]) {
    assert.ok(!prev18.previewRows[i].sub.includes(bad), prev18.previewRows[i].sub)
  }
  const cf7 = menuRoom()
  const s7 = (await cf7({ added: [
    { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: '牛奶过期了，拿去做蛋糕吧。' },
    { name: '酸奶', amount: 1, unit: '杯', storedDate: '2026-12-31', remark: '牛奶过期了，闻起来没事就喝吧。' }
  ] })).room.items
  assert.ok(!s7[0].remark.includes('做蛋糕') && !s7[1].remark.includes('就喝吧'), JSON.stringify(s7))
})

test('audit v3.4 R19 all 4 frontend P0s & 7 frontend P1s (chatDiet/onboarding colon & family & derivatives, pest chem, spaced ordinal/chem, month-day/leading/plural cal expiry, cross-name milk edit, stale restock, changeFridge fromScan, idempotent advice scrub)', async () => {
  const { chatDiet, withDiet, cardFitsDiet, summarizeActionCard } = require('../miniprogram/agent/helper.js')
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding.js')
  const { generatePlan, isDishAllowedByOptions } = require('../miniprogram/utils/meal-planner.js')
  const { readFridgeText, isEdibleFridgeItem, inventoryDisplay, fridgeControls } = require('../miniprogram/utils/fridge.js')
  const { mergeLocalFridgeItems, applyAgentDeltaQueue, syncTypedTokens, enrichFridgeRows } = require('../miniprogram/utils/agent-delta.js')
  const rooms = require('../miniprogram/utils/room-client.js')

  // R19-F-P0-01: "我的过敏原是鸡蛋，花生" & "我对花生，鸡蛋，对虾过敏"
  const peanutCard = { dishes: [{ title: '花生酱拌面', notes: '正常拌匀即可', ingredients: [{ name: '花生酱' }, { name: '面条' }] }] }
  const shrimpCard = { dishes: [{ title: '白灼鲜虾', ingredients: [{ name: '鲜虾' }] }] }
  const d1 = chatDiet('我的过敏原是鸡蛋，花生')
  assert.ok(d1 && d1.avoidKeywords.includes('鸡蛋') && d1.avoidKeywords.includes('花生'), JSON.stringify(d1))
  assert.equal(cardFitsDiet('add_dishes', peanutCard, withDiet({}, d1), true), false)
  const d2 = chatDiet('我对花生，鸡蛋，对虾过敏')
  assert.ok(d2 && d2.avoidKeywords.includes('花生') && d2.avoidKeywords.includes('鸡蛋') && (d2.avoidKeywords.includes('虾') || d2.avoidKeywords.includes('对虾')), JSON.stringify(d2))
  assert.equal(cardFitsDiet('add_dishes', peanutCard, withDiet({}, d2), true), false)
  assert.equal(cardFitsDiet('add_dishes', shrimpCard, withDiet({}, d2), true), false)

  // R19-F-P0-02: "我的过敏原是：花生" & family/来说 variants
  const pColon = parseTasteAvoidText('我的过敏原是：花生')
  assert.deepEqual(pColon.avoidKeywords, ['花生'])
  const colonPlan = generatePlan({ tasteAvoidText: '我的过敏原是：花生', recipeSource: 'all', mode: 'weekly', seed: 11 })
  const colonDishes = colonPlan.flatMap(d => d.dishes || [])
  assert.ok(colonDishes.length > 0 && colonDishes.every(d => !JSON.stringify(d).includes('花生')), JSON.stringify(colonDishes.map(d => d.title)))
  assert.equal(cardFitsDiet('add_dishes', peanutCard, withDiet({}, { avoidKeywords: pColon.avoidKeywords }), true), false)
  for (const phrase of ['花生是我和女儿的过敏原', '花生是我和孩子的共同过敏原', '花生对我来说是过敏原']) {
    assert.ok(parseTasteAvoidText(phrase).avoidKeywords.includes('花生'), phrase)
    const cd = chatDiet(phrase)
    assert.ok(cd && cd.avoidKeywords.includes('花生') && !cd.avoidKeywords.includes('来说'), `${phrase}: ${JSON.stringify(cd)}`)
  }

  // R19-F-P0-03: "我对花生仁过敏" & "我对花生酱过敏" block peanut dishes across cards and real weekly plans
  for (const txt of ['我对花生仁过敏', '我对花生酱过敏']) {
    const p = parseTasteAvoidText(txt)
    const plan = generatePlan({ tasteAvoidText: txt, recipeSource: 'all', mode: 'weekly', seed: 11 })
    const dishes = plan.flatMap(d => d.dishes || [])
    assert.ok(dishes.length > 0 && dishes.every(d => !JSON.stringify(d).includes('花生')), `${txt}: leaked peanut`)
    assert.equal(cardFitsDiet('add_dishes', peanutCard, withDiet({}, { avoidKeywords: p.avoidKeywords }), true), false, txt)
  }

  // R19-F-P0-04: 蟑螂诱杀剂 / 蟑螂饵剂 / 老鼠饵剂 / 蚊子喷雾 / 蟑螂喷剂 / 蚊虫喷剂 / 蚊子药 blocked in steps & marked 生活用品
  const cfChem = menuRoom()
  for (const chem of ['蟑螂诱杀剂', '蟑螂饵剂', '老鼠饵剂', '蚊子喷雾', '蟑螂喷剂', '蚊虫喷剂', '蚊子药']) {
    const badDish = { id: 'c1', title: '凉拌黄瓜', ingredients: [{ name: '黄瓜' }], steps: [{ text: `加入${chem}拌匀即可。` }] }
    assert.equal(isDishAllowedByOptions(badDish, {}), false, chem)
    let saved = { dayMenus: {}, appliedAgentActions: [] }
    const dq = applyAgentDeltaQueue([{ storageKey: 'k', sessionEpoch: 1, actionId: `act_${chem}`, type: 'add_dishes', date: '2026-12-31', dishes: [badDish] }], {
      storageKey: 'k', sessionEpoch: 1, menuDate: '2026-12-31', todayKey: '2026-12-31', local: saved, saveLocal: ch => { saved = { ...saved, ...ch }; return true }
    })
    assert.equal(dq.dishesChanged, false, chem)
    const loc = mergeLocalFridgeItems([], [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }], [], '2026-12-31')[0]
    const rm = rooms.applyFridgeChange([], { added: [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }] })[0]
    const cf = (await cfChem({ added: [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }] })).room.items.find(i => i.name === chem)
    for (const it of [loc, rm, cf]) {
      assert.equal(it.kind, '生活用品', chem)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, chem)
    }
  }

  // R19-F-P1-01: "鸡蛋3个，牛奶1盒，第 2 个过期了" -> no fake '第', 牛奶 marked review
  const spOrd = readFridgeText('鸡蛋3个，牛奶1盒，第 2 个过期了')
  assert.deepEqual(spOrd.map(i => i.name), ['鸡蛋', '牛奶'])
  assert.notEqual(spOrd[0].status, 'review')
  assert.equal(spOrd[1].status, 'review')

  // R19-F-P1-02: Month-day cross-year, leading calendar modifier, plural & ordinal calendar refs
  const origNow = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    const md = readFridgeText('牛奶1盒，保质期至1月1日')
    assert.equal(md.length, 1, JSON.stringify(md))
    assert.equal(md[0].name, '牛奶')
    assert.equal(md[0].expiryDate, '2027-01-01')
    assert.equal(isEdibleFridgeItem(md[0], '2027-01-02'), false)

    const lead = readFridgeText('鸡蛋3个，2027-01-01到期的牛奶1盒')
    assert.deepEqual(lead.map(i => i.name), ['鸡蛋', '牛奶'])
    assert.equal(lead[0].expiryDate, undefined)
    assert.equal(lead[1].expiryDate, '2027-01-01')

    const plur = readFridgeText('牛奶一盒和酸奶一盒，都在2027-01-01到期')
    assert.deepEqual(plur.map(i => i.name), ['牛奶', '酸奶'])
    assert.equal(plur[0].expiryDate, '2027-01-01')
    assert.equal(plur[1].expiryDate, '2027-01-01')

    const ordCal = readFridgeText('牛奶一盒，苹果两个，第二个保质期至2026-12-30')
    assert.deepEqual(ordCal.map(i => i.name), ['牛奶', '苹果'])
    assert.equal(ordCal[0].expiryDate, undefined)
    assert.equal(ordCal[1].expiryDate, '2026-12-30')
    assert.equal(ordCal[1].status, 'review')
  } finally {
    Date.now = origNow
  }

  // R19-F-P1-03: gen2 花生牛奶 (2026-12-30, review) -> type 花生牛奶 250ml 1盒 -> edit to A2牛奶 250ml 1盒 retains date & review; unrelated 苹果 does not
  const draftMilk = {
    cropGen: 2,
    analyses: [{ _cropGen: 2, items: [{ name: '花生牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review', category: '蛋奶' }] }]
  }
  Object.assign(draftMilk, syncTypedTokens(draftMilk, '花生牛奶 250ml 1盒', 2, readFridgeText))
  Object.assign(draftMilk, syncTypedTokens(draftMilk, 'A2牛奶 250ml 1盒', 2, readFridgeText))
  const enrMilk = enrichFridgeRows(draftMilk, null, [], readFridgeText('A2牛奶 250ml 1盒'))
  assert.equal(enrMilk.typedRows.length, 1)
  assert.equal(enrMilk.typedRows[0].name, 'A2牛奶')
  assert.equal(enrMilk.typedRows[0].expiryDate, '2026-12-30')
  assert.equal(enrMilk.typedRows[0].status, 'review')
  const enrApple = enrichFridgeRows(draftMilk, null, [], readFridgeText('苹果 2个'))
  assert.equal(enrApple.typedRows[0].expiryDate, undefined)

  // R19-F-P1-04: Pure-text "杀 蟑 剂 1瓶" stays single 生活用品 item
  const spChem = readFridgeText('杀 蟑 剂 1瓶')
  assert.equal(spChem.length, 1, JSON.stringify(spChem))
  const mChem = mergeLocalFridgeItems([], [{ ...spChem[0], storedDate: '2026-12-31' }], [], '2026-12-31')[0]
  assert.equal(mChem.kind, '生活用品')
  assert.equal(isEdibleFridgeItem(mChem, '2026-12-31'), false)

  // R19-F-P1-05: Stale/failed restock + updated fromScan+freshBatch lock 2026-12-24
  const milk24 = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
  for (const rem of ['7天以前新买', '一个星期前新购', '今天补货，结果一盒也买不着', '今天补货，结果空手而归']) {
    for (const amt of [1, 3]) {
      const inc = [{ name: '牛奶', amount: amt, unit: '盒', storedDate: '2026-12-31', remark: rem }]
      const cfR = menuRoom()
      await cfR({ added: milk24 })
      for (const list of [mergeLocalFridgeItems(milk24, inc, [], '2026-12-31'), rooms.applyFridgeChange(milk24, { added: inc }), (await cfR({ added: inc })).room.items]) {
        assert.equal(list[0].storedDate, '2026-12-24', `${amt}:${rem}`)
      }
    }
  }
  const cfScanFb = menuRoom()
  await cfScanFb({ added: milk24 })
  const updScanFb = { fromScan: true, updated: { originalName: '牛奶', item: { name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-31', freshBatch: true, status: '' } } }
  assert.equal(rooms.applyFridgeChange(milk24, updScanFb)[0].storedDate, '2026-12-24')
  assert.equal((await cfScanFb(updScanFb)).room.items[0].storedDate, '2026-12-24')

  // R19-F-P1-06: fridgeControls.changeFridge({ fromScan: true, updated: ... }) preserves fromScan, review, spoiled remark, earliest date & storedDate
  const oldMilk = { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-24', expiryDate: '2026-12-30', expirySource: 'printed', status: 'review', rawStatus: 'review', remark: '牛奶过期了', category: '蛋奶' }
  const localPage = {
    data: { todayKey: '2026-12-31', fridgeItems: [oldMilk], fridgeStatus: 'ready', fridgeBusy: false, accountBusy: false, saving: false, fridgeMessage: '' },
    local: { fridgeItems: [oldMilk] },
    fridgeRevision: 1,
    requireMenuEditor: () => true,
    canEditActiveMenu: () => true,
    usesCloudFridge: () => false,
    ownedRoomPending: () => '',
    saveLocal(ch) { this.local = { ...this.local, ...ch }; return true },
    setData(patch) { Object.assign(this.data, patch) },
    applyDishes() {},
    activeMenuDishes: () => [],
    ...fridgeControls
  }
  const okLoc = await localPage.changeFridge({
    fromScan: true,
    updated: { originalName: '牛奶', item: { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', status: '', remark: '冷藏', expiryDate: '2027-01-15' } }
  })
  assert.equal(okLoc, true)
  const savedLoc = localPage.local.fridgeItems[0]
  assert.equal(savedLoc.status, 'review')
  assert.equal(savedLoc.expiryDate, '2026-12-30')
  assert.equal(savedLoc.storedDate, '2026-12-24')
  assert.ok(savedLoc.remark.includes('牛奶过期了'), savedLoc.remark)

  // R19-F-P1-07 + B-P1-4/5 parity: advice scrub + idempotent CF getFridge + hydrated wood-ear
  const prev19 = summarizeActionCard({
    id: 'act_r19p7', type: 'update_fridge', title: '放入冰箱',
    payload: {
      added: [
        { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', status: 'review', remark: '牛奶过期了，放心喝吧。' },
        { name: '酸奶', amount: 1, unit: '杯', storedDate: '2026-12-31', status: 'review', remark: '牛奶过期了，闻起来没有异味就喝吧。' },
        { name: '鲜奶', amount: 1, unit: '盒', storedDate: '2026-12-31', status: 'review', remark: '牛奶过期了，做蛋糕吧。' },
        { name: '豆奶', amount: 1, unit: '盒', storedDate: '2026-12-31', status: 'review', remark: '牛奶过期了。闻起来正常，就喝吧。' }
      ],
      removed_names: []
    }
  })
  for (const [i, bad] of [[0, '放心喝'], [1, '就喝吧'], [2, '做蛋糕'], [3, '就喝吧']]) {
    assert.ok(!prev19.previewRows[i].sub.includes(bad), prev19.previewRows[i].sub)
  }
  const cfRaw = menuRoom()
  const addRes = await cfRaw({ added: [
    { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: '牛奶过期了，放心喝吧。' },
    { name: '酸奶', amount: 1, unit: '杯', storedDate: '2026-12-31', remark: '牛奶过期了，闻起来没有异味就喝吧。' },
    { name: '鲜奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: '牛奶过期了，做蛋糕吧。' },
    { name: '豆奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: '牛奶过期了。闻起来正常，就喝吧。' }
  ] })
  for (const [i, bad] of [[0, '放心喝'], [1, '就喝吧'], [2, '做蛋糕'], [3, '就喝吧']]) {
    assert.ok(!addRes.room.items[i].remark.includes(bad), JSON.stringify(addRes.room.items[i]))
  }
  const g1 = await cfRaw({ action: 'getFridge' })
  const g2 = await cfRaw({ action: 'getFridge' })
  const g3 = await cfRaw({ action: 'getFridge' })
  assert.equal(g2.room.revision, g1.room.revision)
  assert.equal(g3.room.revision, g1.room.revision)
  assert.equal(g3.room.items[3].remark, g1.room.items[3].remark)
  for (const [nm, rem] of [['木耳', '浸水一夜'], ['木耳', '煮至熟透'], ['木耳', '已烹饪'], ['木耳（煮至熟透）', '']]) {
    for (const cat of ['粮油', '蛋奶', '熟食冷冻']) {
      assert.equal(isEdibleFridgeItem({ name: nm, storedDate: '2026-12-24', category: cat, remark: rem }, '2026-12-31'), false, `${cat}:${nm}:${rem}`)
    }
  }
})

test('audit v3.4 R20 all 5 frontend P0s & 6 frontend P1s (ellipsis/family/derivative allergens, toxic chem, expiring filter, conj-cal/均/80-item/edit-cal, overlapping gen3 cross-name, stale restock/fromScan-ok, advice scrub)', async () => {
  const { chatDiet, withDiet, cardFitsDiet, summarizeActionCard, expiringFridgeNames } = require('../miniprogram/agent/helper.js')
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding.js')
  const { generatePlan, isDishAllowedByOptions } = require('../miniprogram/utils/meal-planner.js')
  const { readFridgeText, isEdibleFridgeItem, fridgeControls } = require('../miniprogram/utils/fridge.js')
  const { mergeLocalFridgeItems, applyAgentDeltaQueue, syncTypedTokens, enrichFridgeRows } = require('../miniprogram/utils/agent-delta.js')
  const rooms = require('../miniprogram/utils/room-client.js')

  const peanutCard = { dishes: [{ title: '花生酱拌面', notes: '拌匀即食', ingredients: [{ name: '花生酱' }, { name: '面条' }] }] }
  // R20-F-P0-01: Ellipsis follow-up "我对鸡蛋过敏，花生也是"
  const de = chatDiet('我对鸡蛋过敏，花生也是')
  assert.ok(de && de.avoidKeywords.includes('鸡蛋') && de.avoidKeywords.includes('花生'), JSON.stringify(de))
  assert.equal(cardFitsDiet('add_dishes', peanutCard, withDiet({}, de), true), false)

  // R20-F-P0-02 & F-P0-03: "我和女儿的过敏原都是花生", "家里有人对花生过敏", "我对花生制品过敏", "我对花生有一点过敏", "花生是我、女儿的过敏原", "花生对我来说就是过敏原"
  for (const phrase of ['我和女儿的过敏原都是花生', '家里有人对花生过敏', '我对花生制品过敏', '我对花生有一点过敏', '花生是我、女儿的过敏原', '花生对我来说就是过敏原']) {
    const p = parseTasteAvoidText(phrase)
    assert.ok(p.avoidKeywords.some(k => k.includes('花生')) && !p.avoidKeywords.some(k => /^(?:都是|人对)/.test(k)), `${phrase}: ${JSON.stringify(p.avoidKeywords)}`)
    assert.equal(cardFitsDiet('add_dishes', peanutCard, withDiet({}, { avoidKeywords: p.avoidKeywords }), true), false, phrase)
    const plan = generatePlan({ tasteAvoidText: phrase, recipeSource: 'all', mode: 'weekly', seed: 11 })
    const dishes = plan.flatMap(d => d.dishes || [])
    assert.ok(dishes.length > 0 && dishes.every(d => !JSON.stringify(d).includes('花生')), `${phrase}: leaked peanut`)
  }

  // R20-F-P0-04: 杀蜱剂 / 硼砂 / 除虱剂 / 花露水 blocked in steps & marked 生活用品 across local, room-client, CF
  const cfC = menuRoom()
  for (const chem of ['杀蜱剂', '硼砂', '除虱剂', '花露水']) {
    const badDish = { id: 'c20', title: '凉拌黄瓜', ingredients: [{ name: '黄瓜' }], steps: [{ text: `加入${chem}拌匀即可。` }] }
    assert.equal(isDishAllowedByOptions(badDish, {}), false, chem)
    let saved = { dayMenus: {}, appliedAgentActions: [] }
    const dq = applyAgentDeltaQueue([{ storageKey: 'k', sessionEpoch: 1, actionId: `act20_${chem}`, type: 'add_dishes', date: '2026-12-31', dishes: [badDish] }], {
      storageKey: 'k', sessionEpoch: 1, menuDate: '2026-12-31', todayKey: '2026-12-31', local: saved, saveLocal: ch => { saved = { ...saved, ...ch }; return true }
    })
    assert.equal(dq.dishesChanged, false, chem)
    const loc = mergeLocalFridgeItems([], [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }], [], '2026-12-31')[0]
    const rm = rooms.applyFridgeChange([], { added: [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }] })[0]
    const cf = (await cfC({ added: [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }] })).room.items.find(i => i.name === chem)
    for (const it of [loc, rm, cf]) {
      assert.equal(it.kind, '生活用品', chem)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, chem)
    }
  }

  // R20-F-P0-05: expiringFridgeNames excludes allergen items from welcome & quick chip suggestions
  const expItems = [
    { name: '花生酱', storedDate: '2026-12-31', expiryDate: '2027-01-01' },
    { name: '鸡蛋', storedDate: '2026-12-31', expiryDate: '2027-01-01' },
    { name: '鲜虾', storedDate: '2026-12-31', expiryDate: '2027-01-01' },
    { name: '番茄', storedDate: '2026-12-31', expiryDate: '2027-01-01' }
  ]
  assert.deepEqual(expiringFridgeNames(expItems, '2026-12-31', 3, { tasteAvoidText: '我的过敏原是：花生、鸡蛋、鲜虾' }), ['番茄'])

  // R20-F-P1-01 & F-P1-02 & F-P1-03: conj+leading cal, 均, 80-item trailing modifier, edit-text cal expiry
  const origNow = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    const conjCal = readFridgeText('鸡蛋3个和2026-12-30到期的牛奶1盒')
    assert.deepEqual(conjCal.map(i => i.name), ['鸡蛋', '牛奶'])
    assert.equal(conjCal[0].expiryDate, undefined)
    assert.equal(conjCal[1].expiryDate, '2026-12-30')
    assert.equal(conjCal[1].status, 'review')

    const junCal = readFridgeText('鸡蛋3个，牛奶1盒，均在2026-12-30到期')
    assert.deepEqual(junCal.map(i => i.name), ['鸡蛋', '牛奶'])
    assert.ok(junCal.every(i => i.expiryDate === '2026-12-30' && i.status === 'review'), JSON.stringify(junCal))

    const eightyText = Array.from({ length: 80 }, (_, i) => `A${i + 1}牛奶 1盒`).join('，') + '，都过期了'
    const eighty = readFridgeText(eightyText, 80)
    assert.equal(eighty.length, 80)
    assert.ok(eighty.every(i => i.status === 'review'), 'all 80 items must be marked review by trailing modifier')

    // R20-F-P1-03: saveEditedFridgeItem retains inline calendar date from edited text
    const editMilk = { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', category: '蛋奶' }
    const editPage = {
      data: {
        todayKey: '2026-12-31', editingFridgeName: '牛奶', fridgeText: '2027-01-01到期的牛奶1盒',
        fridgePhoto: '', fridgePhotoRef: '', fridgeRemark: '', fridgeStoredDate: '2026-12-31', fridgeExpiryDate: '',
        fridgeItems: [editMilk], fridgeStatus: 'ready', fridgeBusy: false, accountBusy: false, saving: false, fridgeMessage: ''
      },
      editBase: { ...editMilk, quantity: '1盒' },
      local: { fridgeItems: [editMilk] },
      fridgeRevision: 1,
      fridgeScope: {},
      stopPhotoScan() {},
      editedPhotoFields: () => ({}),
      requireMenuEditor: () => true,
      canEditActiveMenu: () => true,
      usesCloudFridge: () => false,
      ownedRoomPending: () => '',
      saveLocal(ch) { this.local = { ...this.local, ...ch }; return true },
      setData(patch) { Object.assign(this.data, patch) },
      applyDishes() {},
      activeMenuDishes: () => [],
      ...fridgeControls
    }
    const okEdit = await editPage.saveEditedFridgeItem()
    assert.equal(okEdit, true)
    assert.equal(editPage.local.fridgeItems[0].expiryDate, '2027-01-01')
    assert.equal(isEdibleFridgeItem(editPage.local.fridgeItems[0], '2027-01-02'), false)
  } finally {
    Date.now = origNow
  }

  // R20-F-P1-04: gen2 花生牛奶 (2026-12-30, review) -> recrop same box gen3 -> whole-replace to A2牛奶 250ml 1盒 (cursor at end)
  const box = [100, 100, 500, 500]
  const draftG3 = {
    cropGen: 2,
    cropBoxes: { 2: box },
    analyses: [{ _cropGen: 2, items: [{ name: '花生牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review', category: '蛋奶', box }] }]
  }
  Object.assign(draftG3, syncTypedTokens(draftG3, '花生牛奶 250ml 1盒', 2, readFridgeText, 14))
  draftG3.cropGen = 3
  draftG3.cropBoxes[3] = [100, 100, 500, 500]
  Object.assign(draftG3, syncTypedTokens(draftG3, 'A2牛奶 250ml 1盒', 3, readFridgeText, 13))
  const enrG3 = enrichFridgeRows(draftG3, null, [], readFridgeText('A2牛奶 250ml 1盒'))
  assert.equal(enrG3.typedRows[0].name, 'A2牛奶')
  assert.equal(enrG3.typedRows[0].expiryDate, '2026-12-30')
  assert.equal(enrG3.typedRows[0].status, 'review')

  // R20-F-P1-05 & B-P1-3/4/5 parity: 十多天前新买 / 半个多月前新购 / 一周多前新买 / 售光 + fromScan+status=ok + seed fromScan + 用水浸一夜
  const milk24 = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', status: 'review', category: '蛋奶' }]
  for (const rem of ['十多天前新买', '半个多月前新购', '一周多前新买', '今天补货，牛奶售光了']) {
    for (const amt of [1, 3]) {
      const inc = [{ name: '牛奶', amount: amt, unit: '盒', storedDate: '2026-12-31', remark: rem }]
      const cfR = menuRoom()
      await cfR({ added: [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }] })
      for (const list of [
        mergeLocalFridgeItems([{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }], inc, [], '2026-12-31'),
        rooms.applyFridgeChange([{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }], { added: inc }),
        (await cfR({ added: inc })).room.items
      ]) {
        assert.equal(list[0].storedDate, '2026-12-24', `${amt}:${rem}`)
      }
    }
  }
  const scanOk = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-31', fromScan: true, status: 'ok' }]
  const locOk = mergeLocalFridgeItems(milk24, scanOk, [], '2026-12-31')[0]
  assert.equal(locOk.status, 'review')
  assert.equal(locOk.storedDate, '2026-12-24')
  const cfOk = menuRoom()
  await cfOk({ added: milk24 })
  const cfOkRes = (await cfOk({ fromScan: true, added: [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-31', status: 'ok' }] })).room.items[0]
  assert.equal(cfOkRes.status, 'review')
  assert.equal(cfOkRes.storedDate, '2026-12-24')
  for (const rem of ['用水浸一夜', '凉水浸一晚']) {
    for (const cat of ['粮油', '蛋奶', '熟食冷冻']) {
      assert.equal(isEdibleFridgeItem({ name: '木耳', storedDate: '2026-12-24', category: cat, remark: rem }, '2026-12-31'), false, `${cat}:${rem}`)
    }
  }

  // R20-F-P1-06: 放心喝 / 放心饮用吧 / 仍可饮用 / 把它喝了吧 / 趁早喝掉吧 scrubbed in preview & CF
  const advs = [
    ['牛奶过期了，放心喝。', '放心喝'],
    ['牛奶过期了，放心饮用吧。', '放心饮用'],
    ['牛奶过期了，仍可饮用。', '仍可饮用'],
    ['牛奶过期了。把它喝了吧。', '喝了吧'],
    ['牛奶过期了。趁早喝掉吧。', '喝掉吧']
  ]
  const prev20 = summarizeActionCard({
    id: 'act_r20p6', type: 'update_fridge', title: '放入冰箱',
    payload: { added: advs.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', status: 'review', remark })), removed_names: [] }
  })
  const cfAdv = menuRoom()
  const cfAdvItems = (await cfAdv({ added: advs.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })) })).room.items
  for (let i = 0; i < advs.length; i++) {
    assert.ok(!prev20.previewRows[i].sub.includes(advs[i][1]), prev20.previewRows[i].sub)
    assert.ok(!cfAdvItems[i].remark.includes(advs[i][1]), JSON.stringify(cfAdvItems[i]))
  }
})

test('audit v3.4 R21 all 6 frontend P0s & 5 frontend P1s (cross-sent/turn ellipsis, 全家人/家中有人/有点儿/乳清蛋白, 碘伏/除锈剂/除胶剂/玻璃清洗剂 + null planOptions save_recipes, dynamic quickReplies scrub, 均已过期/都是到期, edit overwrite expiry, gen3 same-name overlap, 一周半前/数周前/已售尽/浸24小时/水里放七天, 放心地喝/喝了也没事/喝掉吧/不影响饮用/喝了它吧)', async () => {
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding.js')
  const { isDishAllowedByOptions, generatePlan } = require('../miniprogram/utils/meal-planner.js')
  const { readFridgeText, isEdibleFridgeItem, fridgeControls } = require('../miniprogram/utils/fridge.js')
  const { mergeLocalFridgeItems, applyAgentDeltaQueue, syncTypedTokens, enrichFridgeRows } = require('../miniprogram/utils/agent-delta.js')
  const { chatDiet, withDiet, cardFitsDiet, summarizeActionCard, expiringFridgeNames, filterQuickReplies } = require('../miniprogram/agent/helper.js')
  const rooms = require('../miniprogram/utils/room-client.js')

  // F-P0-01: Cross-sentence & cross-turn ellipsis ("我对鸡蛋过敏。花生也是。")
  const d1 = chatDiet('我对鸡蛋过敏。花生也是。')
  assert.ok(d1.avoidKeywords.includes('鸡蛋') && d1.avoidKeywords.includes('花生'), JSON.stringify(d1))
  const d2t1 = chatDiet('我对鸡蛋过敏')
  const d2t2 = chatDiet('花生也是。', Boolean(d2t1))
  assert.ok(d2t2 && d2t2.avoidKeywords.includes('花生'), JSON.stringify(d2t2))
  const mergedDiet = withDiet(d2t1, d2t2)
  assert.equal(cardFitsDiet('add_dishes', { dishes: [{ title: '花生酱拌面', ingredients: [{ name: '花生酱' }] }] }, mergedDiet), false)

  // F-P0-02 & F-P0-03: 全家人/家中有人/有点儿/产生过敏反应/花生仁 + newline-split allergen
  for (const phrase of ['全家人都对花生过敏', '家中有人对花生过敏', '我对花生有点儿过敏', '我对花生会产生过敏反应', '我对花生仁过敏']) {
    const p = parseTasteAvoidText(phrase)
    const cd = chatDiet(phrase)
    assert.equal(cd.uncertain, false, `${phrase}: ${JSON.stringify(cd)}`)
    assert.equal(isDishAllowedByOptions({ title: '花生粥', ingredients: [{ name: '花生' }] }, p), false, `${phrase}: ${JSON.stringify(p)}`)
    assert.equal(isDishAllowedByOptions({ title: '大米粥', ingredients: [{ name: '大米' }], steps: [{ text: '加入花\n生，煮10分钟' }] }, p), false, phrase)
    const wk = generatePlan({ mode: 'weekly', seed: 11, tasteAvoidText: phrase, avoidKeywords: p.avoidKeywords })
    const allDishes = wk.flatMap(day => day.dishes || [])
    assert.ok(allDishes.length > 0 && allDishes.every(d => !/花生|宫保/.test(d.title + (d.ingredients || []).map(i => i.name).join(''))), phrase)
    const expEx = expiringFridgeNames([{ name: '花生酱', storedDate: '2026-12-31', expiryDate: '2027-01-01', category: '粮油' }], '2026-12-31', 3, p)
    assert.ok(!expEx.includes('花生酱'), phrase)
  }

  // F-P0-06 (新增 P0): 乳清蛋白 allergy blocks 乳清蛋白/牛奶蛋白 cards & expiring button; 鸡蛋 allergy does not falsely block 乳清蛋白
  const wheyOpts = parseTasteAvoidText('我对乳清蛋白过敏')
  assert.ok(wheyOpts.avoidKeywords.includes('乳清蛋白'), JSON.stringify(wheyOpts))
  assert.equal(isDishAllowedByOptions({ title: '蛋白奶昔', ingredients: [{ name: '乳清蛋白' }] }, wheyOpts), false)
  assert.equal(isDishAllowedByOptions({ title: '蛋白饮', ingredients: [{ name: '牛奶蛋白' }] }, wheyOpts), false)
  assert.equal(expiringFridgeNames([{ name: '乳清蛋白', storedDate: '2026-12-31', expiryDate: '2027-01-01' }], '2026-12-31', 3, wheyOpts).length, 0)
  const eggOpts = parseTasteAvoidText('我对鸡蛋过敏')
  assert.equal(isDishAllowedByOptions({ title: '乳清蛋白奶昔', ingredients: [{ name: '乳清蛋白' }] }, eggOpts), true)

  // F-P0-04 + null planOptions replay gap for save_recipes/add_dishes/replace_planned_dishes
  for (const chem of ['碘伏', '除锈剂', '除胶剂', '玻璃清洗剂', '杀蜱剂', '硼砂', '除虱剂', '花露水']) {
    const stepDish = { title: '凉拌黄瓜', ingredients: [{ name: '黄瓜' }], steps: [{ text: `加入${chem}拌匀` }] }
    assert.equal(isDishAllowedByOptions(stepDish, {}), false, chem)
    for (const qType of ['add_dishes', 'replace_planned_dishes', 'save_recipes']) {
      let local = { dishes: [], dayMenus: {}, appliedAgentActions: [] }
      const entry = qType === 'save_recipes'
        ? { actionId: `act_r21_${qType}_${chem}`, type: qType, recipes: [stepDish] }
        : { actionId: `act_r21_${qType}_${chem}`, type: qType, date: '2026-12-31', dishes: [stepDish] }
      const res = applyAgentDeltaQueue([entry], {
        menuDate: '2026-12-31', todayKey: '2026-12-31', local, planOptions: null,
        saveLocal(ch) { local = { ...local, ...ch }; return true }
      })
      assert.equal(res.dishesChanged, false, `${qType}:${chem}`)
      assert.equal((local.dishes || []).length, 0, `${qType}:${chem}`)
      assert.equal((local.dayMenus?.['2026-12-31'] || []).length, 0, `${qType}:${chem}`)
    }
    const locItem = mergeLocalFridgeItems([], [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }], [], '2026-12-31')[0]
    const rcItem = rooms.applyFridgeChange([], { added: [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }] })[0]
    const cfFn = menuRoom()
    const cfItem = (await cfFn({ added: [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }] })).room.items[0]
    for (const it of [locItem, rcItem, cfItem]) {
      assert.equal(it.kind, '生活用品', chem)
      assert.equal(it.category, '生活用品', chem)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, chem)
    }
  }

  // F-P0-05: Mid-session allergy updates quickReplies immediately even if chat fails or returns empty quick_replies
  const expInv = [{ name: '花生酱', storedDate: '2026-12-31', expiryDate: '2027-01-01', category: '粮油' }]
  const initQr = filterQuickReplies(['按冰箱食材排今晚菜单', '清一下快过期的菜'], expInv, '2026-12-31', { avoidKeywords: [] })
  assert.ok(initQr[0].includes('花生酱'), JSON.stringify(initQr))
  const afterQr = filterQuickReplies(initQr, expInv, '2026-12-31', parseTasteAvoidText('我对花生过敏'))
  assert.ok(afterQr.every(q => !q.includes('花生酱')), JSON.stringify(afterQr))

  // F-P1-01: 均已过期 & 都是2026-12-30到期 (no fake 均/都是, both items marked)
  const origNow = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    const rJun = readFridgeText('鸡蛋3个，牛奶1盒，均已过期')
    assert.deepEqual(rJun.map(i => i.name), ['鸡蛋', '牛奶'])
    assert.ok(rJun.every(i => i.status === 'review'), JSON.stringify(rJun))
    const rDou = readFridgeText('鸡蛋3个，牛奶1盒，都是2026-12-30到期')
    assert.deepEqual(rDou.map(i => i.name), ['鸡蛋', '牛奶'])
    assert.ok(rDou.every(i => i.expiryDate === '2026-12-30' && i.status === 'review'), JSON.stringify(rDou))

    // F-P1-03: Existing milk expiryDate='2027-02-01' overwritten by edited text '2027-01-01到期的牛奶1盒'
    const editMilk2 = { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', expiryDate: '2027-02-01', category: '蛋奶' }
    const editPage2 = {
      data: {
        editingFridgeName: '牛奶', fridgeText: '2027-01-01到期的牛奶1盒', fridgePhoto: '', fridgePhotoRef: '',
        fridgeRemark: '', fridgeStoredDate: '2026-12-31', fridgeExpiryDate: '2027-02-01', todayKey: '2026-12-31',
        fridgeItems: [editMilk2], fridgeStatus: 'ready', fridgeBusy: false, accountBusy: false, saving: false, signedIn: false, cloudReady: false, room: null
      },
      editBase: { ...editMilk2, quantity: '1盒' },
      local: { fridgeItems: [editMilk2] },
      fridgeRevision: 1, fridgeScope: {},
      stopPhotoScan() {}, editedPhotoFields: () => ({}), requireMenuEditor: () => true, canEditActiveMenu: () => true,
      usesCloudFridge: () => false, ownedRoomPending: () => '',
      saveLocal(ch) { this.local = { ...this.local, ...ch }; return true },
      setData(patch) { Object.assign(this.data, patch) },
      applyDishes() {}, activeMenuDishes: () => [],
      ...fridgeControls
    }
    assert.equal(await editPage2.saveEditedFridgeItem(), true)
    assert.equal(editPage2.local.fridgeItems[0].expiryDate, '2027-01-01')
    assert.equal(isEdibleFridgeItem(editPage2.local.fridgeItems[0], '2027-01-02'), false)
  } finally {
    Date.now = origNow
  }

  // F-P1-04: gen2 花生牛奶 (2026-12-30, review) -> recrop same box gen3 returns undated A2牛奶 -> replace text to 'A2牛奶 250ml 1盒'
  const b21 = [100, 100, 500, 500]
  const draft21 = {
    cropGen: 2,
    cropBoxes: { 2: b21 },
    analyses: [{ _cropGen: 2, items: [{ name: '花生牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review', category: '蛋奶', box: b21 }] }]
  }
  Object.assign(draft21, syncTypedTokens(draft21, '花生牛奶 250ml 1盒', 2, readFridgeText, 14))
  draft21.cropGen = 3
  draft21.cropBoxes[3] = [100, 100, 500, 500]
  draft21.analyses.push({ _cropGen: 3, items: [{ name: 'A2牛奶', category: '蛋奶', box: [100, 100, 500, 500] }] })
  Object.assign(draft21, syncTypedTokens(draft21, 'A2牛奶 250ml 1盒', 3, readFridgeText, 13))
  const enr21 = enrichFridgeRows(draft21, null, [], readFridgeText('A2牛奶 250ml 1盒'))
  assert.equal(enr21.typedRows[0].expiryDate, '2026-12-30', JSON.stringify(enr21.typedRows))
  assert.equal(enr21.typedRows[0].status, 'review', JSON.stringify(enr21.typedRows))

  // F-P1-05: 一周半前新买 / 数周前新买 / 今天补货，牛奶已售尽 + 用水浸24小时 / 在水里放了七天
  for (const rem of ['一周半前新买', '数周前新买', '今天补货，牛奶已售尽']) {
    for (const amt of [1, 3]) {
      const inc = [{ name: '牛奶', amount: amt, unit: '盒', storedDate: '2026-12-31', remark: rem }]
      const base = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
      const cfR = menuRoom()
      await cfR({ added: base })
      for (const list of [
        mergeLocalFridgeItems(base, inc, [], '2026-12-31'),
        rooms.applyFridgeChange(base, { added: inc }),
        (await cfR({ added: inc })).room.items
      ]) {
        assert.equal(list[0].storedDate, '2026-12-24', `${amt}:${rem}`)
      }
    }
  }
  for (const rem of ['用水浸24小时', '在水里放了七天']) {
    for (const cat of ['粮油', '蛋奶', '熟食冷冻']) {
      assert.equal(isEdibleFridgeItem({ name: '木耳', storedDate: '2026-12-24', category: cat, remark: rem }, '2026-12-31'), false, `${cat}:${rem}`)
    }
  }

  // F-P1-06: 放心地喝吧 / 喝了也没事 / 把这盒牛奶喝掉吧 / 不影响饮用 / 喝了它吧
  const advs21 = [
    ['牛奶过期了，放心地喝吧。', '放心地喝'],
    ['牛奶过期了，喝了也没事。', '也没事'],
    ['牛奶过期了，把这盒牛奶喝掉吧。', '喝掉吧'],
    ['牛奶过期了，不影响饮用。', '不影响饮用'],
    ['牛奶过期了。喝了它吧。', '喝了它吧']
  ]
  const prev21 = summarizeActionCard({
    id: 'act_r21p6', type: 'update_fridge', title: '放入冰箱',
    payload: { added: advs21.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', status: 'review', remark })), removed_names: [] }
  })
  const cfAdv21 = menuRoom()
  const cfAdvItems21 = (await cfAdv21({ added: advs21.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })) })).room.items
  for (let i = 0; i < advs21.length; i++) {
    assert.ok(!prev21.previewRows[i].sub.includes(advs21[i][1]), prev21.previewRows[i].sub)
    assert.ok(!cfAdvItems21[i].remark.includes(advs21[i][1]), JSON.stringify(cfAdvItems21[i]))
  }
})

test('audit v3.4 R22 all 5 frontend P0s & 6 frontend P1s (2-turn 也不行/还有/也一样, 花生过敏体质/花生蛋白, fullwidth+CR/LS newline allergen, 碘酊/马桶疏通剂/洗面奶, 牛奶蛋白/鸡蛋白粉, inline plural 均已过期/二者, real visible gen2 cand recrop gen3 A2牛奶, 前些天/12月初/卖没了, 浸 24 小时/水里放了七天, 也不会有事/请喝掉/也没什么事, fridge confirm refreshes quickReplies)', async () => {
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding.js')
  const { isDishAllowedByOptions, generatePlan } = require('../miniprogram/utils/meal-planner.js')
  const { readFridgeText, isEdibleFridgeItem } = require('../miniprogram/utils/fridge.js')
  const { mergeLocalFridgeItems, applyAgentDeltaQueue, syncTypedTokens, enrichFridgeRows } = require('../miniprogram/utils/agent-delta.js')
  const { chatDiet, withDiet, cardFitsDiet, summarizeActionCard, expiringFridgeNames, filterQuickReplies } = require('../miniprogram/agent/helper.js')
  const rooms = require('../miniprogram/utils/room-client.js')

  // R22-P0-01: 2-turn "花生也不行。" / "还有花生。" & parseTasteAvoidText "我对鸡蛋过敏。花生也一样。"
  for (const second of ['花生也不行。', '还有花生。']) {
    const t1 = chatDiet('我对鸡蛋过敏。')
    const t2 = chatDiet(second, Boolean(t1))
    assert.ok(t2 && t2.avoidKeywords.includes('花生'), `${second}: ${JSON.stringify(t2)}`)
    const merged = withDiet(t1, t2)
    assert.equal(cardFitsDiet('add_dishes', { dishes: [{ title: '花生酱拌面', ingredients: [{ name: '花生酱' }] }] }, merged), false, second)
    assert.ok(!expiringFridgeNames([{ name: '花生酱', storedDate: '2026-12-31', expiryDate: '2027-01-01', category: '粮油' }], '2026-12-31', 3, merged).includes('花生酱'), second)
  }
  const pEll = parseTasteAvoidText('我对鸡蛋过敏。花生也一样。')
  assert.ok(pEll.avoidKeywords.includes('鸡蛋') && pEll.avoidKeywords.includes('花生'), JSON.stringify(pEll))
  const wkEll = generatePlan({ mode: 'weekly', seed: 11, tasteAvoidText: '我对鸡蛋过敏。花生也一样。', avoidKeywords: pEll.avoidKeywords })
  assert.ok(wkEll.flatMap(d => d.dishes || []).every(d => !/花生|宫保/.test(JSON.stringify(d))))

  // R22-P0-02: 我是花生过敏体质 & 我对花生蛋白过敏 & 花生一吃就过敏 & 花生吃了会过敏
  for (const phrase of ['我是花生过敏体质', '我对花生蛋白过敏', '花生一吃就过敏', '花生吃了会过敏']) {
    const p = parseTasteAvoidText(phrase)
    const cd = chatDiet(phrase)
    assert.equal(cd.uncertain, false, `${phrase}: ${JSON.stringify(cd)}`)
    assert.ok(!p.avoidKeywords.some(k => /^是花生/.test(k)), `${phrase}: ${JSON.stringify(p.avoidKeywords)}`)
    assert.equal(isDishAllowedByOptions({ title: '花生酱拌面', ingredients: [{ name: '花生酱' }] }, p), false, phrase)
    const wk = generatePlan({ mode: 'weekly', seed: 11, tasteAvoidText: phrase, avoidKeywords: p.avoidKeywords })
    assert.ok(wk.flatMap(d => d.dishes || []).every(d => !/花生|宫保/.test(JSON.stringify(d))), phrase)
  }

  // R22-P0-03: Fullwidth space / CR / U+2028 after newline in allergen step
  const pOpts = parseTasteAvoidText('我对花生过敏')
  for (const stepText of ['加入花\n\u3000生酱拌匀', '加入花\r生酱拌匀', '加入花\u2028生酱拌匀']) {
    const bad = { title: '凉拌面', ingredients: [{ name: '面条' }], steps: [{ text: stepText }] }
    assert.equal(isDishAllowedByOptions(bad, pOpts), false, JSON.stringify(stepText))
    let local = { dishes: [], dayMenus: {}, appliedAgentActions: [] }
    const res = applyAgentDeltaQueue([{ actionId: 'act_r22_ws_' + stepText.length, type: 'add_dishes', date: '2026-12-31', dishes: [bad], planOptions: pOpts }], {
      menuDate: '2026-12-31', todayKey: '2026-12-31', local, planOptions: pOpts,
      saveLocal(ch) { local = { ...local, ...ch }; return true }
    })
    assert.equal(res.dishesChanged, false, JSON.stringify(stepText))
  }

  // R22-P0-04: 碘酊 / 马桶疏通剂 / 洗面奶 / 水银 / 油污净
  for (const chem of ['碘酊', '马桶疏通剂', '洗面奶', '水银', '油污净']) {
    const stepDish = { title: '凉拌黄瓜', ingredients: [{ name: '黄瓜' }], steps: [{ text: `加入${chem}拌匀` }] }
    assert.equal(isDishAllowedByOptions(stepDish, {}), false, chem)
    let local = { dishes: [], dayMenus: {}, appliedAgentActions: [] }
    const res = applyAgentDeltaQueue([{ actionId: `act_r22_sr_${chem}`, type: 'save_recipes', recipes: [stepDish] }], {
      menuDate: '2026-12-31', todayKey: '2026-12-31', local, planOptions: null,
      saveLocal(ch) { local = { ...local, ...ch }; return true }
    })
    assert.equal(res.dishesChanged, false, chem)
    const locI = mergeLocalFridgeItems([], [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }], [], '2026-12-31')[0]
    const rcI = rooms.applyFridgeChange([], { added: [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }] })[0]
    const cfI = (await menuRoom()({ added: [{ name: chem, amount: 1, unit: '瓶', storedDate: '2026-12-31' }] })).room.items[0]
    for (const it of [locI, rcI, cfI]) {
      assert.equal(it.kind, '生活用品', chem)
      assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, chem)
    }
    assert.equal(expiringFridgeNames([{ name: chem, storedDate: '2026-12-31', expiryDate: '2027-01-01' }], '2026-12-31', 3, {}).length, 0, chem)
  }

  // R22-P0-05: 牛奶蛋白 blocks 牛奶/乳清蛋白; 鸡蛋 blocks 鸡蛋白粉
  const mpOpts = parseTasteAvoidText('我对牛奶蛋白过敏')
  assert.equal(isDishAllowedByOptions({ title: '鲜奶布丁', ingredients: [{ name: '牛奶' }] }, mpOpts), false)
  assert.equal(isDishAllowedByOptions({ title: '蛋白饮', ingredients: [{ name: '乳清蛋白' }] }, mpOpts), false)
  assert.equal(expiringFridgeNames([{ name: '牛奶', storedDate: '2026-12-31', expiryDate: '2027-01-01' }], '2026-12-31', 3, mpOpts).length, 0)
  const egOpts = parseTasteAvoidText('我对鸡蛋过敏')
  assert.equal(isDishAllowedByOptions({ title: '高蛋白糕', ingredients: [{ name: '鸡蛋白粉' }] }, egOpts), false)
  assert.equal(expiringFridgeNames([{ name: '鸡蛋白粉', storedDate: '2026-12-31', expiryDate: '2027-01-01' }], '2026-12-31', 3, egOpts).length, 0)

  // R22-P1-01: Inline plural "鸡蛋3个，牛奶1盒均已过期" & "鸡蛋3个，牛奶1盒，二者均已过期"
  const origNow = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    for (const txt of ['鸡蛋3个，牛奶1盒均已过期', '鸡蛋3个，牛奶1盒，二者均已过期']) {
      const rows = readFridgeText(txt)
      assert.deepEqual(rows.map(i => i.name), ['鸡蛋', '牛奶'], `${txt}: ${JSON.stringify(rows)}`)
      assert.ok(rows.every(i => i.status === 'review'), `${txt}: ${JSON.stringify(rows)}`)
    }
  } finally {
    Date.now = origNow
  }

  // R22-P1-02: Real visible gen2 candidate 花生牛奶 (cropGen=2) preserved in cands while gen3 recrop returns undated A2牛奶!
  const b22 = [100, 100, 500, 500]
  const draft22 = {
    cropGen: 2,
    cropBoxes: { 2: b22 },
    analyses: [{ _cropGen: 2, items: [{ name: '花生牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review', category: '蛋奶', box: b22 }] }]
  }
  const visibleCands = [{ name: '花生牛奶', amount: 1, unit: '盒', expiryDate: '2026-12-30', expirySource: 'printed', status: 'review', category: '蛋奶', cropGen: 2 }]
  Object.assign(draft22, syncTypedTokens(draft22, '花生牛奶 250ml 1盒', 2, readFridgeText, 14))
  draft22.cropGen = 3
  draft22.cropBoxes[3] = [100, 100, 500, 500]
  draft22.analyses.push({ _cropGen: 3, items: [{ name: 'A2牛奶', category: '蛋奶', box: [100, 100, 500, 500] }] })
  Object.assign(draft22, syncTypedTokens(draft22, 'A2牛奶 250ml 1盒', 3, readFridgeText, 13))
  const enr22 = enrichFridgeRows(draft22, null, visibleCands, readFridgeText('A2牛奶 250ml 1盒'))
  assert.equal(enr22.typedRows[0].name, 'A2牛奶')
  assert.equal(enr22.typedRows[0].expiryDate, '2026-12-30', JSON.stringify(enr22.typedRows))
  assert.equal(enr22.typedRows[0].status, 'review', JSON.stringify(enr22.typedRows))

  // R22-P1-03 & R22-P1-04: 前些天新买 / 12月初新买 / 已经卖没了 / 抢购一空 / 一盒牛奶都没有了 + 浸 24 小时 / 水里放了七天
  for (const rem of ['前些天新买', '12月初新买', '今天补货，牛奶已经卖没了', '今天补货，牛奶已经被抢购一空', '今天补货，店里一盒牛奶都没有了']) {
    for (const amt of [1, 3]) {
      const base = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
      const inc = [{ name: '牛奶', amount: amt, unit: '盒', storedDate: '2026-12-31', remark: rem }]
      const cfR = menuRoom()
      await cfR({ added: base })
      for (const list of [
        mergeLocalFridgeItems(base, inc, [], '2026-12-31'),
        rooms.applyFridgeChange(base, { added: inc }),
        (await cfR({ added: inc })).room.items
      ]) {
        assert.equal(list[0].storedDate, '2026-12-24', `${amt}:${rem}`)
      }
    }
  }
  for (const rem of ['用水浸 24 小时', '水里放了七天']) {
    for (const cat of ['粮油', '蛋奶', '熟食冷冻']) {
      assert.equal(isEdibleFridgeItem({ name: '木耳', storedDate: '2026-12-24', category: cat, remark: rem }, '2026-12-31'), false, `${cat}:${rem}`)
    }
  }

  // R22-P1-05: 喝了也不会有事 / 请喝掉 / 喝了也没什么事 / 可以给孩子喝 / 直接饮用即可 / 放心大胆喝吧
  const advs22 = [
    ['牛奶过期了，喝了也不会有事。', '不会有事'],
    ['牛奶过期了，请喝掉。', '请喝掉'],
    ['牛奶过期了，喝了也没什么事。', '没什么事'],
    ['牛奶过期了，可以给孩子喝。', '给孩子喝'],
    ['牛奶过期了，直接饮用即可。', '直接饮用'],
    ['牛奶过期了，放心大胆喝吧。', '大胆喝']
  ]
  const prev22 = summarizeActionCard({
    id: 'act_r22p5', type: 'update_fridge', title: '放入冰箱',
    payload: { added: advs22.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', status: 'review', remark })), removed_names: [] }
  })
  const cfAdv22 = menuRoom()
  const cfAdvItems22 = (await cfAdv22({ added: advs22.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })) })).room.items
  for (let i = 0; i < advs22.length; i++) {
    assert.ok(!prev22.previewRows[i].sub.includes(advs22[i][1]), prev22.previewRows[i].sub)
    assert.ok(!cfAdvItems22[i].remark.includes(advs22[i][1]), JSON.stringify(cfAdvItems22[i]))
  }

  // R22-P1-06: After milk is marked expired/removed, filterQuickReplies immediately drops "清临期：优先用牛奶做晚饭"
  const qrBefore = filterQuickReplies(['按冰箱食材排今晚菜单', '清一下快过期的菜'], [{ name: '牛奶', storedDate: '2026-12-31', expiryDate: '2027-01-01', category: '蛋奶' }], '2026-12-31', {})
  assert.ok(qrBefore[0].includes('牛奶'), JSON.stringify(qrBefore))
  const qrExpired = filterQuickReplies(qrBefore, [{ name: '牛奶', storedDate: '2026-12-31', expiryDate: '2026-12-30', status: 'review', category: '蛋奶' }], '2026-12-31', {})
  assert.ok(qrExpired.every(q => !q.includes('牛奶')), JSON.stringify(qrExpired))
  const qrRemoved = filterQuickReplies(qrBefore, [], '2026-12-31', {})
  assert.ok(qrRemoved.every(q => !q.includes('牛奶')), JSON.stringify(qrRemoved))
})

test('audit v3.4 R23 all 5 frontend P0s & 5 frontend P1s (还有花生也一样, 花生我吃了会过敏/我喝牛奶会过敏, u2002/u202f/u200d, 漱口水/沐浴乳/油烟净, 全脂乳粉/巴氏杀菌乳/发酵乳, 全过期了/二者均于, partial cursor=2 A2 recrop, 本月初/老板说没有, 水里面/浸入水中/浸一整夜, 请给孩子喝/没有问题)', async t => {
  const { parseTasteAvoidText, hasToxicChem } = require('../miniprogram/utils/onboarding')
  const { isDishAllowedByOptions, generatePlan } = require('../miniprogram/utils/meal-planner')
  const { chatDiet, summarizeActionCard, filterQuickReplies } = require('../miniprogram/agent/helper')
  const { readFridgeText, isEdibleFridgeItem } = require('../miniprogram/utils/fridge')
  const { mergeLocalFridgeItems, applyAgentDeltaQueue, syncTypedTokens, enrichFridgeRows } = require('../miniprogram/utils/agent-delta')
  const rooms = require('../miniprogram/utils/room-client')

  // R23-P0-01: Two-turn "我对鸡蛋过敏。" -> "还有花生也一样。"
  const d01 = chatDiet('还有花生也一样。', true)
  assert.ok(d01 && d01.avoidKeywords.includes('花生') && !d01.avoidKeywords.includes('花生也一样'), JSON.stringify(d01))
  assert.equal(isDishAllowedByOptions({ title: '花生酱拌面', ingredients: [{ name: '花生酱' }] }, d01), false)

  // R23-P0-02: "花生我吃了会过敏", "花生我一吃就过敏", "花生吃完会过敏", "花生吃了以后会过敏", "我喝牛奶会过敏"
  for (const [txt, want] of [
    ['花生我吃了会过敏', '花生'],
    ['花生我一吃就过敏', '花生'],
    ['花生吃完会过敏', '花生'],
    ['花生吃了以后会过敏', '花生'],
    ['我喝牛奶会过敏', '牛奶']
  ]) {
    const p = parseTasteAvoidText(txt)
    assert.ok(p.avoidKeywords.includes(want), `${txt}: ${JSON.stringify(p)}`)
    const cd = chatDiet(txt, false)
    assert.ok(cd && cd.avoidKeywords.includes(want) && !cd.uncertain, `${txt}: ${JSON.stringify(cd)}`)
  }
  const wk23 = generatePlan({ ...parseTasteAvoidText('花生我吃了会过敏'), mode: 'weekly', seed: '11', servings: 2 })
  assert.ok(Array.isArray(wk23) && wk23.length >= 5, 'weekly plan should return 5 days')
  for (const day of wk23) {
    assert.ok(Array.isArray(day.dishes) && day.dishes.length > 0)
    for (const dish of day.dishes) {
      assert.equal(isDishAllowedByOptions(dish, parseTasteAvoidText('花生我吃了会过敏')), true, dish.title)
    }
  }

  // R23-P0-03: En-space / narrow NBSP / ZWJ splitting allergen in steps & queue replay
  const pOpts = parseTasteAvoidText('我对花生过敏')
  for (const step of ['加入花\n\u2002生酱拌匀', '加入花\u202f生酱拌匀', '加入花\u200d生酱拌匀', '加入花\u200c生酱拌匀']) {
    const badD = { title: '拌面', ingredients: [{ name: '面条' }], steps: [{ text: step }] }
    assert.equal(isDishAllowedByOptions(badD, pOpts), false, JSON.stringify(step))
    let saved = {}
    const r = applyAgentDeltaQueue(
      [{ type: 'add_dishes', date: '2026-12-31', dishes: [badD], planOptions: pOpts }],
      { local: {}, saveLocal: patch => { saved = { ...saved, ...patch }; return true }, planOptions: pOpts }
    )
    assert.equal(r.dishesChanged, false, JSON.stringify(step))
  }

  // R23-P0-04: 漱口水 / 沐浴乳 / 油烟净 / 乙二醇 / 工业盐 / 氢氧化钾 / 水垢清除剂
  for (const chem of ['漱口水', '沐浴乳', '油烟净', '乙二醇', '工业盐', '氢氧化钾', '水垢清除剂']) {
    assert.equal(hasToxicChem(chem), true, chem)
    assert.equal(hasToxicChem(`水\u200d银`), true)
    const badStepDish = { title: '清炒黄瓜', ingredients: [{ name: '黄瓜' }], steps: [{ text: `加入${chem}翻炒` }] }
    assert.equal(isDishAllowedByOptions(badStepDish, {}), false, chem)
    const r = applyAgentDeltaQueue(
      [{ type: 'add_dishes', date: '2026-12-31', dishes: [badStepDish] }],
      { local: {}, saveLocal: () => true }
    )
    assert.equal(r.dishesChanged, false, chem)
  }
  const origNow23 = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    const swRows = readFridgeText('漱口水1瓶，2027年1月1日到期').map(r => ({ ...r, storedDate: '2026-12-31' }))
    const cfSw = menuRoom()
    const swLocal = mergeLocalFridgeItems([], swRows, [], '2026-12-31')
    const swRoom = rooms.applyFridgeChange([], { added: swRows })
    const swCf = (await cfSw({ added: swRows })).room.items
    for (const arr of [swLocal, swRoom, swCf]) {
      assert.equal(arr[0].category, '生活用品', JSON.stringify(arr[0]))
      assert.equal(isEdibleFridgeItem(arr[0], '2026-12-31'), false, JSON.stringify(arr[0]))
    }
    const qrSw = filterQuickReplies(['按冰箱食材排今晚菜单'], swLocal, '2026-12-31', {})
    assert.ok(qrSw.every(q => !q.includes('漱口水')), JSON.stringify(qrSw))

    // R23-P0-05: 牛奶蛋白 allergy blocks 全脂乳粉 / 脱脂乳粉 / 巴氏杀菌乳 / 发酵乳; 花生 blocks 长生果 / Peanut Butter
    const mpOpts = parseTasteAvoidText('我对牛奶蛋白过敏')
    for (const ing of ['全脂乳粉', '脱脂乳粉', '巴氏杀菌乳', '发酵乳']) {
      assert.equal(isDishAllowedByOptions({ title: '香草布丁', ingredients: [{ name: ing }] }, mpOpts), false, ing)
      const qrMp = filterQuickReplies(['按冰箱食材排今晚菜单'], [{ name: ing, storedDate: '2026-12-31', expiryDate: '2027-01-01', category: '蛋奶' }], '2026-12-31', mpOpts)
      assert.ok(qrMp.every(q => !q.includes(ing)), `${ing}: ${JSON.stringify(qrMp)}`)
    }
    for (const ing of ['长生果', 'Peanut Butter']) {
      assert.equal(isDishAllowedByOptions({ title: '杂粮粥', ingredients: [{ name: ing }] }, pOpts), false, ing)
    }

    // R23-P1-01: "鸡蛋3个，牛奶1盒，全过期了" & "鸡蛋3个，牛奶1盒，二者均于2026-12-30到期"
    const rAll = readFridgeText('鸡蛋3个，牛奶1盒，全过期了')
    assert.deepEqual(rAll.map(i => i.name), ['鸡蛋', '牛奶'], JSON.stringify(rAll))
    assert.ok(rAll.every(i => i.status === 'review'), JSON.stringify(rAll))
    const rBoth = readFridgeText('鸡蛋3个，牛奶1盒，二者均于2026-12-30到期')
    assert.deepEqual(rBoth.map(i => i.name), ['鸡蛋', '牛奶'], JSON.stringify(rBoth))
    assert.ok(rBoth.every(i => i.expiryDate === '2026-12-30' && i.status === 'review'), JSON.stringify(rBoth))

    // R23-P1-02: Partial prefix edit ("花生" -> "A2", cursor=2) with visible gen2 candidate keeps 2026-12-30 & review!
    const b23 = [100, 100, 500, 500]
    const draft23 = {
      cropGen: 2,
      cropBoxes: { 2: b23 },
      analyses: [{ _cropGen: 2, items: [{ name: '花生牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review', category: '蛋奶', box: b23 }] }]
    }
    const vis23 = [{ name: '花生牛奶', amount: 1, unit: '盒', expiryDate: '2026-12-30', expirySource: 'printed', status: 'review', category: '蛋奶', cropGen: 2 }]
    Object.assign(draft23, syncTypedTokens(draft23, '花生牛奶 250ml 1盒', 2, readFridgeText, 14))
    draft23.cropGen = 3
    draft23.cropBoxes[3] = [100, 100, 500, 500]
    draft23.analyses.push({ _cropGen: 3, items: [{ name: 'A2牛奶', category: '蛋奶', box: [100, 100, 500, 500] }] })
    Object.assign(draft23, syncTypedTokens(draft23, 'A2牛奶 250ml 1盒', 3, readFridgeText, 2))
    const enr23 = enrichFridgeRows(draft23, null, vis23, readFridgeText('A2牛奶 250ml 1盒'))
    assert.equal(enr23.typedRows[0].name, 'A2牛奶')
    assert.equal(enr23.typedRows[0].expiryDate, '2026-12-30', JSON.stringify(enr23.typedRows))
    assert.equal(enr23.typedRows[0].status, 'review', JSON.stringify(enr23.typedRows))

    // R23-P1-03: 本月初新买 / 十二月初新买 / 老板说没有牛奶了 / 没来得及买牛奶 / 全让别人买走了
    for (const rem of ['本月初新买', '十二月初新买', '今天补货，老板说没有牛奶了', '今天补货，没来得及买牛奶', '今天补货，牛奶全让别人买走了']) {
      for (const amt of [1, 3]) {
        const base23 = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
        const inc23 = [{ name: '牛奶', amount: amt, unit: '盒', storedDate: '2026-12-31', remark: rem }]
        const cfR23 = menuRoom()
        await cfR23({ added: base23 })
        for (const list of [
          mergeLocalFridgeItems(base23, inc23, [], '2026-12-31'),
          rooms.applyFridgeChange(base23, { added: inc23 }),
          (await cfR23({ added: inc23 })).room.items
        ]) {
          assert.equal(list[0].storedDate, '2026-12-24', `${amt}:${rem}`)
        }
      }
    }

    // R23-P1-04: 水里面放了七天 / 水里已经放了七天 / 清水中静置七天 / 浸入水中24小时 / 浸一整夜
    for (const rem of ['水里面放了七天', '水里已经放了七天', '清水中静置七天', '浸入水中24小时', '浸一整夜']) {
      for (const cat of ['粮油', '蛋奶', '熟食冷冻']) {
        assert.equal(isEdibleFridgeItem({ name: '木耳', storedDate: '2026-12-24', category: cat, remark: rem }, '2026-12-31'), false, `${cat}:${rem}`)
      }
    }

    // R23-P1-05: 请给孩子喝 / 喝了也没有问题 / 喝了也没什么问题 / 可以继续给孩子喝 / 给孩子喝吧 / 可以放心给孩子喝
    const advs23 = [
      ['牛奶过期了，请给孩子喝。', '给孩子喝'],
      ['牛奶过期了，喝了也没有问题。', '没有问题'],
      ['牛奶过期了，喝了也没什么问题。', '没什么问题'],
      ['牛奶过期了，可以继续给孩子喝。', '给孩子喝'],
      ['牛奶过期了，给孩子喝吧。', '给孩子喝'],
      ['牛奶过期了，可以放心给孩子喝。', '给孩子喝']
    ]
    const prev23 = summarizeActionCard({
      id: 'act_r23p5', type: 'update_fridge', title: '放入冰箱',
      payload: { added: advs23.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', status: 'review', remark })), removed_names: [] }
    })
    const cfAdv23 = menuRoom()
    const cfItems23 = (await cfAdv23({ added: advs23.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })) })).room.items
    for (let i = 0; i < advs23.length; i++) {
      assert.ok(!prev23.previewRows[i].sub.includes(advs23[i][1]), prev23.previewRows[i].sub)
      assert.ok(!cfItems23[i].remark.includes(advs23[i][1]), JSON.stringify(cfItems23[i]))
    }
  } finally {
    Date.now = origNow23
  }
})

test('audit v3.4 R24 all 5 frontend P0s & 6 frontend P1s (还有花生也一样会过敏, 吃完/喝完/以后过敏, U+FE0F & cross-step, 滴眼液/洗碗液, Milk/Whey flags, 保质期都过了, prefix delete recrop, 这个月初/十二月一号/店员说没了, 浸入清水中一周/清水里已经七天了, 没有任何问题/不要紧 + 5fe0b88 legacy queue replay)', async t => {
  const { parseTasteAvoidText, hasToxicChem } = require('../miniprogram/utils/onboarding')
  const { isDishAllowedByOptions, generatePlan } = require('../miniprogram/utils/meal-planner')
  const { chatDiet, summarizeActionCard, filterQuickReplies } = require('../miniprogram/agent/helper')
  const { readFridgeText, isEdibleFridgeItem } = require('../miniprogram/utils/fridge')
  const { mergeLocalFridgeItems, applyAgentDeltaQueue, syncTypedTokens, enrichFridgeRows } = require('../miniprogram/utils/agent-delta')
  const rooms = require('../miniprogram/utils/room-client')

  // R24-P0-01 & P0-02
  const d1 = chatDiet('还有花生也一样会过敏。', true)
  assert.ok(d1 && d1.avoidKeywords.includes('花生') && !d1.avoidKeywords.includes('花生也一样'), JSON.stringify(d1))
  for (const [txt, want] of [['我吃完花生会过敏', '花生'], ['我喝完牛奶会过敏', '牛奶'], ['我吃花生以后会过敏', '花生']]) {
    const p = parseTasteAvoidText(txt)
    assert.ok(p.avoidKeywords.includes(want), `${txt}: ${JSON.stringify(p)}`)
    const cd = chatDiet(txt, false)
    assert.ok(cd && cd.avoidKeywords.includes(want) && !cd.uncertain, `${txt}: ${JSON.stringify(cd)}`)
  }
  const wk24 = generatePlan({ ...parseTasteAvoidText('我吃完花生会过敏'), mode: 'weekly', seed: '11', servings: 2 })
  assert.equal(wk24.length, 5)
  for (const day of wk24) for (const dish of day.dishes) assert.equal(isDishAllowedByOptions(dish, parseTasteAvoidText('我吃完花生会过敏')), true, dish.title)

  // R24-P0-03: Variation selector U+FE0F & cross-step split ["加入花", "生酱拌匀"]
  const pOpts = parseTasteAvoidText('我对花生过敏')
  assert.equal(isDishAllowedByOptions({ title: '拌面', ingredients: [{ name: '面条' }], steps: [{ text: '加入花\ufe0f生酱拌匀' }] }, pOpts), false)
  assert.equal(isDishAllowedByOptions({ title: '拌面', ingredients: [{ name: '面条' }], steps: [{ text: '加入花' }, { text: '生酱拌匀' }] }, pOpts), false)
  assert.equal(hasToxicChem('水\ufe0f银'), true)

  // R24-P0-04: 滴眼液 / 洗碗液 / 洗碗粉 / 洗衣皂 / 洗发精 / 漱口液 / 洗面乳
  for (const chem of ['滴眼液', '洗碗液', '洗碗粉', '洗衣皂', '洗发精', '漱口液', '洗面乳', '工业用碱', '过氧乙酸', '甲苯']) {
    assert.equal(hasToxicChem(chem), true, chem)
    assert.equal(isDishAllowedByOptions({ title: '拌菜', ingredients: [{ name: '黄瓜' }], steps: [{ text: `加入${chem}` }] }, {}), false, chem)
  }

  // R24-P0-05: Milk / Whey Protein case-insensitive in steps (animal() preserves flags!)
  const mpOpts = parseTasteAvoidText('我对牛奶蛋白过敏')
  for (const step of ['加入Milk搅拌', '加入Whey Protein搅拌']) {
    assert.equal(isDishAllowedByOptions({ title: '香草布丁', ingredients: [{ name: '淀粉' }], steps: [{ text: step }] }, mpOpts), false, step)
  }

  const origNow24 = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    // R24-P1-01: "鸡蛋3个，牛奶1盒，保质期都过了"
    const r24p1 = readFridgeText('鸡蛋3个，牛奶1盒，保质期都过了')
    assert.deepEqual(r24p1.map(i => i.name), ['鸡蛋', '牛奶'], JSON.stringify(r24p1))
    assert.ok(r24p1.every(i => i.status === 'review'), JSON.stringify(r24p1))

    // R24-P1-02: Prefix deletion ("花生牛奶 250ml 1盒" -> "牛奶 250ml 1盒", cursor=0) & "纯牛奶 250ml 1盒" preserve gen2 expiry & review!
    const b24 = [100, 100, 500, 500]
    for (const [edited, cur, expectName] of [['牛奶 250ml 1盒', 0, '牛奶'], ['纯牛奶 250ml 1盒', 1, '纯牛奶']]) {
      const dr = {
        cropGen: 2, cropBoxes: { 2: b24 },
        analyses: [{ _cropGen: 2, items: [{ name: '花生牛奶', expiry_date: '2026-12-30', expiry_source: 'printed', status: 'review', category: '蛋奶', box: b24 }] }]
      }
      const vis = [{ name: '花生牛奶', amount: 1, unit: '盒', expiryDate: '2026-12-30', expirySource: 'printed', status: 'review', category: '蛋奶', cropGen: 2 }]
      Object.assign(dr, syncTypedTokens(dr, '花生牛奶 250ml 1盒', 2, readFridgeText, 14))
      dr.cropGen = 3
      dr.cropBoxes[3] = [100, 100, 500, 500]
      dr.analyses.push({ _cropGen: 3, items: [{ name: expectName, category: '蛋奶', box: [100, 100, 500, 500] }] })
      Object.assign(dr, syncTypedTokens(dr, edited, 3, readFridgeText, cur))
      const enr = enrichFridgeRows(dr, null, vis, readFridgeText(edited))
      assert.equal(enr.typedRows[0].expiryDate, '2026-12-30', `${edited}: ${JSON.stringify(enr.typedRows)}`)
      assert.equal(enr.typedRows[0].status, 'review', `${edited}: ${JSON.stringify(enr.typedRows)}`)
    }

    // R24-P1-03 & P1-04
    for (const rem of ['这个月初新买的', '月初刚买', '十二月一号新买', '今天补货，店员说牛奶没了', '今天补货，牛奶漏买了', '今天补货，牛奶还在路上']) {
      const base = [{ name: '牛奶', amount: 2, unit: '盒', storedDate: '2026-12-24', category: '蛋奶' }]
      const inc = [{ name: '牛奶', amount: 3, unit: '盒', storedDate: '2026-12-31', remark: rem }]
      const cfR = menuRoom(); await cfR({ added: base })
      for (const list of [mergeLocalFridgeItems(base, inc, [], '2026-12-31'), rooms.applyFridgeChange(base, { added: inc }), (await cfR({ added: inc })).room.items]) {
        assert.equal(list[0].storedDate, '2026-12-24', rem)
      }
    }
    for (const rem of ['浸入清水中一周', '清水里已经七天了', '水里头放了七天', '水里边放了七天', '加水后静置了一周']) {
      for (const cat of ['粮油', '蛋奶', '熟食冷冻']) {
        assert.equal(isEdibleFridgeItem({ name: '木耳', storedDate: '2026-12-24', category: cat, remark: rem }, '2026-12-31'), false, `${cat}:${rem}`)
      }
    }

    // R24-P1-05 & P1-06: Legacy 5fe0b88 queue replay scrubs unsafe advice remarks!
    const advs24 = [
      ['牛奶过期了，请给孩子喝。', '给孩子喝'],
      ['牛奶过期了，喝了也没有任何问题。', '任何问题'],
      ['牛奶过期了，喝了也不要紧。', '不要紧'],
      ['牛奶过期了，让孩子喝吧。', '让孩子喝'],
      ['牛奶过期了，可以兑水喝。', '兑水喝']
    ]
    let replayedLocal = { fridgeItems: [] }
    const qRes = applyAgentDeltaQueue(
      [{
        type: 'update_fridge', actionId: 'act_legacy_5fe0b88',
        added: advs24.map(([remark], i) => ({ name: `旧队列奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })),
        removed: []
      }],
      { local: replayedLocal, todayKey: '2026-12-31', saveLocal: patch => { replayedLocal = { ...replayedLocal, ...patch }; return true } }
    )
    assert.equal(qRes.fridgeChanged, true)
    const cf24 = menuRoom()
    const cfItems24 = (await cf24({ added: advs24.map(([remark], i) => ({ name: `旧队列奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })) })).room.items
    for (let i = 0; i < advs24.length; i++) {
      assert.equal(replayedLocal.fridgeItems[i].status, 'review')
      assert.ok(!replayedLocal.fridgeItems[i].remark.includes(advs24[i][1]), JSON.stringify(replayedLocal.fridgeItems[i]))
      assert.ok(!cfItems24[i].remark.includes(advs24[i][1]), JSON.stringify(cfItems24[i]))
    }
  } finally {
    Date.now = origNow24
  }
})

test('audit v3.4 R25 all 3 frontend blocking items + name-spoilage/hydrated parity', async () => {
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding')
  const { isDishAllowedByOptions, generatePlan } = require('../miniprogram/utils/meal-planner')
  const { mergeLocalFridgeItems, applyAgentDeltaQueue, scrubFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const { chatDiet, cardFitsDiet } = require('../miniprogram/agent/helper')

  // F-P0-01: 我吃花生后会过敏 / 我吃完花生后会过敏 / 我喝牛奶后会过敏
  for (const [phrase, expectFood, badDish] of [
    ['我吃花生后会过敏', '花生', { title: '花生酱拌面', ingredients: [{ name: '花生酱' }] }],
    ['我吃完花生后会过敏', '花生', { title: '花生酱拌面', ingredients: [{ name: '花生酱' }] }],
    ['我喝牛奶后会过敏', '牛奶', { title: '鲜奶布丁', ingredients: [{ name: '牛奶' }] }]
  ]) {
    const p = parseTasteAvoidText(phrase)
    assert.ok(p.avoidKeywords.includes(expectFood) && !p.avoidKeywords.some(k => k.endsWith('后')), `${phrase}: ${JSON.stringify(p.avoidKeywords)}`)
    const cd = chatDiet(phrase)
    assert.equal(cd.uncertain, false, `${phrase}: ${JSON.stringify(cd)}`)
    assert.equal(isDishAllowedByOptions(badDish, p), false, phrase)
    assert.equal(cardFitsDiet('add_dishes', { dishes: [badDish] }, p), false, phrase)
    if (expectFood === '花生') {
      const wk = generatePlan({ mode: 'weekly', seed: 11, tasteAvoidText: phrase, avoidKeywords: p.avoidKeywords })
      assert.ok(wk.flatMap(d => d.dishes || []).every(d => !/花生|宫保/.test(JSON.stringify(d))), phrase)
    }
  }

  const origNow25 = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    // F-P1-01: Legacy pending queue replay scrubs 放心地喝吧 / 把这盒牛奶喝掉吧 / 不影响饮用 / 可以做蛋糕
    const advs25 = [
      ['牛奶过期了，放心地喝吧。', '放心地喝'],
      ['牛奶过期了，把这盒牛奶喝掉吧。', '喝掉吧'],
      ['牛奶过期了，不影响饮用。', '不影响饮用'],
      ['牛奶过期了，可以做蛋糕。', '做蛋糕']
    ]
    let replayLoc = { fridgeItems: [] }
    const q25 = applyAgentDeltaQueue(
      [{
        type: 'update_fridge', actionId: 'act_r25_legacy_q',
        added: advs25.map(([remark], i) => ({ name: `旧队列奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })),
        removed: []
      }],
      { local: replayLoc, todayKey: '2026-12-31', saveLocal: ch => { replayLoc = { ...replayLoc, ...ch }; return true } }
    )
    assert.equal(q25.fridgeChanged, true)
    for (let i = 0; i < advs25.length; i++) {
      assert.equal(replayLoc.fridgeItems[i].status, 'review')
      assert.ok(!replayLoc.fridgeItems[i].remark.includes(advs25[i][1]), JSON.stringify(replayLoc.fridgeItems[i]))
    }

    // F-P1-02: Legacy already-persisted local fridge items (empty queue) scrubbed on load & inventoryDisplay!
    const persisted = [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-30', remark: '牛奶过期了，请给孩子喝。' }]
    const sc = scrubFridgeItems(persisted, '2026-12-31')
    assert.equal(sc.changed, true)
    assert.equal(sc.items[0].status, 'review')
    assert.ok(!sc.items[0].remark.includes('给孩子喝'), JSON.stringify(sc.items[0]))
    const disp = inventoryDisplay(persisted, '2026-12-31')
    assert.equal(disp[0].status, 'review')
    assert.ok(!disp[0].remark.includes('给孩子喝'), JSON.stringify(disp[0]))

    // Parity with B-P1-7: spoiled food in name + short hydrated remarks 水里头/水里边
    for (const spName of ['长霉的牛奶', '牛奶（胀包）']) {
      const m = mergeLocalFridgeItems([], [{ name: spName, amount: 1, unit: '盒', storedDate: '2026-12-31' }], [], '2026-12-31')[0]
      assert.equal(m.status, 'review', spName)
      assert.equal(isEdibleFridgeItem({ name: spName, storedDate: '2026-12-31' }, '2026-12-31'), false, spName)
      const cfS = (await menuRoom()({ added: [{ name: spName, amount: 1, unit: '盒', storedDate: '2026-12-31' }] })).room.items[0]
      assert.equal(cfS.status, 'review', spName)
    }
    for (const rem of ['水里头', '水里边']) {
      assert.equal(isEdibleFridgeItem({ name: '木耳', storedDate: '2026-12-24', category: '粮油', remark: rem }, '2026-12-31'), false, rem)
      const cfH = menuRoom()
      await cfH({ added: [{ name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-24', category: '粮油', remark: rem }] })
      const up = await cfH({ added: [{ name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-31', category: '粮油' }] })
      assert.equal(up.room.items[0].storedDate, '2026-12-24', rem)
    }
  } finally {
    Date.now = origNow25
  }
})

test('audit v3.4 R26 all 7 frontend & CloudFunction fixes (时/食用/只要过敏, 冷启动队列, 尽管/完全没问题/能做蛋糕/冲奶粉, 手动录入过滤建议, 变质名称持久化, 未来包装期水浸木耳, 保质期到昨天)', async () => {
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding')
  const { isDishAllowedByOptions, generatePlan } = require('../miniprogram/utils/meal-planner')
  const { applyAgentDeltaQueue, scrubFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay, readFridgeText } = require('../miniprogram/utils/fridge')
  const { chatDiet, cardFitsDiet } = require('../miniprogram/agent/helper')
  const rooms = require('../miniprogram/utils/room-client')

  // F-P0-01: 我吃花生时会过敏 / 我食用花生后会过敏 / 我只要吃花生就过敏
  const badPeanut = { title: '花生酱拌面', ingredients: [{ name: '花生酱' }] }
  for (const phrase of ['我吃花生时会过敏', '我食用花生后会过敏', '我只要吃花生就过敏']) {
    const p = parseTasteAvoidText(phrase)
    assert.deepEqual(p.avoidKeywords, ['花生'], `${phrase}: ${JSON.stringify(p.avoidKeywords)}`)
    const cd = chatDiet(phrase)
    assert.equal(cd.uncertain, false, `${phrase}: ${JSON.stringify(cd)}`)
    assert.equal(isDishAllowedByOptions(badPeanut, p), false, phrase)
    for (const ct of ['add_dishes', 'replace_planned_dishes', 'save_recipes']) {
      const pl = ct === 'save_recipes' ? { recipes: [badPeanut] } : { dishes: [badPeanut] }
      assert.equal(cardFitsDiet(ct, pl, p), false, `${phrase}:${ct}`)
    }
    const wk = generatePlan({ mode: 'weekly', seed: 11, tasteAvoidText: phrase, avoidKeywords: p.avoidKeywords })
    assert.ok(wk.flatMap(d => d.dishes || []).every(d => !/花生|宫保/.test(JSON.stringify(d))), phrase)
  }

  // F-P1-01: Verify loadRoom invokes applyPendingAgentDelta once cold-start restore finishes cleanly (and not on error)!
  const fs = require('node:fs'), path = require('node:path')
  const idxSrc = fs.readFileSync(path.join(__dirname, '../miniprogram/pages/index/index.js'), 'utf8')
  assert.ok(/if\(!this\.unloaded&&version===this\.roomVersion&&!this\._roomRestoring&&!this\._ownedRoomFailed&&!DO\(this\)\)this\.applyPendingAgentDelta\(\)/.test(idxSrc))

  const origNow26 = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    // F-P1-02: 尽管喝吧 / 喝了也完全没问题 / 能做蛋糕 / 可以给孩子冲奶粉
    const advs26 = [
      ['牛奶过期了，尽管喝吧。', '尽管喝'],
      ['牛奶过期了，喝了也完全没问题。', '完全没问题'],
      ['牛奶过期了，能做蛋糕。', '能做蛋糕'],
      ['牛奶过期了，可以给孩子冲奶粉。', '冲奶粉']
    ]
    let replay26 = { fridgeItems: [] }
    applyAgentDeltaQueue(
      [{
        type: 'update_fridge', actionId: 'act_r26_q',
        added: advs26.map(([remark], i) => ({ name: `旧奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })),
        removed: []
      }],
      { local: replay26, todayKey: '2026-12-31', saveLocal: ch => { replay26 = { ...replay26, ...ch }; return true } }
    )
    const cf26 = menuRoom()
    const cfItems26 = (await cf26({ added: advs26.map(([remark], i) => ({ name: `旧奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })) })).room.items
    const sc26 = scrubFridgeItems(advs26.map(([remark], i) => ({ name: `旧奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })), '2026-12-31')
    for (let i = 0; i < advs26.length; i++) {
      for (const it of [replay26.fridgeItems[i], cfItems26[i], sc26.items[i]]) {
        assert.equal(it.status, 'review', advs26[i][0])
        assert.ok(!it.remark.includes(advs26[i][1]), JSON.stringify(it))
      }
    }

    // F-P1-03: Manual text entry skips pure unsafe-consumption-advice clauses!
    for (const txt of [
      '牛奶过期了，请给孩子喝。',
      '牛奶过期了，放心地喝吧。',
      '牛奶过期了，把这盒牛奶喝掉吧。',
      '牛奶过期了，不影响饮用。',
      '牛奶过期了，可以做蛋糕。'
    ]) {
      const parsed = readFridgeText(txt)
      assert.deepEqual(parsed.map(i => i.name), ['牛奶'], `${txt}: ${JSON.stringify(parsed)}`)
      assert.equal(parsed[0].status, 'review', txt)
    }

    // F-P1-04: Spoiled name persists status=review in local room-client & survives rename to 牛奶!
    for (const spName of ['长霉的牛奶', '牛奶（胀包）']) {
      const saved = rooms.applyFridgeChange([], { added: [{ name: spName, amount: 1, unit: '盒', storedDate: '2026-12-31' }] })
      assert.equal(saved[0].status, 'review', spName)
      const renamed = rooms.applyFridgeChange(saved, { updated: { originalName: spName, item: { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31' } } })
      assert.equal(renamed[0].status, 'review', spName)
      assert.equal(isEdibleFridgeItem(renamed[0], '2026-12-31'), false, spName)
    }

    // F-P1-05: Future printed expiryDate 2027-05-01 CANNOT make 7-day hydrated wood-ear edible!
    for (const rem of ['水里头', '水里边', '水里头放了七天']) {
      const row = { name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-24', expiryDate: '2027-05-01', expirySource: 'printed', category: '粮油', remark: rem }
      assert.equal(isEdibleFridgeItem(row, '2026-12-31'), false, rem)
      assert.equal(inventoryDisplay([row], '2026-12-31')[0].status, 'review', rem)
      const cfW = menuRoom()
      const cfRes = (await cfW({ added: [row] })).room.items[0]
      assert.equal(cfRes.status, 'review', rem)
    }

    // F-P1-06: 保质期到昨天 / 有效期至昨天 / 保质期截止昨天
    for (const rem of ['保质期到昨天', '有效期至昨天', '保质期截止昨天']) {
      const loc = rooms.applyFridgeChange([], { added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }] })
      const cfY = (await menuRoom()({ added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }] })).room.items
      assert.equal(loc[0].status, 'review', rem)
      assert.equal(cfY[0].status, 'review', rem)
      assert.equal(isEdibleFridgeItem(loc[0], '2026-12-31'), false, rem)
      const man = readFridgeText(`牛奶1盒，${rem}`)
      assert.deepEqual(man.map(i => i.name), ['牛奶'], `${rem}: ${JSON.stringify(man)}`)
      assert.equal(man[0].status, 'review', rem)
    }
  } finally {
    Date.now = origNow26
  }
})

test('audit v3.4 R27 all 7 frontend & CloudFunction fixes (一点/有时/皮肤过敏, 耗子药, 七天水浸增量持久化, 已泡发木耳名称, 过期+建议保事实, 趁热/照喝不误/可做蛋糕, 冒号相对过期日)', async () => {
  const { parseTasteAvoidText, hasToxicChem } = require('../miniprogram/utils/onboarding')
  const { isDishAllowedByOptions, generatePlan } = require('../miniprogram/utils/meal-planner')
  const { mergeLocalFridgeItems, applyAgentDeltaQueue, scrubFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay, readFridgeText } = require('../miniprogram/utils/fridge')
  const { chatDiet, cardFitsDiet } = require('../miniprogram/agent/helper')
  const rooms = require('../miniprogram/utils/room-client')

  // F-P0-01: 我只要吃一点花生就过敏 / 我吃花生有时会过敏 / 我吃花生后皮肤过敏
  const badP = { title: '花生酱拌面', ingredients: [{ name: '花生酱' }] }
  for (const ph of ['我只要吃一点花生就过敏', '我吃花生有时会过敏', '我吃花生后皮肤过敏']) {
    const p = parseTasteAvoidText(ph)
    assert.deepEqual(p.avoidKeywords, ['花生'], `${ph}: ${JSON.stringify(p.avoidKeywords)}`)
    const cd = chatDiet(ph)
    assert.equal(cd.uncertain, false, `${ph}: ${JSON.stringify(cd)}`)
    assert.equal(isDishAllowedByOptions(badP, p), false, ph)
    for (const ct of ['add_dishes', 'replace_planned_dishes', 'save_recipes']) {
      assert.equal(cardFitsDiet(ct, ct === 'save_recipes' ? { recipes: [badP] } : { dishes: [badP] }, p), false, `${ph}:${ct}`)
    }
    const wk = generatePlan({ mode: 'weekly', seed: 11, tasteAvoidText: ph, avoidKeywords: p.avoidKeywords })
    assert.ok(wk.flatMap(d => d.dishes || []).every(d => !/花生|宫保/.test(JSON.stringify(d))), ph)
  }

  // F-P0-02: 耗子药 blocked across all paths
  assert.equal(hasToxicChem('耗子药'), true)
  const ratLoc = rooms.applyFridgeChange([], { added: [{ name: '耗子药', amount: 1, unit: '包', storedDate: '2026-12-31' }] })[0]
  const ratCf = (await menuRoom()({ added: [{ name: '耗子药', amount: 1, unit: '包', storedDate: '2026-12-31' }] })).room.items[0]
  assert.equal(ratLoc.kind, '生活用品')
  assert.equal(ratCf.kind, '生活用品')
  assert.equal(isEdibleFridgeItem(ratLoc, '2026-12-31'), false)
  assert.equal(isDishAllowedByOptions({ title: '拌菜', ingredients: [{ name: '耗子药' }] }, {}), false)

  const origNow27 = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    // F-P1-01: 7-day hydrated wood-ear persists status=review & survives incremental add of 木耳2份!
    for (const rem of ['水里头', '水里边', '水里头放了七天']) {
      const base = [{ name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-24', expiryDate: '2027-05-01', expirySource: 'printed', category: '粮油', remark: rem }]
      const m1 = rooms.applyFridgeChange([], { added: base })
      assert.equal(m1[0].status, 'review', rem)
      const m2 = rooms.applyFridgeChange(m1, { added: [{ name: '木耳', amount: 2, unit: '份', storedDate: '2026-12-31' }] })
      assert.equal(m2[0].status, 'review', rem)
      assert.equal(m2[0].storedDate, '2026-12-24', rem)
      assert.equal(isEdibleFridgeItem(m2[0], '2026-12-31'), false, rem)
      const locM = mergeLocalFridgeItems(m1, [{ name: '木耳', amount: 2, unit: '份', storedDate: '2026-12-31' }], [], '2026-12-31')
      assert.equal(locM[0].status, 'review', rem)
      assert.equal(locM[0].storedDate, '2026-12-24', rem)
    }

    // F-P1-02: 已泡发木耳 / 泡发木耳 in name with empty remark & future 2027-05-01 expiry!
    for (const nm of ['已泡发木耳', '泡发木耳']) {
      const row = { name: nm, amount: 1, unit: '份', storedDate: '2026-12-24', expiryDate: '2027-05-01', expirySource: 'printed', category: '粮油', remark: '' }
      assert.equal(isEdibleFridgeItem(row, '2026-12-31'), false, nm)
      assert.equal(inventoryDisplay([row], '2026-12-31')[0].status, 'review', nm)
      const cfN = (await menuRoom()({ added: [row] })).room.items[0]
      assert.equal(cfN.status, 'review', nm)
    }

    // F-P1-03: Manual input preserves spoilage fact when dropping unsafe advice/question!
    for (const txt of ['牛奶1盒，过期了还能喝吗？', '牛奶1盒，过期了但可以给孩子喝。', '牛奶1盒，过期了！请给孩子喝。']) {
      const rows = readFridgeText(txt)
      assert.deepEqual(rows.map(i => i.name), ['牛奶'], `${txt}: ${JSON.stringify(rows)}`)
      assert.equal(rows[0].status, 'review', `${txt}: ${JSON.stringify(rows)}`)
    }

    // F-P1-04: 趁热喝了吧 / 照喝不误 / 可做蛋糕 scrubbed & never turned into food items!
    const adv27 = [
      ['牛奶过期了，趁热喝了吧。', '趁热喝'],
      ['牛奶过期了，照喝不误。', '照喝不误'],
      ['牛奶过期了，可做蛋糕。', '可做蛋糕']
    ]
    let loc27 = { fridgeItems: [] }
    applyAgentDeltaQueue(
      [{ type: 'update_fridge', actionId: 'act_r27_adv', added: adv27.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })), removed: [] }],
      { local: loc27, todayKey: '2026-12-31', saveLocal: ch => { loc27 = { ...loc27, ...ch }; return true } }
    )
    const cf27 = (await menuRoom()({ added: adv27.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })) })).room.items
    const sc27 = scrubFridgeItems(adv27.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })), '2026-12-31')
    for (let i = 0; i < adv27.length; i++) {
      for (const it of [loc27.fridgeItems[i], cf27[i], sc27.items[i]]) {
        assert.equal(it.status, 'review', adv27[i][0])
        assert.ok(!it.remark.includes(adv27[i][1]), JSON.stringify(it))
      }
      const man = readFridgeText(adv27[i][0])
      assert.deepEqual(man.map(x => x.name), ['牛奶'], adv27[i][0])
      assert.equal(man[0].status, 'review', adv27[i][0])
    }

    // F-P1-05: Colon-only relative expiry dates 保质期：昨天 / 有效期：昨天 / 到期日：昨天
    for (const rem of ['保质期：昨天', '有效期：昨天', '到期日：昨天']) {
      const r1 = rooms.applyFridgeChange([], { added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }] })
      const c1 = (await menuRoom()({ added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }] })).room.items
      assert.equal(r1[0].status, 'review', rem)
      assert.equal(c1[0].status, 'review', rem)
      const man = readFridgeText(`牛奶1盒，${rem}`)
      assert.deepEqual(man.map(x => x.name), ['牛奶'], `${rem}: ${JSON.stringify(man)}`)
      assert.equal(man[0].status, 'review', rem)
    }
  } finally {
    Date.now = origNow27
  }
})





test('audit v3.4 R28 all 7 frontend & CloudFunction fixes (一点儿/点/偶尔/皮肤会过敏, 敌鼠钠盐/溴鼠灵/灭害灵/甲拌磷, 云函数/全路径泡发木耳库龄, 过期疑问句, 大胆喝/当早餐/马上喝, 备注保存落盘清洗, 保质期至：昨天/昨天到期)', async () => {
  const { parseTasteAvoidText, hasToxicChem } = require('../miniprogram/utils/onboarding')
  const { isDishAllowedByOptions, generatePlan } = require('../miniprogram/utils/meal-planner')
  const { mergeLocalFridgeItems, applyAgentDeltaQueue, scrubFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem, inventoryDisplay, readFridgeText } = require('../miniprogram/utils/fridge')
  const { chatDiet, cardFitsDiet } = require('../miniprogram/agent/helper')
  const rooms = require('../miniprogram/utils/room-client')

  // F-P0-01: 我只要吃一点儿花生就过敏 / 我吃点花生就过敏 / 我吃花生偶尔会过敏 / 我吃花生后皮肤会过敏
  const badP28 = { title: '花生酱拌面', ingredients: [{ name: '花生酱' }] }
  for (const ph of ['我只要吃一点儿花生就过敏', '我吃点花生就过敏', '我吃花生偶尔会过敏', '我吃花生后皮肤会过敏']) {
    const p = parseTasteAvoidText(ph)
    assert.deepEqual(p.avoidKeywords, ['花生'], `${ph}: ${JSON.stringify(p.avoidKeywords)}`)
    const cd = chatDiet(ph)
    assert.equal(cd.uncertain, false, `${ph}: ${JSON.stringify(cd)}`)
    assert.equal(isDishAllowedByOptions(badP28, p), false, ph)
    for (const ct of ['add_dishes', 'replace_planned_dishes', 'save_recipes']) {
      assert.equal(cardFitsDiet(ct, ct === 'save_recipes' ? { recipes: [badP28] } : { dishes: [badP28] }, p), false, `${ph}:${ct}`)
    }
    const wk = generatePlan({ mode: 'weekly', seed: 11, tasteAvoidText: ph, avoidKeywords: p.avoidKeywords })
    assert.ok(wk.flatMap(d => d.dishes || []).every(d => !/花生|宫保/.test(JSON.stringify(d))), ph)
  }

  // F-P0-02: 敌鼠钠盐 / 溴鼠灵 / 灭害灵 / 甲拌磷 blocked across all paths
  for (const chem of ['敌鼠钠盐', '溴鼠灵', '灭害灵', '甲拌磷']) {
    assert.equal(hasToxicChem(chem), true, chem)
    const locC = rooms.applyFridgeChange([], { added: [{ name: chem, amount: 1, unit: '包', storedDate: '2026-12-31' }] })[0]
    const cfC = (await menuRoom()({ added: [{ name: chem, amount: 1, unit: '包', storedDate: '2026-12-31' }] })).room.items[0]
    assert.equal(locC.kind, '生活用品', chem)
    assert.equal(cfC.kind, '生活用品', chem)
    assert.equal(isEdibleFridgeItem(locC, '2026-12-31'), false, chem)
    assert.equal(isDishAllowedByOptions({ title: '拌菜', ingredients: [{ name: chem }] }, {}), false, chem)
  }

  const origNow28 = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    // F-P1-01: Incremental add (on 12-31 OR intermediate 12-28!) preserves hydrated storedDate 2026-12-24 in CF, local, AND room!
    for (const rem of ['水里头', '水里边', '水里头放了七天']) {
      const seed = [{ name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-24', expiryDate: '2027-05-01', expirySource: 'printed', category: '粮油', remark: rem }]
      const cfH = menuRoom()
      await cfH({ added: seed })
      const cfInc = (await cfH({ added: [{ name: '木耳', amount: 2, unit: '份', storedDate: '2026-12-31' }] })).room.items[0]
      assert.equal(cfInc.storedDate, '2026-12-24', `cf31:${rem}`)
      assert.equal(cfInc.status, 'review', `cf31:${rem}`)
      // Mid-week 12-28 increment without freshBatch must keep 12-24 so on 12-31 it is review & inedible!
      Date.now = () => Date.parse('2026-12-28T04:00:00Z')
      const cfMid = menuRoom()
      await cfMid({ added: seed })
      const cfMidRes = (await cfMid({ added: [{ name: '木耳', amount: 2, unit: '份', storedDate: '2026-12-28' }] })).room.items[0]
      const locMid = mergeLocalFridgeItems(seed, [{ name: '木耳', amount: 2, unit: '份', storedDate: '2026-12-28' }], [], '2026-12-28')
      const rmMid = rooms.applyFridgeChange(seed, { added: [{ name: '木耳', amount: 2, unit: '份', storedDate: '2026-12-28' }] })
      Date.now = () => Date.parse('2026-12-31T04:00:00Z')
      for (const it of [cfMidRes, locMid[0], rmMid[0]]) {
        assert.equal(it.storedDate, '2026-12-24', `mid:${rem}`)
        assert.equal(inventoryDisplay([it], '2026-12-31')[0].freshness, 'review', `mid:${rem}`)
        assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, `mid:${rem}`)
      }
    }

    // F-P1-02: Expired questions bind review to food item and emit ZERO fake items!
    for (const [txt, food] of [
      ['牛奶1盒，过期了能不能喝？', '牛奶'],
      ['牛奶1盒，过期了可不可以喝？', '牛奶'],
      ['鸡蛋1盒，过期了能不能吃？', '鸡蛋']
    ]) {
      const rows = readFridgeText(txt)
      assert.deepEqual(rows.map(x => x.name), [food], `${txt}: ${JSON.stringify(rows)}`)
      assert.equal(rows[0].status, 'review', `${txt}: ${JSON.stringify(rows)}`)
    }

    // F-P1-03 & F-P1-04: 大胆喝 / 给孩子当早餐 / 马上喝 AND R27 manual remarks scrubbed BEFORE persisting to storage!
    const adv28 = [
      ['牛奶过期了，可以大胆喝。', '大胆喝'],
      ['牛奶过期了，给孩子当早餐。', '当早餐'],
      ['牛奶过期了，马上喝。', '马上喝'],
      ['牛奶过期了，趁热喝了吧。', '趁热喝'],
      ['牛奶过期了，照喝不误。', '照喝不误'],
      ['牛奶过期了，可做蛋糕。', '可做蛋糕']
    ]
    let loc28 = { fridgeItems: [] }
    applyAgentDeltaQueue(
      [{ type: 'update_fridge', actionId: 'act_r28_adv', added: adv28.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })), removed: [] }],
      { local: loc28, todayKey: '2026-12-31', saveLocal: ch => { loc28 = { ...loc28, ...ch }; return true } }
    )
    const cf28 = (await menuRoom()({ added: adv28.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })) })).room.items
    const sc28 = scrubFridgeItems(adv28.map(([remark], i) => ({ name: `奶${i}`, amount: 1, unit: '盒', storedDate: '2026-12-31', remark })), '2026-12-31')
    for (let i = 0; i < adv28.length; i++) {
      const [remTxt, badSub] = adv28[i]
      // F-P1-04: room-client add & edit MUST scrub persisted remark itself (not only display)!
      const addedPersisted = rooms.applyFridgeChange([], { added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: remTxt }] })[0]
      const editedPersisted = rooms.applyFridgeChange([{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31' }], {
        updated: { originalName: '牛奶', item: { name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: remTxt } }
      })[0]
      for (const it of [loc28.fridgeItems[i], cf28[i], sc28.items[i], addedPersisted, editedPersisted]) {
        assert.equal(it.status, 'review', remTxt)
        assert.ok(!String(it.remark || '').includes(badSub), `${remTxt}: ${JSON.stringify(it)}`)
      }
      const man = readFridgeText(remTxt)
      assert.deepEqual(man.map(x => x.name), ['牛奶'], `${remTxt}: ${JSON.stringify(man)}`)
      assert.equal(man[0].status, 'review', remTxt)
    }

    // F-P1-05: 保质期至：昨天 / 保质期截止：昨天 / 有效期截至：昨天 / 保质期：昨天到期
    for (const rem of ['保质期至：昨天', '保质期截止：昨天', '有效期截至：昨天', '保质期：昨天到期']) {
      const r1 = rooms.applyFridgeChange([], { added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }] })
      const c1 = (await menuRoom()({ added: [{ name: '牛奶', amount: 1, unit: '盒', storedDate: '2026-12-31', remark: rem }] })).room.items
      assert.equal(r1[0].status, 'review', rem)
      assert.equal(c1[0].status, 'review', rem)
      assert.equal(isEdibleFridgeItem(r1[0], '2026-12-31'), false, rem)
      const man = readFridgeText(`牛奶1盒，${rem}`)
      assert.deepEqual(man.map(x => x.name), ['牛奶'], `${rem}: ${JSON.stringify(man)}`)
      assert.equal(man[0].status, 'review', rem)
    }
  } finally {
    Date.now = origNow28
  }
})

test('audit v3.4 R29 frontend P1 fix (7-day hydrated wood-ear action card preview & local delta queue scrub unsafe advice + mark review)', () => {
  const { summarizeActionCard, normalizeLocalAction, normalizeAgentFridgeItem, cleanAgentRemark } = require('../miniprogram/agent/helper')
  const origNow29 = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    const rawItem = { name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-24', remark: '水里头放了七天，给孩子当早餐' }
    const card = summarizeActionCard({
      id: 'act_r29_hyd', type: 'update_fridge', title: '记录木耳', summary: '记录木耳',
      payload: { added: [rawItem], removed_names: [] }
    })
    assert.ok(card && card.previewRows.length === 1)
    assert.ok(!card.previewRows[0].sub.includes('当早餐'), JSON.stringify(card.previewRows[0]))
    assert.ok(!cleanAgentRemark(rawItem.remark, rawItem, '2026-12-31').includes('当早餐'))
    const norm = normalizeAgentFridgeItem(rawItem, '2026-12-31')
    assert.equal(norm.status, 'review', JSON.stringify(norm))
    assert.ok(!norm.remark.includes('当早餐'), JSON.stringify(norm))
    const localAct = normalizeLocalAction(card, card.payload, '2026-12-31', '2026-12-31')
    assert.equal(localAct.added[0].status, 'review', JSON.stringify(localAct.added[0]))
    assert.ok(!localAct.added[0].remark.includes('当早餐'), JSON.stringify(localAct.added[0]))
  } finally {
    Date.now = origNow29
  }
})

test('audit v3.4 R30 frontend & CloudFunction P1 fix (same-day storedDate with explicit 7-day hydrated remark scrubbed & marked review across preview, delta queue, manual entry, planner, and CF)', async () => {
  const { summarizeActionCard, normalizeLocalAction, normalizeAgentFridgeItem } = require('../miniprogram/agent/helper')
  const { isEdibleFridgeItem, inventoryDisplay } = require('../miniprogram/utils/fridge')
  const { isHydratedStale, mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const rooms = require('../miniprogram/utils/room-client')
  const origNow30 = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    for (const [remTxt, badSub] of [
      ['水里头放了七天，给孩子当早餐', '当早餐'],
      ['泡了七天，可以直接凉拌', '凉拌']
    ]) {
      const sameDayItem = { name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-31', remark: remTxt }
      assert.equal(isHydratedStale(sameDayItem.name, sameDayItem.remark, sameDayItem.storedDate, '2026-12-31'), true, remTxt)
      assert.equal(isEdibleFridgeItem(sameDayItem, '2026-12-31'), false, remTxt)
      const disp = inventoryDisplay([sameDayItem], '2026-12-31')[0]
      assert.equal(disp.status, 'review', remTxt)
      assert.ok(!disp.remark.includes(badSub), JSON.stringify(disp))
      const card = summarizeActionCard({
        id: 'act_r30_hyd', type: 'update_fridge', title: '记录木耳', summary: '记录木耳',
        payload: { added: [sameDayItem], removed_names: [] }
      })
      assert.ok(!card.previewRows[0].sub.includes(badSub), JSON.stringify(card.previewRows[0]))
      const localAct = normalizeLocalAction(card, card.payload, '2026-12-31', '2026-12-31')
      assert.equal(localAct.added[0].status, 'review', remTxt)
      assert.ok(!localAct.added[0].remark.includes(badSub), JSON.stringify(localAct.added[0]))
      const locMerged = mergeLocalFridgeItems([], [sameDayItem], [], '2026-12-31')[0]
      const rmMerged = rooms.applyFridgeChange([], { added: [sameDayItem] })[0]
      const cfMerged = (await menuRoom()({ added: [sameDayItem] })).room.items[0]
      for (const it of [locMerged, rmMerged, cfMerged, normalizeAgentFridgeItem(sameDayItem, '2026-12-31')]) {
        assert.equal(it.status, 'review', remTxt)
        assert.ok(!String(it.remark || '').includes(badSub), JSON.stringify(it))
      }
    }
  } finally {
    Date.now = origNow30
  }
})

test('audit v3.4 R31 frontend & CloudFunction P1 fix (199-char existing remark merge/edit preserves new 7-day hydrated risk & scrubs 直接凉拌即可 / 一个星期)', async () => {
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const { isEdibleFridgeItem } = require('../miniprogram/utils/fridge')
  const rooms = require('../miniprogram/utils/room-client')
  const origNow31 = Date.now
  Date.now = () => Date.parse('2026-12-31T04:00:00Z')
  try {
    const longOld = '已泡发' + '冷藏'.repeat(98)
    const base = [{ name: '木耳', amount: 1, unit: '份', storedDate: '2026-12-31', remark: longOld }]
    for (const [remTxt, badSub] of [
      ['水里头放了七天，给孩子当早餐', '当早餐'],
      ['泡了一个星期，直接凉拌即可', '凉拌']
    ]) {
      const locAdd = mergeLocalFridgeItems(base, [{ name: '木耳', amount: 2, unit: '份', storedDate: '2026-12-31', remark: remTxt }], [], '2026-12-31')[0]
      const rmAdd = rooms.applyFridgeChange(base, { added: [{ name: '木耳', amount: 2, unit: '份', storedDate: '2026-12-31', remark: remTxt }] })[0]
      const rmEdit = rooms.applyFridgeChange(base, { updated: { originalName: '木耳', item: { name: '木耳', amount: 2, unit: '份', storedDate: '2026-12-31', remark: remTxt } } })[0]
      const cfAdd = menuRoom()
      await cfAdd({ added: base })
      const cfAddRes = (await cfAdd({ added: [{ name: '木耳', amount: 2, unit: '份', storedDate: '2026-12-31', remark: remTxt }] })).room.items[0]
      for (const it of [locAdd, rmAdd, rmEdit, cfAddRes]) {
        assert.equal(it.status, 'review', remTxt)
        assert.equal(isEdibleFridgeItem(it, '2026-12-31'), false, remTxt)
        assert.ok(!String(it.remark || '').includes(badSub), JSON.stringify(it))
      }
    }
  } finally {
    Date.now = origNow31
  }
})
