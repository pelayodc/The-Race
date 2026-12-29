import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

import activity_server
import matchmaking


def _player(uid, score=500, tier="GOLD", rank="I", lp=50, name=None):
    return {
        "userId": str(uid),
        "displayName": name or f"Player{uid}",
        "summonerFullName": f"P{uid}#EUW",
        "puuid": f"puuid-{uid}",
        "tier": tier,
        "rank": rank,
        "leaguePoints": lp,
        "score": score,
    }


def test_session_token_round_trip_tampering_and_expiry():
    token = activity_server.create_session_token("42", "1", display_name="Alice")
    payload = activity_server.verify_session_token(token)
    assert payload is not None
    assert payload["uid"] == "42"
    assert payload["gid"] == "1"
    assert payload["name"] == "Alice"

    assert activity_server.verify_session_token(None) is None
    assert activity_server.verify_session_token("invalid") is None
    assert activity_server.verify_session_token(token + "x") is None

    expired = activity_server.create_session_token("42", "1", ttl_seconds=-10)
    assert activity_server.verify_session_token(expired) is None


def test_resolve_authorized_guild_checks_membership_and_allowlist(monkeypatch):
    allowed_guild = SimpleNamespace(id=1)
    other_guild = SimpleNamespace(id=2)
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    monkeypatch.setattr(activity_server.bot, "_connection", SimpleNamespace(_guilds={1: allowed_guild, 2: other_guild}), raising=False)
    monkeypatch.setattr(type(activity_server.bot), "guilds", property(lambda self: [allowed_guild, other_guild]))

    assert activity_server.resolve_authorized_guild("1") is allowed_guild
    assert activity_server.resolve_authorized_guild("2") is None
    assert activity_server.resolve_authorized_guild("999") is None
    assert activity_server.resolve_authorized_guild("abc") is None


def test_build_draft_payload_empty_and_active():
    empty = activity_server.build_draft_payload({"matchmakingQueue": []})
    assert empty["active"] is False
    assert empty["draft"] is None

    players = [
        _player(1, 2900, tier="MASTER", rank="I", lp=100, name="Cap1"),
        _player(2, 1550, tier="GOLD", rank="I", lp=50, name="Cap2"),
        _player(3, 1400, tier="GOLD", rank="II", lp=10, name="Pool1"),
    ]
    draft = {
        "captainIds": ["1", "2"],
        "teamOne": ["1"],
        "teamTwo": ["2"],
        "remainingPlayerIds": ["3"],
        "turnCaptainId": "1",
        "pickOrder": ["1"],
        "pickIndex": 0,
        "lastTurnAt": 1000.0,
    }
    data = {"botLanguage": "en", "matchmakingQueue": players, "matchmakingDraft": draft}

    fake_guild = SimpleNamespace(
        id=1,
        get_member=lambda uid: SimpleNamespace(
            display_avatar=SimpleNamespace(url=f"https://cdn.discordapp.com/avatars/{uid}/abc.png")
        ),
    )
    cap_view = activity_server.build_draft_payload(data, viewer_id="1", guild=fake_guild)
    assert cap_view["active"] is True
    assert cap_view["viewer"]["isCaptain"] is True
    assert cap_view["viewer"]["isYourTurn"] is True
    assert cap_view["draft"]["teamOne"][0]["tierLabel"] == "MASTER"
    assert cap_view["draft"]["teamOne"][0]["score"] == 2900
    assert cap_view["draft"]["teamOne"][0]["avatarUrl"] == "https://cdn.discordapp.com/avatars/1/abc.png"
    assert cap_view["draft"]["teamTwo"][0]["tierLabel"] == "GOLD I"
    assert len(cap_view["draft"]["remainingPlayers"]) == 1

    spectator_view = activity_server.build_draft_payload(data, viewer_id="999")
    assert spectator_view["viewer"]["isCaptain"] is False
    assert spectator_view["viewer"]["isYourTurn"] is False


@pytest.mark.asyncio
async def test_activity_http_endpoints_and_sse(monkeypatch):
    allowed_guild = SimpleNamespace(
        id=1,
        get_channel=lambda cid: None,
    )
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    monkeypatch.setenv("DISCORD_CLIENT_ID", "client-123")
    monkeypatch.setenv("DISCORD_CLIENT_SECRET", "secret-456")
    monkeypatch.setattr(type(activity_server.bot), "guilds", property(lambda self: [allowed_guild]))

    store = {
        "botLanguage": "en",
        "matchmakingQueue": [_player(1, 500), _player(2, 520), _player(3, 480)],
        "matchmakingDraft": {
            "captainIds": ["1", "2"],
            "teamOne": ["1"],
            "teamTwo": ["2"],
            "remainingPlayerIds": ["3"],
            "turnCaptainId": "1",
            "pickOrder": ["1"],
            "pickIndex": 0,
            "lastTurnAt": 9999999999.0,
        },
    }
    monkeypatch.setattr(activity_server, "load_json_data", lambda: store)
    monkeypatch.setattr(activity_server, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(activity_server, "refresh_configured_matchmaking_message", AsyncMock())
    monkeypatch.setattr(activity_server, "refresh_configured_admin_message", AsyncMock())
    monkeypatch.setattr(activity_server, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(activity_server, "finish_captain_draft_if_complete", AsyncMock(return_value=(True, "Done", store)))
    monkeypatch.setattr(activity_server, "_exchange_discord_code", AsyncMock(return_value=("discord-tok", {"id": "1", "username": "Cap1"})))
    monkeypatch.setattr(activity_server, "get_guild_member", AsyncMock(return_value=SimpleNamespace(id=1, display_name="Cap1")))

    app = activity_server.create_activity_app()
    async with TestClient(TestServer(app)) as client:
        # Static index and config
        resp = await client.get("/")
        assert resp.status == 200
        assert "The Race" in await resp.text()

        sdk_resp = await client.get("/static/vendor/discord-sdk.mjs")
        assert sdk_resp.status == 200
        assert "javascript" in sdk_resp.headers.get("Content-Type", "")

        cfg = await (await client.get("/api/config")).json()
        assert cfg == {"clientId": "client-123", "enabled": True}

        # Unauthorized draft access
        assert (await client.get("/api/draft")).status == 401
        bad_guild_token = activity_server.create_session_token("1", "999")
        assert (await client.get("/api/draft", headers={"Authorization": f"Bearer {bad_guild_token}"})).status == 403

        # OAuth2 token exchange rejects wrong guild and accepts allowed guild
        assert (await client.post("/api/token", json={"code": "abc", "guild_id": "999"})).status == 403
        tok_resp = await client.post("/api/token", json={"code": "abc", "guild_id": "1"})
        assert tok_resp.status == 200
        tok_data = await tok_resp.json()
        cap1_token = tok_data["session_token"]

        # Valid draft fetch
        draft_resp = await client.get("/api/draft", headers={"Authorization": f"Bearer {cap1_token}"})
        assert draft_resp.status == 200
        draft_json = await draft_resp.json()
        assert draft_json["active"] is True
        assert draft_json["viewer"]["isYourTurn"] is True

        # Non-turn captain cannot pick
        cap2_token = activity_server.create_session_token("2", "1", display_name="Cap2")
        pick_denied = await client.post(
            "/api/draft/pick",
            headers={"Authorization": f"Bearer {cap2_token}"},
            json={"playerId": "3"},
        )
        assert pick_denied.status == 403

        # Turn captain picks remaining player
        pick_ok = await client.post(
            "/api/draft/pick",
            headers={"Authorization": f"Bearer {cap1_token}"},
            json={"playerId": "3"},
        )
        assert pick_ok.status == 200
        pick_data = await pick_ok.json()
        assert pick_data["ok"] is True
        assert pick_data["finished"] is True

        # SSE endpoint rejects unauthenticated and emits initial draft event
        assert (await client.get("/api/draft/stream")).status == 401
        stream_resp = await client.get(f"/api/draft/stream?token={cap1_token}")
        assert stream_resp.status == 200
        assert stream_resp.headers["Content-Type"].startswith("text/event-stream")
        chunk = await stream_resp.content.readline()
        data_line = await stream_resp.content.readline()
        assert chunk.decode("utf-8").startswith("event: draft")
        assert json.loads(data_line.decode("utf-8").removeprefix("data: "))["active"] is True
        stream_resp.close()


@pytest.mark.asyncio
async def test_resolve_avatars_fetches_uncached_members_and_caches(monkeypatch):
    activity_server._avatar_cache.clear()
    fetched_ids = []

    async def fake_get_guild_member(guild, uid):
        fetched_ids.append(str(uid))
        return SimpleNamespace(
            id=int(uid),
            display_avatar=SimpleNamespace(url=f"https://cdn.discordapp.com/avatars/{uid}/fetched.png"),
        )

    monkeypatch.setattr(activity_server, "get_guild_member", fake_get_guild_member)
    fake_guild = SimpleNamespace(
        id=42,
        get_member=lambda uid: (
            SimpleNamespace(display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/avatars/1/cached.png"))
            if uid == 1
            else None
        ),
    )
    data = {
        "botLanguage": "en",
        "matchmakingQueue": [_player(1, 500), _player(2, 520), _player(3, 480)],
        "matchmakingDraft": {
            "captainIds": ["1", "2"],
            "teamOne": ["1"],
            "teamTwo": ["2"],
            "remainingPlayerIds": ["3"],
            "turnCaptainId": "1",
            "pickOrder": ["1"],
            "pickIndex": 0,
            "lastTurnAt": 1000.0,
        },
    }

    payload = await activity_server.build_draft_payload_async(data, viewer_id="1", guild=fake_guild)
    assert payload["draft"]["teamOne"][0]["avatarUrl"] == "https://cdn.discordapp.com/avatars/1/cached.png"
    assert payload["draft"]["teamTwo"][0]["avatarUrl"] == "https://cdn.discordapp.com/avatars/2/fetched.png"
    assert payload["draft"]["remainingPlayers"][0]["avatarUrl"] == "https://cdn.discordapp.com/avatars/3/fetched.png"
    assert fetched_ids == ["2", "3"]

    # Second call should reuse TTL cache without re-fetching uncached members
    payload_again = await activity_server.build_draft_payload_async(data, viewer_id="1", guild=fake_guild)
    assert payload_again["draft"]["teamTwo"][0]["avatarUrl"] == "https://cdn.discordapp.com/avatars/2/fetched.png"
    assert fetched_ids == ["2", "3"]
    activity_server._avatar_cache.clear()


@pytest.mark.asyncio
async def test_activity_lobby_endpoints(monkeypatch):
    activity_server._avatar_cache.clear()
    voice_ch = SimpleNamespace(id=555, voice_states={10: object()}, members=[])
    allowed_guild = SimpleNamespace(
        id=1,
        voice_channels=[voice_ch],
        get_member=lambda uid: SimpleNamespace(
            id=uid,
            display_name=f"User{uid}",
            voice=SimpleNamespace(channel=voice_ch) if uid == 10 else None,
            display_avatar=SimpleNamespace(url=f"https://cdn.discordapp.com/avatars/{uid}/a.png"),
        ),
        get_channel=lambda cid: None,
    )
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    monkeypatch.setattr(type(activity_server.bot), "guilds", property(lambda self: [allowed_guild]))

    store = {
        "botLanguage": "en",
        "matchmakingQueue": [_player(20, 600, name="Player20")],
        "matchmakingDraft": None,
        "matchmakingTeamMode": "random",
        "matchmakingTeamModeForced": None,
        "matchmakingSeparateChannels": False,
        "matchmakingSeparateChannelsForced": None,
        "matchmakingOddPlayersPolicy": "allow_uneven",
        "matchmakingRoleSource": "history",
        "matchmakingRoleMode": "off",
        "discordRolePreferences": {},
    }
    monkeypatch.setattr(activity_server, "load_json_data", lambda: store)
    monkeypatch.setattr(activity_server, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(activity_server, "refresh_configured_matchmaking_message", AsyncMock())
    monkeypatch.setattr(activity_server, "refresh_configured_admin_message", AsyncMock())
    monkeypatch.setattr(activity_server, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(activity_server, "primary_summoner_queue_data", lambda data, uid: {"score": 500})
    monkeypatch.setattr(activity_server, "get_guild_member", AsyncMock(return_value=SimpleNamespace(id=10, display_name="User10", name="User10")))
    monkeypatch.setattr(activity_server, "active_matchmaking_queue", AsyncMock(side_effect=lambda g, d: d["matchmakingQueue"]))
    monkeypatch.setattr(activity_server, "start_matchmaking_queue", AsyncMock(return_value=(True, "Draft started!", store)))

    app = activity_server.create_activity_app()
    async with TestClient(TestServer(app)) as client:
        tok10 = activity_server.create_session_token("10", "1", display_name="User10")
        hdr10 = {"Authorization": f"Bearer {tok10}"}

        # Before joining, viewer cannot change settings or start match
        assert (await client.post("/api/settings", headers=hdr10, json={"teamMode": "captains"})).status == 403
        assert (await client.post("/api/settings/role", headers=hdr10, json={"role": "mid"})).status == 403
        assert (await client.post("/api/match/start", headers=hdr10)).status == 403

        # Join queue
        join_resp = await client.post("/api/queue/join", headers=hdr10, json={})
        assert join_resp.status == 200
        join_data = await join_resp.json()
        assert join_data["ok"] is True
        assert join_data["state"]["viewer"]["inQueue"] is True
        assert join_data["state"]["queueCount"] == 2
        assert join_data["state"]["canStart"] is True

        # Update own preferred role
        role_resp = await client.post("/api/settings/role", headers=hdr10, json={"role": "mid"})
        assert role_resp.status == 200
        role_data = await role_resp.json()
        assert role_data["state"]["viewer"]["myRole"] == "mid"

        # Update match settings
        cfg_resp = await client.post(
            "/api/settings",
            headers=hdr10,
            json={"teamMode": "captains", "roleMode": "preferred", "separateChannels": True},
        )
        assert cfg_resp.status == 200
        cfg_data = await cfg_resp.json()
        assert cfg_data["state"]["settings"]["teamMode"] == "captains"
        assert cfg_data["state"]["settings"]["roleMode"] == "preferred"
        assert cfg_data["state"]["settings"]["separateChannels"] is True

        # Start match
        start_resp = await client.post("/api/match/start", headers=hdr10)
        assert start_resp.status == 200
        start_data = await start_resp.json()
        assert start_data["ok"] is True

        # Leave queue
        leave_resp = await client.post("/api/queue/leave", headers=hdr10)
        assert leave_resp.status == 200
        leave_data = await leave_resp.json()
        assert leave_data["state"]["viewer"]["inQueue"] is False
        assert leave_data["state"]["queueCount"] == 1


@pytest.mark.asyncio
async def test_admin_add_voice_and_last_match_payload(monkeypatch):
    activity_server._avatar_cache.clear()
    voice_members = [
        SimpleNamespace(id=10, display_name="Admin10", bot=False),
        SimpleNamespace(id=11, display_name="Member11", bot=False),
    ]
    voice_ch = SimpleNamespace(id=777, mention="#Voice", voice_states={10: object(), 11: object()}, members=voice_members)

    admin_member = SimpleNamespace(
        id=10,
        display_name="Admin10",
        voice=SimpleNamespace(channel=voice_ch),
        guild_permissions=SimpleNamespace(manage_guild=True, administrator=False),
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/avatars/10/a.png"),
    )
    normal_member = SimpleNamespace(
        id=20,
        display_name="Normal20",
        voice=None,
        guild_permissions=SimpleNamespace(manage_guild=False, administrator=False),
        display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/avatars/20/a.png"),
    )
    members_by_id = {10: admin_member, 20: normal_member, 11: voice_members[1]}
    allowed_guild = SimpleNamespace(
        id=1,
        owner_id=999,
        voice_channels=[voice_ch],
        get_member=lambda uid: members_by_id.get(int(uid)),
        get_channel=lambda cid: None,
    )
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    monkeypatch.setattr(type(activity_server.bot), "guilds", property(lambda self: [allowed_guild]))

    store = {
        "botLanguage": "en",
        "matchmakingQueue": [],
        "matchmakingDraft": None,
        "lastMatchResult": {
            "mode": "captains",
            "finishedAt": "2026-12-28T18:00:00+00:00",
            "captainIds": ["10", "20"],
            "teamOne": [_player(10, 1500, name="Admin10")],
            "teamTwo": [_player(20, 1400, name="Normal20")],
            "teamOneScore": 1500,
            "teamTwoScore": 1400,
            "note": None,
        },
    }
    monkeypatch.setattr(activity_server, "load_json_data", lambda: store)
    monkeypatch.setattr(activity_server, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(activity_server, "refresh_configured_matchmaking_message", AsyncMock())
    monkeypatch.setattr(activity_server, "refresh_configured_admin_message", AsyncMock())
    monkeypatch.setattr(activity_server, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(activity_server, "primary_summoner_queue_data", lambda data, uid: {"score": 500})
    monkeypatch.setattr(activity_server, "get_guild_member", AsyncMock(side_effect=lambda g, uid: members_by_id.get(int(uid))))

    app = activity_server.create_activity_app()
    async with TestClient(TestServer(app)) as client:
        admin_tok = activity_server.create_session_token("10", "1", display_name="Admin10", is_admin=True)
        normal_tok = activity_server.create_session_token("20", "1", display_name="Normal20", is_admin=False)

        # GET /api/draft exposes lastMatch and viewer.isAdmin
        draft_data = await (await client.get("/api/draft", headers={"Authorization": f"Bearer {admin_tok}"})).json()
        assert draft_data["viewer"]["isAdmin"] is True
        assert draft_data["lastMatch"]["mode"] == "captains"
        assert draft_data["lastMatch"]["teamOneScore"] == 1500
        assert draft_data["lastMatch"]["teamOne"][0]["avatarUrl"] == "https://cdn.discordapp.com/avatars/10/a.png"
        assert draft_data["lastMatch"]["teamTwo"][0]["displayName"] == "Normal20"

        # Non-admin rejected with 403
        denied = await client.post("/api/queue/add-voice", headers={"Authorization": f"Bearer {normal_tok}"}, json={})
        assert denied.status == 403

        # Admin adds everyone from their voice channel
        ok = await client.post("/api/queue/add-voice", headers={"Authorization": f"Bearer {admin_tok}"}, json={})
        assert ok.status == 200
        ok_data = await ok.json()
        assert ok_data["ok"] is True
        assert ok_data["state"]["queueCount"] == 2


@pytest.mark.asyncio
async def test_activity_leaderboard_endpoint(monkeypatch):
    activity_server._avatar_cache.clear()
    members_by_id = {
        10: SimpleNamespace(
            id=10,
            display_name="Alpha",
            display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/avatars/10/a.png"),
        ),
        20: SimpleNamespace(
            id=20,
            display_name="Beta",
            display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/avatars/20/b.png"),
        ),
    }
    allowed_guild = SimpleNamespace(
        id=1,
        get_member=lambda uid: members_by_id.get(int(uid)),
    )
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    monkeypatch.setattr(type(activity_server.bot), "guilds", property(lambda self: [allowed_guild]))

    store = {
        "botLanguage": "en",
        "summoners": {
            "AlphaMain#EUW": {
                "puuid": "p-1",
                "tier": "DIAMOND",
                "rank": "II",
                "leaguePoints": 45,
                "score": 2145,
                "leaderboardPosition": 1,
                "discordUserId": 10,
                "discordPrimary": True,
                "recentMatchIds": ["m1", "m2"],
            },
            "AlphaSmurf#EUW": {
                "puuid": "p-2",
                "tier": "EMERALD",
                "rank": "I",
                "leaguePoints": 20,
                "score": 1920,
                "leaderboardPosition": 2,
                "discordUserId": 10,
                "discordPrimary": False,
                "recentMatchIds": [],
            },
            "BetaMain#EUW": {
                "puuid": "p-3",
                "tier": "GOLD",
                "rank": "I",
                "leaguePoints": 80,
                "score": 1580,
                "leaderboardPosition": 3,
                "discordUserId": 20,
                "discordPrimary": True,
                "recentMatchIds": [],
            },
        },
        "matchData": {
            "m1": {"info": {"participants": [{"puuid": "p-1", "win": True, "gameEndedInEarlySurrender": False}]}},
            "m2": {"info": {"participants": [{"puuid": "p-1", "win": False, "gameEndedInEarlySurrender": False}]}},
        },
        "matchmakingQueue": [],
    }
    monkeypatch.setattr(activity_server, "load_json_data", lambda: store)
    monkeypatch.setattr(activity_server, "get_guild_member", AsyncMock(side_effect=lambda g, uid: members_by_id.get(int(uid))))

    app = activity_server.create_activity_app()
    async with TestClient(TestServer(app)) as client:
        # Unauthenticated rejected
        assert (await client.get("/api/leaderboard")).status == 401

        tok = activity_server.create_session_token("10", "1", display_name="Alpha")
        hdr = {"Authorization": f"Bearer {tok}"}

        # Default excludes secondary accounts and renumbers positions
        resp = await client.get("/api/leaderboard", headers=hdr)
        assert resp.status == 200
        data = await resp.json()
        assert data["totalCount"] == 2
        assert [e["fullName"] for e in data["entries"]] == ["AlphaMain#EUW", "BetaMain#EUW"]
        assert [e["position"] for e in data["entries"]] == [1, 2]
        assert data["entries"][0]["avatarUrl"] == "https://cdn.discordapp.com/avatars/10/a.png"
        assert data["entries"][0]["last5"][:2] == ["win", "loss"]

        # includeSecondaries=true returns all accounts with raw leaderboard positions
        resp_all = await client.get("/api/leaderboard?includeSecondaries=true", headers=hdr)
        assert resp_all.status == 200
        data_all = await resp_all.json()
        assert data_all["totalCount"] == 3
        assert [e["fullName"] for e in data_all["entries"]] == ["AlphaMain#EUW", "AlphaSmurf#EUW", "BetaMain#EUW"]
        assert [e["position"] for e in data_all["entries"]] == [1, 2, 3]
        assert [e["displayName"] for e in data_all["entries"]] == ["AlphaMain", "AlphaSmurf", "BetaMain"]

        # Simulate stale legacy 2-tuple cache + outdated JSON discordDisplayName + uncached member
        store["summoners"]["BetaMain#EUW"]["discordDisplayName"] = "OldBetaNick"
        activity_server._avatar_cache[(1, "20")] = ("https://cdn.discordapp.com/avatars/20/b.png", 9999999999.0)
        allowed_guild.get_member = lambda uid: None
        members_by_id[20].display_name = "FreshBetaNick"

        resp_fresh = await client.get("/api/leaderboard", headers=hdr)
        assert resp_fresh.status == 200
        fresh_data = await resp_fresh.json()
        assert fresh_data["entries"][1]["displayName"] == "FreshBetaNick"

        # Simulate nickname change while cached; refresh=true bypasses cache
        members_by_id[20].display_name = "RenamedBetaNick"
        resp_cached = await client.get("/api/leaderboard", headers=hdr)
        assert (await resp_cached.json())["entries"][1]["displayName"] == "FreshBetaNick"
        resp_forced = await client.get("/api/leaderboard?refresh=true", headers=hdr)
        assert (await resp_forced.json())["entries"][1]["displayName"] == "RenamedBetaNick"


@pytest.mark.asyncio
async def test_activity_leaderboard_player_detail_endpoint(monkeypatch):
    activity_server._avatar_cache.clear()
    members_by_id = {
        10: SimpleNamespace(
            id=10,
            display_name="AlphaLive",
            display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/avatars/10/a.png"),
        ),
    }
    allowed_guild = SimpleNamespace(id=1, get_member=lambda uid: members_by_id.get(int(uid)))
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    monkeypatch.setattr(type(activity_server.bot), "guilds", property(lambda self: [allowed_guild]))

    store = {
        "botLanguage": "en",
        "discordRolePreferences": {"10": {"playerRole": "mid"}},
        "summoners": {
            "AlphaMain#EUW": {
                "puuid": "p-1",
                "tier": "DIAMOND",
                "rank": "II",
                "leaguePoints": 45,
                "score": 2145,
                "leaderboardPosition": 1,
                "discordUserId": 10,
                "discordPrimary": True,
                "recentMatchIds": ["m1", "m2", "m3"],
            },
            "AlphaSmurf#EUW": {
                "puuid": "p-2",
                "tier": "EMERALD",
                "rank": "I",
                "leaguePoints": 20,
                "score": 1920,
                "leaderboardPosition": 2,
                "discordUserId": 10,
                "discordPrimary": False,
                "recentMatchIds": [],
            },
        },
        "matchData": {
            "m1": {
                "info": {
                    "gameDuration": 1800,
                    "gameCreation": 1700000000000,
                    "participants": [{
                        "puuid": "p-1",
                        "championName": "Ahri",
                        "kills": 10,
                        "deaths": 2,
                        "assists": 8,
                        "win": True,
                        "gameEndedInEarlySurrender": False,
                        "totalDamageDealtToChampions": 32000,
                        "teamPosition": "MIDDLE",
                        "totalMinionsKilled": 190,
                        "neutralMinionsKilled": 10,
                        "visionScore": 28,
                        "challenges": {"killParticipation": 0.65},
                    }],
                },
            },
            "m2": {
                "info": {
                    "gameDuration": 1500,
                    "gameCreation": 1699990000000,
                    "participants": [{
                        "puuid": "p-1",
                        "championName": "Syndra",
                        "kills": 4,
                        "deaths": 6,
                        "assists": 2,
                        "win": False,
                        "gameEndedInEarlySurrender": False,
                        "totalDamageDealtToChampions": 18000,
                        "teamPosition": "MIDDLE",
                        "totalMinionsKilled": 160,
                        "neutralMinionsKilled": 0,
                        "visionScore": 16,
                        "challenges": {"killParticipation": 0.4},
                    }],
                },
            },
        },
        "matchmakingQueue": [],
    }
    monkeypatch.setattr(activity_server, "load_json_data", lambda: store)
    monkeypatch.setattr(activity_server, "get_guild_member", AsyncMock(side_effect=lambda g, uid: members_by_id.get(int(uid))))

    app = activity_server.create_activity_app()
    async with TestClient(TestServer(app)) as client:
        assert (await client.get("/api/leaderboard/player?fullName=AlphaMain%23EUW")).status == 401

        tok = activity_server.create_session_token("10", "1", display_name="AlphaLive")
        hdr = {"Authorization": f"Bearer {tok}"}

        assert (await client.get("/api/leaderboard/player", headers=hdr)).status == 400
        assert (await client.get("/api/leaderboard/player?fullName=Nobody%23EUW", headers=hdr)).status == 404

        resp = await client.get("/api/leaderboard/player?fullName=AlphaMain%23EUW", headers=hdr)
        assert resp.status == 200
        data = await resp.json()
        assert data["displayName"] == "AlphaLive"
        assert data["avatarUrl"] == "https://cdn.discordapp.com/avatars/10/a.png"
        assert data["rolePreference"] == "Mid"
        assert len(data["recentGames"]) == 3
        assert data["recentGames"][0]["champion"] == "Ahri"
        assert data["recentGames"][0]["cs"] == 200
        assert data["recentGames"][2]["cached"] is False
        assert data["summary"]["wins"] == 1
        assert data["summary"]["losses"] == 1
        assert data["summary"]["kills"] == 14
        assert data["summary"]["deaths"] == 8
        assert data["summary"]["assists"] == 10
        assert data["summary"]["kdaRatio"] == 3.0
        assert data["summary"]["avgDamage"] == 25000
        assert len(data["linkedAccounts"]) == 1
        assert data["linkedAccounts"][0]["fullName"] == "AlphaSmurf#EUW"





