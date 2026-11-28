#!/usr/bin/env python3
"""STAGE 3b (scale-up): brand favicons for the FULL remote set.

Same rules as fetch_icons.py (Google s2 sz=128 -> /favicon.ico fallback;
validate >=350 bytes, decodable, >=16px, not Google's generic globe),
but:
  - only servers WITH remotes get an icon attempt; local-only servers
    are letter tiles (icons_full[name] = null), no fetch;
  - domains are deduped across the whole set;
  - domains already fetched for the original 150 are REUSED from
    data/icons.json (no network call, existing file kept);
  - output mapping is data/icons_full.json: name -> {file, domain,
    source} or null. Existing files in site/icons/ are kept; new ones
    are added alongside. servers_full.json is never touched.
"""
import hashlib, json, os, re, sys
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from urllib.parse import urlparse

import requests
from PIL import Image

ROOT = os.environ.get("PING_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT_DIR = f"{ROOT}/site/icons"
MIN_BYTES = 350
EXT = {"PNG": "png", "ICO": "ico", "JPEG": "jpg", "GIF": "gif", "WEBP": "webp"}
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                         "AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/120.0 Safari/537.36"}
BOGUS = ["definitely-not-real-98765.invalid",
         "no-such-host-zzz-12345.example",
         "this-domain-cannot-exist-424242.invalid"]


def slugify(name, used):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "server"
    base, i = s, 2
    while s in used:
        s = f"{base}-{i}"; i += 1
    used.add(s)
    return s


def clean_url(v):
    return v if isinstance(v, str) and v.startswith("http") else None


def brand_domain(srv):
    cands = [clean_url(srv.get("websiteUrl"))]
    cands += [clean_url(r.get("url")) for r in (srv.get("remotes") or [])]
    for cand in cands:
        if cand:
            net = urlparse(cand).netloc.split("@")[-1].split(":")[0]
            if net:
                return net
    return None


def placeholder_hashes():
    hashes = set()
    for dom in BOGUS:
        try:
            r = requests.get("https://www.google.com/s2/favicons",
                             params={"domain": dom, "sz": 128},
                             headers=HEADERS, timeout=12)
            Image.open(BytesIO(r.content)).verify()
            hashes.add(hashlib.sha256(r.content).hexdigest())
        except Exception:
            pass
    return hashes


def validate(data, phashes):
    if not data or len(data) < MIN_BYTES:
        return None
    if hashlib.sha256(data).hexdigest() in phashes:
        return None
    try:
        im = Image.open(BytesIO(data))
        im.verify()
        im = Image.open(BytesIO(data))
        if im.format not in EXT or min(im.size) < 16:
            return None
        return EXT[im.format]
    except Exception:
        return None


def fetch_domain(domain, phashes):
    try:
        r = requests.get("https://www.google.com/s2/favicons",
                         params={"domain": domain, "sz": 128},
                         headers=HEADERS, timeout=12)
        if r.status_code == 200:
            ext = validate(r.content, phashes)
            if ext:
                return r.content, ext, "google"
    except Exception:
        pass
    try:
        r = requests.get(f"https://{domain}/favicon.ico",
                         headers=HEADERS, timeout=12)
        if r.status_code == 200:
            ext = validate(r.content, phashes)
            if ext:
                return r.content, ext, "direct"
    except Exception:
        pass
    return None


def main():
    data = json.load(open(f"{ROOT}/data/servers_full.json"))
    servers = data["servers"]
    remote = [s for s in servers if s.get("remotes")]
    local = [s for s in servers if not s.get("remotes")]
    print(f"{len(servers)} servers: {len(remote)} remote, {len(local)} local-only")

    # File naming: slugify over ALL server names in sorted order
    # (deterministic; the build looks files up by name via icons_full).
    used, slug_of = set(), {}
    for s in sorted(servers, key=lambda x: x["name"]):
        slug_of[s["name"]] = slugify(s["name"], used)
    existing_files = set(os.listdir(OUT_DIR)) if os.path.isdir(OUT_DIR) else set()
    taken = {f.rsplit(".", 1)[0] for f in existing_files}

    domains = {s["name"]: brand_domain(s) for s in remote}
    unique = sorted({d for d in domains.values() if d})
    print(f"remote brand domains (unique): {len(unique)}")

    # Reuse: domain -> file from the original 150 run.
    reuse = {}
    try:
        old_icons = json.load(open(f"{ROOT}/data/icons.json"))
        old_servers = {s["name"]: s for s in
                       json.load(open(f"{ROOT}/data/servers.json"))["servers"]}
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        for name, rec in old_icons.items():
            if rec and rec.get("file") and name in old_servers:
                d = brand_domain(old_servers[name])
                if d and rec["file"] in existing_files:
                    reuse[d] = rec["file"]
    except Exception as e:
        print("reuse map skipped:", e)
    print(f"domains reusable from previous run: {len(reuse)}")

    phashes = placeholder_hashes()
    print(f"placeholder hashes collected: {len(phashes)}")

    todo = [d for d in unique if d not in reuse]
    print(f"domains to fetch now: {len(todo)}")
    fetched = {}
    with ThreadPoolExecutor(max_workers=16) as ex:
        for domain, res in zip(todo, ex.map(
                lambda d: fetch_domain(d, phashes), todo)):
            fetched[domain] = res
    ok_new = sum(1 for v in fetched.values() if v)
    print(f"new domains with a usable icon: {ok_new}/{len(todo)}")

    os.makedirs(OUT_DIR, exist_ok=True)
    # first (sorted) server name per domain, precomputed once
    owner_of = {}
    for s in sorted(remote, key=lambda x: x["name"]):
        d0 = domains[s["name"]]
        if d0 and d0 not in owner_of:
            owner_of[d0] = s["name"]
    # domain -> final filename
    domain_file = {}
    for d, fname in reuse.items():
        domain_file[d] = (fname, "reuse")
    for d in todo:
        res = fetched.get(d)
        if not res:
            continue
        data_bytes, ext, source = res
        # name the file after the first (sorted) server using this domain
        owner = owner_of[d]
        base = slug_of[owner]
        fname = f"{base}.{ext}"
        i = 2
        while fname in existing_files and fname not in domain_file.values():
            # a different domain already owns this filename; disambiguate
            fname = f"{base}-{i}.{ext}"; i += 1
        with open(f"{OUT_DIR}/{fname}", "wb") as f:
            f.write(data_bytes)
        existing_files.add(fname)
        domain_file[d] = (fname, source)

    icons = {}
    for s in servers:
        if not s.get("remotes"):
            icons[s["name"]] = None
            continue
        d = domains[s["name"]]
        hit = domain_file.get(d) if d else None
        if not hit:
            icons[s["name"]] = None
        else:
            icons[s["name"]] = {"file": hit[0], "domain": d, "source": hit[1]}
    json.dump(icons, open(f"{ROOT}/data/icons_full.json", "w"), indent=1,
              sort_keys=True)
    have = sum(1 for v in icons.values() if v)
    total_files = len([f for f in os.listdir(OUT_DIR)])
    print(f"icons_full.json written: {have}/{len(icons)} servers with a brand "
          f"icon ({len(icons) - have} letter tiles); "
          f"unique domains with icons: {len(domain_file)}; "
          f"files now in site/icons/: {total_files}")


if __name__ == "__main__":
    main()
