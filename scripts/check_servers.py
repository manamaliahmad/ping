#!/usr/bin/env python3
"""Live-check each remote MCP server: JSON-RPC initialize, then tools/list."""
import asyncio, hashlib, json, os, statistics, time
from datetime import datetime, timezone

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IN = os.path.join(ROOT, "data", "servers.json")
OUT = os.path.join(ROOT, "data", "checks.json")
TIMEOUT = 10.0
CONCURRENCY = 10

HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "User-Agent": "agenttrust-checker/1.0",
}

def parse_body(text):
    """Return parsed JSON from a plain-JSON or SSE (data: lines) body."""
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
            payload = line[5:].strip()
            try:
                return json.loads(payload)
            except Exception:
                continue
    return None

async def check_one(client, srv, sem):
    url = srv["remotes"][0]
    rec = {
        "name": srv["name"],
        "remote_url": url,
        "status": "unreachable",
        "latency_ms": None,
        "http_status": None,
        "tool_count": None,
        "tools": [],
        "tools_hash": None,
        "error": None,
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
                    "clientInfo": {"name": "agenttrust-checker", "version": "1.0"},
                },
            })
            rec["latency_ms"] = round((time.perf_counter() - t0) * 1000)
            rec["http_status"] = r.status_code
            if r.status_code in (401, 403):
                rec["status"] = "needs-auth"
                rec["error"] = f"HTTP {r.status_code}"
                return rec
            if r.status_code >= 400:
                rec["error"] = f"HTTP {r.status_code}"
                return rec
            body = parse_body(r.text)
            if not body or "result" not in body:
                err = (body or {}).get("error") if isinstance(body, dict) else None
                rec["error"] = f"no initialize result" + (f": {err}" if err else "")
                return rec
            rec["status"] = "working"
            sinfo = (body.get("result") or {}).get("serverInfo") or {}
            rec["server_name"] = sinfo.get("name")
            rec["server_version"] = sinfo.get("version")
            session = r.headers.get("mcp-session-id")
            # notifications/initialized + tools/list (best effort)
            try:
                h2 = dict(HEADERS)
                if session:
                    h2["Mcp-Session-Id"] = session
                await client.post(url, headers=h2, json={
                    "jsonrpc": "2.0", "method": "notifications/initialized"})
                r2 = await client.post(url, headers=h2, json={
                    "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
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
            return rec
        except httpx.TimeoutException:
            rec["error"] = "timeout"
            return rec
        except Exception as e:
            rec["error"] = f"{type(e).__name__}: {e}"[:200]
            return rec

async def main():
    data = json.load(open(IN))
    servers = data["servers"]
    sem = asyncio.Semaphore(CONCURRENCY)
    proxy = os.environ.get("https_proxy") or os.environ.get("http_proxy")
    verify = os.environ.get("SSL_CERT_FILE") or True
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True,
                                 proxy=proxy, trust_env=False,
                                 verify=verify) as client:
        results = await asyncio.gather(
            *[check_one(client, s, sem) for s in servers])
    by_status = {}
    for r in results:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    lats = [r["latency_ms"] for r in results if r["latency_ms"] is not None]
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "checked": len(results),
        "by_status": by_status,
        "median_latency_ms": round(statistics.median(lats)) if lats else None,
        "results": results,
    }
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print("checked:", len(results), "| by_status:", by_status,
          "| median_latency_ms:", out["median_latency_ms"])

if __name__ == "__main__":
    asyncio.run(main())
