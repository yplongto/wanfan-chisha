// Fast on-device HD cutout polish for <50ms instant sticker previews:
// 1. Primary-subject center-prior 40x40 connected-component isolation (prunes corner scraps)
// 2. 288px RGB-edge-guided alpha snap + crisp smoothstep transition
// 3. Fast foreground edge color decontamination (eliminates murky dark desk halos)
// 4. Foreground-only adaptive brightening + highlight protection via 256-entry LUT
const matte = require('../utils/frame-matte')

// Precomputed 40x40 center-proximity Gaussian weight table
const CW40 = new Float32Array(1600)
for (let y = 0; y < 40; y++) {
  const dy = (y + .5) / 20 - 1
  for (let x = 0; x < 40; x++) {
    const dx = (x + .5) / 20 - 1
    CW40[y * 40 + x] = Math.exp(-(dx * dx + dy * dy) / (2 * .56 * .56))
  }
}

function isolateMask40(mask) {
  const raw = mask?.alpha || mask
  if (raw?.length !== 1600) return mask
  const labels = new Int16Array(1600)
  const queue = new Int16Array(1600)
  const comps = []
  let nextId = 0
  for (let i = 0; i < 1600; i++) {
    if (raw[i] < 104 || labels[i]) continue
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
          if (raw[np] >= 104 && !labels[np]) {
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
  if (comps.length <= 1) return mask
  comps.sort((a, b) => b.score - a.score)
  const primary = comps[0]
  const keep = new Set([primary.id])
  for (let k = 1; k < comps.length; k++) {
    const c = comps[k]
    if (c.scrap) continue
    const gap = Math.max(c.x0 - primary.x1, primary.x0 - c.x1, c.y0 - primary.y1, primary.y0 - c.y1, 0)
    // Preserve centered, strictly-interior multi-pack / paired items placed right next to primary
    if (c.borderFrac === 0 && c.area >= primary.area * .35 && c.centerFrac >= .30 && gap <= 3 && c.meanA >= .65) {
      keep.add(c.id)
      continue
    }
    if (c.area >= primary.area * .08) continue
    if (gap <= 1 && c.meanA >= .58 && c.area >= 4) keep.add(c.id)
  }
  if (keep.size === comps.length) return mask
  const out = new Uint8Array(1600)
  for (let y = 0; y < 40; y++) {
    for (let x = 0; x < 40; x++) {
      const p = y * 40 + x
      if (keep.has(labels[p])) { out[p] = raw[p]; continue }
      if (labels[p]) continue
      // Preserve 1-cell soft antialiased halo around kept components only
      let near = false
      for (let dy = -1; dy <= 1 && !near; dy++) {
        const ny = y + dy
        if (ny < 0 || ny >= 40) continue
        for (let dx = -1; dx <= 1; dx++) {
          const nx = x + dx
          if (nx >= 0 && nx < 40 && keep.has(labels[ny * 40 + nx])) { near = true; break }
        }
      }
      if (near) out[p] = raw[p]
    }
  }
  return mask.crop ? { alpha: out, crop: mask.crop } : out
}

function refineEdgesAndPolish(view) {
  const { width: w, height: h, data: px } = view
  const n = w * h
  // 1. Collect foreground stats & mean interior RGB for fast edge decontamination + brightening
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
  if (fgCount < 64) return
  fgR /= fgCount; fgG /= fgCount; fgB /= fgCount
  if (bgCount > 32) { bgR /= bgCount; bgG /= bgCount; bgB /= bgCount }

  // 2. Local foreground-color decontamination along semi-transparent edges (removes gray desk halo!)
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
        const weight = Math.pow(1 - a / 242, .75)
        const inv = 1 - weight
        px[p] = (px[p] * inv + (sr / cnt) * weight + .5) | 0
        px[p + 1] = (px[p + 1] * inv + (sg / cnt) * weight + .5) | 0
        px[p + 2] = (px[p + 2] * inv + (sb / cnt) * weight + .5) | 0
      } else if (bgCount > 32) {
        // Snap weak edge pixels whose RGB closely matches outer background cleanly to transparent
        const dBg = Math.abs(px[p] - bgR) + Math.abs(px[p + 1] - bgG) + Math.abs(px[p + 2] - bgB)
        const dFg = Math.abs(px[p] - fgR) + Math.abs(px[p + 1] - fgG) + Math.abs(px[p + 2] - fgB)
        if (a < 120 && dBg * 1.45 < dFg) { px[p] = px[p + 1] = px[p + 2] = px[p + 3] = 0 }
      }
    }
  }

  // 3. Adaptive studio brightening LUT (skips flat synthetic graphics with low variance)
  const meanL = lSum / fgCount
  const stdL = Math.sqrt(Math.max(0, lSq / fgCount - meanL * meanL))
  if (stdL < 7) return
  let acc = 0, p50 = meanL
  const half = fgCount >> 1
  for (let v = 0; v < 256; v++) {
    acc += hist[v]
    if (acc >= half) { p50 = v; break }
  }
  if (p50 >= 172) return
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
  try {
    const cleanMask = mask && matte.usable(mask) ? isolateMask40(mask) : null
    if (!cleanMask || !matte.usable(cleanMask)) return matte.preview(frame, mask)
    // Prefer higher-resolution 288px local preview; gracefully fall back to 224px if PNG exceeds cap
    for (const side of [288, 224]) {
      const view = matte.sample(frame, side)
      if (!view) return ''
      if (!matte.applyMask(view, cleanMask)) return ''
      refineEdgesAndPolish(view)
      const url = encodePng(view)
      if (url) return url
    }
    return ''
  } catch (_) {
    return matte.preview(frame, mask)
  }
}

module.exports = { render, isolateMask40, refineEdgesAndPolish }
