from types import SimpleNamespace

import pytest

import personal_report


def _participant(pid, puuid, champ, kills, deaths, assists, dmg, gold, vision, cs=150, team_id=100, role="MIDDLE"):
    return {
        "participantId": pid,
        "puuid": puuid,
        "teamId": team_id,
        "championName": champ,
        "riotIdGameName": f"Player{pid}",
        "riotIdTagline": "EUW",
        "teamPosition": role,
        "kills": kills,
        "deaths": deaths,
        "assists": assists,
        "totalDamageDealtToChampions": dmg,
        "damageDealtToBuildings": dmg // 5,
        "totalDamageTaken": dmg // 2,
        "goldEarned": gold,
        "totalMinionsKilled": cs,
        "neutralMinionsKilled": 10,
        "visionScore": vision,
        "win": team_id == 100,
        "gameEndedInEarlySurrender": False,
        "challenges": {"killParticipation": 0.7, "kda": (kills + assists) / max(1, deaths), "goldPerMinute": gold / 30},
    }


def test_personal_report_formatting_helpers():
    assert personal_report.format_cached_rank({}) == personal_report.t({}, "personal_report.no_rank")
    rank_str = personal_report.format_cached_rank({"tier": "GOLD", "rank": "I", "leaguePoints": 55})
    assert "GOLD I - 55 LP" in rank_str

    assert personal_report.format_signed_delta(None) == "-"
    assert personal_report.format_signed_delta(15) == "+15"
    assert personal_report.format_signed_delta(-10) == "-10"
    assert personal_report.format_signed_delta(0) == "0"

    assert personal_report.format_match_duration(None) == "-"
    assert personal_report.format_match_duration(185) == "3:05"

    assert personal_report.format_compact_damage(None) == "-"
    assert personal_report.format_compact_damage(23450) == "23.4k"

    assert personal_report.compact_number(None) == "-"
    assert personal_report.compact_number(123456) == "123,456"
    assert personal_report.compact_number("bad") == "-"

    assert personal_report.compact_table_number(None) == "-"
    assert personal_report.compact_table_number("bad") == "-"
    assert personal_report.compact_table_number(1_500_000) == "1.5m"
    assert personal_report.compact_table_number(12_400) == "12.4k"
    assert personal_report.compact_table_number(450) == "450"

    assert personal_report.percent_text(None) == "-"
    assert personal_report.percent_text(0.654) == "65%"
    assert personal_report.fixed_text("VeryLongName", 6).endswith("…")
    assert personal_report.compact_role("UTILITY") == "SUP"
    assert personal_report.compact_role("BOTTOM") == "ADC"
    assert personal_report.compact_role("MIDDLE") == "MID"
    assert personal_report.compact_role("JUNGLE") == "JNG"
    assert personal_report.compact_role(None) == "-"


def test_cached_daily_change_text_directions():
    up = personal_report.cached_daily_change_text({
        "score": 520, "dailyScore": 500,
        "gamesPlayed": 10, "dailyGamesPlayed": 8,
        "leaderboardPosition": 2, "dailyLeaderboardPosition": 4,
    })
    assert "+20" in up and "+2" in up

    down = personal_report.cached_daily_change_text({
        "score": 480, "dailyScore": 500,
        "gamesPlayed": 10, "dailyGamesPlayed": 9,
        "leaderboardPosition": 5, "dailyLeaderboardPosition": 3,
    })
    assert "-20" in down

    flat = personal_report.cached_daily_change_text({
        "score": 500, "dailyScore": 500,
        "gamesPlayed": 10, "dailyGamesPlayed": 10,
        "leaderboardPosition": 3, "dailyLeaderboardPosition": 3,
    })
    assert "0" in flat

    assert "-" in personal_report.cached_daily_change_text({})


def test_match_leaders_scoreboard_and_summary():
    p1 = _participant(1, "p1", "Ashe", 10, 2, 12, 32000, 16000, 35, team_id=100, role="BOTTOM")
    p2 = _participant(2, "p2", "Garen", 2, 8, 1, 8000, 9000, 8, team_id=200, role="TOP")
    participants = [p1, p2]

    assert personal_report.participant_name(p1) == "Player1#EUW"
    assert personal_report.participant_name({"summonerName": "Old"}) == "Old"
    assert personal_report.participant_position(p1) == "BOTTOM"
    assert personal_report.match_leaders([]) == {}

    leaders = personal_report.match_leaders(participants)
    assert leaders["mvp"] == 1
    assert leaders["damage"] == 1
    assert leaders["gold"] == 1
    assert leaders["vision"] == 1
    assert leaders["kda"] == 1

    badges = personal_report.participant_badges(p1, leaders)
    assert "MVP" in badges and "DMG" in badges
    assert "MVP" in personal_report.participant_badge_text(p1, leaders)

    data = {"botLanguage": "en"}
    team = {"objectives": {"tower": {"kills": 5}, "dragon": {"kills": 3}, "riftHerald": {"kills": 1}, "baron": {"kills": 1}, "inhibitor": {"kills": 2}}}
    assert personal_report.team_objective_text(data, team)
    assert personal_report.team_scoreboard_summary(data, [p1], team)

    table = personal_report.build_scoreboard_table(data, participants, leaders, selected_participant_id=1)
    assert table.startswith("```text") and "Ashe" in table

    perf = personal_report.personal_match_summary(p1, 1800)
    assert "KP:" in perf and "Damage/min:" in perf


def test_cached_recent_games_summary_context_and_embed():
    p1 = _participant(1, "p1", "Ashe", 8, 2, 10, 24000, 14000, 22, cs=180, role="BOTTOM")
    p2 = {
        "puuid": "p1",
        "championName": "Ahri",
        "kills": 0, "deaths": 0, "assists": 0,
        "win": False,
        "gameEndedInEarlySurrender": True,
        "totalDamageDealtToChampions": 500,
    }
    data = {
        "botLanguage": "en",
        "leaderboardLastUpdateAt": "2026-06-11T12:00:00Z",
        "leaderboardLastUpdateStatus": "updated",
        "summoners": {
            "Hero#EUW": {
                "discordUserId": "1",
                "discordDisplayName": "Hero",
                "discordPrimary": True,
                "puuid": "p1",
                "tier": "EMERALD",
                "rank": "II",
                "leaguePoints": 40,
                "score": 2140,
                "dailyScore": 2100,
                "gamesPlayed": 50,
                "dailyGamesPlayed": 48,
                "leaderboardPosition": 1,
                "dailyLeaderboardPosition": 2,
                "recentMatchIds": ["M1", "M2", "M3"],
            }
        },
        "matchData": {
            "M1": {"info": {"gameDuration": 1800, "gameCreation": 1700000000000, "participants": [p1]}},
            "M2": {"info": {"gameDuration": 200, "participants": [p2]}},
        },
    }

    games = personal_report.cached_recent_games(data, "Hero#EUW")
    assert len(games) == 3
    assert games[0]["cached"] is True and games[0]["cs"] == 190
    assert games[1]["remake"] is True
    assert games[2]["cached"] is False

    assert personal_report.game_result_icon(games[0]) == "✅"
    assert personal_report.game_result_icon(games[1]) == "➖"
    assert personal_report.game_result_icon(games[2]) == "▫️"

    assert "Ashe" in personal_report.format_cached_game_line(1, games[0])
    assert "not cached" in personal_report.format_cached_game_line(3, games[2])

    summary = personal_report.cached_games_summary(games)
    assert "1W / 0L / 1R" in summary
    assert personal_report.cached_games_summary([{"cached": False}])

    ctx, err = personal_report.cached_personal_game_context(data, "Hero#EUW", 0)
    assert err is None and ctx["participant"]["championName"] == "Ashe"
    assert personal_report.cached_personal_game_context(data, "Hero#EUW", 99)[0] is None
    assert personal_report.cached_personal_game_context(data, "Hero#EUW", 2)[0] is None

    member = SimpleNamespace(id=1, display_name="Hero")
    embed = personal_report.personal_report_embed(data, member)
    assert embed is not None and "Hero#EUW" in embed.description

    unlinked = SimpleNamespace(id=999, display_name="Nobody")
    assert personal_report.personal_report_embed(data, unlinked) is None


@pytest.mark.asyncio
async def test_match_detail_compare_view_and_fetch_timeline(monkeypatch):
    from unittest.mock import AsyncMock
    import pytest

    p1 = _participant(1, "p1", "Ashe", 8, 2, 10, 24000, 14000, 22, cs=180, team_id=100, role="BOTTOM")
    p2 = _participant(2, "p2", "Garen", 3, 6, 2, 10000, 9000, 10, cs=120, team_id=200, role="TOP")
    data = {
        "botLanguage": "en",
        "summoners": {"Hero#EUW": {"puuid": "p1", "region": "EUROPE", "recentMatchIds": ["M1"]}},
        "matchData": {
            "M1": {
                "info": {
                    "gameDuration": 1800,
                    "gameMode": "CLASSIC",
                    "teams": [
                        {"teamId": 100, "win": True, "objectives": {}},
                        {"teamId": 200, "win": False, "objectives": {}},
                    ],
                    "participants": [p1, p2],
                }
            }
        },
        "matchTimelineData": {},
    }
    monkeypatch.setattr(personal_report, "load_json_data", lambda: data)
    monkeypatch.setattr(personal_report, "writeToJsonFile", lambda path, d: data.update(d))

    embed, err = personal_report.match_detail_embed(data, "Hero#EUW", 0)
    assert err is None and embed is not None and len(embed.fields) >= 3
    assert personal_report.match_detail_embed(data, "Hero#EUW", 99)[0] is None

    compare, err = personal_report.compare_teams_embed(data, "Hero#EUW", 0)
    assert err is None and compare is not None and len(compare.fields) == 2
    assert personal_report.compare_teams_embed(data, "Hero#EUW", 99)[0] is None

    view = personal_report.personal_report_view(data, "Hero#EUW")
    assert view is not None and len(view.children) == 1
    assert personal_report.personal_report_view({"summoners": {"Empty#EUW": {}}}, "Empty#EUW") is None

    # Timeline fetch: missing region
    ok, _, _ = await personal_report.fetch_match_timeline({"summoners": {"NoReg#EUW": {}}}, "NoReg#EUW", "M1")
    assert ok is False

    # Timeline fetch: rate limited
    monkeypatch.setattr(personal_report, "riot_get", lambda *a, **k: (False, None, 15))
    ok, _, msg = await personal_report.fetch_match_timeline(data, "Hero#EUW", "M1")
    assert ok is False and "15" in msg

    # Timeline fetch: success and subsequent cache hit
    monkeypatch.setattr(personal_report, "riot_get", lambda *a, **k: (True, {"info": {"frames": []}}, None))
    ok, tl, msg = await personal_report.fetch_match_timeline(data, "Hero#EUW", "M1")
    assert ok is True and tl == {"info": {"frames": []}} and "fetched" in msg.lower()
    ok, tl, msg = await personal_report.fetch_match_timeline(data, "Hero#EUW", "M1")
    assert ok is True and "cached" in msg.lower()

