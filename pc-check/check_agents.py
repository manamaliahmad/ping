#!/usr/bin/env python3
"""AGENT CHECK (runs on a local PC, a local check folder deep-test every
discovered AI agent / agentic site from agents_input.json.

Per record, in order:
  (a) discovery document: GET the record's manifest_url (and, for
      a2a/mcp records, the standard .well-known location under
      source_url as a fallback). Record HTTP status + latency, and
      whether the document parses as that standard's card/manifest.
  (b) live call: one REAL minimal call to the agent endpoint taken
      from the fetched document (or the registry-embedded card):
        - MCP  -> JSON-RPC initialize
        - A2A  -> JSON-RPC message/send with a one-word "ping"
                  (falls back to SendMessage on method-not-found)
      No credentials are ever sent.
  (c) verdict, with evidence + UTC timestamp:
        working    - the live call answered in protocol
        needs-auth - a stage demanded credentials (401/403 / auth
                     error), or the card declares sign-in and offers
                     no callable endpoint
        card-only  - the discovery document loads and parses, but no
                     live call is possible (no endpoint published)
        not-working- document and/or endpoint failed (see error kind)

Discipline (same as the MCP checker): concurrency 10, progress to
the LOG file only, results saved incrementally every 100 to
agent_checks.json (atomic replace), timeouts get ONE requeue pass
at the end. Stdlib only — no third-party imports.
"""
import concurrent.futures as cf
import json, os, ssl, sys, time
import urllib.request, urllib.error, urllib.parse
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
IN = os.path.join(HERE, "agents_input.json")
OUT = os.path.join(HERE, "agent_checks.json")
LOG = os.path.join(HERE, "check_agents.log")
WORKERS = 10
DOC_TIMEOUT = 15
CALL_TIMEOUT = 20
SAVE_EVERY = 100
UA = {"User-Agent": "arexora-agentcheck/1.0"}
CTX = ssl.create_default_context()

RESULTS = {}
DONE = 0
T0 = time.time()


def log(msg):
    line = (f"[{datetime.now(timezone.utc).isoformat(timespec='seconds')}] "
            f"{msg}")
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def save():
    tmp = OUT + ".tmp"
    by = {}
    for r in RESULTS.values():
        by[r["verdict"]] = by.get(r["verdict"], 0) + 1
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"generated_at": datetime.now(timezone.utc).isoformat(),
                   "tested": len(RESULTS), "by_verdict": by,
                   "results": list(RESULTS.values())}, f)
    os.replace(tmp, OUT)


def http(method, url, body=None, headers=None, timeout=DOC_TIMEOUT):
    """Return (status, text, ms, errkind). status None on transport error."""
    h = dict(UA)
    if headers:
        h.update(headers)
    # Some registered URLs contain spaces/control characters; quote
    # them instead of dying with ValueError.
    url = urllib.parse.quote(
        url, safe=":/?#[]@!$&'()*+,;=-%._~")
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    t = time.time()
    try:
        req = urllib.request.Request(url, data=data, headers=h,
                                     method=method)
    except ValueError:
        # Not a URL at all (no scheme / bare path) — evidence.
        return None, "", 0, "invalid-url"
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            text = r.read(2_000_000).decode("utf-8", "replace")
            return r.status, text, int((time.time() - t) * 1000), None
    except urllib.error.HTTPError as e:
        try:
            text = e.read(200_000).decode("utf-8", "replace")
        except Exception:
            text = ""
        return e.code, text, int((time.time() - t) * 1000), None
    except ValueError:
        # The published address is not a URL at all (no scheme, or a
        # bare relative path) — that is evidence, not a checker bug.
        return None, "", int((time.time() - t) * 1000), "invalid-url"
    except Exception as e:
        ms = int((time.time() - t) * 1000)
        name = type(e).__name__
        msg = str(e).lower()
        if isinstance(e, TimeoutError) or "timed out" in msg:
            kind = "timeout"
        elif "name or service not known" in msg or "getaddrinfo" in msg \
                or "nodename" in msg:
            kind = "dns"
        elif "certificate" in msg or "ssl" in msg:
            kind = "tls"
        elif "refused" in msg:
            kind = "conn-refused"
        else:
            kind = f"error-{name}"
        return None, "", ms, kind


def parse_doc(text):
    """Return (kind, endpoint, auth_declared, note) from a doc body."""
    try:
        doc = json.loads(text)
    except Exception:
        # SSE-style or JSON embedded in text: try first {...} block
        i, j = text.find("{"), text.rfind("}")
        if i < 0 or j <= i:
            return "none", None, False, "not-json"
        try:
            doc = json.loads(text[i:j + 1])
        except Exception:
            return "none", None, False, "not-json"
    if not isinstance(doc, dict):
        return "none", None, False, "not-json"
    # A2A agent card
    si = doc.get("supportedInterfaces")
    if isinstance(si, list) and si and isinstance(si[0], dict) \
            and si[0].get("url"):
        auth = bool(doc.get("securitySchemes"))
        return "a2a-card", si[0]["url"], auth, doc.get("name") or ""
    if doc.get("url") and (doc.get("skills") is not None
                           or doc.get("capabilities") is not None):
        auth = bool(doc.get("securitySchemes"))
        return "a2a-card", doc["url"], auth, doc.get("name") or ""
    # MCP manifest (mcp.json / server card)
    tr = doc.get("transport")
    if isinstance(tr, dict) and tr.get("url"):
        a = doc.get("authentication")
        return "mcp-manifest", tr["url"], bool(a and a != "none"), ""
    si2 = doc.get("serverInfo")
    if isinstance(si2, dict):
        return "mcp-manifest", None, False, si2.get("name") or ""
    if doc.get("endpoint"):
        return "json-other", doc["endpoint"], False, ""
    return "json-other", None, False, ""


def rpc_parse(text):
    """Extract a JSON-RPC object from a plain or SSE response body."""
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            try:
                obj = json.loads(line[5:].strip())
                if isinstance(obj, dict) and ("result" in obj
                                              or "error" in obj):
                    return obj
            except Exception:
                continue
    return None


AUTH_WORDS = ("auth", "unauthorized", "api key", "api-key", "token",
              "credential", "sign-in", "sign in", "login")


def call_mcp(url):
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26",
                       "capabilities": {},
                       "clientInfo": {"name": "arexora-agentcheck",
                                      "version": "1.0"}}}
    st, text, ms, err = http("POST", url, body,
                             {"Accept": "application/json, text/event-stream"},
                             CALL_TIMEOUT)
    if err:
        return st, ms, err, ""
    if st in (401, 403):
        return st, ms, "auth", f"http-{st}"
    obj = rpc_parse(text)
    if obj and "result" in obj:
        res = obj["result"] if isinstance(obj["result"], dict) else {}
        si = res.get("serverInfo") or {}
        return st, ms, "result", (si.get("name")
                                  or res.get("protocolVersion") or "ok")
    if obj and "error" in obj:
        e = obj["error"] if isinstance(obj["error"], dict) else {}
        msg = str(e.get("message", "")).lower()
        if any(w in msg for w in AUTH_WORDS):
            return st, ms, "auth", msg[:120]
        return st, ms, "rpc-error", msg[:120]
    if st and 200 <= st < 300:
        return st, ms, "garbage", text[:80].replace("\n", " ")
    return st, ms, f"http-{st}", ""


def call_a2a(url):
    def payload(method):
        return {"jsonrpc": "2.0", "id": "agentcheck-1", "method": method,
                "params": {"message": {
                    "messageId": "agentcheck-ping-1", "role": "user",
                    "parts": [{"type": "text", "text": "ping"}]}}}
    st, text, ms, err = http("POST", url, payload("message/send"),
                             {"Accept": "application/json"}, CALL_TIMEOUT)
    if err:
        return st, ms, err, ""
    if st in (401, 403):
        return st, ms, "auth", f"http-{st}"
    obj = rpc_parse(text)
    _e0 = obj.get("error") if obj else None
    if isinstance(_e0, dict) and _e0.get("code") == -32601:
        st, text, ms, err = http("POST", url, payload("SendMessage"),
                                 {"Accept": "application/json"}, CALL_TIMEOUT)
        if err:
            return st, ms, err, ""
        if st in (401, 403):
            return st, ms, "auth", f"http-{st}"
        obj = rpc_parse(text)
    if obj and "result" in obj:
        res = obj["result"]
        kind = res.get("kind") if isinstance(res, dict) else None
        return st, ms, "result", kind or "ok"
    if obj and "error" in obj:
        e = obj["error"] if isinstance(obj["error"], dict) else {}
        msg = str(e.get("message", "")).lower()
        code = e.get("code")
        if any(w in msg for w in AUTH_WORDS):
            return st, ms, "auth", msg[:120]
        if isinstance(code, int) and -32099 <= code <= -32001:
            # A2A-specific error range: the agent itself answered.
            return st, ms, "result", f"agent-error {code}: {msg[:80]}"
        return st, ms, "rpc-error", f"{code}: {msg[:100]}"
    if st and 200 <= st < 300:
        return st, ms, "garbage", text[:80].replace("\n", " ")
    return st, ms, f"http-{st}", ""


def check(rec):
    out = {"package": rec["package"], "verdict": None,
           "doc_url": None, "doc_status": None, "doc_ms": None,
           "doc_kind": None, "doc_error": None,
           "endpoint_tested": None, "call_status": None,
           "call_ms": None, "call_kind": None, "call_detail": None,
           "error": None,
           "checked_at": datetime.now(timezone.utc).isoformat()}
    # (a) discovery document
    candidates = []
    if rec.get("manifest_url"):
        candidates.append(rec["manifest_url"])
    src = (rec.get("source_url") or "").rstrip("/")
    if src and rec.get("standard") == "a2a":
        candidates.append(src + "/.well-known/agent-card.json")
    elif src and rec.get("standard") == "mcp":
        candidates.append(src + "/.well-known/mcp.json")
    doc_kind, doc_ep, doc_auth = "none", None, False
    seen = set()
    for u in candidates:
        if u in seen:
            continue
        seen.add(u)
        st, text, ms, err = http("GET", u, timeout=DOC_TIMEOUT)
        out["doc_url"], out["doc_status"] = u, st
        out["doc_ms"] = ms
        if err:
            out["doc_error"] = err
            continue
        if st in (401, 403):
            out["doc_error"] = "auth"
            doc_kind = "auth"
            break
        if st == 200:
            doc_kind, doc_ep, doc_auth, _n = parse_doc(text)
            out["doc_kind"] = doc_kind
            if doc_kind != "none":
                break
            out["doc_error"] = "not-json"
        else:
            out["doc_error"] = f"http-{st}"
    if out["doc_kind"] is None:
        out["doc_kind"] = doc_kind
    endpoint = doc_ep or rec.get("endpoint")
    # (b) live call
    call_kind = None
    if endpoint:
        out["endpoint_tested"] = endpoint
        proto = doc_kind
        if proto not in ("a2a-card", "mcp-manifest"):
            proto = {"a2a": "a2a-card", "mcp": "mcp-manifest"}.get(
                rec.get("standard"), "a2a-card")
        if proto == "mcp-manifest":
            st, ms, kind, detail = call_mcp(endpoint)
        else:
            st, ms, kind, detail = call_a2a(endpoint)
        out["call_status"], out["call_ms"] = st, ms
        out["call_kind"], out["call_detail"] = kind, detail
        call_kind = kind
    # (c) verdict
    if call_kind == "result":
        out["verdict"] = "working"
    elif call_kind == "auth" or out["doc_error"] == "auth":
        out["verdict"] = "needs-auth"
    elif endpoint and call_kind:
        out["verdict"] = "not-working"
        out["error"] = call_kind
    elif out["doc_kind"] in ("a2a-card", "mcp-manifest", "json-other"):
        if doc_auth:
            out["verdict"] = "needs-auth"
            out["error"] = "card declares sign-in; no public endpoint"
        else:
            out["verdict"] = "card-only"
            out["error"] = "no endpoint published in discovery document"
    elif doc_auth:
        out["verdict"] = "needs-auth"
    else:
        out["verdict"] = "not-working"
        out["error"] = out["doc_error"] or "no discovery document"
    return out


def run(records, tag):
    global DONE
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(check, r): r for r in records}
        for fut in cf.as_completed(futs):
            rec = futs[fut]
            try:
                RESULTS[rec["package"]] = fut.result()
            except Exception as e:
                RESULTS[rec["package"]] = {
                    "package": rec["package"], "verdict": "not-working",
                    "error": f"checker-{type(e).__name__}: {e}"[:160],
                    "checked_at": datetime.now(timezone.utc).isoformat()}
            DONE += 1
            if DONE % 100 == 0:
                by = {}
                for r in RESULTS.values():
                    by[r["verdict"]] = by.get(r["verdict"], 0) + 1
                log(f"{tag} {DONE} done {by} {time.time()-T0:.0f}s")
                save()


def main():
    records = json.load(open(IN, encoding="utf-8"))
    log(f"START agent check: {len(records)} records, workers={WORKERS}")
    if os.path.exists(OUT):
        prev = json.load(open(OUT, encoding="utf-8"))
        for r in prev.get("results", []):
            RESULTS[r["package"]] = r
        log(f"resume: {len(RESULTS)} already checked")
    todo = [r for r in records if r["package"] not in RESULTS]
    run(todo, "main")
    save()
    # one requeue pass for timeouts (transient-stall insurance)
    retry = [r for r in records
             if RESULTS.get(r["package"], {}).get("call_kind") == "timeout"
             or RESULTS.get(r["package"], {}).get("doc_error") == "timeout"]
    if retry:
        log(f"requeue: {len(retry)} timeouts")
        for r in retry:
            RESULTS.pop(r["package"], None)
        run(retry, "requeue")
        save()
    by = {}
    for r in RESULTS.values():
        by[r["verdict"]] = by.get(r["verdict"], 0) + 1
    log(f"DONE tested={len(RESULTS)} {by} elapsed={time.time()-T0:.0f}s")


if __name__ == "__main__":
    main()
