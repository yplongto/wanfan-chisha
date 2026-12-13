const MAX_SIDE = 640
const CORE_ALPHA = 160
const DETAIL_ALPHA = 112
const PNG_PREFIX = 'data:image/png;base64,'
const PNG_HEADER = 'iVBORw0KGgoAAAANSUhEUg'

function supportedSize(width, height) {
  return Number.isInteger(width) && Number.isInteger(height) &&
    width >= 16 && height >= 16 && width <= MAX_SIDE && height <= MAX_SIDE
}

function readAlpha(rgba, width, height) {
  const count = width * height
  const alpha = new Uint8Array(count)
  let clear = 0, solid = 0, opaque = 0, partial = 0
  let left = width, right = -1, top = height, bottom = -1
  for (let y = 0, i = 0; y < height; y++) {
    for (let x = 0; x < width; x++, i++) {
      const value = alpha[i] = rgba[4 * i + 3]
      if (value <= 8) clear++
      else if (value < 245) partial++
      else opaque++
      if (value < CORE_ALPHA) continue
      solid++
      if (x < left) left = x
      if (x > right) right = x
      if (y < top) top = y
      bottom = y
    }
  }
  if (clear < count * .035 || solid < count * .009) return null

  // The server can also center a flat, opaque rectangular photo on a clear canvas.
  const boxArea = (right - left + 1) * (bottom - top + 1)
  if (opaque >= boxArea * .985 && partial < opaque * .015) return null
  return { alpha, solid }
}

function findCores(alpha, labels, queue, width, height) {
  const cores = [null]
  const minArea = Math.max(4, Math.round(alpha.length * .00004))
  for (let y = 2, i = 2 * width + 2; y < height - 2; y++, i += 4) {
    for (let x = 2; x < width - 2; x++, i++) {
      // Erode only the seeds so fine details can be recovered from the input alpha.
      if (alpha[i] >= CORE_ALPHA && alpha[i - 1] >= CORE_ALPHA && alpha[i + 1] >= CORE_ALPHA &&
          alpha[i - 2] >= CORE_ALPHA && alpha[i + 2] >= CORE_ALPHA &&
          alpha[i - width] >= CORE_ALPHA && alpha[i + width] >= CORE_ALPHA &&
          alpha[i - 2 * width] >= CORE_ALPHA && alpha[i + 2 * width] >= CORE_ALPHA) labels[i] = -1
    }
  }
  for (let start = 0; start < labels.length; start++) {
    if (labels[start] !== -1) continue
    const id = cores.length
    let area = 1
    let left = width, right = -1, top = height, bottom = -1
    queue[0] = start
    labels[start] = id
    for (let head = 0; head < area; head++) {
      const i = queue[head], x = i % width, y = (i - x) / width
      if (x < left) left = x
      if (x > right) right = x
      if (y < top) top = y
      if (y > bottom) bottom = y
      if (labels[i - 1] === -1) { labels[i - 1] = id; queue[area++] = i - 1 }
      if (labels[i + 1] === -1) { labels[i + 1] = id; queue[area++] = i + 1 }
      if (labels[i - width] === -1) { labels[i - width] = id; queue[area++] = i - width }
      if (labels[i + width] === -1) { labels[i + width] = id; queue[area++] = i + width }
    }
    if (area < minArea) {
      for (let j = 0; j < area; j++) labels[queue[j]] = 0
      continue
    }
    cores.push({ area, left, top, right, bottom, keep: false, distance: Infinity })
    if (cores.length > 257) return null
  }
  return cores
}

function measureCoreDistances(cores, labels, width, height) {
  // Chamfer distance to a substantial core, using the shape instead of its box.
  const distances = new Uint16Array(labels.length)
  distances.fill(3 * (width + height) + 1)
  for (let y = 0, i = 0; y < height; y++) {
    for (let x = 0; x < width; x++, i++) {
      if (labels[i] && cores[labels[i]].keep) {
        distances[i] = 0
        continue
      }
      let distance = distances[i]
      if (x) distance = Math.min(distance, distances[i - 1] + 3)
      if (y) {
        distance = Math.min(distance, distances[i - width] + 3)
        if (x) distance = Math.min(distance, distances[i - width - 1] + 4)
        if (x + 1 < width) distance = Math.min(distance, distances[i - width + 1] + 4)
      }
      distances[i] = distance
    }
  }
  for (let y = height - 1, i = labels.length - 1; y >= 0; y--) {
    for (let x = width - 1; x >= 0; x--, i--) {
      let distance = distances[i]
      if (x + 1 < width) distance = Math.min(distance, distances[i + 1] + 3)
      if (y + 1 < height) {
        distance = Math.min(distance, distances[i + width] + 3)
        if (x) distance = Math.min(distance, distances[i + width - 1] + 4)
        if (x + 1 < width) distance = Math.min(distance, distances[i + width + 1] + 4)
      }
      distances[i] = distance
      if (labels[i]) {
        const core = cores[labels[i]]
        if (distance < core.distance) core.distance = distance
      }
    }
  }
}

function aligned(a, b) {
  const overlapX = Math.min(a.right, b.right) - Math.max(a.left, b.left) + 1
  const overlapY = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) + 1
  return (overlapX <= 0 && overlapY >= (a.bottom - a.top + 1) * .55) ||
    (overlapY <= 0 && overlapX >= (a.right - a.left + 1) * .55)
}

function selectCores(cores, labels, width, height) {
  let largest = cores[1]
  if (!largest) return false
  for (let id = 2; id < cores.length; id++) {
    if (cores[id].area > largest.area) largest = cores[id]
  }
  if (largest.area < labels.length * .006) return false

  let hasSmallerCompanion = false
  for (let id = 1; id < cores.length; id++) {
    const core = cores[id]
    core.keep = core.area >= largest.area * .12
    if (!core.keep && core.area >= largest.area * .015) hasSmallerCompanion = true
  }
  if (!hasSmallerCompanion) return true

  measureCoreDistances(cores, labels, width, height)
  const side = Math.min(width, height)
  for (let id = 1; id < cores.length; id++) {
    const core = cores[id]
    const ratio = core.area / largest.area
    const gap = core.distance / 3
    if (core.keep || ratio < .015) continue
    // A small, diagonally offset island often belongs to a hand or table.
    // Give aligned items in a row more room than these peripheral fragments.
    core.keep = gap <= side * .015 || (ratio >= .05 && gap <= side * .07 && aligned(core, largest))
  }
  return true
}

function grow(alpha, labels, queue, width, height, start, end, threshold, depth) {
  let tail = end
  for (let head = start; head < end; head++) {
    const i = queue[head], x = i % width, y = (i - x) / width
    const nextDepth = depth || Math.abs(labels[i]) + 1
    const label = labels[i] > 0 ? nextDepth : -nextDepth
    const firstRow = y ? i - width : i
    const lastRow = y + 1 < height ? i + width : i
    for (let row = firstRow; row <= lastRow; row += width) {
      const first = x ? row - 1 : row
      const last = x + 1 < width ? row + 1 : row
      for (let j = first; j <= last; j++) {
        if (labels[j] || alpha[j] < threshold) continue
        labels[j] = label
        queue[tail++] = j
      }
    }
    if (!depth) end = tail
  }
  return tail
}

function cutJoinedIslands(labels, queue, width, height, reached) {
  let count = 0
  for (let head = 0; head < reached; head++) {
    const i = queue[head]
    if (labels[i] < 5) continue
    const x = i % width, y = (i - x) / width
    if ((x && labels[i - 1] < 0) || (x + 1 < width && labels[i + 1] < 0) ||
        (y && (labels[i - width] < 0 || (x && labels[i - width - 1] < 0) ||
        (x + 1 < width && labels[i - width + 1] < 0))) ||
        (y + 1 < height && (labels[i + width] < 0 || (x && labels[i + width - 1] < 0) ||
        (x + 1 < width && labels[i + width + 1] < 0)))) queue[count++] = i
  }
  if (!count) return 0

  // Follow the long join back toward the kept core, leaving its immediate rim.
  for (let i = 0; i < count; i++) labels[queue[i]] *= -1
  for (let head = 0; head < count; head++) {
    const i = queue[head], x = i % width, y = (i - x) / width
    const depth = -labels[i]
    const firstRow = y ? i - width : i
    const lastRow = y + 1 < height ? i + width : i
    for (let row = firstRow; row <= lastRow; row += width) {
      const first = x ? row - 1 : row
      const last = x + 1 < width ? row + 1 : row
      for (let j = first; j <= last; j++) {
        if (labels[j] < 4 || labels[j] > depth) continue
        labels[j] *= -1
        queue[count++] = j
      }
    }
  }
  let seeds = 0
  for (let i = 0; i < labels.length; i++) {
    if (labels[i] > 1) labels[i] = 0
    if (labels[i]) queue[seeds++] = i
  }
  return seeds
}

function restoreEdges(alpha, labels, queue, cores, width, height, solid) {
  let count = 0, hasRejectedCore = false
  for (let i = 0; i < labels.length; i++) {
    if (!labels[i]) continue
    labels[i] = cores[labels[i]].keep ? 1 : -1
    if (labels[i] === -1) hasRejectedCore = true
    queue[count++] = i
  }
  // Accepted and rejected cores compete for connected pixels. A soft bridge
  // cannot seed the island on the other side or absorb it into a kept object.
  let end = grow(alpha, labels, queue, width, height, 0, count, DETAIL_ALPHA, 0)
  const seeds = hasRejectedCore ? cutJoinedIslands(labels, queue, width, height, end) : 0
  if (seeds) end = grow(alpha, labels, queue, width, height, 0, seeds, DETAIL_ALPHA, 0)
  // The feather pass measures distance from the recovered solid details.
  for (let i = 0; i < alpha.length; i++) {
    if (labels[i] > 1) labels[i] = 1
  }
  const feather = Math.max(2, Math.round(Math.min(width, height) * .007))
  let start = 0
  for (let step = 1; step <= 3 * feather && start < end; step++) {
    const threshold = step <= feather ? 12 : step <= 2 * feather ? 38 : 72
    const tail = grow(alpha, labels, queue, width, height, start, end, threshold, step + 1)
    start = end
    end = tail
  }

  let keptSolid = 0
  const matte = new Uint8Array(alpha.length)
  for (let i = 0; i < alpha.length; i++) {
    const depth = labels[i]
    if (depth <= 0) continue
    const value = alpha[i]
    if (value >= CORE_ALPHA) keptSolid++
    const taper = value < 32 ? (value - 8) / 24 : 1
    const outerFade = 1 - Math.max(0, depth - feather - 1) * .6 / (2 * feather)
    matte[i] = Math.round(value * taper * outerFade)
  }
  return keptSolid >= solid * .72 ? matte : null
}

function smoothEdges(matte, output, width, height) {
  output.set(matte)
  for (let y = 1, i = width + 1; y < height - 1; y++, i += 2) {
    for (let x = 1; x < width - 1; x++, i++) {
      const value = matte[i]
      if (value < 32 || value >= 246) continue
      const a = matte[i - 1], b = matte[i + 1], c = matte[i - width], d = matte[i + width]
      // Adjust transitions gently. Local alpha peaks can be individual hairs.
      if (Math.max(a, b, c, d) >= value + 12 && Math.min(a, b, c, d) <= value - 12) {
        const change = Math.round((a + b + c + d - 4 * value) / 12)
        output[i] = value + Math.min(14, Math.max(-14, change))
      }
    }
  }
}

function boundsOf(alpha, width, height) {
  let left = width, top = height, right = -1, bottom = -1
  for (let y = 0, i = 0; y < height; y++) {
    for (let x = 0; x < width; x++, i++) {
      const value = alpha[i]
      if (!value) continue
      if (value >= DETAIL_ALPHA && (!x || !y || x === width - 1 || y === height - 1)) return null
      if (x < left) left = x
      if (x > right) right = x
      if (y < top) top = y
      bottom = y
    }
  }
  return right < 0 ? null : { left, top, width: right - left + 1, height: bottom - top + 1 }
}

function frame(rgba, alpha, width, height, box) {
  const scale = Math.min(1, (width - 2 * Math.ceil(width * .08)) / box.width,
    (height - 2 * Math.ceil(height * .08)) / box.height)
  const outWidth = Math.max(1, Math.round(box.width * scale))
  const outHeight = Math.max(1, Math.round(box.height * scale))
  const left = Math.floor((width - outWidth) / 2), top = Math.floor((height - outHeight) / 2)
  const output = new Uint8ClampedArray(rgba.length)
  for (let y = 0; y < outHeight; y++) {
    const sy = box.top + (y + .5) * box.height / outHeight - .5
    const y0 = Math.floor(sy), dy = sy - y0
    for (let x = 0; x < outWidth; x++) {
      const sx = box.left + (x + .5) * box.width / outWidth - .5
      const x0 = Math.floor(sx), dx = sx - x0
      const i = y0 * width + x0, j = 4 * ((top + y) * width + left + x)
      // Weight colors by alpha so resizing cannot bleed hidden RGB into the rim.
      const a = alpha[i] * (1 - dx) * (1 - dy)
      const b = dx ? alpha[i + 1] * dx * (1 - dy) : 0
      const c = dy ? alpha[i + width] * (1 - dx) * dy : 0
      const d = dx && dy ? alpha[i + width + 1] * dx * dy : 0
      const sum = a + b + c + d
      if (sum < .5) continue
      const source = i * 4
      if (scale === 1) {
        output[j] = rgba[source]
        output[j + 1] = rgba[source + 1]
        output[j + 2] = rgba[source + 2]
      } else {
        for (let color = 0; color < 3; color++) {
          const p = source + color
          output[j + color] = (a * rgba[p] + (b ? b * rgba[p + 4] : 0) +
            (c ? c * rgba[p + width * 4] : 0) + (d ? d * rgba[p + width * 4 + 4] : 0)) / sum
        }
      }
      output[j + 3] = sum
    }
  }
  return output
}

// Straight RGBA in, same-size straight RGBA out. The input is never mutated.
// Returns null when the alpha or subject layout is too ambiguous to refine.
function refineRgba(rgba, width, height) {
  if (!supportedSize(width, height) || !(rgba instanceof Uint8Array || rgba instanceof Uint8ClampedArray) ||
      rgba.length !== width * height * 4) return null
  const input = readAlpha(rgba, width, height)
  if (!input) return null
  const { alpha, solid } = input
  const labels = new Int32Array(alpha.length), queue = new Int32Array(alpha.length)
  const cores = findCores(alpha, labels, queue, width, height)
  if (!cores || !selectCores(cores, labels, width, height)) return null
  const matte = restoreEdges(alpha, labels, queue, cores, width, height, solid)
  if (!matte) return null
  smoothEdges(matte, alpha, width, height)
  const box = boundsOf(alpha, width, height)
  return box ? frame(rgba, alpha, width, height, box) : null
}

async function refine(path) {
  // wxfile and the two DevTools virtual hosts are local Mini Program paths.
  if (typeof path !== 'string' || !/^(?:wxfile:\/\/|file:\/\/\/|http:\/\/(?:tmp|usr)\/|\/(?!\/))/.test(path) ||
      /[\\\r\n\t]/.test(path) || typeof wx === 'undefined' || typeof wx.createOffscreenCanvas !== 'function') return ''
  try {
    const canvas = wx.createOffscreenCanvas({ type: '2d', width: 1, height: 1 })
    const image = canvas.createImage()
    await new Promise((resolve, reject) => {
      image.onload = resolve
      image.onerror = reject
      image.src = path
    })
    const { width, height } = image
    if (!supportedSize(width, height)) return ''
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    ctx.drawImage(image, 0, 0, width, height)
    const pixels = ctx.getImageData(0, 0, width, height)
    const result = refineRgba(pixels.data, width, height)
    if (!result) return ''
    pixels.data.set(result)
    ctx.putImageData(pixels, 0, 0)
    const png = canvas.toDataURL('image/png')
    return typeof png === 'string' && png.startsWith(PNG_PREFIX + PNG_HEADER) ? png.slice(PNG_PREFIX.length) : ''
  } catch (_) {
    return ''
  }
}

module.exports = { refine, refineRgba }
