from smart_mode.config import normalize_tenant
from smart_mode.policy import Event

from .fakes import FakeNotifier, FakeTransport, make_engine


def cfg(**overrides):
    raw = {"enabled": True, "owner_id": 1, "timezone": "UTC", "mode": "suggest"}
    raw.update(overrides)
    return normalize_tenant(raw, owner_id=1)


def event(**overrides):
    data = {"sender_id": 500, "chat_id": 900, "text": "السلام عليكم", "sender_name": "أحمد", "message_id": 77}
    data.update(overrides)
    return Event(**data)


def test_suggest_mode_posts_a_card_and_sends_nothing():
    engine, transport, notifier = make_engine(cfg())
    decision = engine.on_incoming(event())
    assert decision.action == "suggest"
    assert transport.sent == []
    assert len(notifier.sent) == 1
    card = notifier.sent[0]
    assert "رسالة من أحمد" in card["text"]
    buttons = [button["callback_data"] for row in card["keyboard"]["inline_keyboard"] for button in row]
    assert any(data.startswith("sm:s:") for data in buttons)
    assert any(data.startswith("sm:e:") for data in buttons)
    assert any(data.startswith("sm:x:") for data in buttons)
    assert len(engine.pending) == 1


def test_auto_mode_sends_the_draft():
    engine, transport, notifier = make_engine(cfg(mode="auto"), reply="وعليكم السلام")
    engine.on_incoming(event())
    assert transport.sent == [{"chat_id": 900, "text": "وعليكم السلام", "reply_to": 77}]
    assert notifier.sent == []


def test_custom_rule_wins_over_ai():
    engine, transport, _ = make_engine(
        cfg(mode="auto", rules=[{"pattern": "سعر", "reply": "السعر على الخاص"}]),
        reply="رد من الموديل",
    )
    engine.on_incoming(event(text="السعر كام؟"))
    assert transport.sent[0]["text"] == "السعر على الخاص"


def test_welcome_fires_once_per_sender():
    clock = [1_800_000_000.0]
    engine, transport, notifier = make_engine(
        cfg(mode="auto", welcome={"enabled": True, "text": "أهلاً بيك"}),
        now=lambda: clock[0],
    )
    engine.on_incoming(event(text="هاي", sender_id=42))
    clock[0] += 120  # past the 60s cooldown after our own send
    engine.on_incoming(event(text="تاني رسالة", sender_id=42))
    assert transport.sent[0]["text"] == "أهلاً بيك"
    assert transport.sent[1]["text"] == "رد تجريبي"
    assert "42" in engine.cfg["known_senders"]


def test_approve_sends_through_transport():
    engine, transport, notifier = make_engine(cfg(), reply="تمام")
    engine.on_incoming(event())
    token = next(iter(engine.pending))
    assert engine.handle_callback("cb1", "sm:s:" + token) is True
    assert transport.sent == [{"chat_id": 900, "text": "تمام", "reply_to": 77}]
    assert notifier.edits and "اتبعت" in notifier.edits[-1]["text"]
    assert engine.pending == {}


def test_edit_then_approve_uses_the_new_text():
    engine, transport, notifier = make_engine(cfg(), reply="الأول")
    engine.on_incoming(event())
    token = next(iter(engine.pending))
    engine.handle_callback("cb1", "sm:e:" + token)
    assert engine.edit_wait[1] == token
    assert engine.handle_owner_text(1, "الرد المعدل") is True
    assert engine.pending[token]["reply"] == "الرد المعدل"
    engine.handle_callback("cb2", "sm:s:" + token)
    assert transport.sent[0]["text"] == "الرد المعدل"


def test_owner_text_is_not_used_when_nothing_is_being_edited():
    engine, _, _ = make_engine(cfg())
    assert engine.handle_owner_text(1, "كلام عادي") is False


def test_drop_discards_the_suggestion():
    engine, transport, notifier = make_engine(cfg())
    engine.on_incoming(event())
    token = next(iter(engine.pending))
    engine.handle_callback("cb", "sm:x:" + token)
    assert transport.sent == []
    assert engine.pending == {}
    assert "اتجاهل" in notifier.edits[-1]["text"]


def test_pause_button_stops_that_chat():
    engine, _, _ = make_engine(cfg())
    engine.on_incoming(event())
    token = next(iter(engine.pending))
    engine.handle_callback("cb", "sm:p:" + token)
    assert 900 in engine.cfg["paused_chats"]
    decision = engine.on_incoming(event(text="رسالة تانية"))
    assert decision.reason == "chat_paused"


def test_old_token_is_answered_gracefully():
    engine, _, notifier = make_engine(cfg())
    engine.handle_callback("cb", "sm:s:deadbeef")
    assert notifier.answers[-1].startswith("الاقتراح ده قديم")


def test_manual_reply_pauses_the_chat():
    engine, transport, _ = make_engine(cfg(mode="auto", manual_pause_minutes=10))
    engine.on_outgoing(900)
    decision = engine.on_incoming(event())
    assert decision.reason == "manual_pause"
    assert transport.sent == []


def test_rate_limit_blocks_second_send():
    engine, transport, _ = make_engine(
        cfg(mode="auto", limits={"max_per_hour": 1, "max_per_chat_per_hour": 1,
                                 "max_per_chat_per_day": 1, "min_gap_seconds": 0,
                                 "max_suggestions_per_hour": 5})
    )
    engine.on_incoming(event())
    decision = engine.on_incoming(event(chat_id=901, sender_id=501))
    assert len(transport.sent) == 1
    assert decision.reason.startswith("rate_")


def test_min_gap_blocks_a_quick_second_send():
    engine, transport, _ = make_engine(
        cfg(mode="auto", limits={"max_per_hour": 10, "max_per_chat_per_hour": 10,
                                 "max_per_chat_per_day": 10, "min_gap_seconds": 60,
                                 "max_suggestions_per_hour": 10})
    )
    engine.on_incoming(event())
    engine.paused.pop(900, None)
    ok, _ = engine.deliver(event(), "رسالة تانية")
    assert ok is False
    assert len(transport.sent) == 1


def test_send_failure_is_reported_to_the_owner():
    engine, transport, notifier = make_engine(cfg(mode="auto"), transport=FakeTransport(fail=True))
    engine.on_incoming(event())
    assert transport.sent == []
    assert any("مقدرتش أبعت" in item["text"] for item in notifier.sent)


def test_ai_failure_still_offers_an_empty_card():
    engine, transport, notifier = make_engine(cfg())
    engine._ai_generate = lambda cfg_, ev_, history: (None, "status_429")
    engine.on_incoming(event())
    assert "مقدرتش أجهز رد" in notifier.sent[0]["text"]
    token = next(iter(engine.pending))
    assert engine.pending[token]["reply"] == ""


def test_status_line_reflects_connection_state():
    engine, _, _ = make_engine(cfg())
    assert engine.status_line().startswith("شغال")
    engine.cfg["enabled"] = False
    assert engine.status_line() == "متوقف"


def test_card_lists_sources_when_grounded():
    engine, transport, notifier = make_engine(cfg())
    meta = {"sources": [{"uri": "https://example.com/a", "title": "Example A"}],
            "queries": [], "tools": ["google_search"], "fallback": False}
    engine._ai_generate = lambda cfg_, ev_, history: ("رد", None, meta)
    engine.on_incoming(event())
    card = notifier.sent[0]["text"]
    assert "🔎 المصادر" in card
    assert "https://example.com/a" in card


def test_card_mentions_tool_fallback():
    engine, transport, notifier = make_engine(cfg(search=True))
    meta = {"sources": [], "queries": [], "tools": [], "fallback": True}
    engine._ai_generate = lambda cfg_, ev_, history: ("رد", None, meta)
    engine.on_incoming(event())
    assert "من غير بحث" in notifier.sent[0]["text"]
