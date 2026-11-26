/**
 * 自适应双模请求客户端：
 * - 本地开发 / H5：直连 FastAPI 服务 (http://127.0.0.1:8000 或同源 origin)
 * - 生产环境：一键切换微信云托管 wx.cloud.callContainer 免鉴权内网链路
 */

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'DELETE'

const USE_WX_CLOUDRUN = false
const CLOUDRUN_ENV_ID = 'prod-cloudrun-env-id'
const CLOUDRUN_SERVICE = 'jiren-shiguang-api'
const DEFAULT_LOCAL_BASE = 'http://127.0.0.1:8000'

declare const wx:
  | {
      cloud?: {
        callContainer?: (opts: Record<string, unknown>) => Promise<{ data: unknown; statusCode?: number }>
      }
    }
  | undefined

function resolveBaseUrl(): string {
  if (typeof window !== 'undefined' && window.location?.origin?.startsWith('http')) {
    const port = window.location.port
    if (port === '8000' || (!port && !window.location.hostname.includes('localhost'))) {
      return window.location.origin
    }
  }
  return DEFAULT_LOCAL_BASE
}

async function rawRequest<T>(
  path: string,
  method: HttpMethod,
  data?: unknown,
): Promise<{ statusCode: number; data: T }> {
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
    return { statusCode: res.statusCode ?? 200, data: res.data as T }
  }

  return new Promise((resolve, reject) => {
    uni.request({
      url: `${resolveBaseUrl()}${path}`,
      method,
      data: data as Record<string, unknown> | undefined,
      header: { 'content-type': 'application/json' },
      success: (res) => {
        resolve({ statusCode: res.statusCode, data: res.data as T })
      },
      fail: (err) => reject(new Error(err?.errMsg || '网络连接失败，请确认后端服务已启动')),
    })
  })
}

export async function apiRequest<T>(
  path: string,
  method: HttpMethod = 'GET',
  data?: unknown,
): Promise<T> {
  let res = await rawRequest<T>(path, method, data)

  // 自适应兼容 PUT / POST 更新动作语义
  if (res.statusCode === 405 && (method === 'PUT' || method === 'POST')) {
    const altMethod: HttpMethod = method === 'PUT' ? 'POST' : 'PUT'
    res = await rawRequest<T>(path, altMethod, data)
  }

  if (res.statusCode >= 200 && res.statusCode < 300) {
    return res.data
  }

  const errPayload = res.data as unknown as { detail?: string }
  throw new Error(errPayload?.detail || `接口请求异常 (${res.statusCode})`)
}
