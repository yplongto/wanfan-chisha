module.exports = {
  cloudEnvId: '',
  // 可填本地 http://127.0.0.1:8000 或已配置合法域名的 HTTPS 服务地址，留空使用纯本地/云开发模式。
  apiBaseUrl: '',
  // 生产环境推荐：配置微信云托管服务（通过 wx.cloud.callContainer 自动注入可信 X-Wx-Openid）。
  cloudContainer: {
    env: '',
    service: ''
  },
  // Optional authorized entries, keyed by elephant, dingdong or hema.
  shoppingPlatformTargets: {}
}
