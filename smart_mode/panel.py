"""The control chat: Smart Mode settings, edited in the owner's DM with the bot.

Every command here is answered in the same private chat the owner used to
connect the bot, and every setting belongs only to that owner's connection.
"""
from __future__ import annotations

import logging

from .config import (
    MODE_LABELS,
    PERSONALITIES,
    PERSONALITY_LABELS,
    canonical_handle,
    next_rule_id,
    parse_hhmm,
)

log = logging.getLogger("smart_mode.panel")

COMMANDS = {
    "/smart",
    "/status",
    "/setup",
    "/mode",
    "/persona",
    "/dnd",
    "/limits",
    "/allow",
    "/unallow",
    "/block",
    "/unblock",
    "/only",
    "/pause",
    "/resume",
    "/rule",
    "/rules",
    "/welcome",
    "/lists",
    "/search",
    "/links",
    "/cancel",
}

SETUP_TEXT = (
    "🔗 *توصيل Smart Mode بحسابك*\n\n"
    "1. من تليجرام: Settings ← Telegram Business ← Chatbots\n"
    "   (أو: الإعدادات ← تليجرام بزنس ← روبوتات المحادثة)\n"
    "2. اختار *NEXORA AI* من القائمة.\n"
    "3. حدّد المحادثات اللي تسمح للبوت يشوفها (كل المحادثات أو ناس معينة).\n"
    "4. ارجع للشات هنا واكتب /smart.\n\n"
    "ملاحظات مهمة:\n"
    "• الحساب الواحد بيقبل بوت بيزنس واحد بس.\n"
    "• البوت بيرد بس في المحادثات اللي فيها رسالة واردة في آخر 24 ساعة.\n"
    "• البوت مش بيحفظ رسايلك، ومفيش أي جلسة أو باسورد متخزنة."
)

START_TEXT = (
    "⚡ NEXORA AI\n\n"
    "أنا مساعدك على تليجرام، وبقدر كمان أشتغل *Smart Mode* على حسابك:\n"
    "أقترح ردودك قبل ما تتبعت، أو أرد لوحدي على الناس اللي تختارهم.\n\n"
    "عشان نبدأ: /setup لتوصيل حسابك، و /smart للإعدادات.\n"
    "ولو عايز تسألني أي حاجة عادي، أنا موجود."
)

HELP_SMART = (
    "🧠 أوامر Smart Mode:\n"
    "/smart — الحالة والإعدادات\n"
    "/mode auto | suggest — رد تلقائي أو اقتراحات\n"
    "/persona formal | normal | short | fun — أسلوب الرد\n"
    "/dnd on 23:00-07:00 | /dnd off — وضع عدم الإزعاج\n"
    "/welcome on | off | /welcome set النص — رسالة الترحيب\n"
    "/rule add كلمة = الرد — رد مخصص\n"
    "/rules — كل الردود المخصصة\n"
    "/rule del رقم — حذف رد\n"
    "/allow @user | /block @user — استثناءات\n"
    "/only @user — يرد على الناس دول بس (/only clear للإلغاء)\n"
    "/lists — قوائم الاستثناءات\n"
    "/pause رقم_المحادثة | /resume رقم_المحادثة\n"
    "/limits 8 2 6 25 — الحدود: في الساعة / لكل محادثة في الساعة / لكل محادثة في اليوم / أقل فاصل بالثواني\n"
    "/search on|off — البحث في جوجل (مدفوع، مش متاح على الفري تير)\n"
    "/links on|off — قراءة اللينكات اللي في الرسايل (مجاني)\n"
    "/status — تقرير سريع\n"
    "/cancel — إلغاء تعديل رد"
)


class Panel:
    def __init__(self, get_tenant, save, notifier, api=None):
        self.get_tenant = get_tenant
        self.save = save
        self.notifier = notifier
        self.api = api

    # ---------------------------------------------------------------- helpers
    def _tenant(self, owner_id):
        return self.get_tenant(owner_id)

    def _say(self, owner_id, text, keyboard=None):
        return self.notifier.send(owner_id, text, keyboard)

    # ------------------------------------------------------------------- main
    def handle(self, msg) -> bool:
        text = (msg.get("text") or "").strip()
        if not text.startswith("/"):
            return False
        sender = msg.get("from") or {}
        owner_id = sender.get("id")
        if not owner_id:
            return False
        head, _, rest = text.partition(" ")
        command = head.split("@")[0].lower()
        rest = rest.strip()

        if command == "/start":
            if rest.lower().startswith("bizchat"):
                self._manage_chat(owner_id, rest[len("bizchat"):].strip())
                return True
            return False  # let the normal assistant welcome run

        if command not in COMMANDS:
            return False

        tenant = self._tenant(owner_id)
        if tenant is None:
            if command in ("/smart", "/status", "/setup"):
                self._say(owner_id, SETUP_TEXT)
            else:
                self._say(owner_id, "لازم توصل البوت بحسابك الأول.\n\n" + SETUP_TEXT)
            return True

        handler = getattr(self, "_cmd_" + command.lstrip("/"), None)
        if handler is None:
            return False
        try:
            handler(tenant, owner_id, rest)
        except Exception as exc:  # noqa: BLE001
            log.exception("panel command %s failed: %s", command, exc)
            self._say(owner_id, "حصل خطأ في تنفيذ الأمر. جرّب تاني.")
        return True

    def handle_callback(self, callback_id, owner_id, data, message_id=None) -> bool:
        """A button press on the status card."""
        parts = (data or "").split(":")
        if len(parts) != 3 or parts[0] != "pm":
            return False
        _, action, value = parts
        tenant = self._tenant(owner_id)
        if tenant is None:
            self.notifier.answer(callback_id, "لازم توصل البوت بحسابك الأول (/setup)")
            return True
        cfg = tenant.cfg
        if action == "en":
            cfg["enabled"] = value == "1"
        elif action == "mode" and value in MODE_LABELS:
            cfg["mode"] = value
        elif action == "per" and value in PERSONALITIES:
            cfg["personality"] = value
        else:
            return False
        self.save()
        self.notifier.answer(callback_id, "تم ✅")
        text = self.status_text(tenant)
        keyboard = self.status_keyboard(cfg)
        if message_id:
            self.notifier.edit(owner_id, message_id, text, keyboard)
        else:
            self.notifier.send(owner_id, text, keyboard)
        return True

    # --------------------------------------------------------------- commands
    def _cmd_smart(self, tenant, owner_id, rest):
        cfg = tenant.cfg
        if rest.lower() in ("help", "?", "مساعدة"):
            self._say(owner_id, HELP_SMART)
            return
        if rest in ("on", "off"):
            cfg["enabled"] = rest == "on"
            self.save()
        self._say(owner_id, self.status_text(tenant), self.status_keyboard(cfg))

    def _cmd_status(self, tenant, owner_id, rest):
        self._say(owner_id, self.status_text(tenant))

    def _cmd_setup(self, tenant, owner_id, rest):
        connection = tenant.cfg.get("connection") or {}
        if connection.get("is_enabled"):
            self._say(owner_id, "حسابك متوصل ✅\n\n" + self.status_text(tenant))
        else:
            self._say(owner_id, SETUP_TEXT)

    def _cmd_mode(self, tenant, owner_id, rest):
        value = rest.lower()
        if value not in MODE_LABELS:
            self._say(owner_id, "اختار: /mode auto أو /mode suggest")
            return
        tenant.cfg["mode"] = value
        self.save()
        self._say(owner_id, "تم ✅ الوضع: %s" % MODE_LABELS[value])

    def _cmd_persona(self, tenant, owner_id, rest):
        value = rest.lower()
        if value not in PERSONALITIES:
            self._say(owner_id, "اختار: " + " / ".join("/persona " + item for item in PERSONALITIES))
            return
        tenant.cfg["personality"] = value
        self.save()
        self._say(owner_id, "تم ✅ أسلوب الرد: %s" % PERSONALITY_LABELS[value])

    def _cmd_dnd(self, tenant, owner_id, rest):
        dnd = tenant.cfg["dnd"]
        if rest.lower() in ("off", "ايقاف", "إيقاف"):
            dnd["enabled"] = False
            self.save()
            self._say(owner_id, "تم ✅ وضع عدم الإزعاج متوقف.")
            return
        parts = rest.split()
        window = parts[-1] if parts else ""
        if "-" in window:
            start, _, end = window.partition("-")
            start, end = parse_hhmm(start), parse_hhmm(end)
            if start and end:
                dnd.update({"enabled": True, "start": start, "end": end})
                self.save()
                self._say(owner_id, "تم ✅ عدم الإزعاج من %s لـ %s (بتوقيت %s)." % (start, end, tenant.cfg["timezone"]))
                return
        self._say(owner_id, "اكتب مثلاً: /dnd on 23:00-07:00 أو /dnd off")

    def _cmd_limits(self, tenant, owner_id, rest):
        numbers = [part for part in rest.split() if part.isdigit()]
        if len(numbers) != 4:
            self._say(owner_id, "اكتب 4 أرقام: /limits 8 2 6 25\n(في الساعة، لكل محادثة في الساعة، لكل محادثة في اليوم، أقل فاصل بالثواني)")
            return
        per_hour, per_chat_hour, per_chat_day, gap = [int(value) for value in numbers]
        tenant.cfg["limits"] = {
            "max_per_hour": max(1, min(120, per_hour)),
            "max_per_chat_per_hour": max(1, min(30, per_chat_hour)),
            "max_per_chat_per_day": max(1, min(100, per_chat_day)),
            "min_gap_seconds": max(0, min(3600, gap)),
            "max_suggestions_per_hour": tenant.cfg["limits"].get("max_suggestions_per_hour", 30),
        }
        tenant.refresh_limits()
        self.save()
        self._say(owner_id, "تم ✅ الحدود اتحدثت.")

    def _cmd_allow(self, tenant, owner_id, rest):
        self._add_handle(tenant, owner_id, "always_reply", rest, "هيرد عليه دايماً")

    def _cmd_unallow(self, tenant, owner_id, rest):
        self._drop_handle(tenant, owner_id, "always_reply", rest, "اتشال من قايمة الرد الدايم")

    def _cmd_block(self, tenant, owner_id, rest):
        self._add_handle(tenant, owner_id, "never_reply", rest, "مش هيرد عليه")

    def _cmd_unblock(self, tenant, owner_id, rest):
        self._drop_handle(tenant, owner_id, "never_reply", rest, "اتشال من قايمة المنع")

    def _cmd_only(self, tenant, owner_id, rest):
        if rest.lower() in ("clear", "none", "الغاء", "إلغاء", ""):
            tenant.cfg["only_reply_to"] = []
            self.save()
            self._say(owner_id, "تم ✅ البوت بيرد على الكل من تاني.")
            return
        handle = canonical_handle(rest.split()[0])
        if not handle:
            self._say(owner_id, "اكتب: /only @username")
            return
        tenant.cfg["only_reply_to"] = [handle]
        self.save()
        self._say(owner_id, "تم ✅ البوت هيرد على %s بس." % handle)

    def _cmd_pause(self, tenant, owner_id, rest):
        chat_id = self._as_id(rest)
        if chat_id is None:
            self._say(owner_id, "اكتب رقم المحادثة: /pause 123456789")
            return
        paused = list(tenant.cfg.get("paused_chats") or [])
        if chat_id not in paused:
            paused.append(chat_id)
        tenant.cfg["paused_chats"] = paused[-200:]
        self.save()
        self._say(owner_id, "تم ✅ الرد اتوقف في المحادثة %s." % chat_id)

    def _cmd_resume(self, tenant, owner_id, rest):
        chat_id = self._as_id(rest)
        if chat_id is None:
            self._say(owner_id, "اكتب رقم المحادثة: /resume 123456789")
            return
        tenant.cfg["paused_chats"] = [item for item in (tenant.cfg.get("paused_chats") or []) if item != chat_id]
        self.save()
        self._say(owner_id, "تم ✅ الرد رجع شغال في المحادثة %s." % chat_id)

    def _cmd_rule(self, tenant, owner_id, rest):
        parts = rest.split(None, 1)
        action = parts[0].lower() if parts else "list"
        body = parts[1] if len(parts) > 1 else ""
        if action in ("add", "ضيف"):
            if "=" not in body:
                self._say(owner_id, "اكتب: /rule add كلمة = الرد\nمثال: /rule add سعر = السعر على الخاص")
                return
            pattern, _, reply = body.partition("=")
            pattern, reply = pattern.strip(), reply.strip()
            if not pattern or not reply:
                self._say(owner_id, "لازم كلمة ورد. مثال: /rule add سعر = السعر على الخاص")
                return
            rule = {
                "id": next_rule_id(tenant.cfg),
                "match": "contains",
                "pattern": pattern[:200],
                "reply": reply[:2000],
                "enabled": True,
                "ignore_dnd": False,
            }
            tenant.cfg["rules"].append(rule)
            self.save()
            self._say(owner_id, "تم ✅ ضفت رد مخصص (#%d):\nلو الرسالة فيها \"%s\" → \"%s\"" % (rule["id"], pattern, reply))
        elif action in ("del", "delete", "امسح"):
            try:
                rule_id = int(body.split()[0])
            except (IndexError, ValueError):
                self._say(owner_id, "اكتب: /rule del 1")
                return
            before = len(tenant.cfg["rules"])
            tenant.cfg["rules"] = [rule for rule in tenant.cfg["rules"] if rule["id"] != rule_id]
            self.save()
            self._say(owner_id, "تم ✅" if len(tenant.cfg["rules"]) < before else "مفيش رد بالرقم ده.")
        else:
            self._list_rules(tenant, owner_id)

    def _cmd_rules(self, tenant, owner_id, rest):
        self._list_rules(tenant, owner_id)

    def _cmd_welcome(self, tenant, owner_id, rest):
        welcome = tenant.cfg["welcome"]
        if rest.lower() == "on":
            welcome["enabled"] = True
        elif rest.lower() == "off":
            welcome["enabled"] = False
        elif rest.lower().startswith("set"):
            text = rest[3:].strip()
            if text:
                welcome["text"] = text[:900]
        self.save()
        state = "شغالة" if welcome["enabled"] else "متوقفة"
        self._say(owner_id, "رسالة الترحيب: %s\n\n%s\n\nتغيير: /welcome on | off | /welcome set النص" % (state, welcome["text"]))

    def _cmd_lists(self, tenant, owner_id, rest):
        cfg = tenant.cfg
        self._say(
            owner_id,
            "📋 الاستثناءات:\n"
            "دايماً يرد: %s\n"
            "مش يرد خالص: %s\n"
            "يرد على دول بس: %s\n"
            "محادثات موقوفة: %s"
            % (
                ", ".join(cfg["always_reply"]) or "—",
                ", ".join(cfg["never_reply"]) or "—",
                ", ".join(cfg["only_reply_to"]) or "—",
                ", ".join(str(item) for item in cfg["paused_chats"]) or "—",
            ),
        )

    def _cmd_search(self, tenant, owner_id, rest):
        if rest.lower() in ("on", "off"):
            tenant.cfg["search"] = rest.lower() == "on"
            self.save()
        state = "مفعّل" if tenant.cfg.get("search") else "متوقف"
        self._say(
            owner_id,
            "🔎 البحث في جوجل: %s\n\n"
            "ملاحظة: البحث في جوجل مش متاح على الخطة المجانية لموديل gemini-3.5-flash-lite "
            "(متاح في AI Studio للتجربة بس). على الخطة المدفوعة: 5000 طلب بحث مجاني في الشهر "
            "بعدها 14 دولار لكل 1000، بحد أقصى 1500 طلب في اليوم.\n"
            "لو شغّلته ومش متاح، البوت بيرجع يرد من غير بحث تلقائياً.\n\n"
            "/search on أو /search off" % state,
        )

    def _cmd_links(self, tenant, owner_id, rest):
        if rest.lower() in ("on", "off"):
            tenant.cfg["read_links"] = rest.lower() == "on"
            self.save()
        self._say(
            owner_id,
            "🔗 قراءة اللينكات: %s\n\n"
            "لما حد يبعتلك لينك، البوت بيفتح الصفحة ويقراها قبل ما يرد (مجاني).\n\n"
            "/links on أو /links off" % ("مفعّل" if tenant.cfg.get("read_links") else "متوقف"),
        )

    def _cmd_cancel(self, tenant, owner_id, rest):
        tenant.engine.edit_wait.pop(owner_id, None)
        self._say(owner_id, "تم الإلغاء.")

    # --------------------------------------------------------------- utilities
    def _as_id(self, value):
        digits = "".join(ch for ch in (value or "") if ch.isdigit() or ch == "-")
        try:
            return int(digits)
        except (TypeError, ValueError):
            return None

    def _add_handle(self, tenant, owner_id, key, rest, label):
        handle = canonical_handle(rest.split()[0] if rest else "")
        if not handle:
            self._say(owner_id, "اكتب اسم المستخدم أو الآي دي: /allow @username")
            return
        items = list(tenant.cfg.get(key) or [])
        if handle not in items:
            items.append(handle)
        tenant.cfg[key] = items[-200:]
        self.save()
        self._say(owner_id, "تم ✅ %s: %s" % (label, handle))

    def _drop_handle(self, tenant, owner_id, key, rest, label):
        handle = canonical_handle(rest.split()[0] if rest else "")
        if not handle:
            self._say(owner_id, "اكتب اسم المستخدم أو الآي دي.")
            return
        tenant.cfg[key] = [item for item in (tenant.cfg.get(key) or []) if item != handle]
        self.save()
        self._say(owner_id, "تم ✅ %s: %s" % (label, handle))

    def _list_rules(self, tenant, owner_id):
        rules = tenant.cfg.get("rules") or []
        if not rules:
            self._say(owner_id, "مفيش ردود مخصصة.\nضيف واحدة: /rule add كلمة = الرد")
            return
        lines = ["📝 الردود المخصصة:"]
        for rule in rules:
            state = "" if rule.get("enabled", True) else " (متوقف)"
            lines.append("#%d — \"%s\" → \"%s\"%s" % (rule["id"], rule["pattern"], rule["reply"], state))
        lines.append("\nحذف: /rule del رقم")
        self._say(owner_id, "\n".join(lines))

    def _manage_chat(self, owner_id, chat_id_text):
        tenant = self._tenant(owner_id)
        chat_id = self._as_id(chat_id_text)
        if tenant is None or chat_id is None:
            self._say(owner_id, SETUP_TEXT)
            return
        paused = chat_id in (tenant.cfg.get("paused_chats") or [])
        self._say(
            owner_id,
            "⚙️ إعدادات المحادثة %s\nالرد هنا: %s\n\n"
            "لإيقافه: /pause %s\nلإرجاعه: /resume %s"
            % (chat_id, "موقوف ⏸" if paused else "شغال ✅", chat_id, chat_id),
        )

    def status_keyboard(self, cfg):
        def mark(flag):
            return "✅ " if flag else ""

        return {
            "inline_keyboard": [
                [
                    {"text": mark(cfg.get("enabled")) + "تشغيل", "callback_data": "pm:en:1"},
                    {"text": ("" if cfg.get("enabled") else "✅ ") + "إيقاف", "callback_data": "pm:en:0"},
                ],
                [
                    {"text": mark(cfg.get("mode") == "suggest") + "اقتراحات", "callback_data": "pm:mode:suggest"},
                    {"text": mark(cfg.get("mode") == "auto") + "تلقائي", "callback_data": "pm:mode:auto"},
                ],
                [
                    {"text": mark(cfg.get("personality") == key) + PERSONALITY_LABELS[key],
                     "callback_data": "pm:per:" + key}
                    for key in PERSONALITIES
                ],
            ]
        }

    def status_text(self, tenant):
        cfg = tenant.cfg
        connection = cfg.get("connection") or {}
        lines = ["🧠 Smart Mode", ""]
        lines.append("الحالة: %s" % tenant.engine.status_line())
        lines.append("الوضع: %s" % MODE_LABELS.get(cfg.get("mode"), "—"))
        lines.append("أسلوب الرد: %s" % PERSONALITY_LABELS.get(cfg.get("personality"), "—"))
        dnd = cfg.get("dnd") or {}
        lines.append(
            "عدم الإزعاج: %s"
            % ("من %s لـ %s" % (dnd.get("start"), dnd.get("end")) if dnd.get("enabled") else "متوقف")
        )
        lines.append("رسالة الترحيب: %s" % ("شغالة" if cfg["welcome"].get("enabled") else "متوقفة"))
        lines.append("البحث في جوجل: %s" % ("مفعّل" if cfg.get("search") else "متوقف"))
        lines.append("قراءة اللينكات: %s" % ("مفعّل" if cfg.get("read_links", True) else "متوقف"))
        lines.append("ردود مخصصة: %d" % len(cfg.get("rules") or []))
        lines.append("محادثات موقوفة: %d" % len(cfg.get("paused_chats") or []))
        limits = cfg.get("limits") or {}
        lines.append(
            "الحدود: %s/ساعة، %s لكل محادثة/ساعة، %s/يوم، فاصل %s ثانية"
            % (
                limits.get("max_per_hour"),
                limits.get("max_per_chat_per_hour"),
                limits.get("max_per_chat_per_day"),
                limits.get("min_gap_seconds"),
            )
        )
        if connection:
            rights = "بيرد ✅" if connection.get("can_reply") else "من غير صلاحية رد ⚠️"
            lines.append("الاتصال: %s — %s" % ("مفعّل" if connection.get("is_enabled") else "متوقف", rights))
        stats = cfg.get("stats") or {}
        if stats:
            lines.append(
                "من الإحصاء: %s رسالة، %s رد، %s اقتراح"
                % (stats.get("received", 0), stats.get("sent_ai", 0) + stats.get("sent_rule", 0), stats.get("suggested", 0))
            )
        lines.append("\n/setup للتعليمات، /rules للردود المخصصة.")
        return "\n".join(lines)


