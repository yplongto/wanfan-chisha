const api = require('./backend-client')

const prefix = 'collab-media://'
const isDefaultIconRef = ref => /^collab-media:\/\/ing_/i.test(ref)
const isUserMediaRef = ref => /^collab-media:\/\/m(?:t)?_/i.test(ref)
const cached = new Map()
const pending = new Map()
const keywords = Object.entries({
  tomato: '番茄 西红柿 圣女果',
  fried_egg: '煎蛋 荷包蛋',
  egg: '鸡蛋 鸭蛋 鹌鹑蛋 皮蛋 咸蛋 蛋',
  spinach: '菠菜',
  salad: '沙拉菜 混合生菜',
  greens: '青菜 油菜 生菜 空心菜 上海青 小白菜 油麦菜 茼蒿 芥蓝 菜心 韭菜 苋菜',
  cabbage: '大白菜 白菜 娃娃菜',
  round_cabbage: '包菜 卷心菜 甘蓝 紫甘蓝',
  broccoli: '西兰花 西蓝花 花菜 菜花',
  pork: '五花肉 猪肉 里脊 肉末 肉丝 瘦肉',
  bacon: '培根 腊肉 咸肉',
  ribs: '排骨 肋排 小排',
  bone_meat: '猪蹄 筒骨 大骨 羊排',
  steak: '牛排',
  beef: '牛肉 牛肋条 牛里脊 牛腩 肥牛 牛腱 羊肉',
  drumstick: '鸡腿 鸭腿',
  chicken: '鸡翅 鸡胸 鸡肉 鸭肉 鸡爪',
  sausage: '香肠 火腿 烤肠 热狗',
  fishball: '鱼丸 丸子 肉丸',
  fish: '鱼 鲈鱼 三文鱼 鳕鱼 带鱼 鲫鱼 草鱼 黄鱼',
  lobster: '小龙虾 龙虾',
  crab: '螃蟹 蟹 大闸蟹',
  squid: '鱿鱼 章鱼 墨鱼',
  oyster: '生蚝 牡蛎 扇贝 蛤 花甲 贝 海鲜',
  shrimp: '虾 虾仁 基围虾',
  dried_tofu: '豆干 香干',
  yuba: '腐竹 豆皮 千张 素鸡',
  tofu: '豆腐 嫩豆腐 北豆腐',
  sweet_potato: '红薯 地瓜 紫薯',
  potato: '土豆 马铃薯',
  carrot: '胡萝卜',
  radish: '白萝卜 青萝卜 萝卜',
  yam: '山药 芋头',
  lotus: '莲藕 藕',
  bamboo_shoot: '竹笋 春笋 冬笋 莴笋 芦笋',
  eggplant: '茄子',
  cucumber: '黄瓜 青瓜',
  winter_melon: '冬瓜',
  melon: '西葫芦 丝瓜 苦瓜 葫芦 佛手瓜',
  pumpkin: '南瓜',
  corn: '玉米',
  shiitake: '香菇 花菇',
  enoki: '金针菇',
  wood_ear: '木耳 黑木耳 银耳',
  king_oyster: '杏鲍菇 平菇',
  mushroom: '口蘑 菌 菇 蘑菇',
  kelp: '海带 紫菜',
  chili: '小米辣 辣椒 小米椒 尖椒 线椒 泡椒 朝天椒',
  bell_pepper: '青椒 彩椒 红椒 甜椒 灯笼椒',
  onion: '洋葱',
  garlic: '大蒜 蒜',
  ginger: '生姜 姜',
  celery: '芹菜 西芹 香菜',
  scallion: '小葱 大葱 葱',
  green_beans: '豆角 四季豆 豇豆',
  bean_sprouts: '豆芽 黄豆芽 绿豆芽',
  pea: '豌豆 荷兰豆 毛豆',
  beans: '黄豆 红豆 绿豆 蚕豆 豆类',
  avocado: '牛油果',
  spaghetti: '意面 意大利面',
  ramen: '拉面 方便面',
  noodle: '面条 挂面 米粉 粉丝 粉条 河粉 宽粉',
  rice_cake: '年糕 魔芋',
  rice: '大米 米饭 小米 黑米 糙米 燕麦 杂粮 糯米 米',
  dumpling: '饺子 水饺 馄饨 云吞 包子 馒头 汤圆 烧卖',
  croissant: '牛角包 可颂',
  flatbread: '手抓饼 煎饼 烙饼 饼',
  bread: '吐司 面包 饼干 薯片 巧克力 蛋糕',
  yogurt: '酸奶',
  cheese: '奶酪 芝士',
  butter: '黄油 奶油',
  milk_box: '盒装奶 豆浆 饮料 咖啡 可乐 雪碧 果汁 茶饮料 矿泉水 气泡水 苏打水 啤酒',
  milk: '牛奶 炼乳',
  green_apple: '青苹果',
  apple: '苹果 水果',
  banana: '香蕉',
  orange: '橙子 橘子 砂糖橘 柚子',
  lime: '青柠',
  lemon: '柠檬',
  strawberry: '草莓',
  blueberry: '蓝莓',
  grape: '葡萄 提子',
  peach: '桃子 水蜜桃 桃',
  watermelon: '西瓜',
  cantaloupe: '哈密瓜 甜瓜 蜜瓜',
  mango: '芒果',
  pineapple: '菠萝 凤梨',
  pear: '梨 雪梨',
  cherry: '樱桃 车厘子',
  kiwi: '猕猴桃 奇异果',
  coconut: '椰子 椰青',
  peanut: '花生 坚果',
  chestnut: '板栗 栗子',
  honey: '蜂蜜',
  salt: '盐 糖 冰糖 花椒 八角 淀粉',
  cooking_oil: '食用油 花生油 橄榄油 菜籽油 香油 油',
  sauce_jar: '番茄酱 豆瓣酱 蚝油 老干妈 沙拉酱 芝麻酱 花生酱 辣椒酱 甜面酱 黄豆酱 腐乳 果酱 拌饭酱 酱',
  hotpot: '火锅底料 汤底',
  canned: '午餐肉 罐头 纸巾 洗洁精 洗衣液 洗手液',
  seasoning: '酱油 生抽 老抽 醋 料酒 调料'
}).flatMap(([slug, words]) => words.split(' ').map(word => [word, slug]))
  .sort(([a], [b]) => b.length - a.length)

const isMediaRef = v => typeof v === 'string' && /^collab-media:\/\/(?:m(?:t)?_[a-f0-9]{16,32}|ing_[a-z0-9_]{1,32})$/.test(v)
const matchIngredientMediaRef = name => prefix + 'ing_' + (keywords.find(([word]) => String(name).includes(word))?.[1] || 'default')
const cachePath = (ref, ext) => `${wx.env.USER_DATA_PATH}/${ref.startsWith(prefix + 'ing_') ? 'cm3d_' : 'cm_'}${ref.slice(prefix.length)}.${ext}`
const singleLimit = 76000
const chunkLength = 74000
const maxCacheCount = 80
const isTempFile = path => /^(?:wxfile:\/\/tmp[_/]|https?:\/\/tmp\/|\/tmp\/)/.test(path)

function removeTempFile(path) {
  if (!isTempFile(path)) return
  try { wx.getFileSystemManager().unlink({ filePath: path, fail() {} }) } catch (_) {}
}

function evictMediaCache(ref) {
  if (!isMediaRef(ref) || !ref.startsWith(prefix + 'm_')) return
  cached.delete(ref)
  for (const ext of ['png', 'jpg']) {
    try { wx.getFileSystemManager().unlinkSync(cachePath(ref, ext)) } catch (_) {}
  }
}

function pruneMediaCache(maxCount = maxCacheCount) {
  try {
    const fs = wx.getFileSystemManager()
    const dir = wx.env.USER_DATA_PATH
    const files = fs.readdirSync(dir).filter(name => /^cm_m_[a-f0-9]{16,32}\.(png|jpg)$/.test(name))
    if (files.length <= maxCount) return
    files.map(name => ({ ref: prefix + name.slice(3, -4), modified: fs.statSync(dir + '/' + name).lastModifiedTime }))
      .sort((a, b) => a.modified - b.modified)
      .slice(0, files.length - maxCount)
      .forEach(({ ref }) => evictMediaCache(ref))
  } catch (_) {}
}

function detectMime(data) {
  if (data.startsWith('/9j/')) return 'image/jpeg'
  if (data.startsWith('iVBOR')) return 'image/png'
  if (data.startsWith('UklGR')) return 'image/webp'
  return ''
}

function getCachedPath(ref) {
  if (!isMediaRef(ref)) return ''
  if (cached.has(ref)) return cached.get(ref)
  for (const ext of ['png', 'jpg']) {
    try {
      const path = cachePath(ref, ext)
      wx.getFileSystemManager().accessSync(path)
      cached.set(ref, path)
      return path
    } catch (_) {}
  }
  return ''
}

// Keep local refinements out of the server media ID and the OCR input.
// Serialise canvas work when a shared album is hydrated all at once.
let matteQueue = Promise.resolve()
function polish(path) {
  const until = Date.now() + 1600
  const task = matteQueue.then(() => new Promise(resolve => {
    const left = until - Date.now()
    if (left <= 0) return resolve('')
    let done = false
    const finish = value => { done = true; clearTimeout(timer); resolve(value) }
    const timer = setTimeout(() => finish(''), left)
    try {
      require('../vision/matte.js', mod => {
        if (!done) Promise.resolve().then(() => mod.refine(path)).then(finish, () => finish(''))
      }, () => finish(''))
    } catch (_) { finish('') }
  }))
  matteQueue = task.then(() => {})
  return task
}

async function cachePhoto(ref, data, mime, cutout = false) {
  const png = mime === 'image/png' || data.startsWith('iVBOR') || ref.startsWith(prefix + 'ing_')
  const path = cachePath(ref, png ? 'png' : 'jpg')
  const fs = wx.getFileSystemManager()
  if (!cutout && png && isUserMediaRef(ref) && wx.createOffscreenCanvas) {
    const temp = path + '.draft.png'
    try {
      fs.writeFileSync(temp, data, 'base64')
      const refined = await polish(temp)
      if (refined && refined.startsWith('iVBOR') && refined.length <= 1024 * 1024) data = refined
    } catch (_) { /* Unsupported canvas or full cache: use the original PNG. */ }
    finally { try { fs.unlinkSync(temp) } catch (_) {} }
  }
  if (ref.startsWith(prefix + 'm_') && !getCachedPath(ref)) pruneMediaCache(maxCacheCount - 1)
  fs.writeFileSync(path, data, 'base64')
  cached.set(ref, path)
  return path
}

async function encodeJpeg(src, keepSmaller, sizes = [[800, 0.78], [640, 0.68]]) {
  const canvas = wx.createOffscreenCanvas({ type: '2d' })
  const image = canvas.createImage()
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('图片解码超时')), 2000)
    image.onload = () => { clearTimeout(timer); resolve() }
    image.onerror = error => { clearTimeout(timer); reject(error) }
    image.src = src
  })
  for (const [width, quality] of sizes) {
    const scale = Math.min(1, width / Math.max(image.width, image.height))
    canvas.width = Math.max(1, Math.round(image.width * scale))
    canvas.height = Math.max(1, Math.round(image.height * scale))
    canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height)
    try {
      if (keepSmaller(canvas.toDataURL('image/jpeg', quality).split(',')[1])) break
    } catch (_) {}
  }
}

// Only the user-initiated preview may use this path. Never fall back to
// uploading the original or to the persistent cover endpoint.
async function previewRecipe(path, current) {
  let thumbnail
  if (path.startsWith('data:image/jpeg;base64,/9j/')) {
    const data = path.slice(23)
    if (data.length <= singleLimit && data.length % 4 === 0 && /^[A-Za-z0-9+/]+={0,2}$/.test(data)) thumbnail = data
  } else await encodeJpeg(path, data => {
    if (data && data.length <= singleLimit && detectMime(data) === 'image/jpeg') thumbnail = data
    return !!thumbnail
  }, [[384, .76], [320, .65]])
  if (!current()) return
  if (!thumbnail) throw Error('无法生成缩略图')
  return api.previewRecipe({ mime: 'image/jpeg', data_base64: thumbnail })
}

// Late platform callbacks must not delay a save or leave a compressed copy.
function compressPhoto(src, options, ms) {
  return new Promise((resolve, reject) => {
    let expired = false
    const timer = setTimeout(() => { expired = true; reject(new Error('照片压缩超时')) }, ms)
    const success = result => {
      clearTimeout(timer)
      if (!expired) resolve(result)
      else if (result.tempFilePath !== src) removeTempFile(result.tempFilePath)
    }
    const fail = error => { clearTimeout(timer); reject(error) }
    try { wx.compressImage({ src, ...options, success, fail }) } catch (error) { fail(error) }
  })
}

async function uploadPhoto(photo, maxSize, deadline, { removeBg = true, ephemeral = false, current, onCutout, analyzeMode, analyzeText = '', onAnalysis, dishCover, unpackaged }) {
  const uploadMedia = payload => {
    if (current && !current()) throw new Error('已取消上传')
    const left = deadline - Date.now()
    if (left <= 0) throw new Error('照片上传超时，请重试。')
    return api.uploadCollabMedia(payload, Math.min(20000, left))
  }
  let data_base64 = ''
  const byteSize = data => Math.floor(data.replace(/=+$/, '').length * 3 / 4)
  const target = Math.min(maxSize, 460 * 1024)
  const keepSmaller = data => {
    if (data && (!data_base64 || data.length < data_base64.length) && detectMime(data) && /^[A-Za-z0-9+/]+={0,2}$/.test(data) && data.length % 4 === 0) data_base64 = data
    return data_base64 && byteSize(data_base64) <= target
  }
  // Zero-copy fast path: frozen camera frames arrive as compact JPEG data URLs
  // already sized for single-request upload — skip OffscreenCanvas decode/re-encode!
  if (typeof photo === 'string' && photo.startsWith('data:image/jpeg;base64,')) {
    const inline = photo.slice(23)
    if (keepSmaller(inline)) {
      // Already encoded & within target size; skip file compression completely.
    }
  }
  const read = path => wx.getFileSystemManager().readFileSync(path, 'base64')
  let useWidth = true
  // Dish covers have no packaging text to preserve. Aim for a single
  // request, retaining the first (higher quality) JPEG if both need chunks.
  const sizes = dishCover ? [[640, 72], [512, 68]] : [[800, 76], [640, 68], [512, 60]]
  // compressedWidth constrains only one axis of a portrait. For dish
  // covers, decode once and bound the long edge, aiming for one request.
  // Preserve package label detail in fridge mode.
  if (!data_base64 && (dishCover || unpackaged) && wx.createOffscreenCanvas) {
    if (current && !current()) throw new Error('已取消上传')
    let best = ''
    await encodeJpeg(photo, data => {
      if (!data || detectMime(data) !== 'image/jpeg') return false
      if (!best || data.length <= singleLimit) best = data
      return data.length <= singleLimit
    }, [[640, .76], [512, .72], [448, .68]]).catch(() => {})
    if (best) keepSmaller(best)
  }
  if (wx.compressImage && !data_base64) for (const [compressedWidth, quality] of sizes) {
    if (current && !current()) throw new Error('已取消上传')
    const compress = size => compressPhoto(photo, { quality, ...size }, 1000)
    try {
      const { tempFilePath } = await (useWidth ? compress({ compressedWidth }).catch(() => {
        useWidth = false
        return compress()
      }) : compress())
      try {
        const data = read(tempFilePath)
        if (dishCover && data_base64 && data.length > singleLimit && byteSize(data_base64) <= target) break
        if (keepSmaller(data) && (data_base64.length <= singleLimit || (removeBg && !dishCover))) break
      } finally {
        if (tempFilePath !== photo) removeTempFile(tempFilePath)
      }
    } catch (_) {}
  }
  if (!data_base64 || byteSize(data_base64) > target) {
    if (wx.createOffscreenCanvas) await encodeJpeg(photo, keepSmaller).catch(() => {})
    try { if (!data_base64 || byteSize(data_base64) > target) keepSmaller(read(photo)) } catch (_) {}
  }
  const mime = detectMime(data_base64)
  if (!mime) throw new Error('请选择 JPEG、PNG 或 WebP 图片。')
  if (byteSize(data_base64) > maxSize) throw new Error('图片过大，请换一张较小的照片。')
  const media = { mime, remove_bg: removeBg, ...(ephemeral ? { ephemeral: true } : {}) }
  const analysis = ['fridge', 'recipe'].includes(analyzeMode)
    ? { analyze_mode: analyzeMode, analyze_text: analyzeText.trim().slice(0, 500) } : {}
  let result
  if (data_base64.length <= singleLimit) result = await uploadMedia({ ...media, ...analysis, data_base64 })
  else {
    const upload_id = 'u_' + Date.now().toString(36) + Math.random().toString(36).slice(2, 10)
    const total_chunks = Math.ceil(data_base64.length / chunkLength)
    const last = total_chunks - 1
    const sendChunk = chunk_index => {
      const start = chunk_index * chunkLength
      return uploadMedia({ ...media, ...(chunk_index === last ? analysis : {}),
        upload_id, chunk_index, total_chunks, data_base64: data_base64.slice(start, start + chunkLength) })
    }
    for (let start = 0; start < last; start += 4) {
      await Promise.all(Array.from({ length: Math.min(4, last - start) }, (_, offset) => sendChunk(start + offset)))
    }
    result = await sendChunk(last)
  }
  const { ref, mime: outMime, data_base64: outData, cutout, engine, ingredients, single_subject, subject, tip } = result || {}
  if (!isMediaRef(ref) || !isUserMediaRef(ref)) throw new Error('服务未返回有效的照片引用。')
  if (typeof cutout === 'boolean') onCutout?.(cutout)
  if (engine || Array.isArray(ingredients) || (analysis.analyze_mode && subject)) {
    const cleanTip = typeof tip === 'string' && tip.trim() ? tip.trim().slice(0, 60) : ''
    onAnalysis?.({
      engine,
      ingredients,
      ...(typeof single_subject === 'boolean' ? { single_subject } : {}),
      ...(analysis.analyze_mode && subject ? { subject } : {}),
      ...(cleanTip ? { tip: cleanTip } : {})
    })
  }
  // When only an ID is returned, fetch its cutout instead of caching the source JPEG.
  // Skip persistent disk cache for short-lived ephemeral vision uploads.
  if (!ephemeral && (outData || !removeBg) && !pending.has(ref) && !getCachedPath(ref)) {
    pending.set(ref, cachePhoto(ref, outData || data_base64, outData ? outMime : mime, removeBg)
      .catch(() => '').finally(() => pending.delete(ref)))
  }
  return ref
}

async function preparePhotoForSync(photo, remoteEnabled, options = {}) {
  if (!photo) return ''
  // DevTools and some devices expose persisted local files as virtual HTTP hosts.
  const isDataUrl = typeof photo === 'string' && photo.startsWith('data:image/jpeg;base64,')
  const local = isDataUrl || isTempFile(photo) || /^https?:\/\/(?:usr|store)\//.test(photo)
  if (!remoteEnabled || !api.isConfigured() || (!local && /^(?:\/assets\/|collab-media:\/\/|cloud:\/\/|https?:\/\/)/.test(photo))) return photo
  try {
    const deadline = Date.now() + 22000
    return await uploadPhoto(photo, 520 * 1024, deadline, options).catch(error => {
      if (error.status !== 422 || !/320\s*KB|1 到 12/.test(error.message)) throw error
      return uploadPhoto(photo, 320 * 1024, deadline, options)
    })
  } catch (error) {
    throw new Error('照片上传失败：' + (error.message || '请换一张照片后重试。'))
  }
}

async function savePhoto(photo, remoteEnabled, options = {}) {
  let path = photo
  try {
    path = await preparePhotoForSync(photo, remoteEnabled, options)
  } catch (error) {
    if (options.current && !options.current()) throw error
    // A personal menu can keep a persistent local copy during an outage.
  }
  if (typeof path === 'string' && path.startsWith('data:image/jpeg;base64,')) {
    const dir = wx.env?.USER_DATA_PATH
    if (!dir) throw new Error('无法保存照片，请检查本机空间或移除照片后重试。')
    const savedPath = `${dir}/local_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}.jpg`
    try {
      wx.getFileSystemManager().writeFileSync(savedPath, path.slice(23), 'base64')
      return savedPath
    } catch (_) {
      throw new Error('无法保存照片，请检查本机空间或移除照片后重试。')
    }
  }
  if (!isTempFile(path)) return path
  let source = path
  try {
    if (wx.compressImage) {
      const result = await compressPhoto(path, { compressedWidth: 960, quality: 80 }, 1800).catch(() => null)
      if (isTempFile(result?.tempFilePath)) source = result.tempFilePath
    }
    const file = await new Promise((success, fail) =>
      wx.getFileSystemManager().saveFile({ tempFilePath: source, success, fail }))
    return file.savedFilePath
  } catch (_) {
    throw new Error('无法保存照片，请检查本机空间或移除照片后重试。')
  } finally {
    if (source !== path) removeTempFile(source)
  }
}

async function resolveMediaRef(ref) {
  const path = getCachedPath(ref)
  if (path || !isMediaRef(ref) || !api.isConfigured()) return path
  if (!pending.has(ref)) {
    pending.set(ref, api.getCollabMedia(ref.slice(prefix.length)).then(({ data_base64, mime, cutout }) =>
      cachePhoto(ref, data_base64, mime, cutout !== false && (cutout === true || mime === 'image/png'))).finally(() => pending.delete(ref)))
  }
  return pending.get(ref)
}

function hydratePhotoItems(items, onResolved) {
  const refs = new Set()
  const result = items.map(item => {
    const ref = item?.photoRef || item?.photo
    if (typeof ref !== 'string' || !ref.startsWith(prefix)) return item
    const photo = getCachedPath(ref)
    if (!photo && isMediaRef(ref)) refs.add(ref)
    return { ...item, photoRef: ref, photo }
  })
  if (refs.size && api.isConfigured()) {
    const queue = [...refs]
    let cursor = 0, left = queue.length, dirty = false, timer = null
    const flush = () => {
      if (timer) { clearTimeout(timer); timer = null }
      if (!dirty) return
      dirty = false
      onResolved?.(result.map(item => isMediaRef(item?.photoRef)
        ? { ...item, photo: getCachedPath(item.photoRef) } : item))
    }
    const worker = async () => {
      while (cursor < queue.length) {
        const path = await resolveMediaRef(queue[cursor++]).catch(() => '')
        left -= 1
        if (path) {
          dirty = true
          if (left > 0 && !timer) timer = setTimeout(flush, 60)
        }
      }
    }
    Promise.all(Array.from({ length: Math.min(4, queue.length) }, worker)).then(flush)
  }
  return result
}

module.exports = { previewRecipe, isMediaRef, isDefaultIconRef, isUserMediaRef, matchIngredientMediaRef, getCachedPath, preparePhotoForSync, savePhoto, resolveMediaRef, hydratePhotoItems, removeTempFile, evictMediaCache, pruneMediaCache }
