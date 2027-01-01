const assert = require('node:assert/strict')
const test = require('node:test')
const { readFileSync } = require('node:fs')
const { join } = require('node:path')
const media = require('../miniprogram/utils/media-sync')
const api = require('../miniprogram/utils/backend-client')
const review = require('../miniprogram/utils/photo-review')
const matte = require('../miniprogram/utils/frame-matte')
const { region } = require('../miniprogram/utils/meal-scene')
const live = require('../miniprogram/vision/live')

let definition
global.Page = p => { definition = p }
require('../miniprogram/pages/index/index')
delete global.Page
const jpeg = 'data:image/jpeg;base64,/9j/AAAA'
const png = 'data:image/png;base64,iVBORw0KGgo='
const match = { name: '家常豆腐', kind: '食物', source: 'semantic', stable: true, items: ['豆腐'] }
const tick = () => new Promise(resolve => setImmediate(resolve))

function setup(t, target = 'recipes') {
  const takePhoto = t.mock.fn()
  global.wx = { createCameraContext: () => ({ takePhoto }) }
  const p = { ...definition, active: true, fridgeScope: {},
    data: { ...structuredClone(definition.data), editor: true, editorTarget: target, editorMode: 'camera', backendConfigured: true },
    setData(patch, done) { Object.assign(this.data, patch); done?.() }
  }
  const freeze = (value = match) => {
    p.data.cameraHint = value.name || ''
    const snap = { jpeg, sticker: value.table ? '' : png, match: value, at: Date.now() - 26 }
    p.frameWatch = { scope: p.fridgeScope, target, tracker: { current: () => snap, snapshot: () => snap, stop() {} } }
  }
  t.after(() => { p.releaseCapture(); delete global.wx })
  const scan = t.mock.method(review, 'subject', async () => null)
  const send = t.mock.method(api, 'previewRecipe', async () => ({ subject: match }))
  const upload = t.mock.method(media, 'preparePhotoForSync', async () => 'collab-media://m_abcd1234abcd1234')
  t.mock.method(media, 'resolveMediaRef', async () => 'wxfile://usr/cutout.png')
  return { p, takePhoto, freeze, scan, send, upload }
}

test('two fresh matching frames can supply the photo, never an old result on movement or teardown', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 1234 })
  t.mock.method(matte, 'original', () => jpeg)
  t.mock.method(matte, 'preview', () => png)
  t.mock.method(require('../miniprogram/vision/quick'), 'match', () => null)
  const tracker = live.tracking({}, () => {}, true, async () => match)
  const frame = { width: 160, height: 160, data: new Uint8Array(160 * 160 * 4).fill(66).buffer }
  await tracker.frame(frame)
  assert.equal(tracker.snapshot(), null)
  t.mock.timers.tick(125)
  await tracker.frame(frame)
  assert.equal(tracker.snapshot().jpeg, jpeg)
  assert.equal(tracker.snapshot().sticker, png)
  t.mock.timers.tick(116)
  assert.equal(tracker.snapshot(), null)
  await tracker.frame(frame)
  assert.ok(tracker.snapshot())
  new Uint8Array(frame.data).fill(180)
  await tracker.frame(frame)
  assert.equal(tracker.snapshot(), null)
  assert.equal(tracker.capture(), null)
  tracker.stop()
  assert.equal(tracker.current(), null)
})

test('an unclassified capture requires two fresh views and copies bytes before the native buffer is recycled', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 1000 })
  t.mock.method(matte, 'original', view => String(view.data[0]))
  t.mock.method(require('../miniprogram/vision/quick'), 'match', () => null)
  const tracker = live.tracking(null, () => {}, true, () => null)
  const data = new Uint8Array(128 * 128 * 4).fill(67)
  const frame = { width: 128, height: 128, data: data.buffer }
  await tracker.frame(frame)
  assert.equal(tracker.capture(), null)
  t.mock.timers.tick(60)
  await tracker.frame(frame)
  data.fill(0)
  assert.equal(tracker.capture().jpeg, '67')
  t.mock.timers.tick(101)
  assert.equal(tracker.capture(), null)
  tracker.stop()
})

for (const target of ['fridge', 'recipes']) test(target + ' verified unified capture shows instant local sticker & name then upgrades via cloud without native shutter', async t => {
  const { p, freeze, scan, takePhoto, send, upload } = setup(t, target)
  freeze()
  const pending = p.captureWithCamera()
  assert.equal(p.data.localSticker, png)
  assert.equal(p.data.subject.name, match.name)
  assert.equal(p.captureDraft.stickerShown, undefined)
  p.onPhotoLoaded({ currentTarget: { dataset: { capture: p.data.captureTime, layer: 'local' } } })
  assert.match(p.data.photoBreakdown, /取景帧距快门.*首个建议.*本机抠图预览/)
  p.showOriginal()
  assert.equal(p.data.localSticker, '')
  p.showOriginal()
  assert.equal(p.data.localSticker, png)
  await pending
  assert.equal(await p.saveCapturePhoto(jpeg), 'collab-media://m_abcd1234abcd1234')
  assert.equal(upload.mock.callCount(), 1)
  for (const f of [scan, takePhoto, send]) assert.equal(f.mock.callCount(), 0)
})

test('offline verified capture uses neither native shutter nor network', async t => {
  const { p, freeze, scan, takePhoto, send, upload } = setup(t, 'recipes')
  p.data.backendConfigured = false
  freeze()
  p.captureWithCamera()
  assert.equal(p.data.localSticker, png)
  assert.equal(p.data.subject.name, match.name)
  for (const f of [scan, takePhoto, send, upload]) assert.equal(f.mock.callCount(), 0)
})

test('unverified fresh live frame freezes immediately on shutter tap even before stability (no wrong-dish drift)', async t => {
  const { p, takePhoto, scan, upload } = setup(t, 'recipes')
  p.data.backendConfigured = false
  const view = { width: 160, height: 160, data: new Uint8ClampedArray(160 * 160 * 4).fill(77) }
  p.frameWatch = {
    scope: p.fridgeScope, target: 'recipes',
    tracker: {
      current: () => null, snapshot: () => null,
      grabFresh: () => ({ view, at: Date.now() - 12, encode: () => ({ jpeg, sticker: png }) }),
      stop() {}
    }
  }
  scan.mock.mockImplementationOnce(async (_path, options) => {
    assert.equal(options.sensor, view)
    return match
  })
  await p.captureWithCamera()
  assert.equal(takePhoto.mock.callCount(), 0)
  assert.equal(upload.mock.callCount(), 0)
  assert.equal(p.data.photo, jpeg)
  assert.equal(p.data.subject.name, match.name)
})

test('fallback native shutter uses normal quality when no live frame is ready and clears preview on hide', t => {
  const { p, takePhoto } = setup(t)
  p.captureWithCamera()
  assert.equal(takePhoto.mock.calls[0].arguments[0].quality, 'normal')
  assert.equal(p.data.shutterPending, true)
  assert.ok(!p.captureDraft)
  p.onHide()
  assert.equal(p.data.shutterPending, false)
})

test('multi-plate photos wait for a selected region and support targeted cloud verification', async t => {
  const prepare = media.preparePhotoForSync
  const { p, scan, send, upload } = setup(t)
  scan.mock.mockImplementationOnce(async () => ({ table: true }))
  await p.captureImage(({ success }) => success('/tmp/meal.jpg'))
  assert.equal(send.mock.callCount(), 0)
  assert.equal(p.data.tablePhoto, true)
  assert.equal(p.data.subject, null)
  p.createSelectorQuery = () => ({
    select() { return this },
    boundingClientRect(cb) { cb({ width: 180, height: 160, left: 10, top: 30 }); return this },
    exec() {}
  })
  const render = t.mock.method(require('../miniprogram/dishmodel/crop-box'), 'renderCropJpeg', async () => jpeg)
  t.mock.method(api, 'isConfigured', () => true)
  const transfer = t.mock.method(api, 'uploadCollabMedia', async () => ({
    ref: 'collab-media://m_1234567890abcdef', cutout: true, source_token: 'crop-source'
  }))
  const analyze = t.mock.method(api, 'analyzeCollabPhoto', async () => ({
    subject: match
  }))
  upload.mock.mockImplementationOnce(prepare)
  await p.onFocusLoaded({ currentTarget: { dataset: { capture: p.data.captureTime } }, detail: { width: 900, height: 800 } })
  const centered = p.data.focusBox
  await p.focusDish({ changedTouches: [{ clientX: 105, clientY: 71 }] })
  assert.ok(p.data.focusBox.left > centered.left)
  assert.equal(p.data.focusBox.top, 0)
  assert.equal(p.data.subject, null)
  await p.previewCloudDish()
  assert.equal(send.mock.callCount(), 0)
  assert.equal(upload.mock.callCount(), 1)
  assert.equal(render.mock.callCount(), 0)
  await p.cutoutFocusedDish()
  assert.deepEqual(render.mock.calls.map(c => c.arguments[0]), ['/tmp/meal.jpg'])
  assert.deepEqual(render.mock.calls[0].arguments[1].map(Math.round), [223, 0, 504, 448])
  assert.equal(p.captureDraft.origPath, '/tmp/meal.jpg')
  assert.equal(p.captureDraft.path, jpeg)
  assert.deepEqual(upload.mock.calls.map(c => c.arguments[0]), ['/tmp/meal.jpg', jpeg])
  assert.equal(upload.mock.calls[1].arguments[2].photoFlow, 2)
  assert.deepEqual(transfer.mock.calls.map(c => c.arguments[0]), [{
    mime: 'image/jpeg', remove_bg: true, photo_flow: 2, data_base64: '/9j/AAAA'
  }])
  assert.deepEqual(analyze.mock.calls.map(c => c.arguments[0]), [{
    media_id: 'm_1234567890abcdef', source_token: 'crop-source', mode: 'recipe', text: '', refine_cutout: true
  }])
  assert.equal(p.data.subject.name, match.name)
  assert.match(p.data.photoTiming, /云端识别/)
  await p.analyzeDishPhoto()
  assert.equal(analyze.mock.callCount(), 1)
  assert.deepEqual(scan.mock.calls.map(c => c.arguments[0]), ['/tmp/meal.jpg', jpeg])
})

test('letterbox, edge clamping and malformed touches respect the selected photo', () => {
  assert.equal(region(300, 600, { x: 30, y: 90, w: 300, h: 200 }), null)
  assert.equal(region(300, 600, { x: NaN, y: 90, w: 300, h: 200 }), null)
  assert.deepEqual(region(300, 600, { x: 150, y: 100, w: 300, h: 200 }), [82.5, 232.5, 135, 135])
  assert.deepEqual(region(600, 300, { x: 200, y: 200, w: 200, h: 300 }), [465, 165, 135, 135])
})

test('the packaged SIMD graph matches the JS encoder and real exported FoodNet', async t => {
  const kernels = require('../miniprogram/utils/vision-kernels')
  const { infer } = require('../miniprogram/vision/mobile')
  const foodnet = require('../miniprogram/dishmodel/foodnet')
  global.wx = { base64ToArrayBuffer: d => Uint8Array.from(Buffer.from(d, 'base64')).buffer }
  t.after(() => { delete global.wx; delete global.WXWebAssembly })
  const inputs = [64, 160, 160, 160].map((n, k) => Uint8ClampedArray.from({ length: n * n * 4 },
    (_, i) => (i * 13 + i * i % 131 + k * 37) % 256))
  function run(pixels) {
    let vector, patches
    const scores = infer(pixels, false, pixels.length === 64 * 64 * 4, null, (v, p) => { vector = v; patches = p })
    return { scores, vector, patches }
  }
  const before = inputs.map(run)
  const model = foodnet.load()
  assert.ok(model && model.names.length >= 200, 'exported FoodNet weights must load')
  const jsFood = foodnet.runJS(inputs[1], model)
  global.WXWebAssembly = { instantiate: path => WebAssembly.instantiate(readFileSync(join(__dirname, '../miniprogram', path))) }
  assert.equal(await kernels.warmup(), true)
  for (let i = 0; i < inputs.length; i++) {
    const { scores, vector, patches } = run(inputs[i])
    assert.deepEqual({ scores, vector, patches }, { scores: before[i].scores, vector: before[i].vector, patches: before[i].patches })
  }
  const wasmFood = foodnet.infer(inputs[1], true, { wasmOnly: true })
  assert.ok(wasmFood, 'exported FoodNet must run in WASM')
  assert.equal(wasmFood.logits.length, jsFood.logits.length)
  const argmax = arr => arr.indexOf(Math.max(...arr))
  assert.equal(argmax(wasmFood.logits), argmax(jsFood.logits))
  for (let k = 0; k < jsFood.logits.length; k++) {
    assert.ok(Math.abs(wasmFood.logits[k] - jsFood.logits[k]) < 0.15, `logit[${k}] mismatch`)
  }
  if (jsFood.clip !== null) {
    assert.equal(jsFood.clip.length, 128)
    assert.equal(wasmFood.clip?.length, 128)
    for (let k = 0; k < jsFood.clip.length; k++) {
      assert.ok(Math.abs(wasmFood.clip[k] - jsFood.clip[k]) < 0.005, `clip[${k}] mismatch`)
    }
  } else {
    assert.equal(wasmFood.clip, null)
    assert.equal(jsFood.gap.length, 1024)
    assert.equal(wasmFood.gap.length, 1024)
    for (let k = 0; k < jsFood.gap.length; k++) {
      assert.ok(Math.abs(wasmFood.gap[k] - jsFood.gap[k]) < 0.10, `gap[${k}] mismatch`)
    }
    const vocab = require('../miniprogram/dishvocab/vocab')
    const result = vocab.evaluateOpenVocab(null, 0, model.names[0], model.names, wasmFood.gap)
    assert.equal(result?.dim, 512)
  }
  assert.equal(wasmFood.mask?.length, 1600)
})

test('grabFresh requires two consistent fresh frames without background canvas encoding and rejects stale frames', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 1000 })
  const encodeMock = t.mock.method(matte, 'original', () => jpeg)
  t.mock.method(matte, 'preview', () => png)
  t.mock.method(require('../miniprogram/vision/quick'), 'match', () => null)
  const tracker = live.tracking({}, () => {}, true, () => null)
  const frame = { width: 128, height: 128, data: new Uint8Array(128 * 128 * 4).fill(42).buffer }
  await tracker.frame(frame)
  // Single unfollowed frame must NOT be frozen as fresh (prevents mid-pan stale capture)
  assert.equal(tracker.grabFresh(140), null)
  t.mock.timers.tick(60)
  await tracker.frame(frame)
  // Live frame loop must NEVER call canvas JPEG encoding in the background!
  assert.equal(encodeMock.mock.callCount(), 0)
  const fresh = tracker.grabFresh(140)
  assert.ok(fresh)
  assert.equal(fresh.view.data[0], 42)
  const encoded = fresh.encode()
  assert.equal(encoded.jpeg, jpeg)
  assert.equal(encodeMock.mock.callCount(), 1)
  t.mock.timers.tick(141)
  assert.equal(tracker.grabFresh(140), null)
  tracker.stop()
  assert.equal(tracker.grabFresh(140), null)
})
