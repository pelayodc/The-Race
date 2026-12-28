from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytz

import bot_events
import bot_runtime


class FakeBot:
    def __init__(self):
        self.user = "TheRaceBot"
        self.events = {}
        self.views = []

    def event(self, func):
        self.events[func.__name__] = func
        return func

    def add_view(self, view):
        self.views.append(view)


@pytest.fixture
def registered_events(monkeypatch):
    bot = FakeBot()
    store = {"botLanguage": "en", "adminChannelId": 1, "leaderboardChannelId": 2, "matchmakingQueue": []}
    monkeypatch.setattr(bot_runtime, "matchmaking_view_registered", False)
    monkeypatch.setattr(bot_events, "load_json_data", lambda: store)
    monkeypatch.setattr(bot_events, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(bot_events, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(bot_events, "refresh_configured_admin_message", AsyncMock())
    monkeypatch.setattr(bot_events, "MatchmakingView", lambda: "mm_view")
    monkeypatch.setattr(bot_events, "AdminView", lambda: "admin_view")
    monkeypatch.setattr(bot_events, "LeaderboardView", lambda: "lb_view")
    bot_events.register_events(bot)
    return bot, store


@pytest.mark.asyncio
async def test_on_ready_registers_views_and_starts_loops(registered_events, monkeypatch):
    bot, _ = registered_events
    monkeypatch.setattr(bot_events, "setup_matchmaking_message", AsyncMock())
    monkeypatch.setattr(bot_events, "get_discord_channel", AsyncMock(return_value=SimpleNamespace(id=1)))
    monkeypatch.setattr(bot_events, "refresh_admin_message", AsyncMock())

    for task_name in ("updateRaceImage", "updatePatchNotes", "captainDraftTimeout"):
        task = bot_events.TASKS[task_name]
        monkeypatch.setattr(task, "is_running", lambda: False)
        monkeypatch.setattr(task, "start", lambda: None)

    await bot.events["on_ready"]()
    assert bot.views[:3] == ["mm_view", "admin_view", "lb_view"]
    assert len(bot.views) >= 3
    assert bot_runtime.matchmaking_view_registered is True
    bot_events.setup_matchmaking_message.assert_awaited_once()
    bot_events.refresh_admin_message.assert_awaited_once()


@pytest.mark.asyncio
async def test_on_voice_state_update_in_progress_and_draft_completion(registered_events, monkeypatch):
    bot, store = registered_events
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    cleanup = AsyncMock()
    monkeypatch.setattr(bot_events, "delete_empty_matchmaking_team_channels", cleanup)
    monkeypatch.setattr(bot_events, "get_discord_channel", AsyncMock(return_value=SimpleNamespace(id=5)))
    monkeypatch.setattr(bot_events, "refresh_matchmaking_message", AsyncMock())
    monkeypatch.setattr(bot_events, "send_temporary_public_message", AsyncMock())

    member = SimpleNamespace(id=1, guild=SimpleNamespace(id=1))
    before = SimpleNamespace(channel=SimpleNamespace(id=10))
    after = SimpleNamespace(channel=None)

    # Matchmaking in progress returns early after cleanup
    store["matchmakingInProgress"] = True
    await bot.events["on_voice_state_update"](member, before, after)
    cleanup.assert_awaited_once()

    # Leaving voice completes active captain draft
    store["matchmakingInProgress"] = False
    store["matchmakingQueue"] = [{"userId": "1", "voiceChannelId": 10}]
    store["matchmakingDraft"] = {"captainIds": ["99", "98"], "teamOne": ["99"], "teamTwo": ["98"], "remainingPlayerIds": ["1"]}
    monkeypatch.setattr(bot_events, "finish_captain_draft_if_complete", AsyncMock(return_value=(True, "Draft done", store)))
    await bot.events["on_voice_state_update"](member, before, after)
    bot_events.finish_captain_draft_if_complete.assert_awaited_once()
    bot_events.send_temporary_public_message.assert_awaited_once()

    # Moving voice channels without a completed draft must not raise UnboundLocalError
    store["matchmakingQueue"] = [{"userId": "1", "voiceChannelId": 10}]
    store["matchmakingDraft"] = None
    bot_events.send_temporary_public_message.reset_mock()
    await bot.events["on_voice_state_update"](
        member,
        before,
        SimpleNamespace(channel=SimpleNamespace(id=20)),
    )
    assert store["matchmakingQueue"][0]["voiceChannelId"] == 20
    bot_events.send_temporary_public_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_patch_notes_and_captain_timeout(registered_events, monkeypatch, tmp_path):
    patch_task = bot_events.TASKS["updatePatchNotes"]
    monkeypatch.setattr(patch_task, "change_interval", lambda **k: None)

    channel = SimpleNamespace(send=AsyncMock())
    monkeypatch.setattr(bot_events, "get_discord_channel", AsyncMock(return_value=channel))

    img = tmp_path / "patch.png"
    img.write_bytes(b"PNG")
    monkeypatch.setattr(
        bot_events,
        "checkForNewPatchNotes",
        lambda path, force: (True, "26.10", 13, 1, "https://example.com/patch", str(img)),
    )
    await patch_task.coro()
    assert channel.send.await_count == 1

    monkeypatch.setattr(
        bot_events,
        "checkForNewPatchNotes",
        lambda path, force: (True, "26.10", 0, 14, "https://example.com/patch", None),
    )
    await patch_task.coro()
    assert channel.send.await_count == 2

    # Missing channel
    monkeypatch.setattr(bot_events, "get_discord_channel", AsyncMock(return_value=None))
    await patch_task.coro()

    # Captain draft timeout loop catches errors cleanly
    timeout_task = bot_events.TASKS["captainDraftTimeout"]
    monkeypatch.setattr(bot_events, "process_captain_draft_timeout", AsyncMock(side_effect=RuntimeError("boom")))
    await timeout_task.coro()


@pytest.mark.asyncio
async def test_update_race_image_backoff_normal_and_daily(registered_events, monkeypatch):
    _, store = registered_events
    task = bot_events.TASKS["updateRaceImage"]
    monkeypatch.setattr(task, "change_interval", lambda **k: None)
    monkeypatch.setattr(bot_events, "numberOfSummoners", lambda wiggle: 5)
    monkeypatch.setattr(bot_events, "estimate_leaderboard_api_calls", lambda data: 5)
    monkeypatch.setattr(bot_events, "set_leaderboard_runtime_status", lambda d, *a, **k: d)
    monkeypatch.setattr(bot_events, "set_daily_image_status", lambda *a, **k: None)

    # Backoff active
    monkeypatch.setattr(bot_events, "riotBackoffRemaining", lambda: 30)
    monkeypatch.setattr(bot_events, "riotBackoffTimestamp", lambda: 1700000000)
    await task.coro()

    # Backoff inactive, normal update
    monkeypatch.setattr(bot_events, "riotBackoffRemaining", lambda: 0)
    tz = pytz.timezone("Europe/Madrid")
    now_ts = datetime.now(tz=tz).timestamp()
    store["runtime"] = now_ts + 86400  # prevent daily branch
    store["leaderboardMessageId"] = 10
    monkeypatch.setattr(bot_events, "update", lambda *a, **k: ([SimpleNamespace(fullName="A#EUW")], True))
    monkeypatch.setattr(bot_events, "update_solo_queue_status", AsyncMock(return_value=(False, store)))
    monkeypatch.setattr(bot_events, "get_discord_channel", AsyncMock(return_value=SimpleNamespace(id=2, mention="#lb")))
    monkeypatch.setattr(bot_events, "send_or_edit_leaderboard", AsyncMock(return_value=22))
    await task.coro()
    assert store["leaderboardMessageId"] == 22

    # Daily branch
    store["runtime"] = 0
    monkeypatch.setattr(bot_events, "dailyPostTimer", 0)
    monkeypatch.setattr(bot_events, "send_daily_rank_image", AsyncMock(return_value=(True, "33")))
    await task.coro()
    bot_events.send_daily_rank_image.assert_awaited_once()
