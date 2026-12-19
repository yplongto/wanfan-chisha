// Small, disposable 40×40 foreground mask. Only parameters are cached.
// The thumbnail is always drawn from the verified still, never a camera frame.
let layers
function load() {
  if (layers) return layers
  const raw = require('./matte-weights')
  const floats = s => new Float32Array(wx.base64ToArrayBuffer(s))
  const widths = [5, 8, 12, 16, 20, 36, 24, 16]
  const channels = [8, 12, 16, 20, 20, 12, 8, 6]
  const net = channels.map((out, i) => {
    const [matrix, scale, bias] = raw[i]
    const q = new Int8Array(wx.base64ToArrayBuffer(matrix))
    const step = floats(scale), b = floats(bias)
    if (q.length !== widths[i] * out * 9 || step.length !== out || b.length !== out) throw Error('Mask shape')
    const weights = new Float32Array(q.length)
    for (let j = 0; j < q.length; j++) weights[j] = q[j] * step[j % out]
    return { weights, b, out }
  })
  net.push(floats(raw[8]))
  if (net[8].length !== 7) throw Error('Mask output')
  layers = net
  return layers
}

function conv(x, side, stride, { weights, b, out }) {
  const count = x.length / (side * side), n = side / stride
  const result = new Float32Array(n * n * out)
  for (let y = 0, p = 0; y < side; y += stride) {
    for (let col = 0; col < side; col += stride, p += out) {
      result.set(b, p)
      for (let dy = y ? -1 : 0; dy <= (y + 1 < side ? 1 : 0); dy++) {
        const dx = col ? -1 : 0
        let i = ((y + dy) * side + col + dx) * count
        const end = i + (Math.min(2, side - col) - dx) * count
        let w = ((dy + 1) * 3 + dx + 1) * count * out
        for (; i < end; i++) {
          const v = x[i]
          if (v === 0) { w += out; continue }
          for (let j = p; j < p + out; j++) result[j] += weights[w++] * v
        }
      }
      for (let j = p; j < p + out; j++) if (result[j] < 0) result[j] = 0
    }
  }
  return result
}

function link(a, b, side) {
  const n = a.length / (side * side), m = b.length * 4 / (side * side)
  const input = new Float32Array(a.length + 4 * b.length)
  for (let y = 0, p = 0, k = 0; y < side; y++) {
    for (let x = 0; x < side; x++) {
      let offset = ((y >> 1) * (side >> 1) + (x >> 1)) * m
      for (let i = 0; i < n; i++) input[p++] = a[k++]
      for (let i = 0; i < m; i++) input[p++] = b[offset++]
    }
  }
  return input
}

function predict(input) {
  const net = load()
  const a = conv(input, 80, 2, net[0])
  const b = conv(a, 40, 2, net[1])
  const c = conv(b, 20, 2, net[2])
  const d = conv(conv(c, 10, 2, net[3]), 5, 1, net[4])
  const f = conv(link(c, d, 10), 10, 1, net[5])
  const g = conv(link(b, f, 20), 20, 1, net[6])
  const h = conv(link(a, g, 40), 40, 1, net[7])
  const weights = net[8], mask = new Uint8Array(1600)
  for (let i = 0, k = 0; i < mask.length; i++) {
    let v = weights[6]
    for (let j = 0; j < 6; j++) v += h[k++] * weights[j]
    mask[i] = Math.round(255 / (1 + Math.exp(-v)))
  }
  return mask
}

// Read and reduce RGBA synchronously; WeChat may recycle the frame on return.
function input(pixels, w, h) {
  if (Math.min(w, h) < 80 || pixels?.length !== w * h * 4) return null
  const data = new Float32Array(80 * 80 * 5)
  let low = 255, high = 0
  for (let y = 0, p = 0; y < 80; y++) {
    const y0 = Math.floor((y + .25) * h / 80) * w, y1 = Math.floor((y + .75) * h / 80) * w
    for (let x = 0; x < 80; x++) {
      const x0 = Math.floor((x + .25) * w / 80), x1 = Math.floor((x + .75) * w / 80)
      const a = 4 * (y0 + x0), b = 4 * (y0 + x1), c = 4 * (y1 + x0), d = 4 * (y1 + x1)
      for (let j = 0; j < 3; j++) {
        const v = (pixels[a + j] + pixels[b + j] + pixels[c + j] + pixels[d + j]) * .25
        low = Math.min(low, v)
        high = Math.max(high, v)
        data[p++] = v / 128 - 1
      }
      data[p++] = Math.abs(x / 39.5 - 1)
      data[p++] = Math.abs(y / 39.5 - 1)
    }
  }
  return high - low >= 28 ? data : null
}

function usable(mask) {
  if (mask?.length !== 1600) return false
  let area = 0, center = 0, uncertain = 0
  for (let y = 0, p = 0; y < 40; y++) {
    for (let x = 0; x < 40; x++, p++) {
      const v = mask[p]
      if (v > 128) area++
      if (x >= 14 && x < 26 && y >= 14 && y < 26 && v > 192) center++
      if (v > 48 && v < 207) uncertain++
    }
  }
  return area > 240 && area < 1430 && center >= 114 && uncertain < 360
}

function maskFor(frame) {
  const x = input(new Uint8Array(frame.data), frame.width, frame.height)
  if (!x) return null
  const mask = predict(x)
  return usable(mask) ? mask : null
}

function preview(image, cached) {
  const size = Math.max(image.width, image.height)
  const width = Math.round(176 * image.width / size), height = Math.round(176 * image.height / size)
  if (Math.min(width, height) < 80) return ''
  const canvas = wx.createOffscreenCanvas({ type: '2d', width, height })
  const ctx = canvas.getContext('2d')
  ctx.drawImage(image, 0, 0, width, height)
  const frame = ctx.getImageData(0, 0, width, height)
  const pixels = frame.data
  let mask = cached
  if (!mask) {
    const data = input(pixels, width, height)
    if (!data) return ''
    mask = predict(data)
  }
  if (!usable(mask)) return ''
  for (let y = 0, p = 3; y < height; y++) {
    const sy = Math.max(0, Math.min(39, (y + .5) * 40 / height - .5))
    const row = Math.floor(sy), next = Math.min(39, row + 1), fy = sy - row
    for (let x = 0; x < width; x++, p += 4) {
      const sx = Math.max(0, Math.min(39, (x + .5) * 40 / width - .5))
      const col = Math.floor(sx), right = Math.min(39, col + 1), fx = sx - col
      const a = mask[row * 40 + col] * (1 - fx) + mask[row * 40 + right] * fx
      const b = mask[next * 40 + col] * (1 - fx) + mask[next * 40 + right] * fx
      const alpha = Math.max(0, Math.min(1, (a + fy * (b - a) - 70) / 110))
      pixels[p] = Math.round(pixels[p] * alpha)
    }
  }
  ctx.putImageData(frame, 0, 0)
  const png = canvas.toDataURL('image/png')
  return png.startsWith('data:image/png;base64,') && png.length < 192000 ? png : ''
}

module.exports = { input, predict, usable, maskFor, preview }
