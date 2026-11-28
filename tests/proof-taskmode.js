/* proof-taskmode.js — proof harness (Node). Loads the REAL shipped
 * a2a-adapter.js with consent/trace shims (consent auto-approved and
 * logged, as the page's consent card would after a visitor clicks
 * Allow) and gives real tasks to real Working agents from
 * a candidates file (see below). Records everything to
 * proof-results.json. Also records, for every request,
 * whether an Authorization header was attached (must always be NO). */
'use strict';
const fs = require('fs');

const CAND_PATH = process.env.PROOF_CANDIDATES || require('path').join(__dirname, 'proof-candidates.json');  // test data from pc-check/check_agents.py (not shipped)
const OUT_PATH = process.env.PROOF_OUT || require('path').join(__dirname, 'proof-results.json');
const ADAPTER_PATH = process.env.A2A_ADAPTER_PATH || require('path').join(__dirname, '..', 'agentic', 'a2a-adapter.js');

const fetchLog = [];
const realFetch = global.fetch;
global.fetch = function (url, opts) {
  const headers = (opts && opts.headers) || {};
  const names = Object.keys(headers).map(h => h.toLowerCase());
  fetchLog.push({ url: String(url), authorizationSent: names.indexOf('authorization') >= 0 });
  return realFetch(url, opts);
};

const traces = [];
global.window = global;
global.AgentRuntime = {
  consentRequire: (origin, purpose) => {
    traces.push({ type: 'consent', detail: 'APPROVED (proof harness) ' + origin + ' — ' + purpose });
    console.log('[consent] approved:', origin);
    return Promise.resolve(true);
  },
  traceAdd: (t, d) => { traces.push({ type: t, detail: d }); console.log('[trace]', t, '—', d); }
};

eval(fs.readFileSync(ADAPTER_PATH, 'utf8'));
const A2A = global.AgentA2A;
if (!A2A) { console.error('adapter did not load'); process.exit(2); }

const cand = JSON.parse(fs.readFileSync(CAND_PATH, 'utf8'));
const results = { ran_at: new Date().toISOString(), adapter: 'agentic/a2a-adapter.js (shipped file)', attempts: [], media: null };

function taskFor(c) {
  const p = (c.package || '').toLowerCase();
  if (p.indexOf('devglobaljobs') >= 0) return 'Career question: which skills should a junior web developer learn in 2026 to get hired for remote jobs? Answer in under 150 words.';
  if (p.indexOf('agentnative') >= 0) return 'Which public or government datasets can you search about jobs and employment? Answer briefly, naming the datasets.';
  if (p.indexOf('docuseal') >= 0) return 'What can you help with? Answer briefly, in under 100 words.';
  return 'Research brief: in under 150 words, what is the Model Context Protocol (MCP), and why does it matter for AI agents? Answer from your own knowledge and skills.';
}

async function tryResearch() {
  const list = (cand.research_candidates || []).slice(0, 5);
  for (const c of list) {
    const task = taskFor(c);
    console.log('\n=== RESEARCH attempt:', c.name, '===');
    const cardUrl = c.card_url || c.doc_url || c.cardUrl;
    const t0 = Date.now();
    const r = await A2A.sendTask({ cardUrl, taskText: task, agentName: c.name });
    const rec = {
      kind: 'research', agent: c.name, package: c.package, card_url: cardUrl,
      task, ok: r.ok, needs_auth: !!r.needsAuth, state: r.state || null,
      latency_ms: r.latencyMs || (Date.now() - t0),
      text: (r.text || '').slice(0, 2000), artifacts: r.artifacts || [],
      error: r.error || null
    };
    results.attempts.push(rec);
    console.log('-> ok:', r.ok, '| needs_auth:', rec.needs_auth, '| latency:', rec.latency_ms, 'ms', r.error ? '| error: ' + r.error : '');
    if (r.ok && !r.needsAuth && r.text && r.text.trim().length >= 40) { results.research_success = rec; return rec; }
  }
  return null;
}

async function tryMedia() {
  const genScore = c => {
    const s = JSON.stringify(c.skills || []).toLowerCase();
    return /art studio|text-to-image|image generation|generate.*image|draw|paint/.test(s) ? 0 : 1;
  };
  const list = (cand.media_candidates || []).filter(c => !c.auth_required).sort((a, b) => genScore(a) - genScore(b));
  if (!list.length) {
    results.media = { attempted: false, reason: 'No no-auth media-generation candidate among the cards fetched on the PC.' };
    console.log('\n=== MEDIA: no candidate ===');
    return;
  }
  const task = 'Use your art/image generation skill: create an image of a red cat sitting on a rooftop at sunset, digital art style.';
  for (const c of list.slice(0, 2)) {
    console.log('\n=== MEDIA attempt:', c.name, '===');
    const cardUrl = c.card_url || c.doc_url || c.cardUrl;
    const r = await A2A.sendTask({ cardUrl, taskText: task, agentName: c.name });
    const img = (r.artifacts || []).find(a => a.kind === 'image' && a.url);
    const rec = {
      kind: 'media', agent: c.name, package: c.package, card_url: cardUrl, task,
      ok: r.ok, needs_auth: !!r.needsAuth, state: r.state || null, latency_ms: r.latencyMs || null,
      image_artifact: img ? img.url : null, artifacts: r.artifacts || [],
      text: (r.text || '').slice(0, 1000), error: r.error || null,
      verified: !!img
    };
    results.attempts.push(rec);
    if (img) results.media = { attempted: true, verified: true, agent: c.name, image_artifact: img.url };
    console.log('-> ok:', r.ok, '| image artifact:', img ? img.url : 'NONE', r.error ? '| error: ' + r.error : '');
    if (img) return;
  }
  if (!results.media) results.media = { attempted: true, verified: false, note: 'Attempts are recorded in attempts[] — no image artifact was returned by any of them.' };
}

(async () => {
  await tryResearch();
  await tryMedia();
  results.fetch_log = fetchLog;
  results.any_authorization_sent = fetchLog.some(f => f.authorizationSent);
  results.traces = traces;
  fs.writeFileSync(OUT_PATH, JSON.stringify(results, null, 2));
  console.log('\nWrote', OUT_PATH);
  console.log('Authorization header sent on ANY request:', results.any_authorization_sent);
})().catch(e => { console.error('PROOF ERROR', e); process.exit(1); });
