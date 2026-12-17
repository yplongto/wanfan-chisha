// Small example-based classifier for groceries not covered by ImageNet.
// Both training and inference use the same letterboxed 160px camera overview.
const { infer, prepare } = require('./mobile')
const quick = require('./quick')

async function features(pixels, cancelled) {
  const input = new Uint8ClampedArray(64 * 64 * 4)
  const colors = new Float32Array(3 * 28)
  for (let y = 0, i = 0; y < 64; y++) {
    const row = Math.floor((y + .5) * 160 / 64) * 160
    for (let x = 0; x < 64; x++, i += 4) {
      const p = 4 * (row + Math.floor((x + .5) * 160 / 64))
      const r = input[i] = pixels[p], g = input[i + 1] = pixels[p + 1], b = input[i + 2] = pixels[p + 2]
      input[i + 3] = pixels[p + 3]
      if (input[i + 3] < 128 || x < 12 || x >= 52 || y < 5 || y >= 59) continue
      const max = Math.max(r, g, b), min = Math.min(r, g, b), range = max - min
      if (min > 210) continue
      const band = Math.floor(y * 3 / 64) * 28
      if (range < Math.max(18, max * .13)) colors[band + 24 + (max >> 6)]++
      else {
        const hue = max === r ? (g - b) / range : max === g ? 2 + (b - r) / range : 4 + (r - g) / range
        colors[band + (range < max * .45 ? 12 : 0) + (Math.round(2 * hue) + 12) % 12]++
      }
    }
  }
  const embedding = await infer(input, true, true, cancelled)
  if (!embedding) return null
  return [...embedding, ...colors.map(x => Math.sqrt(x))]
}

// Suppress the middle of a package. Its label can change completely when
// the same container is turned over. Never use this view on its own.
function packageView(pixels) {
  const copy = new Uint8ClampedArray(pixels)
  copy.fill(0, 56 * 160 * 4, 140 * 160 * 4)
  return copy
}

let bank, packages
const center = new Float32Array(256)

function normalize(values, start, end, weight) {
  let norm = 0
  for (let i = start; i < end; i++) norm += values[i] * values[i]
  const scale = weight / Math.sqrt(norm || 1)
  for (let i = start; i < end; i++) values[i] *= scale
}

function vector(raw) {
  const v = Float32Array.from(raw)
  for (let i = 0; i < center.length; i++) v[i] -= center[i]
  // Keep texture and three-band color evidence on separate scales.
  normalize(v, 0, 256, 1)
  normalize(v, 256, v.length, .8)
  return v
}

function warmup() {
  if (bank) return
  prepare()
  const entries = [], partial = []
  for (const [name, data, view] of require('./grocery-model')) {
    const bytes = new Uint8Array(wx.base64ToArrayBuffer(data))
    const list = view === 'package' ? partial : entries
    list.push({ name, values: Float32Array.from(bytes, x => x / 4) })
  }
  center.fill(0)
  for (const { values } of entries) {
    for (let i = 0; i < 256; i++) center[i] += values[i] / entries.length
  }
  packages = partial.map(({ name, values }) => ({ name, v: vector(values) }))
  bank = entries.map(({ name, values }) => ({ name, v: vector(values) }))
}

function similarity(a, b) {
  let dot = 0
  for (let i = 0; i < a.length; i++) dot += a[i] * b[i]
  return dot / 1.64
}

function colorSimilarity(a, b) {
  let dot = 0
  for (let i = 256; i < a.length; i++) dot += a[i] * b[i]
  return dot / (.8 * .8)
}

function nearest(v, entries, compare = similarity) {
  let best = 0, runnerUp = 0, name = ''
  for (const entry of entries) {
    const score = compare(v, entry.v)
    if (score > best) {
      if (entry.name !== name) runnerUp = best
      best = score
      name = entry.name
    } else if (entry.name !== name) runnerUp = Math.max(runnerUp, score)
  }
  return { name, score: best, margin: best - runnerUp }
}

// Only use photos already hydrated on this device. A photo attached to
// multiple ingredients has no reliable single name, so skip it altogether.
function stockPhotos(items) {
  const photos = new Map()
  for (const { name, photo, photoRef, category } of items || []) {
    if (typeof photo !== 'string' || typeof name !== 'string' || !name.trim() || !/^(?:wxfile:\/\/|file:\/\/\/|https?:\/\/(?:usr|store)\/|\/(?!\/))/.test(photo)) continue
    if (photo.startsWith('/assets/') || photoRef && !/^collab-media:\/\/m_/.test(photoRef)) continue
    if (category === '生活用品' || photos.has(photo) && photos.get(photo) !== name) photos.set(photo, '')
    else photos.set(photo, name)
  }
  return photos
}

async function indexStock(scope, items, active, loadPixels) {
  if (!scope || !active()) return
  const photos = stockPhotos(items)
  if (photos.size) warmup()
  const stock = scope.stock = (scope.stock || []).filter(row => photos.get(row.path) === row.name)
  const ready = new Set(stock.map(row => row.path))
  for (const [path, name] of photos) {
    if (!name || ready.has(path)) continue
    // Yield between photos so input and frame classification take priority.
    await new Promise(resolve => setTimeout(resolve, 50))
    if (!active() || stock !== scope.stock || stock.length >= 80) return
    try {
      const pixels = await loadPixels(path)
      if (!active() || stock !== scope.stock) return
      if (!pixels) continue
      const raw = await features(pixels, () => !active() || stock !== scope.stock)
      if (raw && active() && stock === scope.stock) stock.push({ path, name, v: vector(raw) })
    } catch (_) { /* A missing cached photo is not a reason to interrupt shooting. */ }
  }
}

// Confirmed corrections live only in the active fridge scope. Never retain
// photos, quantities or a previous member's labels after switching menus.
async function recognize(pixels, scope, onFeatures, cancelled) {
  if (typeof wx.base64ToArrayBuffer !== 'function' || cancelled?.()) return null
  const pack = quick.match(pixels)
  if (pack) {
    // A correction describes this picture, not every product in the
    // matched class. Compare unquantized regions before reusing it.
    const key = pack.name
    const descriptor = quick.descriptor(pixels, false)
    const last = scope?.packageNames?.get(key)
    const learned = last && quick.samePackage(descriptor, last.descriptor) ? last.name : ''
    if (scope && onFeatures) onFeatures(name => {
      if (!scope.packageNames) scope.packageNames = new Map()
      if (name === key) scope.packageNames.delete(key)
      else if (descriptor) scope.packageNames.set(key, { name, descriptor })
    })
    const name = learned || key
    return { ...pack, name, unit: name === key ? '瓶' : '', source: learned && learned !== key ? 'confirmed' : 'package' }
  }
  warmup()
  const raw = await features(pixels, cancelled)
  if (!raw || cancelled?.()) return null
  const v = vector(raw)
  if (onFeatures && scope) {
    onFeatures(name => {
      const keep = (scope.examples || []).filter(e => similarity(v, e.v) < .96)
      scope.examples = [{ name, v }, ...keep.slice(0, 23)]
    })
  }
  const known = nearest(v, scope?.examples || [])
  if (known.score > .84 && known.margin > .08) return { ...known, source: 'confirmed' }
  const stocked = nearest(v, scope?.stock || [])
  const match = nearest(v, bank)
  if (stocked.score > .85 && stocked.margin > .08 &&
      (stocked.name === match.name || stocked.score > match.score + .07)) {
    return { ...stocked, source: 'stock' }
  }
  if (match.score >= .74 && match.margin >= .09) return { ...match, source: 'grocery' }
  // A label can change the texture ranking. Verify the unoccluded ends
  // against the whole image's color distribution, only within a near tie.
  if (match.score < .50) return null
  const colors = nearest(v, bank, colorSimilarity)
  if (colors.score < .80 || colors.margin < .03) return null
  if (!bank.some(row => row.name === colors.name && similarity(v, row.v) >= match.score - .04)) return null
  const ends = await features(packageView(pixels), cancelled)
  if (!ends || cancelled?.()) return null
  const partial = nearest(vector(ends), packages)
  if (partial.name !== colors.name || partial.score < .80 || partial.margin < .14) return null
  return { ...partial, source: 'grocery', packageMatch: true }
}

module.exports = { features, packageView, recognize, warmup, indexStock }
