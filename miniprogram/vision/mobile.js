// Inference for the single bundled MobileNet V1 0.5/160 graph, NHWC.
// Each descriptor contains weights offset, zero point, bias offset,
// output channels, stride and the input * filter / output scale.
const model = require('./weights')
let buffer

function clamp(value) {
  return Math.min(255, Math.max(0, Math.round(value)))
}

// The first convolution mixes RGB. Later 3x3 layers operate channel by
// channel, so check padding once per tap and accumulate contiguous channels.
function spatial(x, y, size, channels, { weights, biases, stride, scale, zero }, rgb) {
  const out = biases.length
  const sums = new Int32Array(out)
  const side = size / stride
  for (let row = 0, p = 0; row < side; row++) {
    for (let col = 0; col < side; col++) {
      sums.set(biases)
      // TF SAME padding on even inputs with stride 2 is bottom/right only.
      for (let a = 0; a < 3; a++) {
        const r = row * stride + a + stride - 2
        if (r < 0 || r >= size) continue
        for (let b = 0; b < 3; b++) {
          const t = col * stride + b + stride - 2
          if (t < 0 || t >= size) continue
          const start = (r * size + t) * channels, w = (3 * a + b) * channels
          if (rgb) {
            for (let k = 0; k < out; k++) {
              for (let c = 0; c < 3; c++) sums[k] += x[start + c] * (weights[k * 27 + w + c] - zero)
            }
          } else {
            for (let k = 0; k < channels; k++) sums[k] += x[start + k] * (weights[w + k] - zero)
          }
        }
      }
      for (let k = 0; k < out; k++) y[p++] = clamp(sums[k] * scale)
    }
  }
}

function pointwise(x, y, channels, { weights, biases, scale, zero }, logits) {
  const out = biases.length
  // Reuse one 1x1 filter across four positions. The classifier has just
  // one position, handled by the scalar tail without activation clipping.
  let start = 0, p = 0
  for (; start + 4 * channels <= x.length; start += 4 * channels, p += 4 * out) {
    for (let k = 0; k < out; k++) {
      let a = biases[k], b = a, c = a, d = a
      for (let j = start, w = k * channels; j < start + channels; j++, w++) {
        const weight = weights[w] - zero
        a += weight * x[j]
        b += weight * x[j + channels]
        c += weight * x[j + 2 * channels]
        d += weight * x[j + 3 * channels]
      }
      y[p + k] = clamp(a * scale)
      y[p + out + k] = clamp(b * scale)
      y[p + 2 * out + k] = clamp(c * scale)
      y[p + 3 * out + k] = clamp(d * scale)
    }
  }
  for (; start < x.length; start += channels) {
    for (let k = 0; k < out; k++) {
      let sum = biases[k]
      const w = k * channels
      for (let c = 0; c < channels; c++) sum += x[start + c] * (weights[w + c] - zero)
      y[p++] = logits ? Math.round(sum * scale) : clamp(sum * scale)
    }
  }
}

function infer(rgba) {
  if (!buffer) buffer = wx.base64ToArrayBuffer(model.bytes)
  let x = new Int16Array(160 * 160 * 3)
  for (let i = 0, j = 0; i < rgba.length; i += 4) {
    const alpha = rgba[i + 3] / 255
    for (let c = 0; c < 3; c++) x[j++] = 127 + Math.round((rgba[i + c] - 255) * alpha)
  }
  const work = [x, null]
  let size = 160, channels = 3
  for (let l = 0; l < model.layers.length; l++) {
    const [offset, zero, bias, out, stride, scale] = model.layers[l]
    const weights = new Uint8Array(buffer, offset)
    const biases = new Int32Array(buffer, bias, out)
    const side = size / stride
    // Alternate two workspaces instead of allocating every feature map.
    const slot = (l + 1) % 2
    const length = side * side * out
    if (!work[slot] || work[slot].length < length) work[slot] = new Int16Array(length)
    const y = work[slot].subarray(0, length)
    const layer = { weights, biases, stride, scale, zero }
    if (l === 0 || (l % 2 === 1 && l !== 27)) spatial(x, y, size, channels, layer, l === 0)
    else pointwise(x, y, channels, layer, l === 27)
    size = side
    channels = out
    x = y
    if (l === 26) {
      x = new Int16Array(out)
      for (let i = 0; i < y.length; i++) x[i % out] += y[i]
      for (let i = 0; i < out; i++) x[i] = Math.round(x[i] / 25)
      size = 1
    }
  }
  const values = Array.from(x, v => Math.exp(v * 0.146457195))
  const total = values.reduce((a,b) => a + b)
  return values.map(v => v / total)
}
module.exports = { infer }
