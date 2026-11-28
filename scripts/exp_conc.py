#!/usr/bin/env python3
"""Experiment: check the first N checkable targets at a given
concurrency and print the status mix. Usage: exp_conc.py <conc> <n>"""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import httpx
import check_full as cf

CONC = int(sys.argv[1]) if len(sys.argv) > 1 else 20
N = int(sys.argv[2]) if len(sys.argv) > 2 else 100


async def main():
    data = json.load(open(cf.IN))
    targets = []
    for s in data["servers"]:
        concrete = [r for r in (s.get("remotes") or [])
                    if r.get("url") and "{" not in r["url"]]
        if concrete:
            targets.append((s, concrete[0]["url"], concrete[0].get("type")))
        if len(targets) >= N:
            break
    sem = asyncio.Semaphore(CONC)
    proxy = os.environ.get("https_proxy") or os.environ.get("http_proxy")
    verify = os.environ.get("SSL_CERT_FILE") or True
    limits = httpx.Limits(max_connections=CONC + 30,
                          max_keepalive_connections=CONC)
    t0 = time.time()
    async with httpx.AsyncClient(timeout=cf.TIMEOUT, follow_redirects=True,
                                 proxy=proxy, trust_env=False, verify=verify,
                                 limits=limits) as client:
        res = await asyncio.gather(
            *[cf.check_one(client, s, sem, u, t) for (s, u, t) in targets])
    dt = time.time() - t0
    mix = {}
    for r in res:
        mix[r["status"]] = mix.get(r["status"], 0) + 1
    errs = {}
    for r in res:
        if r["status"] == "unreachable":
            errs[r["error"]] = errs.get(r["error"], 0) + 1
    print(f"conc={CONC} n={len(res)} time={dt:.0f}s rate={len(res)/dt:.2f}/s")
    print("mix:", mix)
    print("unreachable errors:", errs)


asyncio.run(main())
