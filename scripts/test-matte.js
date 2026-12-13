const assert = require('node:assert/strict')
const test = require('node:test')
const { deflateSync } = require('node:zlib')
const { refine, refineRgba } = require('../miniprogram/vision/matte')

const SIDE = 512
const BODY = [60, 100, 140]
const SMALL = [180, 40, 70]
const OTHER = [40, 180, 70]
const HAIR = [110, 150, 190]
const THREAD = [250, 100, 10]

function image() {
  return new Uint8ClampedArray(SIDE * SIDE * 4)
}

function paint(pixels, x, y, color, alpha = 255) {
  const i = 4 * (y * SIDE + x)
  if (alpha > pixels[i + 3]) pixels.set([...color, alpha], i)
}

function ellipse(pixels, cx, cy, rx, ry, color, opacity = 255) {
  for (let y = Math.max(0, cy - ry - 2); y < Math.min(SIDE, cy + ry + 3); y++) {
    for (let x = Math.max(0, cx - rx - 2); x < Math.min(SIDE, cx + rx + 3); x++) {
      const edge = (1 - Math.hypot((x - cx) / rx, (y - cy) / ry)) * Math.min(rx, ry)
      paint(pixels, x, y, color, Math.round(opacity * Math.max(0, Math.min(1, .5 + edge / 2))))
    }
  }
}

function matches(pixels, color) {
  const alphas = []
  for (let i = 0; i < pixels.length; i += 4) {
    if (pixels[i + 3] && pixels[i] === color[0] && pixels[i + 1] === color[1] && pixels[i + 2] === color[2]) {
      alphas.push(pixels[i + 3])
    }
  }
  return alphas
}

function bounds(pixels) {
  let left = SIDE, right = -1, top = SIDE, bottom = -1
  for (let y = 0; y < SIDE; y++) {
    for (let x = 0; x < SIDE; x++) {
      if (!pixels[(y * SIDE + x) * 4 + 3]) continue
      left = Math.min(left, x)
      right = Math.max(right, x)
      top = Math.min(top, y)
      bottom = Math.max(bottom, y)
    }
  }
  return { left, right, top, bottom }
}

function assertFramed(pixels) {
  assert.equal(pixels.length, SIDE * SIDE * 4)
  const { left, right, top, bottom } = bounds(pixels)
  assert.ok(Math.min(left, top, SIDE - 1 - right, SIDE - 1 - bottom) >= Math.ceil(SIDE * .08))
  assert.ok(Math.abs(left + right - SIDE + 1) <= 1)
  assert.ok(Math.abs(top + bottom - SIDE + 1) <= 1)
}

test('removes a distant 6% island and micro-specks, then translates the full subject', () => {
  const input = image()
  ellipse(input, 323, 230, 143, 105, BODY)
  ellipse(input, 119, 442, 31, 29, SMALL)
  paint(input, 34, 122, OTHER)
  paint(input, 384, 408, OTHER, 70)
  const before = input.slice()
  const output = refineRgba(input, SIDE, SIDE)
  assertFramed(output)
  assert.deepEqual(input, before)
  assert.equal(matches(output, SMALL).length, 0)
  assert.equal(matches(output, OTHER).length, 0)
  assert.ok(matches(output, BODY).filter(a => a === 255).length > 45000)
})

test('retains separate foods, including a small aligned item and a substantial distant one', () => {
  const input = image()
  ellipse(input, 190, 230, 120, 100, BODY)
  ellipse(input, 365, 230, 27, 26, SMALL)
  ellipse(input, 360, 385, 44, 42, OTHER)
  const output = refineRgba(input, SIDE, SIDE)
  assertFramed(output)
  assert.ok(matches(output, BODY).length >= 37500)
  assert.ok(matches(output, SMALL).length >= 2100)
  assert.ok(matches(output, OTHER).length >= 5700)
  const { top, bottom } = bounds(output)
  assert.ok(bottom - top >= 296)
})

for (const bridgeAlpha of [68, 210]) {
  test(`severs a remote island's narrow alpha ${bridgeAlpha} join while retaining connected hairs`, () => {
    const input = image()
    ellipse(input, 180, 240, 105, 85, BODY)
    ellipse(input, 387, 240, 24, 25, SMALL)
    for (let x = 284; x < 365; x++) {
      for (let y = 239; y <= 241; y++) paint(input, x, y, THREAD, bridgeAlpha)
    }
    for (let j = 0; j < 16; j++) paint(input, 181 + j, 155 - j, HAIR, j < 10 ? 170 : 90)
    paint(input, 192, 146, HAIR, 53)
    const output = refineRgba(input, SIDE, SIDE)
    assertFramed(output)
    assert.equal(matches(output, SMALL).length, 0)
    assert.ok(matches(output, THREAD).length < 25)
    const hairs = matches(output, HAIR)
    assert.ok(hairs.filter(a => a === 170).length >= 7)
    assert.ok(hairs.some(a => a > 0 && a < 90))
    assert.ok(matches(output, BODY).some(a => a > 0 && a < 255))
  })
}

test('smooths the alpha transition and preserves a genuinely translucent subject', () => {
  const input = image()
  ellipse(input, 256, 256, 90, 72, BODY, 206)
  paint(input, 346, 256, HAIR, 136)
  const output = refineRgba(input, SIDE, SIDE)
  assertFramed(output)
  assert.ok(matches(output, BODY).filter(a => a === 206).length > 19000)
  const transition = matches(output, HAIR)
  assert.equal(transition.length, 1)
  assert.ok(transition[0] >= 122 && transition[0] < 136)
})

test('downscales uniformly with clean transparent padding and premultiplied color', () => {
  const input = image()
  for (let i = 0; i < input.length; i += 4) input.set([255, 255, 255, 0], i)
  ellipse(input, 255, 280, 239, 207, BODY)
  for (let y = 269; y < 292; y++) {
    for (let x = 244; x < 267; x++) input.set([255, 255, 255, 0], (y * SIDE + x) * 4)
  }
  const output = refineRgba(input, SIDE, SIDE)
  assertFramed(output)
  const { left, right, top, bottom } = bounds(output)
  assert.equal(right - left + 1, SIDE - 2 * Math.ceil(SIDE * .08))
  assert.ok(Math.abs((bottom - top + 1) / (right - left + 1) - 207 / 239) < .01)
  assert.equal(output[4 * (256 * SIDE + 255) + 3], 0)
  for (let i = 0; i < output.length; i += 4) {
    const expected = output[i + 3] ? BODY : [0, 0, 0]
    assert.equal(output[i], expected[0])
    assert.equal(output[i + 1], expected[1])
    assert.equal(output[i + 2], expected[2])
  }
})

test('declines unavailable, weak, rectangular, clipped or heavily fragmented alpha', () => {
  const input = image()
  assert.equal(refineRgba(input, SIDE, SIDE), null)
  assert.equal(refineRgba(input, SIDE - 1, SIDE), null)
  assert.equal(refineRgba(input, 1024, 1024), null)
  ellipse(input, 260, 245, 145, 100, BODY, 140)
  assert.equal(refineRgba(input, SIDE, SIDE), null)
  input.fill(255)
  assert.equal(refineRgba(input, SIDE, SIDE), null)
  input.fill(0)
  for (let y = 74; y < 438; y++) {
    for (let x = 32; x < 480; x++) paint(input, x, y, BODY)
  }
  assert.equal(refineRgba(input, SIDE, SIDE), null)
  input.fill(0)
  ellipse(input, 38, 256, 150, 120, BODY)
  assert.equal(refineRgba(input, SIDE, SIDE), null)
  input.fill(0)
  ellipse(input, 360, 134, 86, 80, BODY)
  for (const [x, y] of [[45, 55], [142, 58], [50, 420], [139, 422], [239, 427], [330, 420], [447, 421]]) {
    ellipse(input, x, y, 23, 24, OTHER)
  }
  assert.equal(refineRgba(input, SIDE, SIDE), null)
})

function pngChunk(type, bytes) {
  const content = Buffer.concat([Buffer.from(type), bytes])
  let crc = 0xffffffff
  for (const value of content) {
    crc ^= value
    for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0)
  }
  const length = Buffer.alloc(4), checksum = Buffer.alloc(4)
  length.writeUInt32BE(bytes.length)
  checksum.writeUInt32BE((crc ^ 0xffffffff) >>> 0)
  return Buffer.concat([length, content, checksum])
}

function encodePng(pixels) {
  const header = Buffer.alloc(13)
  header.writeUInt32BE(SIDE, 0)
  header.writeUInt32BE(SIDE, 4)
  header[8] = 8
  header[9] = 6
  const stride = SIDE * 4, rows = Buffer.alloc((stride + 1) * SIDE)
  for (let y = 0; y < SIDE; y++) rows.set(pixels.subarray(y * stride, (y + 1) * stride), y * (stride + 1) + 1)
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), pngChunk('IHDR', header),
    pngChunk('IDAT', deflateSync(rows)), pngChunk('IEND', Buffer.alloc(0))]).toString('base64')
}

test('WeChat adapter writes refined pixels to the canvas and returns only PNG base64', async t => {
  const input = image()
  ellipse(input, 230, 300, 130, 105, BODY)
  let encoded, path
  const canvas = {
    createImage: () => ({ width: SIDE, height: SIDE, set src(value) { path = value; this.onload() } }),
    getContext(type) {
      assert.equal(type, '2d')
      return {
        drawImage() {},
        getImageData: () => ({ data: input.slice() }),
        putImageData(pixels, x, y) {
          assert.deepEqual([x, y], [0, 0])
          assert.deepEqual(pixels.data, refineRgba(input, SIDE, SIDE))
          encoded = encodePng(pixels.data)
        }
      }
    },
    toDataURL(type) {
      assert.equal(type, 'image/png')
      return 'data:image/png;base64,' + encoded
    }
  }
  global.wx = { createOffscreenCanvas: () => canvas }
  t.after(() => { delete global.wx })
  const localPath = 'wxfile://usr/refine.png'
  const result = await refine(localPath)
  assert.ok(result)
  assert.equal(result, encoded)
  assert.equal(path, localPath)
  assert.equal(canvas.width, SIDE)
  assert.equal(canvas.height, SIDE)
  canvas.toDataURL = () => 'data:image/jpeg;base64,invalid'
  assert.equal(await refine(localPath), '')
  input.fill(255)
  let exported = false
  canvas.toDataURL = () => { exported = true }
  assert.equal(await refine(localPath), '')
  assert.equal(exported, false)
})

test('WeChat adapter returns empty on non-local paths, missing API, or image-read failure', async t => {
  const path = '/local/refine.png'
  assert.equal(await refine(path), '')
  let canvasCalls = 0
  global.wx = {
    createOffscreenCanvas() {
      canvasCalls++
      return { createImage: () => ({ set src(_) { this.onerror(new Error('decode fail')) } }) }
    }
  }
  t.after(() => { delete global.wx })
  assert.equal(await refine('https://example.invalid/remote.png'), '')
  assert.equal(await refine('//example.invalid/remote.png'), '')
  assert.equal(await refine('/\\example.invalid/remote.png'), '')
  assert.equal(await refine('/\t/example.invalid/remote.png'), '')
  assert.equal(canvasCalls, 0)
  assert.equal(await refine(path), '')
  assert.equal(canvasCalls, 1)
})

test('a small offset fragment near the rim does not shift the main subject', () => {
  const input = image()
  ellipse(input, 285, 250, 150, 150, BODY)
  ellipse(input, 143, 392, 39, 39, SMALL)
  const output = refineRgba(input, SIDE, SIDE)
  assertFramed(output)
  assert.equal(matches(output, SMALL).length, 0)
  assert.ok(matches(output, BODY).length > 69000)
})
