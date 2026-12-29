import os
import pytest

from utils.commonUtils import Rank, Summoner, assetPath, env_int, outputPath


def test_env_int_handles_missing_empty_valid_and_invalid(monkeypatch):
    monkeypatch.delenv("TEST_INT_VAR", raising=False)
    assert env_int("TEST_INT_VAR", 42) == 42

    monkeypatch.setenv("TEST_INT_VAR", "")
    assert env_int("TEST_INT_VAR", 42) == 42

    monkeypatch.setenv("TEST_INT_VAR", "123")
    assert env_int("TEST_INT_VAR", 42) == 123

    monkeypatch.setenv("TEST_INT_VAR", "not-an-int")
    with pytest.raises(RuntimeError, match="TEST_INT_VAR must be an integer"):
        env_int("TEST_INT_VAR", 42)


def test_asset_and_output_paths():
    assert assetPath("Imgs", "crown.png").endswith(os.path.join("src", "Imgs", "crown.png"))
    assert outputPath("Rank list.png").endswith("Rank list.png")
    assert "src" not in os.path.basename(os.path.dirname(outputPath("Rank list.png")))


@pytest.mark.parametrize(
    ("rank", "expected"),
    [
        (1, "#1"),
        (15, "#15"),
        ("I", "1"),
        ("II", "2"),
        ("III", "3"),
        ("IV", "4"),
        ("INVALID", None),
        (None, None),
    ],
)
def test_rank_to_number(rank, expected):
    assert Rank.rankToNumber(rank) == expected


@pytest.mark.parametrize(
    ("tier", "rank", "lp", "expected"),
    [
        ("IRON", "IV", 0, 0),
        ("IRON", "I", 50, 350),
        ("BRONZE", "IV", 0, 400),
        ("GOLD", "I", 75, 1575),
        ("DIAMOND", "I", 99, 2799),
        ("MASTER", "I", 0, 2800),
        ("MASTER", "I", 150, 2950),
        ("GRANDMASTER", "I", 250, 3050),
        ("CHALLENGER", "I", 500, 3300),
    ],
)
def test_calculate_score(tier, rank, lp, expected):
    assert Rank.calculateScore(tier, rank, lp) == expected


def test_summoner_defaults():
    summoner = Summoner()
    assert summoner.deltaScore == 0
    assert summoner.deltaDailyScore == 0
    assert summoner.deltaGamesPlayed == 0
    assert summoner.fullName is None
    assert summoner.game1Win is None
    assert summoner.game5Champion is None
