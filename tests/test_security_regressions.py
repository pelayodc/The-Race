import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import disnake
from disnake.ext import commands
import pytest
import requests

from conftest import validate_test_database_url
from soloq_challenge import new_edition, register, RuleError


def test_verified_owner_replaces_only_unverified_claim():
    edition = new_edition(0)
    register(edition, "attacker", {"puuid": "account", "approved": False}, ["Ahri"], 1)
    register(edition, "owner", {"puuid": "account", "approved": True}, ["Ahri"], 2)
    assert set(edition["players"]) == {"owner"}
    assert edition["audit"][-2]["action"] == "unverified_claim_replaced"
    with pytest.raises(RuleError, match="account_used"):
        register(edition, "other", {"puuid": "account", "approved": True}, ["Ahri"], 3)


@pytest.mark.parametrize("name", ["therace", "production", "postgres", ""])
def test_postgres_fixture_refuses_non_test_database(name):
    with pytest.raises(ValueError, match="Refusing destructive"):
        validate_test_database_url(f"postgresql+psycopg://user:password@localhost/{name}")


@pytest.mark.parametrize("name", ["therace_test", "test_therace"])
def test_postgres_fixture_accepts_explicit_test_database(name):
    validate_test_database_url(f"postgresql+psycopg://user:password@localhost/{name}")


def test_administration_is_restricted_to_configured_guild(monkeypatch):
    import state
    monkeypatch.setenv("DISCORD_GUILD_ID", "10")
    member = SimpleNamespace(guild_permissions=SimpleNamespace(manage_guild=True))
    assert state.can_configure_channels(SimpleNamespace(author=member, guild=SimpleNamespace(id=10)))
    assert not state.can_configure_channels(SimpleNamespace(author=member, guild=SimpleNamespace(id=20)))
    assert not state.can_configure_channels(SimpleNamespace(author=member, guild=None))
    monkeypatch.delenv("DISCORD_GUILD_ID")
    monkeypatch.setattr(state, "discordChannel", 123)
    from bot_runtime import bot
    monkeypatch.setattr(bot, "get_channel", lambda _: SimpleNamespace(guild=SimpleNamespace(id=10)))
    assert state.guild_is_allowed(SimpleNamespace(id=10))
    assert not state.guild_is_allowed(SimpleNamespace(id=20))
    monkeypatch.setattr(bot, "get_channel", lambda _: None)
    assert not state.guild_is_allowed(SimpleNamespace(id=10))


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["add", "remove", "admin_matchmaking", "patch"])
async def test_protected_commands_stop_before_business_logic(name, monkeypatch):
    import bot_commands
    guard = AsyncMock(return_value=False)
    monkeypatch.setattr(bot_commands, "require_admin_interaction", guard)
    bot = commands.InteractionBot()
    bot_commands.register_commands(bot)
    command = bot.get_slash_command(name)
    inter = SimpleNamespace(response=SimpleNamespace(defer=AsyncMock()))
    args = {"name": "Player", "tagline": "EUW"} if name in ("add", "remove") else {}
    await command.callback(inter, **args)
    guard.assert_awaited_once_with(inter)
    inter.response.defer.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_panel_opens_challenge_admin_section(monkeypatch):
    import admin_panel
    import challenge_ui
    monkeypatch.setattr(admin_panel, "require_admin_interaction", AsyncMock(return_value=True))
    opened = AsyncMock()
    monkeypatch.setattr(challenge_ui, "open_challenge", opened)
    view = admin_panel.AdminView({"botLanguage": "es"})
    button = next(c for c in view.children if c.custom_id == "admin:soloq_challenge")
    assert view.is_persistent()
    inter = object()
    await button.callback(inter)
    opened.assert_awaited_once_with(inter, section="admin")
    monkeypatch.setattr(admin_panel, "require_admin_interaction", AsyncMock(return_value=False))
    opened.reset_mock()
    await button.callback(inter)
    opened.assert_not_awaited()


@pytest.mark.asyncio
async def test_subscription_does_not_overwrite_updates_while_dm_is_pending(monkeypatch, no_database):
    import solo_queue
    latest = {"summoners": {"Existing": {}}, "soloQueueSubscriptions": {}}
    stale = copy.deepcopy(latest)
    async def dm(*args):
        latest["summoners"]["Newly added"] = {}
        return True
    monkeypatch.setattr(solo_queue, "send_dm", dm)
    monkeypatch.setattr(solo_queue, "load_json_data", lambda: copy.deepcopy(latest))
    writes = []
    monkeypatch.setattr(solo_queue, "writeToJsonFile", lambda path, data: writes.append(copy.deepcopy(data)))
    success, _ = await solo_queue.toggle_subscription(stale, "99", {"playerId": "10", "summonerFullName": "Player#EUW"})
    assert success
    assert "Newly added" in writes[-1]["summoners"]
    assert writes[-1]["soloQueueSubscriptions"] == {"99": ["10"]}


@pytest.mark.parametrize("status", [False, True])
def test_riot_timeout_is_handled_without_exposing_url(status, monkeypatch):
    from utils import dataUtils
    def get(url, **kwargs):
        assert kwargs["timeout"] == 15
        raise requests.Timeout("secret URL must not be logged")
    monkeypatch.setattr(dataUtils.requests, "get", get)
    monkeypatch.setattr(dataUtils, "riotBackoffRemaining", lambda: 0)
    recorded = []
    monkeypatch.setattr(dataUtils, "record_riot_error", lambda *args: recorded.append(args))
    result = (dataUtils.riot_get_status if status else dataUtils.riot_get)("https://example.test", "test")
    assert result[0] is False
    assert "secret" not in str(recorded)


@pytest.mark.asyncio
async def test_matchmaking_rejects_overlapping_channel_creation(monkeypatch):
    import asyncio
    import matchmaking
    monkeypatch.setattr(matchmaking, "_match_start_lock", asyncio.Lock())
    entered, release = asyncio.Event(), asyncio.Event()
    async def slow(*args):
        entered.set()
        await release.wait()
        return True, "done", {}
    monkeypatch.setattr(matchmaking, "_finish_matchmaking_teams", slow)
    first = asyncio.create_task(matchmaking.finish_matchmaking_teams(None, {}, [], [], "random"))
    await entered.wait()
    try:
        second = await matchmaking.finish_matchmaking_teams(None, {}, [], [], "random")
        assert second[0] is False
    finally:
        release.set()
        await first


@pytest.mark.asyncio
async def test_challenge_scheduler_rotates_guild_priority_and_resets_budget(monkeypatch):
    import challenge_service as service
    visited = []
    async def tick(guild):
        visited.append(guild.id)
        if guild.id == 1:
            raise RuntimeError("one guild unavailable")
    monkeypatch.setattr(service, "_next_guild_index", 0)
    monkeypatch.setattr(service, "_tick_guild", tick)
    bot = SimpleNamespace(guilds=[SimpleNamespace(id=1), SimpleNamespace(id=2)])
    await service.challenge_tick(bot)
    await service.challenge_tick(bot)
    assert visited == [1, 2, 2, 1]
    assert service._budget is None


@pytest.mark.asyncio
async def test_history_recovers_deliveries_in_one_pass_per_batch(monkeypatch):
    import challenge_service as service
    import challenge_ui as ui
    records = [{"id": "SIM1"}, {"id": "SIM2"}]
    edition = {"id": "edition", "language": "en", "channels": {"history": 50},
               "players": {"1": {"records": records}}}
    document = {"editions": [edition]}
    recovered = SimpleNamespace(id=100, author=SimpleNamespace(id=9),
        embeds=[SimpleNamespace(footer=SimpleNamespace(text="1:SIM1"))], edit=AsyncMock())
    scans = []
    async def history(**kwargs):
        scans.append(kwargs)
        yield recovered
    channel = SimpleNamespace(history=history,
        send=AsyncMock(return_value=SimpleNamespace(id=101)))
    guild = SimpleNamespace(id=10, me=SimpleNamespace(id=9), get_channel=lambda _: channel)
    monkeypatch.setattr(ui, "match_text", lambda e, g, u, r: r["id"])
    monkeypatch.setattr(service, "edit_challenges", lambda guild_id, change: change(document))
    await service.publish_history(guild, edition)
    await service.publish_history(guild, edition)
    assert len(scans) == 1
    channel.send.assert_awaited_once()
    recovered.edit.assert_awaited_once()
    assert [r["message_id"] for r in records] == [100, 101]


@pytest.mark.asyncio
async def test_team_channels_preserve_private_source_permissions(monkeypatch):
    import matchmaking as mm
    from state import ensure_matchmaking_state
    private_role = object()
    overwrites = {private_role: disnake.PermissionOverwrite(view_channel=False, connect=False)}
    category = SimpleNamespace(overwrites=overwrites)
    source = SimpleNamespace(category=category, overwrites=overwrites)
    created = []
    async def create(name, **kwargs):
        created.append(kwargs)
        return SimpleNamespace(id=len(created) + 100)
    guild = SimpleNamespace(id=10, get_channel=lambda _: source, create_voice_channel=create)
    monkeypatch.setattr(mm, "ensure_role_assignments", lambda d, a, b: (a, b))
    monkeypatch.setattr(mm, "effective_matchmaking_separate_channels", lambda _: True)
    monkeypatch.setattr(mm, "writeToJsonFile", lambda *args: None)
    monkeypatch.setattr(mm, "get_guild_member", AsyncMock(return_value=None))
    result = await mm.finish_matchmaking_teams(guild, ensure_matchmaking_state({}),
        [{"userId": "1", "voiceChannelId": 1}], [{"userId": "2"}], "random")
    assert result[0]
    assert result[2]["matchmakingTeamGuildId"] == 10
    assert len(created) == 2
    assert all(c["overwrites"][private_role].view_channel is False for c in created)


@pytest.mark.parametrize("status", [False, True])
def test_riot_requests_send_token_in_header_and_no_query_key_in_src(status, monkeypatch):
    from pathlib import Path
    from utils import dataUtils

    captured = {}

    class FakeResponse:
        status_code = 200
        text = "{}"
        headers = {}

        def json(self):
            return {"ok": True}

    def fake_get(url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs.get("headers")
        return FakeResponse()

    monkeypatch.setattr(dataUtils, "riotApKey", "secret-token")
    monkeypatch.setattr(dataUtils.requests, "get", fake_get)
    monkeypatch.setattr(dataUtils, "riotBackoffRemaining", lambda: 0)

    fn = dataUtils.riot_get_status if status else dataUtils.riot_get
    result = fn("https://euw1.api.riotgames.com/lol/test", "test")
    assert result[0] is True
    assert captured["headers"] == {"X-Riot-Token": "secret-token"}
    assert "api_key=" not in captured["url"]

    src_root = Path(__file__).resolve().parents[1] / "src"
    offenders = [
        str(p.relative_to(src_root))
        for p in src_root.rglob("*.py")
        if "api_key=" in p.read_text(encoding="utf-8")
    ]
    assert offenders == []


@pytest.mark.asyncio
async def test_matchmaking_join_is_blocked_while_start_lock_is_held(monkeypatch, no_database):
    import asyncio
    import matchmaking as mm

    lock = asyncio.Lock()
    await lock.acquire()
    monkeypatch.setattr(mm, "_match_start_lock", lock)
    monkeypatch.setattr(mm, "require_allowed_guild", AsyncMock(return_value=True))
    followup = AsyncMock()
    monkeypatch.setattr(mm, "send_ephemeral_followup", followup)
    writes = []
    monkeypatch.setattr(mm, "writeToJsonFile", lambda *args: writes.append(args))

    view = mm.MatchmakingView()
    join_btn = next(c for c in view.children if c.custom_id == "matchmaking:join")
    inter = SimpleNamespace(
        guild=SimpleNamespace(id=10),
        author=SimpleNamespace(id=1, display_name="P1", voice=SimpleNamespace(channel=SimpleNamespace(id=99))),
        response=SimpleNamespace(defer=AsyncMock()),
    )
    try:
        await join_btn.callback(inter)
    finally:
        lock.release()

    assert writes == []
    followup.assert_awaited_once()


@pytest.mark.asyncio
async def test_public_persistent_views_reject_disallowed_guild(monkeypatch, no_database):
    import challenge_ui
    import discord_helpers
    import leaderboard
    import matchmaking as mm

    monkeypatch.setenv("DISCORD_GUILD_ID", "10")
    ephemeral = AsyncMock()
    monkeypatch.setattr(discord_helpers, "send_ephemeral", ephemeral)

    bad_inter = SimpleNamespace(
        guild=SimpleNamespace(id=999),
        author=SimpleNamespace(id=1),
        response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: False),
    )

    lb_view = leaderboard.LeaderboardView()
    for cid in ("leaderboard:full", "leaderboard:subscriptions"):
        btn = next(c for c in lb_view.children if c.custom_id == cid)
        await btn.callback(bad_inter)

    mm_view = mm.MatchmakingView()
    for cid in ("matchmaking:join", "matchmaking:leave", "matchmaking:settings"):
        btn = next(c for c in mm_view.children if c.custom_id == cid)
        await btn.callback(bad_inter)

    await challenge_ui.open_challenge(bad_inter)

    bad_inter.response.defer.assert_not_awaited()
    assert ephemeral.await_count == 6


def test_patch_image_download_validates_url_extension_and_size(tmp_path, monkeypatch):
    from utils import dataUtils

    assert dataUtils.is_allowed_patch_url("https://www.leagueoflegends.com/en-us/news/game-updates/patch-26-10-notes/")
    assert dataUtils.is_allowed_patch_url("https://cmsassets.rgpub.io/sanity/images/patch.jpg")
    assert not dataUtils.is_allowed_patch_url("http://www.leagueoflegends.com/patch.jpg")
    assert not dataUtils.is_allowed_patch_url("https://evil.example/patch.jpg")
    assert not dataUtils.is_allowed_patch_url("https://leagueoflegends.com.evil.example/patch.jpg")
    assert not dataUtils.is_allowed_patch_url("https://name@leagueoflegends.com/patch.jpg")
    assert not dataUtils.is_allowed_patch_url("https://leagueoflegends.com:8443/patch.jpg")

    ok, path = dataUtils.download_patch_image("https://evil.example/patch.jpg", str(tmp_path))
    assert (ok, path) == (False, None)

    ok, path = dataUtils.download_patch_image("https://cmsassets.rgpub.io/payload.exe", str(tmp_path))
    assert (ok, path) == (False, None)

    class FakeStreamResponse:
        def __init__(self, chunks, redirect=None):
            self._chunks = chunks
            self.status_code = 302 if redirect else 200
            self.is_redirect = bool(redirect)
            self.headers = {"Location": redirect} if redirect else {}
            self.closed = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

        def close(self):
            self.closed = True

        def iter_content(self, chunk_size=65536):
            return iter(self._chunks)

    monkeypatch.setattr(
        dataUtils.requests,
        "get",
        lambda url, **kwargs: FakeStreamResponse([b"a" * 10, b"b" * 10]),
    )
    ok, path = dataUtils.download_patch_image("https://cmsassets.rgpub.io/patch.png", str(tmp_path), max_bytes=15)
    assert (ok, path) == (False, None)

    redirect = FakeStreamResponse([], redirect="https://outside.example/redirect.png")
    visited = []

    def get(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        visited.append(url)
        return redirect

    monkeypatch.setattr(dataUtils.requests, "get", get)
    ok, path = dataUtils.download_patch_image("https://cmsassets.rgpub.io/patch.png", str(tmp_path), max_bytes=100)
    assert (ok, path) == (False, None)
    assert visited == ["https://cmsassets.rgpub.io/patch.png"]
    assert redirect.closed

    redirect.headers["Location"] = "/final.png"
    responses = iter([redirect, FakeStreamResponse([b"pngdata"])])
    monkeypatch.setattr(dataUtils.requests, "get", lambda url, **kwargs: next(responses))
    ok, path = dataUtils.download_patch_image("https://cmsassets.rgpub.io/patch.PNG?v=1", str(tmp_path), max_bytes=100)
    assert ok is True
    assert path.endswith("patch_image.png")
    assert open(path, "rb").read() == b"pngdata"


@pytest.mark.asyncio
async def test_foreign_voice_events_do_not_access_matchmaking_state(monkeypatch):
    import bot_events

    bot = commands.InteractionBot()
    bot_events.register_events(bot)
    monkeypatch.setenv("DISCORD_GUILD_ID", "10")
    load_state = Mock()
    monkeypatch.setattr(bot_events, "load_json_data", load_state)
    await bot.on_voice_state_update(
        SimpleNamespace(guild=SimpleNamespace(id=20)),
        SimpleNamespace(channel=None),
        SimpleNamespace(channel=object()),
    )
    load_state.assert_not_called()


@pytest.mark.asyncio
async def test_team_channel_cleanup_respects_recorded_guild(monkeypatch):
    import matchmaking

    data = {"matchmakingTeamGuildId": 10, "matchmakingTeamChannelIds": [101]}
    channel = SimpleNamespace(members=[], delete=AsyncMock())
    monkeypatch.setattr(matchmaking, "load_json_data", lambda: data)
    save = Mock()
    monkeypatch.setattr(matchmaking, "writeToJsonFile", save)
    monkeypatch.setenv("DISCORD_GUILD_ID", "20")
    foreign = SimpleNamespace(id=20, get_channel=Mock())

    await matchmaking.delete_empty_matchmaking_team_channels(foreign)
    foreign.get_channel.assert_not_called()
    save.assert_not_called()

    monkeypatch.setenv("DISCORD_GUILD_ID", "10")
    owner = SimpleNamespace(id=10, get_channel=Mock(return_value=channel))
    await matchmaking.delete_empty_matchmaking_team_channels(owner)
    owner.get_channel.assert_called_once_with(101)
    channel.delete.assert_awaited_once()
    save.assert_called_once()
    assert data["matchmakingTeamChannelIds"] == []
    assert "matchmakingTeamGuildId" not in data


def test_link_requests_can_coexist_and_expire():
    from datetime import datetime, timedelta, timezone

    from linked_accounts import approve_discord_link_request, discord_link_requests, request_discord_link

    summoner = "Player#EUW"
    data = {"summoners": {summoner: {}}}
    first = SimpleNamespace(id=11, display_name="First")
    owner = SimpleNamespace(id=22, display_name="Owner")
    assert request_discord_link(data, first, summoner)[0]
    assert request_discord_link(data, owner, summoner)[0]
    first_request, owner_request = discord_link_requests(data)
    assert not request_discord_link(data, first, summoner)[0]
    assert not approve_discord_link_request(data, first_request["id"], owner)[0]

    first_request["requestedAt"] = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    assert discord_link_requests(data) == [owner_request]
    assert not approve_discord_link_request(data, first_request["id"], first)[0]
    assert approve_discord_link_request(data, owner_request["id"], owner)[0]
    assert data["summoners"][summoner]["discordUserId"] == "22"


@pytest.mark.asyncio
async def test_solo_queue_poll_does_not_restore_revoked_link_or_subscription(monkeypatch, tmp_path, no_database, make_summoner):
    import solo_queue
    from utils import commonUtils
    from utils.jsonUtils import openJsonFile, writeToJsonFile

    path = tmp_path / "state.json"
    monkeypatch.setattr(commonUtils, "jsonFile", path)
    monkeypatch.setattr(solo_queue, "jsonFile", path)
    writeToJsonFile(path, {
        "summoners": {"Player#EUW": {"discordUserId": "10", "puuid": "p1"}},
        "soloQueueSubscriptions": {"99": ["10"]},
    })

    async def fetch_game(summoner):
        latest = openJsonFile(path)
        del latest["summoners"]["Player#EUW"]["discordUserId"]
        latest["soloQueueSubscriptions"].clear()
        writeToJsonFile(path, latest)
        return {"inGame": True, "gameId": "1"}

    monkeypatch.setattr(solo_queue, "fetch_active_game", fetch_game)
    monkeypatch.setattr(solo_queue, "send_dm", AsyncMock(return_value=True))
    monkeypatch.setattr(solo_queue, "log_event", lambda *args, **kwargs: None)
    changed, _ = await solo_queue.update_solo_queue_status(openJsonFile(path), [make_summoner("Player#EUW")])
    assert changed
    stored = openJsonFile(path)
    assert stored["summoners"] == {"Player#EUW": {"puuid": "p1"}}
    assert stored["soloQueueSubscriptions"] == {}
    assert stored["soloQueueStatus"]["10"]["inGame"]
