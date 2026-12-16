// Small example-based classifier for groceries not covered by ImageNet.
// Both training and inference use the same letterboxed 160px camera overview.
const { infer, prepare } = require('./mobile')

async function features(pixels) {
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
  const embedding = await infer(input, true, true)
  return [...embedding, ...colors.map(x => Math.sqrt(x))]
}


let bank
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
  const entries = require('./grocery-model').map(([name, data]) => {
    const bytes = new Uint8Array(wx.base64ToArrayBuffer(data))
    return { name, values: Float32Array.from(bytes, x => x / 4) }
  })
  center.fill(0)
  for (const { values } of entries) {
    for (let i = 0; i < 256; i++) center[i] += values[i] / entries.length
  }
  bank = entries.map(({ name, values }) => ({ name, v: vector(values) }))
}

function similarity(a, b) {
  let dot = 0
  for (let i = 0; i < a.length; i++) dot += a[i] * b[i]
  return dot / 1.64
}

function nearest(v, entries) {
  let best = 0, runnerUp = 0, name = ''
  for (const entry of entries) {
    const score = similarity(v, entry.v)
    if (score > best) {
      if (entry.name !== name) runnerUp = best
      best = score
      name = entry.name
    } else if (entry.name !== name) runnerUp = Math.max(runnerUp, score)
  }
  return { name, score: best, margin: best - runnerUp }
}

// Confirmed corrections live only in the active fridge scope. Never retain
// photos, quantities or a previous member's labels after switching menus.
async function recognize(pixels, scope, onFeatures) {
  if (typeof wx.base64ToArrayBuffer !== 'function') return null
  warmup()
  const v = vector(await features(pixels))
  if (onFeatures && scope) {
    onFeatures(name => {
      const keep = (scope.examples || []).filter(e => similarity(v, e.v) < .96)
      scope.examples = [{ name, v }, ...keep.slice(0, 23)]
    })
  }
  const known = nearest(v, scope?.examples || [])
  if (known.score > .84 && known.margin > .08) return { ...known, source: 'confirmed' }
  const match = nearest(v, bank)
  if (match.score < .70 || match.margin < .07) return null
  return { ...match, source: 'grocery' }
}

module.exports = { features, recognize, warmup }
