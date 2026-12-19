// Offline only. Input is a private JSON list of [path, label, split].
// Emit embeddings without EXIF, image pixels, or absolute paths.
const fs = require('node:fs')
const { createCanvas, loadImage } = require('@napi-rs/canvas')
const kernels = require('../miniprogram/utils/vision-kernels')
global.wx = { base64ToArrayBuffer: d => Uint8Array.from(Buffer.from(d, 'base64')).buffer }
global.WXWebAssembly = { instantiate: p => WebAssembly.instantiate(fs.readFileSync(__dirname + '/../miniprogram' + p)) }
const { infer } = require('../miniprogram/vision/mobile')
async function main() {
  await kernels.warmup()
  const files = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'))
  const ctx = createCanvas(160, 160).getContext('2d')
  for (const [file, label, split] of files) {
    if (label < 0) continue
    const image = await loadImage(file)
    const { width: w, height: h } = image
    const size = w > h * 1.12 ? w : Math.min(w, h) * .94
    ctx.clearRect(0, 0, 160, 160)
    const scale = 160 / size
    ctx.drawImage(image, (size - w) * .5 * scale, (size - h) * .5 * scale, w * scale, h * scale)
    const input = ctx.getImageData(0, 0, 160, 160).data
    infer(input, false, false, null, v => console.log(JSON.stringify([split, label, Array.from(v)])))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
