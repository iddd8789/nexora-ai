import json

from smart_mode.runtime import SmartRuntime

from .fakes import FakeApi


CONNECTION_UPDATE = {
    "business_connection": {
        "id": "conn-1",
        "user": {"id": 1, "first_name": "مروان"},
        "user_chat_id": 1,
        "date": 100,
        "is_enabled": True,
        "rights": {"can_reply": True},
    }
}


def message_update(text="السلام عليكم", chat_id=900, sender_id=500, **extra):
    payload = {
        "message_id": 77,
        "date": 1800000000,
        "business_connection_id": "conn-1",
        "chat": {"id": chat_id, "type": "private"},
        "from": {"id": sender_id, "first_name": "أحمد", "username": "ahmed"},
        "text": text,
    }
    payload.update(extra)
    return {"business_message": payload}


def make_runtime(tmp_path, api=None):
    api = api or FakeApi()
    runtime = SmartRuntime(api=api, config_path=str(tmp_path / "smart.json"))
    runtime._ai_generate = lambda cfg, event, history: ("رد تجريبي", None)
    for tenant in runtime.tenants.values():
        tenant.engine._ai_generate = runtime._ai_generate
    return runtime, api


def test_connection_creates_a_tenant_and_says_hello(tmp_path):
    runtime, api = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    tenant = runtime.get_tenant(1)
    assert tenant is not None
    assert tenant.cfg["connection"]["id"] == "conn-1"
    assert tenant.cfg["mode"] == "suggest"
    assert any("اتوصلت بحسابك" in text for text in api.texts())
    assert runtime.health().startswith("smart: tenants=1 connected=1")


def test_business_message_is_queued_with_context(tmp_path):
    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    runtime.handle_update(message_update())
    assert runtime.queue.qsize() == 1
    tenant = runtime.get_tenant(1)
    assert tenant.transport.buffers[900] == [("user", "السلام عليكم")]


def test_worker_turns_a_message_into_a_suggestion_card(tmp_path):
    runtime, api = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    runtime.handle_update(message_update())
    tenant, event = runtime.queue.get_nowait()
    tenant.engine.on_incoming(event)
    cards = [text for text in api.texts() if "رد مقترح" in text]
    assert cards, api.texts()
    assert tenant.cfg["stats"]["received"] == 1


def test_outgoing_message_pauses_the_chat(tmp_path):
    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    runtime.handle_update(message_update(out=True))
    tenant = runtime.get_tenant(1)
    assert 900 in tenant.engine.paused
    assert runtime.queue.qsize() == 0


def test_messages_sent_by_the_bot_are_ignored(tmp_path):
    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    runtime.handle_update(message_update(out=True, sender_business_bot={"id": 9}))
    tenant = runtime.get_tenant(1)
    assert tenant.engine.paused == {}


def test_unknown_connection_is_ignored(tmp_path):
    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(message_update())
    assert runtime.queue.qsize() == 0


def test_media_only_message_is_counted_not_queued(tmp_path):
    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    update = message_update(text=None, photo=[{"file_id": "x"}])
    runtime.handle_update(update)
    assert runtime.queue.qsize() == 0
    assert runtime.get_tenant(1).cfg["stats"]["skipped_no_text"] == 1


def test_panel_message_is_handled_and_consumed(tmp_path):
    runtime, api = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    update = {"message": {"message_id": 5, "text": "/mode auto", "from": {"id": 1}, "chat": {"id": 1}}}
    assert runtime.handle_update(update) == "panel"
    assert runtime.get_tenant(1).cfg["mode"] == "auto"


def test_edit_reply_flow_consumes_the_owner_message(tmp_path):
    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    runtime.handle_update(message_update())
    tenant, event = runtime.queue.get_nowait()
    tenant.engine.on_incoming(event)
    token = next(iter(tenant.engine.pending))
    tenant.engine.edit_wait[1] = token
    update = {"message": {"message_id": 6, "text": "الرد الجديد", "from": {"id": 1}, "chat": {"id": 1}}}
    assert runtime.handle_update(update) == "edited_reply"
    assert tenant.engine.pending[token]["reply"] == "الرد الجديد"


def test_callback_routing(tmp_path):
    runtime, api = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    runtime.handle_update(message_update())
    tenant, event = runtime.queue.get_nowait()
    tenant.engine.on_incoming(event)
    token = next(iter(tenant.engine.pending))
    callback = {
        "id": "cb1",
        "data": "sm:s:" + token,
        "message": {"message_id": 5001, "chat": {"id": 1}},
    }
    assert runtime.handle_update({"callback_query": callback}) is True
    assert tenant.transport.buffers[900][-1][0] == "model"

    panel_callback = {"id": "cb2", "data": "pm:mode:auto", "message": {"message_id": 5001, "chat": {"id": 1}}}
    assert runtime.handle_update({"callback_query": panel_callback}) is True
    assert tenant.cfg["mode"] == "auto"


def test_settings_survive_a_restart(tmp_path):
    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    tenant = runtime.get_tenant(1)
    tenant.cfg["mode"] = "auto"
    tenant.cfg["rules"].append({"id": 1, "match": "contains", "pattern": "سعر",
                                "reply": "على الخاص", "enabled": True, "ignore_dnd": False})
    runtime.save()

    fresh, _ = make_runtime(tmp_path)
    restored = fresh.get_tenant(1)
    assert restored is not None
    assert restored.cfg["mode"] == "auto"
    assert restored.cfg["rules"][0]["pattern"] == "سعر"


def test_saved_file_is_valid_json(tmp_path):
    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    runtime.save()
    data = json.loads((tmp_path / "smart.json").read_text(encoding="utf-8"))
    assert data["version"] == 2
    assert "1" in data["tenants"]


def test_deleted_and_edited_updates_are_harmless(tmp_path):
    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    assert runtime.handle_update({"deleted_business_messages": {"message_ids": [1]}}) is None
    edited = {"edited_business_message": message_update()["business_message"]}
    assert runtime.handle_update(edited) is None
    assert runtime.queue.qsize() == 0


def test_stale_backlog_message_is_skipped(tmp_path):
    import time as _time

    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    old = message_update()
    old["business_message"]["date"] = int(_time.time()) - 7200  # two hours old
    runtime.handle_update(old)
    assert runtime.queue.qsize() == 0
    assert runtime.get_tenant(1).cfg["stats"]["skipped_stale"] == 1


def test_fresh_message_is_not_skipped(tmp_path):
    import time as _time

    runtime, _ = make_runtime(tmp_path)
    runtime.handle_update(CONNECTION_UPDATE)
    fresh = message_update()
    fresh["business_message"]["date"] = int(_time.time()) - 30
    runtime.handle_update(fresh)
    assert runtime.queue.qsize() == 1
