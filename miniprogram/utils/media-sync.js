const api = require('./backend-client')

const prefix = 'collab-media://'
const cached = new Map()
const pending = new Map()
const keywords = Object.entries({
  tomato: '番茄 西红柿 圣女果',
  egg: '鸡蛋 鸭蛋 鹌鹑蛋 皮蛋 咸蛋 蛋',
  greens: '青菜 油菜 生菜 菠菜 空心菜 上海青 小白菜 油麦菜 茼蒿 芥蓝 菜心 韭菜 苋菜',
  cabbage: '白菜 娃娃菜 包菜 卷心菜 甘蓝',
  broccoli: '西兰花 西蓝花 花菜 菜花',
  pork: '五花肉 猪肉 里脊 肉末 肉丝 瘦肉 培根 火腿 香肠 腊肉',
  ribs: '排骨 猪蹄 筒骨',
  beef: '牛腩 牛肉 肥牛 牛腱 牛排 羊肉 羊排',
  chicken: '鸡胸 鸡腿 鸡翅 鸡肉 鸭肉 鸡爪',
  fish: '鱼 鲈鱼 三文鱼 鳕鱼 带鱼 鲫鱼 草鱼 黄鱼',
  shrimp: '虾 虾仁 蟹 蛤 贝 鱿鱼 生蚝 扇贝 海鲜',
  tofu: '豆腐 豆干 豆皮 腐竹 千张 素鸡',
  potato: '土豆 马铃薯 红薯 地瓜 紫薯 芋头',
  carrot: '胡萝卜',
  radish: '白萝卜 青萝卜 萝卜',
  eggplant: '茄子',
  cucumber: '黄瓜 青瓜 丝瓜 苦瓜',
  melon: '冬瓜 西葫芦 葫芦 佛手瓜',
  pumpkin: '南瓜',
  corn: '玉米',
  mushroom: '香菇 金针菇 平菇 杏鲍菇 口蘑 木耳 银耳 菌 菇 蘑菇',
  pepper: '青椒 彩椒 红椒 辣椒 小米辣 小米椒 尖椒 灯笼椒 线椒 泡椒',
  onion: '洋葱',
  scallion: '小葱 大葱 葱 大蒜 蒜 生姜 姜 香菜 芹菜 西芹',
  beans: '豆角 四季豆 荷兰豆 毛豆 豌豆 豆芽 黄豆 蚕豆 豇豆',
  lotus: '莲藕 藕 山药 竹笋 春笋 冬笋 莴笋 芦笋',
  noodle: '面条 挂面 拉面 意面 米粉 粉丝 粉条 河粉 年糕 宽粉',
  rice: '大米 米饭 小米 黑米 糙米 燕麦 杂粮 糯米 米',
  dumpling: '饺子 水饺 馄饨 云吞 包子 馒头 汤圆 烧卖',
  milk: '牛奶 酸奶 奶酪 芝士 奶油 黄油 豆浆 炼乳',
  fruit: '苹果 香蕉 橙子 柠檬 草莓 葡萄 梨 桃 蓝莓 猕猴桃 西瓜 芒果 橘子 柚子 水果',
  seasoning: '盐 酱油 生抽 老抽 蚝油 醋 料酒 糖 冰糖 油 花椒 八角 豆瓣酱 番茄酱 火锅底料 沙拉酱 芝麻酱 淀粉 调料'
}).flatMap(([slug, words]) => words.split(' ').map(word => [word, slug]))
  .sort(([a], [b]) => b.length - a.length)

const isMediaRef = v => typeof v === 'string' && /^collab-media:\/\/(?:m_[a-f0-9]{16,32}|ing_[a-z0-9_]{1,32})$/.test(v)
const matchIngredientMediaRef = name => prefix + 'ing_' + (keywords.find(([word]) => String(name).includes(word))?.[1] || 'default')
const cachePath = id => `${wx.env.USER_DATA_PATH}/cm_${id}.${id.startsWith('ing_') ? 'png' : 'jpg'}`
const tooLarge = data => Math.floor(data.replace(/=+$/, '').length * 3 / 4) > 260 * 1024

function getCachedPath(ref) {
  if (!isMediaRef(ref)) return ''
  if (cached.has(ref)) return cached.get(ref)
  try {
    const path = cachePath(ref.slice(prefix.length))
    wx.getFileSystemManager().accessSync(path)
    cached.set(ref, path)
    return path
  } catch (_) {
    return ''
  }
}

function cachePhoto(ref, data) {
  const path = cachePath(ref.slice(prefix.length))
  wx.getFileSystemManager().writeFileSync(path, data, 'base64')
  cached.set(ref, path)
  return path
}

async function encodeJpeg(src) {
  const canvas = wx.createOffscreenCanvas({ type: '2d' })
  const image = canvas.createImage()
  await new Promise((resolve, reject) => {
    image.onload = resolve
    image.onerror = reject
    image.src = src
  })
  const scale = Math.min(1, 640 / Math.max(image.width, image.height))
  canvas.width = Math.max(1, Math.round(image.width * scale))
  canvas.height = Math.max(1, Math.round(image.height * scale))
  canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height)
  const encode = quality => canvas.toDataURL('image/jpeg', quality).split(',')[1]
  let data = encode(0.68)
  if (tooLarge(data)) data = encode(0.42)
  return tooLarge(data) ? encode(0.25) : data
}

async function preparePhotoForSync(photo, remoteEnabled) {
  if (!photo) return ''
  if (/^(?:\/assets\/|collab-media:\/\/|cloud:\/\/|https:\/\/)/.test(photo) || !remoteEnabled || !api.isConfigured()) return photo
  const readCompressed = quality => new Promise((success, fail) => wx.compressImage({ src: photo, quality, compressedWidth: 640, success, fail }))
    .then(({ tempFilePath }) => wx.getFileSystemManager().readFileSync(tempFilePath, 'base64'))
    .catch(error => {
      if (!wx.createOffscreenCanvas) throw error
      return ''
    })
  try {
    let data_base64 = await readCompressed(68)
    if (tooLarge(data_base64)) data_base64 = await readCompressed(42)
    if (tooLarge(data_base64)) data_base64 = await readCompressed(25)
    if ((!data_base64.startsWith('/9j/') || tooLarge(data_base64)) && wx.createOffscreenCanvas) data_base64 = await encodeJpeg(photo)
    if (tooLarge(data_base64)) throw new Error('图片过大，请换一张较小的照片。')
    const { ref } = await api.uploadCollabMedia({ mime: 'image/jpeg', data_base64 })
    if (!isMediaRef(ref) || !ref.startsWith(prefix + 'm_')) throw new Error('服务未返回有效的照片引用。')
    try { cachePhoto(ref, data_base64) } catch (_) {}
    return ref
  } catch (error) {
    throw new Error('照片上传失败：' + (error.message || '请换一张照片后重试。'))
  }
}

async function resolveMediaRef(ref) {
  const path = getCachedPath(ref)
  if (path || !isMediaRef(ref) || !api.isConfigured()) return path
  if (!pending.has(ref)) {
    pending.set(ref, api.getCollabMedia(ref.slice(prefix.length)).then(({ data_base64 }) =>
      cachePhoto(ref, data_base64)).finally(() => pending.delete(ref)))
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
    Promise.all([...refs].map(ref => resolveMediaRef(ref).catch(() => ''))).then(paths => {
      if (paths.some(Boolean)) onResolved?.()
    })
  }
  return result
}

module.exports = { isMediaRef, matchIngredientMediaRef, getCachedPath, preparePhotoForSync, resolveMediaRef, hydratePhotoItems }
