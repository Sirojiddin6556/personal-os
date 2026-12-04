"""Настройки бота. Всё берётся из переменных окружения / файла .env."""
import os
from datetime import date, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _time(name: str, default: str) -> time:
    h, m = (os.getenv(name) or default).split(":")
    return time(int(h), int(m))


TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
# Если указан — бот отвечает только этому chat_id (личный бот).
OWNER_CHAT_ID = int(os.getenv("OWNER_CHAT_ID") or 0) or None  # пустая строка = не задан

TZ = ZoneInfo(os.getenv("TZ_NAME") or "Asia/Tashkent")

_start = date.fromisoformat(os.getenv("COURSE_START") or "2026-12-07")
COURSE_START = _start - timedelta(days=_start.weekday())  # всегда понедельник
TOTAL_WEEKS = 55

DB_PATH = Path(os.getenv("DB_PATH", str(BASE_DIR / "data" / "bot.db")))
CONTENT_PATH = BASE_DIR / "data" / "content.json"
LESSONS_DIR = BASE_DIR / "data" / "lessons"  # уроки недель 5+: week_05.json, week_06.json ...

# Расписание (Пн–Сб). Время локальное (TZ_NAME).
LESSON_TIME = _time("LESSON_TIME", "09:00")    # урок дня + новые слова
QUIZ1_TIME = _time("QUIZ1_TIME", "11:00")      # вопросы 1–2
REVIEW_TIME = _time("REVIEW_TIME", "13:00")    # повторение слов (карточки)
QUIZ2_TIME = _time("QUIZ2_TIME", "15:00")      # вопросы 3–5
SUMMARY_TIME = _time("SUMMARY_TIME", "17:30")  # итоги дня, speaking-задание

WORDS_PER_DAY = int(os.getenv("WORDS_PER_DAY") or 5)
QUESTIONS_PER_DAY = int(os.getenv("QUESTIONS_PER_DAY") or 5)

# HTTP API для personal-os
API_HOST = os.getenv("API_HOST", "0.0.0.0")
API_PORT = int(os.getenv("API_PORT") or 8085)
API_TOKEN = os.getenv("API_TOKEN", "")
# Mini App: публичный HTTPS-адрес страницы /app/ (например https://os.example.com/english/app/)
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
# Quick Tunnel personal-os (адрес меняется при перезапуске): бот сам узнаёт hostname и обновляет кнопку
WEBAPP_TUNNEL_METRICS_URL = os.getenv("WEBAPP_TUNNEL_METRICS_URL", "").strip()
WEBAPP_PATH = os.getenv("WEBAPP_PATH", "/english/app/")
# Исходящий вебхук в personal-os (события: lesson_sent, quiz_answered, day_completed ...)
PERSONAL_OS_WEBHOOK_URL = os.getenv("PERSONAL_OS_WEBHOOK_URL", "")
PERSONAL_OS_WEBHOOK_SECRET = os.getenv("PERSONAL_OS_WEBHOOK_SECRET", "")
