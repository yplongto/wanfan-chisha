const api = require('./backend-client')
const LOCAL_ROOMS_KEY = 'wanfan_local_collab_rooms_v1'
const LOCAL_FRIDGES_KEY = 'wanfan_local_collab_fridges_v1'
const ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
const DEMO_INVITE = 'TABLE628'
const LOCAL_SELF_ID = 'local-self'
const LOCAL_HOST_ID = 'local-host'
const MAX_MEMBERS = 30

function todayKeyString() {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}

function deepCopy(value) {
  return JSON.parse(JSON.stringify(value))
}

function makeRoomError(code, message) {
  const error = new Error(message)
  error.code = code
  return error
}

/**
 * 从任意输入文本、邀请口令或链接（如 `?code=TABLE628`）中智能提取 8 位有效邀请码
 */
function extractInviteCode(raw) {
  const text = String(raw || '').trim()
  if (!text) return ''
  const queryMatch = text.match(/[?&]code=([A-Za-z0-9]{6,12})/i)
  if (queryMatch) return queryMatch[1].toUpperCase().replace(/[^A-HJ-NP-Z2-9]/g, '').slice(0, 8)
  const upper = text.toUpperCase()
  const exactMatch = upper.match(/(?<![A-Z0-9])[A-HJ-NP-Z2-9]{8}(?![A-Z0-9])/)
  if (exactMatch) return exactMatch[0]
  const loose = upper.replace(/[^A-HJ-NP-Z2-9]/g, '')
  return loose.slice(0, 8)
}

function isCloudEnabled() {
  if (typeof wx === 'undefined' || !wx.cloud) return false
  try {
    if (typeof getApp === 'function') {
      const app = getApp()
      if (app?.globalData && app.globalData.cloudReady === false) return false
    }
  } catch (_) {
    // 忽略 getApp 未就绪异常
  }
  return true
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
      [todayKeyString()]: [
        {
          id: 'demo-braised-tofu',
          title: '葱烧豆腐',
          photo: '/assets/dishes/hz0015.jpg',
          remark: '少油多葱，配米饭超香',
          notes: '1. 豆腐切块煎至两面金黄，加生抽蚝油葱段焖 3 分钟收汁。',
          ingredients: [
            { name: '豆腐', amount: 300, unit: '克' },
            { name: '葱', amount: 2, unit: '根' }
          ],
          authorId: LOCAL_HOST_ID,
          authorName: '小岑',
          version: 1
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
          ],
          authorId: LOCAL_HOST_ID,
          authorName: '小岑',
          version: 1
        }
      ]
    },
    revision: 1,
    selfId: LOCAL_SELF_ID
  }
}

function readLocalRooms() {
  let rooms = {}
  try {
    rooms = wx.getStorageSync(LOCAL_ROOMS_KEY) || {}
  } catch (_) {
    rooms = {}
  }
  if (!rooms[DEMO_INVITE]) {
    rooms[DEMO_INVITE] = createDemoRoom()
    try { wx.setStorageSync(LOCAL_ROOMS_KEY, rooms) } catch (_) {}
  }
  return rooms
}

function writeLocalRooms(rooms) {
  try { wx.setStorageSync(LOCAL_ROOMS_KEY, rooms) } catch (_) {}
}

function readLocalFridges() {
  try { return wx.getStorageSync(LOCAL_FRIDGES_KEY) || {} } catch (_) { return {} }
}

function writeLocalFridges(fridges) {
  try { wx.setStorageSync(LOCAL_FRIDGES_KEY, fridges) } catch (_) {}
}

function annotateLocalDish(dish, authorName, overrides = {}) {
  return {
    ...dish,
    id: dish.id || ('d-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 7)),
    authorId: overrides.authorId || LOCAL_SELF_ID,
    authorName,
    version: overrides.version || 1
  }
}

function callLocalRoom(action, data = {}) {
  const rooms = readLocalRooms()
  const activeRooms = Object.values(rooms).filter(item => item && !item.retired)
  const ownerIdOf = room => room.ownerId || room.members[0]?.id
  const pack = room => {
    const { independent, ...rest } = room
    return deepCopy({ ...rest, recipes: room.recipes || [], ownerId: ownerIdOf(room), selfId: LOCAL_SELF_ID })
  }
  const saveRoom = room => {
    rooms[room.code] = room
    writeLocalRooms(rooms)
    return pack(room)
  }

  if (action === 'getFridge') {
    const fridges = readLocalFridges()
    const key = data.code ? String(data.code).toUpperCase() : 'personal'
    if (!fridges[key] && !data.code && Array.isArray(data.seed) && data.seed.length) {
      fridges[key] = { items: deepCopy(data.seed), revision: 1 }
      writeLocalFridges(fridges)
    }
    return deepCopy(fridges[key] || { items: [], revision: 0 })
  }

  if (action === 'changeFridge') {
    const fridges = readLocalFridges()
    const key = data.code ? String(data.code).toUpperCase() : 'personal'
    const current = fridges[key] || { items: [], revision: 0 }
    const byName = new Map((current.items || []).map(item => [item.name, item]))
    if (Array.isArray(data.added)) {
      for (const item of data.added) {
        if (!item?.name) continue
        const prev = byName.get(item.name)
        byName.set(item.name, { ...prev, ...item })
      }
    }
    if (data.removed) byName.delete(data.removed)
    const next = { items: [...byName.values()], revision: (current.revision || 0) + 1 }
    fridges[key] = next
    writeLocalFridges(fridges)
    return deepCopy(next)
  }

  const ownMenu = activeRooms.find(room => room.accountMenu && ownerIdOf(room) === LOCAL_SELF_ID && !room.independent)
  if (action === 'getOwnedMenu') return ownMenu ? pack(ownMenu) : null
  if (action === 'listMenus') {
    return activeRooms
      .filter(room => room.members.some(m => m.id === LOCAL_SELF_ID))
      .map(room => ({ code: room.code, name: room.name, owned: ownerIdOf(room) === LOCAL_SELF_ID }))
  }
  if (action === 'deleteAccount') {
    for (const room of activeRooms) {
      if (!room.members.some(m => m.id === LOCAL_SELF_ID)) continue
      if (ownerIdOf(room) === LOCAL_SELF_ID || room.members.length <= 1) {
        rooms[room.code] = { retired: true }
      } else {
        room.members = room.members.filter(m => m.id !== LOCAL_SELF_ID)
        room.recipes = (room.recipes || []).filter(dish => dish.authorId !== LOCAL_SELF_ID)
        room.revision = (room.revision || 1) + 1
      }
    }
    writeLocalRooms(rooms)
    return null
  }

  if (action === 'create' || action === 'createMenu') {
    const independent = action === 'createMenu'
    if (!independent && data.accountMenu && ownMenu) return pack(ownMenu)
    const hostName = String(data.hostName || '').trim() || '我'
    const name = String(data.name || '').trim() || `${hostName}的菜单`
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
      name,
      members: [{ id: LOCAL_SELF_ID, name: hostName }],
      ownerId: LOCAL_SELF_ID,
      dishes: independent ? [] : annotateList(data.dishes),
      recipes: annotateList(data.recipes),
      accountMenu: true,
      dayMenus,
      ...(independent ? { independent: true } : {}),
      revision: 1,
      selfId: LOCAL_SELF_ID
    })
  }

  const code = extractInviteCode(data.code)
  if (!/^[A-HJ-NP-Z2-9]{8}$/.test(code)) {
    throw makeRoomError('INVALID_CODE', '请输入 8 位菜单邀请码。')
  }
  const room = rooms[code]
  if (!room || room.retired) {
    throw makeRoomError('ROOM_NOT_FOUND', `没有找到这个共享菜单，可试试示例码 ${DEMO_INVITE} 或检查邀请码是否正确。`)
  }
  const member = room.members.find(entry => entry.id === LOCAL_SELF_ID)

  if (action === 'preview') {
    const dayKey = typeof data.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(data.date) ? data.date : todayKeyString()
    const list = room.accountMenu
      ? (room.dayMenus?.[dayKey] || Object.values(room.dayMenus || {}).flat())
      : (room.dishes || [])
    return {
      code: room.code,
      name: room.name,
      ownerName: room.members[0]?.name || '好友',
      memberCount: room.members.length,
      members: room.members.map(({ id, name }) => ({ id, name })),
      dishCount: list.length,
      alreadyMember: Boolean(member),
      accountMenu: Boolean(room.accountMenu)
    }
  }

  if (action === 'join') {
    if (member) return pack(room)
    const joinName = String(data.name || '').trim()
    if (!joinName) throw makeRoomError('INVALID_INPUT', '请填写你的昵称。')
    if (room.members.length >= MAX_MEMBERS) {
      throw makeRoomError('ROOM_FULL', `这个菜单最多支持 ${MAX_MEMBERS} 人协作。`)
    }
    room.members.push({ id: LOCAL_SELF_ID, name: joinName })
    room.revision = (room.revision || 1) + 1
    return saveRoom(room)
  }

  if (!member) throw makeRoomError('ROOM_FORBIDDEN', '请先接受邀请加入共享菜单。')
  if (action === 'get') return pack(room)

  if (action === 'renameMenu') {
    if (ownerIdOf(room) !== LOCAL_SELF_ID) throw makeRoomError('ROOM_FORBIDDEN', '只有菜单管理员可以修改名称。')
    const nextName = String(data.name || '').trim()
    if (!nextName) throw makeRoomError('INVALID_INPUT', '请填写菜单名称。')
    room.name = nextName
    room.revision = (room.revision || 1) + 1
    return saveRoom(room)
  }

  if (action === 'deleteMenu') {
    if (ownerIdOf(room) !== LOCAL_SELF_ID) throw makeRoomError('ROOM_FORBIDDEN', '只有菜单管理员可以删除菜单。')
    rooms[code] = { retired: true }
    writeLocalRooms(rooms)
    return null
  }

  const dateKey = data.date || todayKeyString()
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
      if (!data.dish.photo) delete next.photo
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
  room.revision = (room.revision || 1) + 1
  return saveRoom(room)
}

function isRemoteEnabled() {
  return isCloudEnabled() || api.isConfigured()
}

async function callRoom(action, data) {
  let result
  if (isCloudEnabled()) {
    try {
      const response = await wx.cloud.callFunction({ name: 'menuRoom', data: { ...data, action } })
      result = response?.result
    } catch (_) {
      throw makeRoomError('ROOM_UNAVAILABLE', '暂时无法连接共享菜单，请稍后重试。')
    }
  } else if (api.isConfigured()) {
    try {
      result = await api.collabRoom({ ...data, action })
    } catch (error) {
      throw makeRoomError('ROOM_UNAVAILABLE', error?.message || '暂时无法连接共享菜单，请稍后重试。')
    }
  } else {
    return callLocalRoom(action, data)
  }

  if (!result || !('room' in result) || result.error) {
    throw makeRoomError(result?.code || 'ROOM_UNAVAILABLE', result?.error || '无法读取共享菜单。')
  }
  return result.room
}

module.exports = {
  DEMO_INVITE,
  extractInviteCode,
  isCloudEnabled,
  isRemoteEnabled,
  createRoom: data => callRoom('create', data),
  createMenu: data => callRoom('createMenu', data),
  listMenus: () => callRoom('listMenus', {}),
  renameMenu: data => callRoom('renameMenu', data),
  deleteMenu: code => callRoom('deleteMenu', { code }),
  previewRoom: data => callRoom('preview', data),
  joinRoom: data => callRoom('join', data),
  getOwnedMenu: () => callRoom('getOwnedMenu', {}),
  deleteAccount: () => callRoom('deleteAccount', {}),
  getRoom: code => callRoom('get', { code }),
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
