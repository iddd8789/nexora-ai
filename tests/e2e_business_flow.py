"""End-to-end check of the Business-bot flow against a fake Bot API.

Run it from the project root::

    python3 tests/e2e_business_flow.py

It starts a fake Telegram Bot API + fake Gemini endpoint, launches the real
``bot.py`` against them, feeds a ``business_connection`` and a
``business_message`` update, then presses the "send" button on the suggestion
card and checks that the reply goes out on the business connection. No real
Telegram account or API key is involved.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOT_TOKEN = "123456:TEST-TOKEN"
API_PORT = 8899
HEALTH_PORT = 8900
REPLY = "وعليكم السلام ورحمة الله وبركاته 🌙"

STATE = {"updates": [], "sent": [], "edits": [], "answers": [], "gemini": 0, "gemini_payloads": []}
LOCK = threading.Lock()
NEXT_ID = [100]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        return

    def _json(self, payload, code=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path.endswith("/getUpdates"):
            offset = int((parse_qs(parsed.query).get("offset") or ["0"])[0])
            with LOCK:
                batch = [item for item in STATE["updates"] if item["update_id"] >= offset]
            time.sleep(0.25)
            return self._json({"ok": True, "result": batch})
        return self._json({"ok": False, "description": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            payload = {}
        path = urlparse(self.path).path

        if ":generateContent" in path:
            with LOCK:
                STATE["gemini"] += 1
                STATE["gemini_payloads"].append(payload)
            return self._json({"candidates": [{"content": {"parts": [{"text": REPLY}]}}]})

        method = path.rsplit("/", 1)[-1]
        if method == "sendMessage":
            with LOCK:
                NEXT_ID[0] += 1
                STATE["sent"].append(payload)
                message_id = NEXT_ID[0]
            return self._json({"ok": True, "result": {"message_id": message_id, "date": int(time.time()),
                                                      "chat": {"id": payload.get("chat_id")}, "text": payload.get("text")}})
        if method == "editMessageText":
            with LOCK:
                STATE["edits"].append(payload)
            return self._json({"ok": True, "result": True})
        if method == "answerCallbackQuery":
            with LOCK:
                STATE["answers"].append(payload)
            return self._json({"ok": True, "result": True})
        return self._json({"ok": True, "result": True})


def push(update):
    with LOCK:
        update["update_id"] = len(STATE["updates"]) + 1
        STATE["updates"].append(update)


def wait_for(predicate, timeout=25.0, label=""):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with LOCK:
            value = predicate()
        if value:
            return value
        time.sleep(0.2)
    raise SystemExit("timed out waiting for %s" % (label or "condition"))


def main():
    server = ThreadingHTTPServer(("127.0.0.1", API_PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    push({
        "business_connection": {
            "id": "conn-e2e",
            "user": {"id": 777, "first_name": "مروان"},
            "user_chat_id": 777,
            "date": int(time.time()),
            "is_enabled": True,
            "rights": {"can_reply": True, "can_read_messages": True},
        }
    })
    push({
        "business_message": {
            "message_id": 55,
            "date": int(time.time()),
            "business_connection_id": "conn-e2e",
            "chat": {"id": 900, "type": "private", "first_name": "أحمد"},
            "from": {"id": 500, "first_name": "أحمد", "username": "ahmed"},
            "text": "السلام عليكم",
        }
    })

    env = dict(os.environ)
    env.update({
        "BOT_TOKEN": BOT_TOKEN,
        "GEMINI_API_KEY": "fake-key",
        "TG_API_BASE": "http://127.0.0.1:%d" % API_PORT,
        "GEMINI_API_BASE": "http://127.0.0.1:%d/v1beta" % API_PORT,
        "SMART_CONFIG_PATH": "/tmp/e2e_smart_config.json",
        "PORT": str(HEALTH_PORT),
    })
    if os.path.exists("/tmp/e2e_smart_config.json"):
        os.remove("/tmp/e2e_smart_config.json")

    bot = subprocess.Popen([sys.executable, "bot.py"], cwd=ROOT, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        def is_card(item):
            markup = item.get("reply_markup") or {}
            return any(button.get("callback_data", "").startswith("sm:s:")
                       for row in markup.get("inline_keyboard", []) for button in row)

        card = wait_for(
            lambda: next((item for item in STATE["sent"] if is_card(item)), None),
            label="suggestion card",
        )
        print("1) suggestion card sent to the control chat:")
        print("   chat_id=%s" % card["chat_id"])
        print("   text:\n%s" % "\n".join("     " + line for line in card["text"].splitlines()))
        buttons = [button["callback_data"]
                   for row in card["reply_markup"]["inline_keyboard"] for button in row]
        print("   buttons=%s" % buttons)

        token = next(data.split(":")[-1] for data in buttons if data.startswith("sm:s:"))
        push({"callback_query": {
            "id": "cb-e2e",
            "from": {"id": 777, "is_bot": False, "first_name": "مروان"},
            "data": "sm:s:" + token,
            "message": {"message_id": 1001, "date": int(time.time()),
                        "chat": {"id": 777, "type": "private"}},
        }})

        reply = wait_for(
            lambda: next((item for item in STATE["sent"]
                          if item.get("business_connection_id") == "conn-e2e"), None),
            label="business reply",
        )
        print("\n2) approved reply sent on the business connection:")
        print("   business_connection_id=%s chat_id=%s reply_to=%s"
              % (reply["business_connection_id"], reply["chat_id"], reply.get("reply_to_message_id")))
        print("   text=%s" % reply["text"])
        assert reply["text"] == REPLY
        assert reply["chat_id"] == 900

        with LOCK:
            print("\n3) gemini calls=%d, cards edited=%d, callbacks answered=%d"
                  % (STATE["gemini"], len(STATE["edits"]), len(STATE["answers"])))
            prompt = STATE["gemini_payloads"][0]["systemInstruction"]["parts"][0]["text"]
            time_line = next(line for line in prompt.splitlines() if "التاريخ والوقت" in line)
            print("   prompt time line: %s" % time_line)
            assert "الساعة" in time_line
        print("\nE2E OK")
    finally:
        bot.terminate()
        try:
            out, _ = bot.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            bot.kill()
            out = ""
        server.shutdown()
        print("\n--- bot.py log tail ---")
        print("\n".join((out or "").strip().splitlines()[-12:]))


if __name__ == "__main__":
    main()
