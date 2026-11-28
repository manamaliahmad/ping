#!/usr/bin/env python3
"""One-off cleanup: remove the toy-proof-server listing from the
submitted store after the end-to-end proof. Run with the backend
STOPPED so nothing overwrites it. Stamps a fresh updated_at so the
site generator's pull accepts the cleaned file as newest."""
import json, os
from datetime import datetime, timezone

F = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 "data", "submitted.json")
d = json.load(open(F, encoding="utf-8"))
before_s = len(d.get("servers") or [])
before_c = len(d.get("checks") or [])
d["servers"] = [s for s in d.get("servers") or []
                if s.get("name") != "submitted/toy-proof-server"]
d["checks"] = [c for c in d.get("checks") or []
               if c.get("name") != "submitted/toy-proof-server"]
d["updated_at"] = datetime.now(timezone.utc).isoformat()
tmp = F + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    f.write(json.dumps(d, indent=1))
os.replace(tmp, F)
print(f"cleanup: servers {before_s} -> {len(d['servers'])}, "
      f"checks {before_c} -> {len(d['checks'])}")
