"""The decision that decides whether Smart Mode acts on one incoming message.

All the user's rules (allow/block lists, quiet hours, rate limits, manual
pause, custom keyword replies, welcome message, mode) plus the Business bot
constraints (connection enabled, ``can_reply`` right, 24-hour reply window)
live here as one pure function, so every branch is testable without Telegram.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time as dtime

from .rules import entry_matches, find_rule

ACTIONS = ("ignore", "rule", "welcome", "suggest", "auto")
REPLY_WINDOW = 24 * 3600


@dataclass
class Event:
    """One incoming business message, in the shape the policy needs."""

    sender_id: int | None
    chat_id: int | None
    text: str = ""
    is_private: bool = True
    sender_is_bot: bool = False
    is_forwarded: bool = False
    sender_name: str = ""
    sender_username: str = ""
    is_first_contact: bool = False
    message_id: int | None = None
    date: float = 0.0
    connection_id: str = ""
    can_reply: bool = True
    is_service: bool = False


@dataclass
class Decision:
    action: str
    reason: str
    rule: dict | None = field(default=None)


def _zone(name):
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name or "Africa/Cairo")
    except Exception:  # noqa: BLE001 - missing tzdata or a bad zone name
        return None


def local_time(cfg: dict, now_ts: float) -> dtime:
    zone = _zone(cfg.get("timezone"))
    moment = datetime.fromtimestamp(now_ts, zone) if zone else datetime.fromtimestamp(now_ts)
    return moment.time()


def in_dnd(cfg: dict, now_ts: float) -> bool:
    """Quiet hours, including windows that cross midnight (23:00 -> 07:00)."""
    dnd = cfg.get("dnd") or {}
    if not dnd.get("enabled"):
        return False
    try:
        start_h, start_m = [int(part) for part in str(dnd.get("start")).split(":")]
        end_h, end_m = [int(part) for part in str(dnd.get("end")).split(":")]
    except (TypeError, ValueError):
        return False
    now = local_time(cfg, now_ts)
    start = dtime(start_h, start_m)
    end = dtime(end_h, end_m)
    if start == end:
        return False
    if start < end:
        return start <= now < end
    return now >= start or now < end


def decide(cfg: dict, ev: Event, now: float, limiter=None, paused_until=None) -> Decision:
    connection = cfg.get("connection") or {}
    if not cfg.get("enabled"):
        return Decision("ignore", "disabled")
    if connection.get("id") and not connection.get("is_enabled", True):
        return Decision("ignore", "connection_off")
    if not ev.can_reply:
        return Decision("ignore", "no_reply_right")
    if connection.get("id") and not connection.get("can_reply", True):
        return Decision("ignore", "no_reply_right")
    if not ev.is_private:
        return Decision("ignore", "not_private")
    if ev.is_service:
        return Decision("ignore", "service_message")
    if ev.sender_is_bot:
        return Decision("ignore", "bot")
    if cfg.get("owner_id") and ev.sender_id == cfg.get("owner_id"):
        return Decision("ignore", "self")
    if ev.chat_id in (cfg.get("paused_chats") or []):
        return Decision("ignore", "chat_paused")
    if ev.is_forwarded and cfg.get("skip_forwarded"):
        return Decision("ignore", "forwarded")
    if entry_matches(cfg.get("never_reply"), ev.sender_id, ev.sender_username):
        return Decision("ignore", "blocked_sender")

    only = cfg.get("only_reply_to") or []
    if only and not entry_matches(only, ev.sender_id, ev.sender_username):
        return Decision("ignore", "not_in_only_list")

    always = entry_matches(cfg.get("always_reply"), ev.sender_id, ev.sender_username)
    rule = find_rule(cfg.get("rules"), ev.text)

    if in_dnd(cfg, now) and not always and not (rule and rule.get("ignore_dnd")):
        return Decision("ignore", "dnd")

    if paused_until and paused_until > now:
        return Decision("ignore", "manual_pause")

    if rule is not None:
        if limiter is not None:
            ok, why = limiter.check_send(ev.chat_id, now)
            if not ok:
                return Decision("ignore", "rate_" + why)
        return Decision("rule", "custom_rule", rule=rule)

    if ev.is_first_contact and (cfg.get("welcome") or {}).get("enabled"):
        if limiter is not None:
            ok, why = limiter.check_send(ev.chat_id, now)
            if not ok:
                return Decision("ignore", "rate_" + why)
        return Decision("welcome", "welcome_message")

    if cfg.get("mode") == "auto":
        if limiter is not None:
            ok, why = limiter.check_send(ev.chat_id, now)
            if not ok:
                return Decision("ignore", "rate_" + why)
        return Decision("auto", "auto_mode")

    if limiter is not None:
        ok, why = limiter.check_suggestion(now)
        if not ok:
            return Decision("ignore", "rate_" + why)
    return Decision("suggest", "suggest_mode")
