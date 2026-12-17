const { describe } = require('./photo-review')

function wantsPreview(page) {
  const d = page.data
  return page.active && d.editor && d.editorTarget === 'fridge' && d.editorMode === 'camera' &&
    !d.fridgePhoto && !d.fridgePhotoRef && !d.editingFridgeName && !d.cameraDenied &&
    !page.captureSelection && !d.fridgeBusy && !d.saving && (!d.room || d.room.canEdit)
}

const cameraPreview = {
  changePhotoMode(event) {
    if (this.captureSelection || this.data.fridgePhoto || this.data.fridgePhotoRef ||
        this.data.fridgeBusy || this.data.saving || this.data.editingFridgeName) return
    this.setData({ deviceOnly: event.currentTarget.dataset.method !== 'cloud' })
  },

  onCameraReady() {
    if (this.frameWatch || !wantsPreview(this) || !wx.createCameraContext) return
    const scope = this.fridgeScope
    const watch = this.frameWatch = { scope }
    const active = () => this.frameWatch === watch && scope === this.fridgeScope && wantsPreview(this)
    const fail = () => { if (this.frameWatch === watch) this.stopCameraPreview() }
    try {
      require('../vision/scene.js', scene => {
        if (!active()) return fail()
        try {
          const camera = wx.createCameraContext()
          scene.warmup()
          if (!camera?.onCameraFrame || !scene.tracking) return fail()
          watch.tracker = scene.tracking(scope, name => {
            if (!active()) return
            const label = name && describe(name).kind !== '生活用品' ? name : ''
            if (this.data.cameraHint !== label) this.setData({ cameraHint: label })
          })
          watch.listener = camera.onCameraFrame(frame => {
            if (active()) watch.tracker.frame(frame)
          })
          watch.listener.start({ fail })
          try { scene.indexStock?.(scope, this.data.fridgeItems, active)?.catch(() => {}) } catch (_) {}
        } catch (_) { fail() }
      }, fail)
    } catch (_) { fail() }
  },

  stopCameraPreview() {
    const watch = this.frameWatch
    this.frameWatch = null
    watch?.tracker?.stop()
    try { watch?.listener?.stop() } catch (_) {}
    if (this.data.cameraHint) this.setData({ cameraHint: '' })
  },

  // Explicit name-only capture: no takePhoto, media upload or cloud inference.
  takeNameOnly() {
    const name = this.frameWatch?.tracker?.current()?.match.name
    if (!wantsPreview(this) || !name || name !== this.data.cameraHint || this.frameWatch.scope !== this.fridgeScope) return
    this.stopCameraPreview()
    this.switchEditorMode({ currentTarget: { dataset: { mode: 'text' } } })
    this.appendFridgePreset({ currentTarget: { dataset: { food: name } } })
  }
}

module.exports = { cameraPreview }
