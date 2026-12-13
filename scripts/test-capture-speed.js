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

function setup(t, target = 'fridge') {
  const removed = []
  const files = {
    unlink({ filePath }) { removed.push(filePath) },
    saveFile: t.mock.fn(({ success }) => success({ savedFilePath: saved }))
  }
  const request = t.mock.fn(options => options.fail({ errMsg: 'offline' }))
  const room = t.mock.fn(async () => ({ result: { room: { items: [], revision: 1 } } }))
  global.getApp = () => ({ globalData: { cloudReady: true } })
  global.wx = {
    showToast() {}, getFileSystemManager: () => files,
    request, cloud: { callContainer: request, callFunction: room }
  }
  const p = {
    ...page, editorRoomCode: '', fridgeScope: {}, local: { dishes: [], dayMenus: {} },
    data: { ...structuredClone(page.data), editor: true, editorMode: 'camera', editorTarget: target,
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
  // A configured service must not change how a new photo is handled.
  t.mock.method(api, 'isConfigured', () => true)
  const upload = t.mock.method(api, 'uploadCollabMedia', async () => ({ ref }))
  const prepare = t.mock.method(media, 'preparePhotoForSync', async () => ref)
  const save = t.mock.method(media, 'savePhoto')
  t.after(() => {
    p.releaseCapture()
    delete global.getApp
    delete global.wx
    assert.equal(request.mock.callCount(), 0, 'no remote recognition')
    assert.equal(upload.mock.callCount(), 0, 'no media upload')
    assert.equal(prepare.mock.callCount(), 0, 'no cutout or implicit sync')
    for (const call of room.mock.calls) assert.equal(call.arguments[0].name, 'menuRoom')
    for (const call of save.mock.calls) assert.equal(call.arguments[1], false)
  })
  return { p, capture, removed, subject, files, room, save }
}

test('camera and album both show the original immediately and only run the local classifier', async t => {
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
  assert.deepEqual(subject.mock.calls.map(c => c.arguments), [[image], [next]])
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
    test('shared ' + target + (editing ? ' edit' : ' add') + ' confirms text and icons without a photo', async t => {
      const { p, capture, removed, room, save } = setup(t, target)
      const old = { id: 'old', version: 2, title: '原菜名', photo: ref }
      p.editorRoomCode = 'ABCDEFGH'
      p.data.room = { code: p.editorRoomCode, dishes: [old], recipes: [old] }
      if (editing) {
        if (target === 'fridge') {
          p.data.fridgeItems = [{ name: '苹果', photoRef: ref, photo: 'old.png' }]
          p.editFridgeItem(event({ name: '苹果' }))
        } else {
          p.editListedDish(event({ list: target === 'menu' ? 'menu' : 'library', id: old.id }))
        }
      }
      await capture()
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
      assert.doesNotMatch(JSON.stringify(body), /wxfile|tmp_first|old.png|photoRef|collab-media:\/\/m_|data_base64/)
      if (target === 'fridge') {
        assert.equal(body.action, 'changeFridge')
        const item = editing ? body.updated.item : body.added[0]
        assert.equal(item.name, '苹果')
        assert.equal(item.amount, 2)
        assert.equal(item.remark, '早餐')
        if (item.photo) assert.equal(item.photo, media.matchIngredientMediaRef('苹果'))
      } else {
        assert.equal(body.action, (editing ? 'update' : 'add') + (target === 'recipes' ? 'Recipe' : ''))
        assert.equal(body.dish.title, '苹果派')
        assert.equal(body.dish.remark, '早餐')
        assert.ok(!('photo' in body.dish))
      }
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
  await p.saveFridgeCapture()
  assert.equal(p.data.editor, true)
  assert.equal(p.local.fridgeItems, undefined)
  p.useFridgeSubject(event({ food: '番茄' }))
  assert.equal(p.data.fridgeText, '番茄')
  assert.equal(p.data.subject, null)
  await p.saveFridgeCapture()
  assert.equal(p.local.fridgeItems[0].name, '番茄')
  assert.equal(p.local.fridgeItems[0].photo, saved)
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

test('a personal plan retains the photo even with a shared menu open', async t => {
  const { p, capture, room } = setup(t, 'planner')
  p.data.room = { code: 'ABCDEFGH', dishes: [] }
  p.data.activePlanDay = { id: 'day1', dishes: [] }
  p.data.planDays = [p.data.activePlanDay]
  await capture()
  p.useSubject()
  await p.saveDish()
  assert.equal(p.data.activePlanDay.dishes[0].photo, saved)
  assert.equal(room.mock.callCount(), 0)
})

test('failed shared write keeps the original for a text-only retry', async t => {
  const { p, capture, room, removed, save } = setup(t, 'recipes')
  p.editorRoomCode = 'ABCDEFGH'
  p.data.room = { code: p.editorRoomCode, recipes: [] }
  room.mock.mockImplementationOnce(async () => ({ result: { error: '保存失败' } }))
  await capture()
  p.useSubject()
  await p.saveDish()
  assert.equal(p.data.editor, true)
  assert.equal(p.data.photo, image)
  assert.deepEqual(removed, [])
  await p.saveDish()
  assert.equal(p.data.editor, false)
  assert.equal(room.mock.callCount(), 2)
  for (const call of room.mock.calls) assert.ok(!('photo' in call.arguments[0].data.dish))
  assert.equal(save.mock.callCount(), 0)
  assert.deepEqual(removed, [image])
})

test('a text edit keeps a shared cover or bundled asset but never syncs an old local file', async t => {
  const { p, room, save } = setup(t, 'recipes')
  p.editorRoomCode = 'ABCDEFGH'
  for (const photo of [ref, '/assets/dishes/hz0067.jpg', saved]) {
    p.data.room = { code: p.editorRoomCode, recipes: [{ id: 'old', title: '苹果派', photo }] }
    p.editListedDish(event({ list: 'library', id: 'old' }))
    p.editDraft(event({ field: 'remark' }, '少糖'))
    await p.saveDish()
    assert.equal(p.data.editor, false, p.data.editorMessage)
    const { dish } = room.mock.calls.at(-1).arguments[0].data
    assert.equal(dish.remark, '少糖')
    assert.equal(dish.photo, photo === saved ? undefined : photo)
  }
  assert.equal(save.mock.callCount(), 0)
})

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
