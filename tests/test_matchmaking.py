from types import SimpleNamespace
from unittest.mock import AsyncMock

import disnake
import pytest

import matchmaking


def _player(uid, score=None, tier="GOLD", rank="I", lp=50, summoner=None, puuid=None, voice=None):
    return {
        "userId": str(uid),
        "summonerFullName": summoner or f"P{uid}#EUW",
        "puuid": puuid or f"puuid-{uid}",
        "tier": tier if score is not None else None,
        "rank": rank if score is not None else None,
        "leaguePoints": lp if score is not None else None,
        "score": score,
        "voiceChannelId": voice,
    }


def test_queue_and_score_helpers():
    data = {
        "botLanguage": "en",
        "matchmakingQueue": [_player(1, 500), _player(2, 600), _player(3, None)],
    }
    assert matchmaking.user_queue_index(data["matchmakingQueue"], "2") == 1
    assert matchmaking.user_queue_index(data["matchmakingQueue"], "99") is None
    assert matchmaking.player_score(_player(1, 500)) == 500
    assert matchmaking.player_score(_player(3, None), neutral_score=550) == 550
    assert matchmaking.player_score(_player(3, "bad"), neutral_score=550) == 550
    assert matchmaking.player_valid_score(_player(3, None)) is None
    assert matchmaking.player_valid_score(_player(1, 500)) == 500
    assert matchmaking.has_valid_player_scores(data["matchmakingQueue"]) is True
    assert matchmaking.neutral_unlinked_score(data["matchmakingQueue"]) == 550
    assert matchmaking.neutral_unlinked_score([_player(3, None)]) == 0

    label = matchmaking.matchmaking_player_label(_player(3, None), include_score=True, neutral_score=550)
    assert "(550)" in label
    assert matchmaking.format_team([]) == "-"
    assert "P1#EUW" in matchmaking.format_team(data["matchmakingQueue"])

    assert matchmaking.remove_user_from_matchmaking_queue(data, "2") is True
    assert matchmaking.remove_user_from_matchmaking_queue(data, "2") is False
    assert len(data["matchmakingQueue"]) == 2


def test_role_preferences_inference_and_assignment():
    data = {
        "botLanguage": "en",
        "matchmakingRoleSource": "history",
        "matchmakingRoleMode": "preferred",
        "summoners": {
            "P1#EUW": {"recentMatchIds": ["M1", "M2", "M3"]},
        },
        "matchData": {
            "M1": {"info": {"participants": [{"puuid": "puuid-1", "teamPosition": "MIDDLE"}]}},
            "M2": {"info": {"participants": [{"puuid": "puuid-1", "teamPosition": "MIDDLE"}]}},
            "M3": {"info": {"participants": [{"puuid": "puuid-1", "teamPosition": "TOP"}]}},
        },
    }
    p1 = _player(1, 500)
    assert matchmaking.infer_history_role_for_player(data, p1) == "mid"
    assert matchmaking.infer_history_role_for_player(data, _player(9, 500)) is None
    assert matchmaking.role_preference_for_player(data, p1) == "mid"
    assert matchmaking.player_role_label(data, p1)
    assert "P1#EUW" in matchmaking.matchmaking_player_role_label(data, p1)

    user = SimpleNamespace(id=1, display_name="P1")
    assert matchmaking.set_player_role_preference(data, user, "invalid", "player") is False
    assert matchmaking.set_player_role_preference(data, user, "jungle", "player") is True
    assert matchmaking.set_player_role_preference(
        data, user, "support", "admin", actor={"actorId": "9", "actorName": "Admin"}
    ) is True

    data["matchmakingRoleSource"] = "player"
    assert matchmaking.role_preference_for_player(data, p1) == "jungle"
    data["matchmakingRoleSource"] = "admin"
    assert matchmaking.role_preference_for_player(data, p1) == "support"

    roles = ["top", "jungle", "mid", "adc", "support"]
    players = []
    for i in range(10):
        u = SimpleNamespace(id=i + 1, display_name=f"P{i+1}")
        matchmaking.set_player_role_preference(data, u, roles[i % 5], "admin")
        players.append(_player(i + 1, 500 + i * 20))

    t1, t2 = matchmaking.role_matched_teams(data, players, prefer_rank_balance=True)
    assert len(t1) == 5 and len(t2) == 5
    assert all(p.get("assignedRole") for p in t1 + t2)
    assert len({p["assignedRole"] for p in t1}) == 5
    assert len({p["assignedRole"] for p in t2}) == 5

    formatted = matchmaking.format_role_team(t1, data)
    assert "TOP" in formatted and "SUPPORT" in formatted
    assert matchmaking.format_role_team([], data) == "-"
    assert matchmaking.format_admin_roles_summary(data)
    assert matchmaking.role_preferences_admin_embed(data).title

    same_t1, same_t2 = matchmaking.ensure_role_assignments(data, t1, t2)
    assert same_t1 is t1 and same_t2 is t2
    assert matchmaking.team_score_diff(t1, t2) >= 0

    data["matchmakingRoleMode"] = "off"
    raw_t1, raw_t2 = matchmaking.ensure_role_assignments(data, t1, t2)
    assert raw_t1 is t1 and raw_t2 is t2


def test_balanced_random_teams_and_captains():
    even_players = [_player(i, 100 * i) for i in range(1, 5)]
    t1, t2 = matchmaking.balanced_rank_teams(even_players)
    assert len(t1) == 2 and len(t2) == 2
    assert matchmaking.team_score_diff(t1, t2) == 0

    odd_players = [_player(i, 100 * i) for i in range(1, 6)]
    t1, t2 = matchmaking.balanced_rank_teams(odd_players)
    assert sorted([len(t1), len(t2)]) == [2, 3]

    rt1, rt2 = matchmaking.random_teams(even_players)
    assert len(rt1) == 2 and len(rt2) == 2

    captains = matchmaking.select_captains(even_players)
    assert len(captains) == 2
    assert matchmaking.build_captain_pick_order(["1", "2"], 4) == ["1", "2", "2", "1"]


def test_captain_draft_full_lifecycle():
    players = [_player(i, 400 + i * 50) for i in range(1, 5)]
    data = {"botLanguage": "en", "matchmakingQueue": players, "matchmakingDraft": None}

    ok, _ = matchmaking.apply_draft_pick(data, "1")
    assert ok is False
    assert matchmaking.remove_player_from_matchmaking_draft(data, "1") == (False, False)

    draft = matchmaking.create_captain_draft(players, starter_user_id="1")
    data["matchmakingDraft"] = draft
    assert matchmaking.is_draft_complete(data) is False
    assert matchmaking.draft_team_for_player_id(draft, draft["captainIds"][0]) == "teamOne"
    assert matchmaking.draft_team_for_player_id(draft, draft["captainIds"][1]) == "teamTwo"
    assert matchmaking.draft_team_for_player_id(draft, "999") is None

    # Pick invalid player fails
    ok, _ = matchmaking.apply_draft_pick(data, "999")
    assert ok is False

    # Pick all remaining players
    while draft["remainingPlayerIds"]:
        next_pick = draft["remainingPlayerIds"][0]
        ok, _ = matchmaking.apply_draft_pick(data, next_pick, autopick=True)
        assert ok is True

    assert matchmaking.is_draft_complete(data) is True
    t1, t2 = matchmaking.captain_draft_teams(data)
    assert len(t1) == 2 and len(t2) == 2

    # Draft embed renders draft state
    embed = matchmaking.matchmaking_embed(data)
    assert len(embed.fields) >= 4

    # Removing a non-captain updates draft; removing a captain cancels it
    draft["remainingPlayerIds"].append("99")
    changed, cancelled = matchmaking.remove_player_from_matchmaking_draft(data, "99")
    assert changed is True and cancelled is False
    changed, cancelled = matchmaking.remove_player_from_matchmaking_draft(data, draft["captainIds"][0])
    assert changed is True and cancelled is True
    assert data["matchmakingDraft"] is None

    data["matchmakingDraft"] = {"dummy": True}
    matchmaking.cancel_matchmaking_draft(data)
    assert data["matchmakingDraft"] is None


def test_format_queue_and_matchmaking_embed_states():
    empty = {"botLanguage": "en", "matchmakingQueue": []}
    assert matchmaking.format_matchmaking_queue(empty)
    assert matchmaking.matchmaking_embed(empty).title

    queued = {
        "botLanguage": "en",
        "matchmakingTeamMode": "balanced_rank",
        "matchmakingQueue": [_player(1, None, voice=11), _player(2, None, voice=11)],
    }
    queue_text = matchmaking.format_matchmaking_queue(queued)
    assert "<#11>" in queue_text
    embed = matchmaking.matchmaking_embed(queued)
    assert "2/10" in embed.description


@pytest.mark.asyncio
async def test_finish_matchmaking_teams_same_and_separate_channels(monkeypatch):
    monkeypatch.setattr(matchmaking, "writeToJsonFile", lambda *a, **k: None)
    t1 = [_player(1, 500, voice=10)]
    t2 = [_player(2, 520, voice=10)]

    # Same channel mode
    data = {"botLanguage": "en", "matchmakingSeparateChannels": False, "matchmakingQueue": t1 + t2}
    ok, msg, updated = await matchmaking.finish_matchmaking_teams(SimpleNamespace(), data, t1, t2, "random", note="GLHF")
    assert ok is True
    assert "GLHF" in msg
    assert updated["matchmakingQueue"] == []

    # Separate channels success
    created_ch = [SimpleNamespace(id=101, delete=AsyncMock()), SimpleNamespace(id=102, delete=AsyncMock())]
    call_idx = {"i": 0}

    async def fake_create(name, category=None, overwrites=None):
        ch = created_ch[call_idx["i"]]
        call_idx["i"] += 1
        return ch

    member = SimpleNamespace(voice=SimpleNamespace(channel=SimpleNamespace(id=10)), move_to=AsyncMock())
    monkeypatch.setattr(matchmaking, "get_guild_member", AsyncMock(return_value=member))
    guild = SimpleNamespace(
        id=1,
        default_role=object(),
        get_channel=lambda cid: SimpleNamespace(category=None, overwrites={}),
        create_voice_channel=fake_create,
    )
    data = {"botLanguage": "en", "matchmakingSeparateChannels": True, "matchmakingQueue": t1 + t2}
    ok, msg, updated = await matchmaking.finish_matchmaking_teams(guild, data, t1, t2, "balanced_rank")
    assert ok is True
    assert updated["matchmakingTeamChannelIds"] == [101, 102]
    assert member.move_to.await_count == 2

    # Separate channels Forbidden error cleans up
    bad_guild = SimpleNamespace(
        default_role=object(),
        get_channel=lambda cid: None,
        create_voice_channel=AsyncMock(side_effect=disnake.Forbidden(SimpleNamespace(status=403, reason="F", text=""), "no")),
    )
    data = {"botLanguage": "en", "matchmakingSeparateChannels": True, "matchmakingQueue": t1 + t2}
    ok, msg, _ = await matchmaking.finish_matchmaking_teams(bad_guild, data, t1, t2, "random")
    assert ok is False
    assert "permission" in msg.lower()


@pytest.mark.asyncio
async def test_active_and_start_matchmaking_queue_all_branches(monkeypatch):
    monkeypatch.setattr(matchmaking, "writeToJsonFile", lambda *a, **k: None)

    # active_matchmaking_queue filters out players not in voice
    member_in_voice = SimpleNamespace(voice=SimpleNamespace(channel=SimpleNamespace(id=77)))
    monkeypatch.setattr(
        matchmaking,
        "get_guild_member",
        AsyncMock(side_effect=lambda g, uid: member_in_voice if str(uid) == "1" else None),
    )
    data = {"botLanguage": "en", "matchmakingQueue": [_player(1, 500), _player(2, 500)]}
    active = await matchmaking.active_matchmaking_queue(SimpleNamespace(), data)
    assert len(active) == 1 and active[0]["voiceChannelId"] == 77

    # Too few players
    assert (await matchmaking.start_matchmaking_queue(SimpleNamespace(), {"botLanguage": "en", "matchmakingQueue": [_player(1, 500)]}))[0] is False
    # Too many players
    assert (await matchmaking.start_matchmaking_queue(SimpleNamespace(), {"botLanguage": "en", "matchmakingQueue": [_player(i, 500) for i in range(11)]}))[0] is False
    # Odd players with require_even
    assert (await matchmaking.start_matchmaking_queue(SimpleNamespace(), {"botLanguage": "en", "matchmakingOddPlayersPolicy": "require_even", "matchmakingQueue": [_player(i, 500) for i in range(3)]}))[0] is False
    # Role matching requires 10 players
    assert (await matchmaking.start_matchmaking_queue(SimpleNamespace(), {"botLanguage": "en", "matchmakingRoleMode": "preferred", "matchmakingQueue": [_player(i, 500) for i in range(4)]}))[0] is False

    # Captains mode starts draft (and refuses duplicate draft)
    data = {"botLanguage": "en", "matchmakingTeamMode": "captains", "matchmakingQueue": [_player(i, 500) for i in range(4)]}
    ok, msg, updated = await matchmaking.start_matchmaking_queue(SimpleNamespace(), data, starter_user_id="1")
    assert ok is True and updated["matchmakingDraft"] is not None
    assert (await matchmaking.start_matchmaking_queue(SimpleNamespace(), updated))[0] is False

    # Balanced rank with valid scores & without valid scores
    data = {"botLanguage": "en", "matchmakingTeamMode": "balanced_rank", "matchmakingQueue": [_player(i, 400 + i * 20) for i in range(4)]}
    assert (await matchmaking.start_matchmaking_queue(SimpleNamespace(), data))[0] is True
    data = {"botLanguage": "en", "matchmakingTeamMode": "balanced_rank", "matchmakingQueue": [_player(i, None) for i in range(4)]}
    assert (await matchmaking.start_matchmaking_queue(SimpleNamespace(), data))[0] is True

    # Random mode
    data = {"botLanguage": "en", "matchmakingTeamMode": "random", "matchmakingQueue": [_player(i, 500) for i in range(4)]}
    assert (await matchmaking.start_matchmaking_queue(SimpleNamespace(), data))[0] is True


@pytest.mark.asyncio
async def test_settings_embed_options_and_captain_pick_select(monkeypatch):
    players = [_player(i, 500) for i in range(1, 5)]
    draft = matchmaking.create_captain_draft(players, "1")
    data = {
        "botLanguage": "en",
        "matchmakingQueue": players,
        "matchmakingDraft": draft,
    }
    monkeypatch.setattr(matchmaking, "load_json_data", lambda: data)
    monkeypatch.setattr(matchmaking, "writeToJsonFile", lambda *a, **k: None)
    monkeypatch.setattr(matchmaking, "refresh_configured_matchmaking_message", AsyncMock())
    monkeypatch.setattr(matchmaking, "refresh_configured_admin_message", AsyncMock())
    monkeypatch.setattr(matchmaking, "send_ephemeral_followup", AsyncMock())
    monkeypatch.setattr(matchmaking, "send_ephemeral_response", AsyncMock())
    monkeypatch.setattr(matchmaking, "send_temporary_public_message", AsyncMock())
    monkeypatch.setattr(matchmaking, "log_event", lambda *a, **k: None)

    assert matchmaking.matchmaking_settings_embed(data, admin=True).title
    assert matchmaking.team_mode_options(include_unlocked=True, json_data=data)
    assert matchmaking.voice_mode_options(include_unlocked=True, json_data=data)
    assert matchmaking.odd_policy_options("allow_uneven", json_data=data)
    assert matchmaking.role_source_options("history", json_data=data)
    assert matchmaking.role_mode_options("off", json_data=data)
    assert matchmaking.role_options("top", json_data=data)

    view = matchmaking.CaptainPickView(data)
    select = view.children[0]
    picked_id = draft["remainingPlayerIds"][0]
    monkeypatch.setattr(matchmaking.CaptainPickSelect, "values", property(lambda self: [picked_id]))

    # Wrong user trying to pick
    wrong_inter = SimpleNamespace(
        author=SimpleNamespace(id=999, display_name="Other"),
        guild=SimpleNamespace(),
        channel=SimpleNamespace(),
        response=SimpleNamespace(defer=AsyncMock()),
    )
    await select.callback(wrong_inter)

    # Current captain picks remaining player
    captain_inter = SimpleNamespace(
        author=SimpleNamespace(id=draft["turnCaptainId"], display_name="Captain"),
        guild=SimpleNamespace(),
        channel=SimpleNamespace(),
        response=SimpleNamespace(defer=AsyncMock()),
    )
    await select.callback(captain_inter)
    matchmaking.refresh_configured_matchmaking_message.assert_awaited()

    # Public selects reject non-queued user
    non_queued = SimpleNamespace(author=SimpleNamespace(id=888, display_name="Outsider"))
    await matchmaking.PublicTeamModeSelect(data).callback(non_queued)
    await matchmaking.PublicVoiceModeSelect(data).callback(non_queued)

