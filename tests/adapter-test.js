/* Adapter harness: loads the REAL agentic/a2a-adapter.js in Node with
 * shims, against a local mock A2A agent. Proves: consent-first (denied
 * = zero requests), card parse, message/send result + artifact
 * extraction, polling, auth surfacing (card-declared + HTTP 401),
 * malformed card fail-closed, and that NO Authorization header is ever
 * sent to the agent. */
'use strict';
const fs = require('fs');
const http = require('http');

let failures = 0;
function ok(cond, label) {
  console.log((cond ? 'PASS' : 'FAIL') + '  ' + label);
  if (!cond) failures++;
}

// ---------- mock agent server ----------
const seen = { requests: [], authHeaders: [] };
let scenario = 'message';
const server = http.createServer((req, res) => {
  let body = '';
  req.on('data', c => body += c);
  req.on('end', () => {
    seen.requests.push({ method: req.method, url: req.url });
    if (req.headers.authorization) seen.authHeaders.push(req.headers.authorization);
    const base = 'http://127.0.0.1:' + server.address().port;
    if (req.url === '/card.json') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      return res.end(JSON.stringify({
        name: 'Mock Researcher', description: 'Answers questions.',
        url: base + '/a2a', version: '0.3.0',
        capabilities: { streaming: false },
        skills: [{ id: 'qa', name: 'Question answering', description: 'Answers research questions', tags: ['research'] }]
      }));
    }
    if (req.url === '/authcard.json') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      return res.end(JSON.stringify({
        name: 'Locked Agent', description: 'Needs sign-in.', url: base + '/a2a',
        securitySchemes: { apiKey: { type: 'apiKey', name: 'X-Key', in: 'header' } },
        securityRequirements: [{ apiKey: [] }], skills: []
      }));
    }
    if (req.url === '/badcard.json') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      return res.end(JSON.stringify({ foo: 1 }));
    }
    if (req.url === '/a2a') {
      let rpc = {};
      try { rpc = JSON.parse(body); } catch (e) {}
      if (scenario === 'http401') { res.writeHead(401); return res.end('unauthorized'); }
      if (rpc.method === 'message/send') {
        if (scenario === 'gate') {
          res.writeHead(200, { 'Content-Type': 'application/json' });
          return res.end(JSON.stringify({ jsonrpc: '2.0', id: rpc.id, result: {
            kind: 'message', role: 'agent', parts: [
              { kind: 'text', text: 'Endpoint is operational. Provide an API key via Authorization: Bearer <key> for full access. Get a key at https://example.com' }
            ] } }));
        }
        if (scenario === 'taskflow') {
          res.writeHead(200, { 'Content-Type': 'application/json' });
          return res.end(JSON.stringify({ jsonrpc: '2.0', id: rpc.id, result: {
            kind: 'task', id: 'task-1', status: { state: 'working' }, artifacts: [] } }));
        }
        res.writeHead(200, { 'Content-Type': 'application/json' });
        return res.end(JSON.stringify({ jsonrpc: '2.0', id: rpc.id, result: {
          kind: 'message', role: 'agent', parts: [
            { kind: 'text', text: 'Mock answer: the sky is blue.' },
            { kind: 'file', file: { uri: base + '/art.png', mimeType: 'image/png', name: 'art.png' } }
          ] } }));
      }
      if (rpc.method === 'tasks/get') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        return res.end(JSON.stringify({ jsonrpc: '2.0', id: rpc.id, result: {
          kind: 'task', id: 'task-1', status: { state: 'completed' },
          artifacts: [{ artifactId: 'a1', parts: [{ kind: 'text', text: 'Polled result text.' }] }] } }));
      }
      res.writeHead(200, { 'Content-Type': 'application/json' });
      return res.end(JSON.stringify({ jsonrpc: '2.0', id: rpc.id, error: { code: -32601, message: 'Method not found' } }));
    }
    res.writeHead(404); res.end('nope');
  });
});

server.listen(0, '127.0.0.1', async () => {
  const base = 'http://127.0.0.1:' + server.address().port;
  // ---------- shims ----------
  let consentAnswer = true;
  const traces = [];
  global.window = global;
  global.AgentRuntime = {
    consentRequire: (origin, purpose) => { traces.push(['consent', origin]); return Promise.resolve(consentAnswer); },
    traceAdd: (t, d) => traces.push([t, d])
  };
  const code = fs.readFileSync(require('path').join(__dirname, '..', 'agentic', 'a2a-adapter.js'), 'utf8');
  eval(code);
  const A2A = global.AgentA2A;
  ok(!!A2A, 'adapter loads and exposes AgentA2A');

  // 1) consent denied -> zero requests
  consentAnswer = false; seen.requests = [];
  let r = await A2A.sendTask({ cardUrl: base + '/card.json', taskText: 'Why is the sky blue?', agentName: 'Mock Researcher' });
  ok(r.ok === false && r.declined === true, 'consent denied -> declined result');
  ok(seen.requests.length === 0, 'consent denied -> ZERO requests left the browser (got ' + seen.requests.length + ')');

  // 2) happy path: message result + image artifact
  consentAnswer = true; scenario = 'message'; seen.requests = []; seen.authHeaders = [];
  r = await A2A.sendTask({ cardUrl: base + '/card.json', taskText: 'Why is the sky blue?', agentName: 'Mock Researcher' });
  ok(r.ok === true, 'message/send happy path ok');
  ok(r.text.indexOf('sky is blue') >= 0, 'text extracted from message parts');
  ok(r.artifacts.length === 1 && r.artifacts[0].kind === 'image' && /art\.png$/.test(r.artifacts[0].url), 'image artifact extracted + classified');
  ok(r.agent && r.agent.name === 'Mock Researcher', 'agent identity from card');
  ok(typeof r.latencyMs === 'number' && r.latencyMs >= 0, 'latency recorded');
  ok(seen.authHeaders.length === 0, 'NO Authorization header was sent to the agent');

  // 3) card declares sign-in -> needsAuth, and no send attempted
  seen.requests = [];
  r = await A2A.sendTask({ cardUrl: base + '/authcard.json', taskText: 'do it', agentName: 'Locked Agent' });
  ok(r.ok === false && r.needsAuth === true, 'card-declared sign-in -> needsAuth surfaced');
  ok(!seen.requests.some(x => x.url === '/a2a'), 'no task was sent to the locked agent');

  // 4) HTTP 401 on send -> needsAuth
  scenario = 'http401';
  r = await A2A.sendTask({ cardUrl: base + '/card.json', taskText: 'do it', agentName: 'Mock Researcher' });
  ok(r.ok === false && r.needsAuth === true, 'HTTP 401 on send -> needsAuth surfaced');
  scenario = 'message';

  // 5) malformed card -> fail closed
  r = await A2A.sendTask({ cardUrl: base + '/badcard.json', taskText: 'do it', agentName: 'Bad' });
  ok(r.ok === false && /no name|malformed/i.test(r.error || ''), 'malformed card -> fail closed with reason');

  // 6) polling flow: working -> tasks/get -> completed
  scenario = 'taskflow';
  r = await A2A.sendTask({ cardUrl: base + '/card.json', taskText: 'slow task', agentName: 'Mock Researcher' });
  ok(r.ok === true && r.text.indexOf('Polled result') >= 0, 'task polling flow completes with artifact text');
  scenario = 'message';

  // 6b) gate-text reply (agent declares no auth but demands a key in its
  // answer — the Fodda pattern found in the live PC proof) -> needsAuth
  scenario = 'gate';
  r = await A2A.sendTask({ cardUrl: base + '/card.json', taskText: 'research this', agentName: 'Mock Researcher' });
  ok(r.ok === true && r.needsAuth === true, 'gate-text reply -> needsAuth flagged on the result');
  scenario = 'message';

  // 7) unreachable card -> honest failure, no throw
  r = await A2A.sendTask({ cardUrl: 'http://127.0.0.1:1/card.json', taskText: 'do it', agentName: 'Ghost' });
  ok(r.ok === false && !!r.error, 'unreachable agent -> ok:false with reason');

  console.log(failures === 0 ? '\nALL PASS' : '\n' + failures + ' FAILURES');
  server.close();
  process.exit(failures ? 1 : 0);
});
