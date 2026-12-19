// Offline sensor replay only. No classifier, shutter, network, UI or disk
// write is inside the timed region. Supply a directory of local photographs.
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const { createCanvas, loadImage } = require('@napi-rs/canvas')
const { sample, original, preview } = require('../miniprogram/utils/frame-matte')
const { maskFor } = require('../miniprogram/dishmodel/matte')
global.wx = {
  base64ToArrayBuffer: s => Uint8Array.from(Buffer.from(s, 'base64')).buffer,
  createOffscreenCanvas: ({ width, height }) => createCanvas(width, height)
}

async function frame(file) {
  const image = await loadImage(file)
  const scale = 320 / Math.max(image.width, image.height)
  const width = Math.round(image.width * scale), height = Math.round(image.height * scale)
  const ctx = createCanvas(width, height).getContext('2d')
  ctx.drawImage(image, 0, 0, width, height)
  return { width, height, data: ctx.getImageData(0, 0, width, height).data.buffer }
}

async function verify(url, png) {
  if (!url) return
  assert.ok(url.startsWith(png ? 'data:image/png;base64,' : 'data:image/jpeg;base64,'))
  assert.ok(url.length <= (png ? 192000 : 76023))
  const image = await loadImage(Buffer.from(url.split(',')[1], 'base64'))
  const { width, height } = image
  assert.ok(Math.max(width, height) <= (png ? 224 : 384))
  if (!png) return
  const ctx = createCanvas(width, height).getContext('2d')
  ctx.drawImage(image, 0, 0)
  const { data } = ctx.getImageData(0, 0, width, height)
  let empty = 0, solid = 0
  for (let i = 3; i < data.length; i += 4) {
    if (data[i] === 0) empty++
    if (data[i] > 192) solid++
  }
  assert.ok(empty > 0 && solid > 0)
}

function timing(rows, key) {
  if (!rows.length) return null
  const ms = rows.map(row => row[key]).sort((a, b) => a - b)
  const pct = p => +ms[Math.ceil(p * ms.length) - 1].toFixed(3)
  return { count: ms.length, p50_ms: pct(.5), p95_ms: pct(.95) }
}

async function run() {
  const [dir, repeats = '1'] = process.argv.slice(2)
  const rounds = Number(repeats)
  if (!dir || !Number.isInteger(rounds) || rounds < 1) throw Error('Usage: node scripts/benchmark-frame-matte.js <directory> [rounds]')
  const files = fs.readdirSync(dir, { recursive: true }).filter(f => /\.(jpe?g|png|webp)$/i.test(f))
  if (!files.length) throw Error('Missing photographs')
  const rows = []
  for (let i = 0; i < rounds; i++) for (const file of files) {
    const raw = await frame(path.join(dir, file))
    const t0 = performance.now()
    const pixels = sample(raw)
    const t1 = performance.now()
    const photo = original(pixels)
    const t2 = performance.now()
    const mask = maskFor(raw)
    const t3 = performance.now()
    const sticker = preview(pixels, mask)
    const t4 = performance.now()
    const simple = preview(pixels)
    const t5 = performance.now()
    await verify(photo, false)
    await verify(sticker, true)
    await verify(simple, true)
    rows.push({ photo: !!photo, mask: !!mask, sticker: !!sticker, simple: !!simple, copy: t1 - t0,
      jpeg: t2 - t1, predict: t3 - t2, png: t4 - t3, all: t4 - t0,
      cached: t2 - t0 + (t4 - t3), withoutModel: t2 - t0 + (t5 - t4) })
  }
  const accepted = rows.filter(r => r.sticker && r.photo)
  console.log(JSON.stringify({
    images: files.length, rounds, jpeg: rows.filter(r => r.photo).length,
    mask: rows.filter(r => r.mask).length, transparentPng: rows.filter(r => r.sticker).length,
    copy: timing(rows, 'copy'), encodeJpeg: timing(rows, 'jpeg'), computeMask: timing(rows, 'predict'),
    encodeMatte: timing(accepted, 'png'), includingMask: timing(accepted, 'all'),
    usingCachedMask: timing(accepted.filter(r => r.mask), 'cached'),
    withoutModel: timing(rows.filter(r => r.simple && r.photo), 'withoutModel')
  }, null, 2))
}

run().catch(error => { console.error(error); process.exitCode = 1 })
