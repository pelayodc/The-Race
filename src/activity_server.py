import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from aiohttp import ClientSession, web

from bot_runtime import (
    CAPTAIN_DRAFT_TIMEOUT_SECONDS,
    MATCHMAKING_ODD_PLAYER_POLICIES,
    MATCHMAKING_ROLE_MODES,
    MATCHMAKING_ROLE_SOURCES,
    MATCHMAKING_ROLES,
    MATCHMAKING_TEAM_MODES,
    bot,
)
from discord_helpers import (
    get_guild_member,
    public_matchmaking_announcement,
    send_temporary_public_message,
)
from i18n import t
from leaderboard import cached_leaderboard_summoners, is_secondary_summoner
from linked_accounts import primary_summoner_queue_data, rebuild_discord_links_from_summoners
from matchmaking import (
    _match_start_lock,
    active_matchmaking_queue,
    add_voice_channel_members_to_queue,
    apply_draft_pick,
    captain_draft_teams,
    discord_role_preferences,
    effective_matchmaking_role_mode,
    effective_matchmaking_role_source,
    effective_matchmaking_team_mode,
    finish_captain_draft_if_complete,
    is_draft_complete,
    neutral_unlinked_score,
    player_id,
    player_role_label,
    player_score,
    players_by_id,
    remove_player_from_matchmaking_draft,
    remove_user_from_matchmaking_queue,
    resolve_voice_channel_members,
    set_player_role_preference,
    start_matchmaking_queue,
    user_queue_index,
)
from persistent_messages import (
    refresh_configured_admin_message,
    refresh_configured_matchmaking_message,
)
from personal_report import cached_recent_games
from solo_queue import is_summoner_in_solo_queue
from state import (
    effective_matchmaking_separate_channels,
    effective_odd_players_policy,
    ensure_admin_state,
    ensure_matchmaking_state,
    guild_is_allowed,
    load_json_data,
    matchmaking_channel_id,
    normalize_matchmaking_role,
    odd_players_policy_label,
    role_label,
    role_mode_label,
    role_source_label,
    team_mode_label,
)
from utils.auditUtils import log_event
from utils.commonUtils import Rank, assetPath, jsonFile
from utils.jsonUtils import writeToJsonFile


ACTIVITY_DIR = Path(__file__).parent / "activity"
RANKS_DIR = Path(assetPath("Imgs", "Ranks"))
SESSION_TTL_SECONDS = 4 * 60 * 60
SSE_KEEPALIVE_SECONDS = 20

_ephemeral_secret = secrets.token_urlsafe(32)
_sse_subscribers = set()
_runner = None
_site = None


def activity_enabled():
    return os.getenv("ACTIVITY_ENABLED", "false").lower() in ("1", "true", "yes")


def activity_host():
    return os.getenv("ACTIVITY_HOST", "0.0.0.0")


def activity_port():
    try:
        return int(os.getenv("ACTIVITY_PORT", "8080"))
    except ValueError:
        return 8080


def discord_client_id():
    return os.getenv("DISCORD_CLIENT_ID", "").strip()


def discord_client_secret():
    return os.getenv("DISCORD_CLIENT_SECRET", "").strip()


def session_secret():
    return (os.getenv("ACTIVITY_SESSION_SECRET") or _ephemeral_secret).encode("utf-8")


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _member_is_admin(member, guild):
    if not member or not guild:
        return False
    member_id = getattr(member, "id", None)
    if member_id is not None and getattr(guild, "owner_id", None) == member_id:
        return True
    perms = getattr(member, "guild_permissions", None)
    return bool(perms and (getattr(perms, "manage_guild", False) or getattr(perms, "administrator", False)))


async def _is_guild_admin(guild, user_id):
    if not guild or not str(user_id).isdigit():
        return False
    uid_int = int(user_id)
    if getattr(guild, "owner_id", None) == uid_int:
        return True
    get_member = getattr(guild, "get_member", None)
    member = get_member(uid_int) if callable(get_member) else None
    if member is None or getattr(member, "guild_permissions", None) is None:
        fetched = await get_guild_member(guild, uid_int)
        if fetched is not None:
            member = fetched
    return _member_is_admin(member, guild)


def create_session_token(user_id, guild_id, display_name="", avatar_url=None, is_admin=False, ttl_seconds=SESSION_TTL_SECONDS):
    payload = {
        "uid": str(user_id),
        "gid": str(guild_id),
        "name": str(display_name or user_id),
        "avatar": avatar_url,
        "adm": bool(is_admin),
        "exp": int(time.time()) + ttl_seconds,
    }
    raw = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signature = _b64encode(hmac.new(session_secret(), raw.encode("ascii"), hashlib.sha256).digest())
    return f"{raw}.{signature}"


def verify_session_token(token):
    if not token or "." not in token:
        return None
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    raw, signature = parts
    expected = _b64encode(hmac.new(session_secret(), raw.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(_b64decode(raw).decode("utf-8"))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or int(payload.get("exp", 0)) < int(time.time()):
        return None
    if not payload.get("uid") or not payload.get("gid"):
        return None
    return payload


def _extract_token(request):
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.query.get("token", "").strip()


def resolve_authorized_guild(guild_id):
    if not guild_id or not str(guild_id).isdigit():
        return None
    guild_int = int(guild_id)
    for guild in getattr(bot, "guilds", []) or []:
        if getattr(guild, "id", None) == guild_int and guild_is_allowed(guild):
            return guild
    return None


def _authenticate_request(request):
    token = _extract_token(request)
    session = verify_session_token(token)
    if not session:
        return None, None, web.json_response({"error": "unauthorized"}, status=401)
    guild = resolve_authorized_guild(session["gid"])
    if not guild:
        return None, None, web.json_response({"error": "guild_not_authorized"}, status=403)
    return session, guild, None


_avatar_cache = {}
AVATAR_CACHE_TTL_SECONDS = 900


def _member_avatar_from_obj(member):
    if not member:
        return None
    avatar = getattr(member, "display_avatar", None) or getattr(member, "avatar", None)
    url = getattr(avatar, "url", None) if avatar else None
    return str(url) if url else None


def _member_avatar_url(guild, user_id, avatar_map=None):
    uid_str = str(user_id)
    if avatar_map and uid_str in avatar_map:
        return avatar_map[uid_str]
    if not guild or not uid_str.isdigit():
        return None
    get_member = getattr(guild, "get_member", None)
    member = get_member(int(uid_str)) if callable(get_member) else None
    return _member_avatar_from_obj(member)


def _all_relevant_players(json_data):
    seen = set()
    result = []
    sources = [json_data.get("matchmakingQueue") or []]
    last_match = json_data.get("lastMatchResult") or {}
    if isinstance(last_match, dict):
        sources.append(last_match.get("teamOne") or [])
        sources.append(last_match.get("teamTwo") or [])
    for group in sources:
        for player in group:
            uid_str = player_id(player)
            if uid_str.isdigit() and uid_str not in seen:
                seen.add(uid_str)
                result.append(player)
    return result


def _unpack_cached_member(cached):
    if not cached:
        return None, None, 0.0, False
    if len(cached) == 3:
        return cached[0], cached[1], cached[2], True
    return cached[0], None, cached[1], False


def _member_display_name(guild, user_id, fallback_name=None):
    uid_str = str(user_id)
    if guild and uid_str.isdigit():
        get_member = getattr(guild, "get_member", None)
        member = get_member(int(uid_str)) if callable(get_member) else None
        name = getattr(member, "display_name", None) if member else None
        if name:
            return str(name)
        cached = _avatar_cache.get((guild.id, uid_str))
        if cached:
            _url, cached_name, expires_at, _has_name = _unpack_cached_member(cached)
            if cached_name and expires_at > time.time():
                return str(cached_name)
    return fallback_name


async def _resolve_avatar_urls(guild, json_data):
    avatar_map = {}
    if not guild:
        return avatar_map
    now = time.time()
    for player in _all_relevant_players(json_data):
        uid_str = player_id(player)
        get_member = getattr(guild, "get_member", None)
        member = get_member(int(uid_str)) if callable(get_member) else None
        if member:
            url = _member_avatar_from_obj(member)
            name = getattr(member, "display_name", None)
            avatar_map[uid_str] = url
            _avatar_cache[(guild.id, uid_str)] = (url, name, now + AVATAR_CACHE_TTL_SECONDS)
            continue

        cached = _avatar_cache.get((guild.id, uid_str))
        if cached:
            cached_url, _cached_name, expires_at, has_name = _unpack_cached_member(cached)
            if expires_at > now and has_name:
                avatar_map[uid_str] = cached_url
                continue

        fetched = await get_guild_member(guild, uid_str)
        url = _member_avatar_from_obj(fetched)
        name = getattr(fetched, "display_name", None) if fetched else None
        avatar_map[uid_str] = url
        ttl = AVATAR_CACHE_TTL_SECONDS if (url or name) else 60
        _avatar_cache[(guild.id, uid_str)] = (url, name, now + ttl)
    return avatar_map


def _serialize_player(json_data, player, captain_ids, neutral_score, guild=None, avatar_map=None):
    uid = player_id(player)
    tier = player.get("tier")
    rank = player.get("rank")
    lp = player.get("leaguePoints")
    tier_label = Rank.formatTierRank(tier, rank) if tier else "Unranked"
    fallback_name = player.get("displayName") or player.get("summonerFullName") or uid
    return {
        "userId": uid,
        "displayName": _member_display_name(guild, uid, fallback_name=fallback_name),
        "summonerFullName": player.get("summonerFullName") or "Unlinked",
        "avatarUrl": _member_avatar_url(guild, uid, avatar_map=avatar_map),
        "tier": tier,
        "rank": rank,
        "tierLabel": tier_label,
        "leaguePoints": lp,
        "score": player_score(player, neutral_score),
        "role": player_role_label(json_data, player),
        "isCaptain": uid in captain_ids,
    }


def _serialize_last_match(json_data, guild=None, avatar_map=None):
    last_match = json_data.get("lastMatchResult")
    if not isinstance(last_match, dict):
        return None
    team_one_raw = last_match.get("teamOne") or []
    team_two_raw = last_match.get("teamTwo") or []
    if not team_one_raw and not team_two_raw:
        return None
    all_players = team_one_raw + team_two_raw
    neutral_score = neutral_unlinked_score(all_players)
    captain_ids = {str(cid) for cid in (last_match.get("captainIds") or [])}
    team_one = [_serialize_player(json_data, p, captain_ids, neutral_score, guild=guild, avatar_map=avatar_map) for p in team_one_raw]
    team_two = [_serialize_player(json_data, p, captain_ids, neutral_score, guild=guild, avatar_map=avatar_map) for p in team_two_raw]
    mode = last_match.get("mode") or effective_matchmaking_team_mode(json_data)
    return {
        "mode": mode,
        "modeLabel": team_mode_label(mode, json_data),
        "finishedAt": last_match.get("finishedAt"),
        "note": last_match.get("note"),
        "captainIds": sorted(captain_ids),
        "teamOne": team_one,
        "teamTwo": team_two,
        "teamOneScore": last_match.get("teamOneScore", sum(p["score"] for p in team_one)),
        "teamTwoScore": last_match.get("teamTwoScore", sum(p["score"] for p in team_two)),
    }


def _serialize_settings(json_data):
    return {
        "teamMode": effective_matchmaking_team_mode(json_data),
        "teamModeForced": json_data.get("matchmakingTeamModeForced") if json_data.get("matchmakingTeamModeForced") in MATCHMAKING_TEAM_MODES else None,
        "roleMode": effective_matchmaking_role_mode(json_data),
        "roleSource": effective_matchmaking_role_source(json_data),
        "separateChannels": effective_matchmaking_separate_channels(json_data),
        "separateChannelsForced": json_data.get("matchmakingSeparateChannelsForced"),
        "oddPlayersPolicy": effective_odd_players_policy(json_data),
        "options": {
            "teamModes": [{"value": m, "label": team_mode_label(m, json_data)} for m in MATCHMAKING_TEAM_MODES],
            "roleModes": [{"value": m, "label": role_mode_label(m, json_data)} for m in MATCHMAKING_ROLE_MODES],
            "roleSources": [{"value": s, "label": role_source_label(s, json_data)} for s in MATCHMAKING_ROLE_SOURCES],
            "oddPolicies": [{"value": p, "label": odd_players_policy_label(p, json_data)} for p in MATCHMAKING_ODD_PLAYER_POLICIES],
            "roles": [{"value": r, "label": role_label(r, json_data)} for r in MATCHMAKING_ROLES],
        },
    }


def build_draft_payload(json_data, viewer_id=None, guild=None, avatar_map=None, viewer_is_admin=False):
    ensure_matchmaking_state(json_data)
    queue = json_data.get("matchmakingQueue", [])
    draft = json_data.get("matchmakingDraft")
    neutral_score = neutral_unlinked_score(queue)
    captain_ids = {str(cid) for cid in draft.get("captainIds", [])} if draft else set()
    queue_data = [_serialize_player(json_data, p, captain_ids, neutral_score, guild=guild, avatar_map=avatar_map) for p in queue]

    viewer_str = str(viewer_id) if viewer_id else None
    in_queue = bool(viewer_str and user_queue_index(queue, viewer_str) is not None)
    my_role = None
    if viewer_str:
        pref = discord_role_preferences(json_data, viewer_str)
        my_role = normalize_matchmaking_role(pref.get("playerRole"))

    base = {
        "active": bool(draft),
        "queueCount": len(queue),
        "queue": queue_data,
        "teamMode": effective_matchmaking_team_mode(json_data),
        "roleMode": effective_matchmaking_role_mode(json_data),
        "roleSource": effective_matchmaking_role_source(json_data),
        "settings": _serialize_settings(json_data),
        "canStart": bool(not draft and 2 <= len(queue) <= 10),
        "lastMatch": None if draft else _serialize_last_match(json_data, guild=guild, avatar_map=avatar_map),
        "serverTime": datetime.now(timezone.utc).timestamp(),
        "draft": None,
        "viewer": {
            "userId": viewer_str,
            "inQueue": in_queue,
            "myRole": my_role,
            "isAdmin": bool(viewer_is_admin),
            "isCaptain": False,
            "isYourTurn": False,
        },
    }
    if not draft:
        return base

    by_id = players_by_id(queue)
    team_one, team_two = captain_draft_teams(json_data)
    remaining = [
        by_id[str(uid)]
        for uid in draft.get("remainingPlayerIds", [])
        if str(uid) in by_id
    ]

    last_turn_at = float(draft.get("lastTurnAt") or base["serverTime"])
    elapsed = max(0.0, base["serverTime"] - last_turn_at)
    remaining_seconds = max(0, int(round(CAPTAIN_DRAFT_TIMEOUT_SECONDS - elapsed)))
    turn_captain_id = str(draft["turnCaptainId"]) if draft.get("turnCaptainId") else None

    team_one_data = [_serialize_player(json_data, p, captain_ids, neutral_score, guild=guild, avatar_map=avatar_map) for p in team_one]
    team_two_data = [_serialize_player(json_data, p, captain_ids, neutral_score, guild=guild, avatar_map=avatar_map) for p in team_two]
    remaining_data = [_serialize_player(json_data, p, captain_ids, neutral_score, guild=guild, avatar_map=avatar_map) for p in remaining]

    base["draft"] = {
        "captainIds": [str(cid) for cid in draft.get("captainIds", [])],
        "turnCaptainId": turn_captain_id,
        "pickIndex": int(draft.get("pickIndex", 0)),
        "pickOrder": [str(cid) for cid in draft.get("pickOrder", [])],
        "timeoutSeconds": CAPTAIN_DRAFT_TIMEOUT_SECONDS,
        "remainingSeconds": remaining_seconds,
        "lastTurnAt": last_turn_at,
        "teamOne": team_one_data,
        "teamTwo": team_two_data,
        "teamOneScore": sum(p["score"] for p in team_one_data),
        "teamTwoScore": sum(p["score"] for p in team_two_data),
        "remainingPlayers": remaining_data,
    }
    if viewer_str:
        base["viewer"].update({
            "isCaptain": viewer_str in captain_ids,
            "isYourTurn": turn_captain_id is not None and viewer_str == turn_captain_id,
        })
    return base


async def build_draft_payload_async(json_data, viewer_id=None, guild=None, viewer_is_admin=False):
    ensure_matchmaking_state(json_data)
    has_players = bool(json_data.get("matchmakingQueue") or json_data.get("lastMatchResult"))
    avatar_map = await _resolve_avatar_urls(guild, json_data) if has_players else {}
    return build_draft_payload(json_data, viewer_id=viewer_id, guild=guild, avatar_map=avatar_map, viewer_is_admin=viewer_is_admin)


def _format_sse(event_name, payload):
    return f"event: {event_name}\ndata: {json.dumps(payload)}\n\n".encode("utf-8")


async def broadcast_draft_update(json_data=None):
    if not _sse_subscribers:
        return
    json_data = ensure_matchmaking_state(json_data or load_json_data())
    has_players = bool(json_data.get("matchmakingQueue") or json_data.get("lastMatchResult"))
    stale = []
    avatar_cache_by_guild = {}
    for sub in list(_sse_subscribers):
        if len(sub) == 4:
            response, viewer_id, guild_id, is_admin = sub
        else:
            response, viewer_id, guild_id = sub
            is_admin = False
        guild = resolve_authorized_guild(guild_id)
        if guild and guild.id not in avatar_cache_by_guild:
            avatar_cache_by_guild[guild.id] = await _resolve_avatar_urls(guild, json_data) if has_players else {}
        avatar_map = avatar_cache_by_guild.get(guild.id) if guild else None
        payload = build_draft_payload(json_data, viewer_id=viewer_id, guild=guild, avatar_map=avatar_map, viewer_is_admin=is_admin)
        try:
            await response.write(_format_sse("draft", payload))
        except (ConnectionResetError, RuntimeError, OSError):
            stale.append(sub)
    for sub in stale:
        _sse_subscribers.discard(sub)


async def handle_index(_request):
    index_path = ACTIVITY_DIR / "index.html"
    if not index_path.exists():
        return web.Response(text="Activity frontend not found.", status=404)
    return web.FileResponse(index_path)


async def handle_config(_request):
    return web.json_response({
        "clientId": discord_client_id(),
        "enabled": bool(discord_client_id() and discord_client_secret()),
    })


async def _exchange_discord_code(code):
    async with ClientSession() as session:
        async with session.post(
            "https://discord.com/api/oauth2/token",
            data={
                "client_id": discord_client_id(),
                "client_secret": discord_client_secret(),
                "grant_type": "authorization_code",
                "code": code,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=15,
        ) as resp:
            if resp.status != 200:
                return None, None
            token_data = await resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                return None, None

        async with session.get(
            "https://discord.com/api/users/@me",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15,
        ) as user_resp:
            if user_resp.status != 200:
                return None, None
            user_data = await user_resp.json()
    return access_token, user_data


async def handle_token(request):
    if not discord_client_id() or not discord_client_secret():
        return web.json_response({"error": "activity_oauth_not_configured"}, status=503)

    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        return web.json_response({"error": "invalid_json"}, status=400)

    code = str(body.get("code") or "").strip()
    guild_id = str(body.get("guild_id") or "").strip()
    if not code or not guild_id:
        return web.json_response({"error": "missing_code_or_guild"}, status=400)

    guild = resolve_authorized_guild(guild_id)
    if not guild:
        return web.json_response({"error": "guild_not_authorized"}, status=403)

    access_token, user_data = await _exchange_discord_code(code)
    if not access_token or not user_data:
        return web.json_response({"error": "oauth_exchange_failed"}, status=401)

    user_id = str(user_data.get("id") or "")
    member = await get_guild_member(guild, user_id) if user_id.isdigit() else None
    if not member:
        return web.json_response({"error": "not_guild_member"}, status=403)

    display_name = getattr(member, "display_name", None) or user_data.get("global_name") or user_data.get("username") or user_id
    is_admin = _member_is_admin(member, guild) or await _is_guild_admin(guild, user_id)
    token = create_session_token(user_id, guild_id, display_name=display_name, is_admin=is_admin)
    return web.json_response({
        "access_token": access_token,
        "session_token": token,
        "user": {
            "id": user_id,
            "displayName": display_name,
            "isAdmin": is_admin,
        },
        "guildId": str(guild_id),
    })


async def handle_get_draft(request):
    session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response
    json_data = ensure_matchmaking_state(load_json_data())
    payload = await build_draft_payload_async(json_data, viewer_id=session["uid"], guild=guild, viewer_is_admin=bool(session.get("adm")))
    return web.json_response(payload)


async def handle_pick_draft(request):
    session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response

    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        return web.json_response({"error": "invalid_json"}, status=400)

    picked_user_id = str(body.get("playerId") or "").strip()
    if not picked_user_id:
        return web.json_response({"error": "missing_player_id"}, status=400)

    json_data = ensure_matchmaking_state(load_json_data())
    draft = json_data.get("matchmakingDraft")
    if not draft:
        return web.json_response({"error": "no_active_draft"}, status=409)
    if str(draft.get("turnCaptainId")) != str(session["uid"]):
        return web.json_response({"error": "not_your_turn"}, status=403)

    success, message = apply_draft_pick(json_data, picked_user_id)
    if not success:
        return web.json_response({"error": message}, status=409)

    finished, finish_message, json_data = await finish_captain_draft_if_complete(guild, json_data)
    writeToJsonFile(jsonFile, json_data)
    await refresh_configured_matchmaking_message(json_data)
    await refresh_configured_admin_message(json_data)
    actor = {"actorId": session["uid"], "actorName": session.get("name", session["uid"])}
    log_event(
        "matchmaking_captain_pick",
        actor=actor,
        status="success",
        summary=message,
        details={"pickedUserId": picked_user_id, "finished": finished, "source": "activity"},
    )
    if finished and finish_message:
        channel_id = matchmaking_channel_id(json_data)
        channel = guild.get_channel(int(channel_id)) if channel_id else None
        if channel:
            await send_temporary_public_message(channel, finish_message)

    await broadcast_draft_update(json_data)
    state_payload = await build_draft_payload_async(json_data, viewer_id=session["uid"], guild=guild, viewer_is_admin=bool(session.get("adm")))
    return web.json_response({
        "ok": True,
        "message": message,
        "finished": finished,
        "finishMessage": finish_message,
        "state": state_payload,
    })


async def handle_draft_stream(request):
    session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response

    response = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
    await response.prepare(request)

    sub = (response, session["uid"], session["gid"], bool(session.get("adm")))
    _sse_subscribers.add(sub)
    try:
        initial = await build_draft_payload_async(
            ensure_matchmaking_state(load_json_data()),
            viewer_id=session["uid"],
            guild=guild,
            viewer_is_admin=bool(session.get("adm")),
        )
        await response.write(_format_sse("draft", initial))
        while True:
            await asyncio.sleep(SSE_KEEPALIVE_SECONDS)
            await response.write(b": keepalive\n\n")
    except (asyncio.CancelledError, ConnectionResetError, RuntimeError, OSError):
        pass
    finally:
        _sse_subscribers.discard(sub)
    return response


def _resolve_member_voice_channel(guild, user_id, fallback_channel_id=None):
    if not guild or not str(user_id).isdigit():
        return None
    uid_int = int(user_id)
    get_member = getattr(guild, "get_member", None)
    cached_member = get_member(uid_int) if callable(get_member) else None
    voice = getattr(cached_member, "voice", None) if cached_member else None
    if voice and getattr(voice, "channel", None):
        return voice.channel

    for channel in getattr(guild, "voice_channels", []) or []:
        voice_states = getattr(channel, "voice_states", None)
        if isinstance(voice_states, dict) and uid_int in voice_states:
            return channel
        if any(getattr(m, "id", None) == uid_int for m in (getattr(channel, "members", None) or [])):
            return channel

    if fallback_channel_id and str(fallback_channel_id).isdigit():
        get_channel = getattr(guild, "get_channel", None)
        ch = get_channel(int(fallback_channel_id)) if callable(get_channel) else None
        if ch and hasattr(ch, "voice_states"):
            return ch
    return None


async def handle_queue_join(request):
    session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response

    try:
        body = await request.json()
    except Exception:
        body = {}
    fallback_channel_id = str(body.get("channelId") or "").strip() or None

    json_data = ensure_matchmaking_state(load_json_data())
    if _match_start_lock.locked():
        return web.json_response({"error": t(json_data, "menus.busy")}, status=409)
    if json_data.get("matchmakingDraft"):
        return web.json_response({"error": t(json_data, "matchmaking.draft_active_join")}, status=409)

    voice_channel = _resolve_member_voice_channel(guild, session["uid"], fallback_channel_id=fallback_channel_id)
    if voice_channel is None:
        return web.json_response({"error": t(json_data, "matchmaking.need_voice")}, status=409)

    member = await get_guild_member(guild, session["uid"])
    display_name = getattr(member, "display_name", None) or session.get("name") or session["uid"]
    member_id = getattr(member, "id", None) or int(session["uid"])

    queue = json_data["matchmakingQueue"]
    index = user_queue_index(queue, member_id)
    if index is not None:
        queue[index]["displayName"] = display_name
        queue[index]["voiceChannelId"] = voice_channel.id
        queue[index].update(primary_summoner_queue_data(json_data, member_id))
        message = t(json_data, "matchmaking.voice_updated")
    else:
        if len(queue) >= 10:
            return web.json_response({"error": t(json_data, "matchmaking.queue_full")}, status=409)
        player = {
            "userId": member_id,
            "displayName": display_name,
            "voiceChannelId": voice_channel.id,
        }
        player.update(primary_summoner_queue_data(json_data, member_id))
        queue.append(player)
        message = t(json_data, "matchmaking.joined")

    writeToJsonFile(jsonFile, json_data)
    await refresh_configured_matchmaking_message(json_data)
    await refresh_configured_admin_message(json_data)
    log_event(
        "matchmaking_join",
        actor={"actorId": session["uid"], "actorName": display_name},
        status="success",
        summary=message,
        details={"source": "activity"},
    )
    await broadcast_draft_update(json_data)
    state_payload = await build_draft_payload_async(json_data, viewer_id=session["uid"], guild=guild, viewer_is_admin=bool(session.get("adm")))
    return web.json_response({"ok": True, "message": message, "state": state_payload})


async def handle_queue_leave(request):
    session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response

    json_data = ensure_matchmaking_state(load_json_data())
    if _match_start_lock.locked():
        return web.json_response({"error": t(json_data, "menus.busy")}, status=409)
    if not remove_user_from_matchmaking_queue(json_data, session["uid"]):
        return web.json_response({"error": t(json_data, "matchmaking.not_in_queue")}, status=409)

    draft_changed, draft_cancelled = remove_player_from_matchmaking_draft(json_data, session["uid"])
    finished_message = None
    if json_data.get("matchmakingDraft") and is_draft_complete(json_data):
        _ok, finished_message, json_data = await finish_captain_draft_if_complete(guild, json_data)
    else:
        writeToJsonFile(jsonFile, json_data)

    await refresh_configured_matchmaking_message(json_data)
    await refresh_configured_admin_message(json_data)
    if finished_message:
        channel_id = matchmaking_channel_id(json_data)
        channel = guild.get_channel(int(channel_id)) if channel_id else None
        if channel:
            await send_temporary_public_message(channel, finished_message)

    actor = {"actorId": session["uid"], "actorName": session.get("name", session["uid"])}
    log_event("matchmaking_leave", actor=actor, status="success", summary="User left matchmaking queue.", details={"source": "activity"})
    if draft_cancelled:
        message = t(json_data, "matchmaking.left_cancelled")
    elif draft_changed:
        message = t(json_data, "matchmaking.left_removed")
    else:
        message = t(json_data, "matchmaking.left")

    await broadcast_draft_update(json_data)
    state_payload = await build_draft_payload_async(json_data, viewer_id=session["uid"], guild=guild, viewer_is_admin=bool(session.get("adm")))
    return web.json_response({"ok": True, "message": message, "state": state_payload})


async def handle_update_role(request):
    session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response

    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        return web.json_response({"error": "invalid_json"}, status=400)

    json_data = ensure_matchmaking_state(load_json_data())
    if user_queue_index(json_data["matchmakingQueue"], session["uid"]) is None:
        return web.json_response({"error": t(json_data, "matchmaking.only_queued_change")}, status=403)

    role = str(body.get("role") or "").strip().lower()
    if role not in MATCHMAKING_ROLES:
        return web.json_response({"error": "invalid_role"}, status=400)

    member = await get_guild_member(guild, session["uid"])
    if not member:
        from types import SimpleNamespace
        member = SimpleNamespace(id=int(session["uid"]), display_name=session.get("name", session["uid"]), name=session.get("name", session["uid"]))

    set_player_role_preference(json_data, member, role, "player")
    writeToJsonFile(jsonFile, json_data)
    label = role_label(role, json_data)
    message = t(json_data, "matchmaking.my_role_saved", role=label)
    log_event(
        "matchmaking_player_role_selected",
        actor={"actorId": session["uid"], "actorName": session.get("name", session["uid"])},
        status="success",
        summary=f"Player role set to {label}.",
        details={"role": role, "source": "activity"},
    )
    await refresh_configured_matchmaking_message(json_data)
    await refresh_configured_admin_message(json_data)
    await broadcast_draft_update(json_data)
    state_payload = await build_draft_payload_async(json_data, viewer_id=session["uid"], guild=guild, viewer_is_admin=bool(session.get("adm")))
    return web.json_response({"ok": True, "message": message, "state": state_payload})


async def handle_update_settings(request):
    session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response

    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        return web.json_response({"error": "invalid_json"}, status=400)

    json_data = ensure_matchmaking_state(load_json_data())
    if user_queue_index(json_data["matchmakingQueue"], session["uid"]) is None:
        return web.json_response({"error": t(json_data, "matchmaking.only_queued_change")}, status=403)

    changed = {}
    if "teamMode" in body:
        val = str(body["teamMode"])
        if val not in MATCHMAKING_TEAM_MODES:
            return web.json_response({"error": "invalid_team_mode"}, status=400)
        if json_data.get("matchmakingDraft"):
            return web.json_response({"error": t(json_data, "matchmaking.team_mode_draft_locked")}, status=409)
        if json_data.get("matchmakingTeamModeForced") in MATCHMAKING_TEAM_MODES:
            return web.json_response({"error": t(json_data, "matchmaking.team_locked_admin", lock=team_mode_label(json_data["matchmakingTeamModeForced"], json_data))}, status=403)
        json_data["matchmakingTeamMode"] = val
        changed["teamMode"] = val

    if "roleMode" in body:
        val = str(body["roleMode"])
        if val not in MATCHMAKING_ROLE_MODES:
            return web.json_response({"error": "invalid_role_mode"}, status=400)
        json_data["matchmakingRoleMode"] = val
        changed["roleMode"] = val

    if "roleSource" in body:
        val = str(body["roleSource"])
        if val not in MATCHMAKING_ROLE_SOURCES:
            return web.json_response({"error": "invalid_role_source"}, status=400)
        json_data["matchmakingRoleSource"] = val
        changed["roleSource"] = val

    if "oddPlayersPolicy" in body:
        val = str(body["oddPlayersPolicy"])
        if val not in MATCHMAKING_ODD_PLAYER_POLICIES:
            return web.json_response({"error": "invalid_odd_policy"}, status=400)
        json_data["matchmakingOddPlayersPolicy"] = val
        changed["oddPlayersPolicy"] = val

    if "separateChannels" in body:
        if json_data.get("matchmakingSeparateChannelsForced") is not None:
            return web.json_response({"error": "voice_mode_locked"}, status=403)
        val = bool(body["separateChannels"])
        json_data["matchmakingSeparateChannels"] = val
        changed["separateChannels"] = val

    if not changed:
        return web.json_response({"error": "no_settings_provided"}, status=400)

    writeToJsonFile(jsonFile, json_data)
    log_event(
        "matchmaking_settings_updated",
        actor={"actorId": session["uid"], "actorName": session.get("name", session["uid"])},
        status="success",
        summary=f"Updated settings: {', '.join(changed.keys())}.",
        details={**changed, "source": "activity"},
    )
    await refresh_configured_matchmaking_message(json_data)
    await refresh_configured_admin_message(json_data)
    await broadcast_draft_update(json_data)
    state_payload = await build_draft_payload_async(json_data, viewer_id=session["uid"], guild=guild, viewer_is_admin=bool(session.get("adm")))
    return web.json_response({"ok": True, "message": "Settings updated.", "state": state_payload})


async def handle_start_match(request):
    session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response

    json_data = ensure_matchmaking_state(load_json_data())
    queue = await active_matchmaking_queue(guild, json_data)
    if user_queue_index(queue, session["uid"]) is None:
        writeToJsonFile(jsonFile, json_data)
        await refresh_configured_matchmaking_message(json_data)
        await refresh_configured_admin_message(json_data)
        return web.json_response({"error": t(json_data, "matchmaking.only_queued_start")}, status=403)

    success, message, json_data = await start_matchmaking_queue(guild, json_data, session["uid"])
    await refresh_configured_matchmaking_message(json_data)
    await refresh_configured_admin_message(json_data)
    log_event(
        "matchmaking_start",
        actor={"actorId": session["uid"], "actorName": session.get("name", session["uid"])},
        status="success" if success else "error",
        summary=message,
        details={"mode": effective_matchmaking_team_mode(json_data), "source": "activity"},
    )
    if not success:
        return web.json_response({"error": message}, status=409)

    if public_matchmaking_announcement(message):
        channel_id = matchmaking_channel_id(json_data)
        channel = guild.get_channel(int(channel_id)) if channel_id else None
        if channel:
            await send_temporary_public_message(channel, message)

    await broadcast_draft_update(json_data)
    state_payload = await build_draft_payload_async(json_data, viewer_id=session["uid"], guild=guild, viewer_is_admin=bool(session.get("adm")))
    return web.json_response({"ok": True, "message": message, "state": state_payload})


async def handle_add_voice_channel(request):
    session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response

    is_admin = await _is_guild_admin(guild, session["uid"])
    if not is_admin:
        return web.json_response({"error": "admin_required"}, status=403)

    try:
        body = await request.json()
    except Exception:
        body = {}
    fallback_channel_id = str(body.get("channelId") or "").strip() or None

    json_data = ensure_matchmaking_state(load_json_data())
    if _match_start_lock.locked():
        return web.json_response({"error": t(json_data, "menus.busy")}, status=409)

    voice_channel = _resolve_member_voice_channel(guild, session["uid"], fallback_channel_id=fallback_channel_id)
    if voice_channel is None:
        return web.json_response({"error": t(json_data, "matchmaking.admin_need_voice")}, status=409)

    members = await resolve_voice_channel_members(guild, voice_channel)
    json_data = ensure_matchmaking_state(load_json_data())
    if _match_start_lock.locked():
        return web.json_response({"error": t(json_data, "menus.busy")}, status=409)

    success, message, details = add_voice_channel_members_to_queue(json_data, voice_channel, members)
    if details["added"] > 0 or details["alreadyQueued"] > 0:
        writeToJsonFile(jsonFile, json_data)
        await refresh_configured_matchmaking_message(json_data)
        await refresh_configured_admin_message(json_data)

    log_event(
        "matchmaking_add_voice_channel",
        actor={"actorId": session["uid"], "actorName": session.get("name", session["uid"])},
        status="success" if success else "error",
        summary=message,
        details={"voiceChannelId": voice_channel.id, "source": "activity", **details},
    )
    if not success:
        return web.json_response({"error": message}, status=409)

    await broadcast_draft_update(json_data)
    state_payload = await build_draft_payload_async(json_data, viewer_id=session["uid"], guild=guild, viewer_is_admin=True)
    return web.json_response({"ok": True, "message": message, "state": state_payload})


async def _resolve_member_avatar_and_name(guild, user_id, fallback_name=None, force_refresh=False):
    if not user_id or not str(user_id).isdigit():
        return None, fallback_name
    uid_str = str(user_id)
    now = time.time()
    if not guild:
        return None, fallback_name
    get_member = getattr(guild, "get_member", None)
    member = get_member(int(uid_str)) if callable(get_member) else None
    if member and not force_refresh:
        url = _member_avatar_from_obj(member)
        name = getattr(member, "display_name", None)
        _avatar_cache[(guild.id, uid_str)] = (url, name, now + AVATAR_CACHE_TTL_SECONDS)
        return url, name or fallback_name

    if not force_refresh:
        cached = _avatar_cache.get((guild.id, uid_str))
        if cached:
            cached_url, cached_name, expires_at, has_name = _unpack_cached_member(cached)
            if expires_at > now and has_name:
                return cached_url, cached_name or fallback_name

    fetched = await get_guild_member(guild, uid_str)
    if fetched is None and member is not None:
        fetched = member
    url = _member_avatar_from_obj(fetched)
    name = getattr(fetched, "display_name", None) if fetched else None
    ttl = AVATAR_CACHE_TTL_SECONDS if (url or name) else 60
    _avatar_cache[(guild.id, uid_str)] = (url, name, now + ttl)
    return url, name or fallback_name


def _serialize_last_five(summoner):
    results = []
    for game in range(1, 6):
        remake = getattr(summoner, f"game{game}Remake", False)
        win = getattr(summoner, f"game{game}Win", None)
        if remake:
            results.append("remake")
        elif win is True:
            results.append("win")
        elif win is False:
            results.append("loss")
        else:
            results.append("empty")
    return results


async def build_leaderboard_payload_async(json_data, guild=None, include_secondaries=False, force_refresh=False):
    ensure_admin_state(json_data)
    rebuild_discord_links_from_summoners(json_data)
    summoners = cached_leaderboard_summoners(json_data)
    summoners_map = json_data.get("summoners") or {}

    entries = []
    visible_position = 0
    for summoner in summoners:
        secondary = is_secondary_summoner(json_data, summoner)
        if not include_secondaries and secondary:
            continue
        visible_position += 1
        summoner_data = summoners_map.get(summoner.fullName, {})
        discord_uid = summoner_data.get("discordUserId")
        fallback_name = summoner_data.get("discordDisplayName") or summoner.name
        avatar_url, live_name = await _resolve_member_avatar_and_name(
            guild,
            discord_uid,
            fallback_name=fallback_name,
            force_refresh=force_refresh,
        )
        display_name = summoner.name if include_secondaries else (live_name or summoner.name)
        safe_game_name = quote(summoner.name, safe="")
        safe_tag = quote(summoner.tagline, safe="")
        entries.append({
            "position": visible_position if not include_secondaries else summoner.leaderboardPosition,
            "fullName": summoner.fullName,
            "name": summoner.name,
            "tagline": summoner.tagline,
            "displayName": display_name,
            "discordUserId": str(discord_uid) if discord_uid else None,
            "avatarUrl": avatar_url,
            "tier": summoner.tier,
            "rank": summoner.rank,
            "tierLabel": Rank.formatTierRank(summoner.tier, summoner.rank),
            "leaguePoints": summoner.leaguePoints,
            "score": summoner.score,
            "isSecondary": secondary,
            "inSoloQueue": is_summoner_in_solo_queue(json_data, summoner),
            "last5": _serialize_last_five(summoner),
            "dpmUrl": f"https://dpm.lol/{safe_game_name}-{safe_tag}",
        })

    return {
        "includeSecondaries": bool(include_secondaries),
        "totalCount": len(entries),
        "updatedAt": json_data.get("leaderboardLastUpdateAt") or json_data.get("lastUpdated"),
        "entries": entries,
    }


async def handle_get_leaderboard(request):
    _session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response
    include_secondaries = request.query.get("includeSecondaries", "false").lower() in ("1", "true", "yes")
    force_refresh = request.query.get("refresh", "false").lower() in ("1", "true", "yes")
    json_data = ensure_admin_state(load_json_data())
    payload = await build_leaderboard_payload_async(
        json_data,
        guild=guild,
        include_secondaries=include_secondaries,
        force_refresh=force_refresh,
    )
    return web.json_response(payload)


def _summarize_recent_games(games):
    cached = [g for g in games if g.get("cached")]
    if not cached:
        return {
            "gamesCount": 0,
            "wins": 0,
            "losses": 0,
            "remakes": 0,
            "kills": 0,
            "deaths": 0,
            "assists": 0,
            "kdaRatio": None,
            "avgDamage": None,
            "avgKillParticipation": None,
            "avgCs": None,
            "avgVision": None,
        }
    wins = len([g for g in cached if g.get("win") and not g.get("remake")])
    losses = len([g for g in cached if g.get("win") is False and not g.get("remake")])
    remakes = len([g for g in cached if g.get("remake")])
    kills = sum(g.get("kills", 0) for g in cached)
    deaths = sum(g.get("deaths", 0) for g in cached)
    assists = sum(g.get("assists", 0) for g in cached)
    damages = [g["damage"] for g in cached if g.get("damage") is not None]
    kps = [g["killParticipation"] for g in cached if g.get("killParticipation") is not None]
    cs_vals = [g["cs"] for g in cached if g.get("cs") is not None]
    vision_vals = [g["vision"] for g in cached if g.get("vision") is not None]
    return {
        "gamesCount": len(cached),
        "wins": wins,
        "losses": losses,
        "remakes": remakes,
        "kills": kills,
        "deaths": deaths,
        "assists": assists,
        "kdaRatio": round((kills + assists) / max(1, deaths), 2),
        "avgDamage": round(sum(damages) / len(damages)) if damages else None,
        "avgKillParticipation": round((sum(kps) / len(kps)) * 100) if kps else None,
        "avgCs": round(sum(cs_vals) / len(cs_vals), 1) if cs_vals else None,
        "avgVision": round(sum(vision_vals) / len(vision_vals), 1) if vision_vals else None,
    }


async def build_player_detail_payload_async(json_data, full_name, guild=None):
    ensure_admin_state(json_data)
    rebuild_discord_links_from_summoners(json_data)
    summoners_map = json_data.get("summoners") or {}
    summoner_data = summoners_map.get(full_name)
    if not isinstance(summoner_data, dict):
        return None

    name, tagline = full_name.split("#", 1) if "#" in full_name else (full_name, "")
    discord_uid = summoner_data.get("discordUserId")
    fallback_name = summoner_data.get("discordDisplayName") or name
    avatar_url, live_name = await _resolve_member_avatar_and_name(guild, discord_uid, fallback_name=fallback_name)

    games = cached_recent_games(json_data, full_name, limit=5)
    summary = _summarize_recent_games(games)

    linked_accounts = []
    if discord_uid:
        uid_str = str(discord_uid)
        for other_full_name, other_data in summoners_map.items():
            if other_full_name == full_name or not isinstance(other_data, dict):
                continue
            if str(other_data.get("discordUserId") or "") != uid_str:
                continue
            o_tier = other_data.get("tier")
            o_rank = other_data.get("rank")
            linked_accounts.append({
                "fullName": other_full_name,
                "tier": o_tier,
                "rank": o_rank,
                "tierLabel": Rank.formatTierRank(o_tier, o_rank) if (o_tier and o_rank) else "Unranked",
                "leaguePoints": other_data.get("leaguePoints", 0),
                "score": other_data.get("score", 0),
                "isPrimary": other_data.get("discordPrimary") is not False,
            })
        linked_accounts.sort(key=lambda item: (-int(item["isPrimary"]), -(item["score"] or 0)))

    tier = summoner_data.get("tier")
    rank = summoner_data.get("rank")
    role_pref = None
    if discord_uid:
        pref = discord_role_preferences(json_data, str(discord_uid))
        norm = normalize_matchmaking_role(pref.get("playerRole"))
        role_pref = role_label(norm, json_data) if norm else None

    safe_game_name = quote(name, safe="")
    safe_tag = quote(tagline, safe="")
    from types import SimpleNamespace
    summoner_ns = SimpleNamespace(fullName=full_name, name=name, tagline=tagline, puuid=summoner_data.get("puuid"))

    return {
        "fullName": full_name,
        "name": name,
        "tagline": tagline,
        "displayName": live_name or name,
        "discordUserId": str(discord_uid) if discord_uid else None,
        "avatarUrl": avatar_url,
        "position": summoner_data.get("leaderboardPosition"),
        "tier": tier,
        "rank": rank,
        "tierLabel": Rank.formatTierRank(tier, rank) if (tier and rank) else "Unranked",
        "leaguePoints": summoner_data.get("leaguePoints", 0),
        "score": summoner_data.get("score", 0),
        "isSecondary": bool(discord_uid and summoner_data.get("discordPrimary") is False),
        "inSoloQueue": is_summoner_in_solo_queue(json_data, summoner_ns),
        "rolePreference": role_pref,
        "dpmUrl": f"https://dpm.lol/{safe_game_name}-{safe_tag}",
        "recentGames": games,
        "summary": summary,
        "linkedAccounts": linked_accounts,
    }


async def handle_get_leaderboard_player(request):
    _session, guild, error_response = _authenticate_request(request)
    if error_response:
        return error_response
    full_name = str(request.query.get("fullName") or "").strip()
    if not full_name:
        return web.json_response({"error": "missing_full_name"}, status=400)
    json_data = ensure_admin_state(load_json_data())
    payload = await build_player_detail_payload_async(json_data, full_name, guild=guild)
    if payload is None:
        return web.json_response({"error": "player_not_found"}, status=404)
    return web.json_response(payload)


@web.middleware
async def no_cache_middleware(request, handler):
    response = await handler(request)
    path = request.path
    if path == "/" or (path.startswith("/static/") and path.endswith((".html", ".js", ".mjs", ".css"))):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


def create_activity_app():
    app = web.Application(middlewares=[no_cache_middleware])
    app.router.add_get("/", handle_index)
    app.router.add_get("/api/config", handle_config)
    app.router.add_post("/api/token", handle_token)
    app.router.add_get("/api/leaderboard", handle_get_leaderboard)
    app.router.add_get("/api/leaderboard/player", handle_get_leaderboard_player)
    app.router.add_get("/api/draft", handle_get_draft)
    app.router.add_post("/api/draft/pick", handle_pick_draft)
    app.router.add_get("/api/draft/stream", handle_draft_stream)
    app.router.add_post("/api/queue/join", handle_queue_join)
    app.router.add_post("/api/queue/leave", handle_queue_leave)
    app.router.add_post("/api/queue/add-voice", handle_add_voice_channel)
    app.router.add_post("/api/settings/role", handle_update_role)
    app.router.add_post("/api/settings", handle_update_settings)
    app.router.add_post("/api/match/start", handle_start_match)
    if ACTIVITY_DIR.exists():
        app.router.add_static("/static", ACTIVITY_DIR, show_index=False)
    if RANKS_DIR.exists():
        app.router.add_static("/assets/ranks", RANKS_DIR, show_index=False)
    return app


async def start_activity_server():
    global _runner, _site
    if not activity_enabled() or _runner is not None:
        return None
    app = create_activity_app()
    _runner = web.AppRunner(app)
    await _runner.setup()
    _site = web.TCPSite(_runner, activity_host(), activity_port())
    await _site.start()
    print(f"Discord Activity server listening on http://{activity_host()}:{activity_port()}")
    return _runner


async def stop_activity_server():
    global _runner, _site
    for sub in list(_sse_subscribers):
        response = sub[0]
        try:
            await response.write_eof()
        except Exception:
            pass
    _sse_subscribers.clear()
    if _runner is not None:
        await _runner.cleanup()
        _runner = None
        _site = None
