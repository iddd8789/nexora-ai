from smart_mode.config import normalize_tenant
from smart_mode.persona import build_system_prompt, clean_reply, detect_language


def test_detect_language():
    assert detect_language("ازيك عامل ايه") == "ar"
    assert detect_language("hello, how are you?") == "en"
    assert detect_language("привет как дела") == "ru"
    assert detect_language("12345") == "other"
    assert detect_language("") == "other"


def test_prompt_carries_personality_and_language():
    cfg = normalize_tenant({"personality": "fun", "owner_name": "مروان", "max_reply_chars": 300})
    prompt = build_system_prompt(cfg, contact_name="أحمد", lang="en")
    assert "مرح" in prompt
    assert "الإنجليزية" in prompt
    assert "مروان" in prompt
    assert "أحمد" in prompt
    assert "300" in prompt


def test_prompt_warns_against_commitments():
    prompt = build_system_prompt(normalize_tenant({}), contact_name="سارة", lang="ar")
    assert "مفيش وعود" in prompt
    assert "متكشفش" in prompt


def test_clean_reply_strips_wrappers_and_caps():
    assert clean_reply('الرد: أهلاً بيك') == "أهلاً بيك"
    assert clean_reply('"تمام يا فندم"') == "تمام يا فندم"
    long_text = "جملة طويلة. " * 100
    cleaned = clean_reply(long_text, limit=100)
    assert len(cleaned) <= 100
    assert cleaned.endswith(".")


def test_clean_reply_keeps_short_text():
    assert clean_reply("ماشي", 600) == "ماشي"


def test_now_context_formats_the_owners_time():
    from smart_mode.persona import now_context

    from datetime import datetime, timezone

    cfg = normalize_tenant({"timezone": "Africa/Cairo"})
    # 2026-12-11 06:45 in Cairo (UTC+2) is a Friday
    stamp = datetime(2026, 12, 11, 4, 45, tzinfo=timezone.utc).timestamp()
    text = now_context(cfg, stamp)
    assert "الجمعة 11 ديسمبر 2026" in text
    assert "6:45 صباحاً" in text
    assert "Africa/Cairo" in text


def test_now_context_respects_the_timezone():
    from smart_mode.persona import now_context

    cairo = now_context(normalize_tenant({"timezone": "Africa/Cairo"}), 1796976300)
    tokyo = now_context(normalize_tenant({"timezone": "Asia/Tokyo"}), 1796976300)
    assert cairo != tokyo


def test_prompt_without_now_text_stays_valid():
    prompt = build_system_prompt(normalize_tenant({}), "أحمد", "ar")
    assert "المعلومات الحالية" not in prompt
