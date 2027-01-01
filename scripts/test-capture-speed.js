const assert = require('node:assert/strict')
const test = require('node:test')
const api = require('../miniprogram/utils/backend-client')
const media = require('../miniprogram/utils/media-sync')
const review = require('../miniprogram/utils/photo-review')

let page
global.Page = handlers => { page = handlers }
require('../miniprogram/pages/index/index')
delete global.Page

const image = 'wxfile://tmp_first.jpg'
const saved = 'wxfile://store_apple.jpg'
const ref = 'collab-media://m_1234567890abcdef'
const apple = { name: '苹果', kind: '食物' }
const date = '2026-12-13'
const event = (dataset = {}, value) => ({ currentTarget: { dataset }, detail: { value } })
const tick = () => new Promise(resolve => setImmediate(resolve))
function deferred() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

function renderCallbacks(p) {
  const update = p.setData
  p.setData = function(patch, done) { update.call(this, patch); done?.() }
}

function assertCaptureUpload(options, target, editing = false) {
  assert.equal(options.photoFlow, editing ? undefined : 2)
  assert.equal(options.dishCover, target !== 'fridge')
  assert.equal(options.removeBg, true)
  assert.ok(!('analyzeMode' in options) && !('analyzeText' in options), 'no draft text or analysis mode on the cover upload')
  assert.equal(typeof options.onUploaded, 'function')
}

// A legacy server may still include recognition in the response to a v2 upload.
function combinedUpload(prepare) {
  const upload = deferred()
  prepare.mock.mockImplementationOnce(async (_, remote, options) => {
    const result = await upload.promise
    options.onCutout(true)
    options.onAnalysis(result)
    return ref
  })
  return upload
}

function setup(t, target = 'fridge', backendConfigured = false) {
  const removed = []
  const files = {
    accessSync() {},
    writeFileSync() {},
    unlink({ filePath }) { removed.push(filePath) },
    saveFile: t.mock.fn(({ success }) => success({ savedFilePath: saved }))
  }
  const request = t.mock.fn(options => options.fail({ errMsg: 'offline' }))
  const room = t.mock.fn(async () => ({ result: { room: { items: [], revision: 1 } } }))
  global.getApp = () => ({ globalData: { cloudReady: true } })
  global.wx = {
    env: { USER_DATA_PATH: 'wxfile://usr' }, showToast() {}, getFileSystemManager: () => files,
    request, cloud: { callContainer: request, callFunction: room }
  }
  const p = {
    ...page, editorRoomCode: '', fridgeScope: {}, local: { dishes: [], dayMenus: {} },
    // Existing upload and retry scenarios exercise the explicit cloud option.
    data: { ...structuredClone(page.data), deviceOnly: false, editor: true, editorMode: 'camera', editorTarget: target, backendConfigured,
      todayKey: date, menuDate: date, fridgeStoredDate: date },
    setData(patch) {
      for (const [key, value] of Object.entries(patch)) {
        const parts = key.replace(/\[(\d+)\]/g, '.$1').split('.')
        const last = parts.pop()
        parts.reduce((obj, part) => obj[part], this.data)[last] = value
      }
    },
    saveLocal(changes) { Object.assign(this.local, changes); return true },
    applyDishes() {},
    loadShoppingOffers() {},
    mutateRoom(action) { return action() }
  }
  const capture = (path = image) => p.captureImage(({ success }) => success(path))
  const subject = t.mock.method(review, 'subject', async () => apple)

  t.mock.method(api, 'isConfigured', () => true)
  const upload = t.mock.method(api, 'uploadCollabMedia', async () => ({ ref }))
  const prepare = t.mock.method(media, 'preparePhotoForSync', async () => ref)
  const save = t.mock.method(media, 'savePhoto')
  const preview = t.mock.method(media, 'resolveMediaRef', async () => 'wxfile://usr/cutout.png')
  const analyze = t.mock.method(api, 'analyzeCollabPhoto', async () => ({ ingredients: [apple] }))
  t.after(() => {
    p.releaseCapture()
    delete global.getApp
    delete global.wx
    assert.equal(request.mock.callCount(), 0, 'unexpected network request outside the mocked APIs')
    assert.equal(upload.mock.callCount(), 0, 'no media upload')
    if (!backendConfigured) {
      assert.equal(prepare.mock.callCount(), 0)
      assert.equal(analyze.mock.callCount(), 0)
    }
    for (const call of prepare.mock.calls) {
      assert.equal(call.arguments[1], true)
      assert.equal(call.arguments[2].removeBg, true)
    }
    for (const call of room.mock.calls) assert.equal(call.arguments[0].name, 'menuRoom')
    for (const call of save.mock.calls) assert.equal(call.arguments[1], false)
  })
  return { p, capture, removed, subject, files, room, save, prepare, preview, analyze }
}

test('offline camera and album both show the original immediately and run the local classifier', async t => {
  const { p, removed, subject, files, room } = setup(t)
  const shots = [], picks = []
  wx.createCameraContext = () => ({ takePhoto: options => shots.push(options) })
  wx.chooseMedia = options => picks.push(options)
  const local = deferred()
  subject.mock.mockImplementationOnce(() => local.promise)
  p.captureWithCamera()
  p.captureWithCamera()
  assert.equal(shots.length, 1)
  shots[0].success({ tempImagePath: image })
  assert.equal(p.data.fridgePhoto, image)
  assert.equal(p.data.processingPhoto, true)
  assert.equal(p.data.fridgeBusy, false)
  p.editFridgeText(event({}, '手写'))
  local.resolve(apple)
  await tick()
  assert.equal(p.data.subject.name, '苹果')
  assert.match(p.data.photoTiming, /本机识别/)
  assert.equal(p.data.processingPhoto, false)
  p.useFridgeSubject()
  assert.equal(p.data.fridgeText, '手写')
  p.chooseFromAlbum()
  assert.deepEqual(picks[0].sourceType, ['album'])
  assert.deepEqual(picks[0].sizeType, ['original'])
  picks[0].fail({ errMsg: 'chooseMedia:fail cancel' })
  assert.equal(p.data.fridgePhoto, image)
  p.chooseFromAlbum()
  const next = 'http://tmp/second.jpg'
  picks[1].success({ tempFiles: [{ tempFilePath: next }] })
  await tick()
  assert.deepEqual(subject.mock.calls.map(c => c.arguments[0]), [image, next])
  assert.ok(subject.mock.calls.every(c => c.arguments[1].fridge && c.arguments[1].scope === p.fridgeScope))
  assert.equal(p.data.fridgePhoto, next)
  assert.equal(p.data.fridgePhotoRef, '')
  assert.equal(p.data.fridgeText, '手写')
  wx.previewImage = t.mock.fn()
  p.showOriginal()
  assert.deepEqual(wx.previewImage.mock.calls[0].arguments, [{ urls: [next] }])
  assert.equal(files.saveFile.mock.callCount(), 0)
  assert.equal(room.mock.callCount(), 0)
  p.closeEditor()
  assert.deepEqual(removed, [image, next])
})

test('the system camera fallback uses the same local path', async t => {
  const { p, subject } = setup(t, 'menu')
  wx.createCameraContext = () => ({ takePhoto: options => options.fail() })
  p.captureWithCamera()
  assert.equal(p.data.cameraDenied, true)
  wx.chooseMedia = options => {
    assert.deepEqual(options.sourceType, ['camera'])
    options.success({ tempFiles: [{ tempFilePath: image }] })
  }
  p.captureWithCamera()
  await tick()
  assert.equal(p.data.photo, image)
  assert.equal(p.data.subject.name, '苹果')
  assert.equal(subject.mock.callCount(), 1)
})

test('a stalled embedded camera falls back once after 3200ms even when the room is offline', async t => {
  const { p, removed, subject } = setup(t)
  p.data.room = { code: 'ABCDEFGH', canEdit: true }
  p.data.roomOffline = 'ROOM_UNAVAILABLE'
  p.data.fridgeStatus = 'error'
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let shot
  wx.createCameraContext = () => ({ takePhoto: callbacks => { shot = callbacks } })
  wx.chooseMedia = t.mock.fn()
  p.captureWithCamera()
  assert.ok(shot)
  t.mock.timers.tick(3199)
  assert.equal(wx.chooseMedia.mock.callCount(), 0)
  t.mock.timers.tick(1)
  assert.equal(wx.chooseMedia.mock.callCount(), 1)
  const [picker] = wx.chooseMedia.mock.calls[0].arguments
  assert.deepEqual(picker.sourceType, ['camera'])
  shot.success({ tempImagePath: 'wxfile://tmp_late.jpg' })
  shot.fail()
  t.mock.timers.tick(10000)
  assert.equal(wx.chooseMedia.mock.callCount(), 1, 'the system picker has no shutter timeout')
  picker.success({ tempFiles: [{ tempFilePath: image }] })
  await tick()
  assert.equal(p.data.fridgePhoto, image)
  assert.equal(p.captureSelection, null)
  assert.deepEqual(removed, ['wxfile://tmp_late.jpg'])
  assert.equal(subject.mock.callCount(), 1)
})

test('switching modes hides the keyboard and all camera exits cancel pending shots', t => {
  const { p } = setup(t)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  wx.hideKeyboard = t.mock.fn()
  wx.chooseMedia = t.mock.fn()
  const shots = []
  wx.createCameraContext = () => ({ takePhoto: callbacks => shots.push(callbacks) })
  for (const exit of ['switchEditorMode', 'retakePhoto', 'onCameraError', 'closeEditor']) {
    p.data.cameraDenied = false
    p.captureWithCamera()
    assert.ok(p.captureSelection)
    p[exit](event({ mode: 'text' }))
    assert.equal(p.captureSelection, null, exit)
    if (exit === 'switchEditorMode') p.switchToCameraMode()
    t.mock.timers.tick(5000)
    shots.at(-1).success({ tempImagePath: image })
    assert.equal(p.data.fridgePhoto, '')
  }
  assert.equal(wx.hideKeyboard.mock.callCount(), 2)
  assert.equal(wx.chooseMedia.mock.callCount(), 0)
})

test('read-only members get a visible explanation for both camera and album', t => {
  const { p } = setup(t)
  p.data.room = { code: 'ABCDEFGH', canEdit: false }
  wx.showToast = t.mock.fn()
  wx.chooseMedia = wx.createCameraContext = t.mock.fn()
  p.captureWithCamera()
  p.chooseFromAlbum()
  assert.equal(wx.showToast.mock.callCount(), 2)
  for (const call of wx.showToast.mock.calls) assert.match(call.arguments[0].title, /查看权限/)
  assert.equal(wx.chooseMedia.mock.callCount(), 0)
})

for (const target of ['fridge', 'menu', 'recipes']) {
  test('personal ' + target + ' saves one persistent copy without waiting for recognition', async t => {
    const { p, capture, subject, removed, files, room } = setup(t, target)
    const local = deferred()
    subject.mock.mockImplementation(() => local.promise)
    const done = capture()
    const fridge = target === 'fridge'
    if (fridge) p.editFridgeText(event({}, '鸡蛋'))
    else p.editDraft(event({ field: 'title' }, '炒鸡蛋'))
    const save = () => fridge ? p.saveFridgeCapture() : p.saveDish()
    await Promise.all([save(), save()])
    await done
    const list = fridge ? p.local.fridgeItems : target === 'menu' ? p.local.dayMenus[date] : p.local.dishes
    assert.equal(list.length, 1)
    assert.equal(list[0].photo, saved)
    assert.equal(files.saveFile.mock.callCount(), 1)
    assert.equal(files.saveFile.mock.calls[0].arguments[0].tempFilePath, image)
    assert.equal(room.mock.callCount(), 0)
    assert.equal(p.data.editor, false)
    assert.equal(p.data.processingPhoto, false)
    assert.deepEqual(removed, [image])
    p.openAddDish()
    local.resolve(apple)
    await tick()
    assert.ok(!p.data.subject && !p.data.photo && !p.data.fridgePhoto)
  })

  for (const editing of [false, true]) {
    test('shared ' + target + (editing ? ' edit' : ' add') + ' saves the cloud cutout and text', async t => {
      const { p, capture, removed, room, save, prepare, analyze } = setup(t, target, true)
      const old = { id: 'old', version: 2, title: '原菜名', photo: 'collab-media://m_aabbccddeeff1122' }
      p.editorRoomCode = 'ABCDEFGH'
      p.data.room = { code: p.editorRoomCode, canEdit: true, dishes: [old], recipes: [old] }
      if (editing) {
        if (target === 'fridge') {
          p.data.fridgeItems = [{ name: '苹果', photoRef: old.photo, photo: 'old.png' }]
          p.editFridgeItem(event({ name: '苹果' }))
        } else {
          p.editListedDish(event({ list: target === 'menu' ? 'menu' : 'library', id: old.id }))
        }
      }
      await capture()
      assert.equal(prepare.mock.callCount(), 1)
      assertCaptureUpload(prepare.mock.calls[0].arguments[2], target, editing)
      assert.equal(analyze.mock.callCount(), target === 'fridge' && !editing ? 1 : 0)
      assert.equal(p.data[target === 'fridge' ? 'fridgePhoto' : 'photo'], 'wxfile://usr/cutout.png')
      assert.equal(room.mock.callCount(), 0)
      if (target === 'fridge') {
        p.editFridgeText(event({}, '苹果 2 个'))
        p.editFridgeRemark(event({}, '早餐'))
        await p.saveFridgeCapture()
      } else {
        p.editDraft(event({ field: 'title' }, '苹果派'))
        p.editDraft(event({ field: 'remark' }, '早餐'))
        await p.saveDish()
      }
      assert.equal(p.data.editor, false, p.data.fridgeMessage || p.data.editorMessage)
      assert.equal(room.mock.callCount(), 1)
      const [{ data: body }] = room.mock.calls[0].arguments
      assert.equal(body.code, p.editorRoomCode)
      assert.doesNotMatch(JSON.stringify(body), /wxfile|tmp_first|old.png|photoRef|cutout.png|data_base64/)
      if (target === 'fridge') {
        assert.equal(body.action, 'changeFridge')
        const item = editing ? body.updated.item : body.added[0]
        assert.equal(item.name, '苹果')
        assert.equal(item.amount, 2)
        assert.equal(item.remark, '早餐')
        assert.equal(item.photo, ref)
      } else {
        assert.equal(body.action, (editing ? 'update' : 'add') + (target === 'recipes' ? 'Recipe' : ''))
        assert.equal(body.dish.title, '苹果派')
        assert.equal(body.dish.remark, '早餐')
        assert.equal(body.dish.photo, ref)
      }
      assert.equal(prepare.mock.callCount(), 1)
      assert.equal(save.mock.callCount(), 0)
      assert.deepEqual(removed, [image])
    })
  }
}

test('a local result needs confirmation and can be corrected before saving', async t => {
  const { p, capture } = setup(t)
  await capture()
  assert.deepEqual(p.data.subject.alternatives, ['番茄', '彩椒'])
  assert.equal(p.data.fridgeText, '')
  assert.equal(p.data.fridgeCandidates[0].name, '苹果')
  assert.equal(p.local.fridgeItems, undefined)
  p.useFridgeSubject(event({ food: '番茄' }))
  assert.equal(p.data.fridgeText, '番茄')
  assert.equal(p.data.subject, null)
  await p.saveFridgeCapture()
  assert.equal(p.local.fridgeItems[0].name, '番茄')
  assert.equal(p.local.fridgeItems[0].photo, saved)
})

test('only a successful single-item save confirms the edited label in the active fridge scope', async t => {
  const { p, capture, subject } = setup(t)
  const scope = p.fridgeScope
  const remember = t.mock.fn(name => { scope.examples = [name] })
  subject.mock.mockImplementation(async (_, options) => {
    assert.equal(options.scope, scope)
    assert.equal(options.cancelled(), false)
    options.onFeatures(remember)
    return apple
  })
  await capture()
  p.editFridgeCandidate(event({ index: 0, field: 'name' }, '青苹果'))
  const save = p.saveLocal
  p.saveLocal = () => false
  await p.saveFridgeCapture()
  assert.equal(remember.mock.callCount(), 0)
  p.saveLocal = save
  await p.saveFridgeCapture()
  assert.deepEqual(remember.mock.calls.map(call => call.arguments), [['青苹果']])
  p.data.tab = 'fridge'
  p.openTabAdd()
  await capture('wxfile://tmp_other.jpg')
  p.appendFridgePreset(event({ food: '香蕉' }))
  await p.saveFridgeCapture()
  assert.equal(remember.mock.callCount(), 1)
  p.resetFridge()
  assert.notEqual(p.fridgeScope, scope)
  assert.equal(p.fridgeScope.examples, undefined)
  assert.equal(p.local.examples, undefined)
})

test('local dish suggestions require a tap, keep manual edits and cannot duplicate ingredients', async t => {
  const { p, capture } = setup(t, 'menu')
  p.editDraft(event({ field: 'title' }, '水果沙拉'))
  p.addIngredient()
  p.editIngredient(event({ index: 0, field: 'name' }, '香蕉'))
  p.editIngredient(event({ index: 0, field: 'amount' }, '2'))
  await capture()
  p.useSubject()
  assert.equal(p.data.draft.title, '水果沙拉')
  assert.equal(p.data.draft.ingredients.length, 1)
  assert.equal(p.data.dishPicks[0].name, '苹果')
  p.pickIngredient(event({ index: 0 }))
  assert.deepEqual(p.data.draft.ingredients.map(row => [row.name, row.amount]), [['香蕉', '2'], ['苹果', '']])
  await capture('wxfile://tmp_other.jpg')
  assert.deepEqual(p.data.dishPicks, [])
  assert.equal(p.data.draft.ingredients.length, 2)
})

test('pets and household objects never become food suggestions or a dish title', async t => {
  const { p, capture, subject } = setup(t, 'recipes')
  for (const item of [{ name: '猫', kind: '宠物' }, { name: '杯子', kind: '生活用品' }]) {
    subject.mock.mockImplementation(async () => item)
    await capture()
    assert.equal(p.data.subject.name, item.name)
    p.useSubject()
    assert.equal(p.data.draft.title, '')
    assert.deepEqual(p.data.dishPicks, [])
    p.dismissSubject()
    assert.equal(p.data.subject, null)
  }
})

test('a confirmed household label stays non-food and a pet is never an inventory candidate', async t => {
  const { p, capture, prepare, subject, analyze } = setup(t, 'fridge', true)
  for (const result of [{ name: '水杯', kind: '食物', source: 'confirmed' }, { name: '猫', kind: '宠物' }, null]) {
    const upload = combinedUpload(prepare)
    subject.mock.mockImplementationOnce(async () => result)
    const done = capture()
    await tick()
    if (result?.name === '水杯') assert.equal(p.data.subject.kind, '生活用品')
    else assert.equal(p.data.subject, null)
    upload.resolve({ engine: 'ocr', ingredients: [] })
    await done
    assert.equal(p.data.subject?.name, result?.name)
    assert.equal(p.data.fridgeCandidates.length, result?.name === '水杯' ? 1 : 0)
    assert.equal(p.data.processingPhoto, false)
    if (!result) assert.match(p.data.photoTiming, /手动填写/)
  }
  assert.equal(analyze.mock.callCount(), 0)
  assert.equal(subject.mock.callCount(), 3)
})

test('a personal plan retains the photo even with a shared menu open', async t => {
  const { p, capture, room } = setup(t, 'planner')
  p.data.room = { code: 'ABCDEFGH', canEdit: true, dishes: [] }
  p.data.activePlanDay = { id: 'day1', dishes: [] }
  p.data.planDays = [p.data.activePlanDay]
  await capture()
  p.useSubject()
  await p.saveDish()
  assert.equal(p.data.activePlanDay.dishes[0].photo, saved)
  assert.equal(room.mock.callCount(), 0)
})

test('failed shared write keeps one cutout for a retry', async t => {
  const { p, capture, room, removed, save, prepare } = setup(t, 'recipes', true)
  p.editorRoomCode = 'ABCDEFGH'
  p.data.room = { code: p.editorRoomCode, canEdit: true, recipes: [] }
  room.mock.mockImplementationOnce(async () => ({ result: { error: '保存失败' } }))
  await capture()
  p.editDraft(event({ field: 'title' }, '苹果派'))
  await p.saveDish()
  assert.equal(p.data.editor, true)
  assert.equal(p.data.photoRef, ref)
  assert.deepEqual(removed, [])
  await p.saveDish()
  assert.equal(p.data.editor, false)
  assert.equal(room.mock.callCount(), 2)
  for (const call of room.mock.calls) assert.equal(call.arguments[0].data.dish.photo, ref)
  assert.equal(prepare.mock.callCount(), 1)
  assert.equal(save.mock.callCount(), 0)
  assert.deepEqual(removed, [image])
})

for (const target of ['fridge', 'menu', 'recipes']) {
  test('shared ' + target + ' omits untouched photos and sends an empty string only on removal', async t => {
    const { p, room, save } = setup(t, target)
    const fridge = target === 'fridge'
    for (const action of ['text', 'retake', 'remove']) {
      for (const photo of [ref, '/assets/dishes/hz0067.jpg', saved]) {
        const dish = { id: 'old', title: '苹果派', photo }
        p.data.room = { code: 'ABCDEFGH', dishes: [dish], recipes: [dish] }
        if (fridge) {
          p.data.fridgeItems = [{ name: '苹果', photoRef: photo, photo: 'old.png' }]
          p.editFridgeItem(event({ name: '苹果' }))
          p.editFridgeRemark(event({}, '早餐'))
        } else {
          p.editListedDish(event({ list: target === 'menu' ? 'menu' : 'library', id: 'old' }))
          p.editDraft(event({ field: 'remark' }, '早餐'))
        }
        if (action === 'retake') p.retakePhoto()
        if (action === 'remove') p.removePhoto()
        if (fridge) await p.saveFridgeCapture()
        else await p.saveDish()
        assert.equal(p.data.editor, false, p.data.editorMessage || p.data.fridgeMessage)
        const body = room.mock.calls.at(-1).arguments[0].data
        const row = fridge ? body.updated.item : body.dish
        assert.equal(row.remark, '早餐')
        assert.ok(!('photoRef' in row))
        if (action === 'remove') assert.equal(row.photo, '')
        else assert.ok(!('photo' in row), action + ' should leave the latest shared photo intact')
      }
    }
    assert.equal(save.mock.callCount(), 0)
  })
}

test('reopening a fridge item retains its category, storage age and personal photo', t => {
  const { p } = setup(t)
  const { fridgeItems } = p.fridgeDateData(date, [
    { name: '鸡蛋', storedDate: '2026-12-06', photo: saved }
  ])
  assert.equal(fridgeItems[0].category, '蛋奶豆品')
  assert.equal(fridgeItems[0].status, 'review')
  assert.equal(fridgeItems[0].photo, saved)
})

test('local save rejects temporary paths and releases a copy if the editor is discarded', async t => {
  const { p, capture, save, removed } = setup(t, 'recipes')
  save.mock.mockImplementationOnce(async () => image)
  await capture()
  p.useSubject()
  await p.saveDish()
  assert.equal(p.local.dishes.length, 0)
  assert.equal(p.data.editor, true)
  assert.match(p.data.editorMessage, /无法保存照片/)
  p.saveLocal = () => false
  await p.saveDish()
  assert.equal(p.data.photo, saved)
  p.closeEditor()
  assert.deepEqual(removed, [image, saved])
})

test('reopening a personal recipe retains its file without uploading or making a second copy', async t => {
  const { p, capture, files, removed } = setup(t, 'recipes')
  await capture()
  p.useSubject()
  await p.saveDish()
  p.editListedDish(event({ list: 'library', id: p.local.dishes[0].id }))
  p.editDraft(event({ field: 'title' }, '苹果派'))
  await p.saveDish()
  assert.equal(p.local.dishes[0].title, '苹果派')
  assert.equal(p.local.dishes[0].photo, saved)
  assert.equal(files.saveFile.mock.callCount(), 1)
  assert.deepEqual(removed, [image])
})

test('a scan expires after five seconds and its late result cannot replace the next photo', async t => {
  const { p, capture, subject } = setup(t)
  const slow = deferred()
  subject.mock.mockImplementationOnce(() => slow.promise)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const done = capture()
  t.mock.timers.tick(5000)
  await done
  assert.equal(p.data.processingPhoto, false)
  assert.match(p.data.photoTiming, /超时/)
  await capture('wxfile://tmp_second.jpg')
  slow.resolve({ name: '键盘', kind: '生活用品' })
  await tick()
  assert.equal(p.data.subject.name, '苹果')
})

test('retake, removal and closing the editor invalidate pending classification and picker callbacks', async t => {
  const { p, capture, removed, subject } = setup(t)
  const first = deferred(), second = deferred()
  subject.mock.mockImplementation(path => path === image ? first.promise : second.promise)
  capture()
  p.retakePhoto()
  const next = 'wxfile://tmp_second.jpg'
  capture(next)
  first.resolve(apple)
  await tick()
  assert.equal(p.data.processingPhoto, true)
  assert.equal(p.data.subject, null)
  p.removePhoto()
  second.resolve(apple)
  let picker
  p.captureImage(callbacks => { picker = callbacks })
  p.closeEditor()
  p.openAddDish()
  picker.success('wxfile://tmp_late.jpg')
  await tick()
  assert.ok(!p.data.subject && !p.data.photo && !p.data.fridgePhoto && !p.data.processingPhoto)
  assert.deepEqual(removed, [image, next, 'wxfile://tmp_late.jpg'])
})

test('an unavailable local classifier falls back to manual entry with the photo intact', async t => {
  const { p, capture, subject } = setup(t)
  subject.mock.mockImplementation(async () => { throw Error('no canvas') })
  await capture()
  assert.equal(p.data.subject, null)
  assert.match(p.data.photoTiming, /手动/)
  assert.doesNotMatch(p.data.photoTiming, /联网|云端/)
  assert.equal(p.data.fridgePhoto, image)
  p.appendFridgePreset(event({ food: '鸡蛋' }))
  await p.saveFridgeCapture()
  assert.equal(p.local.fridgeItems[0].photo, saved)
})

test('the local preview is editable while a 15s combined upload is pending and reports actual elapsed time', async t => {
  const { p, capture, prepare, analyze, subject } = setup(t, 'fridge', true)
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 1000 })
  const local = deferred(), upload = combinedUpload(prepare)
  subject.mock.mockImplementationOnce(() => local.promise)
  const done = capture()
  assert.equal(p.data.fridgePhoto, image)
  const [path, options] = subject.mock.calls[0].arguments
  assert.equal(path, image)
  assert.equal(options.fridge, true)
  assert.equal(options.scope, p.fridgeScope)
  assert.equal(options.cancelled(), false)
  assertCaptureUpload(prepare.mock.calls[0].arguments[2], 'fridge')
  t.mock.timers.tick(230)
  local.resolve(apple)
  await tick()
  assert.equal(p.data.processingPhoto, false)
  assert.equal(p.data.fridgeBusy, false)
  assert.equal(p.data.fridgePhotoRef, '')
  assert.deepEqual(p.data.fridgeCandidates.map(item => item.name), ['苹果'])
  assert.match(p.data.photoTiming, /本机识别.*0\.2 秒.*可先编辑.*云端/)
  t.mock.timers.tick(14770)
  upload.resolve({ engine: 'ocr', ingredients: ['鸡蛋', '牛奶'] })
  await done
  assert.match(p.data.photoTiming, /云端识别.*15\.0 秒/)
  assert.equal(p.data.fridgePhotoRef, ref)
  assert.equal(p.data.localPhoto, false)
  assert.equal(p.data.subject, null)
  assert.deepEqual(p.data.fridgeCandidates.map(item => item.name), ['鸡蛋', '牛奶'])
  assert.equal(prepare.mock.callCount(), 1)
  assert.equal(subject.mock.callCount(), 1)
  assert.equal(analyze.mock.callCount(), 0)
})

test('cloud-first results cancel the pending local scan, including its timeout and late success', async t => {
  const { p, capture, prepare, subject, analyze } = setup(t, 'fridge', true)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const local = deferred(), upload = combinedUpload(prepare)
  subject.mock.mockImplementationOnce(() => local.promise)
  const done = capture()
  upload.resolve({ engine: 'ocr', ingredients: ['牛奶'] })
  await done
  const before = structuredClone(p.data)
  assert.equal(before.fridgeCandidates[0].name, '牛奶')
  assert.equal(before.processingPhoto, false)
  assert.equal(p.photoScan, null)
  const options = subject.mock.calls[0].arguments[1]
  assert.equal(options.cancelled(), true)
  options.onFeatures(() => {})
  assert.equal(p.captureDraft.remember, undefined)
  t.mock.timers.tick(6000)
  local.resolve(apple)
  await tick()
  assert.deepEqual(p.data, before)
  assert.equal(subject.mock.callCount(), 1)
  assert.equal(analyze.mock.callCount(), 0)
})

for (const failure of ['empty', 'throw', 'timeout']) {
  test('a local ' + failure + ' keeps cloud recognition active and never triggers another scan', async t => {
    const { p, capture, prepare, subject, analyze } = setup(t, 'fridge', true)
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const local = deferred(), upload = combinedUpload(prepare)
    subject.mock.mockImplementationOnce(async () => {
      if (failure === 'throw') throw Error('decode')
      return failure === 'timeout' ? local.promise : null
    })
    const done = capture()
    if (failure === 'timeout') t.mock.timers.tick(5000)
    await tick()
    assert.equal(p.data.localPhoto, false)
    assert.equal(p.data.processingPhoto, true)
    assert.match(p.data.photoTiming, /云端/)
    assert.doesNotMatch(p.data.photoTiming, /未看清|超时/)
    assert.deepEqual(p.data.fridgeCandidates, [])
    upload.resolve({ engine: 'ocr', ingredients: ['牛奶'] })
    await done
    local.resolve(apple)
    await tick()
    assert.deepEqual(p.data.fridgeCandidates.map(item => item.name), ['牛奶'])
    assert.equal(subject.mock.callCount(), 1)
    assert.equal(analyze.mock.callCount(), 0)
  })
}

for (const [action, change] of Object.entries({
  focus: p => p.keepFridgeEdits(),
  rename: p => p.editFridgeCandidate(event({ index: 0, field: 'name' }, '青苹果')),
  amount: p => p.editFridgeCandidate(event({ index: 0, field: 'amount' }, '3')),
  unit: p => p.editFridgeCandidate(event({ index: 0, field: 'unit' }, '袋')),
  delete: p => p.removeFridgeCandidate(event({ index: 0 })),
  dismiss: p => p.dismissSubject(),
  transfer: p => p.useFridgeSubject(event({ food: '番茄' })),
  add: p => p.appendFridgePreset(event({ food: '土豆' })),
  text: p => p.editFridgeText(event({}, '牛奶')),
  remark: p => p.editFridgeRemark(event({}, '先吃')),
  date: p => p.pickFridgeDate(event({}, '2026-12-11')),
  switch: p => { p.switchEditorMode(event({ mode: 'text' })); p.switchToCameraMode() }
})) {
  test('late combined recognition respects ' + action + ' and still delivers the same cutout', async t => {
    const { p, capture, prepare, analyze } = setup(t, 'fridge', true)
    const upload = combinedUpload(prepare)
    const done = capture()
    await tick()
    assert.equal(p.data.fridgeCandidates[0].name, '苹果')
    change(p)
    const before = structuredClone(p.data)
    assert.doesNotMatch(before.photoTiming, /中…/)
    upload.resolve({ engine: 'mobileclip', ingredients: ['香蕉', '梨'] })
    await done
    assert.deepEqual(p.data, { ...before, cloudPhoto: true, fridgePhotoRef: ref, fridgePhoto: 'wxfile://usr/cutout.png' })
    assert.equal(analyze.mock.callCount(), 0)
  })
}

test('typing and erasing before either result prevents a stale local or legacy cloud suggestion', async t => {
  const { p, capture, prepare, subject, analyze } = setup(t, 'fridge', true)
  const local = deferred(), upload = deferred()
  subject.mock.mockImplementationOnce(() => local.promise)
  prepare.mock.mockImplementationOnce(() => upload.promise)
  const done = capture()
  p.editFridgeText(event({}, '鸡蛋'))
  p.editFridgeText(event({}, ''))
  local.resolve(apple)
  upload.resolve(ref)
  await done
  await tick()
  assert.equal(p.data.fridgePhotoRef, ref)
  assert.equal(p.data.processingPhoto, false)
  assert.equal(p.data.subject, null)
  assert.deepEqual(p.data.fridgeCandidates, [])
  assert.equal(analyze.mock.callCount(), 0)
})

test('a legacy analysis already in flight cannot repopulate a removed local candidate', async t => {
  const { p, capture, analyze } = setup(t, 'fridge', true)
  const cloud = deferred()
  analyze.mock.mockImplementationOnce(() => cloud.promise)
  const done = capture()
  await tick()
  assert.equal(analyze.mock.callCount(), 1)
  p.removeFridgeCandidate(event({ index: 0 }))
  cloud.resolve({ engine: 'ocr', ingredients: ['香蕉'] })
  await done
  assert.deepEqual(p.data.fridgeCandidates, [])
  assert.equal(p.data.subject, null)
})

test('a failed shared save freezes the confirmed local choice even after the legacy response arrives', async t => {
  const { p, capture, prepare, analyze, room } = setup(t, 'fridge', true)
  p.data.room = { code: 'ABCDEFGH', canEdit: true }
  const cloud = deferred()
  analyze.mock.mockImplementationOnce(() => cloud.promise)
  room.mock.mockImplementationOnce(async () => ({ result: { error: '保存失败' } }))
  const done = capture()
  await tick()
  assert.equal(p.data.fridgePhotoRef, ref)
  await p.saveFridgeCapture()
  assert.equal(p.data.editor, true)
  assert.ok(p.data.fridgeMessage)
  cloud.resolve({ engine: 'ocr', ingredients: ['香蕉', '梨'] })
  await done
  assert.equal(p.data.fridgeCandidates[0].name, '苹果')
  await p.saveFridgeCapture()
  assert.equal(p.data.editor, false)
  assert.equal(prepare.mock.callCount(), 1)
  assert.equal(room.mock.callCount(), 2)
  for (const call of room.mock.calls) {
    assert.deepEqual(call.arguments[0].data.added.map(item => [item.name, item.photo]), [['苹果', ref]])
  }
})

test('a fridge reset invalidates both in-flight branches before a new editor opens', async t => {
  const { p, capture, prepare, subject, preview, analyze } = setup(t, 'fridge', true)
  const local = deferred(), upload = combinedUpload(prepare)
  subject.mock.mockImplementationOnce(() => local.promise)
  const done = capture()
  p.resetFridge()
  p.data.tab = 'fridge'
  p.openTabAdd()
  p.editFridgeText(event({}, '新冰箱'))
  const before = structuredClone(p.data)
  upload.resolve({ engine: 'ocr', ingredients: ['香蕉'] })
  local.resolve(apple)
  await done
  await tick()
  assert.deepEqual(p.data, before)
  assert.equal(preview.mock.callCount() + analyze.mock.callCount(), 0)
})

test('cloud fridge recognition reuses the cutout, allows corrections and merges manual text', async t => {
  const { p, capture, prepare, analyze, subject, removed } = setup(t, 'fridge', true)
  p.editFridgeText(event({}, '苹果 2 个、鸡蛋'))
  p.editFridgeRemark(event({}, '新买的'))
  const result = deferred()
  analyze.mock.mockImplementation(() => result.promise)
  const scan = capture()
  assert.equal(p.data.fridgePhoto, image)
  await tick()
  assert.equal(p.data.fridgePhotoRef, ref)
  assert.equal(p.data.fridgePhoto, 'wxfile://usr/cutout.png')
  assert.equal(p.data.processingPhoto, false)
  assert.equal(p.data.fridgeCandidates[0].name, '苹果')
  assert.deepEqual(analyze.mock.calls[0].arguments, [{
    media_id: 'm_1234567890abcdef', mode: 'fridge', text: '苹果 2 个、鸡蛋'
  }])
  result.resolve({ ingredients: [{ name: '热水壶' }, { name: '果汁' }, apple, { name: '未知' }] })
  await scan
  assert.equal(subject.mock.callCount(), 1)
  assert.deepEqual(p.data.fridgeCandidates.map(row => row.category), ['生活用品', '饮品', '水果', '食材'])
  p.editFridgeCandidate(event({ index: 0, field: 'name' }, '电热水壶'))
  p.editFridgeCandidate(event({ index: 0, field: 'amount' }, '1'))
  p.editFridgeCandidate(event({ index: 0, field: 'unit' }, '个'))
  p.removeFridgeCandidate(event({ index: 3 }))
  await p.saveFridgeCapture()
  assert.deepEqual(p.local.fridgeItems.map(x => [x.name, x.amount, x.unit]), [
    ['电热水壶', 1, '个'], ['果汁', null, ''], ['苹果', 2, '个'], ['鸡蛋', null, '']
  ])
  assert.ok(p.local.fridgeItems.every(x => x.photo === ref && x.remark === '新买的'))
  assert.equal(prepare.mock.callCount(), 1)
  assert.deepEqual(removed, [image])
})

test('cloud and fallback household candidates can be saved without typing or transferred to text', async t => {
  const { p, capture, analyze, subject } = setup(t, 'fridge', true)
  const cup = { name: '吸管杯', kind: '生活用品' }
  analyze.mock.mockImplementationOnce(async () => ({ ingredients: [cup] }))
  await capture()
  assert.equal(p.data.fridgeText, '')
  await p.saveFridgeCapture()
  assert.equal(p.local.fridgeItems[0].name, cup.name)
  p.data.tab = 'fridge'
  p.openTabAdd()
  const kettle = { name: '热水壶', kind: '生活用品' }
  subject.mock.mockImplementation(async () => kettle)
  analyze.mock.mockImplementationOnce(async () => ({ ingredients: [] }))
  await capture()
  assert.equal(p.data.fridgeCandidates[0].name, kettle.name)
  p.useFridgeSubject()
  assert.equal(p.data.fridgeText, kettle.name)
  assert.deepEqual(p.data.fridgeCandidates, [])
  p.editFridgeText(event({}, '保温壶'))
  await p.saveFridgeCapture()
  p.openTabAdd()
  analyze.mock.mockImplementationOnce(async () => { throw Error('offline') })
  await capture()
  await p.saveFridgeCapture()
  assert.deepEqual(p.local.fridgeItems.map(x => x.name), ['吸管杯', '保温壶', '热水壶'])
  assert.ok(p.local.fridgeItems.every(x => x.photo === ref))
  assert.deepEqual(p.fridgePlanInputs(), { fridgeNames: [], priorityFridgeNames: [] })
})

for (const replace of [false, true]) {
  test('single-object MobileCLIP saves only the ' + (replace ? 'replacement' : 'first choice') + ' plus typed food', async t => {
    const { p, capture, prepare, analyze } = setup(t, 'fridge', true)
    p.editFridgeText(event({}, '鸡蛋 2 个'))
    const upload = combinedUpload(prepare)
    const done = capture()
    upload.resolve({ engine: 'mobileclip', ingredients: [
      { name: '鸡蛋', amount: 2, unit: '个', confidence: 1 },
      { name: '青椒', unit: '个', confidence: 0.24 },
      { name: '黄瓜', unit: '根', confidence: 0.23 }
    ] })
    await done
    assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), ['青椒'])
    assert.deepEqual(p.data.fridgeAlternatives.map(row => row.name), ['黄瓜'])
    if (replace) {
      p.replaceFridgeCandidate(event({ index: 0 }))
      assert.deepEqual(p.data.fridgeAlternatives.map(row => row.name), ['青椒'])
      assert.equal(p.data.fridgeCandidates[0].unit, '根')
      p.editFridgeCandidate(event({ index: 0, field: 'amount' }, '3'))
      assert.deepEqual(p.data.fridgeAlternatives, [])
    }
    await p.saveFridgeCapture()
    assert.deepEqual(p.local.fridgeItems.map(row => [row.name, row.amount]), [
      replace ? ['黄瓜', 3] : ['青椒', null], ['鸡蛋', 2]
    ])
    assert.deepEqual(p.data.fridgeAlternatives, [])
    assert.equal(analyze.mock.callCount(), 0)
  })
}

test('MobileCLIP never narrows a multi-ingredient recipe or a legacy non-cutout scene', async t => {
  const { p, capture, prepare, analyze } = setup(t, 'fridge', true)
  const result = { engine: 'mobileclip', ingredients: ['青椒', '鸡蛋', '西红柿'] }
  prepare.mock.mockImplementationOnce(async (_, remote, options) => {
    options.onCutout(false)
    return ref
  })
  analyze.mock.mockImplementation(async () => result)
  await capture()
  assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), ['青椒', '鸡蛋', '番茄'])
  assert.deepEqual(p.data.fridgeAlternatives, [])
  p.closeEditor()
  p.openAddDish()
  await capture()
  await p.analyzeDishPhoto()
  assert.deepEqual(p.data.dishPicks.map(row => row.name), ['苹果', '青椒', '鸡蛋', '番茄'], 'keep the local match alongside all cloud ingredients')
  assert.deepEqual(p.data.draft.ingredients, [])
})

test('cloud no-match first waits for the original local scan, then keeps its elapsed time and cutout', async t => {
  const { p, capture, prepare, subject, analyze } = setup(t, 'fridge', true)
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 1000 })
  const local = deferred(), upload = combinedUpload(prepare)
  subject.mock.mockImplementationOnce(() => local.promise)
  const done = capture()
  upload.resolve({ engine: 'mobileclip', ingredients: [] })
  await tick()
  assert.equal(p.data.fridgePhotoRef, ref)
  assert.equal(p.data.processingPhoto, true)
  t.mock.timers.tick(640)
  local.resolve(apple)
  await done
  assert.match(p.data.photoTiming, /本机识别.*0\.6 秒/)
  assert.doesNotMatch(p.data.photoTiming, /中…/)
  assert.equal(p.data.processingPhoto, false)
  assert.equal(p.data.fridgeCandidates[0].name, '苹果')
  assert.equal(subject.mock.callCount(), 1)
  assert.equal(analyze.mock.callCount(), 0)
})

for (const target of ['menu', 'recipes', 'planner']) {
  test(target + ' can request cloud ingredients during upload, saves a single media reference', async t => {
    const { p, capture, prepare, analyze, subject } = setup(t, target, true)
    if (target === 'planner') {
      p.data.activePlanDay = { id: 'day1', dishes: [] }
      p.data.planDays = [p.data.activePlanDay]
    }
    const upload = deferred()
    prepare.mock.mockImplementation(() => upload.promise)
    p.editDraft(event({ field: 'title' }, '苹果派'))
    const scan = capture()
    assert.equal(analyze.mock.callCount(), 0)
    analyze.mock.mockImplementation(async () => ({ ingredients: [apple, { name: '保鲜盒' }] }))
    const pending = p.analyzeDishPhoto()
    upload.resolve(ref)
    await Promise.all([scan, pending])
    assert.deepEqual(analyze.mock.calls.map(call => call.arguments), [
      [{ media_id: 'm_1234567890abcdef', mode: 'recipe', text: '苹果派' }]
    ])
    assert.deepEqual(p.data.dishPicks.map(row => row.name), ['苹果'])
    p.pickIngredient(event({ index: 0 }))
    await p.saveDish()
    if (target === 'planner') {
      assert.equal(p.data.activePlanDay.dishes[0].photoRef, ref)
      await p.usePlanDay()
    }
    const [dish] = target === 'recipes' ? p.local.dishes : p.local.dayMenus[date]
    assert.equal(dish.photo, ref)
    assert.equal(dish.ingredients[0].name, '苹果')
    assert.equal(prepare.mock.callCount(), 1)
    assert.equal(subject.mock.callCount(), 1)
    assert.equal(subject.mock.calls[0].arguments[1].dish, true)
    assert.equal(subject.mock.calls[0].arguments[1].quickOnly, false)
    assertCaptureUpload(prepare.mock.calls[0].arguments[2], target)
  })
}

test('saving a new recipe cancels recognition but reuses the pending cover upload', async t => {
  const { p, capture, prepare, subject, analyze } = setup(t, 'recipes', true)
  const local = deferred(), upload = combinedUpload(prepare)
  subject.mock.mockImplementationOnce(() => local.promise)
  p.editDraft(event({ field: 'title' }, '手写菜名'))
  const scan = capture()
  const save = p.saveDish()
  assert.equal(subject.mock.calls[0].arguments[1].cancelled(), true)
  upload.resolve({ engine: 'dish', ingredients: ['鸡蛋'], subject: { name: '炒蛋', source: 'dish', kind: '食物' } })
  await Promise.all([scan, save])
  local.resolve(apple)
  await tick()
  assert.equal(p.local.dishes[0].photo, ref)
  assert.equal(p.local.dishes[0].title, '手写菜名')
  assert.deepEqual(p.local.dishes[0].ingredients, [])
  assert.equal(p.data.subject, null)
  assert.deepEqual(p.data.dishPicks, [])
  assert.equal(prepare.mock.callCount(), 1)
  assert.equal(analyze.mock.callCount(), 0)
})

test('a quick save waits only for the cutout and never requests a second upload', async t => {
  const { p, capture, prepare, analyze } = setup(t, 'fridge', true)
  const upload = deferred()
  prepare.mock.mockImplementation(() => upload.promise)
  const scan = capture()
  p.editFridgeText(event({}, '水杯'))
  const pending = p.saveFridgeCapture()
  assert.equal(prepare.mock.callCount(), 1)
  upload.resolve(ref)
  await Promise.all([scan, pending])
  assert.equal(p.local.fridgeItems[0].photo, ref)
  assert.equal(prepare.mock.callCount(), 1)
  assert.equal(analyze.mock.callCount(), 0)
})

test('retaking or closing discards stale cloud previews and recognition responses', async t => {
  const { p, capture, preview, analyze } = setup(t, 'fridge', true)
  const lookup = deferred(), first = deferred()
  preview.mock.mockImplementationOnce(() => lookup.promise)
  analyze.mock.mockImplementationOnce(() => first.promise)
  const scan = capture()
  await tick()
  p.retakePhoto()
  await capture('wxfile://tmp_second.jpg')
  lookup.resolve('stale.png')
  first.resolve({ ingredients: [{ name: '水杯' }] })
  await scan
  assert.equal(p.data.fridgePhoto, 'wxfile://usr/cutout.png')
  assert.deepEqual(p.data.fridgeCandidates.map(x => x.name), ['苹果'])
  const last = deferred()
  analyze.mock.mockImplementationOnce(() => last.promise)
  const late = capture()
  await tick()
  p.closeEditor()
  last.resolve({ ingredients: [apple] })
  await late
  assert.deepEqual(p.data.fridgeCandidates, [])
  assert.equal(p.data.fridgePhotoRef, '')
})

test('an outage keeps a new personal photo as a persistent file, with local recognition', async t => {
  const { p, capture, prepare, analyze, files } = setup(t, 'fridge', true)
  prepare.mock.mockImplementation(async () => { throw Error('offline') })
  await capture()
  assert.equal(analyze.mock.callCount(), 0)
  await p.saveFridgeCapture()
  assert.equal(p.local.fridgeItems[0].photo, saved)
  assert.equal(files.saveFile.mock.callCount(), 1)
  assert.equal(prepare.mock.callCount(), 1)
})

test('failed replacement cannot erase an existing shared cover, and text edits omit it', async t => {
  const { p, capture, prepare, room } = setup(t, 'recipes', true)
  const original = { id: 'r1', title: '苹果派', photo: ref }
  p.data.room = { code: 'ABCDEFGH', canEdit: true, recipes: [original] }
  const open = () => p.editListedDish(event({ list: 'library', id: 'r1' }))
  open()
  await p.saveDish()
  assert.ok(!('photo' in room.mock.calls[0].arguments[0].data.dish))
  assert.equal(prepare.mock.callCount(), 0)
  open()
  prepare.mock.mockImplementation(async () => { throw Error('offline') })
  await capture()
  await p.saveDish()
  assert.equal(room.mock.callCount(), 1)
  assert.equal(p.data.editor, true)
  assert.equal(original.photo, ref)
  assert.ok(p.data.editorMessage)
})

test('retake without another photo preserves the fridge and recipe originals, explicit removal still works', async t => {
  const { p, prepare } = setup(t, 'fridge', true)
  p.local.fridgeItems = [{ name: '苹果', storedDate: date, photo: ref }]
  p.setData(p.fridgeDateData(date, p.local.fridgeItems))
  p.local.dishes = [{ id: 'r', title: '苹果派', photo: ref }]
  for (const remove of [false, true]) {
    p.editFridgeItem(event({ name: '苹果' }))
    if (remove) p.clearFridgePhoto()
    else p.retakePhoto()
    await p.saveFridgeCapture()
    assert.equal(p.local.fridgeItems[0].photo, remove ? undefined : ref)
    p.editListedDish(event({ list: 'library', id: 'r' }))
    if (remove) p.removePhoto()
    else p.retakePhoto()
    await p.saveDish()
    assert.equal(p.local.dishes[0].photo, remove ? undefined : ref)
  }
  assert.equal(prepare.mock.callCount(), 0)
})

test('a single cloud household subject can be moved into the text field with quantity', async t => {
  const { p, capture, analyze } = setup(t, 'fridge', true)
  analyze.mock.mockImplementation(async () => ({ ingredients: [{ name: '保鲜盒', amount: 2, unit: '个' }] }))
  await capture()
  assert.equal(p.data.subject.kind, '生活用品')
  p.useFridgeSubject()
  assert.equal(p.data.fridgeText, '保鲜盒 2个')
  assert.deepEqual(p.data.fridgeCandidates, [])
  await p.saveFridgeCapture()
  assert.equal(p.local.fridgeItems[0].photo, ref)
  assert.equal(p.local.fridgeItems[0].name, '保鲜盒')
  assert.equal(p.local.fridgeItems[0].amount, 2)
})

test('a missing dish analysis response falls back locally and preserves the cloud ref', async t => {
  const { p, capture, analyze, subject, prepare } = setup(t, 'recipes', true)
  analyze.mock.mockImplementation(async () => { throw Error('offline') })
  await capture()
  assert.equal(subject.mock.callCount(), 1)
  assert.equal(p.data.dishPicks[0].name, '苹果')
  await p.analyzeDishPhoto()
  assert.equal(subject.mock.callCount(), 1)
  assert.equal(p.data.dishPicks[0].name, '苹果')
  p.useSubject()
  await p.saveDish()
  assert.equal(p.local.dishes[0].photo, ref)
  assert.equal(prepare.mock.callCount(), 1)
})

test('a shared upload outage stores a local retry file, never sends a local path and cleans it after success', async t => {
  const { p, capture, prepare, files, room, removed } = setup(t, 'fridge', true)
  p.data.room = { code: 'ABCDEFGH', canEdit: true }
  prepare.mock.mockImplementation(async () => { throw Error('offline') })
  await capture()
  await p.saveFridgeCapture()
  assert.equal(p.data.editor, true)
  assert.equal(p.data.fridgePhoto, saved)
  assert.equal(room.mock.callCount(), 0)
  assert.equal(files.saveFile.mock.callCount(), 1)
  assert.match(p.data.fridgeMessage, /暂存本机/)
  prepare.mock.mockImplementation(async () => ref)
  await p.saveFridgeCapture()
  assert.equal(prepare.mock.calls.at(-1).arguments[0], saved)
  assert.equal(prepare.mock.calls.at(-1).arguments[2].analyzeMode, undefined, 'a persistence retry only uploads the cutout')
  assert.equal(room.mock.calls[0].arguments[0].data.added[0].photo, ref)
  assert.equal(p.data.editor, false)
  assert.deepEqual(removed, [image, saved])
})

test('removing a failed upload keeps corrected local detections and typed items for a shared text save', async t => {
  const { p, capture, prepare, room, removed } = setup(t, 'fridge', true)
  p.data.room = { code: 'ABCDEFGH', canEdit: true }
  prepare.mock.mockImplementation(async () => { throw Error('offline') })
  await capture()
  assert.equal(p.data.fridgeCandidates[0].name, '苹果')
  p.editFridgeCandidate(event({ index: 0, field: 'name' }, '青苹果'))
  p.editFridgeCandidate(event({ index: 0, field: 'amount' }, '3'))
  p.editFridgeCandidate(event({ index: 0, field: 'unit' }, '个'))
  p.editFridgeText(event({}, '香蕉'))
  p.editFridgeRemark(event({}, '刚买的'))
  await p.saveFridgeCapture()
  assert.equal(room.mock.callCount(), 0)
  const uploads = prepare.mock.callCount()
  p.removePhoto()
  assert.deepEqual(removed, [image, saved])
  assert.equal(p.data.fridgeCandidates[0].name, '青苹果')
  assert.equal(p.data.fridgeText, '香蕉')
  assert.equal(p.data.fridgePhoto, '')
  await p.saveFridgeCapture()
  assert.equal(prepare.mock.callCount(), uploads)
  assert.deepEqual(room.mock.calls[0].arguments[0].data.added, [
    { name: '青苹果', amount: 3, unit: '个', storedDate: date, remark: '刚买的' },
    { name: '香蕉', amount: null, unit: '', storedDate: date, remark: '刚买的' }
  ])
  assert.equal(p.data.editor, false)
  assert.deepEqual(p.data.fridgeCandidates, [])
})

for (const target of ['fridge', 'recipes']) {
  test(target + ' times out a silent cloud classifier after 20s, uses one local result and ignores late results', async t => {
    const { p, capture, analyze, subject } = setup(t, target, true)
    const late = deferred()
    analyze.mock.mockImplementation(() => late.promise)
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const fridge = target === 'fridge'
    if (!fridge) await capture()
    const pending = fridge ? capture() : p.analyzeDishPhoto()
    await tick()
    const busy = fridge ? 'processingPhoto' : 'supplementing'
    if (!fridge) assert.equal(p.data.analyzing, false)
    assert.equal(p.data[busy], !fridge)
    if (fridge) assert.equal(p.data.fridgeCandidates[0].name, '苹果')
    t.mock.timers.tick(19999)
    await tick()
    assert.equal(subject.mock.callCount(), 1)
    t.mock.timers.tick(1)
    await tick()
    assert.equal(subject.mock.callCount(), 1)
    await pending
    assert.equal(p.data[busy], false)
    assert.equal(p.data[fridge ? 'fridgePhotoRef' : 'photoRef'], ref)
    late.resolve({ ingredients: [{ name: '香蕉' }] })
    await tick()
    assert.deepEqual(p.data[fridge ? 'fridgeCandidates' : 'dishPicks'].map(row => row.name), ['苹果'])
  })
}

for (const source of ['confirmed', 'grocery', 'stock']) {
  test(source + ' single food stays selected when cloud visual guesses disagree', async t => {
    const { p, capture, subject, prepare } = setup(t, 'fridge', true)
    const upload = combinedUpload(prepare)
    subject.mock.mockImplementationOnce(async () => ({ name: '香菜', kind: '食物', source }))
    const done = capture()
    await tick()
    upload.resolve({ engine: 'mobileclip', ingredients: [{ name: '饺子', confidence: .24 }, { name: '香菜', confidence: .23 }] })
    await done
    assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), ['香菜'])
    assert.deepEqual(p.data.fridgeAlternatives.map(row => row.name), ['饺子'])
    p.replaceFridgeCandidate(event({ index: 0 }))
    assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), ['饺子'])
  })
}

test('typing during an offline scan cannot silently add its late suggestion when saving', async t => {
  const { p, capture, subject } = setup(t)
  const local = deferred()
  subject.mock.mockImplementationOnce(() => local.promise)
  const done = capture()
  p.editFridgeText(event({}, '牛奶'))
  local.resolve(apple)
  await done
  assert.deepEqual(p.data.fridgeCandidates, [])
  await p.saveFridgeCapture()
  assert.deepEqual(p.local.fridgeItems.map(item => item.name), ['牛奶'])
})

test('a grocery response cannot reinsert typed items or displace the confirmed label after retry', async t => {
  const { p, capture, subject, prepare, room } = setup(t, 'fridge', true)
  p.data.room = { code: 'ABCDEFGH', canEdit: true }
  room.mock.mockImplementationOnce(async () => ({ result: { error: '保存失败' } }))
  p.editFridgeText(event({}, '鸡蛋'))
  const upload = combinedUpload(prepare)
  subject.mock.mockImplementationOnce(async () => ({ name: '红薯', kind: '食物', source: 'confirmed' }))
  const done = capture()
  await tick()
  upload.resolve({ engine: 'grocery', ingredients: [{ name: '鸡蛋', confidence: 1 }, { name: '土豆', confidence: .82 }] })
  await done
  assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), ['红薯'])
  assert.deepEqual(p.data.fridgeAlternatives.map(row => row.name), ['土豆'])
  await p.saveFridgeCapture()
  p.editFridgeText(event({}, '牛奶'))
  await p.saveFridgeCapture()
  assert.deepEqual(room.mock.calls[1].arguments[0].data.added.map(item => item.name), ['红薯', '牛奶'])
})

for (const edit of [false, true]) {
  test('a delayed label correction respects the first cloud result and editing state, edited=' + edit, async t => {
    const { p, capture, subject, prepare } = setup(t, 'fridge', true)
    const local = deferred(), upload = combinedUpload(prepare)
    subject.mock.mockImplementationOnce(() => local.promise)
    const done = capture()
    upload.resolve({ engine: 'mobileclip', ingredients: [{ name: '饺子', confidence: .22 }] })
    await tick()
    assert.equal(p.data.fridgeCandidates[0].name, '饺子')
    if (edit) p.editFridgeCandidate(event({ index: 0, field: 'name' }, '香葱'))
    local.resolve({ name: '香菜', kind: '食物', source: 'confirmed' })
    await done
    assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), [edit ? '香葱' : '香菜'])
    assert.deepEqual(p.data.fridgeAlternatives.map(row => row.name), edit ? [] : ['饺子'])
  })
}

for (const [short, full, amount] of [['小米', '小米椒', 50], ['猪肉', '猪肉梅干菜锅盔', 450]]) {
  test('legacy OCR retains the package quantity when a local match supplies the full label ' + full, async t => {
    const { p, capture, subject, prepare } = setup(t, 'fridge', true)
    const local = deferred(), upload = combinedUpload(prepare)
    subject.mock.mockImplementationOnce(() => local.promise)
    const done = capture()
    upload.resolve({ engine: 'ocr', ingredients: [{ name: short, amount, unit: '克' }] })
    await tick()
    assert.equal(p.data.fridgeCandidates[0].name, short)
    local.resolve({ name: full, kind: '食物', source: 'grocery' })
    await done
    assert.deepEqual(p.data.fridgeCandidates.map(row => [row.name, row.amount, row.unit]), [[full, amount, '克']])
    assert.deepEqual(p.data.fridgeAlternatives.map(row => row.name), [short])
  })
}

test('legacy apple juice ingredient text is not a second product unless measured separately', async t => {
  const { p, capture, prepare } = setup(t, 'fridge', true)
  for (const amount of [null, 2]) {
    const upload = combinedUpload(prepare)
    const done = capture()
    upload.resolve({ engine: 'ocr', ingredients: [{ name: '苹果汁', unit: '瓶' }, { name: '苹果', amount, unit: '个' }] })
    await done
    assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), amount ? ['苹果汁', '苹果'] : ['苹果汁'])
  }
})

test('default capture mode is unified photo+recognition+cutout without a 3-mode toggle', async t => {
  const { p } = setup(t, 'fridge', true)
  assert.equal(page.data.deviceOnly, false)
  assert.equal(p.changePhotoMode, undefined)
  assert.equal(p.localNamesOnly(), false)
})

test('a shutter freezes the current preview before releasing its listener and includes camera latency', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'] })
  const { p, subject, prepare } = setup(t, 'fridge', false)
  const preview = { match: { name: '苹果' } }
  const stop = t.mock.fn()
  p.frameWatch = { tracker: { current: () => preview, stop }, scope: p.fridgeScope }
  p.data.cameraHint = '苹果'
  let shutter
  wx.createCameraContext = () => ({ takePhoto(options) { shutter = options } })
  p.captureWithCamera()
  assert.equal(stop.mock.callCount(), 1)
  t.mock.timers.tick(58)
  await shutter.success({ tempImagePath: image })
  assert.equal(subject.mock.calls[0].arguments[1].preview, preview)
  assert.match(p.data.photoTiming, /58 毫秒/)
  assert.equal(prepare.mock.callCount(), 0)
  p.retakePhoto()
  await p.captureImage(({ success }) => success('wxfile://tmp_next.jpg'))
  assert.ok(!subject.mock.calls[1].arguments[1].preview)
})

test('removing or renaming an inventory entry clears obsolete remembered names', t => {
  const { p } = setup(t)
  p.fridgeScope = { stock: [{ name: '面包' }], examples: [{ name: '面包' }, { name: '香菜' }] }
  p.fridgeDateData(date, [{ name: '香菜' }, { name: '吐司' }])
  assert.deepEqual(p.fridgeScope.stock, [])
  assert.deepEqual(p.fridgeScope.examples, [{ name: '香菜' }])
})

test('an offline dish shows separate title and ingredient suggestions without any photo upload', async t => {
  const { p, subject, room, prepare, analyze, save, capture } = setup(t, 'recipes', false)
  p.data.room = { code: 'ABCDEFGH', canEdit: true, recipes: [] }
  p.editorRoomCode = p.data.room.code
  const dish = { name: '家常豆腐', kind: '食物', items: ['豆腐', '小葱', '豆腐'], source: 'dish' }
  subject.mock.mockImplementation(async () => dish)
  await capture()
  assert.equal(subject.mock.callCount(), 1)
  assert.equal(subject.mock.calls[0].arguments[1].dish, true)
  assert.equal(subject.mock.calls[0].arguments[1].quickOnly, false)
  assert.equal(p.data.draft.title, '')
  assert.deepEqual(p.data.dishPicks.map(row => row.name), ['豆腐', '小葱'])
  p.useSubject()
  p.pickIngredient(event({ index: 0 }))
  await p.analyzeDishPhoto()
  assert.equal(subject.mock.calls[1].arguments[1].quickOnly, false)
  assert.deepEqual(p.data.dishPicks.map(row => row.name), ['小葱'])
  assert.equal(p.data.draft.title, dish.name)
  await p.saveDish()
  assert.equal(room.mock.callCount(), 0)
  assert.ok(p.data.editorMessage)
  for (const fn of [prepare, analyze]) assert.equal(fn.mock.callCount(), 0)
  assert.equal(save.mock.callCount(), 1)
})

test('dish suggestions stay editable while a cloud cutout is pending and survive a weak tofu guess', async t => {
  const { p, capture, subject, prepare, analyze } = setup(t, 'recipes', true)
  const remote = deferred()
  prepare.mock.mockImplementation(() => remote.promise)
  subject.mock.mockImplementation(async () => ({ name: '家常豆腐', kind: '食物', items: ['豆腐', '小葱'], source: 'dish' }))
  analyze.mock.mockImplementation(async () => ({ engine: 'mobileclip', ingredients: ['豆腐干', '豆干', '豆腐', '辣椒'] }))
  const pending = capture()
  await tick()
  assert.deepEqual(p.data.dishPicks.map(row => row.name), ['豆腐', '小葱'])
  assert.equal(p.data.photoRef, '')
  p.editDraft(event({ field: 'title' }, '妈妈做的豆腐'))
  p.pickIngredient(event({ index: 0 }))
  remote.resolve(ref)
  await pending
  await p.analyzeDishPhoto()
  assert.equal(p.data.draft.title, '妈妈做的豆腐')
  assert.deepEqual(p.data.draft.ingredients.map(row => row.name), ['豆腐'])
  assert.deepEqual(p.data.dishPicks.map(row => row.name), ['小葱', '辣椒'])
  assert.equal(prepare.mock.callCount(), 1)
})

test('a close or retake interrupts a delayed dish preview and old cutout', async t => {
  const { p, capture, prepare, subject } = setup(t, 'recipes', true)
  const classify = deferred(), cloud = deferred()
  prepare.mock.mockImplementationOnce(() => cloud.promise)
  subject.mock.mockImplementationOnce(() => classify.promise)
  const pending = capture()
  const cancelled = subject.mock.calls[0].arguments[1].cancelled
  p.retakePhoto()
  assert.equal(cancelled(), true)
  classify.resolve({ name: '旧建议', source: 'dish', kind: '食物', items: ['豆腐'] })
  cloud.resolve(ref)
  await pending
  assert.ok(!p.data.photoRef && !p.data.subject)
  assert.deepEqual(p.data.dishPicks, [])
})

test('sauce labels suppress packaging words while retaining amount and separately measured items', async t => {
  const { p, capture, prepare } = setup(t, 'fridge', true)
  for (const [ingredients, names] of [
    [['挤挤瓶', '蚝油'], ['蚝油']],
    [['海天屯毛汤', '海天上等耗油', '济挤瓶'], ['蚝油']],
    [['黄豆', { name: '黄豆酱', amount: 800, unit: '克' }], ['黄豆酱']],
    [[{ name: '黄豆', amount: 2, unit: '袋' }, '黄豆酱'], ['黄豆', '黄豆酱']],
    [['挤挤瓶'], ['挤挤瓶']]
  ]) {
    const upload = combinedUpload(prepare)
    const pending = capture()
    upload.resolve({ engine: 'ocr', ingredients })
    await pending
    assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), names)
    if (names[0] === '黄豆酱') assert.equal(p.data.fridgeCandidates[0].amount, 800)
    if (names[0] === '蚝油') assert.equal(p.data.fridgeCandidates[0].category, '调味品')
  }
})

test('timing reports shutter, first rendered suggestion and cutout without resetting on cloud completion', async t => {
  const { p, prepare, subject } = setup(t, 'fridge', true)
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 1000 })
  const update = p.setData
  p.setData = function(patch, done) { update.call(this, patch); done?.() }
  const upload = combinedUpload(prepare), local = deferred()
  subject.mock.mockImplementationOnce(() => local.promise)
  let shutter
  p.captureImage(({ success }) => { shutter = success }, { inlineCamera: true })
  t.mock.timers.tick(83)
  const pending = shutter(image)
  t.mock.timers.tick(16)
  local.resolve(apple)
  await tick()
  assert.match(p.data.photoBreakdown, /拍摄 83 ms.*首个建议 99 ms/)
  t.mock.timers.tick(4301)
  upload.resolve({ engine: 'ocr', ingredients: [apple] })
  await pending
  await tick()
  assert.match(p.data.photoBreakdown, /云端结果 4400 ms/)
  assert.doesNotMatch(p.data.photoBreakdown, /抠图显示/)
  t.mock.timers.tick(17)
  p.onPhotoLoaded({ currentTarget: { dataset: { capture: p.data.captureTime, layer: 'cloud' } } })
  assert.match(p.data.photoBreakdown, /首个建议 99 ms.*抠图显示 4417 ms/)
})

test('a slow optional dish request never disables the form or restores an edited ingredient', async t => {
  const { p, capture, analyze } = setup(t, 'recipes', true)
  await capture()
  const pending = deferred()
  analyze.mock.mockImplementationOnce(() => pending.promise)
  const first = p.analyzeDishPhoto()
  await p.analyzeDishPhoto()
  await tick()
  assert.equal(analyze.mock.callCount(), 1)
  assert.ok(p.data.supplementing && !p.data.analyzing)
  p.pickIngredient(event({ index: 0 }))
  p.editIngredient(event({ index: 0, field: 'name' }, '青椒'))
  p.editDraft(event({ field: 'title' }, '自家菜'))
  assert.equal(p.data.supplementing, false)
  pending.resolve({ ingredients: ['大蒜', '洋葱'] })
  await first
  assert.deepEqual(p.data.dishPicks, [])
  assert.equal(p.data.draft.ingredients[0].name, '青椒')
  assert.equal(p.data.draft.title, '自家菜')
})

test('fallback native shutter uses normal quality and album picks retain full quality', async t => {
  const { p } = setup(t, 'recipes', true)
  const photos = [], types = []
  wx.createCameraContext = () => ({ takePhoto({ quality }) { photos.push(quality) } })
  wx.chooseMedia = ({ sizeType, fail }) => { types.push(sizeType); fail({ errMsg: 'cancel' }) }
  p.captureWithCamera()
  assert.equal(p.data.shutterPending, true)
  p.clearCaptureSelection()
  assert.equal(p.data.shutterPending, false)
  p.chooseFromAlbum()
  p.data.editingDishId = 'already-saved'
  p.captureWithCamera()
  p.clearCaptureSelection()
  p.chooseFromAlbum()
  assert.deepEqual(photos, ['normal', 'normal'])
  assert.deepEqual(types, [['original'], ['original']])
})

test('a transparent thumbnail is generated after rendering, never replaces the original and expires on retake', async t => {
  const { p, capture, subject } = setup(t, 'fridge', false)
  p.active = true
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const setData = p.setData
  p.setData = function(values, done) { setData.call(this, values); done?.() }
  const render = t.mock.fn(() => 'data:image/png;base64,xyz')
  subject.mock.mockImplementation(async (_, options) => {
    options.onSticker(render)
    return { name: '蚝油', kind: '食物', source: 'package' }
  })
  await capture()
  assert.equal(p.data.fridgeCandidates[0].name, '蚝油')
  assert.equal(render.mock.callCount(), 0)
  t.mock.timers.tick(2)
  assert.ok(p.data.localSticker)
  assert.equal(p.data.fridgePhoto, image)
  p.retakePhoto()
  assert.equal(p.data.localSticker, '')
  await capture()
  p.retakePhoto()
  t.mock.timers.tick(2)
  assert.equal(render.mock.callCount(), 1)
})

test('recipe memory is populated only on a successful save and receives only the confirmed title', async t => {
  const { p, capture, subject } = setup(t, 'recipes', false)
  const remember = t.mock.fn()
  subject.mock.mockImplementation(async (_path, options) => {
    options.onFeatures(remember)
    return null
  })
  await capture()
  p.editDraft(event({ field: 'title' }, '自家拌面'))
  const save = p.saveLocal
  p.saveLocal = () => false
  await p.saveDish()
  assert.equal(remember.mock.callCount(), 0)
  p.saveLocal = save
  await p.saveDish()
  assert.deepEqual(remember.mock.calls.map(c => c.arguments), [['自家拌面']])
})

test('hiding during an inline shutter cancels its timer and rejects a late upload', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'] })
  const { p, prepare, removed } = setup(t, 'recipes', true)
  let shutter
  wx.createCameraContext = () => ({ takePhoto(options) { shutter = options } })
  wx.chooseMedia = () => assert.fail('no system camera after hiding')
  p.captureWithCamera()
  p.onHide()
  t.mock.timers.tick(5500)
  await shutter.success({ tempImagePath: image })
  assert.equal(prepare.mock.callCount(), 0)
  assert.equal(p.captureSelection, null)
  assert.deepEqual(removed, [image])
})

test('a system photo picker survives the page hide it causes', async t => {
  const { p } = setup(t, 'recipes', true)
  let picker
  wx.chooseMedia = options => { picker = options }
  p.chooseFromAlbum()
  const pending = p.captureSelection
  p.onHide()
  assert.ok(pending)
  assert.equal(p.captureSelection, pending)
  picker.fail({ errMsg: 'cancel' })
  assert.equal(p.captureSelection, null)
})

test('a local recipe matte is temporary and cannot hide the downloaded cover', async t => {
  const { p, subject, prepare, preview } = setup(t, 'recipes', true)
  p.active = true
  const setData = p.setData
  p.setData = function(values, done) { setData.call(this, values); done?.() }
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const upload = deferred()
  const sticker = 'data:image/png;base64,preview'
  prepare.mock.mockImplementationOnce(async (_, remote, options) => {
    const uploaded = await upload.promise
    options.onCutout(true)
    return uploaded
  })
  preview.mock.mockImplementationOnce(async () => 'wxfile://usr/final.png')
  subject.mock.mockImplementation(async (_, options) => {
    options.onSticker(() => sticker)
    return { kind: '食物', source: 'semantic', name: '炒面', items: [] }
  })
  const capture = p.captureImage(({ success }) => success(image))
  await tick()
  t.mock.timers.tick(1)
  assert.equal(p.data.localSticker, sticker)
  assert.equal(p.data.photo, image)
  assert.equal(p.captureDraft.path, image)
  assert.equal(prepare.mock.calls[0].arguments[0], image)
  upload.resolve(ref)
  await capture
  await tick()
  assert.equal(p.data.localSticker, '')
  assert.equal(p.data.photo, 'wxfile://usr/final.png')
  assert.equal(p.data.photoRef, ref)
  assert.equal(p.captureDraft.path, image)
})

test('a dish matte cannot arrive after retake or replace a non-food photo', async t => {
  const { p, subject, capture } = setup(t, 'recipes', false)
  p.active = true
  const setData = p.setData
  p.setData = function(values, done) { setData.call(this, values); done?.() }
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const render = t.mock.fn(() => 'data:image/png;base64,preview')
  let kind = '宠物'
  subject.mock.mockImplementation(async (_, options) => {
    options.onSticker(render)
    return { kind, name: kind === '食物' ? '炒面' : '猫', source: 'semantic' }
  })
  await capture()
  t.mock.timers.tick(1)
  assert.equal(render.mock.callCount(), 0)
  p.retakePhoto()
  kind = '食物'
  await capture()
  p.retakePhoto()
  t.mock.timers.tick(1)
  assert.equal(render.mock.callCount(), 0)
  assert.equal(p.data.localSticker, '')
})

test('cached pantry compares visual scores after typed echoes, keeping one savable item and unique alternatives', async t => {
  const { p, prepare, subject, analyze } = setup(t, 'fridge', true)
  renderCallbacks(p)
  const cases = [
    { score: .235, second: .220 }, { score: .235 }, { score: .26, second: .259 },
    { score: .234, local: true }, { score: .25, second: .236, local: true },
    { score: .22, first: { confidence_calibrated: .9 } },
    { score: .35, first: { decision: 'review' }, local: true },
    { score: .21, response: { decision: 'accept' } },
    { score: .31, response: { confidence_calibrated: .3 }, local: true },
    { score: .35, source: 'confirmed', local: true },
    { score: .31, response: { engine: 'fallback' }, local: true },
    { score: .32, second: .3, runner: '苹果' },
    { score: .31, second: .30, response: { engine: 'fastnet' } }
  ]
  for (const { score, second, first, response, source = 'pantry', local = false, runner = '黄瓜' } of cases) {
    p.data.fridgeText = '鸡蛋'
    const upload = combinedUpload(prepare)
    const now = Date.now()
    const capture = p.captureFrame({ jpeg: image, at: now - 15, match: { ...apple, source } }, now)
    const ingredients = [{ name: '鸡蛋', confidence: 1 }, { name: '西红柿', confidence: score, ...first }]
    if (second) ingredients.push({ name: runner, confidence: second })
    upload.resolve({ engine: 'mobileclip', ingredients, ...response })
    await capture
    const primary = local ? '苹果' : '番茄'
    const expected = [local ? '番茄' : '苹果', ...(second && runner !== '苹果' ? [runner] : [])]
    assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), [primary], JSON.stringify(ingredients))
    assert.deepEqual(p.data.fridgeAlternatives.map(row => row.name).sort(), expected.sort())
    assert.equal(p.data.localPhoto, local)
    assert.equal(Boolean(p.captureDraft.cloudShown), !local)
  }
  assert.equal(subject.mock.callCount(), 0)
  assert.equal(analyze.mock.callCount(), 0)
  await p.saveFridgeCapture()
  assert.deepEqual(p.local.fridgeItems.map(row => row.name), ['番茄', '鸡蛋'])
})

test('fastnet respects explicit multi-object results and keeps typed text separate', async t => {
  const { p, prepare, capture } = setup(t, 'fridge', true)
  p.data.fridgeText = '鸡蛋'
  const upload = combinedUpload(prepare)
  const pending = capture()
  upload.resolve({ engine: 'fastnet', single_subject: false, ingredients: ['鸡蛋', '牛奶', '土豆'] })
  await pending
  assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), ['牛奶', '土豆'])
  assert.deepEqual(p.data.fridgeAlternatives, [])
})

for (const edit of ['typed', 'erased', 'before-tap', 'offline']) {
  test('late fridge crop keeps manual input and never starts a new scan: ' + edit, async t => {
    const online = edit !== 'offline'
    const { p, subject, prepare, analyze } = setup(t, 'fridge', online)
    p.active = true
    const crop = 'data:image/jpeg;base64,/9j/CROP'
    const focus = deferred()
    p.captureDraft = { path: image, started: Date.now() }
    p.chooseDishArea()
    if (edit === 'before-tap') p.data.fridgeText = '牛奶'
    p.createSelectorQuery = () => ({
      select() { return this },
      boundingClientRect(cb) { cb({ left: 0, top: 0, width: 200, height: 200 }); return this },
      exec() {}
    })
    const render = t.mock.method(require('../miniprogram/dishmodel/crop-box'), 'renderCropJpeg', () => focus.promise)
    prepare.mock.mockImplementationOnce(async (_, remote, opts) => {
      opts.onCutout(true)
      return ref
    })
    await p.onFocusLoaded({ currentTarget: { dataset: { capture: p.data.captureTime } }, detail: { width: 800, height: 800 } })
    const centered = p.data.focusBox
    await p.focusDish({ detail: { x: 75, y: 80 } })
    assert.ok(p.data.focusBox.left < centered.left)
    assert.equal(render.mock.callCount(), 0)
    const pending = p.cutoutFocusedDish()
    assert.equal(p.data.cropping, true)
    assert.deepEqual(render.mock.calls.map(c => c.arguments), [[image, p.captureDraft.box]])
    if (edit !== 'before-tap') p.editFridgeText(event({}, '牛奶'))
    if (edit === 'erased') p.editFridgeText(event({}, ''))
    focus.resolve(crop)
    await pending
    assert.equal(p.captureDraft.origPath, image)
    await tick()
    assert.equal(p.captureDraft.path, crop)
    assert.equal(p.captureDraft.manual, true)
    assert.equal(p.data.tablePhoto, false)
    assert.equal(p.data.processingPhoto, false)
    assert.equal(p.data.fridgeText, edit === 'erased' ? '' : '牛奶')
    assert.deepEqual(p.data.fridgeCandidates, [])
    assert.equal(p.data.subject, null)
    assert.equal(subject.mock.callCount(), 0)
    assert.equal(prepare.mock.callCount(), Number(online))
    assert.equal(analyze.mock.callCount(), 0)
    if (online) {
      assert.equal(prepare.mock.calls[0].arguments[0], crop)
      const options = prepare.mock.calls[0].arguments[2]
      assertCaptureUpload(options, 'fridge')
      options.onAnalysis({ ingredients: [apple] })
      assert.equal(p.captureDraft.safetyText, p.data.fridgeText)
      assert.deepEqual(p.data.fridgeCandidates, [])
      assert.equal(p.data.fridgeText, edit === 'erased' ? '' : '牛奶')
      assert.equal(p.data.cloudPhoto, true)
    }
    await p.saveFridgeCapture()
    assert.deepEqual((p.local.fridgeItems || []).map(x => x.name), edit === 'erased' ? [] : ['牛奶'])
  })
}

test('a late menu cover updates the menu but leaves selection, original view and capture drafts intact', t => {
  const { p } = setup(t, 'recipes')
  p.skippedIngredients = new Set()
  p.syncBackendMarket = () => {}
  const hydrate = t.mock.method(media, 'hydratePhotoItems', items => items)
  t.mock.method(media, 'getCachedPath', () => 'cloud.png')
  p.data.photoRef = ref
  const menu = [{ title: '蛋炒饭', photo: '', ingredients: [] }]
  for (const state of ['tablePhoto', 'showFrameSource', 'captureDraft', 'editing']) {
    page.applyDishes.call(p, menu)
    p.data.photo = image
    p.data.tablePhoto = state === 'tablePhoto'
    p.data.showFrameSource = state === 'showFrameSource'
    p.captureDraft = state === 'captureDraft' ? { path: image } : null
    hydrate.mock.calls.at(-1).arguments[1]([{ ...menu[0], photo: 'menu.png' }])
    assert.equal(p.data.collabCoverPhoto, 'menu.png')
    assert.equal(p.data.photo, state === 'editing' ? 'cloud.png' : image)
  }
})

for (const original of [false, true]) {
  test('cloud cutout failure preserves the local sticker and original toggle, original=' + original, async t => {
    const { p, prepare } = setup(t, 'fridge', true)
    const upload = deferred()
    prepare.mock.mockImplementationOnce(async (_, remote, opts) => {
      await upload.promise
      opts.onCutout(false)
      opts.onAnalysis({ engine: 'mobileclip', ingredients: [{ ...apple, confidence: .32 }] })
      return ref
    })
    const pending = p.captureFrame({ jpeg: image, sticker: 'local.png', match: apple, at: Date.now() }, Date.now())
    if (original) p.showOriginal()
    upload.resolve()
    await pending
    await tick()
    assert.equal(p.data.fridgePhotoRef, ref)
    assert.equal(p.data.fridgePhoto, image)
    assert.equal(p.data.cloudPhoto, false)
    assert.equal(p.data.showFrameSource, original)
    assert.equal(p.data.localSticker, original ? '' : 'local.png')
    p.showOriginal()
    assert.equal(p.data.localSticker, original ? 'local.png' : '')
    p.showOriginal()
    assert.equal(p.data.localSticker, original ? '' : 'local.png')
  })
}

test('cloud upgrade while viewing the original defers cutout timing until the cloud image is visible', async t => {
  const { p, prepare } = setup(t, 'recipes', true)
  const upload = combinedUpload(prepare)
  const pending = p.captureFrame({ jpeg: image, sticker: 'local.png', match: apple, at: Date.now() }, Date.now())
  p.showOriginal()
  upload.resolve({ ingredients: [] })
  await pending
  await tick()
  assert.equal(p.data.photo, image)
  assert.equal(p.data.cloudPhoto, true)
  const loaded = layer => p.onPhotoLoaded(event({ capture: p.data.captureTime, layer }))
  loaded('cloud')
  loaded('original')
  assert.equal(p.captureDraft.previewShown, undefined)
  p.showOriginal()
  assert.equal(p.data.photo, 'wxfile://usr/cutout.png')
  assert.equal(p.data.localSticker, '')
  loaded('cloud')
  assert.ok(p.captureDraft.previewShown)
})

for (const early of [false, true]) {
  test('a late local table verdict cannot erase cloud dish or cutout, analysis before upload=' + early, async t => {
    const { p, prepare, subject, capture } = setup(t, 'recipes', true)
    const local = deferred(), upload = deferred()
    const dish = { name: '家常豆腐', kind: '食物', source: 'semantic', items: ['豆腐'] }
    subject.mock.mockImplementationOnce(() => local.promise)
    prepare.mock.mockImplementationOnce(async (_, remote, opts) => {
      opts.onAnalysis({ engine: 'fastnet', subject: dish })
      if (early) await upload.promise
      opts.onCutout(true)
      return ref
    })
    const pending = capture()
    await tick()
    if (!early) assert.equal(p.data.subject.name, dish.name)
    local.resolve({ table: true })
    await tick()
    upload.resolve()
    await pending
    assert.equal(p.data.tablePhoto, false)
    assert.equal(p.data.subject.name, dish.name)
    assert.deepEqual(p.data.dishPicks.map(row => row.name), ['豆腐'])
    assert.equal(p.data.photo, 'wxfile://usr/cutout.png')
  })
}

test('cloud verification uses a persisted photo or its selected crop after the temp path was released', async t => {
  const { p } = setup(t, 'recipes', true)
  const preview = t.mock.method(media, 'previewRecipe', async () => ({ subject: { ...apple, source: 'semantic' } }))
  for (const focused of [false, true]) {
    p.captureDraft = { path: '', saved, failed: true, nameOnly: !focused, table: focused, focusPath: focused ? 'crop.jpg' : '' }
    await p.previewCloudDish()
    assert.equal(preview.mock.calls.at(-1).arguments[0], focused ? 'crop.jpg' : saved)
    assert.equal(p.data.subject.name, apple.name)
    assert.equal(p.data.supplementing, false)
  }
  assert.equal(preview.mock.callCount(), 2)
})

test('local pantry alternatives keep model rank, filling only missing slots from the correction group', async t => {
  const { p, capture, subject } = setup(t)
  for (const [alternatives, expected] of [
    [['梨', '桃子'], ['梨', '桃子']], [['梨', '梨', '苹果'], ['梨', '番茄']], [['彩椒'], ['彩椒', '番茄']]
  ]) {
    const match = { ...apple, source: 'pantry', alternatives }
    subject.mock.mockImplementationOnce(async () => match)
    await capture()
    assert.deepEqual(p.data.subject.alternatives, expected)
    await p.captureFrame({ jpeg: image, match, at: Date.now() }, Date.now())
    assert.deepEqual(p.data.subject.alternatives, expected)
  }
})
