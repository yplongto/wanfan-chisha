// A whole table is not a single recipe. Reuse the pooled image embedding
// and a small linear classifier trained against single-plate controls.
let model
function multiple(vector) {
  if (!vector || vector.length !== 512 || typeof wx === 'undefined' || typeof wx.base64ToArrayBuffer !== 'function') return false
  if (!model) {
    const raw = require('./meal-scene-weights')
    model = { w: new Int8Array(wx.base64ToArrayBuffer(raw.weight)), threshold: raw.threshold }
  }
  let dot = 0, norm = 0
  for (let i = 0; i < vector.length; i++) {
    dot += vector[i] * model.w[i]
    norm += vector[i] * vector[i]
  }
  return norm > 0 && dot > model.threshold * Math.sqrt(norm)
}

// Restrict evidence to the inner part of the plate. Red rims, a coloured
// tabletop or a smooth package must not determine the name. Fractions are
// relative to opaque pixels and independent of camera orientation.
function appearance(pixels, dish) {
  const side = 160
  let w = 0, h = 0
  for (let i = 0; i < side; i++) {
    if (pixels[(80 * side + i) * 4 + 3] > 127) w++
    if (pixels[(i * side + 80) * 4 + 3] > 127) h++
  }
  const radius = Math.min(w, h) * .385
  if (radius < 24) return null
  let count = 0, red = 0, yellow = 0, green = 0, brown = 0, edges = 0, leaves = 0, stem = 0
  let redTiles = 0, yellowTiles = 0
  for (let y = Math.ceil(80 - radius); y <= 80 + radius; y++) {
    for (let x = Math.ceil(80 - radius); x <= 80 + radius; x++) {
      if ((y - 80) ** 2 + (x - 80) ** 2 > radius * radius) continue
      const p = (y * side + x) * 4
      if (pixels[p + 3] < 160) continue
      const r = pixels[p], g = pixels[p + 1], b = pixels[p + 2]
      const tile = 1 << ((x >> 5) + (y >> 5) * 5)
      count++
      if (Math.abs(g - pixels[p - 3]) > 22) edges++
      if (r > 154 && g < r * .55 && g > r * .18 && b < g * .55) { red++; redTiles |= tile }
      if (r > 165 && g > r * .62 && g < r * .89 && b < g * .24) { yellow++; yellowTiles |= tile }
      if (g > 65 && g >= r * .91 && g - b > 38 && b < g * .59) green++
      if (r > 100 && r < 206 && g < r * .78 && g > r * .52 && b > g * .36 && b < g * .76) brown++
      if (g > r * 1.03 && g > b * 1.22 && g > 26 && g < 130) leaves++
      if (g > 105 && r > g * .68 && r < g * 1.04 && b < g * .65) stem++
    }
  }
  if (count < 1600 || edges < .052 * count) return null
  if (dish && red > .048 * count && yellow > .021 * count && green > .034 * count &&
      brown > .065 * count && red + yellow > .092 * count && (redTiles & yellowTiles)) {
    return { name: '彩椒炒肉', kind: '食物', source: 'semantic', tentative: true, stable: true,
      items: [], alternatives: ['清炒彩椒'], tip: '看到了多色椒和褐色块状食材，请核对是否有肉。' }
  }
  if (!dish && leaves > .46 * count && stem > .09 * count && brown + red < .012 * count && green > .15 * count) {
    return { name: '青菜', kind: '食物', source: 'vegetable', tentative: true,
      tip: '深色叶片和浅色菜梗明显，请核对青菜品种。' }
  }
  return null
}

// Convert a tap in an aspectFit image into a square region in the source.
// Reject taps on the letterbox and translate the crop at the boundary.
function region(width, height, focus) {
  if (!focus || !(width > 0 && height > 0)) return null
  const { x, y, w, h } = focus
  if (![x, y, w, h].every(Number.isFinite) || Math.min(w, h) <= 0) return null
  const scale = Math.min(w / width, h / height)
  const cx = (x - w / 2) / scale + width / 2
  const cy = (y - h / 2) / scale + height / 2
  if (cx < 0 || cy < 0 || cx > width || cy > height) return null
  const ratio = focus.tight ? .28 : .45
  const side = Math.min(width, height) * ratio
  const start = (at, size) => Math.max(0, Math.min(size - side, at - side / 2))
  return [start(cx, width), start(cy, height), side, side]
}
module.exports = { multiple, appearance, region }
