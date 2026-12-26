const api = require('./backend-client')
const config = require('../config')
const { isMediaRef, isDefaultIconRef } = require('./media-sync')
const { currentWeek } = require('./menu-calendar')
const { mergeFridgeSafety } = require('./agent-delta')
const LOCAL_ROOMS_KEY = 'wanfan_local_collab_rooms_v1'
const LOCAL_FRIDGES_KEY = 'wanfan_local_collab_fridges_v1'
const ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
const DEMO_INVITE = 'TABLE628'
const LOCAL_SELF_ID = 'local-self'
const LOCAL_HOST_ID = 'local-host'
const MAX_MEMBERS = 30
const READ_ONLY = '你当前仅有查看权限，无法修改共享菜单。'
const ownerIdOf = room => room.ownerId || room.members[0]?.id
const localMember = room => room.members.find(member => member.id === LOCAL_SELF_ID)
const canEdit = (room, member) => Boolean(member && (member.id === ownerIdOf(room) || member.canEdit !== false))
const publicMembers = room => room.members.map(({ id, name, canEdit }, i) => ({ id, name, canEdit: i === 0 || canEdit !== false }))
const roomNames = room => ({ fridgeName: room.fridgeName || '', recipesName: room.recipesName || '' })
const localMenuInfo = room => ({
  accountMenu: Boolean(room.accountMenu), independent: Boolean(room.independent), memberCount: room.members.length
})

function confirmedMainRoom(list, accountCode) {
  const mains = list.filter(menu => menu?.code && menu.owned === true && menu.accountMenu === true && menu.independent === false)
  return mains.find(menu => menu.code === accountCode) || mains[0]
}

function menuCatalog(list, personalName, accountCode) {
  const savedRooms = [...new Map(list.filter(menu => menu?.code).map(menu => [menu.code, menu])).values()]
  // A unique name can identify an old cache entry for display, never for writing accountCode.
  const legacy = savedRooms.filter(menu => menu.owned === true && personalName && menu.name === personalName &&
    !menu.independent && menu.accountMenu !== false && (menu.accountMenu == null || menu.independent == null))
  const mainRoom = confirmedMainRoom(savedRooms, accountCode) || (legacy.length === 1 ? legacy[0] : null)
  const extraRooms = savedRooms.filter(menu => menu !== mainRoom)
  return { savedRooms, mainRoom, extraRooms, menuCount: 1 + extraRooms.length }
}

function deepCopy(value) {
  return JSON.parse(JSON.stringify(value))
}

function makeRoomError(code, message) {
  const error = new Error(message)
  error.code = code
  return error
}
const invalid = message => makeRoomError('INVALID_INPUT', message)
const forbidden = message => makeRoomError('ROOM_FORBIDDEN', message)
const mustJoin = '请先使用邀请码加入共享菜单。'

function cleanNames(data) {
  return Object.fromEntries(['name', 'fridgeName', 'recipesName'].filter(key => data[key] !== undefined).map(key => {
    const value = data[key] ?? ''
    if (typeof value !== 'string' || value.trim().length > 36) throw invalid('名称最多可填 36 个字符。')
    return [key, value.trim()]
  }))
}

function replaceFridgeItem(items, update) {
  const original = update?.originalName?.trim?.()
  const item = update?.item || {}
  const { amount = null, unit = '', storedDate, remark } = item
  const name = item.name?.trim?.()
  if (!original || !name || name.length > 36 || !/^\d{4}-\d{2}-\d{2}$/.test(storedDate)) throw invalid('请填写有效的食材和放入日期。')
  const previous = items.find(item => item.name === original)
  if (!previous) throw makeRoomError('FRIDGE_ITEM_MISSING', '这项食材已被移除。')
  if (name !== original && items.some(item => item.name === name)) throw makeRoomError('FRIDGE_ITEM_EXISTS', '冰箱里已有同名食材，请更换名称。')
  const note = typeof remark === 'string' ? remark.trim().slice(0, 200) : ''
  const photo = item.photo ?? (previous.photoRef || previous.photo)
  const next = { name, amount, unit, storedDate, ...mergeFridgeSafety(previous, item), ...(photo ? { photo } : {}) }
  if (note) next.remark = note
  return items.map(item => item.name === original ? next : item)
}

function applyFridgeChange(items, { added, removed, updated }) {
  if ([added, removed, updated].filter(value => value !== undefined).length !== 1 || !(Array.isArray(added) && added.length || removed || updated)) {
    throw invalid('请选择放入、修改或移除食材。')
  }
  if (updated) return replaceFridgeItem(items, updated)
  const byName = new Map(items.map(item => [item.name, item]))
  for (const item of added || []) {
    const known = byName.get(item.name)
    const { status, ...stored } = item.amount == null && known?.amount ? known : item
    const remark = item.remark || known?.remark
    const photo = item.photo || known?.photo
    byName.set(item.name, { ...stored, ...mergeFridgeSafety(known, item), storedDate: item.storedDate,
      ...(remark ? { remark } : {}), ...(photo ? { photo } : {}) })
  }
  if (removed) byName.delete(removed)
  if (byName.size > 80) throw makeRoomError('FRIDGE_FULL', '冰箱最多记录 80 种食材，移除一项后再添加。')
  return [...byName.values()]
}

/**
 * 从任意输入文本、邀请口令或链接（如 `?code=TABLE628`）中智能提取 8 位有效邀请码
 */
function extractInviteCode(raw) {
  const text = String(raw || '').trim()
  if (!text) return ''
  const upper = text.toUpperCase()
  const explicit = upper.match(/(?:[?&]CODE=|邀请码[：:\s]*)([A-HJ-NP-Z2-9]{8})(?![A-Z0-9])/)
  if (explicit) return explicit[1]
  const exact = upper.match(/(?:^|[^A-Z0-9])([A-HJ-NP-Z2-9]{8})(?![A-Z0-9])/)
  if (exact) return exact[1]
  const compact = upper.replace(/[\s-]/g, '')
  return /^[A-HJ-NP-Z2-9]{1,8}$/.test(compact) ? compact : ''
}

function isCloudEnabled() {
  if (typeof wx === 'undefined' || !wx.cloud) return false
  try {
    if (typeof getApp === 'function') return getApp()?.globalData?.cloudReady === true
  } catch (_) {}
  return Boolean(config.cloudEnvId)
}

function createDemoRoom() {
  return {
    code: DEMO_INVITE,
    name: '小岑的周末菜单',
    members: [{ id: LOCAL_HOST_ID, name: '小岑' }],
    ownerId: LOCAL_HOST_ID,
    dishes: [],
    accountMenu: true,
    dayMenus: {
      [currentWeek().todayKey]: [
        {
          id: 'demo-braised-tofu',
          title: '葱烧豆腐',
          photo: '/assets/dishes/hz0015.jpg',
          remark: '少油多葱，配米饭超香',
          notes: '1. 豆腐切块煎至两面金黄，加生抽蚝油葱段焖 3 分钟收汁。',
          ingredients: [
            { name: '豆腐', amount: 300, unit: '克' },
            { name: '葱', amount: 2, unit: '根' }
          ]
        },
        {
          id: 'demo-tomato-egg',
          title: '西红柿炒鸡蛋',
          photo: '/assets/dishes/hz0224.jpg',
          remark: '带点汤汁拌饭吃',
          notes: '1. 鸡蛋滑熟盛出，番茄炒出沙后回锅翻匀。',
          ingredients: [
            { name: '番茄', amount: 2, unit: '个' },
            { name: '鸡蛋', amount: 3, unit: '个' }
          ]
        }
      ].map(dish => annotateLocalDish(dish, '小岑', LOCAL_HOST_ID))
    },
    revision: 1,
    selfId: LOCAL_SELF_ID
  }
}

function readLocalRooms() {
  const rooms = readLocal(LOCAL_ROOMS_KEY)
  if (!rooms[DEMO_INVITE]) {
    rooms[DEMO_INVITE] = createDemoRoom()
    writeLocal(LOCAL_ROOMS_KEY, rooms)
  }
  return rooms
}

function readLocal(key) {
  try { return wx.getStorageSync(key) || {} } catch (_) { return {} }
}

function writeLocal(key, value) {
  try { wx.setStorageSync(key, value) } catch (_) {}
}

function annotateLocalDish(dish, authorName, authorId = LOCAL_SELF_ID) {
  return {
    ...dish,
    id: dish.id || ('d-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 7)),
    authorId,
    authorName,
    version: 1
  }
}

function callLocalRoom(action, data = {}) {
  const rooms = readLocalRooms()
  const activeRooms = Object.values(rooms).filter(item => item && !item.retired)
  const pack = room => {
    return deepCopy({ ...room, ...roomNames(room), ...localMenuInfo(room), members: publicMembers(room), canEdit: canEdit(room, localMember(room)),
      recipes: room.recipes || [], ownerId: ownerIdOf(room), selfId: LOCAL_SELF_ID })
  }
  const saveRoom = room => {
    rooms[room.code] = room
    writeLocal(LOCAL_ROOMS_KEY, rooms)
    return pack(room)
  }
  const readRoom = code => {
    const room = rooms[code]
    if (room?.retired && data.distinguishDeleted) throw makeRoomError('ROOM_DELETED', '管理员已删除这个菜单。')
    if (!room || room.retired) throw makeRoomError('ROOM_NOT_FOUND', '没有找到这个共享菜单，请确认邀请码。')
    return room
  }

  if (action === 'getFridge' || action === 'changeFridge') {
    const fridges = readLocal(LOCAL_FRIDGES_KEY)
    const key = data.code ? String(data.code).trim().toUpperCase() : 'personal'
    if (data.code) {
      const room = readRoom(key)
      const member = localMember(room)
      if (!member) throw forbidden(mustJoin)
      if (data.initializeOnly && member.id !== ownerIdOf(room)) throw forbidden(READ_ONLY)
      if (action === 'changeFridge' && !canEdit(room, member)) throw forbidden(READ_ONLY)
    }
    const current = fridges[key] || { items: [], revision: 0 }
    if (data.initializeOnly && (current.revision || current.items.length)) return deepCopy(current)
    const canSeed = !current.revision && !data.code && Array.isArray(data.seed)
    if (action === 'getFridge' && !canSeed && Number.isInteger(data.knownRevision) && data.knownRevision === current.revision) {
      return { unchanged: true, revision: current.revision }
    }
    const items = action === 'changeFridge' ? applyFridgeChange(current.items, data) : canSeed ? data.seed : current.items
    if (JSON.stringify(items) === JSON.stringify(current.items)) return deepCopy(current)
    const next = { items, revision: current.revision + 1 }
    fridges[key] = next
    writeLocal(LOCAL_FRIDGES_KEY, fridges)
    return deepCopy(next)
  }

  const ownMenu = activeRooms.find(room => room.accountMenu && ownerIdOf(room) === LOCAL_SELF_ID && !room.independent)
  if (action === 'getOwnedMenu') return ownMenu ? pack(ownMenu) : null
  if (action === 'listMenus') {
    return activeRooms.flatMap(room => {
      const member = localMember(room)
      return member ? [{ code: room.code, name: room.name, ...localMenuInfo(room), owned: ownerIdOf(room) === LOCAL_SELF_ID, canEdit: canEdit(room, member) }] : []
    })
  }
  if (action === 'deleteAccount') {
    for (const room of activeRooms) {
      if (!localMember(room)) continue
      if (ownerIdOf(room) === LOCAL_SELF_ID || room.members.length <= 1) {
        rooms[room.code] = { retired: true }
      } else {
        room.members = room.members.filter(m => m.id !== LOCAL_SELF_ID)
        room.recipes = (room.recipes || []).filter(dish => dish.authorId !== LOCAL_SELF_ID)
        room.revision = (room.revision || 1) + 1
      }
    }
    writeLocal(LOCAL_ROOMS_KEY, rooms)
    return null
  }

  if (action === 'create' || action === 'createMenu') {
    const independent = action === 'createMenu'
    if (!independent && data.accountMenu && ownMenu) return pack(ownMenu)
    const hostName = String(data.hostName || '').trim() || '我'
    const names = cleanNames(data)
    const name = names.name || `${hostName}的菜单`
    let code = ''
    do {
      code = Array.from({ length: 8 }, () => ALPHABET[Math.floor(Math.random() * ALPHABET.length)]).join('')
    } while (rooms[code])
    const annotateList = list => (Array.isArray(list) ? list : []).map(dish => annotateLocalDish(dish, hostName))
    const dayMenus = independent
      ? {}
      : Object.fromEntries(Object.entries(data.dayMenus || {}).map(([date, list]) => [date, annotateList(list)]))
    return saveRoom({
      code,
      ...names,
      name,
      members: [{ id: LOCAL_SELF_ID, name: hostName }],
      ownerId: LOCAL_SELF_ID,
      dishes: independent ? [] : annotateList(data.dishes),
      recipes: annotateList(data.recipes),
      ...(independent || data.accountMenu === true ? { accountMenu: true, dayMenus } : {}),
      ...(independent ? { independent: true } : {}),
      revision: 1,
      selfId: LOCAL_SELF_ID
    })
  }

  const code = extractInviteCode(data.code)
  if (!/^[A-HJ-NP-Z2-9]{8}$/.test(code)) {
    throw makeRoomError('INVALID_CODE', '请输入 8 位菜单邀请码。')
  }
  const room = readRoom(code)
  const member = localMember(room)
  const saveChange = () => {
    room.revision = (room.revision || 1) + 1
    return saveRoom(room)
  }

  if (action === 'preview') {
    const dayKey = /^\d{4}-\d{2}-\d{2}$/.test(data.date) ? data.date : currentWeek().todayKey
    const list = room.accountMenu
      ? (room.dayMenus?.[dayKey] || Object.values(room.dayMenus || {}).flat())
      : (room.dishes || [])
    return {
      code: room.code,
      name: room.name,
      ...roomNames(room),
      ownerName: room.members[0]?.name || '好友',
      ...localMenuInfo(room),
      members: publicMembers(room),
      dishCount: list.length,
      alreadyMember: Boolean(member)
    }
  }

  if (action === 'join') {
    if (member) return pack(room)
    const joinName = String(data.name || '').trim()
    if (!joinName) throw invalid('请填写你的昵称。')
    if (room.members.length >= MAX_MEMBERS) {
      throw makeRoomError('ROOM_FULL', `这个菜单最多支持 ${MAX_MEMBERS} 人协作。`)
    }
    room.members.push({ id: LOCAL_SELF_ID, name: joinName })
    return saveChange()
  }

  if (!member) throw forbidden(mustJoin)
  if (action === 'get') {
    const edit = canEdit(room, member)
    const count = room.members.length
    if (Number.isInteger(data.knownRevision) && data.knownRevision === room.revision &&
        (data.knownMemberCount ?? count) === count && (data.knownCanEdit ?? edit) === edit) {
      return { unchanged: true, code: room.code, revision: room.revision, selfId: LOCAL_SELF_ID, canEdit: edit, memberCount: count }
    }
    return pack(room)
  }

  const owned = ownerIdOf(room) === LOCAL_SELF_ID
  if (action === 'deleteMenu' || action === 'setMemberPermission') {
    if (!owned) throw forbidden('只有菜单管理员可以执行此操作。')
  } else if (!canEdit(room, member)) throw forbidden(READ_ONLY)

  if (action === 'renameMenu') {
    const names = cleanNames(data)
    if (!Object.keys(names).length) throw invalid('请填写要修改的名称。')
    if (names.name === '') throw invalid('请填写菜单名称。')
    if (!Object.entries(names).some(([key, value]) => (room[key] || '') !== value)) return pack(room)
    Object.assign(room, names)
    return saveChange()
  }

  if (action === 'setMemberPermission') {
    if (typeof data.canEdit !== 'boolean') throw invalid('请指定成员编辑权限。')
    if (!data.memberId?.trim?.()) throw invalid('请选择要修改权限的成员。')
    const target = room.members.find(m => m.id === data.memberId)
    if (!target) throw invalid('没有找到该成员。')
    if (target === member) throw invalid('菜单管理员始终拥有编辑权限。')
    if (canEdit(room, target) === data.canEdit) return pack(room)
    target.canEdit = data.canEdit
    return saveChange()
  }

  if (action === 'deleteMenu') {
    rooms[code] = { retired: true }
    writeLocal(LOCAL_ROOMS_KEY, rooms)
    return null
  }

  const dateKey = data.date || currentWeek().todayKey
  const recipes = action.endsWith('Recipe')
  if (recipes) action = action.slice(0, -6)
  let dishes = recipes ? (room.recipes || []) : room.accountMenu ? (room.dayMenus[dateKey] || []) : (room.dishes || [])
  if (recipes && action !== 'add') {
    const target = dishes.find(item => item.id === (data.dish?.id || data.dishId))
    const version = data.dish?.version ?? data.version
    if (!target && action === 'update') throw makeRoomError('DISH_MISSING', '这道菜已被移除，请关闭编辑。')
    if (!target) return pack(room)
    if (version != null && target.version !== version) {
      throw makeRoomError('DISH_CONFLICT', '这道菜刚被其他成员修改，请关闭编辑后重新打开。')
    }
  }

  if (action === 'add') {
    if (!dishes.some(item => item.id === data.dish?.id)) {
      dishes = [...dishes, annotateLocalDish(data.dish, member.name)]
    }
  } else if (action === 'update') {
    dishes = dishes.map(item => {
      if (item.id !== data.dish?.id) return item
      const next = { ...item, ...data.dish, pinned: item.pinned === true, authorId: item.authorId, authorName: item.authorName, version: (item.version || 1) + 1 }
      if (data.dish.photo !== undefined) delete next.photoRef
      if (data.dish.photo === '') delete next.photo
      return next
    })
  } else if (action === 'remove') {
    dishes = dishes.filter(item => item.id !== data.dishId)
  } else if (action === 'setPinned') {
    const target = dishes.find(item => item.id === data.dishId)
    if (target) {
      const updated = { ...target, pinned: Boolean(data.pinned), version: (target.version || 1) + 1 }
      dishes = data.pinned ? [updated, ...dishes.filter(item => item.id !== data.dishId)] : dishes.map(item => item.id === data.dishId ? updated : item)
    }
  } else if (action === 'applyPlan') {
    const kept = dishes.filter(d => d.pinned === true || d.authorId !== LOCAL_SELF_ID || !d.planned)
    const names = new Set(kept.map(d => d.title))
    for (const d of (data.dishes || [])) {
      if (names.has(d.title)) continue
      kept.push(annotateLocalDish({ ...d, planned: true }, member.name))
      names.add(d.title)
    }
    dishes = kept
  }

  if (recipes) room.recipes = dishes
  else if (room.accountMenu) room.dayMenus[dateKey] = dishes
  else room.dishes = dishes
  return saveChange()
}

function isRemoteEnabled() {
  return isCloudEnabled() || api.isConfigured()
}

// Both room services accept these fields. Never send hydrated previews or local paths.
function sharedPhoto({ photoRef, photo }) {
  for (const value of [photoRef, photo]) {
    if (isMediaRef(value)) return value
    if (typeof value === 'string' && value.length <= 4096 &&
      /^(?:cloud:\/\/|\/assets\/|https:\/\/[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?::\d+)?\/)[^\s\\]+$/.test(value)) return value
  }
  if (photo === '') return ''
}

const fields = (item, keys) => Object.fromEntries(keys.split(' ')
  .filter(key => ['string', 'number', 'boolean'].includes(typeof item[key])).map(key => [key, item[key]]))
const ingredient = item => ({ ...fields(item, 'name amount unit'), ...(item.amount === null ? { amount: null } : {}) })
function sharedDish(dish) {
  const photo = sharedPhoto(dish)
  return {
    ...fields(dish, 'id title notes remark backendRecipeId pinned planned version'),
    ...(photo !== undefined ? { photo } : {}),
    ingredients: (dish.ingredients || []).map(ingredient),
    ...(dish.steps ? { steps: dish.steps.map(step => fields(step, 'text phase minutes timer')) } : {})
  }
}

function fridgeEntry(item) {
  const photo = sharedPhoto(item)
  return { ...ingredient(item), ...fields(item, 'storedDate remark kind category status'),
    ...(photo !== undefined && !isDefaultIconRef(photo) ? { photo } : {}) }
}

// Updates carry intent in photo alone. A preview reference may already be stale.
const editFields = ({ photoRef, ...changes }) => changes

function roomPayload(action, data) {
  const payload = action === 'create' || action === 'createMenu'
    ? fields(data, 'hostName name fridgeName recipesName accountMenu') : { ...data }
  if (data.recipes) payload.recipes = data.recipes.map(sharedDish)
  if (data.dayMenus) payload.dayMenus = Object.fromEntries(Object.entries(data.dayMenus)
    .map(([date, list]) => [date, list.map(sharedDish)]))
  if (data.dish) payload.dish = sharedDish(action.startsWith('update') ? editFields(data.dish) : data.dish)
  if (data.dishes && !data.accountMenu) payload.dishes = data.dishes.map(sharedDish)
  if (data.code) delete payload.seed
  else if (data.seed) payload.seed = data.seed.map(fridgeEntry)
  if (data.added) payload.added = data.added.map(fridgeEntry)
  if (data.updated) payload.updated = { originalName: data.updated.originalName, item: fridgeEntry(editFields(data.updated.item)) }
  return payload
}

async function callRoom(action, data) {
  const cloud = isCloudEnabled()
  if (!cloud && !api.isConfigured()) {
    if (config.cloudContainer?.service || config.cloudEnvId || config.apiBaseUrl) {
      throw makeRoomError('ROOM_UNAVAILABLE', '无法连接共享服务，请检查微信版本和网络。')
    }
    return callLocalRoom(action, data)
  }
  const payload = { ...roomPayload(action, data), action }
  let result
  if (cloud) {
    try {
      const response = await wx.cloud.callFunction({ name: 'menuRoom', data: payload })
      result = response?.result
    } catch (_) {
      throw makeRoomError('ROOM_UNAVAILABLE', '暂时无法连接共享菜单，请稍后重试。')
    }
  } else {
    try {
      result = await api.collabRoom(payload)
    } catch (error) {
      throw makeRoomError('ROOM_UNAVAILABLE', error?.message || '暂时无法连接共享菜单，请稍后重试。')
    }
  }

  if (!result || !('room' in result) || result.error) {
    throw makeRoomError(result?.code || 'ROOM_UNAVAILABLE', result?.error || '无法读取共享菜单。')
  }
  return result.room
}

module.exports = {
  DEMO_INVITE,
  READ_ONLY,
  applyFridgeChange,
  extractInviteCode,
  isCloudEnabled,
  isRemoteEnabled,
  confirmedMainRoom,
  menuCatalog,
  sharedDish,
  createRoom: data => callRoom('create', data),
  createMenu: async data => ({ ...await callRoom('createMenu', data), independent: true }),
  listMenus: () => callRoom('listMenus', {}),
  renameMenu: data => callRoom('renameMenu', data),
  setMemberPermission: data => callRoom('setMemberPermission', data),
  deleteMenu: code => callRoom('deleteMenu', { code }),
  previewRoom: data => callRoom('preview', data),
  joinRoom: data => callRoom('join', data),
  getOwnedMenu: () => callRoom('getOwnedMenu', {}),
  deleteAccount: () => callRoom('deleteAccount', {}),
  getRoom: (code, extra) => callRoom('get', typeof code === 'object' && code
    ? { distinguishDeleted: true, ...code }
    : { code, distinguishDeleted: true, ...extra }),
  getFridge: data => callRoom('getFridge', data),
  changeFridge: data => callRoom('changeFridge', data),
  addDish: data => callRoom('add', data),
  updateDish: data => callRoom('update', data),
  addRecipe: data => callRoom('addRecipe', data),
  updateRecipe: data => callRoom('updateRecipe', data),
  removeRecipe: data => callRoom('removeRecipe', data),
  setPinned: data => callRoom('setPinned', data),
  applyPlan: data => callRoom('applyPlan', data),
  removeDish: data => callRoom('remove', data)
}
