// POST /api/track — counts-only event counter for the agent-trust hub.
// Privacy law (owner, 27 Nov 2026): this endpoint counts events and NOTHING
// else. It never sees or stores API keys, prompt text, query text, IPs or
// any per-user identifier — the accepted shapes below cannot carry them:
// unknown types, unexpected fields, bad slugs and oversized bodies are all
// rejected, and only whitelisted counters are incremented in KV (TRACKING).
const TYPES = { page_view: 1, search: 1, agent_run: 1, submit_tool: 1 };
const PAGES = { home: 1, agents: 1, about: 1, submit: 1, stats: 1, tool: 1, other: 1 };
const MODES = { data: 1, byok: 1 };
const ALLOWED = {
  page_view: ['type', 'page', 'slug', 'category'],
  search: ['type'],
  agent_run: ['type', 'mode'],
  submit_tool: ['type']
};
const SLUG_RE = /^[a-z0-9][a-z0-9._-]{0,120}$/;
const CAT_RE = /^[a-z0-9][a-z0-9-]{0,60}$/;

function bad(msg) { return new Response(msg, { status: 400, headers: { 'Cache-Control': 'no-store' } }); }

async function inc(env, key, ttl) {
  const cur = parseInt((await env.TRACKING.get(key)) || '0', 10) || 0;
  const opts = ttl ? { expirationTtl: ttl } : undefined;
  await env.TRACKING.put(key, String(cur + 1), opts);
}

export async function onRequestPost({ request, env }) {
  if (!env || !env.TRACKING) return new Response('tracking not configured', { status: 503 });
  const origin = request.headers.get('Origin');
  if (origin) {
    let ok = false;
    try { ok = new URL(origin).host === new URL(request.url).host; } catch (e) { ok = false; }
    if (!ok) return new Response('forbidden', { status: 403 });
  }
  let raw;
  try { raw = await request.text(); } catch (e) { return bad('bad body'); }
  if (!raw || raw.length > 1024) return bad('bad body');
  let ev;
  try { ev = JSON.parse(raw); } catch (e) { return bad('bad json'); }
  if (!ev || typeof ev !== 'object' || Array.isArray(ev) || !TYPES[ev.type]) return bad('unknown event');
  const allowed = ALLOWED[ev.type];
  if (!Object.keys(ev).every(k => allowed.indexOf(k) >= 0)) return bad('unexpected fields');

  const now = new Date();
  const D = now.toISOString().slice(0, 10);   // day bucket, UTC
  const H = now.toISOString().slice(0, 13);   // hour bucket, UTC
  const plain = ['total:' + ev.type, 'day:' + D + ':' + ev.type];
  const hourly = [];

  if (ev.type === 'page_view') {
    if (!PAGES[ev.page]) return bad('bad page');
    plain.push('total:page_view:page:' + ev.page, 'day:' + D + ':page_view:page:' + ev.page);
    hourly.push('hour:' + H + ':page_view');
    if (ev.slug !== undefined) {
      if (typeof ev.slug !== 'string' || !SLUG_RE.test(ev.slug)) return bad('bad slug');
      plain.push('total:page_view:tool:' + ev.slug, 'day:' + D + ':page_view:tool:' + ev.slug);
    }
    if (ev.category !== undefined) {
      if (typeof ev.category !== 'string' || !CAT_RE.test(ev.category)) return bad('bad category');
      plain.push('total:page_view:cat:' + ev.category, 'day:' + D + ':page_view:cat:' + ev.category);
    }
  }
  if (ev.type === 'agent_run') {
    if (!MODES[ev.mode]) return bad('bad mode');
    plain.push('total:agent_run:mode:' + ev.mode, 'day:' + D + ':agent_run:mode:' + ev.mode);
  }

  // All validation passed — only now does anything get counted.
  await Promise.all(plain.map(k => inc(env, k)).concat(hourly.map(k => inc(env, k, 60 * 60 * 24 * 4))));
  return new Response(null, { status: 204, headers: { 'Cache-Control': 'no-store' } });
}
