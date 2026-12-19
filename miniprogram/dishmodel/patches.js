// Quantized projection of 100 independent regions. Decode once per subpackage.
// No pixel values, embeddings or scores remain attached to the model.
let model

function dense(raw, width, rows) {
  const bias = new Float32Array(wx.base64ToArrayBuffer(raw.bias))
  const scale = new Float32Array(wx.base64ToArrayBuffer(raw.scale))
  const weights = new Int8Array(wx.base64ToArrayBuffer(raw.weights))
  if (bias.length !== rows || scale.length !== rows || weights.length !== width * rows) throw Error('Invalid dish weights')
  return { bias, scale, weights }
}

function load(names) {
  if (model) return model
  const raw = require('./texture')
  if (raw.names.length !== names.length || raw.names.some((name, i) => name !== names[i])) return null
  const mean = new Float32Array(wx.base64ToArrayBuffer(raw.mean))
  if (mean.length !== 512) return null
  model = { mean, layer: dense(raw.patches, 256, 256),
    fused: dense(raw.fused, 256, 256), output: dense(raw.logits, 768, names.length) }
  return model
}

function transform(pixels, { weights, bias, scale }, result, pool) {
  // Adjacent pixels reuse the same filter weights. Accumulators are
  // exact for a dot product of 256 unsigned and signed bytes.
  for (let i = 0; i < 256; i++) {
    const base = i * 256, b = bias[i], s = scale[i]
    let value = 0
    for (let p = 0; p < pixels.length; p += 1024) {
      let a = 0, c = 0, d = 0, e = 0
      for (let k = p, q = base; k < p + 256; k++, q++) {
        const w = weights[q]
        a += pixels[k] * w
        c += pixels[k + 256] * w
        d += pixels[k + 512] * w
        e += pixels[k + 768] * w
      }
      if (pool) {
        value += Math.max(0, a * s + b) + Math.max(0, c * s + b) +
          Math.max(0, d * s + b) + Math.max(0, e * s + b)
      } else {
        result[p + i] = Math.max(0, a * s + b)
        result[p + i + 256] = Math.max(0, c * s + b)
        result[p + i + 512] = Math.max(0, d * s + b)
        result[p + i + 768] = Math.max(0, e * s + b)
      }
    }
    if (pool) result[i] = value / (pixels.length / 256)
  }
}

function normalize(x, start, end, factor) {
  let square = 0
  for (let i = start; i < end; i++) square += x[i] * x[i]
  const scale = factor / (Math.sqrt(square) || 1)
  for (let i = start; i < end; i++) x[i] *= scale
}

function project(pixels, pooled, names) {
  if (pixels?.length !== 25600 || pooled?.length !== 512) return null
  const net = load(names)
  if (!net) return null
  const x = new Float32Array(768)
  const hidden = new Float32Array(pixels.length)
  // Keep both hot loops on a single typed-array representation. Every
  // input byte is represented exactly and the encoded map is left intact.
  transform(new Float32Array(pixels), net.layer, hidden, false)
  transform(hidden, net.fused, x, true)
  for (let i = 0; i < 512; i++) x[256 + i] = pooled[i] - net.mean[i]
  normalize(x, 0, 256, 9)
  normalize(x, 256, x.length, 6)
  const logits = new Float32Array(names.length)
  const { weights, scale, bias } = net.output
  for (let i = 0, p = 0; i < logits.length; i++) {
    let dot = 0
    for (let j = 0; j < x.length; j++) dot += x[j] * weights[p++]
    logits[i] = bias[i] + scale[i] * dot
  }
  return logits
}

module.exports = { project, dense }
