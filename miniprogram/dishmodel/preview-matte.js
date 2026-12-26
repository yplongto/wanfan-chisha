// Isolate on the model grid, then check the actual contour after RGB guidance.
// The cached network mask stays immutable.
const matte = require('../utils/frame-matte')
const { markStickerShadow } = require('../utils/camera-preview')

// Precomputed 40x40 center-proximity Gaussian weight table
const CW40 = new Float32Array(1600)
for (let y = 0; y < 40; y++) {
  const dy = (y + .5) / 20 - 1
  for (let x = 0; x < 40; x++) {
    const dx = (x + .5) / 20 - 1
    CW40[y * 40 + x] = Math.exp(-(dx * dx + dy * dy) / (2 * .56 * .56))
  }
}

function components40(binary, raw) {
  const labels = new Int16Array(1600)
  const queue = new Int16Array(1600)
  const comps = []
  let nextId = 0
  for (let i = 0; i < 1600; i++) {
    if (!binary[i] || labels[i]) continue
    const id = ++nextId
    let head = 0, tail = 0, area = 0, cwSum = 0, aSum = 0, inner = 0, border = 0
    let x0 = 40, y0 = 40, x1 = -1, y1 = -1
    labels[i] = id
    queue[tail++] = i
    while (head < tail) {
      const p = queue[head++]
      const x = p % 40, y = (p / 40) | 0
      area++
      cwSum += CW40[p]
      aSum += raw[p]
      if (x >= 8 && x < 32 && y >= 8 && y < 32) inner++
      if (x <= 1 || x >= 38 || y <= 1 || y >= 38) border++
      if (x < x0) x0 = x
      if (x > x1) x1 = x
      if (y < y0) y0 = y
      if (y > y1) y1 = y
      for (let dy = -1; dy <= 1; dy++) {
        const ny = y + dy
        if (ny < 0 || ny >= 40) continue
        for (let dx = -1; dx <= 1; dx++) {
          const nx = x + dx
          if ((dx === 0 && dy === 0) || nx < 0 || nx >= 40) continue
          const np = ny * 40 + nx
          if (binary[np] && !labels[np]) {
            labels[np] = id
            queue[tail++] = np
          }
        }
      }
    }
    const centerFrac = inner / area
    const borderFrac = border / area
    const scrap = borderFrac > .03 && centerFrac < .16
    const pen = scrap ? .06 : (borderFrac > .12 && centerFrac < .30 ? .45 : 1)
    const score = area * (.12 + .88 * (cwSum / area)) * (aSum / (area * 255)) * pen
    comps.push({ id, area, score, x0, y0, x1, y1, scrap, centerFrac, borderFrac, meanA: aSum / (area * 255) })
  }
  comps.sort((a, b) => b.score - a.score)
  return { labels, comps }
}

function gap40(a, b) {
  // Bounds are inclusive. [1,3] and [5,6] have one empty cell.
  return Math.max(a.x0 - b.x1 - 1, b.x0 - a.x1 - 1, a.y0 - b.y1 - 1, b.y0 - a.y1 - 1, 0)
}

function paired(c, primary) {
  return !c.borderFrac && c.area >= primary.area * .35 && c.centerFrac >= .30 && c.meanA >= .65
}

// Erode by one cell to reveal independent cores. A multi-source flood assigns
// the original silhouette by distance along foreground, including the neck.
function detachNeck40(binary, raw) {
  const eroded = new Uint8Array(1600)
  for (let y = 1; y < 39; y++) for (let i = y * 40 + 1; i < y * 40 + 39; i++) {
    if (raw[i] >= 144 && binary[i] && binary[i - 1] && binary[i + 1] &&
        binary[i - 41] && binary[i - 40] && binary[i - 39] &&
        binary[i + 39] && binary[i + 40] && binary[i + 41]) eroded[i] = 1
  }
  const { labels, comps } = components40(eroded, raw)
  if (comps.length < 2) return binary
  const primary = comps[0]
  const drop = new Uint8Array(comps.length + 1)
  let split = false
  for (let k = 1; k < comps.length; k++) {
    const c = comps[k]
    if (c.area < 6) continue
    const edge = c.x0 <= 1 || c.y0 <= 1 || c.x1 >= 38 || c.y1 >= 38
    const offset = Math.max(Math.abs(c.x0 + c.x1 - 39), Math.abs(c.y0 + c.y1 - 39)) / 2
    if (!edge && (paired(c, primary) || (c.centerFrac >= .30 && offset < 10))) continue
    if (edge || c.centerFrac < .30 || offset >= 11) {
      drop[c.id] = 1
      split = true
    }
  }
  if (!split) return binary
  const queue = new Int16Array(1600)
  let tail = 0
  for (let i = 0; i < 1600; i++) if (labels[i]) queue[tail++] = i
  for (let head = 0; head < tail; head++) {
    const p = queue[head], x = p % 40
    for (let dy = -40; dy <= 40; dy += 40) {
      for (let dx = x ? -1 : 0; dx <= (x < 39 ? 1 : 0); dx++) {
        const q = p + dy + dx
        if (binary[q] && !labels[q]) {
          labels[q] = labels[p]
          queue[tail++] = q
        }
      }
    }
  }
  for (let i = 0; i < 1600; i++) if (drop[labels[i]]) binary[i] = 0
  return binary
}

function isolateMask40(mask) {
  const raw = mask?.alpha || mask
  if (raw?.length !== 1600) return mask
  const binary = new Uint8Array(1600)
  for (let i = 0; i < 1600; i++) binary[i] = raw[i] >= 108
  const { labels, comps } = components40(binary, raw)
  const out = new Uint8Array(1600)
  const result = mask.crop ? { alpha: out, crop: mask.crop } : out
  if (!comps.length) return result
  const primary = comps[0], keep = new Uint8Array(comps.length + 1)
  keep[primary.id] = 1
  for (let k = 1; k < comps.length; k++) {
    const c = comps[k]
    if (c.scrap) continue
    const gap = gap40(c, primary)
    const fine = c.area <= Math.max(12, primary.area * .08) && c.area >= 2 && c.meanA >= .5
    if ((gap <= 3 && paired(c, primary)) || (gap <= 1 && fine)) keep[c.id] = 1
  }
  for (let i = 0; i < 1600; i++) binary[i] = keep[labels[i]]
  detachNeck40(binary, raw)

  // A soft fringe keeps the interpolated contour continuous. Follow weak
  // filaments beyond that fringe, but never cross a discarded core.
  const near = new Uint8Array(1600), weak = new Uint8Array(1600)
  for (let i = 0; i < 1600; i++) {
    if (!binary[i]) continue
    out[i] = raw[i]
    const x = i % 40
    for (let dy = -40; dy <= 40; dy += 40) {
      for (let dx = x ? -1 : 0; dx <= (x < 39 ? 1 : 0); dx++) near[i + dy + dx] = 1
    }
  }
  let hasWeak = false
  for (let i = 0; i < 1600; i++) {
    if (labels[i]) continue
    if (near[i]) out[i] = raw[i]
    if (raw[i] >= 76) { weak[i] = 1; hasWeak = true }
  }
  if (hasWeak) {
    // Elevate exterior filaments only. Enclosed weak cells need the RGB
    // comparison in fillInteriorHoles40 before we can call them foreground.
    const outside = exterior40(binary, null, 1)
    const faint = components40(weak, raw)
    const attached = new Uint8Array(faint.comps.length + 1)
    const rejected = new Uint8Array(faint.comps.length + 1)
    for (let i = 0; i < 1600; i++) {
      if (!weak[i]) continue
      const x = i % 40
      if (near[i] || (x && near[i - 1]) || (x < 39 && near[i + 1]) || near[i - 40] || near[i + 40]) {
        attached[faint.labels[i]] = 1
      }
      if ((x && labels[i - 1] && !binary[i - 1]) || (x < 39 && labels[i + 1] && !binary[i + 1]) ||
          (labels[i - 40] && !binary[i - 40]) || (labels[i + 40] && !binary[i + 40])) rejected[faint.labels[i]] = 1
    }
    for (const c of faint.comps) {
      // A broad band is the model's uncertainty, not a handle. Boost only
      // small attached structures, never a weak bridge into rejected clutter.
      if (rejected[c.id] || c.scrap || c.area > Math.max(24, primary.area * .20) ||
          (Math.min(c.x1 - c.x0, c.y1 - c.y0) > 3 && c.area > 24)) attached[c.id] = 0
    }
    for (let i = 0; i < 1600; i++) {
      if (outside[i] && attached[faint.labels[i]]) out[i] = 166
    }
  }
  return result
}

// Read only the 40x40 cell centers needed for an enclosed hole. Landscape
// crops include padding, which must not count as black background.
function holeColors(view, crop) {
  const { width, height, data } = view
  const [left, top, w, h] = crop || [0, 0, 1, 1]
  function pixel(i) {
    const x = Math.floor((left + (i % 40 + .5) * w / 40) * width)
    const y = Math.floor((top + ((i / 40 | 0) + .5) * h / 40) * height)
    return x < 0 || x >= width || y < 0 || y >= height ? -1 : (y * width + x) * 4
  }
  let r = 0, g = 0, b = 0, count = 0
  for (let i = 0; i < 40; i++) {
    const x = Math.floor((i + .5) * width / 40), y = Math.floor((i + .5) * height / 40)
    for (const p of [x * 4, ((height - 1) * width + x) * 4, y * width * 4, ((y + 1) * width - 1) * 4]) {
      r += data[p]; g += data[p + 1]; b += data[p + 2]; count++
    }
  }
  return { pixel, r: r / count, g: g / count, b: b / count }
}

// Mutates only the owned isolated copy. Four-connected exterior background
// includes even a one-cell channel to any edge. Eight-connected foreground
// remains intact across diagonals.
function exterior40(alpha, rawSource, threshold) {
  const seen = new Uint8Array(1600), queue = new Int16Array(1600)
  let tail = 0
  const isBg = i => alpha[i] < threshold || (rawSource && rawSource[i] < threshold)
  function visit(i) {
    if (!seen[i] && isBg(i)) { seen[i] = 1; queue[tail++] = i }
  }
  function flood() {
    for (let head = 0; head < tail; head++) {
      const p = queue[head], x = p % 40
      if (x) visit(p - 1)
      if (x < 39) visit(p + 1)
      if (p >= 40) visit(p - 40)
      if (p < 1560) visit(p + 40)
    }
  }
  for (let i = 0; i < 40; i++) {
    visit(i); visit(1560 + i); visit(40 * i); visit(40 * i + 39)
  }
  flood()
  return seen
}

// Count distinct cells at Manhattan distance two. A low-confidence ring
// alone is insufficient evidence to close an opening in a handle.
function secondRing40(queue, tail, alpha, raw, colors, data, r, g, b) {
  const depth = new Uint8Array(1600)
  const cells = new Int16Array(1600)
  cells.set(queue.subarray(0, tail))
  let end = tail
  for (let k = 0; k < tail; k++) depth[cells[k]] = 1
  let count = 0, strong = 0, rr = 0, gg = 0, bb = 0
  for (let k = 0; k < end; k++) {
    const i = cells[k]
    if (depth[i] === 3) {
      count++
      if (alpha[i] < 180 || (raw && raw[i] < 180)) continue
      const j = colors.pixel(i)
      if (j < 0) continue
      rr += data[j]; gg += data[j + 1]; bb += data[j + 2]
      strong++
      continue
    }
    if (i < 40 || i >= 1560 || i % 40 === 0 || i % 40 === 39) return false
    for (const q of [i - 1, i + 1, i - 40, i + 40]) {
      if (depth[q]) continue
      depth[q] = depth[i] + 1
      cells[end++] = q
    }
  }
  if (strong < 4 || strong < count * .45) return false
  const inside = Math.abs(r - rr / strong) + Math.abs(g - gg / strong) + Math.abs(b - bb / strong)
  const outside = Math.abs(r - colors.r) + Math.abs(g - colors.g) + Math.abs(b - colors.b)
  return inside <= 105 && inside + 12 < outside && (strong >= count * .60 || inside * 3 < outside)
}

function fillInteriorHoles40(alpha, view, crop, rawSource, openings) {
  const seen = exterior40(alpha, rawSource, 150), queue = new Int16Array(1600)
  let tail, colors, weakExterior
  for (let i = 41; i < 1559; i++) {
    if (seen[i] || alpha[i] >= 150) continue
    tail = 0
    seen[i] = 1
    queue[tail++] = i
    for (let head = 0; head < tail; head++) {
      const p = queue[head], x = p % 40
      if (x && !seen[p - 1] && alpha[p - 1] < 150) { seen[p - 1] = 1; queue[tail++] = p - 1 }
      if (x < 39 && !seen[p + 1] && alpha[p + 1] < 150) { seen[p + 1] = 1; queue[tail++] = p + 1 }
      if (p >= 40 && !seen[p - 40] && alpha[p - 40] < 150) { seen[p - 40] = 1; queue[tail++] = p - 40 }
      if (p < 1560 && !seen[p + 40] && alpha[p + 40] < 150) { seen[p + 40] = 1; queue[tail++] = p + 40 }
    }
    if (tail > 220) continue
    const compare = view && tail >= 4
    if (compare && !colors) colors = holeColors(view, crop)
    let rim = 0, strong = 0, count = 0, samples = 0
    let r = 0, g = 0, b = 0, rr = 0, rg = 0, rb = 0
    for (let k = 0; k < tail; k++) {
      const p = queue[k]
      if (compare) {
        const j = colors.pixel(p)
        if (j >= 0) { r += view.data[j]; g += view.data[j + 1]; b += view.data[j + 2]; count++ }
      }
      for (const q of [p - 1, p + 1, p - 40, p + 40]) {
        if (alpha[q] < 150) continue
        rim++
        if (alpha[q] >= 175) strong++
        if (compare) {
          const j = colors.pixel(q)
          if (j >= 0) { rr += view.data[j]; rg += view.data[j + 1]; rb += view.data[j + 2]; samples++ }
        }
      }
    }
    if (!rim) continue
    if (count && samples) {
      r /= count; g /= count; b /= count
      const outside = Math.abs(r - colors.r) + Math.abs(g - colors.g) + Math.abs(b - colors.b)
      const inside = Math.abs(r - rr / samples) + Math.abs(g - rg / samples) + Math.abs(b - rb / samples)
      let weakCells = 0
      if (rawSource) for (let k = 0; k < tail; k++) if (rawSource[queue[k]] >= 76 && rawSource[queue[k]] < 108) weakCells++
      const weakHole = weakCells > 0
      if ((outside < 72 && outside + 24 < inside) ||
          (weakHole && tail <= 16 && strong >= rim * .75 && inside > 180 && outside < inside)) {
        for (let k = 0; k < tail; k++) {
          const p = queue[k]
          if (rawSource && rawSource[p] >= 76 && rawSource[p] < 108) alpha[p] = 0
          if (openings) openings.push(p)
        }
        continue
      }
    }
    if (tail > 16 && strong < rim * .55) continue
    if (tail >= 4 && tail <= 16 && strong < rim * .30) {
      if (!count || !samples) continue
      if (!weakExterior) weakExterior = exterior40(alpha, rawSource, 175)
      if (weakExterior[i] || !secondRing40(queue, tail, alpha, rawSource, colors, view.data, r, g, b)) continue
    }
    for (let k = 0; k < tail; k++) alpha[queue[k]] = 255
  }
  return alpha
}

// Three consecutive cross-sections through this cell, each at most two
// cells wide. Check both directions so the joint and the tip also qualify.
function thinRun40(raw, x, y, dx, dy) {
  const present = (x, y) => x >= 0 && x < 40 && y >= 0 && y < 40 && raw[y * 40 + x] >= 108
  let run = 0
  for (let k = -2; k <= 2; k++) {
    const u = x + k * dx, v = y + k * dy
    if (!present(u, v)) { run = 0; continue }
    const left = present(u - dy, v + dx), right = present(u + dy, v - dx)
    if ((left && right) || (left && present(u - 2 * dy, v + 2 * dx)) ||
        (right && present(u + 2 * dy, v - 2 * dx))) run = 0
    else if (++run >= 3) return true
  }
  return false
}

// Only an exterior-connected, broad weak band is eligible. A pale rod, a
// high-confidence dark object and the interior of a slice stay untouched.
function suppressWeakEdges40(alpha, raw, view, crop) {
  const outside = exterior40(alpha, raw, 161)
  let colors
  const data = view.data
  for (let i = 0; i < 1600; i++) {
    if (!outside[i] || raw[i] < 108 || raw[i] > 160 || !alpha[i]) continue
    if (!colors) colors = holeColors(view, crop)
    const p = colors.pixel(i)
    if (p < 0) continue
    const x = i % 40, y = (i / 40) | 0
    let count = 0, wide = 0, sr = 0, sg = 0, sb = 0
    for (let yy = Math.max(0, y - 3); yy <= Math.min(39, y + 3); yy++) {
      for (let xx = Math.max(0, x - 3); xx <= Math.min(39, x + 3); xx++) {
        const q = yy * 40 + xx
        if (raw[q] >= 108 && Math.abs(xx - x) <= 1 && Math.abs(yy - y) <= 1) wide++
        if (raw[q] < 185 || !alpha[q]) continue
        const j = colors.pixel(q)
        if (j < 0) continue
        sr += data[j]; sg += data[j + 1]; sb += data[j + 2]; count++
      }
    }
    if (!count || wide < 5 || thinRun40(raw, x, y, 1, 0) || thinRun40(raw, x, y, 0, 1) ||
        thinRun40(raw, x, y, 1, 1) || thinRun40(raw, x, y, 1, -1)) continue
    const r = data[p], g = data[p + 1], b = data[p + 2]
    const bg = Math.abs(r - colors.r) + Math.abs(g - colors.g) + Math.abs(b - colors.b)
    const fg = Math.abs(r - sr / count) + Math.abs(g - sg / count) + Math.abs(b - sb / count)
    const dark = colors.r + 2 * colors.g + colors.b - r - 2 * g - b
    const shade = Math.max(r, g, b) - Math.min(r, g, b) < 32 && dark > 52 && dark < 390
    if ((shade && fg > 82) || (fg > 104 && bg * 1.4 < fg)) alpha[i] = 64
  }
  return alpha
}

function usableIsolated(mask, rawMask) {
  const a = mask?.alpha || mask, raw = rawMask?.alpha || rawMask
  if (a?.length !== 1600 || raw?.length !== 1600) return false
  // A large real opening can also hide the center. Count its enclosure as
  // center support only, without painting over a handle or bagel opening.
  let support
  if (!matte.usable(raw)) {
    support = fillInteriorHoles40(a.slice())
    if (!matte.usable(raw, support)) return false
  }
  if (matte.usable(a, support)) return true
  let area = 0, solid = 0, center = 0
  const binary = new Uint8Array(1600)
  for (let i = 0; i < 1600; i++) {
    if (a[i] <= 128) continue
    area++
    binary[i] = 1
    if (a[i] < 180 || raw[i] < 180) continue
    solid++
    if (i % 40 >= 14 && i % 40 < 26 && i >= 560 && i < 1040) center++
  }
  if (area < 72 || area > 1510 || solid < 60 || center < 36) return false
  const main = components40(binary, a).comps[0]
  return main.area >= area * .70 && main.centerFrac >= .5 &&
    main.area >= .38 * (main.x1 - main.x0 + 1) * (main.y1 - main.y0 + 1)
}

const colorWeight = new Float32Array(766)
const smoothAlpha = new Uint8Array(256), spillWeight = new Float32Array(242)
const logit = new Float32Array(256)
for (let d = 0; d < colorWeight.length; d++) colorWeight[d] = Math.exp(-d * d / (2 * 63 * 63))
for (let i = 0; i < 256; i++) {
  logit[i] = Math.log((i + .5) / (255.5 - i))
  const t = Math.max(0, Math.min(1, (i - 76) / 104))
  smoothAlpha[i] = Math.round(255 * t * t * (3 - 2 * t))
  if (i < 242) spillWeight[i] = Math.pow(1 - i / 242, .75)
}

// Legacy callers have no network crop. Sample the four subcell centers,
// including white padding outside the preview, instead of one aliased pixel.
function previewRgb80({ width, height, data }, crop) {
  const [left, top, w, h] = crop || [0, 0, 1, 1]
  const rgb = new Float32Array(6400 * 3)
  for (let y = 0; y < 160; y++) {
    const sy = Math.floor((top + (y + .5) * h / 160) * height)
    for (let x = 0; x < 160; x++) {
      const sx = Math.floor((left + (x + .5) * w / 160) * width)
      const j = ((y >> 1) * 80 + (x >> 1)) * 3
      const p = (sy * width + sx) * 4
      const pad = sx < 0 || sx >= width || sy < 0 || sy >= height
      for (let c = 0; c < 3; c++) rgb[j + c] += (pad ? 255 : data[p + c]) * .25
    }
  }
  return rgb
}

// Only the raw quantized FPN logits and the original network RGB feed the
// OIHW head. Apply structural changes in probability space after inference.
function refineMask80(view, filledAlpha, crop, head, origAlpha, rgb80) {
  if (!head) return filledAlpha
  const source = origAlpha || filledAlpha
  const logits = new Float32Array(1600)
  for (let i = 0; i < 1600; i++) logits[i] = logit[source[i]]
  const up = a => matte.applyMaskSoft({ width: 80, height: 80 }, a, true)
  const base = up(logits)
  const origUp = origAlpha && up(origAlpha), filledUp = origAlpha && up(filledAlpha)
  const rgb = rgb80 || previewRgb80(view, crop)
  const plane = 82 * 82, input = new Float32Array(4 * plane)
  for (let y = 0; y < 80; y++) {
    for (let x = 0; x < 80; x++) {
      const i = (y + 1) * 82 + x + 1
      const p = y * 80 + x
      input[3 * plane + i] = base[p]
      const q = rgb.quarters ? rgb.quarters[p] : 42 // three packed zero offsets (10 10 10)
      for (let c = 0; c < 3; c++) {
        const mean = rgb[p * 3 + c] + (((q >> (2 * c)) & 3) - 2) * .25
        input[c * plane + i] = mean / 127.5 - 1
      }
    }
  }
  const { w1, s1, b1, w2, s2, b2 } = head
  const out = new Uint8Array(6400)
  for (let y = 0, i = 0; y < 80; y++) for (let x = 0; x < 80; x++, i++) {
    if (filledUp && filledUp[i] < 8) continue
    let delta = 0
    for (let k = 0; k < 8; k++) {
      let acc = 0
      for (let c = 0, j = y * 82 + x, a = k * 36; c < 4; c++, j += plane, a += 9) {
        acc += input[j] * w1[a] + input[j + 1] * w1[a + 1] + input[j + 2] * w1[a + 2] +
          input[j + 82] * w1[a + 3] + input[j + 83] * w1[a + 4] + input[j + 84] * w1[a + 5] +
          input[j + 164] * w1[a + 6] + input[j + 165] * w1[a + 7] + input[j + 166] * w1[a + 8]
      }
      delta += Math.max(0, acc * s1[k] + b1[k]) * w2[k]
    }
    const corrected = base[i] + Math.max(-3, Math.min(3, delta * s2[0] + b2[0]))
    const raw = Math.round(255 / (1 + Math.exp(-corrected)))
    out[i] = filledUp ? Math.max(0, Math.min(255, Math.round(raw + filledUp[i] - origUp[i]))) : raw
  }
  return out
}

// Joint bilateral filter on the uncertain band only. The guide is immutable
// RGB and every neighbor reads the original soft probabilities, never output.
function guideEdges({ width: w, height: h, data: px }, soft, flatWhite = false) {
  if (!soft || soft.length !== w * h) return false
  let solid = 0, clear = 0
  const step = 2 * w
  for (let y = 0, i = 0, p = 0; y < h; y++) {
    for (let x = 0; x < w; x++, i++, p += 4) {
      let a = soft[i]
      if (!flatWhite && x >= 2 && y >= 2 && x < w - 2 && y < h - 2 &&
          ((a > 20 && a < 236) || Math.abs(soft[i - 2] - soft[i + 2]) > 64 ||
           Math.abs(soft[i - step] - soft[i + step]) > 64)) {
        const r = px[p], g = px[p + 1], b = px[p + 2]
        let sum = 0, weights = 0
        for (let row = i - step; row <= i + step; row += step) {
          for (let j = row - 2; j <= row + 2; j += 2) {
            const q = j * 4
            const d = Math.abs(px[q] - r) + Math.abs(px[q + 1] - g) + Math.abs(px[q + 2] - b)
            const weight = colorWeight[d]
            sum += soft[j] * weight
            weights += weight
          }
        }
        a = (sum / weights + .5) | 0
      }
      const alpha = (smoothAlpha[a] * px[p + 3] / 255 + .5) | 0
      px[p + 3] = alpha
      if (!alpha) clear++
      else if (alpha > 192) solid++
    }
  }
  // A compact item in a portrait crop can occupy <4% of the full frame.
  return clear >= soft.length * .01 && solid >= Math.max(48, soft.length * .008)
}

function refineEdgesAndPolish(view) {
  const { width: w, height: h, data: px } = view
  const n = w * h
  const hist = new Uint32Array(256)
  let fgCount = 0, lSum = 0, lSq = 0
  let fgR = 0, fgG = 0, fgB = 0, bgR = 0, bgG = 0, bgB = 0, bgCount = 0
  for (let i = 0, p = 0; i < n; i++, p += 4) {
    const a = px[p + 3]
    if (a >= 216) {
      const r = px[p], g = px[p + 1], b = px[p + 2]
      const l = (r * 77 + g * 150 + b * 29) >> 8
      hist[l]++
      lSum += l
      lSq += l * l
      fgR += r; fgG += g; fgB += b
      fgCount++
    } else if (a === 0) {
      bgR += px[p]; bgG += px[p + 1]; bgB += px[p + 2]
      bgCount++
    }
  }
  if (fgCount < 64) return false
  fgR /= fgCount; fgG /= fgCount; fgB /= fgCount
  if (bgCount > 32) { bgR /= bgCount; bgG /= bgCount; bgB /= bgCount }

  const rad = 3
  for (let y = 0; y < h; y++) {
    const y0 = y > rad ? y - rad : 0, y1 = y + rad < h ? y + rad : h - 1
    for (let x = 0; x < w; x++) {
      const p = (y * w + x) * 4
      const a = px[p + 3]
      if (a === 0) { px[p] = px[p + 1] = px[p + 2] = 0; continue }
      if (a >= 242) continue
      let sr = 0, sg = 0, sb = 0, cnt = 0
      for (let ny = y0; ny <= y1; ny += 2) {
        const row = ny * w
        for (let nx = x > rad ? x - rad : 0, ex = x + rad < w ? x + rad : w - 1; nx <= ex; nx += 2) {
          const np = (row + nx) * 4
          if (px[np + 3] >= 232) {
            sr += px[np]; sg += px[np + 1]; sb += px[np + 2]; cnt++
          }
        }
      }
      if (cnt > 0) {
        const weight = spillWeight[a]
        const inv = 1 - weight
        px[p] = (px[p] * inv + (sr / cnt) * weight + .5) | 0
        px[p + 1] = (px[p + 1] * inv + (sg / cnt) * weight + .5) | 0
        px[p + 2] = (px[p + 2] * inv + (sb / cnt) * weight + .5) | 0
      } else if (bgCount > 32) {
        const dBg = Math.abs(px[p] - bgR) + Math.abs(px[p + 1] - bgG) + Math.abs(px[p + 2] - bgB)
        const dFg = Math.abs(px[p] - fgR) + Math.abs(px[p + 1] - fgG) + Math.abs(px[p + 2] - fgB)
        if (a < 120 && dBg * 1.45 < dFg) { px[p] = px[p + 1] = px[p + 2] = px[p + 3] = 0 }
      }
    }
  }

  const meanL = lSum / fgCount
  const stdL = Math.sqrt(Math.max(0, lSq / fgCount - meanL * meanL))
  if (stdL < 7) return false
  let acc = 0, p50 = meanL
  const half = fgCount >> 1
  for (let v = 0; v < 256; v++) {
    acc += hist[v]
    if (acc >= half) { p50 = v; break }
  }
  if (p50 >= 172) return true
  let gamma, lift
  if (p50 < 66) {
    gamma = .90
    lift = .022
  } else {
    const target = Math.min(176, p50 + .55 * (168 - p50))
    gamma = Math.max(.75, Math.min(.98, Math.log(target / 255) / Math.log(Math.max(p50, 20) / 255)))
    lift = Math.max(.015, Math.min(.07, (145 - p50) / 900))
  }
  const lut = new Uint8Array(256)
  for (let v = 0; v < 256; v++) {
    const x = v / 255
    let y = Math.pow(x, gamma)
    y += lift * (1 - y) * (1 - y) * Math.min(1, y * 6)
    if (y > .86) {
      const hi = y - .86
      y = .86 + hi / (1 + hi * 2.2)
    }
    lut[v] = Math.max(0, Math.min(255, (y * 255 + .5) | 0))
  }
  for (let i = 0, p = 0; i < n; i++, p += 4) {
    if (px[p + 3] === 0) continue
    px[p] = lut[px[p]]
    px[p + 1] = lut[px[p + 1]]
    px[p + 2] = lut[px[p + 2]]
  }
  return true
}

// Eight-connected scanline flood. Score the visible silhouette against
// original (never filled or boosted) model cells in the same crop.
function cleanTopology(view, mask) {
  const { width: w, height: h, data } = view
  const raw = mask.alpha || mask
  const [left, top, mw, mh] = mask.crop || [0, 0, 1, 1]
  const n = w * h, labels = new Uint16Array(n)
  const queue = n < 65536 ? new Uint16Array(n + h) : new Uint32Array(n + h)
  const cols = new Int16Array(w), rows = new Int16Array(h)
  for (let x = 0; x < w; x++) cols[x] = Math.floor(((x + .5) / w - left) * 40 / mw)
  for (let y = 0; y < h; y++) rows[y] = Math.floor(((y + .5) / h - top) * 40 / mh) * 40
  const parts = []
  let primary, part, tail
  function run(i, y) {
    const row = y * w, end = row + w
    while (i > row && data[4 * i - 1] >= 96) i--
    const start = i
    const modelRow = rows[y]
    do {
      labels[i] = part.id
      const x = cols[i - row]
      if (x >= 0 && x < 40 && modelRow >= 0 && modelRow < 1600) {
        const cell = modelRow + x
        part.center += CW40[cell]
        if (raw[cell] >= 192) part.core++
        if (raw[cell] >= 76) part.support++
      }
      i++
    } while (i < end && data[i * 4 + 3] >= 96)
    part.area += i - start
    part.x0 = Math.min(part.x0, start - row)
    part.x1 = Math.max(part.x1, i - row - 1)
    part.y0 = Math.min(part.y0, y)
    part.y1 = Math.max(part.y1, y)
    queue[tail++] = start
    queue[tail++] = i
    return i
  }
  for (let i = 0; i < n; i++) {
    if (labels[i] || data[4 * i + 3] < 96) continue
    part = { id: parts.length + 1, area: 0, center: 0, core: 0, support: 0, x0: w, y0: h, x1: 0, y1: 0 }
    parts.push(part)
    tail = 0
    run(i, (i / w) | 0)
    for (let head = 0; head < tail;) {
      const start = queue[head++], end = queue[head++], y = (start / w) | 0
      const lo = Math.max(y * w, start - 1), hi = Math.min((y + 1) * w, end + 1)
      for (let dy = -1; dy <= 1; dy += 2) {
        if (y + dy < 0 || y + dy >= h) continue
        for (let j = lo + dy * w; j < hi + dy * w; j++) {
          if (!labels[j] && data[4 * j + 3] >= 96) j = run(j, y + dy) - 1
        }
      }
    }
    part.score = (.15 * part.area + part.center) * (.25 + part.core / part.area)
    if (!primary || part.score > primary.score) primary = part
  }
  if (!primary) return false
  const keep = new Uint8Array(parts.length + 1)
  keep[primary.id] = 1
  const cell = Math.max(1, Math.min(mw * w, mh * h) / 40)
  function nearPrimary(c, radius) {
    // Overlapping bounding boxes can still be far apart on a curved edge.
    for (let y = c.y0; y <= c.y1; y++) for (let x = c.x0; x <= c.x1; x++) {
      if (labels[y * w + x] !== c.id) continue
      const lo = Math.max(0, x - radius), hi = Math.min(w - 1, x + radius)
      for (let yy = Math.max(0, y - radius); yy <= Math.min(h - 1, y + radius); yy++) {
        for (let j = yy * w + lo; j <= yy * w + hi; j++) if (labels[j] === primary.id) return true
      }
    }
    return false
  }
  for (const c of parts) {
    if (c === primary || c.x0 <= 1 || c.y0 <= 1 || c.x1 >= w - 2 || c.y1 >= h - 2) continue
    const gap = gap40(c, primary)
    const paired = c.area >= primary.area * .30 && c.core >= .25 * c.area && gap <= 4 * cell
    const length = Math.max(c.x1 - c.x0, c.y1 - c.y0) + 1
    const thin = length >= 2 * cell && c.area <= length * Math.min(1.5 * cell, length * .35) &&
      c.support >= c.area * .6
    if (paired || (gap <= 1.6 * cell && c.area >= Math.max(4, cell) && (c.core >= c.area * .08 || thin) &&
        nearPrimary(c, Math.ceil(1.6 * cell)))) keep[c.id] = 1
  }
  // Propagate the nearest component through antialiasing only. This also
  // removes soft-only specks and prevents discarded islands tinting the rim.
  tail = 0
  let softCount = 0
  for (let i = 0; i < n; i++) {
    if (labels[i] || !data[4 * i + 3]) continue
    softCount++
    const x = i % w
    const id = (x && labels[i - 1]) || (x < w - 1 && labels[i + 1]) || labels[i - w] || labels[i + w]
    if (id) queue[tail++] = i
  }
  for (let k = 0; k < tail; k++) {
    const i = queue[k], x = i % w
    labels[i] = (x && labels[i - 1]) || (x < w - 1 && labels[i + 1]) || labels[i - w] || labels[i + w]
  }
  function expand(i, id) {
    if (!labels[i] && data[i * 4 + 3]) { labels[i] = id; queue[tail++] = i }
  }
  for (let head = 0; head < tail; head++) {
    const i = queue[head], x = i % w
    if (x) expand(i - 1, labels[i])
    if (x < w - 1) expand(i + 1, labels[i])
    expand(i - w, labels[i])
    expand(i + w, labels[i])
  }
  if (parts.length === 1 && softCount === tail) return true
  for (let i = 0; i < n; i++) {
    if (!keep[labels[i]] && data[i * 4 + 3]) data.fill(0, i * 4, i * 4 + 4)
  }
  return true
}

// Only close tiny four-connected cavities with a solid enclosing rim. The
// work list is bounded, so large openings and exterior channels stay open.
function repairPinholes(data, w, h, limit, openings) {
  const seen = new Uint32Array(w * h), queue = new Uint32Array(limit + 1)
  const offsets = [-1, 1, -w, w]
  for (let i = w + 1; i < w * (h - 1) - 1; i++) {
    if (data[i * 4 + 3] >= 180 || seen[i] || data[i * 4 - 1] < 180 || data[(i - w) * 4 + 3] < 180) continue
    let tail = 1, r = 0, g = 0, b = 0, count = 0, solid = 0
    seen[i] = i
    queue[0] = i
    for (let head = 0; head < tail && tail <= limit; head++) {
      const p = queue[head]
      if (openings?.[p] || p < w || p >= w * (h - 1) || p % w === 0 || p % w === w - 1) { tail = limit + 1; break }
      for (const off of offsets) {
        const j = p + off, q = j * 4
        if (data[q + 3] >= 180) {
          count++
          if (data[q + 3] >= 210) solid++
          r += data[q]; g += data[q + 1]; b += data[q + 2]
        } else if (!seen[j]) {
          seen[j] = i
          queue[tail++] = j
          if (tail > limit) break
        } else if (seen[j] !== i) { tail = limit + 1; break }
      }
    }
    if (tail > limit || !count || solid < count * .6) continue
    for (let k = 0; k < tail; k++) {
      const p = queue[k] * 4
      data[p] = r / count; data[p + 1] = g / count; data[p + 2] = b / count; data[p + 3] = 255
    }
  }
}

// Two-pass Chamfer (10/14) shared by the white rim and both warm shadows.
function addDieCutBorder(view, borderPx = 6, holes, crop) {
  const { width: w, height: h, data: src } = view
  const spread = Math.max(4, Math.round(borderPx * .85))
  const offset = Math.max(2, Math.round(borderPx * .35))
  const pad = Math.max(borderPx + spread + offset + 2, 10)
  let x0 = w, y0 = h, x1 = -1, y1 = -1
  for (let y = 0; y < h; y++) {
    const row = y * w
    for (let x = 0; x < w; x++) {
      if (src[(row + x) * 4 + 3] >= 96) {
        if (x < x0) x0 = x
        if (x > x1) x1 = x
        if (y < y0) y0 = y
        if (y > y1) y1 = y
      }
    }
  }
  if (x1 < x0 || y1 < y0) return view
  const cw = x1 - x0 + 1, ch = y1 - y0 + 1
  const outW = cw + pad * 2, outH = ch + pad * 2
  const n = outW * outH
  const out = new Uint8ClampedArray(n * 4)
  const dist = new Uint16Array(n)
  const INF = 60000
  dist.fill(INF)

  for (let y = 0; y < ch; y++) {
    const sRow = (y0 + y) * w + x0
    const dRow = (y + pad) * outW + pad
    for (let x = 0; x < cw; x++) {
      const sp = (sRow + x) * 4
      const dp = (dRow + x) * 4
      const a = src[sp + 3]
      if (a > 0) {
        out[dp] = src[sp]
        out[dp + 1] = src[sp + 1]
        out[dp + 2] = src[sp + 2]
        out[dp + 3] = a
      }
    }
  }

  // A full-width outer rim would paint over real 2x2 openings. Restrict
  // the inner rim only where the source RGB matched the exterior.
  let openings
  if (holes?.length) {
    openings = new Uint8Array(n)
    const [left, top, mw, mh] = crop || [0, 0, 1, 1]
    for (const cell of holes) {
      const x = cell % 40, y = (cell / 40) | 0
      const start = Math.max(0, Math.round((left + x * mw / 40) * w) - x0 + pad)
      const end = Math.min(outW, Math.round((left + (x + 1) * mw / 40) * w) - x0 + pad)
      const first = Math.max(0, Math.round((top + y * mh / 40) * h) - y0 + pad)
      const last = Math.min(outH, Math.round((top + (y + 1) * mh / 40) * h) - y0 + pad)
      if (start < end) for (let row = first; row < last; row++) openings.fill(1, row * outW + start, row * outW + end)
    }
  }
  repairPinholes(out, outW, outH, Math.max(1, Math.round((Math.max(w, h) / 40) ** 2 * .65)), openings)
  for (let i = 0; i < n; i++) if (out[i * 4 + 3] >= 96) dist[i] = 0

  // Forward Chamfer pass (ortho=10, diag=14)
  for (let y = 0; y < outH; y++) {
    const row = y * outW
    for (let x = 0; x < outW; x++) {
      const i = row + x
      let d = dist[i]
      if (d === 0) continue
      if (x > 0 && dist[i - 1] + 10 < d) d = dist[i - 1] + 10
      if (y > 0) {
        const up = i - outW
        if (dist[up] + 10 < d) d = dist[up] + 10
        if (x > 0 && dist[up - 1] + 14 < d) d = dist[up - 1] + 14
        if (x + 1 < outW && dist[up + 1] + 14 < d) d = dist[up + 1] + 14
      }
      dist[i] = d
    }
  }
  // Backward Chamfer pass
  for (let y = outH - 1; y >= 0; y--) {
    const row = y * outW
    for (let x = outW - 1; x >= 0; x--) {
      const i = row + x
      let d = dist[i]
      if (d === 0) continue
      if (x + 1 < outW && dist[i + 1] + 10 < d) d = dist[i + 1] + 10
      if (y + 1 < outH) {
        const dn = i + outW
        if (dist[dn] + 10 < d) d = dist[dn] + 10
        if (x > 0 && dist[dn - 1] + 14 < d) d = dist[dn - 1] + 14
        if (x + 1 < outW && dist[dn + 1] + 14 < d) d = dist[dn + 1] + 14
      }
      dist[i] = d
    }
  }

  const bw10 = borderPx * 10
  const maxD = bw10 + 9
  const spread10 = spread * 10
  const shiftIdx = offset * outW, contactShift = Math.ceil(offset / 2) * outW
  for (let i = 0, p = 0; i < n; i++, p += 4) {
    const fa = out[p + 3]
    if (fa === 255) continue
    const d = dist[i]
    let ba = 0
    if (openings?.[i]) {
      ba = d === 0 ? 255 : d <= 10 ? 110 : 0
    } else if (d <= bw10 - 8) {
      ba = 255
    } else if (d <= maxD) {
      const t = Math.max(0, Math.min(1, (bw10 + 9 - d) / 17))
      ba = (255 * t * t * (3 - 2 * t) + .5) | 0
    }
    let sa = 0
    if (ba < 255 && i >= shiftIdx && !openings?.[i]) {
      const contact = Math.max(0, 1 - Math.max(0, dist[i - contactShift] - bw10) / (spread10 * .60))
      const ambient = Math.max(0, 1 - Math.max(0, dist[i - shiftIdx] - bw10) / (spread10 + 12))
      sa = (32 * contact * contact + 22 * ambient * ambient + .5) | 0
    }
    if (!fa && !ba && !sa) {
      out[p] = out[p + 1] = out[p + 2] = out[p + 3] = 0
      continue
    }
    if (!fa && !sa) {
      out[p] = out[p + 1] = out[p + 2] = 255
      out[p + 3] = ba
      continue
    }
    if (!fa && !ba) {
      out[p] = 84
      out[p + 1] = 56
      out[p + 2] = 35
      out[p + 3] = sa
      continue
    }
    // Straight-alpha source-over: warm shadow -> pure white rim -> decontaminated foreground
    const af = fa / 255, ab = ba / 255, asRaw = sa / 255
    const wWhite = ab * (1 - af)
    const wShade = asRaw * (1 - ab) * (1 - af)
    const ao = af + wWhite + wShade
    if (ao <= 0) {
      out[p] = out[p + 1] = out[p + 2] = out[p + 3] = 0
      continue
    }
    out[p] = Math.round((out[p] * af + 255 * wWhite + 84 * wShade) / ao)
    out[p + 1] = Math.round((out[p + 1] * af + 255 * wWhite + 56 * wShade) / ao)
    out[p + 2] = Math.round((out[p + 2] * af + 255 * wWhite + 35 * wShade) / ao)
    out[p + 3] = Math.round(ao * 255)
  }
  return { width: outW, height: outH, data: out }
}

function encodePng({ width, height, data }) {
  const canvas = wx.createOffscreenCanvas({ type: '2d', width, height })
  const ctx = canvas.getContext('2d')
  const image = ctx.createImageData ? ctx.createImageData(width, height) : ctx.getImageData(0, 0, width, height)
  image.data.set(data)
  ctx.putImageData(image, 0, 0)
  const url = canvas.toDataURL('image/png')
  return url?.startsWith('data:image/png;base64,iVBORw0KGgo') && url.length <= 192000 ? url : ''
}

function render(frame, mask) {
  if (!mask) return matte.preview(frame, mask)
  try {
    const cleanMask = isolateMask40(mask)
    if (!usableIsolated(cleanMask, mask)) return matte.rejectPreview(frame, mask)
    // Single-pass 240px sticker fits <192KB on the first try 99.9% of the time (saves wasted 288->224 retry!)
    for (const side of [240, 192]) {
      const view = matte.sampleBilinear(frame, side)
      if (!view) return matte.rejectPreview(frame, mask)
      const flatWhite = view.data.every((channel, index) => index % 4 === 3 || channel === 255)
      const rawAlpha = cleanMask.alpha || cleanMask
      const origAlpha = mask.alpha || mask
      const holes = []
      const filledAlpha = fillInteriorHoles40(rawAlpha.slice(), view, cleanMask.crop, origAlpha, holes)
      suppressWeakEdges40(filledAlpha, origAlpha, view, cleanMask.crop)
      const inputs = require('./foodnet').matte80InputsFor(origAlpha)
      const refined = refineMask80(view, filledAlpha, cleanMask.crop, inputs?.head, origAlpha, inputs?.rgb80)
      const filledMask = cleanMask.crop ? { alpha: refined, crop: cleanMask.crop } : refined
      const soft = matte.applyMaskSoft(view, filledMask)
      if (!soft || !guideEdges(view, soft, flatWhite)) return matte.rejectPreview(frame, mask)
      refineEdgesAndPolish(view)
      if (!cleanTopology(view, mask)) return matte.rejectPreview(frame, mask)
      const stickerView = flatWhite ? view : addDieCutBorder(view, Math.max(5, Math.round(side * 0.025)), holes, cleanMask.crop)
      const url = encodePng(stickerView)
      if (url) {
        if (stickerView !== view) markStickerShadow(url)
        return url
      }
    }
    return matte.rejectPreview(frame, mask)
  } catch (_) {
    return matte.rejectPreview(frame, mask)
  }
}

module.exports = {
  render, isolateMask40, detachNeck40, fillInteriorHoles40, usableIsolated, guideEdges,
  refineEdgesAndPolish, addDieCutBorder, cleanTopology, suppressWeakEdges40, refineMask80
}
