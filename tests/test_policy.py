from datetime import datetime, timezone

from smart_mode.config import normalize_tenant
from smart_mode.policy import Event, decide, in_dnd
from smart_mode.ratelimit import RateLimiter


def ts(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc).timestamp()


def base_cfg(**overrides):
    raw = {"enabled": True, "timezone": "UTC", "owner_id": 1}
    raw.update(overrides)
    return normalize_tenant(raw, owner_id=1)


def ev(**overrides):
    data = {"sender_id": 500, "chat_id": 900, "text": "السلام عليكم"}
    data.update(overrides)
    return Event(**data)


def test_disabled_and_connection_states():
    assert decide(base_cfg(enabled=False), ev(), ts(11, 10)).reason == "disabled"
    off = base_cfg(connection={"id": "c1", "is_enabled": False})
    assert decide(off, ev(), ts(11, 10)).reason == "connection_off"
    no_rights = base_cfg(connection={"id": "c1", "is_enabled": True, "can_reply": False})
    assert decide(no_rights, ev(), ts(11, 10)).reason == "no_reply_right"
    assert decide(base_cfg(), ev(can_reply=False), ts(11, 10)).reason == "no_reply_right"


def test_skips_bots_groups_self_and_paused_chats():
    cfg = base_cfg(paused_chats=[900])
    assert decide(cfg, ev(sender_is_bot=True), ts(11, 10)).reason == "bot"
    assert decide(cfg, ev(is_private=False), ts(11, 10)).reason == "not_private"
    assert decide(cfg, ev(sender_id=1), ts(11, 10)).reason == "self"
    assert decide(cfg, ev(), ts(11, 10)).reason == "chat_paused"
    assert decide(base_cfg(), ev(is_service=True), ts(11, 10)).reason == "service_message"


def test_block_and_only_lists():
    cfg = base_cfg(never_reply=["@spam"])
    assert decide(cfg, ev(sender_username="spam"), ts(11, 10)).reason == "blocked_sender"
    only = base_cfg(only_reply_to=["@vip"])
    assert decide(only, ev(sender_username="other"), ts(11, 10)).reason == "not_in_only_list"
    assert decide(only, ev(sender_username="VIP"), ts(11, 10)).action == "suggest"


def test_forwarded_is_skipped_by_default():
    assert decide(base_cfg(), ev(is_forwarded=True), ts(11, 10)).reason == "forwarded"
    assert decide(base_cfg(skip_forwarded=False), ev(is_forwarded=True), ts(11, 10)).action == "suggest"


def test_dnd_same_day_window():
    cfg = base_cfg(dnd={"enabled": True, "start": "09:00", "end": "17:00"})
    assert in_dnd(cfg, ts(11, 12)) is True
    assert in_dnd(cfg, ts(11, 8)) is False
    assert decide(cfg, ev(), ts(11, 12)).reason == "dnd"
    assert decide(cfg, ev(), ts(11, 20)).action == "suggest"


def test_dnd_window_across_midnight():
    cfg = base_cfg(dnd={"enabled": True, "start": "23:00", "end": "07:00"})
    assert in_dnd(cfg, ts(11, 23, 30)) is True
    assert in_dnd(cfg, ts(11, 2)) is True
    assert in_dnd(cfg, ts(11, 12)) is False


def test_always_reply_bypasses_dnd():
    cfg = base_cfg(
        dnd={"enabled": True, "start": "00:00", "end": "23:59"},
        always_reply=["@boss"],
    )
    assert decide(cfg, ev(sender_username="boss"), ts(11, 12)).action == "suggest"


def test_custom_rule_ignores_dnd_when_asked():
    cfg = base_cfg(
        dnd={"enabled": True, "start": "00:00", "end": "23:59"},
        rules=[{"pattern": "سعر", "reply": "على الخاص", "ignore_dnd": True}],
    )
    decision = decide(cfg, ev(text="السعر كام"), ts(11, 12))
    assert decision.action == "rule"
    assert decision.rule["reply"] == "على الخاص"


def test_manual_pause_blocks_then_expires():
    cfg = base_cfg()
    now = ts(11, 12)
    assert decide(cfg, ev(), now, paused_until=now + 60).reason == "manual_pause"
    assert decide(cfg, ev(), now, paused_until=now - 60).action == "suggest"


def test_welcome_only_for_first_contact():
    cfg = base_cfg(welcome={"enabled": True, "text": "أهلاً"})
    assert decide(cfg, ev(is_first_contact=True), ts(11, 12)).action == "welcome"
    assert decide(cfg, ev(is_first_contact=False), ts(11, 12)).action == "suggest"


def test_auto_vs_suggest_mode():
    assert decide(base_cfg(mode="auto"), ev(), ts(11, 12)).action == "auto"
    assert decide(base_cfg(mode="suggest"), ev(), ts(11, 12)).action == "suggest"


def test_rate_limit_blocks_sends():
    cfg = base_cfg(
        mode="auto",
        limits={"max_per_hour": 1, "max_per_chat_per_hour": 1,
                "max_per_chat_per_day": 1, "min_gap_seconds": 0,
                "max_suggestions_per_hour": 5},
    )
    limiter = RateLimiter(cfg["limits"])
    now = ts(11, 12)
    limiter.record_send(900, now)
    assert decide(cfg, ev(), now, limiter=limiter).reason == "rate_hour_total"
