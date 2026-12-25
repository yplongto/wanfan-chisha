const rooms = require('./room-client')
const { isUserMediaRef, isMediaRef } = require('./media-sync')

// Only stable cloud references travel with a record. Never share a local preview path.
function stockOf(items = []) {
  return items.filter(item => item.name && /^\d{4}-\d{2}-\d{2}$/.test(item.storedDate))
    .map(({ name, amount, unit, storedDate, photoRef, photo, remark, kind, category, status }) => {
      const ref = [photoRef, photo].find(value => isUserMediaRef(value) && isMediaRef(value))
      return { name, amount, unit, storedDate, ...(ref ? { photo: ref } : {}), ...(remark ? { remark } : {}),
        ...(typeof kind === 'string' ? { kind } : {}), ...(typeof category === 'string' ? { category } : {}),
        ...(typeof status === 'string' ? { status } : {}) }
    })
}

function confirm(title, content, confirmText, cancelText) {
  return new Promise(resolve => wx.showModal({
    title, content, confirmText, cancelText,
    success: result => resolve(result.confirm), fail: () => resolve(false)
  }))
}

async function initialize(room, items, restoring = false) {
  if (!room.accountMenu || !room.ownerId || room.ownerId !== room.selfId || !items.length) return
  const code = room.code
  const current = await rooms.getFridge({ code })
  if (current.revision || current.items.length) return current
  if (!restoring && !await confirm('一起分享冰箱？',
    '将 ' + items.length + ' 种物品及其用量、放入日期、备注和已上传的照片复制到「' + room.name + '」，所有成员可见。个人冰箱保持不变。',
    '一起分享', '只分享菜')) return current
  // Recheck after the modal, including on older servers without conditional writes.
  const latest = await rooms.getFridge({ code })
  if (latest.revision || latest.items.length) return latest
  return rooms.changeFridge({ code, added: items, initializeOnly: true })
}

// Keep the owner's last confirmed shared copy separate from personal data.
// A member can retry a saved menu but cannot rebuild it or inherit the owner's rights.
const key = 'dinner-shared-owner-v1'
function read(code) {
  try {
    const value = wx.getStorageSync(key)
    if (value?.room?.code === code && value.room.selfId && value.room.selfId === value.room.ownerId) return value
  } catch (_) {}
}
function forget(code) {
  try { if (!code || read(code)) wx.removeStorageSync(key) } catch (_) {}
}
// A recreated room can reuse its invitation code but has a different owner member ID.
function previousStock(old, room) {
  return old?.room.selfId !== room.selfId && old?.fridge?.items?.length
    ? stockOf(old.fridge.items) : old?.previous
}

function source(page, room, personal = page.local.fridgeItems) {
  const old = page.local.accountCode === room.code ? read(room.code) : undefined
  return previousStock(old, room) || stockOf(personal)
}

function cache(page, room, fridge) {
  if (!room || page.local.accountCode !== room.code || room.ownerId !== room.selfId || page.data.roomOffline) return
  const old = read(room.code)
  const same = old?.room.selfId === room.selfId
  try {
    const snapshot = fridge || (same && old.fridge) || null
    const previous = snapshot?.revision ? null : previousStock(old, room)
    wx.setStorageSync(key, { room, fridge: snapshot, previous: previous || null })
  } catch (_) {
    page.setData({ roomMessage: '本机空间不足，未能备份共享菜单。' })
  }
}

async function recover() {
  const { room, roomBusy, roomOffline } = this.data
  if (roomBusy || roomOffline !== 'ROOM_NOT_FOUND' || !room?.owned || this.local.accountCode !== room.code) return
  const copy = read(room.code)
  if (!copy || copy.room.selfId !== room.selfId) return
  this.setData({ roomBusy: true })
  try {
    const ok = await confirm('从本机恢复共享菜单？',
      '将恢复上次同步的菜单、拿手菜和冰箱记录。照片需云端文件仍可用，原邀请码可能继续有效，请重新邀请好友。', '恢复共享', '取消')
    if (!ok || this.data.room?.code !== room.code || this.data.room?.selfId !== room.selfId ||
        this.data.roomOffline !== 'ROOM_NOT_FOUND') return
    const items = stockOf(copy.fridge?.items?.length ? copy.fridge.items : copy.previous || [])
    const found = await rooms.getOwnedMenu()
    if (found) {
      if (found.code !== room.code) throw new Error('已有其他共享菜单，请切换菜单查看。')
      const stock = found.selfId !== room.selfId ? await initialize(found, items, true) : undefined
      this.applyRoom(found, stock)
      this.rememberRoom(found)
      return
    }
    const old = copy.room
    const clean = list => list.map(rooms.sharedDish)
    const next = await rooms.createRoom({
      hostName: this.data.nickname || old.members[0].name, name: old.name,
      recipesName: old.recipesName, fridgeName: old.fridgeName, accountMenu: true,
      recipes: clean(old.recipes || []),
      dayMenus: Object.fromEntries(Object.entries(old.dayMenus).map(([day, list]) => [day, clean(list)]))
    })
    const stock = await initialize(next, items, true)
    this.applyRoom(next, stock)
    this.rememberRoom(next)
    wx.showToast({ title: '请重新邀请好友', icon: 'none' })
  } catch (error) {
    wx.showToast({ title: error.message || '恢复失败，请重试', icon: 'none' })
  } finally {
    this.setData({ roomBusy: false })
  }
}

module.exports = { source, initialize, read, forget, cache, recover }
