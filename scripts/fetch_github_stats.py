#!/usr/bin/env python3
"""Bounded GitHub repo-stats enrichment for the detail pages.

Collects the UNIQUE github.com repos referenced by servers_full.json,
ranks them by impact (how many listed tools point at the repo, then how
many of those tools are Working, then their captured tool counts), and
fetches public stats (stars, forks, last updated, description) from the
GitHub REST API into data/github_stats.json, which build_site_full.py
reads. Unauthenticated API access is limited to 60 requests/hour, so
the fetch is capped and stops cleanly when the quota runs out; re-runs
resume from the cache. A 404 is cached as {"missing": true} — the repo
is gone, which is also a fact. Nothing here is estimated: repos that
were not fetched simply have no stats on their pages.
"""
import json, os, re, sys, time, urllib.request, urllib.error

ROOT = os.environ.get("PING_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_F = f"{ROOT}/data/github_stats.json"
TARGET = int(sys.argv[1]) if len(sys.argv) > 1 else 45

def repo_key(url):
    m = re.match(r"https?://github\.com/([^/]+)/([^/#?]+)", url or "")
    if not m:
        return None
    return f"{m.group(1)}/{m.group(2).removesuffix('.git')}"

servers = json.load(open(f"{ROOT}/data/servers_full.json"))["servers"]
checks = json.load(open(f"{ROOT}/data/checks_full.json"))["results"]
by_name = {r["name"]: r for r in checks}

impact = {}
for s in servers:
    key = repo_key(s.get("repository"))
    if not key:
        continue
    e = impact.setdefault(key, {"tools": 0, "working": 0, "caps": 0})
    e["tools"] += 1
    r = by_name.get(s["name"])
    if r and r["status"] == "working":
        e["working"] += 1
        e["caps"] += r.get("tool_count") or 0
ranked = sorted(impact, key=lambda k: (-impact[k]["tools"],
                                       -impact[k]["working"],
                                       -impact[k]["caps"], k))

try:
    cache = json.load(open(CACHE_F))
except Exception:
    cache = {}
todo = [k for k in ranked if k not in cache]
print(f"{len(ranked)} unique repos; {len(cache)} cached; "
      f"fetching up to {TARGET} of {len(todo)} remaining", flush=True)

fetched = 0
for key in todo:
    if fetched >= TARGET:
        break
    req = urllib.request.Request(
        f"https://api.github.com/repos/{key}",
        headers={"User-Agent": "agenttrust-enrichment/1.0",
                 "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            d = json.loads(resp.read().decode())
            remain = resp.headers.get("X-RateLimit-Remaining")
        cache[key] = {
            "stars": d.get("stargazers_count"),
            "forks": d.get("forks_count"),
            "updated_at": d.get("pushed_at") or d.get("updated_at"),
            "description": d.get("description"),
            "archived": bool(d.get("archived")),
        }
        fetched += 1
        print(f"ok {key} stars={cache[key]['stars']} remain={remain}",
              flush=True)
        if remain is not None and int(remain) <= 2:
            print("rate limit nearly out — stopping", flush=True)
            break
    except urllib.error.HTTPError as e:
        if e.code == 404:
            cache[key] = {"missing": True}
            fetched += 1
            print(f"404 {key} (repo gone)", flush=True)
        elif e.code == 403:
            print("403 — rate limited, stopping", flush=True)
            break
        else:
            print(f"HTTP {e.code} {key} — skipping", flush=True)
    except Exception as e:
        print(f"err {key}: {e} — skipping", flush=True)
    time.sleep(0.3)

tmp = CACHE_F + ".tmp"
json.dump(cache, open(tmp, "w"), indent=1, sort_keys=True)
os.replace(tmp, CACHE_F)
covered = sum(impact[k]["tools"] for k in cache if k in impact)
print(f"DONE: cache now {len(cache)} repos covering {covered} tools; "
      f"fetched this run: {fetched}")
