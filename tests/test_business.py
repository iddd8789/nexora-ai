from smart_mode.business import (
    full_name,
    parse_business_message,
    parse_connection,
    send_text,
)

from .fakes import FakeApi


CONNECTION = {
    "business_connection": {
        "id": "conn-1",
        "user": {"id": 1, "first_name": "مروان", "last_name": "أحمد", "username": "maro"},
        "user_chat_id": 1,
        "date": 100,
        "is_enabled": True,
        "rights": {"can_reply": True, "can_read_messages": False},
    }
}

MESSAGE = {
    "business_message": {
        "message_id": 77,
        "date": 1800000000,
        "business_connection_id": "conn-1",
        "chat": {"id": 900, "type": "private", "first_name": "أحمد"},
        "from": {"id": 500, "first_name": "أحمد", "username": "ahmed"},
        "text": "السلام عليكم",
    }
}


def test_parse_connection_reads_rights():
    info = parse_connection(CONNECTION)
    assert info["id"] == "conn-1"
    assert info["owner_id"] == 1
    assert info["owner_name"] == "مروان أحمد"
    assert info["is_enabled"] is True
    assert info["can_reply"] is True
    assert info["can_read_messages"] is False


def test_parse_connection_ignores_other_updates():
    assert parse_connection({"message": {}}) is None


def test_parse_business_message_basic():
    parsed = parse_business_message(MESSAGE)
    assert parsed["chat_id"] == 900
    assert parsed["sender_id"] == 500
    assert parsed["sender_name"] == "أحمد"
    assert parsed["sender_username"] == "ahmed"
    assert parsed["text"] == "السلام عليكم"
    assert parsed["is_private"] is True
    assert parsed["is_outgoing"] is False
    assert parsed["is_service"] is False


def test_parse_business_message_flags():
    outgoing = {"business_message": {**MESSAGE["business_message"], "out": True}}
    assert parse_business_message(outgoing)["is_outgoing"] is True
    by_bot = {"business_message": {**MESSAGE["business_message"], "out": True,
                                   "sender_business_bot": {"id": 9}}}
    assert parse_business_message(by_bot)["sent_by_bot"] is True
    forwarded = {"business_message": {**MESSAGE["business_message"], "forward_origin": {"type": "user"}}}
    assert parse_business_message(forwarded)["is_forwarded"] is True
    photo = {"business_message": {**MESSAGE["business_message"], "text": None,
                                  "photo": [{"file_id": "x"}]}}
    parsed = parse_business_message(photo)
    assert parsed["has_media"] is True and parsed["is_service"] is False
    service = {"business_message": {**MESSAGE["business_message"], "text": None}}
    assert parse_business_message(service)["is_service"] is True
    edited = {"edited_business_message": MESSAGE["business_message"]}
    assert parse_business_message(edited)["is_edited"] is True


def test_full_name():
    assert full_name({"first_name": "A", "last_name": "B"}) == "A B"
    assert full_name({}) == ""
    assert full_name(None) == ""


def test_send_text_uses_the_connection():
    api = FakeApi()
    ok, error = send_text(api, "conn-1", 900, "أهلاً", reply_to=77)
    assert ok is True and error == ""
    method, params = api.calls[-1]
    assert method == "sendMessage"
    assert params["business_connection_id"] == "conn-1"
    assert params["chat_id"] == 900
    assert params["reply_to_message_id"] == 77


def test_send_text_reports_telegram_errors():
    api = FakeApi()
    api.fail.add("sendMessage")
    ok, error = send_text(api, "conn-1", 900, "أهلاً")
    assert ok is False
    assert error == "BUSINESS_CHAT_REPLY_TOO_OLD"


def test_send_text_rejects_empty():
    api = FakeApi()
    assert send_text(api, "conn-1", 900, "   ") == (False, "empty_text")
    assert api.calls == []
