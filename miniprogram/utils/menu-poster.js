// Thin main-package facade; full canvas poster renderer lives in the `agent` subpackage.
const menuShareData = {
  menuShareOpen: false,
  menuShareLoading: false,
  menuShareImage: '',
  menuShareHeight: 0,
  menuShareNotice: ''
}

let posterImpl = null
let pendingPosterLoad = null

function loadPosterImpl() {
  if (posterImpl) return Promise.resolve(posterImpl)
  if (pendingPosterLoad) return pendingPosterLoad
  let settled = false
  let failed = false
  let task = null
  task = new Promise((resolve, reject) => {
    const onFail = err => {
      if (settled) return
      settled = true
      failed = true
      if (pendingPosterLoad === task) pendingPosterLoad = null
      reject(err || new Error('海报模块加载失败'))
    }
    try {
      const syncMod = require('../agent/menu-poster.js', mod => {
        if (settled) return
        settled = true
        posterImpl = mod
        if (pendingPosterLoad === task) pendingPosterLoad = null
        resolve(mod)
      }, onFail)
      if (!settled && syncMod && typeof syncMod === 'object') {
        settled = true
        posterImpl = syncMod
        if (pendingPosterLoad === task) pendingPosterLoad = null
        resolve(syncMod)
      }
    } catch (err) {
      onFail(err)
    }
  })
  if (!settled && !failed && !posterImpl) pendingPosterLoad = task
  return task
}

const menuShareControls = {
  openMenuShare(event) {
    if (this.unloaded) return
    if (posterImpl) return posterImpl.menuShareControls.openMenuShare.call(this, event)
    const originTab = this.data.tab
    const originRoom = this.data.room?.code || ''
    const originDate = this.data.menuDate || ''
    const token = (this._posterLoadToken = (this._posterLoadToken || 0) + 1)
    return loadPosterImpl().then(
      mod => {
        if (this.unloaded || this._posterLoadToken !== token) return
        if (this.data.tab !== originTab || (this.data.room?.code || '') !== originRoom || (this.data.menuDate || '') !== originDate) return
        return mod.menuShareControls.openMenuShare.call(this, event)
      },
      () => {
        if (!this.unloaded && typeof wx !== 'undefined' && typeof wx.showToast === 'function') {
          wx.showToast({ title: '海报组件加载失败，请重试。', icon: 'none' })
        }
      }
    )
  },

  leaveSharePage() {
    this._posterLoadToken = (this._posterLoadToken || 0) + 1
    if (posterImpl) return posterImpl.menuShareControls.leaveSharePage.call(this)
    this.menuShareRequest = null
    this.setData({ ...menuShareData, tab: this.shareReturnTab || 'recipes' })
    if (typeof wx !== 'undefined' && typeof wx.pageScrollTo === 'function') {
      wx.pageScrollTo({ scrollTop: 0, duration: 0 })
    }
  },

  closeMenuShare() {
    this.leaveSharePage()
  },

  saveMenuImage() {
    if (posterImpl) return posterImpl.menuShareControls.saveMenuImage.call(this)
    return loadPosterImpl().then(mod => mod.menuShareControls.saveMenuImage.call(this), () => {})
  },

  shareMenuImage() {
    if (posterImpl) return posterImpl.menuShareControls.shareMenuImage.call(this)
    return loadPosterImpl().then(mod => mod.menuShareControls.shareMenuImage.call(this), () => {})
  }
}

module.exports = { menuShareData, menuShareControls }
