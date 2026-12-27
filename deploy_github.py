#!/usr/bin/env python3
"""Push the bot repo, set the Actions secret, then dispatch a test run.

  GH_TOKEN_FILE=/path/token TG_TOKEN_FILE=/path/tg python3 deploy_github.py [chat_id] [url]

The repo must already exist (created by the user) and the token must be a
fine-grained token on that repo with Contents, Workflows, Actions and Secrets
read/write.
"""

import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

TOKEN = Path(os.environ["GH_TOKEN_FILE"]).read_text().strip()
REPO = os.environ.get("GH_REPO", "Eslam-Dawam/video-dl-bot")
SRC = Path(os.environ.get("SRC_DIR", "/workspace/video-dl-bot"))
TG_FILE = os.environ.get("TG_TOKEN_FILE", "")
API = "https://api.github.com"


def api(method, path, data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(API + path, data=body, method=method)
    req.add_header("Authorization", f"Bearer {TOKEN}")
    req.add_header("Accept", "application/vnd.github+json")
    if body:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:300]}


def git(*args, check=True):
    res = subprocess.run(["git", *args], cwd=SRC, capture_output=True, text=True)
    if check and res.returncode != 0:
        print("git", args[0], "failed:", (res.stderr or res.stdout)[-600:])
        sys.exit(1)
    return res


def push():
    if not (SRC / ".git").exists():
        git("init", "-b", "main")
    git("add", "-A")
    if git("status", "--porcelain").stdout.strip():
        git("-c", "user.name=Eslam-Dawam", "-c", "user.email=islamgamil99@gmail.com",
            "commit", "-m", "Video Grabber: Cloudflare Worker + GitHub Actions downloader")
    else:
        print("nothing new to commit")
    url = f"https://x-access-token:{TOKEN}@github.com/{REPO}.git"
    res = subprocess.run(["git", "push", url, "main:main", "--force"], cwd=SRC,
                         capture_output=True, text=True)
    print("push:", "ok" if res.returncode == 0 else "failed")
    if res.returncode != 0:
        print((res.stderr or res.stdout)[-800:])
        sys.exit(1)


def set_secret(name, value):
    from nacl import encoding, public

    st, body = api("GET", f"/repos/{REPO}/actions/secrets/public-key")
    if st != 200:
        print("public key fetch failed:", st, body)
        return False
    pk = public.PublicKey(body["key"].encode(), encoding.Base64Encoder())
    sealed = public.SealedBox(pk).encrypt(value.encode())
    st, res = api("PUT", f"/repos/{REPO}/actions/secrets/{name}",
                  {"encrypted_value": base64.b64encode(sealed).decode(), "key_id": body["key_id"]})
    print("secret", name, ":", st, res if st >= 300 else "ok")
    return st in (201, 204)


def main():
    st, repo = api("GET", f"/repos/{REPO}")
    if st != 200:
        print("repo not reachable with this token:", st, repo)
        sys.exit(1)
    print("repo:", repo.get("full_name"), "private:", repo.get("private"))

    push()

    if TG_FILE:
        tg = Path(TG_FILE).read_text().strip()
        if not set_secret("TELEGRAM_BOT_TOKEN", tg):
            sys.exit(1)

    st, wf = api("GET", f"/repos/{REPO}/actions/workflows")
    names = [w.get("name") for w in (wf.get("workflows") or [])]
    print("workflows:", names)

    if len(sys.argv) > 2:
        chat_id, url = sys.argv[1], sys.argv[2]
        st, res = api("POST", f"/repos/{REPO}/actions/workflows/download.yml/dispatches",
                      {"ref": "main", "inputs": {"chat_id": str(chat_id), "url": url,
                                                 "request_id": str(os.getpid())}})
        print("dispatch:", st, res if st != 204 else "queued")


if __name__ == "__main__":
    main()
