const { describe } = require('./photo-review')

// Both the live tracker and still-photo callbacks return a PNG string synchronously.
// Carry its render metadata for this handoff only, without retaining a photo cache.
let shadowPng
function markStickerShadow(png) {
  shadowPng = png
  Promise.resolve().then(() => { if (shadowPng === png) shadowPng = null })
}

function stickerData(png) {
  return { localSticker: png || '', stickerHasShadow: !!png && png === shadowPng }
}

function canEncodeJpeg() {
  try {
    const canvas = wx.createOffscreenCanvas({ type: '2d', width: 2, height: 2 })
    const ctx = canvas.getContext('2d')
    const image = ctx.createImageData ? ctx.createImageData(2, 2) : ctx.getImageData(0, 0, 2, 2)
    ctx.putImageData(image, 0, 0)
    return canvas.toDataURL('image/jpeg', .76)?.startsWith('data:image/jpeg;base64,/9j/') === true
  } catch (_) { return false }
}

// live.touch refreshes at even when inference was skipped. started and the
// first 16x16 signature are stable for the entire lifetime of a prediction.
function reusablePreview(stable, recent, now = Date.now()) {
  if (!stable) return false
  const start = stable.started ?? stable.at
  if (start != null && (!(now >= start) || now - start > 900)) return false
  const a = stable.sample, b = recent?.sample
  if (!a || !b || a === b) return true
  if (a.length !== 768 || b.length !== 768) return false
  return sameCenter(a, b)
}

function validFrame(frame) {
  const w = frame?.width, h = frame?.height
  return w > 0 && h > 0 && frame.data?.byteLength === w * h * 4
}

// Also check sensor frames that the tracker's sampling interval can skip.
// Read the native bytes synchronously and keep only the changed flag.
function sameCenter(a, b, frame) {
  if (!a || a.length !== 768) return false
  const w = frame?.width, h = frame?.height
  if (frame !== undefined) {
    if (!validFrame(frame)) return false
    const d = frame.data
    b = ArrayBuffer.isView(d) ? new Uint8Array(d.buffer, d.byteOffset, d.byteLength) : new Uint8Array(d)
  } else if (!b || b.length !== 768) {
    return false
  }
  let sum = 0, changed = 0
  for (let y = 5; y < 11; y++) for (let x = 5; x < 11; x++) {
    const i = (y * 16 + x) * 3
    const j = frame ? (Math.floor((y + .5) * h / 16) * w + Math.floor((x + .5) * w / 16)) * 4 : i
    const delta = Math.abs(a[i] - b[j]) + Math.abs(a[i + 1] - b[j + 1]) + Math.abs(a[i + 2] - b[j + 2])
    sum += delta
    if (delta > 90 && ++changed >= 3) return false
  }
  return sum < 36 * 3 * 12
}

// Verify the actual still photo center against the viewfinder signature before
// reusing a native-shutter preview, without modifying miniprogram/vision/.
function verifyPhotoCenter(photo, sample) {
  if (!photo || !sample || sample.length !== 768) return Promise.resolve(false)
  if (typeof wx === 'undefined' || typeof wx.createOffscreenCanvas !== 'function') return Promise.resolve(false)
  try {
    const canvas = wx.createOffscreenCanvas({ type: '2d', width: 16, height: 16 })
    const ctx = canvas?.getContext?.('2d')
    if (!ctx || typeof canvas.createImage !== 'function') return Promise.resolve(false)
    return new Promise(resolve => {
      const img = canvas.createImage()
      let settled = false
      const done = ok => { if (!settled) { settled = true; resolve(Boolean(ok)) } }
      img.onload = () => {
        try {
          ctx.clearRect?.(0, 0, 16, 16)
          ctx.drawImage(img, 0, 0, 16, 16)
          const frame = ctx.getImageData(0, 0, 16, 16)
          done(sameCenter(sample, null, { width: frame?.width || 16, height: frame?.height || 16, data: frame?.data }))
        } catch (_) { done(false) }
      }
      img.onerror = () => done(false)
      img.src = photo
    })
  } catch (_) {
    return Promise.resolve(false)
  }
}

function wantsPreview(page) {
  const d = page.data
  const empty = d.editorTarget === 'fridge' ? !d.fridgePhoto && !d.fridgePhotoRef && !d.editingFridgeName
    : !d.photo && !d.photoRef && !d.editingDishId
  return page.active && d.editor && empty && !d.photoEncoding && d.editorMode === 'camera' && !d.cameraDenied &&
    !page.captureSelection && !d.fridgeBusy && !d.saving && (!d.room || d.room.canEdit)
}

function zoomStepsFor(maxZoom) {
  if (!Number.isFinite(maxZoom) || maxZoom < 1.5) return []
  const cap = Math.floor(maxZoom * 10) / 10
  if (cap < 2) return [1, 1.5]
  const steps = [1, 2]
  if (cap >= 3) steps.push(3)
  if (cap >= 5) steps.push(5)
  return steps
}

const cameraPreview = {
  warmupCamera(dish = true) {
    if (typeof wx === 'undefined' || !wx.createOffscreenCanvas) return
    if (this._cameraWarmedDish && dish) return
    if (this._cameraWarmed && !dish) return
    this._cameraWarmed = true
    if (dish) this._cameraWarmedDish = true
    if (wx.loadSubpackage) {
      try { wx.loadSubpackage({ name: 'vision', fail() {} }) } catch (_) {}
      try { wx.loadSubpackage({ name: 'dishmodel', fail() {} }) } catch (_) {}
      try { wx.loadSubpackage({ name: 'dishvocab', fail() {} }) } catch (_) {}
    }
    try {
      require('../vision/scene.js', scene => {
        try { scene?.warmup?.(dish) } catch (_) {}
      }, () => {})
    } catch (_) {}
  },

  applyCameraZoom(rawZoom) {
    const maxZ = Math.max(1, this.data.cameraMaxZoom || 1)
    const zoom = Math.max(1, Math.min(maxZ, Math.round(Number(rawZoom || 1) * 10) / 10))
    if (!Number.isFinite(zoom)) return
    const ctx = wx.createCameraContext?.()
    if (!ctx?.setZoom) return
    const prevZoom = Number(this.data.cameraZoom || 1)
    const wasPending = Boolean(this.zoomPending)
    if (!wasPending) this.lastAppliedZoom = null
    const session = this.cameraSession || 0
    const version = this.zoomVersion = (this.zoomVersion || 0) + 1
    if (this.zoomTimer != null) clearTimeout(this.zoomTimer)
    // An earlier request can move the lens even if its callback is superseded.
    this.zoomChanged = zoom !== prevZoom || (wasPending && this.zoomChanged)
    this.zoomPending = true
    this.zoomSettledAt = Date.now()
    if (this.zoomChanged && this.data.cameraHint) {
      this.setData({ cameraHint: '' })
    }
    const settle = actual => {
      if (session !== (this.cameraSession || 0)) return
      const validActual = Number.isFinite(actual) ? Math.min(maxZ, Math.max(1, actual)) : null
      if (validActual != null) this.lastAppliedZoom = validActual
      if (version !== this.zoomVersion || !this.zoomPending) return
      if (this.zoomTimer != null) {
        clearTimeout(this.zoomTimer)
        this.zoomTimer = null
      }
      this.zoomPending = false
      const settledAt = Date.now()
      this.zoomSettledAt = settledAt
      const nextZoom = validActual != null ? validActual : (this.lastAppliedZoom ?? prevZoom)
      this.lastAppliedZoom = null
      if (validActual != null || nextZoom !== Number(this.data.cameraZoom || 1)) {
        this.setData({ cameraZoom: nextZoom })
      }
      if (this.frameWatch && (this.zoomChanged || nextZoom !== prevZoom)) {
        this.stopCameraPreview({ keepPinch: true })
        this.zoomSettledAt = settledAt
        this.onCameraReady()
      }
    }
    this.zoomTimer = setTimeout(() => settle(), 1200)
    try {
      ctx.setZoom({ zoom, success: res => settle(Number(res?.zoom ?? zoom)), fail: () => settle() })
    } catch (_) { settle() }
  },

  setCameraZoom(event) {
    if (!wantsPreview(this)) return
    const zoom = Number(event?.currentTarget?.dataset?.zoom)
    if (Number.isFinite(zoom)) this.applyCameraZoom(zoom)
  },

  onCameraTouchStart(event) {
    const touches = event?.touches
    if (!touches || touches.length < 2 || !wantsPreview(this) || (this.data.cameraMaxZoom || 1) <= 1.2) return
    const dx = touches[0].clientX - touches[1].clientX
    const dy = touches[0].clientY - touches[1].clientY
    this._pinch = { dist: Math.max(12, Math.hypot(dx, dy)), startZoom: this.data.cameraZoom || 1, lastAt: 0 }
  },

  onCameraTouchMove(event) {
    const touches = event?.touches
    const pinch = this._pinch
    if (!pinch || !touches || touches.length < 2 || !wantsPreview(this)) return
    const now = Date.now()
    if (now - pinch.lastAt < 45) return
    pinch.lastAt = now
    const dx = touches[0].clientX - touches[1].clientX
    const dy = touches[0].clientY - touches[1].clientY
    const ratio = Math.hypot(dx, dy) / pinch.dist
    this.applyCameraZoom(pinch.startZoom * ratio)
  },

  onCameraTouchEnd() {
    this._pinch = null
  },

  onCameraReady(event) {
    if (event) {
      const rawMax = Number(event.detail?.maxZoom)
      const cameraMaxZoom = Number.isFinite(rawMax) && rawMax > 1 ? Math.min(8, Math.floor(rawMax * 10) / 10) : 1
      this._pinch = null
      this.cameraSession = (this.cameraSession || 0) + 1
      this.lastAppliedZoom = null
      this.zoomVersion = (this.zoomVersion || 0) + 1
      this.zoomPending = false
      this.zoomSettledAt = this.frameWatch ? Date.now() : null
      this.setData({ cameraMaxZoom, cameraZoom: 1, cameraZoomSteps: zoomStepsFor(cameraMaxZoom) })
    }
    if (this.frameWatch || !wantsPreview(this) || !wx.createCameraContext) return
    const scope = this.fridgeScope
    const target = this.data.editorTarget
    const dish = target !== 'fridge'
    const watch = this.frameWatch = { scope, target, jpegReady: canEncodeJpeg() }
    if (wx.loadSubpackage) {
      try { wx.loadSubpackage({ name: 'dishmodel', fail() {} }) } catch (_) {}
      try { wx.loadSubpackage({ name: 'dishvocab', fail() {} }) } catch (_) {}
    }
    const active = () => this.frameWatch === watch && scope === this.fridgeScope && this.data.editorTarget === target && wantsPreview(this)
    const fail = () => { if (this.frameWatch === watch) this.stopCameraPreview() }
    try {
      require('../vision/scene.js', scene => {
        if (!active()) return fail()
        try {
          const camera = wx.createCameraContext()
          if (!camera?.onCameraFrame || !scene.tracking) return fail()
          try { scene.warmup?.(dish) } catch (_) {}
          const newTracker = () => scene.tracking(scope, name => {
            if (!active()) return
            const stable = watch.tracker?.current?.()
            watch.initialSig = stable?.qSig
            const match = stable?.match
            const kind = name && (dish ? match?.kind : describe(name).kind)
            const label = name && kind !== '生活用品' && kind !== '宠物' ? name : ''
            if (this.data.cameraHint !== label) this.setData({ cameraHint: label })
          }, dish, dish ? this.data.recipeLibrary : null)
          watch.tracker = newTracker()
          watch.listener = camera.onCameraFrame(frame => {
            if (!active() || !validFrame(frame)) return
            const stable = watch.tracker.current?.()
            if (stable && (!reusablePreview(stable) || (watch.initialSig && !sameCenter(watch.initialSig, null, frame)))) {
              // Refresh the hint as well as the shutter cache. Otherwise a
              // stationary subject could leave an expired quick-fill button.
              watch.tracker.stop()
              watch.initialSig = null
              watch.tracker = newTracker()
            }
            watch.tracker.frame(frame)
          })
          watch.listener.start({ fail })
          if (!dish && this.data.fridgeItems?.length) {
            watch.timer = setTimeout(() => {
              if (!active()) return
              try { scene.indexStock?.(scope, this.data.fridgeItems, active)?.catch(() => {}) } catch (_) {}
            }, 650)
          }
        } catch (_) { fail() }
      }, fail)
    } catch (_) { fail() }
  },

  stopCameraPreview({ keepPinch = false } = {}) {
    if (!keepPinch) {
      this._pinch = null
      this.cameraSession = (this.cameraSession || 0) + 1
      this.lastAppliedZoom = this.zoomSettledAt = null
      this.zoomChanged = false
      if (this.data.cameraZoom > 1) this.setData({ cameraZoom: 1 })
    }
    if (this.zoomTimer != null) {
      clearTimeout(this.zoomTimer)
      this.zoomTimer = null
    }
    this.zoomPending = false
    const watch = this.frameWatch
    this.frameWatch = null
    if (watch?.timer != null) clearTimeout(watch.timer)
    watch?.tracker?.stop()
    try { watch?.listener?.stop() } catch (_) {}
    if (this.data.cameraHint) this.setData({ cameraHint: '' })
  },

  // Quick-fill from stable viewfinder suggestion without saving a photo.
  takeNameOnly() {
    const preview = this.frameWatch?.tracker?.current()
    if (!reusablePreview(preview, this.frameWatch?.tracker?.grabFresh?.(260))) return
    if (this.zoomPending || (this.zoomSettledAt != null && !(preview?.at > this.zoomSettledAt + 120))) return
    const name = preview?.match?.name
    if (!wantsPreview(this) || !name || name !== this.data.cameraHint || this.frameWatch.scope !== this.fridgeScope ||
        this.frameWatch.target !== this.data.editorTarget) return
    if (this.data.editorTarget !== 'fridge' && preview.match.source !== 'dish' && !preview.match.stable) return
    this.stopCameraPreview()
    this.switchEditorMode({ currentTarget: { dataset: { mode: 'text' } } })
    if (this.data.editorTarget === 'fridge') {
      this.appendFridgePreset({ currentTarget: { dataset: { food: name } } })
    } else {
      this.setData({
        ...(!this.data.draft.title.trim() ? { 'draft.title': name } : {}),
        dishPicks: this.suggestedIngredients(preview.match)
      })
    }
  }
}

module.exports = { cameraPreview, zoomStepsFor, markStickerShadow, stickerData, canEncodeJpeg, reusablePreview, sameCenter, verifyPhotoCenter }
