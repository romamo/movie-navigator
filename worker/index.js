// The navigator's Worker: serves the page's static files and keeps the "Не хочу смотреть" list in KV.
//
// GET    /api/skip       every film turned down: [{id, n, y, at}]
// PUT    /api/skip/<id>  turn a film down, body {n, y}
// DELETE /api/skip/<id>  take it back
//
// The API answers only a request that carries a valid Cloudflare Access token (Cf-Access-Jwt-Assertion)
// for the application ACCESS_AUD of the team ACCESS_TEAM_DOMAIN. DEV_SKIP_AUTH=1 turns the check off,
// for `wrangler dev` only: set it in .dev.vars, never in the deployed configuration.

const PREFIX = 'skip:';
const json = (body, status = 200) => new Response(JSON.stringify(body), {
  status, headers: {'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store'},
});

let certs = null;

async function accessKeys(team) {
  if (certs && certs.until > Date.now()) return certs.keys;
  const r = await fetch(`https://${team}/cdn-cgi/access/certs`);
  if (!r.ok) throw new Error(`access certs: ${r.status}`);
  const {keys} = await r.json();
  certs = {keys, until: Date.now() + 3600_000};
  return keys;
}

const b64url = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));

async function verifyAccess(request, env) {
  if (env.DEV_SKIP_AUTH === '1') return true;
  if (!env.ACCESS_TEAM_DOMAIN || !env.ACCESS_AUD) throw new Error('ACCESS_TEAM_DOMAIN and ACCESS_AUD must be set');
  const token = request.headers.get('cf-access-jwt-assertion');
  if (!token) return false;
  const [h, p, s] = token.split('.');
  if (!s) return false;
  const header = JSON.parse(new TextDecoder().decode(b64url(h)));
  const jwk = (await accessKeys(env.ACCESS_TEAM_DOMAIN)).find(k => k.kid === header.kid);
  if (!jwk || header.alg !== 'RS256') return false;
  const key = await crypto.subtle.importKey('jwk', jwk, {name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256'}, false, ['verify']);
  const ok = await crypto.subtle.verify('RSASSA-PKCS1-v1_5', key, b64url(s), new TextEncoder().encode(`${h}.${p}`));
  if (!ok) return false;
  const claims = JSON.parse(new TextDecoder().decode(b64url(p)));
  const aud = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  return aud.includes(env.ACCESS_AUD) && claims.exp * 1000 > Date.now() && claims.iss === `https://${env.ACCESS_TEAM_DOMAIN}`;
}

async function listSkip(env) {
  const out = [];
  let cursor;
  do {
    const page = await env.SKIP.list({prefix: PREFIX, cursor});
    for (const k of page.keys) out.push({id: +k.name.slice(PREFIX.length), ...k.metadata});
    cursor = page.list_complete ? undefined : page.cursor;
  } while (cursor);
  return out;
}

async function api(request, env, path) {
  if (!await verifyAccess(request, env)) return json({error: 'not signed in'}, 401);
  if (path === '/api/skip' && request.method === 'GET') return json(await listSkip(env));
  const m = path.match(/^\/api\/skip\/(\d+)$/);
  if (!m || +m[1] <= 0) return json({error: 'not found'}, 404);
  const key = PREFIX + m[1];
  if (request.method === 'DELETE') {
    await env.SKIP.delete(key);
    return json({ok: true});
  }
  if (request.method === 'PUT') {
    const body = await request.json();
    if (typeof body.n !== 'string' || !body.n || !Number.isInteger(body.y)) return json({error: 'body must be {n: string, y: integer}'}, 400);
    const meta = {n: body.n.slice(0, 200), y: body.y, at: new Date().toISOString()};
    // the record lives in the key's metadata, so one list() returns the whole list
    await env.SKIP.put(key, '1', {metadata: meta});
    return json({ok: true, ...meta});
  }
  return json({error: 'method not allowed'}, 405);
}

export default {
  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (path.startsWith('/api/')) return api(request, env, path);
    return env.ASSETS.fetch(request);
  },
};
