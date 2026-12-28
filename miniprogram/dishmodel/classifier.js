// Legacy frozen-MobileNet dish weights were retired in favor of end-to-end FoodNet.
const model = null
function rank() {
  return null
}

function confidenceOf(logits, peak = Math.max(...logits)) {
  let total = 0
  for (const value of logits) total += Math.exp((value - peak) / 1.2)
  return 1 / total
}

function chooseKnown(first, second) {
  if (!first) return null
  // Do not discard the only valid texture view or mix it with an
  // incompatible linear score when one crop is outside the food domain.
  if (second && Boolean(first.logits) !== Boolean(second.logits)) {
    return chooseKnown(first.logits ? first : second)
  }
  const { scores, names } = first
  const affinity = second ? (first.affinity + second.affinity) / 2 : first.affinity
  const textured = Boolean(first.logits)
  // Keep whole-frame priority on out-of-domain crops. A close-up
  // should only receive equal weight when the pair looks like food.
  const blend = textured && affinity >= .64 ? .5 : .4
  const top = []
  const values = textured && new Float32Array(scores.length)
  const primary = textured ? first.logits : scores
  const other = textured ? second?.logits : second?.scores
  for (let i = 0; i < scores.length; i++) {
    const score = other ? (1 - blend) * primary[i] + blend * other[i] : primary[i]
    if (textured) values[i] = score
    if (top.length === 3 && top[2].score >= score) continue
    top.push({ name: names[i], score })
    top.sort((a, b) => b.score - a.score)
    if (top.length > 3) top.pop()
  }
  const [{ name, score }, runner] = top
  const gap = score - runner.score
  if (!Number.isFinite(score + gap + affinity)) return null
  if (textured) {
    const confidence = confidenceOf(values, score)
    const agreed = second && first.logits.indexOf(Math.max(...first.logits)) === second.logits.indexOf(Math.max(...second.logits))
    // A repeated weak prediction can also occur on an unrelated object.
    // Keep the pooled out-of-domain guard when neither crop supports food.
    const outside = affinity < .63 && Math.max(...scores) < -.61 && (!second || Math.max(...second.scores) < -.61)
    // A low-affinity first view needs corroboration before it can
    // short-circuit the ordinary object model and its second crop.
    if (!second && outside && affinity < .57) return null
    if (affinity < .50 || ((affinity < .57 || outside) && confidence < .45)) return null
    if (confidence < (agreed ? .18 : .28)) {
      // A crop can reveal a small dish hidden by the surrounding table.
      // When the average is inconclusive, keep a clear single view for
      // review without trusting its ingredients or bypassing object checks.
      if (!second || affinity < .64 || agreed) return null
      const a = confidenceOf(first.logits), b = confidenceOf(second.logits)
      const view = a > b ? first : second
      if (Math.max(a, b) < (view.consensus ? .35 : .48)) return null
      const single = chooseKnown(view)
      if (!single) return null
      const alternatives = top.map(row => row.name).filter(value => value !== single.name).slice(0, 2)
      return { ...single, alternatives, items: [], tentative: true, stable: false }
    }
    const tentative = gap < 1.8 || confidence < .68
    const stable = (confidence >= .36 && gap >= .75) ||
      (first.consensus && confidence >= .29 && gap >= .65)
    const alternatives = tentative ? top.slice(1).filter(p => score - p.score <= 3.3).map(p => p.name) : []
    return { name, source: 'semantic', kind: '食物', tentative, alternatives,
      stable, items: !tentative && model?.items?.[name] || [], tip: '根据实拍菜图推测，请核对菜名。' }
  }
  if (affinity < .49 ||
      (affinity < .55 && (score < -.12 || gap < .29)) ||
      score < -.61 || (score < -.38 && gap < .16) || (score < -.25 && gap < .10)) return null
  const tentative = score < .09 || gap < .38
  const alternatives = tentative ? top.slice(1).filter(p => score - p.score < .55).map(p => p.name) : []
  const items = !tentative && model?.items?.[name] || []
  return { name, source: 'semantic', kind: '食物', items, alternatives, tentative,
    tip: '根据实拍菜图推测，请核对菜名。' }
}

function choose(first, second) {
  if (!first) return null
  const result = chooseKnown(first, second)
  const a = first.extension, b = second?.extension
  if ((!a && !b) || (result && !result.tentative)) return result
  const affinity = second ? (first.affinity + second.affinity) / 2 : first.affinity
  // Require food evidence even when both crops favour an extra class.
  if (affinity < .50 || (affinity < .57 && Math.max(...first.scores) < -.61 &&
      (!second || Math.max(...second.scores) < -.61))) return result
  const { names, logits } = a || b
  const values = a && b ? logits.map((value, i) => (value + b.logits[i]) * .5) : logits
  const peak = Math.max(...values), index = values.indexOf(peak)
  const name = names[index], confidence = confidenceOf(values, peak)
  const agreed = a && b && a.logits.indexOf(Math.max(...a.logits)) === b.logits.indexOf(Math.max(...b.logits))
  if (index < first.names.length) {
    // A separate training run can corroborate a low-confidence regional
    // vote. Keep it editable and never infer ingredients from this rescue.
    if (result || !second || !a || !b || !first.logits || !second.logits || affinity < .63) return result
    const known = first.logits.map((value, i) => (value + second.logits[i]) * .5)
    if (known.indexOf(Math.max(...known)) !== index || confidenceOf(known) < .14 ||
        confidence < (agreed ? .18 : .32)) return null
    return { name, source: 'semantic', kind: '食物', tentative: true, stable: false,
      items: [], alternatives: [], tip: '根据实拍菜图推测，请核对菜名。' }
  }
  if (confidence < (affinity < .60 ? .55 : agreed ? .23 : .34)) return result
  const contenders = result ? [result.name, ...result.alternatives] : []
  if (result && confidence < (result.stable ? .72 : agreed ? .39 : .52)) {
    return { ...result, alternatives: [name, ...result.alternatives].slice(0, 2) }
  }
  return { name, source: 'semantic', kind: '食物', tentative: true,
    stable: confidence >= .62 || (agreed && confidence >= .36), items: [],
    alternatives: contenders.slice(0, 2), tip: '根据实拍菜图推测，请核对菜名。' }
}

const foodnet = require('./foodnet')
let _pantry, _previewMatte, _viewfinder, _frameMatte, _legacyMatte
const _frozenPixels = new Uint8ClampedArray(160 * 160 * 4)
const getPantry = () => _pantry || (_pantry = require('./pantry-preview'))
const getPreviewMatte = () => _previewMatte || (_previewMatte = require('./preview-matte'))
const getViewfinder = () => _viewfinder || (_viewfinder = require('./viewfinder'))
const getFrameMatte = () => _frameMatte || (_frameMatte = require('../utils/frame-matte'))
const getLegacyMatte = () => _legacyMatte || (_legacyMatte = require('./matte'))

function previewFridge(frame, cancelled) {
  return getPantry().recognize(frame, cancelled)
}

function renderSticker(frame, mask) {
  return getPreviewMatte().render(frame, mask)
}

// The tracker already owns these bytes. Keep both PNG and JPEG work off
// the synchronous path that supplies the first editable suggestion.
function recognizeFrozenFrame(view, opts = {}) {
  const { width, height, data } = view || {}
  if (!Number.isInteger(width) || !Number.isInteger(height) || Math.min(width, height) < 96 ||
      data?.byteLength !== width * height * 4 || opts.cancelled?.() || !foodnet.ready()) return null
  const { pixels } = getViewfinder().crop(view, false, _frozenPixels)
  const first = foodnet.infer(pixels, true, { wasmOnly: true })
  if (!first || opts.cancelled?.()) return null
  const pantry = opts.fridge || opts.dish === false
  const result = pantry ? foodnet.decidePantry(first, null, opts) : foodnet.decide(first, null, opts)
  // A one-frame table guess must leave the still-photo and cloud checks enabled.
  const match = result?.name && !result.table && !result.needObjectCheck ? { ...result } : null
  if (match) delete match.mask
  const mask = first.mask && !result?.table ? getFrameMatte().primaryMask(first.mask, view) : null
  const sticker = () => mask && !opts.cancelled?.() ? renderSticker(view, mask) : ''
  return { match, mask, sticker }
}

// A fresh single view can be shown immediately, but cannot stand in for a
// verified tracker match. Keep the page's later still-photo review enabled.
function frozenSnapshot(fresh, dish, showSticker) {
  if (!fresh?.encodeJpeg || fresh.verified) return null
  const result = recognizeFrozenFrame(fresh.view, { dish, fridge: !dish })
  if (!result) return null
  let encoded, ran = false
  return {
    at: fresh.at, view: fresh.view, sample: fresh.sample, match: result.match,
    reviewed: true, verified: false,
    deferredEncode() {
      if (ran) return encoded
      ran = true
      // captureFrame schedules this after the name paints and guards the draft.
      if (result.mask) {
        try { showSticker(result.sticker()) } catch (_) {}
      }
      encoded = fresh.encodeJpeg()
      return encoded
    }
  }
}

async function preview(frame, cancelled, inspect, rivals, previous, overview) {
  // The native frame is only valid in this callback. When FoodNet is available
  // it produces both recognition and the semantic 40x40 foreground mask in one pass.
  const vf = getViewfinder()
  if (foodnet.available()) {
    return vf.recognize(frame, cancelled, inspect, rivals, choose, overview, foodnet, { wantMatte: true })
  }
  let mask
  if (previous && !cancelled()) {
    try { mask = getLegacyMatte().maskFor(frame) } catch (_) { /* optional preview */ }
  }
  const match = await vf.recognize(frame, cancelled, inspect, rivals, choose, overview)
  return mask && match?.name === previous ? { ...match, mask } : match
}

function sticker(image, mask) {
  try { return getLegacyMatte().preview(image, mask) } catch (_) { return '' }
}

function warmup() {
  return Boolean(foodnet.warmup())
}

function scanDish(primaryPixels, getSecondaryPixels, previewFrame, options, colorful, allowTable = !options?.focus) {
  if (!foodnet.available()) return null
  const inferOptions = { wasmOnly: !!options?.sensor || options?.wasmOnly !== false }
  const fnA = foodnet.infer(primaryPixels, true, inferOptions)
  if (options?.cancelled?.()) return null
  const decideOpts = allowTable === false ? { ...options, focus: true } : options
  const fnFirst = fnA && foodnet.decide(fnA, null, decideOpts)
  if (fnFirst?.table) return fnFirst
  // Register fast bright HD cutout preview BEFORE object-check return so non-food items
  // (e.g. tumblers/cups) also show an instant <50ms cutout instead of waiting for slow fallback/cloud.
  if (fnA?.mask && options?.onSticker && !fnFirst?.table) {
    const fnMask = fnA.mask
    const draw = () => {
      const frame = previewFrame()
      if (!frame) return ''
      return getPreviewMatte().render(frame, getFrameMatte().primaryMask(fnMask, frame))
    }
    draw.fast = true
    if (!fnFirst || fnFirst.needObjectCheck) draw.early = true
    options.onSticker(draw)
  }
  if (!fnFirst || fnFirst.needObjectCheck) return null
  if (colorful && fnFirst.tentative) return colorful
  if (!fnFirst.tentative || fnFirst.stable) {
    const out = { ...fnFirst }
    delete out.mask
    return out
  }
  const fnB = foodnet.infer(getSecondaryPixels(), false, inferOptions)
  if (options?.cancelled?.()) return null
  const fnBoth = foodnet.decide(fnA, fnB, decideOpts)
  if (!fnBoth || fnBoth.needObjectCheck) return null
  const out = { ...fnBoth }
  delete out.mask
  return out
}

function scanFridge(primaryPixels, getSecondaryPixels, previewFrame, options) {
  if (!foodnet.available()) return null
  const inferOptions = { wasmOnly: !!options?.sensor || options?.wasmOnly !== false }
  const fnA = foodnet.infer(primaryPixels, true, inferOptions)
  if (!fnA || options?.cancelled?.()) return null
  if (fnA.mask && options?.onSticker) {
    const fnMask = fnA.mask
    const draw = () => {
      const frame = previewFrame()
      if (!frame) return ''
      return getPreviewMatte().render(frame, getFrameMatte().primaryMask(fnMask, frame))
    }
    draw.fast = true
    draw.early = true
    options.onSticker(draw)
  }
  const first = foodnet.decidePantry(fnA, null, options)
  // A fast scan is final for this photo, including a miss.
  let choice = first
  if (!options?.fastPantry && getSecondaryPixels && (!first || (first.tentative && first.kind === '食物'))) {
    const fnB = foodnet.infer(getSecondaryPixels(), false, inferOptions)
    if (options?.cancelled?.()) return null
    choice = foodnet.decidePantry(fnA, fnB, options) || first
  }
  if (!choice) return null
  const out = { ...choice }
  delete out.mask
  return out
}

module.exports = {
  rank, choose, preview, previewFridge, renderSticker, sticker, scanDish, scanFridge, warmup,
  maskFor: frame => { try { return getLegacyMatte().maskFor(frame) } catch (_) { return null } },
  recognizeFrozenFrame, frozenSnapshot,
  foodnetAvailable: () => foodnet.ready(),
  inferFoodNet: foodnet.infer,
  decideFoodNet: (first, second, options) => foodnet.decide(first, second, options),
  decidePantry: (first, second, options) => foodnet.decidePantry(first, second, options),
  loadVocab: () => foodnet.loadVocab()
}
