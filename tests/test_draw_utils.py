from PIL import Image, ImageDraw, ImageFont

from utils import drawUtils
from utils.commonUtils import assetPath


def _font(size=20):
    return ImageFont.truetype(assetPath("ARIAL.TTF"), size)


def test_format_and_text_helpers():
    assert drawUtils.formatTime(125) == "2m 5s"
    assert drawUtils.formatTime(60) == "1m 0s"
    assert drawUtils.formatDamage(None) == "-"
    assert drawUtils.formatDamage(12345) == "12,345"

    canvas = Image.new("RGBA", (400, 200), (0, 0, 0, 255))
    draw = ImageDraw.Draw(canvas)
    font = _font(18)

    width = drawUtils.textWidth(draw, "Hello", font)
    assert width > 0
    assert drawUtils.truncateText(draw, "Hi", font, 500) == "Hi"
    truncated = drawUtils.truncateText(draw, "A very very very long text value", font, 60)
    assert truncated.endswith("...")

    drawUtils.drawLabel(draw, "label", 10, 10, font)
    drawUtils.drawPill(draw, (10, 40, 120, 80), fill=(30, 30, 30), outline=(90, 90, 90))
    drawUtils.drawLineChart(draw, [(10, 100)], (255, 0, 0))
    drawUtils.drawLineChart(draw, [(10, 100), (50, 80), (90, 110)], (0, 255, 0))
    drawUtils.drawTextCentered(canvas, "Center", 200, 100, font)
    drawUtils.drawSegmentedTextCentered(canvas, [("A", (255, 0, 0)), ("B", (0, 255, 0))], 200, 140, font)


def test_draw_champion_placeholder_and_local_icon():
    canvas = Image.new("RGBA", (300, 200), (0, 0, 0, 255))
    drawUtils.drawChampionPlaceholder(canvas, 10, 10, 64)
    drawUtils.drawChampionImage(canvas, 10, 10, None, True, False, False, size=64)
    # Ashe.png exists locally in src/Imgs/Champ icons/
    drawUtils.drawChampionImage(canvas, 100, 10, "Ashe", True, False, True, size=64)
    drawUtils.drawChampionImage(canvas, 180, 10, "Ashe", False, False, False, size=64)
    drawUtils.drawChampionImage(canvas, 10, 100, "Ashe", False, True, False, size=64)


def test_timeline_gold_series_and_generate_gold_graph():
    empty_match = {"info": {"participants": []}}
    empty_timeline = {"info": {"frames": []}}
    assert drawUtils.generateGoldGraphImage(empty_match, empty_timeline) is None

    match_data = {
        "info": {
            "gameDuration": 1200,
            "participants": [
                {"participantId": 1, "teamId": 100, "championName": "Ashe", "riotIdGameName": "BlueADC"},
                {"participantId": 2, "teamId": 200, "championName": "Syndicate", "riotIdGameName": "RedMid"},
            ],
        }
    }
    timeline_data = {
        "info": {
            "frames": [
                {"timestamp": 0, "participantFrames": {"1": {"totalGold": 500}, "2": {"totalGold": 500}}},
                {"timestamp": 600000, "participantFrames": {"1": {"totalGold": 4500}, "2": {"totalGold": 4200}}},
                {"timestamp": 1200000, "participantFrames": {"1": {"totalGold": 9800}, "2": {"totalGold": 8900}}},
            ]
        }
    }
    participants, series = drawUtils.timelineGoldSeries(match_data, timeline_data)
    assert len(participants) == 2
    assert len(series[1]) == 3

    buf = drawUtils.generateGoldGraphImage(match_data, timeline_data)
    assert buf is not None
    assert len(buf.getvalue()) > 0


def test_draw_file_and_url_image(monkeypatch, tmp_path):
    from io import BytesIO

    src_img = Image.new("RGBA", (80, 80), (100, 150, 200, 255))
    file_path = tmp_path / "icon.png"
    src_img.save(file_path, format="PNG")

    png_bytes = BytesIO()
    src_img.save(png_bytes, format="PNG")

    class BytesResponse:
        content = png_bytes.getvalue()

        def raise_for_status(self):
            pass

    monkeypatch.setattr(drawUtils.requests, "get", lambda url, *a, **k: BytesResponse())

    canvas = Image.new("RGBA", (300, 200), (0, 0, 0, 255))
    drawUtils.drawFileImage(canvas, str(file_path), 10, 10, w=40, opacity=0.5, cropTop=0.1, cropBottom=0.1)
    drawUtils.drawURLImage(canvas, "https://example.com/icon.png", 80, 10, w=40, opacity=0.8, cropTop=0.1, cropBottom=0.1, makeRound=True)


def test_recent_losses_and_generate_image(monkeypatch, tmp_path, make_summoner):
    primary = make_summoner("Primary#EUW", player_id="1", primary=True, position=1, tier="GOLD", rank="I", lp=50)
    primary.wins = 20
    primary.losses = 10
    primary.hotStreak = True
    primary.hasCrown = True
    primary.deltaScore = 25
    primary.deltaDailyScore = 25
    primary.deltaLeaderboardPosition = 1
    primary.deltaDailyLeaderboardPosition = 1
    primary.game1Champion = "Ashe"
    primary.game1Win = True
    primary.game1Mvp = True
    primary.game1Remake = False
    primary.game1Kills = 10
    primary.game1Deaths = 2
    primary.game1Assists = 8
    primary.game1DamageDealtToChampions = 24000

    cold = make_summoner("Cold#EUW", player_id="2", primary=True, position=2, tier="SILVER", rank="II", lp=10)
    cold.wins = 5
    cold.losses = 15
    cold.hotStreak = False
    cold.hasCrown = False
    cold.deltaScore = -18
    cold.deltaDailyScore = -18
    cold.deltaLeaderboardPosition = -1
    cold.deltaDailyLeaderboardPosition = -1
    cold.game1Win = False
    cold.game1Remake = False
    cold.game2Win = None
    cold.game2Remake = True
    cold.game3Win = False
    cold.game3Remake = False
    cold.game4Win = False
    cold.game4Remake = False
    assert drawUtils.recentLosses(cold) == 3

    secondary = make_summoner("Alt#EUW", player_id="1", primary=False, position=3, tier="BRONZE", rank="I", lp=0)
    secondary.wins = 1
    secondary.losses = 1
    secondary.hotStreak = False
    secondary.hasCrown = False
    secondary.deltaScore = 0
    secondary.deltaDailyScore = 0
    secondary.deltaGamesPlayed = 1
    secondary.deltaDailyGamesPlayed = 1

    monkeypatch.setattr(drawUtils, "outputPath", lambda filename: str(tmp_path / filename))
    monkeypatch.setattr(
        drawUtils,
        "openJsonFile",
        lambda path: {
            "summoners": {
                "Primary#EUW": {"discordUserId": "1", "discordPrimary": True},
                "Cold#EUW": {"discordUserId": "2", "discordPrimary": True},
                "Alt#EUW": {"discordUserId": "1", "discordPrimary": False},
            }
        },
    )

    # Normal image includes all summoners
    drawUtils.generateImage([primary, cold, secondary], daily=False)
    normal_file = tmp_path / "Rank list.png"
    assert normal_file.exists() and normal_file.stat().st_size > 0

    # Daily image filters out secondary account and produces a shorter image
    drawUtils.generateImage([primary, cold, secondary], daily=True)
    daily_file = tmp_path / "Daily Rank list.png"
    assert daily_file.exists() and daily_file.stat().st_size > 0
    with Image.open(normal_file) as im_normal, Image.open(daily_file) as im_daily:
        assert im_daily.height < im_normal.height


