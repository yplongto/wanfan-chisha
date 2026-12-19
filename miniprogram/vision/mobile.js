// Inference for the single bundled MobileNet V1 0.5/160 graph, NHWC.
// Each descriptor contains weights offset, zero point, bias offset,
// output channels, stride and the input * filter / output scale.
const kernels = require('../utils/vision-kernels')
kernels.warmup()
let buffer

function clamp(value) {
  return Math.min(255, Math.max(0, Math.round(value)))
}

// The first convolution mixes RGB. Later 3x3 layers operate channel by
// channel, so check padding once per tap and accumulate contiguous channels.
function spatial(x, y, size, channels, { weights, biases, stride, scale, zero }, rgb, from, to) {
  const out = biases.length
  const sums = new Int32Array(out)
  const side = size / stride
  for (let row = from, p = from * side * out; row < to; row++) {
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
            const red = x[start], green = x[start + 1], blue = x[start + 2]
            for (let k = 0, j = w; k < out; k++, j += 27) {
              sums[k] += red * (weights[j] - zero) + green * (weights[j + 1] - zero) + blue * (weights[j + 2] - zero)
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

// One double holds two integer dot products. Each signed sum is bounded
// by 512 * 255 * 255 < 2^25, so the pair is exact within 53 bits.
const BASE = 67108864
function unpack(y, p, step, pair, bias, scale) {
  const high = Math.round(pair / BASE)
  y[p] = clamp((pair - high * BASE + bias) * scale)
  y[p + step] = clamp((high + bias) * scale)
}

function pointwise(x, y, channels, { weights, biases, scale, zero }, logits, pairs, from, to, first, last) {
  const out = biases.length
  let start = from * channels, p = from * out
  for (; start + 8 * channels <= to * channels; start += 8 * channels, p += 8 * out) {
    for (let i = start, j = 0; j < 4 * channels; i += 2 * channels) {
      for (let q = i; q < i + channels; q++) pairs[j++] = x[q] + x[q + channels] * BASE
    }
    for (let k = first; k < last; k++) {
      let a = 0, b = 0, c = 0, d = 0
      for (let j = 0, w = k * channels; j < channels; j++, w++) {
        const weight = weights[w] - zero
        a += weight * pairs[j]
        b += weight * pairs[j + channels]
        c += weight * pairs[j + 2 * channels]
        d += weight * pairs[j + 3 * channels]
      }
      unpack(y, p + k, out, a, biases[k], scale)
      unpack(y, p + 2 * out + k, out, b, biases[k], scale)
      unpack(y, p + 4 * out + k, out, c, biases[k], scale)
      unpack(y, p + 6 * out + k, out, d, biases[k], scale)
    }
  }
  for (; start < to * channels; start += channels, p += out) {
    for (let k = first; k < last; k++) {
      let sum = biases[k]
      const w = k * channels
      for (let c = 0; c < channels; c++) sum += x[start + c] * (weights[w + c] - zero)
      y[p + k] = logits ? Math.round(sum * scale) : clamp(sum * scale)
    }
  }
}

// Split the graph outside the hot loops. Each iterator owns its workspaces,
// so two reads can interleave safely. Keep 8-position batches intact and
// split wide layers by output channels as well.
const BLOCK = 262144
function prepare() {
  const model = require('./weights')
  if (!buffer) buffer = wx.base64ToArrayBuffer(model.bytes)
  return model
}

function* predict(rgba, compact, onEmbedding) {
  const model = prepare()
  let embedding, patches
  let size = compact ? 64 : 160, channels = 3
  let x = new Int16Array(size * size * 3)
  for (let i = 0, j = 0; i < rgba.length; i += 4) {
    const alpha = rgba[i + 3] / 255
    for (let c = 0; c < 3; c++) x[j++] = 127 + Math.round((rgba[i + c] - 255) * alpha)
  }
  const work = [x, null]
  const pairs = new Float64Array(4 * 512)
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
    if (kernels.convolve(buffer, model.layers[l], x, y, size, channels, l)) {
      yield
    } else if (l === 0 || (l % 2 === 1 && l !== 27)) {
      const rows = Math.max(1, Math.floor(BLOCK / (side * out * (l === 0 ? 27 : 9))))
      for (let row = 0; row < side; row += rows) {
        spatial(x, y, size, channels, layer, l === 0, row, Math.min(row + rows, side))
        yield
      }
    } else {
      const count = side * side
      const step = Math.max(8, Math.floor(BLOCK / (8 * channels * out)) * 8)
      const filters = Math.floor(BLOCK / (channels * Math.min(8, count)))
      for (let from = 0; from < count; from += step) {
        for (let first = 0; first < out; first += filters) {
          pointwise(x, y, channels, layer, l === 27, pairs, from, Math.min(count, from + step), first, Math.min(out, first + filters))
          yield
        }
      }
    }
    size = side
    channels = out
    x = y
    // Stop after the 4×4 feature map. The classifier head has no labels
    // for most Chinese groceries, but these texture features are reusable.
    if (compact && l === 16) {
      const vector = new Float32Array(out)
      for (let i = 0; i < y.length; i++) vector[i % out] += y[i]
      for (let i = 0; i < out; i++) vector[i] /= size * size
      return vector
    }
    // Layer 22 is overwritten by the next pair of convolutions.
    if (l === 22 && onEmbedding) patches = new Uint8Array(y)
    if (l === 26) {
      x = new Int16Array(out)
      for (let i = 0; i < y.length; i++) x[i % out] += y[i]
      if (onEmbedding) embedding = new Float32Array(out)
      for (let i = 0; i < out; i++) {
        const mean = x[i] / 25
        if (embedding) embedding[i] = mean
        x[i] = Math.round(mean)
      }
      size = 1
    }
  }
  const values = Array.from(x, v => Math.exp(v * 0.146457195))
  const total = values.reduce((a,b) => a + b)
  const scores = values.map(v => v / total)
  if (embedding) onEmbedding(embedding, patches)
  return scores
}

function infer(rgba, cooperative = false, compact = false, cancelled, onEmbedding) {
  const graph = predict(rgba, compact, onEmbedding)
  function resume() {
    if (cancelled?.()) return null
    const start = Date.now()
    do {
      const step = graph.next()
      if (step.done) return step.value
    } while (!cooperative || Date.now() - start < 12)
    // A timer gives input and rendering a turn, unlike a resolved promise.
    return new Promise(resolve => setTimeout(resolve, 0)).then(resume)
  }
  return resume()
}

module.exports = { infer, prepare }
