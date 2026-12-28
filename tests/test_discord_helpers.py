from types import SimpleNamespace
from unittest.mock import AsyncMock

import disnake
import pytest

import discord_helpers


def _make_response():
    return SimpleNamespace(status=404, reason="Not Found", text="not found")


@pytest.mark.asyncio
async def test_get_discord_channel_cache_fetch_and_error(monkeypatch):
    cached = SimpleNamespace(id=1)
    monkeypatch.setattr(discord_helpers.bot, "get_channel", lambda cid: cached if cid == 1 else None)
    monkeypatch.setattr(discord_helpers.bot, "fetch_channel", AsyncMock(return_value=SimpleNamespace(id=2)))

    assert await discord_helpers.get_discord_channel(1) is cached
    assert (await discord_helpers.get_discord_channel(2)).id == 2

    monkeypatch.setattr(
        discord_helpers.bot,
        "fetch_channel",
        AsyncMock(side_effect=disnake.NotFound(_make_response(), "missing")),
    )
    assert await discord_helpers.get_discord_channel(3) is None


@pytest.mark.asyncio
async def test_fetch_and_delete_configured_message(monkeypatch):
    assert await discord_helpers.fetch_configured_message(1, None) is None

    msg = SimpleNamespace(delete=AsyncMock())
    channel = SimpleNamespace(fetch_message=AsyncMock(return_value=msg))
    monkeypatch.setattr(discord_helpers, "get_discord_channel", AsyncMock(return_value=channel))

    assert await discord_helpers.fetch_configured_message(1, "42") is msg
    assert await discord_helpers.delete_configured_message(1, "42") is True
    msg.delete.assert_awaited_once()

    monkeypatch.setattr(discord_helpers, "get_discord_channel", AsyncMock(return_value=None))
    assert await discord_helpers.fetch_configured_message(1, "42") is None
    assert await discord_helpers.delete_configured_message(1, "42") is False

    bad_channel = SimpleNamespace(fetch_message=AsyncMock(side_effect=ValueError("bad id")))
    monkeypatch.setattr(discord_helpers, "get_discord_channel", AsyncMock(return_value=bad_channel))
    assert await discord_helpers.fetch_configured_message(1, "abc") is None


@pytest.mark.asyncio
async def test_send_ephemeral_variants(monkeypatch):
    created_tasks = []

    def fake_create_task(coro):
        created_tasks.append(coro)
        coro.close()
        return None

    monkeypatch.setattr(discord_helpers.asyncio, "create_task", fake_create_task)

    inter_open = SimpleNamespace(
        response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )
    await discord_helpers.send_ephemeral(inter_open, "hello")
    inter_open.response.send_message.assert_awaited_once()

    sent_msg = SimpleNamespace(delete=AsyncMock())
    inter_done = SimpleNamespace(
        response=SimpleNamespace(is_done=lambda: True, send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock(return_value=sent_msg)),
    )
    await discord_helpers.send_ephemeral(inter_done, "followup")
    inter_done.followup.send.assert_awaited_once()

    inter_send = SimpleNamespace(send=AsyncMock(return_value=sent_msg))
    await discord_helpers.send_ephemeral_inter_send(inter_send, content="hi")
    inter_send.send.assert_awaited_once()

    assert len(created_tasks) >= 3


@pytest.mark.asyncio
async def test_send_temporary_public_message_and_announcement(monkeypatch):
    monkeypatch.setattr(
        discord_helpers.asyncio,
        "create_task",
        lambda coro: coro.close(),
    )
    assert await discord_helpers.send_temporary_public_message(None, "msg") is None
    assert await discord_helpers.send_temporary_public_message(SimpleNamespace(), "") is None

    sent = SimpleNamespace(id=99)
    channel = SimpleNamespace(send=AsyncMock(return_value=sent))
    assert await discord_helpers.send_temporary_public_message(channel, "hello") is sent

    forbidden_channel = SimpleNamespace(
        send=AsyncMock(side_effect=disnake.Forbidden(_make_response(), "forbidden"))
    )
    assert await discord_helpers.send_temporary_public_message(forbidden_channel, "hello") is None

    assert discord_helpers.public_matchmaking_announcement("Match started now") is True
    assert discord_helpers.public_matchmaking_announcement("Partida iniciada") is True
    assert discord_helpers.public_matchmaking_announcement("Draft de capitanes iniciado") is True
    assert discord_helpers.public_matchmaking_announcement("Hello world") is False


@pytest.mark.asyncio
async def test_require_admin_interaction_and_get_guild_member(monkeypatch):
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    monkeypatch.setattr(discord_helpers, "load_json_data", lambda: {"botLanguage": "en"})
    monkeypatch.setattr(discord_helpers, "send_ephemeral", AsyncMock())
    monkeypatch.setattr(discord_helpers, "require_allowed_guild", AsyncMock(return_value=True))

    no_guild = SimpleNamespace(guild=None)
    monkeypatch.setattr(discord_helpers, "require_allowed_guild", AsyncMock(return_value=False))
    assert await discord_helpers.require_admin_interaction(no_guild) is False

    monkeypatch.setattr(discord_helpers, "require_allowed_guild", AsyncMock(return_value=True))
    non_admin = SimpleNamespace(
        guild=SimpleNamespace(id=1),
        author=SimpleNamespace(guild_permissions=SimpleNamespace(manage_guild=False)),
    )
    assert await discord_helpers.require_admin_interaction(non_admin) is False

    admin = SimpleNamespace(
        guild=SimpleNamespace(id=1),
        author=SimpleNamespace(guild_permissions=SimpleNamespace(manage_guild=True)),
    )
    assert await discord_helpers.require_admin_interaction(admin) is True

    member = SimpleNamespace(id=7)
    guild = SimpleNamespace(
        get_member=lambda uid: member if uid == 7 else None,
        fetch_member=AsyncMock(return_value=SimpleNamespace(id=8)),
    )
    assert await discord_helpers.get_guild_member(guild, "7") is member
    assert (await discord_helpers.get_guild_member(guild, "8")).id == 8
    guild.fetch_member = AsyncMock(side_effect=disnake.NotFound(_make_response(), "missing"))
    assert await discord_helpers.get_guild_member(guild, "9") is None
