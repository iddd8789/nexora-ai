from smart_mode.config import normalize_tenant
from smart_mode.panel import Panel, SETUP_TEXT

from .fakes import FakeNotifier, make_tenant


def build(cfg_overrides=None, with_tenant=True):
    cfg = normalize_tenant({"owner_id": 1, **(cfg_overrides or {})}, owner_id=1)
    tenant = make_tenant(cfg)
    notifier = tenant.notifier
    panel = Panel(lambda owner: tenant if with_tenant else None, lambda: None, notifier)
    return panel, tenant, notifier


def send(panel, text):
    return panel.handle({"text": text, "from": {"id": 1}, "chat": {"id": 1}})


def test_unknown_command_is_not_consumed():
    panel, _, _ = build()
    assert send(panel, "/start") is False
    assert send(panel, "كلام عادي") is False


def test_user_without_connection_gets_setup_steps():
    panel, _, notifier = build(with_tenant=False)
    assert send(panel, "/smart") is True
    assert notifier.sent[-1]["text"] == SETUP_TEXT
    assert send(panel, "/mode auto") is True
    assert "لازم توصل البوت بحسابك" in notifier.sent[-1]["text"]


def test_smart_shows_status_and_buttons():
    panel, tenant, notifier = build()
    send(panel, "/smart")
    card = notifier.sent[-1]
    assert "Smart Mode" in card["text"]
    flat = [button["callback_data"] for row in card["keyboard"]["inline_keyboard"] for button in row]
    assert "pm:mode:auto" in flat
    assert "pm:en:0" in flat


def test_mode_persona_and_dnd_commands():
    panel, tenant, notifier = build()
    send(panel, "/mode auto")
    assert tenant.cfg["mode"] == "auto"
    send(panel, "/persona fun")
    assert tenant.cfg["personality"] == "fun"
    send(panel, "/dnd on 23:30-06:30")
    assert tenant.cfg["dnd"] == {"enabled": True, "start": "23:30", "end": "06:30"}
    send(panel, "/dnd off")
    assert tenant.cfg["dnd"]["enabled"] is False


def test_bad_arguments_are_explained():
    panel, tenant, notifier = build()
    send(panel, "/mode fast")
    assert tenant.cfg["mode"] == "suggest"
    assert "auto" in notifier.sent[-1]["text"]
    send(panel, "/dnd whenever")
    assert tenant.cfg["dnd"]["enabled"] is False


def test_rules_add_list_delete():
    panel, tenant, notifier = build()
    send(panel, "/rule add سعر = السعر على الخاص")
    assert len(tenant.cfg["rules"]) == 1
    assert tenant.cfg["rules"][0]["pattern"] == "سعر"
    send(panel, "/rules")
    assert "السعر على الخاص" in notifier.sent[-1]["text"]
    send(panel, "/rule del 1")
    assert tenant.cfg["rules"] == []


def test_rule_add_without_reply_is_rejected():
    panel, tenant, notifier = build()
    send(panel, "/rule add سعر")
    assert tenant.cfg["rules"] == []
    assert "كلمة = الرد" in notifier.sent[-1]["text"]


def test_allow_block_only_lists():
    panel, tenant, notifier = build()
    send(panel, "/block @spam")
    assert tenant.cfg["never_reply"] == ["@spam"]
    send(panel, "/unblock @spam")
    assert tenant.cfg["never_reply"] == []
    send(panel, "/allow @boss")
    assert tenant.cfg["always_reply"] == ["@boss"]
    send(panel, "/only @vip")
    assert tenant.cfg["only_reply_to"] == ["@vip"]
    send(panel, "/only clear")
    assert tenant.cfg["only_reply_to"] == []
    send(panel, "/lists")
    assert "@boss" in notifier.sent[-1]["text"]


def test_pause_and_resume_a_chat():
    panel, tenant, notifier = build()
    send(panel, "/pause 900")
    assert tenant.cfg["paused_chats"] == [900]
    send(panel, "/resume 900")
    assert tenant.cfg["paused_chats"] == []
    send(panel, "/pause nonsense")
    assert "رقم المحادثة" in notifier.sent[-1]["text"]


def test_limits_command_updates_limiter():
    panel, tenant, notifier = build()
    send(panel, "/limits 5 1 3 10")
    assert tenant.cfg["limits"]["max_per_hour"] == 5
    assert tenant.limiter.limits["max_per_hour"] == 5
    send(panel, "/limits 5 1")
    assert "4 أرقام" in notifier.sent[-1]["text"]


def test_welcome_commands():
    panel, tenant, notifier = build()
    send(panel, "/welcome on")
    assert tenant.cfg["welcome"]["enabled"] is True
    send(panel, "/welcome set أهلاً بيك يا صاحبي")
    assert tenant.cfg["welcome"]["text"] == "أهلاً بيك يا صاحبي"
    send(panel, "/welcome off")
    assert tenant.cfg["welcome"]["enabled"] is False


def test_status_button_changes_mode_and_edits_card():
    panel, tenant, notifier = build()
    assert panel.handle_callback("cb", 1, "pm:mode:auto", message_id=77) is True
    assert tenant.cfg["mode"] == "auto"
    assert notifier.edits[-1]["message_id"] == 77
    assert notifier.answers[-1] == "تم ✅"


def test_manage_bot_deeplink_shows_chat_controls():
    panel, tenant, notifier = build()
    send(panel, "/start bizChat900")
    text = notifier.sent[-1]["text"]
    assert "900" in text and "/pause 900" in text


def test_cancel_clears_pending_edit():
    panel, tenant, notifier = build()
    tenant.engine.edit_wait[1] = "tok"
    send(panel, "/cancel")
    assert tenant.engine.edit_wait == {}


def test_search_and_links_toggles():
    panel, tenant, notifier = build()
    send(panel, "/search on")
    assert tenant.cfg["search"] is True
    assert "5000" in notifier.sent[-1]["text"]
    send(panel, "/search off")
    assert tenant.cfg["search"] is False
    send(panel, "/links off")
    assert tenant.cfg["read_links"] is False
    send(panel, "/status")
    assert "قراءة اللينكات: متوقف" in notifier.sent[-1]["text"]


def test_smart_help_lists_every_command():
    panel, tenant, notifier = build()
    send(panel, "/smart help")
    text = notifier.sent[-1]["text"]
    for command in ("/mode", "/persona", "/dnd", "/rule", "/allow", "/pause", "/limits", "/search", "/links"):
        assert command in text
