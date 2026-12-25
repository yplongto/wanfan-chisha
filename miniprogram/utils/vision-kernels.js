// Optional SIMD acceleration. Use the packaged module only and keep the
// original JS implementation available during startup and on older devices.
let loading, kernel, pendingFoodNet, pendingVocab, failed
function warmup() {
  if (!loading && typeof WXWebAssembly !== 'undefined') {
    loading = Promise.resolve().then(() => WXWebAssembly.instantiate('/utils/vision-kernels.wasm', {}))
      .catch(() => WXWebAssembly.instantiate('utils/vision-kernels.wasm', {}))
      .then(({ instance }) => {
        const { exports: f } = instance
        const { buffer } = f.memory
        kernel = { f, weights: new Uint8Array(buffer, f.weights(), 1400000),
          x: new Int16Array(buffer, f.src(), 204800), y: new Int16Array(buffer, f.dst(), 204800),
          fnLoaded: null }
        if (pendingFoodNet) {
          const queued = pendingFoodNet
          pendingFoodNet = null
          try { loadFoodNet(queued) } catch (_) {}
        }
        if (pendingVocab) {
          const queued = pendingVocab
          pendingVocab = null
          prepareVocab(queued)
        }
        return true
      }).catch(() => {
        failed = true
        pendingFoodNet = null
        pendingVocab = null
        return false
      })
  }
  return loading
}

function convolve(model, layer, x, y, side, channels, index) {
  if (!kernel || !model?.byteLength || model.byteLength > kernel.weights.length || layer?.length !== 6) return false
  const [offset, zero, bias, count, stride, scale] = layer
  if (![offset, zero, bias, count, stride, side, channels, index].every(Number.isInteger) ||
      offset < 0 || zero < 0 || zero > 255 || bias < 0 || bias % 4 || count <= 0 ||
      !Number.isFinite(scale) || scale <= 0 || index < 0 || index > 27 ||
      side <= 0 || channels <= 0 || (stride !== 1 && stride !== 2) || side % stride) return false
  const spatial = index === 0 || (index % 2 === 1 && index !== 27)
  if (spatial ? count > 512 || (index === 0 ? channels !== 3 : channels === 3 || count !== channels)
    : stride !== 1 || channels % 8) return false
  const filterSize = spatial ? (index === 0 ? 27 : 9) : channels
  if (offset + filterSize * count > model.byteLength || bias + 4 * count > model.byteLength ||
      x?.length !== side * side * channels || x.length > kernel.x.length ||
      y?.length !== (side / stride) ** 2 * count || y.length > kernel.y.length) return false
  try {
    const { f, weights } = kernel
    if (kernel.source !== model) {
      const bytes = new Uint8Array(model)
      if (bytes.length !== model.byteLength) return false
      weights.set(bytes)
      kernel.source = model
    }
    kernel.x.set(x)
    if (spatial) {
      f.spatial(side, channels, count, offset, zero, bias, scale, stride)
    } else {
      f.point(side * side, channels, count, offset, zero, bias, scale, index === 27)
    }
    y.set(kernel.y.subarray(0, y.length))
    return true
  } catch (_) {
    kernel = null
    return false
  }
}

const packed = new WeakMap()
// Return independent storage. The next invocation can reuse the module's
// scratch area as soon as this function returns.
function project(x, width, weights, rows) {
  if (!kernel || rows % 8 || width * rows !== weights.length || weights.length > 122880 ||
      x.length % width || x.length > 38400 || x.length / width * rows > 38400) return null
  try {
    const { f } = kernel
    let filters = packed.get(weights)
    if (!filters) {
      filters = new Float32Array(weights.length)
      let k = 0
      for (let i = 0; i < rows; i += 8) {
        for (let j = 0; j < width; j++) {
          for (let a = 0; a < 8; a++) filters[k++] = weights[(i + a) * width + j]
        }
      }
      packed.set(weights, filters)
    }
    const memory = f.memory.buffer
    new Float32Array(memory, f.cells_ptr(), x.length).set(x)
    new Float32Array(memory, f.matrix_ptr(), filters.length).set(filters)
    f.project(x.length / width, width, rows)
    return new Float32Array(memory, f.result_ptr(), x.length / width * rows).slice()
  } catch (_) { return null }
}

// Single-call MobileOne-S0 INT8 + FPN Matte + Linear Heads in WASM SIMD128.
// A typed array only checks the end of WASM memory, not the end of a C buffer.
function fitsFoodNet(net, wantMatte = true) {
  const { layers, w, b, s, matte } = net
  if (!layers.length || layers.length > 64 || w.length > 1200000 ||
      b.length > 10240 || s.length > 10240) return false
  if (matte && (matte.w.length < 9504 || matte.w.length > 16384 ||
      matte.sb.length < 145 || matte.sb.length > 256 || matte.tapScales?.length !== 3 ||
      !matte.tapScales.every(Number.isFinite))) return false
  if (matte && wantMatte && layers.length <= 40) return false
  let side = 160, channels = 3
  for (let l = 0; l < layers.length; l++) {
    const layer = layers[l]
    if (layer.length !== 6) return false
    for (let j = 0; j < 6; j++) if (!Number.isInteger(layer[j])) return false
    const [kind, input, output, stride, wo, bo] = layer
    if (input !== channels || output <= 0 || stride <= 0 || side % stride ||
        kind < 0 || kind > 2 || wo < 0 || bo < 0) return false
    // Stem and depthwise kernels write eight lanes. Pointwise reads eight.
    if (kind === 0 && (input !== 3 || output % 8)) return false
    if (kind === 1 && (output !== input || input % 8)) return false
    if (kind === 2 && (stride !== 1 || input % 8)) return false
    side /= stride
    // fn_run copies these exact feature maps into persistent FPN buffers.
    if (matte && wantMatte && ((l === 4 && (side !== 40 || output !== 48)) ||
        (l === 20 && (side !== 20 || output !== 128)) ||
        (l === 40 && (side !== 10 || output !== 256)))) return false
    const count = kind === 0 ? 27 * output : kind === 1 ? 9 * input : input * output
    if (side * side * output > 80 * 80 * 48 || wo + count > w.length ||
        bo + output > b.length || bo + output > s.length) return false
    channels = output
  }
  return channels <= 1024
}

function fitsHead(head, dim, rows, maxRows) {
  return rows > 0 && rows <= maxRows && head.w.length === dim * rows &&
    head.s.length === rows && head.b.length === rows
}

function loadFoodNet(net) {
  const { f } = kernel
  if (!f.fn_clip_w) return false // Older modules have only one shared head.
  const dim = net.layers[net.layers.length - 1]?.[2]
  if (!fitsHead(net.cls, dim, net.names.length, 256) ||
      (net.clip && !fitsHead(net.clip, dim, net.clip.b.length, 128))) return false
  const mem = f.memory.buffer
  if (kernel.fnLoaded !== net) {
    // A classifier can run without a matte head even if its graph lacks FPN taps.
    const matte = net.matte && fitsFoodNet(net) ? net.matte : null
    if (!matte && !fitsFoodNet(net, false)) return false
    kernel.fnLoaded = null
    new Int8Array(mem, f.fn_w(), net.w.length).set(net.w)
    new Int32Array(mem, f.fn_bi(), net.b.length).set(net.b)
    new Float32Array(mem, f.fn_sc(), net.s.length).set(net.s)
    const meta = new Int32Array(mem, f.fn_meta(), net.layers.length * 6)
    for (let i = 0; i < net.layers.length; i++) meta.set(net.layers[i], i * 6)
    if (matte) {
      new Int8Array(mem, f.fn_mw(), matte.w.length).set(matte.w)
      new Float32Array(mem, f.fn_msb(), matte.sb.length).set(matte.sb)
    }
    kernel.fnMatte = matte
    kernel.layerCount = net.layers.length
    kernel.gapDim = dim
    kernel.fnLoaded = net
  }
  if (kernel.layerCount !== net.layers.length || kernel.gapDim !== dim) return false
  // Heads are immutable after upload. Replacing either object refreshes only its slot.
  if (kernel.cachedClsHead !== net.cls) {
    kernel.cachedClsHead = null
    new Int8Array(mem, f.fn_lw(), net.cls.w.length).set(net.cls.w)
    new Float32Array(mem, f.fn_ls(), net.cls.s.length).set(net.cls.s)
    new Float32Array(mem, f.fn_lb(), net.cls.b.length).set(net.cls.b)
    kernel.cachedClsHead = net.cls
  }
  if (!net.clip) kernel.cachedClipHead = net.clip
  else if (kernel.cachedClipHead !== net.clip) {
    kernel.cachedClipHead = null
    new Int8Array(mem, f.fn_clip_w(), net.clip.w.length).set(net.clip.w)
    new Float32Array(mem, f.fn_clip_s(), net.clip.s.length).set(net.clip.s)
    new Float32Array(mem, f.fn_clip_b(), net.clip.b.length).set(net.clip.b)
    kernel.cachedClipHead = net.clip
  }
  return true
}

function foodnetRun(rgba, net, wantMatte = true) {
  if (!kernel || !net || rgba?.length !== 160 * 160 * 4) return null
  try {
    if (!loadFoodNet(net) || (wantMatte && net.matte && kernel.fnMatte !== net.matte)) return null
    const { f } = kernel
    const mem = f.memory.buffer
    new Uint8Array(mem, f.fn_rgba(), rgba.length).set(rgba)
    const gapDim = f.fn_run(kernel.layerCount, net.lastScale)
    if (gapDim !== kernel.gapDim) return null
    let mask = null
    if (wantMatte && net.matte) {
      const [s0, s1, s2] = net.matte.tapScales
      f.fn_run_matte(s0, s1, s2)
      mask = new Uint8Array(mem, f.fn_mask(), 1600).slice()
    }
    const gap = new Float32Array(mem, f.fn_gap(), gapDim)
    f.fn_linear(gapDim, net.names.length, 1, 0)
    const logits = new Float32Array(mem, f.fn_ly(), net.names.length).slice()
    if (!net.clip) return { logits, clip: null, mask, gap: gap.slice() }
    // Distilled 128-d CLIP open-vocabulary head
    f.fn_linear(gapDim, net.clip.b.length, 1, 1)
    const clip = new Float32Array(mem, f.fn_ly(), net.clip.b.length).slice()
    return { logits, clip: normalize(clip), mask, gap: gap.slice() }
  } catch (_) {
    return null
  }
}

function prepareFoodNet(net) {
  if (!net || failed) return false
  if (kernel) {
    try { return loadFoodNet(net) } catch (_) { return false }
  }
  if (warmup()) pendingFoodNet = net
  return false
}

function foodnetReady(net) {
  if (!kernel || !kernel.fnLoaded) return false
  if (!net) return true
  return kernel.fnLoaded === net && kernel.cachedClsHead === net.cls && kernel.cachedClipHead === net.clip
}

function normalize(vec) {
  let norm = 0
  for (let i = 0; i < vec.length; i++) norm += vec[i] * vec[i]
  norm = Math.sqrt(norm) || 1
  for (let i = 0; i < vec.length; i++) vec[i] /= norm
  return vec
}

// Each closure owns immutable offsets and dimensions. Only activations cross
// the JS/WASM boundary after upload, including when FoodNet runs between calls.
function uploadVocab(f, voc) {
  const mem = f.memory.buffer
  let pos = f.fn_vocab_ptr()
  const end = f.fn_vocab_end()
  function alloc(Type, count, data) {
    const start = pos
    pos += count * Type.BYTES_PER_ELEMENT
    if (pos > end) throw new RangeError('vocab capacity')
    pos = (pos + 3) & ~3
    const view = new Type(mem, start, count)
    if (data) view.set(data)
    return view
  }
  function layer(input, w, s, b, op = 0) {
    const rows = s.length
    if (w.length !== input.length * rows || (b && b.length !== rows) ||
        (op === 2 && input.length !== rows)) throw new RangeError('vocab shape')
    const weights = alloc(Int8Array, w.length, w)
    const scales = alloc(Float32Array, rows, s)
    const bias = b ? alloc(Float32Array, rows, b).byteOffset : 0
    const out = alloc(Float32Array, rows)
    return { out, run: () => f.fn_mlp_step(input.byteOffset, weights.byteOffset, scales.byteOffset,
      bias, out.byteOffset, input.length, rows, op) }
  }
  const { mlp1, mlp2 } = voc
  const gap = alloc(Float32Array, 1024)
  const hidden = layer(gap, mlp1.w, mlp1.s, mlp1.b, 1)
  const clip = layer(hidden.out, mlp2.w, mlp2.s, mlp2.b, mlp2.res ? 2 : 0)
  if (clip.out.length !== 512) throw new RangeError('clip dimension')
  const labels = layer(clip.out, voc.vW, voc.vS)
  const classes = layer(clip.out, voc.cW, voc.cS)
  const pantry = voc.pW && voc.pS ? layer(clip.out, voc.pW, voc.pS) : null
  return { voc, gap, hidden, clip, labels, classes, pantry }
}

function vocabActive() {
  return Boolean(kernel && kernel.vocab && !kernel.unsupported)
}

function prepareVocab(voc) {
  if (!voc?.mlp1 || !voc.mlp2 || failed) return false
  if (!kernel) {
    if (warmup()) pendingVocab = voc
    return false
  }
  if (!kernel.f.fn_mlp_step) return false
  if (kernel.vocab?.voc === voc) return true
  if (kernel.unsupported === voc) return false
  kernel.vocab = null
  try {
    kernel.vocab = uploadVocab(kernel.f, voc)
    kernel.unsupported = null
    return true
  } catch (_) {
    kernel.unsupported = voc
    return false
  }
}

function linearJS(x, w, s, b, op = 0) {
  const out = new Float32Array(s.length)
  for (let k = 0; k < s.length; k++) {
    let sum = 0
    const offset = k * x.length
    for (let j = 0; j < x.length; j++) sum += x[j] * w[offset + j]
    const v = sum * s[k] + (b ? b[k] : 0)
    out[k] = op === 1 ? Math.max(0, v) : op === 2 ? v + x[k] : v
  }
  return out
}

function vocabProject512(gap, voc) {
  if (gap?.length !== 1024 || !voc?.mlp1 || !voc.mlp2) return null
  if (prepareVocab(voc)) {
    const slot = kernel.vocab
    slot.gap.set(gap)
    slot.hidden.run()
    slot.clip.run()
    return normalize(slot.clip.out.slice())
  }
  const { mlp1: a, mlp2: b } = voc
  const hidden = linearJS(gap, a.w, a.s, a.b, 1)
  return normalize(linearJS(hidden, b.w, b.s, b.b, b.res ? 2 : 0))
}

function vocabDotLabels(vec, voc) {
  if (vec?.length !== voc.dim) return null
  if (prepareVocab(voc)) {
    const { clip, labels } = kernel.vocab
    clip.out.set(vec)
    labels.run()
    return labels.out.slice()
  }
  return linearJS(vec, voc.vW, voc.vS)
}

function vocabDotAll(vec, voc, topIdx = 0) {
  if (vec?.length !== voc.dim) return null
  let vSims, cSims
  if (prepareVocab(voc)) {
    const { clip, labels, classes } = kernel.vocab
    clip.out.set(vec)
    labels.run()
    classes.run()
    vSims = labels.out.slice()
    cSims = classes.out.slice()
  } else {
    vSims = linearJS(vec, voc.vW, voc.vS)
    cSims = linearJS(vec, voc.cW, voc.cS)
  }
  return { vSims, cSims, protoSim: cSims[topIdx] ?? 0 }
}

function vocabDotPantry(vec, voc) {
  if (vec?.length !== voc.dim || !voc.pW || !voc.pS) return null
  if (prepareVocab(voc) && kernel.vocab.pantry) {
    const { clip, pantry } = kernel.vocab
    clip.out.set(vec)
    pantry.run()
    return pantry.out.slice()
  }
  return linearJS(vec, voc.pW, voc.pS)
}

module.exports = { warmup, convolve, project, prepareFoodNet, foodnetReady, foodnetRun,
  prepareVocab, vocabActive, vocabProject512, vocabDotLabels, vocabDotAll, vocabDotPantry, active: () => !!kernel }
