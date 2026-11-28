#!/usr/bin/env python3
"""STAGE 3a (scale-up): run the existing categorize.py logic over the
full registry set -> data/categories_full.json. Prints the distribution;
the counts must sum to the unique server count."""
import json, sys, os
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from categorize import categorize

ROOT = os.environ.get("PING_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
data = json.load(open(f"{ROOT}/data/servers_full.json"))
servers = data["servers"]
out = {}
dist = Counter()
for s in servers:
    c = categorize(s["name"], s.get("title"), s.get("description"))
    out[s["name"]] = c
    dist[c] += 1
json.dump(out, open(f"{ROOT}/data/categories_full.json", "w"), indent=1,
          sort_keys=True)
print(f"categorized {len(out)} servers (file says unique={data['unique_servers']})")
for label, cnt in dist.most_common():
    print(f"  {label}: {cnt}")
print("sum:", sum(dist.values()))
