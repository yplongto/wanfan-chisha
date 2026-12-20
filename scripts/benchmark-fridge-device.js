// Offline replay for <directory>/<expected name>/<photo>. Mac/Node timings
// start when the camera file is available and end before the native UI paints.
const { readdirSync, readFileSync } = require('node:fs')
const { join, resolve } = require('node:path')
const { createCanvas, Image, loadImage } = require('@napi-rs/canvas')
const review = require('../miniprogram/utils/photo-review')
const kernels = require('../miniprogram/utils/vision-kernels')
const accelerated = process.argv.includes('--simd')
if (accelerated) global.WXWebAssembly = {
  instantiate: path => WebAssembly.instantiate(readFileSync(join(__dirname, '../miniprogram', path)))
}
const scene = require('../miniprogram/vision/scene')
const live = require('../miniprogram/vision/live')
const originalReuse = live.reuse
let reused = false, reusedMask = false
live.reuse = (...args) => {
  const match = originalReuse(...args)
  if (match) { reused = true; reusedMask = !!match.mask }
  return match
}

const target = process.argv[4] || 'fridge'
const measureSticker = process.argv.includes('--sticker')
const shutter = process.argv.includes('--shutter')
let page
global.Page = definition => { page = definition }
global.wx = {
  base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer,
  createOffscreenCanvas({ width, height }) {
    const canvas = createCanvas(width, height)
    canvas.createImage = () => new Image()
    return canvas
  }
}
require('../miniprogram/pages/index/index')
delete global.Page

// WeChat's asynchronous subpackage require is unavailable in Node. Measure a
// preloaded model, and keep file decoding and the real candidate logic inside.
review.subject = scene.read

async function preview(pageInstance, file) {
  const image = await loadImage(file)
  const scale = 300 / Math.max(image.width, image.height)
  const width = Math.max(1, Math.round(image.width * scale))
  const height = Math.max(1, Math.round(image.height * scale))
  const ctx = createCanvas(width, height).getContext('2d')
  ctx.drawImage(image, 0, 0, width, height)
  const frame = { data: ctx.getImageData(0, 0, width, height).data.buffer, width, height }
  const tracker = scene.tracking(pageInstance.fridgeScope, name => pageInstance.setData({ cameraHint: name }), target === 'recipes')
  pageInstance.frameWatch = { tracker, scope: pageInstance.fridgeScope, target }
  await tracker.frame(frame)
  await new Promise(resolve => setTimeout(resolve, 128))
  await tracker.frame(frame)
  if (shutter) {
    await new Promise(resolve => setTimeout(resolve, 34))
    await tracker.frame(frame)
  }
}

async function measure(folder, expected, file, withPreview) {
  const path = join(folder, expected, file)
  let stickerAt, png
  const instance = {
    ...page, fridgeScope: {}, active: measureSticker || shutter,
    data: { ...structuredClone(page.data), editor: true, editorMode: 'camera', editorTarget: target, backendConfigured: false },
    setData(values, done) {
      Object.assign(this.data, values)
      if (values.localSticker) {
        stickerAt = performance.now()
        png = values.localSticker
      }
      if (measureSticker) done?.()
    },
    processCapture() { throw Error('Unexpected cloud upload') }
  }
  const trackingStart = performance.now()
  if (withPreview) await preview(instance, path)
  const previewMs = withPreview ? +(performance.now() - trackingStart).toFixed(3) : 0
  reused = reusedMask = false
  const hint = instance.data.cameraHint
  if (!shutter && instance.frameWatch) {
    instance.frameWatch.tracker.snapshot = () => null
    instance.frameWatch.tracker.capture = () => null
    instance.frameWatch.tracker.grabFresh = () => null
  }
  const start = performance.now()
  let cameraRead = false
  await instance.captureImage(({ success }) => { cameraRead = true; return success(path) }, { inlineCamera: withPreview })
  const ms = +(performance.now() - start).toFixed(3)
  // The page schedules its local PNG after the first editable result.
  // Drain that task before measuring or recording a missing preview.
  if (measureSticker) await new Promise(resolve => setTimeout(resolve, 0))
  let stickerMs, validSticker
  if (stickerAt) {
    stickerMs = +(stickerAt - start).toFixed(3)
    const image = await loadImage(Buffer.from(png.split(',')[1], 'base64'))
    const ctx = createCanvas(image.width, image.height).getContext('2d')
    ctx.drawImage(image, 0, 0)
    const data = ctx.getImageData(0, 0, image.width, image.height).data
    let transparent = 0, solid = 0
    for (let j = 3; j < data.length; j += 4) {
      if (data[j] === 0) transparent++
      if (data[j] > 192) solid++
    }
    validSticker = transparent > 0 && solid > 0 && Math.max(image.width, image.height) <= 224
    if (!validSticker) throw Error('Invalid dish sticker')
  }
  const first = target === 'fridge' ? instance.data.fridgeCandidates[0]?.name : instance.data.subject?.name
  const ingredients = instance.data.dishPicks.map(row => row.name)
  const alternatives = instance.data.subject?.alternatives?.slice(0, 2) || []
  const tentative = Boolean(instance.data.subject?.tentative)
  return { expected, file, frameCapture: !cameraRead, precomputed: !!instance.captureDraft?.precomputed, table: !!instance.data.tablePhoto, first: first || '', hint, ingredients, alternatives, tentative, hit: first === expected, ms,
    ...(withPreview ? { reused, previewMs } : {}),
    ...(measureSticker ? { stickerMs: stickerMs ?? null, validSticker: !!validSticker, reusedMask } : {}) }
}

function summary(rows) {
  const sorted = rows.map(row => row.ms).sort((a, b) => a - b)
  function percentile(fraction) {
    const pos = (sorted.length - 1) * fraction
    const lo = Math.floor(pos)
    return +(sorted[lo] + (pos - lo) * (sorted[Math.ceil(pos)] - sorted[lo])).toFixed(3)
  }
  return {
    count: rows.length, hits: rows.filter(row => row.hit).length,
    tentative: rows.filter(row => row.tentative).length,
    top3_hits: rows.filter(row => row.hit || row.alternatives.includes(row.expected)).length,
    declined: rows.filter(row => !row.first).length, incorrect: rows.filter(row => row.first && !row.hit).length,
    hints: rows.filter(row => row.hint).length, p50_ms: percentile(.50), p95_ms: percentile(.95)
  }
}

async function run() {
  const folder = resolve(process.argv[2] || '.')
  const rounds = Number(process.argv[3] || 1)
  if (!process.argv[2] || !Number.isSafeInteger(rounds) || rounds < 1 || !['fridge', 'recipes'].includes(target)) {
    throw Error('Usage: node scripts/benchmark-fridge-device.js <folder> [rounds] [fridge|recipes]')
  }
  const files = readdirSync(folder, { withFileTypes: true }).filter(entry => entry.isDirectory()).flatMap(({ name }) =>
    readdirSync(join(folder, name), { withFileTypes: true })
      .filter(file => file.isFile() && /\.(jpe?g|png|webp)$/i.test(file.name))
      .map(file => [name, file.name]))
  if (!files.length) throw Error('Missing pictures in <folder>/<expected name>')
  if (accelerated && !(await kernels.warmup())) throw Error('Unable to start SIMD kernels')
  const report = { accelerated }
  if (target === 'fridge') scene.warmup()
  const modes = process.argv.includes('--file-only') ? ['file'] :
    process.argv.includes('--preview-only') ? ['preview'] : ['file', 'preview']
  for (const mode of modes) {
    const rows = []
    for (let round = 1; round <= rounds; round++) {
      for (const [expected, file] of files) rows.push({ round, ...await measure(folder, expected, file, mode === 'preview') })
    }
    report[mode] = { ...summary(rows), rows }
    if (measureSticker) {
      const stickers = rows.filter(r => r.validSticker).map(r => ({ ...r, ms: r.stickerMs }))
      const cached = stickers.filter(r => r.reusedMask)
      report[mode].stickers = stickers.length ? summary(stickers) : { count: 0 }
      report[mode].cachedStickers = cached.length ? summary(cached) : { count: 0 }
    }
    if (mode === 'preview') {
      const frames = rows.filter(r => r.frameCapture)
      report[mode].frames = frames.length ? summary(frames) : { count: 0 }
      const hits = rows.filter(r => r.reused)
      report[mode].reused = hits.length ? summary(hits) : { count: 0 }
      report[mode].includingPreview = summary(rows.map(r => ({ ...r, ms: r.ms + r.previewMs })))
    }
  }
  console.log(JSON.stringify(report, null, 2))
}
run().catch(error => { console.error(error); process.exitCode = 1 })
