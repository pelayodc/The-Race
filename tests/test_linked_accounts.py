from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import linked_accounts


def test_normalize_find_and_parse_user_id():
    assert linked_accounts.normalize_tagline(" #EUW ") == "EUW"
    assert linked_accounts.parse_discord_user_id("<@!123456>") == "123456"
    assert linked_accounts.parse_discord_user_id("<@999>") == "999"
    assert linked_accounts.parse_discord_user_id("not-an-id") is None

    data = {"summoners": {"Alpha#EUW": {}, "Beta#NA1": {}}}
    assert linked_accounts.find_summoner_key(data, "alpha", "#euw") == "Alpha#EUW"
    assert linked_accounts.find_summoner_key(data, "Missing", "EUW") is None


@pytest.mark.asyncio
async def test_discord_user_from_text(monkeypatch):
    member = SimpleNamespace(id=123, display_name="Alpha")
    monkeypatch.setattr(linked_accounts, "get_guild_member", AsyncMock(return_value=member))

    assert await linked_accounts.discord_user_from_text(SimpleNamespace(), "invalid") is None
    assert await linked_accounts.discord_user_from_text(SimpleNamespace(), "<@!123>") is member


def test_link_primary_and_unlink_lifecycle():
    user1 = SimpleNamespace(id=1, display_name="UserOne")
    user2 = SimpleNamespace(id=2, display_name="UserTwo")
    data = {
        "botLanguage": "en",
        "summoners": {
            "Main#EUW": {"puuid": "p1", "platform": "EUW1", "region": "EUROPE", "score": 500},
            "Alt#EUW": {"puuid": "p2", "platform": "EUW1", "region": "EUROPE", "score": 400},
        },
        "discordLinkRequests": [],
    }

    ok, _ = linked_accounts.link_summoner_to_discord(data, user1, "Missing#EUW")
    assert ok is False

    ok, _ = linked_accounts.link_summoner_to_discord(data, user1, "Main#EUW", primary=True)
    assert ok is True
    assert linked_accounts.primary_summoner_for_user(data, "1") == "Main#EUW"

    # Conflict with another user
    ok, _ = linked_accounts.link_summoner_to_discord(data, user2, "Main#EUW", primary=True)
    assert ok is False

    # Link secondary account
    ok, _ = linked_accounts.link_summoner_to_discord(data, user1, "Alt#EUW", primary=False)
    assert ok is True
    assert linked_accounts.linked_summoners_for_user(data, "1") == ["Main#EUW", "Alt#EUW"]
    assert linked_accounts.primary_summoner_for_user(data, "1") == "Main#EUW"

    # Switch primary
    ok, _ = linked_accounts.set_primary_summoner_for_user(data, user1, "Alt#EUW")
    assert ok is True
    assert linked_accounts.primary_summoner_for_user(data, "1") == "Alt#EUW"

    # Switch primary for non-linked summoner fails
    ok, _ = linked_accounts.set_primary_summoner_for_user(data, user2, "Alt#EUW")
    assert ok is False

    # Queue data returns primary summoner details
    queue_data = linked_accounts.primary_summoner_queue_data(data, "1")
    assert queue_data["summonerFullName"] == "Alt#EUW"
    assert queue_data["score"] == 400
    assert linked_accounts.primary_summoner_queue_data(data, "999") == {}

    # Summary includes user link
    summary = linked_accounts.format_linked_accounts_summary(data)
    assert "Alt#EUW" in summary

    # Unlink primary promotes remaining account
    ok, _ = linked_accounts.unlink_summoner_from_discord(data, "Alt#EUW")
    assert ok is True
    assert linked_accounts.primary_summoner_for_user(data, "1") == "Main#EUW"

    # Unlinking unlinked or missing fails
    assert linked_accounts.unlink_summoner_from_discord(data, "Alt#EUW")[0] is False
    assert linked_accounts.unlink_summoner_from_discord(data, "Missing#EUW")[0] is False

    # Unlink last account clears discordLinks entry
    assert linked_accounts.unlink_summoner_from_discord(data, "Main#EUW")[0] is True
    assert data["discordLinks"] == {}
    assert linked_accounts.format_linked_accounts_summary(data)


def test_discord_link_requests_create_refresh_conflict_and_approve():
    user1 = SimpleNamespace(id=10, display_name="ReqUser")
    user2 = SimpleNamespace(id=20, display_name="OtherUser")
    data = {
        "botLanguage": "en",
        "summoners": {
            "Target#EUW": {},
            "Taken#EUW": {"discordUserId": "99", "discordPrimary": True},
        },
        "discordLinkRequests": ["invalid", {"discordUserId": "5", "summonerFullName": "Gone#EUW"}],
    }

    assert linked_accounts.request_discord_link(data, user1, "Missing#EUW")[0] is False
    assert linked_accounts.request_discord_link(data, user1, "Taken#EUW")[0] is False

    ok, _ = linked_accounts.request_discord_link(data, user1, "Target#EUW")
    assert ok is True
    active_requests = linked_accounts.discord_link_requests(data)
    assert len(active_requests) == 1
    req_id = active_requests[0]["id"]
    assert linked_accounts.find_discord_link_request(data, req_id) is not None

    # Repeating own active request is rejected while pending
    assert linked_accounts.request_discord_link(data, user1, "Target#EUW")[0] is False
    # Another user requesting same summoner is now allowed (multi-claim)
    assert linked_accounts.request_discord_link(data, user2, "Target#EUW")[0] is True

    # Approve missing request fails
    assert linked_accounts.approve_discord_link_request(data, "missing", user1)[0] is False

    # Approve valid request links account and clears request
    ok, _ = linked_accounts.approve_discord_link_request(data, req_id, user1)
    assert ok is True
    assert linked_accounts.primary_summoner_for_user(data, "10") == "Target#EUW"
    assert linked_accounts.discord_link_requests(data) == []


def test_rebuild_discord_links_assigns_fallback_primary():
    data = {
        "summoners": {
            "First#EUW": {"discordUserId": "5", "discordDisplayName": "Five", "discordPrimary": False},
            "Second#EUW": {"discordUserId": "5", "discordDisplayName": "Five", "discordPrimary": False},
        }
    }
    linked_accounts.rebuild_discord_links_from_summoners(data)
    assert data["discordLinks"]["5"]["primarySummoner"] == "First#EUW"
    assert data["summoners"]["First#EUW"]["discordPrimary"] is True


@pytest.mark.asyncio
async def test_format_requests_summary_and_modal_callbacks(monkeypatch):
    from state import utc_now_iso

    store = {
        "botLanguage": "en",
        "summoners": {"Target#EUW": {}},
        "discordLinkRequests": [],
    }
    monkeypatch.setattr(linked_accounts, "load_json_data", lambda: store)
    monkeypatch.setattr(linked_accounts, "writeToJsonFile", lambda path, data: store.update(data))
    monkeypatch.setattr(linked_accounts, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(linked_accounts, "refresh_configured_admin_message", AsyncMock())
    monkeypatch.setattr(linked_accounts, "require_admin_interaction", AsyncMock(return_value=True))
    monkeypatch.setattr(linked_accounts, "send_ephemeral_followup", AsyncMock())
    monkeypatch.setattr(linked_accounts, "send_ephemeral_response", AsyncMock())

    assert linked_accounts.format_discord_link_requests_summary(store)
    store["discordLinkRequests"] = [
        {"id": "1:target#euw", "discordUserId": "1", "discordDisplayName": "Alice", "summonerFullName": "Target#EUW", "requestedAt": utc_now_iso()}
    ]
    assert "Target#EUW" in linked_accounts.format_discord_link_requests_summary(store)

    member = SimpleNamespace(id=1, display_name="Alice")
    monkeypatch.setattr(linked_accounts, "discord_user_from_text", AsyncMock(return_value=member))

    def make_modal_inter(values):
        return SimpleNamespace(
            guild=SimpleNamespace(),
            author=SimpleNamespace(id=99, display_name="Admin"),
            text_values=values,
            response=SimpleNamespace(defer=AsyncMock()),
        )

    await linked_accounts.LinkAccountModal(store).callback(
        make_modal_inter({"discord_user": "1", "name": "Target", "tagline": "EUW", "primary": "yes"})
    )
    assert store["summoners"]["Target#EUW"]["discordUserId"] == "1"

    await linked_accounts.SetPrimaryAccountModal(store).callback(
        make_modal_inter({"discord_user": "1", "name": "Target", "tagline": "EUW"})
    )

    await linked_accounts.UnlinkAccountModal(store).callback(
        make_modal_inter({"name": "Target", "tagline": "EUW"})
    )
    assert "discordUserId" not in store["summoners"]["Target#EUW"]

