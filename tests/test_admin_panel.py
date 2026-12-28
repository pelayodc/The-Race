from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import admin_panel


def test_format_category_and_parse_audit_events():
    event = {
        "timestamp": "2026-06-11T12:34:56+00:00",
        "event": "leaderboard_force_refresh",
        "actorName": "Admin",
        "status": "success",
        "summary": "Done",
    }
    formatted = admin_panel.format_log_event(event)
    assert "2026-06-11 12:34:56" in formatted
    assert "leaderboard_force_refresh" in formatted

    assert admin_panel.audit_event_category({"event": "riot_api_error"}) == "riot"
    assert admin_panel.audit_event_category({"event": "completely_unknown_event"}) == "other"
    assert admin_panel.parse_audit_timestamp({"timestamp": "2026-06-11T12:00:00Z"}) is not None
    assert admin_panel.parse_audit_timestamp({"timestamp": "not-a-date"}) is None
    assert admin_panel.parse_audit_timestamp({}) is None


def test_filter_audit_events_and_embeds(monkeypatch):
    now = datetime.now(timezone.utc)
    recent_ts = (now - timedelta(hours=1)).isoformat()
    old_ts = (now - timedelta(days=5)).isoformat()
    events = [
        {"timestamp": old_ts, "event": "riot_api_error", "actorId": "system", "actorName": "system", "status": "error", "summary": "Old"},
        {"timestamp": recent_ts, "event": "leaderboard_force_refresh", "actorId": "42", "actorName": "Alice", "status": "success", "summary": "Ok"},
        {"timestamp": recent_ts, "event": "riot_api_error", "actorId": "system", "actorName": "system", "status": "error", "summary": "429"},
    ]
    monkeypatch.setattr(admin_panel, "read_audit_events", lambda: events)

    assert len(admin_panel.filter_audit_events(category="riot", limit=10)) == 2
    assert len(admin_panel.filter_audit_events(actor_query="alice", limit=10)) == 1
    assert len(admin_panel.filter_audit_events(since=now - timedelta(hours=24), limit=None)) == 2

    logs_embed = admin_panel.audit_logs_embed(category="riot", actor_query="system")
    assert logs_embed.description and "429" in logs_embed.description
    assert admin_panel.recent_logs_embed().title == "Recent audit logs"

    empty_embed = admin_panel.audit_logs_embed(actor_query="nobody")
    assert "No matching" in empty_embed.description

    summary = admin_panel.audit_summary_24h_embed()
    assert summary.title == "Audit summary - last 24h"
    assert summary.fields[0].value == "2"
    assert summary.fields[1].value == "1"


def test_admin_and_status_embeds_and_file_helpers(monkeypatch, tmp_path):
    monkeypatch.setattr(admin_panel, "recent_error_events", lambda limit=5: [])
    monkeypatch.setattr(admin_panel, "riotBackoffRemaining", lambda: 0)
    data = {
        "botLanguage": "en",
        "summoners": {"One#EUW": {"discordUserId": "1", "discordPrimary": True}},
        "matchmakingQueue": [],
        "leaderboardLastUpdateAt": "2026-06-11T12:00:00Z",
        "leaderboardLastUpdateStatus": "updated",
        "leaderboardLastDailyImageError": "channel missing",
    }

    embed = admin_panel.admin_embed(data)
    assert embed.title and len(embed.fields) >= 10

    status = admin_panel.status_admin_embed(data)
    assert status.title == "Status / Logs"

    monkeypatch.setattr(admin_panel, "riotBackoffRemaining", lambda: 45)
    monkeypatch.setattr(admin_panel, "riotBackoffTimestamp", lambda: 1700000000)
    status_backoff = admin_panel.status_admin_embed(data)
    assert "Active until" in status_backoff.fields[0].value

    assert admin_panel.task_status(None) == "Not registered"
    assert admin_panel.task_status(SimpleNamespace(is_running=lambda: True)) == "Running"
    assert admin_panel.task_status(SimpleNamespace(is_running=lambda: False)) == "Stopped"

    assert admin_panel.file_size_text(str(tmp_path / "missing")) == "missing"
    small = tmp_path / "small.txt"
    small.write_bytes(b"abc")
    assert admin_panel.file_size_text(str(small)) == "3 B"
    kb = tmp_path / "kb.txt"
    kb.write_bytes(b"a" * 2048)
    assert admin_panel.file_size_text(str(kb)).endswith("KB")
    assert "Summoners:" in admin_panel.data_summary(data)


@pytest.mark.asyncio
async def test_operations_health_embed(monkeypatch):
    monkeypatch.setattr(admin_panel, "riotBackoffRemaining", lambda: 0)
    monkeypatch.setattr(admin_panel, "configured_message_status", AsyncMock(return_value="OK"))
    embed = await admin_panel.operations_health_embed({"botLanguage": "en"})
    assert embed.title == "Operations health check"


@pytest.mark.asyncio
async def test_permission_report_and_admin_views(monkeypatch):
    store = {
        "botLanguage": "en",
        "summoners": {"Hero#EUW": {"discordUserId": "1", "discordPrimary": True}},
        "leaderboardChatCommandsEnabled": False,
    }
    monkeypatch.setattr(admin_panel, "load_json_data", lambda: store)
    monkeypatch.setattr(admin_panel, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(admin_panel, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(admin_panel, "require_admin_interaction", AsyncMock(return_value=True))
    monkeypatch.setattr(admin_panel, "send_ephemeral", AsyncMock())
    monkeypatch.setattr(admin_panel, "send_ephemeral_followup", AsyncMock())
    monkeypatch.setattr(admin_panel, "send_ephemeral_response", AsyncMock())
    monkeypatch.setattr(admin_panel, "refresh_configured_admin_message", AsyncMock())
    monkeypatch.setattr(admin_panel, "refresh_configured_matchmaking_message", AsyncMock())

    # Permission report: one missing channel, one missing perm, one OK
    class FakeChannel:
        def __init__(self, mention, ok=True):
            self.mention = mention
            self._ok = ok

        def permissions_for(self, member):
            return SimpleNamespace(
                view_channel=True,
                send_messages=self._ok,
                embed_links=True,
                read_message_history=True,
                manage_channels=True,
                move_members=True,
            )

    channels = {1: FakeChannel("#admin", ok=True), 2: FakeChannel("#lb", ok=False), 3: None}
    monkeypatch.setattr(admin_panel, "get_discord_channel", AsyncMock(side_effect=lambda cid: channels.get(cid)))
    guild = SimpleNamespace(me=SimpleNamespace(id=99))
    perm_embed = await admin_panel.permission_report_embed(
        guild,
        {"adminChannelId": 1, "leaderboardChannelId": 2, "matchmakingChannelId": 3},
    )
    assert "OK" in perm_embed.description
    assert "missing" in perm_embed.description

    def make_inter(text_values=None):
        return SimpleNamespace(
            guild=guild,
            author=SimpleNamespace(id=1, display_name="Admin"),
            text_values=text_values or {},
            response=SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_modal=AsyncMock()),
        )

    # AddSummonerModal validation & success
    modal = admin_panel.AddSummonerModal()
    await modal.callback(make_inter({"name": "A", "tagline": "EUW", "platform": "BAD", "region": "EUROPE"}))
    await modal.callback(make_inter({"name": "A", "tagline": "EUW", "platform": "EUW1", "region": "BAD"}))
    monkeypatch.setattr(admin_panel, "add_summoner_to_data", AsyncMock(return_value=(True, "added")))
    await modal.callback(make_inter({"name": "A", "tagline": "EUW", "platform": "EUW1", "region": "EUROPE"}))
    admin_panel.add_summoner_to_data.assert_awaited_once()

    # LeaderboardRemoveSelect & LeaderboardUsersAdminView
    lb_view = admin_panel.LeaderboardUsersAdminView(store)
    remove_select = admin_panel.LeaderboardRemoveSelect(["Hero#EUW"], store)
    monkeypatch.setattr(admin_panel.LeaderboardRemoveSelect, "values", property(lambda self: ["Hero#EUW"]))
    monkeypatch.setattr(admin_panel, "remove_summoner_from_data", lambda n, t: (True, "removed"))
    await remove_select.callback(make_inter())
    await lb_view.add_summoner.callback(make_inter())

    # SettingsAdminView toggle & LanguageSelect
    settings_view = admin_panel.SettingsAdminView(store)
    await settings_view.toggle_leaderboard_chat_commands.callback(make_inter())
    assert store["leaderboardChatCommandsEnabled"] is True

    lang_select = admin_panel.LanguageSelect(store)
    monkeypatch.setattr(admin_panel.LanguageSelect, "values", property(lambda self: ["es"]))
    await lang_select.callback(make_inter())
    assert store["botLanguage"] == "es"

    # Audit search modal & category select
    monkeypatch.setattr(admin_panel, "read_audit_events", lambda: [])
    await admin_panel.AuditActorSearchModal().callback(make_inter({"actor_query": "alice"}))
    cat_select = admin_panel.AuditCategorySelect()
    monkeypatch.setattr(admin_panel.AuditCategorySelect, "values", property(lambda self: ["riot"]))
    await cat_select.callback(make_inter())

