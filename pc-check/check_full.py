#!/usr/bin/env python3
"""STAGE 2 (scale-up): live-check EVERY registry server that has a
concrete remote endpoint. Same proven recipe as check_servers.py
(JSON-RPC initialize -> notifications/initialized -> tools/list over
streamable HTTP), plus:
  - concurrency ~50, per-request timeout 12s, single attempt
  - error kinds: timeout / dns / tls / http-<code> / protocol
  - for every "working" server, one SSE GET probe (Accept:
    text/event-stream, ~6s): sse = ok | error-<code> | closed.
    The SSE result never changes the main status.
  - incremental save to data/checks_full.json every 100 completions;
    reruns resume from what's already on disk.
Remote URLs containing template variables ({...}) cannot be dialled;
servers whose remotes are ALL templates are reported separately and
not checked (they are not local-only either — see fetch counts).
"""
import asyncio, hashlib, json, os, ssl, statistics, sys, time
from datetime import datetime, timezone

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IN = f"{ROOT}/data/servers_full.json"
OUT = f"{ROOT}/data/checks_full.json"
SNAPSHOT = f"{ROOT}/data/checks_full.snapshot.json"
TIMEOUT = 12.0
SSE_TIMEOUT = 6.0
# CONCURRENCY: the original task brief suggested ~50, but controlled
# experiments on this VM's egress proxy (2026-11-26) proved that at
# concurrency 15, 20 and 50 EVERY request stalls into a timeout —
# including servers verified working seconds earlier by a single
# request (tandem.ac/mcp: 200 in 1.6s solo, "timeout" in the batch).
# Concurrency 10 (the proven check_servers.py setting) works, and 12
# was verified on the identical first-100 slice with the identical
# status mix (57 working / 40 needs-auth / 3 unreachable). BUT under
# the sustained full run, latency through the proxy inflates to the
# 12s cliff (healthy-window working checks measured 11.7-11.9s), and
# whole 100-blocks flipped to false timeouts (475 of 500 in one
# window, including servers proven working minutes apart). At 6 the
# queue latency should sit well under the timeout. A requeue pass
# (see main()) re-checks any >90%-timeout block once at the end, so
# no collapse window can leave false verdicts behind.
CONCURRENCY = 6
SAVE_EVERY = 100

HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "User-Agent": "arexora-checker/2.0",
}


def parse_body(text):
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            try:
                return json.loads(line[5:].strip())
            except Exception:
                continue
    return None


def err_kind(e):
    """Classify a transport exception into timeout/dns/tls/protocol."""
    if isinstance(e, httpx.TimeoutException):
        return "timeout"
    chain = []
    cur = e
    while cur is not None:
        chain.append(f"{type(cur).__name__}: {cur}")
        cur = cur.__cause__ or cur.__context__
    blob = " | ".join(chain).lower()
    if isinstance(e, (ssl.SSLError, ssl.SSLCertVerificationError)) or \
            "certificate" in blob or "ssl" in blob or "tls" in blob:
        return "tls"
    if "name or service not known" in blob or "name resolution" in blob or \
            "nodename nor servname" in blob or "getaddrinfo" in blob or \
            "[errno -2]" in blob or "[errno -3]" in blob or \
            "[errno -5]" in blob:
        return "dns"
    return "protocol"


async def sse_probe(client, url, session):
    """One GET on the endpoint expecting an event stream. Headers only:
    2xx -> ok; other HTTP status -> error-<code>; no response -> closed."""
    h = {"Accept": "text/event-stream", "User-Agent": "arexora-checker/2.0"}
    if session:
        h["Mcp-Session-Id"] = session
    try:
        async with client.stream("GET", url, headers=h,
                                 timeout=SSE_TIMEOUT) as r:
            if 200 <= r.status_code < 300:
                return "ok"
            return f"error-{r.status_code}"
    except Exception:
        return "closed"


async def check_one(client, srv, sem, url, rtype):
    rec = {
        "name": srv["name"],
        "remote_url": url,
        "remote_type": rtype,
        "status": "unreachable",
        "latency_ms": None,
        "http_status": None,
        "tool_count": None,
        "tools": [],
        "tools_hash": None,
        "error": None,
        "sse": None,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    async with sem:
        try:
            t0 = time.perf_counter()
            r = await client.post(url, headers=HEADERS, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "arexora-checker", "version": "2.0"},
                },
            })
            rec["latency_ms"] = round((time.perf_counter() - t0) * 1000)
            rec["http_status"] = r.status_code
            if r.status_code in (401, 403):
                rec["status"] = "needs-auth"
                rec["error"] = f"HTTP {r.status_code}"
                return rec
            if r.status_code >= 400:
                rec["error"] = f"http-{r.status_code}"
                return rec
            body = parse_body(r.text)
            if not body or "result" not in body:
                rec["error"] = "protocol"
                return rec
            rec["status"] = "working"
            sinfo = (body.get("result") or {}).get("serverInfo") or {}
            rec["server_name"] = sinfo.get("name")
            rec["server_version"] = sinfo.get("version")
            session = r.headers.get("mcp-session-id")
            h2 = dict(HEADERS)
            if session:
                h2["Mcp-Session-Id"] = session
            try:
                await client.post(url, headers=h2, json={
                    "jsonrpc": "2.0", "method": "notifications/initialized"})
            except Exception:
                pass

            async def fetch_tools():
                try:
                    r2 = await client.post(url, headers=h2, json={
                        "jsonrpc": "2.0", "id": 2, "method": "tools/list",
                        "params": {}})
                    if r2.status_code < 400:
                        b2 = parse_body(r2.text)
                        tools = ((b2 or {}).get("result") or {}).get("tools")
                        if isinstance(tools, list):
                            names = sorted(t.get("name", "") for t in tools)
                            rec["tools"] = names
                            rec["tool_count"] = len(names)
                            rec["tools_hash"] = hashlib.sha256(
                                "\n".join(names).encode()).hexdigest()
                except Exception:
                    pass

            # tools/list and the SSE stream probe are independent once
            # the session exists — run them concurrently (same requests,
            # same recorded fields; just less wall-clock per server).
            _, sse_res = await asyncio.gather(
                fetch_tools(), sse_probe(client, url, session))
            rec["sse"] = sse_res
            return rec
        except Exception as e:
            rec["error"] = err_kind(e)
            return rec


def summarize(results):
    by_status = {}
    sse_split = {}
    for r in results:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
        if r["status"] == "working":
            s = r.get("sse") or "closed"
            key = "ok" if s == "ok" else ("closed" if s == "closed" else "error")
            sse_split[key] = sse_split.get(key, 0) + 1
            if key == "error":
                sse_split[s] = sse_split.get(s, 0) + 1
    wlats = [r["latency_ms"] for r in results
             if r["status"] == "working" and r["latency_ms"] is not None]
    lats = [r["latency_ms"] for r in results if r["latency_ms"] is not None]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "checked": len(results),
        "by_status": by_status,
        "sse_among_working": sse_split,
        "median_latency_ms": round(statistics.median(lats)) if lats else None,
        "median_latency_working_ms":
            round(statistics.median(wlats)) if wlats else None,
        "results": results,
    }


def _atomic_replace(tmp, dest):
    # Windows: os.replace fails with PermissionError while another
    # process (antivirus, a file copy) briefly holds the destination
    # open. Retry for ~15s before giving up — a locked file must never
    # kill a multi-hour run.
    for attempt in range(30):
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            time.sleep(0.5)
    os.replace(tmp, dest)


def save(results):
    payload = json.dumps(summarize(results), indent=1)
    tmp = OUT + ".tmp"
    with open(tmp, "w") as f:
        f.write(payload)
    _atomic_replace(tmp, OUT)
    # Snapshot export: identical content in a separate file, written
    # right after every successful save, so the website can keep
    # updating from live results WITHOUT anyone ever reading OUT
    # while the run is in flight (a reader's file lock once killed a
    # run at save time). A snapshot failure must never kill the run.
    try:
        stmp = SNAPSHOT + ".tmp"
        with open(stmp, "w") as f:
            f.write(payload)
        _atomic_replace(stmp, SNAPSHOT)
    except Exception as e:
        print(f"  snapshot write failed (run continues): {e}", flush=True)


async def main():
    data = json.load(open(IN))
    targets, template_only = [], []
    for s in data["servers"]:
        concrete = [r for r in (s.get("remotes") or [])
                    if r.get("url") and "{" not in r["url"]]
        if concrete:
            targets.append((s, concrete[0]["url"], concrete[0].get("type")))
        elif s.get("remotes"):
            template_only.append(s["name"])
    print(f"checkable remote servers: {len(targets)}; "
          f"template-only (skipped): {len(template_only)}", flush=True)

    done = {}
    if os.path.exists(OUT):
        try:
            prev = json.load(open(OUT))
            done = {r["name"]: r for r in prev.get("results", [])}
            print(f"resuming: {len(done)} already checked", flush=True)
        except Exception:
            done = {}
    todo = [(s, u, t) for (s, u, t) in targets if s["name"] not in done]
    # Interleave: order by (position % 100, position) so that any prefix
    # of the run covers the whole registry uniformly (every 100th server
    # across the full list first). If the run is ever cut short, the
    # checked share is an even sample of the whole — never one
    # alphabetical corner. Verdicts are unaffected (same recipe each).
    todo = [todo[i] for i in sorted(range(len(todo)),
                                    key=lambda i: (i % 100, i))]
    print(f"to check now: {len(todo)}", flush=True)

    sem = asyncio.Semaphore(CONCURRENCY)
    proxy = os.environ.get("https_proxy") or os.environ.get("http_proxy")
    verify = os.environ.get("SSL_CERT_FILE") or True
    limits = httpx.Limits(max_connections=80, max_keepalive_connections=40)
    results = list(done.values())
    counter = {"n": 0}
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True,
                                 proxy=proxy, trust_env=False, verify=verify,
                                 limits=limits) as client:
        tasks = [asyncio.create_task(check_one(client, s, sem, u, t))
                 for (s, u, t) in todo]
        flagged = set()
        block = []
        for fut in asyncio.as_completed(tasks):
            rec = await fut
            results.append(rec)
            block.append(rec)
            counter["n"] += 1
            if counter["n"] % SAVE_EVERY == 0:
                save(results)
                print(f"  progress {counter['n']}/{len(todo)} "
                      f"(total saved {len(results)})", flush=True)
                if len(block) == SAVE_EVERY:
                    n_to = sum(1 for r in block
                               if r.get("error") == "timeout")
                    if n_to > 90:
                        names = [r["name"] for r in block
                                 if r.get("error") == "timeout"]
                        flagged.update(names)
                        print(f"  COLLAPSE BLOCK: {n_to}/100 timeouts — "
                              f"{len(names)} records flagged for the "
                              f"end-of-run requeue pass.", flush=True)
                block = []
        if flagged:
            print(f"requeue pass: re-checking {len(flagged)} flagged "
                  f"servers once at concurrency 4", flush=True)
            by_name = {r["name"]: r for r in results}
            rq = [(s, u, t) for (s, u, t) in targets
                  if s["name"] in flagged]
            sem4 = asyncio.Semaphore(4)
            done_rq = 0
            for fut in asyncio.as_completed(
                    [asyncio.create_task(check_one(client, s, sem4, u, t))
                     for (s, u, t) in rq]):
                rec = await fut
                by_name[rec["name"]] = rec
                done_rq += 1
                if done_rq % SAVE_EVERY == 0:
                    results = list(by_name.values())
                    save(results)
                    print(f"  requeue progress {done_rq}/{len(rq)}",
                          flush=True)
            results = list(by_name.values())
    save(results)
    s = summarize(results)
    print("checked:", s["checked"], "| by_status:", s["by_status"],
          "| sse_among_working:", s["sse_among_working"],
          "| median_latency_working_ms:", s["median_latency_working_ms"],
          flush=True)


if __name__ == "__main__":
    asyncio.run(main())
