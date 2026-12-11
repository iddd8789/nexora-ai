"""Wiring: config store, tenants, Telegram updates, worker thread, health.

One process, one bot token, many connected business accounts. Each account
owner (tenant) gets its own settings, rate limits and suggestion cards, and
nothing about their login is stored: the Business connection is created and
revoked by the owner inside Telegram.
"""
from __future__ import annotations

import logging
import os
import queue
import threading
import time

from .business import get_connection, parse_business_message, parse_connection, send_text
from .config import bump_stat, normalize, normalize_tenant
from .engine import Engine
from .panel import Panel, SETUP_TEXT
from .policy import Event
from .ratelimit import RateLimiter
from .stores import ChainedStore, FileStore, GistStore, MemoryStore

log = logging.getLogger("smart_mode.runtime")

TEXT_LIMIT = 4000


class Notifier:
    """Sends and edits messages in a control chat (the owner's DM with the bot)."""

    def __init__(self, api):
        self.api = api

    def send(self, chat_id, text, keyboard=None):
        params = {
            "chat_id": chat_id,
            "text": (text or "…")[:TEXT_LIMIT],
            "disable_web_page_preview": True,
        }
        if keyboard:
            params["reply_markup"] = keyboard
        result = self.api("sendMessage", **params)
        if not result.get("ok"):
            log.warning("notifier send failed: %s", result.get("description"))
            return None
        return (result.get("result") or {}).get("message_id")

    def edit(self, chat_id, message_id, text, keyboard=None):
        if not message_id:
            return False
        params = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": (text or "…")[:TEXT_LIMIT],
            "disable_web_page_preview": True,
        }
        if keyboard:
            params["reply_markup"] = keyboard
        result = self.api("editMessageText", **params)
        return bool(result.get("ok"))

    def answer(self, callback_id, text=""):
        params = {"callback_query_id": callback_id}
        if text:
            params["text"] = text[:200]
        return self.api("answerCallbackQuery", **params)


class BusinessTransport:
    """Sends as one business account and keeps a short in-memory context."""

    def __init__(self, api, tenant):
        self.api = api
        self.tenant = tenant
        self.buffers = {}

    @property
    def connection_id(self):
        return (self.tenant.cfg.get("connection") or {}).get("id") or ""

    def send(self, chat_id, text, reply_to=None):
        if not self.connection_id:
            return False, "no_connection"
        ok, error = send_text(self.api, self.connection_id, chat_id, text, reply_to)
        if ok:
            self.push(chat_id, "model", text)
        return ok, error

    def push(self, chat_id, role, text):
        buffer = self.buffers.setdefault(chat_id, [])
        buffer.append((role, (text or "")[:2000]))
        del buffer[:-12]

    def recent(self, chat_id, limit):
        buffer = self.buffers.get(chat_id) or []
        return list(buffer[-int(limit):]) if limit else []


class Tenant:
    def __init__(self, owner_id, cfg, save_cb, api, notifier, ai_generate, now_fn=time.time):
        self.owner_id = owner_id
        self.cfg = cfg
        self.limiter = RateLimiter(cfg.get("limits") or {}, now_fn)
        self.transport = BusinessTransport(api, self)
        self.engine = Engine(
            cfg,
            save_cb,
            self.limiter,
            self.transport,
            notifier,
            ai_generate=ai_generate,
            now_fn=now_fn,
        )

    def refresh_limits(self):
        self.limiter.limits = dict(self.cfg.get("limits") or {})


class SmartRuntime:
    def __init__(self, api, config_path=None, log_=None):
        self.api = api
        self.log = log_ or log
        self.lock = threading.RLock()
        self.notifier = Notifier(api)
        self.store = self._build_store(config_path)
        self.data = normalize(self.store.get())
        self.tenants = {}
        self.api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
        self.model = (os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip()
        self.panel = Panel(self.get_tenant, self.save, self.notifier, api)
        self.started = time.time()
        self.max_message_age = int(os.environ.get("SMART_MAX_MESSAGE_AGE") or 900)
        self.last_event = 0.0
        self.worker = None
        self.queue = queue.Queue(maxsize=200)
        self._stopping = threading.Event()
        for key, cfg in (self.data.get("tenants") or {}).items():
            try:
                owner_id = int(key)
            except (TypeError, ValueError):
                continue
            self._make_tenant(owner_id, cfg)

    # ------------------------------------------------------------------ store
    def _build_store(self, config_path):
        stores = []
        gist_id = (os.environ.get("SMART_GIST_ID") or "").strip()
        token = (os.environ.get("SMART_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
        if gist_id and token:
            stores.append(GistStore(token, gist_id))
        path = config_path or os.environ.get("SMART_CONFIG_PATH") or "/tmp/smart_mode_config.json"
        stores.append(FileStore(path))
        if not stores:
            stores.append(MemoryStore())
        return ChainedStore(stores)

    def save(self):
        with self.lock:
            try:
                self.store.put(self.data)
            except Exception as exc:  # noqa: BLE001
                self.log.warning("save failed: %s", exc)

    # ---------------------------------------------------------------- tenants
    def _make_tenant(self, owner_id, cfg):
        tenant = Tenant(
            owner_id,
            cfg,
            self.save,
            self.api,
            self.notifier,
            self._ai_generate,
        )
        tenant.engine.api_key = self.api_key
        tenant.engine.model = self.model
        self.tenants[owner_id] = tenant
        return tenant

    def get_tenant(self, owner_id):
        if owner_id is None:
            return None
        return self.tenants.get(int(owner_id))

    def ensure_tenant(self, owner_id, owner_name="", user_chat_id=None):
        with self.lock:
            tenant = self.get_tenant(owner_id)
            if tenant is None:
                cfg = normalize_tenant({"owner_id": owner_id, "owner_name": owner_name}, owner_id)
                self.data.setdefault("tenants", {})[str(owner_id)] = cfg
                tenant = self._make_tenant(owner_id, cfg)
                self.log.info("new tenant %s (%s)", owner_id, owner_name)
            if owner_name:
                tenant.cfg["owner_name"] = owner_name[:64]
            if user_chat_id:
                tenant.cfg["connection"]["user_chat_id"] = user_chat_id
            return tenant

    def _ai_generate(self, cfg, event, history):
        from . import ai as ai_module

        return ai_module.generate(
            cfg, event, history, api_key=self.api_key, model=self.model, now_ts=time.time()
        )

    # ---------------------------------------------------------------- updates
    def handle_update(self, update):
        """Entry point for every Telegram update the bot receives."""
        self.last_event = time.time()
        if "business_connection" in update:
            return self.handle_connection(update)
        if "business_message" in update or "edited_business_message" in update:
            return self.handle_business_message(update)
        if "deleted_business_messages" in update:
            return None
        if "message" in update:
            return self.handle_control_message(update["message"])
        if "callback_query" in update:
            return self.handle_callback(update["callback_query"])
        return None

    def handle_connection(self, update):
        info = parse_connection(update)
        if not info or not info.get("owner_id"):
            return None
        tenant = self.ensure_tenant(info["owner_id"], info.get("owner_name"), info.get("user_chat_id"))
        connection = {
            "id": info["id"],
            "is_enabled": info["is_enabled"],
            "can_reply": info["can_reply"],
            "user_chat_id": info.get("user_chat_id"),
            "updated": int(time.time()),
        }
        tenant.cfg["connection"] = connection
        self.save()
        self.log.info(
            "business connection %s for %s enabled=%s can_reply=%s",
            info["id"], info["owner_id"], info["is_enabled"], info["can_reply"],
        )
        chat = info.get("user_chat_id") or info["owner_id"]
        if info["is_enabled"]:
            message_id = self.notifier.send(
                chat,
                "✅ اتوصلت بحسابك.\n\n"
                "Smart Mode جاهز. الوضع الحالي: اقتراحات — هبعتلك رد مقترح وأنا مش هبعت "
                "حاجة من غير موافقتك.\n\n/smart للإعدادات، /setup للتعليمات.",
                {"inline_keyboard": [[{"text": "⚙️ الإعدادات", "callback_data": "pm:open:1"}]]},
            )
            if message_id is None:
                self.log.warning(
                    "could not message owner %s: they must press Start on the bot first",
                    info["owner_id"],
                )
        else:
            self.notifier.send(chat, "🔌 الاتصال بحسابك اتوقف. لو ده مش مقصود، وصّله تاني من إعدادات تليجرام بزنس.")
        return info

    def handle_business_message(self, update):
        parsed = parse_business_message(update)
        if not parsed:
            return None
        connection_id = parsed["connection_id"]
        tenant = self._tenant_by_connection(connection_id)
        if tenant is None:
            self.log.info("business message for unknown connection %s", connection_id)
            return None
        if parsed["is_outgoing"]:
            if not parsed["sent_by_bot"]:
                tenant.engine.on_outgoing(parsed["chat_id"])
            return None
        if parsed["is_edited"]:
            return None
        age = int(time.time()) - int(parsed.get("date") or 0)
        if age > self.max_message_age:
            bump_stat(tenant.cfg, "skipped_stale")
            self.log.info("stale business message in chat %s (%ss old)", parsed["chat_id"], age)
            self.save()
            return None
        if not (parsed["text"] or "").strip():
            bump_stat(tenant.cfg, "skipped_no_text")
            self.save()
            return None
        tenant.transport.push(parsed["chat_id"], "user", parsed["text"])
        event = Event(
            sender_id=parsed["sender_id"],
            chat_id=parsed["chat_id"],
            text=parsed["text"],
            is_private=parsed["chat_type"] == "private",
            sender_is_bot=parsed["sender_is_bot"],
            is_forwarded=parsed["is_forwarded"],
            sender_name=parsed["sender_name"],
            sender_username=parsed["sender_username"],
            message_id=parsed["message_id"],
            date=parsed["date"],
            connection_id=connection_id,
            can_reply=bool((tenant.cfg.get("connection") or {}).get("can_reply", True)),
            is_service=parsed["is_service"],
        )
        try:
            self.queue.put_nowait((tenant, event))
        except queue.Full:
            self.log.warning("smart queue full, dropping message in chat %s", parsed["chat_id"])
        return event

    def _tenant_by_connection(self, connection_id):
        for tenant in self.tenants.values():
            if (tenant.cfg.get("connection") or {}).get("id") == connection_id:
                return tenant
        return None

    def handle_control_message(self, message):
        if not isinstance(message, dict):
            return None
        sender = message.get("from") or {}
        text = (message.get("text") or "").strip()
        owner_id = sender.get("id")
        if not owner_id:
            return None
        tenant = self.get_tenant(owner_id)
        if tenant is not None and tenant.engine.handle_owner_text(owner_id, text):
            return "edited_reply"
        if text.startswith("/"):
            if self.panel.handle(message):
                return "panel"
        return None

    def handle_callback(self, callback):
        data = (callback or {}).get("data") or ""
        callback_id = (callback or {}).get("id")
        message = (callback or {}).get("message") or {}
        chat = message.get("chat") or {}
        owner_id = chat.get("id")
        tenant = self.get_tenant(owner_id) if owner_id else None
        if data.startswith("sm:") and tenant is not None:
            return tenant.engine.handle_callback(callback_id, data)
        if data.startswith("pm:") and tenant is not None:
            action, _, value = data[3:].partition(":")
            if action == "open":
                self.notifier.answer(callback_id, "")
                self.notifier.send(owner_id, self.panel.status_text(tenant), self.panel.status_keyboard(tenant.cfg))
                return True
            return self.panel.handle_callback(
                callback_id, owner_id, data, message.get("message_id")
            )
        return False

    # ---------------------------------------------------------------- worker
    def _worker_loop(self):
        while not self._stopping.is_set():
            try:
                tenant, event = self.queue.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                tenant.engine.on_incoming(event)
            except Exception as exc:  # noqa: BLE001
                self.log.exception("smart handling failed: %s", exc)
            finally:
                self.queue.task_done()

    def start(self):
        if self.worker and self.worker.is_alive():
            return
        self._stopping.clear()
        self.worker = threading.Thread(target=self._worker_loop, name="smart-worker", daemon=True)
        self.worker.start()
        threading.Thread(target=self._refresh_connections, name="smart-refresh", daemon=True).start()
        self.log.info("smart mode started with %d tenant(s)", len(self.tenants))

    def stop(self):
        self._stopping.set()

    def _refresh_connections(self):
        """Ask Telegram for the current rights of every stored connection."""
        for owner_id, tenant in list(self.tenants.items()):
            connection_id = (tenant.cfg.get("connection") or {}).get("id")
            if not connection_id:
                continue
            info = get_connection(self.api, connection_id)
            if not info:
                tenant.cfg["connection"]["is_enabled"] = False
                continue
            tenant.cfg["connection"].update({
                "is_enabled": info["is_enabled"],
                "can_reply": info["can_reply"],
                "user_chat_id": info.get("user_chat_id"),
                "updated": int(time.time()),
            })
        self.save()

    # ---------------------------------------------------------------- health
    def health(self):
        connected = sum(
            1 for tenant in self.tenants.values()
            if (tenant.cfg.get("connection") or {}).get("is_enabled")
        )
        queued = self.queue.qsize()
        last = "never" if not self.last_event else time.strftime("%H:%M:%S", time.localtime(self.last_event))
        return "smart: tenants=%d connected=%d queued=%d last_event=%s store=%s" % (
            len(self.tenants), connected, queued, last, self.store.name(),
        )

    def stats_line(self):
        return self.health()
