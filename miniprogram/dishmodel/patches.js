// The extended classifier pools 100 regions into 25 neighbouring groups.
// No pixel values, embeddings or scores remain attached to the model.
let model

function dense(raw, width, rows) {
  const bias = new Float32Array(wx.base64ToArrayBuffer(raw.bias))
  const scale = new Float32Array(wx.base64ToArrayBuffer(raw.scale))
  const weights = new Int8Array(wx.base64ToArrayBuffer(raw.weights))
  if (bias.length !== rows || scale.length !== rows || weights.length !== width * rows) throw Error('Invalid dish weights')
  return { bias, scale, weights }
}

// This small classifier keeps the original label order at the front.
// Its extra classes are absent from the older, larger regional networks.
function expanded(pixels, pooled, names) {
  if (pixels?.length !== 25600 || pooled?.length !== 512) return null
  const raw = require('./texture')
  if (raw.names.length !== names.length || raw.names.some((name, i) => name !== names[i])) return null
  const { pool, transform } = require('./context')
  const { normalizer, normalize, linear } = require('./regions')
  if (!model) {
    if (!raw.extra?.length || new Set(names.concat(raw.extra)).size !== names.length + raw.extra.length) return null
    model = {
      names: names.concat(raw.extra), pixels: normalizer(raw.pixels, 512), features: normalizer(raw.features, 768),
      first: dense(raw.first, 512, 128), second: dense(raw.second, 128, 128),
      output: dense(raw.output, 768, names.length + raw.extra.length)
    }
  }
  const x = normalize(pool(pixels), model.pixels)
  const cells = transform(transform(x, 512, model.first), 128, model.second)
  const features = new Float32Array(768)
  for (let j = 0; j < 128; j++) {
    let sum = 0, squares = 0
    for (let k = j; k < cells.length; k += 128) {
      sum += cells[k]
      squares += cells[k] * cells[k]
    }
    features[j] = sum / 25
    features[128 + j] = Math.sqrt(squares / 25 + 1e-5)
  }
  features.set(pooled, 256)
  const logits = linear(normalize(features, model.features), model.output, false)
  return logits.every(Number.isFinite) ? { names: model.names, logits } : null
}

function project(pixels, pooled, names) {
  return expanded(pixels, pooled, names)?.logits.subarray(0, names.length) || null
}

module.exports = { project, expanded, dense }
