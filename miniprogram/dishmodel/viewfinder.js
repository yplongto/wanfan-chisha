const { primarySide, primaryMask } = require('../utils/frame-matte')

// Convert the sensor frame to the same square crops used for stills.
// The frame buffer belongs to WeChat. Finish copying before the first yield.
function crop(frame, detail) {
  const { width, height, data } = frame
  const src = new Uint8Array(data)
  const pixels = new Uint8ClampedArray(160 * 160 * 4)
  const short = Math.min(width, height), wide = width > height * 1.12
  const side = detail ? (wide ? width : short) * .8 : primarySide(width, height)
  const left = (width - side) / 2, top = (height - side) / 2 - (wide && detail ? short * .05 : 0)
  const y0 = Math.max(0, Math.round(-top * 160 / side))
  const y1 = Math.min(160, Math.round((height - top) * 160 / side))
  const step = side / 160
  for (let y = y0; y < y1; y++) {
    const sy = Math.max(0, Math.min(height - 1, top + (y + .5) * step - .5))
    const row = Math.floor(sy), dy = sy - row, next = Math.min(row + 1, height - 1)
    for (let x = 0, p = y * 640; x < 160; x++, p += 4) {
      const sx = Math.max(0, Math.min(width - 1, left + (x + .5) * step - .5))
      const col = Math.floor(sx), dx = sx - col, dc = col + 1 < width ? 4 : 0
      const a = (row * width + col) * 4, b = (next * width + col) * 4
      for (let k = 0; k < 3; k++) {
        pixels[p + k] = (src[a + k] * (1 - dx) + src[a + k + dc] * dx) * (1 - dy) +
          (src[b + k] * (1 - dx) + src[b + k + dc] * dx) * dy
      }
      pixels[p + 3] = 255
    }
  }
  return { pixels, frame: [0, y0, 160, y1 - y0] }
}

async function recognize(frame, cancelled, inspect, rivals, choose, overview, foodnet, options) {
  if (cancelled() || Math.min(frame.width, frame.height) < 96) return null
  const primary = crop(frame, false)
  let detail
  const withMask = result => result.mask ? { ...result, mask: primaryMask(result.mask, frame) } : result
  if (foodnet?.available?.()) {
    const fnA = foodnet.infer(primary.pixels, options?.wantMatte !== false, { wasmOnly: true })
    if (cancelled()) return null
    let first = fnA && foodnet.decide(fnA, null, options)
    if (first && !first.needObjectCheck) {
      if (first.table || (first.stable && !first.tentative)) return withMask(first)
      const colorful = require('../utils/meal-scene').appearance(overview || primary.pixels, true)
      if (colorful) return withMask(first.mask ? { ...colorful, mask: first.mask } : colorful)
      detail = crop(frame, true)
      const fnB = foodnet.infer(detail.pixels, false, { wasmOnly: true })
      if (cancelled()) return null
      const combined = foodnet.decide(fnA, fnB, options)
      if (combined?.needObjectCheck) first = null
      if (combined && !combined.needObjectCheck && (combined.table || combined.stable)) return withMask(combined)
    }
    if (fnA) {
      const mask = options?.wantMatte !== false && fnA.mask ? primaryMask(fnA.mask, frame) : null
      if (first && !first.needObjectCheck && first.name) return mask ? { ...first, mask } : first
      return mask ? { name: '', source: 'mask', mask } : null
    }
  }
  // The legacy path may need both views after yielding the native frame.
  if (!detail) detail = crop(frame, true)
  const a = await inspect(primary, false, cancelled, true)
  if (!cancelled() && a?.table && a.winner?.kind !== '宠物') return { table: true, source: 'table' }
  if (cancelled() || !a?.meal || a.meal.affinity < .6 || (a.winner && !rivals(a.winner))) return null
  const first = choose(a.meal)
  if (!first || first.tentative) {
    const colorful = require('../utils/meal-scene').appearance(overview || primary.pixels, true)
    if (colorful) return colorful
  }
  if (!first?.stable) return null
  // Only one look is needed for an unambiguous subject. Otherwise verify
  // the tighter crop before showing the live title.
  if (!first.tentative) return first
  const b = await inspect(detail, false, cancelled, true)
  if (cancelled() || !b?.meal || (b.winner && !rivals(b.winner))) return null
  const combined = choose(a.meal, b.meal)
  return combined?.stable && combined.name === first.name && choose(b.meal)?.name === first.name ? combined : null
}

module.exports = { recognize, crop }
