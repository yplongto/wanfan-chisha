const assert = require('node:assert/strict')
const test = require('node:test')
const matte = require('../miniprogram/dishmodel/matte')
const frameMatte = require('../miniprogram/utils/frame-matte')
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

test('soft FoodNet masks and off-center/split dishes stay usable while flat, noisy, or full-frame masks are rejected', () => {
  // 1. Soft FoodNet-style silhouette: ~700 cells in (48, 207) because background sits at 55-70
  //    and interior sits at 185-205, yet clear (<=76) and solid (>=180) separation is strong.
  const soft = new Uint8Array(1600)
  for (let y = 0; y < 40; y++) for (let x = 0; x < 40; x++) {
    const d = Math.hypot(x - 19.5, y - 19.5)
    soft[y * 40 + x] = d < 11 ? 196 : d < 15.5 ? Math.round(196 - (d - 11) * 30) : 60
  }
  assert.equal(frameMatte.usable(soft), true)

  // 2. Slightly off-center dish (e.g. lower-right plate of biscuits) and split-center dish (two trays)
  const lowerPlate = new Uint8Array(1600)
  for (let y = 0; y < 40; y++) for (let x = 0; x < 40; x++) {
    if (((x - 24) / 11) ** 2 + ((y - 26) / 8) ** 2 < 1) lowerPlate[y * 40 + x] = 240
  }
  assert.equal(frameMatte.usable(lowerPlate), true)

  const splitDish = new Uint8Array(1600)
  for (let y = 6; y < 34; y++) for (let x = 10; x < 30; x++) {
    if (Math.abs(y - 19.5) > 2.5) splitDish[y * 40 + x] = 230
  }
  assert.equal(frameMatte.usable(splitDish), true)

  // 3. Reject flat, muddy low-contrast, full-frame wash, peripheral, noisy, and checkerboard masks
  assert.equal(frameMatte.usable(new Uint8Array(1600).fill(185)), false)
  assert.equal(frameMatte.usable(new Uint8Array(1600).fill(60)), false)

  const muddy = new Uint8Array(1600)
  for (let y = 0; y < 40; y++) for (let x = 0; x < 40; x++) {
    muddy[y * 40 + x] = Math.round(Math.max(85, 170 - Math.hypot(x - 19.5, y - 19.5) * 4))
  }
  assert.equal(frameMatte.usable(muddy), false)

  const fullWash = new Uint8Array(1600)
  for (let y = 0; y < 40; y++) for (let x = 0; x < 40; x++) {
    fullWash[y * 40 + x] = Math.round(Math.max(105, 240 - Math.hypot(x - 19.5, y - 19.5) * 4.5))
  }
  assert.equal(frameMatte.usable(fullWash), false)

  const almostFull = new Uint8Array(1600).fill(240)
  for (let y = 0; y < 4; y++) for (let x = 0; x < 4; x++) {
    almostFull[y * 40 + x] = almostFull[y * 40 + 39 - x] = 0
    almostFull[(39 - y) * 40 + x] = almostFull[(39 - y) * 40 + 39 - x] = 0
  }
  assert.equal(frameMatte.usable(almostFull), false)

  const corner = new Uint8Array(1600)
  for (let y = 0; y < 13; y++) corner.fill(255, y * 40, y * 40 + 13)
  assert.equal(frameMatte.usable(corner), false)

  const ring = new Uint8Array(1600)
  for (let y = 0; y < 40; y++) for (let x = 0; x < 40; x++) {
    if (x < 5 || x >= 35 || y < 5 || y >= 35) ring[y * 40 + x] = 255
  }
  assert.equal(frameMatte.usable(ring), false)

  const checker = Uint8Array.from({ length: 1600 }, (_, i) => ((i % 40) + (i / 40 | 0)) % 2 ? 255 : 0)
  assert.equal(frameMatte.usable(checker), false)

  let seed = 42
  const noise = Uint8Array.from({ length: 1600 }, () => {
    seed = (seed * 1664525 + 1013904223) >>> 0
    return (seed >>> 24) & 255
  })
  assert.equal(frameMatte.usable(noise), false)
})

test('applyMask smoothstep ramp cleans haze, solidifies core, and rejects full-bleed landscape crops with no visible transparency', () => {
  // Smoothstep ramp behavior on a 40x40 soft ramp mask
  const ramp = new Uint8Array(1600)
  for (let y = 0; y < 40; y++) for (let x = 0; x < 40; x++) {
    const d = Math.hypot(x - 19.5, y - 19.5)
    ramp[y * 40 + x] = d < 9 ? 185 : d < 14 ? Math.round(180 - (d - 9) * 21) : 65
  }
  const view = { width: 160, height: 160, data: new Uint8ClampedArray(160 * 160 * 4).fill(255) }
  assert.equal(frameMatte.applyMask(view, ramp), true)
  assert.equal(view.data[3], 0)
  assert.equal(view.data[4 * (80 * 160 + 80) + 3], 255)

  // Landscape 16:9 crop where mask is 0 ONLY in the invisible letterbox bars (y < 9 or y >= 31)
  // and 255 everywhere inside the visible image -> applyMask must refuse an all-opaque sticker.
  const letterboxFull = new Uint8Array(1600)
  for (let y = 9; y < 31; y++) letterboxFull.fill(255, y * 40, y * 40 + 40)
  assert.equal(frameMatte.usable(letterboxFull), true)
  const wide = { width: 224, height: 126, data: new Uint8ClampedArray(224 * 126 * 4).fill(255) }
  assert.equal(frameMatte.applyMask(wide, frameMatte.primaryMask(letterboxFull, wide)), false)
})
