from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import bot_commands


class FakeBot:
    def __init__(self):
        self.commands = {}
        self.user = SimpleNamespace(id=999)

    def slash_command_check(self, func):
        return func

    def slash_command(self, name=None, **kwargs):
        def decorator(func):
            self.commands[name or func.__name__] = func
            return func
        return decorator


def _make_inter(guild=True, manage_guild=True, user_id=10, display_name="User"):
    author = SimpleNamespace(
        id=user_id,
        display_name=display_name,
        mention=f"<@{user_id}>",
        guild_permissions=SimpleNamespace(manage_guild=manage_guild),
    )
    guild_obj = SimpleNamespace(id=1, me=SimpleNamespace(id=999)) if guild else None
    return SimpleNamespace(
        author=author,
        guild=guild_obj,
        response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: False),
        send=AsyncMock(),
    )


@pytest.fixture
def registered_bot(monkeypatch):
    bot = FakeBot()
    store = {
        "botLanguage": "en",
        "leaderboardChatCommandsEnabled": False,
        "summoners": {"Hero#EUW": {"discordUserId": "10", "discordPrimary": True, "puuid": "p1"}},
        "discordLinkRequests": [],
    }
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    monkeypatch.setattr(bot_commands, "load_json_data", lambda: store)
    monkeypatch.setattr(bot_commands, "openJsonFile", lambda path: store)
    monkeypatch.setattr(bot_commands, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(bot_commands, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(bot_commands, "send_ephemeral_inter_send", AsyncMock())
    monkeypatch.setattr(bot_commands, "refresh_configured_admin_message", AsyncMock())
    monkeypatch.setattr(bot_commands, "require_admin_interaction", AsyncMock(return_value=True))
    bot_commands.register_commands(bot)
    return bot, store


@pytest.mark.asyncio
async def test_list_and_me_commands(registered_bot, monkeypatch):
    bot, _ = registered_bot
    inter = _make_inter()

    await bot.commands["list"](inter)
    inter.send.assert_awaited_once_with("Hero#EUW")

    # /me not linked (private & public)
    unlinked_inter = _make_inter(user_id=777, display_name="Ghost")
    await bot.commands["me"](unlinked_inter, private=True)
    bot_commands.send_ephemeral_inter_send.assert_awaited()
    await bot.commands["me"](unlinked_inter, private=False)
    unlinked_inter.send.assert_awaited_once()

    # /me linked (private & public)
    linked_inter = _make_inter(user_id=10, display_name="Hero")
    monkeypatch.setattr(bot_commands, "personal_report_view", lambda *a: SimpleNamespace())
    await bot.commands["me"](linked_inter, private=True)
    await bot.commands["me"](linked_inter, private=False)
    linked_inter.send.assert_awaited_once()


@pytest.mark.asyncio
async def test_patch_and_admin_matchmaking_commands(registered_bot, monkeypatch, tmp_path):
    bot, _ = registered_bot
    inter = _make_inter()

    img = tmp_path / "patch.png"
    img.write_bytes(b"PNG")
    monkeypatch.setattr(
        bot_commands,
        "checkForNewPatchNotes",
        lambda path, force: (True, "26.10", 2, 12, "https://example.com/patch", str(img)),
    )
    await bot.commands["patch"](inter)
    assert inter.send.await_count == 1

    monkeypatch.setattr(
        bot_commands,
        "checkForNewPatchNotes",
        lambda path, force: (True, "26.10", 0, 14, "https://example.com/patch", None),
    )
    await bot.commands["patch"](inter)
    assert inter.send.await_count == 2

    monkeypatch.setattr(
        bot_commands,
        "checkForNewPatchNotes",
        lambda path, force: (False, None, 0, 0, None, None),
    )
    await bot.commands["patch"](inter)
    assert inter.send.await_count == 3

    monkeypatch.setattr(bot_commands, "setup_matchmaking_message", AsyncMock(return_value=123))
    await bot.commands["admin_matchmaking"](inter)
    monkeypatch.setattr(bot_commands, "setup_matchmaking_message", AsyncMock(return_value=None))
    await bot.commands["admin_matchmaking"](inter)


@pytest.mark.asyncio
async def test_channel_setup_commands_guards_and_success(registered_bot, monkeypatch):
    bot, _ = registered_bot
    channel = SimpleNamespace(id=55, mention="#chan")

    for cmd_name in ("admin_setup", "admin_set_ranking_channel", "admin_set_matchmaking_channel"):
        cmd = bot.commands[cmd_name]

        # No guild
        await cmd(_make_inter(guild=False), channel)
        # Missing manage_guild
        await cmd(_make_inter(guild=True, manage_guild=False), channel)
        # Missing bot channel permissions
        monkeypatch.setattr(bot_commands, "missing_bot_channel_permissions", lambda c, m: ["Send Messages"])
        await cmd(_make_inter(), channel)

    # Success paths
    monkeypatch.setattr(bot_commands, "missing_bot_channel_permissions", lambda c, m: [])
    monkeypatch.setattr(bot_commands, "setup_admin_message", AsyncMock(return_value=11))
    monkeypatch.setattr(bot_commands, "configure_leaderboard_channel", AsyncMock(return_value="ok"))
    monkeypatch.setattr(bot_commands, "configure_matchmaking_channel", AsyncMock(return_value="ok"))

    await bot.commands["admin_setup"](_make_inter(), channel)
    await bot.commands["admin_set_ranking_channel"](_make_inter(), channel)
    await bot.commands["admin_set_matchmaking_channel"](_make_inter(), channel)
    bot_commands.setup_admin_message.assert_awaited_once_with(channel)
    bot_commands.configure_leaderboard_channel.assert_awaited_once()
    bot_commands.configure_matchmaking_channel.assert_awaited_once()


@pytest.mark.asyncio
async def test_link_and_add_remove_commands(registered_bot, monkeypatch):
    bot, store = registered_bot
    store["summoners"]["Free#EUW"] = {}
    inter = _make_inter()
    target_user = SimpleNamespace(id=20, display_name="Target")

    # /link_discord missing & success
    await bot.commands["link_discord"](inter, "Nobody", "EUW")
    await bot.commands["link_discord"](inter, "Free", "EUW")
    assert len(store["discordLinkRequests"]) == 1

    # Admin link commands blocked when guard fails
    monkeypatch.setattr(bot_commands, "require_admin_interaction", AsyncMock(return_value=False))
    await bot.commands["admin_link_discord"](inter, target_user, "Free", "EUW")
    await bot.commands["admin_unlink_discord"](inter, "Free", "EUW")
    await bot.commands["admin_primary_discord"](inter, target_user, "Free", "EUW")

    # Admin link commands allowed (missing + valid)
    monkeypatch.setattr(bot_commands, "require_admin_interaction", AsyncMock(return_value=True))
    await bot.commands["admin_link_discord"](inter, target_user, "Missing", "EUW")
    await bot.commands["admin_link_discord"](inter, target_user, "Free", "EUW", True)
    assert store["summoners"]["Free#EUW"]["discordUserId"] == "20"

    await bot.commands["admin_primary_discord"](inter, target_user, "Missing", "EUW")
    await bot.commands["admin_primary_discord"](inter, target_user, "Free", "EUW")

    await bot.commands["admin_unlink_discord"](inter, "Missing", "EUW")
    await bot.commands["admin_unlink_discord"](inter, "Free", "EUW")
    assert "discordUserId" not in store["summoners"]["Free#EUW"]

    # /add and /remove disabled
    await bot.commands["add"](inter, "New", "EUW", "EUW1", "EUROPE")
    await bot.commands["remove"](inter, "New", "EUW")

    # /add and /remove enabled
    store["leaderboardChatCommandsEnabled"] = True
    monkeypatch.setattr(bot_commands, "add_summoner_to_data", AsyncMock(return_value=(True, "added")))
    monkeypatch.setattr(bot_commands, "remove_summoner_from_data", lambda *a: (True, "removed"))
    await bot.commands["add"](inter, "New", "EUW", "EUW1", "EUROPE")
    await bot.commands["remove"](inter, "New", "EUW")
    bot_commands.add_summoner_to_data.assert_awaited_once()
