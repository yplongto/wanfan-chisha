const matte = require('../utils/frame-matte')
const { appearance } = require('../utils/meal-scene')
const { recall } = require('./recipe-memory')
const grocery = require('./grocery')
const quick = require('./quick')
const SIZE = 160, STALE_MS = 420, SAMPLE_MS = 55, STABLE_SAMPLE_MS = 95, INFER_MS = 120, STEADY_RECHECK_MS = 340

function quickSig(f) {
  const { width: w, height: h, data: d } = f || {}
  if (!Number.isInteger(w) || !Number.isInteger(h) || Math.min(w, h) < 64 || !d || d.byteLength !== w * h * 4) return null
  const src = ArrayBuffer.isView(d) ? new Uint8Array(d.buffer, d.byteOffset, d.byteLength) : new Uint8Array(d)
  const c = new Uint8Array(768)
  for (let y = 0, n = 0; y < 16; y++) {
    const r = Math.floor((y + .5) * h / 16) * w
    for (let x = 0; x < 16; x++) {
      const i = (r + Math.floor((x + .5) * w / 16)) * 4
      c[n++] = src[i]; c[n++] = src[i + 1]; c[n++] = src[i + 2]
    }
  }
  return c
}

function overview(frame) {
  const { width, height, data } = frame || {}
  if (!Number.isInteger(width) || !Number.isInteger(height) || Math.min(width, height) < 64 ||
      !data || data.byteLength !== width * height * 4) return null
  const src = new Uint8Array(data), dst = new Uint8ClampedArray(SIZE * SIZE * 4)
  const scale = SIZE / Math.max(width, height), w = Math.round(width * scale), h = Math.round(height * scale)
  const left = (SIZE - w) >> 1, top = (SIZE - h) >> 1
  for (let y = 0; y < h; y++) {
    const row = Math.floor((y + .5) * height / h) * width
    let p = ((top + y) * SIZE + left) * 4
    for (let x = 0; x < w; x++) {
      const i = (row + Math.floor((x + .5) * width / w)) * 4
      dst[p++] = src[i]; dst[p++] = src[i + 1]; dst[p++] = src[i + 2]; dst[p++] = 255
    }
  }
  return dst
}

function signature(pixels) {
  const cells = new Uint8Array(768)
  let n = 0
  for (let y = 0; y < SIZE; y += 10) for (let x = 0; x < SIZE; x += 10) {
    let r = 0, g = 0, b = 0
    for (let dy = 1; dy < 10; dy += 2) {
      let i = ((y + dy) * SIZE + x + 1) * 4
      for (let dx = 1; dx < 10; dx += 2, i += 8) { r += pixels[i]; g += pixels[i + 1]; b += pixels[i + 2] }
    }
    cells[n++] = r / 25; cells[n++] = g / 25; cells[n++] = b / 25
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

function tracking(scope, update, dish = false, predict, recipes, maskFor, render) {
  let recent, previous, stable, latest, busy = false, stopped = false
  let nextSample = 0, nextInfer = 0, epoch = 0, expiry
  const frameLimit = dish ? 448 : 640

  function makeSticker(view, match, fallbackMask) {
    if (match?.table) return ''
    let mask = match?.mask || fallbackMask
    if (!mask && match && maskFor) try { mask = maskFor(view) } catch (_) {}
    return render?.(view, mask) || matte.preview(view, mask)
  }

  function encodeFresh(view, match, fallbackMask) {
    const jpeg = matte.original(view, frameLimit)
    return jpeg ? { jpeg, sticker: makeSticker(view, match, fallbackMask) } : null
  }

  function reset() {
    clearTimeout(expiry); epoch++; previous = latest = null
    if (stable) update('')
    stable = null
  }

  function touch(now) {
    stable.at = now; clearTimeout(expiry); expiry = setTimeout(reset, STALE_MS)
  }

  async function inspect(frame) {
    const now = Date.now()
    if (stopped) return
    const qSig = quickSig(frame)
    if (!qSig) { recent = null; return reset() }
    if (stable && now < nextSample && now - stable.at < STABLE_SAMPLE_MS && same(stable.qSig, qSig)) return
    const pixels = overview(frame)
    if (!pixels) { recent = null; return reset() }
    const sample = signature(pixels)
    const steady = stable && now - stable.at <= STALE_MS && same(stable.sample, sample)
    const follows = recent && now - recent.at <= 450 && same(recent.sample, sample)
    if (!recent || now >= nextSample || !follows || (steady && now - recent.at >= STABLE_SAMPLE_MS)) {
      nextSample = now + (steady ? STABLE_SAMPLE_MS : SAMPLE_MS)
      const copy = matte.sample(frame, frameLimit)
      recent = copy ? { view: copy, sample, at: now, follows: !!follows } : null
    }
    if (steady) { stable.qSig = qSig; touch(now); return }
    if (stable || (previous && (!same(previous.sample, sample) || now - previous.at > STALE_MS))) reset()
    if (busy || now < nextInfer) return

    nextInfer = now + INFER_MS
    const ticket = epoch
    if (!previous) previous = { sample, at: now }
    let remember
    busy = true
    try {
      const cancelled = () => stopped || ticket !== epoch
      const learn = fn => { remember = fn }
      const safeView = recent?.view
      let match
      if (dish) {
        match = recall(pixels, { scope, recipes, onFeatures: learn }) ||
          quick.match(pixels, true) || await predict?.(frame, cancelled, previous?.name, pixels)
      } else {
        const hasMem = !!(scope?.examples?.length || scope?.stock?.length)
        const fast = !hasMem && safeView && !quick.match(pixels) ? await predict?.(safeView, cancelled, previous?.name, pixels) : null
        match = fast?.name ? fast
          : (fast ? null : await grocery.recognize(pixels, scope, learn, cancelled)) ||
            appearance(pixels, false) || fast ||
            (hasMem && safeView ? await predict?.(safeView, cancelled, previous?.name, pixels) : null)
      }
      if (stopped || ticket !== epoch) return
      latest = match?.mask || match?.name || match?.table ? { match, sample, at: now, remember } : null
      const confident = match?.table || match?.source === 'vegetable' ||
        (dish && match?.stable) || match?.source === 'dish' ||
        (match?.source === 'pantry' && !match.tentative && match.kind !== '宠物') ||
        (match?.score >= .74 && match?.margin >= .09)
      if ((!match?.name && !match?.table) || !confident || Date.now() - now > (dish ? 360 : 220)) {
        nextInfer = now + STEADY_RECHECK_MS
        const keep = latest
        reset()
        latest = keep
        return
      }
      if (previous.checked && previous.name === match.name && previous.source === match.source && same(previous.sample, sample)) {
        stable = { match, sample, qSig, remember, started: previous.at, at: now, verified: true }
        touch(now); update(match.name || '')
      }
      previous = { checked: true, name: match.name, source: match.source, sample, at: now }
    } finally { busy = false }
  }

  return {
    frame(frame) { return inspect(frame).catch(reset) },
    grabFresh(maxAgeMs = 180) {
      const now = Date.now()
      if (stopped || !recent?.view || !recent.follows || now - recent.at > maxAgeMs) return null
      const m = stable && now - stable.at <= STALE_MS && same(stable.sample, recent.sample) ? stable : null
      const l = !m && latest && now - latest.at <= STALE_MS && same(latest.sample, recent.sample) ? latest : null
      const picked = m || l
      const named = picked?.match && (picked.match.table || picked.match.name) ? picked.match : null
      const mask = picked?.match?.mask || null
      const view = recent.view
      return {
        view, sample: recent.sample, at: recent.at, follows: recent.follows,
        verified: !!m, match: named, mask, remember: picked?.remember || null,
        sticker: () => mask || named ? makeSticker(view, named, mask) : '',
        encodeJpeg: () => matte.original(view, frameLimit),
        encode: () => encodeFresh(view, named, mask)
      }
    },
    capture() {
      if (stopped || !recent?.follows || Date.now() - recent.at > 100) return null
      const jpeg = matte.original(recent.view, frameLimit)
      return jpeg ? { jpeg, at: recent.at, view: recent.view, sample: recent.sample } : null
    },
    snapshot() {
      const now = Date.now()
      if (stopped || !stable || !recent?.view || now - stable.at > 115 || now - recent.at > 115) return null
      if (!same(stable.sample, recent.sample)) return null
      const { view, at, sample } = recent
      const { match, remember } = stable
      let jpeg
      const deferredEncode = () => jpeg ?? (jpeg = matte.original(view, frameLimit))
      return { at, confirmedAt: stable.at, view, sample, match, remember, verified: true,
        sticker: makeSticker(view, match), deferredEncode, get jpeg() { return deferredEncode() } }
    },
    current() { return stable && !stopped && Date.now() - stable.at <= STALE_MS ? stable : null },
    stop() { stopped = true; recent = null; reset() }
  }
}

function reuse(preview, pixels, onFeatures) {
  if (!preview || preview.verified === false || Date.now() - preview.at > 1600 || !same(preview.sample, signature(pixels))) return null
  if (preview.remember && onFeatures) onFeatures(preview.remember)
  return preview.match
}

module.exports = { tracking, reuse, overview, signature, same }
