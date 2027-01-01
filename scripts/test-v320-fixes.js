const test = require('node:test')
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const { computeBox, renderCropJpeg } = require('../miniprogram/dishmodel/crop-box')
const media = require('../miniprogram/utils/media-sync')
const api = require('../miniprogram/utils/backend-client')
const rooms = require('../miniprogram/utils/room-client')
const { fullstackControls } = require('../miniprogram/agent/fullstack-controls')
const { analyzeText } = require('../miniprogram/utils/ingredients')
const { isEdibleFridgeItem } = require('../miniprogram/utils/fridge')
const { applyAgentDeltaQueue, getSessionEpoch, bumpSessionEpoch } = require('../miniprogram/utils/agent-delta')

function definition(path) {
  let page
  global.Page = value => { page = value }
  try { require(path) } finally { delete global.Page }
  return page
}
const home = definition('../miniprogram/pages/index/index')
const agent = definition('../miniprogram/agent/index')
const template = name => readFileSync(require.resolve('../miniprogram/pages/index/' + name + '.wxml'), 'utf8')
const event = dataset => ({ currentTarget: { dataset } })
const flush = () => new Promise(resolve => setImmediate(resolve))
const original = 'wxfile://tmp_original.jpg'
const jpeg = 'data:image/jpeg;base64,/9j/AAAA'

function deferred() {
  let resolve, reject
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail })
  return { promise, resolve, reject }
}

function setData(patch, done) {
  for (const [key, value] of Object.entries(patch)) {
    const keys = key.replace(/\[(\d+)\]/g, '.$1').split('.')
    const last = keys.pop()
    keys.reduce((obj, k) => obj[k], this.data)[last] = value
  }
  done?.()
}

function setup(t, target = 'fridge') {
  const storage = new Map()
  const files = { unlink: t.mock.fn(), saveFile: t.mock.fn() }
  global.wx = {
    getStorageSync: key => storage.get(key),
    setStorageSync: (key, value) => storage.set(key, value),
    getFileSystemManager: () => files, showToast: t.mock.fn(), chooseMedia: t.mock.fn()
  }
  const p = {
    ...home, active: true, fridgeScope: {}, storageKey: 'test', editorRoomCode: '',
    local: { dishes: [], dayMenus: {}, fridgeItems: [] },
    data: { ...structuredClone(home.data), editor: true, editorTarget: target, editorMode: 'camera',
      backendConfigured: false, signedIn: true, fridgeStatus: 'ready' },
    setData, startPolling() {}, stopPolling() {}, syncShoppingView() {}
  }
  t.after(() => {
    p.releaseCapture()
    delete global.wx
    delete global.getCurrentPages
  })
  return { p, files, storage }
}

function chef(t, context = {}) {
  const { p } = setup(t)
  global.getCurrentPages = () => [p]
  const a = { ...agent, data: structuredClone(agent.data), setData }
  const raw = { storageKey: p.storageKey, sessionEpoch: getSessionEpoch(), ...context }
  a.applyContext(raw)
  return { p, a, raw }
}

function closeTo(actual, expected) {
  assert.ok(Math.abs(actual - expected) < 1e-8, actual + ' ≠ ' + expected)
}

for (const [mode, percent] of [['tight', 36], ['normal', 56], ['wide', 78]]) {
  test('aspectFit maps the ' + mode + ' overlay back to the source in both orientations', () => {
    for (const [width, height] of [[1000, 500], [500, 1000]]) {
      const { source: [x, y, w, h], overlay } = computeBox(width, height, 400, 400, 208, 192, mode)
      closeTo(w, width * percent / 100)
      closeTo(h, height * percent / 100)
      closeTo(w / h, width / height)
      closeTo(x + w / 2, width / 2 + 20)
      closeTo(y + h / 2, height / 2 - 20)
      closeTo(overlay.width, w / 10)
      closeTo(overlay.height, h / 10)
      closeTo(overlay.left + overlay.width / 2, 52)
      closeTo(overlay.top + overlay.height / 2, 48)
      for (const edge of [0, 1]) {
        const at = edge * 400
        const box = computeBox(width, height, 400, 400, at, at, mode)
        closeTo(box.source[0], edge * (width - w))
        closeTo(box.source[1], edge * (height - h))
        closeTo(box.overlay.left + edge * box.overlay.width, width === 500 ? 25 + 50 * edge : 100 * edge)
        closeTo(box.overlay.top + edge * box.overlay.height, height === 500 ? 25 + 50 * edge : 100 * edge)
      }
    }
  })
}

test('invalid dimensions and out-of-image crops never produce JPEGs', async t => {
  setup(t)
  for (const bad of [0, -1, NaN, Infinity]) {
    assert.equal(computeBox(800, bad, 200, 200), null)
    assert.equal(computeBox(800, 400, bad, 200), null)
  }
  assert.deepEqual(computeBox(800, 400, 300, 200, NaN, Infinity), computeBox(800, 400, 300, 200, 150, 100))
  const drawImage = t.mock.fn()
  wx.createOffscreenCanvas = () => ({
    createImage: () => ({ width: 800, height: 400, set src(value) { this.onload() } }),
    getContext: () => ({ drawImage }), toDataURL: () => jpeg
  })
  for (const box of [[-1, 0, 100, 100], [700, 20, 101, 200], [0, 0, 0, 1], [0, 0, 1, NaN]]) {
    assert.equal(await renderCropJpeg(original, box), '')
  }
  assert.equal(drawImage.mock.callCount(), 0)
})

for (const target of ['fridge', 'recipes']) test(target + ' frozen frame expires at 3500ms and native capture remains available', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { p } = setup(t, target)
  const encoder = deferred()
  const deferredEncode = t.mock.fn(() => encoder.promise)
  const ready = t.mock.method(p, 'onCameraReady')
  const takePhoto = t.mock.fn()
  wx.createCameraContext = () => ({ takePhoto })
  const encoding = p.captureFrame({ deferredEncode, sticker: 'preview.png', match: { name: '豆腐' } }, Date.now())
  t.mock.timers.tick(0)
  assert.equal(deferredEncode.mock.callCount(), 1)
  t.mock.timers.tick(3499)
  await flush()
  assert.equal(p.data.photoEncoding, true)
  assert.equal(ready.mock.callCount(), 0)
  t.mock.timers.tick(1)
  assert.equal(await encoding, '')
  assert.equal(p._freezeDisabled, true)
  assert.equal(p.data.photoEncoding, false)
  assert.equal(p.data.framePhoto, false)
  assert.equal(p.data.localSticker, '')
  assert.equal(p.data.hasOriginal, false)
  assert.match(p.data[target === 'fridge' ? 'fridgeMessage' : 'editorMessage'], /编码失败.*重拍/)
  assert.match(template('index'), /camera-feedback[^>]*>\s*{{fridgeMessage \|\| editorMessage}}/)
  assert.equal(ready.mock.callCount(), 1)
  p.captureWithCamera()
  assert.equal(takePhoto.mock.callCount(), 1)
  encoder.resolve(jpeg)
  await flush()
  assert.equal(p.captureDraft.path, '')
  assert.equal(p.data.shutterPending, true)
})

test('lost picker callback unlocks 2000ms after show and cannot disturb the next picker', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { p, files } = setup(t)
  const ready = t.mock.method(p, 'onCameraReady')
  p.chooseFromAlbum()
  const first = p.captureSelection
  const picker = wx.chooseMedia.mock.calls[0].arguments[0]
  p.onHide()
  t.mock.timers.tick(10000)
  assert.equal(p.captureSelection, first)
  p.onShow()
  t.mock.timers.tick(1999)
  assert.equal(p.captureSelection, first)
  assert.equal(ready.mock.callCount(), 0)
  t.mock.timers.tick(1)
  assert.equal(p.captureSelection, null)
  assert.match(p.data.fridgeMessage, /未收到照片/)
  assert.equal(ready.mock.callCount(), 1)
  p.chooseFromAlbum()
  const next = p.captureSelection
  assert.ok(next && next !== first)
  picker.success({ tempFiles: [{ tempFilePath: original }] })
  picker.fail({ errMsg: 'cancel' })
  await flush()
  assert.equal(p.captureSelection, next)
  assert.deepEqual(files.unlink.mock.calls.map(c => c.arguments[0].filePath), [original])
  assert.equal(p.data.fridgePhoto, '')
})

test('duplicate shutter and late camera errors cannot replace or delete the picker photo', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { p, files } = setup(t)
  const takePhoto = t.mock.fn()
  const scan = t.mock.method(p, 'scanLocalPhoto', async () => {})
  wx.createCameraContext = () => ({ takePhoto })
  p.captureWithCamera()
  p.captureWithCamera()
  assert.equal(takePhoto.mock.callCount(), 1)
  t.mock.timers.tick(3200)
  const selection = p.captureSelection
  assert.equal(selection.inlineCamera, false)
  p.onCameraError()
  p.captureWithCamera()
  assert.equal(p.captureSelection, selection)
  assert.equal(wx.chooseMedia.mock.callCount(), 1)
  const picker = wx.chooseMedia.mock.calls[0].arguments[0]
  p.onHide()
  p.onShow()
  picker.success({ tempFiles: [{ tempFilePath: original }] })
  p.onCameraError()
  p.captureWithCamera()
  takePhoto.mock.calls[0].arguments[0].success({ tempImagePath: original })
  picker.success({ tempFiles: [{ tempFilePath: original }] })
  t.mock.timers.tick(2001)
  await flush()
  assert.equal(p.captureSelection, null)
  assert.equal(p.data.fridgeMessage, '')
  assert.equal(p.captureDraft.path, original)
  assert.equal(p.data.fridgePhoto, original)
  assert.equal(wx.chooseMedia.mock.callCount(), 1)
  assert.equal(scan.mock.callCount(), 1)
  assert.equal(files.unlink.mock.callCount(), 0)
})

test('saveFile times out at 6000ms and a late success cannot settle a retry', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { files } = setup(t)
  let settled = false
  const saving = media.savePhoto(original, false).finally(() => { settled = true })
  const failed = assert.rejects(saving, /无法保存照片/)
  await flush()
  assert.equal(files.saveFile.mock.callCount(), 1)
  t.mock.timers.tick(5999)
  await flush()
  assert.equal(settled, false)
  t.mock.timers.tick(1)
  await failed
  const retry = media.savePhoto(original, false)
  await flush()
  files.saveFile.mock.calls[0].arguments[0].success({ savedFilePath: 'old.jpg' })
  files.saveFile.mock.calls[1].arguments[0].success({ savedFilePath: 'new.jpg' })
  assert.equal(await retry, 'new.jpg')
})

test('visible selection moves and resizes without cropping, then reselects from the original and restores the prior view', async t => {
  const { p, files } = setup(t)
  const drawImage = t.mock.fn()
  const sources = []
  wx.createOffscreenCanvas = () => ({
    createImage: () => ({ width: 2000, height: 1000, set src(value) { sources.push(value); this.onload() } }),
    getContext: () => ({ drawImage }), toDataURL: () => jpeg
  })
  p.createSelectorQuery = () => ({
    select() { return this },
    boundingClientRect(cb) { cb({ left: 30, top: 20, width: 400, height: 400 }); return this },
    exec() {}
  })
  p.captureDraft = { path: original }
  p.data.fridgePhoto = original
  const scan = t.mock.method(p, 'scanLocalPhoto', async () => {})
  const commit = t.mock.method(p, 'commitCrop')
  p.chooseDishArea()
  const load = { ...event({ capture: p.data.captureTime }), detail: { width: 2000, height: 1000 } }
  await p.onFocusLoaded(load)
  assert.equal(p.data.focusMode, 'normal')
  closeTo(p.data.focusBox.left, 22)
  await p.focusDish({ changedTouches: [{ clientX: 310, clientY: 220 }] })
  closeTo(p.data.focusBox.left, 42)
  for (const [mode, width] of [['tight', 36], ['wide', 78], ['normal', 56], ['tight', 36]]) {
    await p.toggleFocusTight()
    assert.equal(p.data.focusMode, mode)
    closeTo(p.data.focusBox.width, width)
    closeTo(p.data.focusBox.height, width / 2)
  }
  assert.equal(p.data.tablePhoto, true)
  assert.equal(p.data.fridgePhoto, original)
  assert.equal(drawImage.mock.callCount(), 0)
  assert.equal(commit.mock.callCount(), 0)
  assert.equal(scan.mock.callCount(), 0)
  await p.cutoutFocusedDish()
  assert.deepEqual(sources, [original])
  assert.deepEqual(drawImage.mock.calls[0].arguments.slice(1), [1040, 320, 720, 360, 0, 0, 640, 320])
  assert.deepEqual(commit.mock.calls.map(c => c.arguments), [[jpeg]])
  assert.deepEqual(scan.mock.calls.map(c => c.arguments[0]), [jpeg])
  assert.equal(p.captureDraft.origPath, original)
  assert.equal(p.captureDraft.path, jpeg)
  assert.equal(p.data.tablePhoto, false)
  assert.equal(p.data.cropped, true)
  const view = {
    fridgePhoto: jpeg, localSticker: 'sticker.png', stickerHasShadow: true,
    subject: { name: '苹果' }, fridgeCandidates: [{ name: '苹果', amount: '2' }],
    fridgeAlternatives: ['番茄'], photoTiming: '已识别', captureTime: p.data.captureTime
  }
  Object.assign(p.data, structuredClone(view))
  p.chooseDishArea()
  assert.equal(p.data.fridgePhoto, original)
  assert.equal(p.data.localSticker, '')
  assert.deepEqual(p.data.fridgeCandidates, [])
  await p.onFocusLoaded(load)
  assert.equal(p.data.focusBox, null, 'ignore load from the previous selection')
  p.cancelChooseArea()
  for (const [key, value] of Object.entries(view)) assert.deepEqual(p.data[key], value, key)
  assert.equal(p.captureDraft.origPath, original)
  assert.equal(p.captureDraft.path, jpeg)
  assert.equal(files.unlink.mock.callCount(), 0)
  p.releaseCapture()
  assert.deepEqual(files.unlink.mock.calls.map(c => c.arguments[0].filePath), [original])
})

test('health probe carries model, unlimited flag and version through to both settings views', async t => {
  const { storage } = setup(t)
  storage.set('wanfan_api_base_url', 'https://example.invalid')
  let body = { status: 'ok', llm_ready: true, llm_model: ' test-model ', llm_unlimited: true, version: ' 3.2.0 ' }
  wx.request = t.mock.fn(({ success }) => success({ statusCode: 200, data: body }))
  const controls = { ...fullstackControls, data: {}, setData }
  await controls.probeBackendHealth(true)
  assert.equal(wx.request.mock.calls[0].arguments[0].url, 'https://example.invalid/health')
  const health = controls.data.backendHealth
  assert.equal(health.ok, true)
  assert.equal(health.llmModel, 'test-model')
  assert.equal(health.llmUnlimited, true)
  assert.equal(health.version, '3.2.0')
  assert.equal(health.llmLabel, '在线 · test-model')
  assert.equal(health.recipesCount, null)
  assert.equal(health.cityCount, null)
  body = { status: 'ok', llm_ready: false, llm_unlimited: false, recipes_count: 0, city_count: 0 }
  await controls.probeBackendHealth(true)
  assert.equal(controls.data.backendHealth.llmLabel, '本地解析')
  assert.equal(controls.data.backendHealth.llmUnlimited, false)
  assert.equal(controls.data.backendHealth.recipesCount, 0)
  assert.equal(controls.data.backendHealth.cityCount, 0)
  const sheet = template('fullstack-sheets')
  for (const prefix of ['health', 'backendHealth']) {
    assert.ok(sheet.includes('{{' + prefix + '.llmLabel}}'))
    for (const key of ['recipesCount', 'cityCount']) {
      const field = prefix + '.' + key
      assert.ok(sheet.includes('{{' + field + " == null ? '—' : " + field + '}}'))
      assert.ok(!sheet.includes('{{' + field + '}}'))
    }
  }
  assert.doesNotMatch(sheet, /{{\s*null\s*}}|>\s*null\s*</)
})

test('unlimited AI budget remains ready with a null balance and zero daily limit', async t => {
  const { a } = chef(t)
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'agentStatus', async () => ({
    ready: true, model: 'test-model', budget_unlimited: true, remaining_usd: null,
    user_daily_limit: 0, user_daily_calls: 12
  }))
  await a.loadStatus()
  assert.equal(a.data.statusReady, true)
  assert.equal(a.data.statusText, 'OpenAI test-model · 不限额度')
  assert.equal(a._remainingUsd, null)
  assert.deepEqual(a.quotaPatch({ estimated_usd: 0.02 }), { statusReady: true, statusText: a.data.statusText })
})

test('AI status retry replenishes an exhausted balance and deducts concurrent spend once', async t => {
  const { a } = chef(t)
  t.mock.method(api, 'isConfigured', () => true)
  const status = deferred()
  const load = t.mock.method(api, 'agentStatus', () => status.promise)
  a.setData(a.quotaPatch({ remaining_usd: 0.5 }))
  a.setData(a.quotaPatch({ estimated_usd: 0.5 }))
  assert.equal(a.data.statusReady, false)
  assert.equal(a._remainingUsd, 0)
  a.retryStatus()
  a.retryStatus()
  assert.equal(load.mock.callCount(), 1)
  a.quotaPatch({ estimated_usd: 0.25 })
  a.quotaPatch({ estimated_usd: 1, cache_hit: true })
  status.resolve({ ready: true, models: { main: 'test-model' }, remaining_usd: 3, budget_unlimited: false })
  await flush()
  assert.equal(a.data.statusReady, true)
  assert.equal(a._remainingUsd, 2.75)
  assert.match(a.data.statusText, /test-model.*\$2\.75/)
})

for (const flag of [{ error_code: 'upstream_timeout' }, { retryable: true }]) {
  test('fallback ' + Object.keys(flag)[0] + ' is retryable and excludes the failed exchange from chat history', async t => {
    const { a } = chef(t)
    const history = a.chatHistory()
    const text = '今天做什么菜？'
    const send = t.mock.method(api, 'agentChat', async () => ({
      engine: 'openai', reply: '番茄炒蛋', meta: { model: 'test-model', latency_ms: 0 }
    }))
    send.mock.mockImplementationOnce(async () => ({
      engine: 'fallback', ...flag, reply: '服务繁忙', meta: { model: 'test-model', latency_ms: 0 }
    }))
    await a.sendTextMessage(text)
    const failure = a.data.messages.at(-1)
    assert.equal(failure.content, '服务繁忙')
    assert.equal(failure.isError, true)
    assert.equal(a.data.busy, false)
    assert.deepEqual(failure.retryPayload, { kind: 'chat', text, imagePath: '' })
    assert.doesNotMatch(failure.metaLabel || '', /0\.0s/)
    assert.deepEqual(a.chatHistory(), history)
    await a.retryMessage(event({ msgId: failure.id }))
    assert.equal(send.mock.callCount(), 2)
    assert.equal(send.mock.calls[1].arguments[0].message, text)
    assert.deepEqual(send.mock.calls[1].arguments[0].history, history)
    assert.equal(failure.retryPayload, null)
    assert.equal(a.data.messages.at(-1).metaLabel, 'test-model')
    assert.deepEqual(a.chatHistory(), [...history, { role: 'user', content: text }, { role: 'assistant', content: '番茄炒蛋' }])
  })
}

test('shared fridge cards acquire a missing revision only for the same member and never regress after confirmation', async t => {
  const { p, a, raw } = chef(t, { fridgeScope: 'room', roomCode: 'ROOM0001', selfId: 'member', fridgeRevision: null })
  p.fridgeRevision = 7
  p.data.room = { code: raw.roomCode, selfId: 'different', canEdit: true }
  a.applyContext(raw)
  assert.equal(a.ctx.fridgeRevision, null)
  a.refreshFridgeRevision()
  assert.equal(a.ctx.fridgeRevision, null)
  p.data.room.selfId = raw.selfId
  p.data.fridgeStatus = 'loading'
  const card = id => ({ id, type: 'update_fridge', payload: { added: [{ name: '鸡蛋' }] } })
  const first = a.appendMessage({ role: 'assistant', actions: [card('one')] })
  assert.equal(a.data.messages.at(-1).actions[0].expectedRevision, undefined)
  p.data.fridgeStatus = 'ready'
  let revision = 9
  const send = t.mock.method(api, 'agentApplyAction', async () => ({ ok: true, applied_to: 'room', fridge_revision: revision }))
  await a.confirmAction(event({ msgId: first, cardIdx: 0 }))
  assert.equal(send.mock.calls[0].arguments[0].room_code, raw.roomCode)
  assert.equal(send.mock.calls[0].arguments[0].payload.expectedRevision, 7)
  assert.equal(a.data.messages.at(-1).actions[0].applied, true)
  assert.equal(a.ctx.fridgeRevision, 9)
  revision = 8
  const second = a.appendMessage({ role: 'assistant', actions: [card('two')] })
  assert.equal(a.data.messages.at(-1).actions[0].expectedRevision, 9)
  await a.confirmAction(event({ msgId: second, cardIdx: 0 }))
  assert.equal(send.mock.calls[1].arguments[0].payload.expectedRevision, 9)
  assert.equal(a.ctx.fridgeRevision, 9)
  a.applyContext(raw)
  assert.equal(a.ctx.fridgeRevision, 7)
  p.data.fridgeStatus = 'loading'
  a.applyContext(raw)
  assert.equal(a.ctx.fridgeRevision, null)
  p.data.fridgeStatus = 'ready'
  a.appendMessage({ role: 'assistant', actions: [card('three')] })
  assert.equal(a.data.messages.at(-1).actions[0].expectedRevision, 7)
})

test('spoilage warnings override priority and exclude the item from meal planning', t => {
  const { p } = setup(t)
  const today = '2026-12-30'
  const item = { name: '五花肉', storedDate: '2026-12-29' }
  const display = remark => p.fridgeDateData(today, [{ ...item, remark }]).fridgeItems[0]
  assert.equal(display('冷藏').status, 'priority')
  for (const remark of ['疑似变质', '发霉了', '已过期', '不能吃']) {
    const row = display(remark)
    assert.equal(row.freshness, 'review')
    assert.equal(row.status, 'review')
    assert.equal(isEdibleFridgeItem(row, today), false)
    assert.equal(isEdibleFridgeItem({ ...item, remark }, today), false)
  }
})

for (const outcome of ['success', 'conflict', 'new session']) {
  test('queued deletes stay bound to the original menu after switching: ' + outcome, async t => {
    const { p } = setup(t)
    p.data.editor = false
    p.data.room = { code: 'ROOM0001', canEdit: true }
    p.data.fridgeItems = [{ name: '苹果' }, { name: '香蕉' }, { name: '牛奶' }]
    p.fridgeRevision = 4
    const first = deferred()
    const send = t.mock.method(rooms, 'changeFridge', async ({ expectedRevision }) => ({ revision: expectedRevision + 1, items: [] }))
    send.mock.mockImplementationOnce(() => first.promise)
    const removals = p.data.fridgeItems.map(({ name }) => p.removeFridgeItem(event({ name })))
    assert.equal(send.mock.callCount(), 1)
    assert.deepEqual(p.data.fridgeItems, [])
    p.fridgeScope = {}
    p.data.room = { code: 'ROOM0002', canEdit: true }
    p.fridgeRevision = 50
    p.data.fridgeItems = [{ name: '香蕉', amount: 2 }]
    if (outcome === 'new session') bumpSessionEpoch()
    if (outcome === 'conflict') first.reject(Object.assign(Error('conflict'), { code: 'FRIDGE_CONFLICT' }))
    else first.resolve({ revision: 8, items: [] })
    const results = await Promise.all(removals)
    const expected = [{ removed: '苹果', code: 'ROOM0001', expectedRevision: 4 }]
    if (outcome === 'success') expected.push(
      { removed: '香蕉', code: 'ROOM0001', expectedRevision: 8 },
      { removed: '牛奶', code: 'ROOM0001', expectedRevision: 9 }
    )
    assert.deepEqual(send.mock.calls.map(c => c.arguments[0]), expected)
    assert.deepEqual(results, [outcome !== 'conflict', outcome === 'success', outcome === 'success'])
    assert.equal(p.fridgeRevision, 50)
    assert.deepEqual(p.data.fridgeItems, [{ name: '香蕉', amount: 2 }])
  })
}

test('ingredient names keep nutritional prefixes and 包 is a quantity unit', () => {
  assert.deepEqual(analyzeText('无糖酸奶 1杯、无盐黄油 200克、娃娃菜 1包'), [
    { name: '无糖酸奶', amount: 1, unit: '杯' },
    { name: '无盐黄油', amount: 200, unit: '克' },
    { name: '娃娃菜', amount: 1, unit: '包' }
  ])
})

test('a same-title recipe delta updates content once without replacing local identity or photo', t => {
  const existing = { id: 'original', title: '拌面', photo: 'cover.jpg', notes: '原备注', ingredients: [{ name: '面条' }] }
  const recipe = { title: ' 拌面 ', ingredients: [{ name: '鸡蛋' }], steps: ['煮面'], remark: '少盐' }
  const entry = { type: 'save_recipes', actionId: 'update', recipes: [recipe, { title: '豆腐汤' }] }
  const saveLocal = t.mock.fn(() => true)
  const result = applyAgentDeltaQueue([entry, entry], { local: { dishes: [existing] }, saveLocal })
  assert.equal(saveLocal.mock.callCount(), 1)
  assert.deepEqual(saveLocal.mock.calls[0].arguments[0], {
    dishes: [{ ...existing, ingredients: recipe.ingredients, steps: recipe.steps, remark: recipe.remark }, { title: '豆腐汤' }],
    appliedAgentActions: ['update']
  })
  assert.deepEqual(existing.ingredients, [{ name: '面条' }])
  assert.equal(result.dishesChanged, true)
  assert.deepEqual(result.remaining, [])
})

for (const target of ['menu', 'recipes', 'fridge']) {
  test(target + ' cold start blocks local writes until the restored default menu can be shown', async t => {
    const { p } = setup(t, target)
    const lookup = deferred()
    t.mock.method(rooms, 'getOwnedMenu', () => lookup.promise)
    const save = t.mock.method(p, 'saveLocal', () => true)
    const persist = t.mock.method(p, 'persistFridgeCapture', async () => {})
    p.data.editor = false
    const restoring = p.restoreRoom('')
    assert.ok(p._roomRestoring)
    Object.assign(p.data, { editor: true, editorMode: 'text', fridgeText: '苹果', draft: { ...p.data.draft, title: '拌面' } })
    const submit = () => target === 'fridge' ? p.saveFridgeCapture() : p.saveDish()
    const message = target === 'fridge' ? 'fridgeMessage' : 'editorMessage'
    await submit()
    assert.match(p.data[message], /同步/)
    assert.equal(save.mock.callCount(), 0)
    assert.equal(persist.mock.callCount(), 0)
    const room = { code: 'ROOM0001', canEdit: true }
    lookup.resolve(room)
    await restoring
    assert.equal(p._roomRestoring, null)
    assert.equal(p._pendingOwnedRoom.room, room)
    await submit()
    assert.match(p.data[message], /默认菜单/)
    assert.equal(save.mock.callCount(), 0)
    assert.equal(persist.mock.callCount(), 0)
    assert.equal(p.data.draft.title, '拌面')
    assert.equal(p.data.fridgeText, '苹果')
    const apply = t.mock.method(p, 'applyRoom', () => true)
    t.mock.method(p, 'rememberRoom', () => {})
    p.data.editor = false
    assert.equal(p.consumeSnapshot(), true)
    assert.deepEqual(apply.mock.calls.map(c => c.arguments[0]), [room])
    assert.equal(p._pendingOwnedRoom, null)
  })
}

test('audit fixes: throttled frame detects scene change, sync slow encode disables freeze, empty AI recipe preserves fields, and cold-start failure blocks local write', async t => {
  // 1. Same-title recipe with empty ingredients/notes/remark must not wipe existing fields.
  const existing = { id: 'r1', title: '番茄炒蛋', ingredients: [{ name: '番茄' }], steps: ['炒'], notes: '少糖', remark: '家常' }
  const saveLocal = t.mock.fn(() => true)
  applyAgentDeltaQueue([{
    type: 'save_recipes', actionId: 'empty-fields',
    recipes: [{ title: '番茄炒蛋', ingredients: [], steps: [], notes: '', remark: '   ' }]
  }], { local: { dishes: [existing] }, saveLocal })
  assert.deepEqual(saveLocal.mock.calls[0].arguments[0].dishes[0], existing)

  // 2. Synchronous deferredEncode blocking >= 3500ms triggers failPhotoEncoding and sets _freezeDisabled.
  const { p } = setup(t, 'fridge')
  let now = 10000
  t.mock.method(Date, 'now', () => now)
  const encoding = p.captureFrame({
    deferredEncode: () => { now += 3600; return jpeg },
    sticker: 'preview.png'
  }, now)
  assert.equal(await encoding, '')
  assert.equal(p._freezeDisabled, true)
  assert.equal(p.data.photoEncoding, false)
  assert.match(p.data.fridgeMessage, /编码失败/)

  // 3. Cold-start getOwnedMenu failure blocks unintended local saves and retries recovery.
  const { p: p2 } = setup(t, 'menu')
  let calls = 0
  t.mock.method(rooms, 'getOwnedMenu', async () => {
    calls++
    if (calls === 1) throw new Error('network down')
    return { code: 'ROOM0002', canEdit: true }
  })
  const save2 = t.mock.method(p2, 'saveLocal', () => true)
  p2.data.editor = false
  await p2.restoreRoom('')
  assert.ok(p2._ownedRoomFailed)
  Object.assign(p2.data, { editor: true, editorMode: 'text', draft: { ...p2.data.draft, title: '清炒时蔬' } })
  await p2.saveDish()
  assert.equal(save2.mock.callCount(), 0)
  assert.match(p2.data.editorMessage, /暂未同步成功/)

  // 4. Stale camera binderror with older generation cannot cancel a newer inline capture.
  const { p: p3 } = setup(t, 'fridge')
  p3.data.cameraGen = 2
  p3.captureSelection = { inlineCamera: true, started: Date.now() }
  p3.onCameraError({ currentTarget: { dataset: { gen: 1 } } })
  assert.ok(p3.captureSelection)
  assert.equal(p3.data.cameraDenied, false)

  // 5. Agent status retry failure at zero balance must not remain stuck on reconnecting text.
  const { a } = chef(t)
  a._remainingUsd = 0
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'agentStatus', async () => { throw new Error('timeout') })
  await a.loadStatus({ retry: true })
  assert.equal(a.data.statusReady, false)
  assert.doesNotMatch(a.data.statusText, /正在重新连接/)
})

test('audit fix: throttled onCameraFrame never drops a sudden scene change before stable', t => {
  const { p } = setup(t, 'fridge')
  const frames = []
  let onFrame
  let now = 1000
  const makeFrame = val => {
    const data = new Uint8Array(16 * 16 * 4)
    for (let i = 0; i < data.length; i += 4) { data[i] = val; data[i + 1] = val; data[i + 2] = val; data[i + 3] = 255 }
    return { width: 16, height: 16, data }
  }
  const scene = {
    tracking: () => ({ current: () => null, frame: f => frames.push(f.data[0]), stop() {} })
  }
  const mod = { exports: {} }
  const review = require('../miniprogram/utils/photo-review')
  require('node:vm').runInNewContext(
    readFileSync(require.resolve('../miniprogram/utils/camera-preview'), 'utf8'),
    {
      module: mod, Date: { now: () => now },
      wx: { createCameraContext: () => ({ onCameraFrame: cb => { onFrame = cb; return { start() {}, stop() {} } } }) },
      require(id, ready) { return id === './photo-review' ? review : ready(scene) }
    }
  )
  Object.assign(p, mod.exports.cameraPreview)
  p.onCameraReady()
  assert.equal(typeof onFrame, 'function')
  onFrame(makeFrame(42))
  now += 130
  onFrame(makeFrame(42))
  now += 60 // throttled (< 110ms) with identical pixels -> skipped
  onFrame(makeFrame(42))
  assert.deepEqual(frames, [42, 42])
  now += 20 // still throttled (< 110ms), but scene changed drastically 42 -> 235 -> MUST be delivered!
  onFrame(makeFrame(235))
  assert.deepEqual(frames, [42, 42, 235])
})

test('audit fixes: tap-before-load preserves focus point and cancelChooseArea resumes interrupted scan', async t => {
  const { p } = setup(t, 'fridge')
  let failInfo
  wx.getImageInfo = ({ fail }) => { failInfo = fail }
  p.createSelectorQuery = () => ({
    select: () => ({ boundingClientRect: cb => ({ exec: () => cb({ left: 0, top: 0, width: 200, height: 200 }) }) })
  })
  p.captureDraft = { path: original, origPath: original, started: 1, ready: 1, table: false }
  p.data.fridgePhoto = original
  p.data.processingPhoto = true
  const resumed = t.mock.method(p, 'scanLocalPhoto', async () => {})
  p.chooseDishArea()
  assert.equal(p.captureDraft.hadPendingScan, true)
  // Tap before bindload while getImageInfo is still pending
  const tapTask = p.focusDish({ detail: { x: 160, y: 40 } })
  await flush()
  assert.equal(typeof failInfo, 'function')
  // Now bindload arrives before getImageInfo resolves
  await p.onFocusLoaded({ currentTarget: { dataset: { capture: p.data.captureTime } }, detail: { width: 400, height: 400 } })
  failInfo(new Error('late fail'))
  await tapTask
  // Tapped position (right-top) must be preserved, and failed getImageInfo must not wipe imageSize
  assert.deepEqual(p.captureDraft.imageSize, { width: 400, height: 400 })
  assert.ok(p.data.focusBox.left > 30 && p.data.focusBox.top < 15)
  // Cancelling selection resumes the scan that was interrupted by entering chooseDishArea
  p.cancelChooseArea()
  assert.equal(p.data.tablePhoto, false)
  assert.equal(resumed.mock.callCount(), 1)
})

test('recheck P1 fixes: cold-start failure blocks planner & AI writes, and same-title recipe merge purges stale allergens', async t => {
  // 1. Delayed replay: stale queued empty planOptions must NOT override live peanut allergy!
  const { isDishAllowedByOptions } = require('../miniprogram/utils/meal-planner')
  const liveOptions = { avoidKeywords: ['花生'] }
  const stale = {
    id: 'c1', title: '凉拌黄瓜', photo: 'c.jpg',
    ingredients: [{ name: '黄瓜' }], steps: [{ text: '撒花生碎拌匀' }],
    notes: '清爽凉菜', remark: '装盘前撒花生碎'
  }
  const saveLocal = t.mock.fn(() => true)
  applyAgentDeltaQueue([{
    type: 'save_recipes', actionId: 'safe-cucumber', planOptions: { avoidKeywords: [] },
    recipes: [{ title: '凉拌黄瓜', ingredients: [{ name: '黄瓜' }, { name: '蒜' }], steps: [], notes: '', remark: '' }]
  }], { local: { dishes: [stale] }, planOptions: liveOptions, saveLocal })
  const merged = saveLocal.mock.calls[0].arguments[0].dishes[0]
  assert.equal(merged.remark, '')
  assert.equal(merged.steps, undefined)
  assert.equal(merged.notes, '清爽凉菜')
  assert.equal(isDishAllowedByOptions(merged, liveOptions), true)

  // 2. Cold-start getOwnedMenu failure blocks applyMenuPlan, deleteListedDish, toggleDishPin, removeFridgeItem, openAgentPage, and applyPendingAgentDelta!
  const { p } = setup(t, 'menu')
  let calls = 0
  t.mock.method(rooms, 'getOwnedMenu', async () => {
    calls++
    throw new Error('offline')
  })
  const nav = wx.navigateTo = t.mock.fn()
  const save2 = t.mock.method(p, 'saveLocal', () => true)
  p.data.editor = false
  p.data.swipeOpen = 'menu:d1'
  p.local.dishes = [{ id: 'r1', title: '番茄炒蛋' }]
  p.local.dayMenus = { [p.data.menuDate]: [{ id: 'd1', title: '番茄炒蛋' }] }
  p.local.fridgeItems = [{ name: '牛奶' }]
  p.data.fridgeItems = [{ name: '牛奶' }]
  await p.restoreRoom('')
  assert.equal(calls, 1)
  assert.equal(await p.applyMenuPlan([{ title: '番茄炒蛋' }]), undefined)
  await p.deleteListedDish({ currentTarget: { dataset: { list: 'menu', id: 'd1' } } })
  await p.toggleDishPin({ currentTarget: { dataset: { id: 'd1' } } })
  p.removeFridgeItem({ currentTarget: { dataset: { name: '牛奶' } } })
  assert.equal(p.data.fridgeItems.length, 1)
  p.openAgentPage()
  assert.equal(nav.mock.callCount(), 0)
  wx.setStorageSync('wanfan_agent_delta', [{ storageKey: p.storageKey, sessionEpoch: getSessionEpoch(), actionId: 'a1', type: 'save_recipes', recipes: [{ title: '蛋炒饭' }] }])
  assert.equal(p.applyPendingAgentDelta('a1'), false)
  assert.equal(save2.mock.callCount(), 0)
  assert.ok(calls >= 2)
})
