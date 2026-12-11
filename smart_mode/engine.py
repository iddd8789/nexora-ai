"""Smart Mode engine: turns one incoming business message into a reply, a
suggestion card in the owner's control chat, or nothing at all.

The engine never talks to Telegram directly. It asks a ``transport`` to send as
the business account and a ``notifier`` to post in the control chat, so the
whole flow is testable with fakes.
"""
from __future__ import annotations

import logging
import secrets
import time

from . import ai as ai_module
from .config import bump_stat, remember
from .persona import detect_language
from .policy import Decision, Event, decide

log = logging.getLogger("smart_mode.engine")

CARD_PREVIEW = 500


class Engine:
    def __init__(
        self,
        cfg,
        save_cb,
        limiter,
        transport,
        notifier,
        ai_generate=None,
        now_fn=time.time,
    ):
        self.cfg = cfg
        self._save = save_cb
        self.limiter = limiter
        self.transport = transport      # .send(chat_id, text, reply_to=None) -> (ok, error)
        self.notifier = notifier        # .send(owner, text, keyboard) / .edit(...) / .answer(...)
        self._ai_generate = ai_generate or self._default_ai
        self._now = now_fn
        self.paused = {}                # chat_id -> ts until which we stay quiet
        self.pending = {}               # token -> suggestion record
        self.edit_wait = {}             # owner_id -> token waiting for new text
        self.last_send = {}             # chat_id -> ts of our last automatic send
        self.api_key = ""
        self.model = "gemini-3.5-flash-lite"

    # ------------------------------------------------------------------- utils
    def save(self):
        if self._save:
            try:
                self._save()
            except Exception as exc:  # noqa: BLE001
                log.warning("config save failed: %s", exc)

    def _default_ai(self, cfg, event, history):
        return ai_module.generate(
            cfg,
            event,
            history,
            api_key=self.api_key,
            model=self.model,
        )

    def _history(self, chat_id):
        if not hasattr(self.transport, "recent"):
            return []
        try:
            return self.transport.recent(chat_id, int(self.cfg.get("context_messages") or 0)) or []
        except Exception as exc:  # noqa: BLE001
            log.warning("history fetch failed: %s", exc)
            return []

    # --------------------------------------------------------------- decisions
    def on_incoming(self, event: Event) -> Decision:
        now = self._now()
        chat_id = event.chat_id
        sender_key = str(event.sender_id)
        event.is_first_contact = sender_key not in (self.cfg.get("known_senders") or [])
        decision = decide(
            self.cfg,
            event,
            now,
            limiter=self.limiter,
            paused_until=self.paused.get(chat_id),
        )
        bump_stat(self.cfg, "received")
        remember(self.cfg, "known_senders", sender_key, 1000)

        if decision.action == "ignore":
            bump_stat(self.cfg, "ignored")
            bump_stat(self.cfg, "ignored_" + decision.reason)
            self.save()
            log.info("ignore chat=%s sender=%s reason=%s", chat_id, event.sender_id, decision.reason)
            return decision

        if decision.action == "rule":
            ok, error = self.deliver(event, decision.rule["reply"], source="rule")
            if not ok and error:
                self._warn_owner(event, error)
        elif decision.action == "welcome":
            ok, error = self.deliver(event, self.cfg["welcome"]["text"], source="welcome")
            if ok:
                remember(self.cfg, "welcomed", sender_key, 500)
            elif error:
                self._warn_owner(event, error)
        else:
            reply, error, meta = self._draft(event)
            if reply and decision.action == "auto":
                ok, send_error = self.deliver(event, reply, source="ai")
                if not ok and send_error:
                    self._warn_owner(event, send_error)
            else:
                note = None
                if error:
                    note = "⚠️ مقدرتش أجهز رد تلقائي (%s). اكتب ردك بنفسك:" % error
                self.suggest(event, reply, note=note, meta=meta)
        self.save()
        return decision

    def on_outgoing(self, chat_id, now=None):
        """The owner replied himself: stay quiet in that chat for a while."""
        minutes = int(self.cfg.get("manual_pause_minutes") or 0)
        if minutes <= 0:
            return
        now = self._now() if now is None else now
        self.paused[chat_id] = now + minutes * 60
        bump_stat(self.cfg, "manual_pauses")

    def _warn_owner(self, event, error):
        owner = self.cfg.get("owner_id")
        if not owner:
            return
        who = event.sender_name or str(event.sender_id)
        text = "⚠️ مقدرتش أبعت رد في محادثة %s.\nالسبب: %s" % (who, error)
        if "24" in error or "too old" in error.lower() or "reply" in error.lower():
            text += "\n(تليجرام بيسمح بالرد على المحادثات اللي فيها رسالة واردة في آخر 24 ساعة بس.)"
        self.notifier.send(owner, text)

    @staticmethod
    def _split_result(result):
        """Accept (text, error) or (text, error, meta) from the AI layer."""
        meta = {}
        if isinstance(result, (tuple, list)):
            reply = result[0] if result else None
            error = result[1] if len(result) > 1 else None
            if len(result) > 2 and isinstance(result[2], dict):
                meta = result[2]
            return reply, error, meta
        return result, None, meta

    def _draft(self, event):
        history = self._history(event.chat_id)
        try:
            result = self._ai_generate(self.cfg, event, history)
        except Exception as exc:  # noqa: BLE001
            log.warning("ai generate failed: %s", exc)
            return None, "error", {}
        reply, error, meta = self._split_result(result)
        if not reply:
            bump_stat(self.cfg, "ai_failures")
            return None, error or "empty", meta
        bump_stat(self.cfg, "ai_drafts")
        if meta.get("sources"):
            bump_stat(self.cfg, "ai_grounded")
        return reply, None, meta

    # ---------------------------------------------------------------- delivery
    def deliver(self, event, text, source="manual", reply_to=None):
        """Send ``text`` in ``event.chat_id`` as the business account."""
        text = (text or "").strip()
        if not text:
            return False, "empty_text"
        now = self._now()
        chat_id = event.chat_id
        ok, why = self.limiter.check_send(chat_id, now)
        if not ok:
            bump_stat(self.cfg, "rate_" + why)
            log.info("send blocked (%s) for chat %s", why, chat_id)
            return False, ""
        gap = int((self.cfg.get("limits") or {}).get("min_gap_seconds") or 0)
        last = self.last_send.get(chat_id)
        if gap and last and now - last < gap:
            bump_stat(self.cfg, "gap_blocked")
            log.info("send blocked by min gap in chat %s", chat_id)
            return False, ""
        try:
            sent, error = self.transport.send(chat_id, text, reply_to=reply_to or event.message_id)
        except Exception as exc:  # noqa: BLE001
            bump_stat(self.cfg, "send_failures")
            log.warning("send raised for chat %s: %s", chat_id, exc)
            return False, str(exc)
        if not sent:
            bump_stat(self.cfg, "send_failures")
            log.warning("send refused for chat %s: %s", chat_id, error)
            return False, error
        self.limiter.record_send(chat_id, now)
        self.last_send[chat_id] = now
        self.paused[chat_id] = now + 60  # short cooldown so we don't double-text
        bump_stat(self.cfg, "sent_" + source)
        self.save()
        log.info("sent %s reply to chat %s (%s chars)", source, chat_id, len(text))
        return True, ""

    # ------------------------------------------------------------- suggestions
    def suggest(self, event, reply, note=None, meta=None):
        ok, why = self.limiter.check_suggestion()
        if not ok:
            bump_stat(self.cfg, "rate_" + why)
            self.save()
            return None
        owner = self.cfg.get("owner_id")
        if not owner:
            return None
        token = secrets.token_hex(4)
        record = {
            "token": token,
            "chat_id": event.chat_id,
            "message_id": event.message_id,
            "sender_id": event.sender_id,
            "sender_name": event.sender_name,
            "sender_username": event.sender_username,
            "incoming": (event.text or "")[:CARD_PREVIEW],
            "reply": reply or "",
            "note": note or "",
            "meta": meta or {},
            "created": self._now(),
            "state": "pending",
        }
        message_id = self.notifier.send(owner, self.card_text(record), self.card_keyboard(record))
        if message_id:
            record["card_message_id"] = message_id
            self.pending[token] = record
            self.limiter.record_suggestion()
            bump_stat(self.cfg, "suggested")
        self.save()
        return token

    def card_text(self, record):
        lines = []
        if record.get("note"):
            lines.append(record["note"])
        who = record.get("sender_name") or "شخص"
        handle = ("@" + record["sender_username"]) if record.get("sender_username") else str(record.get("sender_id"))
        lines.append("💬 رسالة من %s (%s)" % (who, handle))
        lines.append(record.get("incoming") or "[مرفق]")
        lines.append("")
        if record.get("reply"):
            lines.append("🤖 رد مقترح:")
            lines.append(record["reply"])
        else:
            lines.append("✏️ اكتب الرد بنفسك.")
        meta = record.get("meta") or {}
        sources = meta.get("sources") or []
        if sources:
            lines.append("")
            lines.append("🔎 المصادر:")
            for source in sources[:3]:
                lines.append("• %s — %s" % (source.get("title") or source.get("uri"), source.get("uri")))
        if meta.get("fallback"):
            lines.append("")
            lines.append("ℹ️ البحث في جوجل مش متاح على الخطة الحالية، فالرد ده من غير بحث.")
        return "\n".join(lines)

    def card_keyboard(self, record):
        token = record["token"]
        return {
            "inline_keyboard": [
                [{"text": "✅ إرسال", "callback_data": "sm:s:" + token}],
                [
                    {"text": "✏️ تعديل", "callback_data": "sm:e:" + token},
                    {"text": "🗑 تجاهل", "callback_data": "sm:x:" + token},
                ],
                [{"text": "⏸ إيقاف الرد في المحادثة دي", "callback_data": "sm:p:" + token}],
            ]
        }

    def _refresh_card(self, record, extra=""):
        message_id = record.get("card_message_id")
        owner = self.cfg.get("owner_id")
        if not message_id or not owner:
            return
        text = self.card_text(record)
        if extra:
            text += "\n\n" + extra
        self.notifier.edit(owner, message_id, text, self.card_keyboard(record))

    # -------------------------------------------------------------- callbacks
    def handle_callback(self, callback_id, data):
        """Handle a button press from a suggestion card. True when handled."""
        parts = (data or "").split(":")
        if len(parts) != 3 or parts[0] != "sm":
            return False
        action, token = parts[1], parts[2]
        record = self.pending.get(token)
        if record is None:
            self.notifier.answer(callback_id, "الاقتراح ده قديم، مبقاش متاح.")
            return True
        if record.get("state") != "pending" and action != "p":
            self.notifier.answer(callback_id, "الاقتراح ده اتحسم خلاص.")
            return True

        if action == "s":
            event = Event(
                sender_id=record.get("sender_id"),
                chat_id=record.get("chat_id"),
                text=record.get("incoming") or "",
                message_id=record.get("message_id"),
                can_reply=True,
            )
            sent, error = self.deliver(event, record.get("reply"), source="manual")
            if sent:
                record["state"] = "sent"
                self._refresh_card(record, "✅ اتبعت.")
                self.notifier.answer(callback_id, "اتبعت ✅")
                self.pending.pop(token, None)
            else:
                self.notifier.answer(callback_id, "مقدرتش أبعت: %s" % (error or "حد الردود"))
        elif action == "e":
            owner = self.cfg.get("owner_id")
            self.edit_wait[owner] = token
            self._refresh_card(record, "✏️ ابعت الرد الجديد في رسالة واحدة، أو /cancel للإلغاء.")
            self.notifier.answer(callback_id, "ابعت الرد الجديد.")
        elif action == "x":
            record["state"] = "dropped"
            self._refresh_card(record, "🗑 اتجاهل.")
            self.notifier.answer(callback_id, "اتجاهل")
            self.pending.pop(token, None)
        elif action == "p":
            chat_id = record.get("chat_id")
            paused = list(self.cfg.get("paused_chats") or [])
            if chat_id not in paused:
                paused.append(chat_id)
            self.cfg["paused_chats"] = paused[-200:]
            record["state"] = "dropped"
            self._refresh_card(record, "⏸ الرد اتوقف في المحادثة دي. ترجّعها بـ /resume %s" % chat_id)
            self.notifier.answer(callback_id, "اتوقف في المحادثة دي")
            self.pending.pop(token, None)
        else:
            return False
        self.save()
        return True

    def handle_owner_text(self, owner_id, text):
        """Consume the owner's next message as an edited reply. True if used."""
        token = self.edit_wait.get(owner_id)
        if not token:
            return False
        if (text or "").strip().startswith("/"):
            return False
        record = self.pending.get(token)
        self.edit_wait.pop(owner_id, None)
        if record is None:
            return False
        record["reply"] = (text or "").strip()[:2000]
        self._refresh_card(record, "✏️ اتعدل. اختار إرسال أو تجاهل.")
        bump_stat(self.cfg, "edited")
        self.save()
        return True

    # ------------------------------------------------------------------ status
    def status_line(self):
        cfg = self.cfg
        if not cfg.get("enabled"):
            return "متوقف"
        connection = cfg.get("connection") or {}
        if connection.get("id") and not connection.get("is_enabled", True):
            return "الحساب مش متوصل"
        if connection.get("id") and not connection.get("can_reply", True):
            return "متوصل بس من غير صلاحية رد"
        return "شغال — %s" % ("رد تلقائي" if cfg.get("mode") == "auto" else "اقتراحات")


def language_of(text):
    return detect_language(text)
