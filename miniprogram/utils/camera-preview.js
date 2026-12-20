const { describe } = require('./photo-review')

function wantsPreview(page) {
  const d = page.data
  const empty = d.editorTarget === 'fridge' ? !d.fridgePhoto && !d.fridgePhotoRef && !d.editingFridgeName
    : !d.photo && !d.photoRef && !d.editingDishId
  return page.active && d.editor && empty && d.editorMode === 'camera' && !d.cameraDenied &&
    !page.captureSelection && !d.fridgeBusy && !d.saving && (!d.room || d.room.canEdit)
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
      // Load dishmodel + dishvocab for BOTH dish & fridge modes so on-device 512-d
      // CLIP recognition and fast matte work seamlessly across recipes and fridge!
      try { wx.loadSubpackage({ name: 'dishmodel', fail() {} }) } catch (_) {}
      try { wx.loadSubpackage({ name: 'dishvocab', fail() {} }) } catch (_) {}
    }
    try {
      require('../vision/scene.js', scene => {
        try { scene?.warmup?.(dish) } catch (_) {}
      }, () => {})
    } catch (_) {}
  },

  onCameraReady() {
    if (this.frameWatch || !wantsPreview(this) || !wx.createCameraContext) return
    const scope = this.fridgeScope
    const target = this.data.editorTarget
    const dish = target !== 'fridge'
    const watch = this.frameWatch = { scope, target }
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
          watch.tracker = scene.tracking(scope, name => {
            if (!active()) return
            const match = watch.tracker?.current?.()?.match
            const kind = name && (dish ? match?.kind : describe(name).kind)
            const label = name && kind !== '生活用品' && kind !== '宠物' ? name : ''
            if (this.data.cameraHint !== label) this.setData({ cameraHint: label })
          }, dish, dish ? this.data.recipeLibrary : null)
          watch.listener = camera.onCameraFrame(frame => {
            if (active()) watch.tracker.frame(frame)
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

  stopCameraPreview() {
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

module.exports = { cameraPreview }
