/**
 * Developer-owned minimal HTTPS API relay for OpenAI official endpoints.
 * Deploy on an overseas region where OpenAI API is officially supported
 * (e.g. Cloudflare Workers with custom domain, or any overseas Node/Deno edge).
 *
 * Environment secrets (set via `wrangler secret put`, NEVER hardcode):
 * - RELAY_TOKEN: shared secret verified against `X-Relay-Token` header from backend.
 */

const ALLOWED_PATHS = new Map([
  ['/v1/chat/completions', 'POST'],
  ['/v1/responses', 'POST'],
  ['/v1/models', 'GET']
])
const UPSTREAM_ORIGIN = 'https://api.openai.com'

function constantTimeEqual(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false
  let diff = 0
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i)
  return diff === 0
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url)
    if (url.pathname === '/health' && request.method === 'GET') {
      return new Response(JSON.stringify({ ok: true, service: 'wanfan-openai-relay' }), {
        headers: { 'content-type': 'application/json' }
      })
    }
    const allowedMethod = ALLOWED_PATHS.get(url.pathname)
    if (!allowedMethod) {
      return new Response(JSON.stringify({ error: 'Not Found' }), {
        status: 404,
        headers: { 'content-type': 'application/json' }
      })
    }
    if (request.method !== allowedMethod) {
      return new Response(JSON.stringify({ error: 'Method Not Allowed' }), {
        status: 405,
        headers: { 'content-type': 'application/json' }
      })
    }
    // Fail closed: never allow unauthenticated open relay traffic when RELAY_TOKEN is unset.
    const expectedToken = (env.RELAY_TOKEN || '').trim()
    if (!expectedToken) {
      return new Response(JSON.stringify({ error: 'Relay token not configured' }), {
        status: 503,
        headers: { 'content-type': 'application/json' }
      })
    }
    const provided = (request.headers.get('x-relay-token') || '').trim()
    if (!constantTimeEqual(provided, expectedToken)) {
      return new Response(JSON.stringify({ error: 'Unauthorized relay token' }), {
        status: 401,
        headers: { 'content-type': 'application/json' }
      })
    }
    const auth = request.headers.get('authorization')
    if (!auth || !auth.startsWith('Bearer ')) {
      return new Response(JSON.stringify({ error: 'Missing Authorization header' }), {
        status: 401,
        headers: { 'content-type': 'application/json' }
      })
    }

    const upstreamHeaders = new Headers()
    upstreamHeaders.set('Authorization', auth)
    const contentType = request.headers.get('content-type')
    if (contentType) upstreamHeaders.set('Content-Type', contentType)

    const upstreamResp = await fetch(UPSTREAM_ORIGIN + url.pathname + url.search, {
      method: request.method,
      headers: upstreamHeaders,
      body: request.method === 'GET' || request.method === 'HEAD' ? undefined : request.body
    })

    const responseHeaders = new Headers()
    responseHeaders.set('content-type', upstreamResp.headers.get('content-type') || 'application/json')
    return new Response(upstreamResp.body, {
      status: upstreamResp.status,
      headers: responseHeaders
    })
  }
}
