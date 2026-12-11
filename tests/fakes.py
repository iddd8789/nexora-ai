"""Small fakes so the engine, panel and runtime can be tested without Telegram."""
from types import SimpleNamespace

from smart_mode.engine import Engine
from smart_mode.ratelimit import RateLimiter


class FakeApi:
    def __init__(self, connection=None):
        self.calls = []
        self.next_message_id = 1000
        self.fail = set()
        self.connection = connection or {
            "id": "conn-1",
            "user": {"id": 1, "first_name": "مروان"},
            "user_chat_id": 1,
            "date": 0,
            "is_enabled": True,
            "rights": {"can_reply": True, "can_read_messages": True},
        }

    def __call__(self, method, **params):
        self.calls.append((method, params))
        if method in self.fail:
            return {"ok": False, "description": "BUSINESS_CHAT_REPLY_TOO_OLD"}
        if method == "sendMessage":
            self.next_message_id += 1
            return {"ok": True, "result": {"message_id": self.next_message_id}}
        if method == "getBusinessConnection":
            return {"ok": True, "result": self.connection}
        return {"ok": True, "result": True}

    def methods(self):
        return [name for name, _ in self.calls]

    def texts(self, method="sendMessage"):
        return [params.get("text", "") for name, params in self.calls if name == method]


class FakeTransport:
    def __init__(self, fail=False, error="BUSINESS_CHAT_REPLY_TOO_OLD"):
        self.sent = []
        self.fail = fail
        self.error = error
        self.buffers = {}

    def send(self, chat_id, text, reply_to=None):
        if self.fail:
            return False, self.error
        self.sent.append({"chat_id": chat_id, "text": text, "reply_to": reply_to})
        return True, ""

    def push(self, chat_id, role, text):
        self.buffers.setdefault(chat_id, []).append((role, text))

    def recent(self, chat_id, limit):
        return list(self.buffers.get(chat_id, []))[-int(limit):] if limit else []


class FakeNotifier:
    def __init__(self):
        self.sent = []
        self.edits = []
        self.answers = []

    def send(self, chat_id, text, keyboard=None):
        self.sent.append({"chat_id": chat_id, "text": text, "keyboard": keyboard})
        return 5000 + len(self.sent)

    def edit(self, chat_id, message_id, text, keyboard=None):
        self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text, "keyboard": keyboard})
        return True

    def answer(self, callback_id, text=""):
        self.answers.append(text)
        return True


def make_engine(cfg, transport=None, notifier=None, reply="رد تجريبي", now=None):
    transport = transport or FakeTransport()
    notifier = notifier or FakeNotifier()
    limiter = RateLimiter(cfg.get("limits") or {})
    clock = now or (lambda: 1_800_000_000.0)
    engine = Engine(cfg, lambda: None, limiter, transport, notifier, now_fn=clock)
    engine._ai_generate = lambda cfg_, ev_, history: (reply, None)
    return engine, transport, notifier


def make_tenant(cfg, reply="رد تجريبي", transport=None, notifier=None):
    engine, transport, notifier = make_engine(cfg, transport, notifier, reply)
    return SimpleNamespace(
        owner_id=cfg.get("owner_id"),
        cfg=cfg,
        engine=engine,
        limiter=engine.limiter,
        transport=transport,
        notifier=notifier,
        refresh_limits=lambda: setattr(engine.limiter, "limits", dict(cfg.get("limits") or {})),
    )
