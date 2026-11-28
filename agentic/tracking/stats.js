// GET /api/stats — public, read-only aggregates for the stats dashboard.
// Returns counts and top-slug lists ONLY: no raw events exist to return,
// no key/prompt/query data is ever stored by /api/track, and there is no
// mutation or admin endpoint anywhere in this backend.
function json(obj, status, cache) {
  return new Response(JSON.stringify(obj), {
    status: status || 200,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': cache || 'public, max-age=60, s-maxage=60' }
  });
}

async function num(env, key) {
  const v = await env.TRACKING.get(key);
  return parseInt(v || '0', 10) || 0;
}

async function topList(env, prefix, n) {
  const res = await env.TRACKING.list({ prefix: prefix, limit: 1000 });
  const rows = [];
  for (const k of res.keys) {
    rows.push({ slug: k.name.slice(prefix.length), count: await num(env, k.name) });
  }
  rows.sort((a, b) => b.count - a.count);
  return rows.slice(0, n);
}

export async function onRequestGet({ env }) {
  if (!env || !env.TRACKING) return json({ error: 'tracking not configured' }, 503, 'no-store');
  const now = new Date();
  const D = now.toISOString().slice(0, 10);

  const hourJobs = [];
  let last24 = 0;
  for (let i = 0; i < 24; i++) {
    const h = new Date(now.getTime() - i * 3600 * 1000).toISOString().slice(0, 13);
    hourJobs.push(num(env, 'hour:' + h + ':page_view').then(v => { last24 += v; }));
  }

  const keys = {
    t_visits: 'total:page_view', t_searches: 'total:search', t_runs: 'total:agent_run', t_submits: 'total:submit_tool',
    d_visits: 'day:' + D + ':page_view', d_searches: 'day:' + D + ':search', d_runs: 'day:' + D + ':agent_run', d_submits: 'day:' + D + ':submit_tool',
    m_data: 'total:agent_run:mode:data', m_byok: 'total:agent_run:mode:byok',
    dm_data: 'day:' + D + ':agent_run:mode:data', dm_byok: 'day:' + D + ':agent_run:mode:byok'
  };
  const vals = {};
  const jobs = Object.keys(keys).map(k => num(env, keys[k]).then(v => { vals[k] = v; }));
  const [, tools, cats] = await Promise.all([
    Promise.all(jobs.concat(hourJobs)),
    topList(env, 'total:page_view:tool:', 10),
    topList(env, 'total:page_view:cat:', 10)
  ]);

  return json({
    generated_at: now.toISOString(),
    totals: { visits: vals.t_visits, searches: vals.t_searches, agent_runs: vals.t_runs, tools_submitted: vals.t_submits },
    today: { visits: vals.d_visits, searches: vals.d_searches, agent_runs: vals.d_runs, tools_submitted: vals.d_submits },
    last_24h: { visits: last24 },
    agent_modes: { total: { data: vals.m_data, byok: vals.m_byok }, today: { data: vals.dm_data, byok: vals.dm_byok } },
    demand: { top_tools: tools, top_categories: cats }
  });
}
