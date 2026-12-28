const _sCols = new Int32Array(640), _sFx = new Float32Array(640)
let _mCols = new Uint8Array(640), _mW = new Float32Array(640)
const _mRow = new Float32Array(80)
function sample(frame, limit = 384, bilinear = false) {
 const { width: w, height: h, data } = frame || {}
 const side = Math.max(w, h)
 if (!Number.isInteger(limit) || limit < 64 || limit > 640 || !Number.isInteger(w) || !Number.isInteger(h) || Math.min(w, h) < Math.max(64, side * .4) ||
   side > 8192 || data?.byteLength !== w * h * 4 || (!ArrayBuffer.isView(data) && !(data instanceof ArrayBuffer))) return null
 const src = ArrayBuffer.isView(data) ? new Uint8Array(data.buffer, data.byteOffset, data.byteLength)
  : new Uint8Array(data)
 const step = Math.max(1, side / limit)
 const width = Math.round(w / step), height = Math.round(h / step)
 const pixels = new Uint8ClampedArray(width * height * 4)
 if (step === 1) pixels.set(src)
 else if (bilinear || limit > 384) {
  const wMax = w - 2, hMax = h - 2, stride = w * 4
  for (let x = 0; x < width; x++) {
   const sx = (x + .5) * w / width - .5
   const col = sx <= 0 ? 0 : (sx | 0) > wMax ? wMax : sx | 0
   _sCols[x] = col * 4
   _sFx[x] = sx - col
  }
  for (let y = 0, p = 0; y < height; y++) {
   const sy = (y + .5) * h / height - .5
   const row = sy <= 0 ? 0 : (sy | 0) > hMax ? hMax : sy | 0
   const fy = sy - row, ify = 1 - fy, rowOff = row * stride
   for (let x = 0; x < width; x++) {
    const i = rowOff + _sCols[x], j = i + stride, fx = _sFx[x], ifx = 1 - fx
    const w00 = ifx * ify, w01 = fx * ify, w10 = ifx * fy, w11 = fx * fy
    pixels[p++] = (src[i] * w00 + src[i + 4] * w01 + src[j] * w10 + src[j + 4] * w11 + .5) | 0
    pixels[p++] = (src[i + 1] * w00 + src[i + 5] * w01 + src[j + 1] * w10 + src[j + 5] * w11 + .5) | 0
    pixels[p++] = (src[i + 2] * w00 + src[i + 6] * w01 + src[j + 2] * w10 + src[j + 6] * w11 + .5) | 0
    pixels[p++] = 255
   }
  }
 } else {
  const stride = w * 4
  for (let x = 0; x < width; x++) _sCols[x] = Math.floor((x + .5) * w / width) * 4
  for (let y = 0, p = 0; y < height; y++) {
   const rowOff = Math.floor((y + .5) * h / height) * stride
   for (let x = 0; x < width; x++) {
    const i = rowOff + _sCols[x]
    pixels[p++] = src[i]
    pixels[p++] = src[i + 1]
    pixels[p++] = src[i + 2]
    pixels[p++] = 255
   }
  }
 }
 return { width, height, data: pixels }
}
function sampleBilinear(frame, limit = 240) {
 return sample(frame, limit, true)
}
function encode({ width, height, data }, png, highDetail = false, compact = false) {
 const canvas = wx.createOffscreenCanvas({ type: '2d', width, height })
 const ctx = canvas.getContext('2d')
 const image = ctx.createImageData ? ctx.createImageData(width, height) : ctx.getImageData(0, 0, width, height)
 image.data.set(data)
 ctx.putImageData(image, 0, 0)
 if (png) {
  const url = canvas.toDataURL('image/png')
  return url?.startsWith('data:image/png;base64,iVBORw0KGgo') && url.length <= 192000 ? url : ''
 }
 if (highDetail) {
  let fallback = ''
  for (const quality of [.76, .66, .58]) {
   const url = canvas.toDataURL('image/jpeg', quality)
   if (!url?.startsWith('data:image/jpeg;base64,/9j/')) continue
   if (url.length <= 75500) return url
   if (quality === .66 && url.length <= 145000) fallback = url
  }
  return fallback
 }
 for (const quality of compact ? [.64] : [.82, .64]) {
  const url = canvas.toDataURL('image/jpeg', quality)
  if (url?.startsWith('data:image/jpeg;base64,/9j/') && url.length <= 76023) return url
 }
 return ''
}
function original(frame, limit = 384) {
 try {
  const view = sample(frame, limit)
  if (!view) return ''
  const url = encode(view, false, limit > 448)
  if (url) return url
  if (limit > 384) {
   const compact = sample(view, 384)
   return compact ? encode(compact, false, false, true) : ''
  }
  return ''
 } catch (_) { return '' }
}
function primarySide(width, height) {
 return width > height * 1.12 ? width : Math.min(width, height) * .94
}
function primaryMask(alpha, { width, height }) {
 const side = primarySide(width, height)
 const w = side / width, h = side / height
 return { alpha, crop: [(1 - w) / 2, (1 - h) / 2, w, h] }
}
function maskBox(mask, width, height) {
 if (!mask?.crop) return [0, 0, width, height]
 const [x, y, w, h] = mask.crop
 return [x * width, y * height, w * width, h * height]
}
const rayX = Float64Array.from({ length: 48 }, (_, k) => Math.cos(k * Math.PI / 24))
const rayY = Float64Array.from({ length: 48 }, (_, k) => Math.sin(k * Math.PI / 24))
function plate({ width: w, height: h, data: pixels }, mask) {
 const side = Math.min(w, h)
 const luma = new Uint8Array(w * h)
 for (let i = 0, p = 0; i < luma.length; i++, p += 4) {
  luma[i] = (pixels[p] + 2 * pixels[p + 1] + pixels[p + 2]) >> 2
 }
 let best = 0, cx, cy, rx, ry
 function check(x, y, a, b, gap, floor) {
  let score = 0
  const xMax = w - gap, yMax = h - gap
  for (let i = 0; i < 48; i++) {
   const dx = rayX[i], dy = rayY[i]
   const u = x + dx * a, v = y + dy * b
   if (u >= gap && v >= gap && u < xMax && v < yMax) {
    const inside = luma[((v - dy * gap) | 0) * w + ((u - dx * gap) | 0)]
    if (inside > 142) {
     const d = inside - luma[((v + dy * gap) | 0) * w + ((u + dx * gap) | 0)] - 14
     if (d > 0) score += d < 90 ? d : 90
    }
   }
   if (score + (47 - i) * 90 <= floor) return
  }
  if (score > best) { best = score; cx = x; cy = y; rx = a; ry = b }
 }
 const d = side * .04
 for (let x = -2; x <= 2; x++) for (let y = -2; y <= 2; y++) {
  for (let r = 8; r <= 13; r++) for (let s = r - 2; s <= r + 1; s++) {
   check(w / 2 + x * d, h / 2 + y * d, r * d, s * d, d * .8, best < 1239 ? 1239 : best)
  }
 }
 if (best < 1240) return false
 for (let delta = d / 2; delta > .25; delta /= 2) {
  const x = cx, y = cy, a = rx, b = ry
  best = 0
  const gap = Math.max(1.3, delta * 1.3)
  for (let i = -1; i <= 1; i++) for (let j = -1; j <= 1; j++) {
   for (let k = -1; k <= 1; k++) for (let l = -1; l <= 1; l++) {
    check(x + i * delta, y + j * delta, a + k * delta, b + l * delta, gap, best)
   }
  }
  if (!best) return false
 }
 if (best < (mask ? 1800 : 2260)) return false
 const [left, top, mw, mh] = maskBox(mask, w, h)
 if (mask) {
  const alpha = mask.alpha || mask
  let overlap = 0, area = 0, disk = 0
  for (let i = 0; i < 1600; i++) {
   const x = left + (i % 40 + .5) * mw / 40
   const y = top + ((i / 40 | 0) + .5) * mh / 40
   if (x < 0 || y < 0 || x >= w || y >= h) continue
   const dx = (x - cx) / rx, dy = (y - cy) / ry
   if (dx * dx + dy * dy < 1) {
    disk++
    if (alpha[i] > 128) overlap++
   }
   if (alpha[i] > 128) area++
  }
  if (overlap < area * .9 || overlap < disk * .73) return false
 }
 for (let y = 0, p = 3; y < h; y++) {
  const dy = (y + .5 - cy) / ry
  for (let x = 0; x < w; x++, p += 4) {
   const dx = (x + .5 - cx) / rx
   pixels[p] = x + .5 < left || x + .5 >= left + mw || y + .5 < top || y + .5 >= top + mh
    ? 0 : 255 * ((1 - dx * dx - dy * dy) * rx * .4)
  }
 }
 return true
}
function usable(mask, centerSupport) {
 mask = mask?.alpha || mask
 const side = mask?.length === 1600 ? 40 : mask?.length === 6400 ? 80 : 0
 if (!side) return false
 const scale = side / 40, cells = scale * scale
 let area = 0, center = 0, centerMid = 0, midSolid = 0, clear = 0, solid = 0, uncertain = 0, diff = 0
 let x0 = side, y0 = side, x1 = 0, y1 = 0, edge = 0, strong = 0
 for (let y = 0, p = 0; y < side; y++) {
  for (let x = 0; x < side; x++, p++) {
   const v = mask[p]
   if (!(v >= 0 && v <= 255)) return false
   if (v > 128) {
    area++
    if (v >= 204) strong++
    if (x === 0 || y === 0 || x === side - 1 || y === side - 1) edge++
    if (x < x0) x0 = x
    if (x > x1) x1 = x
    if (y < y0) y0 = y
    if (y > y1) y1 = y
   }
   if (v <= 76) clear++
   else if (v >= 180) solid++
   else uncertain++
   if (x >= 10 * scale && x < 30 * scale && y >= 10 * scale && y < 30 * scale) {
    if (v >= 180) midSolid++
    if (x >= 14 * scale && x < 26 * scale && y >= 14 * scale && y < 26 * scale) {
     const support = centerSupport ? centerSupport[p] : v
     if (support > 192) center++
     if (support > 128) centerMid++
    }
   }
   if (x + 1 < side) diff += Math.abs(v - mask[p + 1])
   if (y + 1 < side) diff += Math.abs(v - mask[p + side])
  }
 }
 if (area >= 1510 * cells || clear < 48 * cells || uncertain >= 680 * cells || diff >= 100000 * scale) return false
 if (area > 160 * cells && solid >= 140 * cells &&
   (center >= 48 * cells || (midSolid >= 80 * cells && centerMid >= 24 * cells))) return true
 const w = x1 - x0 + 1, h = y1 - y0 + 1
 if (edge > Math.max(3 * scale, area * .035 / scale) || strong < area * .45 ||
   clear < 300 * cells || area < 26 * cells || diff > 900 * area / scale) return false
 return area >= .24 * w * h || (Math.max(w, h) >= 14 * scale && area >= .12 * w * h)
}
function applyMaskSoft({ width, height }, mask, logits = false) {
 const size = (mask?.alpha || mask)?.length
 const side = size === 1600 ? 40 : size === 6400 ? 80 : 0
 if (!side) return null
 const [left, top, mw, mh] = maskBox(mask, width, height)
 if (!(mw > 0 && mh > 0) || !Number.isFinite(mw + mh + left + top)) return null
 mask = mask.alpha || mask
 const sxScale = side / mw, syScale = side / mh
 const soft = logits ? new Float32Array(width * height) : new Uint8Array(width * height)
 const start = Math.max(0, Math.ceil(left - .5)), end = Math.min(width, Math.ceil(left + mw - .5))
 if (width > _mCols.length) {
  _mCols = new Uint8Array(width)
  _mW = new Float32Array(width)
 }
 const cols = _mCols, weights = _mW, row = _mRow
 for (let x = start; x < end; x++) {
  const sx = Math.max(0, Math.min(side - 1, (x + .5 - left) * sxScale - .5))
  cols[x] = Math.min(side - 2, sx | 0)
  weights[x] = sx - cols[x]
 }
 const maxR0 = size - side
 for (let y = 0; y < height; y++) {
  const py = y + .5
  if (py < top || py >= top + mh) continue
  const sy = Math.max(0, Math.min(side - 1, (py - top) * syScale - .5))
  const r0 = (sy | 0) * side, r1 = r0 + side > maxR0 ? maxR0 : r0 + side, fy = sy - (sy | 0), ify = 1 - fy
  if (r0 === r1 || fy === 0) {
   for (let k = 0; k < side; k++) row[k] = mask[r0 + k]
  } else {
   for (let k = 0; k < side; k++) row[k] = mask[r0 + k] * ify + mask[r1 + k] * fy
  }
  if (logits) {
   for (let x = start, i = y * width + start; x < end; x++, i++) {
    const k = cols[x], rk = row[k]
    soft[i] = rk + (row[k + 1] - rk) * weights[x]
   }
  } else {
   for (let x = start, i = y * width + start; x < end; x++, i++) {
    const k = cols[x], rk = row[k]
    soft[i] = (rk + (row[k + 1] - rk) * weights[x] + .5) | 0
   }
  }
 }
 return soft
}
function applyMask(view, mask) {
 if (!usable(mask)) return false
 const soft = applyMaskSoft(view, mask)
 if (!soft) return false
 const pixels = view.data
 let transparent = 0, solid = 0
 for (let i = 0, p = 3; i < soft.length; i++, p += 4) {
  const v = soft[i]
  if (v <= 76) pixels[p] = 0
  else if (v < 180) {
   const t = (v - 76) / 104
   pixels[p] = (pixels[p] * t * t * (3 - 2 * t) + .5) | 0
  }
  if (!pixels[p]) transparent++
  else if (pixels[p] > 192) solid++
 }
 return transparent >= soft.length * .01 && solid >= Math.max(48, soft.length * .008)
}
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
 const alpha = new Uint8Array(n), queue = new Uint32Array(n)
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
 for (let y = 0, i = 0, p = 3; y < h; y++) {
  for (let x = 0; x < w; x++, i++, p += 4) {
   const inside = alpha[i] === 2
   const coverage = (x > 0 && alpha[i - 1] === 2) + (x + 1 < w && alpha[i + 1] === 2) +
    (y > 0 && alpha[i - w] === 2) + (y + 1 < h && alpha[i + w] === 2)
   data[p] = (inside ? 143 : 0) + 28 * coverage
  }
 }
 return true
}
const rejected = new WeakMap()
function rejectPreview(frame, mask) {
 if (frame && typeof frame === 'object' && mask) {
  rejected.set(frame, mask)
  Promise.resolve().then(() => rejected.delete(frame))
 }
 return ''
}
function preview(frame, mask) {
 try {
  if (mask && rejected.get(frame) === mask) return ''
  const view = sampleBilinear(frame, 224)
  if (!view) return ''
  const valid = usable(mask) ? mask : null
  if (!plate(view, valid) && !(valid ? applyMask(view, valid) : item(view))) return ''
  return encode(view, true)
 } catch (_) { return '' }
}
function stickerTask(previewFrame, mask, cached, fallback) {
 const draw = () => cached || preview(previewFrame(), mask) || fallback?.() || ''
 if (cached || mask) draw.fast = true
 return draw
}
module.exports = { sample, sampleBilinear, original, preview, stickerTask, usable, applyMask, applyMaskSoft,
 primarySide, primaryMask, rejectPreview }
