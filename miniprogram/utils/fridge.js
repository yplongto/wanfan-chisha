const { analyzeText, normalizeIngredients } = require('./ingredients')
const rooms = require('./room-client')
const api = require('./backend-client')
const mediaSync = require('./media-sync')
const review = require('./photo-review')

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
    const { kind } = review.describe(item.name)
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
      age,
      ageLabel: ageText,
      shelfLabel,
      status: needsReview ? 'review' : priority ? 'priority' : age !== null ? 'fresh' : 'unknown'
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

function selection(rows) {
  return {
    fridgeCandidates: rows,
    scanCount: rows.filter(item => item.selected).length,
    scanRecipes: review.pairings(rows)
  }
}

// These shortcuts are manual corrections, never extra model detections.
const similarFoods = [
  ['番茄', '苹果', '彩椒'], ['黄瓜', '丝瓜', '西葫芦'], ['西兰花', '菜花'],
  ['柠檬', '橙子', '青柠'], ['土豆', '红薯', '芋头'], ['生菜', '青菜', '菠菜']
]

function mergeRows(items, previous) {
  const rows = previous.slice()
  for (const item of items) {
    const index = rows.findIndex(row => row.original === item.name || row.name === item.name)
    if (index >= 0 && rows[index].edited) continue
    const row = {
      ...item, ...review.describe(item.name), original: item.name,
      amount: item.amount ?? '', key: index < 0 ? rows.length : rows[index].key
    }
    if (index < 0) rows.push(row)
    else rows[index] = row
  }
  const visible = rows.slice(0, 12)
  const first = visible[0]
  if (first && !first.edited && first.source === '外观推测') {
    const group = similarFoods.find(names => names.includes(first.name))
    first.alternatives = (group || []).filter(name => !visible.some(row => row.name === name))
    if (visible.length === 1 && first.alternatives.length) first.selected = false
  }
  return visible
}

const fridgeDraft = {
  fridgeText: '',
  fridgeRemark: '',
  fridgePhoto: '',
  fridgePhotoRef: '',
  fridgeIdentified: false,
  scanMore: false, scanCount: 0, scanRecipes: [],
  editingFridgeName: '',
  fridgeCandidates: [],
  fridgeMessage: ''
}

const fridgeData = {
  ...fridgeDraft,
  fridgeItems: [],
  fridgePresets: quickFoods,
  fridgeStoredDate: '',
  fridgeDateLabel: '今天放入',
  fridgeBusy: false,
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

  resetFridge() {
    if (this.data.editorTarget === 'fridge') this.releaseCapture()
    this.fridgeScope = {}
    this.fridgeCommit = null
    this.fridgeRead = null
    this.fridgeRevision = null
    const online = this.usesCloudFridge()
    this.setData({
      ...this.fridgeDateData(this.data.todayKey, online ? [] : this.local.fridgeItems, this.data.todayKey),
      fridgeStatus: online ? 'loading' : 'ready',
      ...fridgeDraft, fridgeBusy: false,
      ...(this.data.editorTarget === 'fridge' ? { editor: false, processingPhoto: false } : {})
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
    })), fridgeItems => {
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

  editFridgeItem(event) {
    if (!this.requireMenuEditor() || !this.canEditFridge()) return
    const item = this.data.fridgeItems.find(item => item.name === event.currentTarget.dataset.name)
    if (!item) return
    const { todayKey } = this.data
    const fridgeStoredDate = item.storedDate || todayKey
    const ref = item.photoRef || item.photo || ''
    const fridgePhotoRef = /^(?:collab-media:\/\/ing_|\/assets\/)/.test(ref) ? '' : ref
    this.releaseCapture()
    this.setData({
      ...fridgeDraft,
      editor: true, editorTarget: 'fridge', editorMode: 'text', editingFridgeName: item.name,
      fridgeText: item.name + (item.quantity ? ' ' + item.quantity : ''), fridgeRemark: item.remark || '',
      fridgeStoredDate, fridgeDateLabel: this.fridgeDateLabel(fridgeStoredDate, todayKey),
      fridgePhoto: fridgePhotoRef ? item.photo : '', fridgePhotoRef, fridgeIdentified: false, fridgeCandidates: [], fridgeMessage: ''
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
    const photo = fridgePhotoRef || await this.prepareFridgePhoto(fridgePhoto)
    if (photo === null || scope !== this.fridgeScope) return false
    return this.changeFridge({ updated: { originalName: editingFridgeName, item: {
      name, amount: Number(amount) || null, unit, storedDate: fridgeStoredDate, remark: fridgeRemark.trim(), photo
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
    this.releaseCapture()
    this.setData({ fridgePhoto: '', fridgePhotoRef: '', ...selection([]), scanMore: false, fridgeIdentified: false, fridgeMessage: '' })
  },

  identifyFridgePhoto(event) {
    if (this.captureDraft?.local) return
    const { fridgePhoto, fridgePhotoRef, editingFridgeName } = this.data
    if (!(fridgePhoto || fridgePhotoRef) || editingFridgeName || !this.canEditFridge() || this.photoScan) return
    if (!api.isConfigured()) return this.setData({ fridgeMessage: '照片识别需要连接服务。也可以手动输入。' })
    const subject = this.captureDraft?.subject
    if (!event && subject && subject.kind !== '食物') return
    const regions = event?.currentTarget?.dataset?.scan === 'regions'
    this.setData({ fridgeMessage: '' })
    return this.runPhotoScan(!event, current => this.scanFridgePhoto(regions, current))
  },

  hideFridgeGuesses() {
    const rows = this.data.fridgeCandidates.filter(row => row.edited || row.source === '包装文字')
    this.setData({ ...selection(rows), scanMore: false })
  },

  async scanFridgePhoto(regions, current) {
    const draft = this.captureDraft
    try {
      const result = await this.analyzeCapture('fridge', regions, current)
      if (!result || !current()) return
      const rows = mergeRows(result.items, this.data.fridgeCandidates.filter(row => regions || row.edited))
      const subject = draft.subject
      this.setData({
        ...selection(rows), fridgeIdentified: true,
        scanMore: (!subject || subject.kind === '食物' || rows.length > 0) &&
          (draft.views?.length === 3 || !!draft.path && !!draft.views?.[0]) && (!regions || result.failed > 0),
        fridgeMessage: this.data.fridgeMessage || result.hint || (result.failed ? '部分区域未能识别，已保留原有结果。'
          : rows.length || (subject && subject.kind !== '食物') ? '' : '没看清食材，可以换个角度，或拍清包装正面。')
      })
    } catch (error) {
      if (current() && !this.data.fridgeMessage) this.setData({ fridgeMessage: error.message || '暂时无法识别，请重试或手动输入。' })
    }
  },

  toggleCandidate(event) {
    if (this.data.fridgeBusy) return
    const index = Number(event.currentTarget.dataset.index)
    const rows = this.data.fridgeCandidates.map((row,i) => i === index
      ? { ...row, selected: !row.selected, edited: true } : row)
    this.setData({ ...selection(rows), fridgeMessage: '' })
  },

  correctFridgeCandidate(event) {
    const { index, name } = event.currentTarget.dataset
    const rows = this.data.fridgeCandidates.slice()
    const item = rows[index]
    if (this.data.fridgeBusy || item?.edited || !item?.alternatives?.includes(name) ||
        rows.some(row => row.name === name)) return
    rows[index] = { ...item, ...review.describe(name), name, amount: '', unit: '', source: '已编辑',
      edited: true, selected: true, alternatives: [] }
    this.setData({ ...selection(rows), fridgeMessage: '' })
  },

  editFridgeCandidate(event) {
    if (this.data.fridgeBusy) return
    const { index, field } = event.currentTarget.dataset
    if (!['name','amount','unit'].includes(field)) return
    const rows = this.data.fridgeCandidates.slice()
    if (!rows[index]) return
    const value = event.detail.value
    const row = { ...rows[index], [field]: value, edited: true, selected: true, source: '已编辑' }
    if (field === 'name') Object.assign(row, review.describe(value))
    rows[index] = row
    this.setData({ ...selection(rows), fridgeMessage: '' })
  }
}

module.exports = { fridgeData, fridgeDraft, fridgeControls, readFridgeText }
