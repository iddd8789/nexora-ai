"""Smart Mode configuration.

Smart Mode is multi-tenant: every Telegram account that connects the bot as a
Business bot (Secretary Mode) gets its own settings, keyed by that account
owner's Telegram user id. Nothing about the owner's login is stored anywhere;
the only credential involved is the bot token the service already uses.

The store is one JSON document::

    {"version": 2, "tenants": {"<owner user id>": { ...tenant config... }}}

``normalize()`` is the only place that decides what a valid config looks like.
Anything malformed falls back to the default instead of raising, so a hand
edit or an older stored version can never stop the bot from starting.
"""
from __future__ import annotations

import copy
import re

PERSONALITIES = ("formal", "normal", "short", "fun")
PERSONALITY_LABELS = {
    "formal": "رسمي",
    "normal": "عادي",
    "short": "مختصر",
    "fun": "مرح",
}
MODES = ("suggest", "auto")
MODE_LABELS = {
    "suggest": "اقتراحات (بموافقتك قبل الإرسال)",
    "auto": "رد تلقائي",
}
MATCH_TYPES = ("contains", "exact", "startswith", "regex")
STORE_VERSION = 2

TENANT_DEFAULTS = {
    "enabled": True,
    "mode": "suggest",
    "personality": "normal",
    "owner_id": None,
    "owner_name": "",
    "timezone": "Africa/Cairo",
    "dnd": {"enabled": False, "start": "23:00", "end": "07:00"},
    "limits": {
        "max_per_hour": 8,
        "max_per_chat_per_hour": 2,
        "max_per_chat_per_day": 6,
        "min_gap_seconds": 25,
        "max_suggestions_per_hour": 30,
    },
    "always_reply": [],
    "never_reply": [],
    "only_reply_to": [],
    "paused_chats": [],
    "rules": [],
    "welcome": {
        "enabled": False,
        "text": "أهلاً بيك 👋 وصلتني رسالتك وهرد عليك في أقرب وقت.",
    },
    "skip_forwarded": True,
    "manual_pause_minutes": 30,
    "context_messages": 6,
    "max_reply_chars": 600,
    "search": False,
    "read_links": True,
    "connection": {},
    "welcomed": [],
    "known_senders": [],
    "stats": {},
}


def tenant_defaults() -> dict:
    return copy.deepcopy(TENANT_DEFAULTS)


def store_defaults() -> dict:
    return {"version": STORE_VERSION, "tenants": {}}


def _as_int(value, low, high, fallback):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(low, min(high, number))


def _as_bool(value, fallback):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "نعم", "شغال")
    if isinstance(value, (int, float)):
        return bool(value)
    return fallback


def parse_hhmm(value):
    """'7:5' -> '07:05'; anything unparseable -> None."""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"\s*(\d{1,2})\s*[:.٫]\s*(\d{1,2})\s*", value)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return "%02d:%02d" % (hour, minute)
    return None


def canonical_handle(value) -> str:
    """A sender id or @username, in the form the matcher compares against."""
    if value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    text = str(value).strip()
    if not text:
        return ""
    if text.startswith("@"):
        return "@" + text[1:].lower()
    return text


def _handle_list(value, limit=200):
    if isinstance(value, (str, int)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        handle = canonical_handle(item)
        if handle and handle not in out:
            out.append(handle)
    return out[-limit:]


def _id_list(value, limit=200):
    if isinstance(value, (str, int)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        try:
            number = int(item)
        except (TypeError, ValueError):
            continue
        if number not in out:
            out.append(number)
    return out[-limit:]


def _normalize_rule(raw, index):
    if not isinstance(raw, dict):
        return None
    pattern = str(raw.get("pattern") or "").strip()
    reply = str(raw.get("reply") or "").strip()
    if not pattern or not reply:
        return None
    match = str(raw.get("match") or "contains").strip().lower()
    if match not in MATCH_TYPES:
        match = "contains"
    try:
        rule_id = int(raw.get("id"))
    except (TypeError, ValueError):
        rule_id = index
    return {
        "id": rule_id,
        "match": match,
        "pattern": pattern[:200],
        "reply": reply[:2000],
        "enabled": _as_bool(raw.get("enabled", True), True),
        "ignore_dnd": _as_bool(raw.get("ignore_dnd", False), False),
    }


def normalize_tenant(raw, owner_id=None) -> dict:
    """Return a fully populated, valid tenant config."""
    cfg = tenant_defaults()
    if not isinstance(raw, dict):
        raw = {}

    cfg["enabled"] = _as_bool(raw.get("enabled"), cfg["enabled"])
    mode = str(raw.get("mode") or "").strip().lower()
    if mode in MODES:
        cfg["mode"] = mode
    personality = str(raw.get("personality") or "").strip().lower()
    if personality in PERSONALITIES:
        cfg["personality"] = personality

    owner = raw.get("owner_id", owner_id)
    try:
        cfg["owner_id"] = int(owner) if owner is not None else None
    except (TypeError, ValueError):
        cfg["owner_id"] = None
    cfg["owner_name"] = str(raw.get("owner_name") or "")[:64]

    zone = str(raw.get("timezone") or "").strip()
    if zone and re.fullmatch(r"[A-Za-z_]+/[A-Za-z_+\-0-9]+|[A-Za-z_]+", zone):
        cfg["timezone"] = zone

    dnd = raw.get("dnd") if isinstance(raw.get("dnd"), dict) else {}
    cfg["dnd"] = {
        "enabled": _as_bool(dnd.get("enabled"), False),
        "start": parse_hhmm(dnd.get("start")) or TENANT_DEFAULTS["dnd"]["start"],
        "end": parse_hhmm(dnd.get("end")) or TENANT_DEFAULTS["dnd"]["end"],
    }

    limits = raw.get("limits") if isinstance(raw.get("limits"), dict) else {}
    cfg["limits"] = {
        "max_per_hour": _as_int(limits.get("max_per_hour"), 1, 120, 8),
        "max_per_chat_per_hour": _as_int(limits.get("max_per_chat_per_hour"), 1, 30, 2),
        "max_per_chat_per_day": _as_int(limits.get("max_per_chat_per_day"), 1, 100, 6),
        "min_gap_seconds": _as_int(limits.get("min_gap_seconds"), 0, 3600, 25),
        "max_suggestions_per_hour": _as_int(limits.get("max_suggestions_per_hour"), 1, 500, 30),
    }

    cfg["always_reply"] = _handle_list(raw.get("always_reply"))
    cfg["never_reply"] = _handle_list(raw.get("never_reply"))
    cfg["only_reply_to"] = _handle_list(raw.get("only_reply_to"))
    cfg["paused_chats"] = _id_list(raw.get("paused_chats"))

    rules = []
    used_ids = set()
    raw_rules = raw.get("rules") if isinstance(raw.get("rules"), list) else []
    for index, item in enumerate(raw_rules, start=1):
        rule = _normalize_rule(item, index)
        if rule is None:
            continue
        while rule["id"] in used_ids:
            rule["id"] += 1
        used_ids.add(rule["id"])
        rules.append(rule)
    cfg["rules"] = rules[:100]

    welcome = raw.get("welcome") if isinstance(raw.get("welcome"), dict) else {}
    text = str(welcome.get("text") or "").strip()
    cfg["welcome"] = {
        "enabled": _as_bool(welcome.get("enabled"), False),
        "text": (text or TENANT_DEFAULTS["welcome"]["text"])[:900],
    }

    cfg["skip_forwarded"] = _as_bool(raw.get("skip_forwarded"), True)
    cfg["manual_pause_minutes"] = _as_int(raw.get("manual_pause_minutes"), 0, 1440, 30)
    cfg["context_messages"] = _as_int(raw.get("context_messages"), 0, 30, 6)
    cfg["max_reply_chars"] = _as_int(raw.get("max_reply_chars"), 80, 4000, 600)

    cfg["search"] = _as_bool(raw.get("search"), False)
    cfg["read_links"] = _as_bool(raw.get("read_links"), True)

    connection = raw.get("connection") if isinstance(raw.get("connection"), dict) else {}
    cfg["connection"] = {
        "id": str(connection.get("id") or "")[:200],
        "is_enabled": _as_bool(connection.get("is_enabled"), False),
        "can_reply": _as_bool(connection.get("can_reply"), False),
        "user_chat_id": connection.get("user_chat_id"),
        "updated": _as_int(connection.get("updated"), 0, 10 ** 12, 0),
    }

    cfg["welcomed"] = [str(item) for item in (raw.get("welcomed") or []) if str(item)][-500:]
    cfg["known_senders"] = [str(item) for item in (raw.get("known_senders") or []) if str(item)][-1000:]

    stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
    cfg["stats"] = {str(key)[:40]: _as_int(value, 0, 10 ** 9, 0) for key, value in stats.items()}
    return cfg


def normalize(raw) -> dict:
    """Return a valid whole-store document."""
    store = store_defaults()
    if not isinstance(raw, dict):
        return store
    tenants = raw.get("tenants") if isinstance(raw.get("tenants"), dict) else {}
    for key, value in tenants.items():
        try:
            owner_id = int(key)
        except (TypeError, ValueError):
            continue
        store["tenants"][str(owner_id)] = normalize_tenant(value, owner_id)
    return store


def bump_stat(cfg: dict, key: str, amount: int = 1) -> None:
    stats = cfg.setdefault("stats", {})
    stats[key] = int(stats.get(key, 0)) + amount


def next_rule_id(cfg: dict) -> int:
    return max([rule["id"] for rule in cfg.get("rules", [])] or [0]) + 1


def remember(cfg: dict, key: str, value: str, limit: int) -> None:
    """Append ``value`` to a capped list inside the config."""
    items = list(cfg.get(key) or [])
    if value in items:
        return
    items.append(value)
    cfg[key] = items[-limit:]
