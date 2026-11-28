/* a2a-adapter.js — an A2A (Agent2Agent) client for the hub's Task Mode.
 *
 * Written for this site as an original implementation of the published
 * A2A formats (agent card + JSON-RPC message/send), shaped after the
 * exact calls this site's own deep test proved against the agents in
 * its directory (see pc-check/check_agents.py — the same request shape
 * that 462 tested agents answered).
 *
 * Safety properties (the hub's privacy law, enforced here):
 *   - The visitor's model key is NEVER read by this file and NEVER sent
 *     to an agent. Requests to agents carry no Authorization header at
 *     all. The key exists only in the runtime's BYOK profile and goes
 *     only to the visitor's chosen model router.
 *   - Contact is consent-first: the runtime's consent gate (origin +
 *     purpose, session-scoped) must approve before ANY request leaves
 *     the browser — including the card fetch. If the card names an
 *     endpoint on a different origin, that origin is consented too.
 *   - Fail closed: a malformed card, an auth demand, an RPC error, or a
 *     timeout returns a plain { ok:false, ... } with the reason — never
 *     a fabricated result.
 *   - Bounded: card fetch 12 s, one whole agent call 45 s, polling
 *     capped; every step is written to the runtime trace (no secrets).
 */
(function () {
  'use strict';

  var CARD_TIMEOUT_MS = 12000;
  var CALL_BUDGET_MS = 45000;
  var POLL_INTERVAL_MS = 1500;
  var AUTH_WORDS = ['auth', 'unauthorized', 'api key', 'api-key', 'token',
    'credential', 'sign-in', 'sign in', 'login'];
  var TERMINAL = { completed: 1, failed: 1, canceled: 1, cancelled: 1, rejected: 1 };

  function rt() { return window.AgentRuntime || null; }
  function trace(type, detail) {
    var r = rt();
    if (r && r.traceAdd) r.traceAdd(type, detail);
  }
  function consent(origin, purpose) {
    var r = rt();
    if (r && r.consentRequire) return r.consentRequire(origin, purpose);
    trace('consent', 'No consent gate available — contact denied (fail closed): ' + origin);
    return Promise.resolve(false);
  }
  function originOf(url) { try { return new URL(url).origin; } catch (e) { return url; } }
  function isObj(x) { return x && typeof x === 'object' && !Array.isArray(x); }
  function uid(p) {
    return p + '-' + Date.now().toString(36) + '-' +
      Math.floor(Math.random() * 1e9).toString(36);
  }

  function fetchWithTimeout(url, opts, ms) {
    var ctl = ('AbortController' in window) ? new AbortController() : null;
    var t = ctl ? setTimeout(function () { ctl.abort(); }, ms) : null;
    var o = {};
    Object.keys(opts || {}).forEach(function (k) { o[k] = opts[k]; });
    if (ctl) o.signal = ctl.signal;
    return fetch(url, o).then(function (r) {
      if (t) clearTimeout(t);
      return r;
    }, function (e) {
      if (t) clearTimeout(t);
      throw e;
    });
  }

  // ---------------- agent card ----------------
  function parseCard(doc, cardUrl) {
    if (!isObj(doc)) throw new Error('The agent card is not a JSON object.');
    var endpoint = null;
    var si = doc.supportedInterfaces;
    if (Array.isArray(si) && si.length && isObj(si[0]) && si[0].url) {
      endpoint = si[0].url;
    } else if (typeof doc.url === 'string' && doc.url) {
      endpoint = doc.url;
    }
    var skills = (Array.isArray(doc.skills) ? doc.skills : []).map(function (s) {
      if (!isObj(s)) return null;
      return {
        id: s.id || '', name: s.name || s.id || '',
        description: s.description || '',
        tags: Array.isArray(s.tags) ? s.tags : []
      };
    }).filter(Boolean);
    var authRequired = false;
    if (isObj(doc.securitySchemes) && Object.keys(doc.securitySchemes).length) {
      var reqs = doc.securityRequirements || doc.security;
      if (Array.isArray(reqs) && reqs.length) authRequired = true;
      else if (Array.isArray(doc.security) && doc.security.length) authRequired = true;
    }
    return {
      name: doc.name || '',
      description: doc.description || '',
      version: doc.version || doc.protocolVersion || '',
      endpoint: endpoint,
      streaming: !!(doc.capabilities && doc.capabilities.streaming),
      skills: skills,
      authRequired: authRequired,
      cardUrl: cardUrl
    };
  }

  function fetchCard(cardUrl) {
    trace('a2a-card', 'Fetching agent card: ' + cardUrl);
    return fetchWithTimeout(cardUrl, { headers: { 'Accept': 'application/json' } }, CARD_TIMEOUT_MS)
      .then(function (r) {
        if (r.status === 401 || r.status === 403) {
          var e = new Error('The agent card itself asked for sign-in (HTTP ' + r.status + ').');
          e.needsAuth = true;
          throw e;
        }
        if (!r.ok) throw new Error('The agent card did not load (HTTP ' + r.status + ').');
        return r.json();
      })
      .then(function (doc) {
        var card = parseCard(doc, cardUrl);
        if (!card.name) throw new Error('The agent card has no name — treating it as malformed.');
        trace('a2a-card', 'Card OK: "' + card.name + '" · ' + card.skills.length +
          ' skill(s)' + (card.streaming ? ' · streaming' : '') +
          (card.authRequired ? ' · declares sign-in' : ''));
        return card;
      });
  }

  // ---------------- JSON-RPC ----------------
  var rpcSeq = 0;
  function rpc(endpoint, method, params, timeoutMs) {
    var body = { jsonrpc: '2.0', id: 'taskmode-' + (++rpcSeq), method: method, params: params };
    // NOTE: no Authorization header is ever attached here — see header.
    return fetchWithTimeout(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream' },
      body: JSON.stringify(body)
    }, timeoutMs).then(function (r) {
      return r.text().then(function (text) {
        return { status: r.status, obj: parseRpcBody(text), raw: text };
      });
    });
  }
  // A message/send may answer with plain JSON or with an SSE stream of
  // JSON-RPC envelopes; take the last envelope that carries a result.
  function parseRpcBody(text) {
    try {
      var obj = JSON.parse(text);
      if (isObj(obj)) return obj;
    } catch (e) {}
    var found = null;
    String(text || '').split('\n').forEach(function (line) {
      line = line.trim();
      if (line.indexOf('data:') !== 0) return;
      try {
        var o = JSON.parse(line.slice(5).trim());
        if (isObj(o) && ('result' in o || 'error' in o)) found = o;
      } catch (e) {}
    });
    return found;
  }
  function authish(msg) {
    var m = String(msg || '').toLowerCase();
    return AUTH_WORDS.some(function (w) { return m.indexOf(w) >= 0; });
  }
  function rpcFailure(resp, what) {
    // Returns a result object when the RPC failed; null when it worked.
    if (resp.status === 401 || resp.status === 403) {
      return { ok: false, needsAuth: true, error: what + ' asked for sign-in (HTTP ' + resp.status + '). This agent needs an account or key of its own — Task Mode never sends your model key to an agent.' };
    }
    var obj = resp.obj;
    if (!obj) {
      return { ok: false, error: what + ' answered HTTP ' + resp.status + ' with no readable result.' };
    }
    if (obj.error) {
      var e = isObj(obj.error) ? obj.error : {};
      var msg = String(e.message || 'RPC error');
      if (authish(msg)) {
        return { ok: false, needsAuth: true, error: what + ' asked for sign-in: ' + msg };
      }
      var fail = { ok: false, error: what + ' returned an error (' + (e.code || 'RPC') + '): ' + msg, rpcCode: e.code, rpcMessage: msg };
      return fail;
    }
    if (!('result' in obj)) {
      return { ok: false, error: what + ' answered without a result.' };
    }
    return null;
  }

  // ---------------- result extraction ----------------
  function classifyArtifact(mime, url) {
    var m = String(mime || '').toLowerCase();
    if (m.indexOf('image/') === 0) return 'image';
    if (m.indexOf('video/') === 0) return 'video';
    var u = String(url || '').toLowerCase().split(/[?#]/)[0];
    if (/\.(png|jpe?g|gif|webp|svg|avif)$/.test(u)) return 'image';
    if (/\.(mp4|webm|mov|m4v)$/.test(u)) return 'video';
    return 'file';
  }
  function collectParts(parts, out) {
    (parts || []).forEach(function (p) {
      if (!isObj(p)) return;
      if (typeof p.text === 'string' && p.text) { out.texts.push(p.text); return; }
      var f = p.file || p.attachment;
      if (isObj(f)) {
        var url = f.uri || f.url || '';
        if (url) {
          out.artifacts.push({
            kind: classifyArtifact(f.mimeType || f.mediaType, url),
            url: url, mime: f.mimeType || f.mediaType || '', name: f.name || ''
          });
        } else if (f.bytes) {
          out.artifacts.push({ kind: classifyArtifact(f.mimeType, ''), url: '', mime: f.mimeType || '', name: f.name || '', inline: true });
        }
        return;
      }
      if (p.data !== undefined) {
        out.artifacts.push({ kind: 'data', url: '', mime: 'application/json', name: '', data: p.data });
      }
    });
  }
  function extract(result) {
    var out = { texts: [], artifacts: [], state: null, taskId: null };
    if (!isObj(result)) return out;
    if (Array.isArray(result.parts)) {           // a direct Message
      out.state = 'completed';
      collectParts(result.parts, out);
      return out;
    }
    out.taskId = result.id || null;
    if (isObj(result.status)) {
      out.state = result.status.state || null;
      if (isObj(result.status.message)) collectParts(result.status.message.parts, out);
    }
    (result.artifacts || []).forEach(function (a) {
      if (isObj(a)) collectParts(a.parts, out);
    });
    if (!out.texts.length && Array.isArray(result.history)) {
      for (var i = result.history.length - 1; i >= 0; i--) {
        var h = result.history[i];
        if (isObj(h) && h.role !== 'user') { collectParts(h.parts, out); if (out.texts.length) break; }
      }
    }
    return out;
  }

  function sleep(ms) { return new Promise(function (res) { setTimeout(res, ms); }); }

  // ---------------- the call ----------------
  /* sendTask({ cardUrl, taskText, agentName }) -> Promise<result>
   * result: { ok, agent:{name, description, endpoint, cardUrl, skills},
   *           state, text, artifacts:[{kind,url,mime,name}],
   *           latencyMs, needsAuth?, error? }                        */
  function sendTask(input) {
    var started = Date.now();
    var cardUrl = input && input.cardUrl;
    var taskText = String((input && input.taskText) || '');
    if (!cardUrl || !/^https?:\/\//i.test(cardUrl)) {
      return Promise.resolve({ ok: false, error: 'No valid agent card address was given.' });
    }
    if (!taskText) return Promise.resolve({ ok: false, error: 'The task text is empty.' });
    var label = (input && input.agentName) || cardUrl;
    var cardOrigin = originOf(cardUrl);
    return consent(cardOrigin, 'Give a task to the AI agent "' + label + '" at ' + cardOrigin +
      '. It receives only the task text below — never your model key, your history, or anything else.')
      .then(function (ok) {
        if (!ok) return { ok: false, declined: true, error: 'Contact with ' + cardOrigin + ' was not approved — nothing was sent.' };
        return fetchCard(cardUrl).then(function (card) {
          if (card.authRequired) {
            return { ok: false, needsAuth: true, agent: card,
              error: '"' + card.name + '" declares sign-in on its card. Task Mode only gives work to agents that answer publicly.' };
          }
          if (!card.endpoint) {
            return { ok: false, agent: card,
              error: '"' + card.name + '" publishes a card but no live address to call (card only) — there is nothing to give the task to.' };
          }
          var epOrigin = originOf(card.endpoint);
          var gate = epOrigin === cardOrigin
            ? Promise.resolve(true)
            : consent(epOrigin, 'The agent "' + card.name + '" takes its calls at ' + epOrigin +
                ' (a different address than its card). It receives only the task text.');
          return gate.then(function (ok2) {
            if (!ok2) return { ok: false, declined: true, agent: card, error: 'Contact with ' + epOrigin + ' was not approved — nothing was sent.' };
            return callAgent(card, taskText, started);
          });
        });
      })
      .catch(function (e) {
        if (e && e.needsAuth) return { ok: false, needsAuth: true, error: e.message };
        trace('a2a-error', 'A2A call failed: ' + (e && e.message ? e.message : e));
        return { ok: false, error: 'The agent could not be reached: ' + (e && e.message ? e.message : e) };
      });
  }

  function callAgent(card, taskText, started) {
    // The part spelling below ({type:"text"}) is the exact shape this
    // site's deep test proved against this directory's agents.
    var params = {
      message: {
        messageId: uid('tm'), role: 'user',
        parts: [{ type: 'text', text: taskText }]
      },
      configuration: { blocking: true, acceptedOutputModes: ['text/plain', 'image/*', 'video/*', '*/*'] }
    };
    trace('a2a-send', 'Sending task to "' + card.name + '" at ' + card.endpoint + ' (no key, no history — task text only)');
    var deadline = started + CALL_BUDGET_MS;
    function remaining() { return Math.max(1000, deadline - Date.now()); }
    function send(method) {
      return rpc(card.endpoint, method, params, remaining());
    }
    return send('message/send').then(function (resp) {
      var fail = rpcFailure(resp, '"' + card.name + '"');
      if (fail && fail.rpcCode === -32601) {
        trace('a2a-send', 'message/send not recognised — retrying as SendMessage (the fallback this directory\'s test used)');
        return send('SendMessage').then(function (resp2) {
          var f2 = rpcFailure(resp2, '"' + card.name + '"');
          if (f2) { delete f2.rpcCode; delete f2.rpcMessage; return finish(card, f2, started); }
          return handleResult(card, resp2.obj.result, started, deadline);
        });
      }
      if (fail) { delete fail.rpcCode; delete fail.rpcMessage; return finish(card, fail, started); }
      return handleResult(card, resp.obj.result, started, deadline);
    }).catch(function (e) {
      return finish(card, { ok: false, error: '"' + card.name + '" could not be called: ' + (e && e.message ? e.message : e) }, started);
    });
  }

  // Some agents declare no auth on the card but gate the actual work
  // behind a key in their reply text ("Provide an API key via
  // Authorization: Bearer ..."). Surface that honestly as needsAuth —
  // proven live against a real Working agent during the PC proof.
  function succeed(card, ex, started) {
    var text = ex.texts.join('\n\n');
    var res = { ok: true, state: ex.state || 'completed', text: text, artifacts: ex.artifacts };
    if (/(provide|requires?|required|need|enter|supply|missing)[^.\n]{0,60}api[- ]?key|api[- ]?key[^.\n]{0,40}(required|needed|missing)|authorization:\s*bearer|get a key at/i.test(text)) res.needsAuth = true;
    return finish(card, res, started);
  }

  function handleResult(card, result, started, deadline) {
    var ex = extract(result);
    if (ex.state === 'auth-required') {
      return finish(card, { ok: false, needsAuth: true, error: '"' + card.name + '" asked for sign-in before doing the task.' }, started);
    }
    if (ex.state === 'input-required') {
      return finish(card, { ok: false, needsInput: true, state: ex.state,
        text: ex.texts.join('\n\n'),
        error: '"' + card.name + '" asked for more input instead of completing the task.' }, started);
    }
    if (ex.state && !TERMINAL[ex.state] && ex.taskId) {
      return pollTask(card, ex.taskId, started, deadline, ex);
    }
    if (ex.state && TERMINAL[ex.state] && ex.state !== 'completed') {
      return finish(card, { ok: false, state: ex.state, text: ex.texts.join('\n\n'),
        error: '"' + card.name + '" ended the task as "' + ex.state + '".' }, started);
    }
    return succeed(card, ex, started);
  }

  function pollTask(card, taskId, started, deadline, lastEx) {
    if (Date.now() > deadline) {
      return finish(card, { ok: false, state: lastEx.state, text: lastEx.texts.join('\n\n'),
        error: '"' + card.name + '" was still working when the time budget ran out — its answer is not complete, so nothing is presented as finished.' }, started);
    }
    trace('a2a-poll', '"' + card.name + '" is working — checking again…');
    return sleep(POLL_INTERVAL_MS).then(function () {
      return rpc(card.endpoint, 'tasks/get', { id: taskId }, Math.max(1000, deadline - Date.now()));
    }).then(function (resp) {
      var fail = rpcFailure(resp, '"' + card.name + '"');
      if (fail) { delete fail.rpcCode; delete fail.rpcMessage; return finish(card, fail, started); }
      var ex = extract(resp.obj.result);
      if (ex.state === 'auth-required') {
        return finish(card, { ok: false, needsAuth: true, error: '"' + card.name + '" asked for sign-in before doing the task.' }, started);
      }
      if (ex.state && !TERMINAL[ex.state]) {
        if (ex.state === 'input-required') {
          return finish(card, { ok: false, needsInput: true, state: ex.state, text: ex.texts.join('\n\n'),
            error: '"' + card.name + '" asked for more input instead of completing the task.' }, started);
        }
        return pollTask(card, taskId, started, deadline, ex);
      }
      if (ex.state && ex.state !== 'completed') {
        return finish(card, { ok: false, state: ex.state, text: ex.texts.join('\n\n'),
          error: '"' + card.name + '" ended the task as "' + ex.state + '".' }, started);
      }
      return succeed(card, ex, started);
    }).catch(function (e) {
      return finish(card, { ok: false, error: '"' + card.name + '" stopped answering while working: ' + (e && e.message ? e.message : e) }, started);
    });
  }

  function finish(card, res, started) {
    res.agent = {
      name: card.name, description: card.description, endpoint: card.endpoint,
      cardUrl: card.cardUrl, skills: card.skills
    };
    res.latencyMs = Date.now() - started;
    if (res.ok) {
      trace('a2a-result', '"' + card.name + '" answered in ' + res.latencyMs + ' ms · ' +
        (res.artifacts ? res.artifacts.length : 0) + ' artifact(s) · ' +
        (res.text ? res.text.length : 0) + ' characters of text');
    } else if (!res.declined) {
      trace('a2a-error', '"' + card.name + '": ' + (res.error || 'failed'));
    }
    return res;
  }

  window.AgentA2A = { version: 1, fetchCard: fetchCard, parseCard: parseCard, sendTask: sendTask };
})();