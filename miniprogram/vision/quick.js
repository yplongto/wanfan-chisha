// Compact comparison of upright packaging and plated food. All coordinates
// refer to the 160px letterboxed image shared by the camera and album.
const SIDE = 160
const BINS = 32
const GROUPS = 6

function bounds(pixels) {
  let x0 = SIDE, y0 = SIDE, x1 = 0, y1 = 0
  for (let y = 1; y < SIDE; y += 2) {
    for (let x = 1; x < SIDE; x += 2) {
      if (pixels[(y * SIDE + x) * 4 + 3] < 128) continue
      if (x < x0) x0 = x
      if (x > x1) x1 = x
      if (y < y0) y0 = y
      y1 = y
    }
  }
  return x1 - x0 >= 16 && y1 - y0 >= 16 ? [x0 - 1, y0 - 1, x1 - x0 + 2, y1 - y0 + 2] : null
}

// Find the chromatic column nearest the centre. Trim unrelated objects
// touching the frame and grey shadows. Leave uncertain backgrounds alone.
function packageBounds(pixels, [left, top, width, height]) {
  const xs = new Uint16Array(SIDE), ys = new Uint16Array(SIDE)
  const right = left + width, bottom = top + height
  const cx = left + width / 2
  function colorful(i) {
    const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2]
    const hi = Math.max(r, g, b)
    return pixels[i + 3] > 127 && hi >= 45 && hi - Math.min(r, g, b) > Math.max(24, hi * .21)
  }
  let peak = 0, seed = -1
  for (let x = left; x < right; x += 2) {
    for (let y = top; y < bottom; y += 2) {
      if (colorful((y * SIDE + x) * 4)) xs[x]++
    }
    if (Math.abs(x - cx) <= width * .25 && xs[x] > peak) {
      peak = xs[x]
      seed = x
    }
  }
  if (peak < height * .12) return null
  const low = peak * .23
  let x0 = seed, x1 = seed
  while (x0 >= left + 2 && xs[x0 - 2] >= low) x0 -= 2
  while (x1 + 2 < right && xs[x1 + 2] >= low) x1 += 2
  const w = x1 - x0 + 2
  if (w < 12 || Math.abs((x1 + x0) / 2 - cx) > width * .18) return null
  for (let y = top; y < bottom; y += 2) {
    for (let x = x0; x <= x1; x += 2) {
      if (colorful((y * SIDE + x) * 4)) ys[y]++
    }
  }
  let y0 = top, y1 = bottom - 2
  while (y0 < y1 && ys[y0] < w * .09) y0 += 2
  while (y1 > y0 && ys[y1] < w * .09) y1 -= 2
  const h = y1 - y0 + 2
  if (h < height * .35 || h < w * .94 || h > w * 5.5) return null
  return [x0, y0, w, h]
}

function bin(r, g, b) {
  const max = Math.max(r, g, b), min = Math.min(r, g, b), delta = max - min
  if (max < 46 || delta < Math.max(17, max * .13)) return 24 + (max >> 5)
  const hue = max === r ? (g - b) / delta : max === g ? 2 + (b - r) / delta : 4 + (r - g) / delta
  return (Math.round(2 * hue) + 12) % 12 + (delta < max * .45 ? 12 : 0)
}

function descriptor(pixels, dish, portion = .8) {
  const frame = bounds(pixels)
  if (!frame) return null
  const area = dish ? frame : packageBounds(pixels, frame)
  if (!area) return null
  const [x, y, w, h] = area
  const side = Math.min(w, h) * portion
  const width = dish ? side : w
  const height = dish ? side : h
  const x0 = x + (w - width) / 2, y0 = y + (h - height) / 2
  const v = new Float32Array(BINS * GROUPS)
  const counts = new Uint16Array(GROUPS)
  // Retain a coarse lightness pattern as another check for dishes with
  // nearly identical colours (several stir-fries can be green and brown).
  const light = dish ? new Float32Array(36) : null
  let edges = 0
  for (let row = 0; row < 42; row++) {
    const offset = Math.floor(y0 + (row + .5) * height / 42) * SIDE
    let previous = -1
    for (let col = 0; col < 32; col++) {
      const i = (offset + Math.floor(x0 + (col + .5) * width / 32)) * 4
      if (pixels[i + 3] < 128) continue
      const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2]
      if (previous >= 0 && Math.abs(g - previous) > 22) edges++
      previous = g
      const group = dish ? (row < 21 ? 0 : 3) + Math.floor(col * 3 / 32) : Math.floor(row / 7)
      if (dish) light[Math.floor(row / 7) * 6 + Math.floor(col * 6 / 32)] += (r + 2 * g + b) / 4
      v[group * BINS + bin(r, g, b)]++
      counts[group]++
    }
  }
  if (edges < 12) return null
  for (let g = 0; g < GROUPS; g++) {
    if (counts[g] < 24) return null
    for (let b = g * BINS; b < (g + 1) * BINS; b++) v[b] = Math.sqrt(v[b] / counts[g])
  }
  if (light) {
    let mean = 0, norm = 0
    for (let i = 0; i < light.length; i++) {
      light[i] /= i % 3 === 0 ? 42 : 35
      mean += light[i] / light.length
    }
    for (let i = 0; i < light.length; i++) {
      light[i] -= mean
      norm += light[i] * light[i]
    }
    const scale = 1 / Math.sqrt(norm || 1)
    for (let i = 0; i < light.length; i++) light[i] *= scale
  }
  return { v, aspect: w / h, light }
}

const cache = {}
function catalog(dish) {
  const key = dish ? 'dishes' : 'products'
  if (!cache[key]) {
    const { rows, data, pattern } = require('./quick-data')[key]
    const lights = pattern && new Int8Array(wx.base64ToArrayBuffer(pattern))
    const pairs = new Uint8Array(wx.base64ToArrayBuffer(data))
    let start = 0
    cache[key] = rows.map(([name, items, aspect, end], index) => {
      const row = { name, items, aspect, v: pairs.subarray(start, end) }
      if (lights) row.light = lights.subarray(index * 36, (index + 1) * 36)
      start = end
      return row
    })
  }
  return cache[key]
}

function compare(query, entries, dish) {
  let top = null, score = 0, next = 0
  for (const row of entries) {
    if (!dish && Math.abs(row.aspect - query.aspect) > row.aspect * .32) continue
    let dot = 0
    for (let j = 0; j < row.v.length; j += 2) dot += row.v[j + 1] * query.v[row.v[j]]
    const similarity = dot / (GROUPS * 255)
    if (similarity > score) {
      if (row.name !== top?.name) next = score
      top = row
      score = similarity
    } else if (row.name !== top?.name) next = Math.max(next, similarity)
  }
  if (!top) return null
  let alignment = 0
  if (dish) {
    for (let i = 0; i < query.light.length; i++) alignment += query.light[i] * top.light[i] / 127
  }
  return { name: top.name, items: top.items, score: Math.min(1, score), margin: score - next, alignment }
}

function match(pixels, dish = false) {
  if (typeof wx === 'undefined' || !wx.base64ToArrayBuffer) return null
  const query = descriptor(pixels, dish)
  if (!query) return null
  const hit = compare(query, catalog(dish), dish)
  if (!hit) return null
  if (dish) {
    if (hit.score < .94) return null
    const exact = hit.score >= .989 && hit.alignment >= .97 && hit.margin > .006
    if (!exact && (hit.margin < .03 || hit.alignment < .88)) return null
    // Similar dishes share ingredients. Check a tighter view before suggesting a title.
    if (!exact && hit.margin < .07) {
      const crop = descriptor(pixels, true, .75)
      const second = crop && compare(crop, catalog(true), true)
      if (!second || second.name !== hit.name || second.score < .93 || second.margin < .025) return null
    }
  } else if (hit.margin < .12 || hit.score < (hit.margin >= .30 ? .82 : .88)) return null
  return { ...hit, source: dish ? 'dish' : 'package' }
}

function samePackage(a, b) {
  if (!a || !b || Math.abs(a.aspect - b.aspect) > a.aspect * .10) return false
  let score = 0
  for (let i = 0; i < a.v.length; i++) score += a.v[i] * b.v[i]
  return score > .955 * GROUPS
}

function region(pixels) {
  const box = bounds(pixels)
  return box && packageBounds(pixels, box)
}

module.exports = { match, descriptor, compare, catalog, region, samePackage }
