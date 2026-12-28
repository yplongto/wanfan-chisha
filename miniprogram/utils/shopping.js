const { normalizeIngredients } = require('./ingredients')
const { isEdibleFridgeItem } = require('./fridge')
const { ingredients: estimateRates } = require('./planner-recipes')
const unitScale = {
 克: ['克', 1], 毫克: ['克', 0.001], mg: ['克', 0.001],
 公斤: ['克', 1000], 千克: ['克', 1000], kg: ['克', 1000],
 市斤: ['克', 500], 斤: ['克', 500], 两: ['克', 50], g: ['克', 1],
 升: ['毫升', 1000], 公升: ['毫升', 1000], l: ['毫升', 1000], ml: ['毫升', 1]
}
const pieces = {
 番茄: 150, 土豆: 200, 黄瓜: 200, 西葫芦: 250, 茄子: 200, 玉米: 200, 西兰花: 300,
 青椒: 80, 洋葱: 180, 胡萝卜: 150, 豆腐: 300, 嫩豆腐: 300, 老豆腐: 300, 鸡蛋: 55
}
const itemCountNames = new Set([...Object.keys(pieces), '鸭蛋', '鹌鹑蛋', '苹果', '柠檬'])
const stockParent = {
 牛腩: '牛肉', 牛肋条: '牛肉', 肥牛: '牛肉', 牛里脊: '牛肉', 牛腱: '牛肉', 牛肉末: '牛肉',
 五花肉: '猪肉', 猪里脊: '猪肉', 猪肉馅: '猪肉', 猪瘦肉: '猪肉',
 鸡腿肉: '鸡肉', 鸡胸肉: '鸡肉', 鸡翅: '鸡肉', 鸡腿: '鸡肉',
 老豆腐: '豆腐', 嫩豆腐: '豆腐', 油麦菜: '青菜', 小白菜: '青菜', 白萝卜: '萝卜',
 虾仁: '鲜虾', 鲜虾: '虾仁'
}
function stockUnit(name, unit) {
 const [base, scale] = unitOf(name, unit)
 const ok = /豆腐/.test(name) ? (base === '盒' || base === '块')
  : /黄瓜|胡萝卜|西葫芦|茄子|玉米/.test(name) ? (base === '根' || base === '个') : base === '个'
 return ok && Object.hasOwn(pieces, name) ? ['克', pieces[name]] : [base, scale]
}
function unitOf(name, unit) {
 const cleaned = String(unit || '').trim().toLowerCase()
 if (itemCountNames.has(name) && ['颗', '枚', '个'].includes(cleaned)) return ['个', 1]
 return Object.hasOwn(unitScale, cleaned) ? unitScale[cleaned] : [cleaned, 1]
}
const quantity = (amount, unit, unmeasured = false) => amount ? `${amount}${unit}${unmeasured ? ' + 适量' : ''}` : '适量'
const roundAmount = amount => Math.round(amount * 1000) / 1000
const pantryNames = new Set([
 '清水', '水', '开水', '温水', '热水', '水淀粉', '黄酒', '猪油', '鸡粉', '十三香',
 '油', '食用油', '植物油', '菜籽油', '花生油', '玉米油', '橄榄油', '豆油', '大豆油', '色拉油', '调和油', '香油', '芝麻油', '麻油',
 '盐', '食盐', '食用盐', '精盐', '海盐', '糖', '白糖', '白砂糖', '砂糖', '冰糖', '黄冰糖', '红糖',
 '葱', '小葱', '香葱', '葱花', '大葱', '葱白', '葱段', '姜', '生姜', '老姜', '姜片', '蒜', '大蒜', '蒜瓣', '大蒜子', '蒜头', '蒜末', '蒜蓉',
 '生抽', '老抽', '酱油', '蒸鱼豉油', '蚝油', '豆瓣酱', '味精', '鸡精', '料酒', '醋', '陈醋', '白醋', '香醋', '米醋',
 '胡椒', '胡椒粉', '白胡椒', '白胡椒粉', '黑胡椒', '黑胡椒粉', '花椒', '花椒粉',
 '八角', '桂皮', '香叶', '五香粉', '孜然', '孜然粉', '辣椒粉', '淀粉', '生粉', '玉米淀粉'
])
const isPantryIngredient = name => pantryNames.has(name)
function shoppingList(dishes) {
 const items = new Map()
 for (const dish of dishes) {
  const sourceTitle = typeof dish.title === 'string' ? dish.title.trim() : ''
  for (const ingredient of dish.ingredients || []) {
   const name = normalizeIngredients([ingredient])[0]?.name
   if (!name) continue
   const amount = Number(ingredient.amount)
   const hasAmount = Number.isFinite(amount) && amount > 0
   const [unit, scale] = unitOf(name, ingredient.unit)
   const key = JSON.stringify([name, unit])
   const item = items.get(key) || { key, name, unit, amount: 0, unmeasured: false, sourceTitles: new Set() }
   if (hasAmount) item.amount = roundAmount(item.amount + amount * scale)
   else {
    item.unmeasured = true
    item.unknownCount = (item.unknownCount || 0) + 1
   }
   if (sourceTitle) item.sourceTitles.add(sourceTitle)
   items.set(key, item)
  }
 }
 return Array.from(items.values(), ({ sourceTitles, ...item }) => {
  const titles = Array.from(sourceTitles)
  return {
   ...item,
   pantry: isPantryIngredient(item.name),
   sourceTitles: titles,
   sourceLabel: titles.join(' · '),
   amount: item.amount || null,
   quantity: quantity(item.amount, item.unit, item.unmeasured)
  }
 })
}
function deductFridgeStock(items, inventory) {
 const stock = new Map()
 const availableNames = new Set()
 for (const item of inventory) {
  if (!isEdibleFridgeItem(item)) continue
  const name = normalizeIngredients([{ name: item.name }])[0]?.name
  if (!name) continue
  availableNames.add(name)
  const amt = Number(item.amount)
  const [unit, scale] = stockUnit(name, item.unit)
  if (!unit || !Number.isFinite(amt) || amt <= 0) continue
  const key = JSON.stringify([name, unit])
  stock.set(key, roundAmount((stock.get(key) || 0) + amt * scale))
 }
 return items.map(item => {
  const [unit, scale] = stockUnit(item.name, item.unit)
  const parent = Object.hasOwn(stockParent, item.name) ? stockParent[item.name] : ''
  let need = (item.amount || 0) * scale
  let used = 0
  for (const cand of parent ? [item.name, parent] : [item.name]) {
   if (need <= 0) break
   const key = JSON.stringify([cand, unit])
   const avail = stock.get(key) || 0
   const take = Math.min(need, avail)
   if (take) {
    stock.set(key, roundAmount(avail - take))
    used = roundAmount(used + take)
    need = roundAmount(need - take)
   }
  }
  const deducted = roundAmount(used / scale)
  const remaining = roundAmount((item.amount || 0) - deducted)
  const stockCovered = deducted > 0 && remaining === 0 && !item.unmeasured
  const rate = Object.hasOwn(estimateRates, item.name) ? estimateRates[item.name] : null
  const estimate = rate && item.unit === (rate.unit || '克') && remaining && !item.unmeasured
   ? Math.round(remaining * rate.price * 100) : null
  return {
   ...item,
   amount: remaining || null,
   quantity: stockCovered ? item.quantity : quantity(remaining, item.unit, item.unmeasured),
   deducted: deducted ? quantity(deducted, item.unit) : '',
   stockCovered,
   inFridge: availableNames.has(item.name) || (Boolean(parent) && availableNames.has(parent)),
   estimate
  }
 })
}
function readCents(value) {
 const text = String(value).trim()
 if (!/^\d{1,6}(\.\d{1,2})?$/.test(text)) return null
 const [yuan, fractional = ''] = text.split('.')
 return Number(yuan) * 100 + Number(fractional.padEnd(2, '0'))
}
function money(cents) {
 return Number.isSafeInteger(cents) && cents >= 0 ? (cents / 100).toFixed(2) : '—'
}
function quoteSignature(items, area) {
 return JSON.stringify([area.trim(), items.map(item => [item.key, item.amount, item.unmeasured]).sort()])
}
function checkoutTarget(value) {
 if (!value || typeof value !== 'object') return null
 if (/^wx[a-f0-9]{16}$/i.test(value.appId || '') && typeof value.path === 'string'
   && value.path.length <= 1024 && (/^\/?[a-z0-9_-][^\s]*$/i.test(value.path) || value.path === '')) {
  return { appId: value.appId, path: value.path }
 }
 const url = typeof value.url === 'string' ? value.url.trim() : ''
 if (/^https:\/\/[^\s]+$/i.test(url) && url.length <= 2048) return { url }
 return null
}
function displayOffers(offers, itemCount) {
 const normalized = []
 for (const [index, offer] of offers.entries()) {
  if (!offer || typeof offer.provider !== 'string' || !offer.provider.trim()) continue
  const { goodsCents, feeCents, coveredCount } = offer
  if (!Number.isSafeInteger(goodsCents) || goodsCents < 0 || !Number.isSafeInteger(feeCents) || feeCents < 0
   || !Number.isSafeInteger(goodsCents + feeCents)
   || !Number.isInteger(coveredCount) || coveredCount < 1 || coveredCount > itemCount) continue
  const totalCents = goodsCents + feeCents
  const target = checkoutTarget(offer.target)
  normalized.push({
   id: `offer-${index}`,
   provider: offer.provider.trim().slice(0, 40),
   source: offer.source,
   seller: typeof offer.seller === 'string' ? offer.seller.trim().slice(0, 70) : '',
   goods: money(goodsCents),
   fee: money(feeCents),
   freeDelivery: feeCents === 0,
   total: money(totalCents),
   totalCents,
   coveredCount,
   complete: coveredCount === itemCount,
   target,
   checkoutLabel: target?.appId ? '复制并购买' : target?.url ? '复制链接' : ''
  })
 }
 normalized.sort((a, b) => Number(b.complete) - Number(a.complete) || a.totalCents - b.totalCents)
 let cheapest = null
 for (const offer of normalized) {
  if (offer.complete && cheapest === null) cheapest = offer.totalCents
  offer.best = offer.complete && offer.totalCents === cheapest
 }
 return normalized
}
const platforms = [
 {
  key: 'elephant',
  name: '小象超市',
  match: /小象/,
  cities: /北京|上海|深圳|广州|杭州|苏州|无锡|南京|武汉|成都|重庆|佛山|东莞|廊坊|天津|宁波|合肥|长沙|郑州|嘉兴|绍兴|常州|南通|昆山/
 },
 {
  key: 'dingdong',
  name: '叮咚买菜',
  match: /叮咚/,
  cities: /上海|杭州|南京|苏州|无锡|常州|宁波|嘉兴|绍兴|南通|扬州|镇江|湖州|昆山|北京|深圳|广州|佛山|东莞|中山|珠海|惠州|成都|重庆|芜湖|马鞍山|合肥|天津/
 },
 {
  key: 'hema',
  name: '盒马鲜生',
  match: /盒马/,
  cities: /上海|北京|杭州|深圳|广州|南京|苏州|宁波|无锡|常州|嘉兴|绍兴|温州|金华|成都|重庆|武汉|长沙|西安|郑州|合肥|青岛|济南|大连|沈阳|天津|福州|厦门|昆明|贵阳|南宁|南昌|佛山|东莞|中山|徐州|唐山|石家庄|昆山/
 }
]
const remoteAreaPattern = /县|村|乡|镇|牧区|农场|林场|拉萨|林芝|日喀则|阿里|那曲|喀什|和田|吐鲁番|伊犁|阿勒泰|三沙/
function supportedPlatformsForArea(area = '') {
 const clean = String(area || '').trim()
 if (!clean) return platforms
 const isRemote = remoteAreaPattern.test(clean) && !/(?:区|市中心|高新|滨江|西湖|余杭|萧山|拱墅|上城|临平|钱塘|浦东|朝阳|海淀|南山|福田|天河)/.test(clean)
 if (isRemote) return []
 return platforms.filter(platform => platform.cities.test(clean))
}
function platformCards(offers, targets = {}, area = '') {
 const available = supportedPlatformsForArea(area)
 if (!available.length) return []
 const allowedOffers = (offers || []).filter(offer => available.some(platform => platform.match.test(offer.provider)))
 const matches = available.map(platform => allowedOffers.find(offer => platform.match.test(offer.provider)))
 const hasLiveOrDemo = allowedOffers.some(offer => offer.source === 'live' || offer.source === 'demo')
 const visible = available.map((platform, index) => ({ platform, offer: matches[index] }))
  .filter(({ offer }) => !hasLiveOrDemo || Boolean(offer))
 const cheapest = Math.min(...visible.filter(({ offer }) => offer?.complete).map(({ offer }) => offer.totalCents))
 return visible.map(({ platform: { key, name }, offer }) => {
  const best = offer?.complete && offer.totalCents === cheapest
  const target = offer?.target?.appId ? offer.target : checkoutTarget(targets[key])
  return {
   key, name, best: Boolean(best), target: target || null, source: offer?.source || '',
   price: offer?.complete ? `¥${offer.total}` : '—',
   caption: best ? '最省' : offer ? (!offer.complete ? `已覆盖 ${offer.coveredCount} 项` : offer.freeDelivery ? '免运费' : target?.appId ? '复制并打开' : '复制清单') : '待报价'
  }
 })
}
module.exports = { shoppingList, deductFridgeStock, isPantryIngredient, readCents, money, quoteSignature, displayOffers, checkoutTarget, platformCards, supportedPlatformsForArea }
