from smart_mode.ratelimit import RateLimiter


LIMITS = {
    "max_per_hour": 3,
    "max_per_chat_per_hour": 2,
    "max_per_chat_per_day": 3,
    "min_gap_seconds": 0,
    "max_suggestions_per_hour": 2,
}


def test_global_hour_cap():
    now = [1000.0]
    limiter = RateLimiter(LIMITS, now_fn=lambda: now[0])
    assert limiter.check_send(1)[0] is True
    for chat in (1, 2, 3):
        limiter.record_send(chat)
    ok, why = limiter.check_send(4)
    assert ok is False and why == "hour_total"


def test_per_chat_hour_cap_and_window_expiry():
    now = [1000.0]
    limiter = RateLimiter(LIMITS, now_fn=lambda: now[0])
    limiter.record_send(1)
    limiter.record_send(1)
    ok, why = limiter.check_send(1)
    assert (ok, why) == (False, "hour_chat")
    now[0] += 3601  # an hour later the window is empty again
    assert limiter.check_send(1)[0] is True


def test_per_chat_day_cap():
    now = [1000.0]
    limiter = RateLimiter({**LIMITS, "max_per_chat_per_hour": 10, "max_per_hour": 10}, now_fn=lambda: now[0])
    limiter.record_send(7)
    now[0] += 3601
    limiter.record_send(7)
    now[0] += 3601
    limiter.record_send(7)
    now[0] += 3601
    ok, why = limiter.check_send(7)
    assert (ok, why) == (False, "day_chat")


def test_suggestion_cap():
    limiter = RateLimiter(LIMITS, now_fn=lambda: 1000.0)
    limiter.record_suggestion()
    limiter.record_suggestion()
    assert limiter.check_suggestion() == (False, "hour_suggestions")


def test_snapshot_roundtrip():
    limiter = RateLimiter(LIMITS, now_fn=lambda: 1000.0)
    limiter.record_send(5)
    limiter.record_suggestion()
    data = limiter.snapshot()
    other = RateLimiter(LIMITS, now_fn=lambda: 1000.0)
    other.load(data)
    assert other.snapshot() == data
    other.load({"sends": "not-a-list", "per_chat": 5})
    assert other.snapshot()["sends"] == []
