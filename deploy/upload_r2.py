#!/usr/bin/env python3
"""Resumable bulk upload of the Ping frozen build to R2 bucket 'ping-site' via S3 API.
Token comes from env CLOUDFLARE_API_TOKEN only. Journal-based resume; ETag==MD5 verified per object.
"""
import os, sys, hashlib, hmac, json, time, threading
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import requests

ACCOUNT = os.environ["CLOUDFLARE_ACCOUNT_ID"]
BUCKET = "ping-site"
SITE = os.environ.get("SITE_DIR", "./site")
JOURNAL = os.environ.get("JOURNAL_PATH", "./upload_journal.txt")
HOST = f"{ACCOUNT}.r2.cloudflarestorage.com"
TOKEN = os.environ["CLOUDFLARE_API_TOKEN"]

CT = {".html": "text/html; charset=utf-8", ".json": "application/json; charset=utf-8",
      ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
      ".svg": "image/svg+xml", ".webp": "image/webp", ".ico": "image/x-icon", ".avif": "image/avif"}
def cache_control(ext):
    if ext == ".html": return "public, max-age=600"
    if ext == ".json": return "public, max-age=3600"
    return "public, max-age=604800"

def get_token_id():
    r = requests.get(f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/tokens/verify",
                     headers={"Authorization": f"Bearer {TOKEN}"}, timeout=30)
    r.raise_for_status()
    return r.json()["result"]["id"]

ACCESS_KEY = get_token_id()
SECRET_KEY = hashlib.sha256(TOKEN.encode()).hexdigest()

def sign(method, key, payload_hash, extra_headers):
    now = datetime.now(timezone.utc)
    amzdate = now.strftime("%Y%m%dT%H%M%SZ"); datestamp = now.strftime("%Y%m%d")
    canonical_uri = "/" + BUCKET + "/" + requests.utils.quote(key, safe="/-_.~")
    headers = {"host": HOST, "x-amz-content-sha256": payload_hash, "x-amz-date": amzdate}
    headers.update({k.lower(): v for k, v in extra_headers.items()})
    signed = ";".join(sorted(headers))
    canon_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
    canon_req = "\n".join([method, canonical_uri, "", canon_headers, signed, payload_hash])
    scope = f"{datestamp}/auto/s3/aws4_request"
    string_to_sign = "\n".join(["AWS4-HMAC-SHA256", amzdate, scope,
                                hashlib.sha256(canon_req.encode()).hexdigest()])
    def H(msg, key): return hmac.new(key, msg.encode(), hashlib.sha256).digest()
    k = H(datestamp, ("AWS4" + SECRET_KEY).encode())
    k = H("auto", k); k = H("s3", k); k = H("aws4_request", k)
    sig = hmac.new(k, string_to_sign.encode(), hashlib.sha256).hexdigest()
    headers["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={ACCESS_KEY}/{scope}, "
                                f"SignedHeaders={signed}, Signature={sig}")
    return f"https://{HOST}{canonical_uri}", headers

thread_local = threading.local()
def session():
    if not hasattr(thread_local, "s"):
        thread_local.s = requests.Session()
    return thread_local.s

journal_lock = threading.Lock()
done_count = 0; fail_count = 0; count_lock = threading.Lock()

def put_one(relpath):
    global done_count, fail_count
    full = os.path.join(SITE, relpath)
    with open(full, "rb") as f: data = f.read()
    md5 = hashlib.md5(data).hexdigest()
    payload_hash = hashlib.sha256(data).hexdigest()
    ext = os.path.splitext(relpath)[1].lower()
    extra = {"Content-Type": CT.get(ext, "application/octet-stream"),
             "Cache-Control": cache_control(ext)}
    last_err = None
    for attempt in range(6):
        try:
            url, headers = sign("PUT", relpath, payload_hash, extra)
            r = session().put(url, data=data, headers=headers, timeout=120)
            if r.status_code == 200:
                etag = r.headers.get("ETag", "").strip('"')
                if etag and etag != md5:
                    last_err = f"ETag mismatch {etag} != {md5}"
                    raise ValueError(last_err)
                with journal_lock:
                    with open(JOURNAL, "a") as j: j.write(relpath + "\n")
                with count_lock:
                    done_count += 1
                    if done_count % 1000 == 0:
                        print(f"[{time.strftime('%H:%M:%S')}] uploaded {done_count}", flush=True)
                return True
            last_err = f"HTTP {r.status_code}: {r.text[:200]}"
            if r.status_code not in (429, 500, 502, 503, 504):
                break
        except Exception as e:
            last_err = str(e)[:200]
        time.sleep(min(2 ** attempt, 30))
    with count_lock:
        fail_count += 1
    print(f"FAIL {relpath}: {last_err}", flush=True)
    return False

def collect():
    groups = []
    for group in ("icons", "agents"):
        base = os.path.join(SITE, group)
        files = []
        for root, _, names in os.walk(base):
            for n in names:
                files.append(os.path.relpath(os.path.join(root, n), SITE).replace(os.sep, "/"))
        groups.append((group, sorted(files)))
    jsons = sorted(f for f in os.listdir(SITE)
                   if f.endswith(".json") and os.path.isfile(os.path.join(SITE, f)))
    groups.append(("json", jsons))
    base = os.path.join(SITE, "servers")
    files = []
    for root, _, names in os.walk(base):
        for n in names:
            files.append(os.path.relpath(os.path.join(root, n), SITE).replace(os.sep, "/"))
    groups.append(("servers", sorted(files)))
    return groups

def main():
    only = os.environ.get("ONLY_GROUP", "")
    limit = int(os.environ.get("LIMIT", "0"))
    journaled = set()
    if os.path.exists(JOURNAL):
        with open(JOURNAL) as j: journaled = set(x.strip() for x in j if x.strip())
    print(f"journal already has {len(journaled)} objects", flush=True)
    todo = []
    for group, files in collect():
        if only and group != only: continue
        todo.extend(f for f in files if f not in journaled)
    if limit: todo = todo[:limit]
    print(f"to upload now: {len(todo)}", flush=True)
    with ThreadPoolExecutor(max_workers=int(os.environ.get("WORKERS", "24"))) as ex:
        list(ex.map(put_one, todo))
    print(f"DONE batch: ok={done_count} fail={fail_count}", flush=True)

if __name__ == "__main__":
    main()
