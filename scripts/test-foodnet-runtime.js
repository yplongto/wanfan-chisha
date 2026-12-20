const assert = require('node:assert/strict')
const test = require('node:test')
const fs = require('node:fs')
const { createRequire } = require('node:module')
const { join } = require('node:path')
const vm = require('node:vm')

const kernels = require('../miniprogram/utils/vision-kernels')
const foodnet = require('../miniprogram/dishmodel/foodnet')
const viewfinder = require('../miniprogram/dishmodel/viewfinder')
const matte = require('../miniprogram/utils/frame-matte')

function dishVocab(overrides = {}) {
  return { evaluateOpenVocab: () => ({
    protoSim: .6, p15: .48, p50: .65,
    topGroup: '菜品', topName: '宫保鸡丁', topSim: .55, topGap: .12,
    bestDishSim: .55, bestNonFoodSim: .22, sTextSim: .55,
    uName: '', uSim: -2, itemsFor: () => ['花生'], ...overrides
  }) }
}

function makeRng(seed) {
  let state = seed >>> 0
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0
    return state / 4294967296
  }
}

function makeSyntheticModel(layerSpecs, numClasses = 8, clipDim = 16, withMatte = false, seed = 2026) {
  const rng = makeRng(seed)
  const wChunks = []
  const bChunks = []
  const sChunks = []
  const layers = []
  let wOff = 0
  let bOff = 0

  for (const [kind, inC, outC, stride] of layerSpecs) {
    const wLen = kind === 0 ? 9 * 3 * outC : kind === 1 ? 9 * inC : outC * inC
    const wArr = new Int8Array(wLen)
    for (let i = 0; i < wLen; i++) wArr[i] = Math.round((rng() * 2 - 1) * 40)
    const bArr = new Int32Array(outC)
    const sArr = new Float32Array(outC)
    const fanIn = kind === 0 ? 27 : kind === 1 ? 9 : inC
    for (let k = 0; k < outC; k++) {
      bArr[k] = Math.round((rng() - 0.35) * fanIn * 120)
      // Pick scales away from exact .5 tie boundaries while exercising full [0, 255] dynamic range
      sArr[k] = (0.0007 + rng() * 0.0022) / Math.sqrt(fanIn)
    }
    wChunks.push(wArr)
    bChunks.push(bArr)
    sChunks.push(sArr)
    layers.push([kind, inC, outC, stride, wOff, bOff])
    wOff += wLen
    bOff += outC
  }

  const w = new Int8Array(wOff)
  const b = new Int32Array(bOff)
  const s = new Float32Array(bOff)
  for (let i = 0; i < layers.length; i++) {
    w.set(wChunks[i], layers[i][4])
    b.set(bChunks[i], layers[i][5])
    s.set(sChunks[i], layers[i][5])
  }

  const gapDim = layerSpecs[layerSpecs.length - 1][2]
  const makeLinear = (outDim) => {
    const lw = new Int8Array(outDim * gapDim)
    for (let i = 0; i < lw.length; i++) lw[i] = Math.round((rng() * 2 - 1) * 90)
    const ls = new Float32Array(outDim)
    const lb = new Float32Array(outDim)
    for (let k = 0; k < outDim; k++) {
      ls[k] = 0.002 + rng() * 0.006
      lb[k] = (rng() - 0.5) * 0.5
    }
    return { w: lw, s: ls, b: lb }
  }

  let matte = null
  if (withMatte) {
    // Sizes matching vision-kernels.c fn_run_matte: lat2(4096), lat1(2048), lat0(768), smooth(2592)
    const mw = new Int8Array(4096 + 2048 + 768 + 2592)
    for (let i = 0; i < mw.length; i++) mw[i] = Math.round((rng() * 2 - 1) * 45)
    const msb = new Float32Array(256)
    for (let i = 0; i < 128; i++) msb[i] = (i % 32 < 16) ? (0.001 + rng() * 0.004) : (rng() - 0.5) * 0.2
    for (let i = 128; i < 145; i++) msb[i] = (rng() - 0.5) * 0.8
    matte = { w: mw, sb: msb, tapScales: [6 / 255, 6 / 255, 6 / 255] }
  }

  return {
    names: Array.from({ length: numClasses }, (_, i) => `菜品${i}`),
    layers,
    lastScale: 6 / 255,
    w, b, s,
    cls: makeLinear(numClasses),
    clip: makeLinear(clipDim),
    matte,
    table: null
  }
}

function makeMobileOneS0Specs() {
  // Exact 43-layer MobileOne-S0 channel/stride topology with taps at l=4 (40x40x48), l=20 (20x20x128), l=40 (10x10x256)
  const specs = [[0, 3, 48, 2]] // l=0: 80x80x48
  const pushBlock = (inC, outC, stride) => {
    specs.push([1, inC, inC, stride])
    specs.push([2, inC, outC, 1])
  }
  pushBlock(48, 48, 2) // l=1,2: 40x40x48
  pushBlock(48, 48, 1) // l=3,4: 40x40x48 (tap0 at l=4)
  pushBlock(48, 128, 2) // l=5,6: 20x20x128
  for (let i = 0; i < 7; i++) pushBlock(128, 128, 1) // l=7..20: 20x20x128 (tap1 at l=20)
  pushBlock(128, 256, 2) // l=21,22: 10x10x256
  for (let i = 0; i < 9; i++) pushBlock(256, 256, 1) // l=23..40: 10x10x256 (tap2 at l=40)
  pushBlock(256, 1024, 2) // l=41,42: 5x5x1024
  assert.equal(specs.length, 43)
  return specs
}

function makeRgba(seed, withAlpha = false) {
  const rgba = new Uint8ClampedArray(160 * 160 * 4)
  for (let i = 0, p = 0; i < 160 * 160; i++, p += 4) {
    rgba[p] = (i * 17 + seed * 31) % 256
    rgba[p + 1] = (i * 29 + (i >> 3) + seed * 13) % 256
    rgba[p + 2] = (i * 7 + (i * i % 197) + seed * 47) % 256
    rgba[p + 3] = withAlpha && (i % 11 === 0) ? (i % 251) : 255
  }
  return rgba
}

function maxAbsDiff(a, b) {
  assert.equal(a.length, b.length)
  let max = 0
  for (let i = 0; i < a.length; i++) max = Math.max(max, Math.abs(a[i] - b[i]))
  return max
}

async function ensureWasm(t) {
  const prev = global.WXWebAssembly
  global.WXWebAssembly = {
    instantiate: p => WebAssembly.instantiate(fs.readFileSync(join(__dirname, '../miniprogram', p)))
  }
  t.after(() => {
    if (prev === undefined) delete global.WXWebAssembly
    else global.WXWebAssembly = prev
  })
  assert.equal(await kernels.warmup(), true)
}

function makeInferOut(overrides = {}) {
  const names = overrides.names || ['宫保鸡丁', '麻婆豆腐', '鱼香肉丝', '番茄炒蛋']
  const logits = overrides.logits ? Float32Array.from(overrides.logits) : Float32Array.from([4.2, 1.0, 0.5, 0.1])
  const clip = new Float32Array(128)
  clip[0] = 1
  return {
    names,
    logits,
    clip: overrides.clip || clip,
    mask: overrides.mask ?? new Uint8Array(1600).fill(200),
    gap: overrides.gap || new Float32Array(1024).fill(1),
    table: Boolean(overrides.table)
  }
}

test('WASM SIMD128 kernels.foodnetRun matches pure-JS runJS on synthetic 3-layer model (opaque & alpha-blended)', async t => {
  await ensureWasm(t)
  const model = makeSyntheticModel([
    [0, 3, 16, 2],   // stem 3x3 s2 -> 80x80x16
    [1, 16, 16, 2],  // dw 3x3 s2 -> 40x40x16
    [2, 16, 32, 1],  // pw 1x1 -> 40x40x32
  ], 8, 16, false, 101)

  for (const [seed, withAlpha] of [[3, false], [7, true]]) {
    const rgba = makeRgba(seed, withAlpha)
    const wasmOut = kernels.foodnetRun(rgba, model, false)
    const jsOut = foodnet.runJS(rgba, model)
    assert.ok(wasmOut && jsOut)
    assert.equal(wasmOut.mask, null)
    assert.equal(wasmOut.gap.length, 32)
    assert.ok(maxAbsDiff(wasmOut.gap, jsOut.gap) < 1e-4, `gap diff: ${maxAbsDiff(wasmOut.gap, jsOut.gap)}`)
    assert.ok(maxAbsDiff(wasmOut.logits, jsOut.logits) < 1e-4, `logits diff: ${maxAbsDiff(wasmOut.logits, jsOut.logits)}`)
    assert.ok(maxAbsDiff(wasmOut.clip, jsOut.clip) < 1e-4, `clip diff: ${maxAbsDiff(wasmOut.clip, jsOut.clip)}`)
    let norm2 = 0
    for (const v of wasmOut.clip) norm2 += v * v
    assert.ok(Math.abs(Math.sqrt(norm2) - 1) < 1e-5)
  }
})

test('WASM SIMD128 kernels.foodnetRun matches pure-JS runJS on full 43-layer MobileOne-S0 topology and emits 40x40 matte', async t => {
  await ensureWasm(t)
  const model43 = makeSyntheticModel(makeMobileOneS0Specs(), 12, 128, true, 404)
  const rgba = makeRgba(19, false)
  const wasmOut = kernels.foodnetRun(rgba, model43, true)
  const jsOut = foodnet.runJS(rgba, model43)
  assert.ok(wasmOut && jsOut)
  assert.equal(wasmOut.gap.length, 1024)
  assert.equal(wasmOut.logits.length, 12)
  assert.equal(wasmOut.clip.length, 128)
  assert.ok(wasmOut.mask instanceof Uint8Array && wasmOut.mask.length === 1600)
  assert.ok(wasmOut.mask.some(v => v !== wasmOut.mask[0]), 'FPN matte should vary spatially')
  assert.ok(maxAbsDiff(wasmOut.gap, jsOut.gap) < 5e-4, `43-layer gap diff: ${maxAbsDiff(wasmOut.gap, jsOut.gap)}`)
  assert.ok(maxAbsDiff(wasmOut.logits, jsOut.logits) < 5e-3, `43-layer logits diff: ${maxAbsDiff(wasmOut.logits, jsOut.logits)}`)
  assert.ok(maxAbsDiff(wasmOut.clip, jsOut.clip) < 5e-3, `43-layer clip diff: ${maxAbsDiff(wasmOut.clip, jsOut.clip)}`)
})

test('foodnet.isTable applies scale-invariant cosine dot product matching meal-scene.multiple', () => {
  const w = new Int8Array(1024)
  w[0] = 100
  w[1] = -50
  const model = { table: { w, threshold: 60 } }

  const multi = new Float32Array(1024)
  multi[0] = 3
  multi[1] = -1
  // dot = 350, norm = sqrt(10) = 3.162, dot/norm = 110.68 > 60
  assert.equal(foodnet.isTable(multi, model), true)
  assert.equal(foodnet.isTable(multi.map(v => v * 7.5), model), true)
  assert.equal(foodnet.isTable(multi.map(v => v * 0.01), model), true)

  const single = new Float32Array(1024)
  single[0] = 1
  single[1] = 2
  // dot = 0 <= 60 * norm
  assert.equal(foodnet.isTable(single, model), false)
  assert.equal(foodnet.isTable(new Float32Array(1024), model), false)
  assert.equal(foodnet.isTable(new Float32Array(512), model), false)
  assert.equal(foodnet.isTable(multi, { table: null }), false)
})

test('foodnet.infer skips JS for wasmOnly but keeps the still-photo fallback and table head', () => {
  const syn = makeSyntheticModel([
    [0, 3, 16, 2],
    [1, 16, 16, 2],
    [2, 16, 32, 1],
  ], 4, 16, false, 777)
  const b64 = typed => Buffer.from(typed.buffer, typed.byteOffset, typed.byteLength).toString('base64')
  const tblW = new Int8Array(32).fill(10)
  const rawWeights = {
    v: 2,
    names: syn.names,
    layers: syn.layers,
    lastScale: syn.lastScale,
    w: b64(syn.w),
    b: b64(syn.b),
    s: b64(syn.s),
    cls: { w: b64(syn.cls.w), s: b64(syn.cls.s), b: b64(syn.cls.b) },
    clip: { w: b64(syn.clip.w), s: b64(syn.clip.s), b: b64(syn.clip.b) },
    matte: null,
    table: { w: b64(tblW), threshold: -1000 }
  }
  const fnPath = require.resolve('../miniprogram/dishmodel/foodnet')
  const mod = { exports: {} }
  let jsBuffers = 0
  vm.runInNewContext(fs.readFileSync(fnPath, 'utf8'), {
    module: mod,
    Int16Array: class extends Int16Array {
      constructor(size) { super(size); jsBuffers++ }
    },
    setTimeout,
    clearTimeout,
    wx: { base64ToArrayBuffer: d => Uint8Array.from(Buffer.from(d, 'base64')).buffer },
    require(id, ready) {
      if (id === './foodnet-weights') return rawWeights
      if (id === '../utils/vision-kernels') return { foodnetRun: () => null }
      if (id === '../dishvocab/vocab.js') { ready?.(null); return null }
      throw new Error('Unexpected require: ' + id)
    }
  })
  assert.equal(mod.exports.available(), true)
  const loaded = mod.exports.load()
  assert.ok(loaded.table && ArrayBuffer.isView(loaded.table.w) && loaded.table.w.constructor.name === 'Int8Array')
  assert.equal(loaded.table.w.length, 32)
  assert.equal(loaded.table.w[0], 10)
  assert.equal(loaded.table.threshold, -1000)
  assert.equal(mod.exports.infer(makeRgba(5), true, { wasmOnly: true }), null)
  assert.equal(jsBuffers, 0)
  const out = mod.exports.infer(makeRgba(5, false), false)
  assert.ok(jsBuffers > 0)
  assert.equal(out.table, true)
  loaded.table.threshold = 1e6
  const outSingle = mod.exports.infer(makeRgba(5, false), false)
  assert.equal(outSingle.table, false)
})

test('foodnet.decide handles confident familiar dish', () => {
  const vocab = {
    evaluateOpenVocab: () => ({
      protoSim: 0.72, p15: 0.48, p50: 0.65,
      topName: '宫保鸡丁', topGroup: '菜品', topSim: 0.70, topGap: 0.20,
      bestDishSim: 0.70, bestNonFoodSim: 0.12, sTextSim: 0.70,
      uName: '辣子鸡', uSim: 0.30, u2Name: '口水鸡',
      itemsFor: name => name === '宫保鸡丁' ? ['鸡胸肉', '花生'] : []
    })
  }
  const res = foodnet.decide(makeInferOut({ logits: [5.0, 1.5, 0.8, 0.2] }), null, { vocab })
  assert.equal(res.name, '宫保鸡丁')
  assert.equal(res.source, 'semantic')
  assert.equal(res.kind, '食物')
  assert.equal(res.tentative, false)
  assert.equal(res.stable, true)
  assert.deepEqual(res.items, ['鸡胸肉', '花生'])
  assert.deepEqual(res.alternatives, [])
})

test('missing vocabulary never confirms a dish, even with two agreeing crops or a table flag', () => {
  const options = { vocab: { evaluateOpenVocab: () => null } }
  for (const logits of [[2, 0, 0, 0], [1.6, 0, -5, -5]]) {
    // Each fails only one threshold (probability, then gap).
    const weak = makeInferOut({ logits, table: true })
    assert.deepEqual(foodnet.decide(weak, weak, options), { needObjectCheck: true, mask: weak.mask })
  }
  for (const table of [true, false]) {
    const strong = makeInferOut({ table })
    for (const second of [null, strong]) {
      const match = foodnet.decide(strong, second, options)
      assert.equal(match.name, '宫保鸡丁')
      assert.equal(match.tentative, true)
      assert.equal(match.stable, false)
      assert.deepEqual(match.items, [])
    }
  }
})

test('agreeing crops cannot bypass a close pet match or a low prototype score', () => {
  const first = makeInferOut()
  const vocab = dishVocab({ topName: '猫咪', topGroup: '宠物', topSim: .41, bestNonFoodSim: .41,
    bestDishSim: .39, sTextSim: .39, topGap: .02 })
  for (const second of [null, first]) {
    assert.deepEqual(foodnet.decide(first, second, { vocab }), { needObjectCheck: true, mask: first.mask })
  }
  const ood = foodnet.decide(first, first, { vocab: dishVocab({ protoSim: .429 }) })
  assert.equal(ood.stable, false)
  assert.equal(ood.tentative, true)
  assert.deepEqual(ood.items, [])
})

test('foodnet.decide merges in-distribution tentative dual crops into a stable prediction', () => {
  const options = { vocab: dishVocab() }
  // Single crop: p1 ~ 0.38, gap = 0.45 -> tentative: true, stable: false
  const first = makeInferOut({ logits: [1.45, 1.0, 0.8, 0.2] })
  const single = foodnet.decide(first, null, options)
  assert.equal(single.name, '宫保鸡丁')
  assert.equal(single.tentative, true)
  assert.equal(single.stable, false)
  assert.deepEqual(single.alternatives, ['麻婆豆腐', '鱼香肉丝'])

  // Second crop agrees and sharpens margin: combined top=0, agreed=true, p1 > 0.45, gap > 0.7
  const second = makeInferOut({ logits: [2.2, 1.1, 0.4, 0.1] })
  const merged = foodnet.decide(first, second, options)
  assert.equal(merged.name, '宫保鸡丁')
  assert.equal(merged.stable, true)
  assert.equal(merged.tentative, true)
  assert.deepEqual(merged.alternatives, ['麻婆豆腐', '鱼香肉丝'])
})

test('foodnet.decide promotes unfamiliar zero-shot open-vocab dish over weak supervised class', () => {
  const vocab = {
    evaluateOpenVocab: () => ({
      protoSim: 0.42, p15: 0.40, p50: 0.62,
      topName: '螺蛳粉', topGroup: '菜品', topSim: 0.56, topGap: 0.12,
      bestDishSim: 0.56, bestNonFoodSim: 0.15, sTextSim: 0.40,
      uName: '螺蛳粉', uSim: 0.56, u2Name: '酸辣粉',
      itemsFor: () => ['米粉']
    })
  }
  const first = makeInferOut({ logits: [2.0, 1.3, 0.9, 0.2] })
  const res = foodnet.decide(first, null, { vocab })
  assert.equal(res.name, '螺蛳粉')
  assert.equal(res.source, 'semantic')
  assert.equal(res.tentative, true)
  assert.equal(res.stable, true)
  assert.deepEqual(res.items, [])
  assert.deepEqual(res.alternatives, ['宫保鸡丁', '酸辣粉'])
  assert.match(res.tip, /开放菜品/)
  for (const close of [{ topGap: .010 }, { sTextSim: .54, topGap: .02 }]) {
    const contested = dishVocab({ ...vocab.evaluateOpenVocab(), ...close })
    assert.equal(foodnet.decide(first, null, { vocab: contested }).name, '宫保鸡丁')
  }
  const highNonFood = dishVocab({ ...vocab.evaluateOpenVocab(), bestNonFoodSim: .55, topGap: .01 })
  assert.equal(foodnet.decide(first, null, { vocab: highNonFood }).needObjectCheck, true)
})

test('strong in-distribution familiar dish wins a near tie but yields to a clear text lead', () => {
  const vocab = {
    evaluateOpenVocab: () => ({
      protoSim: 0.74, p15: 0.48, p50: 0.64,
      topName: '新奇川菜', topGroup: '菜品', topSim: 0.58, topGap: 0.01,
      bestDishSim: 0.58, bestNonFoodSim: 0.10, sTextSim: 0.57,
      uName: '新奇川菜', uSim: 0.58, u2Name: '水煮肉片',
      itemsFor: () => ['豆腐', '肉末']
    })
  }
  const first = makeInferOut({ logits: [1.0, 4.5, 1.5, 0.2] })
  const res = foodnet.decide(first, null, { vocab })
  assert.equal(res.name, '麻婆豆腐')
  assert.equal(res.tentative, false)
  assert.equal(res.stable, true)
  assert.deepEqual(res.items, ['豆腐', '肉末'])
  const clear = dishVocab({ ...vocab.evaluateOpenVocab(), topGap: .05, sTextSim: .46 })
  assert.equal(foodnet.decide(first, null, { vocab: clear }).name, '新奇川菜')
})

test('foodnet.decide returns needObjectCheck for non-food, weak OOD, and flat logits without vocab', () => {
  const nonFoodVocab = {
    evaluateOpenVocab: () => ({
      protoSim: 0.20, p15: 0.45, p50: 0.62,
      topName: '猫咪', topGroup: '宠物', topSim: 0.55, topGap: 0.30,
      bestDishSim: 0.22, bestNonFoodSim: 0.55, sTextSim: 0.20,
      uName: '', uSim: -2, u2Name: '', itemsFor: () => []
    })
  }
  const mask = new Uint8Array(1600).fill(99)
  const petRes = foodnet.decide(makeInferOut({ logits: [2.5, 1.0, 0.5, 0.1], mask, table: true }), null, { vocab: nonFoodVocab })
  assert.deepEqual(petRes, { needObjectCheck: true, mask })

  const weakOodVocab = {
    evaluateOpenVocab: () => ({
      protoSim: 0.25, p15: 0.45, p50: 0.62,
      topName: '宫保鸡丁', topGroup: '菜品', topSim: 0.28, topGap: 0.02,
      bestDishSim: 0.28, bestNonFoodSim: 0.26, sTextSim: 0.28,
      uName: '', uSim: -2, u2Name: '', itemsFor: () => []
    })
  }
  const oodRes = foodnet.decide(makeInferOut({ logits: [1.2, 1.0, 0.9, 0.8], mask }), null, { vocab: weakOodVocab })
  assert.deepEqual(oodRes, { needObjectCheck: true, mask })

  // Without vocab, flat non-table logits also trigger object check
  const flatRes = foodnet.decide(makeInferOut({ logits: [0.2, 0.15, 0.1, 0.05, 0.0], names: ['a', 'b', 'c', 'd', 'e'], mask }))
  assert.deepEqual(flatRes, { needObjectCheck: true, mask })
})

test('foodnet.decide detects multi-plate table, skips on options.focus, and suppresses on high-confidence single dish', () => {
  // Without vocabulary, the object check takes precedence over the table flag.
  const spreadTable = makeInferOut({
    names: ['宫保鸡丁', '麻婆豆腐', '鱼香肉丝', '番茄炒蛋', '清炒时蔬'],
    logits: [0.6, 0.5, 0.45, 0.4, 0.35],
    table: true
  })
  assert.deepEqual(foodnet.decide(spreadTable), { needObjectCheck: true, mask: spreadTable.mask })
  assert.deepEqual(foodnet.decide(spreadTable, null, { vocab: dishVocab() }), { table: true, source: 'table' })

  // Tentative single-plate logits with table=true and food vocab -> table!
  const foodVocab = {
    evaluateOpenVocab: () => ({
      protoSim: 0.50, p15: 0.45, p50: 0.65,
      topName: '家常小炒', topGroup: '菜品', topSim: 0.50, topGap: 0.04,
      bestDishSim: 0.50, bestNonFoodSim: 0.10, sTextSim: 0.44,
      uName: '家常小炒', uSim: 0.50, u2Name: '',
      itemsFor: () => ['豆腐']
    })
  }
  const tentativeTable = makeInferOut({ logits: [2.0, 1.4, 1.0, 0.5], table: true })
  assert.deepEqual(foodnet.decide(tentativeTable, null, { vocab: foodVocab }), { table: true, source: 'table' })

  // When options.focus is set (user tapped a plate), table detection is skipped!
  const focused = foodnet.decide(tentativeTable, null, { focus: { x: 80, y: 80, w: 160, h: 160 }, vocab: foodVocab })
  assert.equal(focused.table, undefined)
  assert.equal(focused.kind, '食物')
  assert.ok(focused.name)

  // High-confidence single dish (tentative === false) overrides false-alarm table flag!
  const strongSingleVocab = {
    evaluateOpenVocab: () => ({
      protoSim: 0.72, p15: 0.45, p50: 0.65,
      topName: '宫保鸡丁', topGroup: '菜品', topSim: 0.70, topGap: 0.20,
      bestDishSim: 0.70, bestNonFoodSim: 0.10, sTextSim: 0.70,
      uName: '家常小炒', uSim: 0.30, u2Name: '',
      itemsFor: () => ['鸡胸肉', '花生']
    })
  }
  const confidentSingle = makeInferOut({ logits: [5.2, 1.0, 0.5, 0.1], table: true })
  const res = foodnet.decide(confidentSingle, null, { vocab: strongSingleVocab })
  assert.equal(res.table, undefined)
  assert.equal(res.name, '宫保鸡丁')
  assert.equal(res.tentative, false)

  // Even if supervised logits are high, an open-vocab tentative override still yields table when unfocused!
  assert.deepEqual(foodnet.decide(confidentSingle, null, { vocab: foodVocab }), { table: true, source: 'table' })
})

test('live and still FoodNet stickers keep the primary crop circular and legacy masks full-frame', async t => {
  const classifier = require('../miniprogram/dishmodel/classifier')
  const mask = Uint8Array.from({ length: 1600 }, (_, i) =>
    (i % 40 - 19.5) ** 2 + ((i / 40 | 0) - 19.5) ** 2 < 100 ? 255 : 0)
  const options = { vocab: dishVocab() }
  t.mock.method(foodnet, 'available', () => true)
  const infer = t.mock.method(foodnet, 'infer', () => makeInferOut({ mask }))
  const previous = global.wx
  t.after(() => { if (previous === undefined) delete global.wx; else global.wx = previous })
  let output
  global.wx = { createOffscreenCanvas: ({ width, height }) => ({
    getContext: () => ({
      createImageData: () => ({ data: new Uint8ClampedArray(width * height * 4) }),
      putImageData: image => { output = image.data }
    }),
    toDataURL: () => 'data:image/png;base64,iVBORw0KGgo='
  }) }
  for (const [width, height, diameter] of [[126, 224, 59], [224, 126, 112], [160, 160, 75]]) {
    const data = new Uint8Array(width * height * 4).fill(255).buffer
    let reads = 0
    const frame = { width, height, get data() { reads++; return data } }
    const match = await viewfinder.recognize(frame, () => false, assert.fail, null, null, null, foodnet, options)
    assert.equal(reads, 1, 'stable first pass should not sample a detail view')
    assert.equal(infer.mock.calls.at(-1).arguments[2].wasmOnly, true)
    const size = () => {
      let w = 0, h = 0
      for (let x = 0; x < width; x++) if (output[4 * (height / 2 * width + x) + 3] > 128) w++
      for (let y = 0; y < height; y++) if (output[4 * (y * width + width / 2) + 3] > 128) h++
      return [w, h]
    }
    assert.ok(matte.preview(frame, match.mask))
    const [w, h] = size()
    assert.ok(Math.abs(w / h - 1) < .04 && Math.abs(w - diameter) <= 2, `${width}×${height}: ${w}×${h}`)
    let draw
    classifier.scanDish(makeRgba(1), assert.fail, () => frame, {
      ...options, sensor: frame, onSticker: fn => { draw = fn }
    })
    assert.equal(infer.mock.calls.at(-1).arguments[2].wasmOnly, true)
    assert.ok(draw())
    assert.deepEqual(size(), [w, h])
    assert.ok(matte.preview(frame, mask))
    const [legacyW, legacyH] = size()
    assert.ok(Math.abs(legacyW / legacyH - width / height) < .04)
  }
  // A foreground stripe reaching both crop edges must not bleed into the margins.
  const stripe = mask.map((_, i) => i % 40 >= 10 && i % 40 < 30 ? 255 : 0)
  const portrait = { width: 126, height: 224, data: new Uint8ClampedArray(126 * 224 * 4).fill(255) }
  assert.ok(matte.applyMask(portrait, matte.primaryMask(stripe, portrait)))
  const alpha = y => portrait.data[4 * (y * 126 + 63) + 3]
  assert.deepEqual([alpha(52), alpha(53), alpha(170), alpha(171)], [0, 255, 255, 0])
})

test('both live crops require WASM and preserve the primary mask', async t => {
  const frame = { width: 126, height: 224, data: new ArrayBuffer(126 * 224 * 4) }
  const first = makeInferOut({ logits: [1.45, 1, .8, .2] })
  const second = makeInferOut({ logits: [2.2, 1.1, .4, .1] })
  const infer = t.mock.fn((_, wantMatte) => wantMatte ? first : second)
  const model = { available: () => true, infer, decide: foodnet.decide }
  const result = await viewfinder.recognize(frame, () => false, assert.fail, null, null, null, model, { vocab: dishVocab() })
  assert.deepEqual(infer.mock.calls.map(call => call.arguments.slice(1)),
    [[true, { wasmOnly: true }], [false, { wasmOnly: true }]])
  assert.equal(result.mask.alpha, first.mask)
})

test('recipe subjects and camera hints keep dish titles while household items stay separate', () => {
  const { recipeSubject } = require('../miniprogram/utils/capture-mode')
  const filename = require.resolve('../miniprogram/utils/camera-preview')
  const local = createRequire(filename)
  const mod = { exports: {} }
  let update, match
  const scene = { tracking(_, notify) { update = notify; return { current: () => ({ match }) } } }
  vm.runInNewContext(fs.readFileSync(filename, 'utf8'), {
    module: mod,
    wx: { createCameraContext: () => ({ onCameraFrame: () => ({ start() {} }) }) },
    require: (id, ready) => id === '../vision/scene.js' ? ready(scene) : local(id)
  })
  const dishes = ['香煎藕盒', '寿喜锅', '韩式部队锅', '水果拼盘', '麻辣香锅']
  const supplies = ['保鲜盒', '水杯', '锅', '盘子', '热水壶']
  for (const editorTarget of ['recipe', 'fridge']) {
    const page = { ...mod.exports.cameraPreview, active: true, fridgeScope: {},
      data: { editor: true, editorMode: 'camera', editorTarget, cameraHint: '' },
      setData(patch) { Object.assign(this.data, patch) } }
    page.onCameraReady()
    for (const name of dishes) {
      match = { name, source: 'semantic', kind: '食物', alternatives: [...dishes, ...supplies], items: supplies }
      const subject = recipeSubject(match)
      assert.equal(subject.name, name)
      assert.deepEqual(subject.alternatives, dishes.filter(other => other !== name))
      assert.deepEqual(subject.items, [])
      update(name)
      assert.equal(page.data.cameraHint, editorTarget === 'recipe' ? name : '')
    }
    for (const name of supplies) {
      match = { name, source: 'semantic', kind: '生活用品', items: ['鸡蛋'] }
      assert.equal(recipeSubject(match).kind, '生活用品')
      assert.equal(recipeSubject(match).items, undefined)
      update(name)
      assert.equal(page.data.cameraHint, '')
    }
  }
})

test('viewfinder.recognize and scene.js cold-shutter loader wire options & multi-plate table cleanly', async t => {
  // 1. viewfinder.recognize short-circuits on FoodNet table without falling through to MobileNet inspect
  const frame = { width: 160, height: 160, data: new Uint8Array(160 * 160 * 4).fill(120).buffer }
  const seenOpts = []
  const fakeFoodNet = {
    available: () => true,
    infer: () => makeInferOut({ logits: [1.8, 1.3, 1.0, 0.5], table: true }),
    decide: (a, b, opts) => { seenOpts.push(opts); return foodnet.decide(a, b, { vocab: dishVocab(), ...opts }) }
  }
  const inspect = t.mock.fn(async () => assert.fail('inspect should not run on FoodNet table hit'))
  const vfTable = await viewfinder.recognize(frame, () => false, inspect, () => null, () => null, null, fakeFoodNet)
  assert.deepEqual(vfTable, { table: true, source: 'table' })
  assert.equal(inspect.mock.callCount(), 0)

  const vfFocused = await viewfinder.recognize(frame, () => false, async () => null, () => null, () => null, null, fakeFoodNet, { focus: { x: 80, y: 80, w: 160, h: 160 } })
  assert.equal(seenOpts.at(-1)?.focus?.x, 80)
  assert.ok(!vfFocused?.table)

  // 2. scene.js awaits pending dishmodel subpackage on cold first shutter and passes !options.focus to scanDish
  const filename = require.resolve('../miniprogram/vision/scene')
  const local = createRequire(filename)
  const pixels = new Uint8ClampedArray(160 * 160 * 4).fill(243)
  const wxMock = {
    createOffscreenCanvas: ({ width = 160, height = 160 } = {}) => ({
      width, height,
      createImage: () => ({ width: 160, height: 160, set src(_) { this.onload() } }),
      getContext: () => ({
        clearRect() {}, drawImage() {},
        getImageData: () => ({ data: pixels }),
        putImageData() {},
        createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4) })
      }),
      toDataURL: () => 'data:image/jpeg;base64,/9j/AAAA'
    })
  }
  const scanCalls = []
  const fakeHead = {
    rank: () => null,
    choose: () => null,
    scanDish(_p, _s, _pf, opts, _c, allowTable) {
      scanCalls.push({ focus: !!opts?.focus, allowTable })
      return allowTable ? { table: true, source: 'table' } : { name: '番茄炒蛋', kind: '食物', source: 'semantic', tentative: false, stable: true }
    }
  }
  const mod = { exports: {} }
  vm.runInNewContext(fs.readFileSync(filename, 'utf8'), {
    module: mod, wx: wxMock, setTimeout, clearTimeout,
    require(id, ready) {
      if (id === '../dishmodel/classifier.js') {
        setTimeout(() => ready(fakeHead), 10)
        return
      }
      if (id === './mobile') return { infer: () => assert.fail('MobileNet fallback should not run after FoodNet hit') }
      return local(id)
    }
  })

  const coldTable = await mod.exports.read('photo', { dish: true })
  assert.deepEqual(coldTable, { table: true, source: 'table' })
  assert.deepEqual(scanCalls[0], { focus: false, allowTable: true })

  const focusedDish = await mod.exports.read('photo', { dish: true, focus: { x: 80, y: 80, w: 160, h: 160 } })
  assert.equal(focusedDish.name, '番茄炒蛋')
  assert.deepEqual(scanCalls[1], { focus: true, allowTable: false })
})

test('kernels.prepareFoodNet pre-uploads WASM weights immediately and across cold WASM warmup', async t => {
  await ensureWasm(t)
  const model = makeSyntheticModel([
    [0, 3, 16, 2],
    [1, 16, 16, 2],
    [2, 16, 32, 1],
  ], 6, 16, true, 909)
  assert.equal(kernels.foodnetReady(model), false)
  assert.equal(kernels.prepareFoodNet(model), true)
  assert.equal(kernels.foodnetReady(model), true)
  const rgba = makeRgba(11, false)
  const wasmOut = kernels.foodnetRun(rgba, model, false)
  const jsOut = foodnet.runJS(rgba, model)
  assert.ok(wasmOut && maxAbsDiff(wasmOut.logits, jsOut.logits) < 1e-4)

  // Cold-start race: prepareFoodNet before WXWebAssembly finishes instantiating
  const vkPath = require.resolve('../miniprogram/utils/vision-kernels')
  const vkMod = { exports: {} }
  let resolveWasm
  const wasmBytes = fs.readFileSync(join(__dirname, '../miniprogram/utils/vision-kernels.wasm'))
  vm.runInNewContext(fs.readFileSync(vkPath, 'utf8'), {
    module: vkMod,
    WXWebAssembly: {
      instantiate: () => new Promise(resolve => { resolveWasm = () => WebAssembly.instantiate(wasmBytes).then(resolve) })
    }
  })
  assert.equal(vkMod.exports.active(), false)
  assert.equal(vkMod.exports.prepareFoodNet(model), false)
  await Promise.resolve()
  assert.equal(vkMod.exports.foodnetReady(model), false)
  resolveWasm()
  assert.equal(await vkMod.exports.warmup(), true)
  assert.equal(vkMod.exports.foodnetReady(model), true)
})

test('foodnet.warmup decodes weights once, pre-uploads WASM, and eagerly decodes open-vocab weights', () => {
  const syn = makeSyntheticModel([
    [0, 3, 16, 2],
    [1, 16, 16, 2],
    [2, 16, 32, 1],
  ], 4, 16, false, 818)
  const b64 = typed => Buffer.from(typed.buffer, typed.byteOffset, typed.byteLength).toString('base64')
  const rawWeights = {
    v: 2, names: syn.names, layers: syn.layers, lastScale: syn.lastScale,
    w: b64(syn.w), b: b64(syn.b), s: b64(syn.s),
    cls: { w: b64(syn.cls.w), s: b64(syn.cls.s), b: b64(syn.cls.b) },
    clip: { w: b64(syn.clip.w), s: b64(syn.clip.s), b: b64(syn.clip.b) },
    matte: null, table: null
  }
  const calls = { kernelWarmup: 0, prepared: [], vocabLoads: 0 }
  const fnPath = require.resolve('../miniprogram/dishmodel/foodnet')
  const mod = { exports: {} }
  vm.runInNewContext(fs.readFileSync(fnPath, 'utf8'), {
    module: mod, setTimeout, clearTimeout,
    wx: { base64ToArrayBuffer: d => Uint8Array.from(Buffer.from(d, 'base64')).buffer },
    require(id, ready) {
      if (id === './foodnet-weights') return rawWeights
      if (id === '../utils/vision-kernels') return {
        warmup: () => { calls.kernelWarmup++ },
        prepareFoodNet: m => { calls.prepared.push(m); return true },
        foodnetRun: () => null
      }
      if (id === '../dishvocab/vocab.js') {
        const vocab = { load: () => { calls.vocabLoads++; return {} }, evaluateOpenVocab: () => null }
        ready?.(vocab)
        return vocab
      }
      throw new Error('Unexpected require: ' + id)
    }
  })
  assert.equal(mod.exports.warmup(), true)
  assert.equal(calls.kernelWarmup, 1)
  assert.ok(calls.prepared.length >= 1 && calls.prepared[0].names.length === 4)
  assert.equal(calls.vocabLoads, 1)
})

test('classifier.rank returns null safely without legacy weights and classifier.warmup prefers FoodNet', () => {
  const clsPath = require.resolve('../miniprogram/dishmodel/classifier')
  const mod = { exports: {} }
  let fnWarmups = 0, fnReady = false
  vm.runInNewContext(fs.readFileSync(clsPath, 'utf8'), {
    module: mod,
    wx: { base64ToArrayBuffer: d => Uint8Array.from(Buffer.from(d, 'base64')).buffer },
    require(id) {
      if (id === './matte') throw new Error('Cannot find module ./matte')
      if (id === './foodnet') return {
        available: () => fnReady,
        warmup: () => { fnWarmups++; return fnReady },
        infer: () => null,
        decide: () => null,
        loadVocab: () => {}
      }
      throw new Error('Unexpected require: ' + id)
    }
  })
  assert.equal(mod.exports.rank(new Float32Array(512)), null)
  assert.equal(mod.exports.sticker({}, null), '')
  assert.equal(mod.exports.maskFor({}), null)
  assert.equal(mod.exports.warmup(), false)
  fnReady = true
  assert.equal(mod.exports.warmup(), true)
  assert.equal(fnWarmups, 2)
})

test('viewfinder skips matte on first pass, avoids MobileNet fallback when WASM FoodNet runs, and keeps fallback without WASM', async t => {
  const frame = { width: 160, height: 160, data: new Uint8Array(160 * 160 * 4).fill(110).buffer }
  const inspect = t.mock.fn(async () => ({ meal: { affinity: .8 } }))
  const wantMattes = []
  const oodFoodNet = {
    available: () => true,
    infer: (_px, wantMatte) => { wantMattes.push(wantMatte); return makeInferOut({ logits: [0.2, 0.15, 0.1, 0.05] }) },
    decide: () => ({ needObjectCheck: true, mask: null })
  }
  const oodRes = await viewfinder.recognize(frame, () => false, inspect, () => null, () => null, null, oodFoodNet, { wantMatte: false })
  assert.equal(oodRes, null)
  assert.deepEqual(wantMattes, [false])
  assert.equal(inspect.mock.callCount(), 0, 'non-food live frame after WASM FoodNet must not stall on MobileNet')

  const noWasmFoodNet = { available: () => true, infer: () => null, decide: () => assert.fail() }
  const fallbackInspect = t.mock.fn(async () => null)
  await viewfinder.recognize(frame, () => false, fallbackInspect, () => null, () => null, null, noWasmFoodNet)
  assert.equal(fallbackInspect.mock.callCount(), 1, 'without WASM, legacy inspect fallback stays active')
})

test('scene.warmup, camera-preview.warmupCamera, and fast FoodNet localSticker eliminate cold stalls and extra setData round-trips', async t => {
  // 1. scene.js triggers head.warmup() on loadDishes() and supports scene.warmup(dish)
  const scenePath = require.resolve('../miniprogram/vision/scene')
  const localScene = createRequire(scenePath)
  const pixels = new Uint8ClampedArray(160 * 160 * 4).fill(180)
  let headWarmups = 0, groceryWarmups = 0
  const sceneMod = { exports: {} }
  vm.runInNewContext(fs.readFileSync(scenePath, 'utf8'), {
    module: sceneMod, setTimeout, clearTimeout,
    wx: {
      createOffscreenCanvas: () => ({
        createImage: () => ({ width: 160, height: 160, set src(_) { this.onload() } }),
        getContext: () => ({ clearRect() {}, drawImage() {}, getImageData: () => ({ data: pixels }) })
      })
    },
    require(id, ready) {
      if (id === '../dishmodel/classifier.js') {
        const fakeHead = { rank: () => null, choose: () => null, warmup: () => { headWarmups++ } }
        ready?.(fakeHead)
        return fakeHead
      }
      if (id === './grocery') return { ...localScene('./grocery'), warmup: () => { groceryWarmups++ } }
      return localScene(id)
    }
  })
  sceneMod.exports.warmup(false)
  assert.equal(groceryWarmups, 1)
  sceneMod.exports.warmup(true)
  assert.ok(headWarmups >= 1)

  // Reusing a matching viewfinder preview reuses preview.shot.sticker immediately (fast=true, zero canvas re-encode)
  const cachedPng = 'data:image/png;base64,iVBORw0KGgoCACHED'
  const sample = new Uint8Array(16 * 16 * 3).fill(180)
  const preview = {
    at: Date.now(),
    sample,
    match: { name: '番茄炒蛋', source: 'semantic', kind: '食物', stable: true },
    shot: { at: Date.now(), jpeg: 'data:image/jpeg;base64,/9j/AAAA', sticker: cachedPng }
  }
  let stickerFn
  const reused = await sceneMod.exports.read('photo', { dish: true, preview, onSticker: fn => { stickerFn = fn } })
  assert.equal(reused.name, '番茄炒蛋')
  assert.equal(stickerFn?.fast, true)
  assert.equal(stickerFn(), cachedPng)

  // 2. camera-preview.warmupCamera preloads vision, dishmodel, and dishvocab and calls scene.warmup(dish)
  const cpPath = require.resolve('../miniprogram/utils/camera-preview')
  const localCp = createRequire(cpPath)
  const loadedPkgs = [], warmups = []
  const cpMod = { exports: {} }
  vm.runInNewContext(fs.readFileSync(cpPath, 'utf8'), {
    module: cpMod,
    wx: {
      createOffscreenCanvas: () => ({}),
      loadSubpackage: ({ name }) => loadedPkgs.push(name),
      createCameraContext: () => ({ onCameraFrame: () => ({ start() {}, stop() {} }) })
    },
    require(id, ready) {
      if (id === '../vision/scene.js') {
        ready?.({ warmup: dish => warmups.push(dish), tracking: () => ({ stop() {} }) })
        return
      }
      return localCp(id)
    }
  })
  cpMod.exports.cameraPreview.warmupCamera(true)
  assert.deepEqual(loadedPkgs, ['vision', 'dishmodel', 'dishvocab'])
  assert.deepEqual(warmups, [true])

  // 3. index.js scanLocalPhoto applies fast FoodNet localSticker in the first setData without waiting for setTimeout
  let pageDef
  const prevPage = global.Page
  global.Page = p => { pageDef = p }
  delete require.cache[require.resolve('../miniprogram/pages/index/index')]
  require('../miniprogram/pages/index/index')
  if (prevPage === undefined) delete global.Page
  else global.Page = prevPage

  const review = require('../miniprogram/utils/photo-review')
  const fastDraw = t.mock.fn(() => cachedPng)
  fastDraw.fast = true
  t.mock.method(review, 'subject', async (_path, options) => {
    options.onSticker(fastDraw)
    return { name: '番茄炒蛋', kind: '食物', source: 'semantic', items: ['番茄', '鸡蛋'] }
  })
  const patches = []
  const page = {
    ...pageDef,
    active: true,
    fridgeScope: {},
    captureDraft: { path: '/tmp/dish.jpg', started: Date.now(), ready: Date.now(), nameOnly: true },
    data: { ...structuredClone(pageDef.data), editor: true, editorTarget: 'recipes', editorMode: 'camera' },
    setData(patch, done) { patches.push(patch); Object.assign(this.data, patch); done?.() }
  }
  await page.scanLocalPhoto('/tmp/dish.jpg')
  const resultPatch = patches.find(p => p.subject?.name === '番茄炒蛋')
  assert.ok(resultPatch, 'expected result setData patch')
  assert.equal(resultPatch.localSticker, cachedPng, 'fast FoodNet sticker should land in the same setData as subject')
  assert.equal(fastDraw.mock.callCount(), 1)
})

test('capture-mode recipeSubject blocks vessels/household items as food while keeping compound dish names', () => {
  const { recipeSubject } = require('../miniprogram/utils/capture-mode')
  for (const vessel of ['盘子', '碗', '水果盘', '键盘', '水杯', '保鲜盒', '炒锅', '猫']) {
    assert.equal(recipeSubject({ name: vessel, kind: '食物', source: 'semantic' }), null, `semantic food subject must block ${vessel}`)
  }
  const nonFood = recipeSubject({ name: '盘子', kind: '生活用品', source: 'semantic' })
  assert.equal(nonFood?.kind, '生活用品')
  for (const dish of ['香煎藕盒', '寿喜锅', '韩式部队锅', '水果拼盘', '麻辣香锅']) {
    assert.equal(recipeSubject({ name: dish, kind: '食物', source: 'semantic' })?.name, dish, `compound dish ${dish} must pass`)
  }
})

function isolatedRuntime(path, globals = {}) {
  const module = { exports: {} }
  vm.runInNewContext(fs.readFileSync(require.resolve(path), 'utf8'), {
    module, setTimeout, clearTimeout, ...globals
  })
  return module.exports
}

function adapterLayer(inDim, outDim, res = false) {
  return { inDim, outDim, res, w: new Int8Array(inDim * outDim),
    s: new Float32Array(outDim).fill(1), b: new Float32Array(outDim) }
}

function makeBank(nVoc, nCls) {
  return {
    v: 3, dim: 512, mlp1: adapterLayer(1024, 512), mlp2: adapterLayer(512, 512, true),
    vW: new Int8Array(nVoc * 512), vS: new Float32Array(nVoc),
    cW: new Int8Array(nCls * 512), cS: new Float32Array(nCls), cLim: new Float32Array(3 * nCls)
  }
}

test('v3 SIMD projection and all 557+203 cosines match JS, stay resident and take <3 ms warm', async t => {
  const bytes = fs.readFileSync(join(__dirname, '../miniprogram/utils/vision-kernels.wasm'))
  const { instance } = await WebAssembly.instantiate(bytes)
  const f = instance.exports
  assert.ok(f.memory.buffer.byteLength < 8 * 1024 * 1024)
  assert.ok(f.fn_vocab_end() <= f.memory.buffer.byteLength)
  const path = '../miniprogram/utils/vision-kernels'
  const js = isolatedRuntime(path)
  const simd = isolatedRuntime(path, { WXWebAssembly: { instantiate: async () => ({ instance }) } })
  const voc = makeBank(557, 203)
  const rng = makeRng(179)
  for (const w of [voc.mlp1.w, voc.mlp2.w, voc.vW, voc.cW]) {
    for (let i = 0; i < w.length; i++) w[i] = Math.floor(256 * rng()) - 128
  }
  for (const s of [voc.mlp1.s, voc.mlp2.s, voc.vS, voc.cS]) {
    for (let i = 0; i < s.length; i++) s[i] = (0.5 + rng()) / 1600
  }
  for (const b of [voc.mlp1.b, voc.mlp2.b]) {
    for (let i = 0; i < b.length; i++) b[i] = rng() - 0.5
  }
  const gap = Float32Array.from({ length: 1024 }, rng)
  const ref = js.vocabProject512(gap, voc)
  const expected = js.vocabDotAll(ref, voc, 87)
  assert.equal(js.active(), false)
  assert.equal(simd.prepareVocab(voc), false)
  assert.equal(await simd.warmup(), true)
  // Changing all four JS matrices after warmup must not change any WASM score.
  for (const w of [voc.mlp1.w, voc.mlp2.w, voc.vW, voc.cW]) w.fill(0)
  assert.equal(simd.prepareVocab(voc), true)
  const vec = simd.vocabProject512(gap, voc)
  const scores = simd.vocabDotAll(vec, voc, 87)
  assert.equal(vec.length, 512)
  assert.ok(Math.abs(Math.hypot(...vec) - 1) < 1e-6)
  assert.equal(scores.protoSim, scores.cSims[87])
  const diffs = [maxAbsDiff(vec, ref), maxAbsDiff(scores.vSims, expected.vSims),
    maxAbsDiff(scores.cSims, expected.cSims)]
  assert.ok(Math.max(...diffs) < 1e-4, diffs.join(', '))
  const net = makeSyntheticModel([[0, 3, 8, 8], [2, 8, 16, 1]])
  const pixels = makeRgba(4)
  const before = simd.foodnetRun(pixels, net)
  assert.ok(before)
  const mobile = new Uint8Array(f.memory.buffer, f.weights(), 1400000)
  mobile.fill(73)
  const times = []
  let checksum = 0
  for (let round = 0; round < 8; round++) {
    const start = performance.now()
    for (let i = 0; i < 32; i++) {
      gap[0] = i / 32
      const out = simd.vocabDotAll(simd.vocabProject512(gap, voc), voc, i)
      checksum += out.vSims[i] + out.protoSim
    }
    if (round) times.push((performance.now() - start) / 32)
  }
  assert.ok(Number.isFinite(checksum) && checksum !== 0)
  times.sort((a, b) => a - b)
  t.diagnostic('max differences (clip, labels, classes) ' + diffs.join(', ') +
    ' | warm ms/frame (7 x 32) ' + times.map(x => x.toFixed(3)).join(', '))
  assert.ok(times[3] < 3, 'median warm latency ' + times[3] + ' ms')
  assert.deepEqual(simd.foodnetRun(pixels, net), before)
  assert.ok(mobile.every(x => x === 73))
  assert.ok(maxAbsDiff(simd.vocabDotAll(vec, voc).vSims, expected.vSims) < 1e-4)
})

test('v3 adapter applies ReLU then optional residual before normalization and falls back beyond capacity', async t => {
  await ensureWasm(t)
  const voc = makeBank(1, 1)
  const gap = new Float32Array(1024)
  gap[1] = 2
  voc.mlp1.w[1] = 3
  voc.mlp1.s[0] = 0.5
  voc.mlp1.b[1] = -7
  voc.mlp2.w[512] = -1
  voc.mlp2.b[1] = -1
  const residual = kernels.vocabProject512(gap, voc)
  assert.ok(maxAbsDiff(residual.slice(0, 2), [0.6, -0.8]) < 1e-6)
  const plain = { ...voc, mlp2: { ...voc.mlp2, res: false } }
  const projected = kernels.vocabProject512(gap, plain)
  assert.equal(projected[0], 0)
  assert.equal(projected[1], -1)
  const large = { ...voc, vW: new Int8Array(1500 * 512), vS: new Float32Array(1500) }
  assert.equal(kernels.prepareVocab(large), false)
  assert.ok(maxAbsDiff(kernels.vocabProject512(gap, large), residual) < 1e-6)
  assert.ok(maxAbsDiff(kernels.vocabProject512(gap, plain), projected) < 1e-6)
})

function runtimeWithWeights(path, raw, engine = kernels, vocab = null) {
  const encoded = JSON.parse(JSON.stringify(raw, (_, value) => ArrayBuffer.isView(value)
    ? Buffer.from(value.buffer, value.byteOffset, value.byteLength).toString('base64') : value))
  return isolatedRuntime(path, {
    wx: { base64ToArrayBuffer: s => Uint8Array.from(Buffer.from(s, 'base64')).buffer },
    require(id) {
      if (id === './vocab-weights' || id === './foodnet-weights') return encoded
      if (id === '../utils/vision-kernels') return engine
      if (id === '../dishvocab/vocab.js') return vocab
      throw new Error(id)
    }
  })
}

test('v3 vocabulary debiases only dish scores and keeps raw top, runner-up gap, OOD and prototype', async t => {
  await ensureWasm(t)
  const path = '../miniprogram/dishvocab/vocab'
  const bank = { ...makeBank(4, 3), names: ['米饭', '白粥', '馒头'], items: { 米饭: ['大米'] },
    vNames: ['米饭', '寿司', '饭团', '猫'], vGroups: ['菜品', '菜品', '菜品', '宠物'],
    vB: Float32Array.of(0.04, 0.12, 0, 0.6), debiasBeta: 0.5, gCenter: new Float32Array(512) }
  bank.mlp1.w[0] = 1
  bank.gCenter[0] = 0.55
  for (let i = 0; i < 4; i++) bank.vW[i * 512] = 1
  bank.vS.set([0.26, 0.32, 0.29, 0.23])
  bank.cW[0] = 1
  bank.cS[0] = 0.35
  bank.cLim.set([0.45, 0, 0, 0.53, 0, 0])
  const gap = new Float32Array(1024)
  gap[0] = 1
  const args = [null, 0, '米饭', bank.names, gap]
  const vocab = runtimeWithWeights(path, bank)
  assert.equal(vocab.evaluateOpenVocab(...args.slice(0, 4)), null)
  assert.equal(vocab.evaluateOpenVocab(null, 1, '米饭', bank.names, gap), null)
  const out = vocab.evaluateOpenVocab(...args)
  assert.equal(out.dim, 512)
  assert.equal(out.topName, '寿司')
  assert.equal(out.topGroup, '菜品')
  assert.equal(out.uName, '饭团')
  assert.equal(out.u2Name, '寿司')
  assert.deepEqual(out.itemsFor('米饭'), ['大米'])
  const values = { topSim: .32, topGap: .03, uSim: .29, u2Sim: .26, bestDishSim: .29,
    bestKSim: .24, bestNonFoodSim: .23, sTextSim: .24, affinity: .55, protoSim: .35, p15: .45, p50: .53 }
  for (const [key, value] of Object.entries(values)) assert.ok(Math.abs(out[key] - value) < 1e-6, key)
  const noShift = runtimeWithWeights(path, { ...bank, debiasBeta: undefined, gCenter: undefined })
  assert.equal(noShift.evaluateOpenVocab(...args).uName, '寿司')
  assert.equal(noShift.evaluateOpenVocab(...args).affinity, null)
  const first = { names: bank.names, clip: null, gap, logits: Float32Array.of(.3, .2, .1) }
  const decision = foodnet.decide(first, null, { vocab })
  assert.equal(decision.name, '饭团')
  assert.ok(decision.tentative && decision.stable)
  assert.deepEqual(decision.items, [])
  for (const invalid of [{ vB: Float32Array.of(1) }, { gCenter: Float32Array.of(1) },
    { dim: 128 }, { mlp2: { ...bank.mlp2, inDim: 256 } }, { mlp1: null }]) {
    assert.equal(runtimeWithWeights(path, { ...bank, ...invalid }).load(), null)
  }
})

test('v2 and v3 FoodNet without clip emit 1024-d GAP on both paths and fuse two crops once', async t => {
  await ensureWasm(t)
  const path = '../miniprogram/dishmodel/foodnet'
  const model = makeSyntheticModel([[0, 3, 8, 16], [2, 8, 1024, 1]], 4)
  model.clip = null
  const rgba = makeRgba(9)
  const js = isolatedRuntime('../miniprogram/utils/vision-kernels')
  for (const v of [2, 3]) {
    const net = runtimeWithWeights(path, { ...model, v })
    const sw = runtimeWithWeights(path, { ...model, v }, js).infer(rgba)
    const hw = net.infer(rgba, false, { wasmOnly: true })
    assert.equal(kernels.foodnetReady(net.load()), true)
    assert.equal(hw.clip, null)
    assert.equal(sw.clip, null)
    assert.equal(hw.gap.length, 1024)
    assert.ok(maxAbsDiff(hw.gap, sw.gap) < 1e-4)
    assert.ok(maxAbsDiff(hw.logits, sw.logits) < 1e-4)
    const a = new Float32Array(1024), b = new Float32Array(1024)
    a[0] = 3
    b[1] = 4
    let calls = 0
    const vocab = { evaluateOpenVocab(clip, top, name, names, fused) {
      calls++
      assert.equal(clip, null)
      assert.equal(name, names[top])
      assert.equal(fused.length, 1024)
      assert.ok(maxAbsDiff(fused.slice(0, 2), [1.5, 2.0]) < 1e-6)
      return null
    } }
    net.decide({ ...hw, gap: a }, { ...hw, gap: b }, { vocab })
    assert.equal(calls, 1)
    assert.equal(a[0], 3)
    assert.equal(b[1], 4)
  }
})

test('512-d calibration rejects OOD and protects familiar dishes and ambiguous unfamiliar pairs', () => {
  const weak = { ...makeInferOut({ logits: [.4, .3, .2, .1] }), clip: null }
  const strong = { ...weak, logits: Float32Array.of(6, .3, .2, .1) }
  const decide = (overrides, input = weak) => foodnet.decide(input, null, { vocab: dishVocab({
    dim: 512, affinity: .52, protoSim: .52, topSim: .247, bestDishSim: .247, bestKSim: .232,
    bestNonFoodSim: .22, sTextSim: .228, uName: '咖喱蟹', uSim: .247, u2Sim: .23, ...overrides
  }) })
  assert.equal(decide({}).name, '咖喱蟹')
  assert.equal(decide({}, strong).name, strong.names[0])
  assert.equal(decide({ u2Sim: .244 }).name, weak.names[0])
  assert.equal(decide({ bestKSim: .245 }).name, weak.names[0])
  assert.equal(decide({ affinity: .25 }, strong).needObjectCheck, true)
  assert.equal(decide({ topGroup: '宠物', topSim: .29, bestNonFoodSim: .29 }).needObjectCheck, true)
  assert.equal(decide({ protoSim: .18, bestDishSim: .19, bestNonFoodSim: .18, uSim: .19 }).needObjectCheck, true)
})

test('FoodNet warmup queues a v3 bank with either head and retains JS scoring on older WASM', async () => {
  const bytes = fs.readFileSync(join(__dirname, '../miniprogram/utils/vision-kernels.wasm'))
  const model = makeSyntheticModel([[0, 3, 8, 16], [2, 8, 1024, 1]], 4, 128)
  const bank = { ...makeBank(2, 4), names: model.names, vNames: [model.names[0], '饭团'], vGroups: ['菜品', '菜品'] }
  bank.mlp1.b[0] = 1
  bank.vW[512] = 1
  bank.vS[1] = .29
  for (const legacy of [false, true]) {
    const { instance } = await WebAssembly.instantiate(bytes)
    const exports = { ...instance.exports }
    if (legacy) delete exports.fn_mlp_step
    const engine = isolatedRuntime('../miniprogram/utils/vision-kernels', {
      WXWebAssembly: { instantiate: async () => ({ instance: { exports } }) }
    })
    const vocab = runtimeWithWeights('../miniprogram/dishvocab/vocab', bank, engine)
    const raw = legacy ? { ...model, v: 2 } : { ...model, v: 3, clip: null }
    const net = runtimeWithWeights('../miniprogram/dishmodel/foodnet', raw, engine, vocab)
    assert.ok(net.warmup())
    assert.ok(await engine.warmup())
    assert.ok(engine.foodnetReady(net.load()))
    assert.equal(engine.prepareVocab(vocab.load()), !legacy)
    const out = net.infer(makeRgba(4), false, { wasmOnly: true })
    assert.equal(out.clip?.length ?? 0, legacy ? 128 : 0)
    const result = net.decide(out, out)
    assert.equal(result.name, '饭团')
    assert.ok(result.stable && result.tentative)
  }
})

test('semantic conflict forces tentative=true and stable=false even on high closed-set logit', () => {
  const strong = { ...makeInferOut({ logits: [6.2, 1.0, 0.2, 0.1] }), clip: null }
  // Simulates ss2_salad_cam: closed-set argmax claims a dish, but prototype rank or raw text contradicts it
  const conflicted = foodnet.decide(strong, null, { vocab: dishVocab({
    dim: 512, affinity: .52, protoSim: .52, bestProtoSim: .64, bestProtoName: strong.names[1],
    p15: .48, p50: .55, p85: .65, topSim: .25, bestDishSim: .25, bestKSim: .25,
    bestRawKSim: .25, bestRawUSim: .23, bestNonFoodSim: .18, sTextSim: .19, sRawSim: .16,
    uName: '蔬菜沙拉', uSim: .22, uRawSim: .22, u2Sim: .19
  }) })
  assert.equal(conflicted.tentative, true)
  assert.equal(conflicted.stable, false)
  assert.deepEqual(conflicted.items, [])
  assert.ok(conflicted.alternatives.includes(strong.names[1]))
})

test('pantry 512-d WASM and JS evaluation match and reject pets', async () => {
  const bytes = fs.readFileSync(join(__dirname, '../miniprogram/utils/vision-kernels.wasm'))
  const bank = {
    ...makeBank(2, 4),
    names: ['番茄炒蛋', '炒青菜', '米饭', '白粥'],
    vNames: ['番茄炒蛋', '猫'], vGroups: ['菜品', '宠物'],
    pNames: ['生菜', '土豆'], pUnits: ['棵', '个'],
    pW: new Int8Array(2 * 512), pS: new Float32Array([0.32, 0.30]), pB: new Float32Array([0, 0]), pDebiasBeta: 0.55
  }
  bank.mlp1.b[0] = 1
  bank.pW[0] = 1
  bank.vW[512 + 1] = 1
  bank.vS[1] = 0.35
  const { instance } = await WebAssembly.instantiate(bytes)
  const engine = isolatedRuntime('../miniprogram/utils/vision-kernels', {
    WXWebAssembly: { instantiate: async () => ({ instance }) }
  })
  const vocab = runtimeWithWeights('../miniprogram/dishvocab/vocab', bank, engine)
  await engine.warmup()
  const gap = new Float32Array(1024)
  const hit = vocab.evaluatePantry(gap)
  assert.equal(hit.name, '生菜')
  assert.equal(hit.unit, '棵')
  assert.equal(hit.source, 'pantry')
  // Pet vector dominates on dim 1
  const petGap = new Float32Array(1024)
  bank.mlp1.b[0] = 0; bank.mlp1.b[1] = 1
  const vocabPet = runtimeWithWeights('../miniprogram/dishvocab/vocab', bank, engine)
  const pet = vocabPet.evaluatePantry(petGap)
  assert.equal(pet.name, '猫')
  assert.equal(pet.kind, '宠物')
})
