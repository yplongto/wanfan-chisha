// Train on centered MobileNet embeddings. Only model coefficients are kept.
let model
function load() {
  if (model) return model
  const { names, items, center, bias, scale, weights } = require('./weights')
  const decode = data => wx.base64ToArrayBuffer(data)
  const candidate = {
    names, items, center: new Float32Array(decode(center)), bias: new Float32Array(decode(bias)),
    scale: new Float32Array(decode(scale)), weights: new Int8Array(decode(weights))
  }
  if (candidate.center.length !== 512 || candidate.scale.length !== names.length ||
      candidate.bias.length !== names.length || candidate.weights.length !== names.length * 512) return null
  try {
    const prior = require('./class-prior')
    if (names.every(name => Number.isFinite(prior[name]))) candidate.prior = names.map(name => prior[name])
  } catch (_) { /* calibration is optional */ }
  model = candidate
  return model
}

function rank(features, patches) {
  if (features?.length !== 512) return null
  const net = load()
  if (!net) return null
  let norm = 0
  for (const value of features) norm += value * value
  if (!(norm > 0)) return null
  const length = Math.sqrt(norm)
  const x = new Float32Array(512)
  let affinity = 0, centered = 0, reference = 0
  for (let i = 0; i < x.length; i++) {
    const value = features[i] / length
    const mean = net.center[i]
    affinity += value * mean
    reference += mean * mean
    x[i] = value - mean
    centered += x[i] * x[i]
  }
  if (!(centered > 0)) return null
  affinity /= Math.sqrt(reference)
  // The visual encoder already rules out most non-food scenes. Avoid
  // projecting 100 cells for them, but retain both legacy score arrays.
  const scale = 1 / Math.sqrt(centered)
  const scores = new Float32Array(net.names.length)
  for (let row = 0, at = 0; row < scores.length; row++) {
    let dot = 0
    for (let i = 0; i < x.length; i++) dot += net.weights[at++] * x[i]
    scores[row] = net.bias[row] + dot * net.scale[row] * scale
  }
  let logits, extension, consensus = false
  if (patches && affinity >= .49) {
    try { logits = require('./regions').project(patches, features, net.names) } catch (_) { /* optional */ }
    if (!logits || confidenceOf(logits) < .72) {
      let context
      try { context = require('./context').project(patches, features, net.names)?.logits } catch (_) { /* optional */ }
      if (logits && context) {
        consensus = logits.indexOf(Math.max(...logits)) === context.indexOf(Math.max(...context))
        for (let i = 0; i < logits.length; i++) logits[i] += .57 * (context[i] - logits[i])
      } else if (context) logits = context
      if (!logits || confidenceOf(logits) < .68) {
        try { extension = require('./patches').expanded(patches, features, net.names) } catch (_) { /* optional */ }
        if (!logits && extension) logits = extension.logits.slice(0, net.names.length)
      }
    }
  }
  if (logits && net.prior) {
    for (let j = 0; j < logits.length; j++) logits[j] += net.prior[j]
  }
  return { scores, affinity, names: net.names, logits, consensus, extension }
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

async function preview(frame, cancelled, inspect, rivals, previous, overview) {
  // The native frame is only valid in this callback. On a second matching
  // frame keep just the small alpha map, never a reference to its pixels.
  let mask
  if (previous && !cancelled()) {
    try { mask = require('./matte').maskFor(frame) } catch (_) { /* optional preview */ }
  }
  const match = await require('./viewfinder').recognize(frame, cancelled, inspect, rivals, choose, overview)
  return mask && match?.name === previous ? { ...match, mask } : match
}

function sticker(image, mask) {
  return require('./matte').preview(image, mask)
}

module.exports = { rank, choose, preview, sticker, maskFor: frame => require('./matte').maskFor(frame) }
