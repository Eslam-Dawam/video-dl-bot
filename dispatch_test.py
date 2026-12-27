#!/usr/bin/env python3
"""Dispatch one download run and follow it to the end.

  GH_TOKEN_FILE=/tmp/tok GH_REPO=owner/repo python3 dispatch_test.py <chat_id> <url>

Prints the run URL, status, conclusion and the last lines of the job log.
"""

import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile

TOKEN = open(os.environ["GH_TOKEN_FILE"]).read().strip()
REPO = os.environ.get("GH_REPO", "Eslam-Dawam/video-dl-bot")
WORKFLOW = os.environ.get("GH_WORKFLOW", "download.yml")
API = "https://api.github.com"


def call(method, path, data=None, accept="application/vnd.github+json", raw=False):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(API + path, data=body, method=method)
    req.add_header("Authorization", f"Bearer {TOKEN}")
    req.add_header("Accept", accept)
    if body:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = resp.read()
            return resp.status, (payload if raw else json.loads(payload.decode() or "{}"))
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def main():
    chat_id, url = sys.argv[1], sys.argv[2]
    started = time.time()
    status, body = call("POST", f"/repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches",
                        {"ref": "main", "inputs": {"chat_id": str(chat_id), "url": url,
                                                   "request_id": str(int(started))}})
    print("dispatch:", status)
    if status != 204:
        print(body)
        sys.exit(1)

    run = None
    for _ in range(20):
        time.sleep(6)
        st, runs = call("GET", f"/repos/{REPO}/actions/runs?event=workflow_dispatch&per_page=10")
        if st == 200:
            for item in runs.get("workflow_runs", []):
                created = item.get("created_at", "")
                if item.get("workflow_id") and item.get("head_branch") == "main":
                    run = item
                    break
        if run:
            break
    if not run:
        print("no run appeared")
        sys.exit(1)

    run_id = run["id"]
    print("run:", run["html_url"])
    deadline = time.time() + 900
    while time.time() < deadline:
        st, item = call("GET", f"/repos/{REPO}/actions/runs/{run_id}")
        print("  ", item.get("status"), item.get("conclusion"))
        if item.get("status") == "completed":
            break
        time.sleep(15)

    st, log = call("GET", f"/repos/{REPO}/actions/runs/{run_id}/logs", raw=True)
    if st == 200:
        try:
            with zipfile.ZipFile(io.BytesIO(log)) as zf:
                for name in zf.namelist():
                    if "Download and deliver" in name or name.endswith(".txt"):
                        text = zf.read(name).decode("utf-8", "replace")
                        print("----", name, "----")
                        print("\n".join(text.splitlines()[-40:]))
        except zipfile.BadZipFile:
            print("log not a zip:", log[:200])
    else:
        print("log fetch:", st, str(log)[:200])


if __name__ == "__main__":
    main()
