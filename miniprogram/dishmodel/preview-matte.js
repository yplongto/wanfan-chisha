// Keep topology and subject selection on the model grid. Only edges need
// RGB guidance at preview resolution. The cached network mask stays immutable.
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
      if (attached[faint.labels[i]]) out[i] = 166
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
function fillInteriorHoles40(alpha, view, crop, rawSource) {
  const seen = new Uint8Array(1600), queue = new Int16Array(1600)
  let tail = 0, colors
  const isBg = i => alpha[i] < 150 || (rawSource && rawSource[i] < 150)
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
    if (!rim || (tail > 3 && strong < rim * (tail <= 16 ? .30 : .55))) continue
    if (count && samples) {
      r /= count; g /= count; b /= count
      const outside = Math.abs(r - colors.r) + Math.abs(g - colors.g) + Math.abs(b - colors.b)
      const inside = Math.abs(r - rr / samples) + Math.abs(g - rg / samples) + Math.abs(b - rb / samples)
      if (outside < 72 && outside + 24 < inside) continue
    }
    for (let k = 0; k < tail; k++) alpha[queue[k]] = 255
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
for (let d = 0; d < colorWeight.length; d++) colorWeight[d] = Math.exp(-d * d / (2 * 63 * 63))
for (let i = 0; i < 256; i++) {
  const t = Math.max(0, Math.min(1, (i - 76) / 104))
  smoothAlpha[i] = Math.round(255 * t * t * (3 - 2 * t))
  if (i < 242) spillWeight[i] = Math.pow(1 - i / 242, .75)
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

// Fast 2-pass Chamfer (10/14) die-cut white sticker border (#FFFFFF) + soft warm offset shadow (~2ms on 240px)
function addDieCutBorder(view, borderPx = 6) {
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
        if (a >= 96) dist[dRow + x] = 0
      }
    }
  }

  // Close isolated 1px pinholes inside solid foreground using surrounding RGB
  for (let y = pad + 1; y < pad + ch - 1; y++) {
    const row = y * outW
    for (let x = pad + 1; x < pad + cw - 1; x++) {
      const i = row + x
      const p = i * 4
      if (out[p + 3] >= 128) continue
      const u = (i - outW) * 4, d = (i + outW) * 4, l = p - 4, r = p + 4
      if (out[u + 3] >= 200 && out[d + 3] >= 200 && out[l + 3] >= 200 && out[r + 3] >= 200) {
        out[p] = (out[u] + out[d] + out[l] + out[r] + 2) >> 2
        out[p + 1] = (out[u + 1] + out[d + 1] + out[l + 1] + out[r + 1] + 2) >> 2
        out[p + 2] = (out[u + 2] + out[d + 2] + out[l + 2] + out[r + 2] + 2) >> 2
        out[p + 3] = 255
        dist[i] = 0
      }
    }
  }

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
  const shiftIdx = offset * outW
  for (let i = 0, p = 0; i < n; i++, p += 4) {
    const fa = out[p + 3]
    if (fa === 255) continue
    const d = dist[i]
    let ba = 0
    if (d <= bw10 - 8) {
      ba = 255
    } else if (d <= maxD) {
      const t = Math.max(0, Math.min(1, (bw10 + 9 - d) / 17))
      ba = (255 * t * t * (3 - 2 * t) + .5) | 0
    }
    let sa = 0
    if (ba < 255 && i >= shiftIdx) {
      const ds = dist[i - shiftIdx]
      if (ds <= bw10 + spread10) {
        const f = Math.max(0, Math.min(1, 1 - Math.max(0, ds - bw10) / spread10))
        sa = (52 * f * f + .5) | 0
      }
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
      const filledAlpha = fillInteriorHoles40(rawAlpha.slice(), view, cleanMask.crop, origAlpha)
      const filledMask = cleanMask.crop ? { alpha: filledAlpha, crop: cleanMask.crop } : filledAlpha
      const soft = matte.applyMaskSoft(view, filledMask)
      if (!soft || !guideEdges(view, soft, flatWhite)) return matte.rejectPreview(frame, mask)
      refineEdgesAndPolish(view)
      const stickerView = flatWhite ? view : addDieCutBorder(view, Math.max(5, Math.round(side * 0.025)))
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
  refineEdgesAndPolish, addDieCutBorder
}
