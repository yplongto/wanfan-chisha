const config = require('./config')

App({
  globalData: { cloudReady: false },

  onLaunch() {
    require('./utils/vision-kernels').warmup()
    const env = config.cloudEnvId || config.cloudContainer?.env
    if (env && wx.cloud) {
      wx.cloud.init({ env, traceUser: true })
      this.globalData.cloudReady = Boolean(config.cloudEnvId)
    }
  }
})
