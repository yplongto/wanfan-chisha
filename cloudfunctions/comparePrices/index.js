const cloud = require('wx-server-sdk')
const https = require('node:https')

cloud.init({ env: cloud.DYNAMIC_CURRENT_ENV })

function request(endpoint, token, input) {
  return new Promise((resolve, reject) => {
    const payload = JSON.stringify(input)
    const req = https.request(endpoint, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json; charset=utf-8',
        'Content-Length': Buffer.byteLength(payload),
        ...(token ? { Authorization: `Bearer ${token}` } : {})
      }
    }, response => {
      if (response.statusCode !== 200) {
        response.resume()
        reject(new Error('Quote service returned a non-200 status'))
        return
      }
      let size = 0
      const chunks = []
      response.on('error', reject)
      response.on('data', chunk => {
        size += chunk.length
        if (size > 256 * 1024) req.destroy(new Error('Quote response exceeds size limit'))
        else chunks.push(chunk)
      })
      response.on('end', () => {
        try {
          resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')))
        } catch (error) {
          reject(error)
        }
      })
    })
    const deadline = setTimeout(() => req.destroy(new Error('Quote service timed out')), 7500)
    req.on('close', () => clearTimeout(deadline))
    req.on('error', reject)
    req.end(payload)
  })
}

exports.main = async (event = {}) => {
  if (!cloud.getWXContext().OPENID) return { code: 'UNAUTHORIZED', error: '请在微信小程序内查询。' }
  const area = typeof event.area === 'string' ? event.area.trim() : ''
  if (!area || area.length > 80 || !Array.isArray(event.items) || !event.items.length || event.items.length > 80) {
    return { code: 'INVALID_REQUEST', error: '请输入配送区域，并勾选 1 至 80 种食材。' }
  }
  const items = event.items.map(item => ({
    name: typeof item?.name === 'string' ? item.name.trim().slice(0, 40) : '',
    amount: Number.isFinite(item?.amount) && item.amount > 0 ? item.amount : null,
    unit: typeof item?.unit === 'string' ? item.unit.trim().slice(0, 12) : '',
    unmeasured: item?.unmeasured === true
  }))
  if (items.some(item => !item.name)) return { code: 'INVALID_REQUEST', error: '有食材缺少名称。' }

  const configuredEndpoint = process.env.PRICE_BRIDGE_URL
  if (!configuredEndpoint) return { code: 'NOT_CONFIGURED', error: '实时平台报价尚未接入，可以手动录入价格。' }
  try {
    const endpoint = new URL(configuredEndpoint)
    if (endpoint.protocol !== 'https:' || endpoint.username || endpoint.password) throw new Error('Invalid HTTPS endpoint')
    const response = await request(endpoint, process.env.PRICE_BRIDGE_TOKEN, { area, items })
    if (!Array.isArray(response?.offers)) throw new Error('Missing offers in response')
    return {
      source: 'live',
      quotedAt: new Date().toISOString(),
      offers: response.offers.slice(0, 30).map(offer => ({
        provider: offer?.provider,
        seller: offer?.seller,
        goodsCents: offer?.goodsCents,
        feeCents: offer?.feeCents,
        coveredCount: offer?.coveredCount,
        target: offer?.target?.appId ?
          { appId: offer.target.appId, path: offer.target.path } :
          { url: offer?.target?.url }
      }))
    }
  } catch (error) {
    console.warn('Quote bridge request failed', error.code || error.name)
    return { code: 'FETCH_FAILED', error: '暂时获取不到实时报价，请稍后重试或手动录入。' }
  }
}
