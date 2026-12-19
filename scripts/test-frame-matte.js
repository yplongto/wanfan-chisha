const test = require('node:test')
const assert = require('node:assert/strict')
const { sample, preview, original } = require('../miniprogram/utils/frame-matte')

const jpg = 'data:image/jpeg;base64,/9j/2Q=='
const png = 'data:image/png;base64,iVBORw0KGgo='
function frame(w, h, color) {
  const data = new Uint8ClampedArray(w * h * 4)
  for (let y = 0, i = 0; y < h; y++) {
    for (let x = 0; x < w; x++, i += 4) {
      data.set(color(x, y), i)
      data[i + 3] = 255
    }
  }
  return { width: w, height: h, data: data.buffer }
}

function capture(t, encode, fallback = false) {
  let result
  const create = (width, height) => ({ data: new Uint8ClampedArray(width * height * 4) })
  global.wx = {
    createOffscreenCanvas({ width, height }) {
      return {
        getContext: () => ({
          createImageData: fallback ? undefined : create,
          getImageData: (x, y, w, h) => create(w, h),
          putImageData(image) { result = { width, height, data: image.data } }
        }),
        toDataURL: encode || (type => type === 'image/png' ? png : jpg)
      }
    }
  }
  t.after(() => { delete global.wx })
  return () => result
}

test('frame owns a bounded copy before the platform can recycle the sensor buffer', t => {
  const result = capture(t, undefined, true)
  const large = frame(768, 512, (x, y) => [x < 384 ? 2 : 90, y < 256 ? 3 : 91, 88])
  const image = sample(large)
  new Uint8Array(large.data).fill(0)
  assert.equal(image.width, 384)
  assert.equal(image.height, 256)
  assert.deepEqual([...image.data.slice(0, 4)], [2, 3, 88, 255])
  assert.deepEqual([...image.data.slice(-4)], [90, 91, 88, 255])
  assert.equal(original(image), jpg)
  assert.deepEqual(result().data, image.data)
  const buffer = new Uint8Array(100 * 100 * 4 + 8)
  buffer.fill(151, 4)
  const bytes = sample({ width: 100, height: 100, data: buffer.subarray(4, -4) })
  buffer.fill(21)
  assert.equal(bytes.data[0], 151)
  assert.equal(bytes.data.at(-1), 151)
})

test('invalid, near-empty and unrelated subjects do not produce a sticker', t => {
  const result = capture(t)
  for (const invalid of [null, {}, { width: 20, height: 20, data: new ArrayBuffer(1600) },
    { width: 640, height: 480, data: new ArrayBuffer(16) },
    { width: 80, height: 80, data: { byteLength: 80 * 80 * 4 } }]) {
    assert.equal(sample(invalid), null)
    assert.equal(preview(invalid), '')
    assert.equal(original(invalid), '')
  }
  const blank = frame(160, 160, () => [245, 245, 245])
  assert.equal(preview(blank), '')
  assert.equal(preview(blank, new Uint8Array(1600).fill(255)), '')
  const multiple = frame(160, 160, (x, y) =>
    ((x - 82) ** 2 + (y - 80) ** 2 < 28 ** 2 || (x - 25) ** 2 + (y - 30) ** 2 < 20 ** 2) ?
      [20, 83, 24] : [230, 235, 235])
  assert.equal(preview(multiple), '')
  assert.equal(result(), undefined)
})

test('centre-connected leafy produce keeps its stem but drops a small detached speck', t => {
  const result = capture(t)
  const raw = frame(150, 180, (x, y) => ((x - 75) ** 2 + (y - 85) ** 2 < 44 ** 2 ||
    (x >= 72 && x <= 79 && y >= 90 && y < 158) || (x > 8 && x < 15 && y < 22 && y > 11))
    ? [42, 113, 54] : [208, 215, 208])
  const before = raw.data.slice(0)
  assert.equal(preview(raw), png)
  const alpha = (x, y) => result().data[(y * 150 + x) * 4 + 3]
  assert.equal(alpha(75, 85), 255)
  assert.equal(alpha(75, 154), 255)
  assert.equal(alpha(12, 16), 0)
  assert.equal(alpha(10, 158), 0)
  assert.deepEqual(before, raw.data)
})

test('a textured table, coloured food and a white rim yield a transparent full plate', t => {
  const result = capture(t)
  const raw = frame(200, 220, (x, y) => {
    const radius = ((x - 95) / 91) ** 2 + ((y - 110) / 85) ** 2
    if (radius < .69) return x % 15 > 8 ? [220, 36, 57] : [96, 145, 42]
    return radius < 1 ? [242, 242, 235] : [50 + x % 53, 45 + y % 27, 61]
  })
  assert.equal(preview(raw), png)
  const { data } = result()
  let overlap = 0, total = 0
  for (let y = 0; y < 220; y++) for (let x = 0; x < 200; x++) {
    const foreground = data[(y * 200 + x) * 4 + 3] > 128
    const disk = ((x - 95) / 91) ** 2 + ((y - 110) / 85) ** 2 < 1
    if (foreground && disk) overlap++
    if (foreground || disk) total++
  }
  assert.ok(overlap / total > .955)
})

test('a conflicting circle never overrides an independent model silhouette', t => {
  const result = capture(t)
  const raw = frame(200, 200, (x, y) => (x - 100) ** 2 + (y - 100) ** 2 < 65 ** 2 ?
    [235, 230, 222] : [72, 47, 43])
  const mask = new Uint8Array(1600)
  for (let y = 3; y < 37; y++) mask.fill(255, y * 40 + 4, y * 40 + 36)
  const copy = mask.slice()
  assert.equal(preview(raw, mask), png)
  assert.deepEqual(copy, mask)
  assert.equal(result().data[(28 * 200 + 28) * 4 + 3], 255)
  assert.equal(result().data[3], 0)
})

test('unavailable or incompatible canvas and oversize encodings degrade to file capture', t => {
  const raw = frame(160, 160, (x, y) => (x - 80) ** 2 + (y - 80) ** 2 < 48 ** 2 ?
    [39, 87, 54] : [242, 247, 245])
  assert.equal(original(raw), '')
  assert.equal(preview(raw), '')
  const qualities = []
  capture(t, (type, quality) => {
    if (type === 'image/png') return png + 'x'.repeat(192000)
    qualities.push(quality)
    return quality > .7 ? jpg + 'x'.repeat(76000) : jpg
  })
  assert.equal(original(raw), jpg)
  assert.deepEqual(qualities, [.82, .64])
  assert.equal(preview(raw), '')
  wx.createOffscreenCanvas = () => { throw Error('not supported') }
  assert.equal(original(raw), '')
  assert.equal(preview(raw), '')
})
