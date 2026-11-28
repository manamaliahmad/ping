#!/usr/bin/env python3
"""Arexora "Submit a tool" backend.

One link in -> everything else automatic:
  POST /submit {"url": "..."}  -> {"id": "..."}
  GET  /status/<id>            -> received | checking | listed (+page)
                                  | already-listed (+page) | not-listed (+reason)
  GET  /health                 -> {"ok": true, ...}

The worker processes ONE submission at a time:
  - GitHub link  -> matched against the hub's registry data by repository
    URL (already listed, incl. local tools). Unknown repo -> GitHub API
    metadata; if it looks like an MCP tool with no remote endpoint it is
    listed as a Local tool (same honest handling as registry locals).
  - Direct URL   -> duplicate check against every known remote endpoint,
    then the REAL live check (same protocol as check_full.py:
    initialize -> notifications/initialized -> tools/list -> SSE GET
    probe). Working / needs-auth -> listed with its own check record.
    Anything else -> not listed, with a plain-English reason.

Listed tools are appended to data/submitted.json (servers + checks, in
exactly the shapes the site generator already consumes). The site
generator pulls this file from here at build time (newest updated_at
wins) and merges it — this file is the canonical submitted store.

Abuse guards (cheap): http/https only, no credentials in the URL,
length cap, bounded queue, strictly one check at a time.
"""
import asyncio, hashlib, json, os, re, ssl, threading, time, uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Queue, Full
from urllib.parse import urlparse

import httpx

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
SUBMISSIONS_F = os.path.join(DATA, "submissions.json")
SUBMITTED_F = os.path.join(DATA, "submitted.json")
HUB_F = os.path.join(DATA, "servers_full.json")
SITE_DATA = os.environ.get(
    "AGENTHUB_SITE_DATA",
    os.path.join(os.path.dirname(BASE), "AgentTrust", "servers-data.json"))
PORT = int(os.environ.get("SUBMIT_PORT", "8003"))
TIMEOUT = 12.0
SSE_TIMEOUT = 6.0
MAX_QUEUE = 50

HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "User-Agent": "arexora-checker/2.0",
}

_lock = threading.Lock()
_queue = Queue(maxsize=MAX_QUEUE)


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _atomic_write(path, payload):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
    for _ in range(30):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.5)
    os.replace(tmp, path)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, type(default)) else default
    except Exception:
        return default


# ---------------------------------------------------------------- stores
def load_submissions():
    return load_json(SUBMISSIONS_F, {"submissions": []})


def save_submissions(store):
    _atomic_write(SUBMISSIONS_F, json.dumps(store, indent=1))


def load_submitted():
    d = load_json(SUBMITTED_F, {"servers": [], "checks": []})
    d.setdefault("servers", [])
    d.setdefault("checks", [])
    return d


def save_submitted(store):
    store["updated_at"] = now_iso()
    _atomic_write(SUBMITTED_F, json.dumps(store, indent=1))


def set_submission(sid, **fields):
    with _lock:
        store = load_submissions()
        for s in store["submissions"]:
            if s["id"] == sid:
                s.update(fields)
                break
        save_submissions(store)


# ---------------------------------------------------------------- hub data
HUB = {"servers": [], "by_repo": {}, "by_url": {}, "names": set()}


def norm_repo(u):
    if not u:
        return ""
    u = u.strip().lower()
    u = re.sub(r"\.git$", "", u.rstrip("/"))
    return u


def norm_url(u):
    if not u:
        return ""
    p = urlparse(u.strip())
    out = f"{p.scheme.lower()}://{p.netloc.lower()}{p.path.rstrip('/')}"
    if p.query:
        out += "?" + p.query
    return out


def load_hub():
    d = load_json(HUB_F, {"servers": []})
    HUB["servers"] = d.get("servers", [])
    for s in HUB["servers"]:
        HUB["names"].add((s.get("name") or "").lower())
        r = norm_repo(s.get("repository"))
        if r:
            HUB["by_repo"][r] = s
        for rem in (s.get("remotes") or []):
            u = rem.get("url")
            if u and "{" not in u:
                HUB["by_url"][norm_url(u)] = s
    print(f"hub data: {len(HUB['servers'])} servers, "
          f"{len(HUB['by_url'])} remote urls, {len(HUB['by_repo'])} repos",
          flush=True)


def submitted_indexes():
    store = load_submitted()
    names = {(s.get("name") or "").lower() for s in store["servers"]}
    urls = {}
    repos = {}
    for s in store["servers"]:
        r = norm_repo(s.get("repository"))
        if r:
            repos[r] = s
        for rem in (s.get("remotes") or []):
            if rem.get("url"):
                urls[norm_url(rem["url"])] = s
    return store, names, urls, repos


# ---------------------------------------------------------------- slugs
def slugify(name, used):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "server"
    base, i = s, 2
    while s in used:
        s = f"{base}-{i}"
        i += 1
    used.add(s)
    return s


def site_slug_map():
    d = load_json(SITE_DATA, {"servers": []})
    m = {}
    used = set()
    for s in d.get("servers", []):
        if s.get("name") and s.get("slug"):
            m[s["name"]] = s["slug"]
            used.add(s["slug"])
    return m, used


def page_for(name):
    """Site-relative page path for a listed server name."""
    m, used = site_slug_map()
    if name in m:
        return f"servers/{m[name]}.html"
    store = load_submitted()
    for s in store["servers"]:
        if s.get("name") != name:
            slugify(s["name"], used)
    return f"servers/{slugify(name, used)}.html"


# ------------------------------------------------------- live check (protocol
# replicated faithfully from check_full.py: initialize ->
# notifications/initialized -> tools/list, plus the SSE GET probe)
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
            "[errno -5]" in blob or "getaddrinfo failed" in blob:
        return "dns"
    return "protocol"


async def sse_probe(client, url, session):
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


async def run_check(url, name):
    rec = {
        "name": name, "remote_url": url, "remote_type": "streamable-http",
        "status": "unreachable", "latency_ms": None, "http_status": None,
        "tool_count": None, "tools": [], "tools_hash": None,
        "error": None, "sse": None, "checked_at": now_iso(),
    }
    proxy = os.environ.get("https_proxy") or os.environ.get("http_proxy")
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True,
                                     proxy=proxy, trust_env=False) as client:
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

            _, sse_res = await asyncio.gather(
                fetch_tools(), sse_probe(client, url, session))
            rec["sse"] = sse_res
            return rec
    except Exception as e:
        rec["error"] = err_kind(e)
        return rec


REASONS = {
    "timeout": "The server did not answer in time. It may be switched off, "
               "or the address may be wrong.",
    "dns": "That address could not be found. Check the link for typos.",
    "tls": "The server's security certificate has a problem, so we could "
           "not test it safely.",
    "protocol": "The server answered, but not in the way an MCP tool "
                "answers. That address may not be an MCP tool.",
}


def reason_for(rec):
    err = rec.get("error") or ""
    if err in REASONS:
        return REASONS[err]
    if err.startswith("http-"):
        code = err[5:]
        if code == "404":
            return ("The server answered with 'not found' — that address "
                    "does not look like an MCP tool address.")
        return (f"The server answered with an error (HTTP {code}), "
                "so it could not be listed.")
    return "The server did not answer properly, so it could not be listed."


# ---------------------------------------------------------------- processing
def unique_name(base, taken_lower):
    name = base
    i = 2
    while name.lower() in taken_lower:
        name = f"{base}-{i}"
        i += 1
    taken_lower.add(name.lower())
    return name


def short_from(text, fallback):
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", (text or "").strip().lower())
    s = s.strip("-")
    return s or fallback


def add_listing(server_rec, check_rec=None):
    with _lock:
        store = load_submitted()
        store["servers"].append(server_rec)
        if check_rec is not None:
            store["checks"].append(check_rec)
        save_submitted(store)


def process_github(sid, owner, repo):
    repo_url = f"https://github.com/{owner}/{repo}"
    key = norm_repo(repo_url)
    hit = HUB["by_repo"].get(key)
    if hit:
        set_submission(sid, status="already-listed", name=hit["name"],
                       page=page_for(hit["name"]), finished_at=now_iso())
        return
    store, snames, surls, srepos = submitted_indexes()
    if key in srepos:
        s = srepos[key]
        set_submission(sid, status="already-listed", name=s["name"],
                       page=page_for(s["name"]), finished_at=now_iso())
        return
    # Unknown repo: identify it from GitHub itself.
    try:
        with httpx.Client(timeout=15, follow_redirects=True,
                          trust_env=False) as c:
            r = c.get(f"https://api.github.com/repos/{owner}/{repo}",
                      headers={"User-Agent": "arexora-submit/1.0",
                               "Accept": "application/vnd.github+json"})
        if r.status_code == 404:
            set_submission(sid, status="not-listed", finished_at=now_iso(),
                           reason="We could not find that GitHub project. "
                                  "Check the link for typos.")
            return
        if r.status_code >= 400:
            set_submission(sid, status="not-listed", finished_at=now_iso(),
                           reason="GitHub did not answer, so we could not "
                                  "identify this tool. Please try again "
                                  "later.")
            return
        info = r.json()
    except Exception:
        set_submission(sid, status="not-listed", finished_at=now_iso(),
                       reason="GitHub did not answer, so we could not "
                              "identify this tool. Please try again later.")
        return
    blob = " ".join([
        info.get("name") or "", info.get("description") or "",
        " ".join(info.get("topics") or [])]).lower()
    if "mcp" not in blob and "model context protocol" not in blob:
        set_submission(sid, status="not-listed", finished_at=now_iso(),
                       reason="We could not identify this tool from the "
                              "link — that GitHub project does not look "
                              "like an MCP tool.")
        return
    taken = set(HUB["names"]) | snames
    name = unique_name(f"io.github.{owner}/{repo}", taken)
    server_rec = {
        "name": name, "title": info.get("name"),
        "description": (info.get("description") or "").strip(),
        "version": None, "repository": info.get("html_url") or repo_url,
        "websiteUrl": info.get("homepage") or None,
        "remotes": [], "packages": [], "isLatest": True,
        "updatedAt": now_iso(),
        "_submitted": True, "_submitted_via": "github-local",
    }
    add_listing(server_rec)
    set_submission(sid, status="listed", name=name, page=page_for(name),
                   finished_at=now_iso())


def process_direct(sid, url):
    key = norm_url(url)
    hit = HUB["by_url"].get(key)
    if hit:
        set_submission(sid, status="already-listed", name=hit["name"],
                       page=page_for(hit["name"]), finished_at=now_iso())
        return
    store, snames, surls, srepos = submitted_indexes()
    if key in surls:
        s = surls[key]
        set_submission(sid, status="already-listed", name=s["name"],
                       page=page_for(s["name"]), finished_at=now_iso())
        return
    # Provisional name; final name comes from the server's own answer.
    host = urlparse(url).netloc.lower()
    prov = f"submitted/{short_from(host, 'tool')}"
    rec = asyncio.run(run_check(url, prov))
    if rec["status"] not in ("working", "needs-auth"):
        set_submission(sid, status="not-listed", finished_at=now_iso(),
                       reason=reason_for(rec))
        return
    taken = set(HUB["names"]) | snames
    short = short_from(rec.get("server_name"), short_from(host, "tool"))
    name = unique_name(f"submitted/{short}", taken)
    rec["name"] = name
    sname = rec.get("server_name")
    desc = (f"{sname} — an MCP tool submitted through this site and "
            f"live-tested by us." if sname else
            "An MCP tool submitted through this site and live-tested "
            "by us.")
    server_rec = {
        "name": name, "title": None, "description": desc,
        "version": rec.get("server_version"), "repository": None,
        "websiteUrl": None,
        "remotes": [{"type": "streamable-http", "url": url}],
        "packages": [], "isLatest": True, "updatedAt": now_iso(),
        "_submitted": True, "_submitted_via": "direct-url",
    }
    add_listing(server_rec, rec)
    set_submission(sid, status="listed", name=name, page=page_for(name),
                   finished_at=now_iso())


def process(sid, url):
    set_submission(sid, status="checking")
    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.netloc:
            set_submission(sid, status="not-listed", finished_at=now_iso(),
                           reason="That does not look like a link. Paste "
                                  "the full address, starting with "
                                  "https://")
            return
        if p.username or p.password:
            set_submission(sid, status="not-listed", finished_at=now_iso(),
                           reason="Links with a password inside them are "
                                  "not accepted.")
            return
        host = p.netloc.lower().split("@")[-1]
        if host in ("github.com", "www.github.com"):
            parts = [x for x in p.path.split("/") if x]
            if len(parts) < 2:
                set_submission(sid, status="not-listed",
                               finished_at=now_iso(),
                               reason="That GitHub link does not point to "
                                      "a project. Paste the project's "
                                      "main GitHub page.")
                return
            process_github(sid, parts[0], parts[1])
            return
        process_direct(sid, url)
    except Exception as e:
        set_submission(sid, status="not-listed", finished_at=now_iso(),
                       reason="Something went wrong while checking this "
                              "tool. Please try again.")
        print(f"submission {sid} failed: {e!r}", flush=True)


def worker():
    while True:
        sid, url = _queue.get()
        try:
            process(sid, url)
        finally:
            _queue.task_done()


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send(204, {})

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"ok": True, "queued": _queue.qsize()})
            return
        if self.path.startswith("/status/"):
            sid = self.path[len("/status/"):].split("?")[0]
            store = load_submissions()
            for s in store["submissions"]:
                if s["id"] == sid:
                    out = {"id": sid, "status": s["status"]}
                    for k in ("name", "page", "reason"):
                        if s.get(k):
                            out[k] = s[k]
                    self._send(200, out)
                    return
            self._send(404, {"error": "unknown submission id"})
            return
        if self.path == "/":
            self._send(200, {"service": "arexora-submit",
                             "endpoints": ["POST /submit", "GET /status/<id>",
                                           "GET /health"]})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/submit":
            self._send(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length <= 0 or length > 8192:
            self._send(400, {"error": "bad request"})
            return
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            url = (body.get("url") or "").strip().strip("'\"").strip()
        except Exception:
            self._send(400, {"error": "bad request"})
            return
        if not url or len(url) > 2048:
            self._send(400, {"error": "missing url"})
            return
        sid = uuid.uuid4().hex[:12]
        with _lock:
            store = load_submissions()
            store["submissions"].append({
                "id": sid, "url": url, "received_at": now_iso(),
                "status": "received"})
            save_submissions(store)
        try:
            _queue.put_nowait((sid, url))
        except Full:
            set_submission(sid, status="not-listed", finished_at=now_iso(),
                           reason="We are very busy right now. Please "
                                  "try again in a little while.")
        self._send(200, {"id": sid})


def main():
    os.makedirs(DATA, exist_ok=True)
    load_hub()
    threading.Thread(target=worker, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"arexora-submit listening on 0.0.0.0:{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
