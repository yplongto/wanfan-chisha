// MobileOne-S0 INT8 + FPN Matte. CLIP lives in the v2 head or the v3 vocabulary.
const kernels = require('../utils/vision-kernels')
let net, vocabMod, vocabPending, wasmLoading
const refinementInputs = new WeakMap()

function decode(b64) {
  return wx.base64ToArrayBuffer(b64)
}

// Optional OIHW 3x3 + 1x1 residual head. A malformed extension must not
// disable classification or the original 40px FPN.
function unpackMatte80(raw) {
  if (!raw) return null
  try {
    const head = {}
    for (const [key, size] of [['w1', 288], ['s1', 8], ['b1', 8], ['w2', 8], ['s2', 1], ['b2', 1]]) {
      const value = raw[key]
      const array = key[0] === 'w' ? new Int8Array(decode(value))
        : Number.isFinite(value) ? Float32Array.of(value) : new Float32Array(decode(value))
      if (array.length !== size || !array.every(Number.isFinite)) return null
      head[key] = array
    }
    return head
  } catch (_) { return null }
}

function loadVocab() {
  if (vocabMod || vocabPending) return
  let done
  vocabPending = new Promise(resolve => { done = resolve })
  const req = vocabPending
  function ready(mod) {
    if (mod?.evaluateOpenVocab && vocabMod !== mod) {
      vocabMod = mod
      try { mod.load?.() } catch (_) {}
    }
    if (vocabPending === req) vocabPending = null
    clearTimeout(timer)
    done()
  }
  const timer = setTimeout(ready, 1000)
  try {
    const sync = require('../dishvocab/vocab.js', ready, () => ready())
    if (sync?.evaluateOpenVocab) ready(sync)
  } catch (_) { ready() }
}

function load() {
  if (net !== undefined) return net
  let raw
  try {
    raw = require('./foodnet-weights')
  } catch (_) {
    net = null
    return null
  }
  if ((raw?.v !== 2 && raw?.v !== 3) || !Array.isArray(raw.names) || !Array.isArray(raw.layers)) {
    net = null
    return null
  }
  if (typeof wx === 'undefined' || typeof wx.base64ToArrayBuffer !== 'function') return null
  try {
    const w = new Int8Array(decode(raw.w))
    const b = new Int32Array(decode(raw.b))
    const s = new Float32Array(decode(raw.s))
    const unpackLinear = obj => ({
      w: new Int8Array(decode(obj.w)),
      s: new Float32Array(decode(obj.s)),
      b: new Float32Array(decode(obj.b))
    })
    let matte = null
    if (raw.matte) {
      const mw = new Int8Array(16384)
      const msb = new Float32Array(256)
      let mo = 0, so = 0
      for (const key of ['lat2', 'lat1', 'lat0', 'smooth']) {
        const lw = new Int8Array(decode(raw.matte[key].w))
        mw.set(lw, mo)
        mo += lw.length
        msb.set(new Float32Array(decode(raw.matte[key].s)), so)
        so += 16
        msb.set(new Float32Array(decode(raw.matte[key].b)), so)
        so += 16
      }
      msb.set(new Float32Array(decode(raw.matte.out)), 128)
      matte = { w: mw.subarray(0, mo), sb: msb, tapScales: raw.matte.tapScales }
    }
    let table = null
    if (raw.table?.w && Number.isFinite(raw.table.threshold)) {
      const tw = new Int8Array(decode(raw.table.w))
      const outC = raw.layers[raw.layers.length - 1]?.[2]
      if (tw.length > 0 && (!outC || tw.length === outC)) {
        table = { w: tw, threshold: raw.table.threshold }
      }
    }
    let scene = null
    if (raw.scene?.w && raw.scene?.s && raw.scene?.b && Array.isArray(raw.scene.names)) {
      const sc = unpackLinear(raw.scene)
      const outC = raw.layers[raw.layers.length - 1]?.[2]
      if (sc.b.length === raw.scene.names.length && sc.s.length === sc.b.length &&
          (!outC || sc.w.length === sc.b.length * outC)) {
        scene = { ...sc, names: raw.scene.names }
      }
    }
    net = {
      names: raw.names,
      layers: raw.layers,
      lastScale: raw.lastScale,
      w, b, s,
      cls: unpackLinear(raw.cls),
      clip: raw.clip == null ? null : unpackLinear(raw.clip),
      matte,
      matte80: unpackMatte80(raw.matte80),
      table,
      scene
    }
    kernels.prepareFoodNet?.(net)
    loadVocab()
    return net
  } catch (_) {
    net = null
    return null
  }
}

// Pure-JS fallback for legacy WeChat clients without WXWebAssembly SIMD128.
function quantizeU8(acc, scale) {
  const v = Math.fround(Math.fround(acc) * scale)
  return v <= 0 ? 0 : v >= 255 ? 255 : Math.fround(v + 0.5) | 0
}
function runJS(rgba, model) {
  let cur = new Int16Array(80 * 80 * 48)
  let nxt = new Int16Array(80 * 80 * 48)
  for (let i = 0, j = 0; i < rgba.length; i += 4) {
    const a = rgba[i + 3]
    if (a === 255) {
      cur[j++] = rgba[i] - 128
      cur[j++] = rgba[i + 1] - 128
      cur[j++] = rgba[i + 2] - 128
    } else {
      for (let c = 0; c < 3; c++) cur[j++] = (255 + (((rgba[i + c] - 255) * a) / 255 | 0)) - 128
    }
  }
  let side = 160
  const { w, b, s, layers } = model
  for (let l = 0; l < layers.length; l++) {
    const [kind, inC, outC, stride, wOff, bOff] = layers[l]
    if (kind === 0) {
      const oh = side / stride
      for (let oy = 0; oy < oh; oy++) {
        const iy0 = oy * stride - 1
        for (let ox = 0; ox < oh; ox++) {
          const ix0 = ox * stride - 1
          const outPos = (oy * oh + ox) * outC
          for (let k = 0; k < outC; k++) {
            let acc = b[bOff + k]
            for (let ky = 0; ky < 3; ky++) {
              const iy = iy0 + ky
              if (iy < 0 || iy >= side) continue
              for (let kx = 0; kx < 3; kx++) {
                const ix = ix0 + kx
                if (ix < 0 || ix >= side) continue
                const px = (iy * side + ix) * 3
                const wt = wOff + ((ky * 3 + kx) * 3) * outC + k
                acc += cur[px] * w[wt] + cur[px + 1] * w[wt + outC] + cur[px + 2] * w[wt + outC * 2]
              }
            }
            nxt[outPos + k] = quantizeU8(acc, s[bOff + k])
          }
        }
      }
      side = oh
    } else if (kind === 1) {
      const oh = side / stride
      for (let oy = 0; oy < oh; oy++) {
        const iy0 = oy * stride - 1
        for (let ox = 0; ox < oh; ox++) {
          const ix0 = ox * stride - 1
          const outPos = (oy * oh + ox) * inC
          for (let k = 0; k < inC; k++) {
            let acc = b[bOff + k]
            for (let ky = 0; ky < 3; ky++) {
              const iy = iy0 + ky
              if (iy < 0 || iy >= side) continue
              for (let kx = 0; kx < 3; kx++) {
                const ix = ix0 + kx
                if (ix < 0 || ix >= side) continue
                acc += cur[(iy * side + ix) * inC + k] * w[wOff + (ky * 3 + kx) * inC + k]
              }
            }
            nxt[outPos + k] = quantizeU8(acc, s[bOff + k])
          }
        }
      }
      side = oh
    } else {
      const n = side * side
      for (let p = 0; p < n; p++) {
        const xOff = p * inC, yOff = p * outC
        for (let k = 0; k < outC; k++) {
          let acc = b[bOff + k]
          const wk = wOff + k * inC
          for (let j = 0; j < inC; j++) acc += cur[xOff + j] * w[wk + j]
          nxt[yOff + k] = quantizeU8(acc, s[bOff + k])
        }
      }
    }
    const tmp = cur; cur = nxt; nxt = tmp
  }
  const nCells = side * side
  const outC = layers[layers.length - 1][2]
  const inv = Math.fround(Math.fround(model.lastScale) / nCells)
  const gap = new Float32Array(outC)
  for (let c = 0; c < outC; c++) {
    let sum = 0
    for (let p = 0; p < nCells; p++) sum += cur[p * outC + c]
    gap[c] = sum * inv
  }
  const lin = (head) => {
    const out = new Float32Array(head.b.length)
    for (let k = 0; k < out.length; k++) {
      let sum = 0
      const off = k * outC
      for (let j = 0; j < outC; j++) sum += gap[j] * head.w[off + j]
      out[k] = sum * head.s[k] + head.b[k]
    }
    return out
  }
  const logits = lin(model.cls)
  if (!model.clip) return { logits, clip: null, mask: null, gap }
  const clip = lin(model.clip)
  let norm = 0
  for (let i = 0; i < clip.length; i++) norm += clip[i] * clip[i]
  norm = Math.sqrt(norm) || 1
  for (let i = 0; i < clip.length; i++) clip[i] /= norm
  return { logits, clip, mask: null, gap }
}

function isTable(gap, model = load()) {
  const tbl = model?.table
  if (!tbl || !gap || gap.length !== tbl.w.length) return false
  let dot = 0, norm = 0
  for (let i = 0; i < gap.length; i++) {
    const v = gap[i]
    dot += v * tbl.w[i]
    norm += v * v
  }
  return norm > 0 && dot > tbl.threshold * Math.sqrt(norm)
}

function sceneProbs(gap, model = load()) {
  const sc = model?.scene
  if (!sc || !gap || sc.w.length !== sc.b.length * gap.length) return null
  const dim = gap.length
  let norm = 0
  for (let i = 0; i < dim; i++) norm += gap[i] * gap[i]
  if (!(norm > 0)) return null
  const inv = 1 / Math.sqrt(norm)
  const n = sc.b.length
  const logits = new Float32Array(n)
  let max = -Infinity
  for (let k = 0; k < n; k++) {
    let dot = 0
    const off = k * dim
    for (let j = 0; j < dim; j++) dot += gap[j] * sc.w[off + j]
    const v = dot * inv * sc.s[k] + sc.b[k]
    logits[k] = v
    if (v > max) max = v
  }
  let sum = 0
  const probs = new Float32Array(n)
  for (let k = 0; k < n; k++) {
    probs[k] = Math.exp(logits[k] - max)
    sum += probs[k]
  }
  for (let k = 0; k < n; k++) probs[k] /= sum
  return { dish: probs[0], produce: probs[1], grocery: probs[2], nonfood: probs[3] }
}

function blendWhite(rgba, p, c) {
  const a = rgba[p + 3]
  return a === 255 ? rgba[p + c] : 255 + Math.trunc(((rgba[p + c] - 255) * a) / 255)
}

// Keep the byte RGB view and pack the three quarter-byte remainders into
// one extra byte per pixel. Training normalizes the unrounded 2x2 means.
// Composite non-opaque pixels onto white with the exact WASM fn_run formula.
function poolRgb80(rgba) {
  const rgb = new Uint8Array(6400 * 3), quarters = new Uint8Array(6400)
  for (let y = 0, i = 0, j = 0; y < 160; y += 2) {
    for (let p = y * 640, end = p + 640; p < end; p += 8) {
      const p1 = p + 4, p2 = p + 640, p3 = p + 644
      let r, g, b
      if ((rgba[p + 3] & rgba[p1 + 3] & rgba[p2 + 3] & rgba[p3 + 3]) === 255) {
        r = rgba[p] + rgba[p1] + rgba[p2] + rgba[p3] + 2
        g = rgba[p + 1] + rgba[p1 + 1] + rgba[p2 + 1] + rgba[p3 + 1] + 2
        b = rgba[p + 2] + rgba[p1 + 2] + rgba[p2 + 2] + rgba[p3 + 2] + 2
      } else {
        r = blendWhite(rgba, p, 0) + blendWhite(rgba, p1, 0) + blendWhite(rgba, p2, 0) + blendWhite(rgba, p3, 0) + 2
        g = blendWhite(rgba, p, 1) + blendWhite(rgba, p1, 1) + blendWhite(rgba, p2, 1) + blendWhite(rgba, p3, 1) + 2
        b = blendWhite(rgba, p, 2) + blendWhite(rgba, p1, 2) + blendWhite(rgba, p2, 2) + blendWhite(rgba, p3, 2) + 2
      }
      rgb[j++] = r >> 2
      rgb[j++] = g >> 2
      rgb[j++] = b >> 2
      quarters[i++] = (r & 3) | ((g & 3) << 2) | ((b & 3) << 4)
    }
  }
  Object.defineProperty(rgb, 'quarters', { value: quarters })
  return rgb
}

function infer(rgba, wantMatte = true, options = {}) {
  const model = load()
  if (!model || rgba?.length !== 160 * 160 * 4) return null
  const out = kernels.foodnetRun(rgba, model, wantMatte) || (!options.wasmOnly && runJS(rgba, model))
  if (!out) return null
  if (model.matte80 && out.mask) refinementInputs.set(out.mask, { head: model.matte80, rgb80: poolRgb80(rgba) })
  return { ...out, names: model.names, table: isTable(out.gap, model), scene: sceneProbs(out.gap, model) }
}

function softmaxTop(logits) {
  let max = -Infinity, top = 0, second = 1, third = 2
  for (let i = 0; i < logits.length; i++) if (logits[i] > max) { max = logits[i]; top = i }
  let s2 = -Infinity, s3 = -Infinity
  let sum = 0
  for (let i = 0; i < logits.length; i++) {
    const v = logits[i]
    sum += Math.exp(v - max)
    if (i === top) continue
    if (v > s2) { s3 = s2; third = second; s2 = v; second = i }
    else if (v > s3) { s3 = v; third = i }
  }
  return { top, second, third, p1: 1 / sum, gap: logits[top] - logits[second] }
}

function unitMean(a, b) {
  if (!a || !b || a.length !== b.length) return null
  const vec = new Float32Array(a.length)
  let norm = 0
  for (let i = 0; i < vec.length; i++) {
    vec[i] = a[i] + b[i]
    norm += vec[i] * vec[i]
  }
  norm = Math.sqrt(norm) || 1
  for (let i = 0; i < vec.length; i++) vec[i] /= norm
  return vec
}

function promote128(voc, p1, gap) {
  const bestKnown = Number.isFinite(voc.bestKSim) ? voc.bestKSim
    : (voc.topGroup === '菜品' && voc.topName === voc.uName ? voc.topSim - voc.topGap : voc.bestDishSim)
  const strong = voc.protoSim >= voc.p50 && p1 >= 0.72 && gap >= 1.40 && voc.sTextSim >= voc.uSim - 0.015
  const confident = voc.protoSim >= voc.p15 && p1 >= 0.45
  return !strong && voc.uSim >= (confident ? 0.245 : 0.185) &&
    voc.uSim >= voc.bestNonFoodSim + 0.09 &&
    voc.uSim > voc.sTextSim + (confident ? 0.055 : 0.022) &&
    voc.uSim >= bestKnown + (confident ? 0.038 : 0.014)
}

// Full-space cosine thresholds follow backend/app/recipe_subject.py,
// calibrated on internal training pools for INT8 512-d embeddings.
function openFoodEvidence(voc, p1, protoRankGap, scene) {
  return !!voc.uName && (p1 < .62 || protoRankGap > .04) && (!scene || scene.nonfood < .35) &&
    (voc.uRawSim ?? voc.uSim) >= voc.bestNonFoodSim + .015 && voc.uSim > voc.sTextSim + .012 &&
    (voc.affinity == null || voc.affinity >= .44)
}

function dominantOpenDish(voc, scene) {
  const uRaw = voc.uRawSim ?? voc.uSim
  return !!voc.uName && (!scene || scene.nonfood < .35) &&
    (voc.affinity == null || voc.affinity >= .44) &&
    voc.uSim >= .200 && uRaw >= (voc.debiased ? .175 : 0) &&
    uRaw >= voc.bestNonFoodSim + .018 &&
    voc.uSim >= voc.bestKSim + .025 &&
    voc.uSim > voc.sTextSim + .045 &&
    (voc.uSim - (voc.u2Sim ?? -2) >= .004 || voc.uSim >= .265)
}

function promote512(voc, p1, gap, inDistOk, protoRankGap, scene, domOpen) {
  const strong = voc.protoSim >= voc.p50 && p1 >= 0.80 && gap >= 1.8 && voc.sTextSim >= voc.uSim - 0.018
  if (strong) return false
  if (domOpen) return true
  const confident = inDistOk && p1 >= 0.62 && gap >= 1.45
  const uRaw = voc.uRawSim ?? voc.uSim
  const uRawFloor = voc.debiased ? (inDistOk ? 0.198 : 0.185) : 0
  const uFloor = confident ? 0.248 : (inDistOk ? 0.235 : 0.215)
  const kMargin = confident ? 0.024 : (inDistOk ? 0.012 : 0.002)
  // Allow a close known-label rival only when both independent rejection
  // signals agree with the open dish and the supervised class is uncertain.
  const ambiguous = p1 < .45 && gap < .85
  const closeRival = (!inDistOk || protoRankGap > .05 || p1 < .65) &&
    (!scene || scene.nonfood < .28) && (voc.affinity == null || voc.affinity >= .44) &&
    voc.uSim > voc.sTextSim + .028 && uRaw >= voc.bestNonFoodSim + .025 &&
    voc.uSim >= voc.bestKSim - (ambiguous ? .010 : 0)
  return voc.uSim >= uFloor &&
    uRaw >= uRawFloor &&
    uRaw >= voc.bestNonFoodSim + 0.012 &&
    voc.uSim > voc.sTextSim + (confident ? 0.024 : 0.014) &&
    (voc.uSim >= voc.bestKSim + kMargin || closeRival) &&
    (voc.uSim - (voc.u2Sim ?? -2) >= 0.004 || voc.uSim >= 0.265)
}

function avgVec(a, b) {
  if (!a || !b || a.length !== b.length) return a || b || null
  const out = new Float32Array(a.length)
  for (let i = 0; i < a.length; i++) out[i] = 0.5 * (a[i] + b[i])
  return out
}

function decide(first, second, options) {
  if (!first) return null
  const names = first.names
  const n = names.length
  const logits = second ? new Float32Array(n) : first.logits
  const clip = second ? unitMean(first.clip, second.clip) : first.clip
  const features = second ? avgVec(first.gap, second.gap) : first.gap
  if (second) {
    for (let i = 0; i < n; i++) logits[i] = 0.55 * first.logits[i] + 0.45 * second.logits[i]
  }
  const { top, second: sec, third, p1, gap } = softmaxTop(logits)
  const sName = names[top]
  const vocEngine = options?.vocab || vocabMod
  const views = second?.gap && first.gap ? [first.gap, second.gap] : null
  const voc = vocEngine?.evaluateOpenVocab?.(clip, top, sName, names, features, views)
  if (!voc && (p1 < 0.75 || gap < 1.8)) return { needObjectCheck: true, mask: first.mask }
  const full = voc?.dim === 512
  const sc = second ? sceneProbs(features) : (first.scene ?? sceneProbs(features))
  // Independent 4-class INT8 scene/reject head guard: reject strongly non-food images
  // (e.g. household objects/golf balls/live fish) before they can confirm a spurious dish.
  if (sc && (sc.nonfood >= 0.62 || (sc.nonfood >= 0.42 && sc.dish < 0.25))) {
    return { needObjectCheck: true, mask: first.mask }
  }
  const inDistOk = !!voc && voc.protoSim >= voc.p15 - (full ? 0 : 0.05)
  const protoRankGap = full && voc.bestProtoSim != null ? voc.bestProtoSim - voc.protoSim : 0
  const semanticConflict = full && (
    protoRankGap > 0.065 ||
    (sc && sc.nonfood >= 0.28) ||
    (voc.sRawSim != null && voc.sRawSim > -1 && voc.sRawSim < 0.175) ||
    (voc.uName && voc.uSim > voc.sTextSim + 0.015 && (voc.uRawSim ?? voc.uSim) >= 0.205) ||
    (voc.bestKSim != null && voc.sTextSim > -1 && voc.bestKSim > voc.sTextSim + 0.025)
  )
  const tentative = semanticConflict || !(p1 >= 0.58 && gap >= 1.15 && inDistOk)

  if (voc) {
    const rawBestDish = full && Number.isFinite(voc.bestRawKSim)
      ? Math.max(voc.bestRawKSim, voc.bestRawUSim ?? -2) : voc.bestDishSim
    const dishMargin = rawBestDish - voc.bestNonFoodSim
    const nonFood = full
      ? (voc.affinity != null && voc.affinity < 0.30) || dishMargin < -0.010 ||
        (voc.topGroup !== '菜品' && voc.topSim >= 0.20 && voc.topGap >= 0.012) ||
        (!inDistOk && voc.topGroup !== '菜品' && dishMargin < 0.005)
      : (voc.topGroup !== '菜品' && voc.topSim >= 0.16 && voc.topSim >= voc.bestDishSim - 0.005) ||
        (voc.bestNonFoodSim >= 0.135 && dishMargin < 0.165) ||
        (voc.bestNonFoodSim >= 0.225 && dishMargin < 0.24)
    const supported = full && openFoodEvidence(voc, p1, protoRankGap, sc)
    const domOpen = full && dominantOpenDish(voc, sc)
    const clearOpen = domOpen || (supported && voc.uSim >= .215 && (voc.uRawSim ?? voc.uSim) >= .185 &&
      voc.topGroup === '菜品' && (voc.uSim >= .265 || voc.uSim - (voc.u2Sim ?? -2) >= .004))
    const weakOod = full ? !clearOpen && !inDistOk && rawBestDish < 0.215 && (p1 < 0.72 || dishMargin < 0.022)
      : p1 < 0.42 && voc.protoSim < voc.p15 - 0.08 && voc.bestDishSim < 0.16
    if (nonFood || weakOod) {
      return { needObjectCheck: true, mask: first.mask }
    }
    const promote = full ? promote512(voc, p1, gap, inDistOk, protoRankGap, sc, domOpen) : promote128(voc, p1, gap)
    if (voc.uName && promote) {
      if (!options?.focus && first.table) return { table: true, source: 'table' }
      // Preserve a corroborated familiar rival and seek the second crop
      // when promotion depended on the relaxed known-class margin.
      const rival = full && (voc.u2Sim < .215 || voc.bestKName === voc.bestProtoName) &&
        voc.bestKSim > voc.u2Sim ? voc.bestKName : null
      const alts = [sName, rival, voc.u2Name, names[sec]].filter((v, i, a) => v && v !== voc.uName && a.indexOf(v) === i).slice(0, 2)
      return {
        name: voc.uName, source: 'semantic', kind: '食物',
        tentative: true, stable: full ? voc.uSim >= 0.280 && voc.uSim - voc.sTextSim >= 0.035 && voc.uSim >= voc.bestKSim + .006
          : voc.uSim >= 0.27 && voc.uSim - voc.sTextSim >= 0.055,
        items: [], alternatives: alts, mask: first.mask,
        tip: '按开放菜品外观推测，请核对菜名。'
      }
    }
    if (full && voc.affinity != null && voc.affinity < 0.44 && !inDistOk && p1 < 0.75) {
      return { needObjectCheck: true, mask: first.mask }
    }
  }
  // Multi-plate table guard: trigger tap-to-focus unless already focused or an overwhelmingly confident single dish
  if (voc && !options?.focus && first.table && (tentative || p1 < 0.94 || gap < 3.0 || voc.protoSim < voc.p50)) {
    return { table: true, source: 'table' }
  }
  const stable = !semanticConflict && inDistOk && ((p1 >= 0.44 && gap >= 0.85) ||
    (!!second && p1 >= 0.32 && gap >= 0.55 && softmaxTop(first.logits).top === softmaxTop(second.logits).top))
  const alts = [names[sec], names[third]]
  if (voc?.bestProtoName && voc.bestProtoName !== sName && protoRankGap > 0.04) alts.unshift(voc.bestProtoName)
  if (voc?.uName && voc.uSim >= (full ? 0.23 : 0.175) && voc.uSim > voc.sTextSim + (full ? 0.005 : 0.01)) {
    if (full && (!inDistOk || protoRankGap > .05 || p1 < .65) && voc.u2Sim >= .225 && voc.u2Sim >= voc.bestKSim - .015 &&
        voc.u2Sim > voc.sTextSim + .014 && voc.u2Sim >= voc.uSim - .015) alts.unshift(voc.u2Name)
    alts.unshift(voc.uName)
  }
  const uniqueAlts = alts.filter((v, i, a) => v && v !== sName && a.indexOf(v) === i).slice(0, 2)
  const items = !tentative && voc ? voc.itemsFor(sName) : []
  return {
    name: sName, source: 'semantic', kind: '食物',
    tentative, stable, items,
    alternatives: tentative ? uniqueAlts : [],
    mask: first.mask,
    tip: '根据实拍菜图推测，请核对菜名。'
  }
}

function warmup() {
  const pending = kernels.warmup?.()
  if (pending && !kernels.active?.() && !wasmLoading) {
    wasmLoading = Promise.resolve(pending).then(() => { wasmLoading = null }, () => { wasmLoading = null })
  }
  const fresh = net === undefined
  const model = load()
  if (model && !fresh) {
    kernels.prepareFoodNet?.(model)
    if (!vocabMod) loadVocab()
    else try { vocabMod.load?.() } catch (_) {}
  }
  return !!model
}

function decidePantry(first, second, options) {
  if (!first?.gap) return null
  const vocEngine = options?.vocab || vocabMod
  if (!vocEngine?.evaluatePantry) return null
  const features = second?.gap ? avgVec(first.gap, second.gap) : first.gap
  const sc = second ? sceneProbs(features) : (first.scene ?? sceneProbs(features))
  const res = vocEngine.evaluatePantry(features, sc, second?.gap ? [first.gap, second.gap] : null)
  if (!res) return null
  return { ...res, mask: first.mask }
}

function available() {
  return !!load()
}

function ready() {
  const model = load()
  return !!model && !!kernels.foodnetReady?.(model)
}

module.exports = { available, ready, load, loadVocab, warmup, infer, decide, decidePantry, isTable, sceneProbs, runJS,
  loading: () => !!wasmLoading,
  matte80For: alpha => refinementInputs.get(alpha)?.head,
  matte80InputsFor: alpha => refinementInputs.get(alpha) }
