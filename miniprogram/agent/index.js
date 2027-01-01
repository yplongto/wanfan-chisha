const api = require('../utils/backend-client')
const media = require('../utils/media-sync')
const {
  AGENT_CTX_KEY,
  AGENT_DELTA_KEY,
  MAX_LOCAL_FRIDGE_ITEMS,
  QUICK_PROMPTS,
  getSessionEpoch,
  buildAgentContext,
  chatDiet, withDiet, cardFitsDiet,
  filterQuickReplies,
  compactDishes,
  fitAgentChatPayload,
  utf8ByteLength,
  normalizeLocalAction,
  checkedFridgeItem,
  fridgeExpiry,
  allowedFridgeAddition,
  summarizeActionCard,
  normalizeAgentFridgeItem,
  filterAgentFridgeItems,
  expiringFridgeNames,
  mergeFridgeSafety,
  mergeLocalDishes,
  mergeLocalFridgeItems
} = require('./helper')

let msgSeq = 0
let confirmSeq = 0
const latestConfirmByTarget = new Map()
const fridgeWrites = new Map()
const nextMsgId = () => `${Date.now().toString(36)}_${++msgSeq}`
const SAFE_INLINE_BASE64_LIMIT = 90000
const MAX_FALLBACK_BASE64_LIMIT = 450000
const DIET_ERROR = '饮食要求已更新，卡片与当前忌口冲突或食材信息不全，请重新生成。'
const validRevision = n => Number.isSafeInteger(n) && n >= 0
const dietKey = opts => JSON.stringify([opts.allVeg || opts.meatRatio === 0, opts.avoidSpicy,
  opts.excludeSeafood, opts.avoidKeywords.slice().sort()])

function currentLocalDateKey() {
  const d = new Date()
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function currentHome(ctx) {
  try {
    const home = typeof getCurrentPages === 'function' && getCurrentPages()[0]
    if (!home || home.unloaded || (home.storageKey || '') !== (ctx.storageKey || '')) return null
    return home
  } catch (_) {
    return null
  }
}

function notifyHomeAgentDelta(ctx, actionId) {
  const home = currentHome(ctx)
  if (typeof home?.applyPendingAgentDelta !== 'function') return true
  if (home.data?.editor) {
    home.pendingAgentDelta = true
    return true
  }
  try { return home.applyPendingAgentDelta(actionId) } catch (_) { home.pendingAgentDelta = true; return true }
}

// Older receipts may omit the date or use the tool's snake_case field.
// Never re-inject a source expiry onto a backend mixed-batch/review item that intentionally dropped it.
function receiptItem(item, source, cardIsScan = false) {
  const { expiry_date, production_date, expiry_source, ...row } = item
  if (production_date && !row.productionDate) row.productionDate = production_date
  if (expiry_source && !row.expirySource) row.expirySource = expiry_source
  const scan = cardIsScan || item?.fromScan === true || source?.fromScan === true
  const ownExpiry = fridgeExpiry(item, !scan && item?.expiryDate === null)
  const diffBatch = Boolean(
    source && row.productionDate && (source.productionDate || source.production_date) &&
    row.productionDate !== (source.productionDate || source.production_date)
  )
  const allowFallback = Boolean(source) && row.status !== 'review' && !diffBatch
  const expiryDate = ownExpiry ?? (allowFallback ? fridgeExpiry(source, !scan && source?.expiryDate === null) : undefined)
  if (expiryDate !== undefined) row.expiryDate = expiryDate
  return row
}

function syncHomeCloudSnapshot(ctx, res) {
  const home = currentHome(ctx)
  if (!home || (!res?.room && !res?.fridge)) return
  const roomCode = ctx.roomCode || ctx.menuRoomCode || ''
  const liveRoom = home.data?.room
  if (ctx.sessionEpoch !== getSessionEpoch() || (liveRoom?.code || '') !== roomCode ||
      (liveRoom?.selfId || '') !== ctx.selfId || (roomCode && !ctx.selfId)) return
  if (res.room && (res.room.code !== roomCode || res.room.selfId !== ctx.selfId)) return
  const room = res.room && !(liveRoom?.revision > res.room.revision) ? res.room : null
  const fridge = res.fridge && !(home.fridgeRevision > res.fridge.revision) ? res.fridge : null
  if (!room && !fridge) return
  if (!home.active || home.data?.editor) {
    const prev = home._pendingCloudSnapshot
    home._pendingCloudSnapshot = {
      ...(prev?.roomCode === roomCode && prev.selfId === ctx.selfId && prev.storageKey === ctx.storageKey &&
        prev.sessionEpoch === ctx.sessionEpoch ? prev : {}),
      roomCode, selfId: ctx.selfId, storageKey: ctx.storageKey, sessionEpoch: ctx.sessionEpoch,
      ...(room ? { room } : {}), ...(fridge ? { fridge } : {})
    }
  }
  if (home.data?.editor) return
  // The mutation is already committed. A home render failure must not invite a second write.
  try { if (room) home.applyRoom?.(room) } catch (_) {}
  try { if (fridge) home.applyFridgeSnapshot?.(fridge) } catch (_) {}
}

function requestError(error, fallback) {
  const message = error?.message || fallback
  return /照片处理超时|请求超时/.test(message) ? '请求超时，请检查网络后重试。' : message
}

async function readCompressedJpegBase64(
  filePath,
  maxSide = 768,
  maxBase64Limit = SAFE_INLINE_BASE64_LIMIT,
  { allowCompressFallback = true } = {}
) {
  if (wx.createOffscreenCanvas) {
    try {
      const canvas = wx.createOffscreenCanvas({ type: '2d' })
      const image = canvas.createImage()
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('图片读取超时')), 2500)
        image.onload = () => { clearTimeout(timer); resolve() }
        image.onerror = err => { clearTimeout(timer); reject(err) }
        image.src = filePath
      })
      for (const [side, q] of [[maxSide, 0.76], [640, 0.68], [512, 0.62], [448, 0.56]]) {
        const scale = Math.min(1, side / Math.max(image.width, image.height))
        canvas.width = Math.max(1, Math.round(image.width * scale))
        canvas.height = Math.max(1, Math.round(image.height * scale))
        canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height)
        const url = canvas.toDataURL('image/jpeg', q)
        const prefix = 'data:image/jpeg;base64,'
        if (!url.startsWith(prefix)) break
        const b64 = url.slice(prefix.length)
        if (b64 && b64.length <= maxBase64Limit) return { mime: 'image/jpeg', data_base64: b64 }
      }
      if (!allowCompressFallback) return null
    } catch (_) {
      if (!allowCompressFallback) return null
      // Fall through to wx.compressImage
    }
  } else if (!allowCompressFallback) {
    return null
  }
  const compressed = await new Promise((resolve, reject) => {
    let done = false
    const timer = setTimeout(() => {
      if (done) return
      done = true
      reject(new Error('图片压缩超时，请重试。'))
    }, 2500)
    wx.compressImage({
      src: filePath,
      quality: 60,
      success: res => {
        if (done) {
          if (res?.tempFilePath && res.tempFilePath !== filePath) {
            try { wx.getFileSystemManager().unlink({ filePath: res.tempFilePath, fail() {} }) } catch (_) {}
          }
          return
        }
        done = true
        clearTimeout(timer)
        resolve(res)
      },
      fail: err => {
        if (done) return
        done = true
        clearTimeout(timer)
        reject(err)
      }
    })
  })
  try {
    const b64 = wx.getFileSystemManager().readFileSync(compressed.tempFilePath, 'base64')
    const hardLimit = Math.min(MAX_FALLBACK_BASE64_LIMIT, maxBase64Limit)
    if (!b64 || b64.length > hardLimit) {
      throw new Error('图片或当前上下文内容过大，请精简文字或换一张清晰小图再试。')
    }
    if (!b64.startsWith('/9j/')) throw new Error('图片格式不支持，请换一张 JPEG 照片。')
    return { mime: 'image/jpeg', data_base64: b64 }
  } finally {
    if (compressed?.tempFilePath && compressed.tempFilePath !== filePath) {
      try { wx.getFileSystemManager().unlink({ filePath: compressed.tempFilePath, fail() {} }) } catch (_) {}
    }
  }
}

async function prepareAgentImagePayload(
  filePath,
  maxSide = 896,
  { preferInline = false, maxInlineBase64 = SAFE_INLINE_BASE64_LIMIT } = {},
  current = () => true
) {
  const safeInlineCap = Math.min(SAFE_INLINE_BASE64_LIMIT, Math.max(0, Math.floor(Number(maxInlineBase64) || 0)))
  // Fast single-round-trip path for compact chat attachments: stay safely under CloudRun's 100 KiB body cap.
  if (preferInline && safeInlineCap >= 28000) {
    try {
      const inline = await readCompressedJpegBase64(filePath, maxSide, safeInlineCap, { allowCompressFallback: false })
      if (inline?.data_base64 && inline.data_base64.length <= safeInlineCap) return inline
    } catch (_) {
      // Fall through to ephemeral chunked upload
    }
  }
  // Chunked ephemeral upload (removeBg: false, ephemeral: true) keeps >100 KiB photos under
  // CloudRun 413 limits AND never bloats permanent collab_media storage.
  if (!current()) return null
  if (api.isConfigured()) {
    try {
      const ref = await media.preparePhotoForSync(filePath, true, { removeBg: false, ephemeral: true, current })
      if (media.isUserMediaRef(ref)) {
        return { media_id: ref.slice('collab-media://'.length) }
      }
    } catch (_) {
      // Fall back to compact inline JPEG strictly within the remaining request budget
    }
  }
  if (!current()) return null
  if (safeInlineCap < 12000) {
    throw new Error('当前对话内容较长且图片上传暂不可用，请稍后重试或精简文字。')
  }
  return readCompressedJpegBase64(filePath, maxSide, safeInlineCap)
}

function chooseSingleImage() {
  return new Promise((resolve, reject) => {
    wx.chooseMedia({
      count: 1,
      mediaType: ['image'],
      sourceType: ['camera', 'album'],
      sizeType: ['compressed'],
      success: res => {
        const path = res?.tempFiles?.[0]?.tempFilePath
        if (path) resolve(path)
        else reject(new Error('未选择图片'))
      },
      fail: reject
    })
  })
}

Page({
  data: {
    statusReady: false,
    statusText: '正在连接 AI 厨师…',
    contextMeta: '',
    messages: [],
    quickPrompts: QUICK_PROMPTS,
    quickReplies: ['按冰箱食材排今晚菜单', '清一下快过期的菜', '两人 30 元快手晚饭'],
    draft: '',
    pendingImage: '',
    busy: false,
    confirming: false,
    readOnly: false,
    roomOffline: false,
    busyText: 'AI 主厨正在查看冰箱并思考…',
    scrollTarget: '',
    pasteSheet: false,
    pasteText: '',
    fridgeSheet: false,
    fridgeText: ''
  },

  onLoad() {
    this._cardPayloads = new Map()
    this._confirming = false
    this._pickingImage = false
    this._unloaded = false
    let rawCtx = null
    try {
      const stored = wx.getStorageSync(AGENT_CTX_KEY)
      if (stored && typeof stored === 'object') rawCtx = stored
    } catch (_) {}
    this.applyContext(rawCtx || {})
    const channel = typeof this.getOpenerEventChannel === 'function' ? this.getOpenerEventChannel() : null
    if (channel && typeof channel.on === 'function') {
      channel.on('agentContext', freshCtx => {
        if (!this._unloaded && freshCtx && typeof freshCtx === 'object') this.applyContext(freshCtx)
      })
    }
    this.loadStatus()
  },

  onUnload() {
    this._unloaded = true
  },

  applyContext(rawCtx) {
    const home = currentHome(rawCtx)
    const sameRoom = (home?.data?.room?.code || '') === (rawCtx.roomCode || '')
    const previous = this.ctx?.planOptions
    this.ctx = buildAgentContext({
      ...rawCtx,
      selfId: rawCtx.selfId ?? (sameRoom ? home?.data?.room?.selfId : ''),
      canEdit: rawCtx.canEdit ?? (sameRoom ? home?.data?.room?.canEdit : undefined),
      roomOffline: rawCtx.roomOffline ?? (sameRoom && home?.data?.roomOffline),
      fridgeRevision: rawCtx.fridgeRevision == null && sameRoom && home?.data?.fridgeStatus === 'ready'
        && (!rawCtx.selfId || home.data.room?.selfId === rawCtx.selfId)
        ? home.fridgeRevision : rawCtx.fridgeRevision
    })
    if (this._chatDiet) this.ctx.planOptions = withDiet(this.ctx.planOptions, this._chatDiet)
    const dietChanged = Boolean(previous && dietKey(previous) !== dietKey(this.ctx.planOptions))
    if (dietChanged) this.recheckCards()
    // Legacy contexts with no explicit scope require server-side routing.
    this._explicitLocal = rawCtx.fridgeScope === 'local'
    const readOnly = this.ctx.canEdit === false
    const roomOffline = Boolean(this.ctx.roomOffline)
    const fridgeCount = this.ctx.fridgeItems.length
    const dishCount = this.ctx.dishes.length
    const meta = `${this.ctx.menuName} · 菜单 ${dishCount} 道 · 冰箱 ${fridgeCount} 项`
    if (!this.data.messages.length) {
      const id = nextMsgId()
      const todayIso = currentLocalDateKey()
      const expNames = expiringFridgeNames(rawCtx.fridgeItems || this.ctx.fridgeItems, todayIso, 3, this.ctx.planOptions)
      const quickReplies = filterQuickReplies(this.data.quickReplies, rawCtx.fridgeItems || this.ctx.fridgeItems, todayIso, this.ctx.planOptions)
      const expLine = expNames.length ? `\n提醒：${expNames.join('、')}临近到期，建议优先消耗。` : ''
      this.setData({
        contextMeta: meta, readOnly, roomOffline, quickReplies, scrollTarget: 'msg-' + id,
        messages: [{
          id,
          role: 'assistant',
          content: `你好！我已同步「${this.ctx.menuName}」（当前 ${dishCount} 道菜）和冰箱 ${fridgeCount} 项库存。${expLine}\n你可以直接说想吃什么、拍菜识谱存拿手菜、拍整箱入库，或粘贴菜谱文案让我整理。`,
          actions: []
        }]
      })
    } else {
      const patch = {}
      if (this.data.contextMeta !== meta) patch.contextMeta = meta
      if (this.data.readOnly !== readOnly) patch.readOnly = readOnly
      if (this.data.roomOffline !== roomOffline) patch.roomOffline = roomOffline
      if (dietChanged) patch.quickReplies = filterQuickReplies(this.data.quickReplies, rawCtx.fridgeItems || this.ctx.fridgeItems, currentLocalDateKey(), this.ctx.planOptions)
      if (Object.keys(patch).length) this.setData(patch)
    }
  },

  retryStatus() {
    if (!this.data.statusReady && !this._statusLoading) void this.loadStatus({ retry: true })
  },

  refreshFridgeRevision() {
    const ctx = this.ctx
    if (ctx.fridgeRevision != null || ctx.fridgeScope !== 'room' || !ctx.roomCode) return
    const home = currentHome(ctx)
    if (home?.data?.fridgeStatus === 'ready' && home.data.room?.code === ctx.roomCode &&
        (!ctx.selfId || home.data.room.selfId === ctx.selfId) && ctx.sessionEpoch === getSessionEpoch() &&
        validRevision(home.fridgeRevision)) ctx.fridgeRevision = home.fridgeRevision
  },

  async loadStatus({ retry = false } = {}) {
    if (this._statusLoading) return
    if (!api.isConfigured()) {
      this._statusFailed = false
      this.setData({ statusReady: false, statusText: '未连接后端 · 请先配置云托管或后端地址' })
      return
    }
    this._statusLoading = true
    this._pendingCost = 0
    const dailyToken = this._dailyToken
    if (retry) this.setData({ statusText: '正在重新连接 AI 厨师…' })
    try {
      const status = await api.photoRequest(api.agentStatus(), 12000, '请求超时，请检查网络后重试。')
      if (this._unloaded || dailyToken !== this._dailyToken) return
      this._statusFailed = false
      if (status?.user_daily_limit > 0 && status.user_daily_calls >= status.user_daily_limit) {
        this.setData(this.quotaPatch(status, { error_code: 'daily_limit_reached' }))
      } else if (status?.ready) {
        if (status.user_daily_limit === 0 || status.user_daily_calls < status.user_daily_limit || this._limitDate !== currentLocalDateKey()) this.dailyLimitReached = false
        this._mainModel = status.models?.main || status.model || 'Agent'
        this._budgetUnlimited = status.budget_unlimited === true
        this._remainingUsd = Number.isFinite(status.remaining_usd) ? Math.max(0, status.remaining_usd - this._pendingCost) : null
        this.setData(this.quotaPatch({ model: this._mainModel, budget_unlimited: this._budgetUnlimited, remaining_usd: this._remainingUsd }))
      } else {
        this._budgetUnlimited = false
        this.setData({ statusReady: false, statusText: status?.configured
          ? '本月预算或今日配额已达上限（本地兜底）' : '后端未配置 OpenAI Key（本地兜底）' })
      }
    } catch (_) {
      if (this._unloaded || dailyToken !== this._dailyToken) return
      this._statusFailed = true
      if (this._budgetUnlimited || (Number.isFinite(this._remainingUsd) && this._remainingUsd > 0)) {
        if (retry) this.setData(this.quotaPatch({ remaining_usd: this._remainingUsd, budget_unlimited: this._budgetUnlimited }))
        return
      }
      this.setData({ statusReady: false, statusText: '后端暂不可达 · 点此重试' })
    } finally {
      this._statusLoading = false
    }
  },

  quotaPatch(meta, res = null) {
    if (res?.error_code === 'daily_limit_reached') {
      this._dailyToken = {}
      this._limitDate = currentLocalDateKey()
      this.dailyLimitReached = true
      if (Number.isFinite(meta?.remaining_usd)) this._remainingUsd = Math.max(0, meta.remaining_usd)
    }
    if (res?.error_code === 'budget_exhausted') {
      this._budgetUnlimited = false
      this._remainingUsd = 0
      return { statusReady: false, statusText: '本月预算已达上限（本地兜底）' }
    }
    if (this.dailyLimitReached) return { statusReady: false, statusText: '今日 AI 配额已达上限（本地兜底）' }
    const unlimited = meta?.budget_unlimited ?? res?.budget_unlimited
    if (unlimited === true || (this._budgetUnlimited && unlimited == null && !Number.isFinite(meta?.remaining_usd))) {
      this._budgetUnlimited = true
      this._remainingUsd = null
      this._mainModel ||= meta?.models?.main || meta?.model || res?.models?.main
      return { statusReady: true, statusText: `OpenAI ${this._mainModel || 'Agent'} · 不限额度` }
    }
    if (unlimited === false || Number.isFinite(meta?.remaining_usd)) this._budgetUnlimited = false
    if (res?.engine === 'fallback' && !meta?.model && this._remainingUsd == null) return {}
    if (Number.isFinite(meta?.remaining_usd)) {
      this._remainingUsd = Math.max(0, meta.remaining_usd)
    } else if (meta?.cache_hit !== true && Number.isFinite(meta?.estimated_usd) && meta.estimated_usd > 0) {
      if (this._statusLoading) this._pendingCost += meta.estimated_usd
      if (this._remainingUsd == null) {
        if (this._statusFailed && !this._statusLoading) void this.loadStatus()
        return {
          statusReady: true,
          statusText: `OpenAI ${this._mainModel || meta.model || 'Agent'} · 本次预计 $${meta.estimated_usd.toFixed(4)}`
        }
      }
      this._remainingUsd = Math.max(0, this._remainingUsd - meta.estimated_usd)
    } else if (this._remainingUsd == null && (meta?.model || meta?.cache_hit === true)) {
      if (this._statusFailed && !this._statusLoading) void this.loadStatus()
      return {
        statusReady: true,
        statusText: `OpenAI ${this._mainModel || meta.model || 'Agent'} · 在线`
      }
    } else return {}
    return {
      statusReady: this._remainingUsd > 0,
      statusText: `OpenAI ${this._mainModel || meta.model || 'Agent'} · 本月余 $${this._remainingUsd.toFixed(2)}`
    }
  },

  isLocked() {
    return this._unloaded || this._confirming || this._pickingImage || this.data.busy
  },

  stopTap() {},

  editDraft(e) {
    this.setData({ draft: e.detail.value })
  },

  editPasteText(e) {
    this.setData({ pasteText: e.detail.value })
  },

  editFridgeText(e) {
    this.setData({ fridgeText: e.detail.value })
  },

  closePasteSheet() {
    this.setData({ pasteSheet: false, fridgeSheet: false })
  },

  clearAttachedImage() {
    this.setData({ pendingImage: '' })
  },

  async pickAttachImage() {
    if (this.isLocked()) return
    this._pickingImage = true
    try {
      const path = await chooseSingleImage()
      if (this._unloaded) return
      this.setData({ pendingImage: path })
    } catch (_) {
      // Canceling the picker leaves the existing draft untouched.
    } finally {
      this._pickingImage = false
    }
  },

  appendMessage(msg, patch = {}) {
    const id = nextMsgId()
    const rawActions = Array.isArray(msg.actions) ? msg.actions : []
    // A replayed action ID must never replace another message's confirmation payload.
    const viewActions = rawActions.filter(Boolean).map((card, index) => {
      const { payload, ...viewCard } = card
      if (payload) (this._cardPayloads ||= new Map()).set(id + ':' + index, payload)
      viewCard.dietVersion = this._dietVersion || 0
      if (card.type === 'update_fridge') {
        this.refreshFridgeRevision()
        const revision = card.expectedRevision ?? payload?.expectedRevision ?? this.ctx.fridgeRevision
        if (validRevision(revision)) viewCard.expectedRevision = revision
      }
      return viewCard
    })
    this.setData({
      ...patch,
      [`messages[${this.data.messages.length}]`]: { ...msg, id, actions: viewActions },
      scrollTarget: 'msg-' + id
    })
    return id
  },

  recheckCards(uncertain = false) {
    this._dietVersion = (this._dietVersion || 0) + 1
    const patch = {}
    this.data.messages.forEach((msg, i) => (msg.actions || []).forEach((card, j) => {
      if (!card || card.applied || card.expired) return
      const payload = this._cardPayloads?.get(msg.id + ':' + j) || card.payload
      if (!uncertain && cardFitsDiet(card.type, payload, this.ctx.planOptions, true)) return
      const path = `messages[${i}].actions[${j}]`
      patch[path + '.expired'] = true
      patch[path + '.error'] = DIET_ERROR
    }))
    if (Object.keys(patch).length) this.setData(patch)
  },

  chatHistory() {
    return this.data.messages
      .filter((m, i, messages) => !m.isError && (m.role === 'assistant' ||
        (m.role === 'user' && !messages[i + 1]?.isError)))
      .slice(-8)
      .map(m => ({ role: m.role, content: m.content }))
  },

  tapQuickPrompt(e) {
    const item = QUICK_PROMPTS.find(p => p.id === e.currentTarget.dataset.id)
    if (!item || this.isLocked()) return
    if (item.action === 'scan_dish_photo') return this.runDishPhotoImport()
    if (item.action === 'scan_fridge') return this.runBatchFridgeScan()
    if (item.action === 'import_recipe') return this.setData({ pasteSheet: true })
    if (item.action === 'parse_fridge') return this.setData({ fridgeSheet: true })
    if (item.text) return this.sendTextMessage(item.text)
  },

  async runDishPhotoImport() {
    if (this.isLocked()) return
    this._pickingImage = true
    let path = ''
    try {
      path = await chooseSingleImage()
    } catch (_) {
      return
    } finally {
      this._pickingImage = false
    }
    if (this._unloaded || !path) return
    return this.sendTextMessage('请识别这张实拍菜图里的所有菜品，估算家常食材和简洁做法，并生成存入拿手菜卡片。', path, false)
  },

  sendQuickReply(e) {
    const text = e.currentTarget.dataset.text
    if (text && !this.isLocked()) return this.sendTextMessage(text)
  },

  sendMessage() {
    if (this.isLocked()) return
    const text = this.data.draft || ''
    const image = this.data.pendingImage
    if (!text.trim() && !image) return
    return this.sendTextMessage(text, image, true)
  },

  retryMessage(e) {
    if (this.isLocked()) return
    const idx = this.data.messages.findIndex(m => m.id === e.currentTarget.dataset.msgId)
    const msg = idx >= 0 ? this.data.messages[idx] : null
    const retry = msg?.retryPayload
    if (!retry) return
    this.setData({ [`messages[${idx}].retryPayload`]: null })
    if (retry.kind === 'scan') return this.runBatchFridgeScan(retry.imagePath)
    if (retry.kind === 'recipe') return this.submitPasteRecipe(retry.text)
    if (retry.kind === 'fridge') return this.submitQuickFridgeText(retry.text)
    const sameDraft = this.data.draft === retry.text && this.data.pendingImage === retry.imagePath
    return this.sendTextMessage(retry.text, retry.imagePath, sameDraft)
  },

  appendFailure(error, fallback, retryPayload, draft = {}) {
    this.appendMessage({
      role: 'assistant', isError: true, content: requestError(error, fallback), retryPayload
    }, { ...draft, busy: false })
  },

  async sendTextMessage(rawText, imagePath = '', fromComposer = false) {
    if (this.isLocked()) return
    const text = String(rawText || '').trim()
    if (!text && !imagePath) return
    const diet = chatDiet(text, Boolean(this._lastTurnAllergy))
    this._lastTurnAllergy = Boolean(diet)
    let quickPatch = {}
    if (diet) {
      const before = this.ctx.planOptions
      this._chatDiet = withDiet(this._chatDiet || {}, diet)
      this.ctx.planOptions = withDiet(before, diet)
      if (diet.uncertain || dietKey(before) !== dietKey(this.ctx.planOptions)) {
        this.recheckCards(diet.uncertain)
        quickPatch = {
          quickReplies: filterQuickReplies(
            this.data.quickReplies,
            this.ctx.rawFridgeItems || this.ctx.fridgeItems,
            currentLocalDateKey(),
            this.ctx.planOptions
          )
        }
      }
    }
    const history = this.chatHistory()
    this.appendMessage({ role: 'user', content: text || '请帮我看看这张照片', image: imagePath }, {
      ...(fromComposer ? { draft: '', pendingImage: '' } : {}),
      ...quickPatch,
      busy: true, busyText: imagePath ? '正在识图并生成方案…' : 'AI 主厨正在查看冰箱并思考…'
    })
    try {
      const ctx = this.ctx
      const nowDay = currentLocalDateKey()
      const baseDay = ctx.todayKey && ctx.todayKey > nowDay ? ctx.todayKey : nowDay
      const checkDay = ctx.menuDate && ctx.menuDate > baseDay ? ctx.menuDate : baseDay
      ctx.fridgeItems = filterAgentFridgeItems(ctx.rawFridgeItems, checkDay)
      const payload = fitAgentChatPayload({
        message: text, history,
        room_code: ctx.menuRoomCode || undefined,
        fridge_room_code: ctx.fridgeScope === 'room' ? (ctx.roomCode || undefined) : undefined,
        fridge_scope: ctx.fridgeScope,
        date: ctx.menuDate || undefined,
        context: {
          menu_name: ctx.menuName, area: ctx.area, fridge_scope: ctx.fridgeScope,
          plan_options: ctx.planOptions.allVeg ? { ...ctx.planOptions, meatRatio: 0 } : ctx.planOptions,
          fridge_items: ctx.fridgeItems, dishes: ctx.dishes, recipes: ctx.recipes
        }
      })
      if (imagePath) {
        const maxInlineBase64 = Math.min(68000, 86000 - utf8ByteLength(JSON.stringify(payload)))
        const imgPayload = await prepareAgentImagePayload(imagePath, 640, {
          preferInline: maxInlineBase64 >= 28000, maxInlineBase64
        }, () => !this._unloaded)
        if (this._unloaded) return
        Object.assign(payload, imgPayload)
      }
      const body = imagePath ? fitAgentChatPayload(payload) : payload
      const res = await api.photoRequest(api.agentChat(body), 45000)
      if (this._unloaded) return
      const actions = (Array.isArray(res?.actions) ? res.actions : []).map(summarizeActionCard).filter(Boolean)
      const fallback = res?.engine === 'fallback'
      if (fallback && (res.error_code || res.retryable || (res.meta?.rounds === 0 && !actions.length))) {
        this.appendMessage({
          role: 'assistant', isError: true, content: res.reply || 'AI 厨师暂时无法回复，请重试。',
          retryPayload: { kind: 'chat', text: rawText, imagePath }
        }, { busy: false, ...this.quotaPatch(res.meta, res) })
        return
      }
      const ms = res?.meta?.latency_ms
      const metaLabel = !fallback && res?.meta?.model
        ? res.meta.model + (Number.isFinite(ms) && ms >= 50 ? ` · ${(ms / 1000).toFixed(1)}s` : '') : ''
      const rawQuickReplies = Array.isArray(res?.quick_replies)
        ? res.quick_replies.filter(v => typeof v === 'string' && v.trim()).slice(0, 4) : []
      const quickReplies = rawQuickReplies.length
        ? filterQuickReplies(rawQuickReplies, this.ctx.rawFridgeItems || this.ctx.fridgeItems, currentLocalDateKey(), this.ctx.planOptions)
        : []
      this.appendMessage({ role: 'assistant', content: res?.reply || '方案已生成。', actions, metaLabel }, {
        busy: false, ...this.quotaPatch(res?.meta, res), ...(quickReplies.length ? { quickReplies } : {})
      })
    } catch (error) {
      if (this._unloaded) return
      const restore = !this.data.draft && !this.data.pendingImage ? { draft: rawText, pendingImage: imagePath } : {}
      this.appendFailure(error, 'AI 厨师暂时连接不上，请稍后重试。', { kind: 'chat', text: rawText, imagePath }, restore)
    }
  },

  async runBatchFridgeScan(imagePath = '') {
    if (this.isLocked()) return
    if (!imagePath) {
      this._pickingImage = true
      try {
        imagePath = await chooseSingleImage()
        if (this._unloaded) return
      } catch (_) {
        return
      } finally {
        this._pickingImage = false
      }
    }
    this.appendMessage({ role: 'user', content: '📷 拍整箱批量盘点食材', image: imagePath },
      { busy: true, busyText: '正在识别整箱多件食材与保质期…' })
    try {
      const imgPayload = await prepareAgentImagePayload(imagePath, 896, { preferInline: true, maxInlineBase64: 84000 }, () => !this._unloaded)
      if (this._unloaded) return
      const res = await api.photoRequest(api.agentScanFridgeBatch(imgPayload), 35000)
      if (this._unloaded) return
      const action = summarizeActionCard(res?.action)
      this.appendMessage({
        role: 'assistant', content: res?.summary || `识别完成，共找到 ${res?.items?.length || 0} 项食材。`,
        actions: action ? [action] : []
      }, { busy: false, ...this.quotaPatch(res?.meta, res) })
    } catch (error) {
      if (this._unloaded) return
      this.appendFailure(error, '整箱盘点失败，可换张光线清晰的照片再试。', { kind: 'scan', imagePath })
    }
  },

  async submitPasteRecipe(retryText) {
    if (this.isLocked()) return
    const raw = typeof retryText === 'string' ? retryText : this.data.pasteText
    const text = String(raw || '').trim()
    if (!text) return wx.showToast({ title: '请先粘贴菜谱文案', icon: 'none' })
    this.appendMessage({ role: 'user', content: `📋 导入菜谱：\n${text.slice(0, 140)}${text.length > 140 ? '…' : ''}` },
      { pasteSheet: false, busy: true, busyText: '正在拆解菜谱食材与步骤…' })
    try {
      const res = await api.photoRequest(api.agentImportRecipe({ text, servings: this.ctx.planOptions.servings || 2 }), 35000)
      if (this._unloaded) return
      const action = summarizeActionCard(res?.action)
      if (action?.type !== 'save_recipes') throw new Error('没有解析出有效的菜谱，请检查文案后重试。')
      const dish = res.dish || action.payload.recipes[0]
      this.appendMessage({
        role: 'assistant',
        content: `已为你整理好「${dish.title}」，包含 ${dish.ingredients?.length || 0} 项食材和 ${dish.steps?.length || 0} 步做法。`,
        actions: [action]
      }, { busy: false, ...this.quotaPatch(res.meta, res), ...(this.data.pasteText === raw ? { pasteText: '' } : {}) })
    } catch (error) {
      if (this._unloaded) return
      this.appendFailure(error, '菜谱解析失败，请确认内容包含食材名称或做法。', { kind: 'recipe', text: raw })
    }
  },

  async submitQuickFridgeText(retryText) {
    if (this.isLocked()) return
    const raw = typeof retryText === 'string' ? retryText : this.data.fridgeText
    const text = String(raw || '').trim()
    if (!text) return wx.showToast({ title: '请先输入食材和数量', icon: 'none' })
    this.appendMessage({ role: 'user', content: '📝 文字入库：' + text },
      { fridgeSheet: false, busy: true, busyText: '正在整理食材和数量…' })
    try {
      const res = await api.photoRequest(api.agentParseFridge({ text }), 22000)
      if (this._unloaded) return
      const source = res?.action?.payload?.added ?? res?.items
      const items = Array.isArray(source) ? source : []
      const added = items.filter(item => allowedFridgeAddition(item, this.ctx.planOptions))
      if (!added.length) throw new Error(items.length ? '已排除生活用品、待复核项和忌口食材，没有可入库的食材。' : '未识别出食材，请检查名称和数量。')
      const skipped = items.length - added.length
      const summary = skipped ? `已排除 ${skipped} 项生活用品、待复核项或忌口食材。` : '请核对食材和数量后确认入库。'
      const action = summarizeActionCard({
        id: res.action?.id, type: 'update_fridge', title: `放入冰箱（${added.length} 项）`,
        expectedRevision: res.action?.expectedRevision ?? res.action?.payload?.expectedRevision,
        payload: { added, removed_names: [] }
      })
      if (!action) throw new Error('请每次输入不超过 25 项食材。')
      this.appendMessage({ role: 'assistant', content: summary, actions: [action] },
        { busy: false, ...this.quotaPatch(res.meta, res), ...(this.data.fridgeText === raw ? { fridgeText: '' } : {}) })
    } catch (error) {
      if (this._unloaded) return
      this.appendFailure(error, '入库解析失败，请检查食材名称和数量。', { kind: 'fridge', text: raw })
    }
  },

  async confirmAction(e) {
    if (this._unloaded || this.data.busy || this._pickingImage) return
    const { msgId, cardIdx } = e.currentTarget.dataset
    const msgIndex = this.data.messages.findIndex(m => m.id === msgId)
    if (msgIndex < 0) return
    const card = this.data.messages[msgIndex]?.actions?.[cardIdx]
    if (!card?.id || card.applied || card.applying || card.expired) return
    if (this.ctx.canEdit === false) {
      return wx.showToast({
        title: this.ctx.roomOffline ? '共享菜单待同步，请返回首页重连' : '仅可查看，无法修改共享菜单',
        icon: 'none'
      })
    }
    if (this._confirming) {
      wx.showToast({ title: '正在应用上一项，请稍候', icon: 'none' })
      return
    }

    const baseKey = `messages[${msgIndex}].actions[${cardIdx}]`
    const payloadKey = msgId + ':' + cardIdx
    let cardPayload = this._cardPayloads?.get(payloadKey) || card.payload || {}
    const isMenuAction = card.type === 'add_dishes' || card.type === 'replace_planned_dishes'
    if (!isMenuAction && card.type !== 'update_fridge' && card.type !== 'save_recipes') return
    const cardDate = String(cardPayload.date || this.ctx.menuDate || '').trim()
    const liveToday = currentLocalDateKey()
    // Non-accountMenu shared rooms only represent live today's menu; route cross-date AND post-midnight cards to local dayMenus.
    const sameLiveDay = (!this.ctx.todayKey || this.ctx.todayKey === liveToday) && (!cardDate || cardDate === liveToday)
    const allowMenuRoom = Boolean(this.ctx.menuRoomCode) && (this.ctx.menuRoomAccountMenu || sameLiveDay)
    const targetRoomCode = isMenuAction
      ? (allowMenuRoom ? this.ctx.menuRoomCode : undefined)
      : card.type === 'update_fridge'
        ? (this.ctx.fridgeScope === 'room' ? (this.ctx.roomCode || undefined) : undefined)
        : (this.ctx.roomCode || undefined)

    if (getSessionEpoch() !== (Number(this.ctx.sessionEpoch) || 0)) {
      this.setData({ [`${baseKey}.error`]: '账号状态已变更，请返回首页后重试。' })
      return
    }

    const ctx = this.ctx
    const isSuperseding = card.type === 'replace_planned_dishes'
    const targetKey = `${ctx.storageKey || ''}|${targetRoomCode || 'local'}|${cardDate}`
    const mySeq = ++confirmSeq
    if (isSuperseding) latestConfirmByTarget.set(targetKey, mySeq)

    // Serialize both the remote mutation and its local enqueue across page instances
    // for fridge updates AND superseding menu replacements (prevents out-of-order shared writes).
    let serialKey, previous, pending, release
    if (card.type === 'update_fridge') {
      serialKey = `fridge|${ctx.storageKey || ''}|${ctx.sessionEpoch}|${ctx.fridgeScope}|${targetRoomCode || ''}`
    } else if (isSuperseding && targetRoomCode) {
      serialKey = `menu|${targetKey}`
    }
    if (serialKey) {
      previous = fridgeWrites.get(serialKey)
      pending = new Promise(resolve => { release = resolve })
      fridgeWrites.set(serialKey, pending)
    }
    this._confirming = true
    try {
      this.setData({ confirming: true, [`${baseKey}.applying`]: true, [`${baseKey}.error`]: '' })
      if (previous) {
        await previous
        if (this.ctx !== ctx || getSessionEpoch() !== ctx.sessionEpoch) throw new Error('账号状态已变更，请返回首页后重试。')
      }
      if (isSuperseding && latestConfirmByTarget.get(targetKey) !== mySeq) {
        throw new Error('已有更新的操作，本次旧请求已忽略。')
      }
      const recheck = (card.dietVersion || 0) !== (this._dietVersion || 0)
      if (!cardFitsDiet(card.type, cardPayload, ctx.planOptions, recheck)) {
        throw Object.assign(new Error(recheck ? DIET_ERROR : '菜品无效或与当前忌口冲突，请重新生成。'), { dietConflict: true })
      }
      const local = !targetRoomCode && ctx.fridgeScope === 'local' && this._explicitLocal
      let res
      if (local) {
        res = normalizeLocalAction(card, cardPayload, liveToday, ctx.menuDate)
      } else {
        if (card.type === 'update_fridge' && Array.isArray(cardPayload.added)) {
          const isScanPayload = cardPayload.fromScan === true || String(card.id || '').startsWith('act_scan_')
          cardPayload = { ...cardPayload, added: cardPayload.added.map(it => checkedFridgeItem(it, isScanPayload || it?.fromScan === true)) }
        }
        if (card.type === 'update_fridge') this.refreshFridgeRevision()
        const revision = card.expectedRevision ?? cardPayload.expectedRevision ?? ctx.fridgeRevision
        if (card.type === 'update_fridge' && ctx.fridgeScope === 'room' &&
            (!targetRoomCode || !validRevision(ctx.fridgeRevision) || !validRevision(revision))) {
          throw new Error('共享冰箱尚未同步，请返回首页刷新库存后再确认。')
        }
        const useRevision = card.type === 'update_fridge' && ctx.fridgeScope !== 'local' && validRevision(revision)
        res = await api.photoRequest(api.agentApplyAction({
          action_id: card.id,
          type: card.type,
          payload: useRevision ? { ...cardPayload, expectedRevision: revision } : cardPayload,
          room_code: targetRoomCode,
          ...(ctx.fridgeRoomCode ? { fridge_room_code: ctx.fridgeRoomCode } : {}),
          fridge_scope: ctx.fridgeScope || 'auto',
          ...(ctx.planOptions ? { plan_options: ctx.planOptions.allVeg ? { ...ctx.planOptions, meatRatio: 0 } : ctx.planOptions } : {})
        }), 17000)
        if (!res || res.ok === false || res.error) {
          const error = new Error(res?.message || res?.error || '应用失败，请重试。')
          error.code = res?.code
          throw error
        }
      }
      const liveEpoch = getSessionEpoch()
      if (this.ctx !== ctx || liveEpoch !== (Number(ctx.sessionEpoch) || 0)) {
        throw new Error('账号状态已变更，本次变更未写入。')
      }
      if (isSuperseding && latestConfirmByTarget.get(targetKey) !== mySeq) {
        throw new Error('已有更新的操作，本次旧请求已忽略。')
      }
      const fridgeRevision = res.fridge_revision ?? res.fridge?.revision
      if (validRevision(fridgeRevision) && (!targetRoomCode || targetRoomCode === ctx.roomCode) &&
          (ctx.fridgeRevision == null || fridgeRevision > ctx.fridgeRevision)) ctx.fridgeRevision = fridgeRevision
      const payloadAddedByName = new Map(
        (Array.isArray(cardPayload.added) ? cardPayload.added : [])
          .filter(item => item?.name)
          .map(item => [String(item.name).trim(), item])
      )
      const cardIsScan = card.type === 'update_fridge' && (cardPayload.fromScan === true || String(card.id || '').startsWith('act_scan_'))
      const addedItems = (Array.isArray(res?.added) ? res.added : []).map(item => {
        const fromPayload = payloadAddedByName.get(String(item?.name || '').trim())
        const out = receiptItem(item, fromPayload, cardIsScan)
        if (cardIsScan || item?.fromScan === true || fromPayload?.fromScan === true) out.fromScan = true
        else if (cardPayload.freshBatch === true || item?.freshBatch === true || fromPayload?.freshBatch === true) out.freshBatch = true
        const norm = normalizeAgentFridgeItem(out, ctx.today)
        if (norm) {
          if (norm.status === 'review') out.status = 'review'
          if (norm.remark) out.remark = norm.remark
          if (norm.kind === '生活用品') { out.kind = '生活用品'; out.category = '生活用品' }
        }
        return out
      })
      if (Array.isArray(res.fridge?.items)) {
        for (const item of addedItems) payloadAddedByName.set(item.name, item)
        const items = res.fridge.items.map(item => receiptItem(item, payloadAddedByName.get(item.name), cardIsScan))
        res = { ...res, fridge: { ...res.fridge, items } }
      }
      if (res.room || res.fridge) syncHomeCloudSnapshot(ctx, res)
      const baseRawFridge = Array.isArray(this.ctx.rawFridgeItems) && this.ctx.rawFridgeItems.length
        ? this.ctx.rawFridgeItems
        : Array.isArray(this.ctx.localFridgeNames) && this.ctx.localFridgeNames.length
          ? this.ctx.localFridgeNames.map(name => this.ctx.fridgeItems.find(i => i.name === name) || { name, status: 'review' })
          : this.ctx.fridgeItems
      let nextRawFridge = null
      let nextLocalNames = null
      if (res?.applied_to === 'client_local') {
        const home = currentHome(ctx)
        if (home?.ownedRoomPending?.()) {
          throw new Error('默认菜单暂未同步成功，请返回首页刷新后再试。')
        }
        if (card.type !== 'update_fridge' && !cardFitsDiet(card.type, res, ctx.planOptions, recheck)) {
          throw new Error('菜品无效或与当前忌口冲突，请重新生成菜单。')
        }
        const rawExisting = wx.getStorageSync(AGENT_DELTA_KEY)
        if (rawExisting && !Array.isArray(rawExisting)) {
          throw new Error('本地变更队列异常，请返回首页重试。')
        }
        const queue = Array.isArray(rawExisting) ? rawExisting.slice() : []
        const queuedAlready = queue.some(entry => entry?.actionId === card.id &&
          entry.storageKey === ctx.storageKey && entry.sessionEpoch === liveEpoch)
        if (card.type === 'update_fridge') {
          // Pre-check against ALL real local fridge items PLUS any pending queued deltas from sibling pages.
          let allExisting = baseRawFridge
          for (const queued of queue) {
            if (queued && queued.type === 'update_fridge'
              && (queued.storageKey || '') === (this.ctx.storageKey || '')
              && Number(queued.sessionEpoch) === liveEpoch) {
              allExisting = mergeLocalFridgeItems(
                allExisting,
                queued.added || [],
                queued.removed || [],
                liveToday
              )
            }
          }
          const limitCheck = mergeLocalFridgeItems(
            allExisting,
            addedItems,
            res?.removed || [],
            liveToday,
            { strictLimit: true }
          )
          if (!limitCheck.ok) throw new Error(limitCheck.error)
          nextLocalNames = limitCheck.items.map(i => i.name)
          nextRawFridge = limitCheck.items.map(normalizeAgentFridgeItem).filter(Boolean)
        }
        if (!queuedAlready) queue.push({
          storageKey: this.ctx.storageKey || '',
          sessionEpoch: liveEpoch,
          actionId: card.id,
          type: card.type,
          date: res.date || this.ctx.menuDate,
          dishes: res.dishes || [],
          recipes: res.recipes || [],
          ...((isMenuAction || card.type === 'save_recipes') && ctx.planOptions ? { planOptions: ctx.planOptions } : {}),
          ...(cardIsScan ? { fromScan: true } : {}),
          added: card.type === 'update_fridge' ? addedItems : (res.added || []),
          removed: res.removed || []
        })
        if (!queuedAlready) wx.setStorageSync(AGENT_DELTA_KEY, queue)
        if (!notifyHomeAgentDelta(ctx, card.id)) throw new Error('尚未保存，请检查存储空间并返回首页重试。')
      }
      // Keep in-session context fresh so follow-up chat turns see applied dishes/fridge/recipes.
      if (isMenuAction && Array.isArray(res?.dishes) && res.dishes.length) {
        if (!cardDate || cardDate === this.ctx.menuDate) {
          const dayDishes = res.room?.dayMenus?.[ctx.menuDate] ?? res.room?.dishes
          ctx.dishes = compactDishes(Array.isArray(dayDishes) ? dayDishes :
            mergeLocalDishes(ctx.dishes, res.dishes, isSuperseding))
        }
      } else if (card.type === 'update_fridge') {
        let updatedRaw
        if (Array.isArray(res?.fridge?.items)) {
          const prevByName = new Map(baseRawFridge.map(i => [i.name, i]))
          updatedRaw = res.fridge.items.slice(0, MAX_LOCAL_FRIDGE_ITEMS).map(item => {
            // A complete snapshot can omit a date that another editor cleared.
            const { expiryDate, ...prev } = prevByName.get(String(item?.name || '').trim()) || {}
            return normalizeAgentFridgeItem({ ...item, ...mergeFridgeSafety(prev, item) })
          }).filter(Boolean)
          this.ctx.localFridgeNames = updatedRaw.map(i => i.name)
        } else {
          updatedRaw = nextRawFridge || mergeLocalFridgeItems(
            baseRawFridge,
            addedItems,
            res?.removed || [],
            liveToday
          ).map(normalizeAgentFridgeItem).filter(Boolean)
          this.ctx.localFridgeNames = nextLocalNames || updatedRaw.map(i => i.name)
        }
        this.ctx.rawFridgeItems = updatedRaw
      } else if (card.type === 'save_recipes' && Array.isArray(res?.recipes) && res.recipes.length) {
        this.ctx.recipes = mergeLocalDishes(this.ctx.recipes, res.recipes.map(r => ({ title: r.title })), false)
      }
      const confirmToday = currentLocalDateKey()
      ctx.fridgeItems = filterAgentFridgeItems(ctx.rawFridgeItems, confirmToday)
      if (!this._unloaded) {
        this._cardPayloads?.delete(payloadKey)
        const quickRefresh = card.type === 'update_fridge'
          ? { quickReplies: filterQuickReplies(this.data.quickReplies, this.ctx.rawFridgeItems || ctx.fridgeItems, confirmToday, ctx.planOptions) }
          : {}
        this.setData({
          confirming: false, [`${baseKey}.applied`]: true, [`${baseKey}.applying`]: false,
          contextMeta: `${ctx.menuName} · 菜单 ${ctx.dishes.length} 道 · 冰箱 ${ctx.fridgeItems.length} 项`,
          ...quickRefresh,
          ...this.quotaPatch(res.meta)
        })
        const toastTitle = res?.summary || '已应用'
        wx.showToast({ title: toastTitle, icon: toastTitle.length > 7 ? 'none' : 'success' })
      }
    } catch (error) {
      if (!this._unloaded) {
        const errCode = error?.code || error?.detail?.code || ''
        const errMsg = error?.message || ''
        const fridgeConflict = card.type === 'update_fridge' && (errCode === 'FRIDGE_CONFLICT' ||
          error?.status === 409 || /FRIDGE_CONFLICT|冰箱库存已被其他成员更新/.test(errMsg))
        const planConflict = isMenuAction && (errCode === 'PLAN_CONFLICT' ||
          error?.status === 409 || /PLAN_CONFLICT|菜单已被其他成员更新/.test(errMsg))
        const actionConflict = errCode === 'ACTION_CONFLICT' || /ACTION_CONFLICT|请重新生成确认卡片/.test(errMsg)
        const conflict = fridgeConflict || planConflict || actionConflict
        const conflictMsg = fridgeConflict
          ? '冰箱已更新，卡片已过期。请返回首页刷新后重新生成。'
          : planConflict
            ? '菜单已更新，卡片已过期。请返回首页刷新后重新生成。'
            : '操作卡片已失效，请重新生成确认卡片。'
        this.setData({
          confirming: false, [`${baseKey}.applying`]: false, [`${baseKey}.expired`]: conflict || Boolean(error.dietConflict),
          [`${baseKey}.error`]: conflict ? conflictMsg : requestError(error, '应用失败，请重试。')
        })
      }
    } finally {
      if (pending) {
        if (fridgeWrites.get(serialKey) === pending) fridgeWrites.delete(serialKey)
        release()
      }
      if (isSuperseding && latestConfirmByTarget.get(targetKey) === mySeq) latestConfirmByTarget.delete(targetKey)
      this._confirming = false
    }
  }
})
