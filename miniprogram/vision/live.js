// Never retain the native buffer. Keep a single reduced scene in memory
// while the camera is active. A full still must independently match it.
const matte = require('../utils/frame-matte')
const { appearance } = require('../utils/meal-scene')
const { recall } = require('./recipe-memory')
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

function tracking(scope, update, dish = false, predict, recipes, maskFor, classify) {
  let recent, prepared, preparing, previous, stable, prepareAfter = 0, busy = false, stopped = false, next = 0, epoch = 0, expiry
  function render(view, match, at) {
    const jpeg = matte.original(view)
    if (!jpeg) return null
    let mask = match.mask
    if (dish && !match.table && !mask && maskFor) {
      try { mask = maskFor(view) } catch (_) { /* optional */ }
    }
    const sticker = match.table ? '' : matte.preview(view, mask)
    return { at, jpeg, sticker }
  }
  // If the strict live-title model declined, run the ordinary photo
  // pipeline while the same subject remains still. These suggestions
  // stay private until the shutter and never bypass the object checks.
  async function prepare(copy, sample, at) {
    const token = preparing = {}
    prepareAfter = at + 320
    const cancelled = () => stopped || preparing !== token || !recent || !same(sample, recent.sample)
    const jpeg = matte.original(copy)
    if (!jpeg) { preparing = null; return }
    try {
      let remember, draw
      const result = await classify(jpeg, { dish, sensor: copy, scope, recipes, cancelled,
        onFeatures: fn => { remember = fn }, onSticker: fn => { draw = fn } })
      if (cancelled() || Date.now() - at > 240 || !result?.name || result.kind !== '食物') return
      const sticker = draw?.() || ''
      if (!cancelled()) prepared = { jpeg, sticker, match: result, sample, at, remember, reviewed: true }
    } finally {
      if (preparing === token) preparing = null
    }
  }
  function reset() {
    clearTimeout(expiry)
    epoch++
    preparing = prepared = previous = null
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
    if (stopped) return
    // A missed recognition may still use the current frame as a text-only
    // photo. Never reuse its predecessor across movement or a long gap.
    // Stop offering a previous label as soon as the subject moves, even
    // during the inference throttle. Stable frames only need a signature.
    const throttled = now < next
    const pixels = overview(frame)
    if (!pixels) { recent = null; return reset() }
    const sample = signature(pixels)
    if (stable && now - stable.at <= STALE_MS && same(stable.sample, sample)) {
      if (now - stable.renderedAt > 180) {
        stable.renderedAt = now
        const view = matte.sample(frame)
        if (view) stable.shot = render(view, stable.match, now)
      }
      touch(now)
      return
    }
    if (stable || (previous && (!same(previous.sample, sample) || now - previous.at > STALE_MS))) reset()
    const follows = recent && now - recent.at <= 150 && same(recent.sample, sample)
    const copy = matte.sample(frame)
    recent = copy ? { view: copy, sample, at: now, follows: !!follows } : null
    if (!follows) { preparing = prepared = null; prepareAfter = 0 }
    if (prepared && now - prepared.at > 210) prepared = null
    if (!busy && throttled && follows && now >= prepareAfter && !previous && classify && !prepared && !preparing) {
      return prepare(copy, sample, now)
    }
    if (busy || throttled || preparing || prepared) return
    next = now + 120
    const ticket = epoch
    if (!previous) previous = { sample, at: now }
    let remember
    const view = previous.checked ? copy : null
    busy = true
    try {
      const cancelled = () => stopped || ticket !== epoch
      const learn = fn => { remember = fn }
      const match = dish ? recall(pixels, { scope, recipes, onFeatures: learn }) ||
        quick.match(pixels, true) || await predict?.(frame, cancelled, previous?.name, pixels)
        : await grocery.recognize(pixels, scope, learn, cancelled) || appearance(pixels, false)
      if (stopped || ticket !== epoch) return
      const confident = match?.table || match?.source === 'vegetable' || (dish && match?.stable) || match?.source === 'dish' || (match?.score >= .74 && match?.margin >= .09)
      if ((!match?.name && !match?.table) || !confident || Date.now() - now > (dish ? 360 : 180)) {
        next = now + 320
        return reset()
      }
      if (previous.checked && previous.name === match.name && previous.source === match.source && same(previous.sample, sample)) {
        stable = { match, sample, remember, started: previous.at, renderedAt: now, shot: view && render(view, match, now) }
        recent = null
        touch(now)
        update(match.name || '')
      }
      previous = { checked: true, name: match.name, source: match.source, sample, at: now }
    } finally {
      busy = false
    }
  }
  return {
    frame(frame) { return inspect(frame).catch(reset) },
    // Only the final two frames need agree on the picture for an
    // unclassified snapshot. It never supplies a name or a saved cover.
    capture() {
      if (stopped || !recent?.follows || Date.now() - recent.at > 100) return null
      const jpeg = matte.original(recent.view)
      return jpeg ? { jpeg, at: recent.at, view: recent.view } : null
    },
    snapshot() {
      if (!stopped && prepared && recent?.follows && Date.now() - prepared.at <= 240 &&
          Date.now() - recent.at <= 100 && same(prepared.sample, recent.sample)) return prepared
      if (!stable?.shot || stopped || Date.now() - stable.at > 115 || Date.now() - stable.shot.at > 240) return null
      return { ...stable.shot, confirmedAt: stable.at, match: stable.match, remember: stable.remember }
    },
    current() { return stable && !stopped && Date.now() - stable.at <= STALE_MS ? stable : null },
    stop() { stopped = true; recent = null; reset() }
  }
}

function reuse(preview, pixels, onFeatures) {
  if (!preview || Date.now() - preview.at > 1600 || !same(preview.sample, signature(pixels))) return null
  if (preview.remember && onFeatures) onFeatures(preview.remember)
  return preview.match
}

module.exports = { tracking, reuse, overview }
