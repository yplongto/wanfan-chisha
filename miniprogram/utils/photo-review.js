const { normalizeIngredients } = require('./ingredients')
const { allRecipes } = require('./planner-recipes')
const api = require('./backend-client')

// A full frame preserves text and secondary objects lost when the cover is cut out.
// Keep only small JPEGs in the editor session, never in setData or local storage.
async function makeViews(path) {
  if (!wx.createOffscreenCanvas) return []
  const canvas = wx.createOffscreenCanvas({ type: '2d' })
  const image = canvas.createImage()
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('图片解码超时')), 3500)
    image.onload = () => { clearTimeout(timer); resolve() }
    image.onerror = e => { clearTimeout(timer); reject(e) }
    image.src = path
  })
  const { width: w, height: h } = image
  if (!w || !h) return []
  function crop(x, y, width, height) {
    for (const [side, quality] of [[960, .82], [760, .72], [576, .62], [416, .54]]) {
      const scale = Math.min(1, side / Math.max(width, height))
      canvas.width = Math.max(1, Math.round(width * scale))
      canvas.height = Math.max(1, Math.round(height * scale))
      const ctx = canvas.getContext('2d')
      ctx.fillStyle = '#fff'
      ctx.fillRect(0, 0, canvas.width, canvas.height)
      ctx.drawImage(image, x, y, width, height, 0, 0, canvas.width, canvas.height)
      const jpeg = canvas.toDataURL('image/jpeg', quality).split(',')[1]
      if (jpeg && jpeg.startsWith('/9j/') && jpeg.length <= 76000) return jpeg
    }
    return ''
  }
  const full = crop(0, 0, w, h)
  if (!full) return []
  const result = [full]
  if (Math.max(w, h) >= 400) {
    const a = w >= h ? Math.ceil(w * .57) : w
    const b = w >= h ? h : Math.ceil(h * .57)
    try {
      const first = crop(0, 0, a, b)
      const second = crop(w - a, h - b, a, b)
      if (first && second) result.push(first, second)
    } catch (_) { /* keep full frame if cropped export is unavailable */ }
  }
  return result
}

function summarize(results) {
  const byName = new Map()
  for (const { engine, ingredients } of results) {
    const seen = new Set()
    for (const raw of Array.isArray(ingredients) ? ingredients : []) {
      const item = normalizeIngredients([raw])[0]
      if (!item) continue
      const score = Number(raw.confidence) || 0
      const label = engine === 'ocr'
      if (engine === 'fallback' || (engine === 'mobileclip' && score < .19) || (label && score < .60)) continue
      const prev = byName.get(item.name)
      // Similarity scores and OCR scores are not probabilities. Prefer explicit label quantities.
      const rank = (label ? 2 : 0) + (item.amount ? 1 : 0) + score
      const best = prev && prev.rank >= rank ? prev : { ...item, rank, labelRead: label, score }
      byName.set(item.name, { ...best, hits: (prev?.hits || 0) + Number(!seen.has(item.name)) })
      seen.add(item.name)
    }
  }
  const ordered = [...byName.values()].sort((a,b) => Number(b.labelRead) - Number(a.labelRead) || b.hits - a.hits || b.rank - a.rank)
  const closeScores = ordered.length > 1 && ordered[0].score - ordered[1].score < .015
  return ordered.slice(0, 12).map(({name, amount, unit, labelRead, hits, score}, index) => ({
    name, amount, unit, source: labelRead ? '包装文字' : hits > 1 ? '多处匹配' : '外观推测',
    selected: labelRead ? score >= .8 : hits > 1 || (index === 0 && score >= .235 && !closeScores)
  }))
}

// A missing subpackage or unsupported Canvas must never block photo editing.
function subject(path) {
  if (!path || typeof wx === 'undefined' || !wx.createOffscreenCanvas) return Promise.resolve(null)
  return new Promise(resolve => {
    let done = false
    const finish = value => { done = true; clearTimeout(timer); resolve(value) }
    const timer = setTimeout(() => finish(null), 5000)
    try {
      require('../vision/scene.js', scene => {
        if (!done) scene.read(path).then(finish, () => finish(null))
      }, () => finish(null))
    } catch (_) { finish(null) }
  })
}

async function analyze(draft, ref, mode, text, regions, current) {
  const views = draft?.views || []
  const ask = data_base64 => api.analyzeCollabPhoto({ mime: 'image/jpeg', data_base64, mode, text })
  let primary = regions && draft?.primary
  if (!primary && views[0]) {
    try { primary = await ask(views[0]) } catch (_) { /* fall back to the uploaded cover */ }
  }
  if (!current()) return null
  if (!primary || !summarize([primary]).length) {
    primary = await api.analyzeCollabPhoto({ media_id: ref.slice('collab-media://'.length), mode, text })
  }
  if (!current()) return null
  if (draft && mode === 'fridge') draft.primary = primary
  const results = [primary]
  let failed = 0
  if (regions) {
    for (const view of views.slice(1, 3)) {
      if (!current()) return null
      try { results.push(await ask(view)) } catch (_) { failed++ }
    }
  }
  if (!current()) return null
  const subject = draft?.subject
  const nonFood = subject && subject.kind !== '食物'
  const ranked = summarize(results)
  const firstIsObject = ranked.length && describe(ranked[0].name).kind === '生活用品'
  const items = ranked.filter(item => {
    if (item.source === '包装文字') return true
    if (nonFood) return false
    // One full-frame guess of detergent or a container shouldn't compete
    // with a food label. Separate regions can still contain multiple items.
    if (item.source === '多处匹配') return true
    return (describe(item.name).kind === '生活用品') === (subject ? false : firstIsObject)
  })
  if (mode === 'fridge' && !regions && subject?.kind === '食物' && !items.some(item => item.source === '包装文字')) {
    const [local] = normalizeIngredients([subject])
    if (local && items[0]?.name !== local.name) {
      for (const item of items) item.selected = false
      if (!items.some(item => item.name === local.name)) items.unshift({ ...local, source: '本机识别', selected: false })
    }
  }
  return { items, failed }
}

const kinds = [
  [/酱|醋|蚝油|生抽|老抽|调味|底料|食用油|香油|料酒|蜂蜜|盐|白糖/, '调味品', '看一眼开封后的储存说明，可以在备注里记下开封日期。'],
  [/纸巾|湿巾|抽纸|保鲜膜|锡纸|烘焙纸|洗洁|洗衣|洗发|牙膏|手套|垃圾袋|密封袋|保鲜盒|调料罐|筷|勺|盘子|水杯|保温杯|^锅$|菜板|厨房纸|碗/, '生活用品', '与食品分开记录，核对包装用途。'],
  [/鱼|虾|蟹|蛤|贝|蚝|鱿/, '水产', '记下是鲜品还是冻品，做饭时更容易安排解冻。'],
  [/肉|鸡胸|排骨|牛腩|牛排|鸡腿|鸡翅|香肠|培根/, '肉禽', '按一顿的用量分装，备注里写上份数。'],
  [/牛奶|酸奶|奶酪|鸡蛋|鸭蛋|豆腐|豆浆|芝士|奶油/, '蛋奶豆品', '核对包装日期和储存条件，开封时间可以记在备注里。'],
  [/苹果|香蕉|橙|柠檬|草莓|葡萄|芒果|蓝莓|桃|梨|西瓜|火龙果|菠萝|猕猴桃|樱桃|柚|石榴|牛油果/, '水果', '可按个数记录，切开或已熟的单独备注。'],
  [/菜|瓜|茄|豆芽|蒜|葱|芹|姜|椒|玉米|菇|藕|笋|西兰花|豆角|萝卜|土豆|薯|山药/, '蔬菜菌菇', '按剩余数量记录，已切好的可以在备注中标明。'],
  [/面包|吐司|饺|包子|馒头|面条|大米|汤圆|年糕|燕麦|粉丝|意面/, '主食', '按份或按袋记录，方便下次备餐。'],
  [/茶|可乐|饮料|咖啡|果汁|饼干|巧克力|薯片|蛋糕|冰淇淋|矿泉水/, '饮品零食', '区分单份规格和整包净含量。']
]

function describe(name) {
  const [, kind, tip] = kinds.find(([re]) => re.test(name)) || [null, '待分类', '请确认名称和数量，包装上的净含量不一定是剩余量。']
  return { kind, tip }
}

function pairings(rows) {
  const names = new Set(rows.filter(row => row.selected).map(row => row.name))
  if (!names.size) return []
  const matches = []
  for (const recipe of allRecipes) {
    const common = recipe.items.filter(([name]) => names.has(name))
    if (common.length && recipe.photo && (common.length > 1 || recipe.title.includes(common[0][0]))) {
      matches.push({ title: recipe.title, photo: recipe.photo, count: common.length })
    }
  }
  return matches.sort((a,b) => b.count - a.count || a.title.length - b.title.length).slice(0, 2)
}

module.exports = { subject, makeViews, summarize, analyze, describe, pairings }
