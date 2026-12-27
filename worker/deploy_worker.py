#!/usr/bin/env python3
"""Deploy the Video Grabber Worker to Cloudflare via the REST API.

Reads the API token from a file (never from argv), uploads worker.js as a
module Worker, sets its secrets and vars, enables the workers.dev route and
prints the public URL.

  CF_TOKEN_FILE=/path/to/token WORKER_NAME=video-grabber \
  TG_TOKEN_FILE=/path/to/tg GH_TOKEN_FILE=/path/to/gh python3 deploy_worker.py
"""

import json
import os
import sys
import uuid
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.cloudflare.com/client/v4"
HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "worker.js"

TOKEN = Path(os.environ["CF_TOKEN_FILE"]).read_text().strip()
WORKER = os.environ.get("WORKER_NAME", "video-grabber")
REPO = os.environ.get("GITHUB_REPO", "")
TG_TOKEN = Path(os.environ["TG_TOKEN_FILE"]).read_text().strip() if os.environ.get("TG_TOKEN_FILE") else ""
GH_TOKEN = Path(os.environ["GH_TOKEN_FILE"]).read_text().strip() if os.environ.get("GH_TOKEN_FILE") else ""
WEBHOOK_SECRET = os.environ.get("TG_WEBHOOK_SECRET") or uuid.uuid4().hex
SETUP_KEY = os.environ.get("SETUP_KEY") or uuid.uuid4().hex


def call(method, path, data=None, ctype="application/json"):
    body = None
    if data is not None:
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
    req = urllib.request.Request(API + path, data=body, method=method)
    req.add_header("Authorization", f"Bearer {TOKEN}")
    if body is not None:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"success": False, "errors": [{"message": raw[:400]}]}


def account_id():
    res = call("GET", "/accounts")
    if not res.get("success"):
        sys.exit("cannot read accounts: " + json.dumps(res)[:400])
    return res["result"][0]["id"]


def upload(account, bindings):
    meta = {
        "main_module": "worker.js",
        "compatibility_date": "2026-01-01",
        "bindings": bindings,
        "observability": {"enabled": True},
    }
    boundary = "----cf" + uuid.uuid4().hex
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\n"
        f"Content-Type: application/json\r\n\r\n".encode() + json.dumps(meta).encode() + b"\r\n",
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"worker.js\"; filename=\"worker.js\"\r\n"
        f"Content-Type: application/javascript+module\r\n\r\n".encode() + SCRIPT.read_bytes() + b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ]
    return call(
        "PUT",
        f"/accounts/{account}/workers/scripts/{WORKER}",
        b"".join(parts),
        ctype=f"multipart/form-data; boundary={boundary}",
    )


def set_secret(account, name, value):
    return call(
        "PUT",
        f"/accounts/{account}/workers/scripts/{WORKER}/secrets/{name}",
        {"name": name, "text": value, "type": "secret_text"},
    )


def main():
    account = account_id()
    print("account:", account)

    bindings = [
        {"type": "plain_text", "name": "GITHUB_REPO", "text": REPO},
        {"type": "plain_text", "name": "GITHUB_WORKFLOW", "text": "download.yml"},
        {"type": "plain_text", "name": "GITHUB_REF", "text": "main"},
    ]
    res = upload(account, bindings)
    print("upload:", res.get("success"), json.dumps(res.get("errors") or [])[:300])
    if not res.get("success"):
        sys.exit(1)

    for name, value in [
        ("TELEGRAM_BOT_TOKEN", TG_TOKEN),
        ("TG_WEBHOOK_SECRET", WEBHOOK_SECRET),
        ("GH_TOKEN", GH_TOKEN),
        ("SETUP_KEY", SETUP_KEY),
    ]:
        if not value:
            print("skip secret (empty):", name)
            continue
        r = set_secret(account, name, value)
        print("secret", name, ":", r.get("success"), json.dumps(r.get("errors") or [])[:200])

    r = call("PUT", f"/accounts/{account}/workers/scripts/{WORKER}/subdomain", {"enabled": True})
    print("subdomain enable:", r.get("success"), json.dumps(r.get("errors") or [])[:200])

    sub = call("GET", f"/accounts/{account}/workers/subdomain")
    subdomain = (sub.get("result") or {}).get("subdomain", "")
    url = f"https://{WORKER}.{subdomain}.workers.dev" if subdomain else ""
    print("WORKER_URL:", url)
    print("SETUP_URL:", f"{url}/setup?key={SETUP_KEY}")
    print("STATUS_URL:", f"{url}/status?key={SETUP_KEY}")
    print("WEBHOOK_SECRET:", WEBHOOK_SECRET)


if __name__ == "__main__":
    main()
