// Isolate on the model grid, then check the actual contour after RGB guidance.
// The cached network mask stays immutable.
const matte = require('../utils/frame-matte')
const { markStickerShadow } = require('../utils/camera-preview')
let _foodnet
const getFoodnet = () => _foodnet || (_foodnet = require('./foodnet'))

// Reusable synchronous scratch buffers (never returned to callers).
const _q40A = new Int16Array(6400), _q40B = new Int16Array(6400), _q40C = new Int16Array(6400)
const _u8A = new Uint8Array(6400), _u8B = new Uint8Array(6400)
const _r80Logits = new Float32Array(1600), _r80Base = new Float32Array(6400), _r80Row = new Float32Array(40)
const _r80OrigUp = new Float32Array(6400), _r80FilledUp = new Float32Array(6400)
const _r80InR = new Float32Array(82 * 82), _r80InG = new Float32Array(82 * 82)
const _r80InB = new Float32Array(82 * 82), _r80InM = new Float32Array(82 * 82)
const _r80Acc = new Float64Array(6400), _r80Delta = new Float64Array(6400)
const _headCache = new WeakMap()
const _hist = new Uint32Array(256), _lut = new Uint8Array(256)
let _gfCap = 0, _gfLastN = 0, _gfBuf = null, _gfPlanes = null, _gfCoeff = null
let _bmTmp = new Float32Array(6400), _bmSums = new Float32Array(80)
let _gx0 = new Int32Array(81)
let _geCols = new Uint8Array(256), _geW = new Float32Array(256)
let _geRowR = new Float32Array(80), _geRowG = new Float32Array(80), _geRowB = new Float32Array(80), _geRowP = new Float32Array(80)
let _ctLabels = new Uint16Array(57600), _ctQueue = new Uint32Array(58000)
let _ctCols = new Int16Array(256), _ctRows = new Int16Array(256)
let _dcDist = new Uint16Array(80000), _dcCore = new Uint8Array(80000), _dcTmp = new Uint8Array(80000)
let _dcOpen = new Uint8Array(80000), _dcSeen = new Uint32Array(80000), _dcPinQ = new Uint32Array(64)
let _pinStamp = 1

function ensureGf(n, gw) {
  if (n > _gfCap) {
    _gfCap = n
    _gfBuf = new Float32Array(13 * n)
    _gfLastN = 0
  }
  if (n !== _gfLastN) {
    _gfLastN = n
    _gfPlanes = Array.from({ length: 13 }, (_, k) => _gfBuf.subarray(k * n, (k + 1) * n))
    _gfCoeff = _gfPlanes.slice(0, 4)
  }
  if (n > _bmTmp.length) _bmTmp = new Float32Array(n)
  if (gw > _bmSums.length) {
    _bmSums = new Float32Array(gw)
    _geRowR = new Float32Array(gw)
    _geRowG = new Float32Array(gw)
    _geRowB = new Float32Array(gw)
    _geRowP = new Float32Array(gw)
  }
  if (gw + 1 > _gx0.length) _gx0 = new Int32Array(gw + 1)
  return { planes: _gfPlanes, coeff: _gfCoeff }
}

// Keep the legacy 40px helpers usable with either model grid.
function centerWeights(side) {
  const weights = new Float32Array(side * side)
  for (let y = 0; y < side; y++) for (let x = 0; x < side; x++) {
    const dx = (x + .5) * 2 / side - 1, dy = (y + .5) * 2 / side - 1
    weights[y * side + x] = Math.exp(-(dx * dx + dy * dy) / (2 * .56 * .56))
  }
  return weights
}
const CW40 = centerWeights(40), CW80 = centerWeights(80)

function components40(binary, raw) {
  const n = binary.length, side = Math.sqrt(n), scale = side / 40, weights = side === 80 ? CW80 : CW40
  const labels = new Int16Array(n)
  const queue = _q40A
  const comps = []
  const inLo = 8 * scale, inHi = 32 * scale, bLo = 2 * scale, bHi = side - 2 * scale
  let nextId = 0
  for (let i = 0; i < n; i++) {
    if (!binary[i] || labels[i]) continue
    const id = ++nextId
    let head = 0, tail = 0, area = 0, cwSum = 0, aSum = 0, inner = 0, border = 0
    let x0 = side, y0 = side, x1 = -1, y1 = -1
    labels[i] = id
    queue[tail++] = i
    while (head < tail) {
      const p = queue[head++]
      const x = p % side, y = (p / side) | 0
      area++
      cwSum += weights[p]
      aSum += raw[p]
      if (x >= inLo && x < inHi && y >= inLo && y < inHi) inner++
      if (x < bLo || x >= bHi || y < bLo || y >= bHi) border++
      if (x < x0) x0 = x
      if (x > x1) x1 = x
      if (y < y0) y0 = y
      if (y > y1) y1 = y
      const yMin = y > 0 ? y - 1 : 0, yMax = y + 1 < side ? y + 1 : side - 1
      const xMin = x > 0 ? x - 1 : 0, xMax = x + 1 < side ? x + 1 : side - 1
      for (let ny = yMin; ny <= yMax; ny++) {
        const row = ny * side
        for (let nx = xMin; nx <= xMax; nx++) {
          const np = row + nx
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
function detachNeck40(binary, raw, view, crop, sharedColors) {
  const n = binary.length, side = Math.sqrt(n), scale = side / 40
  const eroded = _u8A.subarray(0, n)
  eroded.fill(0)
  for (let y = 1; y < side - 1; y++) {
    const end = y * side + side - 1
    for (let i = y * side + 1; i < end; i++) {
      if (raw[i] >= 144 && binary[i] && binary[i - 1] && binary[i + 1] &&
          binary[i - side - 1] && binary[i - side] && binary[i - side + 1] &&
          binary[i + side - 1] && binary[i + side] && binary[i + side + 1]) eroded[i] = 1
    }
  }
  const { labels, comps } = components40(eroded, raw)
  if (comps.length < 2) return binary
  const primary = comps[0]
  const drop = new Uint8Array(comps.length + 1)
  let split = false
  for (let k = 1; k < comps.length; k++) {
    const c = comps[k]
    if (c.area < 6 * scale * scale) continue
    const edge = c.x0 <= 1 || c.y0 <= 1 || c.x1 >= side - 2 || c.y1 >= side - 2
    const offset = Math.max(Math.abs(c.x0 + c.x1 - (side - 1)), Math.abs(c.y0 + c.y1 - (side - 1))) / 2
    if (!edge && (paired(c, primary) || (c.centerFrac >= .30 && offset < 10 * scale))) continue
    if (edge || c.centerFrac < .30 || offset >= 11 * scale) {
      drop[c.id] = 1
      split = true
    }
  }
  if (!split) return binary
  const queue = _q40C
  let tail = 0
  // A narrow handle can connect two solid cores. Follow a continuous
  // foreground-coloured path through the neck before dropping either end.
  if (view) {
    const colors = sharedColors || holeColors(view, crop, side), data = view.data
    const seen = _u8B.subarray(0, n)
    seen.fill(0)
    for (let i = 0; i < n; i++) if (labels[i] === primary.id) {
      seen[i] = 1
      queue[tail++] = i
    }
    for (let head = 0; head < tail; head++) {
      const i = queue[head], x = i % side, y = (i / side) | 0, p = colors.pixel(i)
      if (p < 0) continue
      const dy0 = y > 0 ? -side : 0, dy1 = y + 1 < side ? side : 0
      const dx0 = x ? -1 : 0, dx1 = x < side - 1 ? 1 : 0
      for (let dy = dy0; dy <= dy1; dy += side) {
        for (let dx = dx0; dx <= dx1; dx++) {
          const j = i + dy + dx
          if (!binary[j] || seen[j]) continue
          const q = colors.pixel(j)
          if (q < 0) continue
          const d = Math.abs(data[p] - data[q]) + Math.abs(data[p + 1] - data[q + 1]) + Math.abs(data[p + 2] - data[q + 2])
          const bg = Math.abs(data[q] - colors.r) + Math.abs(data[q + 1] - colors.g) + Math.abs(data[q + 2] - colors.b)
          if (d > 68 || (bg < 24 && raw[j] < 186)) continue
          seen[j] = 1
          queue[tail++] = j
          if (labels[j] && bg >= 24) drop[labels[j]] = 0
        }
      }
    }
    tail = 0
  }
  for (let i = 0; i < n; i++) if (labels[i]) queue[tail++] = i
  for (let head = 0; head < tail; head++) {
    const p = queue[head], x = p % side, y = (p / side) | 0
    const dy0 = y > 0 ? -side : 0, dy1 = y + 1 < side ? side : 0
    const dx0 = x ? -1 : 0, dx1 = x < side - 1 ? 1 : 0
    for (let dy = dy0; dy <= dy1; dy += side) {
      for (let dx = dx0; dx <= dx1; dx++) {
        const q = p + dy + dx
        if (binary[q] && !labels[q]) {
          labels[q] = labels[p]
          queue[tail++] = q
        }
      }
    }
  }
  for (let i = 0; i < n; i++) if (drop[labels[i]]) binary[i] = 0
  return binary
}

function isolateMask40(mask, view, sharedColors) {
  const raw = mask?.alpha || mask
  if (raw?.length !== 1600 && raw?.length !== 6400) return mask
  const n = raw.length, side = Math.sqrt(n), scale = side / 40, cells = scale * scale
  const binary = new Uint8Array(n)
  for (let i = 0; i < n; i++) binary[i] = raw[i] >= 108 ? 1 : 0
  const { labels, comps } = components40(binary, raw)
  const out = new Uint8Array(n)
  const result = mask.crop ? { alpha: out, crop: mask.crop } : out
  if (!comps.length) return result
  const primary = comps[0], keep = new Uint8Array(comps.length + 1)
  keep[primary.id] = 1
  for (let k = 1; k < comps.length; k++) {
    const c = comps[k]
    if (c.scrap) continue
    const gap = gap40(c, primary)
    const fine = c.area <= Math.max(12 * cells, primary.area * .08) && c.area >= 2 && c.meanA >= .5
    if ((gap <= 3 * scale && paired(c, primary)) || (gap <= scale && fine)) keep[c.id] = 1
  }
  for (let i = 0; i < n; i++) binary[i] = keep[labels[i]]
  detachNeck40(binary, raw, view, mask.crop, sharedColors)

  // A soft fringe keeps the interpolated contour continuous. Follow weak
  // filaments beyond that fringe, but never cross a discarded core.
  const near = _u8A.subarray(0, n), weak = _u8B.subarray(0, n)
  near.fill(0)
  weak.fill(0)
  for (let y = 0, i = 0; y < side; y++) {
    const dy0 = y > 0 ? -side : 0, dy1 = y + 1 < side ? side : 0
    for (let x = 0; x < side; x++, i++) {
      if (!binary[i]) continue
      out[i] = raw[i]
      const dx0 = x ? -1 : 0, dx1 = x < side - 1 ? 1 : 0
      for (let dy = dy0; dy <= dy1; dy += side) {
        for (let dx = dx0; dx <= dx1; dx++) near[i + dy + dx] = 1
      }
    }
  }
  let hasWeak = false
  for (let i = 0; i < n; i++) {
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
    for (let y = 0, i = 0; y < side; y++) {
      const hasUp = y > 0, hasDn = y + 1 < side
      for (let x = 0; x < side; x++, i++) {
        if (!weak[i]) continue
        if (near[i] || (x && near[i - 1]) || (x < side - 1 && near[i + 1]) ||
            (hasUp && near[i - side]) || (hasDn && near[i + side])) {
          attached[faint.labels[i]] = 1
        }
        if ((x && labels[i - 1] && !binary[i - 1]) || (x < side - 1 && labels[i + 1] && !binary[i + 1]) ||
            (hasUp && labels[i - side] && !binary[i - side]) || (hasDn && labels[i + side] && !binary[i + side])) {
          rejected[faint.labels[i]] = 1
        }
      }
    }
    for (const c of faint.comps) {
      // A broad band is the model's uncertainty, not a handle. Boost only
      // small attached structures, never a weak bridge into rejected clutter.
      if (rejected[c.id] || c.scrap || c.area > Math.max(24 * cells, primary.area * .20) ||
          (Math.min(c.x1 - c.x0, c.y1 - c.y0) > 3 * scale && c.area > 24 * cells)) attached[c.id] = 0
    }
    for (let i = 0; i < n; i++) {
      if (outside[i] && attached[faint.labels[i]]) out[i] = 166
    }
  }
  return result
}

// Read only the cell centers needed for an enclosed hole. Landscape
// crops include padding, which must not count as black background.
function holeColors(view, crop, side = 40) {
  const { width, height, data } = view
  const [left, top, w, h] = crop || [0, 0, 1, 1]
  const xMap = new Int32Array(side), yMap = new Int32Array(side)
  const stride = width * 4
  for (let k = 0; k < side; k++) {
    const x = Math.floor((left + (k + .5) * w / side) * width)
    xMap[k] = x < 0 || x >= width ? -1 : x * 4
    const y = Math.floor((top + (k + .5) * h / side) * height)
    yMap[k] = y < 0 || y >= height ? -1 : y * stride
  }
  function pixel(i) {
    const rx = xMap[i % side], ry = yMap[(i / side) | 0]
    return rx < 0 || ry < 0 ? -1 : ry + rx
  }
  let r = 0, g = 0, b = 0, count = 0
  const botRow = (height - 1) * stride
  for (let i = 0; i < 40; i++) {
    const x4 = Math.floor((i + .5) * width / 40) * 4
    const yRow = Math.floor((i + .5) * height / 40) * stride
    const p0 = x4, p1 = botRow + x4, p2 = yRow, p3 = yRow + stride - 4
    r += data[p0] + data[p1] + data[p2] + data[p3]
    g += data[p0 + 1] + data[p1 + 1] + data[p2 + 1] + data[p3 + 1]
    b += data[p0 + 2] + data[p1 + 2] + data[p2 + 2] + data[p3 + 2]
    count += 4
  }
  return { pixel, xMap, yMap, r: r / count, g: g / count, b: b / count }
}

// Mutates only the owned isolated copy. Four-connected exterior background
// includes even a one-cell channel to any edge. Eight-connected foreground
// remains intact across diagonals.
function exterior40(alpha, rawSource, threshold) {
  const n = alpha.length, side = Math.sqrt(n)
  const seen = new Uint8Array(n), queue = _q40B
  let tail = 0
  if (rawSource) {
    for (let i = 0; i < side; i++) {
      let idx = i
      if (!seen[idx] && (alpha[idx] < threshold || rawSource[idx] < threshold)) { seen[idx] = 1; queue[tail++] = idx }
      idx = n - side + i
      if (!seen[idx] && (alpha[idx] < threshold || rawSource[idx] < threshold)) { seen[idx] = 1; queue[tail++] = idx }
      idx = side * i
      if (!seen[idx] && (alpha[idx] < threshold || rawSource[idx] < threshold)) { seen[idx] = 1; queue[tail++] = idx }
      idx = side * i + side - 1
      if (!seen[idx] && (alpha[idx] < threshold || rawSource[idx] < threshold)) { seen[idx] = 1; queue[tail++] = idx }
    }
    for (let head = 0; head < tail; head++) {
      const p = queue[head], x = p % side
      if (x && !seen[p - 1] && (alpha[p - 1] < threshold || rawSource[p - 1] < threshold)) { seen[p - 1] = 1; queue[tail++] = p - 1 }
      if (x < side - 1 && !seen[p + 1] && (alpha[p + 1] < threshold || rawSource[p + 1] < threshold)) { seen[p + 1] = 1; queue[tail++] = p + 1 }
      if (p >= side && !seen[p - side] && (alpha[p - side] < threshold || rawSource[p - side] < threshold)) { seen[p - side] = 1; queue[tail++] = p - side }
      if (p < n - side && !seen[p + side] && (alpha[p + side] < threshold || rawSource[p + side] < threshold)) { seen[p + side] = 1; queue[tail++] = p + side }
    }
  } else {
    for (let i = 0; i < side; i++) {
      let idx = i
      if (!seen[idx] && alpha[idx] < threshold) { seen[idx] = 1; queue[tail++] = idx }
      idx = n - side + i
      if (!seen[idx] && alpha[idx] < threshold) { seen[idx] = 1; queue[tail++] = idx }
      idx = side * i
      if (!seen[idx] && alpha[idx] < threshold) { seen[idx] = 1; queue[tail++] = idx }
      idx = side * i + side - 1
      if (!seen[idx] && alpha[idx] < threshold) { seen[idx] = 1; queue[tail++] = idx }
    }
    for (let head = 0; head < tail; head++) {
      const p = queue[head], x = p % side
      if (x && !seen[p - 1] && alpha[p - 1] < threshold) { seen[p - 1] = 1; queue[tail++] = p - 1 }
      if (x < side - 1 && !seen[p + 1] && alpha[p + 1] < threshold) { seen[p + 1] = 1; queue[tail++] = p + 1 }
      if (p >= side && !seen[p - side] && alpha[p - side] < threshold) { seen[p - side] = 1; queue[tail++] = p - side }
      if (p < n - side && !seen[p + side] && alpha[p + side] < threshold) { seen[p + side] = 1; queue[tail++] = p + side }
    }
  }
  return seen
}

// Count distinct cells at Manhattan distance two. A low-confidence ring
// alone is insufficient evidence to close an opening in a handle.
function secondRing40(queue, tail, alpha, raw, colors, data, r, g, b) {
  const n = alpha.length, side = Math.sqrt(n)
  const depth = _u8A.subarray(0, n)
  depth.fill(0)
  const cells = _q40A
  for (let k = 0; k < tail; k++) {
    const idx = queue[k]
    cells[k] = idx
    depth[idx] = 1
  }
  let end = tail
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
    if (i < side || i >= n - side || i % side === 0 || i % side === side - 1) return false
    const nextD = depth[i] + 1
    let q = i - 1
    if (!depth[q]) { depth[q] = nextD; cells[end++] = q }
    q = i + 1
    if (!depth[q]) { depth[q] = nextD; cells[end++] = q }
    q = i - side
    if (!depth[q]) { depth[q] = nextD; cells[end++] = q }
    q = i + side
    if (!depth[q]) { depth[q] = nextD; cells[end++] = q }
  }
  if (strong < 4 || strong < count * .45) return false
  const inside = Math.abs(r - rr / strong) + Math.abs(g - gg / strong) + Math.abs(b - bb / strong)
  const outside = Math.abs(r - colors.r) + Math.abs(g - colors.g) + Math.abs(b - colors.b)
  return inside <= 105 && inside + 12 < outside && (strong >= count * .60 || inside * 3 < outside)
}

function fillInteriorHoles40(alpha, view, crop, rawSource, openings, sharedColors) {
  const n = alpha.length, side = Math.sqrt(n), cells = n / 1600
  const seen = exterior40(alpha, rawSource, 150), queue = _q40C
  let tail, colors = sharedColors || null, weakExterior
  for (let i = side + 1; i < n - side - 1; i++) {
    if (seen[i] || alpha[i] >= 150) continue
    tail = 0
    seen[i] = 1
    queue[tail++] = i
    for (let head = 0; head < tail; head++) {
      const p = queue[head], x = p % side
      if (x && !seen[p - 1] && alpha[p - 1] < 150) { seen[p - 1] = 1; queue[tail++] = p - 1 }
      if (x < side - 1 && !seen[p + 1] && alpha[p + 1] < 150) { seen[p + 1] = 1; queue[tail++] = p + 1 }
      if (p >= side && !seen[p - side] && alpha[p - side] < 150) { seen[p - side] = 1; queue[tail++] = p - side }
      if (p < n - side && !seen[p + side] && alpha[p + side] < 150) { seen[p + side] = 1; queue[tail++] = p + side }
    }
    if (tail > 220 * cells) continue
    const compare = view && tail >= 4
    if (compare && !colors) colors = holeColors(view, crop, side)
    let rim = 0, strong = 0, count = 0, samples = 0
    let r = 0, g = 0, b = 0, rr = 0, rg = 0, rb = 0
    for (let k = 0; k < tail; k++) {
      const p = queue[k]
      if (compare) {
        const j = colors.pixel(p)
        if (j >= 0) { r += view.data[j]; g += view.data[j + 1]; b += view.data[j + 2]; count++ }
      }
      for (let d = 0; d < 4; d++) {
        const q = d === 0 ? p - 1 : d === 1 ? p + 1 : d === 2 ? p - side : p + side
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
      if ((outside < 72 && outside + 24 < inside) || (inside > 105 && outside * 1.6 < inside) ||
          (weakHole && tail <= 16 * cells && strong >= rim * .75 && inside > 180 && outside < inside)) {
        for (let k = 0; k < tail; k++) {
          const p = queue[k]
          if (rawSource && rawSource[p] >= 76 && rawSource[p] < 108) alpha[p] = 0
          if (openings) openings.push(p)
        }
        continue
      }
    }
    if (tail >= 4 && strong < rim * (tail > 16 * cells ? .55 : .30)) {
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
function thinRun40(raw, side, x, y, dx, dy) {
  let run = 0
  for (let k = -2; k <= 2; k++) {
    const u = x + k * dx, v = y + k * dy
    if (u < 0 || u >= side || v < 0 || v >= side || raw[v * side + u] < 108) { run = 0; continue }
    const lx = u - dy, ly = v + dx
    const left = lx >= 0 && lx < side && ly >= 0 && ly < side && raw[ly * side + lx] >= 108
    const rx = u + dy, ry = v - dx
    const right = rx >= 0 && rx < side && ry >= 0 && ry < side && raw[ry * side + rx] >= 108
    if ((left && right) ||
        (left && u - 2 * dy >= 0 && u - 2 * dy < side && v + 2 * dx >= 0 && v + 2 * dx < side && raw[(v + 2 * dx) * side + (u - 2 * dy)] >= 108) ||
        (right && u + 2 * dy >= 0 && u + 2 * dy < side && v - 2 * dx >= 0 && v - 2 * dx < side && raw[(v - 2 * dx) * side + (u + 2 * dy)] >= 108)) {
      run = 0
    } else if (++run >= 3) return true
  }
  return false
}

// Only an exterior-connected, broad weak band is eligible. A pale rod, a
// high-confidence dark object and the interior of a slice stay untouched.
function suppressWeakEdges40(alpha, raw, view, crop, sharedColors) {
  const n = alpha.length, side = Math.sqrt(n)
  const outside = exterior40(alpha, raw, 161)
  let colors = sharedColors || null
  const data = view.data
  for (let y = 0, i = 0; y < side; y++) {
    for (let x = 0; x < side; x++, i++) {
      if (!outside[i] || raw[i] < 108 || raw[i] > 160 || !alpha[i]) continue
      if (!colors) colors = holeColors(view, crop, side)
      const px0 = colors.xMap[x], py0 = colors.yMap[y]
      if (px0 < 0 || py0 < 0) continue
      const p = py0 + px0
      const pr = data[p], pg = data[p + 1], pb = data[p + 2]
      const xMap = colors.xMap, yMap = colors.yMap
      let count = 0, wide = 0, sr = 0, sg = 0, sb = 0, supported = 0
      const yy0 = y > 3 ? y - 3 : 0, yy1 = y + 3 < side ? y + 3 : side - 1
      const xx0 = x > 3 ? x - 3 : 0, xx1 = x + 3 < side ? x + 3 : side - 1
      for (let yy = yy0; yy <= yy1; yy++) {
        const row = yy * side, nearY = yy >= y - 1 && yy <= y + 1, ry = yMap[yy]
        for (let xx = xx0; xx <= xx1; xx++) {
          const q = row + xx, rq = raw[q]
          if (rq >= 108 && nearY && xx >= x - 1 && xx <= x + 1) wide++
          if (rq < 185 || !alpha[q] || ry < 0) continue
          const rx = xMap[xx]
          if (rx < 0) continue
          const j = ry + rx
          const dr = data[j], dg = data[j + 1], db = data[j + 2]
          if (Math.abs(pr - dr) + Math.abs(pg - dg) + Math.abs(pb - db) <= 54) supported++
          sr += dr; sg += dg; sb += db; count++
        }
      }
      if (!count || supported >= 2 || wide < 5 || thinRun40(raw, side, x, y, 1, 0) || thinRun40(raw, side, x, y, 0, 1) ||
          thinRun40(raw, side, x, y, 1, 1) || thinRun40(raw, side, x, y, 1, -1)) continue
      const bg = Math.abs(pr - colors.r) + Math.abs(pg - colors.g) + Math.abs(pb - colors.b)
      const fg = Math.abs(pr - sr / count) + Math.abs(pg - sg / count) + Math.abs(pb - sb / count)
      const dark = colors.r + 2 * colors.g + colors.b - pr - 2 * pg - pb
      const shade = Math.max(pr, pg, pb) - Math.min(pr, pg, pb) < 32 && dark > 52 && dark < 390
      if ((shade && fg > 82) || (fg > 104 && bg * 1.4 < fg)) alpha[i] = 64
    }
  }
  return alpha
}

function usableIsolated(mask, rawMask) {
  const a = mask?.alpha || mask, raw = rawMask?.alpha || rawMask
  if (!a || raw?.length !== a.length || !matte.usable(raw) || !matte.usable(a)) return false
  let kept = 0, original = 0
  for (let i = 0; i < a.length; i++) {
    if (raw[i] >= 128) original++
    if (a[i] >= 128 && raw[i] >= 128) kept++
  }
  // Reject a tiny central remnant of a much larger, discarded border blob.
  return kept >= .40 * original || kept >= .08 * a.length
}

const smoothAlpha = new Uint8Array(256), spillWeight = new Float32Array(242)
const logit = new Float32Array(256)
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

// Exact 40x40 -> 80x80 bilinear upsample matching matte.applyMaskSoft({width:80,height:80}, src, true).
function upsample40to80(src, dst) {
  const row = _r80Row
  for (let y = 0; y < 80; y++) {
    if (y === 0) {
      for (let k = 0; k < 40; k++) row[k] = src[k]
    } else if (y === 79) {
      for (let k = 0; k < 40; k++) row[k] = src[1560 + k]
    } else if (y & 1) {
      const r0 = (y >> 1) * 40, r1 = r0 + 40
      for (let k = 0; k < 40; k++) row[k] = src[r0 + k] * .75 + src[r1 + k] * .25
    } else {
      const r1 = (y >> 1) * 40, r0 = r1 - 40
      for (let k = 0; k < 40; k++) row[k] = src[r0 + k] * .25 + src[r1 + k] * .75
    }
    const base = y * 80
    dst[base] = row[0]
    for (let k = 0; k < 39; k++) {
      const a = row[k], d = row[k + 1] - a
      dst[base + k * 2 + 1] = a + d * .25
      dst[base + k * 2 + 2] = a + d * .75
    }
    dst[base + 79] = row[39]
  }
  return dst
}

function preparedHead(head) {
  let cached = _headCache.get(head)
  if (cached && cached.w1Ref === head.w1 && cached.w2Ref === head.w2 &&
      cached.s1Ref === head.s1 && cached.b1Ref === head.b1) return cached
  const w1 = new Float64Array(head.w1.length)
  for (let i = 0; i < w1.length; i++) w1[i] = head.w1[i]
  const active = []
  for (let k = 0; k < 8; k++) if (head.w2[k] !== 0) active.push(k)
  cached = { w1Ref: head.w1, w2Ref: head.w2, s1Ref: head.s1, b1Ref: head.b1, w1, active }
  _headCache.set(head, cached)
  return cached
}

function conv3x3Plane(plane, w, a, acc, add) {
  const w0 = w[a], w1 = w[a + 1], w2 = w[a + 2]
  const w3 = w[a + 3], w4 = w[a + 4], w5 = w[a + 5]
  const w6 = w[a + 6], w7 = w[a + 7], w8 = w[a + 8]
  for (let y = 0, i = 0; y < 80; y++) {
    const j0 = y * 82, j1 = j0 + 82, j2 = j1 + 82
    let p0 = plane[j0], p1 = plane[j0 + 1]
    let p3 = plane[j1], p4 = plane[j1 + 1]
    let p6 = plane[j2], p7 = plane[j2 + 1]
    if (add) {
      for (let x = 2; x < 82; x += 2, i += 2) {
        const p2 = plane[j0 + x], p5 = plane[j1 + x], p8 = plane[j2 + x]
        acc[i] += p0 * w0 + p1 * w1 + p2 * w2 + p3 * w3 + p4 * w4 + p5 * w5 + p6 * w6 + p7 * w7 + p8 * w8
        const q2 = plane[j0 + x + 1], q5 = plane[j1 + x + 1], q8 = plane[j2 + x + 1]
        acc[i + 1] += p1 * w0 + p2 * w1 + q2 * w2 + p4 * w3 + p5 * w4 + q5 * w5 + p7 * w6 + p8 * w7 + q8 * w8
        p0 = p2; p1 = q2; p3 = p5; p4 = q5; p6 = p8; p7 = q8
      }
    } else {
      for (let x = 2; x < 82; x += 2, i += 2) {
        const p2 = plane[j0 + x], p5 = plane[j1 + x], p8 = plane[j2 + x]
        acc[i] = p0 * w0 + p1 * w1 + p2 * w2 + p3 * w3 + p4 * w4 + p5 * w5 + p6 * w6 + p7 * w7 + p8 * w8
        const q2 = plane[j0 + x + 1], q5 = plane[j1 + x + 1], q8 = plane[j2 + x + 1]
        acc[i + 1] = p1 * w0 + p2 * w1 + q2 * w2 + p4 * w3 + p5 * w4 + q5 * w5 + p7 * w6 + p8 * w7 + q8 * w8
        p0 = p2; p1 = q2; p3 = p5; p4 = q5; p6 = p8; p7 = q8
      }
    }
  }
}

function conv3x3Finish(plane, w, a, acc, delta, s1k, b1k, w2k) {
  const w0 = w[a], w1 = w[a + 1], w2 = w[a + 2]
  const w3 = w[a + 3], w4 = w[a + 4], w5 = w[a + 5]
  const w6 = w[a + 6], w7 = w[a + 7], w8 = w[a + 8]
  for (let y = 0, i = 0; y < 80; y++) {
    const j0 = y * 82, j1 = j0 + 82, j2 = j1 + 82
    let p0 = plane[j0], p1 = plane[j0 + 1]
    let p3 = plane[j1], p4 = plane[j1 + 1]
    let p6 = plane[j2], p7 = plane[j2 + 1]
    for (let x = 2; x < 82; x += 2, i += 2) {
      const p2 = plane[j0 + x], p5 = plane[j1 + x], p8 = plane[j2 + x]
      const act0 = (acc[i] + (p0 * w0 + p1 * w1 + p2 * w2 + p3 * w3 + p4 * w4 + p5 * w5 + p6 * w6 + p7 * w7 + p8 * w8)) * s1k + b1k
      if (act0 > 0) delta[i] += act0 * w2k
      const q2 = plane[j0 + x + 1], q5 = plane[j1 + x + 1], q8 = plane[j2 + x + 1]
      const act1 = (acc[i + 1] + (p1 * w0 + p2 * w1 + q2 * w2 + p4 * w3 + p5 * w4 + q5 * w5 + p7 * w6 + p8 * w7 + q8 * w8)) * s1k + b1k
      if (act1 > 0) delta[i + 1] += act1 * w2k
      p0 = p2; p1 = q2; p3 = p5; p4 = q5; p6 = p8; p7 = q8
    }
  }
}

// Only the raw quantized FPN logits and the original network RGB feed the
// OIHW head. Apply structural changes in probability space after inference.
function refineMask80(view, filledAlpha, crop, head, origAlpha, rgb80) {
  if (!head) return filledAlpha
  const source = origAlpha || filledAlpha
  const logits = _r80Logits
  for (let i = 0; i < 1600; i++) logits[i] = logit[source[i]]
  const base = upsample40to80(logits, _r80Base)
  const origUp = origAlpha ? upsample40to80(origAlpha, _r80OrigUp) : null
  const filledUp = origAlpha ? upsample40to80(filledAlpha, _r80FilledUp) : null
  const rgb = rgb80 || previewRgb80(view, crop)
  const inR = _r80InR, inG = _r80InG, inB = _r80InB, inM = _r80InM
  const quarters = rgb.quarters
  if (quarters) {
    for (let y = 0, p = 0, p3 = 0; y < 80; y++) {
      let i = (y + 1) * 82 + 1
      for (let x = 0; x < 80; x++, p++, p3 += 3, i++) {
        inM[i] = base[p]
        const q = quarters[p]
        inR[i] = (rgb[p3] + ((q & 3) - 2) * .25) / 127.5 - 1
        inG[i] = (rgb[p3 + 1] + (((q >> 2) & 3) - 2) * .25) / 127.5 - 1
        inB[i] = (rgb[p3 + 2] + (((q >> 4) & 3) - 2) * .25) / 127.5 - 1
      }
    }
  } else {
    for (let y = 0, p = 0, p3 = 0; y < 80; y++) {
      let i = (y + 1) * 82 + 1
      for (let x = 0; x < 80; x++, p++, p3 += 3, i++) {
        inM[i] = base[p]
        inR[i] = rgb[p3] / 127.5 - 1
        inG[i] = rgb[p3 + 1] / 127.5 - 1
        inB[i] = rgb[p3 + 2] / 127.5 - 1
      }
    }
  }
  const { s1, b1, w2, s2, b2 } = head
  const { w1, active } = preparedHead(head)
  const activeLen = active.length
  const acc = _r80Acc, delta = _r80Delta
  delta.fill(0)
  for (let ak = 0; ak < activeLen; ak++) {
    const k = active[ak], a = k * 36
    conv3x3Plane(inR, w1, a, acc, false)
    conv3x3Plane(inG, w1, a + 9, acc, true)
    conv3x3Plane(inB, w1, a + 18, acc, true)
    conv3x3Finish(inM, w1, a + 27, acc, delta, s1[k], b1[k], w2[k])
  }
  const s20 = s2[0], b20 = b2[0]
  const out = new Uint8Array(6400)
  if (filledUp) {
    for (let i = 0; i < 6400; i++) {
      if (filledUp[i] < 8) continue
      const d = delta[i] * s20 + b20
      const corrected = base[i] + (d < -3 ? -3 : d > 3 ? 3 : d)
      const raw = Math.round(255 / (1 + Math.exp(-corrected)))
      const adj = Math.round(raw + filledUp[i] - origUp[i])
      out[i] = adj <= 0 ? 0 : adj >= 255 ? 255 : adj
    }
  } else {
    for (let i = 0; i < 6400; i++) {
      const d = delta[i] * s20 + b20
      const corrected = base[i] + (d < -3 ? -3 : d > 3 ? 3 : d)
      out[i] = Math.round(255 / (1 + Math.exp(-corrected)))
    }
  }
  return out
}

// Separable, clipped 3x3 means on the 80px Fast Guided Filter grid
// (~9px receptive field at 240px, matching the previous 120px 5x5 window).
function boxMeans(planes, w, h) {
  const n = w * h
  if (n > _bmTmp.length) _bmTmp = new Float32Array(n)
  if (w > _bmSums.length) _bmSums = new Float32Array(w)
  const tmp = _bmTmp, sums = _bmSums
  const w1 = w - 1, inv3 = 1 / 3, inv2 = 1 / 2
  for (let pIdx = 0; pIdx < planes.length; pIdx++) {
    const a = planes[pIdx]
    for (let row = 0; row < n; row += w) {
      if (w === 1) {
        tmp[row] = a[row]
      } else if (w === 2) {
        const m = (a[row] + a[row + 1]) * inv2
        tmp[row] = m
        tmp[row + 1] = m
      } else {
        let sum = a[row] + a[row + 1]
        tmp[row] = sum * inv2
        sum += a[row + 2]
        tmp[row + 1] = sum * inv3
        for (let x = 2; x < w1; x++) {
          sum += a[row + x + 1] - a[row + x - 2]
          tmp[row + x] = sum * inv3
        }
        tmp[row + w1] = (a[row + w1 - 1] + a[row + w1]) * inv2
      }
    }
    for (let x = 0; x < w; x++) sums[x] = tmp[x]
    for (let y = 0, i = 0; y < h; y++) {
      const inv = 1 / ((y + 2 < h ? y + 2 : h) - (y > 1 ? y - 1 : 0))
      const add = i + w, sub = i - 2 * w
      const hasAdd = y + 1 < h, hasSub = y >= 2
      if (hasAdd && hasSub) {
        for (let x = 0; x < w; x++, i++) {
          sums[x] += tmp[add + x] - tmp[sub + x]
          a[i] = sums[x] * inv
        }
      } else if (hasAdd) {
        for (let x = 0; x < w; x++, i++) {
          sums[x] += tmp[add + x]
          a[i] = sums[x] * inv
        }
      } else if (hasSub) {
        for (let x = 0; x < w; x++, i++) {
          sums[x] -= tmp[sub + x]
          a[i] = sums[x] * inv
        }
      } else {
        for (let x = 0; x < w; x++, i++) a[i] = sums[x] * inv
      }
    }
  }
}

function guidedCoefficients(px, soft, w, h, gw, gh) {
  const n = gw * gh
  const { planes, coeff } = ensureGf(n, gw)
  const r = planes[0], g = planes[1], b = planes[2], p = planes[3]
  const rr = planes[4], rg = planes[5], rb = planes[6], gg = planes[7]
  const gb = planes[8], bb = planes[9], rp = planes[10], gp = planes[11], bp = planes[12]
  const gx0 = _gx0
  for (let x = 0; x <= gw; x++) gx0[x] = Math.floor(x * w / gw)
  // Area-average all source pixels. In particular, a 2x reduction must
  // not alias a thin rim differently according to odd/even sensor phase.
  for (let y = 0, i = 0; y < gh; y++) {
    const y0 = Math.floor(y * h / gh), y1 = Math.floor((y + 1) * h / gh), dy = y1 - y0
    for (let x = 0; x < gw; x++, i++) {
      const x0 = gx0[x], x1 = gx0[x + 1]
      let u = 0, v = 0, z = 0, a = 0
      for (let yy = y0; yy < y1; yy++) {
        let j = yy * w + x0, end = yy * w + x1, q = j * 4
        for (; j < end; j++, q += 4) {
          u += px[q]; v += px[q + 1]; z += px[q + 2]; a += soft[j]
        }
      }
      const inv = 1 / (dy * (x1 - x0))
      u *= inv; v *= inv; z *= inv; a *= inv
      r[i] = u; g[i] = v; b[i] = z; p[i] = a
      rr[i] = u * u; rg[i] = u * v; rb[i] = u * z
      gg[i] = v * v; gb[i] = v * z; bb[i] = z * z
      rp[i] = u * a; gp[i] = v * a; bp[i] = z * a
    }
  }
  boxMeans(planes, gw, gh)
  // Solve (cov(RGB) + eps I) a = cov(RGB, alpha) by symmetric cofactors.
  // RGB and probabilities are both in [0,255]. eps corresponds to 8 levels.
  for (let i = 0; i < n; i++) {
    const u = r[i], v = g[i], z = b[i], a = p[i]
    const xx = rr[i] - u * u + 64, xy = rg[i] - u * v, xz = rb[i] - u * z
    const yy = gg[i] - v * v + 64, yz = gb[i] - v * z, zz = bb[i] - z * z + 64
    const x = rp[i] - u * a, y = gp[i] - v * a, t = bp[i] - z * a
    const c00 = yy * zz - yz * yz, c01 = xz * yz - xy * zz, c02 = xy * yz - xz * yy
    const c11 = xx * zz - xz * xz, c12 = xy * xz - xx * yz, c22 = xx * yy - xy * xy
    const inv = 1 / (xx * c00 + xy * c01 + xz * c02)
    r[i] = (c00 * x + c01 * y + c02 * t) * inv
    g[i] = (c01 * x + c11 * y + c12 * t) * inv
    b[i] = (c02 * x + c12 * y + c22 * t) * inv
    p[i] = a - r[i] * u - g[i] * v - b[i] * z
  }
  const outCoeff = coeff || [r, g, b, p]
  boxMeans(outCoeff, gw, gh)
  return outCoeff
}

function guideEdges({ width: w, height: h, data: px }, soft, flatWhite = false) {
  if (!soft || soft.length !== w * h || w < 2 || h < 2) return false
  const scale = Math.min(1, 80 / Math.max(w, h))
  const gw = Math.max(2, Math.round(w * scale)), gh = Math.max(2, Math.round(h * scale))
  const coeff = flatWhite ? null : guidedCoefficients(px, soft, w, h, gw, gh)
  if (w > _geCols.length) {
    _geCols = new Uint8Array(w)
    _geW = new Float32Array(w)
  }
  const cols = _geCols, weights = _geW
  if (coeff) {
    for (let x = 0; x < w; x++) {
      const sx = Math.max(0, Math.min(gw - 1, (x + .5) * gw / w - .5))
      cols[x] = Math.min(gw - 2, sx | 0)
      weights[x] = sx - cols[x]
    }
  }
  const c0 = coeff?.[0], c1 = coeff?.[1], c2 = coeff?.[2], c3 = coeff?.[3]
  const rowR = _geRowR, rowG = _geRowG, rowB = _geRowB, rowP = _geRowP
  let solid = 0, clear = 0
  for (let y = 0, i = 0, p = 0; y < h; y++) {
    let rowReady = false, r0 = 0, r1 = 0, fy = 0
    if (coeff) {
      const sy = Math.max(0, Math.min(gh - 1, (y + .5) * gh / h - .5))
      const row = Math.min(gh - 2, sy | 0)
      fy = sy - row
      r0 = row * gw
      r1 = r0 + gw
    }
    for (let x = 0; x < w; x++, i++, p += 4) {
      let a = soft[i]
      if (a === 0) {
        px[p + 3] = 0
        clear++
        continue
      }
      if (a === 255) {
        const alpha = px[p + 3]
        if (!alpha) clear++
        else if (alpha > 192) solid++
        continue
      }
      if (coeff) {
        if (!rowReady) {
          rowReady = true
          for (let k = 0; k < gw; k++) {
            const k0 = r0 + k, k1 = r1 + k
            rowR[k] = c0[k0] + (c0[k1] - c0[k0]) * fy
            rowG[k] = c1[k0] + (c1[k1] - c1[k0]) * fy
            rowB[k] = c2[k0] + (c2[k1] - c2[k0]) * fy
            rowP[k] = c3[k0] + (c3[k1] - c3[k0]) * fy
          }
        }
        const k = cols[x], fx = weights[x]
        const r = rowR[k] + (rowR[k + 1] - rowR[k]) * fx
        const g = rowG[k] + (rowG[k + 1] - rowG[k]) * fx
        const b = rowB[k] + (rowB[k + 1] - rowB[k]) * fx
        const bias = rowP[k] + (rowP[k + 1] - rowP[k]) * fx
        let guided = r * px[p] + g * px[p + 1] + b * px[p + 2] + bias
        // Low-contrast handles have little colour covariance. Preserve
        // their confident skeleton when a local mean would erase it.
        if (a >= 150 && guided < a && Math.abs(r) + Math.abs(g) + Math.abs(b) < .45) {
          guided += (a - guided) * .82
        }
        const ga = (guided + .5) | 0
        a = ga <= 0 ? 0 : ga >= 255 ? 255 : ga
      }
      const prevA = px[p + 3]
      const alpha = prevA === 255 ? smoothAlpha[a] : (smoothAlpha[a] * prevA / 255 + .5) | 0
      px[p + 3] = alpha
      if (!alpha) clear++
      else if (alpha > 192) solid++
    }
  }
  return clear >= soft.length * .01 && solid >= Math.max(48, soft.length * .008)
}

function refineEdgesAndPolish(view) {
  const { width: w, height: h, data: px } = view
  const n = w * h
  const hist = _hist
  hist.fill(0)
  let fgCount = 0, lSum = 0, lSq = 0, hasSoft = false
  let fgR = 0, fgG = 0, fgB = 0, bgR = 0, bgG = 0, bgB = 0, bgCount = 0
  for (let i = 0, p = 0; i < n; i++, p += 4) {
    const a = px[p + 3]
    if (a >= 216) {
      if (a < 242) hasSoft = true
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
    } else {
      hasSoft = true
    }
  }
  if (fgCount < 64) return false
  fgR /= fgCount; fgG /= fgCount; fgB /= fgCount
  if (bgCount > 32) { bgR /= bgCount; bgG /= bgCount; bgB /= bgCount }

  const rad = 3
  if (!hasSoft) {
    for (let i = 0, p = 0; i < n; i++, p += 4) {
      if (px[p + 3] === 0) px[p] = px[p + 1] = px[p + 2] = 0
    }
  } else {
    for (let y = 0, p = 0; y < h; y++) {
      const y0 = y > rad ? y - rad : 0, y1 = y + rad < h ? y + rad : h - 1
      for (let x = 0; x < w; x++, p += 4) {
        const a = px[p + 3]
        if (a === 0) { px[p] = px[p + 1] = px[p + 2] = 0; continue }
        if (a >= 242) continue
        let sr = 0, sg = 0, sb = 0, cnt = 0
        const nx0 = x > rad ? x - rad : 0, ex = x + rad < w ? x + rad : w - 1
        for (let ny = y0; ny <= y1; ny += 2) {
          let np = (ny * w + nx0) * 4
          const endNp = (ny * w + ex) * 4
          for (; np <= endNp; np += 8) {
            if (px[np + 3] >= 232) {
              sr += px[np]; sg += px[np + 1]; sb += px[np + 2]; cnt++
            }
          }
        }
        if (cnt > 0) {
          const weight = spillWeight[a], inv = 1 - weight, invCnt = weight / cnt
          px[p] = (px[p] * inv + sr * invCnt + .5) | 0
          px[p + 1] = (px[p + 1] * inv + sg * invCnt + .5) | 0
          px[p + 2] = (px[p + 2] * inv + sb * invCnt + .5) | 0
        } else if (bgCount > 32 && a < 120) {
          const dBg = Math.abs(px[p] - bgR) + Math.abs(px[p + 1] - bgG) + Math.abs(px[p + 2] - bgB)
          const dFg = Math.abs(px[p] - fgR) + Math.abs(px[p + 1] - fgG) + Math.abs(px[p + 2] - fgB)
          if (dBg * 1.45 < dFg) { px[p] = px[p + 1] = px[p + 2] = px[p + 3] = 0 }
        }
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
  const lut = _lut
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
  const side = raw.length === 6400 ? 80 : 40, weights = side === 80 ? CW80 : CW40
  const [left, top, mw, mh] = mask.crop || [0, 0, 1, 1]
  const n = w * h
  if (n > _ctLabels.length) _ctLabels = new Uint16Array(n)
  if (n + h > _ctQueue.length) _ctQueue = new Uint32Array(n + h)
  if (w > _ctCols.length) _ctCols = new Int16Array(w)
  if (h > _ctRows.length) _ctRows = new Int16Array(h)
  const labels = _ctLabels, queue = _ctQueue, cols = _ctCols, rows = _ctRows
  labels.fill(0, 0, n)
  for (let x = 0; x < w; x++) cols[x] = Math.floor(((x + .5) / w - left) * side / mw)
  for (let y = 0; y < h; y++) rows[y] = Math.floor(((y + .5) / h - top) * side / mh) * side
  const parts = []
  let primary, part, tail
  function run(i, y) {
    const row = y * w, end = row + w
    while (i > row && data[4 * i - 1] >= 96) i--
    const start = i
    const modelRow = rows[y]
    const rowValid = modelRow >= 0 && modelRow < raw.length
    do {
      labels[i] = part.id
      if (rowValid) {
        const x = cols[i - row]
        if (x >= 0 && x < side) {
          const cell = modelRow + x
          part.center += weights[cell]
          const rv = raw[cell]
          if (rv >= 192) part.core++
          if (rv >= 76) part.support++
        }
      }
      i++
    } while (i < end && data[i * 4 + 3] >= 96)
    part.area += i - start
    const sx = start - row, ex = i - row - 1
    if (sx < part.x0) part.x0 = sx
    if (ex > part.x1) part.x1 = ex
    if (y < part.y0) part.y0 = y
    if (y > part.y1) part.y1 = y
    queue[tail++] = start
    queue[tail++] = i
    return i
  }
  for (let y = 0, i = 0; y < h; y++) {
    const rowEnd = i + w
    for (; i < rowEnd; i++) {
      if (labels[i] || data[4 * i + 3] < 96) continue
      part = { id: parts.length + 1, area: 0, center: 0, core: 0, support: 0, x0: w, y0: h, x1: 0, y1: 0 }
      parts.push(part)
      tail = 0
      run(i, y)
      for (let head = 0; head < tail;) {
        const start = queue[head++], end = queue[head++], ry = (start / w) | 0
        const lo = start > ry * w ? start - 1 : ry * w
        const hi = end < (ry + 1) * w ? end + 1 : (ry + 1) * w
        if (ry > 0) {
          for (let j = lo - w, jEnd = hi - w; j < jEnd; j++) {
            if (!labels[j] && data[4 * j + 3] >= 96) j = run(j, ry - 1) - 1
          }
        }
        if (ry + 1 < h) {
          for (let j = lo + w, jEnd = hi + w; j < jEnd; j++) {
            if (!labels[j] && data[4 * j + 3] >= 96) j = run(j, ry + 1) - 1
          }
        }
      }
      part.score = (.15 * part.area + part.center) * (.25 + part.core / part.area)
      if (!primary || part.score > primary.score) primary = part
    }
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
  for (let y = 0, i = 0; y < h; y++) {
    const hasUp = y > 0, hasDn = y + 1 < h
    for (let x = 0; x < w; x++, i++) {
      if (labels[i] || !data[4 * i + 3]) continue
      softCount++
      const id = (x && labels[i - 1]) || (x < w - 1 && labels[i + 1]) ||
        (hasUp && labels[i - w]) || (hasDn && labels[i + w])
      if (id) queue[tail++] = i
    }
  }
  for (let k = 0; k < tail; k++) {
    const i = queue[k], x = i % w
    labels[i] = (x && labels[i - 1]) || (x < w - 1 && labels[i + 1]) ||
      (i >= w && labels[i - w]) || (i + w < n && labels[i + w])
  }
  for (let head = 0; head < tail; head++) {
    const i = queue[head], x = i % w, id = labels[i]
    if (x && !labels[i - 1] && data[(i - 1) * 4 + 3]) { labels[i - 1] = id; queue[tail++] = i - 1 }
    if (x < w - 1 && !labels[i + 1] && data[(i + 1) * 4 + 3]) { labels[i + 1] = id; queue[tail++] = i + 1 }
    if (i >= w && !labels[i - w] && data[(i - w) * 4 + 3]) { labels[i - w] = id; queue[tail++] = i - w }
    if (i + w < n && !labels[i + w] && data[(i + w) * 4 + 3]) { labels[i + w] = id; queue[tail++] = i + w }
  }
  if (parts.length === 1 && softCount === tail) return true
  for (let i = 0, p = 0; i < n; i++, p += 4) {
    if (!keep[labels[i]] && data[p + 3]) {
      data[p] = data[p + 1] = data[p + 2] = data[p + 3] = 0
    }
  }
  return true
}

// Only close tiny four-connected cavities with a solid enclosing rim. The
// work list is bounded, so large openings and exterior channels stay open.
function repairPinholes(data, w, h, limit, openings, pad = 1) {
  const n = w * h
  if (n > _dcSeen.length) {
    _dcSeen = new Uint32Array(n)
    _pinStamp = 1
  }
  if (limit + 1 > _dcPinQ.length) _dcPinQ = new Uint32Array(limit + 1)
  if (_pinStamp + n >= 0x7fffffff) {
    _dcSeen.fill(0)
    _pinStamp = 1
  }
  const seen = _dcSeen, queue = _dcPinQ, callBase = _pinStamp
  const y0 = Math.max(1, pad), y1 = Math.min(h - 1, h - pad)
  const x0 = Math.max(1, pad), x1 = Math.min(w - 1, w - pad)
  const wMax = w * (h - 1)
  for (let y = y0; y < y1; y++) {
    const row = y * w
    for (let x = x0; x < x1; x++) {
      const i = row + x
      if (data[i * 4 + 3] >= 180 || seen[i] >= callBase || data[i * 4 - 1] < 180 || data[(i - w) * 4 + 3] < 180) continue
      const tag = ++_pinStamp
      let tail = 1, r = 0, g = 0, b = 0, count = 0, solid = 0
      seen[i] = tag
      queue[0] = i
      for (let head = 0; head < tail && tail <= limit; head++) {
        const p = queue[head]
        if (openings?.[p] || p < w || p >= wMax || p % w === 0 || p % w === w - 1) { tail = limit + 1; break }
        for (let d = 0; d < 4; d++) {
          const j = d === 0 ? p - 1 : d === 1 ? p + 1 : d === 2 ? p - w : p + w
          const q = j * 4, a = data[q + 3]
          if (a >= 180) {
            count++
            if (a >= 210) solid++
            r += data[q]; g += data[q + 1]; b += data[q + 2]
          } else {
            const sv = seen[j]
            if (sv < callBase) {
              seen[j] = tag
              queue[tail++] = j
              if (tail > limit) break
            } else if (sv !== tag) { tail = limit + 1; break }
          }
        }
      }
      if (tail > limit || !count || solid < count * .6) continue
      const ar = r / count, ag = g / count, ab = b / count
      for (let k = 0; k < tail; k++) {
        const p = queue[k] * 4
        data[p] = ar; data[p + 1] = ag; data[p + 2] = ab; data[p + 3] = 255
      }
    }
  }
  _pinStamp++
}

// Close 1px notches, then smooth the backing only. The source silhouette
// and protected interior openings are independent of this distance seed.
function rimCore(out, w, h, openings, dist, pad = 1) {
  const n = w * h
  if (n > _dcCore.length) {
    _dcCore = new Uint8Array(n)
    _dcTmp = new Uint8Array(n)
  }
  const core = _dcCore, tmp = _dcTmp
  core.fill(0, 0, n)
  tmp.fill(0, 0, n)
  const yStart = Math.max(0, pad - 2), yEnd = Math.min(h, h - pad + 2)
  const xStart = Math.max(0, pad - 2), xEnd = Math.min(w, w - pad + 2)
  const sy0 = Math.max(0, pad), sy1 = Math.min(h, h - pad)
  const sx0 = Math.max(0, pad), sx1 = Math.min(w, w - pad)
  for (let y = sy0; y < sy1; y++) {
    let i = y * w + sx0, end = y * w + sx1, p = i * 4 + 3
    for (; i < end; i++, p += 4) if (out[p] >= 96) core[i] = 1
  }
  // Separable 3x3 dilation: horizontal OR into tmp, then vertical OR into core,
  // then separable 3x3 erosion: horizontal AND into tmp, vertical AND into core.
  const dy0 = Math.max(1, yStart), dy1 = Math.min(h - 1, yEnd)
  const dx0 = Math.max(1, xStart), dx1 = Math.min(w - 1, xEnd)
  for (let y = Math.max(0, dy0 - 1); y < Math.min(h, dy1 + 1); y++) {
    const row = y * w
    for (let x = dx0; x < dx1; x++) {
      const i = row + x
      tmp[i] = core[i - 1] | core[i] | core[i + 1]
    }
  }
  for (let y = dy0; y < dy1; y++) {
    const row = y * w
    for (let x = dx0; x < dx1; x++) {
      const i = row + x
      core[i] = tmp[i - w] | tmp[i] | tmp[i + w]
    }
  }
  for (let y = Math.max(0, dy0 - 1); y < Math.min(h, dy1 + 1); y++) {
    const row = y * w
    for (let x = dx0; x < dx1; x++) {
      const i = row + x
      tmp[i] = core[i - 1] & core[i] & core[i + 1]
    }
  }
  for (let y = dy0; y < dy1; y++) {
    const row = y * w
    for (let x = dx0; x < dx1; x++) {
      const i = row + x
      core[i] = tmp[i - w] & tmp[i] & tmp[i + w]
    }
  }
  for (let y = Math.max(0, dy0 - 1); y < Math.min(h, dy1 + 1); y++) {
    const row = y * w
    for (let x = dx0; x < dx1; x++) {
      const i = row + x
      tmp[i] = core[i - 1] + core[i] + core[i + 1]
    }
  }
  for (let y = dy0; y < dy1; y++) {
    const row = y * w
    for (let x = dx0; x < dx1; x++) {
      const i = row + x
      if (openings?.[i]) continue
      const coverage = tmp[i - w] + tmp[i] + tmp[i + w]
      if (coverage >= 5 || (core[i] && coverage >= 3)) dist[i] = 0
      else if (coverage) dist[i] = 12 - 2 * coverage
    }
  }
}

// Two-pass Chamfer (10/14) shared by the white rim and both warm shadows.
function addDieCutBorder(view, borderPx, holes, crop, grid = 40) {
  const { width: w, height: h, data: src } = view
  let x0 = w, y0 = h, x1 = -1, y1 = -1
  for (let y = 0, p = 3; y < h; y++) {
    for (let x = 0; x < w; x++, p += 4) {
      if (src[p] >= 96) {
        if (x < x0) x0 = x
        if (x > x1) x1 = x
        if (y < y0) y0 = y
        if (y > y1) y1 = y
      }
    }
  }
  if (x1 < x0 || y1 < y0) return view
  const cw = x1 - x0 + 1, ch = y1 - y0 + 1
  if (borderPx == null) borderPx = Math.max(4, Math.min(8, Math.round(Math.min(cw, ch) * .032)))
  const spread = Math.max(4, Math.round(borderPx * .85))
  const offset = Math.max(2, Math.round(borderPx * .35))
  const pad = Math.max(borderPx + spread + offset + 2, 10)
  const outW = cw + pad * 2, outH = ch + pad * 2
  const n = outW * outH
  const out = new Uint8ClampedArray(n * 4)
  if (n > _dcDist.length) _dcDist = new Uint16Array(n)
  const dist = _dcDist
  const INF = 60000
  dist.fill(INF, 0, n)

  // Preserve up to 2px of antialiased soft fringe outside the >=96 bounding box
  // inside the existing padding so tangent edges blend smoothly over the white rim.
  const cy0 = y0 > 2 ? y0 - 2 : 0, cy1 = y1 + 2 < h ? y1 + 2 : h - 1
  const cx0 = x0 > 2 ? x0 - 2 : 0, cx1 = x1 + 2 < w ? x1 + 2 : w - 1
  for (let sy = cy0; sy <= cy1; sy++) {
    const sRow = sy * w
    const dRow = (sy - y0 + pad) * outW + pad - x0
    for (let sx = cx0; sx <= cx1; sx++) {
      const sp = (sRow + sx) * 4
      const a = src[sp + 3]
      if (a > 0) {
        const dp = (dRow + sx) * 4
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
    if (n > _dcOpen.length) _dcOpen = new Uint8Array(n)
    openings = _dcOpen
    openings.fill(0, 0, n)
    const [left, top, mw, mh] = crop || [0, 0, 1, 1]
    for (let hi = 0; hi < holes.length; hi++) {
      const cell = holes[hi]
      const x = cell % grid, y = (cell / grid) | 0
      const start = Math.max(0, Math.round((left + x * mw / grid) * w) - x0 + pad)
      const end = Math.min(outW, Math.round((left + (x + 1) * mw / grid) * w) - x0 + pad)
      const first = Math.max(0, Math.round((top + y * mh / grid) * h) - y0 + pad)
      const last = Math.min(outH, Math.round((top + (y + 1) * mh / grid) * h) - y0 + pad)
      if (start < end) for (let row = first; row < last; row++) openings.fill(1, row * outW + start, row * outW + end)
    }
  }
  repairPinholes(out, outW, outH, Math.max(1, Math.round((Math.max(w, h) / 40) ** 2 * .65)), openings, pad)
  rimCore(out, outW, outH, openings, dist, pad)

  // Forward Chamfer pass (ortho=10, diag=14)
  for (let x = 1; x < outW; x++) {
    const d = dist[x], l = dist[x - 1] + 10
    if (l < d) dist[x] = l
  }
  for (let y = 1; y < outH; y++) {
    const row = y * outW, upRow = row - outW
    let prev = dist[row]
    if (prev > 0) {
      let t = dist[upRow] + 10
      if (t < prev) prev = t
      t = dist[upRow + 1] + 14
      if (t < prev) prev = t
      dist[row] = prev
    }
    const last = outW - 1
    for (let x = 1; x < last; x++) {
      const i = row + x
      let d = dist[i]
      if (d === 0) { prev = 0; continue }
      let t = prev + 10
      if (t < d) d = t
      const up = upRow + x
      t = dist[up] + 10
      if (t < d) d = t
      t = dist[up - 1] + 14
      if (t < d) d = t
      t = dist[up + 1] + 14
      if (t < d) d = t
      dist[i] = prev = d
    }
    const i = row + last
    let d = dist[i]
    if (d > 0) {
      let t = prev + 10
      if (t < d) d = t
      t = dist[upRow + last] + 10
      if (t < d) d = t
      t = dist[upRow + last - 1] + 14
      if (t < d) d = t
      dist[i] = d
    }
  }
  // Backward Chamfer pass
  const lastRow = (outH - 1) * outW
  for (let x = outW - 2; x >= 0; x--) {
    const i = lastRow + x, d = dist[i], r = dist[i + 1] + 10
    if (r < d) dist[i] = r
  }
  for (let y = outH - 2; y >= 0; y--) {
    const row = y * outW, dnRow = row + outW, last = outW - 1
    let prev = dist[row + last]
    if (prev > 0) {
      let t = dist[dnRow + last] + 10
      if (t < prev) prev = t
      t = dist[dnRow + last - 1] + 14
      if (t < prev) prev = t
      dist[row + last] = prev
    }
    for (let x = last - 1; x >= 1; x--) {
      const i = row + x
      let d = dist[i]
      if (d === 0) { prev = 0; continue }
      let t = prev + 10
      if (t < d) d = t
      const dn = dnRow + x
      t = dist[dn] + 10
      if (t < d) d = t
      t = dist[dn - 1] + 14
      if (t < d) d = t
      t = dist[dn + 1] + 14
      if (t < d) d = t
      dist[i] = prev = d
    }
    let d = dist[row]
    if (d > 0) {
      let t = prev + 10
      if (t < d) d = t
      t = dist[dnRow] + 10
      if (t < d) d = t
      t = dist[dnRow + 1] + 14
      if (t < d) d = t
      dist[row] = d
    }
  }

  const bw10 = borderPx * 10
  const maxD = bw10 + 9
  const ambLim = bw10 + spread * 10 + 12
  const invContact = 1 / (spread * 10 * .60)
  const invAmbient = 1 / (spread * 10 + 12)
  const shiftIdx = offset * outW, contactShift = Math.ceil(offset / 2) * outW
  for (let i = 0, p = 0; i < n; i++, p += 4) {
    const fa = out[p + 3]
    if (fa === 255) continue
    const d = dist[i]
    const isOpen = openings ? openings[i] : 0
    let ba = 0
    if (isOpen) {
      ba = d === 0 ? 255 : d <= 10 ? 110 : 0
    } else if (d <= bw10 - 8) {
      ba = 255
    } else if (d <= maxD) {
      const t = (bw10 + 9 - d) / 17
      ba = t <= 0 ? 0 : t >= 1 ? 255 : (255 * t * t * (3 - 2 * t) + .5) | 0
    }
    let sa = 0
    if (ba < 255 && !isOpen && i >= shiftIdx) {
      const daRaw = dist[i - shiftIdx]
      if (daRaw < ambLim) {
        const dc = dist[i - contactShift] - bw10
        const da = daRaw - bw10
        const contact = dc <= 0 ? 1 : 1 - dc * invContact
        const ambient = da <= 0 ? 1 : 1 - da * invAmbient
        const c2 = contact > 0 ? contact * contact : 0
        const a2 = ambient > 0 ? ambient * ambient : 0
        sa = (32 * c2 + 22 * a2 + .5) | 0
      }
    }
    if (!fa && !ba && !sa) continue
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

function isFlatWhite(data) {
  for (let p = 0; p < data.length; p += 4) {
    if (data[p] !== 255 || data[p + 1] !== 255 || data[p + 2] !== 255) return false
  }
  return true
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
    const orig = mask.alpha || mask
    if (orig.length !== 1600) return matte.rejectPreview(frame, mask)
    let lo = 255, hi = 0
    for (let i = 0; i < orig.length; i++) {
      const v = orig[i]
      if (!(v >= 0 && v <= 255)) return matte.rejectPreview(frame, mask)
      if (v < lo) lo = v
      if (v > hi) hi = v
    }
    if (lo === hi || hi < 8 || lo > 247) return matte.rejectPreview(frame, mask)
    const inputs = getFoodnet().matte80InputsFor(orig)
    const holes = []
    let probabilities, filledMask
    for (const side of [240, 192]) {
      const view = matte.sampleBilinear(frame, side)
      if (!view) return matte.rejectPreview(frame, mask)
      const flatWhite = isFlatWhite(view.data)
      if (!filledMask) {
        // No thresholding before the learned residual. A legacy model
        // still gets the same 80px topology pass by interpolation.
        const refined = refineMask80(view, orig, mask.crop, inputs?.head, null, inputs?.rgb80)
        const alpha = refined.length === 6400 ? refined : matte.applyMaskSoft({ width: 80, height: 80 }, refined)
        probabilities = { alpha, crop: mask.crop }
        const sharedColors = holeColors(view, mask.crop, 80)
        const isolated = isolateMask40(probabilities, view, sharedColors)
        if (!usableIsolated(isolated, probabilities)) return matte.rejectPreview(frame, mask)
        const filled = fillInteriorHoles40(isolated.alpha || isolated, view, mask.crop, alpha, holes, sharedColors)
        suppressWeakEdges40(filled, alpha, view, mask.crop, sharedColors)
        filledMask = { alpha: filled, crop: mask.crop }
      }
      const soft = matte.applyMaskSoft(view, filledMask)
      if (!soft || !guideEdges(view, soft, flatWhite)) return matte.rejectPreview(frame, mask)
      refineEdgesAndPolish(view)
      if (!cleanTopology(view, probabilities)) return matte.rejectPreview(frame, mask)
      const stickerView = flatWhite ? view : addDieCutBorder(view, null, holes, mask.crop, 80)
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
