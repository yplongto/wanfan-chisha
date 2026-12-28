const { analyzeText, normalizeIngredients } = require('./ingredients')
const rooms = require('./room-client')
const shared = require('./shared-stock')
const mediaSync = require('./media-sync')
const review = require('./photo-review')
const { mergeFridgeSafety } = require('./agent-delta')
const quickFoods = ['鸡蛋4个', '番茄3颗', '青菜250g', '牛腩350g', '嫩豆腐300g']
const reminders = { 肉禽: 1, 水产: 1, 蛋奶豆品: 3, 蔬菜菌菇: 3, 水果: 3 }
const photoKey = item => item.photoRef || item.photo || ''
function daysStored(storedDate, today) {
 if (!/^\d{4}-\d{2}-\d{2}$/.test(storedDate) || !/^\d{4}-\d{2}-\d{2}$/.test(today) || storedDate > today) return null
 const start = Date.parse(storedDate + 'T00:00:00Z')
 const end = Date.parse(today + 'T00:00:00Z')
 if (!Number.isFinite(start) || !Number.isFinite(end) || !new Date(start).toISOString().startsWith(storedDate)) return null
 return Math.round((end - start) / 86400000)
}
function storageAge(days) {
 if (days === null) return '未记录放入日期'
 if (days === 0) return '今天放入'
 if (days === 1) return '昨天放入'
 return `已存 ${days} 天`
}
const fridgeArtRules = [
 [/^奶白菜$/, 'bokchoy'], [/^鱼腥草$/, 'lettuce'], [/^西瓜$/, 'strawberry'], [/^南瓜$/, 'pumpkin'],
 [/番茄|西红柿|圣女果/, 'tomato'],
 [/小米辣|椒/, 'pepper'],
 [/蛋/, 'egg'],
 [/豆浆|炼乳|果汁|饮品|奶/, 'milk'],
 [/豆腐|千张|百叶|豆干|香干|腐竹|豆皮|芝士|奶酪|黄油|魔芋/, 'tofu'],
 [/口蘑|木耳|银耳|竹荪|菇|菌/, 'mushroom'],
 [/青菜|小白菜|上海青|油菜|鸡毛菜|菜心|芥蓝|奶白菜|苋菜|豌豆尖|豆苗/, 'bokchoy'],
 [/面条|挂面|拉面|乌冬|意面|粉丝|粉条|米线|河粉|米粉|饺子|水饺|馄饨|云吞|抄手|包子|馒头|花卷|吐司|面包|年糕|米饭|大米|小米|燕麦/, 'noodle'],
 [/排骨|仔排|肋排|大骨|筒骨|棒骨|猪蹄|猪脚|羊排/, 'ribs'],
 [/香肠|腊肠|火腿|烤肠|热狗|午餐肉|肉丸|丸子|贡丸/, 'sausage'],
 [/牛肉|牛腩|牛腱|牛里脊|牛肋条|肥牛|牛柳|牛排|羊肉|羊腿/, 'beef'],
 [/琵琶腿|鸡|鸭|鹅|鸽/, 'chicken'],
 [/五花肉|里脊|梅花肉|前腿肉|后腿肉|肉丝|肉片|肉末|肉馅|瘦肉|培根|腊肉|咸肉|肥肠|猪/, 'pork'],
 [/虾|蟹|蛤|花甲|扇贝|生蚝|牡蛎|蛏|鱿鱼|八爪鱼|墨鱼|鲍鱼|海鲜/, 'shrimp'],
 [/鱼|鳗|鳝/, 'fish'],
 [/土豆|马铃薯|洋芋|红薯|地瓜|紫薯|芋头|芋艿/, 'potato'],
 [/胡萝卜|红萝卜/, 'carrot'],
 [/藕/, 'lotus_root'],
 [/萝卜|山药|冬瓜|茭白|笋/, 'radish'],
 [/茄/, 'eggplant'],
 [/西兰花|花菜|菜花/, 'broccoli'],
 [/西葫芦|秋葵|豆角|四季豆|豇豆|荷兰豆|毛豆|豌豆|瓜/, 'cucumber'],
 [/玉米|板栗|栗子/, 'corn'],
 [/南瓜/, 'pumpkin'],
 [/洋葱|红葱头/, 'onion'],
 [/蒜苗|蒜苔|蒜薹|韭菜|韭黄|芹菜|西芹|香菜|芦笋|空心菜|葱/, 'scallion'],
 [/蒜/, 'garlic'],
 [/姜/, 'ginger'],
 [/草莓|苹果|橙|橘|桔|柚|梨|桃|葡萄|提子|蓝莓|车厘子|西瓜|芒果|香蕉|柠檬|百香果|火龙果|牛油果|水果/, 'strawberry'],
 [/菠菜/, 'spinach'],
 [/生菜|油麦菜|苦菊|茼蒿/, 'lettuce'],
 [/娃娃菜|黄芽白|白菜/, 'baby_cabbage'],
 [/包菜|卷心菜|圆白菜|莲花白|甘蓝/, 'cabbage'],
 [/面/, 'noodle'],
 [/牛|羊/, 'beef'],
 [/肉/, 'pork']
]
function fridgeIllustration(name) {
 const clean = String(name || '').trim()
 for (const [pattern, file] of fridgeArtRules) {
  if (pattern.test(clean)) return `/assets/fridge/${file}.jpg`
 }
 return '/assets/fridge/cabbage.jpg'
}
function fridgeMark(name) {
 if (/牛奶|酸奶|豆浆|奶油|椰奶/.test(name)) return '🥛'
 if (/鸡蛋|鸭蛋|鹌鹑蛋/.test(name)) return '🥚'
 if (/番茄|西红柿/.test(name)) return '🍅'
 if (/豆腐|豆干|芝士|奶酪/.test(name)) return '🧈'
 if (/菇|菌|口蘑/.test(name)) return '🍄'
 if (/鸡|鸭/.test(name)) return '🍗'
 if (/猪|五花|排骨|牛|羊/.test(name)) return '🥩'
 if (/鱼|虾|蟹|鱿鱼|蛤|扇贝|生蚝/.test(name)) return '🐟'
 if (/菜|葱|蒜|芹|瓜|椒|茄|西兰花|菠菜|生菜|笋|菇/.test(name)) return '🥬'
 return '🥕'
}
function fridgeCategory(item) {
 const kind = review.describe(item.name).kind
 if ([kind, item.kind, item.category].includes('生活用品')) return '生活用品'
 if (/菇|菌|口蘑|鱼腥草|土豆/.test(item.name)) return '蔬菜菌菇'
 if (kind === '待分类' && /猪|羊|牛腱|小排|鹅|鸭肉/.test(item.name)) return '肉禽'
 return kind === '待分类' && reminders[item.category] ? item.category : kind
}
function isEdibleFridgeItem(item, today) {
 if (!item?.name || [item.rawStatus, item.status, item.freshness].includes('review') ||
  /变质|发霉|腐烂|发臭|过期|坏了|不可食用|不能吃/.test(item.remark)) return false
 const kind = fridgeCategory(item)
 return kind !== '生活用品' && !(daysStored(item.storedDate, today) >= reminders[kind] + 2)
}
function inventoryDisplay(items, today) {
 return items.map(item => {
  const kind = fridgeCategory(item)
  const age = daysStored(item.storedDate, today)
  const remindAfter = reminders[kind]
  const rawStatus = item.rawStatus ?? item.status ?? ''
  const freshness = age === null ? 'unknown' : age >= remindAfter + 2 ? 'review' : age >= remindAfter ? 'priority' : 'fresh'
  const ageText = storageAge(age)
  const shelfLabel = remindAfter
   ? (age === 0 ? `${remindAfter}天提醒` : `${remindAfter}天提醒 · ${ageText}`)
   : ageText
  return {
   ...item,
   quantity: item.amount ? `${item.amount}${item.unit}` : '',
   remark: String(item.remark || '').trim(),
   category: kind === '待分类' ? '其他食材' : kind,
   mark: fridgeMark(item.name || ''),
   art: fridgeIllustration(item.name || ''),
   age,
   ageLabel: ageText,
   shelfLabel,
   rawStatus, freshness, status: rawStatus === 'review' ? 'review' : freshness
  }
 }).sort((a, b) => {
  const order = { priority: 0, review: 1, fresh: 2, unknown: 3 }
  return order[a.status] - order[b.status] || (b.age ?? -1) - (a.age ?? -1)
 })
}
function readFridgeText(text, limit = 80) {
 const rows = text.split(/[\n,，、；;]+/).flatMap(raw => {
  const part = raw.trim()
  if (!part) return []
  const parsed = analyzeText(part, 81)
  if (parsed.some(i => i.amount) || /适量|少许|放入|加入/.test(part) && parsed.length) return parsed
  return Array.from(part).length <= 30 ? [{ name: part }] : parsed
 })
 return normalizeIngredients(rows, limit)
}
function syncStock(page) {
 page.skippedIngredients ||= new Set()
 if (page.syncShoppingView) page.syncShoppingView()
 else page.applyDishes(page.activeMenuDishes())
}
const similarFoods = [
 ['番茄', '苹果', '彩椒'], ['黄瓜', '丝瓜', '西葫芦'], ['西兰花', '菜花'],
 ['柠檬', '橙子', '青柠'], ['土豆', '红薯', '芋头'], ['生菜', '青菜', '菠菜']
]
const fridgeDraft = {
 fridgeText: '',
 fridgeCandidates: [],
 fridgeRemark: '',
 fridgePhoto: '',
 fridgePhotoRef: '',
 editingFridgeName: '',
 fridgeMessage: ''
}
const fridgeData = {
 ...fridgeDraft,
 fridgeItems: [],
 fridgePresets: quickFoods,
 fridgeStoredDate: '',
 fridgeDateLabel: '今天放入',
 fridgeBusy: false,
 offerStock: false,
 fridgeStatus: 'ready'
}
const fridgeControls = {
 localFoodAlternatives(name) {
  const group = similarFoods.find(names => names.includes(name))
  return group ? group.filter(other => other !== name) : []
 },
 usesCloudFridge() {
  return this.data.signedIn && (this.data.cloudReady || Boolean(this.data.room))
 },
 canEditFridge(removing = false) {
  if (!removing && this.fridgeScope?.removing?.size) {
   wx.showToast({ title: '正在移除食材，请稍候', icon: 'none' })
   return false
  }
  const { fridgeStatus, fridgeBusy, accountBusy } = this.data
  return this.canEditActiveMenu() && fridgeStatus === 'ready' && !fridgeBusy && !accountBusy && !this.data.saving
 },
 resetFridge(snapshot, opts = {}) {
  if (this.data.editorTarget === 'fridge') this.releaseCapture()
  this.householdNames = null
  this.fridgeScope = {}
  this.fridgeCommit = null
  this.fridgeRead = this.fridgeWrite = this.editBase = null
  const online = this.usesCloudFridge()
  this.fridgeRevision = online ? null : 0
  this.fridgePollFailures = 0
  this.fridgeSyncedAt = 0
  const draftReset = {
   offerStock: false, ...fridgeDraft, fridgeBusy: false,
   ...(this.data.editorTarget === 'fridge' ? { editor: false, processingPhoto: false } : {})
  }
  const snapRev = snapshot && typeof snapshot.revision === 'string' && /^\d+$/.test(snapshot.revision)
   ? Number(snapshot.revision) : snapshot?.revision
  if (online && snapshot && Array.isArray(snapshot.items) && Number.isInteger(snapRev)) {
   this.applyFridgeSnapshot(snapshot, { ...opts, extraPatch: draftReset })
   return
  }
  this.setData({
   ...this.fridgeDateData(this.data.todayKey, online ? [] : this.local.fridgeItems, this.data.todayKey),
   fridgeStatus: online ? 'loading' : 'ready', ...draftReset
  })
  if (online && snapshot) this.applyFridgeSnapshot(snapshot, opts)
  else if (online) this.refreshFridge()
 },
 async refreshFridge(force) {
  const editing = () => this.data.editor && force !== true
  if (editing() || this.data.roomOffline || !this.fridgeScope || !this.usesCloudFridge() || this.fridgeRead || this.fridgeWrite || this.data.accountBusy) return
  const request = {}
  this.fridgeRead = request
  const { room, fridgeStatus } = this.data
  if (fridgeStatus === 'error') this.setData({ fridgeStatus: 'loading' })
  const seed = !room && !this.local.fridgeCloudMigrated && this.local.fridgeItems?.length
   ? this.local.fridgeItems : undefined
  const shortCircuit = !seed && fridgeStatus === 'ready' && !this.data.roomOffline && Number.isInteger(this.fridgeRevision)
  try {
   const snapshot = await rooms.getFridge({
    ...(room ? { code: room.code } : {}),
    ...(seed ? { seed } : {}),
    ...(shortCircuit ? { knownRevision: this.fridgeRevision } : {})
   })
   if (this.fridgeRead !== request || editing()) return
   if (seed) this.saveLocal({ fridgeCloudMigrated: true })
   if (shortCircuit && snapshot?.unchanged === true) {
    this.fridgePollFailures = 0
    this.fridgeSyncedAt = Date.now()
    return
   }
   this.applyFridgeSnapshot(snapshot)
  } catch (error) {
   if (this.fridgeRead !== request || editing()) return
   if (room && fridgeStatus === 'ready' && this.fridgeRevision != null && !this.isTerminalRoomError(error.code)) {
    this.fridgePollFailures = (this.fridgePollFailures || 0) + 1
    if (this.fridgePollFailures < 3) return
   }
   this.setData({ fridgeStatus: 'error' })
  } finally {
   if (this.fridgeRead === request) this.fridgeRead = null
  }
 },
 applyFridgeSnapshot({ items, revision }, { skipSync = false, extraPatch = null } = {}) {
  if (typeof revision === 'string' && /^\d+$/.test(revision)) revision = Number(revision)
  if (!Array.isArray(items) || !Number.isSafeInteger(revision) || revision < 0) {
   throw new Error('冰箱数据尚未同步，请稍后重试。')
  }
  if (revision < this.fridgeRevision) return
  this.fridgePollFailures = 0
  this.fridgeSyncedAt = Date.now()
  if (revision === this.fridgeRevision && this.data.fridgeStatus === 'ready') return
  this.fridgeRevision = revision
  const room = this.fullRoom?.() || this.data.room
  const offerStock = Boolean(room?.owned && room.accountMenu && !revision && !items.length && shared.source(this, room).length)
  const view = this.fridgeDateData(this.data.todayKey, items, extraPatch ? this.data.todayKey : this.data.fridgeStoredDate)
  this.setData({ ...(extraPatch || {}), ...(this.data.editor && !extraPatch?.editor ? { fridgeItems: view.fridgeItems } : view), offerStock, fridgeStatus: 'ready' })
  if (room) shared.cache(this, room, { items, revision })
  if (!skipSync) {
   syncStock(this)
   this.loadShoppingOffers()
  }
 },
 async importPersonalStock() {
  const { room, offerStock, roomBusy } = this.data
  if (!offerStock || roomBusy || !room?.owned || !this.canEditFridge()) return
  const scope = this.fridgeScope
  this.fridgeRead = null
  this.fridgeWrite = scope
  this.setData({ fridgeBusy: true, roomBusy: true, fridgeMessage: '' })
  try {
   const stock = await shared.initialize(room, shared.source(this, room))
   if (scope === this.fridgeScope && stock) this.applyFridgeSnapshot(stock)
  } catch (error) {
   if (scope === this.fridgeScope) this.setData({ fridgeMessage: error.message || '未能复制，请重试。' })
  } finally {
   this.fridgeWrite = null
   this.setData({ fridgeBusy: false, roomBusy: false })
   this.finishView?.()
  }
 },
 fridgeDateData(today, items = this.data.fridgeItems, selected = this.data.fridgeStoredDate) {
  const keepDate = selected !== this.data.todayKey && daysStored(selected, today) !== null
  const fridgeStoredDate = keepDate ? selected : today
  const scope = this.fridgeScope
  const view = this.fridgePhotoView = {}
  const rows = inventoryDisplay(Array.isArray(items) ? items.filter(i => !scope?.removing?.has(i.name)) : [], today)
  if (scope?.stock || scope?.examples || scope?.packageNames) {
   const names = new Set(rows.map(row => row.name))
   scope.packageNames?.forEach(({ name }, key) => {
    if (!names.has(name)) scope.packageNames.delete(key)
   })
   if (scope.examples) scope.examples = scope.examples.filter(row => names.has(row.name))
   if (scope.stock) scope.stock = scope.stock.filter(row => names.has(row.name))
  }
  const isCurrent = () => !this.unloaded && scope === this.fridgeScope && view === this.fridgePhotoView
  const fridgeItems = mediaSync.hydratePhotoItems(rows.map(({ photo, photoRef, ...item }) => {
   const ref = photoRef || photo
   return ref && !mediaSync.isDefaultIconRef(ref) && !ref.startsWith('/assets/') ? { ...item, photo: ref } : item
  }), fridgeItems => {
   if (isCurrent() && this.data.fridgeStatus === 'ready') {
    this.setData({ fridgeItems })
   }
  }, isCurrent)
  return {
   fridgeItems,
   fridgeStoredDate,
   fridgeDateLabel: this.fridgeDateLabel(fridgeStoredDate, today)
  }
 },
 fridgeDateLabel(date, today) {
  const age = daysStored(date, today)
  if (age === 0 || age === 1) return storageAge(age)
  const [, month, day] = date.split('-')
  return `${Number(month)}月${Number(day)}日放入`
 },
 pickFridgeDate(event) {
  const date = event.detail.value
  const { todayKey } = this.data
  if (!this.canEditFridge() || daysStored(date, todayKey) === null) return
  this.setData({ fridgeStoredDate: date, fridgeDateLabel: this.fridgeDateLabel(date, todayKey) })
 },
 fridgePlanItems() {
  return (this.data.fridgeItems || []).filter(item => isEdibleFridgeItem(item, this.data.todayKey))
 },
 fridgePlanInputs() {
  const food = this.fridgePlanItems()
  return {
   fridgeNames: food.map(item => item.name),
   priorityFridgeNames: food.filter(item => item.status === 'priority' || item.freshness === 'priority').map(item => item.name)
  }
 },
 editFridgeText(event) {
  this.setData({ fridgeText: event.detail.value, fridgeMessage: '' })
 },
 editFridgeRemark(event) {
  this.setData({ fridgeRemark: event.detail.value, fridgeMessage: '' })
 },
 editFridgeItem(event) {
  if (!this.requireMenuEditor() || !this.canEditFridge()) return
  const item = this.data.fridgeItems.find(item => item.name === event.currentTarget.dataset.name)
  if (!item) return
  const { todayKey } = this.data
  const fridgeStoredDate = item.storedDate || todayKey
  this.editRevision = this.fridgeRevision
  const ref = photoKey(item)
  this.editBase = { ...item, storedDate: fridgeStoredDate, photo: ref }
  const fridgePhotoRef = mediaSync.isDefaultIconRef(ref) || ref.startsWith('/assets/') ? '' : ref
  this.releaseCapture()
  this.householdNames = null
  this.setData({
   ...fridgeDraft,
   editor: true, editorTarget: 'fridge', editorMode: 'text', editingFridgeName: item.name,
   fridgeText: item.name + (item.quantity ? ' ' + item.quantity : ''), fridgeRemark: item.remark || '',
   fridgeStoredDate, fridgeDateLabel: this.fridgeDateLabel(fridgeStoredDate, todayKey),
   fridgePhoto: fridgePhotoRef ? item.photo : '', fridgePhotoRef, fridgeMessage: ''
  })
 },
 async saveEditedFridgeItem() {
  const { editingFridgeName, fridgeText, fridgePhoto, fridgePhotoRef, fridgeRemark, fridgeStoredDate } = this.data
  const raw = fridgeText.trim()
  const rows = readFridgeText(raw)
  const plain = /^([^\n,，、;；]+?)\s*(\d+(?:\.\d+)?)\s*([^\s\d,，、;；]*)$/.exec(raw)
  if (rows.length !== 1 || /[\n,，、;；]/.test(raw) || Number(plain?.[2]) > 1000000 || plain?.[3].length > 16) {
   return this.setData({ fridgeMessage: '请填写一项食材的名称和用量。' })
  }
  const { name, amount, unit } = !rows[0].amount && plain
   ? { name: plain[1], amount: Number(plain[2]), unit: plain[3] } : rows[0]
  this.stopPhotoScan()
  const scope = this.fridgeScope
  const photo = this.captureDraft ? fridgePhotoRef || await this.prepareFridgePhoto(fridgePhoto) : undefined
  if (photo === null || scope !== this.fridgeScope) return false
  return this.changeFridge({ updated: { originalName: editingFridgeName, item: {
   name, amount: amount || null, unit, storedDate: fridgeStoredDate, remark: fridgeRemark.trim(),
   ...this.editedPhotoFields(photo)
  } } })
 },
 async prepareFridgePhoto(photo) {
  if (!photo || mediaSync.isMediaRef(photo)) return photo || ''
  const scope = this.fridgeScope
  const draft = this.captureDraft
  this.setData({ fridgeBusy: true, fridgeMessage: '' })
  try {
   photo = await this.saveCapturePhoto(photo)
   return scope === this.fridgeScope && this.captureDraft === draft ? photo : null
  } catch (error) {
   if (scope === this.fridgeScope && this.captureDraft === draft) this.setData({ fridgeMessage: error.message || '无法保存照片，请重试。' })
   return null
  } finally {
   if (scope === this.fridgeScope) this.setData({ fridgeBusy: false })
  }
 },
 async addFridgeItems(added, photo = '', remark = '') {
  if (!this.requireMenuEditor() || !this.canEditFridge() || this.fridgeWrite) return false
  if (added.length > 80 || readFridgeText(this.data.fridgeText || '', 81).length > 80) {
   this.setData({ fridgeMessage: '一次最多放入 80 项，请分批录入。' })
   return false
  }
  this.stopPhotoScan()
  const scope = this.fridgeScope
  const storedDate = this.data.fridgeStoredDate
  if (photo) {
   photo = await this.prepareFridgePhoto(photo)
   if (photo === null || scope !== this.fridgeScope) return false
  }
  const cleanRemark = String(remark || '').trim().slice(0, 200)
  return this.changeFridge({
   added: added.map(item => {
    const { name, amount, unit, remark: itemRemark } = item
    const note = String(itemRemark || cleanRemark || '').trim().slice(0, 200)
    return {
     name, amount, unit, storedDate, ...mergeFridgeSafety(item),
     ...(photo ? { photo } : {}),
     ...(note ? { remark: note } : {})
    }
   })
  })
 },
 removeFridgeItem(event) {
  if (!this.requireMenuEditor() || !this.canEditFridge(true)) return
  const removed = event.currentTarget.dataset.name
  const scope = this.fridgeScope ||= {}
  const rows = this.data.fridgeItems
  const index = rows.findIndex(i => i.name === removed)
  if (index < 0) return
  const pending = scope.removing ||= new Map()
  const target = { item: rows[index], baseRevision: this.fridgeRevision }
  pending.set(removed, target)
  this.fridgePhotoView = null
  this.setData({ fridgeItems: rows.filter(i => i.name !== removed) })
  syncStock(this)
  const previous = scope.tail
  const run = async () => {
   if (previous) await previous
   if (scope !== this.fridgeScope || pending.get(removed) !== target) return false
   const ok = await this.changeFridge({ removed }, scope.deleteRevision ?? target.baseRevision)
   if (ok) scope.deleteRevision = this.fridgeRevision
   const rollback = pending.delete(removed)
   if (scope === this.fridgeScope && !ok) {
    if (rollback) {
     const fridgeItems = this.data.fridgeItems.slice()
     if (!fridgeItems.some(i => i.name === removed)) fridgeItems.splice(Math.min(index, fridgeItems.length), 0, rows[index])
     this.setData({ fridgeItems })
     syncStock(this)
    }
    wx.showToast({ title: this.data.fridgeMessage || '移除失败，请重试', icon: 'none' })
   }
   if (!pending.size) scope.tail = scope.deleteRevision = null
   return ok
  }
  return scope.tail = run()
 },
 async changeFridge(change, revision, retry = true) {
  if (!this.requireMenuEditor() || !this.canEditFridge(!!change.removed) || this.fridgeWrite) return false
  const intent = change
  if (change.updated) {
   const { originalName, item } = change.updated
   const live = this.data.fridgeItems.find(i => i.name === originalName)
   const base = this.editBase
   if (!live) return this.setData({ fridgeMessage: '食材已移除，请关闭后核对。' })
   const merged = { ...item, ...mergeFridgeSafety(live, item) }
   if (base && base.name === originalName) {
    const value = (row, key) => key === 'photo' ? photoKey(row)
     : row[key] ?? (key === 'storedDate' ? base.storedDate : key === 'amount' ? null : '')
    for (const keys of [['amount', 'unit'], ['remark'], ['storedDate'], ['photo']]) {
     const same = (a, b) => keys.every(k => value(a, k) === value(b, k))
     if (keys[0] === 'photo' && (item.photo == null || same(base, item))) delete merged.photo
     else if (same(base, item)) keys.forEach(k => { merged[k] = value(live, k) })
     else if (!same(base, live) && !same(live, item)) {
      this.setData({ fridgeMessage: '同一字段已被修改，请关闭后重新核对。' })
      return false
     }
    }
   }
   change = { updated: { originalName, item: merged } }
  }
  if (!this.usesCloudFridge()) {
   let fridgeItems
   try { fridgeItems = rooms.applyFridgeChange(this.local.fridgeItems || [], change) } catch (error) {
    this.setData({ fridgeMessage: error.message })
    return false
   }
   if (!this.saveLocal({ fridgeItems })) return false
   this.fridgeRevision = (this.fridgeRevision || 0) + 1
   if (change.removed) {
    if (this.data.fridgeMessage) this.setData({ fridgeMessage: '' })
    return true
   }
   this.setData({ ...this.fridgeDateData(this.data.todayKey, fridgeItems), fridgeMessage: '' })
   syncStock(this)
   return true
  }
  const scope = this.fridgeScope
  const room = this.data.room
  this.fridgeRead = null
  this.fridgeWrite = scope
  this.setData({ fridgeBusy: !change.removed, fridgeMessage: '' })
  const expectedRevision = revision ?? (change.updated ? this.editRevision : null) ?? this.fridgeRevision ?? 0
  let conflict
  try {
   const snapshot = await rooms.changeFridge({ ...change, expectedRevision, ...(room ? { code: room.code } : {}) })
   if (this.fridgeScope !== scope) return false
   this.applyFridgeSnapshot(snapshot)
   return true
  } catch (error) {
   conflict = error.code === 'FRIDGE_CONFLICT'
   if (this.fridgeScope === scope) this.setData({ fridgeMessage: conflict ? '库存已变化，请核对后重试。' : error.message || '冰箱暂时无法保存，请重试。' })
  } finally {
   if (this.fridgeWrite === scope) this.fridgeWrite = null
   if (this.fridgeScope === scope) this.setData({ fridgeBusy: false })
  }
  if (conflict && this.fridgeScope === scope) {
   if (change.removed) {
    const rows = [...scope.removing.values()].map(t => t.item)
    scope.removing.clear()
    this.setData({ fridgeItems: [...this.data.fridgeItems, ...rows] })
    syncStock(this)
   }
   this.setData({ fridgeBusy: true })
   await this.refreshFridge(true)
   if (scope !== this.fridgeScope) return false
   this.setData({ fridgeBusy: false })
   if (change.updated && this.fridgeRevision > expectedRevision && this.data.fridgeStatus === 'ready') {
    this.editRevision = this.fridgeRevision
    if (retry && this.editBase) return this.changeFridge(intent, undefined, false)
   }
  }
  return false
 },
 chooseFridgePhoto() {
  this.chooseFromAlbum()
 },
 clearFridgePhoto() {
  if (this.data.fridgeBusy) return
  const names = new Set(this.householdNames || [])
  this.captureDraft?.household?.forEach(name => names.add(name))
  if (this.data.subject?.kind === '生活用品' && this.data.subject.name) names.add(this.data.subject.name)
  for (const row of this.data.fridgeCandidates || []) {
   if ((row?.kind === '生活用品' || row?.category === '生活用品') && row.name) names.add(row.name)
  }
  this.householdNames = names.size ? names : null
  this.releaseCapture({ keepCandidates: true })
  this.photoRemoved = true
  this.setData({ fridgePhoto: '', fridgePhotoRef: '', fridgeMessage: '' })
 }
}
module.exports = { isEdibleFridgeItem, edible: isEdibleFridgeItem, fridgeData, fridgeDraft, fridgeControls, readFridgeText }
