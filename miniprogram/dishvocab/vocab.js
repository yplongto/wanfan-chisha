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

// Optional sparse row -> pantry index mapping. Keep prototypes JS-side,
// outside the fixed WASM vocabulary arena.
function unpackVisual(raw) {
  if (!raw.pVisIdx || !raw.pVisW || !raw.pVisS) return null
  try {
    const indices = Array.isArray(raw.pVisIdx) ? raw.pVisIdx : new Uint16Array(decode(raw.pVisIdx))
    const w = new Int8Array(decode(raw.pVisW)), s = new Float32Array(decode(raw.pVisS))
    const dim = w.length / indices.length
    const center = raw.pVisCenter ? new Float32Array(decode(raw.pVisCenter)) : null
    if (![512, 1024].includes(dim) || s.length !== indices.length || !s.every(Number.isFinite) ||
        (center && (center.length !== dim || !center.every(Number.isFinite)))) return null
    const rows = new Map()
    for (let i = 0; i < indices.length; i++) {
      const idx = indices[i]
      if (!Number.isInteger(idx) || idx < 0 || idx >= raw.pNames.length || rows.has(idx)) return null
      rows.set(idx, i)
    }
    return { w, s, center, dim, rows }
  } catch (_) { return null }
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
      if (raw.pW && raw.pS && Array.isArray(raw.pNames) && raw.pNames.length) {
        const pW = new Int8Array(decode(raw.pW))
        const pS = new Float32Array(decode(raw.pS))
        const pB = raw.pB == null ? null : new Float32Array(decode(raw.pB))
        const pDebiasBeta = raw.pDebiasBeta ?? 0
        if (pW.length === raw.pNames.length * dim && pS.length === raw.pNames.length &&
            (!pB || pB.length === raw.pNames.length) && Number.isFinite(pDebiasBeta)) {
          adapter.pNames = raw.pNames
          adapter.pUnits = Array.isArray(raw.pUnits) ? raw.pUnits : []
          adapter.pW = pW
          adapter.pS = pS
          adapter.pB = pB
          adapter.pDebiasBeta = pDebiasBeta
          adapter.pRankBeta = Number.isFinite(raw.pRankBeta) && raw.pRankBeta >= 0 && raw.pRankBeta <= 1 ? raw.pRankBeta : 0
          adapter.pVisual = unpackVisual(raw)
        }
      }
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

// The adapter contains a ReLU. Each view has to pass through it separately.
// vocabProject512 returns unit vectors, so their dot is also view agreement.
function projectViews(voc, gap, views) {
  if (!views) return { vec: kernels.vocabProject512(gap, voc) }
  const a = kernels.vocabProject512(views[0], voc)
  const b = kernels.vocabProject512(views[1], voc)
  if (!a || !b) return { vec: a || b }
  const vec = new Float32Array(512)
  let dot = 0, norm = 0
  for (let i = 0; i < 512; i++) {
    dot += a[i] * b[i]
    vec[i] = a[i] + b[i]
    norm += vec[i] * vec[i]
  }
  if (!(norm > 1e-8)) return { vec: a, viewAgreement: dot }
  const inv = 1 / Math.sqrt(norm)
  for (let i = 0; i < 512; i++) vec[i] *= inv
  return { vec, viewAgreement: dot }
}

function evaluateOpenVocab(clip, topIdx, topName, expectedNames, gap, views) {
  const voc = cache || load()
  if (!voc) return null
  const nCls = voc.names.length
  if (expectedNames != null && (expectedNames.length !== nCls || !Number.isInteger(topIdx) ||
      topIdx < 0 || topIdx >= nCls || expectedNames[topIdx] !== topName || voc.names[topIdx] !== topName)) return null
  let protoSim, bestProtoSim = null, bestProtoIdx = -1, vSims, affinity = null, viewAgreement
  if (voc.dim === 512) {
    const projected = projectViews(voc, gap, views)
    const { vec } = projected
    viewAgreement = projected.viewAgreement
    if (!vec) return null
    const scores = kernels.vocabDotAll(vec, voc, topIdx)
    vSims = scores.vSims
    protoSim = scores.protoSim
    if (scores.cSims) {
      bestProtoSim = -2
      for (let i = 0; i < scores.cSims.length; i++) {
        if (scores.cSims[i] > bestProtoSim) { bestProtoSim = scores.cSims[i]; bestProtoIdx = i }
      }
    }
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
  const p85 = topIdx >= 0 && topIdx < nCls ? voc.cLim[2 * nCls + topIdx] : 0

  let topV = -1, topSim = -2, secSim = -2
  let sTextSim = -1, sRawSim = -1
  const sIdx = voc.vIndex.get(topName)
  let bestU = -1, bestUSim = -2, secU = -1, secUSim = -2
  let bestDishSim = -2, bestKSim = -2, bestKName = '', bestNonFoodSim = -2
  let bestRawKSim = -2, bestRawUSim = -2, uRawSim = -2
  const nVoc = voc.vNames.length
  const debiased = Boolean(voc.vB && voc.debiasBeta)
  for (let i = 0; i < nVoc; i++) {
    const raw = vSims ? vSims[i] : dot128(clip, voc.vW, i, voc.vS[i])
    if (raw > topSim) { secSim = topSim; topSim = raw; topV = i }
    else if (raw > secSim) secSim = raw
    const grp = voc.vGroups[i]
    const s = grp === '菜品' && voc.vB ? raw - voc.debiasBeta * voc.vB[i] : raw
    if (i === sIdx) { sTextSim = s; sRawSim = raw }
    if (grp === '菜品') {
      if (s > bestDishSim) bestDishSim = s
      if (!voc.supervised.has(voc.vNames[i])) {
        if (raw > bestRawUSim) bestRawUSim = raw
        if (s > bestUSim) { secUSim = bestUSim; secU = bestU; bestUSim = s; bestU = i; uRawSim = raw }
        else if (s > secUSim) { secUSim = s; secU = i }
      } else {
        if (raw > bestRawKSim) bestRawKSim = raw
        if (s > bestKSim) { bestKSim = s; bestKName = voc.vNames[i] }
      }
    } else if (raw > bestNonFoodSim) {
      bestNonFoodSim = raw
    }
  }
  return {
    ...(viewAgreement != null && { viewAgreement }),
    ...(vSims && { dim: 512, affinity, debiased, bestProtoSim, bestProtoName: bestProtoIdx >= 0 ? voc.names[bestProtoIdx] : '' }),
    protoSim, p15, p50, p85,
    topName: topV >= 0 ? voc.vNames[topV] : '',
    topGroup: topV >= 0 ? voc.vGroups[topV] : '',
    topSim, topGap: topSim - secSim,
    bestDishSim, bestKSim, bestKName, bestNonFoodSim, sTextSim, sRawSim,
    bestRawKSim, bestRawUSim, uRawSim,
    uName: bestU >= 0 ? voc.vNames[bestU] : '',
    uSim: bestUSim,
    u2Name: secU >= 0 ? voc.vNames[secU] : '',
    u2Sim: secUSim,
    itemsFor: name => voc.items[name] || []
  }
}

const PANTRY_HOUSEHOLD = new Set([
  '水杯', '保温杯', '吸管杯', '马克杯', '玻璃杯', '杯子', '热水壶', '保温壶', '茶壶', '冷水壶',
  '油壶', '喷雾瓶', '消毒液', '酒精喷雾', '鼠标', '键盘',
  '保鲜盒', '收纳盒', '餐盒', '调料罐', '碗', '盘子', '厨房秤', '电饭煲', '空气炸锅', '咖啡机',
  '榨汁机', '锅', '矿泉水瓶', '砧板', '菜板', '菜刀', '筷子', '勺子', '抹布', '洗碗海绵',
  '保鲜膜', '锡纸', '烘焙纸', '厨房纸', '抽纸', '垃圾袋', '密封袋', '一次性手套', '湿巾',
  '洗洁精', '洗碗块', '洗衣液', '洗发水', '沐浴露', '洗手液', '护肤品', '面膜', '牙膏', '药品', '冰袋'
])
const PANTRY_PENALTY_HIGH = new Set([
  '一次性手套', '湿巾', '抽纸', '垃圾袋', '密封袋', '冰袋', '保鲜膜', '烘焙纸', '锡纸',
  '洗发水', '沐浴露', '洗手液', '洗洁精', '洗衣液', '面膜', '护肤品', '牙膏', '药品', '矿泉水瓶'
])
const PANTRY_PENALTY_MID = new Set(['鸡精', '五香粉', '八角', '紫菜', '海带', '鹌鹑蛋', '鸭蛋', '皮蛋', '蛋白粉'])
const PANTRY_PENALTY_LOW = new Set(['汤圆', '茶叶', '淀粉', '榨菜', '火锅底料', '红豆', '黄豆', '板栗', '红枣', '芋头'])

function pantryPenalty(name) {
  if (PANTRY_PENALTY_HIGH.has(name)) return 0.075
  if (PANTRY_PENALTY_MID.has(name)) return 0.060
  if (PANTRY_PENALTY_LOW.has(name)) return 0.045
  return 0
}

const packaged = /(?:奶|乳|汁|饮料|咖啡|茶|啤酒|豆浆|水|可乐|雪碧|油|醋|酒|酱|抽|糖|盐|粉|底料|蜂蜜|芝士|面包|饼干|薯片|巧克力|果干)$/
const freshProduce = /(?:莓|桃|葡萄|车厘子|樱桃|青提|番茄|菜|瓜|椒|笋|菇|豆芽|毛豆|豆角|豌豆|四季豆|玉米|橙子|苹果|梨|香蕉|柠檬|鲜肉|鸡蛋|鸡胸肉|牛肉|虾仁)$/
function rerankFoods(foods, head, vec, gap, names, units) {
  if (!head || foods.length < 2) return false
  const { w, s, rows, center, dim } = head
  const source = dim === 512 ? vec : gap
  if (source?.length !== dim) return false
  const input = new Float32Array(dim)
  let norm = 0
  for (let j = 0; j < dim; j++) {
    input[j] = source[j] - (center ? center[j] : 0)
    norm += input[j] * input[j]
  }
  if (!(norm > 0)) return false
  const inv = 1 / Math.sqrt(norm), first = foods[0]
  for (const candidate of foods) {
    const row = rows.get(candidate.i)
    if (row == null) continue
    let dot = 0
    for (let j = 0, k = row * dim; j < dim; j++, k++) dot += input[j] * w[k]
    const name = names?.[candidate.i]
    const packed = packaged.test(name) || (!freshProduce.test(name) && /^(瓶|盒|罐|袋|包)$/.test(units?.[candidate.i]))
    const weight = names ? (packed ? .050 : .085) : .05
    candidate.visual = Math.max(-1, Math.min(1, dot * s[row] * inv))
    candidate.rank += weight * (candidate.visual - .28)
  }
  foods.sort((a, b) => b.rank - a.rank)
  return first !== foods[0]
}

function evaluatePantry(gap, scene, views) {
  const voc = cache || load()
  if (!voc || voc.dim !== 512 || !voc.pW || !voc.pNames?.length) return null
  const { vec, viewAgreement } = projectViews(voc, gap, views)
  if (!vec) return null
  const pSims = kernels.vocabDotPantry(vec, voc)
  if (!pSims) return null
  const foods = []
  let household = null, bestFood = -2, raw1 = -2, raw2 = -2, rawIndex = -1
  const n = voc.pNames.length
  for (let i = 0; i < n; i++) {
    const name = voc.pNames[i]
    const raw = pSims[i]
    if (!Number.isFinite(raw)) continue
    if (raw > raw1) { raw2 = raw1; raw1 = raw; rawIndex = i }
    else if (raw > raw2) raw2 = raw
    const prior = raw - pantryPenalty(name)
    if (PANTRY_HOUSEHOLD.has(name)) {
      if (!household || prior > household.rank) household = { i, rank: prior }
      continue
    }
    bestFood = Math.max(bestFood, raw)
    const rank = prior - (voc.pB ? voc.pRankBeta * voc.pB[i] : 0)
    if (foods.length === 8 && rank <= foods[7].rank) continue
    foods.push({ i, rank })
    foods.sort((a, b) => b.rank - a.rank)
    if (foods.length > 8) foods.pop()
  }
  if (rawIndex < 0) return null
  // Cross-check non-food/pet subjects via the shared recipe_subjects CLIP bank (skip unneeded 203-class dots!)
  const vSims = kernels.vocabDotLabels ? kernels.vocabDotLabels(vec, voc) : kernels.vocabDotAll(vec, voc, 0)?.vSims
  if (vSims) {
    let topV = -1, topSim = -2, secSim = -2
    for (let i = 0; i < voc.vNames.length; i++) {
      const r = vSims[i]
      if (r > topSim) { secSim = topSim; topSim = r; topV = i }
      else if (r > secSim) secSim = r
    }
    const grp = topV >= 0 ? voc.vGroups[topV] : ''
    if ((grp === '宠物' || grp === '生活用品') && topSim >= Math.max(0.225, raw1 + 0.015) && topSim - secSim >= 0.018) {
      return { name: voc.vNames[topV], kind: grp, source: 'semantic', score: topSim, margin: topSim - secSim }
    }
  }
  if (raw1 < .215 || (raw1 < .242 && raw1 - raw2 < .007)) return null
  const isHousehold = !!household && household.rank >= bestFood
  const changed = !isHousehold && rerankFoods(foods, voc.pVisual, vec, gap, voc.pNames, voc.pUnits)
  const b1 = isHousehold ? household.i : foods[0].i
  const score = pSims[b1], margin = score - (b1 === rawIndex ? raw2 : raw1)
  if (score < .215) return null
  const name = voc.pNames[b1]
  // A conflicting scene can offer a food candidate for review only with support from both heads.
  const conflict = !isHousehold && scene?.nonfood >= .72 && score < .268
  if (conflict && !(score >= .235 && (scene.produce || 0) + (scene.grocery || 0) >= .12)) return null
  const alts = foods.slice(1, 3).map(row => voc.pNames[row.i])
  const rawHousehold = rawIndex !== b1 && PANTRY_HOUSEHOLD.has(voc.pNames[rawIndex])
  const clearVisual = !isHousehold && !rawHousehold && margin >= .012 && foods[0].visual > 0 && foods.length > 1 &&
    foods[0].rank - foods[1].rank >= .028 && score >= .255 &&
    (viewAgreement == null || viewAgreement >= .70) && !(scene?.nonfood >= .35)
  return {
    name,
    unit: voc.pUnits?.[b1] || '',
    kind: isHousehold ? '生活用品' : '食物',
    source: 'pantry',
    score,
    margin,
    tentative: conflict || (!clearVisual && (changed || score < 0.275 || margin < 0.024)),
    alternatives: isHousehold ? [] : alts,
    tip: isHousehold ? '可以记录为生活用品，不参与做菜推荐。' : '这是按实拍外观识别的食材，请核对名称。'
  }
}

module.exports = { load, evaluateOpenVocab, evaluatePantry }
