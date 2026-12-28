// Live viewfinder pantry recognition + always-available neural mask cache using DeviceFoodNet.
// Runs in ~20ms WASM SIMD128 and keeps miniprogram/vision/ byte budget untouched.
const { primaryMask } = require('../utils/frame-matte')
const { crop } = require('./viewfinder')
const foodnet = require('./foodnet')

const _pantryPixels = new Uint8ClampedArray(160 * 160 * 4)

function recognize(frame, cancelled) {
  if (cancelled?.() || !foodnet.ready() || Math.min(frame.width, frame.height) < 96) return null
  const primary = crop(frame, false, _pantryPixels)
  const fnA = foodnet.infer(primary.pixels, true, { wasmOnly: true })
  if (!fnA || cancelled?.()) return null
  const mask = fnA.mask ? primaryMask(fnA.mask, frame) : null
  const match = foodnet.decidePantry(fnA, null, {})
  if (match) return mask ? { ...match, mask } : match
  // Return mask-only entry so shutter tap renders <35ms die-cut sticker even for unfamiliar items!
  return mask ? { name: '', source: 'mask', mask } : null
}

module.exports = { recognize }
