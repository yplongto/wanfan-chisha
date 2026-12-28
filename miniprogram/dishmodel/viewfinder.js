const { primarySide, primaryMask } = require('../utils/frame-matte')
const mealScene = require('../utils/meal-scene')

const _c0 = new Int32Array(160), _c1 = new Int32Array(160)
const _dx = new Int32Array(160), _ex = new Int32Array(160)
const _fx = new Float32Array(160)
const _recPrimary = new Uint8ClampedArray(160 * 160 * 4)
const _recDetail = new Uint8ClampedArray(160 * 160 * 4)

// Convert the sensor frame to the same square crops used for stills.
// The frame buffer belongs to WeChat. Finish copying before the first yield.
function crop(frame, detail, outBuf) {
  const { width, height, data } = frame
  const src = ArrayBuffer.isView(data) ? new Uint8Array(data.buffer, data.byteOffset, data.byteLength) : new Uint8Array(data)
  const pixels = outBuf || new Uint8ClampedArray(160 * 160 * 4)
  const short = Math.min(width, height), wide = width > height * 1.12
  const side = detail ? (wide ? width : short) * .8 : primarySide(width, height)
  const left = (width - side) / 2, top = (height - side) / 2 - (wide && detail ? short * .05 : 0)
  const y0 = Math.max(0, Math.round(-top * 160 / side))
  const y1 = Math.min(160, Math.round((height - top) * 160 / side))
  if (outBuf) {
    if (y0 > 0) pixels.fill(0, 0, y0 * 640)
    if (y1 < 160) pixels.fill(0, y1 * 640)
  }
  const step = side / 160
  const supersample = step >= 1.8 && height > 1
  const stride = width * 4
  if (supersample) {
    const xMax = (width - 1) * 256, yMax = (height - 1) * 256, wLim = width - 2, hLim = height - 2
    for (let x = 0; x < 160; x++) {
      const xa = Math.max(0, Math.round((left + (x + .25) * step - .5) * 256))
      const xb = Math.min(xMax, Math.round((left + (x + .75) * step - .5) * 256))
      const c0 = Math.min(wLim, xa >> 8), c1 = Math.min(wLim, xb >> 8)
      _c0[x] = c0 * 4
      _c1[x] = c1 * 4
      _dx[x] = xa - (c0 << 8)
      _ex[x] = xb - (c1 << 8)
    }
    for (let y = y0; y < y1; y++) {
      const ya = Math.max(0, Math.min(yMax, Math.round((top + (y + .25) * step - .5) * 256)))
      const yb = Math.max(0, Math.min(yMax, Math.round((top + (y + .75) * step - .5) * 256)))
      const r0 = Math.min(hLim, ya >> 8), r1 = Math.min(hLim, yb >> 8)
      const dy = ya - (r0 << 8), idy = 256 - dy
      const ey = yb - (r1 << 8), iey = 256 - ey
      const r0a = r0 * stride, r0b = r0a + stride
      const r1a = r1 * stride, r1b = r1a + stride
      for (let x = 0, p = y * 640; x < 160; x++, p += 4) {
        const dx = _dx[x], idx = 256 - dx, ex = _ex[x], iex = 256 - ex
        const c0 = _c0[x], c1 = _c1[x]
        const w00 = idx * idy, w01 = dx * idy, w10 = idx * dy, w11 = dx * dy
        const e00 = iex * idy, e01 = ex * idy, e10 = iex * dy, e11 = ex * dy
        const v00 = idx * iey, v01 = dx * iey, v10 = idx * ey, v11 = dx * ey
        const q00 = iex * iey, q01 = ex * iey, q10 = iex * ey, q11 = ex * ey
        let i = r0a + c0
        let s0 = src[i] * w00 + src[i + 4] * w01
        let s1 = src[i + 1] * w00 + src[i + 5] * w01
        let s2 = src[i + 2] * w00 + src[i + 6] * w01
        i = r0b + c0
        s0 += src[i] * w10 + src[i + 4] * w11
        s1 += src[i + 1] * w10 + src[i + 5] * w11
        s2 += src[i + 2] * w10 + src[i + 6] * w11
        i = r0a + c1
        s0 += src[i] * e00 + src[i + 4] * e01
        s1 += src[i + 1] * e00 + src[i + 5] * e01
        s2 += src[i + 2] * e00 + src[i + 6] * e01
        i = r0b + c1
        s0 += src[i] * e10 + src[i + 4] * e11
        s1 += src[i + 1] * e10 + src[i + 5] * e11
        s2 += src[i + 2] * e10 + src[i + 6] * e11
        i = r1a + c0
        s0 += src[i] * v00 + src[i + 4] * v01
        s1 += src[i + 1] * v00 + src[i + 5] * v01
        s2 += src[i + 2] * v00 + src[i + 6] * v01
        i = r1b + c0
        s0 += src[i] * v10 + src[i + 4] * v11
        s1 += src[i + 1] * v10 + src[i + 5] * v11
        s2 += src[i + 2] * v10 + src[i + 6] * v11
        i = r1a + c1
        s0 += src[i] * q00 + src[i + 4] * q01
        s1 += src[i + 1] * q00 + src[i + 5] * q01
        s2 += src[i + 2] * q00 + src[i + 6] * q01
        i = r1b + c1
        s0 += src[i] * q10 + src[i + 4] * q11
        s1 += src[i + 1] * q10 + src[i + 5] * q11
        s2 += src[i + 2] * q10 + src[i + 6] * q11
        pixels[p] = (s0 + 131072) >> 18
        pixels[p + 1] = (s1 + 131072) >> 18
        pixels[p + 2] = (s2 + 131072) >> 18
        pixels[p + 3] = 255
      }
    }
  } else {
    for (let x = 0; x < 160; x++) {
      const sx = Math.max(0, Math.min(width - 1, left + (x + .5) * step - .5))
      const col = Math.floor(sx)
      _c0[x] = col * 4
      _c1[x] = col + 1 < width ? 4 : 0
      _fx[x] = sx - col
    }
    for (let y = y0; y < y1; y++) {
      const sy = Math.max(0, Math.min(height - 1, top + (y + .5) * step - .5))
      const row = Math.floor(sy), dy = sy - row, idy = 1 - dy
      const ra = row * stride, rb = (row + 1 < height ? row + 1 : height - 1) * stride
      for (let x = 0, p = y * 640; x < 160; x++, p += 4) {
        const c0 = _c0[x], dc = _c1[x], dx = _fx[x], idx = 1 - dx
        const a = ra + c0, b = rb + c0
        pixels[p] = (src[a] * idx + src[a + dc] * dx) * idy + (src[b] * idx + src[b + dc] * dx) * dy
        pixels[p + 1] = (src[a + 1] * idx + src[a + dc + 1] * dx) * idy + (src[b + 1] * idx + src[b + dc + 1] * dx) * dy
        pixels[p + 2] = (src[a + 2] * idx + src[a + dc + 2] * dx) * idy + (src[b + 2] * idx + src[b + dc + 2] * dx) * dy
        pixels[p + 3] = 255
      }
    }
  }
  return { pixels, frame: [0, y0, 160, y1 - y0] }
}

async function recognize(frame, cancelled, inspect, rivals, choose, overview, foodnet, options) {
  if (cancelled() || Math.min(frame.width, frame.height) < 96) return null
  const useFoodNet = Boolean(foodnet?.available?.())
  if (useFoodNet && foodnet.ready?.() === false && foodnet.loading?.()) return null
  const primary = crop(frame, false, useFoodNet ? _recPrimary : null)
  let detail
  const withMask = result => result.mask ? { ...result, mask: primaryMask(result.mask, frame) } : result
  if (useFoodNet) {
    const fnA = foodnet.infer(primary.pixels, options?.wantMatte !== false, { wasmOnly: true })
    if (cancelled()) return null
    let first = fnA && foodnet.decide(fnA, null, options)
    if (first && !first.needObjectCheck) {
      if (first.table || (first.stable && !first.tentative)) return withMask(first)
      const colorful = mealScene.appearance(overview || primary.pixels, true)
      if (colorful) return withMask(first.mask ? { ...colorful, mask: first.mask } : colorful)
      detail = crop(frame, true, _recDetail)
      const fnB = foodnet.infer(detail.pixels, false, { wasmOnly: true })
      if (cancelled()) return null
      const combined = foodnet.decide(fnA, fnB, options)
      if (combined?.needObjectCheck || combined?.kind === '宠物' || combined?.kind === '生活用品') first = null
      else if (combined?.table || combined?.stable) return withMask(combined)
      else if (combined?.name?.trim()) return withMask({ ...combined, tentative: true })
    }
    if (fnA) {
      const mask = options?.wantMatte !== false && fnA.mask ? primaryMask(fnA.mask, frame) : null
      if (first && !first.needObjectCheck && first.name) return mask ? { ...first, mask } : first
      return mask ? { name: '', source: 'mask', mask } : null
    }
    if (foodnet.ready?.()) return null
  }
  // The legacy path may need both views after yielding the native frame.
  const ownPrimary = useFoodNet ? { pixels: primary.pixels.slice(), frame: primary.frame } : primary
  const ownDetail = detail ? { pixels: detail.pixels.slice(), frame: detail.frame } : crop(frame, true)
  const a = await inspect(ownPrimary, false, cancelled, true)
  if (!cancelled() && a?.table && a.winner?.kind !== '宠物') return { table: true, source: 'table' }
  if (cancelled() || !a?.meal || a.meal.affinity < .6 || (a.winner && !rivals(a.winner))) return null
  const first = choose(a.meal)
  if (!first || first.tentative) {
    const colorful = mealScene.appearance(overview || ownPrimary.pixels, true)
    if (colorful) return colorful
  }
  if (!first?.stable) return null
  // Only one look is needed for an unambiguous subject. Otherwise verify
  // the tighter crop before showing the live title.
  if (!first.tentative) return first
  const b = await inspect(ownDetail, false, cancelled, true)
  if (cancelled() || !b?.meal || (b.winner && !rivals(b.winner))) return null
  const combined = choose(a.meal, b.meal)
  return combined?.stable && combined.name === first.name && choose(b.meal)?.name === first.name ? combined : null
}

module.exports = { recognize, crop }
