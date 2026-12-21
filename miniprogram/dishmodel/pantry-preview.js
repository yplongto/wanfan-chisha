// Live viewfinder pantry recognition using DeviceFoodNet + 512-d pantry CLIP bank.
// Keeps fridge viewfinder <50ms fast and puts zero extra bytes into miniprogram/vision/.
const { primaryMask } = require('../utils/frame-matte')
const { crop } = require('./viewfinder')
const foodnet = require('./foodnet')

function recognize(frame, cancelled) {
  if (cancelled?.() || !foodnet.available() || Math.min(frame.width, frame.height) < 96) return null
  const primary = crop(frame, false)
  const fnA = foodnet.infer(primary.pixels, true, { wasmOnly: true })
  if (!fnA || cancelled?.()) return null
  const match = foodnet.decidePantry(fnA, null, {})
  if (!match || match.kind === '宠物') return null
  return match.mask ? { ...match, mask: primaryMask(match.mask, frame) } : match
}

module.exports = { recognize }
