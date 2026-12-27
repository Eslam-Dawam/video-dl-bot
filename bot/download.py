#!/usr/bin/env python3
"""Video Grabber - download job.

Runs inside GitHub Actions. Downloads one link with yt-dlp, keeps the file
under the Telegram bot upload limit (50 MB), and sends it to the chat that
asked for it. Every refusal is explained in the chat instead of failing
silently.

Environment:
  TELEGRAM_BOT_TOKEN  (secret)
  CHAT_ID             target chat
  VIDEO_URL           the link the user sent
  MAX_UPLOAD_BYTES    default 48 MB (Telegram caps bot uploads at 50 MB)
  MAX_DURATION_SEC    default 600
  TOTAL_BUDGET_SEC    default 660
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
import urllib.error
import urllib.request
from pathlib import Path

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "")
RAW_URL = os.environ.get("VIDEO_URL", "").strip()
MAX_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", str(48 * 1024 * 1024)))
MAX_DURATION = int(os.environ.get("MAX_DURATION_SEC", "600"))
BUDGET = int(os.environ.get("TOTAL_BUDGET_SEC", "660"))

DRY = os.environ.get("DRY_RUN") == "1"
START = time.time()
WORK = Path("work")
WORK.mkdir(exist_ok=True)

YTDLP = shutil.which("yt-dlp") or "yt-dlp"
BASE_ARGS = ["--no-playlist", "--no-warnings", "--no-progress", "--js-runtimes", "node"]

HOSTS = [
    "youtube.com", "youtu.be", "youtube-nocookie.com",
    "tiktok.com",
    "facebook.com", "fb.watch", "fb.com",
]


def log(*parts):
    print(*parts, flush=True)


def remaining():
    return BUDGET - (time.time() - START)


# ---------------------------------------------------------------- telegram

def tg(method, fields=None, files=None, timeout=300):
    if DRY:
        size = sum(len(v[1]) for v in (files or {}).values())
        log(f"[dry] {method} fields={list((fields or {}).keys())} bytes={size}")
        return {"ok": True, "result": {}}
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    if files:
        body, ctype = _multipart(fields or {}, files)
        req = urllib.request.Request(url, data=body, headers={"Content-Type": ctype})
    else:
        data = json.dumps(fields or {}).encode()
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode())
        except Exception:
            return {"ok": False, "error_code": exc.code, "description": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "description": repr(exc)}


def _multipart(fields, files):
    boundary = "----videograbber" + uuid.uuid4().hex
    chunks = []
    for key, value in fields.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        )
    for key, (filename, data, ctype) in files.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="{filename}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n".encode()
        )
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def say(text):
    res = tg("sendMessage", {"chat_id": CHAT_ID, "text": text[:4000], "disable_web_page_preview": True})
    if not res.get("ok"):
        log("sendMessage failed:", json.dumps(res)[:300])
    return res


def stop(text):
    """Tell the user why and end the job without pretending anything worked."""
    say(text)
    log("STOP:", text.replace("\n", " | ")[:400])
    sys.exit(0)


# ---------------------------------------------------------------- helpers

def host_of(url):
    m = re.match(r"https?://([^/?#]+)", url, re.I)
    return (m.group(1).lower() if m else "").split(":")[0]


def supported(url):
    host = host_of(url)
    return any(host == h or host.endswith("." + h) for h in HOSTS)


def run(args, timeout):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        log("command missing:", args[0], repr(exc))
        return subprocess.CompletedProcess(args, 127, "", f"missing executable: {args[0]}")


def tail(text, n=1200):
    text = (text or "").strip()
    return text[-n:]


# ---------------------------------------------------------------- failures

YOUTUBE_BOT = (
    "يوتيوب رفض التحميل من سيرفر GitHub. السبب إن يوتيوب بيعتبر طلبات الداتا سنتر بوت "
    "وبيطلب تسجيل دخول. اللي بيحل ده: كوكيز حساب يوتيوب، أو مزود تحميل مدفوع. "
    "مفيش واحد منهم متظبط دلوقتي."
)
TIKTOK_BOT = (
    "تيك توك رفض الطلب ورجّع صفحة فحص بوت، وده بيحصل مع IP السيرفرات. "
    "الحل: كوكيز أو بروكسي سكني، ومفيش واحد منهم متظبط دلوقتي."
)


def explain(err, url):
    e = (err or "").lower()
    host = host_of(url)
    if "sign in to confirm" in e or "not a bot" in e or "failed to extract any player response" in e:
        return YOUTUBE_BOT
    if "private video" in e or "private" in e and "video" in e:
        return "الفيديو خاص (Private)، مش متاح للتحميل من غير حساب صاحبه."
    if "unexpected response from webpage request" in e:
        return TIKTOK_BOT if "tiktok" in host else "الموقع رجّع رد مش متوقع (غالبًا فحص بوت)."
    if "this video is only available for registered users" in e or "login required" in e or "sign in" in e:
        return "الفيديو محتاج تسجيل دخول، والبوت مش مسجّل دخول على الموقع ده."
    if "video unavailable" in e or "is not available" in e or "removed by the uploader" in e:
        return "الفيديو مش متاح (متمسوح، أو محجوب في المنطقة اللي السيرفر شغال منها)."
    if "unsupported url" in e:
        return "اللينك ده مش مدعوم."
    if "http error 403" in e or "403 forbidden" in e:
        if "youtube" in host or "youtu" in host:
            return YOUTUBE_BOT
        return "الموقع رفض الطلب (403). غالبًا بيحجب السيرفرات."
    if "http error 429" in e or "too many requests" in e:
        return "الموقع قافل الطلبات مؤقتًا (429). جرّب تاني بعد شوية."
    if "timed out" in e or "timeout" in e:
        return "التحميل أخد وقت أطول من المسموح."
    if "no space left" in e:
        return "مساحة السيرفر خلصت."
    if "unable to extract" in e or "failed to parse" in e:
        if "tiktok" in host:
            return TIKTOK_BOT
        return "معرفتش أقرا بيانات الفيديو من الموقع (غالبًا الموقع غيّر صفحته أو بيحجب السيرفر)."
    return "الموقع رفض أو حصل خطأ مش متوقع أثناء التحميل."


# ---------------------------------------------------------------- metadata

def read_meta(url):
    """Return (meta, stderr). Retries once with a friendlier client per site."""
    variants = [[]]
    host = host_of(url)
    if "youtube" in host or "youtu" in host:
        variants.append(["--extractor-args", "youtube:player_client=tv,web_embedded,android_vr"])
    if "tiktok" in host:
        variants.append([
            "--extractor-args",
            "tiktok:api_hostname=api22-normal-c-useast2a.tiktokv.com;app_info=7355728856979392262",
        ])
    last_err = ""
    for extra in variants:
        budget = min(180, max(30, remaining() - 60))
        if budget <= 20:
            break
        try:
            res = run([YTDLP, "-J"] + BASE_ARGS + extra + [url], timeout=budget)
        except subprocess.TimeoutExpired:
            last_err = "timed out"
            continue
        if res.returncode == 0 and res.stdout.strip():
            try:
                meta = json.loads(res.stdout)
            except json.JSONDecodeError:
                last_err = "bad json"
                continue
            if usable(meta) or len(variants) == 1:
                return meta, ""
            log("metadata had no playable stream, retrying with another client")
            last_err = "no playable stream"
            continue
        last_err = tail(res.stderr) or tail(res.stdout)
        log("meta attempt failed:", last_err[-400:])
        if "sign in to confirm" in last_err.lower() or "private" in last_err.lower():
            break
    return None, last_err


def usable(meta):
    """True when the metadata carries at least one directly downloadable video stream."""
    for fmt in meta.get("formats") or []:
        if fmt.get("vcodec") in (None, "none"):
            continue
        if not str(fmt.get("protocol", "")).startswith("http"):
            continue
        if fmt.get("height") or fmt.get("filesize") or fmt.get("filesize_approx"):
            return True
    return False


def video_heights(meta):
    heights = set()
    for fmt in meta.get("formats") or []:
        if fmt.get("vcodec") in (None, "none"):
            continue
        if fmt.get("height"):
            heights.add(int(fmt["height"]))
    return sorted(heights, reverse=True)


def pick_format(meta, height):
    """Pick a video+audio pair under height, preferring mp4."""
    vids = [
        f for f in (meta.get("formats") or [])
        if f.get("vcodec") not in (None, "none")
        and f.get("height") and int(f["height"]) <= height
        and f.get("protocol", "").startswith("http")
    ]
    if not vids:
        return None
    vids.sort(key=lambda f: (int(f["height"]), 1 if f.get("ext") == "mp4" else 0), reverse=True)
    best = vids[0]
    return best


def estimate(meta, height):
    """Rough total size for video+audio at this height, or None."""
    vid = pick_format(meta, height)
    if not vid:
        return None
    vsize = vid.get("filesize") or vid.get("filesize_approx")
    if not vsize:
        return None
    audio = 3 * 1024 * 1024
    for fmt in meta.get("formats") or []:
        if fmt.get("acodec") not in (None, "none") and fmt.get("vcodec") in (None, "none"):
            asize = fmt.get("filesize") or fmt.get("filesize_approx")
            if asize:
                audio = int(asize)
            break
    return int(vsize) + audio


# ---------------------------------------------------------------- download

def merge_fragments(base):
    """yt-dlp sometimes leaves the two streams on disk when its own merge fails."""
    vids = sorted(WORK.glob(f"{base}.f*.mp4")) + sorted(WORK.glob(f"{base}.f*.webm"))
    auds = sorted(WORK.glob(f"{base}.f*.m4a")) + sorted(WORK.glob(f"{base}.f*.webm"))
    if not vids:
        return None
    out = WORK / f"{base}-merged.mp4"
    for extra in (["-c", "copy"], ["-c:v", "copy", "-c:a", "aac"]):
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(vids[0])]
        if auds:
            cmd += ["-i", str(auds[0])]
        cmd += extra + ["-movflags", "+faststart", str(out)]
        try:
            res = run(cmd, timeout=180)
        except subprocess.TimeoutExpired:
            continue
        if res.returncode == 0 and out.exists() and out.stat().st_size > 0:
            log("merged fragments with ffmpeg:", out.name, out.stat().st_size)
            return out
        log("ffmpeg merge failed:", tail(res.stderr, 300))
    return None


def download(url, meta, height):
    if height:
        selector = (
            f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/"
            f"bv*[height<={height}]+ba/"
            f"b[height<={height}][ext=mp4]/"
            f"b[height<={height}]"
        )
        out = WORK / f"out-{height}.mp4"
    else:
        # Sites that do not expose a height (Facebook often does not):
        # take the best single file, else best video+audio, capped by max-filesize.
        selector = (
            "b[protocol^=http][ext=mp4]/b[protocol^=http]/"
            "bv*[protocol^=http]+ba[protocol^=http]/b/bv*+ba"
        )
        out = WORK / "out-best.mp4"
    args = [YTDLP] + BASE_ARGS + [
        "-f", selector,
        "--merge-output-format", "mp4",
        "--max-filesize", str(MAX_BYTES),
        "-o", str(out),
        url,
    ]
    budget = min(300, max(45, remaining() - 120))
    log("download:", height, "budget", int(budget))
    try:
        res = run(args, timeout=budget)
    except subprocess.TimeoutExpired:
        return None, "timed out"
    if res.returncode == 0 and out.exists() and out.stat().st_size > 0:
        return out, ""
    return None, tail(res.stderr) or tail(res.stdout)


def safe_name(title, limit=60):
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", title or "").strip()
    name = re.sub(r"\s+", " ", name)
    return (name[:limit].strip() or "audio")


def send_audio_only(video_path, title, duration):
    """Same job, same chat: pull the sound out of the file we just sent."""
    mp3 = WORK / "audio.mp3"
    try:
        res = run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video_path), "-vn",
             "-c:a", "libmp3lame", "-b:a", "128k", "-metadata", f"title={title[:120]}", str(mp3)],
            timeout=240,
        )
    except Exception as exc:  # noqa: BLE001
        log("audio extract error:", repr(exc))
        say("🎬 الفيديو وصل.\n🔇 بس حصل خطأ وأنا بفصل الصوت، فمفيش ملف صوت المرة دي.")
        return
    if res.returncode != 0 or not mp3.exists() or mp3.stat().st_size == 0:
        log("audio extract failed:", tail(res.stderr, 400))
        say("🎬 الفيديو وصل.\n🔇 بس معرفتش أطلع الصوت لوحده من الفيديو ده.")
        return

    asize = mp3.stat().st_size
    if asize > MAX_BYTES:
        say(
            f"🎬 الفيديو وصل.\n🔇 الصوت لوحده حجمه {human_size(asize)}، أكبر من حد تيليجرام (50 ميجا)، "
            "فمش هبعته بدل ما أبعته ناقص."
        )
        return

    fname = safe_name(title) + ".mp3"
    res = tg(
        "sendAudio",
        {
            "chat_id": CHAT_ID,
            "caption": "🎵 الصوت لوحده (mp3)",
            "title": title[:64],
            "duration": str(int(duration)) if duration else "",
            "filename": fname,
        },
        files={"audio": (fname, mp3.read_bytes(), "audio/mpeg")},
        timeout=420,
    )
    if not res.get("ok"):
        log("sendAudio failed:", json.dumps(res)[:400])
        say("🎬 الفيديو وصل.\n🔇 بس تيليجرام رفض ملف الصوت، فملقيتش طريقة أبعته.")
    else:
        log("audio sent:", asize)


def human_size(n):
    return f"{n / (1024 * 1024):.1f} ميجا"


# ---------------------------------------------------------------- main

def main():
    if not RAW_URL or (not DRY and (not TOKEN or not CHAT_ID)):
        log("missing env")
        sys.exit(1)

    url = RAW_URL.strip()
    if not re.match(r"^https?://", url, re.I):
        stop("اللينك مش مظبوط. ابعتلي لينك كامل يبدأ بـ https://")
    if not supported(url):
        stop("اللينك ده مش من يوتيوب ولا تيك توك ولا فيسبوك، والبوت بيشتغل على التلاتة دول بس.")

    log("url host:", host_of(url))
    meta, err = read_meta(url)
    if not meta:
        stop("❌ معرفتش أقرا الفيديو.\n" + explain(err, url) + "\n\n(تفاصيل فنية في لوج التشغيل.)")

    title = (meta.get("title") or "فيديو").strip()
    duration = meta.get("duration") or 0
    if meta.get("is_live"):
        stop("🔴 ده بث مباشر، والبوت بينزّل فيديوهات مسجّلة بس.")
    if duration and duration > MAX_DURATION:
        mins = int(duration // 60) + (1 if duration % 60 else 0)
        stop(
            f"⏱ الفيديو مدته {mins} دقيقة، والحد الأقصى {MAX_DURATION // 60} دقايق.\n"
            "لو محتاجه، نزّله من جهازك أو قولّي وأنا أرفع الحد."
        )

    heights = video_heights(meta)
    if heights:
        candidates = [h for h in (720, 480, 360, 240) if h <= max(heights)] or [max(heights)]
    else:
        candidates = [None]
    # Last resort: no height filter at all, for sites that do not expose one
    # (TikTok often reports no height on its only format).
    candidates = candidates + [None]

    say(f"⬇️ بدأت أنزّل: {title[:120]}" + (f"\n(المدة {int(duration // 60)}:{int(duration % 60):02d})" if duration else ""))

    file_path = None
    used_height = None
    last_err = ""
    for height in candidates:
        est = estimate(meta, height) if height else None
        if est and est > MAX_BYTES:
            log("skip", height, "estimate", est)
            continue
        if remaining() < 90:
            stop("⏱ التحميل أخد وقت أطول من المسموح في الجلسة الواحدة. جرّب تاني.")
        path, err = download(url, meta, height)
        if not path:
            path = merge_fragments(f"out-{height}" if height else "out-best")
        if path:
            size = path.stat().st_size
            if size <= MAX_BYTES:
                file_path, used_height = path, height
                break
            log("too big after download:", size)
            path.unlink(missing_ok=True)
            last_err = "file too large"
            continue
        last_err = err or last_err
        log("download failed at", height, ":", last_err[-400:])
        if any(s in last_err.lower() for s in ("sign in to confirm", "private video", "video unavailable",
                                               "unsupported url", "unexpected response from webpage")):
            break

    if not file_path:
        if "file too large" in (last_err or "").lower():
            stop(
                "📦 الفيديو أكبر من 50 ميجا حتى بأقل جودة (تيليجرام بيمنع البوتات من ملفات أكبر من 50 ميجا).\n"
                "الطرق البديلة: نزّله من جهازك، أو خلّيني أقسّمه على أجزاء لو عايز."
            )
        stop("❌ معرفتش أنزّل الفيديو.\n" + explain(last_err, url))

    size = file_path.stat().st_size
    source_max = max(heights) if heights else None
    note = ""
    if source_max and used_height and used_height < min(720, source_max):
        note = f"\n📉 نزّلته بجودة {used_height}p عشان الحجم يفضل تحت 50 ميجا (أعلى جودة كانت {source_max}p)."

    caption = f"🎬 {title[:250]}\n📦 {human_size(size)}" + note
    log("uploading", size, "height", used_height)

    data = file_path.read_bytes()
    res = tg(
        "sendVideo",
        {
            "chat_id": CHAT_ID,
            "caption": caption[:1024],
            "supports_streaming": "true",
            "duration": str(int(duration)) if duration else "",
            "width": str(meta.get("width") or ""),
            "height": str(meta.get("height") or ""),
        },
        files={"video": (f"{used_height or 'best'}p.mp4", data, "video/mp4")},
        timeout=420,
    )
    if not res.get("ok"):
        log("sendVideo failed:", json.dumps(res)[:400])
        res2 = tg(
            "sendDocument",
            {"chat_id": CHAT_ID, "caption": caption[:1024]},
            files={"document": (f"{used_height or 'best'}p.mp4", data, "video/mp4")},
            timeout=420,
        )
        if not res2.get("ok"):
            desc = (res2.get("description") or res.get("description") or "").lower()
            if "too big" in desc or "request entity too large" in desc:
                stop(
                    f"📦 الملف حجمه {human_size(size)} وتيليجرام رفضه (الحد 50 ميجا للبوتات).\n"
                    "محتاج جودة أقل أو تقسيم على أجزاء."
                )
            stop("❌ نزّلت الفيديو لكن تيليجرام رفض الاستلام.\n" + (res2.get("description") or "")[:300])

    send_audio_only(file_path, title, duration)
    log("done")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        log("unhandled:", repr(exc))
        say(f"❌ حصل خطأ غير متوقع أثناء التحميل: {repr(exc)[:200]}")
        sys.exit(1)
