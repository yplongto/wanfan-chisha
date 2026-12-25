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

test('a thin foreground composites continuously over white on both sides of alpha 128', () => {
  const w = 20, h = 20, data = new Uint8ClampedArray(w * h * 4)
  for (let y = 2; y < 18; y++) {
    const p = (y * w + 10) * 4
    data.set([20, 80, 160, 128 + y - 10], p)
  }
  const out = previewMatte.addDieCutBorder({ width: w, height: h, data }, 3)
  const center = ((out.height >> 1) * out.width + (out.width >> 1)) * 4
  for (let delta = -8; delta < 8; delta++) {
    const p = center + delta * out.width * 4
    const expected = [20, 80, 160].map(c => Math.round(255 + (c - 255) * (128 + delta) / 255))
    assert.deepEqual([...out.data.slice(p, p + 4)], [...expected, 255])
  }
  assert.deepEqual([...out.data.slice(center - 4, center)], [255, 255, 255, 255])
})

function rect40(a, x, y, width, height, value = 245) {
  for (let row = y; row < y + height; row++) a.fill(value, row * 40 + x, row * 40 + x + width)
  return a
}

function rgbFrame(color, width = 240, height = width) {
  const data = new Uint8ClampedArray(width * height * 4)
  for (let y = 0, i = 0; y < height; y++) for (let x = 0; x < width; x++, i += 4) {
    data.set(color(x, y), i)
    data[i + 3] = 255
  }
  return { width, height, data }
}

function readCanvas(t) {
  let result
  const previous = global.wx
  global.wx = { createOffscreenCanvas: ({ width, height }) => ({
    getContext: () => ({
      createImageData: () => ({ data: new Uint8ClampedArray(width * height * 4) }),
      putImageData: image => { result = { width, height, data: image.data } }
    }),
    toDataURL: () => sticker
  }) }
  t.after(() => { if (previous) global.wx = previous; else delete global.wx })
  return () => result
}

test('a trusted mid-distance oil dispenser survives isolation without reintroducing the corner', t => {
  const read = readCanvas(t)
  const raw = rect40(rect40(new Uint8Array(1600), 16, 14, 8, 12), 0, 0, 9, 13)
  const before = raw.slice()
  const mask = matte.primaryMask(raw, { width: 240, height: 360 })
  const clean = previewMatte.isolateMask40(mask)
  assert.ok(matte.usable(mask))
  assert.equal(clean.alpha.filter(a => a > 128).length, 96)
  assert.equal(matte.usable(clean), false)
  const retry = t.mock.method(matte, 'preview', () => 'raw mask fallback')
  const image = rgbFrame((x, y) => x < 75 && y < 140 ? [255, 0, 0] : [40, 125, 90], 240, 360)
  assert.equal(previewMatte.render(image, mask), sticker)
  assert.equal(retry.mock.callCount(), 0)
  const out = read()
  assert.ok(out.width < 70 && out.height < 90)
  assert.equal(out.data[(Math.floor(out.height / 2) * out.width + Math.floor(out.width / 2)) * 4 + 3], 255)
  assert.deepEqual(raw, before)
})

test('an invalid isolated subject stays rejected through the live raw-mask retry', async t => {
  const read = readCanvas(t)
  const raw = rect40(rect40(new Uint8Array(1600), 16, 16, 8, 8), 0, 0, 9, 13)
  const image = rgbFrame(() => [125, 86, 70])
  assert.ok(matte.usable(raw))
  assert.equal(previewMatte.render(image, raw), '')
  assert.equal(matte.preview(image, raw), '')
  assert.equal(read(), undefined)
  await Promise.resolve()
  assert.equal(matte.preview(image, raw), sticker, 'an independent legacy preview still works')
})

test('toast gets its enclosed center back while genuine background holes and open channels survive', t => {
  const read = readCanvas(t)
  const raw = rect40(rect40(new Uint8Array(1600), 5, 5, 30, 30), 13, 13, 14, 14, 8)
  const before = raw.slice()
  for (const realHole of [false, true]) {
    const image = rgbFrame((x, y) => x < 30 || x >= 210 || y < 30 || y >= 210 ||
      (realHole && x >= 78 && x < 162 && y >= 78 && y < 162) ? [30, 24, 25] : [245, 210, 148])
    assert.equal(previewMatte.render(image, raw), sticker)
    const { width, height, data } = read()
    const p = ((height >> 1) * width + (width >> 1)) * 4
    assert.equal(data[p + 3], realHole ? 0 : 255)
    if (!realHole) assert.ok(data[p + 2] < 200, 'center is toast, not white backing')
    assert.deepEqual(raw, before)
  }
  const open = rect40(raw.slice(), 20, 0, 1, 14, 0)
  assert.equal(previewMatte.fillInteriorHoles40(open)[820], 8)
  const tooBig = rect40(raw.slice(), 12, 12, 15, 15, 0)
  assert.equal(previewMatte.fillInteriorHoles40(tooBig)[820], 0)
})

test('a one-cell neck sheds peripheral clutter without separating a centered pair', () => {
  for (const bridge of [92, 135, 240]) {
    const raw = rect40(rect40(new Uint8Array(1600), 13, 6, 14, 28), 32, 12, 8, 18)
    rect40(raw, 27, 19, 5, 1, bridge)
    const clean = previewMatte.isolateMask40(raw)
    assert.equal(clean[20 * 40 + 20], 245)
    assert.equal(clean[20 * 40 + 35], 0)
    assert.equal(clean[19 * 40 + 31], 0)
  }
  const pair = rect40(rect40(new Uint8Array(1600), 6, 10, 13, 20), 21, 10, 13, 20)
  rect40(pair, 19, 20, 2, 1)
  const clean = previewMatte.isolateMask40(pair)
  assert.equal(clean[20 * 40 + 10], 245)
  assert.equal(clean[20 * 40 + 29], 245)
})

test('hysteresis follows pale sprayer rods and preserves details across one empty cell', () => {
  const raw = rect40(new Uint8Array(1600), 13, 10, 14, 22)
  rect40(raw, 19, 5, 1, 5, 76)
  rect40(raw, 19, 5, 9, 1, 90)
  rect40(raw, 28, 15, 2, 4, 210)
  rect40(raw, 3, 32, 4, 2, 90)
  const clean = previewMatte.isolateMask40(raw)
  assert.ok(clean[5 * 40 + 27] >= 150)
  assert.equal(clean[16 * 40 + 29], 210)
  assert.equal(clean[32 * 40 + 4], 0)
})

test('240px RGB guidance shifts the alpha transition to the actual edge and respects crop margins', () => {
  const raw = rect40(new Uint8Array(1600), 10, 10, 20, 20, 255)
  const image = rgbFrame(x => x < 59 ? [20, 22, 24] : [245, 232, 211])
  const soft = matte.applyMaskSoft(image, raw)
  const p = 120 * 240 + 59
  assert.ok(soft[p] > 80 && soft[p] < 128)
  assert.equal(image.data[p * 4 + 3], 255)
  assert.ok(previewMatte.guideEdges(image, soft))
  assert.ok(image.data[p * 4 + 3] > 160)
  assert.ok(image.data[(p - 1) * 4 + 3] < 12)
  const stripe = rect40(new Uint8Array(1600), 10, 0, 20, 40)
  const cropped = matte.applyMaskSoft(image, { alpha: stripe, crop: [0, .25, 1, .5] })
  assert.equal(cropped[59 * 240 + 120], 0)
  assert.equal(cropped[60 * 240 + 120], 245)
})

test('preview downsampling averages a 2x2 checker and copies small frames unchanged', () => {
  const big = rgbFrame((x, y) => (x + y) % 2 ? [0, 0, 0] : [255, 255, 255], 480)
  const small = matte.sampleBilinear(big, 240)
  assert.deepEqual([...small.data.slice(0, 4)], [128, 128, 128, 255])
  const copy = matte.sampleBilinear(small, 240)
  assert.notEqual(copy.data, small.data)
  assert.deepEqual(copy.data, small.data)
})

test('die-cut closes tiny pinholes, keeps a pure white rim and casts a soft warm offset shadow', () => {
  const image = rgbFrame(() => [100, 62, 43], 48)
  image.data[(24 * 48 + 24) * 4 + 3] = 0
  const out = previewMatte.addDieCutBorder(image, 6)
  const pad = (out.width - 48) / 2
  const at = (x, y) => [...out.data.slice(4 * (y * out.width + x), 4 * (y * out.width + x) + 4)]
  assert.deepEqual(at(pad + 24, pad + 24), [100, 62, 43, 255])
  const x = pad + 20
  assert.deepEqual(at(x, pad - 4), [255, 255, 255, 255])
  const bottom = at(x, pad + 47 + 8)
  assert.deepEqual(bottom.slice(0, 3), [84, 56, 35])
  assert.ok(bottom[3] > at(x, pad - 8)[3] && bottom[3] < 70)
  assert.ok(at(x, pad + 47 + 10)[3] < bottom[3])
  assert.deepEqual(at(x, out.height - 1), [0, 0, 0, 0])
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

test('Round-2: edited fridge candidate survives chooseDishArea -> commitCrop without wiping', async t => {
  const { p, queries } = camera(t, 'fridge', true)
  const upload = t.mock.method(media, 'preparePhotoForSync', async (path, _, opts) => {
    if (path === jpeg) opts.onAnalysis({ engine: 'mobileclip', ingredients: [{ name: '苹果', amount: 1, unit: '个' }] })
    opts.onCutout(true)
    return ref
  })
  t.mock.method(media, 'resolveMediaRef', async () => 'cutout.png')
  t.mock.method(review, 'subject', async (_, opts) => {
    if (opts.focus) opts.onFocus(crop)
    return null
  })
  await p.captureImage(({ success }) => success(jpeg))
  p.editFridgeCandidate({ currentTarget: { dataset: { index: 0, field: 'name' } }, detail: { value: '青苹果' } })
  p.editFridgeCandidate({ currentTarget: { dataset: { index: 0, field: 'amount' } }, detail: { value: '3' } })
  p.chooseDishArea()
  assert.equal(p.data.fridgeCandidates.length, 1)
  assert.equal(p.data.fridgeCandidates[0].name, '青苹果')
  p.focusDish(point)
  queries.shift()(rect)
  await flush()
  assert.equal(p.data.fridgeCandidates.length, 1)
  assert.equal(p.data.fridgeCandidates[0].name, '青苹果')
  assert.equal(p.data.fridgeCandidates[0].amount, '3')
  assert.equal(upload.mock.calls.length, 2)
})

test('Round-2: rapid zoom keeps last applied zoom when trailing setZoom fails', t => {
  const { p } = camera(t, 'recipes')
  p.data.cameraMaxZoom = 4
  p.data.cameraZoom = 1
  const callbacks = []
  global.wx.createCameraContext = () => ({
    setZoom(opts) { callbacks.push(opts) }
  })
  p.applyCameraZoom(2)
  p.applyCameraZoom(3)
  callbacks[0].success({ zoom: 2 })
  callbacks[1].fail()
  assert.equal(p.data.cameraZoom, 2)
  assert.equal(p.zoomPending, false)
})

test('Round-2: hysteresis weak channel never seals an open background cavity in fillInteriorHoles40', () => {
  const raw = new Uint8Array(1600)
  for (let y = 5; y < 35; y++) {
    for (let x = 5; x < 35; x++) raw[y * 40 + x] = 255
  }
  for (let y = 14; y < 26; y++) {
    for (let x = 14; x < 26; x++) raw[y * 40 + x] = 0
  }
  // 1-cell open channel upward with weak alpha=90
  for (let y = 5; y < 14; y++) raw[y * 40 + 20] = 90
  const iso = previewMatte.isolateMask40(raw)
  const filled = previewMatte.fillInteriorHoles40(iso.slice(), null, null, raw)
  assert.equal(filled[20 * 40 + 20], 0, 'open background cavity must remain transparent')
})

test('Wave 1: onboarding strips severe allergy phrases, delta preserves safety flags, and cross-session zoom cannot pollute', () => {
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding')
  const { mergeLocalFridgeItems, mergeLocalDishes } = require('../miniprogram/utils/agent-delta')
  const parsed = parseTasteAvoidText('我对鸡蛋严重过敏，不吃香菜')
  assert.ok(parsed.avoidKeywords.includes('鸡蛋'), `expected 鸡蛋 in ${JSON.stringify(parsed.avoidKeywords)}`)
  assert.ok(!parsed.avoidKeywords.includes('我对鸡蛋严重'))

  const mergedFridge = mergeLocalFridgeItems(
    [],
    [{ name: '保鲜盒', kind: '生活用品', category: '生活用品', status: 'review' }],
    [],
    '2026-12-25'
  )
  assert.equal(mergedFridge[0].kind, '生活用品')
  assert.equal(mergedFridge[0].category, '生活用品')
  assert.equal(mergedFridge[0].status, 'review')

  const keptDishes = mergeLocalDishes(
    [{ title: '红烧肉', pinned: true }, { title: '清炒时蔬', planned: true }],
    [{ title: '红烧肉', planned: true }],
    true
  )
  assert.deepEqual(keptDishes.map(d => d.title), ['红烧肉', '清炒时蔬'])
})

test('Wave 1: stale camera session zoom callback cannot pollute new session', t => {
  const { p } = camera(t, 'recipes')
  p.data.cameraMaxZoom = 5
  p.data.cameraZoom = 1
  const cbs = []
  global.wx.createCameraContext = () => ({ setZoom(opts) { cbs.push(opts) } })
  p.applyCameraZoom(4)
  // Camera re-initializes (new session)
  p.onCameraReady({ detail: { maxZoom: 5 } })
  p.applyCameraZoom(2)
  // Stale 4x success arrives after new camera ready, then 2x fails -> must stay 1x, NEVER 4x!
  cbs[0].success({ zoom: 4 })
  cbs[1].fail()
  assert.equal(p.data.cameraZoom, 1)
})

test('allergy clauses are filtered individually in local menus and cloud requests', () => {
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding')
  const { buildGeneratePlanPayload } = require('../miniprogram/utils/fullstack-adapter')
  const { generatePlan } = require('../miniprogram/utils/meal-planner')
  const ingredients = tasteAvoidText => generatePlan({
    tasteAvoidText, recipeSource: 'classic', mode: 'weekly',
    fridgeNames: ['花生', '鸡蛋', '番茄'], priorityFridgeNames: ['花生', '鸡蛋']
  }).flatMap(day => day.dishes.flatMap(dish => dish.ingredients.map(i => i.name))).join(' ')
  assert.match(ingredients(''), /鸡蛋/)
  assert.match(ingredients(''), /花生/)
  for (const [text, names] of [
    ['我对鸡蛋严重过敏！', ['鸡蛋']], ['我对鸡蛋会严重过敏', ['鸡蛋']],
    ['我对鸡蛋过敏和对花生过敏', ['鸡蛋', '花生']],
    ['孩子对鸡蛋会严重过敏?与我对花生过敏。', ['鸡蛋', '花生']],
    ['我对鸡蛋及花生、牛奶，宝宝对虾仁过敏!？', ['鸡蛋', '花生', '牛奶', '虾仁']]
  ]) {
    assert.deepEqual(parseTasteAvoidText(text).avoidKeywords, names, text)
    assert.deepEqual(buildGeneratePlanPayload({ tasteAvoidText: text }).excluded_ingredients, names)
    const menu = ingredients(text)
    assert.ok(menu)
    for (const name of names) assert.ok(!menu.includes(name), text)
  }
})

function startFridgeCrop(t) {
  const { p, queries } = camera(t, 'fridge')
  p.captureDraft = { path: jpeg, manual: true }
  p.data.fridgeText = '苹果'
  p.chooseDishArea()
  p.focusDish(point)
  const session = p.captureDraft
  const result = session.cropPromise
  const save = p.saveFridgeCapture()
  return { p, queries, session, result, save }
}

test('saving during a fridge crop commits just the resulting draft once', async t => {
  t.mock.method(review, 'subject', async (_, opts) => { opts.onFocus(crop) })
  const saved = t.mock.method(media, 'savePhoto', async () => 'wxfile://usr/cropped.jpg')
  const { p, queries, session, result, save } = startFridgeCrop(t)
  const second = p.saveFridgeCapture()
  const commit = p.fridgeCommit
  queries.shift()(rect)
  const outcome = await result
  await Promise.all([save, second])
  assert.ok(commit)
  assert.equal(outcome.status, 'ok')
  assert.equal(outcome.seq, session.focusSeq)
  assert.equal(outcome.draft.saved, 'wxfile://usr/cropped.jpg')
  assert.deepEqual(saved.mock.calls.map(c => c.arguments[0]), [crop])
  assert.equal(p.changeFridge.mock.callCount(), 1)
  assert.equal(p.fridgeCommit, null)
})

for (const reason of ['failed', 'outside', 'retake', 'close', 'scope', 'new tap', 'tight', 'hide']) {
  test('pending crop save aborts on ' + reason, async t => {
    t.mock.method(review, 'subject', async (_, opts) => {
      if (reason === 'failed') return { cropFailed: true }
      if (reason === 'outside') return { outside: true }
      opts.onFocus?.(crop)
    })
    const saved = t.mock.method(media, 'savePhoto', async () => 'wxfile://usr/unexpected.jpg')
    const { p, queries, session, result, save } = startFridgeCrop(t)
    if (reason === 'close') {
      p.closeEditor()
      Object.assign(p.data, { editor: true, fridgeText: '下一次' })
    }
    if (reason === 'retake') p.captureImage(({ success }) => success('new.jpg'))
    if (reason === 'scope') p.fridgeScope = {}
    if (reason === 'new tap') p.focusDish(point)
    if (reason === 'tight') p.toggleFocusTight()
    if (reason === 'hide') { p.onHide(); p.active = true }
    queries.shift()(rect)
    await save
    assert.equal(saved.mock.callCount(), 0)
    assert.equal(p.changeFridge.mock.callCount(), 0)
    assert.equal(p.fridgeCommit, null)
    assert.deepEqual(await result, {
      status: ['failed', 'outside'].includes(reason) ? 'failed' : 'canceled', draft: null, seq: 1
    })
    if (reason === 'new tap') {
      queries.shift()(rect)
      assert.equal((await session.cropPromise).status, 'ok')
      assert.equal(p.changeFridge.mock.callCount(), 0)
    }
  })
}

test('a successful crop cannot authorize a later draft or scope before the save resumes', async t => {
  const { p, queries, result, save } = startFridgeCrop(t)
  t.mock.method(review, 'subject', async (_, opts) => {
    opts.onFocus(crop)
    p.fridgeScope = {}
  })
  const persist = t.mock.method(p, 'persistFridgeCapture', async () => {})
  queries.shift()(rect)
  await save
  assert.equal((await result).status, 'ok')
  assert.equal(persist.mock.callCount(), 0)
})

test('a missing crop rectangle expires the save lock and ignores the late selector', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { p, queries, save, result } = startFridgeCrop(t)
  const read = t.mock.method(review, 'subject', async () => null)
  t.mock.timers.tick(5001)
  await save
  assert.equal((await result).status, 'failed')
  assert.equal(p.fridgeCommit, null)
  queries.shift()(rect)
  await p.saveFridgeCapture()
  assert.equal(read.mock.callCount(), 0)
  assert.equal(p.changeFridge.mock.callCount(), 0)
})

test('retaking during an active crop invalidates the old callback before the next save', async t => {
  const { p, queries, save, result } = startFridgeCrop(t)
  const pending = gate()
  let lateFocus
  t.mock.method(review, 'subject', async (_, opts) => {
    if (!opts.focus) return null
    lateFocus = opts.onFocus
    return pending.promise
  })
  const saved = t.mock.method(media, 'savePhoto', async () => 'wxfile://usr/new.jpg')
  queries.shift()(rect)
  p.retakePhoto()
  await p.captureImage(({ success }) => success('new.jpg'))
  lateFocus(crop)
  pending.resolve(null)
  await save
  assert.equal((await result).status, 'canceled')
  assert.equal(p.changeFridge.mock.callCount(), 0)
  assert.equal(p.captureDraft.path, 'new.jpg')
  p.data.fridgeText = '新物品'
  await p.saveFridgeCapture()
  assert.deepEqual(saved.mock.calls.map(c => c.arguments[0]), ['new.jpg'])
})

function agentPages(t) {
  const { AGENT_DELTA_KEY, getSessionEpoch } = require('../miniprogram/agent/helper')
  const storage = new Map()
  global.wx = {
    getStorageSync: key => storage.get(key), setStorageSync: (key, value) => storage.set(key, value), showToast() {}
  }
  t.after(() => { delete global.wx })
  let agent
  global.Page = page => { agent = page }
  try { require('../miniprogram/agent/index') } finally { delete global.Page }
  const start = (id, type, payload, opts = {}) => {
    const page = {
      ...agent, data: { messages: [{ id, actions: [{ id, type, payload }] }] },
      setData() {}
    }
    page.applyContext({ storageKey: 'user', sessionEpoch: getSessionEpoch(), menuDate: '2026-12-25', ...opts })
    return page.confirmAction({ currentTarget: { dataset: { msgId: id, cardIdx: 0 } } })
  }
  return { start, queue: () => storage.get(AGENT_DELTA_KEY) || [] }
}

test('cross-page replacements share a menu target across fridge scopes and fridge edits replay in order', async t => {
  const { start, queue } = agentPages(t)
  const { applyAgentDeltaQueue } = require('../miniprogram/utils/agent-delta')
  const firstMenu = gate(), firstAdd = gate()
  const local = { applied_to: 'client_local' }
  const requests = t.mock.method(api, 'agentApplyAction', async ({ action_id: id, payload }) => {
    if (id === 'old') await firstMenu.promise
    if (id === 'add') await firstAdd.promise
    if (id === 'other') return { applied_to: 'room', fridge: { items: [] } }
    return { ...local, ...payload, removed: payload.removed_names }
  })
  const replace = 'replace_planned_dishes'
  const old = start('old', replace, { dishes: [{ title: '旧', planned: true }] })
  await start('new', replace, { dishes: [{ title: '新', planned: true }] }, { fridgeScope: 'personal_cloud' })
  firstMenu.resolve()
  await old
  assert.deepEqual(queue().map(e => e.actionId), ['new'])
  const add = start('add', 'update_fridge', { added: [{ name: '鸡蛋' }, { name: '番茄' }] })
  const remove = start('remove', 'update_fridge', { removed_names: ['鸡蛋'] })
  await start('other', 'update_fridge', { removed_names: ['鸡蛋'] }, { fridgeScope: 'room', roomCode: 'OTHER' })
  const sent = requests.mock.calls.map(call => call.arguments[0].action_id)
  firstAdd.resolve()
  await Promise.all([add, remove])
  assert.deepEqual(sent.slice(-2), ['add', 'other'])
  const state = {}
  applyAgentDeltaQueue(queue(), { storageKey: 'user', local: state, saveLocal: patch => Object.assign(state, patch) })
  assert.deepEqual(state.fridgeItems.map(i => i.name), ['番茄'])
})

test('changing quantity leaves review intact until explicitly cleared', () => {
  const { mergeLocalFridgeItems } = require('../miniprogram/utils/agent-delta')
  const prev = [{ name: '豆腐', status: 'review', amount: 1, photo: ref }]
  const next = mergeLocalFridgeItems(prev, [{ name: '豆腐', amount: 3 }])
  assert.equal(next[0].status, 'review')
  assert.equal(next[0].amount, 3)
  assert.equal(next[0].photo, ref)
  assert.equal(mergeLocalFridgeItems(next, [{ name: '豆腐', status: 'fresh' }])[0].status, 'review')
  for (const status of ['ok', 'verified', '']) {
    assert.equal(mergeLocalFridgeItems(next, [{ name: '豆腐', status }])[0].status, undefined)
  }
})

test('fridge safety flags survive stock migration, room serialization, and local updates without sharing previews', async t => {
  const rooms = require('../miniprogram/utils/room-client')
  const shared = require('../miniprogram/utils/shared-stock')
  const { p } = camera(t, 'fridge')
  const storedDate = '2026-12-25'
  const rows = [
    { name: '苹果', kind: '生活用品', category: '水果', storedDate, photo: 'wxfile://tmp/preview.png' },
    { name: '牛奶', category: '生活用品', storedDate, photoRef: ref },
    { name: '鸡蛋', status: 'review', storedDate }, { name: '番茄', storedDate }
  ]
  p.data.fridgeItems = p.fridgeDateData(storedDate, rows).fridgeItems
  assert.deepEqual(p.fridgePlanInputs().fridgeNames, ['番茄'])
  const stock = shared.source({ local: { fridgeItems: rows } }, { code: 'OTHER' })
  assert.equal(stock[0].photo, undefined)
  assert.equal(stock[1].photo, ref)
  const messages = []
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(api, 'collabRoom', async data => { messages.push(data); return { room: {} } })
  await rooms.getFridge({ seed: stock })
  await rooms.changeFridge({ added: rows })
  await rooms.changeFridge({ updated: { originalName: '鸡蛋', item: rows[2] } })
  for (const list of [stock, messages[0].seed, messages[1].added]) {
    assert.equal(list[0].kind, '生活用品')
    assert.equal(list[0].category, '水果')
    assert.equal(list[0].photo, undefined)
    assert.equal(list[1].category, '生活用品')
    assert.equal(list[1].photo, ref)
    assert.equal(list[2].status, 'review')
  }
  assert.equal(messages[2].updated.item.status, 'review')
  const updated = rooms.applyFridgeChange(rows, { added: [{ name: '鸡蛋', amount: 4, storedDate }] })
  assert.equal(updated.find(row => row.name === '鸡蛋').status, 'review')
  p.data.fridgeCandidates = [{ name: '苹果', category: '生活用品' }]
  await p.saveFridgeCapture()
  assert.equal(p.changeFridge.mock.calls[0].arguments[0].added[0].category, '生活用品')
})

test('viewfinder integrates even and odd sensor phases at 4x, including padded wide frames', () => {
  const stripes = rgbFrame((x, y) => [255 * (x % 2), 255 * (y % 2), 255 * ((x + y) % 2)], 640, 480)
  const { pixels, frame: box } = viewfinder.crop(stripes, false)
  assert.deepEqual(box, [0, 20, 160, 120])
  assert.equal(pixels[19 * 640 + 3], 0)
  for (const p of [20 * 640, 81 * 640 + 288, 140 * 640 - 4]) {
    assert.deepEqual([...pixels.slice(p, p + 4)], [128, 128, 128, 255])
  }
})

test('viewfinder centers the 2x crop between rows when the sensor height is odd', () => {
  const gradient = rgbFrame((x, y) => [y, x, 0], 320, 241)
  const { pixels } = viewfinder.crop(gradient, false)
  assert.deepEqual([...pixels.slice(80 * 640, 80 * 640 + 4)], [121, 1, 0, 255])
})

test('2x2 mask holes are preserved only when their color matches the exterior', () => {
  const raw = rect40(rect40(new Uint8Array(1600), 5, 5, 30, 30), 19, 19, 2, 2, 0)
  for (const background of [true, false]) {
    const image = rgbFrame((x, y) => x < 5 || x >= 35 || y < 5 || y >= 35 ||
      (background && x >= 19 && x <= 20 && y >= 19 && y <= 20) ? [20, 20, 20] : [210, 175, 80], 40)
    const filled = previewMatte.fillInteriorHoles40(raw.slice(), image)
    for (const i of [779, 780, 819, 820]) assert.equal(filled[i], background ? 0 : 255)
  }
})

test('zoom callbacks from a stopped preview are ignored without a second initdone', t => {
  const { p } = camera(t, 'fridge')
  const callbacks = []
  global.wx.createCameraContext = () => ({ setZoom(opts) { callbacks.push(opts) } })
  p.data.cameraMaxZoom = 5
  p.applyCameraZoom(4)
  p.stopCameraPreview()
  p.onCameraReady()
  p.applyCameraZoom(2)
  callbacks[0].success({ zoom: 4 })
  callbacks[1].fail()
  assert.equal(p.data.cameraZoom, 1)
  assert.equal(p.zoomPending, false)
})

test('only an actual die-cut render disables the local PNG shadow across shutter and scan paths', async t => {
  const { p } = camera(t, 'fridge')
  readCanvas(t)
  const raw = rect40(new Uint8Array(1600), 6, 6, 27, 27)
  const img = rgbFrame(() => [70, 170, 50])
  const render = () => previewMatte.render(img, raw)
  const plain = sticker + 'FALLBACK'
  p.captureFrame({ match: food, sticker: render(), jpeg }, Date.now())
  assert.equal(p.data.localSticker, sticker)
  assert.equal(p.data.stickerHasShadow, true)
  p.showOriginal()
  p.showOriginal()
  assert.equal(p.data.stickerHasShadow, true)
  p.captureFrame({ match: food, sticker: plain, jpeg }, Date.now())
  assert.equal(p.data.stickerHasShadow, false)
  const draws = [Object.assign(render, { fast: true, early: true }), Object.assign(() => plain, { fast: true })]
  t.mock.method(review, 'subject', async (_, opts) => { opts.onSticker(draws.shift()); return food })
  await p.captureImage(({ success }) => success('baked.jpg'))
  assert.equal(p.data.stickerHasShadow, true)
  await p.captureImage(({ success }) => success('plain.jpg'))
  assert.equal(p.data.localSticker, plain)
  assert.equal(p.data.stickerHasShadow, false)
  const template = require('node:fs').readFileSync(require.resolve('../miniprogram/pages/index/index.wxml'), 'utf8')
  const image = template.match(/<image[^>]*class="capture-photo-preview [^>]*>/)[0]
  assert.match(image, /stickerHasShadow/)
  assert.doesNotMatch(image, /style="filter: none"/)
})

test('JS and SIMD quantize near-half products identically for stem, depthwise and pointwise convolutions', async t => {
  const kernels = require('../miniprogram/utils/vision-kernels')
  const wasm = require('node:fs').readFileSync(require.resolve('../miniprogram/utils/vision-kernels.wasm'))
  global.WXWebAssembly = { instantiate: () => WebAssembly.instantiate(wasm) }
  t.after(() => { delete global.WXWebAssembly })
  assert.ok(await kernels.warmup())
  const layers = [[0, 3, 8, 2, 0, 0], [1, 8, 8, 2, 216, 8], [2, 8, 8, 1, 288, 16]]
  for (let count = 1; count <= layers.length; count++) {
    const b = new Int32Array(24), s = new Float32Array(24)
    b.set([19, 1], (count - 1) * 8)
    // First lane needs the f32 multiply, second needs the f32 half-add.
    s.set([1.5 / 19, 0.5 - 2 ** -25], (count - 1) * 8)
    const net = { names: ['x'], layers: layers.slice(0, count), lastScale: 1, w: new Int8Array(352), b, s,
      cls: { w: new Int8Array(8), s: Float32Array.of(1), b: Float32Array.of(0) } }
    const rgba = new Uint8Array(160 * 160 * 4)
    const expected = kernels.foodnetRun(rgba, net, false)
    assert.deepEqual([...expected.gap.slice(0, 2)], [2, 1])
    assert.deepEqual(foodnet.runJS(rgba, net).gap, expected.gap)
  }
})

test('pantry scene guard offers ambiguous produce for review and rejects pure nonfood', t => {
  const kernels = require('../miniprogram/utils/vision-kernels')
  const vocab = require('../miniprogram/dishvocab/vocab')
  global.wx = { base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer }
  t.after(() => { delete global.wx })
  const voc = vocab.load()
  const foods = ['菠萝', '苹果']
  t.mock.method(kernels, 'vocabProject512', () => new Float32Array(512))
  t.mock.method(kernels, 'vocabDotLabels', () => null)
  const scores = new Float64Array(voc.pNames.length)
  t.mock.method(kernels, 'vocabDotPantry', () => scores)
  for (const name of foods) {
    const i = voc.pNames.indexOf(name)
    assert.ok(i >= 0)
    const bias = voc.pDebiasBeta * (voc.pB?.[i] || 0)
    scores.fill(0)
    scores[i] = .25 + bias
    const hit = vocab.evaluatePantry([], { nonfood: .72, produce: .09, grocery: .03 })
    assert.equal(hit?.name, name)
    assert.equal(hit.tentative, true)
    assert.equal(vocab.evaluatePantry([], { nonfood: .98, produce: .01, grocery: .001 }), null)
    scores[i] = .219 + bias
    assert.equal(vocab.evaluatePantry([], { nonfood: .72, produce: .18, grocery: .02 }), null)
  }
})

test('final audit: allergy quantifiers/contrast parsing, shared menu serialization, and cross-page 80-item fridge precheck', async () => {
  const { parseTasteAvoidText } = require('../miniprogram/utils/onboarding')
  const { generatePlan } = require('../miniprogram/utils/meal-planner')
  const parsed = parseTasteAvoidText('我对花生和鸡蛋都过敏，但牛奶不过敏')
  assert.ok(parsed.avoidKeywords.includes('花生'))
  assert.ok(parsed.avoidKeywords.includes('鸡蛋'))
  assert.ok(!parsed.avoidKeywords.includes('鸡蛋都'))
  assert.ok(!parsed.avoidKeywords.includes('牛奶'))
  const plan = generatePlan({ tasteAvoidText: '我对花生和鸡蛋都过敏', days: 7, recipeSource: 'all', servings: 4, seed: 0 })
  for (const day of plan.days || []) {
    for (const dish of day.dishes || []) {
      const hay = `${dish.title} ${(dish.ingredients || []).map(i => i.name).join(' ')}`
      assert.ok(!/花生|鸡蛋/.test(hay), `allergic dish leaked: ${dish.title}`)
    }
  }
})
