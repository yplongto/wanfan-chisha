const assert = require('node:assert/strict')
const test = require('node:test')
const { readFileSync } = require('node:fs')
const { runInNewContext } = require('node:vm')
const grocery = require('../miniprogram/vision/grocery')
const live = require('../miniprogram/vision/live')
const review = require('../miniprogram/utils/photo-review')

const frame = (value, w = 160, h = 160) => ({
  width: w, height: h, data: new Uint8Array(w * h * 4).fill(value).buffer
})
const product = { name: '香菜', source: 'grocery', margin: .22, score: .85 }

test('a stable label needs two confident views, expires and cannot follow another item', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'] })
  const save = t.mock.fn()
  const recognize = t.mock.method(grocery, 'recognize', async (_, scope, remember) => {
    remember(save)
    return product
  })
  const updates = []
  const tracking = live.tracking({}, name => updates.push(name))
  const shot = frame(70, 120, 160)
  const pixels = live.overview(shot)
  assert.equal(pixels[3], 0)
  assert.equal(pixels[20 * 4 + 3], 255)
  await tracking.frame(shot)
  await tracking.frame(shot)
  assert.equal(recognize.mock.callCount(), 1)
  assert.equal(tracking.current(), null)
  t.mock.timers.tick(130)
  await tracking.frame(shot)
  const preview = tracking.current()
  assert.deepEqual(updates, ['香菜'])
  let remember
  assert.equal(live.reuse(preview, pixels, fn => { remember = fn }), product)
  assert.equal(remember, save)
  assert.equal(save.mock.callCount(), 0)
  const next = frame(180, 120, 160)
  assert.equal(live.reuse(preview, live.overview(next)), null)
  t.mock.timers.tick(155)
  await tracking.frame(next)
  assert.equal(tracking.current(), null)
  assert.deepEqual(updates, ['香菜', ''])
  t.mock.timers.tick(160)
  await tracking.frame(next)
  assert.equal(tracking.current().match.name, '香菜')
  t.mock.timers.tick(421)
  assert.equal(tracking.current(), null)
  assert.equal(updates.at(-1), '')
  t.mock.timers.tick(1600)
  assert.equal(live.reuse(preview, pixels), null)
  tracking.stop()
})

test('a pending or weak frame never issues a label after teardown', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'] })
  const update = t.mock.fn()
  let resolve
  const classify = t.mock.method(grocery, 'recognize', async () => ({ ...product, margin: .03 }))
  const tracker = live.tracking({}, update)
  assert.equal(live.overview({ width: 160, height: 160, data: new ArrayBuffer(9) }), null)
  await tracker.frame(frame(110))
  t.mock.timers.tick(350)
  classify.mock.mockImplementationOnce(async () => product)
  await tracker.frame(frame(110))
  t.mock.timers.tick(160)
  classify.mock.mockImplementationOnce(() => new Promise(done => { resolve = done }))
  const pending = tracker.frame(frame(110))
  t.mock.timers.tick(140)
  await tracker.frame(frame(110))
  assert.equal(classify.mock.callCount(), 3)
  tracker.stop()
  resolve(product)
  await pending
  assert.equal(update.mock.callCount(), 0)
  assert.equal(tracker.current(), null)
})

test('indexing only uses unambiguous local photos and forgets replaced and removed items', async t => {
  global.wx = { base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer }
  t.after(() => { delete global.wx })
  const stock = {}
  const rgba = new Uint8ClampedArray(160 * 160 * 4)
  for (let i = 0; i < rgba.length; i += 4) rgba.set([i % 179, (i >> 4) % 255, i % 253, 255], i)
  const cached = { name: '肉桂面包', photo: 'wxfile://usr/x.png', photoRef: 'collab-media://m_abc123', amount: 99 }
  const load = t.mock.fn(async () => rgba)
  await grocery.indexStock(stock, [
    { name: '洋葱', photo: '/assets/fridge/onion.png' },
    { name: '洋葱', photo: 'https://example.org/a.png' },
    { name: '鸡蛋', photo: '/tmp/x.jpg', photoRef: 'collab-media://ing_egg' },
    { name: '苹果', photo: 'wxfile://usr/mixed.png' }, { name: '梨', photo: 'wxfile://usr/mixed.png' },
    { name: '水杯', photo: '/tmp/y.png', category: '生活用品' }, cached
  ], () => true, load)
  assert.equal(load.mock.callCount(), 1)
  assert.equal(load.mock.calls[0].arguments[0], cached.photo)
  const hit = await grocery.recognize(rgba, stock)
  assert.equal(hit.source, 'stock')
  assert.equal(hit.name, cached.name)
  assert.equal(hit.amount, undefined)
  assert.equal(await grocery.recognize(rgba, {}), null)
  await grocery.indexStock(stock, [cached], () => true, load)
  assert.equal(load.mock.callCount(), 1)
  await grocery.indexStock(stock, [{ ...cached, name: '吐司' }], () => true, load)
  assert.equal((await grocery.recognize(rgba, stock)).name, '吐司')
  await grocery.indexStock(stock, [], () => true, load)
  assert.equal(await grocery.recognize(rgba, stock), null)
  await grocery.indexStock(stock, [cached], () => true, async () => { stock.stock = []; return rgba })
  assert.equal(stock.stock.length, 0)
})

test('only a visible editable fridge camera listens, and stale callbacks cannot restart it', t => {
  const module = {}
  let loaded, update, selected = product
  const listener = { start: t.mock.fn(), stop: t.mock.fn() }
  const camera = { onCameraFrame: t.mock.fn(() => listener) }
  const tracker = { stop: t.mock.fn(), current: () => ({ match: selected }) }
  const scene = { warmup() {}, tracking(scope, fn) { update = fn; return tracker } }
  runInNewContext(readFileSync(require.resolve('../miniprogram/utils/camera-preview'), 'utf8'), {
    module, wx: { createCameraContext: () => camera },
    require(path, success) {
      if (path === './photo-review') return review
      assert.equal(path, '../vision/scene.js')
      loaded = success
    }
  })
  const page = {
    ...module.exports.cameraPreview,
    data: { editor: true, editorMode: 'camera', editorTarget: 'fridge' }, fridgeScope: {},
    setData(patch) { Object.assign(this.data, patch) },
    switchEditorMode: t.mock.fn(), appendFridgePreset: t.mock.fn()
  }
  page.onCameraReady()
  assert.equal(loaded, undefined)
  page.active = true
  page.data.room = { canEdit: false }
  page.onCameraReady()
  assert.equal(loaded, undefined)
  page.data.room.canEdit = true
  page.onCameraReady()
  page.stopCameraPreview()
  loaded(scene)
  assert.equal(listener.start.mock.callCount(), 0)
  page.onCameraReady()
  loaded(scene)
  page.onCameraReady()
  assert.equal(listener.start.mock.callCount(), 1)
  update('洗衣液')
  assert.ok(!page.data.cameraHint)
  update(product.name)
  selected = { ...product, name: '土豆' }
  page.takeNameOnly()
  assert.equal(page.appendFridgePreset.mock.callCount(), 0)
  selected = product
  page.takeNameOnly()
  assert.equal(listener.stop.mock.callCount(), 1)
  assert.equal(tracker.stop.mock.callCount(), 1)
  assert.equal(page.appendFridgePreset.mock.calls[0].arguments[0].currentTarget.dataset.food, '香菜')
  update('生姜')
  assert.equal(page.data.cameraHint, '')
})

test('the label-suppressed comparison cannot alter the source or classify a blank view', async t => {
  global.wx = { base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer }
  t.after(() => { delete global.wx })
  const input = live.overview(frame(210))
  const partial = grocery.packageView(input)
  assert.equal(partial[4 * 80 * 160 + 3], 0)
  assert.equal(input[4 * 80 * 160 + 3], 255)
  assert.equal(partial[3], 255)
  assert.equal(partial.at(-1), 255)
  assert.equal(await grocery.recognize(input, {}), null)
  const rows = require('../miniprogram/vision/grocery-model')
  assert.deepEqual(new Set(rows.filter(([, , view]) => view === 'package').map(([name]) => name)),
    new Set(rows.filter(([, , view]) => !view).map(([name]) => name)))
})
