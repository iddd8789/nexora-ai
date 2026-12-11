from smart_mode.rules import entry_matches, find_rule, normalize_text, rule_matches


def test_normalize_text_unifies_arabic_forms():
    assert normalize_text("السَّلَامُ عَلَيْكُمْ") == "السلام عليكم"
    assert normalize_text("إزاي حالك") == normalize_text("ازاي حالك")
    assert normalize_text("مصطفى") == normalize_text("مصطفي")
    assert normalize_text("٣ رسايل") == "3 رسايل"
    # tatweel is removed and ta-marbuta is unified with ha on purpose
    assert normalize_text("  كلمـة   تانية ") == "كلمه تانيه"


def test_contains_matches_across_diacritics_and_variants():
    rule = {"match": "contains", "pattern": "السلام عليكم"}
    assert rule_matches(rule, "السَّلَامُ عَلَيْكُمْ ورحمة الله")
    assert not rule_matches(rule, "صباح الخير")


def test_exact_startswith_regex():
    assert rule_matches({"match": "exact", "pattern": "سعر"}, "سعر")
    assert not rule_matches({"match": "exact", "pattern": "سعر"}, "كام سعر")
    assert rule_matches({"match": "startswith", "pattern": "سعر"}, "سعر كام")
    assert rule_matches({"match": "regex", "pattern": r"^سعر\s+\d+"}, "سعر 100")
    assert not rule_matches({"match": "regex", "pattern": "("}, "سعر 100")


def test_find_rule_respects_order_and_enabled_flag():
    rules = [
        {"id": 1, "match": "contains", "pattern": "سعر", "reply": "first", "enabled": False},
        {"id": 2, "match": "contains", "pattern": "سعر", "reply": "second", "enabled": True},
        {"id": 3, "match": "contains", "pattern": "سعر", "reply": "third", "enabled": True},
    ]
    assert find_rule(rules, "السعر كام؟")["reply"] == "second"
    assert find_rule([], "أي حاجة") is None
    assert find_rule(rules, "حاجة تانية") is None


def test_entry_matches_id_and_username():
    entries = ["12345", "@ahmed"]
    assert entry_matches(entries, 12345, None)
    assert entry_matches(entries, 999, "Ahmed")
    assert not entry_matches(entries, 999, "sara")
    assert not entry_matches([], 12345, "ahmed")
