// Look for repeated fruit anatomy in the overview before loading MobileNet.
// Color selects pixels to inspect. A single plausible fruit is only a hint.
const SKIN = 1, PEEL = 2, DARK = 4
const rays = Array.from({ length: 24 }, (_, i) => [Math.cos(i * Math.PI / 12), Math.sin(i * Math.PI / 12)])

// Both stem cavities and dried banana tips are compact dark components.
// Clear visited pixels in place. Ignore very busy patterns and thin lines.
function spots(mask, size) {
  const stack = new Uint16Array(mask.length)
  const found = []
  for (let i = 0; i < mask.length; i++) {
    if (mask[i] !== DARK) continue
    mask[i] = 0
    stack[0] = i
    let n = 1, sx = 0, sy = 0, left = size, top = size, right = 0, bottom = 0
    for (let j = 0; j < n; j++) {
      const p = stack[j], x = p % size, y = Math.floor(p / size)
      left = Math.min(x, left)
      right = Math.max(x, right)
      top = Math.min(y, top)
      bottom = Math.max(y, bottom)
      sx += x
      sy += y
      if (x && mask[p - 1] === DARK) { mask[p - 1] = 0; stack[n++] = p - 1 }
      if (x + 1 < size && mask[p + 1] === DARK) { mask[p + 1] = 0; stack[n++] = p + 1 }
      if (mask[p - size] === DARK) { mask[p - size] = 0; stack[n++] = p - size }
      if (mask[p + size] === DARK) { mask[p + size] = 0; stack[n++] = p + size }
    }
    const span = Math.max(right - left, bottom - top) + 1
    if (n >= 3 && n >= span * span * .18) found.push({ x: sx / n, y: sy / n, n, span })
    if (found.length > 64) return []
  }
  return found
}

function median(values) {
  return values.slice().sort((a, b) => a - b)[values.length / 2]
}

function appleRadius({ mask, pixels, size }, { x, y, span, n }) {
  if (span > size / 6) return 0
  // Trace from the dimple to the peel boundary. Allow small highlights and
  // discount long rays that continue straight into a neighbouring apple.
  const lengths = rays.map(([u, v]) => {
    let last = 0
    for (let d = 2; d <= Math.max(5, span, last + 3); d++) {
      const col = Math.round(x + u * d), row = Math.round(y + v * d)
      if (col < 0 || col >= size || row < 0 || row >= size) break
      if (mask[row * size + col] & SKIN) last = d
    }
    return last
  })
  const radius = median(lengths)
  if (radius < size * .085 || n > radius * radius * .09) return 0
  // The first angular harmonic estimates the offset of the fruit centre
  // from a tilted stem. Test circularity around this corrected centre.
  let dx = 0, dy = 0, count = 0
  for (let i = 0; i < lengths.length; i++) {
    const delta = lengths[i] - radius
    if (Math.abs(delta) > radius * .55) continue
    dx += 2 * rays[i][0] * delta
    dy += 2 * rays[i][1] * delta
    count++
  }
  if (count < 18) return 0
  dx /= count
  dy /= count
  if (Math.hypot(dx, dy) > radius * .48) return 0
  const edges = rays.map(([u, v], i) => Math.hypot(u * lengths[i] - dx, v * lengths[i] - dy))
  const r = median(edges)
  if (edges.filter(edge => Math.abs(edge - r) < r * .13).length < 19) return 0

  // Require a gradual dark-to-light transition and shaded skin. A flat
  // painted circle, an open hole or a dot on a label is insufficient.
  let inner = 0, ring = 0, total = 0, squares = 0, skin = 0
  for (const [u, v] of rays) {
    for (const f of [.18, .48, .76]) {
      const p = Math.round(y + (dy + v * r) * f) * size + Math.round(x + (dx + u * r) * f)
      if (!(mask[p] & SKIN)) continue
      const red = pixels[4 * p]
      if (f === .18) {
        inner += red
        ring++
      } else {
        total += red
        squares += red * red
        skin++
      }
    }
  }
  if (skin < 41 || ring < 10) return 0
  const mean = total / skin
  return inner / ring < mean - 14 && squares / skin - mean * mean > 100 ? r : 0
}

// Work in each finger's direction to allow rotated bunches.
function finger({ pixels, mask, size }, tip, stalk, yellow) {
  const dx = stalk.x - tip.x, dy = stalk.y - tip.y
  const length = Math.hypot(dx, dy)
  if (length * length < yellow || length * length > yellow * 4) return null
  const at = (f, u = 0, v = 0) => {
    const x = Math.round(tip.x + f * dx + u), y = Math.round(tip.y + f * dy + v)
    return x < 0 || x >= size || y < 0 || y >= size ? -1 : y * size + x
  }
  if (mask[at(-.08)] & PEEL || !(mask[at(.10)] & PEEL)) return null
  let peel = 0, min = 255, max = 0
  for (let j = 2; j <= 16; j++) {
    const f = j / 20
    // A curved finger can drift off the line to the stalk.
    let p = at(f)
    if (!(mask[p] & PEEL)) p = at(f, dy * .03, -dx * .03)
    if (!(mask[p] & PEEL)) p = at(f, -dy * .03, dx * .03)
    if (!(mask[p] & PEEL)) continue
    const red = pixels[4 * p]
    min = Math.min(min, red)
    max = Math.max(max, red)
    peel++
  }
  if (peel < 11 || max - min < 25) return null
  return { tip, length, at, neighbours: [] }
}

// Check for a shadowed seam at different depths between adjacent fingers.
function separated({ pixels, mask }, { tip, length, at }, other) {
  const u = other.tip.x - tip.x, v = other.tip.y - tip.y
  const gap = Math.hypot(u, v)
  if (gap < length * .10 || gap > length * .32 || Math.abs(length - other.length) > gap * .65) return false
  let seams = 0
  for (const f of [.08, .13, .20, .28, .36]) {
    const a = at(f), b = at(f, u, v)
    if (!(mask[a] & mask[b] & PEEL)) continue
    const low = Math.min(pixels[a * 4], pixels[b * 4]) - 36
    for (let j = 2; j <= 8; j++) {
      if (pixels[4 * at(f, u * j / 10, v * j / 10)] < low) {
        seams++
        break
      }
    }
  }
  return seams >= 2
}

function bananas(view, points, yellow) {
  let pair = false
  for (const stalk of points) {
    if (stalk.n < yellow * .012 || stalk.n > yellow * .25) continue
    const fingers = []
    for (const tip of points) {
      if (tip.n < yellow * .0007 || tip.n > yellow * .01) continue
      const current = finger(view, tip, stalk, yellow)
      if (!current) continue
      for (const other of fingers) {
        if (!separated(view, current, other) && !separated(view, other, current)) continue
        pair = true
        current.neighbours.push(other.tip)
        other.neighbours.push(tip)
      }
      fingers.push(current)
    }
    // A complete bunch needs a middle finger with neighbours on both sides.
    for (const { tip, neighbours } of fingers) {
      for (const a of neighbours) {
        if (neighbours.some(b => (a.x - tip.x) * (b.x - tip.x) + (a.y - tip.y) * (b.y - tip.y) < 0)) {
          return { name: '香蕉', strong: true }
        }
      }
    }
  }
  return pair ? { name: '香蕉' } : null
}

function fruitEvidence(pixels, size, area) {
  const mask = new Uint8Array(size * size)
  let red = 0, yellow = 0
  for (let p = 0, i = 0; p < mask.length; p++, i += 4) {
    if (pixels[i + 3] < 170) continue
    const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2]
    if (r < 85 && g < 75 && b < 75) mask[p] = DARK
    else {
      if (r - g >= 30 && g < .76 * r && r - b >= 58 && g + 10 > b) { mask[p] = SKIN; red++ }
      if (r >= 115 && g > .66 * r && g <= 1.08 * r && b < .38 * g && g - b > 64 && r - b > 90) {
        mask[p] |= PEEL
        yellow++
      }
    }
  }
  if (red < area * .07 && yellow < area * .10) return null
  const points = spots(mask, size)
  const view = { mask, pixels, size }
  const apples = []
  if (red >= area * .07) {
    for (const point of points) {
      const radius = appleRadius(view, point)
      if (!radius) continue
      for (const other of apples) {
        const distance = Math.hypot(point.x - other.x, point.y - other.y)
        if (distance > .80 * (radius + other.radius) && Math.PI * (radius ** 2 + other.radius ** 2) > area * .10 &&
            Math.min(radius, other.radius) > Math.max(radius, other.radius) * .60) return { name: '苹果', strong: true }
      }
      apples.push({ ...point, radius })
    }
  }
  const bunch = yellow >= area * .10 && bananas(view, points, yellow)
  if (bunch) return bunch
  return apples.length ? { name: '苹果' } : null
}

module.exports = { fruitEvidence }
