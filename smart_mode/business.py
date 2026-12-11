"""Telegram Business (Secretary Mode) plumbing: read updates, reply as the account.

Only the Bot API is used. Nothing about the owner's account is stored: the
bot receives updates because the owner connected it in
Settings -> Telegram Business -> Chatbots, and it can only answer inside chats
the owner allowed, while the ``can_reply`` right is on and within 24 hours of
the last incoming message in that chat.
"""
from __future__ import annotations

import logging

log = logging.getLogger("smart_mode.business")

TEXT_LIMIT = 4000
MEDIA_KEYS = (
    "photo",
    "voice",
    "audio",
    "video",
    "video_note",
    "document",
    "sticker",
    "animation",
    "contact",
    "location",
    "poll",
    "dice",
)


def full_name(user) -> str:
    if not isinstance(user, dict):
        return ""
    parts = [user.get("first_name") or "", user.get("last_name") or ""]
    return " ".join(part for part in parts if part).strip()


def parse_connection(update) -> dict | None:
    """Normalize a ``business_connection`` update."""
    conn = (update or {}).get("business_connection")
    if not isinstance(conn, dict):
        return None
    rights = conn.get("rights") if isinstance(conn.get("rights"), dict) else {}
    user = conn.get("user") if isinstance(conn.get("user"), dict) else {}
    return {
        "id": str(conn.get("id") or ""),
        "owner_id": user.get("id"),
        "owner_name": full_name(user),
        "owner_username": user.get("username") or "",
        "user_chat_id": conn.get("user_chat_id"),
        "date": conn.get("date") or 0,
        "is_enabled": bool(conn.get("is_enabled")),
        "can_reply": bool(rights.get("can_reply")),
        "can_read_messages": bool(rights.get("can_read_messages")),
    }


def parse_business_message(update) -> dict | None:
    """Normalize a ``business_message`` / ``edited_business_message`` update."""
    message = (update or {}).get("business_message") or (update or {}).get("edited_business_message")
    if not isinstance(message, dict):
        return None
    chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
    sender = message.get("from") if isinstance(message.get("from"), dict) else {}
    text = message.get("text") or message.get("caption") or ""
    return {
        "connection_id": message.get("business_connection_id") or "",
        "message_id": message.get("message_id"),
        "date": message.get("date") or 0,
        "chat_id": chat.get("id"),
        "chat_type": chat.get("type") or "private",
        "is_private": (chat.get("type") or "private") == "private",
        "sender_id": sender.get("id"),
        "sender_name": full_name(sender) or chat.get("first_name") or "",
        "sender_username": sender.get("username") or "",
        "sender_is_bot": bool(sender.get("is_bot")),
        "is_outgoing": bool(message.get("out")),
        "sent_by_bot": bool(message.get("sender_business_bot")),
        "is_forwarded": bool(message.get("forward_origin") or message.get("forward_from")),
        "is_edited": "edited_business_message" in (update or {}),
        "text": text,
        "has_media": any(key in message for key in MEDIA_KEYS),
        "is_service": not text and not any(key in message for key in MEDIA_KEYS),
    }


def send_text(api, connection_id, chat_id, text, reply_to=None):
    """Send as the business account. Returns (ok, error_description)."""
    text = (text or "").strip()
    if not text:
        return False, "empty_text"
    params = {
        "business_connection_id": connection_id,
        "chat_id": chat_id,
        "text": text[:TEXT_LIMIT],
        "disable_web_page_preview": True,
    }
    if reply_to:
        params["reply_to_message_id"] = reply_to
        params["allow_sending_without_reply"] = True
    result = api("sendMessage", **params)
    if result.get("ok"):
        return True, ""
    return False, str(result.get("description") or "send_failed")


def send_typing(api, connection_id, chat_id):
    return api("sendChatAction", business_connection_id=connection_id, chat_id=chat_id, action="typing")


def get_connection(api, connection_id):
    result = api("getBusinessConnection", business_connection_id=connection_id)
    if not result.get("ok"):
        return None
    return parse_connection({"business_connection": result.get("result")})
