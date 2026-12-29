from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import leaderboard
from leaderboard import SoloQueueSubscriptionView, leaderboard_embed, recent_results_text
from conftest import FakeResponse


class FakeGuild:
    def __init__(self, members):
        self.members = members

    def get_member(self, user_id):
        return self.members.get(user_id)

    async def fetch_member(self, user_id):
        return self.members.get(user_id)


@pytest.mark.asyncio
async def test_public_leaderboard_hides_secondaries_renumbers_and_links(make_summoner, no_database):
    primary = make_summoner("Primary#EUW", player_id="1", position=1, puuid="puuid-primary")
    primary.deltaScore = 25
    primary.deltaLeaderboardPosition = 1
    secondary = make_summoner("Secondary#EUW", player_id="1", primary=False, position=2)
    other = make_summoner("Other#EUW", player_id="2", position=3, puuid="puuid-other")
    other.deltaScore = 0
    other.deltaGamesPlayed = 1
    other.deltaLeaderboardPosition = -1
    json_data = {
        "botLanguage": "en",
        "summoners": {
            "Primary#EUW": {
                "discordUserId": "1",
                "discordPrimary": True,
                "discordDisplayName": "CachedPrimary",
                "recentMatchIds": ["EUW1_1"],
            },
            "Secondary#EUW": {"discordUserId": "1", "discordPrimary": False},
            "Other#EUW": {"discordUserId": "2", "discordPrimary": True},
        },
        "matchData": {
            "EUW1_1": {
                "info": {
                    "participants": [
                        {"puuid": "puuid-primary", "win": True, "gameEndedInEarlySurrender": False}
                    ]
                }
            }
        },
        "soloQueueStatus": {"1": {"inGame": True}},
    }
    guild = FakeGuild({1: SimpleNamespace(display_name="LivePrimary")})

    embed = await leaderboard_embed(
        json_data,
        [primary, secondary, other],
        guild=guild,
        include_secondaries=False,
        use_discord_display_names=True,
        renumber_visible=True,
        daily=False,
    )

    summoners_field = embed.fields[0].value
    ranks_field = embed.fields[1].value
    recent_field = embed.fields[2].value
    assert "LivePrimary" in summoners_field
    assert "Secondary" not in summoners_field
    assert "**#1**" in summoners_field
    assert "**#2**" in summoners_field
    assert "**#3**" not in summoners_field
    assert "▲" in summoners_field
    assert "▼" in summoners_field
    assert "(+25)" in ranks_field
    assert "(-0)" in ranks_field
    assert "https://dpm.lol/Primary-EUW" in summoners_field
    assert "🎮" in summoners_field
    assert recent_field.splitlines()[0] == "🎮✅▫️▫️▫️"


@pytest.mark.asyncio
async def test_daily_leaderboard_embed_title_and_custom_title(make_summoner, no_database):
    s = make_summoner("Solo#EUW", position=1)
    data = {"botLanguage": "en", "summoners": {"Solo#EUW": {}}}

    daily_embed = await leaderboard_embed(data, [s], daily=True, date_str="2026-06-11")
    assert "2026-06-11" in daily_embed.title

    custom_embed = await leaderboard_embed(data, [s], title_key="leaderboard.full_title")
    assert custom_embed.title


def test_leaderboard_formatting_helpers(make_summoner, no_database):
    summoner = make_summoner("Player#EUW")
    summoner.game1Win = True
    summoner.game2Win = False
    summoner.game3Remake = True

    assert recent_results_text(summoner, in_solo_queue=True) == "🎮✅❌➖▫️"

    summoner.game4Win = True
    summoner.game5Win = False
    assert recent_results_text(summoner, in_solo_queue=False) == "✅❌➖✅❌"
    assert recent_results_text(summoner, in_solo_queue=True) == "🎮✅❌➖✅"
    assert leaderboard.rank_icon("GOLD") != "▫️"
    assert leaderboard.rank_icon("UNKNOWN") == "▫️"
    assert leaderboard.delta_text(10) == " (+10)"
    assert leaderboard.delta_text(-5) == " (-5)"
    assert leaderboard.delta_text(0) == ""
    assert leaderboard.truncate_display_name("Short") == "Short"
    assert leaderboard.truncate_display_name("A" * 25) == "A" * 15 + "..."
    assert leaderboard.escape_link_text("[a]\\b") == "\\[a\\]\\\\b"


def test_format_summary_estimate_calls_and_cached_summoners():
    assert leaderboard.format_summoner_summary({"botLanguage": "en", "summoners": {}})
    many = {f"P{i}#EUW": {} for i in range(12)}
    summary = leaderboard.format_summoner_summary({"botLanguage": "en", "summoners": many})
    assert "...and 2 more." in summary

    data = {
        "summoners": {
            "A#EUW": {
                "puuid": "pa",
                "tier": "GOLD",
                "rank": "II",
                "leaguePoints": 40,
                "score": 1440,
                "leaderboardPosition": 2,
                "discordUserId": "1",
                "discordPrimary": True,
            },
            "B#EUW": {
                "puuid": "pb",
                "tier": "DIAMOND",
                "rank": "I",
                "leaguePoints": 10,
                "score": 2710,
                "leaderboardPosition": 1,
            },
            "Unranked#EUW": {},
        },
        "highEloCache": {"EUW1": {"timestamp": 0}},
    }
    assert leaderboard.estimate_leaderboard_api_calls(data) == 7
    cached = leaderboard.cached_leaderboard_summoners(data)
    assert [s.fullName for s in cached] == ["B#EUW", "A#EUW"]


def test_runtime_and_daily_status_setters(monkeypatch):
    store = {"botLanguage": "en"}
    monkeypatch.setattr(leaderboard, "load_json_data", lambda: dict(store))
    monkeypatch.setattr(leaderboard, "writeToJsonFile", lambda path, data: store.update(data))

    leaderboard.set_leaderboard_runtime_status(store, "normal", "updated", 5, last_error="boom")
    assert store["leaderboardLastUpdateStatus"] == "updated"
    assert store["leaderboardLastEstimatedApiCalls"] == 5
    assert store["lastRiotError"]["summary"] == "boom"

    leaderboard.set_daily_image_status("sent", message_id="99", channel_id="123")
    assert store["leaderboardLastDailyImageStatus"] == "sent"
    assert store["leaderboardLastDailyImageMessageId"] == "99"
    assert store["leaderboardLastDailyImageError"] is None

    leaderboard.set_daily_image_status("error", error="failed", channel_id="123")
    assert store["leaderboardLastDailyImageError"] == "failed"


@pytest.mark.asyncio
async def test_send_or_edit_leaderboard_and_daily_image(monkeypatch, tmp_path, make_summoner, no_database):
    s = make_summoner("One#EUW")
    data = {"botLanguage": "en", "summoners": {"One#EUW": {}}, "leaderboardMessageId": 55}
    monkeypatch.setattr(leaderboard, "load_json_data", lambda: data)

    msg = SimpleNamespace(id=55, edit=AsyncMock())
    channel = SimpleNamespace(guild=None, fetch_message=AsyncMock(return_value=msg), send=AsyncMock(return_value=SimpleNamespace(id=77)))
    assert await leaderboard.send_or_edit_leaderboard(channel, data, [s]) == 55
    msg.edit.assert_awaited_once()

    channel.fetch_message = AsyncMock(side_effect=ValueError("bad"))
    assert await leaderboard.send_or_edit_leaderboard(channel, data, [s]) == 77

    # Daily image missing
    monkeypatch.setattr(leaderboard, "outputPath", lambda name: str(tmp_path / name))
    ok, err = await leaderboard.send_daily_rank_image(channel, data)
    assert ok is False
    assert "not generated" in err

    # Daily image exists
    img_file = tmp_path / "Daily Rank list.png"
    img_file.write_bytes(b"fake-png")
    ok, msg_id = await leaderboard.send_daily_rank_image(channel, data)
    assert ok is True
    assert msg_id == "77"


@pytest.mark.asyncio
async def test_add_and_remove_summoner(monkeypatch):
    store = {"botLanguage": "en", "summoners": {}}
    monkeypatch.setattr(leaderboard, "load_json_data", lambda: store)
    monkeypatch.setattr(leaderboard, "writeToJsonFile", lambda path, data: store.update(data))

    def fake_get(url, *a, **k):
        if "accounts/by-riot-id" in url:
            if "Missing" in url:
                return FakeResponse(status_code=404)
            return FakeResponse(payload={"gameName": "Hero", "tagLine": "EUW", "puuid": "p-hero"})
        return FakeResponse(payload={"puuid": "p-hero"})

    monkeypatch.setattr(leaderboard.requests, "get", fake_get)

    ok, _ = await leaderboard.add_summoner_to_data("Missing", "EUW", "EUW1", "EUROPE")
    assert ok is False

    ok, _ = await leaderboard.add_summoner_to_data("Hero", "#EUW", "EUW1", "EUROPE")
    assert ok is True
    assert "Hero#EUW" in store["summoners"]

    ok, _ = await leaderboard.add_summoner_to_data("hero", "euw", "EUW1", "EUROPE")
    assert ok is False

    ok, _ = leaderboard.remove_summoner_from_data("Hero", "EUW")
    assert ok is True
    assert "Hero#EUW" not in store["summoners"]

    ok, _ = leaderboard.remove_summoner_from_data("Hero", "EUW")
    assert ok is False


@pytest.mark.asyncio
async def test_subscription_view_builds_with_existing_subscription(make_summoner, no_database):
    json_data = {
        "botLanguage": "en",
        "soloQueueSubscriptions": {"99": ["10"]},
    }
    target = {
        "playerId": "10",
        "displayName": "Player",
        "summonerFullName": "Player#EUW",
        "summoner": make_summoner("Player#EUW", player_id="10"),
    }

    view = SoloQueueSubscriptionView(json_data, "99", [target])

    assert len(view.children) == 1
    assert view.children[0].options[0].label.startswith("✓ ")


def test_format_tier_rank_omits_division_for_apex_tiers():
    from personal_report import format_cached_rank
    from utils.commonUtils import Rank

    assert Rank.formatTierRank("MASTER", "I") == "MASTER"
    assert Rank.formatTierRank("MASTER", "I", numeric=True) == "MASTER"
    assert Rank.formatTierRank("MASTER", 42, numeric=True) == "MASTER"
    assert Rank.formatTierRank("GRANDMASTER", "I") == "GRANDMASTER"
    assert Rank.formatTierRank("CHALLENGER", "I", numeric=True) == "CHALLENGER"
    assert Rank.formatTierRank("GOLD", "II") == "GOLD II"
    assert Rank.formatTierRank("GOLD", "II", numeric=True) == "GOLD 2"
    assert "MASTER - 150 LP" in format_cached_rank({"tier": "MASTER", "rank": "I", "leaguePoints": 150})
    assert "MASTER I" not in format_cached_rank({"tier": "MASTER", "rank": "I", "leaguePoints": 150})


@pytest.mark.asyncio
async def test_leaderboard_embed_shows_master_without_division(make_summoner, no_database):
    master = make_summoner("MasterPlayer#EUW", player_id="1", position=1, tier="MASTER", rank="I", lp=150)
    gold = make_summoner("GoldPlayer#EUW", player_id="2", position=2, tier="GOLD", rank="II", lp=50)
    json_data = {
        "botLanguage": "en",
        "summoners": {
            "MasterPlayer#EUW": {"discordUserId": "1", "discordPrimary": True},
            "GoldPlayer#EUW": {"discordUserId": "2", "discordPrimary": True},
        },
    }

    embed = await leaderboard_embed(json_data, [master, gold], include_secondaries=False, use_discord_display_names=False)
    rank_lines = embed.fields[1].value.splitlines()
    assert "MASTER - **150 LP**" in rank_lines[0]
    assert "MASTER I" not in rank_lines[0]
    assert "GOLD II - **50 LP**" in rank_lines[1]


@pytest.mark.asyncio
async def test_force_leaderboard_refresh_and_daily_image(monkeypatch, make_summoner):
    store = {"botLanguage": "en", "summoners": {}, "leaderboardChannelId": 10}
    monkeypatch.setattr(leaderboard, "load_json_data", lambda: dict(store))
    monkeypatch.setattr(leaderboard, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(leaderboard, "log_event", lambda *a, **k: None)

    # Backoff active
    monkeypatch.setattr(leaderboard, "riotBackoffRemaining", lambda: 30)
    monkeypatch.setattr(leaderboard, "riotBackoffTimestamp", lambda: 1700000000)
    assert (await leaderboard.force_leaderboard_refresh())[0] is False
    assert (await leaderboard.force_daily_rank_image())[0] is False

    # Backoff inactive, no summoners
    monkeypatch.setattr(leaderboard, "riotBackoffRemaining", lambda: 0)
    monkeypatch.setattr(leaderboard, "update", lambda *a, **k: ([], False))
    assert (await leaderboard.force_leaderboard_refresh())[0] is False
    assert (await leaderboard.force_daily_rank_image())[0] is False

    # Summoners returned, channel missing
    s = make_summoner("One#EUW")
    monkeypatch.setattr(leaderboard, "update", lambda *a, **k: ([s], True))
    monkeypatch.setattr(leaderboard, "get_discord_channel", AsyncMock(return_value=None))
    assert (await leaderboard.force_leaderboard_refresh())[0] is False
    assert (await leaderboard.force_daily_rank_image())[0] is False

    # Success paths
    monkeypatch.setattr(leaderboard, "get_discord_channel", AsyncMock(return_value=SimpleNamespace(id=10)))
    monkeypatch.setattr(leaderboard, "send_or_edit_leaderboard", AsyncMock(return_value=555))
    ok, _msg, updated = await leaderboard.force_leaderboard_refresh()
    assert ok is True and updated["leaderboardMessageId"] == 555

    monkeypatch.setattr(leaderboard, "send_daily_rank_image", AsyncMock(return_value=(True, "888")))
    ok, _msg, updated = await leaderboard.force_daily_rank_image()
    assert ok is True and updated["leaderboardLastDailyImageMessageId"] == "888"

    monkeypatch.setattr(leaderboard, "send_daily_rank_image", AsyncMock(return_value=(False, "send failed")))
    assert (await leaderboard.force_daily_rank_image())[0] is False


@pytest.mark.asyncio
async def test_leaderboard_view_buttons_and_subscription_select(monkeypatch, make_summoner):
    primary = make_summoner("One#EUW", player_id="1", primary=True, position=1)
    store = {
        "botLanguage": "en",
        "summoners": {"One#EUW": {"discordUserId": "1", "discordPrimary": True, "tier": "GOLD", "rank": "I", "leaguePoints": 50, "leaderboardPosition": 1}},
        "soloQueueSubscriptions": {},
    }
    import discord_menus

    monkeypatch.setattr(leaderboard, "load_json_data", lambda: store)
    monkeypatch.setattr(leaderboard, "send_ephemeral_response", AsyncMock())
    monkeypatch.setattr(leaderboard, "require_allowed_guild", AsyncMock(return_value=True))
    monkeypatch.setattr(discord_menus, "open_subscription_menu", AsyncMock())
    monkeypatch.setattr(leaderboard, "toggle_subscription", AsyncMock(return_value=(True, "Subscribed")))

    inter = SimpleNamespace(
        guild=SimpleNamespace(id=1, get_member=lambda uid: None, fetch_member=AsyncMock(return_value=None)),
        author=SimpleNamespace(id=99, display_name="Sub"),
        response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: False),
        edit_original_message=AsyncMock(),
    )

    view = leaderboard.LeaderboardView()
    await view.full_leaderboard.callback(inter)
    await view.subscriptions.callback(inter)
    assert leaderboard.send_ephemeral_response.await_count == 1
    discord_menus.open_subscription_menu.assert_awaited_once_with(inter)

    target = {"playerId": "1", "displayName": "One", "summonerFullName": "One#EUW", "summoner": primary}
    select = leaderboard.SoloQueueSubscriptionSelect(store, "99", [target])
    monkeypatch.setattr(leaderboard.SoloQueueSubscriptionSelect, "values", property(lambda self: ["1"]))
    await select.callback(inter)
    leaderboard.toggle_subscription.assert_awaited_once()
    inter.edit_original_message.assert_awaited_once()
