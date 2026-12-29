from types import SimpleNamespace
from unittest.mock import AsyncMock

import disnake
import pytest

import solo_queue
from solo_queue import (
    handle_game_finished,
    handle_game_started,
    retry_pending_finishes,
    toggle_subscription,
    visible_solo_queue_targets,
)


def test_visible_targets_excludes_secondaries_deduplicates_and_limits(make_summoner, no_database):
    summoners = [make_summoner(f"Player{i}#EUW", player_id=str(i), position=i) for i in range(1, 31)]
    secondary = make_summoner("Alt#EUW", player_id="1", primary=False, position=31)
    duplicate = make_summoner("Duplicate#EUW", player_id="2", position=32)
    json_data = {
        "summoners": {
            summoner.fullName: {"discordUserId": str(index), "discordPrimary": True}
            for index, summoner in enumerate(summoners, start=1)
        }
    }
    json_data["summoners"]["Alt#EUW"] = {"discordUserId": "1", "discordPrimary": False}
    json_data["summoners"]["Duplicate#EUW"] = {"discordUserId": "2", "discordPrimary": True}

    targets = visible_solo_queue_targets(json_data, summoners + [secondary, duplicate], limit=25)

    assert len(targets) == 25
    assert targets[0]["playerId"] == "1"
    assert "Alt#EUW" not in [target["summonerFullName"] for target in targets]
    assert len({target["playerId"] for target in targets}) == 25


def test_visible_primary_summoners_and_subscriptions_helpers(make_summoner, no_database):
    primary = make_summoner("Main#EUW", player_id="1", primary=True)
    alt = make_summoner("Alt#EUW", player_id="1", primary=False)
    unlinked = make_summoner("Solo#EUW")
    data = {
        "summoners": {
            "Main#EUW": {"discordUserId": "1", "discordPrimary": True},
            "Alt#EUW": {"discordUserId": "1", "discordPrimary": False},
        },
        "soloQueueSubscriptions": {"10": ["1", "2"], "20": ["2"]},
        "soloQueueStatus": {"1": {"inGame": True}},
    }

    visible = solo_queue.visible_primary_summoners(data, [primary, alt, unlinked])
    assert [s.fullName for s in visible] == ["Main#EUW", "Solo#EUW"]
    assert solo_queue.is_subscribed(data, "10", "1") is True
    assert solo_queue.is_subscribed(data, "20", "1") is False
    assert solo_queue.subscriptions_for_player(data, "2") == ["10", "20"]
    assert solo_queue.add_solo_queue_icon(data, primary, "Main").startswith(solo_queue.SOLO_QUEUE_ICON)
    assert solo_queue.add_solo_queue_icon(data, alt, "Alt") == "Alt"
    assert len(solo_queue.subscription_targets(data, [primary, alt])) == 1


@pytest.mark.asyncio
async def test_refresh_target_display_names_and_send_dm(monkeypatch, make_summoner):
    targets = [{"playerId": "1", "displayName": "Old"}]
    assert await solo_queue.refresh_target_display_names(targets, None) == targets

    member = SimpleNamespace(display_name="NewName")
    guild = SimpleNamespace(get_member=lambda uid: member if uid == 1 else None)
    refreshed = await solo_queue.refresh_target_display_names(targets, guild)
    assert refreshed[0]["displayName"] == "NewName"

    user = SimpleNamespace(send=AsyncMock())
    monkeypatch.setattr(solo_queue.bot, "get_user", lambda uid: user)
    assert await solo_queue.send_dm("1", "hi") is True
    user.send.assert_awaited_once_with("hi")

    monkeypatch.setattr(solo_queue.bot, "get_user", lambda uid: None)
    monkeypatch.setattr(
        solo_queue.bot,
        "fetch_user",
        AsyncMock(side_effect=disnake.NotFound(SimpleNamespace(status=404, reason="NF", text=""), "missing")),
    )
    assert await solo_queue.send_dm("999", "hi") is False


@pytest.mark.asyncio
async def test_fetch_active_game_statuses(monkeypatch, make_summoner):
    summoner = make_summoner("Player#EUW", puuid="p1")
    summoner.platform = "EUW1"

    monkeypatch.setattr(solo_queue, "riot_get_status", lambda *a, **k: (False, None, 30, 429))
    assert await solo_queue.fetch_active_game(summoner) is None

    monkeypatch.setattr(solo_queue, "riot_get_status", lambda *a, **k: (True, {}, 0, 404))
    assert await solo_queue.fetch_active_game(summoner) == {"inGame": False}

    monkeypatch.setattr(
        solo_queue,
        "riot_get_status",
        lambda *a, **k: (
            True,
            {"gameQueueConfigId": 420, "gameId": 555, "gameStartTime": 12345},
            0,
            200,
        ),
    )
    assert await solo_queue.fetch_active_game(summoner) == {
        "inGame": True,
        "gameId": "555",
        "gameStartTime": 12345,
        "queueId": 420,
    }


@pytest.mark.asyncio
async def test_toggle_subscription_requires_dm_before_persisting(monkeypatch, make_summoner, no_database):
    writes = []
    monkeypatch.setattr(solo_queue, "writeToJsonFile", lambda path, data: writes.append(data.copy()))
    monkeypatch.setattr(solo_queue, "send_dm", AsyncMock(return_value=False))

    json_data = {"botLanguage": "en", "soloQueueSubscriptions": {}}
    target = {
        "playerId": "10",
        "summonerFullName": "Player#EUW",
        "summoner": make_summoner("Player#EUW", player_id="10"),
    }

    success, message = await toggle_subscription(json_data, "99", target)

    assert success is False
    assert "DM" in message or "direct" in message.lower()
    assert json_data["soloQueueSubscriptions"] == {}
    assert writes == []

    monkeypatch.setattr(solo_queue, "send_dm", AsyncMock(return_value=True))
    success, _message = await toggle_subscription(json_data, "99", target)
    assert success is True
    assert json_data["soloQueueSubscriptions"] == {"99": ["10"]}
    assert writes

    success, _message = await toggle_subscription(json_data, "99", target)
    assert success is True
    assert json_data["soloQueueSubscriptions"] == {}


@pytest.mark.asyncio
async def test_solo_queue_start_pending_and_finish_flow(monkeypatch, make_summoner, no_database):
    monkeypatch.setattr(solo_queue, "notify_subscribers", AsyncMock(return_value=["99"]))
    monkeypatch.setattr(solo_queue, "log_event", lambda *args, **kwargs: None)
    summoner = make_summoner("Player#EUW", player_id="10", score=500, lp=50, puuid="puuid-player")
    target = {"playerId": "10", "summoner": summoner, "summonerFullName": summoner.fullName}
    json_data = {
        "botLanguage": "en",
        "summoners": {
            "Player#EUW": {
                "discordUserId": "10",
                "discordPrimary": True,
                "recentMatchIds": ["EUW1_123"],
            }
        },
        "soloQueueStatus": {},
        "soloQueuePendingFinish": {},
        "soloQueueSubscriptions": {"99": ["10"]},
        "matchData": {},
    }

    await handle_game_started(json_data, target, {"gameId": "123", "gameStartTime": 1000})
    started = json_data["soloQueueStatus"]["10"]
    assert started["inGame"] is True
    assert started["gameId"] == "123"
    assert started["notifiedStartUserIds"] == ["99"]

    await handle_game_finished(json_data, target, started)
    assert "10" in json_data["soloQueuePendingFinish"]
    assert json_data["soloQueueStatus"]["10"]["inGame"] is False

    summoner.score = 520
    json_data["matchData"]["EUW1_123"] = {
        "info": {
            "gameId": 123,
            "participants": [{"puuid": "puuid-player", "win": True}],
        }
    }

    assert await retry_pending_finishes(json_data, target) is True
    assert json_data["soloQueuePendingFinish"] == {}
    assert json_data["soloQueueStatus"]["10"]["inGame"] is False


@pytest.mark.asyncio
async def test_update_solo_queue_status_prunes_starts_and_finishes(monkeypatch, make_summoner, no_database):
    monkeypatch.setattr(solo_queue, "writeToJsonFile", lambda *a, **k: None)
    monkeypatch.setattr(solo_queue, "notify_subscribers", AsyncMock(return_value=["99"]))
    monkeypatch.setattr(solo_queue, "log_event", lambda *a, **k: None)

    summoner = make_summoner("Player#EUW", player_id="10", score=500, lp=50, puuid="p10")
    data = {
        "botLanguage": "en",
        "summoners": {"Player#EUW": {"discordUserId": "10", "discordPrimary": True}},
        "soloQueueStatus": {"stale": {"inGame": True}},
        "soloQueuePendingFinish": {},
        "soloQueueSubscriptions": {"99": ["10"]},
        "matchData": {},
    }

    # First tick: stale removed, player starts game
    monkeypatch.setattr(
        solo_queue,
        "fetch_active_game",
        AsyncMock(return_value={"inGame": True, "gameId": "777", "gameStartTime": 100}),
    )
    changed, _ = await solo_queue.update_solo_queue_status(data, [summoner])
    assert changed is True
    assert "stale" not in data["soloQueueStatus"]
    assert data["soloQueueStatus"]["10"]["inGame"] is True

    # Second tick: player still in same game
    changed, _ = await solo_queue.update_solo_queue_status(data, [summoner])
    assert changed is False
    assert data["soloQueueStatus"]["10"]["inGame"] is True

    # Third tick: game ended
    monkeypatch.setattr(solo_queue, "fetch_active_game", AsyncMock(return_value={"inGame": False}))
    changed, _ = await solo_queue.update_solo_queue_status(data, [summoner])
    assert changed is True
    assert data["soloQueueStatus"]["10"]["inGame"] is False
