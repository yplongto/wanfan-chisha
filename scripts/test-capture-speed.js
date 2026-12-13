const assert = require('node:assert/strict')
const test = require('node:test')
const api = require('../miniprogram/utils/backend-client')
const media = require('../miniprogram/utils/media-sync')
const review = require('../miniprogram/utils/photo-review')

let page
global.Page = handlers => { page = handlers }
require('../miniprogram/pages/index/index')
const image = 'wxfile://tmp_first.jpg'
const ref = 'collab-media://m_1234567890abcdef'
const apple = { name: '苹果', kind: '食物' }
const keyboard = { name: '键盘', kind: '生活用品' }
const event = (dataset = {}, value) => ({ currentTarget: { dataset }, detail: { value } })
const tick = () => new Promise(resolve => setImmediate(resolve))
function deferred() {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

function setup(t, target = 'fridge') {
  global.wx = { showToast() {} }
  const p = {
    ...page, editorRoomCode: '', fridgeScope: {}, local: { dishes: [], dayMenus: {} },
    data: { ...structuredClone(page.data), editor: true, editorMode: 'camera', editorTarget: target,
      photoOnline: true, todayKey: '2026-12-13', fridgeStoredDate: '2026-12-13' },
    setData(patch) {
      for (const [key, value] of Object.entries(patch)) {
        const parts = key.replace(/\[(\d+)\]/g, '.$1').split('.')
        const last = parts.pop()
        parts.reduce((obj, part) => obj[part], this.data)[last] = value
      }
    },
    saveLocal(changes) { Object.assign(this.local, changes); return true },
    saveDayMenu(items) { this.local.menu = items; return true },
    applyDishes() {}
  }
  const capture = (path = image) => {
    let callbacks
    p.captureImage(c => { callbacks = c })
    return callbacks.success(path)
  }
  t.mock.method(api, 'isConfigured', () => true)
  const upload = t.mock.method(media, 'preparePhotoForSync', async () => ref)
  const preview = t.mock.method(media, 'resolveMediaRef', async () => 'cover.png')
  const remove = t.mock.method(media, 'removeTempFile', () => {})
  const subject = t.mock.method(review, 'subject', async () => apple)
  const views = t.mock.method(review, 'makeViews', async (_, regions = true) => regions ? ['full', 'a', 'b'] : ['full'])
  const ask = t.mock.method(api, 'analyzeCollabPhoto', async () => ({
    engine: 'ocr', ingredients: [{ name: '牛奶', confidence: .94 }]
  }))
  t.after(() => p.releaseCapture())
  return { p, capture, upload, preview, remove, subject, views, ask }
}

test('original, local detection, thumbnail and upload start together; regions are opt-in', async t => {
  const { p, capture, upload, preview, remove, subject, views, ask } = setup(t)
  const local = deferred(), network = deferred()
  subject.mock.mockImplementation(() => local.promise)
  upload.mock.mockImplementation(() => network.promise)
  const done = capture()
  await tick()
  assert.equal(p.data.fridgePhoto, image)
  assert.equal(p.data.processingPhoto, true)
  assert.equal(p.data.fridgeBusy || p.data.analyzing, false)
  assert.deepEqual(subject.mock.calls[0].arguments, [image])
  assert.deepEqual(views.mock.calls[0].arguments, [image, false])
  assert.equal(upload.mock.callCount(), 1)
  assert.equal(ask.mock.callCount(), 0)
  p.editFridgeText(event({}, '手写'))
  local.resolve(apple)
  await tick()
  assert.equal(p.data.subject.name, '苹果')
  assert.equal(p.data.fridgeText, '手写')
  assert.equal(p.data.processingPhoto, false)
  assert.equal(p.data.scanMore, true)
  assert.equal(ask.mock.calls[0].arguments[0].data_base64, 'full')
  await done
  network.resolve(ref)
  await tick()
  assert.equal(p.data.fridgePhotoRef, ref)
  assert.equal(p.data.fridgePhoto, 'cover.png')
  assert.equal(preview.mock.callCount(), 1)
  assert.equal(remove.mock.callCount(), 0)
  await p.identifyFridgePhoto(event({ scan: 'regions' }))
  assert.equal(views.mock.calls[1].arguments[0], image)
  assert.notEqual(views.mock.calls[1].arguments[1], false)
  assert.deepEqual(ask.mock.calls.map(c => c.arguments[0].data_base64), ['full', 'a', 'b'])
  p.closeEditor()
  assert.deepEqual(remove.mock.calls.map(c => c.arguments[0]), [image])
})

for (const item of [keyboard, { name: '杯子', kind: '生活用品' }, { name: '猫', kind: '宠物' }]) {
  test(item.name + ' skips automatic ingredient requests, manual package reading works', async t => {
    const { p, capture, ask, subject } = setup(t)
    subject.mock.mockImplementation(async () => item)
    await capture()
    assert.equal(ask.mock.callCount(), 0)
    assert.equal(p.data.subject.name, item.name)
    await p.identifyFridgePhoto(event())
    assert.equal(ask.mock.callCount(), 1)
    assert.equal(p.data.fridgeCandidates[0].name, '牛奶')
  })
}

for (const target of ['fridge', 'menu', 'recipes']) {
  test(target + ' saves the in-flight upload once, without waiting for recognition or preview', async t => {
    const { p, capture, upload, preview, subject, remove } = setup(t, target)
    const network = deferred(), local = deferred(), cover = deferred()
    upload.mock.mockImplementation(() => network.promise)
    preview.mock.mockImplementation(() => cover.promise)
    subject.mock.mockImplementation(() => local.promise)
    capture()
    await tick()
    const fridge = target === 'fridge'
    if (fridge) p.editFridgeText(event({}, '鸡蛋'))
    else p.editDraft(event({ field: 'title' }, '炒鸡蛋'))
    const save = () => fridge ? p.saveFridgeCapture() : p.saveDish()
    const saved = save()
    await save()
    assert.ok(fridge ? p.data.fridgeBusy : p.data.saving)
    assert.equal(p.data.processingPhoto, false)
    network.resolve(ref)
    await saved
    assert.equal(upload.mock.callCount(), 1)
    const list = fridge ? p.local.fridgeItems : target === 'menu' ? p.local.menu : p.local.dishes
    assert.equal(list[0].photo, ref)
    assert.equal(p.data.editor, false)
    assert.deepEqual(remove.mock.calls.map(c => c.arguments[0]), [image])
    p.openAddDish()
    local.resolve(keyboard)
    cover.resolve('late.png')
    await tick()
    assert.ok(!p.data.subject && !p.data.photo && !p.data.fridgePhoto)
  })
}

test('automatic scan expires at five seconds; late responses lose to a manual scan', async t => {
  const { p, capture, ask } = setup(t)
  const slow = deferred(), manual = deferred()
  ask.mock.mockImplementationOnce(() => slow.promise)
  ask.mock.mockImplementationOnce(() => manual.promise, 1)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const done = capture()
  await tick()
  assert.equal(ask.mock.callCount(), 1)
  await p.identifyFridgePhoto(event())
  assert.equal(ask.mock.callCount(), 1)
  t.mock.timers.tick(5000)
  assert.equal(p.data.processingPhoto, false)
  await done
  const retry = p.identifyFridgePhoto(event())
  await p.identifyFridgePhoto(event())
  assert.equal(ask.mock.callCount(), 2)
  slow.resolve({ engine: 'ocr', ingredients: [{ name: '牛奶', confidence: .98 }] })
  await tick()
  assert.deepEqual(p.data.fridgeCandidates, [])
  assert.equal(p.data.processingPhoto, true)
  manual.resolve({ engine: 'ocr', ingredients: [{ name: '果汁', confidence: .98 }] })
  await retry
  assert.equal(p.data.processingPhoto, false)
  assert.deepEqual(p.data.fridgeCandidates.map(row => row.name), ['果汁'])
})

test('retake, remove and close invalidate picker, upload, classification and OCR callbacks', async t => {
  const { p, capture, ask, upload, remove, subject } = setup(t)
  const network = deferred(), first = deferred(), second = deferred()
  upload.mock.mockImplementationOnce(() => network.promise)
  ask.mock.mockImplementationOnce(() => first.promise)
  subject.mock.mockImplementation(path => path === image ? Promise.resolve(apple) : second.promise)
  capture()
  await tick()
  assert.equal(ask.mock.callCount(), 1)
  p.retakePhoto()
  assert.equal(p.data.photoOnline, false)
  p.changePhotoMode({ detail: { value: true } })
  const next = 'wxfile://tmp_second.jpg'
  capture(next)
  network.resolve('collab-media://m_aaaaaaaaaaaaaaaa')
  first.resolve({ engine: 'ocr', ingredients: [{ name: '旧照片', confidence: .95 }] })
  await tick()
  assert.equal(p.data.fridgePhotoRef, ref)
  assert.equal(p.data.processingPhoto, true)
  assert.deepEqual(p.data.fridgeCandidates, [])
  p.removePhoto()
  second.resolve(apple)
  let picker
  p.captureImage(c => { picker = c })
  p.closeEditor()
  p.openAddDish()
  picker.success('wxfile://tmp_late.jpg')
  await tick()
  assert.ok(!p.data.subject && !p.data.photo && !p.data.fridgePhoto && !p.data.processingPhoto)
  assert.deepEqual(remove.mock.calls.map(c => c.arguments[0]), [image, next, 'wxfile://tmp_late.jpg'])
})

test('original unknown, cover recognized before thumbnail finishes, no automatic food request', async t => {
  const { p, capture, ask, subject, views } = setup(t)
  const pending = deferred()
  subject.mock.mockImplementation(async path => path === image ? null : keyboard)
  views.mock.mockImplementationOnce(() => pending.promise)
  const done = capture()
  await tick()
  assert.equal(p.data.subject.name, '键盘')
  assert.equal(p.data.processingPhoto, false)
  pending.resolve(['late'])
  await done
  await tick()
  assert.equal(ask.mock.callCount(), 0)
})

test('failed preview keeps original; editing an existing fridge item does not rescan food', async t => {
  const { p, capture, ask, preview, views } = setup(t)
  p.data.editingFridgeName = '苹果'
  p.data.fridgeText = '苹果 1 个'
  p.local.fridgeItems = [{ name: '苹果', amount: 1, unit: '个' }]
  preview.mock.mockImplementation(async () => { throw Error('offline') })
  await capture()
  await tick()
  assert.equal(p.data.fridgePhoto, image)
  assert.equal(p.data.fridgePhotoRef, ref)
  assert.equal(views.mock.callCount() + ask.mock.callCount(), 0)
  p.editFridgeText(event({}, '苹果 2 个'))
  await p.saveFridgeCapture()
  assert.equal(p.local.fridgeItems[0].amount, 2)
  assert.equal(p.local.fridgeItems[0].photo, ref)
})

test('upload failure is recoverable; no temporary path is committed', async t => {
  const { p, capture, upload, remove } = setup(t, 'menu')
  const network = deferred()
  upload.mock.mockImplementationOnce(() => network.promise)
  upload.mock.mockImplementationOnce(async () => image, 1)
  await capture()
  p.useSubject()
  const first = p.saveDish()
  network.reject(Error('上传失败'))
  await first
  assert.equal(upload.mock.callCount(), 1)
  assert.equal(p.data.saving, false)
  assert.equal(p.data.photo, image)
  assert.match(p.data.editorMessage, /上传失败/)
  await p.saveDish()
  assert.equal(p.local.menu, undefined)
  assert.equal(remove.mock.callCount(), 0)
  await p.saveDish()
  assert.equal(p.local.menu[0].photo, ref)
  assert.equal(upload.mock.callCount(), 3)
})

test('offline capture only saves a persistent file and releases a discarded copy', async t => {
  const { p, capture, upload, ask } = setup(t, 'recipes')
  api.isConfigured.mock.mockImplementation(() => false)
  const saved = 'wxfile://store_apple.jpg'
  const deleted = []
  wx.getFileSystemManager = () => ({ unlink({ filePath }) { deleted.push(filePath) } })
  const save = t.mock.method(media, 'savePhoto', async () => saved)
  save.mock.mockImplementationOnce(async () => image)
  await capture()
  assert.equal(upload.mock.callCount() + ask.mock.callCount(), 0)
  p.useSubject()
  await p.saveDish()
  assert.equal(p.local.dishes.length, 0)
  assert.equal(p.data.editor, true)
  p.saveLocal = () => false
  await p.saveDish()
  assert.equal(p.data.photo, saved)
  p.closeEditor()
  assert.deepEqual(deleted, [saved])
})

test('manual dish scan uses one thumbnail, never overwrites edits and stops on retake', async t => {
  const { p, capture, ask, views, upload } = setup(t, 'recipes')
  const network = deferred(), result = deferred(), late = deferred()
  upload.mock.mockImplementation(() => network.promise)
  ask.mock.mockImplementationOnce(() => result.promise)
  ask.mock.mockImplementationOnce(() => late.promise, 1)
  await capture()
  p.editDraft(event({ field: 'title' }, '番茄炒蛋'))
  const scan = p.analyzeDraft()
  await tick()
  assert.equal(p.data.analyzing, false)
  assert.deepEqual(views.mock.calls[0].arguments, [image, false])
  assert.equal(ask.mock.calls[0].arguments[0].text, '')
  p.addIngredient()
  p.editIngredient(event({ index: 0, field: 'name' }, '香菜'))
  result.resolve({ engine: 'fallback', ingredients: [] })
  await scan
  assert.deepEqual(p.data.draft.ingredients.map(x => x.name), ['香菜'])
  p.analyzeDraft()
  p.retakePhoto()
  late.resolve({ engine: 'ocr', ingredients: [{ name: '旧照片', confidence: .99 }] })
  network.resolve(ref)
  await tick()
  assert.equal(views.mock.callCount(), 1)
  assert.deepEqual(p.data.dishPicks, [])
  assert.ok(!p.data.photo && !p.data.photoRef && !p.data.processingPhoto)
})

test('camera and album work with delayed WeChat callbacks, cancellation and rapid taps', async t => {
  const { p, remove, upload } = setup(t, 'menu')
  const shots = [], picks = []
  wx.createCameraContext = () => ({ takePhoto: options => shots.push(options) })
  wx.chooseMedia = options => picks.push(options)
  p.captureWithCamera()
  p.captureWithCamera()
  assert.equal(shots.length, 1)
  shots[0].success({ tempImagePath: image })
  assert.equal(p.data.photo, image)
  p.chooseFromAlbum()
  assert.deepEqual(picks[0].sizeType, ['original'])
  picks[0].fail({ errMsg: 'chooseMedia:fail cancel' })
  assert.equal(p.data.photo, image)
  p.chooseFromAlbum()
  p.closeEditor()
  picks[1].success({ tempFiles: [{ tempFilePath: 'wxfile://tmp_cancelled.jpg' }] })
  await tick()
  assert.ok(!p.data.photo && !p.data.subject && !p.data.processingPhoto)
  assert.equal(upload.mock.callCount(), 1)
  assert.deepEqual(remove.mock.calls.map(c => c.arguments[0]), [image, 'wxfile://tmp_cancelled.jpg'])
})

test('unavailable canvas falls back to the single pending media reference', async t => {
  const { p, capture, upload, views, ask } = setup(t)
  const pending = deferred()
  views.mock.mockImplementation(async () => { throw Error('no canvas') })
  upload.mock.mockImplementation(() => pending.promise)
  const done = capture()
  await tick()
  assert.equal(p.data.subject.name, '苹果')
  assert.equal(ask.mock.callCount(), 0)
  pending.resolve(ref)
  await done
  assert.equal(upload.mock.callCount(), 1)
  assert.equal(ask.mock.calls[0].arguments[0].media_id, ref.slice('collab-media://'.length))
  assert.equal(p.data.scanMore, false)
})

test('local default retains a real fridge photo and never sends image data, even on save', async t => {
  const { p, capture, upload, views, ask } = setup(t)
  assert.equal(page.data.photoOnline, false)
  p.data.photoOnline = page.data.photoOnline
  const saved = 'wxfile://store_apple.jpg'
  const save = t.mock.method(media, 'savePhoto', async () => saved)
  await capture()
  assert.equal(p.data.localPhoto, true)
  assert.match(p.data.photoTiming, /本机识别/)
  p.useFridgeSubject()
  assert.equal(p.data.fridgeText, '苹果')
  await p.identifyFridgePhoto(event())
  await p.saveFridgeCapture()
  assert.deepEqual(save.mock.calls[0].arguments, [image, false])
  assert.equal(p.local.fridgeItems[0].photo, saved)
  assert.equal(p.data.editor, false)
  assert.equal(p.data.localPhoto, false)
  assert.equal(upload.mock.callCount() + views.mock.callCount() + ask.mock.callCount(), 0)
})

test('saving or reopening a local recipe never silently converts the photo to an upload', async t => {
  const { p, capture, upload, ask } = setup(t, 'recipes')
  p.data.photoOnline = false
  const saved = 'wxfile://store_recipe.jpg'
  const save = t.mock.method(media, 'savePhoto', async () => saved)
  await capture()
  p.useSubject()
  await p.saveDish()
  assert.equal(p.local.dishes[0].photo, saved)
  assert.equal(await p.saveCapturePhoto(saved), saved)
  assert.ok(save.mock.calls.every(call => call.arguments[1] === false))
  assert.equal(upload.mock.callCount() + ask.mock.callCount(), 0)
})

test('single-photo enhancement reuses local result and source and leaves the next photo local', async t => {
  const { p, capture, upload, subject, remove, ask } = setup(t)
  p.data.photoOnline = false
  subject.mock.mockImplementation(async () => keyboard)
  await capture()
  p.data.fridgeText = '手工备注'
  await p.enhancePhoto()
  await p.captureDraft.upload
  await tick()
  assert.equal(p.data.fridgeText, '手工备注')
  assert.equal(p.data.localPhoto, false)
  assert.equal(p.data.photoOnline, false)
  assert.equal(p.data.hasOriginal, true)
  assert.equal(subject.mock.callCount(), 1)
  assert.equal(ask.mock.callCount(), 0)
  assert.equal(remove.mock.callCount(), 0)
  let urls
  wx.previewImage = args => { urls = args.urls }
  p.showOriginal()
  assert.deepEqual(urls, [image])
  p.clearFridgePhoto()
  await capture('wxfile://tmp_next.jpg')
  assert.equal(p.data.hasOriginal, false)
  assert.equal(p.data.localPhoto, true)
  assert.equal(upload.mock.callCount(), 1)
})

test('shared inventory will not save a device path or upload without opt-in', async t => {
  const { p, capture, upload, ask } = setup(t)
  p.data.photoOnline = false
  await capture()
  p.data.signedIn = p.data.cloudReady = true
  assert.equal(await p.prepareFridgePhoto(image), null)
  assert.match(p.data.fridgeMessage, /联网抠图识别/)
  assert.equal(upload.mock.callCount() + ask.mock.callCount(), 0)
  p.changePhotoMode({ detail: { value: true } })
  await capture('wxfile://tmp_next.jpg')
  assert.equal(upload.mock.callCount(), 1)
  assert.equal(ask.mock.callCount(), 1)
})

test('a local lookalike correction is manual, clears the wrong label and preserves edits', async t => {
  const { p, capture, ask, upload } = setup(t)
  p.data.photoOnline = false
  await capture()
  assert.deepEqual(p.data.subject.alternatives, ['番茄', '彩椒'])
  assert.equal(p.data.fridgeText, '')
  p.useFridgeSubject(event({ food: '番茄' }))
  assert.equal(p.data.fridgeText, '番茄')
  assert.equal(p.data.subject, null)
  assert.equal(ask.mock.callCount() + upload.mock.callCount(), 0)
})
