// Pool adjacent cells of the existing 10×10 feature map. Maxima retain
// small garnishes and boundaries that are lost in a straight average.
const { dense } = require('./patches')
const { normalizer, normalize, linear } = require('./regions')
let model

function load(names) {
  const raw = require('./context-weights')
  if (names.length !== raw.names.length || raw.names.some((name, i) => names[i] !== name)) return null
  if (!model) {
    const prior = new Float32Array(wx.base64ToArrayBuffer(raw.prior))
    if (prior.length !== names.length || !prior.every(Number.isFinite)) return null
    model = {
      prior, pixels: normalizer(raw.pixels, 512), features: normalizer(raw.features, 960),
      first: dense(raw.first, 512, 224), second: dense(raw.second, 224, 224),
      hidden: dense(raw.hidden, 960, 320), output: dense(raw.output, 320, names.length)
    }
  }
  return model
}

function pool(pixels) {
  const cells = new Float32Array(25 * 512)
  for (let row = 0, out = 0; row < 10; row += 2) {
    for (let col = 0; col < 10; col += 2, out += 512) {
      const start = (row * 10 + col) * 256
      for (let i = 0; i < 256; i++) {
        const p = start + i
        const a = pixels[p], b = pixels[p + 256], c = pixels[p + 2560], d = pixels[p + 2816]
        cells[out + i] = (a + b + c + d + 2) >> 2
        cells[out + i + 256] = Math.max(a, b, c, d)
      }
    }
  }
  return cells
}

// Apply a row to four cells at once. The 25th cell is handled separately.
function transform(x, width, { bias, scale, weights }) {
  const rows = bias.length
  const accelerated = require('../utils/vision-kernels').project(x, width, weights, rows)
  if (accelerated) {
    for (let j = 0; j < accelerated.length; j++) {
      const k = j % rows
      accelerated[j] = Math.max(0, accelerated[j] * scale[k] + bias[k])
    }
    return accelerated
  }
  const result = new Float32Array(25 * rows)
  for (let row = 0; row < rows; row++) {
    const offset = row * width, s = scale[row], bias0 = bias[row]
    for (let cell = 0; cell < 24; cell += 4) {
      let a = 0, b = 0, c = 0, d = 0
      const end = (cell + 1) * width
      for (let j = cell * width, k = offset; j < end; j++, k++) {
        const w = weights[k]
        a += x[j] * w
        b += x[j + width] * w
        c += x[j + 2 * width] * w
        d += x[j + 3 * width] * w
      }
      const p = cell * rows + row
      result[p] = Math.max(0, a * s + bias0)
      result[p + rows] = Math.max(0, b * s + bias0)
      result[p + 2 * rows] = Math.max(0, c * s + bias0)
      result[p + 3 * rows] = Math.max(0, d * s + bias0)
    }
    let dot = 0
    for (let j = 0; j < width; j++) dot += x[24 * width + j] * weights[offset + j]
    result[24 * rows + row] = Math.max(0, dot * s + bias0)
  }
  return result
}

function project(pixels, pooled, names) {
  if (pixels?.length !== 25600 || pooled?.length !== 512) return null
  const net = load(names)
  if (!net) return null
  const x = normalize(pool(pixels), net.pixels)
  const cells = transform(transform(x, 512, net.first), 224, net.second)
  const features = new Float32Array(960)
  for (let j = 0; j < 224; j++) {
    let sum = 0, squares = 0
    for (let k = j; k < cells.length; k += 224) {
      sum += cells[k]
      squares += cells[k] * cells[k]
    }
    features[j] = sum / 25
    features[224 + j] = Math.sqrt(squares / 25 + 1e-5)
  }
  features.set(pooled, 448)
  const logits = linear(linear(normalize(features, net.features), net.hidden, true), net.output, false)
  return logits.every(Number.isFinite) ? { logits, prior: net.prior } : null
}

module.exports = { project, pool, transform }
