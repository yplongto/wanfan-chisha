const assert = require('node:assert/strict')
const test = require('node:test')
const quick = require('../miniprogram/vision/quick')
const grocery = require('../miniprogram/vision/grocery')
const scene = require('../miniprogram/vision/scene')

const options = { dish: true, quickOnly: false }

function fixture(context) {
  const pixels = new Uint8ClampedArray(160 * 160 * 4)
  for (let row = 0; row < 160; row++) {
    for (let col = 0; col < 160; col++) {
      const inside = row >= 16 && row < 144 && col >= 54 && col < 106
      const stripe = col % 8 < 4 ? [210, 57, 31, 255] : [19, 128 + (row >> 1), 205, 255]
      pixels.set(inside ? stripe : [245, 245, 245, 255], (row * 160 + col) * 4)
    }
  }
  const drawImage = context.mock.fn()
  global.wx = {
    base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer,
    createOffscreenCanvas: () => ({
      createImage: () => ({ width: 160, height: 160, set src(path) { this.onload() } }),
      getContext: () => ({ clearRect() {}, drawImage, getImageData: () => ({ data: pixels }) })
    })
  }
  context.after(() => { delete global.wx })
  return { pixels, drawImage }
}

function prototype(context, pixels, dish) {
  const query = quick.descriptor(pixels, dish)
  const pairs = []
  query.v.forEach((value, index) => { if (value) pairs.push(index, Math.round(value * 255)) })
  const entry = {
    name: dish ? '测试菜品' : '测试调味汁', items: dish ? ['豆腐', '葱'] : null,
    aspect: query.aspect, v: Uint8Array.from(pairs),
    light: dish && Int8Array.from(query.light, value => Math.round(value * 127))
  }
  const catalog = quick.catalog(dish)
  catalog.push(entry)
  context.after(() => { assert.equal(catalog.pop(), entry) })
  return entry
}

test('dish prototypes take priority; identical color with inverted light structure is not a dish', async context => {
  const { pixels } = fixture(context)
  prototype(context, pixels, false)
  const dish = prototype(context, pixels, true)
  const recognize = context.mock.method(grocery, 'recognize')
  for (const quickOnly of [true, false]) {
    const item = await scene.read('local', { ...options, quickOnly })
    assert.equal(item?.source, 'dish')
    assert.equal(item.name, dish.name)
    assert.deepEqual(item.items, dish.items)
  }
  dish.light = dish.light.map(value => -value)
  const wrong = quick.compare(quick.descriptor(pixels, true), quick.catalog(true), true)
  assert.ok(wrong.score > .98 && wrong.margin >= .07 && wrong.alignment < 0)
  assert.equal(await scene.read('local', { ...options, quickOnly: true }), null)
  assert.equal(recognize.mock.callCount(), 0)
})

test('package fallback reuses only public prototypes, never fridge corrections or training callbacks', async context => {
  const { pixels, drawImage } = fixture(context)
  const product = prototype(context, pixels, false)
  const recognize = context.mock.method(grocery, 'recognize')
  const onFeatures = context.mock.fn()
  const scope = { packageNames: new Map([[product.name, { name: '错误名称', descriptor: quick.descriptor(pixels, false) }]]) }
  const item = await scene.read('local', { ...options, scope, onFeatures })
  assert.equal(item?.source, 'package')
  assert.equal(item.kind, '食物')
  assert.equal(item.name, product.name)
  assert.match(item.tip, /包装/)
  assert.equal(recognize.mock.callCount(), 1)
  assert.deepEqual(recognize.mock.calls[0].arguments.slice(1, 3), [null, null])
  assert.equal(onFeatures.mock.callCount(), 0)
  assert.equal(drawImage.mock.callCount(), 1)
})

test('cancellation during package inference discards the result and does not start another crop', async context => {
  const { drawImage } = fixture(context)
  let stopped = false
  const cancelled = () => stopped
  const recognize = context.mock.method(grocery, 'recognize', async () => {
    stopped = true
    return { name: '测试调味汁', source: 'package' }
  })
  assert.equal(await scene.read('local', { ...options, cancelled }), null)
  assert.equal(recognize.mock.calls[0].arguments[3], cancelled)
  assert.equal(await scene.read('local', { ...options, cancelled }), null)
  assert.equal(recognize.mock.callCount(), 1)
  assert.equal(drawImage.mock.callCount(), 1)
})

test('a confirmed package view can rescue a rotated label without promoting arbitrary groceries', async context => {
  const { pixels, drawImage } = fixture(context)
  const product = prototype(context, pixels, false)
  const recognize = context.mock.method(grocery, 'recognize', async () => ({
    name: product.name, source: 'grocery', packageMatch: true, score: .81, margin: .16
  }))
  const item = await scene.read('local', options)
  assert.equal(item?.source, 'package')
  assert.equal(item.name, product.name)
  assert.equal(drawImage.mock.callCount(), 1)
  for (const match of [
    { name: '土豆', source: 'grocery', packageMatch: true, score: .91, margin: .22 },
    { name: product.name, source: 'grocery', score: .81, margin: .12 },
    { name: product.name, source: 'stock', score: .99, margin: .75 }
  ]) {
    recognize.mock.mockImplementationOnce(async () => match)
    const before = drawImage.mock.callCount()
    const fallback = await scene.read('local', { ...options, cancelled: () => drawImage.mock.callCount() >= before + 2 })
    assert.equal(fallback, null)
    assert.equal(drawImage.mock.callCount(), before + 2)
  }
})

test('confirmed dishes are scoped to a live library and do not carry over ingredient quantities', async t => {
  const { pixels } = fixture(t)
  const scope = {}
  const recipes = [{ title: '自家拌面', ingredients: [{ name: '面条', amount: 250, unit: '克' }] }]
  const { recall } = require('../miniprogram/vision/recipe-memory')
  let save
  const opts = { scope, recipes, onFeatures: fn => { save = fn } }
  assert.equal(recall(pixels, opts), null)
  const confirm = save
  assert.equal(recall(pixels, opts), null)
  confirm('自家拌面')
  assert.equal(recall(pixels, { ...opts, scope: {} }), null)
  assert.equal(recall(pixels, { ...opts, recipes: [] }), null)
  const result = await scene.read('local', { ...options, ...opts })
  assert.equal(result.name, '自家拌面')
  assert.deepEqual(result.items, ['面条'])
  assert.equal(recall(new Uint8ClampedArray(pixels.length), opts), null)
})
