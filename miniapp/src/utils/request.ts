/**
 * 自适应请求客户端：
 * - 本地开发直连 FastAPI (http://127.0.0.1:8000)
 * - 生产环境支持切换微信云托管 wx.cloud.callContainer 免鉴权私有链路
 */

const USE_WX_CLOUDRUN = false
const CLOUDRUN_ENV_ID = 'prod-cloudrun-env-id'
const CLOUDRUN_SERVICE = 'jiren-shiguang-api'
const LOCAL_BASE_URL = 'http://127.0.0.1:8000'

declare const wx: any

export async function apiRequest<T>(
  path: string,
  method: 'GET' | 'POST' = 'GET',
  data?: Record<string, any>,
): Promise<T> {
  if (USE_WX_CLOUDRUN && typeof wx !== 'undefined' && wx.cloud?.callContainer) {
    const res = await wx.cloud.callContainer({
      config: { env: CLOUDRUN_ENV_ID },
      path,
      header: {
        'X-WX-SERVICE': CLOUDRUN_SERVICE,
        'content-type': 'application/json',
      },
      method,
      data,
    })
    return res.data as T
  }

  return new Promise<T>((resolve, reject) => {
    uni.request({
      url: `${LOCAL_BASE_URL}${path}`,
      method,
      data,
      header: { 'content-type': 'application/json' },
      success: (res) => {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data as T)
        } else {
          reject(new Error(`API Error ${res.statusCode}`))
        }
      },
      fail: (err) => reject(err),
    })
  })
}
