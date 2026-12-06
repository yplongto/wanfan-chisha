const config = require('./config')

App({
  globalData: { cloudReady: false },

  onLaunch() {
    if (config.cloudEnvId && wx.cloud) {
      wx.cloud.init({ env: config.cloudEnvId, traceUser: true })
      this.globalData.cloudReady = true
    }
  }
})
