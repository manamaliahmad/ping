/* site-actions.js — the hub's grounded capabilities, registered as site
 * actions for the agentic runtime (see agentic-runtime.js).
 *
 * Every action is read-only and runs entirely in the visitor's browser over
 * the hub's published test index — the same data the site's own pages are
 * built from. No action invents facts: if the index does not contain a
 * fact, the action says so.
 *
 * Index shards published next to this file by the site generator:
 *   agentic-index-working.json — every server our live test found Working
 *   agentic-index-rest.json    — Needs sign-in and Not working servers
 *   agentic-stats.json         — registry totals + last test date
 * Record shape (array, compact):
 *   [name, display, slug, category, status, toolCount, remoteUrl,
 *    checkedAt, sse, latencyMs, description, toolNames[]]
 */
(function () {
  'use strict';

  var STATUS_WORDS = {
    'working': 'Working',
    'needs-auth': 'Needs sign-in',
    'unreachable': 'Not working'
  };

  // Category keyword table — a condensed form of the same keyword scheme
  // the site itself uses to categorise and recommend tools, so the agents
  // and the site agree about what belongs where.
  var CATEGORY_KEYWORDS = {
    'Developer Tools': ['documentation', 'docs', 'developer', 'coding', 'code', 'git', 'github', 'gitlab', 'api', 'sdk', 'debug', 'bug', 'terminal', 'compiler', 'programming', 'deploy', 'repository', 'devops', 'docker', 'kubernetes', 'dns', 'domain'],
    'AI & Models': ['ai model', 'ai agent', 'artificial intelligence', 'machine learning', 'llm', 'large language model', 'inference', 'gpt', 'chatbot', 'embeddings', 'image generation', 'text to speech', 'speech to text', 'generative', 'neural'],
    'Search & Web': ['search', 'serp', 'seo', 'crawl', 'scrape', 'scraping', 'scraper', 'search engine', 'browser', 'browsing', 'news', 'headlines', 'wikipedia', 'trends', 'keyword'],
    'Data & Databases': ['database', 'sql', 'postgres', 'mysql', 'mongo', 'redis', 'sqlite', 'spreadsheet', 'csv', 'excel', 'dataset', 'analytics', 'bigquery', 'snowflake', 'elasticsearch', 'statistics'],
    'Finance & Payments': ['finance', 'financial', 'bank', 'payment', 'invoice', 'billing', 'crypto', 'bitcoin', 'ethereum', 'blockchain', 'wallet', 'trading', 'stock', 'shares', 'accounting', 'tax', 'payroll', 'expense', 'investing', 'portfolio'],
    'Shopping & Prices': ['price', 'shop', 'store', 'product', 'deal', 'discount', 'ecommerce', 'coupon', 'amazon', 'ebay', 'shopify', 'walmart', 'grocery', 'cart', 'checkout', 'real estate', 'property'],
    'Games': ['game', 'gaming', 'steam', 'player', 'minecraft', 'roblox', 'chess', 'video game', 'esport', 'xbox', 'playstation', 'nintendo'],
    'Files & Storage': ['file', 'storage', 'upload', 'download', 'drive', 'dropbox', 'backup', 'pdf', 'cloud storage'],
    'Design & Media': ['design', 'image', 'video', 'audio', 'music', 'photo', 'figma', 'canva', 'illustration', 'logo', 'media', 'youtube', 'spotify', 'podcast', 'sound'],
    'Productivity': ['productivity', 'calendar', 'task', 'todo', 'note', 'notion', 'project management', 'meeting', 'schedule', 'reminder', 'workflow', 'automation', 'marketing', 'campaign'],
    'Communication': ['email', 'mail', 'message', 'chat', 'slack', 'discord', 'telegram', 'whatsapp', 'sms', 'notification', 'send'],
    'Travel & Maps': ['travel', 'map', 'maps', 'flight', 'hotel', 'weather', 'location', 'directions', 'booking', 'trip', 'geocoding']
  };

  // Question filler words carry no signal about what a tool does; counting
  // them would rank any tool whose name happens to contain "Tools".
  var STOPWORDS = {};
  ('find working tool tools server servers need want which should use using ' +
   'take make get give show please with for that this can could would there ' +
   'their about into from have has will your you the and mcp app apps website ' +
   'websites one ones something anything thing things way ways help helps').split(' ')
    .forEach(function (w) { STOPWORDS[w] = 1; });

  function wordsOf(text) {
    var seen = {}, out = [];
    String(text || '').toLowerCase().split(/[^a-z0-9]+/).forEach(function (w) {
      if (w.length >= 3 && !seen[w] && !STOPWORDS[w]) { seen[w] = 1; out.push(w); }
    });
    return out;
  }

  function kwHit(text, kw) {
    var i = text.indexOf(kw);
    while (i >= 0) {
      var before = i === 0 ? '' : text.charAt(i - 1);
      if (!/[a-z0-9]/.test(before)) return true;
      i = text.indexOf(kw, i + 1);
    }
    return false;
  }

  function categoryScores(text) {
    var lower = String(text || '').toLowerCase();
    var scores = {};
    Object.keys(CATEGORY_KEYWORDS).forEach(function (label) {
      var s = 0;
      CATEGORY_KEYWORDS[label].forEach(function (kw) { if (kwHit(lower, kw)) s++; });
      scores[label] = s;
    });
    return scores;
  }

  // ---------------- the index ----------------
  var Index = {
    base: '.',
    working: null,      // array of records
    rest: null,         // array of records
    stats: null,
    _promises: {},

    _load: function (file) {
      if (!this._promises[file]) {
        var url = this.base.replace(/\/$/, '') + '/' + file;
        this._promises[file] = fetch(url).then(function (r) {
          if (!r.ok) throw new Error('Could not load ' + file + ' (HTTP ' + r.status + ')');
          return r.json();
        });
      }
      return this._promises[file];
    },
    loadWorking: function () {
      var self = this;
      if (this.working) return Promise.resolve(this.working);
      return this._load('agentic-index-working.json').then(function (d) {
        self.working = d.servers || [];
        return self.working;
      });
    },
    loadRest: function () {
      var self = this;
      if (this.rest) return Promise.resolve(this.rest);
      return this._load('agentic-index-rest.json').then(function (d) {
        self.rest = d.servers || [];
        return self.rest;
      });
    },
    loadStats: function () {
      var self = this;
      if (this.stats) return Promise.resolve(this.stats);
      return this._load('agentic-stats.json').then(function (d) {
        self.stats = d;
        return d;
      });
    },
    // The AI-agents index: only agents our live test found Working
    // (plus the names of the sign-in ones, so they can be named as
    // such — never silently used). Shard emitted by the generator from
    // the same PC-run test data as the agents directory pages.
    // Record shape: [package, name, slug, category, cardUrl, endpoint,
    //   checkedAt, callMs, description, skills[]]
    loadAgents: function () {
      var self = this;
      if (this.agents) return Promise.resolve(this.agents);
      return this._load('agentic-agents-working.json').then(function (d) {
        self.agents = { working: d.working || [], needsAuth: d.needs_auth || [] };
        return self.agents;
      });
    }
  };

  function recToAgentObj(r) {
    return {
      package: r[0], name: r[1], slug: r[2], category: r[3],
      card_url: r[4], endpoint: r[5], checked_at: r[6], call_ms: r[7],
      description: r[8] || '', skills: r[9] || [],
      verdict: 'Working',
      page: 'agents/' + r[2] + '.html'
    };
  }

  function searchAgents(query, limit) {
    return Index.loadAgents().then(function (data) {
      var words = wordsOf(query);
      var scored = [];
      for (var i = 0; i < data.working.length; i++) {
        var r = data.working[i];
        var head = (r[1] + ' ' + r[0]).toLowerCase();
        var body = (r[8] || '').toLowerCase();
        var skillText = (r[9] || []).join(' ').toLowerCase();
        var score = 0;
        words.forEach(function (w) {
          var variants = [w];
          if (w.length > 3 && w.charAt(w.length - 1) === 's') variants.push(w.slice(0, -1));
          function hits(text) { return variants.some(function (v) { return text.indexOf(v) >= 0; }); }
          if (hits(head)) score += 3;
          else if (hits(skillText)) score += 2;
          else if (hits(body)) score += 1;
        });
        if (score >= 3) scored.push({ r: r, s: score });
      }
      scored.sort(function (a, b) { return b.s - a.s || (a.r[7] || 1e9) - (b.r[7] || 1e9); });
      return scored.slice(0, limit || 6).map(function (x) { return recToAgentObj(x.r); });
    });
  }

  // Resolve a visitor/Desk-supplied agent reference to ONE record from
  // the tested Working list — exact package, exact name, then a unique
  // name match. Anything ambiguous or absent resolves to null (fail
  // closed): work is never handed to an agent that was not picked from
  // the tested list.
  function resolveAgent(needle) {
    var n = String(needle || '').trim().toLowerCase();
    if (!n) return Promise.resolve(null);
    return Index.loadAgents().then(function (data) {
      var i, r;
      for (i = 0; i < data.working.length; i++) {
        r = data.working[i];
        if (r[0].toLowerCase() === n) return recToAgentObj(r);
      }
      for (i = 0; i < data.working.length; i++) {
        r = data.working[i];
        if (r[1].toLowerCase() === n) return recToAgentObj(r);
      }
      var hits = data.working.filter(function (x) {
        return x[1].toLowerCase().indexOf(n) >= 0 || n.indexOf(x[1].toLowerCase()) >= 0;
      });
      if (hits.length === 1) return recToAgentObj(hits[0]);
      return null;
    });
  }

  function recToObj(r) {
    return {
      name: r[0], display: r[1], slug: r[2], category: r[3], status: r[4],
      status_word: STATUS_WORDS[r[4]] || r[4],
      tool_count: r[5], remote_url: r[6], checked_at: r[7], sse: r[8],
      latency_ms: r[9], description: r[10], tools: r[11] || [],
      page: 'servers/' + r[2] + '.html'
    };
  }

  function scoreRecord(r, words, catScores) {
    var head = (r[1] + ' ' + r[0]).toLowerCase();
    var body = (r[10] || '').toLowerCase();
    var toolText = (r[11] || []).join(' ').toLowerCase();
    var score = 3 * (catScores[r[3]] || 0);
    words.forEach(function (w) {
      // Light stemming: "screenshots" should also match "screenshot".
      var variants = [w];
      if (w.length > 3 && w.charAt(w.length - 1) === 's') variants.push(w.slice(0, -1));
      function hits(text) {
        return variants.some(function (v) { return text.indexOf(v) >= 0; });
      }
      if (hits(head)) score += 3;          // the tool's own name: strongest signal
      else if (hits(toolText)) score += 2; // what its tools are called
      else if (hits(body)) score += 1;     // its description
    });
    return score;
  }

  function searchWorking(query, limit) {
    return Index.loadWorking().then(function (list) {
      var words = wordsOf(query);
      var cs = categoryScores(query);
      var scored = [];
      for (var i = 0; i < list.length; i++) {
        var s = scoreRecord(list[i], words, cs);
        if (s >= 3) scored.push({ r: list[i], s: s });
      }
      scored.sort(function (a, b) {
        return b.s - a.s || (b.r[5] || 0) - (a.r[5] || 0);
      });
      return scored.slice(0, limit || 6).map(function (x) { return recToObj(x.r); });
    });
  }

  function findServer(nameOrUrl) {
    var needle = String(nameOrUrl || '').trim().toLowerCase()
      .replace(/^https?:\/\//, '').replace(/\/$/, '');
    if (!needle) return Promise.resolve(null);
    function scan(list) {
      var i, r, best = null, bestScore = 0;
      for (i = 0; i < list.length; i++) {
        r = list[i];
        var name = r[0].toLowerCase();
        var url = (r[6] || '').toLowerCase().replace(/^https?:\/\//, '').replace(/\/$/, '');
        var disp = r[1].toLowerCase();
        var score = 0;
        if (name === needle || url === needle) score = 100;
        else if (name.split('/').pop() === needle) score = 90;
        else if (url && (url.indexOf(needle) >= 0 || needle.indexOf(url) >= 0)) score = 80;
        else if (name.indexOf(needle) >= 0 || disp.indexOf(needle) >= 0) score = 60;
        else {
          // The needle may be a whole sentence: match only if the server's
          // short name appears in it as a whole token ("here" must not
          // match inside "there").
          var tail = name.split('/').pop();
          var tokens = needle.split(/[^a-z0-9._-]+/);
          if (tail.length >= 4 && tokens.indexOf(tail) >= 0) score = 50;
        }
        if (score > bestScore) { bestScore = score; best = r; }
      }
      return bestScore >= 50 ? best : null;
    }
    return Index.loadWorking().then(function (w) {
      var hit = scan(w);
      if (hit) return hit;
      return Index.loadRest().then(function (rest) { return scan(rest); });
    }).then(function (r) { return r ? recToObj(r) : null; });
  }

  function trustNote(sv) {
    if (sv.status === 'working') {
      var n = 'Our test connected to it and read its tool list properly.';
      if (sv.sse && sv.sse.indexOf('error') === 0) {
        n += ' One caution: when we opened its live event stream it answered with an error (' +
          sv.sse.replace('error-', 'HTTP ') + '). Its tools still work, but some apps ' +
          '(for example Cursor) may show it in an error state; it runs fine in VS Code.';
      }
      return n;
    }
    if (sv.status === 'needs-auth') {
      return 'It is alive but asked for sign-in when we tested, so nobody can publicly check what it does. ' +
        'You would need an account or key from its maker to use it.';
    }
    return 'It did not give a proper answer when we tested — it may be switched off, broken, or its address may be wrong.';
  }

  // ---------------- the actions ----------------
  var ACTIONS = [
    {
      name: 'search_working_servers',
      description: 'Search the tools this site has live-tested and found Working, for ones that match a task or topic. ' +
        'Call this whenever the visitor wants a tool for something. Only Working tools are returned — never recommend a tool from memory instead of calling this.',
      parameters: {
        type: 'object',
        properties: {
          query: { type: 'string', description: 'The task or topic in plain words, e.g. "search the web" or "send email".' },
          limit: { type: 'integer', description: 'How many results to return (default 6, max 10).' }
        },
        required: ['query']
      },
      effect: 'read',
      handler: function (args) {
        return searchWorking(args.query, Math.min(args.limit || 6, 10)).then(function (hits) {
          return { ok: true, count: hits.length, results: hits };
        });
      }
    },
    {
      name: 'get_server_trust',
      description: 'Look up what this site\'s own live test found for one named tool (its registry name, its page name, or its address). ' +
        'Call this whenever the visitor asks whether a specific tool works, is safe to try, or can be trusted. The result is the record of a past test, with its date — present it as exactly that.',
      parameters: {
        type: 'object',
        properties: {
          name_or_url: { type: 'string', description: 'The tool\'s registry name (e.g. "ac.tandem/docs-mcp"), its short name, or its internet address.' }
        },
        required: ['name_or_url']
      },
      effect: 'read',
      handler: function (args) {
        return findServer(args.name_or_url).then(function (sv) {
          if (!sv) {
            return { ok: false, found: false, reason: 'No tool by that name or address appears in our test records. It may be listed under a different name, run only on people\'s own computers (so there is no address for us to test), or not be listed here at all.' };
          }
          sv.note = trustNote(sv);
          sv.found = true;
          sv.ok = true;
          return sv;
        });
      }
    },
    {
      name: 'recommend_tools_for_job',
      description: 'Recommend a short list of Working tools for a job the visitor describes, each with a plain reason. ' +
        'Call this when the visitor asks what they should use, or describes a job rather than a topic. Reasons must come from the returned data, never invented.',
      parameters: {
        type: 'object',
        properties: {
          job: { type: 'string', description: 'The job in plain words, e.g. "take screenshots of websites for my reports".' },
          limit: { type: 'integer', description: 'How many recommendations (default 4, max 6).' }
        },
        required: ['job']
      },
      effect: 'read',
      handler: function (args) {
        return searchWorking(args.job, Math.min(args.limit || 4, 6)).then(function (hits) {
          hits.forEach(function (sv) {
            var why = 'Working in our live test · category: ' + sv.category;
            if (sv.tool_count > 0) why += ' · ' + sv.tool_count + ' things it can do';
            why += ' · tested ' + String(sv.checked_at || '').slice(0, 10);
            if (sv.latency_ms) why += ' · answered in about ' + sv.latency_ms + ' ms';
            sv.why = why;
          });
          return { ok: true, count: hits.length, recommendations: hits };
        });
      }
    },
    {
      name: 'get_registry_stats',
      description: 'Get the site\'s own totals: how many tools are listed, how many were tested, how many are working / need sign-in / not working, and when the last test ran. Call this when the visitor asks about the size or freshness of the directory.',
      parameters: { type: 'object', properties: {} },
      effect: 'read',
      handler: function () {
        return Index.loadStats().then(function (s) { return { ok: true, stats: s }; });
      }
    },
    {
      name: 'find_working_agents',
      description: 'Search the AI agents this site has live-tested and found Working (real A2A agents from public registries — the site fetched each agent\'s card and placed a real call to it). ' +
        'Call this when a task step needs an outside AI agent to PERFORM work (research, writing, image or video generation, data work), or when the visitor asks for an agent that can do something. ' +
        'Only Working agents are returned. Agents that need sign-in are never returned here and must never be given work.',
      parameters: {
        type: 'object',
        properties: {
          query: { type: 'string', description: 'The capability or task in plain words, e.g. "generate images" or "research a topic".' },
          limit: { type: 'integer', description: 'How many results to return (default 6, max 10).' }
        },
        required: ['query']
      },
      effect: 'read',
      handler: function (args) {
        return searchAgents(args.query, Math.min(args.limit || 6, 10)).then(function (hits) {
          return { ok: true, count: hits.length, results: hits };
        });
      }
    },
    {
      name: 'run_agent_task',
      description: 'Hand a real task to ONE AI agent from the tested Working list and bring back what it actually returns. ' +
        'The visitor is asked for permission on a consent card before anything is sent; the agent receives only the task text — never the visitor\'s model key, history, or any private context. ' +
        'Use find_working_agents first and pass the agent\'s exact name or package from its results. Set expect to "image" or "video" when the step must produce media: the step is then verified only if the agent returns a real media artifact — text alone does not verify a media step. ' +
        'Report the result exactly as returned: if ok is false or verified is false, say so plainly and label the work partial. Never invent a result, a file, or a link this action did not return.',
      parameters: {
        type: 'object',
        properties: {
          agent: { type: 'string', description: 'The agent\'s exact name or package, from find_working_agents results.' },
          task: { type: 'string', description: 'The complete task text to send to the agent, self-contained — the agent cannot see this conversation.' },
          expect: { type: 'string', description: 'What the step must produce: "any" (default), "text", "image", or "video".' }
        },
        required: ['agent', 'task']
      },
      effect: 'write',
      handler: function (args) {
        return resolveAgent(args.agent).then(function (a) {
          if (!a) {
            return { ok: false, found: false, error: 'No tested Working agent matches "' + args.agent + '". Work is only handed to agents from the find_working_agents list — call that first and use an exact name or package from its results.' };
          }
          if (!window.AgentA2A) {
            return { ok: false, error: 'The A2A adapter is not loaded on this page, so no agent can be called from here.' };
          }
          return window.AgentA2A.sendTask({ cardUrl: a.card_url, taskText: args.task, agentName: a.name }).then(function (res) {
            var artifacts = (res.artifacts || []).map(function (x) {
              return { kind: x.kind, url: x.url || '', mime: x.mime || '', name: x.name || '' };
            });
            var expect = String(args.expect || 'any').toLowerCase();
            var verified = false, vnote = '';
            if (res.ok && res.needsAuth) {
              vnote = 'NOT verified: the agent asked for a key or sign-in before doing the work — its reply is a gate message, not a result.';
            } else if (res.ok) {
              if (expect === 'image' || expect === 'video') {
                verified = artifacts.some(function (x) { return x.kind === expect && !!x.url; });
                vnote = verified
                  ? 'Verified: the agent returned a real ' + expect + ' artifact (the link is in artifacts).'
                  : 'NOT verified: the agent answered, but returned no ' + expect + ' artifact — a media step is never verified by text alone.';
              } else {
                verified = !!((res.text && res.text.trim()) || artifacts.length);
                vnote = verified
                  ? 'Verified: the agent returned a result.'
                  : 'NOT verified: the agent answered with nothing usable.';
              }
              var usable = artifacts.filter(function (x) { return !!x.url; });
              if (usable.length) {
                window.__taskArtifacts = window.__taskArtifacts || [];
                usable.forEach(function (x) {
                  window.__taskArtifacts.push({ kind: x.kind, url: x.url, name: x.name, agent: a.name });
                });
              }
            }
            return {
              ok: !!res.ok, verified: verified, verification: vnote,
              agent: { name: a.name, package: a.package, page: a.page, endpoint: a.endpoint },
              latency_ms: res.latencyMs || null, state: res.state || null,
              text: String(res.text || '').slice(0, 6000),
              artifacts: artifacts,
              needs_auth: !!res.needsAuth,
              error: res.error || null
            };
          });
        });
      }
    }
  ];

  window.AgentTrustSiteActions = ACTIONS;
  window.AgentTrustIndex = Index;
})();
