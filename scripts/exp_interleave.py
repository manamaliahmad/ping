#!/usr/bin/env python3
"""Experiment: check the first 100 INTERLEAVED targets (every 100th in
registry order — same population as the full run's opening window) at
concurrency 12 and print the mix + sample names per error kind."""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import httpx
import check_full as cf


async def main():
    data = json.load(open(cf.IN))
    targets = []
    for s in data["servers"]:
        concrete = [r for r in (s.get("remotes") or [])
                    if r.get("url") and "{" not in r["url"]]
        if concrete:
            targets.append((s, concrete[0]["url"], concrete[0].get("type")))
    todo = [targets[i] for i in sorted(range(len(targets)),
                                       key=lambda i: (i % 100, i))]
    todo = todo[:100]
    sem = asyncio.Semaphore(12)
    proxy = os.environ.get("https_proxy") or os.environ.get("http_proxy")
    verify = os.environ.get("SSL_CERT_FILE") or True
    limits = httpx.Limits(max_connections=42, max_keepalive_connections=12)
    t0 = time.time()
    async with httpx.AsyncClient(timeout=cf.TIMEOUT, follow_redirects=True,
                                 proxy=proxy, trust_env=False, verify=verify,
                                 limits=limits) as client:
        res = await asyncio.gather(
            *[cf.check_one(client, s, sem, u, t) for (s, u, t) in todo])
    dt = time.time() - t0
    mix, errs = {}, {}
    for r in res:
        mix[r["status"]] = mix.get(r["status"], 0) + 1
        if r["status"] == "unreachable":
            errs[r["error"]] = errs.get(r["error"], 0) + 1
    print(f"interleaved-100 conc=12 time={dt:.0f}s mix={mix} errors={errs}")
    for r in res[:10]:
        print(" ", r["name"], "|", r["remote_url"][:55], "|",
              r["status"], "|", r["error"], "| lat:", r["latency_ms"])


asyncio.run(main())
