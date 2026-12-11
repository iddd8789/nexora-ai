"""Where the Smart Mode config lives.

Render's free web services have an ephemeral disk, so a plain JSON file loses
every setting on each deploy. Two durable backends are provided and chained:

* ``SavedMessagesStore`` keeps the config JSON in the user's own Telegram
  "Saved Messages" chat, written through the userbot. Free, no extra account,
  and the user can open Telegram and see (or delete) it.
* ``GistStore`` keeps it in a private GitHub gist when a token is configured.
* ``FileStore`` is the always-available fallback (fine locally, lossy on
  Render).

``ChainedStore`` reads the first backend that answers and writes to all of
them, so a config change survives even if one backend is down.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time

import requests

log = logging.getLogger("smart_mode.stores")

CONFIG_MARKER = "SMART_MODE_CONFIG_V1"


class MemoryStore:
    def __init__(self, data=None):
        self.data = data

    def get(self):
        return self.data

    def put(self, data):
        self.data = data
        return True

    def name(self):
        return "memory"


class FileStore:
    def __init__(self, path):
        self.path = path

    def get(self):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("config read failed (%s): %s", self.path, exc)
            return None

    def put(self, data):
        directory = os.path.dirname(os.path.abspath(self.path)) or "."
        try:
            os.makedirs(directory, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=directory, prefix=".smart-config-")
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            return True
        except OSError as exc:
            log.warning("config write failed (%s): %s", self.path, exc)
            return False

    def name(self):
        return "file"


class GistStore:
    """Private gist as durable storage; needs a token with the gist scope."""

    MIN_INTERVAL = 10.0

    def __init__(self, token, gist_id, filename="smart_mode_config.json", session=None):
        self.token = token
        self.gist_id = gist_id
        self.filename = filename
        self.session = session or requests
        self._last_put = 0.0
        self._pending = None
        self._timer = None
        self._lock = threading.Lock()

    def _headers(self):
        return {
            "Authorization": "Bearer %s" % self.token,
            "Accept": "application/vnd.github+json",
        }

    def get(self):
        try:
            response = self.session.get(
                "https://api.github.com/gists/%s" % self.gist_id,
                headers=self._headers(),
                timeout=20,
            )
            if response.status_code != 200:
                log.warning("gist read %s", response.status_code)
                return None
            files = (response.json() or {}).get("files") or {}
            entry = files.get(self.filename) or {}
            content = entry.get("content")
            if entry.get("truncated") and entry.get("raw_url"):
                content = self.session.get(entry["raw_url"], timeout=20).text
            return json.loads(content) if content else None
        except Exception as exc:  # noqa: BLE001
            log.warning("gist read failed: %s", exc)
            return None

    def put(self, data):
        # The config is written on every handled message; GitHub does not need
        # that many PATCH calls, so writes are coalesced to one per interval.
        with self._lock:
            now = time.time()
            self._pending = data
            if now - self._last_put < self.MIN_INTERVAL:
                if self._timer is None:
                    self._timer = threading.Timer(self.MIN_INTERVAL - (now - self._last_put), self.flush)
                    self._timer.daemon = True
                    self._timer.start()
                return True
            self._last_put = now
            payload = self._pending
            self._pending = None
        return self._write(payload)

    def flush(self):
        """Write the newest pending config now (used by the throttle timer)."""
        with self._lock:
            self._timer = None
            payload = self._pending
            self._pending = None
            if payload is not None:
                self._last_put = time.time()
        if payload is None:
            return True
        return self._write(payload)

    def _write(self, data):
        try:
            response = self.session.patch(
                "https://api.github.com/gists/%s" % self.gist_id,
                headers=self._headers(),
                json={"files": {self.filename: {"content": json.dumps(data, ensure_ascii=False, indent=2)}}},
                timeout=20,
            )
            if response.status_code not in (200, 201):
                log.warning("gist write %s: %s", response.status_code, response.text[:200])
                return False
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("gist write failed: %s", exc)
            return False

    def name(self):
        return "gist"


class ChainedStore:
    def __init__(self, stores):
        self.stores = [store for store in stores if store is not None]

    def get(self):
        for store in self.stores:
            data = store.get()
            if isinstance(data, dict) and data:
                log.info("config loaded from %s", store.name())
                return data
        return None

    def put(self, data):
        results = [store.put(data) for store in self.stores]
        return any(results)

    def name(self):
        return "+".join(store.name() for store in self.stores) or "none"
