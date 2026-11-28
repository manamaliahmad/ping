#!/usr/bin/env python3
"""Fetch servers with remote endpoints from the official MCP Registry API."""
import json, os, sys, urllib.request, urllib.parse

BASE = "https://registry.modelcontextprotocol.io/v0.1/servers"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "servers.json")
TARGET = 150

def get(url):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "agenttrust-fetch/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

by_name = {}   # name -> best entry (prefer isLatest)
cursor = None
pages = 0
total_seen = 0
while True:
    q = {"limit": 100}
    if cursor:
        q["cursor"] = cursor
    data = get(BASE + "?" + urllib.parse.urlencode(q))
    pages += 1
    for item in data.get("servers", []):
        total_seen += 1
        srv = item.get("server", {})
        meta = item.get("_meta", {}).get("io.modelcontextprotocol.registry/official", {})
        if meta.get("status") and meta.get("status") != "active":
            continue
        remotes = srv.get("remotes") or []
        remote_urls = [r.get("url") for r in remotes if r.get("url")]
        if not remote_urls:
            continue
        name = srv.get("name")
        if not name:
            continue
        entry = {
            "name": name,
            "title": srv.get("title"),
            "description": srv.get("description") or "",
            "version": srv.get("version"),
            "repository": (srv.get("repository") or {}).get("url"),
            "websiteUrl": srv.get("websiteUrl"),
            "remotes": remote_urls,
            "isLatest": bool(meta.get("isLatest")),
        }
        prev = by_name.get(name)
        if prev is None or (entry["isLatest"] and not prev["isLatest"]):
            by_name[name] = entry
    cursor = (data.get("metadata") or {}).get("nextCursor")
    if len(by_name) >= TARGET or not cursor:
        break
    if pages > 60:
        break

servers = list(by_name.values())[:TARGET]
with open(OUT, "w") as f:
    json.dump({"fetched_pages": pages, "total_entries_seen": total_seen,
               "count": len(servers), "servers": servers}, f, indent=2)
print(f"pages={pages} seen={total_seen} unique_remote_servers={len(servers)} -> {OUT}")
