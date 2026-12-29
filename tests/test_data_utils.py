import time
from types import SimpleNamespace

import pytest

from conftest import FakeResponse
from utils import dataUtils


def test_riot_backoff_and_record_error(monkeypatch):
    writes = []
    events = []
    monkeypatch.setattr(dataUtils, "openJsonFile", lambda path: {})
    monkeypatch.setattr(dataUtils, "writeToJsonFile", lambda path, data: writes.append(data))
    monkeypatch.setattr(dataUtils, "log_event", lambda *args, **kwargs: events.append((args, kwargs)))

    dataUtils.riotBackoffUntil = 0
    assert dataUtils.riotBackoffRemaining() == 0
    assert dataUtils.riotBackoffTimestamp() == 0

    dataUtils.record_riot_error("rank", "rate limited", {"statusCode": 429})
    assert writes and writes[0]["lastRiotError"]["context"] == "rank"
    assert events and events[0][0][0] == "riot_api_error"


def test_riot_get_and_riot_get_status(monkeypatch):
    monkeypatch.setattr(dataUtils, "record_riot_error", lambda *a, **k: None)
    dataUtils.riotBackoffUntil = 0

    # Active backoff skips request
    dataUtils.riotBackoffUntil = time.time() + 30
    ok, data, retry = dataUtils.riot_get("https://example.com", "test")
    assert ok is False and data is None and retry > 0
    ok, data, retry, status = dataUtils.riot_get_status("https://example.com", "test")
    assert ok is False and status is None and retry > 0
    dataUtils.riotBackoffUntil = 0

    # Success 200
    monkeypatch.setattr(dataUtils.requests, "get", lambda url, *a, **k: FakeResponse(200, {"ok": True}))
    assert dataUtils.riot_get("https://example.com", "ok") == (True, {"ok": True}, None)
    assert dataUtils.riot_get_status("https://example.com", "ok") == (True, {"ok": True}, None, 200)

    # Allowed status 404
    monkeypatch.setattr(dataUtils.requests, "get", lambda url, *a, **k: FakeResponse(404, {}))
    assert dataUtils.riot_get_status("https://example.com", "active", allowed_statuses=[404]) == (True, None, None, 404)

    # Non-200 error
    assert dataUtils.riot_get("https://example.com", "err") == (False, None, None)
    assert dataUtils.riot_get_status("https://example.com", "err") == (False, None, None, 404)

    # 429 sets backoff
    monkeypatch.setattr(dataUtils.requests, "get", lambda url, *a, **k: FakeResponse(429, {}, headers={"Retry-After": "12"}))
    ok, _, retry = dataUtils.riot_get("https://example.com", "rate")
    assert ok is False and retry == 12
    assert dataUtils.riotBackoffRemaining() > 0

    dataUtils.riotBackoffUntil = 0
    ok, _, retry, status = dataUtils.riot_get_status("https://example.com", "rate")
    assert ok is False and retry == 12 and status == 429
    dataUtils.riotBackoffUntil = 0

    # Invalid JSON response
    class BadJsonResponse(FakeResponse):
        def json(self):
            raise ValueError("bad json")

    monkeypatch.setattr(dataUtils.requests, "get", lambda url, *a, **k: BadJsonResponse(200))
    assert dataUtils.riot_get("https://example.com", "bad") == (False, None, None)
    assert dataUtils.riot_get_status("https://example.com", "bad") == (False, None, None, 200)


def test_zscore_high_elo_match_and_number_of_summoners(monkeypatch):
    assert dataUtils.calculateZScore(10, 1.5, None, 2) == 0
    assert dataUtils.calculateZScore(10, 1.5, 5, 0) == 0
    assert dataUtils.calculateZScore(10, 1.5, 6, 2) == pytest.approx(3.0)

    s = SimpleNamespace(puuid="p1", id="id1")
    assert dataUtils.highEloPlayerMatchesSummoner({"puuid": "p1"}, s) is True
    assert dataUtils.highEloPlayerMatchesSummoner({"summonerId": "id1"}, s) is True
    assert dataUtils.highEloPlayerMatchesSummoner({"puuid": "other"}, s) is False

    monkeypatch.setattr(dataUtils, "openJsonFile", lambda path: {"summoners": {"A": {}, "B": {}}})
    assert dataUtils.numberOfSummoners(3) == 5
    monkeypatch.setattr(dataUtils, "openJsonFile", lambda path: {"summoners": None})
    assert dataUtils.numberOfSummoners(2) == 2


def test_calculate_mean_std_and_fetch_match_data_handles_name_change(monkeypatch):
    writes = []
    monkeypatch.setattr(dataUtils, "writeToJsonFile", lambda path, data: writes.append(data))

    match_id = "EUW1_1"
    p1 = {
        "puuid": "p1",
        "championName": "Ashe",
        "kills": 10,
        "deaths": 2,
        "assists": 8,
        "totalDamageDealtToChampions": 25000,
        "damageDealtToBuildings": 5000,
        "totalDamageTaken": 12000,
        "visionScore": 25,
        "win": True,
        "gameEndedInEarlySurrender": False,
        "riotIdGameName": "NewName",
        "riotIdTagline": "EUW",
        "challenges": {"killParticipation": 0.8, "kda": 9.0, "goldPerMinute": 500},
    }
    p2 = {
        "puuid": "p2",
        "championName": "Garen",
        "kills": 1,
        "deaths": 8,
        "assists": 1,
        "totalDamageDealtToChampions": 5000,
        "damageDealtToBuildings": 500,
        "totalDamageTaken": 20000,
        "visionScore": 5,
        "win": False,
        "gameEndedInEarlySurrender": False,
        "riotIdGameName": "Other",
        "riotIdTagline": "EUW",
        "challenges": {"killParticipation": 0.2, "kda": 0.25, "goldPerMinute": 250},
    }
    data = {
        "summoners": {"OldName#EUW": {"puuid": "p1"}},
        "matchData": {match_id: {"info": {"gameDuration": 1800, "participants": [p1, p2]}}},
    }
    summoner = SimpleNamespace(puuid="p1", fullName="OldName#EUW", name="OldName", tagline="EUW")

    mean, std = dataUtils.calculateMeanAndStd(data, match_id, "missingStat")
    assert mean is None and std is None

    dataUtils.fetchMatchData(0, summoner, data, match_id)

    assert summoner.game1Champion == "Ashe"
    assert summoner.game1Kills == 10
    assert summoner.game1Win is True
    assert summoner.game1Mvp is True
    assert summoner.fullName == "NewName#EUW"
    assert "NewName#EUW" in data["summoners"]
    assert "OldName#EUW" not in data["summoners"]
    assert writes


def test_update_calls_generate_image_conditionally(monkeypatch):
    generated = []
    monkeypatch.setattr(dataUtils, "fetchAllSummonerData", lambda force, daily: (["S1"], True))
    monkeypatch.setattr(dataUtils, "generateImage", lambda summoners, daily: generated.append((summoners, daily)))

    assert dataUtils.update(False, True, returnData=False, generate=True) is True
    assert generated == [(["S1"], True)]
    assert dataUtils.update(False, False, returnData=True, generate=False) == (["S1"], True)


def test_check_for_new_patch_notes(monkeypatch, tmp_path):
    class HtmlResponse:
        def __init__(self, status_code, content=b"", headers=None, url="https://www.leagueoflegends.com/en-us/news/tags/patch-notes/"):
            self.status_code = status_code
            self.content = content
            self.headers = headers or {}
            self.is_redirect = False
            self.url = url

        def iter_content(self, chunk_size=8192):
            yield self.content

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    list_html = b"""
    <html><body>
      <a href="/en-us/news/game-updates/patch-26-10-notes/">
        League of Legends Patch 26.10 Notes
        <time datetime="2026-06-01T00:00:00.000Z"></time>
      </a>
    </body></html>
    """
    article_html = b"""
    <html><body>
      <h2>Patch Highlights</h2>
      <img src="https://cmsassets.rgpub.io/patch_highlights.png" />
    </body></html>
    """

    def fake_get(url, *a, **k):
        if "tags/patch-notes" in url:
            return HtmlResponse(200, list_html, url=url)
        if "patch-26-10-notes" in url:
            return HtmlResponse(200, article_html, url=url)
        if "patch_highlights.png" in url:
            return HtmlResponse(200, b"PNGDATA", headers={"Content-Type": "image/png"}, url=url)
        return HtmlResponse(404, url=url)

    writes = []
    monkeypatch.setattr(dataUtils.requests, "get", fake_get)
    monkeypatch.setattr(dataUtils, "openJsonFile", lambda path: {"latestPatch": "26.9"})
    monkeypatch.setattr(dataUtils, "writeToJsonFile", lambda path, data: writes.append(data.copy()))
    monkeypatch.setattr(dataUtils, "assetPath", lambda *parts: str(tmp_path.joinpath(*parts)))

    is_new, version, days_ago, days_until, url, img_path = dataUtils.checkForNewPatchNotes("data.json", False)
    assert is_new is True
    assert version == "26.10"
    assert "patch-26-10-notes" in url
    assert img_path is not None and img_path.endswith("patch_image.png")
    assert writes and writes[-1]["latestPatch"] == "26.10"

    # When already up to date and not forced
    monkeypatch.setattr(dataUtils, "openJsonFile", lambda path: {"latestPatch": "26.10"})
    is_new, version, *_ = dataUtils.checkForNewPatchNotes("data.json", False)
    assert is_new is False and version == "26.10"

    # When list page fails
    monkeypatch.setattr(dataUtils.requests, "get", lambda url, *a, **k: HtmlResponse(503))
    assert dataUtils.checkForNewPatchNotes("data.json", False)[0] is False

