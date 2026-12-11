import json

from smart_mode.config import (
    bump_stat,
    canonical_handle,
    next_rule_id,
    normalize,
    normalize_tenant,
    parse_hhmm,
    remember,
    tenant_defaults,
)


def test_tenant_defaults_are_valid():
    cfg = normalize_tenant({})
    assert cfg["enabled"] is True
    assert cfg["mode"] == "suggest"
    assert cfg["personality"] == "normal"
    assert cfg["dnd"] == {"enabled": False, "start": "23:00", "end": "07:00"}
    assert cfg["limits"]["max_per_hour"] == 8


def test_parse_hhmm():
    assert parse_hhmm("7:5") == "07:05"
    assert parse_hhmm(" 23:00 ") == "23:00"
    assert parse_hhmm("24:00") is None
    assert parse_hhmm("abc") is None
    assert parse_hhmm(None) is None


def test_normalize_keeps_good_values_and_repairs_bad_ones():
    raw = {
        "enabled": "off",
        "mode": "AUTO",
        "personality": "funny",
        "limits": {"max_per_hour": "999", "min_gap_seconds": "abc"},
        "dnd": {"enabled": "on", "start": "9:0", "end": "bad"},
        "rules": [{"pattern": "سعر", "reply": "على الخاص"}, {"pattern": "", "reply": "x"}, "junk"],
    }
    cfg = normalize_tenant(raw, owner_id=42)
    assert cfg["enabled"] is False
    assert cfg["mode"] == "auto"
    assert cfg["personality"] == "normal"          # unknown value falls back
    assert cfg["limits"]["max_per_hour"] == 120    # clamped
    assert cfg["limits"]["min_gap_seconds"] == 25  # fallback
    assert cfg["dnd"]["enabled"] is True
    assert cfg["dnd"]["start"] == "09:00"
    assert cfg["dnd"]["end"] == "07:00"
    assert len(cfg["rules"]) == 1
    assert cfg["owner_id"] == 42


def test_rule_ids_are_unique_and_sequential():
    raw = {"rules": [
        {"id": 1, "pattern": "a", "reply": "1"},
        {"id": 1, "pattern": "b", "reply": "2"},
        {"pattern": "c", "reply": "3"},
    ]}
    cfg = normalize_tenant(raw)
    ids = [rule["id"] for rule in cfg["rules"]]
    assert len(ids) == len(set(ids)) == 3
    assert next_rule_id(cfg) == 4


def test_handles_are_canonical():
    cfg = normalize_tenant({"always_reply": ["@Ahmed", 123, "123", "@ahmed"], "paused_chats": ["5", "x", 5]})
    assert cfg["always_reply"] == ["@ahmed", "123"]
    assert cfg["paused_chats"] == [5]
    assert canonical_handle(7) == "7"
    assert canonical_handle(" @Mo ") == "@mo"


def test_store_roundtrip():
    store = normalize({"tenants": {"42": {"mode": "auto", "rules": [{"pattern": "hi", "reply": "hey"}]}}})
    assert set(store["tenants"]) == {"42"}
    assert store["tenants"]["42"]["mode"] == "auto"
    again = normalize(json.loads(json.dumps(store)))
    assert again == store
    # junk input never raises
    assert normalize("nope") == {"version": 2, "tenants": {}}
    assert normalize({"tenants": {"abc": {}}}) == {"version": 2, "tenants": {}}


def test_helpers():
    cfg = tenant_defaults()
    bump_stat(cfg, "received")
    bump_stat(cfg, "received", 2)
    assert cfg["stats"]["received"] == 3
    remember(cfg, "known_senders", "7", 2)
    remember(cfg, "known_senders", "8", 2)
    remember(cfg, "known_senders", "9", 2)
    assert cfg["known_senders"] == ["8", "9"]
