#!/usr/bin/env python3
"""STAGE 1 (scale-up): Fetch the ENTIRE official MCP Registry.

Cursor-paginates until exhausted. Keeps per server: name, title,
description, version, isLatest, websiteUrl, repository, remotes
(type+url), packages (registryType + identifier + version + runtimeHint).
Dedupes to ONE entry per server name (the latest version).
Entries whose official registry status exists and is not "active" are
skipped (same policy as the original 150-fetch) and counted.
Writes data/servers_full.json. servers.json is never touched.

Crash-safe: progress (cursor + deduped set) is checkpointed to
data/.fetch_checkpoint.json every 10 pages; a rerun resumes from it.
The checkpoint is deleted on successful completion.
"""
import json, os, time, urllib.request, urllib.parse

BASE = "https://registry.modelcontextprotocol.io/v0.1/servers"
ROOT = os.environ.get("PING_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = f"{ROOT}/data/servers_full.json"
CKPT = f"{ROOT}/data/.fetch_checkpoint.json"


def get(url, tries=8):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(
                url, headers={"Accept": "application/json",
                              "User-Agent": "arexora-fetch/2.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception as e:
            last = e
            time.sleep(min(3 * (i + 1), 20))
    raise last


def clean_pkg(p):
    return {
        "registryType": p.get("registryType"),
        "identifier": p.get("identifier"),
        "version": p.get("version"),
        "runtimeHint": p.get("runtimeHint"),
    }


by_name = {}
cursor = None
pages = 0
raw = 0
skipped_status = 0
skipped_noname = 0
status_seen = {}
if os.path.exists(CKPT):
    ck = json.load(open(CKPT))
    by_name = ck["by_name"]
    cursor = ck["cursor"]
    pages = ck["pages"]
    raw = ck["raw"]
    skipped_status = ck["skipped_status"]
    skipped_noname = ck["skipped_noname"]
    status_seen = ck["status_seen"]
    print(f"RESUMING from checkpoint: pages={pages} raw={raw} "
          f"unique={len(by_name)}", flush=True)


def checkpoint():
    tmp = CKPT + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"cursor": cursor, "pages": pages, "raw": raw,
                   "skipped_status": skipped_status,
                   "skipped_noname": skipped_noname,
                   "status_seen": status_seen, "by_name": by_name}, f)
    os.replace(tmp, CKPT)


while True:
    q = {"limit": 100}
    if cursor:
        q["cursor"] = cursor
    data = get(BASE + "?" + urllib.parse.urlencode(q))
    pages += 1
    for item in data.get("servers", []):
        raw += 1
        srv = item.get("server", {})
        meta = item.get("_meta", {}).get(
            "io.modelcontextprotocol.registry/official", {})
        st = meta.get("status")
        if st:
            status_seen[st] = status_seen.get(st, 0) + 1
        if st and st != "active":
            skipped_status += 1
            continue
        name = srv.get("name")
        if not name:
            skipped_noname += 1
            continue
        remotes = [{"type": r.get("type"), "url": r.get("url")}
                   for r in (srv.get("remotes") or []) if r.get("url")]
        entry = {
            "name": name,
            "title": srv.get("title"),
            "description": srv.get("description") or "",
            "version": srv.get("version"),
            "repository": (srv.get("repository") or {}).get("url"),
            "websiteUrl": srv.get("websiteUrl"),
            "remotes": remotes,
            "packages": [clean_pkg(p) for p in (srv.get("packages") or [])],
            "isLatest": bool(meta.get("isLatest")),
            "updatedAt": meta.get("updatedAt"),
        }
        prev = by_name.get(name)
        if prev is None:
            by_name[name] = entry
        elif entry["isLatest"] and not prev["isLatest"]:
            by_name[name] = entry
        elif entry["isLatest"] == prev["isLatest"]:
            if (entry.get("updatedAt") or "") > (prev.get("updatedAt") or ""):
                by_name[name] = entry
    cursor = (data.get("metadata") or {}).get("nextCursor")
    if pages % 10 == 0:
        checkpoint()
    if pages % 25 == 0:
        print(f"page {pages}: raw={raw} unique={len(by_name)}", flush=True)
    if not cursor:
        break
    if pages > 5000:
        print("SAFETY STOP: >5000 pages", flush=True)
        break

servers = list(by_name.values())
with_remote = [s for s in servers if s["remotes"]]
local_only = [s for s in servers if not s["remotes"]]
out = {
    "fetched_pages": pages,
    "raw_entries": raw,
    "skipped_nonactive": skipped_status,
    "skipped_noname": skipped_noname,
    "status_seen": status_seen,
    "unique_servers": len(servers),
    "with_remote": len(with_remote),
    "local_only": len(local_only),
    "servers": servers,
}
with open(OUT, "w") as f:
    json.dump(out, f, indent=1)
if os.path.exists(CKPT):
    os.remove(CKPT)
print(f"DONE pages={pages} raw={raw} skipped_status={skipped_status} "
      f"skipped_noname={skipped_noname} unique={len(servers)} "
      f"with_remote={len(with_remote)} local_only={len(local_only)} -> {OUT}")
