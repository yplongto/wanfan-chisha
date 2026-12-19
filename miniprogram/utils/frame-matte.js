// Copy from the native frame before yielding. Only the tracker owns the
// reduced view and the two data URLs. None of them is written to disk here.
function sample(frame, limit = 384) {
  const { width: w, height: h, data } = frame || {}
  const side = Math.max(w, h)
  if (!Number.isInteger(limit) || limit < 64 || limit > 384 || !Number.isInteger(w) || !Number.isInteger(h) || Math.min(w, h) < Math.max(64, side * .4) ||
      side > 8192 || data?.byteLength !== w * h * 4 || (!ArrayBuffer.isView(data) && !(data instanceof ArrayBuffer))) return null
  const src = ArrayBuffer.isView(data) ? new Uint8Array(data.buffer, data.byteOffset, data.byteLength)
    : new Uint8Array(data)
  const step = Math.max(1, side / limit)
  const width = Math.round(w / step), height = Math.round(h / step)
  const pixels = new Uint8ClampedArray(width * height * 4)
  if (step === 1) pixels.set(src)
  else for (let y = 0, p = 0; y < height; y++) {
    const row = Math.floor((y + .5) * h / height) * w
    for (let x = 0; x < width; x++) {
      const i = (row + Math.floor((x + .5) * w / width)) * 4
      pixels[p++] = src[i]
      pixels[p++] = src[i + 1]
      pixels[p++] = src[i + 2]
      pixels[p++] = 255
    }
  }
  return { width, height, data: pixels }
}

function encode({ width, height, data }, png) {
  const canvas = wx.createOffscreenCanvas({ type: '2d', width, height })
  const ctx = canvas.getContext('2d')
  const image = ctx.createImageData ? ctx.createImageData(width, height) : ctx.getImageData(0, 0, width, height)
  image.data.set(data)
  ctx.putImageData(image, 0, 0)
  if (png) {
    const url = canvas.toDataURL('image/png')
    return url?.startsWith('data:image/png;base64,iVBORw0KGgo') && url.length <= 192000 ? url : ''
  }
  for (const quality of [.82, .64]) {
    const url = canvas.toDataURL('image/jpeg', quality)
    if (url?.startsWith('data:image/jpeg;base64,/9j/') && url.length <= 76023) return url
  }
  return ''
}

function original(frame) {
  try {
    const view = sample(frame)
    return view ? encode(view, false) : ''
  } catch (_) { return '' }
}

// Look for a bright ceramic rim with a consistent transition to the table.
// Search coarsely, then refine where the evidence is strongest. No ellipse
// is drawn for a plate-sized blob without a visible rim on several sides.
const rays = Array.from({ length: 48 }, (_, k) => [Math.cos(k * Math.PI / 24), Math.sin(k * Math.PI / 24)])
function plate({ width: w, height: h, data: pixels }, mask) {
  const side = Math.min(w, h)
  const luma = new Uint8Array(w * h)
  for (let i = 0, p = 0; i < luma.length; i++, p += 4) {
    luma[i] = (pixels[p] + 2 * pixels[p + 1] + pixels[p + 2]) >> 2
  }
  let best = 0, cx, cy, rx, ry
  function check(x, y, a, b, gap) {
    let score = 0
    for (let i = 0; i < rays.length; i++) {
      const dx = rays[i][0], dy = rays[i][1]
      const u = x + dx * a, v = y + dy * b
      if (u < gap || v < gap || u >= w - gap || v >= h - gap) continue
      const inside = luma[((v - dy * gap) | 0) * w + ((u - dx * gap) | 0)]
      const outside = luma[((v + dy * gap) | 0) * w + ((u + dx * gap) | 0)]
      if (inside > 142) score += Math.max(0, Math.min(90, inside - outside - 14))
    }
    if (score > best) { best = score; cx = x; cy = y; rx = a; ry = b }
  }
  const d = side * .04
  for (let x = -2; x <= 2; x++) for (let y = -2; y <= 2; y++) {
    for (let r = 8; r <= 13; r++) for (let s = r - 2; s <= r + 1; s++) {
      check(w / 2 + x * d, h / 2 + y * d, r * d, s * d, d * .8)
    }
  }
  if (best < 1240) return false
  for (let delta = d / 2; delta > .25; delta /= 2) {
    const x = cx, y = cy, a = rx, b = ry
    best = 0
    for (let i = -1; i <= 1; i++) for (let j = -1; j <= 1; j++) {
      for (let k = -1; k <= 1; k++) for (let l = -1; l <= 1; l++) {
        check(x + i * delta, y + j * delta, a + k * delta, b + l * delta, Math.max(1.3, delta * 1.3))
      }
    }
    if (!best) return false
  }
  if (best < (mask ? 1800 : 2260)) return false
  // A circular patch of food or a bright arc across one side of the dish
  // must not cut away the foreground found by the independent network.
  if (mask) {
    let overlap = 0, area = 0, disk = 0
    for (let i = 0; i < 1600; i++) {
      const dx = ((i % 40 + .5) * w / 40 - cx) / rx
      const dy = (((i / 40 | 0) + .5) * h / 40 - cy) / ry
      if (dx * dx + dy * dy < 1) {
        disk++
        if (mask[i] > 128) overlap++
      }
      if (mask[i] > 128) area++
    }
    if (overlap < area * .9 || overlap < disk * .73) return false
  }
  for (let y = 0, p = 3; y < h; y++) {
    const dy = (y + .5 - cy) / ry
    for (let x = 0; x < w; x++, p += 4) {
      const dx = (x + .5 - cx) / rx
      pixels[p] = 255 * ((1 - dx * dx - dy * dy) * rx * .4)
    }
  }
  return true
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

function applyMask({ width, height, data: pixels }, mask) {
  if (!usable(mask)) return false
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
  return true
}

// A single item on a plain counter may not have a dish mask. Keep the
// centre-connected foreground only when the border has a stable colour.
function item({ width: w, height: h, data }) {
  const n = w * h, perimeter = 2 * (w + h - 2)
  let r = 0, g = 0, b = 0
  for (let i = 0; i < n; i++) {
    if (i >= w && i < n - w && i % w && i % w !== w - 1) continue
    r += data[i * 4]
    g += data[i * 4 + 1]
    b += data[i * 4 + 2]
  }
  r /= perimeter
  g /= perimeter
  b /= perimeter
  const alpha = new Uint8Array(n), queue = new Uint16Array(n)
  let count = 0, edge = 0
  for (let i = 0, p = 0; i < n; i++, p += 4) {
    const distance = Math.max(Math.abs(data[p] - r), Math.abs(data[p + 1] - g), Math.abs(data[p + 2] - b))
    if (distance < 34) continue
    if (i < w || i >= n - w || i % w === 0 || i % w === w - 1) {
      if (++edge > perimeter * .06) return false
      continue
    }
    alpha[i] = 1
    count++
  }
  const seed = (h >> 1) * w + (w >> 1)
  if (!alpha[seed] || count < n * .06 || count > n * .76) return false
  let tail = 0
  function visit(i) {
    if (alpha[i] === 1) {
      alpha[i] = 2
      queue[tail++] = i
    }
  }
  visit(seed)
  for (let head = 0; head < tail; head++) {
    const i = queue[head]
    visit(i - 1)
    visit(i + 1)
    visit(i - w)
    visit(i + w)
  }
  if (tail < count * .9) return false
  for (let i = 0; i < n; i++) {
    const inside = alpha[i] === 2
    const coverage = (alpha[i - 1] === 2) + (alpha[i + 1] === 2) +
      (alpha[i - w] === 2) + (alpha[i + w] === 2)
    data[i * 4 + 3] = (inside ? 143 : 0) + 28 * coverage
  }
  return true
}

function preview(frame, mask) {
  try {
    const view = sample(frame, 224)
    if (!view) return ''
    const valid = usable(mask) ? mask : null
    if (!plate(view, valid) && !(valid ? applyMask(view, valid) : item(view))) return ''
    return encode(view, true)
  } catch (_) { return '' }
}

module.exports = { sample, original, preview, usable, applyMask }
