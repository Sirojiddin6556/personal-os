"""Учебный план: календарь курса, уроки дня, сборка ежедневного квиза."""
import json
import logging
import random
from datetime import date, timedelta
from functools import lru_cache

from . import config, db

log = logging.getLogger(__name__)
WEEKDAYS_RU = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]


@lru_cache(maxsize=1)
def _content() -> dict:
    with open(config.CONTENT_PATH, encoding="utf-8") as f:
        return json.load(f)


def weeks() -> list[dict]:
    return _content()["weeks"]


def levels() -> dict:
    return _content()["levels"]


def study_day_index(d: date) -> int | None:
    """Номер учебного дня (0..), Пн–Сб. None — воскресенье или курс ещё не начался."""
    delta = (d - config.COURSE_START).days
    if delta < 0 or d.weekday() == 6:
        return None
    return (delta // 7) * 6 + d.weekday()


def date_of_index(idx: int) -> date:
    return config.COURSE_START + timedelta(days=(idx // 6) * 7 + idx % 6)


def week_info(idx: int) -> dict:
    w = min(idx // 6, len(weeks()) - 1)
    return weeks()[w]


def course_progress(d: date) -> dict:
    idx = study_day_index(d)
    if idx is None:
        # воскресенье — считаем по субботе
        prev = d - timedelta(days=1)
        idx = study_day_index(prev) if prev >= config.COURSE_START else -1
    total = config.TOTAL_WEEKS * 6
    return {
        "day_index": idx,
        "total_days": total,
        "percent": round(max(idx + 1, 0) / total * 100, 1),
        "week": (idx // 6) + 1 if idx is not None and idx >= 0 else 0,
        "end_date": date_of_index(total - 1).isoformat(),
    }


@lru_cache(maxsize=64)
def _week_file(week: int) -> list[dict] | None:
    p = config.LESSONS_DIR / f"week_{week:02d}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))["days"]


@lru_cache(maxsize=1)
def phrasebook() -> dict:
    p = config.BASE_DIR / "data" / "phrasebook.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def get_day(idx: int) -> dict | None:
    """Готовый урок: из content.json (недели 1–4) или data/lessons/week_NN.json."""
    week = idx // 6 + 1
    days = _content().get("days", {}).get(str(week)) or _week_file(week)
    if days and idx % 6 < len(days):
        return days[idx % 6]
    return None


async def ensure_day(idx: int, chat_id: int | None = None) -> dict:
    """Возвращает урок дня; если он ещё не написан — урок-повторение по теме недели."""
    day = get_day(idx)
    if day:
        return day
    w = week_info(idx)
    return {
        "topic": f"{w['title']} — повторение",
        "tip": f"Грамматика недели: {w['grammar']}. Открой {w['books']} и сделай упражнения по теме. "
        "Новых слов сегодня нет — повторяем изученные.",
        "words": [],
        "questions": [],
    }


# ---------- квиз ----------

def _vocab_question(chat_id: int, word_row) -> dict | None:
    distractors = db.random_translations(chat_id, word_row["word"], 3)
    if len(distractors) < 2:
        return None
    options = [word_row["translation"]] + distractors
    random.shuffle(options)
    if random.random() < 0.5:
        return {
            "type": "mc",
            "q": f"Что значит «{word_row['word']}»?",
            "options": options,
            "answer": options.index(word_row["translation"]),
            "explain": f"{word_row['word']} — {word_row['translation']}. {word_row['example'] or ''}",
        }
    return {
        "type": "text",
        "q": f"Напиши по-английски: «{word_row['translation']}»",
        "answers": [word_row["word"].lower()],
        "explain": f"{word_row['translation']} = {word_row['word']}. {word_row['example'] or ''}",
    }


def _shuffle_mc(q: dict) -> dict:
    q = dict(q)
    if q.get("type") == "mc":
        correct = q["options"][q["answer"]]
        opts = list(q["options"])
        random.shuffle(opts)
        q["options"], q["answer"] = opts, opts.index(correct)
    return q


def build_quiz(chat_id: int, day: dict, n: int) -> list[dict]:
    qs = [_shuffle_mc(q) for q in day.get("questions", [])][:n]
    pool = list(db.words_added_on(chat_id, db.today())) or list(db.due_words(chat_id, 20))
    random.shuffle(pool)
    for row in pool:
        if len(qs) >= n:
            break
        vq = _vocab_question(chat_id, row)
        if vq:
            qs.append(vq)
    return qs


def build_boss(chat_id: int, idx: int, n: int = 10) -> list[dict]:
    """Субботний босс-тест: вопросы всей недели + слова недели."""
    week_start = (idx // 6) * 6
    qs: list[dict] = []
    for i in range(week_start, week_start + 6):
        day = get_day(i)
        if day:
            qs.extend(_shuffle_mc(q) for q in day.get("questions", []))
    random.shuffle(qs)
    qs = qs[: n - 3]
    words = list(db.all_words(chat_id))[:30]
    random.shuffle(words)
    for row in words:
        if len(qs) >= n:
            break
        vq = _vocab_question(chat_id, row)
        if vq:
            qs.append(vq)
    return qs
