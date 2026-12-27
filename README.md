# Video Grabber

A Telegram bot that takes a video link (YouTube, TikTok, Facebook), downloads it
and sends the file back to the chat that asked for it.

Runs on two free services, with no server of ours and no laptop in the loop:

```
Telegram  ->  Cloudflare Worker (webhook)  ->  GitHub Actions (yt-dlp)  ->  Telegram
                 checks the link,                downloads, caps size,
                 dispatches a job,               uploads the file
                 replies "starting"
```

* **Cloudflare Worker** - the public HTTPS endpoint Telegram calls. Free plan.
* **GitHub Actions** - the machine that actually runs `yt-dlp` and uploads the
  file. Free for public repositories, no card, no trial.
* No VPS, no paid plan, nothing to keep running at home.

## What the bot tells the user

Every outcome gets a message in the chat, in Egyptian Arabic:

| Situation | What he sees |
| --- | --- |
| Link accepted | "تمام، استلمت اللينك. بدأت أنزّله" |
| Video downloaded | the file, with title, size, and the quality if it was lowered |
| Longer than 10 minutes | the real length, and that the cap is 10 minutes |
| Bigger than 50 MB even at the lowest quality | the size, and that Telegram caps bot uploads at 50 MB |
| YouTube refuses (bot check on datacenter IPs) | that YouTube refused, and that cookies or a paid provider would fix it |
| TikTok refuses (bot wall) | that TikTok refused and why |
| Private / removed / region-locked video | which of those it is |
| Not one of the three sites | that only YouTube, TikTok and Facebook links work |

Nothing is sent silently, and no degraded file is sent without saying what it is.

## Limits, on purpose

* **50 MB** - Telegram does not let a bot upload more. The job stops at 48 MB.
* **10 minutes** - longer videos burn Actions minutes and rarely fit anyway.
* **15-minute job timeout**, and the download script keeps its own 11-minute budget.
* **One download at a time per chat** - the workflow uses a `concurrency` group
  keyed on the chat id, so a second link waits instead of running in parallel.
* Quality steps down (720p -> 480p -> 360p -> 240p) only as far as needed to stay
  under the size cap, and the caption says when it did.

## Secrets

Nothing secret is in this repository.

| Where | Name | What it is |
| --- | --- | --- |
| GitHub repo secret | `TELEGRAM_BOT_TOKEN` | BotFather token, used by the Action to upload the file |
| Worker secret | `TELEGRAM_BOT_TOKEN` | same token, used to reply in chat |
| Worker secret | `TG_WEBHOOK_SECRET` | random string Telegram echoes on every update |
| Worker secret | `GH_TOKEN` | token that can dispatch the workflow (`Actions: write`) |
| Worker secret | `SETUP_KEY` | guards `/setup` and `/status` |

Worker vars (not secret): `GITHUB_REPO`, `GITHUB_WORKFLOW`, `GITHUB_REF`.

## Files

```
worker/worker.js          Cloudflare Worker: webhook, link check, dispatch
worker/deploy_worker.py   uploads the Worker and its secrets through the API
bot/download.py           the GitHub Actions job: yt-dlp, size cap, Telegram upload
.github/workflows/download.yml
```

## Routes on the Worker

| Route | Purpose |
| --- | --- |
| `POST /tg` | Telegram webhook. Rejects anything without the secret header. |
| `GET /setup?key=...` | registers the webhook with Telegram (one time) |
| `GET /status?key=...` | `getMe` + `getWebhookInfo`, for checking the wiring |
| `GET /` | health text |

## Deploying again from scratch

1. Create a public repo with these files.
2. Repo **Settings -> Secrets and variables -> Actions**: add `TELEGRAM_BOT_TOKEN`.
3. Cloudflare **Workers & Pages -> Create -> Worker**, then upload with
   `worker/deploy_worker.py` (it needs a Cloudflare API token with
   *Workers Scripts: Edit*), which also sets the Worker secrets and vars.
4. Open `https://<worker-url>/setup?key=<SETUP_KEY>` once to register the webhook.
5. In BotFather: `/setcommands` -> `start - help`. Optional: `/setdescription`.

## Known refusals (measured, not guessed)

* **YouTube** answers datacenter IPs with storyboards only - no playable
  formats - so the download fails. A signed-in cookie export or a paid
  extraction provider is what fixes it; neither is configured.
* **TikTok** serves a bot-check page to datacenter IPs. Tried with the web
  extractor and with impersonation; when it refuses, the chat says so.
* **Facebook** public videos download normally.

## Privacy

The bot only replies to the chat that sent the link. It keeps no database: the
chat id travels as a workflow input and is not stored. Actions logs keep the
link and the file size, so do not send private links you would not want in a
build log.
