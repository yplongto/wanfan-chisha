const config = require('../config')
const BASE_URL_KEY = 'wanfan_api_base_url'
const DEVICE_ID_KEY = 'wanfan_device_id'
const HEALTH_TTL = 30000
const API = '/api/v1'
const privateIpv4 = '(?:10\\.(?:\\d{1,2}|1\\d\\d|2[0-4]\\d|25[0-5])|172\\.(?:1[6-9]|2\\d|3[0-1])|192\\.168)(?:\\.(?:\\d{1,2}|1\\d\\d|2[0-4]\\d|25[0-5])){2}'
const localHost = `(?:localhost|127\\.0\\.0\\.1|\\[::1\\]|[a-z0-9-]+\\.local|${privateIpv4})`
const baseUrlPattern = new RegExp(`^(?:https:\\/\\/[a-z0-9.-]+|https?:\\/\\/${localHost})(?::\\d{1,5})?(?:\\/[^\\s?#\\\\]*)?$`, 'i')
const healthProbes = new Map()
let healthCache
let deviceId
function readStorage(key) {
 try {
  return wx.getStorageSync(key)
 } catch (_) {
  return ''
 }
}
function normalizeBaseUrl(value) {
 const url = typeof value === 'string' ? value.trim().replace(/\/+$/, '') : ''
 return baseUrlPattern.test(url) ? url : ''
}
function getApiBaseUrl() {
 return normalizeBaseUrl(readStorage(BASE_URL_KEY)) || normalizeBaseUrl(config.apiBaseUrl)
}
function setApiBaseUrl(url) {
 const normalized = normalizeBaseUrl(url)
 if (typeof url !== 'string' || (url.trim() && !normalized)) {
  throw new Error('请输入本机/局域网 HTTP 或合法域名的 HTTPS 服务地址。')
 }
 wx.setStorageSync(BASE_URL_KEY, normalized)
 healthCache = undefined
 return getApiBaseUrl()
}
function getCloudContainer() {
 const container = config.cloudContainer
 const service = typeof container?.service === 'string' ? container.service.trim() : ''
 const env = typeof container?.env === 'string' && container.env.trim()
  ? container.env.trim()
  : (typeof config.cloudEnvId === 'string' ? config.cloudEnvId.trim() : '')
 if (!service) return null
 if (typeof wx === 'undefined' || !wx.cloud || typeof wx.cloud.callContainer !== 'function') return null
 return { env, service }
}
function getTransportTarget(collaboration = false) {
 const pinned = collaboration && config.cloudContainer?.service
 const storedUrl = !pinned && normalizeBaseUrl(readStorage(BASE_URL_KEY))
 if (storedUrl) return { kind: 'http', key: storedUrl, baseUrl: storedUrl }
 const container = getCloudContainer()
 if (container) return { kind: 'cloudContainer', key: `cloud://${container.env}/${container.service}`, container }
 if (pinned) return null
 const configUrl = normalizeBaseUrl(config.apiBaseUrl)
 if (configUrl) return { kind: 'http', key: configUrl, baseUrl: configUrl }
 return null
}
function isConfigured() {
 return Boolean(getTransportTarget())
}
function getDeviceId() {
 if (deviceId) return deviceId
 const stored = readStorage(DEVICE_ID_KEY)
 if (typeof stored === 'string' && /^[a-z0-9_-]{1,128}$/i.test(stored)) {
  deviceId = stored
 } else {
  deviceId = `device-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  try {
   wx.setStorageSync(DEVICE_ID_KEY, deviceId)
  } catch (_) {
  }
 }
 return deviceId
}
function appendQuery(path, query) {
 const pairs = []
 for (const [key, value] of Object.entries(query || {})) {
  for (const item of Array.isArray(value) ? value : [value]) {
   if (typeof item === 'string' || typeof item === 'boolean' || Number.isFinite(item)) {
    pairs.push(`${encodeURIComponent(key)}=${encodeURIComponent(item)}`)
   }
  }
 }
 return pairs.length ? path + (path.includes('?') ? '&' : '?') + pairs.join('&') : path
}
function apiError(data, status) {
 let body = data
 if (typeof body === 'string') {
  try {
   body = JSON.parse(body)
  } catch (_) {
   body = null
  }
 }
 const detail = body?.detail
 const detailMsg = Array.isArray(detail)
  ? detail.map(item => typeof item?.msg === 'string' ? item.msg.trim() : '').filter(Boolean).join('；')
  : typeof detail === 'string' ? detail.trim()
  : typeof detail?.message === 'string' ? detail.message.trim()
  : typeof detail?.error === 'string' ? detail.error.trim() : ''
 const message = detailMsg || (typeof body?.message === 'string' ? body.message.trim() : typeof body?.error === 'string' ? body.error.trim() : '')
 const fallbackMsg = status === 401
  ? '当前操作需要登录鉴权，请通过微信云托管或已认证网关访问后端。'
  : status === 429 ? '请求过于频繁，请稍后再试。'
  : status >= 502 && status <= 504 ? '服务正在启动或繁忙，请稍后重试。'
  : `后端请求失败（HTTP ${status}）。`
 const error = new Error(message || fallbackMsg)
 error.status = status
 error.detail = detail
 const code = (detail && typeof detail === 'object' && !Array.isArray(detail) ? detail.code : null) || body?.code
 if (typeof code === 'string' && code) error.code = code
 return error
}
function send(target, { path, method = 'GET', query, data, timeout = 15000 }) {
 return new Promise((resolve, reject) => {
  if (!target) return reject(new Error('尚未配置后端服务地址。'))
  if (typeof path !== 'string' || !/^\/(?!\/)[^\s\\#]*$/.test(path)) {
   return reject(new Error('后端请求路径无效。'))
  }
  const fullPath = appendQuery(path, query)
  const upperMethod = method.toUpperCase()
  const baseHeaders = { 'X-Device-Id': getDeviceId(), 'content-type': 'application/json' }
  if (target.kind === 'cloudContainer') {
   const { env, service } = target.container
   wx.cloud.callContainer({
    config: env ? { env } : undefined,
    path: fullPath,
    method: upperMethod,
    data,
    timeout,
    header: { ...baseHeaders, 'X-WX-SERVICE': service },
    success(response) {
     const { statusCode, data: body } = response
     if (statusCode >= 200 && statusCode < 300) resolve(body)
     else reject(apiError(body, statusCode))
    },
    fail(error) {
     const detail = `${error?.errCode || ''} ${error?.errMsg || ''}`
     if (/timeout/i.test(detail)) return reject(new Error('后端请求超时。'))
     if (/-606001|100\s*ki?b|exceed|too large|body.*limit|size/i.test(detail)) return reject(apiError({ detail: '请求内容过大，请稍后重试。' }, 413))
     reject(new Error('云托管服务暂不可用，请检查网络后重试。'))
    }
   })
   return
  }
  if (typeof wx === 'undefined' || typeof wx.request !== 'function') {
   return reject(new Error('当前环境无法连接后端服务。'))
  }
  wx.request({
   url: target.baseUrl + fullPath,
   method: upperMethod,
   data,
   timeout,
   header: baseHeaders,
   success(response) {
    const { statusCode, data: body } = response
    if (statusCode >= 200 && statusCode < 300) resolve(body)
    else reject(apiError(body, statusCode))
   },
   fail(error) {
    reject(new Error(/timeout/i.test(error?.errMsg || '') ? '后端请求超时。' : '暂时无法连接后端服务。'))
   }
  })
 })
}
function request(options = {}) {
 const pinned = typeof options.path === 'string' &&
  (options.path.startsWith(API + '/collab/') || options.path.startsWith(API + '/agent/'))
 return send(getTransportTarget(pinned), options)
}
function readCount(value) {
 const count = typeof value === 'string' && /^\d+$/.test(value.trim()) ? Number(value) : value
 return Number.isSafeInteger(count) && count >= 0 ? count : null
}
function checkHealth(force = false) {
 const target = getTransportTarget()
 const targetKey = target ? target.key : ''
 const startedAt = Date.now()
 const result = (body, error = '') => {
  const status = typeof body?.status === 'string' ? body.status.trim() : ''
  const ok = status === 'ok'
  return {
   ok, status,
   recipesCount: readCount(body?.recipes_count ?? body?.recipe_count),
   cityCount: readCount(body?.city_count ?? body?.cities_count),
   llmReady: typeof body?.llm_ready === 'boolean' ? body.llm_ready : null,
   latencyMs: Math.max(0, Date.now() - startedAt),
   baseUrl: targetKey,
   error: ok ? '' : error || '后端健康检查未就绪。'
  }
 }
 if (!target) return Promise.resolve(result(null, '尚未配置后端服务地址。'))
 if (healthProbes.has(targetKey)) return healthProbes.get(targetKey)
 if (!force && healthCache?.baseUrl === targetKey && startedAt < healthCache.expiresAt) {
  return Promise.resolve(healthCache.result)
 }
 const probe = send(target, { path: '/health', timeout: 10000 })
  .then(body => result(body), error => result(null, error.message))
  .then(health => {
   const currentTarget = getTransportTarget()
   if ((currentTarget ? currentTarget.key : '') === targetKey) {
    healthCache = { baseUrl: targetKey, result: health, expiresAt: Date.now() + HEALTH_TTL }
   }
   healthProbes.delete(targetKey)
   return health
  })
 healthProbes.set(targetKey, probe)
 return probe
}
const get = (path, query) => request({ path: API + path, query })
const post = (path, data, timeout) => request({ path: API + path, method: 'POST', data, timeout })
function photoRequest(request, ms = 20000, msg = '照片处理超时，可重新尝试。') {
 let alarm
 const deadline = new Promise((_, reject) => {
  alarm = setTimeout(() => reject(new Error(msg)), ms)
 })
 return Promise.race([request, deadline]).finally(() => clearTimeout(alarm))
}
module.exports = {
 getApiBaseUrl,
 setApiBaseUrl,
 getCloudContainer,
 isConfigured,
 getDeviceId,
 checkHealth,
 request,
 photoRequest,
 listRecipes: params => get('/recipes', params),
 getRecipeDetail: (recipeId, params) => get(`/recipes/${encodeURIComponent(recipeId)}`, params),
 importNote: payload => post('/recipes/import-note', payload),
 createPrivateRecipe: payload => post('/recipes/private', payload),
 generatePlan: payload => post('/plans/generate', payload),
 generateBlindBox: payload => post('/plans/blind-box', payload),
 optimizeBudget: payload => post('/plans/optimize-budget', payload),
 getGrocery: payload => post('/grocery', payload),
 listCities: () => get('/location/cities'),
 getLocationFactor: params => get('/location/factor', params),
 getPriceRadar: params => get('/prices/radar', params),
 getTimeline: payload => post('/timeline', payload),
 getCookingLogs: () => get('/logs'),
 createCookingLog: payload => post('/logs', payload),
 getSavingsReport: days => get('/analytics/savings-report', { days }),
 listFridge: () => get('/fridge'),
 batchAddFridge: items => post('/fridge/batch', { items }),
 patchFridgeItem: (itemId, payload) => request({ path: `${API}/fridge/${encodeURIComponent(itemId)}`, method: 'PATCH', data: payload }),
 collabRoom: payload => post('/collab/room', payload),
 previewRecipe: data => photoRequest(post('/collab/analyze-photo/recipe-preview', data, 9000), 9000),
 analyzeCollabPhoto: payload => post('/collab/analyze-photo', payload, 20000),
 uploadCollabMedia: (data, ms = 20000) => photoRequest(post('/collab/media', data, ms), ms),
 getCollabMedia: mediaId => get(`/collab/media/${encodeURIComponent(mediaId)}`),
 agentStatus: () => get('/agent/status'),
 agentPlan: payload => post('/agent/plan', payload, 16000),
 agentParseFridge: payload => photoRequest(post('/agent/parse-fridge', payload, 20000), 22000, '请求超时，请检查网络后重试。'),
 agentImportRecipe: payload => photoRequest(post('/agent/import-recipe', payload, 25000), 27000, '请求超时，请检查网络后重试。'),
 agentScanFridgeBatch: payload => photoRequest(post('/agent/scan-fridge-batch', payload, 25000), 27000),
 agentChat: payload => photoRequest(post('/agent/chat', payload, 25000), 27000, '请求超时，请检查网络后重试。'),
 agentApplyAction: payload => photoRequest(post('/agent/apply-action', payload, 15000), 17000, '请求超时，请检查网络后重试。')
}
