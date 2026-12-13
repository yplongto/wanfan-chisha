const config = require('./config')

App({
  globalData: { cloudReady: false },

  onLaunch() {
    const env = config.cloudEnvId || config.cloudContainer?.env
    if (env && wx.cloud) {
      wx.cloud.init({ env, traceUser: true })
      this.globalData.cloudReady = Boolean(config.cloudEnvId)
    }
  }
})
