"""Sliding-window rate limits.

Every automatic send and every AI suggestion is counted, so a burst of
incoming messages can never turn into a burst of outgoing ones. The limiter
keeps its counters in memory and can dump/load them as JSON so the numbers
survive a redeploy.
"""
from __future__ import annotations

import time

HOUR = 3600


class RateLimiter:
    def __init__(self, limits: dict, now_fn=time.time):
        self.limits = dict(limits or {})
        self._now = now_fn
        self._sends = []          # timestamps of every automatic send
        self._suggests = []       # timestamps of every AI suggestion
        self._per_chat = {}       # chat_id -> [timestamps]
        self._per_day = {}        # chat_id -> {"day": "2026-12-11", "count": n}

    # ---------------------------------------------------------------- helpers
    def _prune(self, now):
        cutoff = now - HOUR
        self._sends = [ts for ts in self._sends if ts > cutoff]
        self._suggests = [ts for ts in self._suggests if ts > cutoff]
        for chat_id, stamps in list(self._per_chat.items()):
            kept = [ts for ts in stamps if ts > cutoff]
            if kept:
                self._per_chat[chat_id] = kept
            else:
                self._per_chat.pop(chat_id, None)

    def _day_key(self, now):
        return time.strftime("%Y-%m-%d", time.localtime(now))

    def _day_count(self, chat_id, now):
        entry = self._per_day.get(chat_id) or {}
        if entry.get("day") != self._day_key(now):
            return 0
        return int(entry.get("count") or 0)

    # ------------------------------------------------------------------ check
    def check_send(self, chat_id, now=None):
        """(ok, reason) for one more automatic send to ``chat_id``."""
        now = self._now() if now is None else now
        self._prune(now)
        if len(self._sends) >= int(self.limits.get("max_per_hour", 8)):
            return False, "hour_total"
        chat_stamps = self._per_chat.get(str(chat_id)) or []
        if len(chat_stamps) >= int(self.limits.get("max_per_chat_per_hour", 2)):
            return False, "hour_chat"
        if self._day_count(str(chat_id), now) >= int(self.limits.get("max_per_chat_per_day", 6)):
            return False, "day_chat"
        return True, ""

    def check_suggestion(self, now=None):
        now = self._now() if now is None else now
        self._prune(now)
        if len(self._suggests) >= int(self.limits.get("max_suggestions_per_hour", 30)):
            return False, "hour_suggestions"
        return True, ""

    def record_send(self, chat_id, now=None):
        now = self._now() if now is None else now
        self._sends.append(now)
        key = str(chat_id)
        self._per_chat.setdefault(key, []).append(now)
        day = self._day_key(now)
        entry = self._per_day.get(key) or {}
        if entry.get("day") != day:
            entry = {"day": day, "count": 0}
        entry["count"] = int(entry.get("count") or 0) + 1
        self._per_day[key] = entry

    def record_suggestion(self, now=None):
        now = self._now() if now is None else now
        self._suggests.append(now)

    # ------------------------------------------------------------- persistence
    def snapshot(self) -> dict:
        return {
            "sends": list(self._sends),
            "suggests": list(self._suggests),
            "per_chat": {key: list(value) for key, value in self._per_chat.items()},
            "per_day": dict(self._per_day),
        }

    def load(self, data) -> None:
        if not isinstance(data, dict):
            return
        try:
            self._sends = [float(ts) for ts in data.get("sends") or []]
            self._suggests = [float(ts) for ts in data.get("suggests") or []]
            self._per_chat = {
                str(key): [float(ts) for ts in value]
                for key, value in (data.get("per_chat") or {}).items()
            }
            self._per_day = {
                str(key): {"day": str(value.get("day")), "count": int(value.get("count") or 0)}
                for key, value in (data.get("per_day") or {}).items()
                if isinstance(value, dict)
            }
        except (TypeError, ValueError):
            self._sends, self._suggests, self._per_chat, self._per_day = [], [], {}, {}
