// Inference for the single bundled MobileNet V1 0.5/160 graph, NHWC.
// Each descriptor contains weights offset, zero point, bias offset,
// output channels, stride and the input * filter / output scale.
const model = require('./weights')
let buffer

function infer(rgba) {
  if (!buffer) buffer = wx.base64ToArrayBuffer(model.bytes)
  let x = new Int16Array(160 * 160 * 3)
  for (let i = 0, j = 0; i < rgba.length; i += 4) {
    const alpha = rgba[i + 3] / 255
    for (let c = 0; c < 3; c++) x[j++] = 127 + Math.round((rgba[i + c] - 255) * alpha)
  }
  let size = 160, channels = 3
  for (let l = 0; l < model.layers.length; l++) {
    const [offset, zero, bias, out, stride, scale] = model.layers[l]
    const weights = new Uint8Array(buffer, offset)
    const biases = new Int32Array(buffer, bias, out)
    const side = size / stride
    const y = new Int16Array(side * side * out)
    const spatial = !l || l % 2 === 1 && l !== 27
    for (let row = 0, p = 0; row < side; row++) {
      for (let col = 0; col < side; col++) {
        for (let k = 0; k < out; k++, p++) {
          let sum = biases[k]
          if (!spatial) {
            const start = (row * side + col) * channels
            const w = k * channels
            for (let c = 0; c < channels; c++) sum += x[start + c] * (weights[w + c] - zero)
          } else {
            // TF SAME padding on even inputs with stride 2 is bottom/right only.
            for (let a = 0; a < 3; a++) {
              const r = row * stride + a + stride - 2
              if (r < 0 || r >= size) continue
              for (let b = 0; b < 3; b++) {
                const t = col * stride + b + stride - 2
                if (t < 0 || t >= size) continue
                const start = (r * size + t) * channels
                if (l) sum += x[start + k] * (weights[(3 * a + b) * channels + k] - zero)
                else for (let c = 0; c < 3; c++) sum += x[start + c] * (weights[k * 27 + 9 * a + 3 * b + c] - zero)
              }
            }
          }
          y[p] = l === 27 ? Math.round(sum * scale) : Math.min(255, Math.max(0, Math.round(sum * scale)))
        }
      }
    }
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
