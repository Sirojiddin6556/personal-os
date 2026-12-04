"""English tutor bot integration: progress pull -> "English" habit, digest line, health."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest

from src.integrations.english import service as eng
from src.integrations.health import IntegrationState, describe
from src.integrations.telegram.daily import DayData, morning_text

NOW = datetime(2027, 1, 11, 6, 0, tzinfo=timezone.utc)

PROGRESS = {
    "chat_id": 1, "xp": 840, "rank": "🐣 Starter", "streak": 6, "best_streak": 9, "days_completed": 30,
    "words": {"total": 150, "learned": 40, "due": 12},
    "course": {"day_index": 30, "total_days": 330, "percent": 9.4, "week": 6, "end_date": "2027-12-25"},
    "achievements": ["first_day"],
}
TODAY = {
    "date": "2027-01-11", "study_day": True,
    "week": {"week": 6, "level": "A1", "title": "Мой дом и город"},
    "lesson": {"topic": "There is / there are", "words": ["flat"]},
    "tasks": {"lesson": True, "questions": {"answered": 2, "correct": 2, "total": 5}, "review": 3,
              "speaking": False, "completed": False},
}


def test_completed_dates_and_dates_to_log():
    history = [
        {"date": "2027-01-09", "completed": 1},
        {"date": "2027-01-08", "completed": 0},
        {"date": "2027-01-07", "completed": 1},
        {"date": None, "completed": 1},
    ]
    done = eng.completed_dates(history)
    assert done == {date(2027, 1, 9), date(2027, 1, 7)}
    # already logged days are not logged twice; result is sorted
    assert eng.dates_to_log(done, {date(2027, 1, 9)}) == [date(2027, 1, 7)]
    assert eng.dates_to_log(done, done) == []


def test_snapshot_and_digest_line():
    snap = eng.make_snapshot(PROGRESS, TODAY)
    assert snap["streak"] == 6 and snap["words_due"] == 12 and snap["level"] == "A1"
    assert snap["questions_answered"] == 2 and snap["questions_total"] == 5 and snap["today_completed"] is False
    monday = date(2027, 1, 11)
    assert eng.digest_line(snap, monday) == "🇬🇧 English: неделя 6 (A1) · серия 6 🔥 · слов к повторению: 12"
    assert eng.digest_line(snap, date(2027, 1, 10)) is None  # Sunday: day off
    assert eng.digest_line({"week": 0}, monday) is None  # course not started yet
    assert eng.digest_line(None, monday) is None
    # snapshot taken at connect time has no "today" part
    assert eng.digest_line(eng.make_snapshot({**PROGRESS, "streak": 0, "words": {}}, None), monday) == \
        "🇬🇧 English: неделя 6"


def test_digest_line_lands_in_morning_text():
    data = DayData(english="🇬🇧 English: неделя 6 (A1) · серия 6 🔥")
    text = morning_text(date(2027, 1, 11), data, ZoneInfo("Asia/Tashkent"))
    assert "🇬🇧 English: неделя 6 (A1) · серия 6 🔥" in text
    assert "English" not in morning_text(date(2027, 1, 11), DayData(), ZoneInfo("Asia/Tashkent"))


@pytest.mark.parametrize("raw,ok", [
    ("http://english_bot:8085/", "http://english_bot:8085"),
    (" https://bot.example.com ", "https://bot.example.com"),
])
def test_normalize_base_url(raw, ok):
    assert eng.normalize_base_url(raw) == ok


@pytest.mark.parametrize("raw", ["english_bot:8085", "ftp://x", "http://"])
def test_normalize_base_url_rejects(raw):
    with pytest.raises(eng.EnglishBotError):
        eng.normalize_base_url(raw)


def test_health_reports_errors_and_stale_sync():
    def st(error=None, synced=NOW):
        return IntegrationState("english_bot", "connected", error, {}, synced)

    assert describe([st()], None, NOW) == []
    assert describe([st(error="бот отклонил API-токен")], None, NOW) == ["• Бот английского: бот отклонил API-токен"]
    assert describe([st(synced=NOW - timedelta(hours=5))], None, NOW) == [
        "• Бот английского: прогресс не обновлялся 5 ч"
    ]


@pytest.mark.asyncio
async def test_client_sends_token_and_maps_errors(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization")
        seen["url"] = str(request.url)
        if request.headers.get("Authorization") != "Bearer good-token":
            return httpx.Response(401, text="bad token")
        return httpx.Response(200, json=PROGRESS)

    real_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(eng.httpx, "AsyncClient", fake_client)

    progress = await eng.EnglishBotClient("http://english_bot:8085/", "good-token").progress()
    assert progress["xp"] == 840
    assert seen == {"auth": "Bearer good-token", "url": "http://english_bot:8085/api/progress"}

    with pytest.raises(eng.EnglishBotError, match="API-токен"):
        await eng.EnglishBotClient("http://english_bot:8085", "wrong").progress()
