const { analyzeText, normalizeIngredients } = require('./ingredients')
const rooms = require('./room-client')
const shared = require('./shared-stock')
const mediaSync = require('./media-sync')
const review = require('./photo-review')
const { mergeFridgeSafety } = require('./agent-delta')

const quickFoods = ['鸡蛋4个', '番茄3颗', '青菜250g', '牛腩350g', '嫩豆腐300g']
const foodGroups = [
  { label: '肉禽水产', pattern: /猪|牛腩|牛肋条|牛里脊|牛肉|牛腱|肥牛|羊|鸡肉|鸡胸|鸡腿|鸡翅|鸭肉|排骨|鱼|虾|蟹|鱿鱼|蛤|扇贝|生蚝/, remindAfter: 1 },
  { label: '蛋奶豆品', pattern: /豆腐|豆干|牛奶|酸奶|奶油|豆浆|鸡蛋|鸭蛋|鹌鹑蛋|奶酪|芝士/, remindAfter: 3 },
  { label: '蔬果生鲜', pattern: /菜|茄|瓜|薯|豆角|豆芽|豌豆|菇|椒|芹|葱|蒜|萝卜|苹果|柠檬|玉米|山药|莲藕|西兰花|韭|笋|菠菜|香蕉|草莓|葡萄|芹菜/, remindAfter: 3 }
]

function daysStored(storedDate, today) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(storedDate) || !today || storedDate > today) return null
  const days = (Date.parse(today) - Date.parse(storedDate)) / 86400000
  return Number.isFinite(days) ? days : null
}

function storageAge(days) {
  if (days === null) return '未记录放入日期'
  if (days === 0) return '今天放入'
  if (days === 1) return '昨天放入'
  return `已存 ${days} 天`
}

const fridgeArtRules = [
  { pattern: /番茄|西红柿|圣女果|小番茄/, file: 'tomato.jpg' },
  { pattern: /彩椒|甜椒|青椒|红椒|黄椒|辣椒|尖椒|杭椒|小米辣|线椒|泡椒|灯笼椒|柿子椒|椒/, file: 'pepper.jpg' },
  { pattern: /鸡蛋|鸭蛋|鹌鹑蛋|皮蛋|咸蛋|咸鸭蛋|蛋/, file: 'egg.jpg' },
  { pattern: /牛奶|酸奶|豆浆|燕麦奶|椰奶|奶油|炼乳|奶茶|果汁|饮品|奶/, file: 'milk.jpg' },
  { pattern: /豆腐|千张|百叶|豆干|香干|腐竹|豆皮|芝士|奶酪|黄油|魔芋/, file: 'tofu.jpg' },
  { pattern: /香菇|金针菇|平菇|杏鲍菇|口蘑|白玉菇|蟹味菇|茶树菇|海鲜菇|羊肚菌|木耳|银耳|竹荪|菇|菌/, file: 'mushroom.jpg' },
  { pattern: /青菜|小白菜|上海青|油菜|鸡毛菜|菜心|芥蓝|奶白菜|苋菜|豌豆尖|豆苗/, file: 'bokchoy.jpg' },
  { pattern: /面条|挂面|拉面|乌冬|意面|粉丝|粉条|米线|河粉|米粉|饺子|水饺|馄饨|云吞|抄手|包子|馒头|花卷|吐司|面包|年糕|米饭|大米|小米|燕麦/, file: 'noodle.jpg' },
  { pattern: /排骨|仔排|肋排|大骨|筒骨|棒骨|猪蹄|猪脚|羊排/, file: 'ribs.jpg' },
  { pattern: /香肠|腊肠|火腿|烤肠|热狗|午餐肉|肉丸|丸子|贡丸/, file: 'sausage.jpg' },
  { pattern: /牛肉|牛腩|牛腱|牛里脊|牛肋条|肥牛|牛柳|牛排|羊肉|羊腿/, file: 'beef.jpg' },
  { pattern: /鸡肉|鸡胸|鸡腿|鸡翅|琵琶腿|鸭肉|鹅肉|鸽肉|鸡|鸭|鹅|鸽/, file: 'chicken.jpg' },
  { pattern: /五花肉|猪肉|里脊|梅花肉|前腿肉|后腿肉|肉丝|肉片|肉末|肉馅|瘦肉|培根|腊肉|咸肉|猪肝|猪肚|肥肠|猪/, file: 'pork.jpg' },
  { pattern: /虾|蟹|螃蟹|蛤|花甲|扇贝|生蚝|牡蛎|蛏|鱿鱼|八爪鱼|墨鱼|鲍鱼|海鲜/, file: 'shrimp.jpg' },
  { pattern: /鱼|鳗|鳝/, file: 'fish.jpg' },
  { pattern: /土豆|马铃薯|洋芋|红薯|地瓜|紫薯|芋头|芋艿/, file: 'potato.jpg' },
  { pattern: /胡萝卜|红萝卜/, file: 'carrot.jpg' },
  { pattern: /莲藕|藕/, file: 'lotus_root.jpg' },
  { pattern: /萝卜|山药|冬瓜|竹笋|春笋|冬笋|莴笋|茭白|笋/, file: 'radish.jpg' },
  { pattern: /茄子|紫茄|线茄|茄/, file: 'eggplant.jpg' },
  { pattern: /西兰花|花菜|菜花/, file: 'broccoli.jpg' },
  { pattern: /黄瓜|青瓜|丝瓜|西葫芦|苦瓜|节瓜|秋葵|豆角|四季豆|豇豆|荷兰豆|毛豆|豌豆|瓜/, file: 'cucumber.jpg' },
  { pattern: /玉米|板栗|栗子/, file: 'corn.jpg' },
  { pattern: /南瓜/, file: 'pumpkin.jpg' },
  { pattern: /洋葱|红葱头/, file: 'onion.jpg' },
  { pattern: /蒜苗|蒜苔|蒜薹|小葱|大葱|香葱|韭菜|韭黄|芹菜|西芹|香菜|芦笋|空心菜|葱/, file: 'scallion.jpg' },
  { pattern: /大蒜|蒜头|蒜瓣|蒜/, file: 'garlic.jpg' },
  { pattern: /生姜|老姜|仔姜|姜/, file: 'ginger.jpg' },
  { pattern: /草莓|苹果|橙|橘|桔|柚|梨|桃|葡萄|提子|蓝莓|樱桃|车厘子|西瓜|芒果|香蕉|猕猴桃|柠檬|百香果|火龙果|牛油果|水果/, file: 'strawberry.jpg' },
  { pattern: /菠菜/, file: 'spinach.jpg' },
  { pattern: /生菜|油麦菜|苦菊|茼蒿/, file: 'lettuce.jpg' },
  { pattern: /娃娃菜|大白菜|黄芽白|白菜/, file: 'baby_cabbage.jpg' },
  { pattern: /包菜|卷心菜|圆白菜|莲花白|甘蓝/, file: 'cabbage.jpg' },
  { pattern: /面/, file: 'noodle.jpg' },
  { pattern: /牛|羊/, file: 'beef.jpg' },
  { pattern: /肉/, file: 'pork.jpg' }
]

function fridgeIllustration(name) {
  const clean = String(name || '').trim()
  for (const rule of fridgeArtRules) {
    if (rule.pattern.test(clean)) return `/assets/fridge/${rule.file}`
  }
  return '/assets/fridge/cabbage.jpg'
}

function fridgeMark(name) {
  if (/牛奶|酸奶|豆浆|奶油|椰奶/.test(name)) return '🥛'
  if (/鸡蛋|鸭蛋|鹌鹑蛋/.test(name)) return '🥚'
  if (/番茄|西红柿/.test(name)) return '🍅'
  if (/豆腐|豆干|芝士|奶酪/.test(name)) return '🧈'
  if (/鸡|鸭/.test(name)) return '🍗'
  if (/猪|五花|排骨|牛|羊/.test(name)) return '🥩'
  if (/鱼|虾|蟹|鱿鱼|蛤|扇贝|生蚝/.test(name)) return '🐟'
  if (/菜|葱|蒜|芹|瓜|椒|茄|西兰花|菠菜|生菜|笋|菇/.test(name)) return '🥬'
  return '🥕'
}

function fridgeCategory(item) {
  return item.kind === '生活用品' || item.category === '生活用品' ? '生活用品' : review.describe(item.name).kind
}

function inventoryDisplay(items, today) {
  return items.map(item => {
    const kind = fridgeCategory(item)
    const group = ['水产', '肉禽', '蔬菜菌菇', '水果', '蛋奶豆品', '待分类'].includes(kind)
      ? foodGroups.find(entry => entry.pattern.test(item.name)) : null
    const age = daysStored(item.storedDate, today)
    const remindAfter = group?.remindAfter
    // Recording dates give a stock reminder. They cannot establish a use-by date.
    const priority = age !== null && age >= remindAfter
    const needsReview = priority && age >= remindAfter + 2
    const ageText = storageAge(age)
    const shelfLabel = remindAfter
      ? (age === 0 ? `${remindAfter}天提醒` : `${remindAfter}天提醒 · ${ageText}`)
      : ageText
    return {
      ...item,
      quantity: item.amount ? `${item.amount}${item.unit}` : '',
      remark: String(item.remark || '').trim(),
      category: kind === '待分类' ? group?.label || '其他食材' : kind,
      mark: fridgeMark(item.name || ''),
      art: fridgeIllustration(item.name || ''),
      age,
      ageLabel: ageText,
      shelfLabel,
      status: item.status === 'review' ? 'review' : (needsReview ? 'review' : priority ? 'priority' : age !== null ? 'fresh' : 'unknown')
    }
  }).sort((a, b) => {
    const order = { priority: 0, review: 1, fresh: 2, unknown: 3 }
    return order[a.status] - order[b.status] || (b.age ?? -1) - (a.age ?? -1)
  })
}

const plainFridgeItem = /^(?:[\u3400-\u9fffA-Za-z]|[\u2600-\u27bf\u2b50\u2b55\ufe0f\u200d]|[\ud83c-\ud83e][\udc00-\udfff])(?:[\u3400-\u9fffA-Za-z ]|[\u2600-\u27bf\u2b50\u2b55\ufe0f\u200d]|[\ud83c-\ud83e][\udc00-\udfff]){0,29}$/

function readFridgeText(text) {
  return normalizeIngredients(text.split(/[\n,，、；;]+/).flatMap(raw => {
    const part = raw.trim()
    if (!part) return []
    if (plainFridgeItem.test(part)
      && !/适量|少许|放入|加入|\S[个袋瓶盒根克斤颗条]\S|[一二两三四五六七八九十半][个袋瓶盒根克斤颗条]$/.test(part)) {
      return [{ name: part, amount: null, unit: '' }]
    }
    const parsed = analyzeText(part)
    if (parsed.length) return parsed
    return Array.from(part).length <= 24 ? [{ name: part, amount: null, unit: '' }] : []
  }))
}

// These shortcuts are manual corrections, never extra model detections.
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

  canEditFridge() {
    const { fridgeStatus, fridgeBusy, accountBusy } = this.data
    return this.canEditActiveMenu() && fridgeStatus === 'ready' && !fridgeBusy && !accountBusy && !this.data.saving
  },

  resetFridge(snapshot) {
    if (this.data.editorTarget === 'fridge') this.releaseCapture()
    this.householdNames = null
    this.fridgeScope = {}
    this.fridgeCommit = null
    this.fridgeRead = null
    this.fridgeRevision = null
    this.fridgePollFailures = 0
    this.fridgeSyncedAt = 0
    const online = this.usesCloudFridge()
    this.setData({
      ...this.fridgeDateData(this.data.todayKey, online ? [] : this.local.fridgeItems, this.data.todayKey),
      offerStock: false, fridgeStatus: online ? 'loading' : 'ready',
      ...fridgeDraft, fridgeBusy: false,
      ...(this.data.editorTarget === 'fridge' ? { editor: false, processingPhoto: false } : {})
    })
    if (online && snapshot) this.applyFridgeSnapshot(snapshot)
    else if (online) this.refreshFridge()
  },

  async refreshFridge() {
    if (this.data.editor || this.data.roomOffline || !this.fridgeScope || !this.usesCloudFridge() || this.fridgeRead || this.fridgeWrite || this.data.accountBusy) return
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
      if (this.fridgeRead !== request || this.data.editor) return
      if (seed) this.saveLocal({ fridgeCloudMigrated: true })
      if (shortCircuit && snapshot?.unchanged === true) {
        this.fridgePollFailures = 0
        this.fridgeSyncedAt = Date.now()
        return
      }
      this.applyFridgeSnapshot(snapshot)
    } catch (error) {
      if (this.fridgeRead !== request || this.data.editor) return
      // A failed parallel stock poll must not disable an otherwise editable shared room.
      if (room && fridgeStatus === 'ready' && this.fridgeRevision != null && !this.isTerminalRoomError(error.code)) {
        this.fridgePollFailures = (this.fridgePollFailures || 0) + 1
        if (this.fridgePollFailures < 3) return
      }
      this.setData({ fridgeStatus: 'error' })
    } finally {
      if (this.fridgeRead === request) this.fridgeRead = null
    }
  },

  applyFridgeSnapshot({ items, revision }) {
    if (!Array.isArray(items) || !Number.isInteger(revision) || revision < this.fridgeRevision) {
      throw new Error('冰箱数据尚未同步，请稍后重试。')
    }
    this.fridgePollFailures = 0
    this.fridgeSyncedAt = Date.now()
    if (revision === this.fridgeRevision && this.data.fridgeStatus === 'ready') return
    this.fridgeRevision = revision
    const room = this.data.room
    const offerStock = Boolean(room?.owned && room.accountMenu && !revision && !items.length && shared.source(this, room).length)
    this.setData({ ...this.fridgeDateData(this.data.todayKey, items), offerStock, fridgeStatus: 'ready' })
    if (room) shared.cache(this, room, { items, revision })
    this.applyDishes(this.activeMenuDishes())
    this.loadShoppingOffers()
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
    }
  },

  fridgeDateData(today, items = this.data.fridgeItems, selected = this.data.fridgeStoredDate) {
    const keepDate = selected !== this.data.todayKey && daysStored(selected, today) !== null
    const fridgeStoredDate = keepDate ? selected : today
    const scope = this.fridgeScope
    const view = this.fridgePhotoView = {}
    const rows = inventoryDisplay(Array.isArray(items) ? items : [], today)
    // Discard obsolete names after local edits and shared inventory refreshes,
    // even when the next image comes from an album with no camera preview.
    if (scope?.stock || scope?.examples || scope?.packageNames) {
      const names = new Set(rows.map(row => row.name))
      scope.packageNames?.forEach(({ name }, key) => {
        if (!names.has(name)) scope.packageNames.delete(key)
      })
      if (scope.examples) scope.examples = scope.examples.filter(row => names.has(row.name))
      if (scope.stock) scope.stock = scope.stock.filter(row => names.has(row.name))
    }
    const fridgeItems = mediaSync.hydratePhotoItems(rows.map(({ photo, photoRef, ...item }) => {
      const ref = photoRef || photo
      return ref && !mediaSync.isDefaultIconRef(ref) && !ref.startsWith('/assets/') ? { ...item, photo: ref } : item
    }), fridgeItems => {
      if (scope === this.fridgeScope && view === this.fridgePhotoView && this.data.fridgeStatus === 'ready') {
        this.setData({ fridgeItems })
      }
    })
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
    return (this.data.fridgeItems || []).filter(item => item.status !== 'review' && fridgeCategory(item) !== '生活用品')
  },

  fridgePlanInputs() {
    const food = this.fridgePlanItems()
    return {
      fridgeNames: food.map(item => item.name),
      priorityFridgeNames: food.filter(item => item.status === 'priority').map(item => item.name)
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
    const ref = item.photoRef || item.photo || ''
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
    const input = /^([^\n,，、;；]+?)\s+(\d+(?:\.\d+)?)\s*([^\s\d,，、;；]*)$/.exec(raw)
      || /^([^\n,，、;；\d]+)(\d+(?:\.\d+)?)\s*([^\s\d,，、;；]*)$/.exec(raw)
      || (/^[^\n,，、;；]+$/.test(raw) ? [raw, raw, '', ''] : null)
    if (!input || input[1].length > 36 || Number(input[2]) > 1000000 || input[3]?.length > 16) {
      return this.setData({ fridgeMessage: '请填写一项食材的名称和用量。' })
    }
    const [, name, amount, unit = ''] = input
    this.stopPhotoScan()
    const scope = this.fridgeScope
    const photo = this.captureDraft ? fridgePhotoRef || await this.prepareFridgePhoto(fridgePhoto) : undefined
    if (photo === null || scope !== this.fridgeScope) return false
    return this.changeFridge({ updated: { originalName: editingFridgeName, item: {
      name, amount: Number(amount) || null, unit, storedDate: fridgeStoredDate, remark: fridgeRemark.trim(),
      ...mergeFridgeSafety(this.data.fridgeItems.find(row => row.name === editingFridgeName)),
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
    return this.changeFridge({ removed: event.currentTarget.dataset.name })
  },

  async changeFridge(change) {
    if (!this.requireMenuEditor() || !this.canEditFridge() || this.fridgeWrite) return false
    if (!this.usesCloudFridge()) {
      let fridgeItems
      try { fridgeItems = rooms.applyFridgeChange(this.local.fridgeItems || [], change) } catch (error) {
        this.setData({ fridgeMessage: error.message })
        return false
      }
      if (!this.saveLocal({ fridgeItems })) return false
      this.setData({ ...this.fridgeDateData(this.data.todayKey, fridgeItems), fridgeMessage: '' })
      this.applyDishes(this.activeMenuDishes())
      return true
    }

    const scope = this.fridgeScope
    const room = this.data.room
    this.fridgeRead = null
    this.fridgeWrite = scope
    this.setData({ fridgeBusy: true, fridgeMessage: '' })
    try {
      const snapshot = await rooms.changeFridge({ ...change, ...(room ? { code: room.code } : {}) })
      if (this.fridgeScope !== scope) return false
      this.applyFridgeSnapshot(snapshot)
      return true
    } catch (error) {
      if (this.fridgeScope === scope) this.setData({ fridgeMessage: error.message || '冰箱暂时无法保存，请重试。' })
      return false
    } finally {
      this.fridgeWrite = null
      if (this.fridgeScope === scope) this.setData({ fridgeBusy: false })
      else this.refreshFridge()
    }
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

module.exports = { fridgeData, fridgeDraft, fridgeControls, readFridgeText }
