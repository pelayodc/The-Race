from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import persistent_messages


@pytest.mark.asyncio
async def test_configured_message_status_all_states(monkeypatch):
    data = {
        "botLanguage": "en",
        "adminChannelId": 1,
        "adminMessageId": 10,
        "leaderboardChannelId": 2,
        "leaderboardMessageId": None,
        "matchmakingChannelId": 3,
        "matchmakingMessageId": 30,
    }
    assert await persistent_messages.configured_message_status(data, "unknown")

    monkeypatch.setattr(persistent_messages, "get_discord_channel", AsyncMock(return_value=None))
    assert "missing" in (await persistent_messages.configured_message_status(data, "admin")).lower() or "1" in (await persistent_messages.configured_message_status(data, "admin"))

    channel = SimpleNamespace(mention="#chan")
    monkeypatch.setattr(persistent_messages, "get_discord_channel", AsyncMock(return_value=channel))
    assert "#chan" in await persistent_messages.configured_message_status(data, "leaderboard")

    monkeypatch.setattr(persistent_messages, "fetch_configured_message", AsyncMock(return_value=None))
    assert "#chan" in await persistent_messages.configured_message_status(data, "matchmaking")

    monkeypatch.setattr(persistent_messages, "fetch_configured_message", AsyncMock(return_value=SimpleNamespace(id=10)))
    assert "10" in await persistent_messages.configured_message_status(data, "admin")


@pytest.mark.asyncio
async def test_recreate_persistent_messages_and_setup(monkeypatch):
    store = {
        "botLanguage": "en",
        "adminChannelId": 1,
        "matchmakingChannelId": 2,
        "leaderboardChannelId": 3,
        "summoners": {"One#EUW": {"tier": "GOLD", "rank": "I", "leaguePoints": 50, "leaderboardPosition": 1}},
    }
    monkeypatch.setattr(persistent_messages, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(persistent_messages, "load_json_data", lambda: store)
    monkeypatch.setattr(persistent_messages, "get_discord_channel", AsyncMock(return_value=SimpleNamespace(id=1)))
    monkeypatch.setattr(persistent_messages, "refresh_admin_message", AsyncMock(return_value=101))
    monkeypatch.setattr(persistent_messages, "refresh_matchmaking_message", AsyncMock(return_value=202))
    monkeypatch.setattr(persistent_messages, "fetch_configured_message", AsyncMock(return_value=None))
    monkeypatch.setattr(persistent_messages, "send_or_edit_leaderboard", AsyncMock(return_value=303))

    summary = await persistent_messages.recreate_persistent_messages(store)
    assert "101" in summary
    assert "202" in summary
    assert "303" in summary
    assert store["adminMessageId"] == 101
    assert store["matchmakingMessageId"] == 202
    assert store["leaderboardMessageId"] == 303

    assert await persistent_messages.refresh_configured_matchmaking_message(store) == 202
    assert await persistent_messages.refresh_configured_admin_message(store) == 101
    assert await persistent_messages.setup_matchmaking_message() == 202

    monkeypatch.setattr(persistent_messages, "delete_configured_message", AsyncMock(return_value=True))
    assert await persistent_messages.setup_admin_message(SimpleNamespace(id=9)) == 101


@pytest.mark.asyncio
async def test_configure_leaderboard_and_matchmaking_channels(monkeypatch):
    store = {
        "botLanguage": "en",
        "leaderboardChannelId": 1,
        "leaderboardMessageId": 10,
        "matchmakingChannelId": 2,
        "matchmakingMessageId": 20,
    }
    monkeypatch.setattr(persistent_messages, "load_json_data", lambda: store)
    monkeypatch.setattr(persistent_messages, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(persistent_messages, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(persistent_messages, "refresh_configured_admin_message", AsyncMock(return_value=99))
    monkeypatch.setattr(persistent_messages, "delete_configured_message", AsyncMock(return_value=True))
    monkeypatch.setattr(persistent_messages, "refresh_matchmaking_message", AsyncMock(return_value=55))
    monkeypatch.setattr(
        persistent_messages,
        "fetch_configured_message",
        AsyncMock(return_value=SimpleNamespace(embeds=[SimpleNamespace()])),
    )

    new_lb_channel = SimpleNamespace(
        id=9,
        mention="#lb",
        send=AsyncMock(return_value=SimpleNamespace(id=88)),
    )
    msg = await persistent_messages.configure_leaderboard_channel(new_lb_channel)
    assert "#lb" in msg
    assert store["leaderboardChannelId"] == 9
    assert store["leaderboardMessageId"] == 88

    new_mm_channel = SimpleNamespace(id=8, mention="#mm")
    msg = await persistent_messages.configure_matchmaking_channel(new_mm_channel)
    assert "#mm" in msg
    assert store["matchmakingChannelId"] == 8


@pytest.mark.asyncio
async def test_refresh_matchmaking_and_admin_messages(monkeypatch):
    import matchmaking
    import admin_panel

    store = {"botLanguage": "en", "matchmakingMessageId": 11, "adminMessageId": 22}
    monkeypatch.setattr(persistent_messages, "load_json_data", lambda: store)
    monkeypatch.setattr(persistent_messages, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(matchmaking, "matchmaking_embed", lambda d: SimpleNamespace())
    monkeypatch.setattr(matchmaking, "MatchmakingView", lambda d: SimpleNamespace())
    monkeypatch.setattr(admin_panel, "admin_embed", lambda d: SimpleNamespace())
    monkeypatch.setattr(admin_panel, "AdminView", lambda: SimpleNamespace())

    existing_msg = SimpleNamespace(id=11, edit=AsyncMock())
    channel = SimpleNamespace(
        fetch_message=AsyncMock(return_value=existing_msg),
        send=AsyncMock(return_value=SimpleNamespace(id=99)),
    )
    assert await persistent_messages.refresh_matchmaking_message(channel, store) == 11
    existing_msg.edit.assert_awaited_once()

    existing_msg.id = 22
    assert await persistent_messages.refresh_admin_message(channel, store) == 22

    # Fallback to send when fetch fails
    channel.fetch_message = AsyncMock(side_effect=ValueError("bad"))
    assert await persistent_messages.refresh_matchmaking_message(channel, store) == 99
    assert await persistent_messages.refresh_admin_message(channel, store) == 99

