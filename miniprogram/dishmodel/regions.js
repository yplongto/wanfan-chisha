// Reuse the encoder's 10×10 map. Only immutable coefficients survive a call.
const { dense } = require('./patches')
let model

function normalizer(raw, width) {
  const scale = new Float32Array(wx.base64ToArrayBuffer(raw.scale))
  const bias = new Float32Array(wx.base64ToArrayBuffer(raw.bias))
  if (scale.length !== width || bias.length !== width) throw Error('Invalid regional normalization')
  return { scale, bias }
}

// Folding the two input normalizations into int8 filters destroys small
// coefficients. The RMS and encoder features have very different scales.
function normalize(x, { scale, bias }) {
  const result = new Float32Array(x.length)
  for (let i = 0; i < x.length; i += scale.length) {
    for (let j = 0; j < scale.length; j++) result[i + j] = x[i + j] * scale[j] + bias[j]
  }
  return result
}

function load(names) {
  const raw = require('./region-weights')
  if (names.length !== raw.names.length || raw.names.some((name, i) => name !== names[i])) return null
  if (!model) {
    model = {
      pixels: normalizer(raw.pixels, 256), features: normalizer(raw.features, 1152),
      prepare: dense(raw.prepare, 256, 192), nearby: dense(raw.nearby, 9, 192),
      combine: dense(raw.combine, 384, 320), join: dense(raw.join, 1152, 384),
      output: dense(raw.output, 384, names.length)
    }
  }
  return model
}

// Four cells share one filter. Write the first projection to the low
// channels of each cell or pool the last projection without storing it.
function projectCells(x, width, { weights, scale, bias }, dest, pool) {
  const accelerated = require('../utils/vision-kernels').project(x, width, weights, bias.length)
  if (accelerated) {
    for (let row = 0; row < bias.length; row++) {
      let sum = 0, square = 0
      for (let cell = 0; cell < 100; cell++) {
        const v = Math.max(0, accelerated[cell * bias.length + row] * scale[row] + bias[row])
        if (pool) { sum += v; square += v * v }
        else dest[cell * 384 + row] = v
      }
      if (pool) {
        dest[row] = sum / 100
        dest[row + 320] = Math.sqrt(square / 100 + 1e-5)
      }
    }
    return
  }
  for (let row = 0; row < bias.length; row++) {
    const offset = row * width, s = scale[row], b = bias[row]
    let sum = 0, square = 0
    for (let cell = 0; cell < 100; cell += 4) {
      let a = 0, c = 0, d = 0, e = 0
      const end = (cell + 1) * width
      for (let i = cell * width, j = offset; i < end; i++, j++) {
        const w = weights[j]
        a += x[i] * w
        c += x[i + width] * w
        d += x[i + 2 * width] * w
        e += x[i + 3 * width] * w
      }
      a = Math.max(0, a * s + b)
      c = Math.max(0, c * s + b)
      d = Math.max(0, d * s + b)
      e = Math.max(0, e * s + b)
      if (pool) {
        sum += a + c + d + e
        square += a * a + c * c + d * d + e * e
      } else {
        const pos = cell * 384 + row
        dest[pos] = a
        dest[pos + 384] = c
        dest[pos + 768] = d
        dest[pos + 1152] = e
      }
    }
    if (pool) {
      dest[row] = sum / 100
      dest[row + 320] = Math.sqrt(square / 100 + 1e-5)
    }
  }
}

// Depthwise 3×3, zero padding. Neighbours always read the original
// 192 channels and write the upper 192, including at row boundaries.
function neighbours(cells, { weights, scale, bias }) {
  for (let p = 0; p < 100; p++) {
    const col = p % 10
    for (let channel = 0; channel < 192; channel++) {
      let sum = 0
      for (let dy = p < 10 ? 0 : -1; dy <= (p >= 90 ? 0 : 1); dy++) {
        const src = (p + dy * 10) * 384 + channel
        const w = channel * 9 + dy * 3 + 4
        sum += cells[src] * weights[w]
        if (col > 0) sum += cells[src - 384] * weights[w - 1]
        if (col < 9) sum += cells[src + 384] * weights[w + 1]
      }
      cells[p * 384 + 192 + channel] = Math.max(0, sum * scale[channel] + bias[channel])
    }
  }
}

function linear(x, { weights, bias, scale }, relu) {
  const output = new Float32Array(bias.length)
  for (let i = 0, at = 0; i < output.length; i++) {
    let dot = 0
    for (let j = 0; j < x.length; j++) dot += x[j] * weights[at++]
    const value = dot * scale[i] + bias[i]
    output[i] = relu ? Math.max(0, value) : value
  }
  return output
}

function project(pixels, pooled, names) {
  if (pixels?.length !== 25600 || pooled?.length !== 512) return null
  const net = load(names)
  if (!net) return null
  const cells = new Float32Array(100 * 384)
  const features = new Float32Array(1152)
  projectCells(normalize(pixels, net.pixels), 256, net.prepare, cells, false)
  neighbours(cells, net.nearby)
  projectCells(cells, 384, net.combine, features, true)
  features.set(pooled, 640)
  const result = linear(linear(normalize(features, net.features), net.join, true), net.output, false)
  return result.every(Number.isFinite) ? result : null
}

module.exports = { project, normalizer, normalize, linear }
