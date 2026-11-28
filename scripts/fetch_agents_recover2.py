#!/usr/bin/env python3
"""Recovery pass 2: for sitemap IDs still missing, find the exact
"packageName":"<id>" pair in the page's RSC blob and walk back over
enclosing '{' positions (nearest first, up to 4000 chars) until a
JSON object decodes whose top-level packageName is the ID. Identity
is double-checked against the page og:title. Merges into
data/agents_discovered.json.
"""
import asyncio, json, os, re, sys

import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_agents import rsc_blob, decode_at, make_client, PAGE, log

ROOT = os.environ.get("PING_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = f"{ROOT}/data/agents_discovered.json"
CKPT = f"{ROOT}/data/.agents_fetch_ckpt.json"


def extract2(html, pid):
    blob = rsc_blob(html)
    needle = f'"packageName":"{pid}"'
    k = blob.find(needle)
    if k < 0:
        return None
    agent = None
    lo = max(0, k - 4000)
    starts = [m.start() for m in re.finditer(r'\{', blob[lo:k])]
    for s in reversed(starts):
        obj = decode_at(blob, lo + s)
        if isinstance(obj, dict) and obj.get('packageName') == pid:
            agent = obj
            break
    if not agent:
        return None
    m = re.search(r'property="og:title" content="([^"]+)"', html)
    title = m.group(1).split("|")[0].strip() if m else ""
    disp = (agent.get('displayName') or "").strip()
    if title and disp and title.lower() != disp.lower():
        return None
    card = None
    for marker in ('{"serverInfo"', '{"name":"'):
        start = 0
        while True:
            kk = blob.find(marker, start)
            if kk < 0:
                break
            obj = decode_at(blob, kk)
            if isinstance(obj, dict) and (
                    'serverInfo' in obj or 'supportedInterfaces' in obj
                    or ('skills' in obj and ('url' in obj
                                             or 'endpoint' in obj))):
                card = obj
                break
            start = kk + 1
        if card:
            break
    endpoint, auth, tools = None, None, []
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
        "package": pid,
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


async def main():
    ck = json.load(open(CKPT))
    records = json.load(open(OUT))
    have = {r["package"] for r in records}
    todo = [pid for pid in ck["errors"] if pid not in have]
    log(f"recovery2 candidates: {len(todo)}")
    recovered, failed = [], []
    sem = asyncio.Semaphore(10)

    async def one(client, pid):
        async with sem:
            for t in range(3):
                try:
                    r = await client.get(PAGE.format(id=pid))
                    if r.status_code == 200:
                        return pid, extract2(r.text, pid)
                except Exception:
                    pass
                await asyncio.sleep(1.5 * (t + 1))
            return pid, None

    async with make_client() as client:
        for coro in asyncio.as_completed(
                [one(client, pid) for pid in todo]):
            pid, rec = await coro
            (recovered if rec else failed).append(rec or pid)
    records.extend(recovered)
    json.dump(records, open(OUT, "w"), indent=1)
    log(f"recovered2={len(recovered)} still-missing={len(failed)} "
        f"total-records={len(records)}")
    for pid in failed:
        log(f"  missing {pid}")


if __name__ == "__main__":
    asyncio.run(main())
