const { analyzeText, normalizeIngredients } = require('./ingredients')
const rooms = require('./room-client')
const api = require('./backend-client')
const mediaSync = require('./media-sync')

const quickFoods = ['鸡蛋4个', '番茄3颗', '青菜250g', '牛腩350g', '嫩豆腐300g']
const foodGroups = [
  { label: '肉禽水产', pattern: /猪|牛腩|牛肉|牛腱|肥牛|羊|鸡肉|鸡胸|鸡腿|鸡翅|鸭肉|排骨|鱼|虾|蟹|鱿鱼|蛤|扇贝|生蚝/, remindAfter: 1 },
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

function inventoryDisplay(items, today) {
  return items.map(item => {
    const group = foodGroups.find(entry => entry.pattern.test(item.name))
    const age = daysStored(item.storedDate, today)
    const remindAfter = group?.remindAfter
    // Recording dates give a stock reminder. They cannot establish a use-by date.
    const priority = age !== null && age >= remindAfter
    const review = priority && age >= remindAfter + 2
    const ageText = storageAge(age)
    const shelfLabel = remindAfter
      ? (age === 0 ? `保质期${remindAfter}天` : `保质期${remindAfter}天 · ${ageText}`)
      : ageText
    return {
      ...item,
      quantity: item.amount ? `${item.amount}${item.unit}` : '',
      remark: String(item.remark || '').trim(),
      category: group?.label || '其他食材',
      mark: fridgeMark(item.name || ''),
      age,
      ageLabel: ageText,
      shelfLabel,
      status: review ? 'review' : priority ? 'priority' : age !== null ? 'fresh' : 'unknown'
    }
  }).sort((a, b) => {
    const order = { priority: 0, review: 1, fresh: 2, unknown: 3 }
    return order[a.status] - order[b.status] || (b.age ?? -1) - (a.age ?? -1)
  })
}

function readFridgeText(text) {
  return normalizeIngredients(text.split(/[\n,，、；;]+/).flatMap(raw => {
    const part = raw.trim()
    if (!part) return []
    if (/^[\u3400-\u9fffA-Za-z][\u3400-\u9fffA-Za-z ]{0,27}$/.test(part)
      && !/适量|少许|放入|加入|\S[个袋瓶盒根克斤颗条]\S|[一二两三四五六七八九十半][个袋瓶盒根克斤颗条]$/.test(part)) {
      return [{ name: part, amount: null, unit: '' }]
    }
    return analyzeText(part)
  }))
}

function fridgeRows(ingredients) {
  return ingredients.map(({ name, amount, unit }) => ({
    name, amount, unit, quantity: amount ? `${amount}${unit}` : ''
  }))
}

const fridgeData = {
  fridgeItems: [],
  fridgePresets: quickFoods,
  fridgeStoredDate: '',
  fridgeDateLabel: '今天放入',
  fridgeText: '',
  fridgeRemark: '',
  fridgePhoto: '',
  fridgeCandidates: [],
  fridgeBusy: false,
  fridgeStatus: 'ready',
  fridgeMessage: ''
}

const fridgeControls = {
  usesCloudFridge() {
    return this.data.signedIn && (this.data.cloudReady || Boolean(this.data.room))
  },

  canEditFridge() {
    const { fridgeStatus, fridgeBusy, accountBusy } = this.data
    return fridgeStatus === 'ready' && !fridgeBusy && !accountBusy
  },

  resetFridge() {
    this.fridgeScope = {}
    this.fridgeRead = null
    this.fridgeRevision = null
    const online = this.usesCloudFridge()
    this.setData({
      ...this.fridgeDateData(this.data.todayKey, online ? [] : this.local.fridgeItems, this.data.todayKey),
      fridgeStatus: online ? 'loading' : 'ready',
      fridgeText: '', fridgeRemark: '', fridgePhoto: '', fridgeCandidates: [], fridgeMessage: '', fridgeBusy: false
    })
    if (online) this.refreshFridge()
  },

  async refreshFridge() {
    if (!this.fridgeScope || !this.usesCloudFridge() || this.fridgeRead || this.fridgeWrite || this.data.accountBusy) return
    const request = {}
    this.fridgeRead = request
    const { room, fridgeStatus } = this.data
    if (fridgeStatus === 'error') this.setData({ fridgeStatus: 'loading' })
    const seed = !room && !this.local.fridgeCloudMigrated && this.local.fridgeItems?.length
      ? this.local.fridgeItems : undefined
    try {
      const snapshot = await rooms.getFridge({ ...(room ? { code: room.code } : {}), ...(seed ? { seed } : {}) })
      if (this.fridgeRead !== request) return
      if (seed) this.saveLocal({ fridgeCloudMigrated: true })
      this.applyFridgeSnapshot(snapshot)
    } catch (_) {
      if (this.fridgeRead !== request) return
      this.fridgeRevision = null
      this.setData({ fridgeItems: [], fridgeStatus: 'error' })
      this.applyDishes(this.activeMenuDishes())
    } finally {
      if (this.fridgeRead === request) this.fridgeRead = null
    }
  },

  applyFridgeSnapshot({ items, revision }) {
    if (revision === this.fridgeRevision && this.data.fridgeStatus === 'ready') return
    this.fridgeRevision = revision
    this.setData({ ...this.fridgeDateData(this.data.todayKey, items), fridgeStatus: 'ready' })
    this.applyDishes(this.activeMenuDishes())
    this.loadShoppingOffers()
  },

  fridgeDateData(today, items = this.data.fridgeItems, selected = this.data.fridgeStoredDate) {
    const keepDate = selected !== this.data.todayKey && daysStored(selected, today) !== null
    const fridgeStoredDate = keepDate ? selected : today
    const scope = this.fridgeScope
    const view = this.fridgePhotoView = {}
    const rows = inventoryDisplay(Array.isArray(items) ? items : [], today)
    const fridgeItems = mediaSync.hydratePhotoItems(rows.map(item => ({
      ...item, photo: item.photoRef || item.photo || mediaSync.matchIngredientMediaRef(item.name)
    })), () => {
      if (scope === this.fridgeScope && view === this.fridgePhotoView && this.data.fridgeStatus === 'ready') {
        this.setData({ fridgeItems: this.fridgeDateData(this.data.todayKey).fridgeItems })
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

  fridgePlanInputs() {
    return {
      fridgeNames: this.data.fridgeItems.filter(item => item.status !== 'review').map(item => item.name),
      priorityFridgeNames: this.data.fridgeItems.filter(item => item.status === 'priority').map(item => item.name)
    }
  },

  editFridgeText(event) {
    this.setData({ fridgeText: event.detail.value, fridgeMessage: '' })
  },

  editFridgeRemark(event) {
    this.setData({ fridgeRemark: event.detail.value, fridgeMessage: '' })
  },

  async saveFridgeText() {
    if (!this.canEditFridge()) return
    const scope = this.fridgeScope
    const text = this.data.fridgeText
    const added = readFridgeText(text)
    if (!added.length) return this.setData({ fridgeMessage: '分行或用顿号写下食材，例如：鸡蛋 3 个、牛奶。' })
    if (await this.addFridgeItems(added, '', this.data.fridgeRemark) && this.fridgeScope === scope && this.data.fridgeText === text) {
      this.setData({ fridgeText: '', fridgeRemark: '' })
    }
  },

  addFridgePreset(event) {
    return this.addFridgeItems(readFridgeText(event.currentTarget.dataset.food))
  },

  async addFridgeItems(added, photo = '', remark = '') {
    if (!this.canEditFridge() || this.fridgeWrite) return false
    const scope = this.fridgeScope
    const storedDate = this.data.fridgeStoredDate
    if (photo) {
      this.setData({ fridgeBusy: true, fridgeMessage: '' })
      try {
        photo = await mediaSync.preparePhotoForSync(photo, this.usesCloudFridge() || api.isConfigured())
      } catch (error) {
        if (scope === this.fridgeScope) this.setData({ fridgeMessage: error.message })
        return false
      } finally {
        if (scope === this.fridgeScope) this.setData({ fridgeBusy: false })
      }
      if (scope !== this.fridgeScope) return false
    }
    const cleanRemark = String(remark || '').trim().slice(0, 200)
    return this.changeFridge({
      added: added.map(({ name, amount, unit, remark: itemRemark }) => {
        const note = String(itemRemark || cleanRemark || '').trim().slice(0, 200)
        return {
          name, amount, unit, storedDate,
          photo: photo || mediaSync.matchIngredientMediaRef(name),
          ...(note ? { remark: note } : {})
        }
      })
    })
  },

  removeFridgeItem(event) {
    return this.changeFridge({ removed: event.currentTarget.dataset.name })
  },

  async changeFridge(change) {
    if (!this.canEditFridge() || this.fridgeWrite) return false
    if (!this.usesCloudFridge()) {
      const items = new Map((this.local.fridgeItems || []).map(item => [item.name, item]))
      if (change.removed) items.delete(change.removed)
      for (const item of change.added || []) {
        const known = items.get(item.name)
        const merged = !item.amount && known?.amount ? { ...known, storedDate: item.storedDate } : { ...item }
        const mergedRemark = String(item.remark || known?.remark || '').trim()
        if (mergedRemark) merged.remark = mergedRemark
        else delete merged.remark
        if (item.photo || known?.photo) merged.photo = item.photo || known.photo
        items.set(item.name, merged)
      }
      if (items.size > 80) {
        this.setData({ fridgeMessage: '冰箱最多记录 80 种食材，移除一项后再添加。' })
        return false
      }
      const fridgeItems = [...items.values()]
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
    if (!this.canEditFridge()) return
    const scope = this.fridgeScope
    this.selectImage({
      success: fridgePhoto => {
        if (scope === this.fridgeScope) this.setData({ fridgePhoto, fridgeCandidates: [], fridgeMessage: '' })
      },
      fail: fridgeMessage => {
        if (scope === this.fridgeScope) this.setData({ fridgeMessage })
      }
    })
  },

  clearFridgePhoto() {
    if (!this.data.fridgeBusy) this.setData({ fridgePhoto: '', fridgeCandidates: [], fridgeMessage: '' })
  },

  async identifyFridgePhoto() {
    const { fridgePhoto, cloudReady } = this.data
    if (!fridgePhoto || !this.canEditFridge()) return
    if (!cloudReady) return this.setData({ fridgeMessage: '照片识别需要连接服务。也可以在上方手动输入。' })
    const scope = this.fridgeScope
    this.setData({ fridgeBusy: true, fridgeMessage: '' })
    try {
      const items = await this.analyzePhoto('', fridgePhoto, 'fridge')
      if (scope !== this.fridgeScope) return
      this.setData({
        fridgeCandidates: fridgeRows(items),
        fridgeMessage: items.length ? '请核对识别结果，再保存到冰箱。' : '未识别到食材，可以手动输入。'
      })
    } catch (error) {
      if (scope === this.fridgeScope) this.setData({ fridgeMessage: error.message || '暂时无法识别，请重试或手动输入。' })
    } finally {
      if (scope === this.fridgeScope) this.setData({ fridgeBusy: false })
    }
  },

  removeFridgeCandidate(event) {
    this.setData({ fridgeCandidates: this.data.fridgeCandidates.filter(item => item.name !== event.currentTarget.dataset.name) })
  },

  async confirmFridgePhoto() {
    const scope = this.fridgeScope
    if (this.data.fridgeCandidates.length && await this.addFridgeItems(this.data.fridgeCandidates, this.data.fridgePhoto, this.data.fridgeRemark) && scope === this.fridgeScope) this.clearFridgePhoto()
  }
}

module.exports = { fridgeData, fridgeControls, readFridgeText }
