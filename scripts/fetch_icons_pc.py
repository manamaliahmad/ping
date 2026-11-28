#!/usr/bin/env python3
"""Official-icon enrichment v2 for the agent-trust hub (stdlib only).

Only ~83 of 73,976 tools show a brand icon; the rest show letter
tiles. This fetcher finds the REAL official icon for as many tools
as possible, in this order per tool:

  (a) an icon declared in the registry record or the checker's
      captured server info — inspected 27 Nov 2026: neither carries
      any icon field, so this source is honestly empty;
  (b) the maker's official WEBSITE favicon — fetch the declared
      website (or, when no website is declared, the tool's own
      remote address), parse its <link rel="icon"> variants, prefer
      the smallest adequate one (~64px), fall back to /favicon.ico.
      Domains the direct fetch cannot resolve get one more try via
      Google's favicon cache (the source the original 83 icons came
      from) — its generic globe for icon-less domains is detected
      by hash and recorded as "no icon", never served;
  (c) the GitHub OWNER avatar (github.com/<owner>.png) for
      repo-based makers — also used when the declared "website" is
      itself a github.com/gitlab.com page, where the platform's
      favicon would be the platform's mark, not the maker's.

Fetching is DEDUPED by domain and by GitHub owner: one fetch serves
every tool from the same maker, targets in impact order (most tools
covered first). Icons are SELF-HOSTED (one shared file per maker),
capped at 50 KB, validated as real images by magic bytes + parsed
dimensions (>=16px where the format carries them). Failures are
cached as "no icon" with a reason and never retried in a loop;
re-runs resume from icons_cache.json. Nothing is generated,
borrowed from another tool, or substituted with a generic
placeholder: tools we cannot find a real icon for keep their
letter tile, and the coverage printed at the end says exactly
how many those are.

Runs on the PC (the VM's egress proxy times out bulk fetching —
the same reason the registry checkers live on the PC).

Usage: fetch_icons_pc.py <root> [domains|google|owners|map|all] [limit] [workers]
  <root> holds servers_full.json + icons_full.json and receives
  icons_cache.json + icons/ (on the PC: a local work folder).
"""
import hashlib, json, os, re, struct, sys, threading
import urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse, urljoin

ROOT = sys.argv[1]
PHASE = sys.argv[2] if len(sys.argv) > 2 else "all"
LIMIT = int(sys.argv[3]) if len(sys.argv) > 3 else 0
WORKERS = int(sys.argv[4]) if len(sys.argv) > 4 else 12

DATA_IN = os.path.join(ROOT, "servers_full.json")
CACHE_F = os.path.join(ROOT, "icons_cache.json")
MAP_F = os.path.join(ROOT, "icons_full.json")
ICONS_DIR = os.path.join(ROOT, "icons")
MAX_BYTES = 50 * 1024
MIN_BYTES = 200
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/120.0 Safari/537.36"}
TIMEOUT = 12
BOGUS = ["definitely-not-real-98765.invalid",
         "no-such-host-zzz-12345.example",
         "this-domain-cannot-exist-424242.invalid"]

# ---------------- targets ----------------

def dom_of(u):
    try:
        d = urlparse(u).netloc.lower().split("@")[-1].split(":")[0]
        return d.removeprefix("www.") or None
    except Exception:
        return None

def gh_owner_of(url):
    m = re.match(r"https?://(?:www\.)?github\.com/([^/]+)/?", url or "")
    if m and m.group(1).lower() not in ("features", "about", "pricing",
                                        "marketplace", "topics", "orgs",
                                        "login", "signup", "search"):
        return m.group(1).lower()
    return None

servers = json.load(open(DATA_IN))["servers"]

tool_domain = {}
tool_owner = {}
dom_tools = {}
dom_rep = {}
own_tools = {}
for s in servers:
    name = s["name"]
    web = s.get("websiteUrl") or ""
    wdom = dom_of(web)
    owner = gh_owner_of(s.get("repository") or "") or gh_owner_of(web)
    if owner:
        tool_owner[name] = owner
        own_tools.setdefault(owner, []).append(name)
    if wdom in ("github.com", "gitlab.com"):
        wdom = None  # platform page: the maker's mark is the avatar
    if wdom:
        tool_domain[name] = (wdom, web, "website")
        dom_tools.setdefault(wdom, []).append(name)
        dom_rep.setdefault(wdom, web)
    else:
        remotes = [x.get("url") for x in (s.get("remotes") or [])
                   if x.get("url")]
        rdom = dom_of(remotes[0]) if remotes else None
        if rdom and rdom not in ("github.com", "gitlab.com"):
            tool_domain[name] = (rdom, remotes[0], "remote")
            dom_tools.setdefault(rdom, []).append(name)
            dom_rep.setdefault(rdom, remotes[0])

ranked_domains = sorted(dom_tools, key=lambda d: (-len(dom_tools[d]), d))
ranked_owners = sorted(own_tools, key=lambda o: (-len(own_tools[o]), o))
print(f"targets: {len(ranked_domains)} domains covering "
      f"{sum(len(v) for v in dom_tools.values())} tools; "
      f"{len(ranked_owners)} github owners covering "
      f"{sum(len(v) for v in own_tools.values())} tools", flush=True)

# ---------------- cache ----------------

try:
    cache = json.load(open(CACHE_F))
except Exception:
    cache = {}
cache.setdefault("domains", {})
cache.setdefault("owners", {})
_lock = threading.Lock()
_done = [0]

def save_cache():
    tmp = CACHE_F + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cache, f, indent=0, sort_keys=True)
    os.replace(tmp, CACHE_F)

# ---------------- http + image validation (stdlib) ----------------

def get(url, limit=MAX_BYTES + 65536):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.geturl(), resp.read(limit), \
            (resp.headers.get("Content-Type") or "").lower()

def sniff_dims(body):
    """(ext, min_dim) for real image bytes, else (None, 0)."""
    if body.startswith(b"\x89PNG\r\n\x1a\n") and len(body) > 24:
        w, h = struct.unpack(">II", body[16:24])
        return "png", min(w, h)
    if body.startswith(b"GIF8") and len(body) > 10:
        w, h = struct.unpack("<HH", body[6:10])
        return "gif", min(w, h)
    if body.startswith(b"\x00\x00\x01\x00") and len(body) > 6:
        w = body[4] or 256
        h = body[5] or 256
        return "ico", min(w, h)
    if body.startswith(b"\xff\xd8\xff"):
        i = 2
        while i + 9 < len(body):
            if body[i] != 0xFF:
                i += 1
                continue
            marker = body[i + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", body[i + 5:i + 9])
                return "jpg", min(w, h)
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seg = struct.unpack(">H", body[i + 2:i + 4])[0]
            if seg < 2:
                break
            i += 2 + seg
        return "jpg", 0
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "webp", 0
    head = body[:512].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml")
                                     and b"<svg" in head):
        return "svg", 999
    return None, 0

PHASHES = set()

def validate(data):
    if not data or not (MIN_BYTES <= len(data) <= MAX_BYTES):
        return None
    if hashlib.sha256(data).hexdigest() in PHASHES:
        return None
    ext, dim = sniff_dims(data)
    if not ext:
        return None
    if dim and dim < 16:
        return None
    return ext

def store(fname, body):
    path = os.path.join(ICONS_DIR, fname)
    if os.path.exists(path):
        with open(path, "rb") as f:
            if f.read() == body:
                return fname
    with open(path, "wb") as f:
        f.write(body)
    return fname

def safe(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")

# ---------------- fetchers ----------------

LINK_RE = re.compile(r"<link\b[^>]*>", re.I)

def attr(tag, name):
    m = re.search(name + r"""\s*=\s*["']([^"']+)["']""", tag, re.I)
    return m.group(1) if m else None

def icon_candidates(html_text, page_url):
    cands = []
    for tag in LINK_RE.findall(html_text):
        rel = (attr(tag, "rel") or "").lower()
        href = attr(tag, "href")
        if not href or "icon" not in rel or "mask-icon" in rel:
            continue
        size = 0
        sizes = attr(tag, "sizes")
        if sizes:
            sm = re.match(r"(\d+)x(\d+)", sizes.strip())
            if sm:
                size = int(sm.group(1))
            elif sizes.strip() == "any":
                size = 9999
        cands.append((1 if "apple" in rel else 0, size,
                      urljoin(page_url, href)))
    def rank(c):
        apple, size, _ = c
        if apple:
            return (2, 0)
        if 32 <= size <= 128:
            return (0, size)
        if size == 0:
            return (1, 0)
        if size < 32:
            return (1, 100 - size)
        if size == 9999:
            return (3, 0)
        return (1, size)
    cands.sort(key=rank)
    return [u for _, _, u in cands]

def fetch_domain(dom):
    """Direct method: the maker's own site — declared icons first,
    /favicon.ico last."""
    rep = dom_rep[dom]
    try:
        final, body, ctype = get(rep, 400000)
        if "html" in ctype or body[:200].lstrip().lower().startswith(
                (b"<!doctype", b"<html")):
            text = body.decode("utf-8", "ignore")
            for u in icon_candidates(text, final)[:4]:
                try:
                    _, b2, _ = get(u)
                except Exception:
                    continue
                ext = validate(b2)
                if ext:
                    fn = store(f"d-{safe(dom)}.{ext}", b2)
                    return {"s": "ok", "f": fn, "src": "site",
                            "b": len(b2)}
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return {"s": "no", "r": f"http-{e.code}"}
    except Exception:
        pass
    try:
        _, b3, _ = get(f"https://{dom}/favicon.ico")
        ext = validate(b3)
        if ext:
            fn = store(f"d-{safe(dom)}.{ext}", b3)
            return {"s": "ok", "f": fn, "src": "site", "b": len(b3)}
    except Exception:
        pass
    return {"s": "no", "r": "no-icon-found"}

def fetch_domain_google(dom):
    try:
        _, body, _ = get("https://www.google.com/s2/favicons?"
                         f"domain={dom}&sz=128")
    except Exception:
        return {"s": "no", "r": "google-error"}
    ext = validate(body)
    if not ext:
        return {"s": "no", "r": "no-icon (google)"}
    fn = store(f"d-{safe(dom)}.{ext}", body)
    return {"s": "ok", "f": fn, "src": "google", "b": len(body)}

def fetch_owner(owner):
    for size in (128, 64):
        try:
            _, body, _ = get(f"https://github.com/{owner}.png?size={size}")
        except urllib.error.HTTPError as e:
            return {"s": "no", "r": f"http-{e.code}"}
        except Exception:
            return {"s": "no", "r": "error"}
        ext = validate(body)
        if ext:
            fn = store(f"gh-{safe(owner)}.{ext}", body)
            return {"s": "ok", "f": fn, "src": "github", "b": len(body)}
        if len(body) <= MAX_BYTES:
            return {"s": "no", "r": "bad-icon"}
    return {"s": "no", "r": "too-big"}

def run_phase(kind, targets, fn, cache_key):
    todo = [t for t in targets if t not in cache[cache_key]]
    if LIMIT:
        todo = todo[:LIMIT]
    print(f"{kind}: {len(todo)} to fetch "
          f"({sum(1 for v in cache[cache_key].values() if v.get('s') == 'ok')}"
          f" already ok)", flush=True)
    if not todo:
        return
    def work(t):
        try:
            res = fn(t)
        except Exception as e:
            res = {"s": "no", "r": f"crash-{type(e).__name__}"}
        with _lock:
            cache[cache_key][t] = res
            _done[0] += 1
            if _done[0] % 250 == 0:
                save_cache()
                ok_n = sum(1 for v in cache[cache_key].values()
                           if v.get("s") == "ok")
                print(f"  {kind}: {_done[0]}/{len(todo)} done, "
                      f"{ok_n} ok so far", flush=True)
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        list(ex.map(work, todo))
    save_cache()
    ok_n = sum(1 for v in cache[cache_key].values() if v.get("s") == "ok")
    print(f"{kind}: phase done — {ok_n} ok in cache", flush=True)

# ---------------- phases ----------------

os.makedirs(ICONS_DIR, exist_ok=True)
for bogus in BOGUS:
    try:
        _, b, _ = get("https://www.google.com/s2/favicons?"
                      f"domain={bogus}&sz=128")
    except urllib.error.HTTPError as e:
        try:
            b = e.read()
        except Exception:
            b = b""
    except Exception:
        b = b""
    if b and sniff_dims(b)[0]:
        PHASHES.add(hashlib.sha256(b).hexdigest())
print(f"google placeholder hashes collected: {len(PHASHES)}", flush=True)

if PHASE in ("domains", "all"):
    _done[0] = 0
    run_phase("domains(direct)", ranked_domains, fetch_domain, "domains")

if PHASE in ("google", "all"):
    retry = [d for d in ranked_domains
             if cache["domains"].get(d, {}).get("s") != "ok"]
    if LIMIT:
        retry = retry[:LIMIT]
    print(f"domains(google): {len(retry)} to try", flush=True)
    _done[0] = 0
    def gwork(d):
        res = fetch_domain_google(d)
        with _lock:
            if res.get("s") == "ok" or d not in cache["domains"]:
                cache["domains"][d] = res
            _done[0] += 1
            if _done[0] % 250 == 0:
                save_cache()
                print(f"  domains(google): {_done[0]}/{len(retry)} done",
                      flush=True)
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        list(ex.map(gwork, retry))
    save_cache()
    ok_n = sum(1 for v in cache["domains"].values() if v.get("s") == "ok")
    print(f"domains(google): phase done — {ok_n} domains ok in cache",
          flush=True)

if PHASE in ("owners", "all"):
    try:
        existing = json.load(open(MAP_F))
    except Exception:
        existing = {}
    def owner_still_needed(o):
        for n in own_tools[o]:
            if existing.get(n):
                continue
            td = tool_domain.get(n)
            if td and cache["domains"].get(td[0], {}).get("s") == "ok":
                continue
            return True
        return False
    targets = [o for o in ranked_owners if owner_still_needed(o)]
    print(f"owners: {len(targets)} still needed after domains", flush=True)
    _done[0] = 0
    run_phase("owners", targets, fetch_owner, "owners")

if PHASE in ("map", "all"):
    try:
        mp = json.load(open(MAP_F))
    except Exception:
        mp = {}
    before = sum(1 for v in mp.values() if v)
    by_src = {}
    for s in servers:
        name = s["name"]
        if mp.get(name):
            continue
        td = tool_domain.get(name)
        if td:
            ent = cache["domains"].get(td[0])
            if ent and ent.get("s") == "ok":
                mp[name] = {"domain": td[0], "file": ent["f"],
                            "source": ent["src"]}
                by_src[ent["src"]] = by_src.get(ent["src"], 0) + 1
                continue
        ow = tool_owner.get(name)
        if ow:
            ent = cache["owners"].get(ow)
            if ent and ent.get("s") == "ok":
                mp[name] = {"domain": f"github.com/{ow}",
                            "file": ent["f"], "source": "github"}
                by_src["github"] = by_src.get("github", 0) + 1
    tmp = MAP_F + ".tmp"
    json.dump(mp, open(tmp, "w"), indent=1, sort_keys=True)
    os.replace(tmp, MAP_F)
    total = sum(1 for v in mp.values() if v)
    print(f"MAP: {before} -> {total} tools with an icon "
          f"(new by source: {by_src}); "
          f"{len(servers) - total} keep the letter tile", flush=True)

save_cache()
print("fetcher done", flush=True)
