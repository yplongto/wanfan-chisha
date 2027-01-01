const assert = require('node:assert/strict')
const test = require('node:test')
const previewMatte = require('../miniprogram/dishmodel/preview-matte')
const live = require('../miniprogram/vision/live')
const matte = require('../miniprogram/utils/frame-matte')
const review = require('../miniprogram/utils/photo-review')
const { zoomStepsFor } = require('../miniprogram/utils/camera-preview')
const { region } = require('../miniprogram/utils/meal-scene')
const media = require('../miniprogram/utils/media-sync')
const cropTools = require('../miniprogram/dishmodel/crop-box')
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
  const render = t.mock.method(cropTools, 'renderCropJpeg', async () => cropJpeg)
  const scan = t.mock.method(review, 'subject', async () => ({ name: '猫', kind: '宠物', source: 'semantic' }))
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
  await p.onFocusLoaded(loaded(p, 400, 600))
  await p.focusDish({ changedTouches: [{ clientX: 120, clientY: 160 }] })
  await p.toggleFocusTight()
  assert.equal(p.data.focusMode, 'tight')
  assert.equal(p.data.focusBox.width, 36)
  assert.equal(render.mock.callCount(), 0)
  assert.equal(upload.mock.callCount(), 0)
  await p.cutoutFocusedDish()
  assert.deepEqual(render.mock.calls.map(c => c.arguments), [['/tmp/distant.jpg', [168, 212, 144, 216]]])
  assert.deepEqual(scan.mock.calls.map(c => c.arguments[0]), [cropJpeg])
  assert.equal(p.captureDraft.origPath, '/tmp/distant.jpg')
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
  assert.equal(matte.usable(clean), true, 'the isolated compact subject has enough support on its own')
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

function loaded(p, width = 640, height = 640) {
  return { currentTarget: { dataset: { capture: p.data.captureTime } }, detail: { width, height } }
}

async function placeBox(p, queries) {
  const initial = p.onFocusLoaded(loaded(p))
  queries.shift()(rect)
  await initial
  const centered = p.data.focusBox
  const moved = p.focusDish(point)
  queries.shift()(rect)
  await moved
  assert.ok(p.data.focusBox.left < centered.left)
  assert.equal(p.data.tablePhoto, true)
  assert.equal(p.data.cropping, false)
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
      t.mock.method(review, 'subject', async () => null)
      const render = t.mock.method(cropTools, 'renderCropJpeg', async () => crop)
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
      await placeBox(p, queries)
      assert.equal(p.captureDraft, first)
      assert.equal(render.mock.callCount(), 0)
      await p.cutoutFocusedDish()
      assert.deepEqual(render.mock.calls.map(c => c.arguments[0]), [jpeg])
      assert.equal(p.captureDraft.origPath, jpeg)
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
  const scan = t.mock.method(review, 'subject', async () => null)
  t.mock.method(cropTools, 'renderCropJpeg', async () => crop)
  await p.captureImage(({ success }) => success(jpeg))
  p.editFridgeCandidate({ currentTarget: { dataset: { index: 0, field: 'name' } }, detail: { value: '青苹果' } })
  p.editFridgeCandidate({ currentTarget: { dataset: { index: 0, field: 'amount' } }, detail: { value: '3' } })
  p.chooseDishArea()
  assert.equal(p.data.fridgeCandidates.length, 1)
  assert.equal(p.data.fridgeCandidates[0].name, '青苹果')
  await placeBox(p, queries)
  assert.equal(upload.mock.callCount(), 1)
  await p.cutoutFocusedDish()
  assert.deepEqual(scan.mock.calls.map(c => c.arguments[0]), [jpeg])
  assert.equal(p.captureDraft.path, crop)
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
  const { parseTasteAvoidText, AVOID_CATEGORY_PATTERNS } = require('../miniprogram/utils/onboarding')
  const { buildGeneratePlanPayload } = require('../miniprogram/agent/fullstack-adapter')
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
    const expectedExcluded = [...new Set(names.flatMap(item =>
      Object.hasOwn(AVOID_CATEGORY_PATTERNS, item) ? [item, ...AVOID_CATEGORY_PATTERNS[item].source.split('|')] : [item]
    ))]
    assert.deepEqual(buildGeneratePlanPayload({ tasteAvoidText: text }).excluded_ingredients, expectedExcluded)
    const menu = ingredients(text)
    assert.ok(menu)
    for (const name of names) assert.ok(!menu.includes(name), text)
  }
})

function fridgeSelection(t) {
  const fixture = camera(t, 'fridge')
  const { p } = fixture
  p.releaseCapture()
  p.captureDraft = { path: jpeg, manual: true }
  Object.assign(p.data, { fridgePhoto: jpeg, fridgeText: '苹果' })
  p.chooseDishArea()
  return fixture
}

async function startFridgeCrop(t) {
  const { p, queries } = fridgeSelection(t)
  const session = p.captureDraft
  const pending = gate()
  const render = t.mock.method(cropTools, 'renderCropJpeg', () => pending.promise)
  await placeBox(p, queries)
  const result = p.cutoutFocusedDish()
  assert.equal(p.data.cropping, true)
  assert.deepEqual(render.mock.calls.map(c => c.arguments), [[jpeg, session.box]])
  const save = p.saveFridgeCapture()
  assert.equal(p.fridgeCommit, null)
  assert.equal(p.changeFridge.mock.callCount(), 0)
  return { p, queries, session, pending, render, result, save }
}

test('save is blocked during cropping, then only the confirmed draft can be saved once', async t => {
  const saved = t.mock.method(media, 'savePhoto', async () => 'wxfile://usr/cropped.jpg')
  const { p, session, pending, result, save, render } = await startFridgeCrop(t)
  await Promise.all([save, p.saveFridgeCapture(), p.cutoutFocusedDish()])
  assert.equal(render.mock.callCount(), 1)
  assert.equal(saved.mock.callCount(), 0)
  pending.resolve(crop)
  await result
  assert.notEqual(p.captureDraft, session)
  assert.equal(p.captureDraft.path, crop)
  assert.equal(p.captureDraft.origPath, jpeg)
  assert.equal(p.changeFridge.mock.callCount(), 0)
  const saving = p.saveFridgeCapture()
  assert.ok(p.fridgeCommit)
  await Promise.all([saving, p.saveFridgeCapture()])
  assert.deepEqual(saved.mock.calls.map(c => c.arguments[0]), [crop])
  assert.equal(p.changeFridge.mock.callCount(), 1)
  assert.equal(p.changeFridge.mock.calls[0].arguments[0].added[0].photo, 'wxfile://usr/cropped.jpg')
  assert.equal(p.fridgeCommit, null)
})

for (const reason of ['failed', 'outside', 'retake', 'close', 'scope', 'cancel', 'hide', 'text']) {
  test('pending crop save aborts on ' + reason, async t => {
    const saved = t.mock.method(media, 'savePhoto', async () => 'wxfile://usr/unexpected.jpg')
    const { p, session, pending, result, save } = await startFridgeCrop(t)
    const commit = t.mock.method(p, 'commitCrop')
    if (reason === 'close') {
      p.closeEditor()
      Object.assign(p.data, { editor: true, fridgeText: '下一次' })
    }
    if (reason === 'retake') p.retakePhoto()
    if (reason === 'scope') p.fridgeScope = {}
    if (reason === 'cancel') p.cancelChooseArea()
    if (reason === 'hide') { p.onHide(); p.active = true }
    if (reason === 'text') p.switchEditorMode({ currentTarget: { dataset: { mode: 'text' } } })
    if (reason === 'failed') pending.reject(Error('encoder failed'))
    else pending.resolve(reason === 'outside' ? '' : crop)
    await Promise.all([result, save])
    assert.equal(commit.mock.callCount(), 0)
    assert.equal(saved.mock.callCount(), 0)
    assert.equal(p.changeFridge.mock.callCount(), 0)
    assert.equal(p.fridgeCommit, null)
    assert.equal(p.data.cropping, false)
    if (reason === 'failed' || reason === 'outside') {
      assert.equal(p.captureDraft, session)
      assert.equal(session.path, jpeg)
      assert.match(p.data.photoTiming, /生成失败/)
      await p.saveFridgeCapture()
      assert.equal(p.changeFridge.mock.callCount(), 0)
    }
  })
}

test('cancel and reselect on the same draft isolates a late crop from the new confirmation', async t => {
  const { p, queries, session, pending, render, result, save } = await startFridgeCrop(t)
  const next = gate()
  render.mock.mockImplementationOnce(() => next.promise)
  p.cancelChooseArea()
  p.chooseDishArea()
  await placeBox(p, queries)
  const confirmed = p.cutoutFocusedDish()
  const token = session.cropping
  assert.ok(token)
  pending.resolve(crop)
  await Promise.all([result, save])
  assert.equal(p.captureDraft, session)
  assert.equal(session.cropping, token)
  assert.equal(p.data.cropping, true)
  assert.equal(p.data.tablePhoto, true)
  assert.equal(p.data.fridgePhoto, jpeg)
  const replacement = 'data:image/jpeg;base64,/9j/CCCC'
  next.resolve(replacement)
  await confirmed
  assert.equal(p.captureDraft.path, replacement)
  assert.equal(p.captureDraft.origPath, jpeg)
  assert.equal(p.data.cropping, false)
  assert.equal(p.changeFridge.mock.callCount(), 0)
})

for (const reason of ['new tap', 'tight']) {
  test('a late selector cannot replace a newer box or authorize a save: ' + reason, async t => {
    const { p, queries } = fridgeSelection(t)
    await placeBox(p, queries)
    const render = t.mock.method(cropTools, 'renderCropJpeg', async () => crop)
    const saved = t.mock.method(media, 'savePhoto')
    const stale = p.focusDish({ detail: { x: 150, y: 150 } })
    const save = p.saveFridgeCapture()
    const latest = reason === 'new tap' ? p.focusDish({ detail: { x: 12, y: 10 } }) : p.toggleFocusTight()
    await p.cutoutFocusedDish()
    assert.equal(render.mock.callCount(), 0)
    queries.pop()(rect)
    await latest
    const box = structuredClone(p.data.focusBox)
    const source = [...p.captureDraft.box]
    if (reason === 'new tap') assert.equal(box.left, 0)
    else assert.ok(Math.abs(box.width - 36) < 1e-9)
    queries.shift()(rect)
    await Promise.all([stale, save])
    assert.deepEqual(p.data.focusBox, box)
    assert.deepEqual(p.captureDraft.box, source)
    assert.equal(saved.mock.callCount(), 0)
    assert.equal(p.fridgeCommit, null)
    await p.cutoutFocusedDish()
    assert.deepEqual(render.mock.calls.map(c => c.arguments), [[jpeg, source]])
    assert.equal(p.captureDraft.path, crop)
    assert.equal(p.changeFridge.mock.callCount(), 0)
  })
}

for (const change of ['scope', 'draft']) test('a successful crop cannot authorize a later ' + change + ' before save resumes', async t => {
  const { p, pending, result, save } = await startFridgeCrop(t)
  pending.resolve(crop)
  await Promise.all([result, save])
  assert.equal(p.captureDraft.path, crop)
  const reconnect = gate()
  p.data.roomOffline = 'ROOM_UNAVAILABLE'
  p.reconnectForSave = () => reconnect.promise
  const persist = t.mock.method(p, 'persistFridgeCapture', async () => {})
  const saving = p.saveFridgeCapture()
  assert.ok(p.fridgeCommit)
  if (change === 'scope') p.fridgeScope = {}
  else p.captureDraft = { path: 'new.jpg' }
  reconnect.resolve(true)
  await saving
  assert.equal(persist.mock.callCount(), 0)
  assert.equal(p.changeFridge.mock.callCount(), 0)
  assert.equal(p.fridgeCommit, null)
})

test('a missing crop rectangle expires and the late selector cannot authorize a save', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { p, queries } = fridgeSelection(t)
  const read = t.mock.method(review, 'subject', async () => null)
  const render = t.mock.method(cropTools, 'renderCropJpeg', async () => crop)
  const measurement = p.onFocusLoaded(loaded(p))
  await p.saveFridgeCapture()
  t.mock.timers.tick(4000)
  await measurement
  assert.match(p.data.photoTiming, /无法定位/)
  assert.equal(p.fridgeCommit, null)
  queries.shift()(rect)
  await flush()
  assert.equal(p.data.focusBox, null)
  await p.cutoutFocusedDish()
  await p.saveFridgeCapture()
  assert.equal(render.mock.callCount(), 0)
  assert.equal(read.mock.callCount(), 0)
  assert.equal(p.changeFridge.mock.callCount(), 0)
})

test('retaking during an active crop invalidates the old callback before the next save', async t => {
  const { p, pending, save, result } = await startFridgeCrop(t)
  t.mock.method(review, 'subject', async () => null)
  const saved = t.mock.method(media, 'savePhoto', async () => 'wxfile://usr/new.jpg')
  p.retakePhoto()
  await p.captureImage(({ success }) => success('new.jpg'))
  pending.resolve(crop)
  await Promise.all([save, result])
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
  await start('other', 'update_fridge', { removed_names: ['鸡蛋'] }, { fridgeScope: 'room', roomCode: 'OTHER', fridgeRevision: 1 })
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

test('240px contour removes distant, weak and edge islands plus their fringe but keeps pairs and rods', () => {
  const view = { width: 240, height: 240, data: new Uint8ClampedArray(240 * 240 * 4) }
  const alpha = (x, y) => view.data[(y * 240 + x) * 4 + 3]
  const box = (x, y, w, h, a) => {
    for (let j = y; j < y + h; j++) for (let k = x; k < x + w; k++) {
      view.data.set([80, 90, 50, a], (j * 240 + k) * 4)
    }
  }
  const raw = rect40(new Uint8Array(1600), 17, 12, 9, 15)
  rect40(raw, 6, 12, 8, 15)
  rect40(raw, 27, 13, 5, 1, 90)
  rect40(raw, 34, 3, 3, 3)
  rect40(raw, 0, 15, 4, 6)
  box(102, 72, 54, 90, 255)
  box(36, 72, 48, 90, 255)
  box(162, 78, 30, 2, 166)
  box(200, 14, 26, 26, 75)
  box(204, 18, 18, 18, 225)
  box(0, 90, 24, 36, 255)
  box(160, 108, 12, 12, 180)
  box(4, 5, 2, 2, 64)
  box(156, 162, 1, 1, 96)
  box(157, 162, 2, 1, 55)
  assert.ok(previewMatte.cleanTopology(view, raw))
  for (const [x, y] of [[205, 20], [201, 15], [1, 97], [162, 110], [4, 5]]) assert.equal(alpha(x, y), 0)
  for (const [x, y] of [[120, 90], [50, 90], [180, 78], [156, 162], [158, 162]]) assert.ok(alpha(x, y))
})

test('second rim closes a weak five-cell toast hole but preserves a background opening and a weak channel', () => {
  const holes = [820, 819, 821, 780, 860]
  for (const which of ['toast', 'background', 'channel', 'unsupported']) {
    const mask = rect40(new Uint8Array(1600), 4, 4, 32, 32)
    if (which === 'unsupported') rect40(mask, 16, 16, 9, 9, 155)
    for (const i of holes) for (const d of [-1, 1, -40, 40]) mask[i + d] = 158
    for (const i of holes) mask[i] = 22
    if (which === 'channel') rect40(mask, 20, 0, 1, 19, 158)
    const image = rgbFrame((x, y) => x < 4 || x >= 36 || y < 4 || y >= 36 ||
      (which === 'background' && holes.includes(y * 40 + x)) ? [32, 25, 21] : [200, 163, 94], 40)
    const filled = previewMatte.fillInteriorHoles40(mask.slice(), image, null, mask)
    for (const i of holes) assert.equal(filled[i], which === 'toast' ? 255 : 22, which)
  }
})

test('a display-scale cavity takes foreground RGB and a larger handle stays open', () => {
  const view = rgbFrame(() => [126, 85, 71])
  for (const x of [118, 119, 120, 121, 122]) view.data.fill(0, (120 * 240 + x) * 4, (120 * 240 + x + 1) * 4)
  for (let y = 40; y < 80; y++) view.data.fill(0, (y * 240 + 40) * 4, (y * 240 + 80) * 4)
  const out = previewMatte.addDieCutBorder(view, 6)
  const pad = (out.width - 240) / 2
  const at = (x, y) => ((pad + y) * out.width + pad + x) * 4
  assert.deepEqual([...out.data.slice(at(120, 120), at(120, 120) + 4)], [126, 85, 71, 255])
  assert.equal(out.data[at(60, 60) + 3], 0)
})

test('exterior shadow suppression does not erase a weak interior or a one-cell nozzle', () => {
  const raw = rect40(new Uint8Array(1600), 12, 10, 16, 20)
  rect40(raw, 8, 14, 4, 8, 145)
  rect40(raw, 19, 18, 3, 3, 145)
  rect40(raw, 28, 12, 6, 1, 145)
  const view = rgbFrame((x, y) => raw[40 * y + x] === 145 ? [132, 131, 130]
    : raw[40 * y + x] ? [210, 60, 30] : [210, 210, 210], 40)
  const clean = previewMatte.suppressWeakEdges40(raw.slice(), raw, view)
  assert.ok(clean[18 * 40 + 10] < 96)
  assert.equal(clean[19 * 40 + 20], 145)
  assert.equal(clean[12 * 40 + 31], 145)
})

function isolatedDeviceModule(path, raw, kernels) {
  const mod = { exports: {} }
  require('node:vm').runInNewContext(require('node:fs').readFileSync(require.resolve(path), 'utf8'), {
    module: mod, setTimeout, clearTimeout,
    wx: { base64ToArrayBuffer: text => Uint8Array.from(Buffer.from(text, 'base64')).buffer },
    require(id) {
      if (id.endsWith('-weights')) return raw
      if (id === '../utils/vision-kernels') return kernels
      if (id === '../dishvocab/vocab.js') return { evaluateOpenVocab() {} }
      assert.fail('unexpected dependency ' + id)
    }
  })
  return mod.exports
}

const encodedArray = a => Buffer.from(a.buffer, a.byteOffset, a.byteLength).toString('base64')

test('optional INT8 RGB head follows the 40px mask, respects OIHW and fails back independently', () => {
  const raw = require('../miniprogram/dishmodel/foodnet-weights')
  const w1 = new Int8Array(288), w2 = new Int8Array(8)
  w1[4] = 1
  w2[0] = 2
  const matte80 = { w1: encodedArray(w1), w2: encodedArray(w2), s1: encodedArray(new Float32Array(8).fill(1)),
    b1: encodedArray(new Float32Array(8)), s2: encodedArray(Float32Array.of(1)), b2: encodedArray(Float32Array.of(0)) }
  const alpha = new Uint8Array(1600).fill(128)
  const kernels = { foodnetRun: () => ({ mask: alpha }) }
  const model = weights => isolatedDeviceModule('../miniprogram/dishmodel/foodnet', { ...raw, matte80: weights }, kernels)
  const net = model(matte80)
  const out = net.infer(new Uint8Array(160 * 160 * 4), true, { wasmOnly: true })
  const head = net.matte80For(out.mask)
  assert.equal(head.w1.length, 288)
  const frame = rgbFrame(x => x >= 120 ? [255, 0, 0] : [0, 255, 0])
  const refined = previewMatte.refineMask80(frame, alpha, null, head)
  assert.equal(refined.length, 6400)
  assert.equal(refined[3200 + 20], 128)
  assert.ok(refined[3200 + 60] > 215)
  assert.equal(matte.applyMaskSoft(frame, refined)[120 * 240 + 60], 128)
  assert.equal(alpha.every(v => v === 128), true)
  for (const bad of [null, { ...matte80, w1: 'AA==' }, { ...matte80, b1: encodedArray(new Float32Array(8).fill(NaN)) }]) {
    const fallback = model(bad)
    assert.equal(fallback.load().matte80, null)
    assert.equal(previewMatte.refineMask80(frame, alpha, null, fallback.load().matte80), alpha)
  }
})

test('pantry uses raw confidence, independent rank beta and reranks exactly the first eight foods', () => {
  const weights = require('../miniprogram/dishvocab/vocab-weights')
  const pNames = ['橙子', '苦瓜', '苹果', '土豆', '芹菜', '香蕉', '水杯', '菠菜', '黄瓜', '南瓜']
  const scores = [.30, .29, .28, .27, .269, .265, .15, .26, .259, .258]
  const query = new Float32Array(512)
  query[0] = 1
  const kernels = { prepareVocab() {}, vocabProject512: () => query, vocabDotPantry: () => scores, vocabDotLabels: () => null }
  const build = extra => isolatedDeviceModule('../miniprogram/dishvocab/vocab', {
    ...weights, pNames, pUnits: [], pRankBeta: undefined, pVisIdx: null,
    pW: encodedArray(new Int8Array(pNames.length * 512)), pS: encodedArray(new Float32Array(pNames.length)),
    pB: encodedArray(Float32Array.of(.05, 0, 0, 0, 0, 0, 0, 0, 0, 0)), pDebiasBeta: .55, ...extra
  }, kernels)
  assert.equal(build({}).evaluatePantry([]).name, '橙子')
  const adjusted = build({ pRankBeta: .55 }).evaluatePantry([])
  assert.equal(adjusted.name, '苦瓜')
  assert.equal(adjusted.score, .29)
  const w = new Int8Array(512 * 4)
  w[0] = -1; w[512] = 1; w[1024] = 1; w[1536] = 1
  const bank = { pVisIdx: [0, 1, 8, 9], pVisW: encodedArray(w), pVisS: encodedArray(Float32Array.of(1, .50, .95, 1)),
    pVisCenter: encodedArray(new Float32Array(512)) }
  const reranked = build(bank)
  const hit = reranked.evaluatePantry([])
  assert.equal(hit.name, '黄瓜')
  assert.equal(hit.score, .259)
  assert.equal(hit.tentative, true)
  assert.ok(!hit.alternatives.includes('南瓜'))
  const clear = build({ ...bank, pVisS: encodedArray(Float32Array.of(1, .20, 1, 1)) }).evaluatePantry([])
  assert.equal(clear.name, '黄瓜')
  assert.ok(clear.margin < 0)
  assert.equal(clear.tentative, true, 'visual reranking cannot override a negative raw margin')
  const packed = build({ ...bank, pNames: pNames.map(n => n === '黄瓜' ? '果汁' : n) }).evaluatePantry([])
  assert.equal(packed.name, '苦瓜', 'packaged goods get the lower visual weight')
  // Sparse centering around 0.28 protects uncovered classes (苹果=0.28) from mediocre covered rivals (vis=0.45)
  const uncovered = build({ ...bank, pVisS: encodedArray(Float32Array.of(1, .10, .45, 1)) }).evaluatePantry([])
  assert.equal(uncovered.name, '苹果', 'mediocre visual match must not overtake an uncovered candidate')
  assert.equal(build({ ...bank, pVisIdx: [0, 1] }).evaluatePantry([]).name, '橙子')
  const guarded = build({ ...bank, pNames: pNames.map(n => n === '水杯' ? '洗洁精' : n) })
  scores[8] = .311
  assert.equal(guarded.evaluatePantry([]).tentative, true, 'near tie despite a clear visual lead')
  scores[8] = .318
  assert.equal(guarded.evaluatePantry([]).tentative, false, 'safe visual lead still clears review')
  scores[6] = .33
  assert.equal(guarded.evaluatePantry([]).name, '黄瓜')
  assert.equal(guarded.evaluatePantry([]).tentative, true, 'raw detergent winner survives the household prior')
  scores[8] = .259
  scores[6] = .31
  assert.equal(reranked.evaluatePantry([]).kind, '生活用品')
  scores[6] = .1
  scores.fill(.205)
  assert.equal(reranked.evaluatePantry([]), null)
})

test('close known rivals only yield to a distinct open dish under supervised uncertainty and food evidence', () => {
  const first = { names: ['盖饭', '炒饭', '炒面'], logits: Float32Array.of(.5, .4, .2), scene: { nonfood: .05, dish: .90 } }
  const decide = (fields, input = first) => foodnet.decide(input, null, { vocab: { evaluateOpenVocab: () => ({
    dim: 512, affinity: .53, protoSim: .52, bestProtoSim: .53, p15: .48, p50: .55, topGroup: '菜品',
    bestDishSim: .26, bestKSim: .26, bestNonFoodSim: .19, sTextSim: .20, uName: '海南鸡饭',
    uSim: .255, uRawSim: .254, u2Name: '椰浆饭', u2Sim: .236, itemsFor: () => [], ...fields
  }) } })
  const result = decide({})
  assert.equal(result.name, '海南鸡饭')
  assert.equal(result.tentative, true)
  assert.deepEqual(result.items, [])
  assert.deepEqual(result.alternatives, ['盖饭', '椰浆饭'])
  assert.equal(decide({ sTextSim: .235 }).name, '盖饭')
  assert.equal(decide({ bestNonFoodSim: .235 }).name, '盖饭')
  assert.equal(decide({}, { ...first, scene: { nonfood: .75 } }).needObjectCheck, true)
  assert.equal(decide({}, { ...first, logits: Float32Array.of(5, .4, .2) }).name, '盖饭')
  // A clearly dominant open dish (beats best known >= 0.025 and supervised text > 0.045) promotes even at lower floor
  assert.equal(decide({ uSim: .215, uRawSim: .202, bestKSim: .185, sTextSim: .160, bestNonFoodSim: .170, u2Sim: .190 }).name, '海南鸡饭')
})

for (const earlySave of [false, true]) test('typed household safety survives server deduplication' + (earlySave ? ' during quick save' : ''), async t => {
  const { p } = camera(t, 'fridge', true)
  const upload = gate()
  t.mock.method(review, 'subject', async () => null)
  t.mock.method(media, 'resolveMediaRef', async () => 'cloud.png')
  t.mock.method(media, 'preparePhotoForSync', async (_, __, options) => {
    await upload.promise
    options.onAnalysis({ engine: 'openai_vision', ingredients: [
      { name: '疑似漂白剂', kind: '生活用品' }, { name: '漂白剂', amount: 9, kind: '食材' },
      { name: '清洁剂', category: '食材', kind: '生活用品' }
    ] })
    return ref
  })
  const text = '漂白剂 2 瓶、清洁剂 3 瓶'
  if (!earlySave) p.data.fridgeText = text
  const scan = p.captureImage(({ success }) => success(jpeg))
  if (earlySave) p.editFridgeText({ detail: { value: text } })
  const saving = earlySave && p.saveFridgeCapture()
  upload.resolve()
  await scan
  assert.equal(p.data.fridgeCandidates.length, 0)
  await (saving || p.saveFridgeCapture())
  const rows = p.changeFridge.mock.calls[0].arguments[0].added
  assert.deepEqual(rows.map(r => [r.name, r.amount, r.kind, r.category]), [
    ['漂白剂', 2, '生活用品', '生活用品'], ['清洁剂', 3, '生活用品', '生活用品']
  ])
})

test('cloud other veto clears local food, ingredients and cached dish even on late local completion', async t => {
  const { p } = camera(t, 'recipes', true)
  const pending = gate()
  const other = { name: '其他', kind: '其他', source: 'openai_vision' }
  t.mock.method(review, 'subject', () => pending.promise)
  t.mock.method(media, 'resolveMediaRef', async () => 'cloud.png')
  t.mock.method(media, 'preparePhotoForSync', async (_, __, options) => {
    options.onAnalysis({ engine: 'openai_vision', subject: other, ingredients: ['豆腐'] })
    return ref
  })
  const scan = p.captureImage(({ success }) => success(jpeg))
  await flush()
  assert.equal(p.data.subject.kind, '其他')
  pending.resolve({ ...food, items: ['豆腐'] })
  await scan
  assert.equal(p.data.subject.kind, '其他')
  assert.deepEqual(p.data.dishPicks, [])
  assert.equal(p.captureDraft.dishMatch, null)
  assert.equal(p.data.localPhoto, false)
})

for (const reason of ['absolute age', 'center change']) test('stable preview is rechecked on ' + reason, async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 5000 })
  const { p, watch, takePhoto } = camera(t, 'recipes')
  const sample = new Uint8Array(768).fill(85), recent = sample.slice()
  if (reason === 'center change') recent.fill(210, (7 * 16 + 7) * 3, (7 * 16 + 10) * 3)
  assert.ok(live.same(sample, recent), 'global signature alone would still allow reuse')
  const stable = { sample, at: Date.now(), started: Date.now() - (reason === 'absolute age' ? 1100 : 180), match: food }
  const oldSticker = t.mock.fn(() => sticker)
  watch({ current: () => stable, snapshot: () => ({ ...stable, jpeg, sticker }),
    grabFresh: () => ({ view: frame, at: Date.now(), sample: recent, verified: true,
      match: food, sticker: oldSticker, encodeJpeg: () => jpeg }) })
  p.frameWatch.jpegReady = true
  p.data.cameraHint = food.name
  const scan = t.mock.method(review, 'subject', async (_, options) => {
    assert.equal(options.sensor, frame)
    assert.ok(!options.preview)
    return { ...food, name: '青菜' }
  })
  const result = p.captureWithCamera()
  assert.equal(p.data.subject, null)
  assert.equal(p.data.localSticker, '')
  t.mock.timers.tick(1)
  await result
  await flush()
  assert.equal(oldSticker.mock.callCount(), 0)
  assert.equal(takePhoto.mock.callCount(), 0)
  assert.equal(scan.mock.callCount(), 1)
  assert.equal(p.data.subject.name, '青菜')
})

test('interactive still dish and fridge scans require WASM before either crop', t => {
  const classifier = require('../miniprogram/dishmodel/classifier')
  t.mock.method(foodnet, 'available', () => true)
  const infer = t.mock.method(foodnet, 'infer', () => null)
  for (const scan of [classifier.scanDish, classifier.scanFridge]) {
    assert.equal(scan(new Uint8Array(160 * 160 * 4), assert.fail, assert.fail, {}), null)
    assert.equal(infer.mock.calls.at(-1).arguments[2].wasmOnly, true)
  }
})

for (const failure of ['absent', 'png', 'throws']) test('native shutter replaces a deferred JPEG encoder when canvas is ' + failure, t => {
  const { p, watch, takePhoto } = camera(t)
  const deferredEncode = t.mock.fn()
  if (failure !== 'absent') wx.createOffscreenCanvas = () => ({
    getContext: () => ({ createImageData: () => ({}), putImageData() {} }),
    toDataURL() { if (failure === 'throws') throw Error('unsupported'); return sticker }
  })
  const stable = { at: Date.now(), started: Date.now() - 130, match: food }
  watch({ current: () => stable, snapshot: () => ({ ...stable, deferredEncode }),
    grabFresh: () => ({ ...stable, encodeJpeg: deferredEncode }) })
  p.captureWithCamera()
  assert.equal(takePhoto.mock.callCount(), 1)
  assert.equal(deferredEncode.mock.callCount(), 0)
  assert.equal(p.data.photoEncoding, false)
})

for (const target of ['recipes', 'fridge']) test(target + ' can explicitly keep text after a JPEG failure', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 5000 })
  const { p } = camera(t, target)
  p.data.draft.title = '手填豆腐'
  p.data.fridgeText = '手填豆腐'
  const encoded = p.captureFrame({ deferredEncode: () => '', verified: false }, Date.now())
  t.mock.timers.tick(1)
  await encoded
  assert.match(p.data.photoTiming, /放弃照片，仅保存文字/)
  p.switchEditorMode({ currentTarget: { dataset: { mode: 'text' } } })
  assert.equal(p.captureDraft.nameOnly, true)
  if (target === 'fridge') await p.saveFridgeCapture()
  else await p.saveDish()
  const item = target === 'fridge' ? p.changeFridge.mock.calls[0].arguments[0].added[0] : p.saveLocal.mock.calls[0].arguments[0].dishes[0]
  assert.equal(item.name || item.title, '手填豆腐')
  assert.ok(!item.photo)
})

test('switching to text releases the fridge crop lock and invalidates the late selector', async t => {
  const { p, queries } = fridgeSelection(t)
  const session = p.captureDraft
  const scan = t.mock.method(review, 'subject', assert.fail)
  t.mock.method(media, 'savePhoto', async () => 'wxfile://usr/full.jpg')
  const measurement = p.onFocusLoaded(loaded(p))
  const save = p.saveFridgeCapture()
  p.switchEditorMode({ currentTarget: { dataset: { mode: 'text' } } })
  assert.equal(session.measure, null)
  assert.equal(p.data.tablePhoto, false)
  assert.equal(session.table, false)
  queries.shift()(rect)
  await Promise.all([save, measurement])
  assert.equal(p.data.focusBox, null)
  assert.equal(session.box, null)
  assert.equal(scan.mock.callCount(), 0)
  assert.equal(p.changeFridge.mock.callCount(), 0)
  await p.saveFridgeCapture()
  assert.equal(p.changeFridge.mock.calls[0].arguments[0].added[0].name, '苹果')
})

test('the white sticker backing leaves a real 2x2 opening transparent through PNG rendering', t => {
  const read = readCanvas(t)
  const raw = rect40(rect40(new Uint8Array(1600), 5, 5, 30, 30), 19, 19, 2, 2, 0)
  const source = rgbFrame((x, y) => raw[(y / 6 | 0) * 40 + (x / 6 | 0)] ? [206, 145, 99] : [25, 24, 25])
  assert.equal(previewMatte.render(source, raw), sticker)
  const { width, height, data } = read()
  assert.equal(data[((height >> 1) * width + (width >> 1)) * 4 + 3], 0)
})

test('a changed sensor center refreshes the tracker even between two sampled previews', t => {
  const { p } = camera(t)
  const trackers = []
  let receive
  const context = { onCameraFrame(fn) { receive = fn; return { start() {}, stop() {} } } }
  const scene = { tracking(_, update) {
    const tracker = { stable: null, update, current() { return this.stable },
      stop() { this.stable = null; update('') }, frame: t.mock.fn() }
    trackers.push(tracker)
    return tracker
  } }
  const mod = { exports: {} }
  require('node:vm').runInNewContext(require('node:fs').readFileSync(require.resolve('../miniprogram/utils/camera-preview'), 'utf8'), {
    module: mod, wx: { createCameraContext: () => context },
    require(id, ready) { return id === './photo-review' ? review : ready(scene) }
  })
  Object.assign(p, mod.exports.cameraPreview)
  p.onCameraReady()
  const first = trackers[0]
  first.stable = { match: food, started: Date.now() - 120, qSig: new Uint8Array(768).fill(90) }
  first.update(food.name)
  const view = rgbFrame(() => [90, 90, 90], 160)
  for (const invalid of [null, {}, { ...view, data: null }, { ...view, width: 0 },
    { ...view, height: -1 }, { ...view, data: new ArrayBuffer(12) }]) receive(invalid)
  assert.equal(first.frame.mock.callCount(), 0)
  assert.equal(trackers.length, 1)
  receive(view)
  assert.equal(trackers.length, 1)
  assert.equal(p.data.cameraHint, food.name)
  for (const x of [65, 75, 85]) view.data.fill(225, (75 * 160 + x) * 4, (75 * 160 + x) * 4 + 3)
  receive(view)
  assert.equal(trackers.length, 2)
  assert.equal(p.data.cameraHint, '')
  assert.equal(trackers[1].frame.mock.calls[0].arguments[0], view)
})

test('matte80 uses the 160px crop, fractional avg_pool2d RGB and the original quantized FPN logits', () => {
  const digest = bytes => require('node:crypto').createHash('sha256').update(bytes).digest('hex')
  const rgba = rgbFrame((x, y) => [(7 * x + 13 * y + x * y) % 256, (3 * x + y + 1) % 256,
    (5 * y + 2 * x + (x % 2) * (y % 2)) % 256], 160).data
  const original = Uint8Array.from({ length: 1600 }, (_, i) => i * 37 % 220 + 18)
  const w1 = new Int8Array(288)
  w1[4] = 1; w1[12] = -1; w1[19] = 2; w1[32] = 1
  const matte80 = { w1: encodedArray(w1), w2: encodedArray(Int8Array.of(2, 0, 0, 0, 0, 0, 0, 0)),
    s1: encodedArray(new Float32Array(8).fill(1)), b1: encodedArray(new Float32Array(8)), s2: 1, b2: 0 }
  const net = isolatedDeviceModule('../miniprogram/dishmodel/foodnet',
    { ...require('../miniprogram/dishmodel/foodnet-weights'), matte80 }, { foodnetRun: () => ({ mask: original }) })
  const { mask } = net.infer(rgba, true, { wasmOnly: true })
  rgba.fill(0) // The sensor buffer can be recycled before the shutter.
  const { head, rgb80 } = net.matte80InputsFor(mask)
  assert.equal(net.matte80For(mask), head)
  assert.equal(rgb80.length, 80 * 80 * 3)
  assert.equal(rgb80.BYTES_PER_ELEMENT, 1)
  // Python reference: mean over axes (2,4) of normalized CHW.reshape(3,80,2,80,2).
  // Round only for the uint8 view. The OIHW convolution below uses the unrounded means.
  assert.equal(digest(rgb80), '20e970fd814444218cb9650292bd0ac34335f9c9b51f2120933817d081b7eccf')
  const view = rgbFrame(() => [0, 255, 0], 192)
  const refine = a => previewMatte.refineMask80(view, a, null, head, original, rgb80)
  const raw = refine(original)
  assert.equal(digest(raw), 'aa2599637fba4d784727092d4c756254f1fb2a17821cc3c0599fb445736bc989')
  const clean = rect40(rect40(rect40(original.slice(), 4, 5, 4, 5, 0), 17, 18, 2, 2, 255), 22, 26, 5, 2, 64)
  const adjusted = refine(clean)
  const up = a => matte.applyMaskSoft({ width: 80, height: 80 }, a, true)
  const before = up(original), after = up(clean)
  for (let i = 0; i < raw.length; i++) {
    const expected = after[i] < 8 ? 0 : Math.max(0, Math.min(255, Math.round(raw[i] + after[i] - before[i])))
    assert.equal(adjusted[i], expected, 'structural correction at ' + i)
  }
})

test('legacy matte80 averages a 2x2 patch instead of taking the bright center sample', () => {
  const head = { w1: new Int8Array(288), w2: new Int8Array(8), s1: new Float32Array(8).fill(1),
    b1: new Float32Array(8), s2: [1], b2: [0] }
  head.w1[4] = head.w2[0] = 1
  const view = rgbFrame((x, y) => [x % 2 && y % 2 ? 255 : 0, 0, 0], 160)
  const alpha = new Uint8Array(1600).fill(128)
  assert.ok(previewMatte.refineMask80(view, alpha, null, head).every(a => a === 128))
})

test('two-cell handles survive at the joint and tip, and unsupported weak bands stay unchanged', () => {
  const raw = rect40(new Uint8Array(1600), 12, 12, 16, 16)
  rect40(raw, 28, 16, 9, 2, 132)
  rect40(raw, 18, 3, 2, 9, 132)
  rect40(raw, 3, 16, 9, 8, 132)
  const view = rgbFrame((x, y) => raw[y * 40 + x] === 132 ? [132, 131, 130]
    : raw[y * 40 + x] ? [210, 60, 30] : [210, 210, 210], 40)
  const clean = previewMatte.suppressWeakEdges40(raw.slice(), raw, view)
  for (let i = 0; i < 9; i++) for (let j = 0; j < 2; j++) {
    assert.equal(clean[(16 + j) * 40 + 28 + i], 132)
    assert.equal(clean[(3 + i) * 40 + 18 + j], 132)
  }
  assert.equal(clean[20 * 40 + 5], 132, 'no nearby foreground color')
  assert.equal(clean[20 * 40 + 10], 64, 'broad shadow next to foreground')
})

test('weak 2x2 openings retain a transparent center through isolation, fill and the PNG backing', t => {
  const read = readCanvas(t)
  for (const a of [76, 90, 107]) {
    const raw = rect40(rect40(new Uint8Array(1600), 5, 5, 30, 30), 19, 19, 2, 2, a)
    const view = rgbFrame((x, y) => raw[(y / 6 | 0) * 40 + (x / 6 | 0)] >= 180 ? [206, 145, 99] : [25, 24, 25])
    const holes = []
    const clean = previewMatte.isolateMask40(raw)
    previewMatte.fillInteriorHoles40(clean, view, null, raw, holes)
    assert.deepEqual(holes.sort((a, b) => a - b), [779, 780, 819, 820])
    assert.equal(previewMatte.render(view, raw), sticker)
    const { width, height, data } = read()
    assert.equal(data[((height >> 1) * width + (width >> 1)) * 4 + 3], 0)
    assert.equal(raw[820], a)
    const solid = rgbFrame(() => [206, 145, 99], 40)
    assert.equal(previewMatte.fillInteriorHoles40(previewMatte.isolateMask40(raw), solid, null, raw)[820], 255)
  }
})

test('commitCrop inherits only retained household names and merges subsequent safety classifications', async t => {
  const { p } = camera(t, 'fridge', true)
  p.data.fridgeText = '漂白剂 2 瓶、果汁 1 瓶'
  p.data.fridgeCandidates = [{ name: '清洁剂', amount: '3', unit: '瓶' }]
  p.captureDraft = { path: jpeg, manual: true, household: new Set(['漂白剂', '清洁剂', '已删除']) }
  t.mock.method(media, 'resolveMediaRef', async () => 'cloud.png')
  t.mock.method(media, 'preparePhotoForSync', async (_, __, options) => {
    options.onAnalysis?.({ ingredients: [{ name: '漂白剂', kind: '食物' }, { name: '果汁', kind: '生活用品' }] })
    return ref
  })
  p.chooseDishArea()
  await p.commitCrop(crop)
  assert.deepEqual(p.captureDraft.household, new Set(['漂白剂', '清洁剂', '果汁']))
  await p.saveFridgeCapture()
  const rows = p.changeFridge.mock.calls[0].arguments[0].added
  assert.deepEqual(rows.map(r => [r.name, r.amount]), [['清洁剂', 3], ['漂白剂', 2], ['果汁', 1]])
  assert.ok(rows.every(r => r.kind === '生活用品' && r.category === '生活用品'))
})

for (const change of ['none', 'scope', 'draft']) test('ID-only upload waits for independent safety analysis on save, change=' + change, async t => {
  const { p } = camera(t, 'fridge', true)
  const pending = gate()
  t.mock.method(review, 'subject', async () => null)
  t.mock.method(media, 'resolveMediaRef', async () => 'cloud.png')
  t.mock.method(media, 'preparePhotoForSync', async () => ref)
  const analyze = t.mock.method(api, 'analyzeCollabPhoto', () => pending.promise)
  const scan = p.captureImage(({ success }) => success(jpeg))
  await flush()
  assert.equal(analyze.mock.callCount(), 1)
  p.editFridgeText({ detail: { value: '漂白剂 2 瓶' } })
  const saving = p.saveFridgeCapture()
  await flush()
  const early = p.changeFridge.mock.callCount()
  if (change === 'scope') p.fridgeScope = {}
  if (change === 'draft') p.captureDraft = { path: crop }
  pending.resolve({ ingredients: [{ name: '漂白剂', kind: '生活用品' }, { name: '不应恢复' }] })
  await Promise.all([scan, saving])
  assert.equal(early, 0)
  assert.equal(p.changeFridge.mock.callCount(), change === 'none' ? 1 : 0)
  if (change === 'none') {
    const rows = p.changeFridge.mock.calls[0].arguments[0].added
    assert.deepEqual(rows.map(r => [r.name, r.amount, r.kind, r.category]), [['漂白剂', 2, '生活用品', '生活用品']])
  }
})

for (const reason of ['1030ms', 'missing', 'changed', 'valid']) test('native shutter rechecks center and absolute prediction age at consumption: ' + reason, async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 5000 })
  const { p, watch, takePhoto } = camera(t)
  const sample = new Uint8Array(768).fill(90)
  const stable = { sample, started: Date.now() - 830, at: Date.now(), match: food, verified: true }
  const recent = sample.slice()
  if (reason === 'changed') recent.fill(225, (7 * 16 + 7) * 3, (7 * 16 + 10) * 3)
  const fresh = t.mock.fn(() => reason === 'missing' ? null : { sample: recent, at: Date.now(), encodeJpeg: assert.fail })
  watch({ current: () => stable, grabFresh: fresh })
  p.frameWatch.jpegReady = false
  p.data.cameraHint = food.name
  const scan = t.mock.method(review, 'subject', async () => null)
  p.captureWithCamera()
  assert.equal(takePhoto.mock.callCount(), 1)
  t.mock.timers.tick(30)
  await takePhoto.mock.calls[0].arguments[0].success({ tempImagePath: jpeg })
  assert.equal(fresh.mock.callCount(), 1)
  const options = scan.mock.calls[0].arguments[1]
  if (reason === '1030ms') t.mock.timers.tick(170) // Image decoding completes after the 900ms limit.
  assert.equal(options.preview, reason === 'valid' ? stable : null)
})


test('poolRgb80 composites transparent padding onto white identically to opaque white padding', () => {
  const rgbaTrans = new Uint8ClampedArray(160 * 160 * 4)
  const rgbaWhite = new Uint8ClampedArray(160 * 160 * 4)
  for (let y = 0; y < 160; y++) {
    for (let x = 0; x < 160; x++) {
      const p = (y * 160 + x) * 4
      if (y < 20 || y >= 140) {
        // Transparent black letterbox bar vs opaque white bar
        rgbaTrans[p] = 0; rgbaTrans[p + 1] = 0; rgbaTrans[p + 2] = 0; rgbaTrans[p + 3] = 0
        rgbaWhite[p] = 255; rgbaWhite[p + 1] = 255; rgbaWhite[p + 2] = 255; rgbaWhite[p + 3] = 255
      } else if (y === 20) {
        // Semi-transparent edge pixel (alpha = 128)
        rgbaTrans[p] = 60; rgbaTrans[p + 1] = 100; rgbaTrans[p + 2] = 180; rgbaTrans[p + 3] = 128
        rgbaWhite[p] = 255 + Math.trunc(((60 - 255) * 128) / 255)
        rgbaWhite[p + 1] = 255 + Math.trunc(((100 - 255) * 128) / 255)
        rgbaWhite[p + 2] = 255 + Math.trunc(((180 - 255) * 128) / 255)
        rgbaWhite[p + 3] = 255
      } else {
        rgbaTrans[p] = rgbaWhite[p] = (x * 7 + y) % 256
        rgbaTrans[p + 1] = rgbaWhite[p + 1] = (x + y * 5) % 256
        rgbaTrans[p + 2] = rgbaWhite[p + 2] = (x * 3 + y * 2) % 256
        rgbaTrans[p + 3] = rgbaWhite[p + 3] = 255
      }
    }
  }
  const origA = new Uint8Array(1600).fill(180)
  const origB = new Uint8Array(1600).fill(180)
  const w1 = new Int8Array(288); w1[4] = 1
  const matte80 = { w1: encodedArray(w1), w2: encodedArray(Int8Array.of(1, 0, 0, 0, 0, 0, 0, 0)),
    s1: encodedArray(new Float32Array(8).fill(1)), b1: encodedArray(new Float32Array(8)), s2: 1, b2: 0 }
  let call = 0
  const net = isolatedDeviceModule('../miniprogram/dishmodel/foodnet',
    { ...require('../miniprogram/dishmodel/foodnet-weights'), matte80 },
    { foodnetRun: () => ({ mask: call++ === 0 ? origA : origB }) })
  const outA = net.infer(rgbaTrans, true, { wasmOnly: true })
  const outB = net.infer(rgbaWhite, true, { wasmOnly: true })
  const inA = net.matte80InputsFor(outA.mask)
  const inB = net.matte80InputsFor(outB.mask)
  assert.deepEqual([...inA.rgb80], [...inB.rgb80])
  assert.deepEqual([...inA.rgb80.quarters], [...inB.rgb80.quarters])
})

test('mixed weak-alpha 2x2 openings [75,90,90,90] stay open regardless of traversal order', () => {
  const perms = [[75, 90, 90, 90], [90, 75, 90, 90], [90, 90, 75, 90], [90, 90, 90, 75]]
  for (const vals of perms) {
    const raw = rect40(new Uint8Array(1600), 5, 5, 30, 30)
    raw[19 * 40 + 19] = vals[0]; raw[19 * 40 + 20] = vals[1]
    raw[20 * 40 + 19] = vals[2]; raw[20 * 40 + 20] = vals[3]
    const view = rgbFrame((x, y) => {
      const gx = (x / 6) | 0, gy = (y / 6) | 0
      return raw[gy * 40 + gx] >= 180 ? [206, 145, 99] : [55, 54, 55]
    })
    const holes = []
    const clean = previewMatte.isolateMask40(raw)
    previewMatte.fillInteriorHoles40(clean, view, null, raw, holes)
    assert.deepEqual(holes.sort((a, b) => a - b), [779, 780, 819, 820])
  }
})

test('changeSession(false) clears signed-in planDays so guest never inherits account manual dishes or photos', t => {
  const store = {
    'dinner-local-v1': { planOptions: { mode: 'weekly', meatRatio: 0.5, budget: 0 }, dishes: [] },
    'dinner-guest-v1': { planOptions: { mode: 'weekly', meatRatio: 0.5, budget: 0 }, dishes: [] }
  }
  const origWx = global.wx
  global.wx = {
    getStorageSync: k => store[k],
    setStorageSync: (k, v) => { store[k] = v },
    removeStorageSync: k => { delete store[k] },
    showToast() {}
  }
  t.after(() => { global.wx = origWx })
  const page = Object.assign(Object.create(null), definition, {
    data: structuredClone(definition.data),
    setData(patch, cb) { Object.assign(this.data, patch); cb?.() },
    skippedIngredients: new Set(),
    stopPolling() {}, startPolling() {}, clearOffers() {}, releaseCapture() {},
    resetFridge() {}, selectMenuDate() {}, showSettingsPanel() {}, restoreRoom() {},
    workspaceData: () => ({ planOptions: { mode: 'weekly', meatRatio: 0.5, budget: 0 } })
  })
  page.data.todayKey = '2026-12-26'
  page.storageKey = 'dinner-local-v1'
  page._planStorageKey = 'dinner-local-v1'
  page.data.planDays = [{
    id: 'day1', label: '周一',
    dishes: [{ id: 'm1', title: '账户私房菜', manual: true, photo: 'wxfile://account_secret.jpg', costCents: 1200 }]
  }]
  page.data.activePlanDay = page.data.planDays[0]
  assert.equal(page.changeSession(false), true)
  const guestTitles = (page.data.planDays || []).flatMap(d => (d.dishes || []).map(x => x.title))
  const guestPhotos = (page.data.planDays || []).flatMap(d => (d.dishes || []).map(x => x.photo).filter(Boolean))
  assert.ok(!guestTitles.includes('账户私房菜'))
  assert.ok(!guestPhotos.includes('wxfile://account_secret.jpg'))
})

for (const timing of ['beforeUpload', 'afterCrop']) test('ID-only upload protects unverified manual item 漂白剂: ' + timing, async t => {
  const { p } = camera(t, 'fridge', true)
  const upGate = gate()
  t.mock.method(review, 'subject', async () => null)
  t.mock.method(media, 'resolveMediaRef', async () => 'cloud.png')
  t.mock.method(media, 'preparePhotoForSync', async () => timing === 'beforeUpload' ? upGate.promise : ref)
  const analyze = t.mock.method(api, 'analyzeCollabPhoto', async () => ({
    ingredients: [{ name: '漂白剂', kind: '生活用品' }]
  }))
  if (timing === 'beforeUpload') {
    const scan = p.captureImage(({ success }) => success(jpeg))
    p.editFridgeText({ detail: { value: '漂白剂 2 瓶' } })
    const saving = p.saveFridgeCapture()
    await flush()
    assert.equal(p.changeFridge.mock.callCount(), 0)
    upGate.resolve(ref)
    await Promise.all([scan, saving])
  } else {
    p.data.fridgeText = '漂白剂 2 瓶'
    p.captureDraft = { path: jpeg, manual: true }
    p.chooseDishArea()
    await p.commitCrop(crop)
    await p.saveFridgeCapture()
  }
  assert.equal(analyze.mock.callCount(), 1)
  const rows = p.changeFridge.mock.calls[0].arguments[0].added
  assert.deepEqual(rows.map(r => [r.name, r.kind, r.category]), [['漂白剂', '生活用品', '生活用品']])
})

for (const changed of [true, false]) test('native shutter verifies decoded photo center before reusing preview: changed=' + changed, async t => {
  const { p, watch, takePhoto } = camera(t)
  const sample = new Uint8Array(768).fill(90)
  const stable = { sample, started: Date.now() - 100, at: Date.now(), match: food, verified: true }
  watch({ current: () => stable, grabFresh: () => ({ sample: sample.slice(), at: Date.now(), encodeJpeg: assert.fail }) })
  p.frameWatch.jpegReady = false
  p.data.cameraHint = food.name
  wx.createOffscreenCanvas = () => ({
    createImage() {
      const img = {}
      Object.defineProperty(img, 'src', { set() { Promise.resolve().then(() => img.onload?.()) } })
      return img
    },
    getContext: () => ({
      clearRect() {}, drawImage() {},
      getImageData() {
        const data = new Uint8ClampedArray(16 * 16 * 4)
        for (let i = 0; i < 16 * 16; i++) {
          const x = i % 16, y = (i / 16) | 0
          const v = changed && x >= 6 && x < 10 && y >= 6 && y < 10 ? 225 : 90
          data[i * 4] = data[i * 4 + 1] = data[i * 4 + 2] = v; data[i * 4 + 3] = 255
        }
        return { width: 16, height: 16, data }
      }
    })
  })
  const scan = t.mock.method(review, 'subject', async () => null)
  p.captureWithCamera()
  await takePhoto.mock.calls[0].arguments[0].success({ tempImagePath: jpeg })
  await flush()
  assert.equal(scan.mock.callCount(), 1)
  assert.equal(scan.mock.calls[0].arguments[1].preview, changed ? null : stable)
})

test('frozen shutter uses exactly one ready WASM crop and defers PNG and JPEG until the name is visible', async t => {
  const classifier = require('../miniprogram/dishmodel/classifier')
  const { p } = camera(t)
  const events = []
  const raw = rect40(new Uint8Array(1600), 10, 10, 20, 20)
  const ready = t.mock.method(foodnet, 'ready', () => false)
  const infer = t.mock.method(foodnet, 'infer', (pixels, wantMask, options) => {
    assert.equal(pixels.length, 160 * 160 * 4)
    assert.ok(wantMask && options.wasmOnly)
    events.push('infer')
    return { mask: raw }
  })
  const decide = t.mock.method(foodnet, 'decide', () => ({ ...food, mask: raw }))
  t.mock.method(foodnet, 'decidePantry', () => ({ ...food, source: 'pantry', mask: raw }))
  t.mock.method(previewMatte, 'render', (view, mask) => {
    assert.equal(view, frame)
    assert.equal(mask.alpha, raw)
    assert.equal(p.data.subject.name, food.name)
    events.push('png')
    return sticker
  })
  assert.equal(classifier.recognizeFrozenFrame(frame), null)
  assert.equal(infer.mock.callCount(), 0)
  ready.mock.mockImplementation(() => true)
  const fresh = { at: Date.now(), view: frame, verified: false, encodeJpeg() { events.push('jpeg'); return jpeg } }
  const shot = classifier.frozenSnapshot(fresh, true, png => p.setData({ localSticker: png }))
  assert.equal(shot.match.name, food.name)
  assert.equal(shot.match.mask, undefined)
  assert.equal(shot.verified, false)
  const scan = t.mock.method(p, 'scanLocalPhoto', async () => {})
  const pending = p.captureFrame(shot, Date.now())
  assert.equal(p.data.subject.name, food.name)
  assert.deepEqual(events, ['infer'])
  await pending
  assert.deepEqual(events, ['infer', 'png', 'jpeg'])
  assert.equal(scan.mock.callCount(), 1, 'a one-shot preview is still reviewed')
  assert.equal(p.data.localSticker, sticker)
  const pantry = classifier.recognizeFrozenFrame(frame, { fridge: true })
  assert.equal(pantry.match.source, 'pantry')
  assert.equal(pantry.mask.alpha, raw)
  assert.equal(typeof pantry.sticker, 'function')
  assert.deepEqual(events, ['infer', 'png', 'jpeg', 'infer'])
  decide.mock.mockImplementation(() => ({ needObjectCheck: true, name: '错误菜品' }))
  assert.equal(classifier.recognizeFrozenFrame(frame).match, null)
})

test('a warming FoodNet never sends live frames through legacy inspection', async () => {
  const model = { available: () => true, ready: () => false, loading: () => true, infer: assert.fail }
  assert.equal(await viewfinder.recognize(frame, () => false, assert.fail, null, null, null, model), null)
})

test('the second safe tentative view survives while a pet or object veto clears both names', async () => {
  const mask = new Uint8Array(1600)
  for (const kind of ['食物', '生活用品', '宠物']) {
    const model = { available: () => true, infer: () => ({ mask }),
      decide: (_, other) => ({ name: other ? '新名字' : '原名字', kind: other ? kind : '食物', mask, stable: false }) }
    const hit = await viewfinder.recognize(frame, () => false, assert.fail, null, null, null, model)
    assert.equal(hit.name, kind === '食物' ? '新名字' : '')
    if (kind === '食物') assert.equal(hit.tentative, true)
    assert.equal(hit.mask.alpha, mask)
  }
})

test('both dish and pantry project each view separately, then score the same normalized 512-vector', () => {
  const weights = require('../miniprogram/dishvocab/vocab-weights')
  const first = { names: weights.names, logits: new Float32Array(weights.names.length), gap: new Float32Array(1024) }
  const second = { ...first, gap: new Float32Array(1024) }
  first.gap[0] = 2
  second.gap[0] = -2
  const calls = [], vectors = []
  const kernels = {
    prepareVocab() {},
    vocabProject512(gap) {
      calls.push(gap[0])
      const vec = new Float32Array(512)
      vec[gap[0] > 0 ? 0 : 1] = 1
      return vec
    },
    vocabDotAll(vec) { vectors.push(vec); return { vSims: new Float32Array(weights.vNames.length), protoSim: 0 } },
    vocabDotPantry(vec) { vectors.push(vec); return new Float32Array(weights.pNames.length) },
    vocabDotLabels() { return null }
  }
  const vocab = isolatedDeviceModule('../miniprogram/dishvocab/vocab', weights, kernels)
  foodnet.decide(first, second, { vocab })
  foodnet.decidePantry(first, second, { vocab })
  assert.deepEqual(calls, [2, -2, 2, -2])
  assert.equal(vectors.length, 2)
  for (const vec of vectors) assert.ok(Math.abs(vec[0] - Math.SQRT1_2) < 1e-6 && vec[0] === vec[1])
})

test('a 160-row JS-only prototype bank retains high indices without growing the WASM bank', () => {
  const weights = require('../miniprogram/dishvocab/vocab-weights')
  const indices = Array.from({ length: 160 }, (_, i) => i + 140)
  const bank = { ...weights, pVisIdx: indices, pVisCenter: null,
    pVisW: encodedArray(new Int8Array(160 * 512)), pVisS: encodedArray(new Float32Array(160)) }
  const vocab = isolatedDeviceModule('../miniprogram/dishvocab/vocab', bank, { prepareVocab() {} }).load()
  assert.equal(vocab.pVisual.rows.get(299), 159)
  assert.equal(vocab.pW.length, weights.pNames.length * 512)
})

test('JPEG probe retries a failed camera session and caches only a positive result', () => {
  const mod = { exports: {} }
  let calls = 0
  require('node:vm').runInNewContext(require('node:fs').readFileSync(require.resolve('../miniprogram/utils/camera-preview'), 'utf8'), {
    module: mod, require: () => review,
    wx: { createOffscreenCanvas() {
      if (++calls === 1) throw Error('starting')
      return { getContext: () => ({ createImageData() {}, putImageData() {} }), toDataURL: () => calls === 2 ? sticker : jpeg }
    } }
  })
  assert.deepEqual(Array.from({ length: 4 }, () => mod.exports.canEncodeJpeg()), [false, false, true, true])
  assert.equal(calls, 3)
})

test('4:3 photo center verification letterboxes both orientations in the live overview coordinates', async t => {
  const { verifyPhotoCenter } = require('../miniprogram/utils/camera-preview')
  const previous = global.wx
  t.after(() => { global.wx = previous })
  for (const [width, height] of [[120, 160], [160, 120]]) {
    const src = rgbFrame((x, y) => [x, y, 80], width, height)
    const signature = live.signature(live.overview(src))
    let rect
    global.wx = { createOffscreenCanvas: () => ({
      createImage: () => ({ width, height, set src(_) { this.onload() } }),
      getContext: () => ({
        drawImage(_, ...args) { rect = args },
        getImageData() {
          const [x0, y0, w, h] = rect
          return rgbFrame((x, y) => [(x + .5 - x0) * width / w, (y + .5 - y0) * height / h, 80], 16)
        }
      })
    }) }
    assert.equal(await verifyPhotoCenter('local', signature), true)
    assert.deepEqual(rect, width < height ? [2, 0, 12, 16] : [0, 2, 16, 12])
  }
})

test('twelve continuous zoom changes rebuild a live frame tracker once, even if the last callback arrives late', t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 1000 })
  const { p } = camera(t)
  const callbacks = []
  wx.createCameraContext = () => ({ setZoom(args) { callbacks.push(args) } })
  p.data.cameraMaxZoom = 5
  const stopped = t.mock.fn()
  p.frameWatch = { tracker: { stop: stopped, frame() {} } }
  const restart = t.mock.method(p, 'onCameraReady', () => {})
  const event = d => ({ touches: [{ clientX: 0, clientY: 0 }, { clientX: d, clientY: 0 }] })
  p.onCameraTouchStart(event(100))
  for (let i = 1; i <= 12; i++) {
    t.mock.timers.tick(50)
    p.onCameraTouchMove(event(100 + i * 10))
    if (i < 12) callbacks.at(-1).success({ zoom: 1 + i / 10 })
  }
  assert.equal(callbacks.length, 12)
  assert.equal(p._zoomRestartNeeded, true)
  assert.equal(stopped.mock.callCount(), 0)
  p.onCameraTouchEnd()
  callbacks.at(-1).success({ zoom: 2.2 })
  assert.equal(p.data.cameraZoom, 2.2)
  assert.equal(stopped.mock.callCount(), 1)
  assert.equal(restart.mock.callCount(), 1)
})

test('merged upload passes through decision, calibrated confidence and quality, including false and zero', async t => {
  camera(t, 'fridge', true)
  t.mock.method(api, 'isConfigured', () => true)
  const analysis = { engine: 'mobileclip', ingredients: [], decision: false, confidence_calibrated: 0, quality: { blur: .6 } }
  t.mock.method(api, 'uploadCollabMedia', async () => ({ ref, ...analysis }))
  const received = t.mock.fn()
  assert.equal(await media.preparePhotoForSync(jpeg, true, { analyzeMode: 'fridge', onAnalysis: received }), ref)
  assert.deepEqual(received.mock.calls[0].arguments[0], analysis)
})

test('an empty fallback never claims a first result or cloud time', async t => {
  const { p } = camera(t, 'fridge', true)
  t.mock.method(p, 'cutoutCapture', async () => ref)
  const shown = t.mock.method(p, 'markFirstResult', () => {})
  p.captureDraft = { started: Date.now(), analysis: { engine: 'fallback', ingredients: [] } }
  await p.processFridgeCapture(jpeg, { precomputedLocal: true })
  assert.equal(shown.mock.callCount(), 0)
  assert.equal(p.captureDraft.cloudShown, undefined)
  assert.equal(p.data.subject, null)
})

for (const order of ['local first', 'cloud first', 'precomputed']) test('weak MobileCLIP keeps tentative pantry suggestions and alternatives: ' + order, async t => {
  const { p } = camera(t, 'fridge', true)
  const local = { name: '苹果', source: 'pantry', kind: '食物', tentative: true, alternatives: ['梨', '桃子'] }
  const upload = gate(), guess = gate()
  p.captureDraft = { started: Date.now(), path: jpeg }
  if (order === 'precomputed') Object.assign(p.data, { subject: local, localPhoto: true })
  t.mock.method(p, 'cutoutCapture', () => upload.promise)
  t.mock.method(review, 'subject', () => guess.promise)
  const pending = p.processFridgeCapture(jpeg, { precomputedLocal: order === 'precomputed' })
  if (order === 'local first') { guess.resolve(local); await flush() }
  p.captureDraft.analysis = { engine: 'mobileclip', ingredients: [{ name: '饺子', confidence: .22 }] }
  upload.resolve(ref)
  await flush()
  guess.resolve(local)
  await pending
  assert.equal(p.data.subject?.name, '苹果')
  assert.deepEqual(p.data.subject.alternatives, ['梨', '桃子', '饺子'])
  assert.deepEqual(p.data.fridgeCandidates, [])
  assert.equal(p.data.localPhoto, true)
})

test('shared seasoning aliases never join two unrelated recipes', t => {
  const { p } = camera(t)
  const items = ['鸡胸肉', '花生', '生抽', '盐', '姜', '葱', '蒜', '糖', '油', '淀粉', '料酒', '清水']
  const other = ['猪里脊', '木耳', '生抽', '食盐', '姜片', '小葱', '蒜末', '白糖', '油', '淀粉', '料酒', '清水']
  const result = p.dishSuggestions({ name: '宫保鸡丁', kind: '食物', source: 'dish', items },
    { engine: 'semantic', subject: { name: '鱼香肉丝', kind: '食物', source: 'semantic', items: other }, ingredients: other })
  assert.equal(result.subject.name, '宫保鸡丁')
  assert.ok(!result.dishPicks.some(row => ['猪里脊', '木耳'].includes(row.name)))
})

test('80x80 large interior foreground dip (>64 cells) with soft rim and solid second ring fills while real opening stays open', () => {
  const mk80 = () => {
    const a = new Uint8Array(6400)
    for (let y = 10; y < 70; y++) a.fill(245, y * 80 + 10, y * 80 + 70)
    // 9x9 = 81-cell dip (> 16 * 4 = 64 cells) with a 1-cell soft transition rim (158 < 175)
    for (let y = 34; y <= 44; y++) for (let x = 34; x <= 44; x++) a[y * 80 + x] = 158
    for (let y = 35; y <= 43; y++) for (let x = 35; x <= 43; x++) a[y * 80 + x] = 80
    return a
  }
  const toastImg = rgbFrame((x, y) => x < 10 || x >= 70 || y < 10 || y >= 70 ? [50, 45, 45] : [206, 202, 176], 80)
  const toastHoles = []
  const filledToast = previewMatte.fillInteriorHoles40(mk80(), toastImg, null, mk80(), toastHoles)
  assert.equal(filledToast[39 * 80 + 39], 255, 'enclosed toast crumb dip must be filled')
  assert.equal(toastHoles.length, 0)

  const openImg = rgbFrame((x, y) => x < 10 || x >= 70 || y < 10 || y >= 70 ||
    (x >= 35 && x <= 43 && y >= 35 && y <= 43) ? [50, 45, 45] : [206, 202, 176], 80)
  const realHoles = []
  const keptOpening = previewMatte.fillInteriorHoles40(mk80(), openImg, null, mk80(), realHoles)
  assert.equal(keptOpening[39 * 80 + 39], 0, 'background-colored opening must remain open')
  assert.equal(realHoles.length, 81)
})

test('capture pipeline reliability: frozenSnapshot idempotence, stale sticker guard, age-handoff carry, and verifyPhotoCenter timeout', async t => {
  const classifier = require('../miniprogram/dishmodel/classifier')
  const { verifyPhotoCenter } = require('../miniprogram/utils/camera-preview')
  const raw = rect40(new Uint8Array(1600), 10, 10, 20, 20)
  t.mock.method(foodnet, 'ready', () => true)
  t.mock.method(foodnet, 'infer', () => ({ mask: raw }))
  t.mock.method(foodnet, 'decide', () => ({ ...food, mask: raw }))
  const renderCalls = t.mock.method(previewMatte, 'render', () => sticker)
  const encodeJpeg = t.mock.fn(() => jpeg)
  const fresh = { at: 9001, view: frame, verified: false, encodeJpeg }
  const shown = []
  const shot = classifier.frozenSnapshot(fresh, true, png => shown.push(png))
  assert.equal(shot.deferredEncode(), jpeg)
  assert.equal(shot.deferredEncode(), jpeg)
  assert.equal(renderCalls.mock.callCount(), 1)
  assert.equal(encodeJpeg.mock.callCount(), 1)
  assert.deepEqual(shown, [sticker])

  // Stale deferred sticker callback after draft switch / editor close must not paint
  const { p } = camera(t)
  let receive, trackers = []
  const context = { onCameraFrame(fn) { receive = fn; return { start() {}, stop() {} } } }
  const fakeScene = { tracking(_, update) {
    const tr = {
      stable: null, freshObj: null, update,
      current() { return this.stable },
      grabFresh() { return this.freshObj },
      snapshot() { return null },
      stop() { this.stable = null; update('') },
      frame() {}
    }
    trackers.push(tr)
    return tr
  } }
  const mod = { exports: {} }
  let capturedShow
  const fakeHead = {
    recognizeFrozenFrame: () => ({ match: food }),
    frozenSnapshot: (f, _d, show) => { capturedShow = show; return { at: f.at, deferredEncode: () => jpeg } }
  }
  require('node:vm').runInNewContext(require('node:fs').readFileSync(require.resolve('../miniprogram/utils/camera-preview'), 'utf8'), {
    module: mod, setTimeout, clearTimeout,
    wx: {
      createCameraContext: () => context,
      createOffscreenCanvas: () => ({
        getContext: () => ({ createImageData: () => ({}), putImageData() {} }),
        toDataURL: () => jpeg
      })
    },
    require(id, ready) {
      if (id === './photo-review') return review
      if (id === '../dishmodel/classifier.js') { ready(fakeHead); return fakeHead }
      ready(fakeScene)
    }
  })
  Object.assign(p, mod.exports.cameraPreview)
  p.onCameraReady()
  const sig = new Uint8Array(768).fill(90)
  const now = Date.now()
  const carried = { at: now, view: frame, sample: sig, verified: true, match: food, encodeJpeg: () => jpeg }
  trackers[0].stable = { match: food, started: now - 1200, at: now, qSig: sig }
  trackers[0].freshObj = carried
  trackers[0].update(food.name)
  // Malformed non-buffer frame is ignored safely
  receive({ width: 160, height: 160, data: { byteLength: 160 * 160 * 4 } })
  assert.equal(trackers.length, 1)
  // Age-only expiry with steady center refreshes tracker but keeps unverified carryFresh
  const steadyView = rgbFrame(() => [90, 90, 90], 160)
  receive(steadyView)
  assert.equal(trackers.length, 2)
  const handoff = p.frameWatch.tracker.grabFresh(260)
  assert.ok(handoff && handoff.verified === false && handoff.match === null)
  // Trigger frozenSnapshot callback when draft has already moved on -> must NOT set localSticker
  p.frameWatch.tracker.snapshot()
  assert.equal(typeof capturedShow, 'function')
  p.captureDraft = { frameAt: now + 999 }
  capturedShow(sticker)
  assert.equal(p.data.localSticker, '')
  p.captureDraft = { frameAt: now }
  capturedShow(sticker)
  assert.equal(p.data.localSticker, sticker)
  // A changed corner is enough, even when the center and all other cells agree.
  p.data.localSticker = ''
  const edge = rgbFrame((x, y) => x < 10 && y < 10 ? [240, 240, 240] : [90, 90, 90], 160)
  receive(edge)
  assert.equal(p.frameWatch.tracker.grabFresh(260), null)
  receive(steadyView)
  assert.equal(p.frameWatch.tracker.grabFresh(260), null, 'a matching frame cannot resurrect a cleared carry')
  const expire = () => {
    const tracker = trackers.at(-1)
    tracker.stable = { match: food, started: now - 1200, at: now, qSig: sig }
    tracker.freshObj = carried
    tracker.update(food.name)
  }
  expire()
  receive(edge)
  assert.equal(p.frameWatch.tracker.grabFresh(260), null, 'reject changed edge at the handoff itself')
  expire()
  trackers.at(-1).freshObj = { ...carried, view: edge }
  receive(steadyView)
  assert.equal(p.frameWatch.tracker.grabFresh(260), null, 'the actual cached view must match the handoff too')
  expire()
  receive(steadyView)
  receive({ ...steadyView, data: null })
  assert.equal(p.frameWatch.tracker.grabFresh(260), null, 'invalid frames cannot verify a carry')
  expire()
  receive(steadyView)
  assert.equal(p.frameWatch.tracker.grabFresh(260)?.verified, false)
  const shifted = rgbFrame(() => [230, 230, 230], 160)
  receive({ width: shifted.width, height: shifted.height, data: shifted.data.buffer })
  assert.equal(p.frameWatch.tracker.grabFresh(260), null)
  p.stopCameraPreview()

  // verifyPhotoCenter times out cleanly instead of stalling 5s if img.onload never fires
  t.mock.timers.enable({ apis: ['setTimeout'] })
  wx.createOffscreenCanvas = () => ({
    createImage: () => ({}),
    getContext: () => ({ clearRect() {}, drawImage() {}, getImageData() {} })
  })
  const hung = verifyPhotoCenter('wxfile://hung.jpg', sig)
  t.mock.timers.tick(305)
  assert.equal(await hung, false)
})

test('capture-mode caches fridge safety analysis without duplicate requests and guards null draft', async t => {
  const { p } = camera(t, 'fridge', true)
  p.captureDraft = null
  assert.equal(await p.cutoutCapture(jpeg), '')
  const calls = t.mock.method(api, 'analyzeCollabPhoto', async () => ({
    ingredients: [{ name: '漂白剂', kind: '生活用品' }]
  }))
  const draft = p.captureDraft = { ref }
  await p.ensureFridgeSafetyAnalysis(draft, p.fridgeScope, '漂白剂 1 瓶')
  assert.equal(calls.mock.callCount(), 1)
  assert.ok(draft.analysis)
  // Second call with identical text reuses cached analysis with 0 extra requests
  assert.equal(p.ensureFridgeSafetyAnalysis(draft, p.fridgeScope, '漂白剂 1 瓶'), null)
  assert.equal(calls.mock.callCount(), 1)
})

test('addDieCutBorder preserves 1-2px antialiased tangent fringe without altering bbox or padding', () => {
  const w = 60, h = 60, data = new Uint8ClampedArray(w * h * 4)
  for (let y = 16; y < 44; y++) {
    for (let x = 16; x < 44; x++) {
      data.set([200, 60, 40, 255], (y * w + x) * 4)
    }
  }
  // 1px soft antialiased fringe (alpha = 64 < 96) directly above top tangent edge y = 15
  for (let x = 20; x < 40; x++) data.set([200, 60, 40, 64], (15 * w + x) * 4)
  const out = previewMatte.addDieCutBorder({ width: w, height: h, data }, 6)
  const pad = (out.width - 28) >> 1
  assert.equal(out.width, 28 + pad * 2)
  assert.equal(out.height, 28 + pad * 2)
  // Pixel at (pad + 14, pad - 1) blends foreground [200,60,40] at alpha=64 over white [255,255,255]
  const p = ((pad - 1) * out.width + pad + 14) * 4
  assert.equal(out.data[p + 3], 255)
  assert.ok(out.data[p + 1] < 220 && out.data[p + 2] < 210, 'antialiased fringe must not be hard-clipped to pure white')
})

test('viewfinder.crop with reusable outBuf clears letterbox bands and matches fresh crop bit-for-bit', () => {
  const dirty = new Uint8ClampedArray(160 * 160 * 4).fill(77)
  for (const [w, h] of [[640, 480], [480, 640], [200, 200]]) {
    const src = rgbFrame((x, y) => [(x * 7 + y * 3) & 255, (x * 5 + y * 11) & 255, (x + y * 13) & 255], w, h)
    const fresh = viewfinder.crop(src, false)
    dirty.fill(77)
    const reused = viewfinder.crop(src, false, dirty)
    assert.equal(reused.pixels, dirty)
    assert.deepEqual(reused.frame, fresh.frame)
    assert.deepEqual(reused.pixels, fresh.pixels)
  }
})

test('explicit review survives normalization, either duplicate order and a quantity replacement', () => {
  const { candidates } = require('../miniprogram/utils/capture-mode')
  const flagged = { name: '纯牛奶', status: 'review' }
  const amount = { name: '牛奶', amount: 2, unit: '盒' }
  for (const input of [[flagged, amount], [amount, flagged]]) {
    const rows = candidates(input)
    assert.equal(rows.length, 1)
    assert.equal(rows[0].name, '牛奶')
    assert.equal(rows[0].amount, 2)
    assert.equal(rows[0].status, 'review')
  }
  assert.equal(candidates([amount])[0].status, undefined)
})

for (const order of ['local first', 'cloud first', 'precomputed', 'subject only']) {
  test('MobileCLIP household evidence blocks tentative food and its shortcuts: ' + order, async t => {
    const { p } = camera(t, 'fridge', true)
    const local = { name: '牛奶', source: 'pantry', kind: '食物', tentative: true, alternatives: ['酸奶'] }
    const warning = { name: '消毒液', kind: '生活用品', confidence: .22 }
    if (order !== 'cloud first') warning.status = 'review'
    const upload = gate(), guess = gate()
    p.captureDraft = { started: Date.now(), path: jpeg, remember: t.mock.fn() }
    if (order === 'precomputed') Object.assign(p.data, { subject: local, localPhoto: true, fridgeCandidates: [{ name: '牛奶' }] })
    t.mock.method(p, 'cutoutCapture', () => upload.promise)
    t.mock.method(review, 'subject', () => guess.promise)
    const pending = p.processFridgeCapture(jpeg, { precomputedLocal: order === 'precomputed' })
    if (order !== 'cloud first') { guess.resolve(local); await flush() }
    if (order === 'local first') {
      p.useFridgeSubject({ currentTarget: { dataset: { food: '酸奶' } } })
      assert.equal(p.data.fridgeText, '', 'wait for the outstanding safety check')
    }
    p.captureDraft.analysis = { engine: 'mobileclip', ...(
      order === 'subject only' ? { subject: warning, ingredients: [] } : { ingredients: [warning, { name: '牛奶', confidence: .21 }] }
    ) }
    upload.resolve(ref)
    await flush()
    guess.resolve(local)
    await pending
    assert.equal(p.data.subject?.kind, '生活用品')
    assert.equal(p.data.subject.name, warning.name)
    assert.equal(p.data.localPhoto, false)
    assert.deepEqual(p.data.fridgeCandidates.map(r => [r.name, r.category, r.status]), [['消毒液', '生活用品', warning.status]])
    assert.ok(!p.data.fridgeAlternatives.some(r => r.name === '牛奶'))
    assert.ok(!p.captureDraft.remember)
    p.useFridgeSubject({ currentTarget: { dataset: { food: '酸奶' } } })
    assert.equal(p.data.fridgeText, '')
  })
}

test('a cloud review flag is not lost when a weak result matches a local tentative suggestion', async t => {
  const { p } = camera(t, 'fridge', true)
  p.captureDraft = { path: jpeg, analysis: { engine: 'mobileclip', ingredients: [
    { name: '牛奶', confidence: .22, status: 'review' }
  ] } }
  p.data.subject = { name: '牛奶', kind: '食物', source: 'pantry', tentative: true }
  t.mock.method(p, 'cutoutCapture', async () => ref)
  await p.processFridgeCapture(jpeg, { precomputedLocal: true })
  assert.equal(p.data.fridgeCandidates[0]?.status, 'review')
  await p.saveFridgeCapture()
  assert.equal(p.changeFridge.mock.calls[0].arguments[0].added[0].status, 'review')
})

for (const action of ['cancel', 'replace token', 'hide', 'change crop', 'complete']) {
  test('a queued cloud preview is bound to its original focus: ' + action, async t => {
    const { p } = camera(t, 'recipes', true)
    // Exercise the legacy preview queue directly. Visual selection now uses combined upload.
    const focus = { seq: 1 }
    p.captureDraft = { table: true, path: jpeg, focus, tap: focus, focusSeq: 1, focusPath: crop }
    Object.assign(p.data, { tablePhoto: true, processingPhoto: true })
    const preview = t.mock.method(media, 'previewRecipe', async () => ({ subject: food }))
    await p.previewCloudDish()
    assert.equal(preview.mock.callCount(), 0)
    assert.ok(p.captureDraft.pendingCloudPreview)
    if (action === 'cancel') {
      p.stopDishAnalysis()
      assert.equal(p.captureDraft.pendingCloudPreview, null)
      assert.equal(p.data.supplementing, false)
    } else if (action === 'replace token') {
      p.captureDraft.focus = p.captureDraft.tap = { ...p.captureDraft.focus }
    } else if (action === 'hide') {
      p.onHide()
    } else if (action === 'change crop') {
      p.captureDraft.focusPath = jpeg
    }
    p.data.processingPhoto = false
    if (p.captureDraft.pendingCloudPreview) await p.previewCloudDish()
    assert.equal(preview.mock.callCount(), action === 'complete' ? 1 : 0)
    assert.equal(p.data.supplementing, false)
    assert.equal(p.captureDraft.pendingCloudPreview, null)
    if (action === 'complete') assert.equal(preview.mock.calls[0].arguments[0], crop)
  })
}

test('an unverified table prediction leaves both static and cloud dish review enabled', async t => {
  const { p } = camera(t, 'recipes', true)
  const classifier = require('../miniprogram/dishmodel/classifier')
  t.mock.method(foodnet, 'ready', () => true)
  t.mock.method(foodnet, 'infer', () => ({}))
  t.mock.method(foodnet, 'decide', () => ({ table: true }))
  const local = t.mock.method(review, 'subject', async () => food)
  const upload = t.mock.method(p, 'cutoutCapture', async () => {
    p.captureDraft.analysis = { engine: 'fastnet', subject: food }
    return ref
  })
  const shot = classifier.frozenSnapshot({ at: Date.now(), view: frame, verified: false, encodeJpeg: () => jpeg }, true)
  await p.captureFrame(shot, Date.now())
  await flush()
  assert.equal(p.data.tablePhoto, false)
  assert.equal(local.mock.callCount(), 1)
  assert.equal(upload.mock.callCount(), 1)
  assert.equal(p.data.subject.name, food.name)
  // Online verified table prediction runs whole-table cloud multi-dish review first,
  // falling back to manual area selection when cloud returns no dish or offline.
  await p.captureFrame({ match: { table: true }, verified: true, jpeg }, Date.now())
  await flush()
  assert.equal(p.data.tablePhoto, false)
  assert.equal(upload.mock.callCount(), 2)
  assert.equal(p.data.subject.name, food.name)
  upload.mock.mockImplementationOnce(async () => ref)
  await p.captureFrame({ match: { table: true }, verified: true, jpeg }, Date.now())
  await flush()
  assert.equal(p.data.tablePhoto, true)
  assert.equal(upload.mock.callCount(), 3)
  p.data.backendConfigured = false
  await p.captureFrame({ match: { table: true }, verified: true, jpeg }, Date.now())
  assert.equal(p.data.tablePhoto, true)
  assert.equal(upload.mock.callCount(), 3)
})
