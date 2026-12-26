const api = require('../utils/backend-client')
const media = require('../utils/media-sync')
const {
  AGENT_CTX_KEY,
  AGENT_DELTA_KEY,
  MAX_LOCAL_FRIDGE_ITEMS,
  QUICK_PROMPTS,
  getSessionEpoch,
  buildAgentContext,
  summarizeActionCard,
  normalizeAgentFridgeItem,
  filterAgentFridgeItems,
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

function currentLocalDateKey() {
  const d = new Date()
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function notifyHomeAgentDelta(agentUnloaded = false) {
  try {
    const pages = typeof getCurrentPages === 'function' ? getCurrentPages() : []
    const home = Array.isArray(pages) && pages[0]
    if (!home || home.unloaded || typeof home.applyPendingAgentDelta !== 'function') return false
    if (!agentUnloaded && !home.active && pages[pages.length - 1] !== home) return false
    if (home.data?.editor) {
      home.pendingAgentDelta = true
      return false
    }
    home.applyPendingAgentDelta()
    return true
  } catch (_) {
    return false
  }
}

async function readCompressedJpegBase64(filePath, maxSide = 768) {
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
        const b64 = canvas.toDataURL('image/jpeg', q).split(',')[1]
        if (b64 && b64.length <= SAFE_INLINE_BASE64_LIMIT) return { mime: 'image/jpeg', data_base64: b64 }
      }
    } catch (_) {
      // Fall through to wx.compressImage
    }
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
    if (!b64 || b64.length > MAX_FALLBACK_BASE64_LIMIT) {
      throw new Error('图片过大，请裁切或换一张清晰小图再试。')
    }
    return { mime: 'image/jpeg', data_base64: b64 }
  } finally {
    if (compressed?.tempFilePath && compressed.tempFilePath !== filePath) {
      try { wx.getFileSystemManager().unlink({ filePath: compressed.tempFilePath, fail() {} }) } catch (_) {}
    }
  }
}

async function prepareAgentImagePayload(filePath, maxSide = 896) {
  // Prefer chunked ephemeral upload (removeBg: false, ephemeral: true) so >100 KiB photos
  // never hit CloudRun 413 limits AND never bloat permanent collab_media storage.
  if (api.isConfigured()) {
    try {
      const ref = await media.preparePhotoForSync(filePath, true, { removeBg: false, ephemeral: true })
      if (media.isUserMediaRef(ref)) {
        return { media_id: ref.slice('collab-media://'.length) }
      }
    } catch (_) {
      // Fall back to compact inline JPEG under 90 KiB base64
    }
  }
  return readCompressedJpegBase64(filePath, maxSide)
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
    busyText: 'AI 主厨正在查看冰箱并思考…',
    scrollTarget: 'msg-bottom',
    pasteSheet: false,
    pasteText: ''
  },

  onLoad() {
    this._cardPayloads = new Map()
    this._confirming = false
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
        if (freshCtx && typeof freshCtx === 'object') this.applyContext(freshCtx)
      })
    }
    this.loadStatus()
  },

  onUnload() {
    this._unloaded = true
  },

  applyContext(rawCtx) {
    this.ctx = buildAgentContext(rawCtx)
    const fridgeCount = this.ctx.fridgeItems.length
    const dishCount = this.ctx.dishes.length
    const meta = `${this.ctx.menuName} · 菜单 ${dishCount} 道 · 冰箱 ${fridgeCount} 项`
    if (!this.data.messages.length) {
      this.setData({
        contextMeta: meta,
        messages: [{
          id: nextMsgId(),
          role: 'assistant',
          content: `你好！我已同步「${this.ctx.menuName}」（当前 ${dishCount} 道菜）和冰箱 ${fridgeCount} 项库存。\n你可以直接说想吃什么、拍一张整个冰箱批量入库，或粘贴菜谱文案让我整理。`,
          actions: []
        }]
      })
    } else {
      this.setData({ contextMeta: meta })
    }
  },

  refreshContextMeta() {
    if (!this.ctx) return
    this.setData({
      contextMeta: `${this.ctx.menuName} · 菜单 ${this.ctx.dishes.length} 道 · 冰箱 ${this.ctx.fridgeItems.length} 项`
    })
  },

  async loadStatus() {
    if (!api.isConfigured()) {
      this.setData({ statusReady: false, statusText: '未连接后端 · 请先配置云托管或后端地址' })
      return
    }
    try {
      const status = await api.agentStatus()
      if (status?.ready) {
        this.setData({
          statusReady: true,
          statusText: `OpenAI ${status.models?.main || 'Agent'} 已就绪 · 本月余 $${Number(status.remaining_usd || 0).toFixed(2)}`
        })
      } else if (status?.configured) {
        this.setData({ statusReady: false, statusText: '本月预算或今日配额已达上限（本地兜底）' })
      } else {
        this.setData({ statusReady: false, statusText: '后端未配置 OpenAI Key（本地兜底）' })
      }
    } catch (_) {
      this.setData({ statusReady: false, statusText: '后端暂不可达，请稍后重试' })
    }
  },

  stopTap() {},

  editDraft(e) {
    this.setData({ draft: e.detail.value })
  },

  editPasteText(e) {
    this.setData({ pasteText: e.detail.value })
  },

  closePasteSheet() {
    this.setData({ pasteSheet: false })
  },

  clearAttachedImage() {
    this.setData({ pendingImage: '' })
  },

  async pickAttachImage() {
    try {
      const path = await chooseSingleImage()
      this.setData({ pendingImage: path })
    } catch (_) {}
  },

  appendMessage(msg) {
    const id = nextMsgId()
    const rawActions = Array.isArray(msg.actions) ? msg.actions : []
    // Keep heavy action payloads on the logic layer rather than serializing them into view setData.
    const viewActions = rawActions.map(card => {
      if (card && card.id && card.payload) {
        this._cardPayloads.set(card.id, card.payload)
      }
      const { payload: _omit, ...viewCard } = card
      return viewCard
    })
    const idx = this.data.messages.length
    this.setData({
      [`messages[${idx}]`]: { id, ...msg, actions: viewActions },
      scrollTarget: 'msg-bottom'
    })
    return id
  },

  chatHistory() {
    return this.data.messages
      .slice(-8)
      .filter(m => m.role === 'user' || m.role === 'assistant')
      .map(m => ({ role: m.role, content: m.content }))
  },

  tapQuickPrompt(e) {
    const id = e.currentTarget.dataset.id
    const item = QUICK_PROMPTS.find(p => p.id === id)
    if (!item || this.data.busy) return
    if (item.action === 'scan_fridge') return this.runBatchFridgeScan()
    if (item.action === 'import_recipe') return this.setData({ pasteSheet: true })
    if (item.text) this.sendTextMessage(item.text)
  },

  sendQuickReply(e) {
    const text = e.currentTarget.dataset.text
    if (text && !this.data.busy) this.sendTextMessage(text)
  },

  sendMessage() {
    if (this.data.busy) return
    const text = String(this.data.draft || '').trim()
    const image = this.data.pendingImage
    if (!text && !image) return
    this.setData({ draft: '', pendingImage: '' })
    this.sendTextMessage(text, image)
  },

  async sendTextMessage(text, imagePath = '') {
    const display = text || '请帮我看看这张照片'
    const history = this.chatHistory()
    this.appendMessage({ role: 'user', content: display, image: imagePath })
    this.setData({ busy: true, busyText: imagePath ? '正在识图并生成方案…' : 'AI 主厨正在查看冰箱并思考…', scrollTarget: 'msg-loading' })
    try {
      const payload = {
        message: text,
        history,
        room_code: this.ctx.menuRoomCode || undefined,
        fridge_room_code: this.ctx.fridgeScope === 'room' ? (this.ctx.roomCode || undefined) : undefined,
        fridge_scope: this.ctx.fridgeScope || 'auto',
        date: this.ctx.menuDate || undefined,
        context: {
          menu_name: this.ctx.menuName,
          area: this.ctx.area,
          fridge_scope: this.ctx.fridgeScope || 'auto',
          plan_options: this.ctx.planOptions,
          fridge_items: this.ctx.fridgeItems,
          dishes: this.ctx.dishes,
          recipes: this.ctx.recipes
        }
      }
      if (imagePath) {
        const imgPayload = await prepareAgentImagePayload(imagePath, 768)
        Object.assign(payload, imgPayload)
      }
      const res = await api.agentChat(payload)
      const actions = (Array.isArray(res?.actions) ? res.actions : []).map(summarizeActionCard).filter(Boolean)
      const metaLabel = res?.meta?.model
        ? `${res.meta.model} · ${(Number(res.meta.latency_ms || 0) / 1000).toFixed(1)}s`
        : ''
      this.appendMessage({
        role: 'assistant',
        content: res?.reply || '方案已生成。',
        actions,
        metaLabel
      })
      if (Array.isArray(res?.quick_replies) && res.quick_replies.length) {
        this.setData({ quickReplies: res.quick_replies.slice(0, 4) })
      }
      this.loadStatus()
    } catch (error) {
      this.appendMessage({
        role: 'assistant',
        content: error?.message || 'AI 厨师暂时连接不上，请稍后重试。',
        actions: []
      })
    } finally {
      this.setData({ busy: false })
    }
  },

  async runBatchFridgeScan() {
    let imagePath = ''
    try {
      imagePath = await chooseSingleImage()
    } catch (_) {
      return
    }
    this.appendMessage({ role: 'user', content: '📷 拍整箱批量盘点食材', image: imagePath })
    this.setData({ busy: true, busyText: '正在识别整箱多件食材与保质期…', scrollTarget: 'msg-loading' })
    try {
      const imgPayload = await prepareAgentImagePayload(imagePath, 896)
      const res = await api.agentScanFridgeBatch(imgPayload)
      const actions = res?.action ? [summarizeActionCard(res.action)].filter(Boolean) : []
      this.appendMessage({
        role: 'assistant',
        content: res?.summary || `识别完成，共找到 ${(res?.items || []).length} 项食材。`,
        actions
      })
      this.loadStatus()
    } catch (error) {
      this.appendMessage({
        role: 'assistant',
        content: error?.message || '整箱盘点失败，可换张光线清晰的照片再试。',
        actions: []
      })
    } finally {
      this.setData({ busy: false })
    }
  },

  async submitPasteRecipe() {
    const text = String(this.data.pasteText || '').trim()
    if (!text || this.data.busy) return
    this.setData({ pasteSheet: false, pasteText: '', busy: true, busyText: '正在拆解菜谱食材与步骤…' })
    this.appendMessage({ role: 'user', content: `📋 导入菜谱：\n${text.slice(0, 140)}${text.length > 140 ? '…' : ''}` })
    try {
      const res = await api.agentImportRecipe({ text, servings: this.ctx.planOptions.servings || 2 })
      const actions = res?.action ? [summarizeActionCard(res.action)].filter(Boolean) : []
      const title = res?.dish?.title || '新菜谱'
      this.appendMessage({
        role: 'assistant',
        content: `已为你整理好「${title}」，包含 ${(res?.dish?.ingredients || []).length} 项食材和 ${(res?.dish?.steps || []).length} 步做法，点下方卡片一键收藏！`,
        actions
      })
      this.loadStatus()
    } catch (error) {
      this.appendMessage({
        role: 'assistant',
        content: error?.message || '菜谱解析失败，请确认内容包含食材名称或做法。',
        actions: []
      })
    } finally {
      this.setData({ busy: false })
    }
  },

  async confirmAction(e) {
    const { msgId, cardIdx } = e.currentTarget.dataset
    const msgIndex = this.data.messages.findIndex(m => m.id === msgId)
    if (msgIndex < 0) return
    const card = this.data.messages[msgIndex]?.actions?.[cardIdx]
    if (!card || card.applied || card.applying) return
    if (this._confirming) {
      wx.showToast({ title: '正在应用上一项，请稍候', icon: 'none' })
      return
    }

    const baseKey = `messages[${msgIndex}].actions[${cardIdx}]`
    const cardPayload = this._cardPayloads?.get(card.id) || card.payload || {}
    const isMenuAction = card.type === 'add_dishes' || card.type === 'replace_planned_dishes'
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
      this.setData({ [`${baseKey}.applying`]: true, [`${baseKey}.error`]: '' })
      if (previous) {
        await previous
        if (this.ctx !== ctx || getSessionEpoch() !== ctx.sessionEpoch) throw new Error('账号状态已变更，请返回首页后重试。')
      }
      if (isSuperseding && latestConfirmByTarget.get(targetKey) !== mySeq) {
        throw new Error('已有更新的操作，本次旧请求已忽略。')
      }
      const res = await api.agentApplyAction({
        action_id: card.id,
        type: card.type,
        payload: cardPayload,
        room_code: targetRoomCode,
        fridge_scope: this.ctx.fridgeScope || 'auto'
      })
      const liveEpoch = getSessionEpoch()
      if (this.ctx !== ctx || liveEpoch !== (Number(ctx.sessionEpoch) || 0)) {
        throw new Error('账号状态已变更，本次变更未写入。')
      }
      if (isSuperseding && latestConfirmByTarget.get(targetKey) !== mySeq) {
        throw new Error('已有更新的操作，本次旧请求已忽略。')
      }
      const payloadAddedByName = new Map(
        (Array.isArray(cardPayload.added) ? cardPayload.added : [])
          .filter(item => item?.name)
          .map(item => [String(item.name).trim(), item])
      )
      const addedItems = (Array.isArray(res?.added) ? res.added : []).map(item => {
        const fromPayload = payloadAddedByName.get(String(item?.name || '').trim())
        return fromPayload ? { ...item, ...mergeFridgeSafety(fromPayload, item) } : item
      })
      const baseRawFridge = Array.isArray(this.ctx.rawFridgeItems) && this.ctx.rawFridgeItems.length
        ? this.ctx.rawFridgeItems
        : Array.isArray(this.ctx.localFridgeNames) && this.ctx.localFridgeNames.length
          ? this.ctx.localFridgeNames.map(name => this.ctx.fridgeItems.find(i => i.name === name) || { name, status: 'review' })
          : this.ctx.fridgeItems
      let nextRawFridge = null
      let nextLocalNames = null
      if (res?.applied_to === 'client_local') {
        const rawExisting = wx.getStorageSync(AGENT_DELTA_KEY)
        if (rawExisting && !Array.isArray(rawExisting)) {
          throw new Error('本地变更队列异常，请返回首页重试。')
        }
        const queue = Array.isArray(rawExisting) ? rawExisting.slice() : []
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
                queued.date || this.ctx.menuDate || this.ctx.todayKey
              )
            }
          }
          const limitCheck = mergeLocalFridgeItems(
            allExisting,
            addedItems,
            res?.removed || [],
            this.ctx.menuDate || this.ctx.todayKey,
            { strictLimit: true }
          )
          if (!limitCheck.ok) throw new Error(limitCheck.error)
          nextLocalNames = limitCheck.items.map(i => i.name)
          nextRawFridge = mergeLocalFridgeItems(
            baseRawFridge,
            addedItems,
            res?.removed || [],
            this.ctx.menuDate || this.ctx.todayKey
          ).map(normalizeAgentFridgeItem).filter(Boolean)
        }
        queue.push({
          storageKey: this.ctx.storageKey || '',
          sessionEpoch: liveEpoch,
          actionId: card.id,
          type: card.type,
          date: res.date || this.ctx.menuDate,
          dishes: res.dishes || [],
          recipes: res.recipes || [],
          added: card.type === 'update_fridge' ? addedItems : (res.added || []),
          removed: res.removed || []
        })
        wx.setStorageSync(AGENT_DELTA_KEY, queue)
        notifyHomeAgentDelta(this._unloaded)
      }
      // Keep in-session context fresh so follow-up chat turns see applied dishes/fridge/recipes.
      if (isMenuAction && Array.isArray(res?.dishes) && res.dishes.length) {
        if (!cardDate || cardDate === this.ctx.menuDate) {
          this.ctx.dishes = mergeLocalDishes(this.ctx.dishes, res.dishes, card.type === 'replace_planned_dishes')
          if (!this._unloaded) this.refreshContextMeta()
        }
      } else if (card.type === 'update_fridge') {
        let updatedRaw
        if (Array.isArray(res?.fridge?.items)) {
          const prevByName = new Map(baseRawFridge.map(i => [i.name, i]))
          updatedRaw = res.fridge.items.slice(0, MAX_LOCAL_FRIDGE_ITEMS).map(item => {
            const prev = prevByName.get(String(item?.name || '').trim())
            return normalizeAgentFridgeItem(prev ? { ...item, ...mergeFridgeSafety(prev, item) } : item)
          }).filter(Boolean)
          this.ctx.localFridgeNames = updatedRaw.map(i => i.name)
        } else {
          updatedRaw = nextRawFridge || mergeLocalFridgeItems(
            baseRawFridge,
            addedItems,
            res?.removed || [],
            this.ctx.menuDate || this.ctx.todayKey
          ).map(normalizeAgentFridgeItem).filter(Boolean)
          this.ctx.localFridgeNames = nextLocalNames || updatedRaw.map(i => i.name)
        }
        this.ctx.rawFridgeItems = updatedRaw
        this.ctx.fridgeItems = filterAgentFridgeItems(updatedRaw)
        if (!this._unloaded) this.refreshContextMeta()
      } else if (card.type === 'save_recipes' && Array.isArray(res?.recipes) && res.recipes.length) {
        this.ctx.recipes = mergeLocalDishes(this.ctx.recipes, res.recipes.map(r => ({ title: r.title })), false)
        if (!this._unloaded) this.refreshContextMeta()
      }
      if (!this._unloaded) {
        this.setData({ [`${baseKey}.applied`]: true, [`${baseKey}.applying`]: false })
        const toastTitle = res?.summary || '已应用'
        wx.showToast({ title: toastTitle, icon: toastTitle.length > 7 ? 'none' : 'success' })
      }
    } catch (error) {
      if (!this._unloaded) {
        this.setData({
          [`${baseKey}.applying`]: false,
          [`${baseKey}.error`]: error?.message || '应用失败，请重试。'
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
