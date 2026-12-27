/**
 * Video Grabber - Cloudflare Worker (webhook front door)
 *
 * Receives Telegram updates, checks the link, and dispatches a GitHub Actions
 * workflow that does the real download with yt-dlp and sends the file back.
 *
 * Routes:
 *   POST /tg      Telegram webhook (secret-token header checked)
 *   GET  /setup   one-time: registers the webhook with Telegram (?key=SETUP_KEY)
 *   GET  /status  read-only: getMe + getWebhookInfo (?key=SETUP_KEY)
 *   GET  /        health text
 *
 * Secrets (Worker settings, never in the repo):
 *   TELEGRAM_BOT_TOKEN  from BotFather
 *   TG_WEBHOOK_SECRET   random string Telegram echoes on every update
 *   GH_TOKEN            GitHub token with Actions:write on GITHUB_REPO
 *   SETUP_KEY           random string guarding /setup and /status
 * Vars:
 *   GITHUB_REPO         e.g. "Eslam-Dawam/video-dl-bot"
 *   GITHUB_WORKFLOW     default "download.yml"
 *   GITHUB_REF          default "main"
 *   OWNER_CHAT_ID       optional; when set, other chats are refused
 */

const HELP = [
  "أهلاً 👋",
  "ابعتلي لينك فيديو من يوتيوب أو تيك توك أو فيسبوك، وأنا هنزّله وأبعتهولك هنا كملف.",
  "",
  "الحدود:",
  "• أقصى حجم 50 ميجا (حد تيليجرام)",
  "• أقصى مدة 10 دقايق",
  "• فيديو واحد في المرة",
  "",
  "لو الموقع رفض التحميل أو الفيديو أكبر من كده، هقولك بصراحة والسبب.",
].join("\n");

const NO_LINK = "مفيش لينك في الرسالة. ابعتلي لينك فيديو من يوتيوب أو تيك توك أو فيسبوك.";
const NOT_SUPPORTED =
  "اللينك ده مش من يوتيوب ولا تيك توك ولا فيسبوك. ابعتلي لينك من التلاتة دول وأنا أنزّله.";
const STARTED = "⏳ تمام، استلمت اللينك. بدأت أنزّله، هستنى شوية...";

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    try {
      if (url.pathname === "/tg") {
        if (request.method !== "POST") return new Response("method not allowed", { status: 405 });
        return await onUpdate(request, env, ctx);
      }
      if (url.pathname === "/setup") return await onSetup(env, url);
      if (url.pathname === "/status") return await onStatus(env, url);
      return new Response("video-dl-bot ok", { status: 200 });
    } catch (err) {
      return json({ ok: false, error: String((err && err.message) || err) }, 500);
    }
  },
};

async function onUpdate(request, env, ctx) {
  const secret = request.headers.get("x-telegram-bot-api-secret-token");
  if (env.TG_WEBHOOK_SECRET && secret !== env.TG_WEBHOOK_SECRET) {
    return new Response("forbidden", { status: 403 });
  }

  let update;
  try {
    update = await request.json();
  } catch {
    return new Response("bad json", { status: 400 });
  }

  const msg = update.message || update.edited_message || update.channel_post;
  if (!msg || !msg.chat) return ok();

  const chatId = msg.chat.id;
  if (env.OWNER_CHAT_ID && String(chatId) !== String(env.OWNER_CHAT_ID)) {
    ctx.waitUntil(sendMessage(env, chatId, "البوت ده خاص."));
    return ok();
  }

  const text = String(msg.text || msg.caption || "").trim();
  if (!text) {
    ctx.waitUntil(sendMessage(env, chatId, NO_LINK));
    return ok();
  }
  if (/^\/(start|help|id)\b/i.test(text)) {
    const body = /^\/id\b/i.test(text) ? `chat id: ${chatId}` : HELP;
    ctx.waitUntil(sendMessage(env, chatId, body));
    return ok();
  }

  const link = firstLink(text);
  if (!link) {
    ctx.waitUntil(sendMessage(env, chatId, NO_LINK));
    return ok();
  }
  if (!isSupported(link)) {
    ctx.waitUntil(sendMessage(env, chatId, NOT_SUPPORTED));
    return ok();
  }

  const repo = env.GITHUB_REPO;
  const workflow = env.GITHUB_WORKFLOW || "download.yml";
  if (!repo || !env.GH_TOKEN) {
    ctx.waitUntil(sendMessage(env, chatId, "البوت لسه بيتظبط على السيرفر. جرّب تاني بعد شوية."));
    return ok();
  }

  // One download at a time: GitHub cancels an older queued run in the same
  // concurrency group, which would drop a link without telling anyone. So
  // check first and say so plainly instead of queueing into a silent drop.
  const busy = await fetch(
    `https://api.github.com/repos/${repo}/actions/runs?per_page=5`,
    {
      headers: {
        Authorization: `Bearer ${env.GH_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "video-grabber-worker",
      },
    }
  );
  if (busy.ok) {
    const runs = await busy.json();
    const active = (runs.workflow_runs || []).some(
      (r) => r.status === "queued" || r.status === "in_progress" || r.status === "waiting"
    );
    if (active) {
      ctx.waitUntil(
        sendMessage(env, chatId, "في فيديو بيتحمّل دلوقتي. ابعت اللينك ده تاني أول ما يخلص، عشان مفيش اتنين في نفس الوقت.")
      );
      return ok();
    }
  }

  const res = await fetch(
    `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GH_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
        "User-Agent": "video-grabber-worker",
      },
      body: JSON.stringify({
        ref: env.GITHUB_REF || "main",
        inputs: {
          chat_id: String(chatId),
          url: link,
          request_id: String(Date.now()),
        },
      }),
    }
  );

  if (res.status === 204) {
    ctx.waitUntil(sendMessage(env, chatId, STARTED));
  } else {
    const detail = (await res.text()).slice(0, 300);
    console.log("dispatch failed", res.status, detail);
    ctx.waitUntil(
      sendMessage(
        env,
        chatId,
        `مش عارف أبدأ التحميل دلوقتي (خطأ في التشغيل: ${res.status}). جرّب تاني بعد شوية.`
      )
    );
  }
  return ok();
}

async function onSetup(env, url) {
  if (!env.SETUP_KEY || url.searchParams.get("key") !== env.SETUP_KEY) {
    return new Response("forbidden", { status: 403 });
  }
  if (!env.TELEGRAM_BOT_TOKEN) return json({ ok: false, error: "missing TELEGRAM_BOT_TOKEN" }, 500);

  const hook = `${url.origin}/tg`;
  const me = await tg(env, "getMe", {});
  const set = await tg(env, "setWebhook", {
    url: hook,
    secret_token: env.TG_WEBHOOK_SECRET || undefined,
    allowed_updates: ["message", "edited_message"],
    drop_pending_updates: true,
    max_connections: 1,
  });
  return json({ hook, me: me && me.result, set });
}

async function onStatus(env, url) {
  if (!env.SETUP_KEY || url.searchParams.get("key") !== env.SETUP_KEY) {
    return new Response("forbidden", { status: 403 });
  }
  const me = await tg(env, "getMe", {});
  const info = await tg(env, "getWebhookInfo", {});
  return json({ me: me && me.result, webhook: info && info.result });
}

function firstLink(text) {
  const m = text.match(/https?:\/\/[^\s<>"']+/i);
  if (!m) return null;
  return m[0].replace(/[)\],.;!?]+$/, "");
}

const HOSTS = [
  "youtube.com",
  "youtu.be",
  "youtube-nocookie.com",
  "tiktok.com",
  "facebook.com",
  "fb.watch",
  "fb.com",
];

function isSupported(link) {
  let host;
  try {
    host = new URL(link).hostname.toLowerCase();
  } catch {
    return false;
  }
  return HOSTS.some((h) => host === h || host.endsWith("." + h));
}

async function sendMessage(env, chatId, text) {
  const r = await tg(env, "sendMessage", {
    chat_id: chatId,
    text,
    disable_web_page_preview: true,
  });
  if (!r || !r.ok) console.log("sendMessage failed", JSON.stringify(r).slice(0, 300));
  return r;
}

async function tg(env, method, payload) {
  const res = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  let body = null;
  try {
    body = await res.json();
  } catch {
    body = { ok: false, status: res.status };
  }
  return body;
}

function ok() {
  return new Response("ok", { status: 200 });
}

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj, null, 2), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
