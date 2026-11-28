#!/usr/bin/env python3
"""Fetch each server's brand favicon at build time (self-hosted — the
site never hotlinks). Per server, the brand domain is its websiteUrl's
domain, else the domain of its first remote URL.

Fetch order per domain:
  1. Google favicon service  https://www.google.com/s2/favicons?domain=<d>&sz=128
  2. The site's own          https://<d>/favicon.ico

Validation: HTTP 200, >= 350 bytes, decodable image (PNG/ICO/JPEG/GIF/
WEBP), min dimension >= 16px, and NOT Google's generic globe
placeholder. The placeholder is served with HTTP 404 for unknown
domains; we also collect its SHA-256 from several bogus domains and
reject any byte-identical image, whatever the status code.

Outputs: site/icons/<slug>.<ext> per server with a usable icon, and
data/icons.json mapping server name -> {file, domain, source} or null.
servers.json / checks.json are never touched.
"""
import hashlib, json, os, re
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
    cands += [clean_url(r) for r in (srv.get("remotes") or [])]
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
    """Return the file extension if data is a usable brand icon, else None."""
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
    """Return (bytes, ext, source) or None."""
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
    servers = {s["name"]: s for s in
               json.load(open(f"{ROOT}/data/servers.json"))["servers"]}
    results = json.load(open(f"{ROOT}/data/checks.json"))["results"]

    # Slugs exactly as build_site.py assigns them (same order, same fn).
    used, slug_of = set(), {}
    for r in results:
        slug_of[r["name"]] = slugify(r["name"], used)

    domains = {}
    for name, srv in servers.items():
        domains[name] = brand_domain(srv)
    unique = sorted({d for d in domains.values() if d})
    print(f"{len(servers)} servers, {len(unique)} unique brand domains")

    phashes = placeholder_hashes()
    print(f"placeholder hashes collected: {len(phashes)}")

    fetched = {}
    with ThreadPoolExecutor(max_workers=12) as ex:
        for domain, res in zip(unique, ex.map(
                lambda d: fetch_domain(d, phashes), unique)):
            fetched[domain] = res
    ok = sum(1 for v in fetched.values() if v)
    print(f"domains with a usable icon: {ok}/{len(unique)}")

    os.makedirs(OUT_DIR, exist_ok=True)
    icons = {}
    for name in servers:
        domain = domains[name]
        res = fetched.get(domain) if domain else None
        if not res:
            icons[name] = None
            continue
        data, ext, source = res
        fname = f"{slug_of[name]}.{ext}"
        with open(f"{OUT_DIR}/{fname}", "wb") as f:
            f.write(data)
        icons[name] = {"file": fname, "domain": domain, "source": source}

    json.dump(icons, open(f"{ROOT}/data/icons.json", "w"), indent=1,
              sort_keys=True)
    have = sum(1 for v in icons.values() if v)
    print(f"icons.json written: {have}/{len(icons)} servers with a brand "
          f"icon, {len(icons) - have} letter tiles")


if __name__ == "__main__":
    main()
