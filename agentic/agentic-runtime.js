/* agentic-runtime.js — a browser runtime for open agentic websites.
 *
 * Written for this site as an original implementation of the published
 * formats (agent-manifest.json + a resolved <network>.network.json in the
 * Neuro SAN data model, MVP Profile 0.3). It:
 *
 *   - loads and validates a published agent network, failing closed on
 *     anything malformed (duplicate or missing agents, a bad front agent,
 *     unsupported executable definitions, delegation cycles);
 *   - runs the network in the page in two modes:
 *       data-only — a deterministic planner walks the same agent graph and
 *                   the same site actions, with no model and no key;
 *       BYOK      — the visitor's own OpenAI-compatible router (streamed
 *                   chat completions with tool calls and agent-to-agent
 *                   delegation). The key stays in the browser and is sent
 *                   only to the visitor's chosen router;
 *   - registers the site's local actions as grounded website_* tools;
 *   - loads a peer site's network by URL after explicit consent, runs it
 *     locally on the caller's router, and never sends the key or any
 *     private context to the peer;
 *   - bounds every run (steps, depth, invocations, elapsed time) and
 *     records an observable trace that never contains secrets.
 */
(function () {
  'use strict';

  var BYOK_KEY = 'agenttrust.byok.v1';
  var PROVIDERS = {
    openrouter: { label: 'OpenRouter', baseUrl: 'https://openrouter.ai/api/v1', model: 'openrouter/free' },
    groq: { label: 'Groq', baseUrl: 'https://api.groq.com/openai/v1', model: 'llama-3.3-70b-versatile' },
    custom: { label: 'Custom (OpenAI-compatible)', baseUrl: '', model: '' }
  };
  var MAX_DEPTH = 3;
  var MAX_INVOCATIONS = 24;
  var RUN_DEADLINE_MS = 60000;
  var FETCH_TIMEOUT_MS = 15000;

  // ---------------- small utilities ----------------
  function isObj(x) { return x && typeof x === 'object' && !Array.isArray(x); }
  function fetchJson(url) {
    var ctl = ('AbortController' in window) ? new AbortController() : null;
    var t = ctl ? setTimeout(function () { ctl.abort(); }, FETCH_TIMEOUT_MS) : null;
    return fetch(url, ctl ? { signal: ctl.signal } : {}).then(function (r) {
      if (t) clearTimeout(t);
      if (!r.ok) throw new Error('HTTP ' + r.status + ' for ' + url);
      return r.json();
    }).catch(function (e) {
      if (t) clearTimeout(t);
      throw new Error('Could not load ' + url + ' (' + (e && e.message ? e.message : e) + ')');
    });
  }
  function expand(text, replacements) {
    if (!text) return '';
    return String(text).replace(/\{([a-zA-Z0-9_]+)\}/g, function (m, k) {
      return Object.prototype.hasOwnProperty.call(replacements, k) ? replacements[k] : m;
    });
  }
  function originOf(url) { try { return new URL(url).origin; } catch (e) { return url; } }

  // ---------------- trace (observable execution, no secrets) ----------------
  var Trace = {
    events: [],
    handler: null,
    reset: function () { this.events = []; },
    add: function (type, detail) {
      var ev = { type: type, detail: detail, at: new Date().toISOString() };
      this.events.push(ev);
      if (this.handler) { try { this.handler(ev); } catch (e) {} }
      return ev;
    }
  };

  // ---------------- consent (spec: identify origin + purpose, ask first) ----------------
  var Consent = {
    handler: null,               // set by the page: fn(origin, purpose) -> Promise<bool>
    approved: {},                // session-scoped, per origin
    require: function (origin, purpose) {
      if (origin === location.origin) return Promise.resolve(true);
      if (this.approved[origin]) { Trace.add('consent', 'Already approved this session: ' + origin); return Promise.resolve(true); }
      if (!this.handler) { Trace.add('consent', 'No consent handler — contact denied (fail closed): ' + origin); return Promise.resolve(false); }
      var self = this;
      return Promise.resolve(this.handler(origin, purpose)).then(function (ok) {
        Trace.add('consent', (ok ? 'Approved' : 'Declined') + ': ' + origin + ' — ' + purpose);
        if (ok) self.approved[origin] = true;
        return !!ok;
      });
    }
  };

  // ---------------- validation (fail closed, before any model call) ----------------
  function validateNetwork(def, frontName) {
    if (!isObj(def)) throw new Error('Network definition is not an object.');
    var tools = def.tools;
    if (!Array.isArray(tools) || !tools.length) throw new Error('Network definition has no agents (tools array is empty).');
    var agents = {};
    tools.forEach(function (t) {
      if (!isObj(t) || typeof t.name !== 'string' || !t.name) throw new Error('An agent entry is missing its name.');
      if (agents[t.name]) throw new Error('Duplicate agent name in network: ' + t.name);
      if (t['class'] || t.toolbox) throw new Error('Agent "' + t.name + '" uses an executable definition (class/toolbox), which this runtime does not run.');
      if (!isObj(t['function']) || typeof t['function'].description !== 'string') {
        throw new Error('Agent "' + t.name + '" is missing its function description.');
      }
      agents[t.name] = t;
    });
    if (!agents[frontName]) throw new Error('Front agent "' + frontName + '" is not defined in the network.');
    // Resolve references + reject delegation cycles.
    var state = {}; // 1 = in stack, 2 = done
    function visit(name, path) {
      if (state[name] === 1) throw new Error('Delegation cycle detected: ' + path.concat(name).join(' -> '));
      if (state[name] === 2) return;
      state[name] = 1;
      (agents[name].tools || []).forEach(function (ref) {
        if (typeof ref === 'string') {
          if (/^https?:\/\//i.test(ref)) return;             // peer network URL
          if (!agents[ref]) throw new Error('Agent "' + name + '" calls "' + ref + '", which is not defined in the network.');
          visit(ref, path.concat(name));
        } else if (isObj(ref)) {
          if (typeof ref.url !== 'string' || !ref.url) throw new Error('Agent "' + name + '" has a tool entry without a url.');
          // MCP descriptor: recognised, handled at call time (fail closed there).
        } else {
          throw new Error('Agent "' + name + '" has an unsupported tool entry.');
        }
      });
      state[name] = 2;
    }
    Object.keys(agents).forEach(function (n) { visit(n, []); });
    return agents;
  }

  // ---------------- site actions ----------------
  function siteActions() {
    return (window.AgentTrustSiteActions || []).map(function (a) {
      return {
        name: 'website_' + a.name, raw: a,
        description: a.description, parameters: a.parameters || { type: 'object', properties: {} }
      };
    });
  }
  function validateArgs(schema, args) {
    if (!isObj(args)) return 'arguments must be an object';
    var req = (schema && schema.required) || [];
    for (var i = 0; i < req.length; i++) {
      if (args[req[i]] === undefined || args[req[i]] === '') return 'missing required argument: ' + req[i];
    }
    var props = (schema && schema.properties) || {};
    for (var k in args) {
      if (!Object.prototype.hasOwnProperty.call(args, k)) continue;
      var t = props[k] && props[k].type;
      if (t === 'string' && typeof args[k] !== 'string') return 'argument ' + k + ' must be a string';
      if (t === 'integer' && (typeof args[k] !== 'number' || args[k] % 1 !== 0)) return 'argument ' + k + ' must be an integer';
      if (t === 'number' && typeof args[k] !== 'number') return 'argument ' + k + ' must be a number';
      if (t === 'boolean' && typeof args[k] !== 'boolean') return 'argument ' + k + ' must be a boolean';
    }
    return null;
  }
  // A compact, faithful summary of an action's real result, carried on
  // the tool-result trace event so the chat UI can show the owning
  // agent's actual work (names, verdicts, counts, the agent's reply) —
  // built only from fields the action itself returned, never invented.
  function summarizeResult(toolName, res) {
    try {
      if (!res || typeof res !== 'object') return '';
      function names(list, key) {
        if (!list || !list.length) return '';
        var ns = list.slice(0, 4).map(function (x) { return x[key] || x.name || ''; }).filter(Boolean);
        return ns.join(', ') + (list.length > ns.length ? ', and ' + (list.length - ns.length) + ' more' : '');
      }
      if (res.ok === false) return String(res.reason || res.error || 'no result').slice(0, 240);
      switch (toolName) {
        case 'website_search_working_servers':
          return res.results && res.results.length
            ? 'Found ' + res.results.length + ' working tools: ' + names(res.results, 'display') + '.'
            : 'No working tool in our test records matches that yet.';
        case 'website_get_server_trust':
          return res.found
            ? '**' + res.display + '** — verdict from our live test: ' + res.status_word +
              (res.tool_count ? ' · ' + res.tool_count + ' tools' : '') +
              ' · tested ' + String(res.checked_at || '').slice(0, 10) + '.'
            : String(res.reason || 'No test record found.').slice(0, 240);
        case 'website_recommend_tools_for_job':
          return res.recommendations && res.recommendations.length
            ? 'Recommendations: ' + names(res.recommendations, 'display') + '.'
            : 'No working tool in our test records matches that job yet.';
        case 'website_get_registry_stats': {
          var s = res.stats || {};
          return 'Registry totals: ' + s.listed + ' listed · ' + s.tested + ' tested · ' +
            s.working + ' working · ' + s.needs_sign_in + ' need sign-in · ' + s.not_working + ' not working.';
        }
        case 'website_find_working_agents':
          return res.results && res.results.length
            ? 'Found ' + res.results.length + ' tested Working agents: ' + names(res.results, 'name') + '.'
            : 'No tested Working agent advertises a matching skill.';
        case 'website_run_agent_task': {
          var head = 'Agent "' + (res.agent ? res.agent.name : '') + '" ' +
            (res.state ? 'finished (state: ' + res.state + ')' : 'answered') +
            (res.latency_ms ? ' in about ' + res.latency_ms + ' ms' : '') + '. ' + (res.verification || '');
          if (res.text) head += '\nIt replied: "' + String(res.text).slice(0, 220) + (res.text.length > 220 ? '…' : '') + '"';
          return head;
        }
      }
    } catch (e) {}
    return '';
  }
  function callSiteAction(toolName, args, ctx) {
    var a = siteActions().filter(function (x) { return x.name === toolName; })[0];
    if (!a) return Promise.resolve({ ok: false, error: 'Unknown site action: ' + toolName });
    var bad = validateArgs(a.parameters, args || {});
    if (bad) { Trace.add('tool-error', toolName + ' rejected: ' + bad); return Promise.resolve({ ok: false, error: bad }); }
    Trace.add('tool', toolName + ' ' + JSON.stringify(args || {}));
    return Promise.resolve()
      .then(function () { return a.raw.handler(args || {}, ctx); })
      .then(function (res) {
        var sum = summarizeResult(toolName, res);
        Trace.add('tool-result', toolName + ' -> ' + (res && res.ok === false ? 'no result' : 'ok') + (sum ? ' :: ' + sum : ''));
        return res;
      })
      .catch(function (e) { Trace.add('tool-error', toolName + ' failed: ' + (e && e.message ? e.message : e)); return { ok: false, error: String(e && e.message ? e.message : e) }; });
  }

  // ---------------- BYOK profile ----------------
  function getBYOK() {
    try {
      var raw = localStorage.getItem(BYOK_KEY);
      if (!raw) return null;
      var p = JSON.parse(raw);
      if (!p || !p.baseUrl || !p.model) return null;
      return p;
    } catch (e) { return null; }
  }
  function setBYOK(p) {
    if (!p) { localStorage.removeItem(BYOK_KEY); return; }
    localStorage.setItem(BYOK_KEY, JSON.stringify({
      provider: p.provider || 'custom', baseUrl: p.baseUrl, model: p.model, key: p.key || ''
    }));
  }
  function deleteBYOK() { localStorage.removeItem(BYOK_KEY); Trace.add('byok', 'Saved key deleted from this browser.'); }

  // ---------------- LLM call (BYOK, streamed) ----------------
  function llmChat(profile, messages, tools, ctx) {
    var url = profile.baseUrl.replace(/\/$/, '') + '/chat/completions';
    Trace.add('router', 'Model call to ' + originOf(url) + ' · model ' + profile.model + ' · key: Bearer ••• (sent only to this router)');
    var body = { model: profile.model, messages: messages, stream: true };
    if (tools && tools.length) body.tools = tools;
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + (profile.key || '') },
      body: JSON.stringify(body)
    }).then(function (r) {
      if (!r.ok) {
        return r.text().then(function (t) {
          throw new Error('The model router answered HTTP ' + r.status + (t ? ': ' + t.slice(0, 200) : '') + '. Check the key and model in AI model settings.');
        });
      }
      var ct = r.headers.get('content-type') || '';
      if (ct.indexOf('text/event-stream') < 0 || !r.body || !r.body.getReader) {
        return r.json().then(function (j) {
          var m = j.choices && j.choices[0] && j.choices[0].message;
          return { content: (m && m.content) || '', toolCalls: (m && m.tool_calls) || [] };
        });
      }
      var reader = r.body.getReader();
      var decoder = new TextDecoder();
      var buf = '', content = '', calls = {};
      function pump() {
        return reader.read().then(function (res) {
          if (res.done) return;
          buf += decoder.decode(res.value, { stream: true });
          var lines = buf.split('\n');
          buf = lines.pop();
          lines.forEach(function (line) {
            line = line.trim();
            if (line.indexOf('data:') !== 0) return;
            var data = line.slice(5).trim();
            if (data === '[DONE]') return;
            var j;
            try { j = JSON.parse(data); } catch (e) { return; }
            var d = j.choices && j.choices[0] && j.choices[0].delta;
            if (!d) return;
            if (d.content) { content += d.content; if (ctx && ctx.onToken) ctx.onToken(d.content); }
            (d.tool_calls || []).forEach(function (tc) {
              var slot = calls[tc.index] || (calls[tc.index] = { id: '', type: 'function', 'function': { name: '', arguments: '' } });
              if (tc.id) slot.id = tc.id;
              if (tc['function']) {
                if (tc['function'].name) slot['function'].name += tc['function'].name;
                if (tc['function'].arguments) slot['function'].arguments += tc['function'].arguments;
              }
            });
          });
          return pump();
        });
      }
      return pump().then(function () {
        var list = Object.keys(calls).sort().map(function (k) { return calls[k]; })
          .filter(function (c) { return c['function'].name; });
        return { content: content, toolCalls: list };
      });
    });
  }

  // ---------------- agent execution (BYOK mode) ----------------
  function agentToolDefs(net, agent, ctx) {
    var defs = [];
    (agent.tools || []).forEach(function (ref) {
      if (typeof ref === 'string' && net.agents[ref]) {
        var sub = net.agents[ref];
        defs.push({ type: 'function', 'function': {
          name: ref, description: sub['function'].description,
          parameters: sub['function'].parameters || { type: 'object', properties: { request: { type: 'string' } }, required: ['request'] }
        }, kind: 'agent' });
      } else if (typeof ref === 'string') {
        defs.push({ type: 'function', 'function': {
          name: 'peer_' + ref.replace(/[^a-zA-Z0-9]+/g, '_').slice(-40),
          description: 'Ask the agent network published at ' + ref,
          parameters: { type: 'object', properties: { request: { type: 'string' } }, required: ['request'] }
        }, kind: 'peer', url: ref });
      } else if (isObj(ref)) {
        defs.push({ type: 'function', 'function': {
          name: 'mcp_' + String(ref.url).replace(/[^a-zA-Z0-9]+/g, '_').slice(-40),
          description: 'MCP service at ' + ref.url,
          parameters: { type: 'object', properties: { request: { type: 'string' } }, required: ['request'] }
        }, kind: 'mcp', url: ref.url });
      }
    });
    if (ctx.allowSiteActions) {
      siteActions().forEach(function (a) {
        defs.push({ type: 'function', 'function': { name: a.name, description: a.description, parameters: a.parameters }, kind: 'site' });
      });
    }
    return defs;
  }

  function runAgentLLM(net, agentName, requestText, ctx) {
    var agent = net.agents[agentName];
    ctx.invocations++;
    if (ctx.invocations > MAX_INVOCATIONS) return Promise.reject(new Error('Run stopped: too many agent invocations (limit ' + MAX_INVOCATIONS + ').'));
    if (Date.now() > ctx.deadline) return Promise.reject(new Error('Run stopped: time limit reached.'));
    var replacements = (net.def.commondefs && net.def.commondefs.replacement_strings) || {};
    var system = expand(agent.instructions || '', replacements);
    var messages = [{ role: 'system', content: system }];
    if (ctx.history && agentName === net.front) {
      ctx.history.slice(-10).forEach(function (h) { messages.push(h); });
    }
    // Attachments (front agent only): files the visitor attached in the
    // chat are included with THEIR message to THEIR OWN model provider —
    // text files as labelled text, images as image parts. They are never
    // sent to this site, to a peer, or to an A2A agent by the runtime.
    var userContent = requestText;
    if (ctx.attachments && agentName === net.front) {
      var merged = requestText;
      (ctx.attachments.texts || []).forEach(function (t) {
        merged += '\n\n[Attached file "' + t.name + '"]\n' + t.text;
      });
      if (ctx.attachments.images && ctx.attachments.images.length) {
        var parts = [{ type: 'text', text: merged }];
        ctx.attachments.images.forEach(function (u) {
          parts.push({ type: 'image_url', image_url: { url: u } });
        });
        userContent = parts;
      } else {
        userContent = merged;
      }
    }
    messages.push({ role: 'user', content: userContent });
    var defs = agentToolDefs(net, agent, ctx);
    var byName = {};
    defs.forEach(function (d) { byName[d['function'].name] = d; });
    var wireTools = defs.map(function (d) { return { type: 'function', 'function': d['function'] }; });
    var maxSteps = net.def.max_steps || 12;
    Trace.add('agent', 'Running agent "' + agentName + '" (depth ' + ctx.depth + ')');

    function step(n) {
      if (n > maxSteps) return Promise.reject(new Error('Agent "' + agentName + '" stopped: step limit (' + maxSteps + ') reached.'));
      if (Date.now() > ctx.deadline) return Promise.reject(new Error('Run stopped: time limit reached.'));
      return llmChat(ctx.profile, messages, wireTools, ctx).then(function (res) {
        if (!res.toolCalls.length) return res.content || '';
        messages.push({ role: 'assistant', content: res.content || '', tool_calls: res.toolCalls });
        var chain = Promise.resolve();
        res.toolCalls.forEach(function (tc) {
          chain = chain.then(function () {
            var name = tc['function'].name;
            var args = {};
            try { args = JSON.parse(tc['function'].arguments || '{}'); } catch (e) { args = {}; }
            var reqText = args.request || args.input || args.input_string || '';
            var d = byName[name];
            var out;
            if (!d) {
              out = Promise.resolve('Error from tool: unknown tool "' + name + '".');
            } else if (d.kind === 'agent') {
              if (ctx.depth + 1 > MAX_DEPTH) {
                out = Promise.resolve('Error from tool: delegation depth limit reached.');
              } else {
                Trace.add('delegate', agentName + ' -> ' + name);
                out = runAgentLLM(net, name, reqText || JSON.stringify(args),
                  Object.assign({}, ctx, { depth: ctx.depth + 1, history: null }))
                  .then(function (t) { return t; }, function (e) { return 'Error from tool: ' + (e && e.message ? e.message : e); });
              }
            } else if (d.kind === 'site') {
              out = callSiteAction(name, args, ctx).then(function (r) { return JSON.stringify(r); });
            } else if (d.kind === 'peer') {
              out = Promise.resolve('Error from tool: nested peer calls are not run by this runtime build. The visitor can load that network directly with the peer box on this page.');
            } else {
              out = Promise.resolve('Error from tool: this runtime does not call third-party MCP services directly (fail closed). The capability is unavailable here.');
            }
            return out.then(function (text) {
              messages.push({ role: 'tool', tool_call_id: tc.id || name, content: String(text).slice(0, 12000) });
            });
          });
        });
        return chain.then(function () { return step(n + 1); });
      });
    }
    return step(1);
  }

  // ---------------- data-only execution (no key, deterministic) ----------------
  function fmtCheckedAt(iso) {
    var s = String(iso || '');
    if (!s) return 'date not in our records';
    var d = s.slice(0, 10);
    var t = (s.length > 16) ? ' at ' + s.slice(11, 16) + ' UTC' : '';
    return d + t;
  }
  function fmtServerLine(sv) {
    var line = '**' + sv.display + '** (' + sv.name + ') — ' + sv.status_word + '\n';
    var bits = ['Category: ' + sv.category];
    bits.push(sv.tool_count > 0 ? ('Tools it offers: ' + sv.tool_count) : 'Tool count: not in our records');
    bits.push('Tested: ' + fmtCheckedAt(sv.checked_at));
    if (sv.latency_ms) bits.push('answered in about ' + sv.latency_ms + ' ms');
    line += '· ' + bits.join(' · ') + '\n';
    line += '· What it does: ' + (sv.description ? sv.description : 'no description in our records.') + '\n';
    if (sv.tools && sv.tools.length) {
      line += '· Tool names: ' + sv.tools.slice(0, 8).join(', ') + (sv.tools.length > 8 ? ', and ' + (sv.tools.length - 8) + ' more' : '') + '\n';
    }
    line += '· Page: ' + sv.page;
    return line;
  }

  function localRoute(request) {
    var text = String(request || '');
    var lower = text.toLowerCase();
    if (/(how many|how much|tested|listed|in (the|your) (directory|registry)|stats|statistics)/.test(lower) &&
        /(how many|tested|listed|working|directory|registry|stats)/.test(lower)) return 'stats';
    if (/[a-z0-9][a-z0-9.-]*\/[a-z0-9][a-z0-9._-]*/i.test(text)) return 'trust';
    if (/(trust|safe|safety|scam|legit|reliable|did you (test|check)|have you (tested|checked))/.test(lower)) return 'trust';
    if (/(recommend|suggest|best (tool|server|option)|should i use|which (tool|server|one) should|what should i use)/.test(lower)) return 'advisor';
    // Task Mode: the visitor is giving the team work to perform, not
    // asking a question — an imperative verb up front, or the word
    // "task" used as one ("task:", "do this task", "give a task to…").
    var first = lower.replace(/^(please|ok|okay|hey|hi)[ ,]+/, '').split(/\s+/)[0];
    if (['generate', 'create', 'make', 'write', 'build', 'draw', 'design',
         'produce', 'compose', 'research', 'summarize', 'summarise',
         'translate', 'perform', 'execute'].indexOf(first) >= 0) return 'task';
    if (/\btask\b/.test(lower) && /(task\s*:|do|give|assign|perform|complete|agent)/.test(lower)) return 'task';
    return 'finder';
  }

  // ---------------- Task Mode, data-only (no key) ----------------
  // The team does the steps its own test records can do (research from
  // the tested index, naming the tested Working agents that could
  // perform the rest) and marks the performing step honestly as not
  // done — outside calls need the visitor's model key (BYOK mode),
  // where Trust Desk plans, consents, delegates and verifies for real.
  function runTaskLocal(request, ctx) {
    function delegate(agentName, actionName, args) {
      Trace.add('delegate', 'trust_desk -> ' + agentName);
      Trace.add('agent', 'Running agent "' + agentName + '" (data-only mode)');
      return callSiteAction(actionName, args, ctx);
    }
    var toolP = delegate('finder', 'website_search_working_servers', { query: request, limit: 4 });
    var agentP = delegate('finder', 'website_find_working_agents', { query: request, limit: 4 });
    return Promise.all([toolP, agentP]).then(function (rs) {
      var tools = rs[0], agents = rs[1];
      var out = 'Task received: "' + request + '"\n\n' +
        'No model key is set, so the team works from its own test records. Here is the honest state of the work:\n';
      if (tools.results && tools.results.length) {
        out += '\n**Step 1 — research from our live tests: done.** Working tools that match this task:\n\n' +
          tools.results.map(fmtServerLine).join('\n\n') + '\n';
      } else {
        out += '\n**Step 1 — research from our live tests: done.** No tool in our test records matches this task yet.\n';
      }
      if (agents.results && agents.results.length) {
        out += '\n**Step 2 — an outside agent performing it: ready, not run.** These AI agents passed our live test and advertise matching skills:\n\n' +
          agents.results.map(function (a) {
            return '**' + a.name + '** — ' + (a.description || 'no description on its card') + '\n' +
              '· Skills: ' + (a.skills && a.skills.length ? a.skills.join(', ') : 'not listed on its card') +
              ' · Tested: ' + fmtCheckedAt(a.checked_at) + (a.call_ms ? ' · answered in about ' + a.call_ms + ' ms' : '') + '\n' +
              '· Page: ' + a.page;
          }).join('\n\n') +
          '\n\nAdd your own model key in Settings and Trust Desk will plan this task, ask your permission on a consent card, hand the work to one of these tested agents, and check what comes back before showing you. Without a key the team cannot place outside calls — so this step is marked **not done**, never faked.';
      } else {
        out += '\n**Step 2 — an outside agent performing it: not done.** No AI agent in our live-test records is both Working and advertising a skill that matches this task, so there is nobody tested to hand it to. The team will not invent one.';
      }
      return out;
    });
  }

  function runLocal(net, request, ctx) {
    var route = localRoute(request);
    Trace.add('agent', 'Running agent "trust_desk" (data-only mode)');
    function delegate(agentName, actionName, args) {
      Trace.add('delegate', 'trust_desk -> ' + agentName);
      Trace.add('agent', 'Running agent "' + agentName + '" (data-only mode)');
      return callSiteAction(actionName, args, ctx);
    }
    if (route === 'task') {
      return runTaskLocal(request, ctx);
    }
    if (route === 'stats') {
      return callSiteAction('website_get_registry_stats', {}, ctx).then(function (r) {
        if (!r.ok) return 'I could not read the registry totals just now.';
        var s = r.stats;
        return 'Here are the numbers from our own tests (last test run: ' + s.last_tested + '):\n' +
          '· ' + s.listed + ' tools listed\n' +
          '· ' + s.tested + ' tools tested by connecting to them for real\n' +
          '· ' + s.working + ' working\n' +
          '· ' + s.needs_sign_in + ' need sign-in\n' +
          '· ' + s.not_working + ' not working\n' +
          '· ' + s.local + ' run on people\'s own computers (no public address to test)\n' +
          'Every verdict comes from a test we ran ourselves — see the "How we test" page for the method.';
      });
    }
    if (route === 'trust') {
      var m = request.match(/[a-z0-9][a-z0-9.-]*\/[a-z0-9][a-z0-9._-]*/i);
      var needle = m ? m[0] : request;
      return delegate('trust_checker', 'website_get_server_trust', { name_or_url: needle }).then(function (r) {
        if (!r.found) {
          return delegate('finder', 'website_search_working_servers', { query: request, limit: 5 }).then(function (r2) {
            var head = 'I have no test record for "' + needle + '". ' + (r.reason || '');
            if (r2.results && r2.results.length) {
              head += '\n\nRelated tools our test found working:\n' + r2.results.map(fmtServerLine).join('\n\n');
            }
            return head;
          });
        }
        var sv = r;
        var host = '';
        try { host = sv.remote_url ? new URL(sv.remote_url).host : ''; } catch (e) {}
        var out = 'Here is the full record of our own live test for **' + sv.display + '** (' + sv.name + '):\n' +
          '· Verdict: ' + sv.status_word + '\n' +
          '· Tested: ' + fmtCheckedAt(sv.checked_at) + '\n' +
          '· Response time: ' + (sv.latency_ms ? 'answered in about ' + sv.latency_ms + ' ms' : 'not in our records') + '\n' +
          '· Address tested: ' + (sv.remote_url || 'not in our records') + (host ? ' (host: ' + host + ')' : '') + '\n' +
          '· Category: ' + sv.category + '\n';
        if (sv.tool_count) out += '· It offers ' + sv.tool_count + ' tools' +
          (sv.tools && sv.tools.length ? ': ' + sv.tools.slice(0, 12).join(', ') + (sv.tools.length > 12 ? ', and ' + (sv.tools.length - 12) + ' more' : '') : '') + '\n';
        else out += '· Tool count: not in our records\n';
        out += '· What it does: ' + (sv.description ? sv.description : 'no description in our records.') + '\n';
        out += '· What our test found: ' + sv.note + '\n';
        out += '· Install: one-step install steps for Cursor, Claude Code, Codex and VS Code are on its page: ' + sv.page;
        return out;
      });
    }
    if (route === 'advisor') {
      return delegate('advisor', 'website_recommend_tools_for_job', { job: request, limit: 4 }).then(function (r) {
        if (!r.recommendations || !r.recommendations.length) {
          return 'No working tool in our test records matches that job yet. Try different words — or browse all tools on the home page and filter by "Working".';
        }
        return 'My recommendations — every one of these answered our live test:\n\n' +
          r.recommendations.map(function (sv, i) {
            return (i + 1) + '. ' + fmtServerLine(sv) + '\nWhy: ' + sv.why;
          }).join('\n\n');
      });
    }
    return delegate('finder', 'website_search_working_servers', { query: request, limit: 6 }).then(function (r) {
      if (!r.results || !r.results.length) {
        return 'No working tool in our test records matches "' + request + '" yet. Try different words — or browse all tools on the home page and filter by "Working".';
      }
      return 'Working tools our test found for "' + request + '" (only tools that really answered are listed):\n\n' +
        r.results.map(fmtServerLine).join('\n\n') +
        '\n\nOpen a tool\'s page for one-step install in Cursor, Claude Code, Codex or VS Code.';
    });
  }

  // ---------------- peer loading (spec §3.2 protocol) ----------------
  function resolvePeer(networkUrl) {
    var u;
    try { u = new URL(networkUrl); } catch (e) { return Promise.reject(new Error('That is not a valid URL.')); }
    if (!/^https?:$/.test(u.protocol)) return Promise.reject(new Error('Peer network URLs must start with http:// or https://.'));
    var parts = u.pathname.split('/').filter(function (p) { return p.length; });
    if (!parts.length) return Promise.reject(new Error('The URL does not name a network.'));
    var name = decodeURIComponent(parts[parts.length - 1]);
    var base = u.origin + u.pathname.slice(0, u.pathname.length - parts[parts.length - 1].length);
    if (!base.endsWith('/')) base += '/';
    Trace.add('peer', 'Resolving peer network "' + name + '" from ' + base);
    return fetchJson(base + 'agent-manifest.json').then(function (manifest) {
      var entry = (manifest.networks || []).filter(function (n) { return n.name === name; })[0];
      if (!entry) throw new Error('That site does not publish a network named "' + name + '" (exact-name match required). Nothing was loaded.');
      var defUrl = new URL(entry.hocon, base).href;
      return fetchJson(defUrl).then(function (def) {
        var agents = validateNetwork(def, entry.front_man);
        Trace.add('peer', 'Peer network "' + name + '" validated: ' + Object.keys(agents).length + ' agent(s), front agent "' + entry.front_man + '". Its own router settings are ignored — it runs on yours.');
        return { manifest: manifest, entry: entry, def: def, agents: agents, front: entry.front_man, base: base, name: name };
      });
    });
  }

  function loadPeer(networkUrl, question) {
    var origin = originOf(networkUrl);
    return Consent.require(origin, 'Load the agent network published at ' + networkUrl + ' and run it in your browser. Your key, if you set one, is never sent to that site.')
      .then(function (ok) {
        if (!ok) throw new Error('Peer contact declined — nothing was loaded.');
        return resolvePeer(networkUrl);
      })
      .then(function (peer) {
        var profile = getBYOK();
        if (!profile) {
          return {
            text: 'Loaded and checked the network "' + peer.name + '" from ' + peer.base + ' — it is valid, with ' +
              Object.keys(peer.agents).length + ' agent(s) and front agent "' + peer.front + '".\n\n' +
              'To actually run another site\'s agents you need a model: add your own key under "AI model settings" ' +
              '(it stays in your browser and is never sent to that site). Our own agents above work without any key.',
            peer: peer.name
          };
        }
        var net = { def: peer.def, agents: peer.agents, front: peer.front };
        var ctx = { depth: 0, invocations: 0, deadline: Date.now() + RUN_DEADLINE_MS, profile: profile, history: null, allowSiteActions: false };
        Trace.add('peer', 'Running peer front agent locally. No private context is sent; the peer receives only your question text.');
        return runAgentLLM(net, peer.front, question || 'Hello — what can you do?', ctx)
          .then(function (text) { return { text: text, peer: peer.name }; });
      });
  }

  // ---------------- boot + public API ----------------
  var Runtime = {
    version: 1,
    providers: PROVIDERS,
    base: '.',
    manifest: null,
    net: null,
    busy: false,

    boot: function (base) {
      var self = this;
      this.base = base || '.';
      if (window.AgentTrustIndex) window.AgentTrustIndex.base = this.base;
      Trace.add('boot', 'Loading agent-manifest.json from ' + this.base);
      return fetchJson(this.base.replace(/\/$/, '') + '/agent-manifest.json').then(function (manifest) {
        self.manifest = manifest;
        var entry = (manifest.networks || [])[0];
        if (!entry) throw new Error('The manifest publishes no networks.');
        return fetchJson(new URL(entry.hocon, new URL(self.base + '/', location.href)).href).then(function (def) {
          var agents = validateNetwork(def, entry.front_man);
          self.net = { def: def, agents: agents, front: entry.front_man, entry: entry };
          Trace.add('boot', 'Network "' + entry.name + '" ready: ' + Object.keys(agents).length +
            ' agents, front agent "' + entry.front_man + '". Mode: ' + (getBYOK() ? 'BYOK' : 'data-only (no key)'));
          return {
            network: entry.name, front: entry.front_man,
            agents: Object.keys(agents),
            description: entry.description || '',
            sampleQueries: entry.sample_queries || []
          };
        });
      });
    },

    ask: function (text, history, attach) {
      if (!this.net) return Promise.reject(new Error('The agent network is not loaded yet.'));
      if (this.busy) return Promise.reject(new Error('The agents are still answering the previous question — give them a moment.'));
      this.busy = true;
      Trace.reset();
      var self = this;
      var profile = getBYOK();
      if (profile && !profile.key &&
          !/^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i.test(profile.baseUrl)) {
        Trace.add('byok', 'A BYOK profile is saved but it has no key — model calls are stopped. ' +
          'Add your key under "AI model settings", or delete the profile. Answering from test data instead.');
        profile = null;
      }
      var ctx = {
        depth: 0, invocations: 0, deadline: Date.now() + RUN_DEADLINE_MS,
        profile: profile, history: history || null, allowSiteActions: true
      };
      // Attachments ride only on the BYOK path: without a model there is
      // nothing that can open them (the chat UI says so plainly). With a
      // model they go only to the visitor's own provider (see
      // runAgentLLM) — recorded here, without any file content.
      if (profile && attach &&
          ((attach.images && attach.images.length) || (attach.texts && attach.texts.length))) {
        ctx.attachments = attach;
        Trace.add('attach', 'The visitor attached ' +
          ((attach.images || []).length + (attach.texts || []).length) +
          ' readable file(s) — included with their message to their own model provider only; ' +
          'never sent to this site, a peer network, or an agent.');
      }
      var run = profile
        ? runAgentLLM(this.net, this.net.front, text, ctx)
        : runLocal(this.net, text, ctx);
      return run.then(function (out) {
        self.busy = false;
        return { text: out, trace: Trace.events.slice() };
      }, function (e) {
        self.busy = false;
        Trace.add('error', e && e.message ? e.message : String(e));
        throw e;
      });
    },

    loadPeer: function (url, question) {
      Trace.reset();
      return loadPeer(url, question);
    },

    resolvePeer: resolvePeer,
    validateNetwork: validateNetwork,
    // Shared gates for sibling modules (the A2A adapter): the same
    // consent gate and trace the peer protocol uses. The adapter never
    // touches the BYOK profile — these two hooks are all it gets.
    consentRequire: function (origin, purpose) { return Consent.require(origin, purpose); },
    traceAdd: function (type, detail) { Trace.add(type, detail); },
    getBYOK: getBYOK,
    setBYOK: setBYOK,
    deleteBYOK: deleteBYOK,
    onTrace: function (fn) { Trace.handler = fn; },
    onConsent: function (fn) { Consent.handler = fn; },
    trace: Trace
  };

  window.AgentRuntime = Runtime;
})();
