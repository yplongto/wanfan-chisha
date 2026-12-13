const api = require('./backend-client')

function buildLabel() {
  // WeChat does not always expose a version number for developer previews.
  let info
  try { info = wx.getAccountInfoSync().miniProgram } catch (_) {}
  const channel = { develop: '开发版', trial: '体验版', release: '正式版' }[info?.envVersion]
  return [channel, info?.envVersion === 'release' && info.version || '2.2.1'].filter(Boolean).join(' · ')
}

const captureModeData = {
  buildLabel: buildLabel(), photoOnline: false, localPhoto: false, hasOriginal: false, photoTiming: '',
  manualFoods: ['鸡蛋', '番茄', '土豆', '红薯', '青菜']
}

const captureModeControls = {
  changePhotoMode(event) {
    const enabled = event.detail.value
    if (enabled && !api.isConfigured()) {
      wx.showToast({ title: '暂时无法联网抠图', icon: 'none' })
    }
    this.setData({ photoOnline: !!enabled && api.isConfigured() })
  },

  showOriginal() {
    const path = this.captureDraft?.path
    if (path) wx.previewImage({ urls: [path] })
  },

  enhancePhoto() {
    const draft = this.captureDraft
    const path = draft?.path || draft?.saved
    if (!draft?.local || !path || this.data.saving || this.data.fridgeBusy) return
    if (!api.isConfigured()) return wx.showToast({ title: '请检查服务连接', icon: 'none' })
    this.stopPhotoScan()
    // Opt in for this photo only. Keep the user's mode for subsequent photos.
    return this.captureImage(({ success }) => success(path), true, draft)
  },

  useFridgeSubject(event) {
    const { subject, fridgeText, fridgeBusy, editingFridgeName } = this.data
    if (!fridgeBusy && !editingFridgeName && !fridgeText.trim() && subject?.kind === '食物') {
      const choice = event?.currentTarget?.dataset?.food
      const corrected = subject.alternatives?.includes(choice)
      this.setData({ fridgeText: corrected ? choice : subject.name, fridgeMessage: '' })
      if (corrected) this.dismissSubject()
    }
  }
}

module.exports = { captureModeData, captureModeControls }
