import json

from smart_mode import ai
from smart_mode.config import normalize_tenant
from smart_mode.policy import Event


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


class FakePost:
    """Stands in for requests.post and records every payload."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.payloads = []

    def __call__(self, url, headers=None, json=None, timeout=None):
        self.payloads.append(json)
        return self.responses.pop(0)


def answer(text="تمام", grounding=None):
    candidate = {"content": {"parts": [{"text": text}]}}
    if grounding:
        candidate["groundingMetadata"] = grounding
    return FakeResponse(200, {"candidates": [candidate]})


def cfg(**overrides):
    return normalize_tenant({"owner_id": 1, **overrides}, owner_id=1)


def event(text="السلام عليكم"):
    return Event(sender_id=500, chat_id=900, text=text, sender_name="أحمد")


def run(monkeypatch, responses, cfg_overrides=None, text="السلام عليكم"):
    post = FakePost(responses)
    monkeypatch.setattr(ai.requests, "post", post)
    reply, error, meta = ai.generate(
        cfg(**(cfg_overrides or {})), event(text), [], api_key="key", now_ts=1796976300
    )
    return reply, error, meta, post


def test_no_api_key():
    reply, error, meta = ai.generate(cfg(), event(), [], api_key="")
    assert (reply, error) == (None, "no_api_key")
    assert meta["sources"] == []


def test_plain_request_has_no_tools(monkeypatch):
    reply, error, meta, post = run(monkeypatch, [answer("أهلاً")])
    assert reply == "أهلاً" and error is None
    assert "tools" not in post.payloads[0]
    assert meta["tools"] == []


def test_google_search_tool_when_enabled(monkeypatch):
    _, _, meta, post = run(monkeypatch, [answer()], {"search": True})
    assert post.payloads[0]["tools"] == [{"google_search": {}}]
    assert meta["tools"] == ["google_search"]


def test_url_context_when_message_has_a_link(monkeypatch):
    _, _, meta, post = run(monkeypatch, [answer()], text="شوف اللينك ده https://example.com/x")
    assert post.payloads[0]["tools"] == [{"url_context": {}}]
    assert meta["tools"] == ["url_context"]


def test_links_can_be_switched_off(monkeypatch):
    _, _, _, post = run(monkeypatch, [answer()], {"read_links": False},
                        text="https://example.com")
    assert "tools" not in post.payloads[0]


def test_rejected_tools_fall_back_to_a_plain_answer(monkeypatch):
    responses = [
        FakeResponse(400, {"error": {"message": "Search grounding is not available for this model"}}),
        answer("رد من غير بحث"),
    ]
    reply, error, meta, post = run(monkeypatch, responses, {"search": True})
    assert reply == "رد من غير بحث" and error is None
    assert meta["fallback"] is True
    assert "tools" not in post.payloads[1]
    assert len(post.payloads) == 2


def test_grounding_sources_are_extracted(monkeypatch):
    grounding = {
        "webSearchQueries": ["سعر الدولار"],
        "groundingChunks": [
            {"web": {"uri": "https://example.com/a", "title": "Example A"}},
            {"web": {"uri": "https://example.com/b", "title": "Example B"}},
        ],
    }
    _, _, meta, _ = run(monkeypatch, [answer(grounding=grounding)], {"search": True})
    assert meta["queries"] == ["سعر الدولار"]
    assert [source["uri"] for source in meta["sources"]] == ["https://example.com/a", "https://example.com/b"]


def test_prompt_carries_the_current_time(monkeypatch):
    _, _, _, post = run(monkeypatch, [answer()])
    prompt = post.payloads[0]["systemInstruction"]["parts"][0]["text"]
    assert "الساعة" in prompt
    assert "ديسمبر 2026" in prompt


def test_api_error_is_reported(monkeypatch):
    reply, error, _, _ = run(monkeypatch, [FakeResponse(429, {"error": {}}, "quota")])
    assert reply is None
    assert error == "status_429"


def test_empty_candidate_is_reported(monkeypatch):
    reply, error, _, _ = run(monkeypatch, [FakeResponse(200, {"candidates": []})])
    assert reply is None and error == "empty"


def test_find_links_dedupes_and_limits():
    text = "https://a.com https://a.com https://b.com https://c.com https://d.com"
    assert ai.find_links(text) == ["https://a.com", "https://b.com", "https://c.com"]
    assert ai.find_links("") == []


def test_long_reply_is_trimmed(monkeypatch):
    reply, _, _, _ = run(monkeypatch, [answer("كلمة " * 500)], {"max_reply_chars": 120})
    assert len(reply) <= 120


def test_rejected_thinking_setting_falls_back_to_a_plain_answer(monkeypatch):
    responses = [
        FakeResponse(400, {"error": {"message": "Request contains an invalid argument."}}),
        answer("رد عادي"),
    ]
    reply, error, meta, post = run(monkeypatch, responses)
    assert reply == "رد عادي" and error is None
    assert meta["fallback"] is True
    assert "thinkingConfig" in post.payloads[0]["generationConfig"]
    assert "thinkingConfig" not in post.payloads[1]["generationConfig"]
    assert len(post.payloads) == 2


def test_two_messages_in_a_row_still_produce_one_user_turn(monkeypatch):
    post = FakePost([answer("تمام")])
    monkeypatch.setattr(ai.requests, "post", post)
    history = [("user", "السلام عليكم"), ("user", "عامل ايه")]
    reply, error, _ = ai.generate(cfg(), event("بعتلك سؤال"), history, api_key="key")
    assert reply == "تمام" and error is None
    contents = post.payloads[0]["contents"]
    roles = [item["role"] for item in contents]
    assert roles == ["user"], roles
    assert "عامل ايه" in contents[0]["parts"][0]["text"]


def test_a_leading_reply_is_dropped(monkeypatch):
    post = FakePost([answer("تمام")])
    monkeypatch.setattr(ai.requests, "post", post)
    history = [("model", "رد قديم"), ("user", "سؤال جديد")]
    ai.generate(cfg(), event("سؤال جديد"), history, api_key="key")
    contents = post.payloads[0]["contents"]
    assert [item["role"] for item in contents] == ["user"]
