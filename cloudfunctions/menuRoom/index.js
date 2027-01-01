const { createHash, randomBytes } = require('crypto')
const cloud = require('wx-server-sdk')

cloud.init({ env: cloud.DYNAMIC_CURRENT_ENV })
const db = cloud.database({ throwOnNotFound: false })
const collection = 'menu_rooms'
const fridgeCollection = 'menu_fridges'
const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
const maxDishes = 50
const maxRecipes = 120
const maxMembers = 30
const maxIngredients = 40
const maxFridgeItems = 80
const cookingPhases = ['prep', 'active_fry', 'parallel_cook', 'wait', 'marinate']
const nameLabels = { name: '菜单名称', fridgeName: '冰箱名称', recipesName: '拿手菜单名称' }

// Keep the same default ingredient photos as the CloudRun collaboration API.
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

const defaultFridgePhoto = name => 'collab-media://ing_' + (keywords.find(([word]) => name.includes(word))?.[1] || 'default')

function withFridgePhoto(item) {
  return { ...item, photo: item.photo || defaultFridgePhoto(item.name) }
}

class RoomError extends Error {
  constructor(code, message) {
    super(message)
    this.code = code
  }
}

function cleanText(value, maxLength, label, fallback = '') {
  if (value == null) return fallback
  if (typeof value !== 'string') throw new RoomError('INVALID_INPUT', `请填写有效的${label}。`)
  const text = value.trim()
  if (text.length > maxLength) throw new RoomError('INVALID_INPUT', `${label}最多可填 ${maxLength} 个字符。`)
  return text || fallback
}

function cleanList(value, maxLength, label) {
  if (value == null) return []
  if (!Array.isArray(value) || value.length > maxLength) {
    throw new RoomError('INVALID_INPUT', `${label}最多可填 ${maxLength} 项。`)
  }
  return value
}

function cleanNames(event) {
  return Object.fromEntries(Object.entries(nameLabels).filter(([key]) => event[key] !== undefined)
    .map(([key, label]) => [key, cleanText(event[key], 36, label)]))
}

function cleanIngredient(value) {
  const name = cleanText(value?.name, 36, '食材名')
  if (!name) throw new RoomError('INVALID_INPUT', '请补齐食材名称。')
  let amount = null
  if (value.amount != null && value.amount !== '') {
    amount = typeof value.amount === 'string' ? Number(value.amount) : value.amount
    if (!Number.isFinite(amount) || !(amount > 0 && amount <= 1000000)) {
      throw new RoomError('INVALID_INPUT', '食材用量应为大于 0 的数字，适量可留空。')
    }
  }
  return { name, amount, unit: cleanText(value.unit, 16, '食材单位') }
}

function cleanCookingStep(step) {
  const item = typeof step === 'string' ? { text: step } : (step && typeof step === 'object' ? step : {})
  const text = cleanText(item.text, 300, '做法')
  if (!text) throw new RoomError('INVALID_INPUT', '做法步骤需要填写内容。')
  const phase = cookingPhases.includes(item.phase) ? item.phase : ''
  const minutes = Number.isFinite(item.minutes) && item.minutes > 0 ? Math.min(item.minutes, 240) : 0
  const timer = Number.isFinite(item.timer) && item.timer > 0 ? Math.min(item.timer, 14400) : 0
  return { text, phase, minutes, timer }
}

function cleanPhoto(value) {
  const photo = typeof value === 'string' ? value.trim() : ''
  return photo.length <= 4096 && /^(?:collab-media:\/\/(?:m_[a-f0-9]{16,32}|ing_[a-z0-9_]{1,32})|(?:cloud:\/\/|\/assets\/|https:\/\/)\S+)$/.test(photo) ? photo : ''
}

function cleanDish(value, generateId = false) {
  const title = cleanText(value?.title, 60, '菜名')
  if (!title) throw new RoomError('INVALID_INPUT', '请填写菜名。')
  const id = value.id || (generateId ? randomBytes(16).toString('hex') : '')
  const remark = cleanText(value.remark, 300, '备注')
  const backendRecipeId = typeof value.backendRecipeId === 'string' ? value.backendRecipeId.trim().slice(0, 64) : ''
  const photo = cleanPhoto(value.photo)

  return {
    id: checkDishId(id),
    title,
    notes: cleanText(value.notes, 1500, '菜品说明'),
    ...(backendRecipeId ? { backendRecipeId } : {}),
    ...(remark ? { remark } : {}),
    ...(photo ? { photo } : {}),
    ingredients: cleanList(value.ingredients, maxIngredients, '每道菜的食材').map(cleanIngredient),
    ...(value.planned === true ? { planned: true } : {}),
    ...(value.pinned === true ? { pinned: true } : {}),
    ...(value.steps ? { steps: cleanList(value.steps, 30, '每道菜的步骤').map(cleanCookingStep) } : {})
  }
}

function checkDishId(id) {
  if (typeof id !== 'string' || !/^[a-z0-9_-]{1,64}$/i.test(id)) {
    throw new RoomError('INVALID_INPUT', '菜品编号无效，请重新打开菜品。')
  }
  return id
}

function checkCode(raw) {
  const code = typeof raw === 'string' ? raw.trim().toUpperCase() : ''
  if (!/^[A-HJ-NP-Z2-9]{8}$/.test(code)) {
    throw new RoomError('INVALID_CODE', '请输入 8 位菜单邀请码。')
  }
  return code
}

function newCode() {
  return Array.from(randomBytes(8), byte => alphabet[byte % alphabet.length]).join('')
}

function newMember(openId, rawName) {
  const name = cleanText(rawName, 24, '昵称')
  if (!name) throw new RoomError('INVALID_INPUT', '请填写你的昵称。')
  return { openId, name, id: randomBytes(16).toString('hex') }
}

function newDish(dish, member) {
  return { ...dish, authorId: member.id, authorName: member.name, version: 1 }
}

function publicPhotos(items) {
  return items.map(item => {
    if (item.photo === undefined) return item
    const photo = cleanPhoto(item.photo)
    if (photo === item.photo && photo) return item
    const next = { ...item }
    if (photo) next.photo = photo
    else delete next.photo
    return next
  })
}

const memberCanEdit = (room, member) => Boolean(member && (member.id === room.members[0].id || member.canEdit !== false))
const publicMembers = room => room.members.map(({ id, name, canEdit }, i) => ({ id, name, canEdit: i === 0 || canEdit !== false }))
const publicNames = room => ({ name: room.name, fridgeName: room.fridgeName || '', recipesName: room.recipesName || '' })

function publicRoom(room, member) {
  return {
    code: room._id,
    ...publicNames(room),
    members: publicMembers(room),
    canEdit: memberCanEdit(room, member),
    dishes: publicPhotos(room.dishes),
    recipes: publicPhotos(room.recipes || []),
    ...(room.accountMenu ? {
      accountMenu: true,
      dayMenus: Object.fromEntries(Object.entries(room.dayMenus).map(([date, dishes]) => [date, publicPhotos(dishes)]))
    } : {}),
    ownerId: room.members[0].id,
    selfId: member.id,
    revision: room.revision
  }
}

function databaseErrorText(error) {
  return [error?.code, error?.errMsg, error?.message].join(' ')
}

function accountCode(openId, attempt) {
  const digest = createHash('sha256').update(`dinner-account-v1:${openId}:${attempt}`).digest()
  return Array.from(digest.subarray(0, 8), byte => alphabet[byte % alphabet.length]).join('')
}

function validDay(value) {
  const date = typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)
    ? new Date(value + 'T00:00:00Z') : null
  return date && Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
}

function checkDay(value) {
  if (!validDay(value)) {
    throw new RoomError('INVALID_INPUT', '请选择有效的菜单日期。')
  }
  return value
}

const fridgeDates = ['expiryDate', 'productionDate']
const fridgeCategories = new Set([
  '粮油', '粮油干货', '粮油调料', '调味品', '厨房常备调料', '干货', '米面粮油',
  '蔬果生鲜', '肉禽海鲜', '蛋奶豆品', '熟食冷冻', '肉禽', '肉禽水产', '肉类', '水产', '水产海鲜',
  '肉禽蛋', '新鲜蔬菜', '蔬菜菌菇', '豆制品与菌菇', '乳品饮品', '饮品零食',
  '蔬菜', '水果', '蛋奶', '豆制品', '菌菇', '其他', '生活用品'
])

function cleanFridgeItems(input, requireDate) {
  if (!Array.isArray(input)) throw new RoomError('INVALID_INPUT', '请提供有效的冰箱食材清单。')
  if (input.length > maxFridgeItems) throw new RoomError('FRIDGE_FULL', '冰箱最多记录 80 种食材。')
  return input.map(item => {
    const ingredient = cleanIngredient(item)
    const remark = typeof item.remark === 'string' ? item.remark.trim().slice(0, 200) : ''
    const photo = cleanPhoto(item.photo)
    const entry = { ...ingredient, ...(remark ? { remark } : {}), ...(photo ? { photo } : {}) }
    const category = typeof item.category === 'string' ? item.category.trim() : ''
    if (fridgeCategories.has(category)) entry.category = category
    if (item.kind === '生活用品' || householdChemRe.test(entry.name)) {
      entry.kind = '生活用品'
      entry.category = '生活用品'
    }
    if (item.status === 'review') entry.status = 'review'
    for (const field of fridgeDates) {
      const value = item[field]
      if (value == null || value === '') continue
      if (!validDay(value) || value < '2000-01-01' || value > '2099-12-31') {
        throw new RoomError('INVALID_INPUT', '保质期日期无效，请使用 YYYY-MM-DD 格式。')
      }
      entry[field] = value
    }
    if (entry.expiryDate && ['printed', 'calculated', 'manual'].includes(item.expirySource)) {
      entry.expirySource = item.expirySource
    }
    const hasDate = item.storedDate != null && item.storedDate !== ''
    if (!requireDate && !hasDate) return entry
    return { ...entry, storedDate: checkDay(item.storedDate) }
  })
}

function isExplicitAck(raw) {
  return raw?.fromScan !== true && (raw?.status === 'ok' || raw?.status === 'verified' || raw?.status === '')
}

function mergeFridgeDates(merged, known, item, raw, editing = false) {
  if (isExplicitAck(raw)) delete merged.status
  else if (known?.status === 'review' || item.status === 'review') merged.status = 'review'
  const validSource = src => ['printed', 'calculated', 'manual'].includes(src) ? src : undefined
  const isScan = !editing && raw?.fromScan === true
  const oldProd = known?.productionDate
  const hasProd = raw.productionDate !== undefined && (!isScan || (raw.productionDate !== null && raw.productionDate !== ''))
  const newProd = hasProd ? item.productionDate : oldProd
  const oldExp = known?.expiryDate
  const hasExp = raw.expiryDate !== undefined && (!isScan || (raw.expiryDate !== null && raw.expiryDate !== ''))
  const newExp = hasExp ? item.expiryDate : oldExp
  const oldSrc = validSource(known?.expirySource)
  const hasSrc = raw.expirySource !== undefined && (!isScan || (raw.expirySource !== null && raw.expirySource !== ''))
  const newSrc = (hasSrc || hasExp) ? validSource(item.expirySource) : oldSrc
  let chosenSrc
  if (editing) {
    for (const field of fridgeDates) {
      const value = raw[field] === undefined ? known?.[field] : item[field]
      if (!value) delete merged[field]
      else merged[field] = value
    }
    const sameExp = merged.expiryDate && merged.expiryDate === known?.expiryDate
    const rawSrc = validSource(raw.expirySource)
    chosenSrc = merged.expiryDate
      ? (rawSrc || ((raw.expirySource === undefined || raw.expirySource === null) && (raw.expiryDate === undefined || sameExp) ? oldSrc : undefined))
      : undefined
  } else if (oldProd && newProd && oldProd !== newProd) {
    merged.productionDate = oldProd < newProd ? oldProd : newProd
    merged.status = 'review'
    const oldExpPresent = Boolean(oldExp)
    const newExpExplicit = hasExp
    const newExpPresent = newExpExplicit && Boolean(item.expiryDate)
    if (oldExpPresent && newExpPresent) {
      if (oldExp < newExp) { merged.expiryDate = oldExp; chosenSrc = oldSrc }
      else if (newExp < oldExp) { merged.expiryDate = newExp; chosenSrc = newSrc }
      else { merged.expiryDate = oldExp; chosenSrc = (oldSrc === 'printed' || oldSrc === 'manual') ? oldSrc : (newSrc || oldSrc) }
    } else if (oldExpPresent) {
      if (oldProd < newProd && !(newExpExplicit && !item.expiryDate)) {
        merged.expiryDate = oldExp; chosenSrc = oldSrc
      } else {
        delete merged.expiryDate
      }
    } else if (newExpPresent) {
      if (newProd < oldProd) { merged.expiryDate = newExp; chosenSrc = newSrc }
      else delete merged.expiryDate
    } else {
      delete merged.expiryDate
    }
  } else {
    if (newProd) merged.productionDate = newProd
    else delete merged.productionDate
    if (!newExp) {
      delete merged.expiryDate
    } else if (oldExp && oldExp !== newExp) {
      merged.status = 'review'
      if (oldExp < newExp) { merged.expiryDate = oldExp; chosenSrc = oldSrc }
      else { merged.expiryDate = newExp; chosenSrc = newSrc }
    } else {
      merged.expiryDate = newExp
      chosenSrc = (oldExp === newExp && (oldSrc === 'printed' || oldSrc === 'manual')) ? oldSrc : (newSrc || oldSrc)
    }
  }
  if (merged.expiryDate && chosenSrc) merged.expirySource = chosenSrc
  else delete merged.expirySource
  return merged
}

const householdChemRawRe = /漂白[剂水粉液]?|次氯酸[钠钙]?|过氧化氢|双氧水|高锰酸钾|甲醛|福尔马林|戊二醛|硼砂|硼酸|花露水|风油精|清凉油|万金油|氯仿|苯酚|石炭酸|正己烷|白电油|来苏[尔水]?|滴露|威露士|松香水|天那水|洗甲水|卸甲水|染发[剂膏]|烫发[水药]|指甲油|鞋油|酒精|乙醇|甲醇|(?:乙|丙|丁|甲)二醇|工业用?(?:盐|碱|醋酸|酒精)|过氧乙酸|甲苯|二甲苯|碘伏|碘酒|碘酊|水银|汞|铅[粉白]|重金属|[红紫]药水|药[水膏片]|滴眼液|眼药水|胶囊|消炎药|感冒药|止痛药|退烧药|安眠药|处方药|外用药|西药|丙酮|香蕉水|松节油|汽油|柴油|煤油|机油|润滑油|刹车油|蓄电池液|防冻液|玻璃水|雨刮水|冷却液|电解液|齿轮油|液压油|打火机油|固体酒精|显影液|定影液|融雪剂|生石灰|水泥|腻子|消毒[剂水粉液]?|84消毒|洁厕|清洁[剂液粉]?|清洗[剂液粉水喷膏]|清除[剂液粉水]|去污[剂液粉]?|去渍霸|油污净|油烟净|威猛先生|疏通[剂液粉水]|油烟机清洗|马桶清洁|(?:油烟|油污|重油|水垢|茶垢|尿垢|铁锈|霉菌|霉斑|胶渍|污渍|灶具|抽油烟机|油烟机|厨房|卫生间|浴室|马桶|洁厕|玻璃|地板|瓷砖|不锈钢|皮具|衣物|洗衣机|空调|冰箱|管道|下水道|锅底|烤箱|地毯)(?:清洁|清洗|清除|疏通|除垢|去污|去油|去渍|除锈|除胶|除霉|漂白|净)[剂液粉水喷膏露灵精]?|洗涤[剂液粉]?|洗洁[精液]?|洗衣[液粉皂凝珠]|洗碗[液粉块凝珠]?|肥皂|香皂|洗发[水露乳膏精]|沐浴[露乳液油]|洗手液|护发素|牙膏|牙粉|漱口[水液]|洗面[奶乳]|洁面[乳膏露慕斯]|卸妆[水油乳膏]|防晒[霜乳喷]|护手霜|身体乳|面霜|乳液|精华液|爽肤水|化妆水|润肤[露乳霜]|粉底[液霜]|口红|唇膏|香水|发胶|发蜡|柔顺剂|通渠|管道疏通|管道通|烧碱|火碱|苛性[钠钾]|氢氧(?:化钠|化钾|化钙|化钡)|硫酸铜?|盐酸|硝酸|氢氟酸|草酸|氨水|亚硝酸钠|氯化钡|重铬酸|(?:除|去|清)(?:锈|胶|垢|霉|臭|味|油|渍|漆|蜡|霜|冰|静电|甲醛|异味)[剂液粉水喷膏]|除[锈胶垢霉]|脱漆[剂水]?|稀释[剂水]|固化剂|硬化剂|万能胶|玻璃胶|502胶|强力胶|防锈[剂油喷]|驱蚊[液水喷膏贴环]|电蚊香|蚊香|(?:杀|灭|除|驱|诱杀|毒杀)(?:[虫鼠蟑蚊蚁蝇螨草藻霉垢臭虱蜱蚤蚜蛆蜗蛞蝓蠹蛾蝶蜂]|菌[剂液粉水喷])|(?:抑|抗)菌[剂液粉水喷]|防(?:[虫蚊蟑鼠蚁蝇螨霉蛀虱蜱蚤][剂液粉水喷膏贴片包丸盒]?|潮剂|冻液|腐[剂液粉])|(?:蟑螂|蚊虫?|蚊子|苍蝇|蚂蚁|老鼠|耗子|鼠类?|害虫|飞虫|爬虫|跳蚤|臭虫|螨虫|白蚁|虱子?|蜱虫?|蚜虫?).{0,3}(?:杀|灭|除|驱|防|毒|诱|饵|药|剂|液|粉|水|喷|雾|贴|屋|香|膏|胶|片|丸|盒)|(?:诱|毒|胶|灭|杀|驱|防)饵剂?|气雾剂|驱避剂|喷雾|敌鼠(?:钠盐)?|溴鼠灵|灭害灵|甲拌磷|[杀灭]鼠[剂灵迷醚药]|鼠药|氯氰菊酯|菊酯|溴敌隆|敌敌畏|敌百虫|百草枯|草甘膦|敌草快|草铵膦|乐果|毒死蜱|吡虫啉|阿维菌素|氰化|砒霜|毒鼠强|农药|毒药|剧毒|化学[品剂]|油漆|涂料|胶水|粘合剂|电池|化肥|尿素|樟脑|卫生球|干燥剂|除湿[剂盒袋]?|空气清新|护肤|化妆品|面膜|药品/
const householdChemRe = { test: s => Boolean(s && householdChemRawRe.test(String(s).replace(/[\s\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufe00-\ufe0f\ufeff]+/g, ''))) }
const pastRelW = '(?:昨天|昨日|前天|前日)(?:早上|上午|中午|下午|傍晚|晚上|夜里|凌晨)?|昨晚|昨夜|前晚|前夜|刚才|刚刚|(?:上周|上星期|上个星期|上礼拜|上个礼拜)[一二三四五六日天]?|上个月(?:\\d{1,2}[日号]?)?|上月|去年|[一二两三四五六七八九十\\d]+\\s*(?:个)?\\s*(?:天|日|周|星期|礼拜|月|年)\\s*(?:以|之)?前|前\\s*[一二两三四五六七八九十\\d]+\\s*(?:个)?\\s*(?:天|日|周|星期|礼拜|月)'
const pastRelExp = `(?:${pastRelW})\\s*(?:就|已|已经)?(?:到期|过了期|过期|超期|过了?保质期)|(?:保质期|有效期|到期(?:日?期?|时间)?|赏味期限?|最佳食用期?)\\s*(?:全都|全部|都|均|全|也|只|仅)?\\s*(?:[:：]\\s*(?:截[止至](?:到|至)?|至|到|为|是)?|(?:截[止至](?:到|至)?|至|到|为|是)\\s*[:：]?)\\s*(?:${pastRelW})(?:\\s*(?:就|已|已经)?(?:到期|过期|过了期|超期))?`
const durExp = '(?:到期|超期|过期)(?:已经|已|都|了){0,2}\\s*(?:快|将近|近|约|大约|差不多|超过|超|多达|足足|整整)?\\s*[一二两三四五六七八九十半几\\d]+\\s*(?:天|日|周|星期|礼拜|个月|月|年|小时)(?:多|了)?'
const spE = `(?:已|已经)?过了?保质期|超出?保质期|超过?(?:了)?保质期|保质期(?:全都?|全部|都|均|全|也)?(?:已|已经|早就|早)?过(?:了|期)?|${durExp}|(?:已|已经)?过了期|(?:已|已经)?过期|(?:已|已经)?超期|已(?:经)?到期|${pastRelExp}`
const spB = '(?:已|已经)?(?:变质|发霉|长霉|腐烂|发臭|臭味|腥臭|发酸|变酸|发馊|变馊|馊味|酸臭|酸馊|长毛|腐败|坏(?:掉)?了|坏掉|异味|变味|涨袋|胀袋|鼓包|鼓袋|涨包|胀包|涨瓶|胀瓶|结块)'
const spW = '过了?保质期|超出?保质期|超过?(?:了)?保质期|保质期(?:全都?|全部|都|均|全|也)?(?:已|已经|早就|早)?过(?:了|期)?|过了期|过期|到期|超期'
const spoiledMaskRe = new RegExp(`(?:未|没|没有|还没|尚未|不|无|并非|不是|绝不)(?:有|出现|发生|算|会|已|已经)?(?:${spW}|变质|发霉|长霉|腐烂|发臭|臭味|发酸|变酸|发馊|变馊|馊味|酸臭|酸馊|长毛|腐败|坏(?:掉)?了?|异味|变味|涨袋|胀袋|鼓包|鼓袋|涨包|胀包|涨瓶|胀瓶|结块)|(?:明天|明日|明晚|后天|后日|大后天|下周|下星期|下个星期|下礼拜|下个礼拜|下个月|下月|月底|年底|即将|快要|将要|就要|马上|临近)(?:才|就|会|要)?(?:${spW})|(?:还有|再过|过)[一二两三四五六七八九十\\d]+[天周月](?:才|就|会|要)?(?:${spW})|[一二两三四五六七八九十\\d]+(?:天|周|星期|礼拜|个月|月)(?:后|之后|以后|内)(?:才|就|会|要)?(?:${spW})|快要?(?:${spW})`, 'g')
const calExpRe = new RegExp(`(?:(?:全都|全部|都|均|全|也)?(?:已于|于|在|是|为))?\\s*(\\d{4})\\s*[-/.年]\\s*(\\d{1,2})\\s*[-/.月]\\s*(\\d{1,2})\\s*[日号]?\\s*(?:才|就|会|要|已|已经)?(?:${spW})`, 'g')
const calUntilRe = /(?:保质期|有效期|到期(?:日?期?|时间)?|赏味期限?|最佳食用期?)\s*(?:全都|全部|都|均|全|也|只|仅|同样|统一|一起)?\s*[:：]?\s*(?:全都|全部|都|均|全|也|只|仅)?(?:截止(?:到|至)?|截至(?:到|至)?|至|到|为|是)?\s*[:：]?\s*(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*[日号]?/g
const mdExpRe = new RegExp(`(^|[^\\d年])(?:全都|全部|都|均|全|也)?(已于|于|在|是|为)?\\s*(\\d{1,2})\\s*月\\s*(\\d{1,2})\\s*[日号]?\\s*(?:才|就|已|已经)?(?:${spW})`, 'g')
const mdUntilRe = /(?:保质期|有效期|到期(?:日?期?|时间)?|赏味期限?|最佳食用期?)\s*(?:全都|全部|都|均|全|也|只|仅|同样|统一|一起)?\s*[:：]?\s*(?:全都|全部|都|均|全|也|只|仅)?(?:截止(?:到|至)?|截至(?:到|至)?|至|到|为|是)?\s*[:：]?\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?/g
const anyCalDateRe = /(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*[日号]?/g
const monthDayRe = /(?:^|[^\d])(\d{1,2})\s*月\s*(\d{1,2})(?:\s*[日号]|(?!\d))|(?:^|[^\d/.-])(\d{1,2})[/.-](\d{1,2})(?![\d/.-克斤两升毫盒瓶袋包份个枚只条根把棵颗片块罐碗杯听支gGkKmMlL%元])/g
const cnToday = () => new Date(Date.now() + 28800000).toISOString().slice(0, 10)
const evalMdDate = (mo, da, t, raw, past) => {
  if (past) return '已过期'
  const y = Number(t.slice(0, 4)), p2 = n => String(n).padStart(2, '0')
  let iso = `${y}-${p2(mo)}-${p2(da)}`
  if (!validDay(iso)) return raw
  let d = (Date.parse(t) - Date.parse(iso)) / 86400000
  if (d < -180) { iso = `${y - 1}-${p2(mo)}-${p2(da)}`; if (validDay(iso)) d = (Date.parse(t) - Date.parse(iso)) / 86400000 }
  return d >= 1 && d <= 180 ? '已过期' : ''
}
const hasCalExpiryPhrase = s => {
  const r = String(s || '')
  calExpRe.lastIndex = calUntilRe.lastIndex = mdExpRe.lastIndex = mdUntilRe.lastIndex = 0
  return Boolean(r && (calExpRe.test(r) || calUntilRe.test(r) || mdExpRe.test(r) || mdUntilRe.test(r)))
}
const spoiledCoreRe = new RegExp(`${spE}|${spB}|馊了|快坏|不可食用|不能吃|不能喝|别吃|别喝`)
const spoiledRemarkRe = {
  test: (s, today) => {
    if (!s) return false
    const t = validDay(today) ? today : cnToday()
    const ev = (m, y, mo, d) => {
      const iso = `${y}-${String(mo).padStart(2, '0')}-${String(d).padStart(2, '0')}`
      return validDay(iso) ? (iso >= t ? '' : '已过期') : m
    }
    const masked = String(s).replace(spoiledMaskRe, '').replace(calExpRe, ev).replace(calUntilRe, ev)
      .replace(mdExpRe, (m, pre, p, mo, da) => pre + evalMdDate(Number(mo), Number(da), t, m.slice(pre.length), p === '已于'))
      .replace(mdUntilRe, (m, mo, da) => evalMdDate(Number(mo), Number(da), t, m, false))
    return spoiledCoreRe.test(masked)
  }
}
const safeWarnRemRe = /请勿|切勿|严禁|禁止|不能|不可|不宜|不得|千万别|建议丢弃|请丢弃|请扔掉|建议扔掉|(?:不要|别)(?:再)?(?:使用|用|食用|饮用|拿来|做|吃(?!冷的|凉的|冰的|生的)|喝(?!冷的|凉的|冰的|生的))/
const negDiscardRemRe = /(?:别|不要|不用|不必|无需).{0,5}(?:扔|丢|倒掉|倒了|浪费)/
const unsafeAdviceRemRe = /(?:煮沸|煮开|烧开|加热|热一下|热透|煮熟|蒸熟|炒熟|烤熟|复热|高温).{0,14}(?:试喝|试吃|品尝|喝|吃|尝|抿|舔|食用|饮用|使用|用|没问题|没事|安全|放心)|(?:可以|还能|照样|照常|继续|直接|不妨|试着|建议|推荐|能|先|再|(?:放心|安心)大胆地?|放心地?|安心地?|大胆地?|尽管|趁热|马上|立刻|安全地?|仍可|依然可|还可|尽快|趁早|赶紧|抓紧|早点|干脆)(?:慢慢地?|少量|少许|小口|稍微|少|直接地?|先|再|还是|照旧|放心地?|安心地?|大胆地?|尽管|趁热|马上|立刻|把它|将它|拿它|用它){0,2}(?:试喝|试吃|品尝|尝尝|尝一尝|喝喝|吃吃|喝|吃|尝|抿|舔|食用|饮用|使用)|照[喝吃]不误|(?:可以|能|能够|建议|推荐|拿去|拿来|直接|留着|请|赶紧|尽快|赶快|抓紧|还是|照样|继续|放心|安心)?(?:继续|放心|安心|大胆|直接|照常|先|再)?(?:继续|放心|安心|大胆|直接)?(?:给|让)[^，,。；;！？!\n]{0,6}(?:试喝|试吃|品尝|喝|吃|尝|饮用|食用|做|制作|烘焙|烤|熬|煮|炖|蒸|炒|煎|炸|凉拌|拌|冲|泡|调|喂|当(?:[早午晚夜]?[餐饭宵]|点心|零食|饮料|饮品))(?:掉|完|了|吧|呀|啊|即可)?|(?:可以|能|能够|建议|推荐|不妨|试着|直接|放心|安心)?(?:兑水|加水|稀释|冲水|配水|加糖|加蜂蜜)(?:试喝|试吃|喝|吃|饮用|食用)(?:掉|完|了|吧|即可)?|请(?:尽快|赶紧|趁早|直接|放心|安心)?(?:试喝|试吃|品尝|喝|吃|尝|饮用|食用)(?:掉|完|了|下去)?|直接(?:饮用|食用|喝|吃)(?:即可|就行|就好|也行|没问题|吧)?|(?:把|将|用|拿)[^。；;！？!\n]{1,20}(?:试喝|试吃|品尝|喝|吃|尝|抿|舔|饮用|食用|消耗|[倒加放淋拌冲兑混揉调铺涂刷抹撒洒][入进到在](?!下水道|垃圾|水槽|马桶)|做成|和面|发面|调面?糊|拌[馅面]|混合|搅拌|打匀)(?:掉|完|了|下去|吧|呀|啊|哦|嘛|啦)?|(?:都|也|完全|绝对|基本|一般|其实){0,2}不影响(?:正常)?(?:饮用|食用|吃|喝|品尝|使用|口感|安全|健康)|(?:仍然|依然|还是|仍|照样|照常)?(?:适合|适宜)(?:正常)?(?:饮用|食用|喝|吃|使用)|(?:可以|还能|能|可|照样|照常|继续|直接|建议|推荐|不妨|试着|拿来|拿去|用来|用去|用于|留着|留来|用它|拿它|把它|将它)(?:直接|先|再|拿来|拿去|用来|用去|用于|留着|留来|用它|拿它|把它|将它|来|去){0,3}(?:做|制作|烘焙|烤|熬|煮|炖|蒸|炒|煎|炸|凉拌|拌|冲|泡|调)|(?:做|制作|烘焙|烤|熬|煮|炖|蒸|炒|煎|炸|凉拌|拌|冲|泡|调)(?:成)?[^，,。；;！？!\n]{1,10}(?:吧|就行|就好|也行|也好|没问题|没事|可以)|(?:^|\s)(?:建议|推荐|不妨|试着|先|再|(?:放心|安心)大胆地?|放心地?|安心地?|大胆地?|尽管|趁热|马上|立刻|直接地?|就|也|还是|把它|将它|拿它|用它|趁早|赶紧|抓紧|尽快|早点|干脆)?(?:慢慢地?|少量|少许|小口|稍微|少|直接地?|先|再|放心地?|安心地?|大胆地?|尽管|趁热|马上|立刻|把它|将它|拿它|用它){0,2}(?:试喝|试吃|品尝|尝尝|尝一尝|喝喝|吃吃|(?:喝|吃|尝|抿|舔|饮用|食用)(?:(?:了|掉|完|下去)?(?:它|它们|这[盒袋瓶杯碗份个块片条只罐]|那[盒袋瓶杯碗份个块片条只罐])?(?:吧|呀|啊|哦|嘛|啦)|掉|完|下去|一点点?|点|少许|少量|一下|一[喝吃尝抿舔]|(?:[一二两三四五半几\d]+)?(?:小|大)?(?:口|杯|盒|碗|勺|片|块|个|半)))|(?:建议|推荐|不妨|试着|先|再)?(?:小口|少量|少|慢慢|先|再)?(?:试喝|试吃|品尝|喝|吃|尝|抿|舔|饮用|食用|使用)(?:了|过|掉|完|下去|一点点?|点|少许|少量|一下|一[喝吃尝抿舔]|(?:[一二两三四五半几\d]+)?(?:小|大)?(?:口|杯|盒|碗|勺|片|块|个|半))?(?:都|也|一般|通常|应该|其实|基本|完全|绝对){0,2}(?:试试看|试试|试一下|试一试|看看|看一下|看一看|尝尝|尝一下|没(?:有)?(?:任何|一点|什么|啥|太大|多大|大)?(?:事|问题|大碍|毛病|危害|风险|影响|坏处|关系)|不要紧|不打紧|都没事|也没事|没问题|没事|没关系|无大碍|安全|放心|不影响|无妨|不会(?:坏|有(?:任何|什么|啥)?(?:事|问题)|拉肚子|坏肚子|中毒|生病))|(?:(?:闻起来|看起来|尝起来|听起来|摸起来|看上去|闻上去|尝上去|闻着|看着|尝着|觉得|如果|要是|只要).{0,8})?(?:没问题|没事|没(?:有)?异味|没(?:有)?变味|没(?:有)?坏|没(?:有)?结块|正常|好的)[\s，,]{0,4}(?:就|都|也|仍|还)?(?:可以|能|直接|放心|安心)?(?:试喝|试吃|品尝|喝|吃|尝|用|食用|饮用)/
const isUnsafeRemClause = c => Boolean(c && (negDiscardRemRe.test(c) || (!safeWarnRemRe.test(c) && unsafeAdviceRemRe.test(c))))
const advRemSplitRe = /[；;，,]+|(?:但是|但|不过(?!敏)|可是|然而|却|只是)/
const perishableNonMeatRe = /蟹味菇|海鲜菇|素[鸡鸭鹅牛猪羊鱼虾蟹]肉?|素(?:火腿|香肠|腊肠|培根|排骨|肉)|鸡腿菇|鸡枞菌|牛肝菌|羊肚菌|猴头菇|杏鲍菇|茶树菇|鹿茸菇|鸡毛菜|鱼腥草|鱼香(?=茄子|鸡蛋|豆腐|杏鲍菇|汁|酱)|贝贝南瓜|牛油果|牛心包菜|鸭梨|鸭屎香|蒸鱼豉油|果肉|椰肉|肉桂|肉蔻|多肉|肉苁蓉|(?:龙眼|桂圆|荔枝|红枣|枣|桃|杏|瓜|蒜|核桃|栗子|板栗|莲子|椰子|榴莲|芒果|柚子|橘子|橙子|山楂|仙人掌)肉|羊栖菜|羊角[蜜椒豆]|牛角[包椒]|牛蒡/g
const perishableMeatRe = /猪|五花|培根|火腿|香肠|腊肠|烤肠|热狗|贡丸|鱼丸|和牛|牛腩|牛肋条|牛里脊|牛柳|牛腱|牛排|肥牛|牛肚|牛百叶|牛筋|牛尾|牛仔骨|牛舌|牛胸|牛蛙|牛骨|牛蹄|牛杂|牛板筋|牛肝|牛心|牛肺|牛腰|牛脑|羊|鸡(?!蛋|精|粉|毛菜)|鸭(?!蛋)|鹅(?!蛋)|琵琶腿|凤爪|排骨|小排|仔排|肋排|大骨|筒骨|棒骨|肉|里脊|毛肚|肥肠|大肠|腰花|鱼(?!露)|虾|蟹|蛤|蚬|扇贝|鲜贝|青口|海虹|贻贝|带子|象拔蚌|生蚝|牡蛎|花甲|白贝|花贝|海鲜(?!菇)|鱿|乌贼|花枝|笔管|鳝|鳗|泥鳅|田鸡|蛙腿|鲍鱼|海参|海胆|墨鱼|章鱼|八爪鱼|花螺|海螺|田螺|香螺|钉螺|东风螺|螺肉|蛏/
const perishableFreshRe = /牛奶|鲜奶|纯奶|酸奶|奶油|黄油|牛油(?!果)|芝士|奶酪|干酪|奶皮|奶豆腐|牛乳|巴氏|(?:脱脂|低脂|全脂|高钙|常温|灭菌|有机|儿童|早餐|舒化|水牛|牦牛|羊|马|骆驼|驼|鲜|纯|生|酸|风味|调制|发酵|复原)(?:牛)?[奶乳]|豆腐|冻豆腐|豆干|香干|豆皮|豆花|千张|百叶|腐竹|豆芽|豆浆|素[鸡鸭鹅牛猪羊鱼虾蟹]肉?|素(?:火腿|香肠|腊肠|培根|排骨|肉)|菜|菇|蘑|菌|笋|瓜|椒|茄|番茄|西红柿|土豆|马铃薯|洋芋|红薯|地瓜|紫薯|番薯|甘薯|山药|萝卜|葱|姜|蒜|芹|韭|藕|芋|西兰花|西蓝花|花椰菜|甘蓝|芥蓝|茭白|秋葵|茼蒿|苦菊|香椿|花椒芽|花生芽|扁豆|四季豆|荷兰豆|甜豆|毛豆|豌豆|豆角|豆苗|木耳|银耳|百合|海带|玉米|魔芋|荸荠|马蹄|牛蒡|羊栖菜|羊角豆|芦笋|鱼腥草|莓|果|梨|桃|杏|李|蕉|橙|橘|桔|柚|葡|提|芒|西瓜|猕猴桃|车厘子|樱桃|石榴|菠萝|凤梨|榴莲|荔枝|龙眼|杨梅|枇杷|柿子|冬枣|青枣|鲜枣|柠檬|青柠|金桔|山楂|山竹|芭乐|椰青|椰肉|羊角蜜|果肉|熟食|卤|凉拌|沙拉|剩菜|剩饭|干锅|干煸|干炒|奶茶|果汁|西瓜汁|橙汁|柠檬茶|西米露|饺|馄饨|包子|馒头|面包|吐司|蛋糕|牛角包|可颂|贝果|法棍|三明治|锅盔|肉桂卷|蛋挞|泡芙|布丁|蛋|鲜面|手擀面|碱水面|湿面|鲜米粉|湿米粉|米线|河粉|年糕/
const hydratedOrCookedRe = /泡(?!(?:椒|菜|蒜|姜|萝卜|笋|豇豆|面|打粉))|(?:已|已经|(?:用|以|拿)?(?:清|凉|冷|温|热|开)?水\s*)?浸(?:入|在|于)?(?:(?:清|凉|冷|温|热|开)?水(?:里[头边面]?|中|内)?)?\s*(?:泡|发|过|了|软|着|在|水|一整夜|整夜|一夜|一周|通宵|过夜|隔夜|[\d一二两三四五六七八九十半几整]+\s*(?:个)?(?:周|星期|礼拜|夜|宿|晚|天|日|小时|分钟|分|会儿))|(?:清|凉|冷|温|热|开)水\s*浸|(?:在|放(?:在|入|进)?|养在|存(?:在|放于)?|置于)(?:清|凉|冷|温|热|开)?水(?:里[头边面]?|中|内)|(?:^|[，,、；;。！？!（(\s])(?:清|凉|冷|温|热|开)?水(?:里[头边面]?|中|内)(?=$|[，,、；;。！？!）)\s])|(?:清|凉|冷|温|热|开)?水(?:里[头边面]?|中|内)\s*(?:已经?|一直|持续|连续|整整|足足)?\s*(?:放|泡|浸|养|存|搁|留|待|呆|静置|[\d一二两三四五六七八九十半几]+\s*(?:天|日|周|星期|礼拜|小时|夜|晚)|一周)|(?:加|兑|添|倒)(?:清|凉|冷|温|热|开)?水后?\s*(?:放|泡|浸|养|存|发|静置)|泡水|过水|焯水|飞水|冲(?:泡|好|调|开|过|了|的|饮|完)|调好|发(?:好|过|了|透|软|完)|水发|水煮|焯|汆|涮|凉拌(?!酱油|汁|料|醋|酱)|沙拉(?!酱)|白灼(?!汁)|红烧(?!酱油|汁|料|酱)|清蒸(?!酱油|豉油|汁)|清炒|爆炒|小炒|干煸|干锅|手撕|卤味|卤菜|烹饪|烹制|烹调|做熟|弄熟|熟透|(?:已|已经|刚|现)(?:煮|焯|汆|涮|烧|炖|煲|蒸|炒|煎|烤|炸|焖|烩|焗|卤|拌|烫|泡|发|浸|熟|做|弄)|(?:煮|烧|炖|煲|蒸|炒|煎|烤|炸|焖|烩|焗|卤|拌|烫)(?:熟|好|开|软|透|过|了|的|完|至)|(?:^|[（(已半全做弄烧煮炖蒸炒煎烤炸烫焖卤\s]|已经)熟(?!油|芝麻|花生|核桃|杏仁|瓜子|腰果|坚果|地黄|普|茶)|熟食|熟的|喝剩|吃剩|剩菜|剩饭|隔夜|自制|现做/
const hydratedLongRe = /(?:泡|浸|放|存|养|搁|留|待|呆|静置|水(?:里[头边面]?|中|内))[^，,。；;！？!\n]{0,6}(?:一整夜|整夜|一夜|过夜|隔夜|通宵|一周|一个?(?:星期|礼拜)|好几天|几天|[二两三四五六七八九十2-9]\s*个?(?:[天日周晚夜宿]|星期|礼拜)|[1-9]\d+\s*[天日周]|(?:2[4-9]|[3-9]\d|二十[四五六七八九]|[三四五六七八九]十)\s*小时)/
function applyPersistedSpoilageGuard(entry) {
  if (!entry || typeof entry !== 'object') return entry
  if (typeof entry.name === 'string' && householdChemRe.test(entry.name)) {
    entry.kind = '生活用品'
    entry.category = '生活用品'
  }
  const t = cnToday()
  const expPast = Boolean(entry.expiryDate && entry.expiryDate < t)
  const rem = typeof entry.remark === 'string' ? entry.remark.trim() : ''
  const remSpoiled = spoiledRemarkRe.test(rem, t) || spoiledRemarkRe.test(entry.name, t)
  const storedAge = entry.storedDate && validDay(entry.storedDate) ? (Date.parse(t) - Date.parse(entry.storedDate)) / 86400000 : null
  const isMeat = Boolean(entry.name && perishableMeatRe.test(String(entry.name).replace(perishableNonMeatRe, '')))
  const hydratedStale = Boolean(
    (hydratedOrCookedRe.test(rem) || hydratedOrCookedRe.test(String(entry.name || ''))) &&
    ((rem && (hydratedLongRe.test(rem) || hasStaleOrFailedRemark(rem, t))) || (storedAge !== null && storedAge >= (isMeat ? 3 : 5)))
  )
  if (expPast || remSpoiled || hydratedStale) entry.status = 'review'
  if (rem && (expPast || remSpoiled || hydratedStale || entry.status === 'review')) {
    const sents = rem.split(/[。！？!\n]+/).map(s => s.trim()).filter(Boolean)
    const hasUnsafe = sents.some(s => isUnsafeRemClause(s) || s.split(advRemSplitRe).some(p => isUnsafeRemClause(p.trim())))
    if (hasUnsafe) {
      const safeParts = []
      for (const s of sents) {
        const subs = s.split(advRemSplitRe).map(p => p.trim()).filter(Boolean)
        if (!isUnsafeRemClause(s) && !subs.some(isUnsafeRemClause)) { safeParts.push(s); continue }
        const kept = subs.filter(p => !isUnsafeRemClause(p))
        if (kept.length < subs.length) safeParts.push(...kept)
      }
      const safe = safeParts.join('；')
      entry.remark = safe && spoiledRemarkRe.test(safe, t) && !isUnsafeRemClause(safe)
        ? (safe.includes('请勿直接食用') ? safe : `${safe}（需复核，请勿直接食用）`).slice(0, 100)
        : '保质期已过（需复核，请勿直接食用）'
    }
  }
  return entry
}
const alwaysCondimentRe = /(?:酱油|蚝油|豉油|香油|麻油|辣油|辣椒油|花椒油|藤椒油|葱油|蒜油|红油|食用油|花生油|菜籽油|大豆油|玉米油|橄榄油|调和油|色拉油|核桃油|亚麻籽油|芝麻油|料酒|米酒|醋|味精|鸡精|鱼露|鲜露|调味露|松露油|酱|膏|糖|罐头|淀粉|奶粉|奶精|炼乳|豆浆粉|奶茶粉|酸奶粉|咖啡粉|可可粉|布丁粉)$|(?:胡椒|辣椒|孜然|花椒|五香|十三香|海椒|烤肉|蘸料|烧烤|拌料|调味)(?:面|粉|粒)$/
const freshOverrideRe = /新鲜|鲜湿|自制|现做|现榨|鲜榨|现磨|现煮|现炖|现拌|熟食|湿(?=(?:米粉|河粉|米线|面|粉))|鲜(?!(?:酱油|味|精|粉|露|汁|酱|香))|炒(?!(?:花生|瓜子|芝麻|葵花|南瓜子|核桃|栗子|板栗|松子|腰果|杏仁|坚果|蚕豆|黄豆|黑豆|绿豆|红豆|米$|茶|菜油))|炖|煲|焖|烩|焗|蒸(?!(?:鱼豉油))|卤(?!(?:料|包|汁))|拌(?!(?:料|酱))|凉拌|干锅|干煸|干炒|清炒|爆炒|小炒|红烧|清蒸|白灼|手撕|沙拉|色拉|卤味|卤菜|米饭|白饭|杂粮饭|糙米饭|糯米饭|饭团|寿司|凉皮|米皮|凉粉|盖饭|炒饭|拌饭|焖饭|炒面|拌面|汤面|炒粉|拌粉|汤粉|(?:汤|粥|羹)$|馅|鸡蛋|鸭蛋|鹅蛋|鹌鹑蛋|蛋液|蛋黄|蛋白|鲜肉|肉末|肉馅|豆腐|豆干|豆皮|鲜虾|虾仁|牛奶|鲜奶|纯奶|酸奶|优酪乳|优格|奶酪|芝士|干酪|奶油|黄油|牛油(?!果)|牛乳|巴氏|酸乳|调制乳|发酵乳|豆浆|奶茶|果汁|西瓜汁|橙汁|柠檬茶|西米露|杨枝甘露|银耳露|双皮奶|布丁|蛋糕|面包|吐司|三明治|饺子|水饺|馄饨|包子|馒头/
const driedOrCondimentRe = /^(?:干(?!(?:锅|煸|炒|烧|炸|煎|拌|蒸|捞|酪))|冻干|风干|晒干|脱水|腌|腊|酱|盐渍|糖渍|油浸)|(?:菜|萝卜|笋|果|莓|桃|杏|梨|枣|梅|芒|葡|蕉|瓜|姜|蒜|葱)干$|(?:面|米|薯|豆|藕|奶|椒|蒜|姜|葱|果|蛋|菜|菇|菌|芋|麦|淀|生)粉$|(?:酱|醋|精|鱼露|鲜露|调味露|膏|糖|脯|脆|仁|籽|罐头)$|(?:照烧|捞|黑椒|烧烤|卤|鲍|鸡|酸汤|蘸|调味|姜|蒜|葱|蚝)汁$|(?:绿茶|红茶|乌龙茶|普洱茶|花茶|茉莉花茶|铁观音|龙井茶?|白茶|黑茶|黄茶|茶叶|茶包)$|花椒(?!芽|叶|苗)|胡椒|麻椒|藤椒|八角|桂皮|香叶|小茴香|草果|罗汉果|白果|坚果|腰果|开心果|碧根果|夏威夷果|花生(?!芽|苗)|核桃(?!肉)|陈皮|红枣|枸杞|银耳|木耳|腐竹|黄花菜|梅干菜|发菜|紫菜|海带|裙带菜|榨菜|咸菜|酸菜|泡菜|冬菜|雪菜|橄榄菜|(?:宜宾|碎米|腌|咸|酱)芽菜|^芽菜$|豆豉|腐乳|炼乳|奶粉|奶精/
const freshRestockRemarkRe = /(?:(?:今天|今日|刚刚|刚|现|已|已经|重新)?(?:新买|新购|刚买|刚购|重买|重新买|换新|今天买|今天购|刚到货|新添)|(?:今天|今日|刚刚|刚|已|已经)补货|旧.{0,6}(?:已扔|扔了|丢了|倒了|用完|吃完|喝完))/
const negOrFutureRestockRe = /不|没|未|非|别|勿|无|否|败|缺|忘|取消|明天|明日|明晚|后天|后日|下周|下星期|下个星期|下礼拜|下个礼拜|下月|下个月|周末|改天|回头|过[一二两三四五六七八九十\d]+(?:天|周|星期|礼拜|个月|月)|打算|计划|准备|提醒|想要|需要|记得|待|即将|快要|将要|拟|暂|再补|再买|是否/
const failedRestockRe = /(?:没|未|没有|未能|没能|买不|补不|抢不)(?:来得及(?:买|购|补|去)?|买到?|购|补|拿|送[到来]?|到货|抢到|成功|成|去|找|见|货|库存|现货|着|到)|来不及(?:买|购|补|去)|漏买|还在路上|在路上|(?:让|被)(?:别人|人家|他人)?(?:买|抢)(?:走|光|完|空)|(?:老板|店员|店家|商家|超市|店里)说[^，,。；;！？!\n]{0,6}没(?:有|货|了)?|(?:没有|无|缺|断)(?:货|存货|库存|现货|供应)|(?:店里|超市|市场|菜场|商家|柜台|货架|家里)(?:都|也)?(?:没|没有|无)|一[盒瓶袋包斤个份颗只罐桶条块]?[^，,。；;！？!\n]{0,6}(?:都|也)?(?:没|没有|无)(?!过期|变质|坏|异味|问题|事)|(?:缺货|断货|没货|没有货|无货|(?:售|卖|抢)[完光空尽罄]|(?:卖|售|抢)没了?|抢购一空|一扫而空|空空如也|买[光完空]|脱销|沽清|估清|断供|下架|失败|未成功|不成功|取消|退货|退款|忘了|忘记|买不到|没抢到|没买着|买不着|扑空|空手(?:而归)?|两手空空|关门|没开|白跑)/
const advFailRestockRe = /(?:但是|但|可是|不过(?!敏)|然而|却|结果|可惜|无奈|只是)[^，,。；;！？!\n]{0,16}(?:没有|没(?!过期|变质|坏|异味|问题|事|毛病)|未|无(?!异味|变质|问题)|缺|买不|补不|抢不|来不及|漏买|在路上|空手|两手空空|(?:售|卖|抢)[完光空尽罄]|(?:卖|售|抢)没了?|抢购一空|脱销|沽清|估清|取消|失败|忘|扑空|关门|白跑)/
const staleAgeRemarkRe = /已放|放了|囤了|存了|(?:上周|上星期|上个星期|上礼拜|上个礼拜)[一二三四五六日天]?|上个月|上月|去年|前年|昨天|昨日|昨晚|昨夜|前天|前日|前晚|前夜|前些天|前些日子|前一阵子?|前阵子|前段时间|早些天|早些时候|好?几(?:多|来)?(?:个)?(?:天|日|周|星期|礼拜|月|年)(?:多|来|余|半)?(?:以|之)?前|半个?多?月(?:以|之)?前|前\s*[一二两三四五六七八九十百半几数多\d]+\s*(?:多|来|余)?\s*(?:个(?:半|多)?)?\s*(?:天|日|周|星期|礼拜|月)|[一二两三四五六七八九十百半几数多\d]+\s*(?:多|来|余)?\s*(?:个(?:半|多)?)?\s*(?:天|日|周|星期|礼拜|月|年)\s*(?:多|来|余|半)?\s*(?:以|之)?前|旧的|老的|剩下的/
const monthPartRe = /(?:^|[^\d])(这个|本|这|当|上|去|1[0-2]|0?[1-9]|十[一二]?|[一二三四五六七八九])?\s*月(?:初|上旬|中旬|下旬|底|末)/g
const cnMonthDayRe = /(十[一二]?|[一二三四五六七八九])\s*月\s*(三十一|三十|二十[一二三四五六七八九]?|十[一二三四五六七八九]?|[一二三四五六七八九])\s*[日号]/g
const cnMonthMap = { 一: 1, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10, 十一: 11, 十二: 12 }
const parseCnDay = s => cnMonthMap[s] || (s === '三十' ? 30 : s === '三十一' ? 31 : s === '二十' ? 20 : s.startsWith('二十') ? 20 + (cnMonthMap[s[2]] || 0) : s.startsWith('十') ? 10 + (cnMonthMap[s[1]] || 0) : 0)
const stripCalExpiryPhrases = s => String(s || '').replace(calUntilRe, '').replace(calExpRe, '').replace(mdUntilRe, '').replace(mdExpRe, '$1')
function hasPastNonExpiryDate(raw, t) {
  if (!raw) return false
  const rem = stripCalExpiryPhrases(raw)
  if (!rem) return false
  let m; anyCalDateRe.lastIndex = 0
  while ((m = anyCalDateRe.exec(rem))) {
    const iso = `${m[1]}-${String(m[2]).padStart(2, '0')}-${String(m[3]).padStart(2, '0')}`
    if (validDay(iso) && iso < t) return true
  }
  monthDayRe.lastIndex = 0
  while ((m = monthDayRe.exec(rem))) {
    const mo = Number(m[1] || m[3]), da = Number(m[2] || m[4])
    if (mo >= 1 && mo <= 12 && da >= 1 && da <= 31 && evalMdDate(mo, da, t, '', false) === '已过期') return true
  }
  cnMonthDayRe.lastIndex = 0
  while ((m = cnMonthDayRe.exec(rem))) {
    const mo = cnMonthMap[m[1]] || 0, da = parseCnDay(m[2])
    if (mo >= 1 && mo <= 12 && da >= 1 && da <= 31 && evalMdDate(mo, da, t, '', false) === '已过期') return true
  }
  monthPartRe.lastIndex = 0
  const tMo = Number(t.slice(5, 7))
  while ((m = monthPartRe.exec(rem))) {
    const tk = m[1] || '本'
    const mo = /^(?:这个|本|这|当)$/.test(tk) ? tMo : /^[上去]$/.test(tk) ? (tMo === 1 ? 12 : tMo - 1) : /^\d+$/.test(tk) ? Number(tk) : (cnMonthMap[tk] || 0)
    const da = /初|上旬/.test(m[0]) ? 1 : /中旬/.test(m[0]) ? 11 : 21
    if (mo >= 1 && mo <= 12 && evalMdDate(mo, da, t, '', false) === '已过期') return true
  }
  return false
}
function hasStaleOrFailedRemark(rem, today) {
  const raw = String(rem || '').trim()
  if (!raw) return false
  const t = validDay(today) ? today : cnToday()
  return failedRestockRe.test(raw) || advFailRestockRe.test(raw) || staleAgeRemarkRe.test(raw) || hasPastNonExpiryDate(raw, t)
}
function isExplicitFreshRestock(rem, today) {
  const raw = String(rem || '').trim()
  if (!raw || /[?？吗么]/.test(raw) || spoiledRemarkRe.test(raw, today) || staleAgeRemarkRe.test(raw) || failedRestockRe.test(raw) || advFailRestockRe.test(raw)) return false
  const t = validDay(today) ? today : cnToday()
  const remNoExp = stripCalExpiryPhrases(raw)
  let m; anyCalDateRe.lastIndex = 0
  while ((m = anyCalDateRe.exec(remNoExp))) {
    const iso = `${m[1]}-${String(m[2]).padStart(2, '0')}-${String(m[3]).padStart(2, '0')}`
    if (validDay(iso) && iso !== t) return false
  }
  const tMo = Number(t.slice(5, 7)), tDa = Number(t.slice(8, 10))
  monthDayRe.lastIndex = 0
  while ((m = monthDayRe.exec(remNoExp))) {
    const mo = Number(m[1] || m[3]), da = Number(m[2] || m[4])
    if (mo >= 1 && mo <= 12 && da >= 1 && da <= 31 && (mo !== tMo || da !== tDa)) return false
  }
  monthPartRe.lastIndex = 0; cnMonthDayRe.lastIndex = 0
  if (monthPartRe.test(remNoExp) || cnMonthDayRe.test(remNoExp)) return false
  return raw.split(/[，,。；;！？!\n]+/).some(c => c.trim() && freshRestockRemarkRe.test(c) && !negOrFutureRestockRe.test(c))
}
const dryStapleRe = /^(?:米|盐|糖|油|面|大米|小米|糯米|糙米|黑米|紫米|红米|薏米|燕麦|藜麦|玉米碴|挂面|意面|意大利面|通心粉|方便面|泡面|粉丝|粉条|干面|赤小豆|红豆|绿豆|黄豆|黑豆|芸豆|鹰嘴豆|食盐|食用盐|海盐|粗盐|精盐|白砂糖|绵白糖|红糖|冰糖|小苏打|酵母|泡打粉)$/
const catRank = c => !c || /^(?:其他|其他食材|待分类|食材)$/.test(c) ? 0
  : c === '生活用品' ? 5
  : /^(?:肉禽|肉类|水产)/.test(c) ? 4
  : /^(?:蛋奶|豆制品|乳品)/.test(c) ? 3
  : /^(?:蔬菜|新鲜蔬菜|蔬果|菌菇|水果|熟食)/.test(c) ? 2 : 1

function isPerishableFridgeItem(name, cat, oldCat = '', rem = '') {
  const rank = catRank(cat)
  const oldRank = catRank(oldCat)
  if (rank === 5 || oldRank === 5) return false
  if (rem && hydratedOrCookedRe.test(String(rem))) return true
  const rawName = String(name || '').trim()
  if (rawName && hydratedOrCookedRe.test(rawName)) return true
  const cleanMeat = rawName.replace(perishableNonMeatRe, '')
  if (cleanMeat && perishableMeatRe.test(cleanMeat)) return true
  if (rank >= 2 || oldRank >= 2) return true
  if (rawName && !alwaysCondimentRe.test(rawName) && (freshOverrideRe.test(rawName) || (perishableFreshRe.test(rawName) && !driedOrCondimentRe.test(rawName)))) return true
  if (rank !== 0 || oldRank !== 0) return false
  return Boolean(rawName && !alwaysCondimentRe.test(rawName) && !driedOrCondimentRe.test(rawName) && !dryStapleRe.test(rawName))
}

function pickPerishableCategory(oldCat, newCat) {
  const oldStr = typeof oldCat === 'string' ? oldCat.trim() : ''
  const newStr = typeof newCat === 'string' ? newCat.trim() : ''
  if (!newStr) return { category: oldStr, conflict: false }
  if (!oldStr) return { category: newStr, conflict: false }
  const oldR = catRank(oldStr)
  const newR = catRank(newStr)
  return { category: newR > oldR ? newStr : oldStr, conflict: oldR >= 2 && newR >= 2 && oldR !== newR }
}

const hasStickySafetyRemark = (rem, today) => Boolean(rem && (spoiledRemarkRe.test(rem, today) || hasCalExpiryPhrase(rem) || hydratedOrCookedRe.test(rem)))

function mergeFridgeItem(known, item, raw) {
  const stored = item.amount == null && known?.amount ? known : item
  const knownRemark = known?.remark || ''
  const itemRemark = item.remark || ''
  const todayRef = cnToday()
  const dayRef = item.storedDate && item.storedDate > todayRef ? item.storedDate : todayRef
  const ack = isExplicitAck(raw)
  const knownSpoiled = Boolean(knownRemark && spoiledRemarkRe.test(knownRemark, dayRef))
  const isRestockRem = raw?.fromScan !== true && (raw?.freshBatch === true || isExplicitFreshRestock(itemRemark, dayRef))
  let remark
  if (knownRemark && (knownSpoiled || (!isRestockRem && hasStickySafetyRemark(knownRemark, dayRef))) && !ack && !itemRemark.includes(knownRemark)) {
    const newHydRisk = Boolean(itemRemark && (spoiledRemarkRe.test(itemRemark, dayRef) || ((hydratedOrCookedRe.test(itemRemark) || hydratedOrCookedRe.test(String(item.name || ''))) && (hydratedLongRe.test(itemRemark) || hasStaleOrFailedRemark(itemRemark, dayRef)))))
    remark = knownSpoiled && spoiledRemarkRe.test(itemRemark, dayRef)
      ? itemRemark
      : (itemRemark ? (newHydRisk && !knownSpoiled ? `${itemRemark}；${knownRemark}` : `${knownRemark}；${itemRemark}`).slice(0, 200) : knownRemark)
  } else {
    remark = itemRemark || knownRemark
  }
  const photo = item.photo || known?.photo
  const merged = { ...stored, ...(remark ? { remark } : {}), photo }
  const newStored = item.storedDate
  const oldStored = known?.storedDate
  if (newStored) merged.storedDate = newStored
  else if (oldStored) merged.storedDate = oldStored
  else delete merged.storedDate
  const { category, conflict: catConflict } = pickPerishableCategory(known?.category, item.category)
  if (category) merged.category = category
  for (const field of ['kind', 'category']) {
    if (item[field] === '生活用品' || known?.[field] === '生活用品') merged[field] = '生活用品'
  }
  mergeFridgeDates(merged, known, item, raw)
  if (catConflict && !ack) merged.status = 'review'
  if (oldStored && merged.storedDate && oldStored < merged.storedDate) {
    const omittedOrSameOrScan = item.amount == null || (known?.amount != null && item.amount <= known.amount) || raw?.fromScan === true || hasStaleOrFailedRemark(itemRemark, merged.storedDate)
    const isExplicitRestock = raw?.fromScan !== true && !spoiledRemarkRe.test(itemRemark, merged.storedDate) && (raw?.freshBatch === true || isExplicitFreshRestock(itemRemark, merged.storedDate))
    const keepForCalc = merged.expirySource === 'calculated'
    const hydAny = hydratedOrCookedRe.test(String(merged.name || '')) || hydratedOrCookedRe.test(String(merged.remark || ''))
    const keepForPerishable = !ack &&
      ((!isExplicitRestock && hydAny) || (!merged.expiryDate && known?.status === 'review') || (!isExplicitRestock && omittedOrSameOrScan && isPerishableFridgeItem(merged.name, merged.category, known?.category, merged.remark)))
    if (keepForCalc || keepForPerishable) merged.storedDate = oldStored
  }
  return withFridgePhoto(applyPersistedSpoilageGuard(merged))
}

function cleanMenuDishes(input, member, recipes = false) {
  const dishes = cleanList(input, recipes ? maxRecipes : maxDishes, recipes ? '共享拿手菜' : '菜单菜品')
    .map(dish => newDish(cleanDish(dish, true), member))
  if (new Set(dishes.map(dish => dish.id)).size !== dishes.length) {
    throw new RoomError('INVALID_INPUT', '菜单含有重复的菜品编号。')
  }
  return dishes
}

function cleanDayMenus(value, member) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new RoomError('INVALID_INPUT', '无法读取账号菜单。')
  }
  return Object.fromEntries(Object.entries(value).map(([date, dishes]) => [
    checkDay(date), cleanMenuDishes(dishes, member)
  ]))
}

async function findAccountSlot(openId) {
  const rooms = db.collection(collection)
  for (let attempt = 0; attempt < 32; attempt += 1) {
    const code = accountCode(openId, attempt)
    const { data: existing } = await rooms.doc(code).get()
    if (!existing || (existing.accountMenu && existing.members[0].openId === openId)) {
      return { code, existing }
    }
  }
  throw new RoomError('ROOM_CREATE_FAILED', '暂时无法打开账号菜单，请重试。')
}

async function getOwnedMenu(openId) {
  const { existing } = await findAccountSlot(openId)
  return existing ? publicRoom(existing, existing.members[0]) : null
}

async function createAccountMenu(event, openId, member, names) {
  const dayMenus = cleanDayMenus(event.dayMenus, member)
  const recipes = cleanMenuDishes(event.recipes, member, true)
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const { code, existing } = await findAccountSlot(openId)
    if (existing) return publicRoom(existing, existing.members[0])
    const room = { _id: code, ...names, members: [member], dishes: [], recipes, accountMenu: true, dayMenus, revision: 1 }
    try {
      await db.collection(collection).add({ data: room })
      return publicRoom(room, member)
    } catch (error) {
      if (!/duplicate key|E11000|DATABASE_DUPLICATE_WRITE|DATABASE_DUPLICATE_KEY/i
        .test(databaseErrorText(error))) throw error
    }
  }
  throw new RoomError('ROOM_CREATE_FAILED', '暂时无法开启账号菜单共享，请重试。')
}

async function createRandomRoom(data, member) {
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const room = { _id: newCode(), members: [member], revision: 1, ...data }
    try {
      await db.collection(collection).add({ data: room })
      return publicRoom(room, member)
    } catch (error) {
      if (!/duplicate key|E11000|DATABASE_DUPLICATE_WRITE|DATABASE_DUPLICATE_KEY/i
        .test(databaseErrorText(error))) throw error
    }
  }
  throw new RoomError('ROOM_CREATE_FAILED', '暂时无法分配邀请码，请重试。')
}

async function createRoom(event, openId) {
  const member = newMember(openId, event.hostName)
  const names = cleanNames(event)
  names.name ||= `${member.name}的菜单`
  if (event.accountMenu === true) return createAccountMenu(event, openId, member, names)
  const dishes = cleanMenuDishes(event.dishes, member)
  return createRandomRoom({ ...names, dishes, recipes: cleanMenuDishes(event.recipes, member, true) }, member)
}

async function createMenu(event, openId) {
  const member = newMember(openId, event.hostName)
  const names = cleanNames(event)
  names.name ||= `${member.name}的菜单`
  const recipes = cleanMenuDishes(event.recipes, member, true)
  return createRandomRoom({ ...names, accountMenu: true, dayMenus: {}, dishes: [], recipes }, member)
}

async function listMenus(openId) {
  const pageSize = 50
  const menus = []
  let after = ''
  while (true) {
    const { data: page } = await db.collection(collection)
      .where({ members: db.command.elemMatch({ openId }), ...(after ? { _id: db.command.gt(after) } : {}) })
      .field({ _id: true, name: true, members: true })
      .orderBy('_id', 'asc')
      .limit(pageSize)
      .get()
    menus.push(...page.map(room => ({
      code: room._id, name: room.name, owned: room.members[0].openId === openId,
      canEdit: memberCanEdit(room, room.members.find(member => member.openId === openId))
    })))
    if (page.length < pageSize) return menus
    after = page[page.length - 1]._id
  }
}

async function readRoom(document, openId, distinguishDeleted = false) {
  const { data: room } = await document.get()
  if (room?.retired && distinguishDeleted) throw new RoomError('ROOM_DELETED', '管理员已删除这个菜单。')
  if (!room || room.retired) throw new RoomError('ROOM_NOT_FOUND', '没有找到这个共享菜单，请确认邀请码。')
  const member = room.members.find(item => item.openId === openId)
  return { room, member }
}

function checkMember(member) {
  if (!member) throw new RoomError('ROOM_FORBIDDEN', '请先使用邀请码加入共享菜单。')
}

function checkOwner(room, member) {
  if (!member || room.members[0].id !== member.id) throw new RoomError('ROOM_FORBIDDEN', '只有菜单管理员可以执行此操作。')
}

function checkEditor(room, member) {
  checkMember(member)
  if (!memberCanEdit(room, member)) throw new RoomError('ROOM_FORBIDDEN', '你当前仅有查看权限，无法修改共享菜单。')
}

async function runRoomTransaction(applyChange) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      return await db.runTransaction(applyChange, 1)
    } catch (error) {
      // Document operations can wrap the provider's transaction conflict code in the error message.
      if (!/database[ _]transaction[ _]conflict|write conflict/i.test(databaseErrorText(error))) throw error
    }
  }
  throw new RoomError('ROOM_BUSY', '其他成员正在修改菜单，请重试。')
}

function changeRoom(code, openId, applyChange, allowJoining = false) {
  return runRoomTransaction(async transaction => {
    const document = transaction.collection(collection).doc(code)
    const { room, member } = await readRoom(document, openId)
    if (!allowJoining) checkMember(member)
    const change = applyChange(room, member)
    if (!change) return publicRoom(room, member)

    const patch = { ...change, revision: room.revision + 1 }
    await document.update({ data: patch })
    const next = { ...room, ...patch }
    return publicRoom(next, next.members.find(item => item.openId === openId))
  })
}

function fridgeDocument(database, scope, identity) {
  const key = createHash('sha256').update(`dinner-fridge:${scope}:${identity}`).digest('hex').slice(0, 32)
  return database.collection(fridgeCollection).doc(key)
}

async function resolveFridge(database, code, openId, editing = false, initializing = false) {
  if (code == null || code === '') return fridgeDocument(database, 'personal', openId)
  const roomCode = checkCode(code)
  const { room, member } = await readRoom(database.collection(collection).doc(roomCode), openId)
  if (initializing) checkOwner(room, member)
  else if (editing) checkEditor(room, member)
  else checkMember(member)
  return fridgeDocument(database, 'menu', roomCode)
}

function fridgeSnapshot(data) {
  return data ? { items: publicPhotos(data.items).map(item => withFridgePhoto(applyPersistedSpoilageGuard({ ...item }))), revision: data.revision } : { items: [], revision: 0 }
}

async function upgradeExpiredFridgeDoc(document, data) {
  if (!data || !Array.isArray(data.items) || !data.items.length) return data
  const upgraded = data.items.map(entry => applyPersistedSpoilageGuard({ ...entry }))
  if (JSON.stringify(upgraded) === JSON.stringify(data.items)) return data
  const next = { items: upgraded, revision: (data.revision || 0) + 1 }
  await document.set({ data: next })
  return next
}

async function getFridge(event, openId) {
  if ((event.code != null && event.code !== '') || event.seed == null || (Array.isArray(event.seed) && event.seed.length === 0)) {
    const document = await resolveFridge(db, event.code, openId)
    const { data } = await document.get()
    if (data && Array.isArray(data.items) && data.items.some(entry => JSON.stringify(applyPersistedSpoilageGuard({ ...entry })) !== JSON.stringify(entry))) {
      return runRoomTransaction(async transaction => {
        const txDoc = await resolveFridge(transaction, event.code, openId)
        const { data: fresh } = await txDoc.get()
        return fridgeSnapshot(await upgradeExpiredFridgeDoc(txDoc, fresh))
      })
    }
    return fridgeSnapshot(data)
  }
  return runRoomTransaction(async transaction => {
    const document = fridgeDocument(transaction, 'personal', openId)
    const { data } = await document.get()
    if (data) return fridgeSnapshot(await upgradeExpiredFridgeDoc(document, data))
    const byName = new Map()
    const seedScan = event.fromScan === true
    cleanFridgeItems(event.seed, false).forEach((item, index) => {
      const raw = event.seed[index]
      const rawEff = seedScan && raw && typeof raw === 'object' ? { ...raw, fromScan: true } : raw
      byName.set(item.name, mergeFridgeItem(byName.get(item.name), item, rawEff))
    })
    const items = [...byName.values()]
    const next = { items, revision: 1 }
    await document.set({ data: next })
    return next
  })
}

async function changeFridge(event, openId) {
  return runRoomTransaction(async transaction => {
    if (event.initializeOnly && (!event.code || event.added === undefined)) {
      throw new RoomError('INVALID_INPUT', '请选择要分享的食材。')
    }
    const document = await resolveFridge(transaction, event.code, openId, true, event.initializeOnly)
    if (['added', 'removed', 'updated'].filter(key => event[key] !== undefined).length !== 1) {
      throw new RoomError('INVALID_INPUT', '请选择放入、修改或移除食材。')
    }
    const { data } = await document.get()
    const current = fridgeSnapshot(data)
    if (event.initializeOnly && (current.revision || current.items.length)) return current
    if (event.expectedRevision !== undefined && !event.initializeOnly) {
      if (!Number.isInteger(event.expectedRevision) || current.revision !== event.expectedRevision) {
        throw new RoomError('FRIDGE_CONFLICT', '冰箱库存已被其他成员更新，请刷新后重试。')
      }
    }
    let items
    if (event.updated !== undefined) {
      const { updated } = event
      if (!updated || typeof updated !== 'object' || Array.isArray(updated)) throw new RoomError('INVALID_INPUT', '请提供有效的食材修改数据。')
      const original = cleanText(updated.originalName, 36, '原食材名')
      if (!original) throw new RoomError('INVALID_INPUT', '请填写原食材名。')
      const [item] = cleanFridgeItems([updated.item], true)
      const index = current.items.findIndex(item => item.name === original)
      if (index < 0) throw new RoomError('FRIDGE_ITEM_MISSING', '这项食材已被移除。')
      if (item.name !== original && current.items.some(entry => entry.name === item.name)) {
        throw new RoomError('FRIDGE_ITEM_EXISTS', '冰箱里已有同名食材，请更换名称。')
      }
      items = current.items.slice()
      const known = items[index]
      const isScanUpd = updated.item?.fromScan === true || updated.fromScan === true || event.fromScan === true
      const rawUpdated = isScanUpd ? { ...(updated.item || {}), fromScan: true } : (updated.item || {})
      const ackUpd = isExplicitAck(rawUpdated)
      const oldRemark = known.remark || ''
      const newRemUpd = item.remark || ''
      const oldSpoiledUpd = Boolean(oldRemark && spoiledRemarkRe.test(oldRemark))
      const oldStickyUpd = Boolean(oldRemark && hasStickySafetyRemark(oldRemark))
      const isRestockUpd = !isScanUpd && (rawUpdated.freshBatch === true || isExplicitFreshRestock(newRemUpd, item.storedDate))
      if (oldStickyUpd && !ackUpd && (oldSpoiledUpd || !isRestockUpd) && !newRemUpd.includes(oldRemark)) {
        if (oldSpoiledUpd && spoiledRemarkRe.test(newRemUpd)) {
          item.status = 'review'
        } else {
          const newHydUpd = Boolean(newRemUpd && !oldSpoiledUpd && (spoiledRemarkRe.test(newRemUpd) || ((hydratedOrCookedRe.test(newRemUpd) || hydratedOrCookedRe.test(String(item.name || ''))) && (hydratedLongRe.test(newRemUpd) || hasStaleOrFailedRemark(newRemUpd, item.storedDate)))))
          item.remark = newRemUpd ? (newHydUpd ? `${newRemUpd}；${oldRemark}` : `${oldRemark}；${newRemUpd}`).slice(0, 200) : oldRemark
          if (oldSpoiledUpd || newHydUpd) item.status = 'review'
        }
      }
      if (known.kind === '生活用品' || known.category === '生活用品') {
        if (rawUpdated.kind === undefined || rawUpdated.kind === '生活用品') {
          item.kind = '生活用品'
          item.category = '生活用品'
        }
      }
      if (!item.category && rawUpdated.category === undefined && known.category) {
        item.category = known.category
      }
      if (rawUpdated.photo === undefined && known.photo && known.photo !== defaultFridgePhoto(original)) {
        item.photo = known.photo
      }
      const mergedUpd = mergeFridgeDates(item, known, item, rawUpdated, !isScanUpd)
      const remUpd = String(mergedUpd.remark || '').trim()
      const decOrScanUpd = isScanUpd || (known.amount != null && mergedUpd.amount != null && mergedUpd.amount < known.amount) || hasStaleOrFailedRemark(newRemUpd, mergedUpd.storedDate)
      if (known.storedDate && mergedUpd.storedDate && known.storedDate < mergedUpd.storedDate &&
          !ackUpd && (isScanUpd || rawUpdated.freshBatch !== true) &&
          (mergedUpd.expirySource === 'calculated' ||
            (!isRestockUpd && (Boolean(remUpd) || decOrScanUpd) &&
              isPerishableFridgeItem(mergedUpd.name, mergedUpd.category, known.category, remUpd || oldRemark)))) {
        mergedUpd.storedDate = known.storedDate
      }
      items[index] = withFridgePhoto(applyPersistedSpoilageGuard(mergedUpd))
    } else {
      const added = event.added === undefined ? [] : cleanFridgeItems(event.added, true)
      const removed = cleanText(event.removed, 36, '食材名')
      if (!added.length && !removed) throw new RoomError('INVALID_INPUT', '请填写要放入或移除的食材。')
      const byName = new Map(current.items.map(item => [item.name, item]))
      for (const [index, item] of added.entries()) {
        const rawEntry = event.fromScan === true ? { ...event.added[index], fromScan: true } : event.added[index]
        byName.set(item.name, mergeFridgeItem(byName.get(item.name), item, rawEntry))
      }
      if (removed) byName.delete(removed)
      if (byName.size > maxFridgeItems) throw new RoomError('FRIDGE_FULL', '冰箱最多记录 80 种食材，移除一项后再添加。')
      items = [...byName.values()]
    }
    if (JSON.stringify(current.items) === JSON.stringify(items)) return current
    const next = { items, revision: current.revision + 1 }
    await document.set({ data: next })
    return next
  })
}

async function deleteFridge(transaction, scope, identity) {
  try {
    const document = fridgeDocument(transaction, scope, identity)
    const { data } = await document.get()
    if (data) await document.remove()
  } catch (error) {
    if (!/\b(?:DATABASE_COLLECTION_NOT_EXIST|DATABASE_DOCUMENT_NOT_EXIST|DOCUMENT_NOT_FOUND)\b|-502005\b|(?:collection|document) (?:does not exist|not found)/i.test(databaseErrorText(error))) throw error
  }
}

async function renameMenu(code, openId, event) {
  return changeRoom(code, openId, (room, member) => {
    checkEditor(room, member)
    const names = cleanNames(event)
    if (!Object.keys(names).length) throw new RoomError('INVALID_INPUT', '请填写要修改的名称。')
    if (names.name === '') throw new RoomError('INVALID_INPUT', '请填写菜单名称。')
    const changed = Object.entries(names).filter(([key, value]) => (room[key] || '') !== value)
    return changed.length ? Object.fromEntries(changed) : null
  })
}

function setMemberPermission(code, openId, { memberId, canEdit }) {
  return changeRoom(code, openId, (room, member) => {
    checkOwner(room, member)
    if (typeof canEdit !== 'boolean') throw new RoomError('INVALID_INPUT', '请指定成员编辑权限。')
    if (typeof memberId !== 'string' || !memberId.trim()) throw new RoomError('INVALID_INPUT', '请选择要修改权限的成员。')
    const target = room.members.find(entry => entry.id === memberId)
    if (!target) throw new RoomError('INVALID_INPUT', '没有找到该成员。')
    if (target.id === member.id) throw new RoomError('INVALID_INPUT', '菜单管理员始终拥有编辑权限。')
    if (memberCanEdit(room, target) === canEdit) return null
    return { members: room.members.map(entry => entry === target ? { ...entry, canEdit } : entry) }
  })
}

async function deleteMenu(code, openId) {
  return runRoomTransaction(async transaction => {
    const document = transaction.collection(collection).doc(code)
    const { data: room } = await document.get()
    if (room?.retired) return null
    if (!room) throw new RoomError('ROOM_NOT_FOUND', '没有找到这个共享菜单，请确认邀请码。')
    checkOwner(room, room.members.find(member => member.openId === openId))
    await deleteFridge(transaction, 'menu', code)
    // Reserve the old invite code without keeping any menu or member data.
    await document.set({ data: { retired: true } })
    return null
  })
}

async function deleteAccount(openId) {
  const memberships = db.collection(collection).where({ members: db.command.elemMatch({ openId }) })
  for (let batch = 0; batch < 8; batch += 1) {
    const { data: rooms } = await memberships.limit(5).get()
    for (const entry of rooms) {
      await runRoomTransaction(async transaction => {
        const document = transaction.collection(collection).doc(entry._id)
        const { data: room } = await document.get()
        const member = room?.members.find(item => item.openId === openId)
        if (!member) return
        if (room.members.length === 1 || (room.accountMenu && room.members[0].id === member.id)) {
          await deleteFridge(transaction, 'menu', entry._id)
          // Reserve the old invite code without keeping any menu or member data.
          await document.set({ data: { retired: true } })
          return
        }
        const removeAuthor = dishes => dishes.filter(dish => dish.authorId !== member.id)
        const members = room.members.filter(item => item.id !== member.id)
        const data = { members, dishes: removeAuthor(room.dishes), recipes: removeAuthor(room.recipes || []), revision: room.revision + 1 }
        if (room.accountMenu) {
          data.dayMenus = Object.fromEntries(Object.entries(room.dayMenus).map(([date, dishes]) => [date, removeAuthor(dishes)]))
        }
        await document.update({ data })
      })
    }
    if (rooms.length < 5) {
      await runRoomTransaction(transaction => deleteFridge(transaction, 'personal', openId))
      return null
    }
  }
  throw new RoomError('DELETE_PENDING', '还有共享资料需要清除，请再试一次。')
}

function changeMenuDay(code, openId, date, applyChange, recipes = false) {
  return changeRoom(code, openId, (room, member) => {
    checkEditor(room, member)
    if (recipes) {
      const change = applyChange({ ...room, dishes: room.recipes || [] }, member)
      return change ? { recipes: change.dishes } : null
    }
    if (!room.accountMenu) return applyChange(room, member)
    const key = checkDay(date)
    const change = applyChange({ ...room, dishes: room.dayMenus[key] || [] }, member)
    return change ? { dayMenus: { ...room.dayMenus, [key]: change.dishes } } : null
  })
}

async function joinRoom(code, openId, name) {
  const joining = newMember(openId, name)
  return changeRoom(code, openId, (room, member) => {
    if (member) return null
    if (room.members.length >= maxMembers) {
      throw new RoomError('ROOM_FULL', `这个菜单最多支持 ${maxMembers} 人协作，无法再加入。`)
    }
    return { members: [...room.members, joining] }
  }, true)
}

async function previewRoom(code, openId, date) {
  const { room, member } = await readRoom(db.collection(collection).doc(code), openId)
  const dayKey = typeof date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : ''
  const dayDishes = room.accountMenu
    ? (dayKey && Array.isArray(room.dayMenus?.[dayKey]) ? room.dayMenus[dayKey] : Object.values(room.dayMenus || {}).flat())
    : (Array.isArray(room.dishes) ? room.dishes : [])
  return {
    code: room._id,
    ...publicNames(room),
    ownerName: room.members[0]?.name || '好友',
    memberCount: room.members.length,
    members: publicMembers(room),
    dishCount: dayDishes.length,
    alreadyMember: Boolean(member),
    accountMenu: Boolean(room.accountMenu)
  }
}

function sameDish(first, second) {
  return first.title === second.title && first.notes === second.notes &&
    cleanPhoto(first.photo) === cleanPhoto(second.photo) &&
    (first.remark || '') === (second.remark || '') &&
    (first.backendRecipeId || '') === (second.backendRecipeId || '') &&
    (first.planned === true) === (second.planned === true) &&
    JSON.stringify(first.ingredients) === JSON.stringify(second.ingredients) &&
    JSON.stringify(first.steps || []) === JSON.stringify(second.steps || [])
}

async function addDish(code, openId, dish, date, recipes) {
  return changeMenuDay(code, openId, date, (room, member) => {
    const input = cleanDish(dish, true)
    const existing = room.dishes.find(item => item.id === input.id)
    if (existing) {
      if (existing.authorId === member.id && sameDish(existing, input)) return null
      throw new RoomError('DISH_EXISTS', '已有相同编号的菜品，请重新添加。')
    }
    const limit = recipes ? maxRecipes : maxDishes
    if (room.dishes.length >= limit) throw new RoomError('MENU_FULL', `${recipes ? '共享拿手菜' : '共享菜单'}最多添加 ${limit} 道菜。`)
    return { dishes: [...room.dishes, newDish(input, member)] }
  }, recipes)
}

async function applyPlan(code, openId, dishes, date) {
  return changeMenuDay(code, openId, date, (room, member) => {
    const planned = cleanList(dishes, 8, '排菜结果').map(dish => ({ ...cleanDish(dish), planned: true }))
    if (!planned.length || new Set(planned.map(dish => dish.id)).size !== planned.length) {
      throw new RoomError('INVALID_INPUT', '排菜结果为空或菜品编号重复，请重新排菜。')
    }
    const kept = room.dishes.filter(dish => dish.pinned === true || dish.authorId !== member.id || !dish.planned)
    const keptIds = new Set(kept.map(dish => dish.id))
    const names = new Set(kept.map(dish => dish.title))
    const next = [...kept]
    for (const dish of planned) {
      if (names.has(dish.title)) continue
      if (keptIds.has(dish.id)) throw new RoomError('DISH_EXISTS', '菜品编号冲突，请重新排菜。')
      const previous = room.dishes.find(item => item.id === dish.id)
      if (previous && !sameDish(previous, dish)) throw new RoomError('DISH_EXISTS', '菜品编号冲突，请重新排菜。')
      next.push(previous || newDish(dish, member))
      names.add(dish.title)
    }
    if (next.length > maxDishes) throw new RoomError('MENU_FULL', `共享菜单最多添加 ${maxDishes} 道菜。`)
    return JSON.stringify(next) === JSON.stringify(room.dishes) ? null : { dishes: next }
  })
}

function checkVersion(dish, expected) {
  if (expected != null && dish.version !== expected) {
    throw new RoomError('DISH_CONFLICT', '这道菜刚被其他成员修改，请关闭编辑后重新打开。')
  }
}

async function setPinned(code, openId, value, pinned, version, date) {
  return changeMenuDay(code, openId, date, room => {
    const id = checkDishId(value)
    if (typeof pinned !== 'boolean') throw new RoomError('INVALID_INPUT', '请选择是否置顶。')
    const existing = room.dishes.find(item => item.id === id)
    if (!existing) throw new RoomError('DISH_MISSING', '这道菜已被移除。')
    if ((existing.pinned === true) === pinned) return null
    checkVersion(existing, version)
    const next = { ...existing, pinned, version: existing.version + 1 }
    return { dishes: pinned ? [next, ...room.dishes.filter(item => item.id !== id)]
      : room.dishes.map(item => item.id === id ? next : item) }
  })
}

async function updateDish(code, openId, dish, date, recipes) {
  return changeMenuDay(code, openId, date, room => {
    const input = cleanDish(dish)
    const existing = room.dishes.find(item => item.id === input.id)
    if (!existing) throw new RoomError('DISH_MISSING', '这道菜已被移除，请关闭编辑。')
    let next = dish.remark === undefined && existing.remark ? { ...input, remark: existing.remark } : input
    if (dish.backendRecipeId === undefined && existing.backendRecipeId) {
      next = { ...next, backendRecipeId: existing.backendRecipeId }
    }
    if (sameDish(existing, next)) return null
    checkVersion(existing, dish.version)

    const current = {
      ...next,
      pinned: existing.pinned === true,
      authorId: existing.authorId,
      authorName: existing.authorName,
      version: existing.version + 1
    }
    return { dishes: room.dishes.map(item => item.id === input.id ? current : item) }
  }, recipes)
}

async function removeDish(code, openId, value, version, date, recipes) {
  return changeMenuDay(code, openId, date, room => {
    const id = checkDishId(value)
    const existing = room.dishes.find(dish => dish.id === id)
    if (!existing) return null
    checkVersion(existing, version)
    return { dishes: room.dishes.filter(dish => dish.id !== id) }
  }, recipes)
}

async function handle(event, openId) {
  if (event.action === 'create') return createRoom(event, openId)
  if (event.action === 'createMenu') return createMenu(event, openId)
  if (event.action === 'listMenus') return listMenus(openId)
  if (event.action === 'getOwnedMenu') return getOwnedMenu(openId)
  if (event.action === 'deleteAccount') return deleteAccount(openId)
  if (event.action === 'getFridge') return getFridge(event, openId)
  if (event.action === 'changeFridge') return changeFridge(event, openId)
  const code = checkCode(event.code)

  switch (event.action) {
    case 'preview':
      return previewRoom(code, openId, event.date)
    case 'join':
      return joinRoom(code, openId, event.name)
    case 'get': {
      const { room, member } = await readRoom(db.collection(collection).doc(code), openId, event.distinguishDeleted)
      checkMember(member)
      return publicRoom(room, member)
    }
    case 'add':
    case 'addRecipe':
      return addDish(code, openId, event.dish, event.date, event.action === 'addRecipe')
    case 'applyPlan':
      return applyPlan(code, openId, event.dishes, event.date)
    case 'setPinned':
      return setPinned(code, openId, event.dishId, event.pinned, event.version, event.date)
    case 'renameMenu':
      return renameMenu(code, openId, event)
    case 'setMemberPermission':
      return setMemberPermission(code, openId, event)
    case 'deleteMenu':
      return deleteMenu(code, openId)
    case 'update':
    case 'updateRecipe':
      return updateDish(code, openId, event.dish, event.date, event.action === 'updateRecipe')
    case 'remove':
    case 'removeRecipe':
      return removeDish(code, openId, event.dishId, event.version, event.date, event.action === 'removeRecipe')
    default:
      throw new RoomError('INVALID_ACTION', '无法识别的菜单操作。')
  }
}

exports.main = async (event = {}) => {
  try {
    const { OPENID } = cloud.getWXContext()
    if (!OPENID) throw new RoomError('AUTH_REQUIRED', '请打开微信小程序后重试。')
    if (!event || typeof event !== 'object' || Array.isArray(event)) {
      throw new RoomError('INVALID_INPUT', '无法读取菜单操作。')
    }
    return { room: await handle(event, OPENID) }
  } catch (error) {
    if (error instanceof RoomError) return { room: null, code: error.code, error: error.message }
    console.error('menuRoom database operation failed:', error?.errCode || error?.code || error?.name)
    return { room: null, code: 'ROOM_UNAVAILABLE', error: '共享菜单暂时不可用，请稍后重试。' }
  }
}
