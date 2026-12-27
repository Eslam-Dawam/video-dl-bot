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
| Right after the video | the same sound as a separate `mp3`, named after the video, with the caption "الصوت لوحده (mp3)" |
| Audio extraction fails, or the mp3 alone would pass 50 MB | one plain line saying so - the video still arrived |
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
* **One download at a time** - the workflow uses a `concurrency` group keyed on the
  chat id, and the Worker refuses a second link while a run is queued or running
  (GitHub silently cancels an older queued run in the same group, which would drop a
  link without telling anyone). The chat is told to resend when the first finishes.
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

## Measured results (December 27, 2026, on the real runner)

| Link | Result |
| --- | --- |
| `facebook.com/facebook/videos/...` | video 5.4 MB + audio 1.19 MB |
| `youtube.com/watch?v=...` | video 21.1 MB (720p) + audio 3.41 MB |
| `vt.tiktok.com/...` | video 4.5 MB + audio 0.96 MB |

All three went through the real path: Telegram -> Worker -> GitHub Actions -> yt-dlp -> Telegram.
Nothing was faked or downloaded on a laptop.

Notes from the build:
* GitHub's runner IPs are not blocked by YouTube, so no cookies or paid provider are
  needed today. From a home/datacenter IP YouTube does block (storyboards only), which
  is why this runs on Actions rather than anywhere else.
* TikTok sometimes exposes a single format with no height; the downloader falls back to
  "best single file, else best video + audio" and merges with ffmpeg.
* The runner image does not ship ffmpeg, so the workflow installs it with apt. Without it
  the two TikTok streams download and then fail to merge, and the mp3 cannot be made.
* YouTube is not reliable on these IPs on its own: the same link worked twice and then
  refused with "Failed to extract any player response". The workflow now starts a PO
  token provider (bgutil) on localhost before the download, and YouTube has worked on
  every run since. The step is best effort: if it fails the download still runs and the
  chat gets the honest refusal instead of a wrong file.

## Privacy

The bot only replies to the chat that sent the link. It keeps no database: the
chat id travels as a workflow input and is not stored. Actions logs keep the
link and the file size, so do not send private links you would not want in a
build log.
