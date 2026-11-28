/* Page harness: runs the REAL built agents.html + home.html in jsdom
 * against (a) a static server for the built site, (b) a mock LLM router,
 * (c) two mock A2A agents. The agents shard is the only fixture (a test
 * record pointing at the mock agents) — all code under test is shipped
 * code. Proves: previous behaviours, data-only Task Mode, BYOK Task
 * Mode end-to-end (plan -> consent card -> real agent call -> verified
 * result + rendered artifact), consent-denied = zero agent contact, and
 * the key going ONLY to the router. */
'use strict';
const fs = require('fs');
const http = require('http');
const path = require('path');
const { JSDOM } = require('jsdom');

const SITE = process.env.PING_SITE_DIR || path.join(__dirname, '..', 'site');  // the generated site/ from scripts/build_site_full.py
let failures = 0;
function ok(cond, label) {
  console.log((cond ? 'PASS' : 'FAIL') + '  ' + label);
  if (!cond) failures++;
}
function waitFor(fn, label, ms) {
  const t0 = Date.now();
  return new Promise((resolve, reject) => {
    (function poll() {
      let v;
      try { v = fn(); } catch (e) { v = false; }
      if (v) return resolve(v);
      if (Date.now() - t0 > (ms || 25000)) return reject(new Error('timeout waiting: ' + label));
      setTimeout(poll, 150);
    })();
  });
}

// ---------- mock A2A agents ----------
function makeAgent(name, answerText, artFile) {
  const rec = { count: 0, auth: [] };
  const srv = http.createServer((req, res) => {
    let body = '';
    req.on('data', c => body += c);
    req.on('end', () => {
      rec.count++;
      if (req.headers.authorization) rec.auth.push(req.headers.authorization);
      const base = 'http://127.0.0.1:' + srv.address().port;
      if (req.url === '/card.json') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        return res.end(JSON.stringify({
          name, description: 'Explains what an API is in simple words and answers research questions.',
          url: base + '/a2a', version: '0.3.0', capabilities: {},
          skills: [{ id: 'explain', name: 'Explain APIs simply', description: 'Explains topics in simple words', tags: ['explain'] }]
        }));
      }
      if (req.url === '/a2a') {
        let rpc = {}; try { rpc = JSON.parse(body); } catch (e) {}
        res.writeHead(200, { 'Content-Type': 'application/json' });
        return res.end(JSON.stringify({ jsonrpc: '2.0', id: rpc.id, result: {
          kind: 'message', role: 'agent', parts: [
            { kind: 'text', text: answerText },
            { kind: 'file', file: { uri: base + '/' + artFile, mimeType: 'image/png', name: artFile } }
          ] } }));
      }
      res.writeHead(404); res.end();
    });
  });
  rec.srv = srv;
  return rec;
}
const agentA = makeAgent('Mock Researcher', 'Photosynthesis converts sunlight into energy for the plant.', 'leaf.png');
const agentB = makeAgent('Mock Painter', 'Here is your sunset.', 'sunset.png');

// ---------- mock LLM router ----------
const routerSeen = { auth: [], calls: 0, bodies: [] };
const router = http.createServer((req, res) => {
  let body = '';
  req.on('data', c => body += c);
  req.on('end', () => {
    routerSeen.calls++;
    if (req.headers.authorization) routerSeen.auth.push(req.headers.authorization);
    let j = {}; try { j = JSON.parse(body); } catch (e) {}
    routerSeen.bodies.push(j);
    const msgs = j.messages || [];
    const toolMsg = msgs.filter(m => m.role === 'tool').pop();
    const lastUser = msgs.filter(m => m.role === 'user').pop();
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    if (toolMsg) {
      const content = 'FINAL:: ' + String(toolMsg.content).slice(0, 900);
      res.end('data: ' + JSON.stringify({ choices: [{ delta: { content } }] }) + '\n\ndata: [DONE]\n\n');
      return;
    }
    const toolNames = (j.tools || []).map(t => t.function && t.function.name);
    if (toolNames.indexOf('website_run_agent_task') >= 0) {
      const paint = lastUser && /paint/.test(String(lastUser.content));
      const args = paint
        ? { agent: 'Mock Painter', task: 'Paint a sunset over the sea', expect: 'image' }
        : { agent: 'Mock Researcher', task: 'Explain photosynthesis simply and make an image of a leaf', expect: 'image' };
      const tc = { index: 0, id: 'call-1', function: { name: 'website_run_agent_task', arguments: JSON.stringify(args) } };
      res.end('data: ' + JSON.stringify({ choices: [{ delta: { tool_calls: [tc] } }] }) + '\n\ndata: [DONE]\n\n');
      return;
    }
    res.end('data: ' + JSON.stringify({ choices: [{ delta: { content: 'mock plain answer' } }] }) + '\n\ndata: [DONE]\n\n');
  });
});

// ---------- static site server (shard intercepted with fixture) ----------
let fixtureShard = null;
const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml' };
/* Lottie stub: jsdom cannot run the real lottie build (no canvas), so
 * the loader is replaced with a recording stub — every loadAnimation
 * call (container + params, incl. loop) and every playSegments call is
 * captured, and DOMLoaded fires on the next tick, exactly the surface
 * chat-ui.js consumes. */
const LOTTIE_STUB = [
  'window.__lottieCalls = [];',
  'window.lottie = {',
  '  loadAnimation: function (params) {',
  '    var anim = {',
  '      params: params, loop: !!params.loop, isPaused: true,',
  '      playedSegments: [], stoppedFrames: [],',
  '      addEventListener: function (name, cb) {',
  '        if (name === "DOMLoaded") setTimeout(function () { cb(); }, 0);',
  '      },',
  '      playSegments: function (seg) { this.playedSegments.push(seg); this.isPaused = false; },',
  '      goToAndStop: function (frame) { this.stoppedFrames.push(frame); this.isPaused = true; },',
  '      play: function () { this.isPaused = false; },',
  '      pause: function () { this.isPaused = true; },',
  '      setSpeed: function () {}, setDirection: function () {}',
  '    };',
  '    window.__lottieCalls.push({ params: params, anim: anim });',
  '    return anim;',
  '  }',
  '};'
].join('\n');
const siteSrv = http.createServer((req, res) => {
  const urlPath = decodeURIComponent(req.url.split('?')[0]);
  if (urlPath === '/agentic-agents-working.json' && fixtureShard) {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    return res.end(JSON.stringify(fixtureShard));
  }
  if (urlPath === '/lottie-player.js') {
    res.writeHead(200, { 'Content-Type': 'text/javascript' });
    return res.end(LOTTIE_STUB);
  }
  const file = path.join(SITE, urlPath === '/' ? 'home.html' : urlPath);
  fs.readFile(file, (err, data) => {
    if (err) { res.writeHead(404); return res.end('nf'); }
    res.writeHead(200, { 'Content-Type': MIME[path.extname(file)] || 'application/octet-stream' });
    res.end(data);
  });
});

function listen(srv) { return new Promise(r => srv.listen(0, '127.0.0.1', () => r(srv.address().port))); }

(async () => {
  const [pSite, pRouter, pA, pB] = await Promise.all([listen(siteSrv), listen(router), listen(agentA.srv), listen(agentB.srv)]);
  fixtureShard = {
    generated_at: '2026-11-27T10:00:00+00:00',
    working: [
      ['mock.researcher', 'Mock Researcher', 'mock-researcher', 'Research',
       'http://127.0.0.1:' + pA + '/card.json', 'http://127.0.0.1:' + pA + '/a2a',
       '2026-11-27T10:00:00+00:00', 42, 'Explains what an API is in simple words and answers research questions.',
       ['Explain APIs simply', 'Question answering']],
      ['mock.painter', 'Mock Painter', 'mock-painter', 'Design & Media',
       'http://127.0.0.1:' + pB + '/card.json', 'http://127.0.0.1:' + pB + '/a2a',
       '2026-11-27T10:00:00+00:00', 55, 'Paints pictures from words.',
       ['Paint images', 'Generate image']]
    ],
    needs_auth: []
  };

  const pageUrl = 'http://127.0.0.1:' + pSite + '/agents.html';
  const dom = new JSDOM('', { url: pageUrl, resources: 'usable', runScripts: 'dangerously', pretendToBeVisual: true });
  const { window } = dom;
  window.fetch = (u, o) => fetch(new URL(u, pageUrl).href, o);
  window.AbortController = AbortController;
  window.TextDecoder = TextDecoder;
  window.TextEncoder = TextEncoder;
  const html = await (await fetch(pageUrl)).text();
  window.document.open(); window.document.write(html); window.document.close();

  const msgsText = () => window.document.getElementById('agMsgs').textContent;
  const doc = window.document;
  await waitFor(() => { const l = doc.getElementById('agModelLabel'); return l && l.textContent && l.textContent !== 'Model'; }, 'boot ready');
  ok(true, 'agents.html boots');
  ok(!doc.getElementById('agStatus'), 'status line is GONE (no #agStatus element)');
  ok(doc.body.textContent.indexOf('Ready —') < 0, 'no "Ready —" status text anywhere on the page');
  ok(doc.querySelectorAll('.ag-chip').length === 0 && !doc.getElementById('agSamples'),
     'sample chips are ABSENT (not rendered anywhere)');
  ok(doc.body.textContent.indexOf('Hello — the team is in.') < 0,
     'old home greeting ("Hello — the team is in.") is ABSENT');
  ok(/What can the team do for you\?/.test(doc.getElementById('agHome').textContent),
     'home state heading is only "What can the team do for you?" + the one line');
  ok(doc.getElementById('agMsgs').children.length === 0,
     'no boot message: conversation area starts EMPTY (first message is the user\u2019s)');

  // --- State 1: agent blocks (name INSIDE the pill, subheading below) ---
  const cards = doc.querySelectorAll('.ag-card');
  ok(cards.length === 4, 'state 1: four agent blocks render');
  ok(doc.querySelectorAll('.ag-card .ag-pill').length === 4, 'state 1: each block has its rounded pill');
  ok(/Trust Desk/.test(doc.querySelector('.ag-card--desk .ag-pill .ag-pill-name').textContent),
     'state 1: Desk name is written INSIDE its pill');
  ok(/Finder/.test(doc.querySelector('.ag-card--finder .ag-pill .ag-pill-name').textContent) &&
     /Trust Checker/.test(doc.querySelector('.ag-card--checker .ag-pill .ag-pill-name').textContent) &&
     /Advisor/.test(doc.querySelector('.ag-card--advisor .ag-pill .ag-pill-name').textContent),
     'state 1: every block name sits inside its pill');
  ok(doc.querySelectorAll('.ag-card-name').length === 0,
     'state 1: NO name element below the pill');
  ok(/Leads the team/.test(doc.querySelector('.ag-card--desk .ag-card-role').textContent),
     'state 1: Desk subheading (below the pill) states what it does');
  ok(/Finds the best MCP tools/.test(doc.querySelector('.ag-card--finder .ag-card-role').textContent),
     'state 1: Finder subheading states its real duty');
  ok(/Live-tests tools and agents/.test(doc.querySelector('.ag-card--checker .ag-card-role').textContent),
     'state 1: Checker subheading states its real duty');
  ok(/fits you best/.test(doc.querySelector('.ag-card--advisor .ag-card-role').textContent),
     'state 1: Advisor subheading states its real duty');

  // --- model pill: lists models, pick syncs the store ---
  const pill = doc.getElementById('agModelPill');
  ok(!!pill, 'model pill exists in the bar');
  pill.click();
  ok(!doc.getElementById('agModelMenu').hidden, 'model pill opens the model menu');
  const opts = doc.querySelectorAll('.ag-modelopt');
  ok(opts.length === 11, 'model menu lists the live-verified OpenRouter models (11)');
  const sonnet = doc.querySelector('.ag-modelopt[data-model="anthropic/claude-sonnet-4.5"]');
  ok(!!sonnet, 'model menu contains Claude Sonnet 4.5');
  sonnet.click();
  ok(window.localStorage.getItem('agenttrust.model.v1') === 'anthropic/claude-sonnet-4.5',
     'picking a model writes the shared model store');
  ok(doc.getElementById('agModelLabel').textContent === 'Sonnet 4.5', 'pill shows the picked model short label');
  ok(doc.getElementById('agModelMenu').hidden, 'menu closes after a pick');

  // --- composer: textarea field + send-button state follows the input ---
  const input = doc.getElementById('agInput');
  const sendBtn = doc.getElementById('agSend');
  ok(input && input.tagName === 'TEXTAREA', 'composer field is a multi-line TEXTAREA (not a single-line input)');
  ok(!sendBtn.classList.contains('ready'), 'send button not in active state while the box is empty');
  input.value = 'hello team';
  input.dispatchEvent(new window.Event('input', { bubbles: true }));
  ok(sendBtn.classList.contains('ready'), 'send button activates when there is text');
  input.value = '';
  input.dispatchEvent(new window.Event('input', { bubbles: true }));
  ok(!sendBtn.classList.contains('ready'), 'send button dims again when the box is cleared');

  // --- Claude-style composer card (owner order; the Win95 bar is reverted) ---
  ok(!doc.querySelector('.ag-bar'), 'win95 chat bar is GONE (no .ag-bar element)');
  const composer = doc.querySelector('.ag-composer');
  ok(!!composer, 'composer card exists');
  const compStyle = window.getComputedStyle(composer);
  ok(parseInt(compStyle.borderRadius, 10) >= 20, 'composer card is well rounded (border-radius >= 20px)');
  ok(compStyle.backgroundColor === 'rgb(255, 255, 255)', 'composer card surface is white');
  ok(window.getComputedStyle(input).backgroundColor === 'rgba(0, 0, 0, 0)',
     'textarea sits borderless/transparent inside the card');
  const sendStyle = window.getComputedStyle(sendBtn);
  ok(sendStyle.borderRadius === '50%', 'send button is a round circle');
  ok(sendStyle.backgroundColor === 'rgb(189, 216, 233)',
     'send button is dim light blue-grey while the box is empty');
  ok(window.getComputedStyle(doc.getElementById('agAttach')).backgroundColor === 'rgba(0, 0, 0, 0)',
     'attach button is a round ghost button (silver bevel gone)');
  ok(window.getComputedStyle(doc.getElementById('agModelPill')).backgroundColor === 'rgb(234, 241, 248)',
     'model pill is a light ghost pill (silver bevel gone)');
  input.value = 'x';
  input.dispatchEvent(new window.Event('input', { bubbles: true }));
  ok(window.getComputedStyle(sendBtn).backgroundColor === 'rgb(10, 65, 116)',
     'send button turns full palette blue (#0A4174) when there is text');
  input.value = '';
  input.dispatchEvent(new window.Event('input', { bubbles: true }));

  // --- top strip mascots: registered team instances, looping their idle segment ---
  await waitFor(() => {
    const M = window.__mascots;
    if (!M) return false;
    return ['trust_desk', 'finder', 'trust_checker', 'advisor'].every(k => {
      const t = (M.instances[k] || []).filter(i => i.kind === 'team')[0];
      return t && t.anim.playedSegments.some(s => Array.isArray(s) && s[0] === 0 && s[1] === 89);
    });
  }, 'strip mascots playing idle');
  ok(true, 'strip mascots play their IDLE segment (frames 0-89)');
  const teamCalls = (window.__lottieCalls || []).filter(c => c.params && c.params.container && doc.querySelector('.ag-team').contains(c.params.container));
  ok(teamCalls.length === 4 && teamCalls.every(c => c.params.loop === true),
     'the four strip animations were created with loop enabled');
  ok(['trust_desk', 'finder', 'trust_checker', 'advisor'].every(k => {
    const t = (window.__mascots.instances[k] || []).filter(i => i.kind === 'team')[0];
    return t && t.anim.isPaused === false;
  }), 'strip mascots are playing, not paused on a single frame');

  // --- data-only: stats regression ---
  window.AgentTrustChat.ask('How many tools have you tested, and how many are working?');
  await waitFor(() => msgsText().indexOf('49963') >= 0, 'stats answer');
  ok(true, 'data-only stats answer quotes 49963 tested');

  // --- State 2: strip on top, navy user bubble, Desk-only for a plain question ---
  ok(!!doc.querySelector('.ag-wrap.ag-in-convo'), 'state 2: conversation state engaged after first send');
  ok(doc.querySelectorAll('.ag-team .ag-member').length === 4 &&
     doc.querySelectorAll('.ag-team .ag-team-bar').length === 4,
     'state 2: top strip shows the four mascots over their colour bars');
  const userBody = doc.querySelector('.ag-msg.user .ag-body');
  ok(!!userBody && window.getComputedStyle(userBody).backgroundColor === 'rgb(0, 29, 57)',
     'state 2: user bubble is deep navy (#001D39)');
  ok(doc.querySelectorAll('.ag-msg.ag-m-finder, .ag-msg.ag-m-trust_checker, .ag-msg.ag-m-advisor').length === 0,
     'normal question: only the Desk speaks (no other agent bubbles)');

  // --- visible delegation: a Finder lookup shows @Finder + Finder's own bubble ---
  window.AgentTrustChat.ask('Find a working tool for sending email');
  await waitFor(() => {
    const f = doc.querySelector('.ag-msg.ag-m-finder .ag-text');
    return f && /Found \d+ working tools/.test(f.textContent);
  }, 'finder bubble with result summary');
  const deskMsgs = Array.prototype.map.call(doc.querySelectorAll('.ag-msg.ag-m-trust_desk .ag-text'), e => e.textContent).join('\n');
  ok(deskMsgs.indexOf('@Finder') >= 0, 'delegation: Desk @-mentions Finder in the thread');
  ok(true, 'delegation: Finder bubble carries the real result summary (tool names/count)');

  // --- data-only: Task Mode ---
  window.AgentTrustChat.ask('Task: ask a working agent to explain what an API is, in simple words');
  await waitFor(() => msgsText().indexOf('Step 2') >= 0, 'task mode answer');
  const tm = msgsText();
  ok(tm.indexOf('Mock Researcher') >= 0, 'data-only task names the tested Working agent from the shard');
  ok(/not done/.test(tm), 'data-only task marks the performing step NOT DONE (no key)');
  ok(agentA.count === 0, 'data-only task made ZERO outside calls');

  // --- BYOK Task Mode end-to-end ---
  window.localStorage.setItem('agenttrust.byok.v1', JSON.stringify({
    provider: 'custom', baseUrl: 'http://127.0.0.1:' + pRouter + '/v1', model: 'mock-model', key: 'test-key-123'
  }));
  window.AgentTrustChat.ask('Generate an image of a leaf and explain it');
  await waitFor(() => !window.document.getElementById('agConsent').hidden, 'consent card shows');
  ok(agentA.count === 0, 'consent card appears BEFORE any agent contact (agent requests = 0)');
  window.document.getElementById('agAllow').click();
  await waitFor(() => msgsText().indexOf('FINAL::') >= 0, 'byok final answer');
  const fin = msgsText();
  ok(fin.indexOf('Photosynthesis converts sunlight') >= 0, 'BYOK final answer carries the agent\'s real returned text');
  ok(fin.indexOf('"verified":true') >= 0 || fin.indexOf('Verified:') >= 0, 'step verification flag reached the Desk');
  const img = window.document.querySelector('#agMsgs img[src*="leaf.png"]');
  ok(!!img, 'returned image artifact rendered as <img> in chat');
  ok(agentA.auth.length === 0, 'agent received NO Authorization header');
  ok(routerSeen.auth.indexOf('Bearer test-key-123') >= 0, 'the key went to the visitor\'s router (and only there)');

  // --- model pill stays in sync with the BYOK store (both ways) ---
  window.dispatchEvent(new window.Event('agenttrust:byok'));
  ok(doc.getElementById('agModelLabel').textContent === 'mock-model',
     'pill reflects the model saved in the BYOK profile');
  window.localStorage.setItem('agenttrust.byok.v1', JSON.stringify({
    provider: 'openrouter', baseUrl: 'http://127.0.0.1:' + pRouter + '/v1', model: 'openrouter/free', key: 'test-key-123'
  }));
  window.dispatchEvent(new window.Event('agenttrust:byok'));
  ok(doc.getElementById('agModelLabel').textContent === 'Free (auto)',
     'pill follows a Settings-side profile change');
  doc.getElementById('agModelPill').click();
  doc.querySelector('.ag-modelopt[data-model="openai/gpt-5"]').click();
  const profAfter = JSON.parse(window.localStorage.getItem('agenttrust.byok.v1'));
  ok(profAfter.model === 'openai/gpt-5' && profAfter.key === 'test-key-123',
     'picking from the pill updates the BYOK profile model (key untouched)');
  window.localStorage.setItem('agenttrust.byok.v1', JSON.stringify({
    provider: 'custom', baseUrl: 'http://127.0.0.1:' + pRouter + '/v1', model: 'mock-model', key: 'test-key-123'
  }));
  window.dispatchEvent(new window.Event('agenttrust:byok'));

  // --- consent denied: zero contact, honest partial ---
  const beforeB = agentB.count;
  window.AgentTrustChat.ask('Ask an agent to paint a sunset for me');
  await waitFor(() => !window.document.getElementById('agConsent').hidden, 'consent card shows for painter');
  window.document.getElementById('agDeny').click();
  await waitFor(() => msgsText().indexOf('FINAL::') >= 0 && msgsText().lastIndexOf('FINAL::') > fin.length, 'denied final answer');
  ok(agentB.count === beforeB, 'consent denied -> painter received ZERO requests');
  ok(/not approved|declined/i.test(msgsText()), 'denied step reported honestly in the result');

  // --- attachments: chip appears, text file content reaches the model call ---
  const MARKER = 'ATTACHED NOTE MARKER 481516';
  const fileInput = doc.getElementById('agFile');
  const noteFile = new window.File(['Weekly summary. ' + MARKER + ' End of note.'], 'note.txt', { type: 'text/plain' });
  Object.defineProperty(fileInput, 'files', { value: [noteFile], configurable: true });
  fileInput.dispatchEvent(new window.Event('change', { bubbles: true }));
  await waitFor(() => doc.querySelectorAll('.ag-filechip').length === 1, 'attachment chip appears');
  ok(doc.querySelector('.ag-filechip').textContent.indexOf('note.txt') >= 0, 'chip shows the attached file name');
  ok(sendBtn.classList.contains('ready'), 'send button activates with an attachment present');
  const bodiesBefore = routerSeen.bodies.length;
  const finBefore = (msgsText().match(/FINAL::/g) || []).length;
  window.AgentTrustChat.ask('What does my note say?');
  await waitFor(() => routerSeen.bodies.slice(bodiesBefore).some(b => JSON.stringify(b).indexOf(MARKER) >= 0),
    'attachment text reaches the router payload');
  ok(true, 'attached text file content is included in the outgoing model message');
  ok(doc.querySelectorAll('.ag-filechip').length === 0, 'chips clear once the message is sent');
  // The mock router answers with a run_agent_task call to Mock Researcher;
  // that origin was already consented this session, so the turn runs
  // through to a final answer with no new card.
  await waitFor(() => (msgsText().match(/FINAL::/g) || []).length > finBefore && !window.AgentRuntime.busy,
    'attach turn settles');

  // --- composer behaviour: Enter sends, Shift+Enter newline, auto-grow, <br> breaks ---
  const kbUrl = 'http://127.0.0.1:' + pSite + '/agents.html';
  const dom3 = new JSDOM('', { url: kbUrl, resources: 'usable', runScripts: 'dangerously', pretendToBeVisual: true });
  const w3 = dom3.window;
  w3.fetch = (u, o) => fetch(new URL(u, kbUrl).href, o);
  w3.AbortController = AbortController;
  w3.TextDecoder = TextDecoder;
  w3.TextEncoder = TextEncoder;
  const html3 = await (await fetch(kbUrl)).text();
  w3.document.open(); w3.document.write(html3); w3.document.close();
  const doc3 = w3.document;
  await waitFor(() => { const l = doc3.getElementById('agModelLabel'); return l && l.textContent && l.textContent !== 'Model'; }, 'composer page boot');
  const ta = doc3.getElementById('agInput');
  ta.value = 'hello from the keyboard';
  ta.dispatchEvent(new w3.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  await waitFor(() => { const t = doc3.querySelector('.ag-msg.user .ag-text'); return t && t.textContent.indexOf('hello from the keyboard') >= 0; }, 'enter-sent message');
  ok(true, 'Enter sends the message');
  ok(ta.value === '', 'sending clears the textarea (box shrinks back)');
  const usersBefore = doc3.querySelectorAll('.ag-msg.user').length;
  ta.value = 'first line';
  const shiftEv = new w3.KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true });
  ta.dispatchEvent(shiftEv);
  ok(shiftEv.defaultPrevented === false, 'Shift+Enter is not intercepted (the newline stays possible)');
  ok(doc3.querySelectorAll('.ag-msg.user').length === usersBefore, 'Shift+Enter does NOT send');
  Object.defineProperty(ta, 'scrollHeight', { value: 96, configurable: true });
  ta.value = 'one\ntwo\nthree';
  ta.dispatchEvent(new w3.Event('input', { bubbles: true }));
  ok(ta.style.height === '96px', 'auto-grow sets the box height from its content height');
  Object.defineProperty(ta, 'scrollHeight', { value: 400, configurable: true });
  ta.dispatchEvent(new w3.Event('input', { bubbles: true }));
  ok(ta.style.height === '132px', 'auto-grow caps at the max height (about five rows)');
  w3.AgentTrustChat.ask('line one\nline two');
  const userTexts = doc3.querySelectorAll('.ag-msg.user .ag-text');
  const lastUserText = userTexts[userTexts.length - 1];
  ok(!!lastUserText && lastUserText.innerHTML.indexOf('<br>') >= 0 &&
     lastUserText.textContent.indexOf('line one') >= 0 && lastUserText.textContent.indexOf('line two') >= 0,
     'a multi-line user message renders its line breaks in the bubble');

  // --- home panel regression ---
  const homeUrl = 'http://127.0.0.1:' + pSite + '/home.html';
  const dom2 = new JSDOM('', { url: homeUrl, resources: 'usable', runScripts: 'dangerously', pretendToBeVisual: true });
  const w2 = dom2.window;
  w2.fetch = (u, o) => fetch(new URL(u, homeUrl).href, o);
  w2.AbortController = AbortController;
  w2.TextDecoder = TextDecoder;
  w2.TextEncoder = TextEncoder;
  const html2 = await (await fetch(homeUrl)).text();
  w2.document.open(); w2.document.write(html2); w2.document.close();
  await waitFor(() => { const l = w2.document.getElementById('agModelLabel'); return l && l.textContent && l.textContent !== 'Model'; }, 'panel boot');
  ok(w2.document.getElementById('agMsgs').children.length === 0 &&
     w2.document.querySelectorAll('.ag-chip').length === 0 &&
     w2.document.body.textContent.indexOf('Hello — the team is in.') < 0,
     'panel: empty conversation, no chips, no old greeting');
  ok(!w2.document.getElementById('agStatus') && w2.document.body.textContent.indexOf('Ready —') < 0,
     'panel: status line is GONE (no element, no "Ready —" text)');
  ok(w2.document.querySelector('.ag-greet-h') && w2.document.querySelector('.ag-greet-h').textContent === 'What can the team do for you?',
     'panel top starts with the heading');
  w2.AgentTrustChat.open();
  ok(w2.document.body.classList.contains('panel-open'), 'panel opens with PUSH (body.panel-open)');
  const closeBtn = w2.document.getElementById('chatClose');
  const closeImg = closeBtn && closeBtn.querySelector('img');
  ok(!!closeImg && (closeImg.getAttribute('src') || '').indexOf('cat-icons/pixelcloseicon.png') >= 0,
     'panel close control shows ali\u2019s pixel close icon');
  ok(w2.getComputedStyle(closeBtn).backgroundColor !== 'rgb(217, 45, 32)' &&
     closeBtn.textContent.indexOf('\u00d7') < 0,
     'panel: red-circle x is GONE (no red background, no text glyph)');
  w2.document.dispatchEvent(new w2.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  ok(w2.document.body.classList.contains('panel-open'), 'Esc does NOT close the panel (x-only)');
  w2.document.getElementById('chatClose').click();
  ok(!w2.document.body.classList.contains('panel-open'), 'x button closes the panel');

  // --- detail page: the SAME shared chat boots from /servers/ depth ---
  const listing = await (await fetch('http://127.0.0.1:' + pSite + '/servers-data.json')).json();
  const tool0 = listing.servers[0];
  const detUrl = 'http://127.0.0.1:' + pSite + '/servers/' + tool0.slug + '.html';
  const dom4 = new JSDOM('', { url: detUrl, resources: 'usable', runScripts: 'dangerously', pretendToBeVisual: true });
  const w4 = dom4.window;
  w4.fetch = (u, o) => fetch(new URL(u, detUrl).href, o);
  w4.AbortController = AbortController;
  w4.TextDecoder = TextDecoder;
  w4.TextEncoder = TextEncoder;
  const html4 = await (await fetch(detUrl)).text();
  w4.document.open(); w4.document.write(html4); w4.document.close();
  const doc4 = w4.document;
  await waitFor(() => { const l = doc4.getElementById('agModelLabel'); return l && l.textContent && l.textContent !== 'Model'; }, 'detail page chat boot');
  ok(true, 'detail page chat boots from /servers/ depth (manifest + index resolve via ..)');
  ok(w4.AGENTTRUST_BASE === '..', 'detail page sets the chat boot base to ..');
  ok(doc4.getElementById('agInput').value === 'Is ' + tool0.display + ' working, and what can it do?',
     'detail chat input is prefilled with a question about THIS tool');
  ok(doc4.getElementById('agMsgs').children.length === 0,
     'detail chat: prefill does NOT auto-send (conversation starts empty)');
  ok(doc4.getElementById('agSend').classList.contains('ready'),
     'detail chat: send button is active because the prefill is present');
  w4.AgentTrustChat.ask('How many tools have you tested, and how many are working?');
  await waitFor(() => doc4.getElementById('agMsgs').textContent.indexOf('49963') >= 0, 'detail data-only answer');
  ok(true, 'detail chat answers from the test data in data-only mode (no errors)');

  console.log(failures === 0 ? '\nALL PASS' : '\n' + failures + ' FAILURES');
  process.exit(failures ? 1 : 0);
})().catch(e => { console.error('HARNESS ERROR:', e && e.message ? e.message : e); process.exit(2); });
