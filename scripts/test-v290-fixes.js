const assert = require('node:assert/strict')
const test = require('node:test')
const previewMatte = require('../miniprogram/dishmodel/preview-matte')
const live = require('../miniprogram/vision/live')
const matte = require('../miniprogram/utils/frame-matte')
const review = require('../miniprogram/utils/photo-review')
const { zoomStepsFor } = require('../miniprogram/utils/camera-preview')
const { region } = require('../miniprogram/utils/meal-scene')
const media = require('../miniprogram/utils/media-sync')
const viewfinder = require('../miniprogram/dishmodel/viewfinder')

let definition
global.Page = p => { definition = p }
require('../miniprogram/pages/index/index')
delete global.Page

test('preview-matte.addDieCutBorder adds crisp pure-white die-cut sticker rim and zeros outer RGB', () => {
  const w = 80, h = 80
  const data = new Uint8ClampedArray(w * h * 4)
  // Centered subject 20..60 with textured warm colors
  for (let y = 20; y < 60; y++) {
    for (let x = 20; x < 60; x++) {
      const p = (y * w + x) * 4
      data[p] = 180 + ((x + y) % 30)
      data[p + 1] = 120 + (x % 20)
      data[p + 2] = 60
      data[p + 3] = 255
    }
  }
  const out = previewMatte.addDieCutBorder({ width: w, height: h, data }, 6)
  assert.ok(out.width > 40 && out.height > 40)
  // Center remains original warm subject
  const cx = out.width >> 1, cy = out.height >> 1
  const cp = (cy * out.width + cx) * 4
  assert.equal(out.data[cp + 3], 255)
  assert.ok(out.data[cp] >= 180 && out.data[cp + 2] <= 70)
  // 3px outside the subject box is crisp solid pure white (#FFFFFF, alpha=255)
  const pad = (out.width - 40) >> 1
  const bp = ((pad - 3) * out.width + cx) * 4
  assert.equal(out.data[bp], 255)
  assert.equal(out.data[bp + 1], 255)
  assert.equal(out.data[bp + 2], 255)
  assert.equal(out.data[bp + 3], 255)
  // Outer corner is fully transparent with zeroed RGB
  assert.deepEqual([...out.data.slice(0, 4)], [0, 0, 0, 0])
})

test('preview-matte.isolateMask40 clears floating low-alpha dust even with single solid component', () => {
  const alpha = new Uint8Array(1600)
  for (let y = 12; y < 28; y++) for (let x = 12; x < 28; x++) alpha[y * 40 + x] = 255
  // Floating soft ghost scrap well outside the subject (alpha=72 < 104)
  for (let y = 34; y < 38; y++) for (let x = 4; x < 10; x++) alpha[y * 40 + x] = 72
  const clean = previewMatte.isolateMask40(alpha)
  assert.equal(clean[20 * 40 + 20], 255)
  assert.equal(clean[36 * 40 + 6], 0)
})

test('live.js caches mask-only predictions and defers JPEG encode via sticker() + encodeJpeg()', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 5000 })
  const jpegMock = t.mock.method(matte, 'original', () => 'data:image/jpeg;base64,/9j/FAST')
  const png = 'data:image/png;base64,iVBORw0KGgo=MASK'
  const mask = new Uint8Array(1600).fill(200)
  const tracker = live.tracking({}, () => {}, false, async () => ({ name: '', source: 'mask', mask }), null, null, () => png)
  const frame = { width: 160, height: 160, data: new Uint8Array(160 * 160 * 4).fill(88).buffer }
  await tracker.frame(frame)
  t.mock.timers.tick(60)
  await tracker.frame(frame)
  const fresh = tracker.grabFresh(260)
  assert.ok(fresh)
  assert.equal(fresh.match, null)
  assert.equal(fresh.mask, mask)
  // Calling sticker() paints instant cutout WITHOUT encoding 640px JPEG!
  assert.equal(fresh.sticker(), png)
  assert.equal(jpegMock.mock.callCount(), 0)
  // Deferred encodeJpeg() runs only when invoked asynchronously
  assert.equal(fresh.encodeJpeg(), 'data:image/jpeg;base64,/9j/FAST')
  assert.equal(jpegMock.mock.callCount(), 1)
  // Moving camera invalidates cached mask immediately
  const moved = { width: 160, height: 160, data: new Uint8Array(160 * 160 * 4).fill(210).buffer }
  t.mock.timers.tick(60)
  await tracker.frame(moved)
  assert.equal(tracker.grabFresh(260), null)
  tracker.stop()
})

test('camera zoom presets, setCameraZoom and pinch gesture clamp cleanly to maxZoom', t => {
  assert.deepEqual(zoomStepsFor(1), [])
  assert.deepEqual(zoomStepsFor(1.8), [1, 1.5])
  assert.deepEqual(zoomStepsFor(3.2), [1, 2, 3])
  assert.deepEqual(zoomStepsFor(6), [1, 2, 3, 5])
  const zooms = []
  global.wx = { createCameraContext: () => ({ setZoom({ zoom, success }) { zooms.push(zoom); success({ zoom }) } }) }
  t.after(() => { delete global.wx })
  const p = {
    ...definition, active: true, fridgeScope: {},
    data: { ...structuredClone(definition.data), editor: true, editorMode: 'camera', editorTarget: 'fridge' },
    setData(patch) { Object.assign(this.data, patch) }
  }
  p.onCameraReady({ detail: { maxZoom: 5 } })
  assert.equal(p.data.cameraMaxZoom, 5)
  assert.deepEqual(p.data.cameraZoomSteps, [1, 2, 3, 5])
  p.setCameraZoom({ currentTarget: { dataset: { zoom: 3 } } })
  assert.equal(p.data.cameraZoom, 3)
  assert.equal(zooms.at(-1), 3)
  // Two-finger pinch doubles zoom (3 -> 5 clamped)
  p.onCameraTouchStart({ touches: [{ clientX: 0, clientY: 0 }, { clientX: 100, clientY: 0 }] })
  p.onCameraTouchMove({ touches: [{ clientX: 0, clientY: 0 }, { clientX: 220, clientY: 0 }] })
  assert.equal(p.data.cameraZoom, 5)
  p.onCameraTouchEnd()
  p.stopCameraPreview()
})

test('meal-scene.region supports tight 28% crop for distant subjects', () => {
  const std = region(400, 600, { x: 100, y: 150, w: 200, h: 300 })
  const tight = region(400, 600, { x: 100, y: 150, w: 200, h: 300, tight: true })
  assert.equal(Math.round(std[2]), 180)
  assert.equal(Math.round(tight[2]), 112)
})

test('fridge subject selection (选主体) crops, exits tablePhoto, and re-uploads zoomed subject', async t => {
  const cropJpeg = 'data:image/jpeg;base64,/9j/ZOOMED'
  const upload = t.mock.method(media, 'preparePhotoForSync', async path => {
    assert.equal(path, cropJpeg)
    return 'collab-media://m_1122334455667788'
  })
  t.mock.method(media, 'resolveMediaRef', async () => 'wxfile://usr/zoomed.png')
  let call = 0
  t.mock.method(review, 'subject', async (_path, opts) => {
    call++
    if (call === 1 && opts.focus) {
      assert.equal(opts.focus.tight, true)
      opts.onFocus(cropJpeg)
      return null
    }
    return { name: '猫', kind: '宠物', source: 'semantic' }
  })
  const p = {
    ...definition, active: true, fridgeScope: {},
    data: { ...structuredClone(definition.data), editor: true, editorMode: 'camera', editorTarget: 'fridge', backendConfigured: true },
    setData(patch, done) { Object.assign(this.data, patch); done?.() },
    createSelectorQuery() {
      return {
        select() { return this },
        boundingClientRect(cb) { cb({ width: 200, height: 300, left: 0, top: 0 }); return this },
        exec() {}
      }
    }
  }
  p.captureDraft = { path: '/tmp/distant.jpg', started: Date.now(), ready: Date.now() }
  p.chooseDishArea()
  assert.equal(p.data.tablePhoto, true)
  p.toggleFocusTight()
  assert.equal(p.data.focusTight, true)
  p.focusDish({ changedTouches: [{ clientX: 120, clientY: 160 }] })
  await flush()
  assert.equal(p.data.tablePhoto, false)
  assert.equal(p.data.fridgePhoto, 'wxfile://usr/zoomed.png')
  assert.equal(p.captureDraft.path, cropJpeg)
  assert.equal(upload.mock.callCount(), 1)
  p.releaseCapture()
})

test('photo-review categorizes oil dispenser, spray bottle, disinfectant, straw cup, mouse and keyboard as 生活用品', () => {
  for (const name of ['油壶', '喷油壶', '喷雾瓶', '消毒液', '酒精喷雾', '吸管杯', '随行杯', '鼠标', '键盘']) {
    assert.equal(review.category(name), '生活用品', `${name} must be 生活用品`)
  }
})

test('Chamfer border seeds alpha 128 and preserves a narrow alpha 129 foreground', () => {
  const w = 20, h = 20, data = new Uint8ClampedArray(w * h * 4)
  for (let y = 2; y < 18; y++) {
    const p = (y * w + 10) * 4
    data[p] = 20; data[p + 1] = 80; data[p + 2] = 160; data[p + 3] = 129
  }
  const out = previewMatte.addDieCutBorder({ width: w, height: h, data }, 3)
  const center = ((out.height >> 1) * out.width + (out.width >> 1)) * 4
  assert.equal(out.data[center + 3], 129)
  assert.equal(out.data[center - 4], 255)
})

test('a zoom settling window bypasses cached live frames and uses native takePhoto', t => {
  const { p, takePhoto } = camera(t, 'recipes')
  p.zoomSettledAt = Date.now()
  p.zoomPending = false
  p.data.cameraHint = '豆腐'
  p.frameWatch = { scope: p.fridgeScope, target: 'recipes', tracker: { current: () => ({ at: Date.now(), match: food }), stop() {} } }
  p.captureWithCamera()
  assert.equal(takePhoto.mock.callCount(), 1)
  p.clearCaptureSelection()
})

test('a denied second FoodNet view cannot restore the first tentative title', async () => {
  const mask = new Uint8Array(1600).fill(255)
  let calls = 0
  const model = {
    infer: () => ({ logits: new Float32Array([1, .8, .1]), mask }),
    decide: () => ++calls === 1
      ? { name: '旧菜名', source: 'semantic', kind: '食物', tentative: true, stable: false, mask }
      : { needObjectCheck: true, mask }
  }
  const result = await viewfinder.recognize(frame, () => false, async () => null, null, () => null, null, model)
  assert.ok(!result?.name)
})

const api = require('../miniprogram/utils/backend-client')
const foodnet = require('../miniprogram/dishmodel/foodnet')
const quick = require('../miniprogram/vision/quick')
const scene = require('../miniprogram/vision/scene')
const jpeg = 'data:image/jpeg;base64,/9j/AAAA'
const crop = 'data:image/jpeg;base64,/9j/BBBB'
const sticker = 'data:image/png;base64,iVBORw0KGgo='
const ref = 'collab-media://m_1234567890abcdef'
const oldRef = 'collab-media://m_abcdef1234567890'
const food = { name: '豆腐', kind: '食物', source: 'semantic', stable: true }
const pet = { name: '猫', kind: '宠物', source: 'semantic' }
const frame = { width: 160, height: 160, data: new Uint8Array(160 * 160 * 4).fill(90).buffer }
const point = { changedTouches: [{ clientX: 55, clientY: 66 }] }
const rect = { width: 160, height: 160, left: 0, top: 0 }
const flush = () => new Promise(resolve => setImmediate(resolve))
function gate() {
  let resolve, reject
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail })
  return { promise, resolve, reject }
}

function camera(t, target = 'recipes', online = false) {
  const takePhoto = t.mock.fn(), removed = [], queries = []
  global.wx = {
    createCameraContext: () => ({ takePhoto }),
    getFileSystemManager: () => ({ unlink: ({ filePath }) => removed.push(filePath) }),
    showToast() {}
  }
  const p = {
    ...definition, active: true, fridgeScope: {}, editorRoomCode: '', local: { dishes: [] },
    data: { ...structuredClone(definition.data), editor: true, editorMode: 'camera', editorTarget: target, backendConfigured: online },
    setData(patch, done) {
      for (const [key, value] of Object.entries(patch)) {
        const parts = key.replace(/\[(\d+)\]/g, '.$1').split('.')
        const last = parts.pop()
        parts.reduce((obj, k) => obj[k], this.data)[last] = value
      }
      done?.()
    },
    createSelectorQuery() {
      return { select() { return this }, boundingClientRect(cb) { queries.push(cb); return this }, exec() {} }
    },
    requireMenuEditor: () => true, canEditFridge: () => true, usesCloudFridge: () => false,
    saveLocal: t.mock.fn(() => true), applyDishes() {}, changeFridge: t.mock.fn(async () => true)
  }
  const watch = tracker => {
    p.frameWatch = { scope: p.fridgeScope, target, tracker: { current: () => null, stop() {}, ...tracker } }
  }
  t.after(() => { p.releaseCapture(); delete global.wx })
  return { p, watch, takePhoto, removed, queries }
}

for (const target of ['recipes', 'fridge']) {
  for (const late of ['success', 'failure', 'preview']) {
    test(target + ' crop isolates a late full-image ' + late + ' and drops its saved file', async t => {
      const { p, queries, removed } = camera(t, target, true)
      const old = gate()
      const preview = gate()
      const upload = t.mock.method(media, 'preparePhotoForSync', async (path, _, opts) => {
        if (path === jpeg) return old.promise
        opts.onAnalysis({ engine: 'ocr', subject: food, ingredients: [food] })
        opts.onCutout(true)
        return ref
      })
      t.mock.method(media, 'resolveMediaRef', path => path === ref ? Promise.resolve('new.png') : preview.promise)
      t.mock.method(review, 'subject', async (_, opts) => {
        if (opts.focus) opts.onFocus(crop)
        return null
      })
      const original = p.captureImage(({ success }) => success(jpeg))
      const first = p.captureDraft
      const options = upload.mock.calls[0].arguments[2]
      if (late === 'preview') {
        options.onAnalysis({ engine: 'ocr', ingredients: [] })
        old.resolve(oldRef)
        await original
      }
      Object.assign(first, { saved: 'wxfile://usr/old.jpg', failed: true, skipAnalysis: true, stickerShown: 42 })
      p.chooseDishArea()
      p.focusDish(point)
      queries.shift()(rect)
      await flush()
      if (target === 'recipes') await p.cutoutFocusedDish()
      await flush()
      assert.notEqual(p.captureDraft, first)
      assert.equal(options.current(), false)
      assert.equal(p.captureDraft.path, crop)
      assert.equal(p.captureDraft.saved, undefined)
      assert.ok(removed.includes(first.saved))
      assert.equal(p.captureDraft.stickerShown, undefined)
      assert.ok(!p.captureDraft.skipAnalysis)
      assert.equal(p.data.captureTime, p.captureDraft.started)
      assert.deepEqual(upload.mock.calls.map(call => call.arguments[0]), [jpeg, crop])
      const before = structuredClone(p.data)
      options.onAnalysis({ subject: pet, ingredients: ['错误结果'] })
      options.onCutout(false)
      if (late === 'failure') old.reject(Error('old failed'))
      else old.resolve(oldRef)
      preview.resolve('old.png')
      await original
      await flush()
      assert.deepEqual(p.data, before)
      assert.ok(!p.captureDraft.failed)
      assert.equal(p.captureDraft.ref, ref)
      assert.equal(p.captureDraft.cutout, true)
      assert.equal(p.captureDraft.analysis.subject, food)
      assert.equal(p.data[target === 'fridge' ? 'fridgePhoto' : 'photo'], 'new.png')
      assert.equal(await p.saveCapturePhoto(crop), ref)
    })
  }

  test(target + ' quick save waits for the single encoder and attaches the encoded photo', async t => {
    t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 5000 })
    const { p, takePhoto } = camera(t, target)
    const encode = gate()
    const deferredEncode = t.mock.fn(() => encode.promise)
    const save = t.mock.method(media, 'savePhoto', async () => 'wxfile://usr/saved.jpg')
    p.data.draft.title = '豆腐'
    p.captureFrame({ match: food, sticker, deferredEncode }, Date.now())
    const draft = p.captureDraft
    assert.ok(draft.encodePromise instanceof Promise)
    assert.equal(p.data.photoEncoding, true)
    p.showOriginal()
    p.chooseDishArea()
    p.focusDish(point)
    p.captureWithCamera()
    assert.equal(takePhoto.mock.callCount(), 0)
    assert.equal(p.data.localSticker, sticker)
    assert.equal(p.data.tablePhoto, false)
    const commit = () => target === 'fridge' ? p.saveFridgeCapture() : p.saveDish()
    const pending = commit()
    await commit()
    assert.equal(deferredEncode.mock.callCount(), 0)
    t.mock.timers.tick(1)
    await flush()
    assert.equal(deferredEncode.mock.callCount(), 1)
    assert.equal(save.mock.callCount(), 0)
    assert.equal(p.saveLocal.mock.callCount() + p.changeFridge.mock.callCount(), 0)
    encode.resolve(jpeg)
    await pending
    assert.deepEqual(save.mock.calls.map(c => c.arguments[0]), [jpeg])
    const rows = target === 'fridge' ? p.changeFridge.mock.calls[0].arguments[0].added : p.saveLocal.mock.calls[0].arguments[0].dishes
    assert.equal(rows[0].photo, 'wxfile://usr/saved.jpg')
    assert.equal(p.data.photoEncoding, false)
  })

  test(target + ' edits while encoding survive deferred cloud and local recognition', async t => {
    t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 5000 })
    const { p } = camera(t, target, true)
    const scan = t.mock.method(review, 'subject', async () => pet)
    const upload = t.mock.method(media, 'preparePhotoForSync', async (_, __, opts) => {
      opts.onAnalysis?.({ subject: pet, ingredients: ['旧候选'] })
      return ref
    })
    t.mock.method(media, 'resolveMediaRef', async () => 'cutout.png')
    p.captureFrame({ match: food, sticker, deferredEncode: () => jpeg }, Date.now())
    if (target === 'fridge') p.editFridgeCandidate({ currentTarget: { dataset: { index: 0, field: 'name' } }, detail: { value: '手填' } })
    else p.editDraft({ currentTarget: { dataset: { field: 'title' } }, detail: { value: '手填' } })
    t.mock.timers.tick(1)
    await flush()
    assert.equal(upload.mock.callCount(), 1)
    assert.equal(upload.mock.calls[0].arguments[2].analyzeMode, undefined)
    assert.equal(scan.mock.callCount(), 0)
    assert.equal(target === 'fridge' ? p.data.fridgeCandidates[0].name : p.data.draft.title, '手填')
    assert.notEqual(p.data.subject?.name, pet.name)
    assert.doesNotMatch(p.data.photoTiming, /中…/)
    assert.equal(p.captureDraft.ref, ref)
  })
}

for (const failure of ['empty', 'throw', 'reject']) test('deferred table encoding ' + failure + ' cancels save and allows retake', async t => {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 5000 })
  const { p, takePhoto } = camera(t)
  p.data.draft.title = '整桌'
  p.captureFrame({ match: { table: true }, deferredEncode() {
    if (failure === 'throw') throw Error('encode')
    return failure === 'empty' ? '' : Promise.reject(Error('encode'))
  } }, Date.now())
  const pending = p.saveDish()
  t.mock.timers.tick(1)
  await pending
  await flush()
  assert.equal(p.saveLocal.mock.callCount(), 0)
  assert.equal(p.data.tablePhoto, false)
  assert.equal(p.data.photoEncoding, false)
  assert.equal(p.data.saving, false)
  assert.equal(p.data.hasOriginal, false)
  assert.match(p.data.editorMessage, /编码失败.*重拍/)
  p.captureWithCamera()
  assert.equal(takePhoto.mock.callCount(), 1)
})

test('retake cancels an in-flight encoder without attaching it to the next draft', async t => {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 5000 })
  const { p } = camera(t, 'fridge')
  const encode = gate()
  t.mock.method(review, 'subject', async () => pet)
  p.captureFrame({ match: food, sticker, deferredEncode: () => encode.promise }, Date.now())
  const pending = p.captureDraft.encodePromise
  t.mock.timers.tick(1)
  p.retakePhoto()
  await p.captureImage(({ success }) => success(crop))
  const before = structuredClone(p.data)
  encode.resolve(jpeg)
  await pending
  await flush()
  assert.deepEqual(p.data, before)
  assert.equal(p.captureDraft.path, crop)
})

test('DeviceFoodNet v6 packs 330+ pantry prototypes (incl. R14 items) and refitted table head', () => {
  const rawFn = require('../miniprogram/dishmodel/foodnet-weights')
  const rawVocab = require('../miniprogram/dishvocab/vocab-weights')
  assert.equal(rawFn.v, 2)
  assert.ok(rawFn.matte && rawFn.matte.lat2, 'missing matte head')
  assert.ok(rawFn.table && rawFn.table.w, 'missing refitted multi-plate table head')
  assert.ok(rawVocab.pNames.length >= 330, `expected >= 330 pantry prototypes, got ${rawVocab.pNames.length}`)
  assert.equal(rawVocab.pUnits.length, rawVocab.pNames.length)
  for (const item of ['油壶', '喷雾瓶', '酒精喷雾', '消毒液', '鼠标', '键盘']) {
    assert.ok(rawVocab.pNames.includes(item), `missing R14 pantry item: ${item}`)
  }
})
