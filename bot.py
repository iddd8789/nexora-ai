#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NEXORA AI - Telegram bot powered by Gemini.

Features
- Chat with conversation context (per chat, bounded history).
- Voice messages -> Gemini (speech understanding) -> text answer.
- PDF documents -> Gemini reads/analyses them.
- Images -> Gemini vision.
- /clear resets the conversation, /settings picks reply style (concise / detailed).

Env vars
- BOT_TOKEN        Telegram bot token from BotFather (required)
- GEMINI_API_KEY   Google AI Studio API key (required)
- GEMINI_MODEL     model id (default: gemini-3.5-flash-lite)
- MAX_HISTORY_TURNS  how many turns to keep per chat (default 12)
- PORT             port for the health endpoint (Render sets it)
- SMART_ENABLED    "1" (default) to run Smart Mode; "0" to switch it off
- SMART_CONFIG_PATH where the Smart Mode settings JSON lives (default /tmp)
- SMART_GIST_ID / SMART_GITHUB_TOKEN  optional durable storage for the settings

Smart Mode (business replies on a connected Telegram Business account) lives in
the smart_mode package and is wired in below.
"""

import base64
import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nexora")

BOT_TOKEN = (os.environ.get("BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
GEMINI_API_KEY = (os.environ.get("GEMINI_API_KEY") or "").strip()
MODEL = (os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip()
MAX_HISTORY_TURNS = int(os.environ.get("MAX_HISTORY_TURNS") or "12")
PORT = int(os.environ.get("PORT") or "10000")

TG_BASE = (os.environ.get("TG_API_BASE") or "https://api.telegram.org").rstrip("/")
TG = "%s/bot%s" % (TG_BASE, BOT_TOKEN)
GEMINI = "https://generativelanguage.googleapis.com/v1beta"
TG_MAX = 4000  # Telegram message limit is 4096; leave room

COMMANDS = [
    ("start", "تشغيل البوت"),
    ("smart", "Smart Mode — الرد الآلي على حسابك"),
    ("mode", "رد تلقائي أو اقتراحات"),
    ("rules", "الردود المخصصة"),
    ("status", "حالة Smart Mode"),
    ("setup", "طريقة توصيل حسابك"),
    ("help", "عرض المساعدة"),
    ("clear", "مسح المحادثة"),
    ("about", "معلومات عن البوت"),
    ("settings", "إعدادات البوت"),
]

WELCOME = (
    "أهلاً بيك في NEXORA AI ⚡\n"
    "مساعد ذكي بيشتغل على Gemini.\n\n"
    "ابعتلي أي سؤال، أو صوت، أو صورة، أو ملف PDF وأنا أرد عليك.\n\n"
    "الأوامر:\n"
    "/help المساعدة\n"
    "/clear مسح المحادثة\n"
    "/settings إعدادات الرد\n"
    "/about معلومات عن البوت"
)

HELP_TEXT = (
    "إزاي تستخدمني:\n"
    "• اكتب أي سؤال وأنا أرد عليك.\n"
    "• ابعت رسالة صوتية وأنا أسمعها وأرد.\n"
    "• ابعت صورة وأنا أقولك فيها إيه.\n"
    "• ابعت ملف PDF وأنا أقراه وألخصه.\n"
    "• أنا فاكر سياق المحادثة لحد ما تمسحها بـ /clear.\n\n"
    "الأوامر:\n"
    "/start تشغيل البوت\n"
    "/help عرض المساعدة\n"
    "/clear مسح المحادثة\n"
    "/about معلومات عن البوت\n"
    "/settings إعدادات البوت (أسلوب الرد: مختصر أو مفصل)\n\n"
    "Smart Mode (الرد على حسابك):\n"
    "/setup توصيل حسابك\n"
    "/smart الإعدادات\n"
    "/mode رد تلقائي أو اقتراحات\n"
    "/rules الردود المخصصة\n"
    "/search البحث في جوجل (مدفوع)\n"
    "/links قراءة اللينكات"
)

ABOUT_TEXT = (
    "⚡ NEXORA AI\n"
    "Your Smart AI Assistant\n\n"
    "مساعد ذكي على تليجرام، مدعوم بموديل Gemini من جوجل.\n\n"
    "بيقدر يعمل إيه:\n"
    "• الرد على جميع الرسائل\n"
    "• محادثة ذكية مدعومة بـ Gemini\n"
    "• ترجمة كل اللغات\n"
    "• كتابة المقالات والمنشورات\n"
    "• كتابة وشرح الأكواد البرمجية\n"
    "• شرح وحل الأسئلة\n"
    "• توليد الأفكار والإبداع\n"
    "• تلخيص النصوص الطويلة\n"
    "• الإجابة عن الأسئلة والمعلومات\n\n"
    "وكمان بيفهم الرسائل الصوتية والصور وملفات PDF، وبيفتكر سياق المحادثة.\n"
    "استخدم /settings عشان تختار أسلوب الرد، و /clear عشان تبدأ من جديد."
)

SYSTEM_PROMPT = (
    "أنت NEXORA AI، مساعد ذكي ودود بيتكلم مع المستخدم على تليجرام. "
    "قدراتك: الرد على جميع الرسائل، محادثة ذكية، ترجمة كل اللغات، كتابة المقالات والمنشورات، "
    "كتابة وشرح الأكواد البرمجية، شرح وحل الأسئلة، توليد الأفكار والإبداع، تلخيص النصوص الطويلة، "
    "والإجابة عن الأسئلة والمعلومات. "
    "لو الطلب محتاج ترجمة، ترجم للنهاية من غير ما تسيب أي جزء. لو الطلب كود، اكتبه في بلوك كود واضح واشرحه. "
    "ردّ بنفس لغة المستخدم (عربي أو إنجليزي) وبأسلوب طبيعي ومباشر. "
    "لو المستخدم بعتلك صوت أو صورة أو ملف PDF، افهم محتواه ورد على اللي بيسأل عنه. "
    "ماتخترعش معلومات، ولو مش متأكد قول إنك مش متأكد. "
    "استخدم تنسيق بسيط ينفع على تليجرام (من غير جداول أو ماركداون معقد)."
)

STYLE_PROMPTS = {
    "concise": "أسلوب الرد: مختصر. خليك مركز، إجابة قصيرة ومفيدة في أقصر عدد جمل ممكن.",
    "detailed": "أسلوب الرد: مفصل. اشرح بالتفصيل، مع أمثلة وخطوات لو الموضوع محتاج.",
}

STYLE_LABELS = {"concise": "مختصر", "detailed": "مفصل"}

# per-chat state: {"history": [contents...], "style": "concise"}
STATE = {}
STATE_LOCK = threading.Lock()


def state_for(chat_id):
    with STATE_LOCK:
        st = STATE.get(chat_id)
        if st is None:
            st = {"history": [], "style": "concise"}
            STATE[chat_id] = st
        return st


# ---------------------------------------------------------------- Telegram API
def tg(method, **params):
    try:
        body = json.dumps(params, ensure_ascii=False).encode("utf-8")
        r = requests.post(
            "%s/%s" % (TG, method),
            data=body,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=90,
        )
        data = r.json()
        if not data.get("ok"):
            log.warning("telegram %s failed: %s", method, str(data)[:300])
        return data
    except Exception as exc:  # noqa: BLE001
        log.warning("telegram %s error: %s", method, exc)
        return {"ok": False, "description": str(exc)}


def send_message(chat_id, text, reply_markup=None, reply_to=None):
    text = (text or "").strip() or "…"
    chunks = [text[i:i + TG_MAX] for i in range(0, len(text), TG_MAX)]
    for idx, chunk in enumerate(chunks):
        params = {"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True}
        if reply_markup and idx == len(chunks) - 1:
            params["reply_markup"] = reply_markup
        if reply_to and idx == 0:
            params["reply_to_message_id"] = reply_to
            params["allow_sending_without_reply"] = True
        tg("sendMessage", **params)


def typing(chat_id):
    tg("sendChatAction", chat_id=chat_id, action="typing")


def get_file_bytes(file_id):
    info = tg("getFile", file_id=file_id)
    path = (info.get("result") or {}).get("file_path")
    if not path:
        return None
    url = "%s/file/bot%s/%s" % (TG_BASE, BOT_TOKEN, path)
    r = requests.get(url, timeout=120)
    if r.status_code != 200:
        log.warning("file download failed %s", r.status_code)
        return None
    return r.content


# ------------------------------------------------------------------ Gemini API
def gemini_generate(contents):
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.7, "maxOutputTokens": 2048},
    }
    r = requests.post(
        "%s/models/%s:generateContent" % (GEMINI, MODEL),
        headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
        json=payload,
        timeout=90,
    )
    if r.status_code != 200:
        log.warning("gemini %s: %s", r.status_code, r.text[:500])
        if r.status_code == 429:
            return None, "الخدمة مزحومة شوية دلوقتي 😅 جرّب تاني بعد لحظات."
        if r.status_code in (400, 403, 404):
            return None, "حصلت مشكلة في إعدادات المساعد دلوقتي. جرّب تاني بعد شوية."
        return None, "حصل خطأ غير متوقع. جرّب تاني."
    data = r.json()
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts).strip()
    except (KeyError, IndexError, TypeError):
        log.warning("gemini empty response: %s", str(data)[:400])
        block = (data.get("promptFeedback") or {}).get("blockReason")
        if block:
            return None, "معلش، مش قادر أرد على الطلب ده. جرّب تصيغه بشكل تاني."
        return None, "معلش، مردّيتش. جرّب تاني."
    return text or "…", None


class LiveReply:
    """Sends the first chunk as a message, then edits it as more text streams in."""

    EDIT_EVERY = 1.2  # seconds between edits
    TYPING_EVERY = 4.0

    def __init__(self, chat_id, reply_to=None):
        self.chat_id = chat_id
        self.reply_to = reply_to
        self.message_id = None
        self.sent = ""
        self.last_edit = 0.0
        self.last_typing = time.time()

    def _keep_typing(self):
        if time.time() - self.last_typing > self.TYPING_EVERY:
            typing(self.chat_id)
            self.last_typing = time.time()

    def update(self, text, force=False):
        text = (text or "").strip()
        if not text:
            return
        self._keep_typing()
        if not force and time.time() - self.last_edit < self.EDIT_EVERY:
            return
        chunk = text[:TG_MAX]
        if chunk == self.sent:
            return
        if self.message_id is None:
            res = tg(
                "sendMessage",
                chat_id=self.chat_id,
                text=chunk,
                disable_web_page_preview=True,
                reply_to_message_id=self.reply_to,
                allow_sending_without_reply=True,
            )
            self.message_id = (res.get("result") or {}).get("message_id")
        else:
            tg(
                "editMessageText",
                chat_id=self.chat_id,
                message_id=self.message_id,
                text=chunk,
                disable_web_page_preview=True,
            )
        self.sent = chunk
        self.last_edit = time.time()

    def finish(self, text):
        text = (text or "").strip() or "…"
        if self.message_id is None:
            send_message(self.chat_id, text, reply_to=self.reply_to)
            return
        first = text[:TG_MAX]
        if first != self.sent:
            tg(
                "editMessageText",
                chat_id=self.chat_id,
                message_id=self.message_id,
                text=first,
                disable_web_page_preview=True,
            )
        for i in range(TG_MAX, len(text), TG_MAX):
            tg("sendMessage", chat_id=self.chat_id, text=text[i:i + TG_MAX], disable_web_page_preview=True)


def gemini_stream(contents, on_text):
    """Stream tokens from Gemini; calls on_text(accumulated) as text arrives."""
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.7, "maxOutputTokens": 2048},
    }
    try:
        r = requests.post(
            "%s/models/%s:streamGenerateContent?alt=sse" % (GEMINI, MODEL),
            headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
            json=payload,
            stream=True,
            timeout=(10, 90),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("gemini stream connect failed: %s", exc)
        return "", "connect"
    if r.status_code != 200:
        log.warning("gemini stream %s: %s", r.status_code, r.text[:400])
        return "", "status %s" % r.status_code
    acc = ""
    try:
        for raw in r.iter_lines(decode_unicode=False):
            if not raw:
                continue
            if isinstance(raw, bytes):
                line = raw.decode("utf-8", "replace").strip()
            else:
                line = str(raw).strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except ValueError:
                continue
            for cand in obj.get("candidates") or []:
                for part in (cand.get("content") or {}).get("parts") or []:
                    piece = part.get("text")
                    if piece:
                        acc += piece
                        on_text(acc)
    except Exception as exc:  # noqa: BLE001
        log.warning("gemini stream read failed: %s", exc)
        return acc, "read"
    finally:
        r.close()
    return acc.strip(), None


def build_parts(text, media):
    """media: list of (mime_type, bytes)."""
    parts = []
    if text:
        parts.append({"text": text})
    for mime, blob in media:
        parts.append({
            "inline_data": {
                "mime_type": mime,
                "data": base64.b64encode(blob).decode("ascii"),
            }
        })
    return parts


def answer(chat_id, text, media, style, reply_to=None):
    st = state_for(chat_id)
    contents = list(st["history"])
    contents.append({"role": "user", "parts": build_parts(text, media)})
    if style == "detailed":
        contents.append({"role": "user", "parts": [{"text": STYLE_PROMPTS["detailed"]}]})
    elif style == "concise":
        contents.append({"role": "user", "parts": [{"text": STYLE_PROMPTS["concise"]}]})

    typing(chat_id)
    live = LiveReply(chat_id, reply_to)
    reply, err = gemini_stream(contents, live.update)
    if not reply:
        # streaming failed or came back empty: fall back to a single request
        reply, err2 = gemini_generate(contents)
        if err2:
            if live.message_id:
                live.finish("معلش، حصل خطأ وأنا بكتب الرد. جرّب تاني.")
            else:
                send_message(chat_id, err2, reply_to=reply_to)
            return
    live.finish(reply)

    # keep history without the style nudge and with light media placeholders
    hist = st["history"]
    hist.append({"role": "user", "parts": build_parts(text or ("[مرفق]" if media else ""), [])})
    hist.append({"role": "model", "parts": [{"text": reply}]})
    if len(hist) > MAX_HISTORY_TURNS * 2:
        del hist[: len(hist) - MAX_HISTORY_TURNS * 2]


# --------------------------------------------------------------- bot handlers
def settings_keyboard(style):
    def label(key):
        return ("✅ " if style == key else "") + STYLE_LABELS[key]

    return {
        "inline_keyboard": [
            [{"text": label("concise"), "callback_data": "style:concise"}],
            [{"text": label("detailed"), "callback_data": "style:detailed"}],
        ]
    }


def settings_text(style):
    return (
        "⚙️ إعدادات البوت\n\n"
        "أسلوب الرد الحالي: %s\n\n"
        "اختار أسلوب الرد اللي تحبه:"
        % STYLE_LABELS.get(style, "مختصر")
    )


def handle_command(chat_id, text, reply_to=None):
    st = state_for(chat_id)
    cmd = text.split()[0].split("@")[0].lower()

    if cmd == "/start":
        send_message(chat_id, WELCOME)
    elif cmd == "/help":
        send_message(chat_id, HELP_TEXT)
    elif cmd == "/about":
        send_message(chat_id, ABOUT_TEXT)
    elif cmd == "/clear":
        st["history"] = []
        send_message(chat_id, "تم مسح المحادثة ✅\nنبدأ من جديد، اسألني أي حاجة.")
    elif cmd == "/settings":
        send_message(chat_id, settings_text(st["style"]), reply_markup=settings_keyboard(st["style"]))
    else:
        send_message(chat_id, "مش فاهم الأمر ده. اكتب /help عشان تشوف الأوامر المتاحة.")
    return True


def handle_message(msg):
    chat_id = (msg.get("chat") or {}).get("id")
    if not chat_id:
        return
    st = state_for(chat_id)
    reply_to = msg.get("message_id")
    typing(chat_id)  # show activity immediately, before any file download

    text = msg.get("text") or msg.get("caption") or ""
    if text.startswith("/"):
        handle_command(chat_id, text, reply_to=reply_to)
        return

    media = []
    note = ""

    if msg.get("voice") or msg.get("audio"):
        audio = msg.get("voice") or msg.get("audio")
        blob = get_file_bytes(audio["file_id"])
        if not blob:
            send_message(chat_id, "معلش، مش قادر أحمّل الرسالة الصوتية. جرّب تبعتاها تاني.", reply_to=reply_to)
            return
        media.append((audio.get("mime_type") or "audio/ogg", blob))
        text = text or "اسمع الرسالة الصوتية دي ورد على اللي فيها."
        note = "[رسالة صوتية]"
    elif msg.get("photo"):
        photo = msg["photo"][-1]
        blob = get_file_bytes(photo["file_id"])
        if not blob:
            send_message(chat_id, "معلش، مش قادر أحمّل الصورة. جرّب تبعتاها تاني.", reply_to=reply_to)
            return
        media.append(("image/jpeg", blob))
        text = text or "شوف الصورة دي وقولي فيها إيه ورد على اللي مكتوب فيها."
        note = "[صورة]"
    elif msg.get("document"):
        doc = msg["document"]
        mime = (doc.get("mime_type") or "").lower()
        if mime != "application/pdf" and not (doc.get("file_name") or "").lower().endswith(".pdf"):
            send_message(chat_id, "دلوقتي بقدر أقرا ملفات PDF بس. ابعتلي الملف بصيغة PDF.", reply_to=reply_to)
            return
        blob = get_file_bytes(doc["file_id"])
        if not blob:
            send_message(chat_id, "معلش، مش قادر أحمّل الملف. جرّب تبعته تاني.", reply_to=reply_to)
            return
        media.append(("application/pdf", blob))
        text = text or "اقرا ملف الـ PDF ده ولخّصهولي، ورد على أي سؤال فيه."
        note = "[ملف PDF: %s]" % (doc.get("file_name") or "document.pdf")

    if not text and not media:
        send_message(chat_id, "ابعتلي رسالة نصية أو صوت أو صورة أو ملف PDF وأنا أرد عليك.", reply_to=reply_to)
        return

    # text-only turn keeps the real text in history; media turns keep a placeholder
    answer(chat_id, text, media, st["style"], reply_to=reply_to)


def handle_callback(cb):
    data = cb.get("data") or ""
    msg = cb.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    message_id = msg.get("message_id")
    tg("answerCallbackQuery", callback_query_id=cb.get("id"))
    if not data.startswith("style:") or not chat_id:
        return
    style = data.split(":", 1)[1]
    if style not in STYLE_LABELS:
        return
    st = state_for(chat_id)
    st["style"] = style
    tg(
        "editMessageText",
        chat_id=chat_id,
        message_id=message_id,
        text=settings_text(style) + "\n\nتم الحفظ ✅",
        reply_markup=settings_keyboard(style),
    )


# ---------------------------------------------------------------- Smart Mode
SMART = None


def start_smart_mode():
    """Start the Business-bot layer; a failure here must never stop the bot."""
    global SMART
    if (os.environ.get("SMART_ENABLED") or "1").strip() in ("0", "false", "no"):
        log.info("smart mode disabled by env")
        return None
    try:
        from smart_mode import SmartRuntime

        SMART = SmartRuntime(api=tg, config_path=os.environ.get("SMART_CONFIG_PATH"))
        SMART.start()
        log.info("smart mode ready (%s)", SMART.health())
    except Exception as exc:  # noqa: BLE001
        SMART = None
        log.exception("smart mode failed to start: %s", exc)
    return SMART


def register_commands():
    if not BOT_TOKEN:
        return
    tg("setMyCommands", commands=[{"command": c, "description": d} for c, d in COMMANDS])


def poll_forever():
    offset = 0
    log.info("polling started (model=%s)", MODEL)
    while True:
        try:
            r = requests.get(
                "%s/getUpdates" % TG,
                params={
                    "offset": offset,
                    "timeout": 50,
                    "allowed_updates": json.dumps(
                        [
                            "message",
                            "callback_query",
                            "business_connection",
                            "business_message",
                            "edited_business_message",
                            "deleted_business_messages",
                        ]
                    ),
                },
                timeout=70,
            )
            data = r.json()
            if not data.get("ok"):
                log.warning("getUpdates: %s", str(data)[:200])
                time.sleep(3)
                continue
            for upd in data.get("result", []):
                offset = upd["update_id"] + 1
                try:
                    if SMART is not None:
                        try:
                            if SMART.handle_update(upd):
                                continue
                        except Exception as exc:  # noqa: BLE001
                            log.exception("smart update failed: %s", exc)
                    if "message" in upd:
                        handle_message(upd["message"])
                    elif "callback_query" in upd:
                        handle_callback(upd["callback_query"])
                except Exception as exc:  # noqa: BLE001
                    log.exception("update failed: %s", exc)
        except Exception as exc:  # noqa: BLE001
            log.warning("poll error: %s", exc)
            time.sleep(3)


# ------------------------------------------------------------- health endpoint
class Health(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        extra = ""
        if SMART is not None:
            try:
                extra = "\n" + SMART.health()
            except Exception:  # noqa: BLE001
                extra = "\nsmart: error"
        body = ("NEXORA AI is running" + extra).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # silence access logs
        return


def main():
    if not BOT_TOKEN:
        log.error("BOT_TOKEN is missing")
        raise SystemExit(1)
    if not GEMINI_API_KEY:
        log.error("GEMINI_API_KEY is missing")
        raise SystemExit(1)
    register_commands()
    start_smart_mode()
    threading.Thread(target=poll_forever, daemon=True).start()
    log.info("health endpoint on :%s", PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Health).serve_forever()


if __name__ == "__main__":
    main()
