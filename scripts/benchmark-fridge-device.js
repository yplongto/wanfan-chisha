// Offline replay for <directory>/<expected name>/<photo>. Mac/Node timings
// start when the camera file is available and end before the native UI paints.
const { readdirSync } = require('node:fs')
const { join, resolve } = require('node:path')
const { createCanvas, Image, loadImage } = require('@napi-rs/canvas')
const review = require('../miniprogram/utils/photo-review')
const scene = require('../miniprogram/vision/scene')
const live = require('../miniprogram/vision/live')

const target = process.argv[4] || 'fridge'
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
  const tracker = live.tracking(pageInstance.fridgeScope, name => pageInstance.setData({ cameraHint: name }), target === 'recipes')
  pageInstance.frameWatch = { tracker, scope: pageInstance.fridgeScope }
  await tracker.frame(frame)
  await new Promise(resolve => setTimeout(resolve, 128))
  await tracker.frame(frame)
}

async function measure(folder, expected, file, withPreview) {
  const path = join(folder, expected, file)
  const instance = {
    ...page, fridgeScope: {},
    data: { ...structuredClone(page.data), editor: true, editorMode: 'camera', editorTarget: target, backendConfigured: true },
    setData(values) { Object.assign(this.data, values) },
    processCapture() { throw Error('Unexpected cloud upload') }
  }
  if (withPreview) await preview(instance, path)
  const hint = instance.data.cameraHint
  const start = performance.now()
  await instance.captureImage(({ success }) => success(path), { inlineCamera: withPreview })
  const ms = +(performance.now() - start).toFixed(3)
  const first = target === 'fridge' ? instance.data.fridgeCandidates[0]?.name : instance.data.subject?.name
  const ingredients = instance.data.dishPicks.map(row => row.name)
  return { expected, file, first: first || '', hint, ingredients, hit: first === expected, ms }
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
  const report = {}
  if (target === 'fridge') scene.warmup()
  for (const mode of ['file', 'preview']) {
    const rows = []
    for (let round = 1; round <= rounds; round++) {
      for (const [expected, file] of files) rows.push({ round, ...await measure(folder, expected, file, mode === 'preview') })
    }
    report[mode] = { ...summary(rows), rows }
  }
  console.log(JSON.stringify(report, null, 2))
}
run().catch(error => { console.error(error); process.exitCode = 1 })
