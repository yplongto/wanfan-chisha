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

function withFridgePhoto(item) {
  const slug = keywords.find(([word]) => item.name.includes(word))?.[1] || 'default'
  return { ...item, photo: item.photo || 'collab-media://ing_' + slug }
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
  const text = cleanText(step?.text, 300, '做法')
  if (!text) throw new RoomError('INVALID_INPUT', '做法步骤需要填写内容。')
  const phase = cookingPhases.includes(step.phase) ? step.phase : ''
  const minutes = Number.isFinite(step.minutes) && step.minutes > 0 ? Math.min(step.minutes, 240) : 0
  const timer = Number.isFinite(step.timer) && step.timer > 0 ? Math.min(step.timer, 14400) : 0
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

function checkDay(value) {
  const date = typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)
    ? new Date(value + 'T00:00:00Z') : null
  if (!date || !Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== value) {
    throw new RoomError('INVALID_INPUT', '请选择有效的菜单日期。')
  }
  return value
}

function cleanFridgeItems(input, requireDate) {
  if (!Array.isArray(input)) throw new RoomError('INVALID_INPUT', '请提供有效的冰箱食材清单。')
  if (input.length > maxFridgeItems) throw new RoomError('FRIDGE_FULL', '冰箱最多记录 80 种食材。')
  return input.map(item => {
    const ingredient = cleanIngredient(item)
    const remark = typeof item.remark === 'string' ? item.remark.trim().slice(0, 200) : ''
    const photo = cleanPhoto(item.photo)
    const entry = { ...ingredient, ...(remark ? { remark } : {}), ...(photo ? { photo } : {}) }
    const hasDate = item.storedDate != null && item.storedDate !== ''
    if (!requireDate && !hasDate) return entry
    return { ...entry, storedDate: checkDay(item.storedDate) }
  })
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
  return data ? { items: publicPhotos(data.items).map(withFridgePhoto), revision: data.revision } : { items: [], revision: 0 }
}

async function getFridge(event, openId) {
  if ((event.code != null && event.code !== '') || event.seed == null || (Array.isArray(event.seed) && event.seed.length === 0)) {
    const document = await resolveFridge(db, event.code, openId)
    const { data } = await document.get()
    return fridgeSnapshot(data)
  }
  return runRoomTransaction(async transaction => {
    const document = fridgeDocument(transaction, 'personal', openId)
    const { data } = await document.get()
    if (data) return fridgeSnapshot(data)
    const items = [...new Map(cleanFridgeItems(event.seed, false).map(item => [item.name, withFridgePhoto(item)])).values()]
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
      items[index] = withFridgePhoto(item)
    } else {
      const added = event.added === undefined ? [] : cleanFridgeItems(event.added, true)
      const removed = cleanText(event.removed, 36, '食材名')
      if (!added.length && !removed) throw new RoomError('INVALID_INPUT', '请填写要放入或移除的食材。')
      const byName = new Map(current.items.map(item => [item.name, item]))
      for (const item of added) {
        const known = byName.get(item.name)
        const stored = item.amount == null && known?.amount ? known : item
        const remark = item.remark || known?.remark || ''
        const photo = item.photo || known?.photo
        byName.set(item.name, withFridgePhoto({ ...stored, storedDate: item.storedDate, ...(remark ? { remark } : {}), photo }))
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
