// A preview is advisory. A completed photograph must still match it before
// the label can enter the editable candidate list. Never retain camera frames.
const grocery = require('./grocery')
const quick = require('./quick')
const SIZE = 160
const STALE_MS = 420

function overview(frame) {
  const { width, height, data } = frame || {}
  if (!Number.isInteger(width) || !Number.isInteger(height) || Math.min(width, height) < 64 ||
      !data || data.byteLength !== width * height * 4) return null
  const src = new Uint8Array(data)
  const dst = new Uint8ClampedArray(SIZE * SIZE * 4)
  const scale = SIZE / Math.max(width, height)
  const w = Math.round(width * scale), h = Math.round(height * scale)
  const left = (SIZE - w) >> 1, top = (SIZE - h) >> 1
  for (let y = 0; y < h; y++) {
    const row = Math.floor((y + .5) * height / h) * width
    let p = ((top + y) * SIZE + left) * 4
    for (let x = 0; x < w; x++) {
      const i = (row + Math.floor((x + .5) * width / w)) * 4
      dst[p++] = src[i]
      dst[p++] = src[i + 1]
      dst[p++] = src[i + 2]
      dst[p++] = 255
    }
  }
  return dst
}

// Mean color per 10px cell. Averaging resists sensor noise and tiny shifts,
// while a per-cell bound catches a subject moving against a fixed background.
function signature(pixels) {
  const cells = new Uint8Array(16 * 16 * 3)
  let n = 0
  for (let y = 0; y < SIZE; y += 10) {
    for (let x = 0; x < SIZE; x += 10) {
      let r = 0, g = 0, b = 0
      for (let dy = 1; dy < 10; dy += 2) {
        let i = ((y + dy) * SIZE + x + 1) * 4
        for (let dx = 1; dx < 10; dx += 2, i += 8) {
          r += pixels[i]
          g += pixels[i + 1]
          b += pixels[i + 2]
        }
      }
      cells[n++] = r / 25
      cells[n++] = g / 25
      cells[n++] = b / 25
    }
  }
  return cells
}

function same(a, b) {
  if (!a || !b || a.length !== b.length) return false
  let sum = 0, changed = 0
  for (let i = 0; i < a.length; i++) {
    const d = Math.abs(a[i] - b[i])
    if (d > 35 && ++changed > 24) return false
    sum += d
  }
  return sum < a.length * 9
}

function tracking(scope, update, dish = false, predict) {
  let previous, stable, busy = false, stopped = false, next = 0, epoch = 0, expiry
  function reset() {
    clearTimeout(expiry)
    epoch++
    previous = null
    if (stable) update('')
    stable = null
  }
  function touch(now) {
    stable.at = now
    clearTimeout(expiry)
    expiry = setTimeout(reset, STALE_MS)
  }
  async function inspect(frame) {
    const now = Date.now()
    if (stopped || (now < next && !stable && !busy)) return
    // Stop offering a previous label as soon as the subject moves, even
    // during the inference throttle. Stable frames only need a signature.
    if (!busy) next = now + 120
    const pixels = overview(frame)
    if (!pixels) return reset()
    const sample = signature(pixels)
    if (stable && now - stable.at <= STALE_MS && same(stable.sample, sample)) {
      touch(now)
      return
    }
    if (stable || (previous && (!same(previous.sample, sample) || now - previous.at > STALE_MS))) reset()
    if (busy) return
    const ticket = epoch
    if (!previous) previous = { sample, at: now }
    let remember
    busy = true
    try {
      const cancelled = () => stopped || ticket !== epoch
      const match = dish ? quick.match(pixels, true) || await predict?.(frame, cancelled, previous?.name)
        : await grocery.recognize(pixels, scope, fn => { remember = fn }, cancelled)
      if (stopped || ticket !== epoch) return
      const confident = (dish && match?.stable) || match?.source === 'dish' || (match?.score >= .74 && match?.margin >= .09)
      if (!match?.name || !confident || Date.now() - now > (dish ? 360 : 180)) {
        next = now + 320
        return reset()
      }
      if (previous?.name === match.name && previous.source === match.source && same(previous.sample, sample)) {
        stable = { match, sample, remember, started: previous.at }
        touch(now)
        update(match.name)
      }
      previous = { name: match.name, source: match.source, sample, at: now }
    } finally {
      busy = false
    }
  }
  return {
    frame(frame) { return inspect(frame).catch(reset) },
    current() { return stable && !stopped && Date.now() - stable.at <= STALE_MS ? stable : null },
    stop() { stopped = true; reset() }
  }
}

function reuse(preview, pixels, onFeatures) {
  if (!preview || Date.now() - preview.at > 1600 || !same(preview.sample, signature(pixels))) return null
  if (preview.remember && onFeatures) onFeatures(preview.remember)
  return preview.match
}

module.exports = { tracking, reuse, overview }
