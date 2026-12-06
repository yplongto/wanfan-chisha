/**
 * 自适应双模请求客户端：
 * - 本地开发 / H5：直连 FastAPI 服务 (http://127.0.0.1:8000 或同源 origin)
 * - 生产环境：配置 HTTPS 后端域名，或通过 wx.cloud.callContainer 访问微信云托管
 */

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'DELETE'

interface RequestOptions {
  header?: Record<string, string>
  skipDedup?: boolean
}

const USE_WX_CLOUDRUN = import.meta.env.VITE_USE_WX_CLOUDRUN === 'true'
const CLOUDRUN_ENV_ID = import.meta.env.VITE_WX_CLOUD_ENV?.trim()
const CLOUDRUN_SERVICE = import.meta.env.VITE_WX_CLOUD_SERVICE?.trim()
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL?.trim().replace(/\/+$/, '')
const DEFAULT_LOCAL_BASE = 'http://127.0.0.1:8000'
const inflightGetRequests = new Map<string, Promise<unknown>>()
let cloudInitialized = false

declare const wx:
  | {
      cloud?: {
        init?: (opts: { env: string }) => void
        callContainer?: (opts: Record<string, unknown>) => Promise<{ data: unknown; statusCode?: number }>
      }
    }
  | undefined

function resolveBaseUrl(): string {
  if (API_BASE_URL) return API_BASE_URL
  if (typeof window !== 'undefined' && window.location?.origin?.startsWith('http')) {
    const port = window.location.port
    if (port === '8000' || (!port && !window.location.hostname.includes('localhost'))) {
      return window.location.origin
    }
  }
  return DEFAULT_LOCAL_BASE
}

function getKeyPrefix(path: string): string {
  return `GET ${JSON.stringify(resolveBaseUrl() + path.split('?', 1)[0])} `
}

function getFingerprint(path: string, data: unknown, header: Record<string, string>): string | undefined {
  if (path.includes('#')) return undefined
  try {
    const queryStart = path.indexOf('?')
    const query = queryStart < 0 ? '' : path.slice(queryStart + 1)
    const decode = (value: string) => decodeURIComponent(value.replace(/\+/g, ' '))
    const params = query.split('&').filter(Boolean).map((part) => {
      const index = part.indexOf('=')
      if (index < 0) return [decode(part), null] as const
      return [decode(part.slice(0, index)), decode(part.slice(index + 1))] as const
    })
    // 对同名参数保留原始顺序，后端可能按顺序取值。
    params.sort(([left], [right]) => left < right ? -1 : left > right ? 1 : 0)
    const sortedObjects = new WeakMap<object, object>()
    const normalizedData = JSON.stringify(data, (_, value: unknown) => {
      if (typeof value === 'function' || typeof value === 'symbol'
        || (typeof value === 'number' && !Number.isFinite(value))) throw new TypeError()
      if (!value || typeof value !== 'object' || Array.isArray(value)) return value
      const prototype: unknown = Object.getPrototypeOf(value)
      if (prototype !== Object.prototype && prototype !== null) throw new TypeError()
      const sorted = sortedObjects.get(value)
      if (sorted) return sorted
      const record = value as Record<string, unknown>
      const normalized = Object.fromEntries(Object.keys(record).sort().map((key) => [key, record[key]]))
      sortedObjects.set(value, normalized)
      return normalized
    })
    // H5 会把显式传入 undefined 的顶层字段编码为空参数。
    const dataKeys = data && typeof data === 'object' ? Object.keys(data).sort() : undefined
    return getKeyPrefix(path) + JSON.stringify([params, normalizedData, dataKeys, Object.entries(header).sort()])
  } catch {
    // 无法可靠生成指纹时，仍按原请求参数访问网络。
    return undefined
  }
}

export function invalidateInflightGetRequests(...paths: string[]): void {
  const prefixes = paths.map(getKeyPrefix)
  for (const key of inflightGetRequests.keys()) {
    if (prefixes.some((prefix) => key.startsWith(prefix))) inflightGetRequests.delete(key)
  }
}

function cloneResponse<T>(data: T): T {
  if (data instanceof ArrayBuffer) return data.slice(0) as T
  return data && typeof data === 'object' ? JSON.parse(JSON.stringify(data)) as T : data
}

async function rawRequest<T>(
  path: string,
  method: HttpMethod,
  data: unknown,
  header: Record<string, string>,
): Promise<{ statusCode: number; data: T }> {
  const isRelease = uni.getAccountInfoSync?.()?.miniProgram?.envVersion === 'release'
  const cloud = USE_WX_CLOUDRUN && typeof wx !== 'undefined' ? wx.cloud : undefined
  if (USE_WX_CLOUDRUN && (cloud || isRelease)) {
    if (!CLOUDRUN_ENV_ID || !CLOUDRUN_SERVICE) {
      throw new Error('后端配置异常，请设置 VITE_WX_CLOUD_ENV 和 VITE_WX_CLOUD_SERVICE')
    }
    if (!cloud?.init || !cloud.callContainer) {
      throw new Error('后端配置异常，当前微信环境无法访问云托管')
    }
    if (!cloudInitialized) {
      cloud.init({ env: CLOUDRUN_ENV_ID })
      cloudInitialized = true
    }
    const res = await cloud.callContainer({
      config: { env: CLOUDRUN_ENV_ID },
      path,
      header: {
        ...header,
        'X-WX-SERVICE': CLOUDRUN_SERVICE,
      },
      method,
      data,
    })
    return { statusCode: res.statusCode ?? 200, data: res.data as T }
  }

  const baseUrl = resolveBaseUrl()
  if (isRelease) {
    const host = /^https:\/\/([a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z][a-z0-9-]*\.?)(?::\d+)?(?:\/[^\\?#\s]*)?$/i.exec(baseUrl)?.[1]
    if (!host || /(?:^|\.)localhost\.?$/i.test(host)) {
      throw new Error('正式版后端配置异常，请配置 VITE_API_BASE_URL 为正式 HTTPS 域名，或启用微信云托管')
    }
  }
  return new Promise((resolve, reject) => {
    uni.request({
      url: `${baseUrl}${path}`,
      method,
      timeout: 8000,
      data: data as Record<string, unknown> | undefined,
      header,
      success: (res) => {
        resolve({ statusCode: res.statusCode, data: res.data as T })
      },
      fail: (err) => reject(new Error(err?.errMsg || '网络连接失败，请确认后端服务已启动')),
    })
  })
}

async function sendRequest<T>(
  path: string,
  method: HttpMethod,
  data: unknown,
  header: Record<string, string>,
): Promise<T> {
  let res = await rawRequest<T>(path, method, data, header)

  // 自适应兼容 PUT / POST 更新动作语义
  if (res.statusCode === 405 && (method === 'PUT' || method === 'POST')) {
    const altMethod: HttpMethod = method === 'PUT' ? 'POST' : 'PUT'
    res = await rawRequest<T>(path, altMethod, data, header)
  }

  if (res.statusCode >= 200 && res.statusCode < 300) {
    return res.data
  }

  const errPayload = res.data as unknown as { detail?: string }
  throw new Error(errPayload?.detail || `接口请求异常 (${res.statusCode})`)
}

export async function apiRequest<T>(
  path: string,
  method: HttpMethod = 'GET',
  data?: unknown,
  options?: RequestOptions,
): Promise<T> {
  const header = {
    'content-type': 'application/json',
    ...Object.fromEntries(Object.entries(options?.header ?? {}).map(([key, value]) => [key.toLowerCase(), value])),
  }
  const key = method === 'GET' && !options?.skipDedup ? getFingerprint(path, data, header) : undefined
  if (!key) return sendRequest<T>(path, method, data, header)

  let pending = inflightGetRequests.get(key)
  if (!pending) {
    const request = sendRequest<T>(path, method, data, header).finally(() => {
      if (inflightGetRequests.get(key) === request) inflightGetRequests.delete(key)
    })
    inflightGetRequests.set(key, request)
    pending = request
  }
  const dataForCaller = await pending.catch((error: unknown) => {
    if (!(error instanceof Error)) throw error
    throw Object.assign(new Error(error.message), { name: error.name, stack: error.stack })
  })
  return cloneResponse(dataForCaller) as T
}
