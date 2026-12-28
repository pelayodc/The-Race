from types import SimpleNamespace

import pytest

import i18n
from i18n import supported_language, validate_locale_keys
import state


def test_locale_keys_match_across_all_languages():
    assert i18n.validate_locale_keys() == {}


def test_locale_files_have_matching_keys(no_database):
    assert supported_language("en") is True
    assert supported_language("es") is True
    assert validate_locale_keys() == {}


def test_format_patch_notes_message_is_localized(no_database):
    from discord_helpers import format_patch_notes_message

    es = {"botLanguage": "es"}
    en = {"botLanguage": "en"}

    msg_tomorrow = format_patch_notes_message(es, "26.10", -1, 15, "https://example.com/patch")
    assert msg_tomorrow == "Parche 26.10\nmañana\n\nhttps://example.com/patch"

    msg_today = format_patch_notes_message(es, "26.10", 0, 14, "https://example.com/patch")
    assert msg_today == "Parche 26.10\nhoy\n\nhttps://example.com/patch"

    msg_past = format_patch_notes_message(es, "26.10", 3, 11, "https://example.com/patch")
    assert msg_past == "Parche 26.10\nhace 3 días\npróximo parche en: 11 días\nhttps://example.com/patch"

    msg_en = format_patch_notes_message(en, "26.10", -1, 15, "https://example.com/patch")
    assert msg_en == "Patch 26.10\ntomorrow\n\nhttps://example.com/patch"


def test_ensure_admin_state_normalizes_defaults_and_invalid_values():
    data = {
        "botLanguage": "xx",
        "matchmakingOddPlayersPolicy": "bad",
        "matchmakingTeamMode": "bad",
        "matchmakingTeamModeForced": "bad",
        "matchmakingRoleSource": "bad",
        "matchmakingRoleMode": "bad",
        "discordRolePreferences": "not-a-dict",
    }

    state.ensure_admin_state(data)

    assert data["botLanguage"] == "en"
    assert data["matchmakingOddPlayersPolicy"] == "allow_uneven"
    assert data["matchmakingTeamMode"] == "random"
    assert data["matchmakingTeamModeForced"] is None
    assert data["matchmakingRoleSource"] == "history"
    assert data["matchmakingRoleMode"] == "off"
    assert data["discordRolePreferences"] == {}
    assert data["soloQueueSubscriptions"] == {}
    assert data["soloQueueStatus"] == {}
    assert data["soloQueuePendingFinish"] == {}


def test_channel_id_helpers_and_fallbacks():
    data = {
        "leaderboardChannelId": "111",
        "matchmakingChannelId": "invalid",
        "adminChannelId": None,
    }
    assert state.leaderboard_channel_id(data) == 111
    assert state.matchmaking_channel_id(data) == state.discordChannel
    assert state.admin_channel_id(data) == state.discordChannel


def test_can_configure_channels_and_missing_permissions(monkeypatch):
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    admin_inter = SimpleNamespace(guild=SimpleNamespace(id=1), author=SimpleNamespace(guild_permissions=SimpleNamespace(manage_guild=True)))
    user_inter = SimpleNamespace(guild=SimpleNamespace(id=1), author=SimpleNamespace(guild_permissions=SimpleNamespace(manage_guild=False)))
    no_perm_inter = SimpleNamespace(guild=SimpleNamespace(id=1), author=SimpleNamespace())

    assert state.can_configure_channels(admin_inter) is True
    assert state.can_configure_channels(user_inter) is False
    assert state.can_configure_channels(no_perm_inter) is False

    class FakeChannel:
        def __init__(self, perms):
            self._perms = perms

        def permissions_for(self, member):
            return self._perms

    perms = SimpleNamespace(
        view_channel=True,
        send_messages=False,
        embed_links=True,
        read_message_history=False,
    )
    assert state.missing_bot_channel_permissions(FakeChannel(perms), None) == ["bot member lookup"]
    assert state.missing_bot_channel_permissions(FakeChannel(perms), object()) == [
        "Send Messages",
        "Read Message History",
    ]


def test_matchmaking_effective_settings_and_labels():
    data = {"botLanguage": "en"}
    assert state.leaderboard_chat_commands_enabled(data) is False
    data["leaderboardChatCommandsEnabled"] = True
    assert state.leaderboard_chat_commands_enabled(data) is True

    assert state.effective_matchmaking_separate_channels(data) is False
    data["matchmakingSeparateChannels"] = True
    assert state.effective_matchmaking_separate_channels(data) is True
    data["matchmakingSeparateChannelsForced"] = False
    assert state.effective_matchmaking_separate_channels(data) is False

    assert state.forced_mode_text({"botLanguage": "en", "matchmakingSeparateChannelsForced": True})
    assert state.forced_mode_text({"botLanguage": "en", "matchmakingSeparateChannelsForced": False})
    assert state.forced_mode_text({"botLanguage": "en", "matchmakingSeparateChannelsForced": None})

    data["matchmakingTeamMode"] = "captains"
    assert state.effective_matchmaking_team_mode(data) == "captains"
    data["matchmakingTeamModeForced"] = "balanced_rank"
    assert state.effective_matchmaking_team_mode(data) == "balanced_rank"
    assert state.team_mode_lock_text(data)
    data["matchmakingTeamModeForced"] = None
    assert state.team_mode_lock_text(data)

    assert state.team_mode_label("random", data)
    assert state.team_mode_label("unknown", data) == "Random"
    assert state.odd_players_policy_label("require_even", data)
    assert state.odd_players_policy_label("unknown", data) == "Allow uneven teams"
    assert state.effective_odd_players_policy({"matchmakingOddPlayersPolicy": "require_even"}) == "require_even"
    assert state.effective_odd_players_policy({"matchmakingOddPlayersPolicy": "invalid"}) == "allow_uneven"
    assert state.voice_mode_label(True, data) != state.voice_mode_label(False, data)
    assert state.role_label("mid", data)
    assert state.role_label("unknown", data) == "Fill"
    assert state.role_source_label("player", data)
    assert state.role_source_label("unknown", data) == "Cached history"
    assert state.role_mode_label("inverse", data)
    assert state.role_mode_label("unknown", data) == "Off"
    assert state.effective_matchmaking_role_source({"matchmakingRoleSource": "admin"}) == "admin"
    assert state.effective_matchmaking_role_source({"matchmakingRoleSource": "bad"}) == "history"
    assert state.effective_matchmaking_role_mode({"matchmakingRoleMode": "preferred"}) == "preferred"
    assert state.effective_matchmaking_role_mode({"matchmakingRoleMode": "bad"}) == "off"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("UTILITY", "support"),
        ("support", "support"),
        ("BOTTOM", "adc"),
        ("bot", "adc"),
        ("adc", "adc"),
        ("MIDDLE", "mid"),
        ("mid", "mid"),
        ("JUNGLE", "jungle"),
        (" Top ", "top"),
        ("fill", None),
        ("unknown", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_matchmaking_role(raw, expected):
    assert state.normalize_matchmaking_role(raw) == expected


def test_i18n_helpers_and_fallbacks(monkeypatch):
    langs = i18n.available_languages()
    assert "en" in langs and "es" in langs
    langs["xx"] = "Fake"
    assert "xx" not in i18n.available_languages()

    assert i18n.language_label("es") == "Español"
    assert i18n.language_label("nonexistent") == "English"
    assert i18n.current_language({"botLanguage": "fr"}) == "fr"
    assert i18n.current_language({"botLanguage": "invalid"}) == "en"

    assert i18n.t({"botLanguage": "en"}, "nonexistent.key") == "nonexistent.key"

    monkeypatch.setattr(
        i18n,
        "translations",
        lambda: {
            "en": {"greeting": "Hello {name}", "only_en": "Fallback"},
            "es": {"greeting": "Hola {name}"},
        },
    )
    assert i18n.t({"botLanguage": "es"}, "only_en") == "Fallback"
    assert i18n.t({"botLanguage": "es"}, "greeting") == "Hola {name}"
    assert i18n.t({"botLanguage": "es"}, "greeting", name="World") == "Hola World"
