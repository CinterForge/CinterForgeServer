// Independent, stateless HTTPS transport. No account API, credentials,
// database, provider exchange, arbitrary redirect, or application session.
const ORIGIN = 'https://ucreg.io';
const PREFIX = '/api/v1/auth/relay/';
const LOCAL = 'http://localhost:20380/api/v1/auth/callback/';
const LIMIT = 16384;
const headers = {
    'Cache-Control': 'no-store, private',
    'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    'X-Content-Type-Options': 'nosniff',
    'Content-Type': 'text/plain; charset=utf-8',
    'X-Robots-Tag': 'noindex, nofollow',
};
function response(status, body, extra = {}) {
    return new Response(body, {status, headers: {...headers, ...extra}});
}
async function boundedForm(request) {
    if (request.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase() !== 'application/x-www-form-urlencoded') {
        return null;
    }
    const length = request.headers.get('Content-Length');
    if (length !== null && (!/^\d+$/.test(length) || Number(length) > LIMIT)) return null;
    if (!request.body) return null;
    const reader = request.body.getReader();
    const decoder = new TextDecoder('utf-8', {fatal: true});
    let size = 0, text = '';
    try {
        for (;;) {
            const {done, value} = await reader.read();
            if (done) break;
            size += value.byteLength;
            if (size > LIMIT) { await reader.cancel(); return null; }
            text += decoder.decode(value, {stream: true});
        }
        return new URLSearchParams(text + decoder.decode());
    } catch (_) {
        return null;
    } finally {
        reader.releaseLock();
    }
}
export default {
    async fetch(request) {
        const url = new URL(request.url);
        if (url.origin !== ORIGIN || !url.pathname.startsWith(PREFIX)) return response(404, 'Not found');
        const provider = url.pathname.slice(PREFIX.length);
        if (provider === 'health') {
            return request.method === 'GET' && !url.search
                ? response(200, 'CinterForge federation relay v1') : response(404, 'Not found');
        }
        if (provider !== 'apple' && provider !== 'cloudflare') return response(404, 'Not found');
        const method = provider === 'apple' ? 'POST' : 'GET';
        if (request.method !== method) return response(405, 'Method not allowed', {'Allow': method});
        if (url.search.length > LIMIT || (method === 'POST' && url.search)) return response(400, 'Invalid authorization response');
        const params = method === 'POST' ? await boundedForm(request) : url.searchParams;
        if (!params) return response(400, 'Invalid authorization response');
        const keys = [...params.keys()];
        const state = params.get('state'), code = params.get('code'), error = params.get('error');
        // Reject ambiguous callbacks. Only state and the opaque code (or a
        // generic cancellation) are forwarded. Never echo provider user data,
        // ID/access tokens, error descriptions, or a caller-chosen target.
        if (keys.length > 16 || new Set(keys).size !== keys.length || !/^[A-Za-z0-9_-]{64}$/.test(state || '')
            || (params.has('code') === params.has('error'))
            || (params.has('code') && (!code || code.length > 4096 || /[^\x21-\x7e]/.test(code)))
            || (params.has('error') && (!error || error.length > 128))) {
            return response(400, 'Invalid authorization response');
        }
        const target = new URL(LOCAL + provider);
        target.searchParams.set('state', state);
        if (code) target.searchParams.set('code', code);
        else target.searchParams.set('error', 'access_denied');
        if (target.search.length > LIMIT) return response(400, 'Invalid authorization response');
        // The original browser's localhost proof cookie and single-use state
        // are checked by UCReg. This redirect grants no authority on its own.
        return response(303, 'Returning to CinterForge', {'Location': target.href});
    }
};
