// A local thumbnail for a tall, predominantly coloured bottle. A cast
// shadow on a neutral counter is dark but has little chroma. Use the two
// outer colour transitions per scanline, preserving all print in between.
function outline(pixels, width, height) {
  const left = new Int16Array(height), right = new Int16Array(height)
  const mid = width >> 1
  let top = height, bottom = -1, widest = 0, valid = 0
  for (let y = 0; y < height; y++) {
    let first = width, last = -1
    for (let x = 0; x < width; x++) {
      const i = (y * width + x) * 4
      const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2]
      const high = Math.max(r, g, b)
      if (pixels[i + 3] < 128 || high < 23 || high - Math.min(r, g, b) < Math.max(11, high * (g > r ? .23 : .43))) continue
      if (x < first) first = x
      last = x
    }
    if (last - first < width * .18 || first >= mid || last <= mid) continue
    if (first < 1 || last > width - 2) return null
    top = Math.min(y, top)
    bottom = y
    left[y] = first
    right[y] = last
    widest = Math.max(widest, last - first)
    valid++
  }
  const h = bottom - top + 1
  if (h < height * .80 || valid < h * .80 || h < 2.5 * widest || widest < width * .56) return null
  // Reject a missing cap, a clipped base or an irregular collection of items.
  if (top < 1 || bottom >= height - 1 || top > height * .09) return null
  // Bridge short horizontal bands of white writing without carving holes.
  for (let y = top + 1; y < bottom; y++) {
    if (left[y]) continue
    let end = y + 1
    while (end < bottom && !left[end]) end++
    if (end - y > height * .10) return null
    for (const side of [left, right]) {
      const start = side[y - 1]
      for (let k = y; k < end; k++) side[k] = start + (side[end] - start) * (k + 1 - y) / (end + 1 - y)
    }
    y = end
  }
  let jumps = 0, center = 0
  const median = (values, y) => {
    const neighbors = []
    for (let i = Math.max(top, y - 2); i <= Math.min(bottom, y + 2); i++) {
      if (values[i]) neighbors.push(values[i])
    }
    return neighbors.sort((a, b) => a - b)[neighbors.length >> 1]
  }
  const a = new Int16Array(height), b = new Int16Array(height)
  for (let y = top; y <= bottom; y++) {
    a[y] = median(left, y)
    b[y] = median(right, y)
    if (b[y] <= a[y]) return null
    if (y > top && (Math.abs(a[y] - a[y - 1]) + Math.abs(b[y] - b[y - 1])) > 6) jumps++
    center += Math.abs(a[y] + b[y] - width)
  }
  if (jumps > h * .045 || center > h * width * .19) return null
  // Estimate a slanted symmetry axis from cap and base. One edge often
  // disappears behind a highlight or lettering while the other stays clear.
  function axis(from, to) {
    const values = []
    for (let i = from; i < to; i++) values.push((a[i] + b[i]) / 2)
    return values.sort((u, v) => u - v)[values.length >> 1]
  }
  const n = Math.round(h * .12)
  const cap = axis(top, top + n), base = axis(bottom - n, bottom)
  if (Math.abs(cap - base) > width * .18) return null
  // The brighter strip of counter is normally the unshadowed side.
  let bias = 0
  for (let y = top; y <= bottom; y++) {
    bias += pixels[(y * width + 2) * 4 + 1] - pixels[((y + 1) * width - 3) * 4 + 1]
  }
  const radii = new Float32Array(height)
  for (let y = top; y <= bottom; y++) {
    const x = cap + (base - cap) * (y - top - n / 2) / (h - n)
    const l = x - a[y], r = b[y] - x
    radii[y] = bias < -h * 12 ? r : bias > h * 12 ? l : (l + r) / 2
    if (radii[y] > width * .46) return null
  }
  for (let y = top; y <= bottom; y++) {
    const x = cap + (base - cap) * (y - top - n / 2) / (h - n)
    let sum = 0, count = 0
    for (let k = Math.max(top, y - 4); k <= Math.min(bottom, y + 4); k++) {
      sum += radii[k]
      count++
    }
    const r = sum / count
    // Retain a narrow strip of dark print that still has colour support.
    const extra = Math.min(6, r * .14)
    a[y] = Math.round(x - r - (bias < 0 ? Math.max(0, Math.min(extra, x - r - a[y])) : 0))
    b[y] = Math.round(x + r + (bias > 0 ? Math.max(0, Math.min(extra, b[y] - x - r)) : 0))
  }
  for (let y = 0; y < height; y++) {
    const lo = (a[Math.max(top, y - 1)] + 2 * a[y] + a[Math.min(bottom, y + 1)]) / 4
    const hi = (b[Math.max(top, y - 1)] + 2 * b[y] + b[Math.min(bottom, y + 1)]) / 4
    for (let x = 0, i = y * width * 4 + 3; x < width; x++, i += 4) {
      const coverage = Math.min(x - lo, hi - x, y - top, bottom - y) + .65
      if (coverage < 1) pixels[i] = Math.round(pixels[i] * Math.max(0, coverage))
    }
  }
  return pixels
}

function preview(image, region) {
  const [x, y, w, h] = region
  if (h < 2.5 * w || w < 16) return ''
  const scale = Math.max(image.width, image.height) / 160
  const sourceW = w * scale * 1.30, sourceH = h * scale * 1.12
  const sx = image.width / 2 + (x + w / 2 - 80) * scale - sourceW / 2
  const sy = image.height / 2 + (y + h / 2 - 80) * scale - sourceH / 2
  if (sx < 0 || sy < 0 || sx + sourceW > image.width || sy + sourceH > image.height) return ''
  const height = 420, width = Math.round(height * sourceW / sourceH)
  const canvas = wx.createOffscreenCanvas({ type: '2d', width, height })
  const ctx = canvas.getContext('2d')
  ctx.drawImage(image, sx, sy, sourceW, sourceH, 0, 0, width, height)
  const frame = ctx.getImageData(0, 0, width, height)
  if (!outline(frame.data, width, height)) return ''
  ctx.putImageData(frame, 0, 0)
  const png = canvas.toDataURL('image/png')
  return png.startsWith('data:image/png;base64,') && png.length < 230000 ? png : ''
}

module.exports = { outline, preview }
