const assert = require('node:assert/strict')
const test = require('node:test')
const matte = require('../miniprogram/dishmodel/matte')
global.wx = { base64ToArrayBuffer: s => Uint8Array.from(Buffer.from(s, 'base64')).buffer }

test('quantized preview logits follow the float reference for all four image quadrants', () => {
  const sample = Uint8Array.from({ length: 80 * 80 * 4 }, (_, i) =>
    i % 4 === 3 ? 255 : ((i >> 2) % 80 * 3 + Math.floor(i / 320) * 2 + i % 4 * 23) % 256)
  const frame = sample.slice()
  const input = matte.input(sample, 80, 80)
  const result = matte.predict(input)
  assert.equal(result.length, 1600)
  assert.deepEqual(sample, frame)
  for (const [i, expected] of [[0, 2], [30, 1], [177, 0], [238, 41], [508, 219], [715, 0],
    [804, 0], [1123, 0], [1310, 0], [1511, 0], [1599, 1]]) {
    assert.ok(Math.abs(result[i] - expected) <= 4)
  }
  sample.fill(0)
  assert.deepEqual(matte.predict(input), result)
  assert.equal(matte.input(sample, 80, 80), null)
  assert.equal(matte.input(frame.slice(1), 80, 80), null)
})

test('a bad or off-center silhouette cannot produce a local PNG', () => {
  const mask = new Uint8Array(1600)
  assert.equal(matte.usable(mask), false)
  assert.equal(matte.usable(mask.fill(255)), false)
  assert.equal(matte.usable(mask.fill(130)), false)
  mask.fill(0)
  for (let y = 0; y < 10; y++) mask.fill(255, y * 40, y * 40 + 37)
  assert.equal(matte.usable(mask), false)
  assert.equal(matte.usable(mask.slice(1)), false)
})

test('a verified mask crops the current still and leaves the source and mask intact', t => {
  const mask = new Uint8Array(1600)
  for (let y = 6; y < 34; y++) mask.fill(255, y * 40 + 6, y * 40 + 34)
  const before = mask.slice()
  assert.equal(matte.usable(mask), true)
  const source = { width: 320, height: 320 }
  const data = new Uint8ClampedArray(176 * 176 * 4).fill(255)
  const draw = t.mock.fn()
  wx.createOffscreenCanvas = () => ({
    getContext: () => ({ drawImage: draw, getImageData: () => ({ data }), putImageData() {} }),
    toDataURL: () => 'data:image/png;base64,YQ=='
  })
  t.after(() => { delete wx.createOffscreenCanvas })
  assert.ok(matte.preview(source, mask).startsWith('data:image/png'))
  assert.equal(draw.mock.calls[0].arguments[0], source)
  assert.equal(data[3], 0)
  assert.equal(data[4 * (88 * 176 + 88) + 3], 255)
  assert.deepEqual(mask, before)
  assert.equal(matte.preview({ width: 90, height: 900 }, mask), '')
})
