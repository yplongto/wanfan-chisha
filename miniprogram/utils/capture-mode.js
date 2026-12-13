function buildLabel() {
  // WeChat does not always expose a version number for developer previews.
  let info
  try { info = wx.getAccountInfoSync().miniProgram } catch (_) {}
  const channel = { develop: '开发版', trial: '体验版', release: '正式版' }[info?.envVersion]
  return [channel, info?.envVersion === 'release' && info.version || '2.2.3'].filter(Boolean).join(' · ')
}

const captureModeData = {
  buildLabel: buildLabel(), localPhoto: false, hasOriginal: false, photoTiming: '',
  manualFoods: ['鸡蛋', '番茄', '土豆', '红薯', '青菜']
}

const captureModeControls = {
  showOriginal() {
    const path = this.captureDraft?.path || this.captureDraft?.saved
    if (path) wx.previewImage({ urls: [path] })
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
