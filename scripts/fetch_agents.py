#!/usr/bin/env python3
"""DISCOVERY: fetch every agent record from the A2A Registry
(a2a-registry.org) public agent pages.

Enumeration: the registry sitemap (https://www.a2a-registry.org/
sitemap.xml) lists one /agent/<packageName> page per agent. Each page
is server-rendered and embeds the FULL agent record in its React
Server Components payload, including:
  - displayName, description, category, targetAudience
  - protocolStd ("a2a" | "mcp" | ...), manifestUrl, sourceUrl, status
  - the source discovery document itself (agentCardJson /
    sourceAgentCard): an A2A agent card (supportedInterfaces -> live
    endpoint) or an MCP manifest (transport.url -> live endpoint).

This script extracts those records into data/agents_discovered.json.
It fetches LISTS/records only — all live TESTING happens later, on
a local PC (a local check folder never from this VM.

Crash-safe: checkpoint (records + done set) every 200 pages to
data/.agents_fetch_ckpt.json; a rerun resumes. Progress goes to the
log (stdout) — one line per 100 pages.
"""
import asyncio, json, os, re, sys, time
from datetime import datetime, timezone

import httpx

ROOT = os.environ.get("PING_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = f"{ROOT}/data/agents_discovered.json"
CKPT = f"{ROOT}/data/.agents_fetch_ckpt.json"
SITEMAP = "https://www.a2a-registry.org/sitemap.xml"
PAGE = "https://www.a2a-registry.org/agent/{id}"
CONCURRENCY = 10
TIMEOUT = 30.0
HEADERS = {"User-Agent": "arexora-discovery/1.0",
           "Accept": "text/html,application/xhtml+xml"}

DEC = json.JSONDecoder(strict=False)

# VM quirk: the no_proxy env contains "[::1]" entries that crash
# httpx's URL-pattern parser at client construction. Pass the egress
# proxy explicitly and ignore env otherwise.
PROXY = (os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
         or os.environ.get("http_proxy"))


def make_client():
    return httpx.AsyncClient(headers=HEADERS, timeout=TIMEOUT,
                             follow_redirects=True, proxy=PROXY,
                             trust_env=False)


def log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat(timespec='seconds')}] {msg}",
          flush=True)


def rsc_blob(html):
    parts = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', html, re.S)
    out = []
    for p in parts:
        try:
            out.append(json.loads('"' + p + '"'))
        except Exception:
            out.append(p.replace('\\"', '"').replace('\\\\', '\\'))
    return "\n".join(out)


def decode_at(blob, idx):
    try:
        obj, _ = DEC.raw_decode(blob, idx)
        return obj
    except Exception:
        return None


def extract(html, pid):
    blob = rsc_blob(html)
    agent = None
    i = blob.find('"agent":{"id":"')
    if i >= 0:
        agent = decode_at(blob, i + len('"agent":'))
    if not agent or not agent.get('packageName'):
        # Anchor on the page's own id: find an object that carries it.
        start = 0
        while True:
            k = blob.find(f'"{pid}"', start)
            if k < 0:
                break
            j = blob.rfind('{', 0, k)
            obj = decode_at(blob, j) if j >= 0 else None
            if isinstance(obj, dict) and (
                    obj.get('packageName') == pid
                    or 'displayName' in obj or 'manifestUrl' in obj):
                agent = obj
                break
            start = k + 1
    if not agent:
        return None
    card = None
    for marker in ('{"serverInfo"', '{"name":"'):
        start = 0
        while True:
            k = blob.find(marker, start)
            if k < 0:
                break
            obj = decode_at(blob, k)
            if isinstance(obj, dict) and (
                    'serverInfo' in obj or 'supportedInterfaces' in obj
                    or ('skills' in obj and ('url' in obj or 'endpoint' in obj))):
                card = obj
                break
            start = k + 1
        if card:
            break
    endpoint = None
    auth = None
    tools = []
    if isinstance(card, dict):
        tr = card.get('transport') or {}
        if isinstance(tr, dict):
            endpoint = tr.get('url')
        if not endpoint:
            si = card.get('supportedInterfaces') or []
            if si and isinstance(si[0], dict):
                endpoint = si[0].get('url')
        if not endpoint:
            endpoint = card.get('url') or card.get('endpoint')
        auth = card.get('authentication')
        if not auth and card.get('securitySchemes'):
            auth = ",".join(card['securitySchemes'].keys())
        for t in (card.get('tools') or card.get('skills') or []):
            if isinstance(t, str):
                tools.append(t)
            elif isinstance(t, dict) and t.get('name'):
                tools.append(t['name'])
            elif isinstance(t, dict) and t.get('id'):
                tools.append(t['id'])
    return {
        "package": agent.get('packageName') or pid,
        "name": agent.get('displayName'),
        "description": agent.get('description'),
        "category": agent.get('category'),
        "audience": agent.get('targetAudience'),
        "standard": agent.get('protocolStd'),
        "manifest_url": agent.get('manifestUrl'),
        "openapi_url": agent.get('openapiUrl'),
        "source_url": agent.get('sourceUrl'),
        "registry_status": agent.get('status'),
        "verified": agent.get('verification_level'),
        "tags": agent.get('tags') or [],
        "endpoint": endpoint,
        "card_auth": auth,
        "tools": tools,
        "card_ok": card is not None,
        "registry_page": PAGE.format(id=pid),
    }


async def fetch_one(client, sem, pid, tries=3):
    async with sem:
        last = None
        for t in range(tries):
            try:
                r = await client.get(PAGE.format(id=pid))
                if r.status_code == 200:
                    rec = extract(r.text, pid)
                    if rec:
                        return pid, rec, None
                    return pid, None, "no-record"
                last = f"http-{r.status_code}"
            except Exception as e:
                last = type(e).__name__
            await asyncio.sleep(1.5 * (t + 1))
        return pid, None, last


async def main():
    async with make_client() as client:
        r = await client.get(SITEMAP)
        ids = sorted(set(re.findall(
            r'<loc>https://www\.a2a-registry\.org/agent/([^<]+)</loc>',
            r.text)))
    log(f"sitemap agent ids: {len(ids)}")
    done, records, errors = {}, [], {}
    if os.path.exists(CKPT):
        ck = json.load(open(CKPT))
        records = ck["records"]
        errors = ck["errors"]
        done = {rec["package"] for rec in records} | set(errors)
        log(f"resume: {len(done)} already done")
    todo = [i for i in ids if i not in done]
    log(f"todo: {len(todo)}")
    sem = asyncio.Semaphore(CONCURRENCY)
    t0 = time.time()
    async with make_client() as client:
        tasks = [fetch_one(client, sem, pid) for pid in todo]
        n = 0
        for coro in asyncio.as_completed(tasks):
            pid, rec, err = await coro
            if rec:
                records.append(rec)
            else:
                errors[pid] = err or "unknown"
            n += 1
            if n % 100 == 0:
                log(f"{n}/{len(todo)} fetched "
                    f"({len(records)} records, {len(errors)} errors) "
                    f"{time.time()-t0:.0f}s")
            if n % 200 == 0:
                json.dump({"records": records, "errors": errors},
                          open(CKPT, "w"))
    json.dump(records, open(OUT, "w"), indent=1)
    json.dump({"records": records, "errors": errors}, open(CKPT, "w"))
    log(f"DONE records={len(records)} errors={len(errors)} "
        f"elapsed={time.time()-t0:.0f}s -> {OUT}")
    for pid, e in list(errors.items())[:10]:
        log(f"  err {pid}: {e}")


if __name__ == "__main__":
    asyncio.run(main())
