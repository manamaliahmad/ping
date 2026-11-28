# Ping

**Every tool. Pinged. Proven.**

Ping is a **verified registry of AI tools** — MCP servers and A2A agents that have not just been *listed*, but actually **connection-tested, one by one, with a real client**. Every verdict on the site comes from a real test run, and every tool page shows how it was tested.

### 🔗 Live: **[ping.arexora.com](https://ping.arexora.com)**

<!-- SCREENSHOT: drop a hero screenshot of the home page here (search + stats strip). Suggested: docs/hero.png -->
<!-- SCREENSHOT: drop a screenshot of one tool's detail page here, showing the verdict + "How we tested it" section. -->
<!-- SCREENSHOT: drop a screenshot/GIF of the agent team chat panel here. -->
<!-- SCREENSHOT: drop a screenshot of the Task Mode consent card here. -->

---

## Why this exists

There are thousands of MCP servers and AI agents out there, and the registries that list them mostly take the maker's word for it. So we tested them ourselves.

The result was not flattering: of the **49,963** remote MCP servers we could actually dial, **only 56.7% answered and worked**. The rest needed sign-in, timed out, errored, or simply weren't there. A directory tells you a tool *exists*. Ping tells you whether it *works* — and shows its work.

## The numbers

From the production test run behind the live site:

### MCP servers — 73,976 listed

| | Count | |
|---|---:|---|
| **Connection-tested** | **49,963** | every remote endpoint we could dial |
| ✅ Working | 28,308 | 56.7% of tested — answered a real MCP handshake |
| 🔑 Needs sign-in | 14,561 | responded, but demands credentials |
| ❌ Not working | 7,094 | timeout / DNS / TLS / HTTP error / protocol failure |
| Local-only | 23,599 | no remote endpoint — listed, honestly marked **not live-tested** |
| Templates | 414 | every endpoint is a `{variable}` template — no single address to dial |

### A2A agents — 2,105 deep-tested

| | Count |
|---|---:|
| ✅ Working | 462 |
| 🔑 Needs sign-in | 80 |
| Card only (document loads, no callable endpoint) | 16 |
| ❌ Not working | 1,547 |

## How testing works

No screenshots of someone else's demo. No maker's self-report. The checker behaves like a real client:

1. **MCP servers** — a real MCP handshake over streamable HTTP: JSON-RPC `initialize` → `notifications/initialized` → `tools/list`, plus an SSE probe for every working server. Verdicts carry the evidence: response time, tool count and names, and a classified error kind (`timeout` / `dns` / `tls` / `http-<code>` / `protocol`) when it fails.
2. **A2A agents** — fetch the agent's discovery document (agent card / manifest), parse it, then place **one real minimal call** (MCP `initialize`, or A2A `message/send` with a one-word "ping"). **No credentials are ever sent.**
3. **Honesty rules, enforced in code:**
   - Local-only tools are labelled *not live-checked* — never given a borrowed verdict.
   - Template endpoints are labelled *not tested yet* — there is no single public address to dial.
   - A "working" verdict always ships with its **test date**. A past verdict is evidence, not a live guarantee.
   - Every tool page has a **"How we tested it"** section describing the exact steps and what actually happened with that tool.
   - Batch results are treated with suspicion: blocks with suspicious timeout rates are re-checked before any verdict is trusted.

## The agent team

Ping is also an **open agentic website**. Four agents work on every page, running entirely in your browser:

| Agent | Job |
|---|---|
| **Trust Desk** | Leads the team — plans your task, delegates, brings the result together |
| **Finder** | Finds the best MCP tools and working agents for the job |
| **Trust Checker** | Live-tests tools and agents before anyone trusts them |
| **Advisor** | Recommends the option that fits you best |

- **Data mode (no key, no account):** the team answers from the site's own test records — find a tool, check a verdict, get a recommendation.
- **BYOK mode:** add *your own* model key (OpenRouter, Groq, or any OpenAI-compatible endpoint). The key lives only in your browser's local storage and is sent only to the provider you chose. **It is never saved by us, never reaches our servers, and is never sent to any agent.**
- **Task Mode:** give the team a job, not just a question. Trust Desk plans it into steps, does what the test records can do, and — for a step that needs an outside AI agent — hands it **only to an agent Ping live-tested and found Working**, **only after you approve it on a consent card**. The real result is verified before it's shown; anything that couldn't be done is labelled **partial**, never faked.

## Features

- **One-click install** — Cursor and VS Code deeplinks generated from the tool's real registry record, plus copy-paste config for every remote and local tool.
- **Honest key placeholders** — for needs-sign-in tools, configs carry `Authorization: Bearer YOUR_API_KEY` and a plain-words note, instead of a config that silently fails.
- **A page for every tool** — what it does, what it can do, who made it, install, FAQ answered only from real data, and the full test story.
- **Submit a tool** — one field on the site. The backend duplicate-checks it against everything known, runs the **real live check**, and lists it with its own verdict — or tells you plainly why not.
- **Counts-only stats** — the site's analytics count events (page views, searches, agent runs) and nothing else: no keys, no prompts, no queries, no IPs, no per-user identifiers. The endpoint's accepted shapes *cannot* carry them.

## Architecture

```
Official MCP Registry ──► fetch ──► live check ──► categorize ──► icons
A2A Registry ───────────► fetch ──► deep test ────────────────────┤
                                                                  ▼
                                              static site generator (Python)
                                                                  │
                          ┌───────────────────────────────────────┴───────────────┐
                          ▼                                                       ▼
              Cloudflare Pages (shell +            Cloudflare Worker ──► R2 (bulk:
              /api/track, /api/stats Functions)    detail pages, icons, data JSON)
```

- **Pipeline** (`scripts/`, `pc-check/`) — Python. Fetch → check → categorize → build. Every stage is crash-safe and resumable; stages never rewrite each other's data.
- **Site generator** (`scripts/build_site_full.py`) — emits the entire static site, including the agentic layer (agent network + manifest, MVP Profile 0.3) on every build.
- **Agentic layer** (`agentic/`) — an original browser runtime that loads and validates the published agent network (fail-closed), runs it in data-only or BYOK mode, and the A2A adapter (`agentic/a2a-adapter.js`) that powers Task Mode with consent-first, bounded, fail-closed agent calls.
- **Submit backend** (`submit-backend/`) — a small Python service: one link in → duplicate check → real live check → listed with a verdict.
- **Front door** (`worker/`) — a Cloudflare Worker that serves the bulk (detail pages, icons, data JSON) from R2 and falls through to Pages for the shell and API functions.

### Repo layout

| Path | What it is |
|---|---|
| `scripts/` | The production pipeline (`*_full.py`) plus the original 150-server versions |
| `pc-check/` | The agent deep-tester and the PC-run variant of the MCP checker |
| `agentic/` | Browser runtime, chat UI, A2A adapter, mascots, counts-only tracking |
| `submit-backend/` | "Submit a tool" service |
| `site-shell/` | The current generated shell pages (home, agents, about…) — included so you can browse the front-end without running the full pipeline; the generator re-emits them on every build |
| `worker/` | The Cloudflare Worker router (R2 bulk + Pages fall-through) |
| `deploy/` | Resumable, MD5-verified bulk uploader for the generated site (R2 via S3 API) |
| `tests/` | Task Mode / A2A adapter tests (Node + jsdom) |

## Run it locally

You'll build a smaller, fresh copy of Ping from the live registries — the code is the same as production; only the dataset is yours.

```bash
git clone https://github.com/manamaliahmad/ping.git
cd ping
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
```

```bash
# 1 — fetch the entire official MCP Registry → data/servers_full.json
python scripts/fetch_full.py

# 2 — live-check every dialable remote → data/checks_full.json
#     (long and resumable — rerunning continues where it stopped)
python scripts/check_full.py

# 3 — categorize → data/categories_full.json
python scripts/categorize_full.py

# 4 — icons (optional; tools without a real icon keep a letter tile)
python scripts/fetch_icons_full.py

# 5 — generate the site → site/
python scripts/build_site_full.py

# 6 — serve it
python3 -m http.server 8002 --directory site
# → http://localhost:8002
```

**Quick smoke run:** the original small-scale pipeline still works for a fast end-to-end taste — `scripts/fetch_servers.py` (first 150 servers) → `scripts/check_servers.py` → `scripts/build_site.py`.

**Agents (optional):** `python scripts/fetch_agents.py` discovers the A2A Registry; prepare its records as `agents_input.json` next to `pc-check/check_agents.py`, run that tester, place the resulting `agent_checks.json` in `data/`, and rebuild (step 5). The build is honest about missing agent data — it simply ships without it.

**Submit backend (optional):**

```bash
python submit-backend/submit_server.py   # http://localhost:8003 — POST /submit, GET /status/<id>
```

> **A note on checking at scale:** keep the checker's concurrency modest (see the long comment at the top of `scripts/check_full.py`). On some networks, high concurrency makes healthy servers look dead — the production run learned this the hard way, which is why suspicious blocks are re-checked before verdicts are trusted.

## What's *not* in this repo

- **The live tested dataset and the generated site.** At production scale that's ~93,000 files / ~2.75 GB of test records and pages. That data is the product's working asset — it's refreshed by re-running the tests, and publishing a stale snapshot would contradict the whole point of Ping. **The code is MIT; run it and make your own data.**
- **Credentials.** There are none in this repo, by design — deployment reads its token and account ID from environment variables (`CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`), and visitor model keys never leave their browser.
- **User data.** There isn't any to publish: the tracking backend stores counts only.

## Submit a tool

Use the one-field form at **[ping.arexora.com/submit](https://ping.arexora.com/submit.html)** — or run the submit backend yourself (above). Either way it gets the same treatment as everything else here: duplicate check, real live test, honest verdict.

## Contributing

Issues and pull requests are welcome. Two house rules:

1. **Never invent a verdict.** If a change affects testing, its output must stay evidence-based — a claim in this project is only as good as the test behind it.
2. **Privacy law is load-bearing.** No change may cause a visitor's key, prompt, or identity to be stored or transmitted anywhere. Counts only.

## License

[MIT](LICENSE) — do almost anything with the code; keep the notice.

---

**Built by Ali Ahmad ([Arexora](https://arexora.com)), Lahore, Pakistan.**
*One builder, ~74,000 tools tested, zero verdicts invented.*
