// v2 takes the distilled CLIP head. v3 owns its adapter and full CLIP bank.
let cache, kernels

function decode(b64) {
  return wx.base64ToArrayBuffer(b64)
}

function unpackLayer(raw, input, output) {
  if (!Number.isInteger(output) || output <= 0 || raw.inDim !== input || raw.outDim !== output ||
      (raw.res && input !== output)) throw new Error('adapter dimensions')
  const w = new Int8Array(decode(raw.w))
  const s = new Float32Array(decode(raw.s))
  const b = new Float32Array(decode(raw.b))
  if (w.length !== input * output || s.length !== output || b.length !== output) throw new Error('adapter weights')
  return { w, s, b, inDim: input, outDim: output, res: raw.res === true }
}

function load() {
  if (cache) {
    if (kernels) kernels.prepareVocab(cache)
    return cache
  }
  try {
    const raw = require('./vocab-weights')
    const dim = raw.dim ?? 128
    const version = raw.v ?? 2
    if (!(version === 2 && dim === 128) && !(version === 3 && dim === 512)) return null
    const vW = new Int8Array(decode(raw.vW))
    const vS = new Float32Array(decode(raw.vS))
    const cW = new Int8Array(decode(raw.cW))
    const cS = new Float32Array(decode(raw.cS))
    const cLim = new Float32Array(decode(raw.cLim))
    const nCls = raw.names.length
    const nVoc = raw.vNames.length
    if (raw.vGroups.length !== nVoc || vW.length !== nVoc * dim || vS.length !== nVoc ||
        cW.length !== nCls * dim || cS.length !== nCls || cLim.length !== nCls * 3) {
      return null
    }
    let adapter
    if (dim === 512) {
      const mlp1 = unpackLayer(raw.mlp1, 1024, raw.mlp1.outDim)
      const mlp2 = unpackLayer(raw.mlp2, mlp1.outDim, 512)
      const gCenter = raw.gCenter == null ? null : new Float32Array(decode(raw.gCenter))
      const vB = raw.vB == null ? null : new Float32Array(decode(raw.vB))
      const debiasBeta = raw.debiasBeta ?? 0
      if ((gCenter && gCenter.length !== dim) || (vB && vB.length !== nVoc) ||
          !Number.isFinite(debiasBeta)) return null
      adapter = { mlp1, mlp2, gCenter, vB, debiasBeta }
      kernels = require('../utils/vision-kernels')
    }
    const supervised = new Set(raw.names)
    const vIndex = new Map()
    raw.vNames.forEach((name, i) => vIndex.set(name, i))
    cache = { names: raw.names, items: raw.items || {}, vNames: raw.vNames, vGroups: raw.vGroups,
      dim, vW, vS, cW, cS, cLim, supervised, vIndex, ...adapter }
    if (kernels) kernels.prepareVocab(cache)
    return cache
  } catch (_) {
    return null
  }
}

function dot128(vec, w, row, scale) {
  let sum = 0
  const off = row * 128
  for (let i = 0; i < 128; i++) sum += vec[i] * w[off + i]
  return sum * scale
}

function evaluateOpenVocab(clip, topIdx, topName, expectedNames, gap) {
  const voc = cache || load()
  if (!voc) return null
  const nCls = voc.names.length
  if (expectedNames != null && (expectedNames.length !== nCls || !Number.isInteger(topIdx) ||
      topIdx < 0 || topIdx >= nCls || expectedNames[topIdx] !== topName || voc.names[topIdx] !== topName)) return null
  let protoSim, vSims, affinity = null
  if (voc.dim === 512) {
    const vec = kernels.vocabProject512(gap, voc)
    if (!vec) return null
    const scores = kernels.vocabDotAll(vec, voc, topIdx)
    vSims = scores.vSims
    protoSim = scores.protoSim
    if (voc.gCenter) {
      affinity = 0
      for (let i = 0; i < vec.length; i++) affinity += vec[i] * voc.gCenter[i]
    }
  } else {
    if (clip?.length !== 128) return null
    protoSim = topIdx >= 0 && topIdx < nCls ? dot128(clip, voc.cW, topIdx, voc.cS[topIdx]) : 0
  }
  const p15 = topIdx >= 0 && topIdx < nCls ? voc.cLim[topIdx] : 0
  const p50 = topIdx >= 0 && topIdx < nCls ? voc.cLim[nCls + topIdx] : 0

  let topV = -1, topSim = -2, secSim = -2
  let sTextSim = -1
  const sIdx = voc.vIndex.get(topName)
  let bestU = -1, bestUSim = -2, secU = -1, secUSim = -2
  let bestDishSim = -2, bestKSim = -2, bestNonFoodSim = -2
  const nVoc = voc.vNames.length
  for (let i = 0; i < nVoc; i++) {
    const raw = vSims ? vSims[i] : dot128(clip, voc.vW, i, voc.vS[i])
    if (raw > topSim) { secSim = topSim; topSim = raw; topV = i }
    else if (raw > secSim) secSim = raw
    const grp = voc.vGroups[i]
    const s = grp === '菜品' && voc.vB ? raw - voc.debiasBeta * voc.vB[i] : raw
    if (i === sIdx) sTextSim = s
    if (grp === '菜品') {
      if (s > bestDishSim) bestDishSim = s
      if (!voc.supervised.has(voc.vNames[i])) {
        if (s > bestUSim) { secUSim = bestUSim; secU = bestU; bestUSim = s; bestU = i }
        else if (s > secUSim) { secUSim = s; secU = i }
      } else if (s > bestKSim) {
        bestKSim = s
      }
    } else if (raw > bestNonFoodSim) {
      bestNonFoodSim = raw
    }
  }
  return {
    ...(vSims && { dim: 512, affinity }),
    protoSim, p15, p50,
    topName: topV >= 0 ? voc.vNames[topV] : '',
    topGroup: topV >= 0 ? voc.vGroups[topV] : '',
    topSim, topGap: topSim - secSim,
    bestDishSim, bestKSim, bestNonFoodSim, sTextSim,
    uName: bestU >= 0 ? voc.vNames[bestU] : '',
    uSim: bestUSim,
    u2Name: secU >= 0 ? voc.vNames[secU] : '',
    u2Sim: secUSim,
    itemsFor: name => voc.items[name] || []
  }
}

module.exports = { load, evaluateOpenVocab }
