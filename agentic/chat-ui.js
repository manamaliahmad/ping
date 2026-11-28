/* Agent-trust hub: chat UI shared by agents.html (full page) and the
   home-page side panel. Generated from the site generator; the engine
   is agentic-runtime.js + site-actions.js. Mascots: mascots/*.json
   via lottie-player.js. */
(function () {
  if (!document.getElementById('agMsgs')) return;
  var msgsEl = document.getElementById('agMsgs');
  var traceEl = document.getElementById('agTrace');
  var form = document.getElementById('agForm');
  var input = document.getElementById('agInput');
  var sendBtn = document.getElementById('agSend');
  var history = [];
  var bootInfo = null;
  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function renderText(t) {
    var h = esc(t);
    h = h.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    h = h.replace(/(servers\/[a-z0-9._-]+\.html)/g, function (m) { return '<a href="' + agPath(m) + '">' + m + '</a>'; });
    h = h.replace(/(https?:\/\/[^\s<]+)/g, '<a href="$1" rel="noopener">$1</a>');
    return h.replace(/\n/g, '<br>');
  }
  function initialOf(who) {
    var m = String(who || '').match(/[A-Za-z]/);
    return m ? m[0].toUpperCase() : '?';
  }
  /* ---- Mascots: ali's cloud character, one colour per agent (blue desk,
     green finder, orange checker, purple advisor). The file's markers are
     the states; the state follows what the agent is doing right now. ---- */
  var SEGMENTS = { idle: [0, 89], working: [90, 179], thinking: [180, 269], angry: [270, 359], happy: [360, 449], coffee: [450, 539] };
  var MASCOT_FILES = { trust_desk: 'mascots/trust-desk.json', finder: 'mascots/finder.json', trust_checker: 'mascots/trust-checker.json', advisor: 'mascots/advisor.json' };
  /* ---- Page depth: the host page may set window.AGENTTRUST_BASE
     ("." on root pages, ".." on pages under /servers/). Every asset
     and data path the chat needs is resolved through it, so the same
     file works from any folder depth. ---- */
  var AG_BASE = String(window.AGENTTRUST_BASE || '.').replace(/\/+$/, '') || '.';
  function agPath(p) { return AG_BASE + '/' + p; }
  var NAME2KEY = { 'Trust Desk': 'trust_desk', 'Finder': 'finder', 'Trust Checker': 'trust_checker', 'Advisor': 'advisor' };
  /* Every agent starts on its IDLE segment, looping — the top strip
     is always moving (owner order). Working states take over while an
     agent is busy and the state machine settles back to idle. */
  var CUR_STATE = { trust_desk: 'idle', finder: 'idle', trust_checker: 'idle', advisor: 'idle' };
  var INSTANCES = { trust_desk: [], finder: [], trust_checker: [], advisor: [] };
  var lastActor = null;
  function applyMascotState(key) {
    var seg = SEGMENTS[CUR_STATE[key]] || SEGMENTS.idle;
    var list = INSTANCES[key];
    for (var i = 0; i < list.length; i++) {
      var inst = list[i];
      if (!inst.ready) continue;
      try {
        if (inst.kind === 'team' || i === list.length - 1) inst.anim.playSegments(seg, true);
        else inst.anim.goToAndStop(seg[0] + 2, true);
      } catch (e) {}
    }
  }
  function setMascot(key, state, revertMs) {
    if (!MASCOT_FILES[key]) return;
    CUR_STATE[key] = state;
    applyMascotState(key);
    if (revertMs) {
      setTimeout(function () {
        if (CUR_STATE[key] === state) { CUR_STATE[key] = 'idle'; applyMascotState(key); }
      }, revertMs);
    }
  }
  function makeMascot(el, key, kind) {
    if (!el || !window.lottie || !MASCOT_FILES[key]) return;
    try {
      var anim = window.lottie.loadAnimation({ container: el, renderer: 'svg', loop: true, autoplay: false, path: agPath(MASCOT_FILES[key]) });
      var inst = { anim: anim, kind: kind, ready: false };
      INSTANCES[key].push(inst);
      anim.addEventListener('DOMLoaded', function () {
        inst.ready = true;
        /* The strip ('team') mascots must never sit frozen: loop is
           forced on and, after the state segment is applied, playback
           is (re)started if anything left the animation paused. */
        if (kind === 'team') { try { anim.loop = true; } catch (e) {} }
        applyMascotState(key);
        if (kind === 'team') { try { if (anim.isPaused) anim.play(); } catch (e) {} }
      });
    } catch (e) {}
  }
  window.__mascots = { states: CUR_STATE, instances: INSTANCES };
  ['trust_desk', 'finder', 'trust_checker', 'advisor'].forEach(function (k) {
    makeMascot(document.getElementById('mascot-' + k), k, 'team');
  });
  /* ---- Home-state cards: each card's mascot loops its idle state only.
     These instances are NOT registered in INSTANCES, so the conversation
     state machine never touches them. ---- */
  document.querySelectorAll('[data-card-mascot]').forEach(function (el) {
    var key = el.getAttribute('data-card-mascot');
    if (!window.lottie || !MASCOT_FILES[key]) return;
    try {
      var anim = window.lottie.loadAnimation({ container: el, renderer: 'svg', loop: true, autoplay: false, path: agPath(MASCOT_FILES[key]) });
      anim.addEventListener('DOMLoaded', function () {
        try { anim.playSegments(SEGMENTS.idle, true); } catch (e) {}
      });
    } catch (e) {}
  });
  /* ---- Card click: drop that agent's starter prompt into the input and
     focus it. Nothing is sent; the visitor finishes the sentence. ---- */
  document.querySelectorAll('.ag-card[data-prefill]').forEach(function (card) {
    card.addEventListener('click', function () {
      input.value = card.getAttribute('data-prefill') || '';
      refreshSend();
      autoGrow();
      try {
        input.focus();
        var n = input.value.length;
        input.setSelectionRange(n, n);
      } catch (e) {}
    });
  });
  /* ---- Home state (greeting + cards) shows until the first message is
     sent; after that the conversation owns the panel body for good. ---- */
  var homeEl = document.getElementById('agHome');
  function hideHome() { if (homeEl && !homeEl.hidden) homeEl.hidden = true; }
  /* ---- Conversation state: once a question is sent, the area above the
     conversation holds ONLY the agents row — the status line hides
     (CSS: .ag-wrap.ag-in-convo …). ---- */
  function markConvo() {
    var w = msgsEl;
    while (w && !(w.classList && w.classList.contains('ag-wrap'))) w = w.parentNode;
    if (w) w.classList.add('ag-in-convo');
  }
  function addMsg(who, text, cls) {
    var d = document.createElement('div');
    var mkey = NAME2KEY[who] || null;
    /* Agent-coloured bubbles: the message takes its agent's colour class
       (light tint bg + deep-shade name + coloured left accent in CSS). */
    d.className = 'ag-msg ' + (cls || '') + (mkey ? ' ag-m-' + mkey : '');
    var ava = '';
    if (cls !== 'user') {
      ava = mkey ? '<div class="' + (cls === 'step' ? 'ag-mascot-step' : 'ag-mascot-msg') + '" data-mascot="' + mkey + '" aria-hidden="true"></div>'
                 : '<span class="ag-ava' + (who === 'Trust Desk' ? ' av-desk' : '') + '" aria-hidden="true">' + esc(initialOf(who)) + '</span>';
    }
    d.innerHTML = ava + '<div class="ag-body"><span class="ag-who">' + esc(who) + '</span><div class="ag-text">' + renderText(text) + '</div></div>';
    msgsEl.appendChild(d);
    if (mkey) makeMascot(d.querySelector('[data-mascot]'), mkey, 'msg');
    try { d.scrollIntoView({behavior: 'smooth', block: 'nearest'}); } catch (e) {}
    return d;
  }
  function traceLine(ev) {
    traceEl.textContent += ev.type + ' — ' + ev.detail + '\n';
  }
  var AGENT_NAMES = { trust_desk: 'Trust Desk', finder: 'Finder', trust_checker: 'Trust Checker', advisor: 'Advisor' };
  var ACTION_AGENT = {
    website_search_working_servers: 'finder',
    website_get_server_trust: 'trust_checker',
    website_recommend_tools_for_job: 'advisor',
    website_get_registry_stats: 'trust_desk',
    website_find_working_agents: 'finder',
    website_run_agent_task: 'trust_desk'
  };
  var chatActive = false, deskGreeted = false, curQ = '';
  function agentName(k) { return AGENT_NAMES[k] || k; }
  function taskText(k) {
    if (k === 'finder') return 'search our live-test records for “' + curQ + '”';
    if (k === 'trust_checker') return 'check that against our test records';
    if (k === 'advisor') return 'pick the best-tested tools for this job';
    return 'help with this';
  }
  function stepText(action, args) {
    if (action === 'website_search_working_servers') return 'Searching the tools that passed our live test' + (args.query ? ' for “' + args.query + '”' : '') + '…';
    if (action === 'website_get_server_trust') return 'Looking up our test record for ' + (args.name_or_url || 'that tool') + '…';
    if (action === 'website_recommend_tools_for_job') return 'Weighing the tested tools for that job…';
    if (action === 'website_get_registry_stats') return 'Reading the totals from our last test run…';
    if (action === 'website_find_working_agents') return 'Searching the AI agents that passed our live test' + (args.query ? ' for “' + args.query + '”' : '') + '…';
    if (action === 'website_run_agent_task') return 'Handing the task to ' + (args.agent || 'a tested Working agent') + ' — an agent outside this site that passed our live test…';
    return 'Working on it…';
  }
  /* ---- Visible delegation: the thread shows the REAL calls the
     runtime makes, in order — a Desk message that @-mentions the agent
     it is handing work to, then that agent's own bubble (its own solid
     colour) carrying what it is doing and, when the call returns, the
     actual result summary from the trace. A bubble appears only when
     the matching action actually ran; nothing is staged. ---- */
  var pendingBubbles = {};
  function pushPending(action, el) {
    (pendingBubbles[action] = pendingBubbles[action] || []).push(el);
  }
  function popPending(action) {
    var q = pendingBubbles[action];
    return q && q.length ? q.shift() : null;
  }
  function appendToBubble(el, html) {
    if (!el) return;
    var t = el.querySelector('.ag-text');
    if (t) t.innerHTML += '<br>' + html;
    try { el.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (e) {}
  }
  function chatStep(ev) {
    if (!chatActive) return;
    if (ev.type === 'agent') {
      var m = /Running agent "([a-z_]+)"/.exec(ev.detail);
      if (m && m[1] === 'trust_desk' && !deskGreeted) {
        deskGreeted = true;
        addMsg('Trust Desk', 'On it — let me check with the team.', '');
      }
    } else if (ev.type === 'delegate') {
      var dm = /^(\w+) -> (\w+)$/.exec(ev.detail);
      if (dm && dm[2] !== 'trust_desk') {
        addMsg(agentName(dm[1]), '@' + agentName(dm[2]) + ' — ' + taskText(dm[2]) + '.', 'delegate');
        if (CUR_STATE[dm[2]] === 'coffee') setMascot(dm[2], 'idle');
      }
    } else if (ev.type === 'tool') {
      var sp = ev.detail.indexOf(' ');
      var name = sp > 0 ? ev.detail.slice(0, sp) : ev.detail;
      var ag = ACTION_AGENT[name];
      if (ag) {
        lastActor = ag;
        if (ag !== 'trust_desk') setMascot(ag, 'working');
        var args = {};
        if (sp > 0) { try { args = JSON.parse(ev.detail.slice(sp + 1)); } catch (e) {} }
        var el;
        if (name === 'website_run_agent_task') {
          el = addMsg('Trust Desk', '@' + (args.agent || 'a tested Working agent') +
            ' — handing this step to a tested Working agent outside this site: “' +
            String(args.task || '').slice(0, 140) + '”', 'delegate');
        } else {
          el = addMsg(agentName(ag), stepText(name, args), '');
        }
        pushPending(name, el);
      }
    } else if (ev.type === 'tool-result') {
      var nm = ev.detail.split(' ')[0];
      var ag2 = ACTION_AGENT[nm];
      var el2 = popPending(nm);
      var si = ev.detail.indexOf(' :: ');
      if (el2 && si >= 0) appendToBubble(el2, renderText(ev.detail.slice(si + 4)));
      if (ag2 && ag2 !== 'trust_desk') setMascot(ag2, 'idle');
    } else if (ev.type === 'tool-error') {
      var nm2 = ev.detail.split(' ')[0];
      var el3 = popPending(nm2);
      if (el3) appendToBubble(el3, renderText('That step failed: ' + ev.detail.slice(nm2.length + 1)));
    }
  }
  AgentRuntime.onTrace(function (ev) { traceLine(ev); chatStep(ev); });
  var consentResolve = null;
  AgentRuntime.onConsent(function (origin, purpose) {
    return new Promise(function (resolve) {
      consentResolve = resolve;
      document.getElementById('agConsentText').textContent = purpose + ' Origin: ' + origin;
      document.getElementById('agConsent').hidden = false;
    });
  });
  function settleConsent(v) {
    document.getElementById('agConsent').hidden = true;
    if (consentResolve) { consentResolve(v); consentResolve = null; }
  }
  document.getElementById('agAllow').addEventListener('click', function () { settleConsent(true); });
  document.getElementById('agDeny').addEventListener('click', function () { settleConsent(false); });

  /* ---- Model pill (inside the chat bar). Shows the current model as a
     short label; clicking opens the model menu. The choice is the model
     in the saved BYOK profile (agenttrust.byok.v1 — the single store
     the Settings modal also uses, so pill and Settings stay in sync);
     with no profile yet it is kept on its own so the pick survives
     until a key is added in Settings. The pill changes MODEL only —
     provider/key management stays in Settings. ---- */
  var MODEL_LISTS = {
    openrouter: [
      ['openrouter/free', 'Free models (auto)', 'Free (auto)'],
      ['nvidia/nemotron-3-ultra-550b-a55b:free', 'Nemotron Ultra · free', 'Nemotron · free'],
      ['anthropic/claude-sonnet-4.5', 'Claude Sonnet 4.5', 'Sonnet 4.5'],
      ['anthropic/claude-haiku-4.5', 'Claude Haiku 4.5', 'Haiku 4.5'],
      ['anthropic/claude-opus-4.5', 'Claude Opus 4.5', 'Opus 4.5'],
      ['openai/gpt-5', 'GPT-5', 'GPT-5'],
      ['openai/gpt-5-mini', 'GPT-5 mini', 'GPT-5 mini'],
      ['deepseek/deepseek-chat', 'DeepSeek Chat', 'DeepSeek'],
      ['qwen/qwen3-235b-a22b-2507', 'Qwen3 235B', 'Qwen3 235B'],
      ['x-ai/grok-4.5', 'Grok 4.5', 'Grok 4.5'],
      ['meta-llama/llama-3.3-70b-instruct', 'Llama 3.3 70B', 'Llama 3.3 70B']
    ],
    groq: [
      ['llama-3.3-70b-versatile', 'Llama 3.3 70B Versatile', 'Llama 3.3 70B'],
      ['llama-3.1-8b-instant', 'Llama 3.1 8B Instant', 'Llama 3.1 8B'],
      ['openai/gpt-oss-120b', 'GPT-OSS 120B', 'GPT-OSS 120B'],
      ['qwen/qwen3-32b', 'Qwen3 32B', 'Qwen3 32B']
    ]
  };
  var MODEL_KEY = 'agenttrust.model.v1';
  function currentModel() {
    var p = AgentRuntime.getBYOK();
    if (p && p.model) return p.model;
    try { return localStorage.getItem(MODEL_KEY) || ''; } catch (e) { return ''; }
  }
  function refreshModelHint() {
    var hint = document.getElementById('agModelHint');
    if (!hint) return;
    var p = AgentRuntime.getBYOK();
    hint.hidden = !!(p && p.key);
  }
  function saveModel(m) {
    if (!m) return;
    var p = AgentRuntime.getBYOK();
    if (p) { p.model = m; AgentRuntime.setBYOK(p); }
    try { localStorage.setItem(MODEL_KEY, m); } catch (e) {}
    refreshModelHint();
  }
  function shortModelLabel(provider, id) {
    var list = MODEL_LISTS[provider] || [];
    for (var i = 0; i < list.length; i++) if (list[i][0] === id) return list[i][2];
    return id ? id.split('/').pop().replace(/:free$/, '') : '';
  }
  var modelMenu = document.getElementById('agModelMenu');
  var modelPill = document.getElementById('agModelPill');
  function closeModelMenu() {
    if (modelMenu) modelMenu.hidden = true;
    if (modelPill) modelPill.setAttribute('aria-expanded', 'false');
  }
  function refreshModelPicker() {
    var label = document.getElementById('agModelLabel');
    var listEl = document.getElementById('agModelList');
    var sel = document.getElementById('agModel');
    var txt = document.getElementById('agModelText');
    if (!label) return;
    var p = AgentRuntime.getBYOK();
    var provider = (p && p.provider) || 'openrouter';
    var cur = currentModel();
    if (provider === 'custom') {
      if (listEl) listEl.innerHTML = '';
      if (sel) { sel.innerHTML = ''; sel.hidden = true; }
      if (txt) { txt.hidden = false; if (document.activeElement !== txt) txt.value = cur || ''; }
      label.textContent = cur ? shortModelLabel('custom', cur) : 'Custom model';
    } else {
      if (txt) txt.hidden = true;
      var list = MODEL_LISTS[provider] || MODEL_LISTS.openrouter;
      var effective = cur || list[0][0];
      if (sel) {
        sel.hidden = true;
        sel.innerHTML = '';
        var have = false;
        list.forEach(function (pair) {
          var o = document.createElement('option');
          o.value = pair[0]; o.textContent = pair[1];
          if (pair[0] === cur) have = true;
          sel.appendChild(o);
        });
        if (cur && !have) {
          var extra = document.createElement('option');
          extra.value = cur; extra.textContent = cur;
          sel.appendChild(extra);
        }
        sel.value = effective;
      }
      if (listEl) {
        listEl.innerHTML = '';
        list.forEach(function (pair) {
          var b = document.createElement('button');
          b.type = 'button';
          b.className = 'ag-modelopt' + (pair[0] === effective ? ' sel' : '');
          b.textContent = pair[1];
          b.setAttribute('data-model', pair[0]);
          b.addEventListener('click', function () {
            saveModel(pair[0]);
            refreshModelPicker();
            closeModelMenu();
          });
          listEl.appendChild(b);
        });
      }
      label.textContent = shortModelLabel(provider, effective);
    }
    refreshModelHint();
  }
  var modelSel = document.getElementById('agModel');
  var modelTxt = document.getElementById('agModelText');
  if (modelSel) modelSel.addEventListener('change', function () { saveModel(modelSel.value); refreshModelPicker(); });
  if (modelTxt) modelTxt.addEventListener('change', function () { saveModel(modelTxt.value.trim()); refreshModelPicker(); });
  if (modelPill && modelMenu) {
    modelPill.addEventListener('click', function (e) {
      e.stopPropagation();
      var willOpen = modelMenu.hidden;
      modelMenu.hidden = !willOpen;
      modelPill.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    });
    document.addEventListener('click', function (e) {
      if (modelMenu.hidden) return;
      var wrap = modelPill.parentNode;
      if (wrap && e.target && wrap.contains && !wrap.contains(e.target)) closeModelMenu();
    });
  }
  window.addEventListener('agenttrust:byok', function () { refreshModelPicker(); });

  /* ---- Task Mode artifacts: when an outside agent returns real files
     (an image, a video, a link), show the actual media here — rendered
     from the adapter's verified return, never from answer text. ---- */
  function renderTaskArtifacts() {
    var list = window.__taskArtifacts || [];
    if (!list.length) return;
    window.__taskArtifacts = [];
    var d = document.createElement('div');
    d.className = 'ag-msg ag-m-trust_desk final';
    var body = '<div class="ag-body"><span class="ag-who">Trust Desk</span><div class="ag-text">Result files — returned by the agent itself:</div>';
    list.forEach(function (a) {
      var u = esc(a.url);
      if (a.kind === 'image') body += '<div class="ag-art"><img src="' + u + '" alt="' + esc(a.name || 'Image returned by ' + a.agent) + '" loading="lazy"></div>';
      else if (a.kind === 'video') body += '<div class="ag-art"><video src="' + u + '" controls preload="metadata"></video></div>';
      else body += '<div class="ag-art"><a href="' + u + '" rel="noopener">' + esc(a.name || a.url) + '</a></div>';
      body += '<div class="ag-art-cap">by ' + esc(a.agent) + '</div>';
    });
    body += '</div>';
    d.innerHTML = '<div class="ag-mascot-msg" data-mascot="trust_desk" aria-hidden="true"></div>' + body;
    msgsEl.appendChild(d);
    makeMascot(d.querySelector('[data-mascot]'), 'trust_desk', 'msg');
    try { d.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (e) {}
  }

  /* ---- Attachments (the "+" in the bar). Files are read IN THE
     BROWSER only: images become image parts and plain-text files /
     extracted PDF text become labelled text in the visitor's message
     to THEIR OWN model provider (via the runtime's BYOK path). Nothing
     is uploaded anywhere. A file the browser cannot read is reported
     plainly — never silently dropped. ---- */
  var attachments = [];
  var attachSeq = 0;
  var sending = false;
  var fileInput = document.getElementById('agFile');
  var chipsEl = document.getElementById('agChips');
  var attachNoteEl = document.getElementById('agAttachNote');
  var MAX_FILE_BYTES = 10 * 1024 * 1024;
  var MAX_TEXT_CHARS = 50000;
  function attachNote(msg) {
    if (!attachNoteEl) return;
    if (msg) { attachNoteEl.textContent = msg; attachNoteEl.hidden = false; }
    else { attachNoteEl.hidden = true; attachNoteEl.textContent = ''; }
  }
  function refreshSend() {
    if (!sendBtn) return;
    var ready = !!(input.value.trim() || attachments.length);
    sendBtn.classList.toggle('ready', ready && !sending);
  }
  /* ---- Multi-line composer: the field is a TEXTAREA. Enter sends,
     Shift+Enter makes a new line, and the box grows with the text —
     one row at rest, up to about five rows, then it scrolls inside.
     Sending clears the text and the box shrinks back to one row. ---- */
  function autoGrow() {
    if (!input) return;
    input.style.height = 'auto';
    var h = input.scrollHeight || 0;
    if (h > 132) h = 132;
    if (h) input.style.height = h + 'px';
  }
  if (input) {
    input.addEventListener('input', function () { refreshSend(); autoGrow(); });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        submitCurrent();
      }
    });
    autoGrow();
  }
  /* ---- Page context prefill: a host page (a tool's detail page)
     may seed the box with a question about that page's subject via
     window.AGENTTRUST_PREFILL. Prefill only — nothing is ever sent
     until the visitor presses Send. ---- */
  if (input && window.AGENTTRUST_PREFILL && !input.value) {
    input.value = String(window.AGENTTRUST_PREFILL);
    refreshSend();
    autoGrow();
  }
  function renderChips() {
    if (!chipsEl) return;
    chipsEl.innerHTML = '';
    chipsEl.hidden = !attachments.length;
    attachments.forEach(function (a) {
      var c = document.createElement('span');
      c.className = 'ag-filechip' + (a.status === 'bad' ? ' bad' : '');
      if (a.status === 'bad' && a.note) c.title = a.note;
      var nm = document.createElement('span');
      nm.className = 'fc-name';
      nm.textContent = a.name + (a.status === 'reading' ? ' (reading…)' : '');
      var x = document.createElement('button');
      x.type = 'button';
      x.textContent = '×';
      x.setAttribute('aria-label', 'Remove ' + a.name);
      x.addEventListener('click', function () {
        attachments = attachments.filter(function (z) { return z.id !== a.id; });
        renderChips();
        refreshSend();
      });
      c.appendChild(nm);
      c.appendChild(x);
      chipsEl.appendChild(c);
    });
  }
  function readFileAs(file, mode) {
    return new Promise(function (resolve, reject) {
      var r = new FileReader();
      r.onload = function () { resolve(r.result); };
      r.onerror = function () { reject(r.error || new Error('read failed')); };
      if (mode === 'dataURL') r.readAsDataURL(file);
      else if (mode === 'arrayBuffer') { if (r.readAsArrayBuffer) r.readAsArrayBuffer(file); else reject(new Error('arrayBuffer reads unsupported')); }
      else r.readAsText(file);
    });
  }
  var pdfLibPromise = null;
  function loadPdfLib() {
    if (window.pdfjsLib) {
      try { window.pdfjsLib.GlobalWorkerOptions.workerSrc = agPath('pdf.worker.min.js'); } catch (e) {}
      return Promise.resolve(window.pdfjsLib);
    }
    if (pdfLibPromise) return pdfLibPromise;
    pdfLibPromise = new Promise(function (resolve, reject) {
      var s = document.createElement('script');
      s.src = agPath('pdf.min.js');
      s.onload = function () {
        if (!window.pdfjsLib) { reject(new Error('pdf library did not initialise')); return; }
        try { window.pdfjsLib.GlobalWorkerOptions.workerSrc = agPath('pdf.worker.min.js'); } catch (e) {}
        resolve(window.pdfjsLib);
      };
      s.onerror = function () { reject(new Error('pdf library failed to load')); };
      document.head.appendChild(s);
    });
    return pdfLibPromise;
  }
  function extractPdfText(file) {
    return loadPdfLib().then(function (lib) {
      return readFileAs(file, 'arrayBuffer').then(function (buf) {
        return lib.getDocument({ data: buf }).promise.then(function (doc) {
          var pages = Math.min(doc.numPages || 0, 30);
          var out = '';
          var seq = Promise.resolve();
          for (var p = 1; p <= pages; p++) {
            (function (pn) {
              seq = seq.then(function () {
                return doc.getPage(pn).then(function (page) {
                  return page.getTextContent().then(function (tc) {
                    out += tc.items.map(function (i) { return i.str; }).join(' ') + '\n';
                  });
                });
              });
            })(p);
          }
          return seq.then(function () { return out.slice(0, MAX_TEXT_CHARS); });
        });
      });
    });
  }
  function handleFiles(fileList) {
    attachNote('');
    Array.prototype.forEach.call(fileList || [], function (f) {
      if (f.size > MAX_FILE_BYTES) {
        attachNote('"' + f.name + '" is over 10 MB — too large to attach here.');
        return;
      }
      var a = { id: ++attachSeq, name: f.name, kind: 'other', status: 'reading', text: '', dataUrl: '', note: '' };
      a.settled = new Promise(function (res) { a._settle = res; });
      var lower = String(f.name || '').toLowerCase();
      function done() {
        renderChips();
        refreshSend();
        if (a._settle) { a._settle(); a._settle = null; }
      }
      if (f.type && f.type.indexOf('image/') === 0) {
        a.kind = 'image';
        readFileAs(f, 'dataURL').then(function (u) {
          a.dataUrl = String(u); a.status = 'ready'; done();
        }, function () {
          a.status = 'bad'; a.note = 'This image could not be read in the browser, so it cannot be sent.'; done();
        });
      } else if (/\.pdf$/.test(lower)) {
        a.kind = 'pdf';
        extractPdfText(f).then(function (t) {
          if (t && t.trim()) { a.text = t; a.status = 'ready'; }
          else { a.status = 'bad'; a.note = 'No readable text was found in this PDF, so there is nothing to send to the model.'; }
          done();
        }, function () {
          a.status = 'bad'; a.note = 'This PDF could not be read in the browser (its text could not be extracted), so it will not be sent.'; done();
        });
      } else if (/\.(txt|md|json|csv)$/.test(lower) || (f.type && f.type.indexOf('text/') === 0)) {
        a.kind = 'text';
        readFileAs(f, 'text').then(function (t) {
          a.text = String(t).slice(0, MAX_TEXT_CHARS); a.status = 'ready'; done();
        }, function () {
          a.status = 'bad'; a.note = 'This file could not be read in the browser, so it cannot be sent.'; done();
        });
      } else {
        a.status = 'bad';
        a.note = 'This kind of file cannot be read in the browser, so it cannot be sent to the model.';
      }
      attachments.push(a);
      if (a.status !== 'reading' && a._settle) { a._settle(); a._settle = null; }
    });
    renderChips();
    refreshSend();
  }
  var attachBtn = document.getElementById('agAttach');
  if (attachBtn && fileInput) {
    attachBtn.addEventListener('click', function () { fileInput.click(); });
    fileInput.addEventListener('change', function () {
      handleFiles(fileInput.files);
      fileInput.value = '';
    });
  }

  function ask(text) {
    /* A file may still be reading when Send is hit — wait for the reads
       to settle rather than dropping the file or misreporting it. */
    var stillReading = attachments.filter(function (a) { return a.status === 'reading'; });
    if (stillReading.length) {
      sending = true;
      sendBtn.disabled = true;
      refreshSend();
      return Promise.all(stillReading.map(function (a) { return a.settled || Promise.resolve(); })).then(function () {
        sending = false;
        sendBtn.disabled = false;
        refreshSend();
        ask(text);
      });
    }
    var atts = attachments.slice();
    var readyAtts = atts.filter(function (a) { return a.status === 'ready'; });
    var badAtts = atts.filter(function (a) { return a.status !== 'ready'; });
    if (!text && !atts.length) return;
    if (!text && !readyAtts.length) {
      attachNote(badAtts.map(function (a) { return '"' + a.name + '" — ' + (a.note || 'it could not be read, so it was not sent.'); }).join(' '));
      return;
    }
    var runText = text || 'Please look at the attached file(s) and help with them.';
    hideHome();
    markConvo();
    if (window.__taskArtifacts) window.__taskArtifacts = [];
    attachments = [];
    renderChips();
    attachNote('');
    refreshSend();
    var shown = text || '';
    if (atts.length) shown += (shown ? '\n' : '') + 'Attached: ' + atts.map(function (a) { return a.name; }).join(', ');
    addMsg('You', shown, 'user');
    history.push({role: 'user', content: runText});
    /* The Desk states plainly what happened to every attachment that
       could not ride along — unreadable files, and (with no key set)
       all of them, since data-only mode cannot open files at all. */
    var notes = [];
    badAtts.forEach(function (a) {
      notes.push('"' + a.name + '" — ' + (a.note || 'it could not be read in the browser, so it was not sent.'));
    });
    var prof = AgentRuntime.getBYOK();
    var byokLive = !!(prof && (prof.key || /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i.test(prof.baseUrl || '')));
    var payload = null;
    if (readyAtts.length) {
      if (byokLive) {
        payload = { images: [], texts: [] };
        readyAtts.forEach(function (a) {
          if (a.kind === 'image') payload.images.push(a.dataUrl);
          else payload.texts.push({ name: a.name, text: a.text });
        });
      } else {
        notes.push('You attached ' + readyAtts.length + ' readable file(s), but no model key is set — I can answer from our test records, yet I cannot open attachments without your key. Add your key in Settings and I will include them with your message.');
      }
    }
    if (notes.length) addMsg('Trust Desk', notes.join('\n'), 'step');
    sending = true;
    sendBtn.disabled = true;
    refreshSend();
    pendingBubbles = {};
    chatActive = true; deskGreeted = false; curQ = runText;
    lastActor = null;
    setMascot('trust_desk', 'thinking');
    ['finder', 'trust_checker', 'advisor'].forEach(function (k) { if (CUR_STATE[k] === 'coffee') setMascot(k, 'idle'); });
    try { if (window.atTrack) { var _bp = AgentRuntime.getBYOK(); window.atTrack('agent_run', { mode: (_bp && _bp.key) ? 'byok' : 'data' }); } } catch (e) {}
    AgentRuntime.ask(runText, history.slice(0, -1), payload).then(function (r) {
      chatActive = false;
      addMsg('Trust Desk', r.text, 'final');
      renderTaskArtifacts();
      setMascot('trust_desk', 'happy', 2900);
      if (lastActor && lastActor !== 'trust_desk') setMascot(lastActor, 'happy', 2900);
      history.push({role: 'assistant', content: r.text});
      sending = false;
      sendBtn.disabled = false;
      refreshSend();
      input.focus();
    }).catch(function (e) {
      chatActive = false;
      addMsg('Trust Desk', 'Something stopped the agents: ' + (e && e.message ? e.message : e), 'error');
      setMascot('trust_desk', 'angry', 2900);
      sending = false;
      sendBtn.disabled = false;
      refreshSend();
    });
  }
  function submitCurrent() {
    var v = input.value.trim();
    input.value = '';
    autoGrow();
    refreshSend();
    ask(v);
  }
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    submitCurrent();
  });
  document.getElementById('agPeerBtn').addEventListener('click', function () {
    var url = document.getElementById('agPeerUrl').value.trim();
    var q = document.getElementById('agPeerQ').value.trim() || 'What can you do?';
    if (!url) { addMsg('Peer', 'Paste the other site\'s network address first.', 'error'); return; }
    addMsg('You → peer', q, 'user');
    AgentRuntime.loadPeer(url, q).then(function (r) {
      addMsg('Peer · ' + r.peer, r.text, '');
    }).catch(function (e) {
      addMsg('Peer', 'Could not run that network: ' + (e && e.message ? e.message : e), 'error');
    });
  });

  AgentRuntime.boot(AG_BASE).then(function (info) {
    bootInfo = info;
    refreshModelPicker();
    /* No sample chips and no pre-loaded greeting (owner order): the
       home state is only the heading, the one line and the four agent
       blocks; the conversation area starts empty and the first
       message is the visitor's own. The runtime still ships
       sampleQueries in its data — the UI simply does not render them. */
    var startQ = '';
    try { startQ = new URLSearchParams(location.search).get('q') || ''; } catch (e) {}
    if (!startQ && location.hash) {
      var hm = /(?:^|[#&])q=([^&]+)/.exec(location.hash);
      if (hm) { try { startQ = decodeURIComponent(hm[1]); } catch (e) {} }
    }
    if (startQ && startQ.trim()) {
      if (document.getElementById('chatPanel')) openPanel(startQ.trim());
      else ask(startQ.trim());
    }
  }).catch(function (e) {
    /* No status line anymore (owner order) — a boot failure is still
       surfaced honestly, as an error message in the conversation. */
    addMsg('Trust Desk', 'The agent network could not be loaded: ' + (e && e.message ? e.message : e) +
      ' The rest of the site works as usual.', 'error');
  });

  /* ---- Side panel (home page): this same chat, docked to the right edge.
     No backdrop — the page behind stays fully visible and PUSHES left
     (body.panel-open margin) so page + panel read as one split layout.
     The panel closes ONLY from its × button. On agents.html there is no
     panel; open() just asks in place. ---- */
  var panel = document.getElementById('chatPanel');
  function openPanel(q) {
    if (!panel) { if (q) ask(q); return; }
    panel.classList.add('open');
    document.body.classList.add('panel-open');
    panel.setAttribute('aria-hidden', 'false');
    if (q && q.trim()) ask(q.trim());
    try { input.focus(); } catch (e) {}
  }
  function closePanel() {
    if (!panel) return;
    panel.classList.remove('open');
    document.body.classList.remove('panel-open');
    panel.setAttribute('aria-hidden', 'true');
  }
  window.AgentTrustChat = { open: openPanel, close: closePanel, ask: ask };
  if (panel) {
    var cx = document.getElementById('chatClose');
    if (cx) cx.addEventListener('click', closePanel);
  }
})();
