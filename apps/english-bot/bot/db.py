"""SQLite-хранилище: пользователь, слова (интервальное повторение), прогресс по дням."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    chat_id INTEGER PRIMARY KEY,
    name TEXT,
    xp INTEGER DEFAULT 0,
    streak INTEGER DEFAULT 0,
    best_streak INTEGER DEFAULT 0,
    last_done_date TEXT,
    paused INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS user_words (
    chat_id INTEGER,
    word TEXT,
    ipa TEXT,
    translation TEXT,
    example TEXT,
    example_ru TEXT,
    box INTEGER DEFAULT 1,
    due TEXT,
    correct INTEGER DEFAULT 0,
    wrong INTEGER DEFAULT 0,
    added TEXT,
    PRIMARY KEY (chat_id, word)
);
CREATE TABLE IF NOT EXISTS daily (
    chat_id INTEGER,
    date TEXT,
    day_index INTEGER,
    lesson_sent INTEGER DEFAULT 0,
    q_answered INTEGER DEFAULT 0,
    q_correct INTEGER DEFAULT 0,
    reviewed INTEGER DEFAULT 0,
    speaking_done INTEGER DEFAULT 0,
    boss_done INTEGER DEFAULT 0,
    quiz_json TEXT,
    boss_json TEXT,
    completed INTEGER DEFAULT 0,
    PRIMARY KEY (chat_id, date)
);
CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER,
    date TEXT,
    qkey TEXT,
    correct INTEGER,
    user_answer TEXT,
    ts TEXT
);
CREATE TABLE IF NOT EXISTS state (
    chat_id INTEGER PRIMARY KEY,
    mode TEXT,
    payload TEXT
);
CREATE TABLE IF NOT EXISTS achievements (
    chat_id INTEGER,
    code TEXT,
    ts TEXT,
    PRIMARY KEY (chat_id, code)
);
"""

# Интервалы Лейтнера (в днях) для коробок 1..6
BOX_INTERVALS = {1: 1, 2: 2, 3: 4, 4: 8, 5: 16, 6: 45}
LEARNED_BOX = 5


def _connect() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def tx():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init() -> None:
    with tx() as c:
        c.executescript(SCHEMA)


def now_iso() -> str:
    return datetime.now(config.TZ).isoformat(timespec="seconds")


def today() -> date:
    return datetime.now(config.TZ).date()


# ---------- users ----------

def upsert_user(chat_id: int, name: str) -> None:
    with tx() as c:
        c.execute(
            "INSERT INTO users(chat_id, name, created_at) VALUES(?,?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET name=excluded.name",
            (chat_id, name, now_iso()),
        )


def get_user(chat_id: int):
    with tx() as c:
        return c.execute("SELECT * FROM users WHERE chat_id=?", (chat_id,)).fetchone()


def active_users() -> list[int]:
    with tx() as c:
        rows = c.execute("SELECT chat_id FROM users WHERE paused=0").fetchall()
    return [r["chat_id"] for r in rows]


def set_paused(chat_id: int, paused: bool) -> None:
    with tx() as c:
        c.execute("UPDATE users SET paused=? WHERE chat_id=?", (int(paused), chat_id))


def add_xp(chat_id: int, amount: int) -> int:
    with tx() as c:
        c.execute("UPDATE users SET xp = xp + ? WHERE chat_id=?", (amount, chat_id))
        return c.execute("SELECT xp FROM users WHERE chat_id=?", (chat_id,)).fetchone()["xp"]


# ---------- daily progress ----------

def get_daily(chat_id: int, d: date, day_index: int | None = None):
    with tx() as c:
        c.execute(
            "INSERT INTO daily(chat_id, date, day_index) VALUES(?,?,?) "
            "ON CONFLICT(chat_id, date) DO UPDATE SET day_index=COALESCE(daily.day_index, excluded.day_index)",
            (chat_id, d.isoformat(), day_index),
        )
        return c.execute(
            "SELECT * FROM daily WHERE chat_id=? AND date=?", (chat_id, d.isoformat())
        ).fetchone()


def update_daily(chat_id: int, d: date, **fields) -> None:
    get_daily(chat_id, d)
    sets = ", ".join(f"{k}=?" for k in fields)
    with tx() as c:
        c.execute(
            f"UPDATE daily SET {sets} WHERE chat_id=? AND date=?",
            (*fields.values(), chat_id, d.isoformat()),
        )


def inc_daily(chat_id: int, d: date, field: str, by: int = 1) -> None:
    get_daily(chat_id, d)
    with tx() as c:
        c.execute(
            f"UPDATE daily SET {field} = {field} + ? WHERE chat_id=? AND date=?",
            (by, chat_id, d.isoformat()),
        )


def record_answer(chat_id: int, d: date, qkey: str, correct: bool, user_answer: str) -> bool:
    """Сохраняет ответ на вопрос квиза дня d. False — на этот вопрос уже отвечали."""
    with tx() as c:
        exists = c.execute(
            "SELECT 1 FROM answers WHERE chat_id=? AND date=? AND qkey=?", (chat_id, d.isoformat(), qkey)
        ).fetchone()
        if exists:
            return False
        c.execute(
            "INSERT INTO answers(chat_id, date, qkey, correct, user_answer, ts) VALUES(?,?,?,?,?,?)",
            (chat_id, d.isoformat(), qkey, int(correct), user_answer, now_iso()),
        )
    if qkey.startswith("q"):  # счётчики дня — только по ежедневным вопросам, не по босс-тесту
        inc_daily(chat_id, d, "q_answered")
        if correct:
            inc_daily(chat_id, d, "q_correct")
    return True


def mark_day_completed(chat_id: int, d: date) -> tuple[bool, int]:
    """Отмечает день выполненным и обновляет серию. Возвращает (впервые_ли, серия)."""
    row = get_daily(chat_id, d)
    if row["completed"]:
        return False, get_user(chat_id)["streak"]
    update_daily(chat_id, d, completed=1)
    user = get_user(chat_id)
    last = date.fromisoformat(user["last_done_date"]) if user["last_done_date"] else None
    prev_study_day = d - timedelta(days=2 if d.weekday() == 0 else 1)  # в пн предыдущий — суббота
    streak = user["streak"] + 1 if last == prev_study_day else 1
    best = max(streak, user["best_streak"])
    with tx() as c:
        c.execute(
            "UPDATE users SET streak=?, best_streak=?, last_done_date=? WHERE chat_id=?",
            (streak, best, d.isoformat(), chat_id),
        )
    return True, streak


def reset_streak_if_missed(chat_id: int, d: date) -> bool:
    """Вызывается утром: если вчерашний учебный день пропущен — серия сгорает."""
    user = get_user(chat_id)
    if not user or not user["streak"]:
        return False
    last = date.fromisoformat(user["last_done_date"]) if user["last_done_date"] else None
    prev_study_day = d - timedelta(days=2 if d.weekday() == 0 else 1)
    if last is None or last < prev_study_day:
        with tx() as c:
            c.execute("UPDATE users SET streak=0 WHERE chat_id=?", (chat_id,))
        return True
    return False


# ---------- words / SRS ----------

def add_words(chat_id: int, words: list[list[str]]) -> int:
    added = 0
    d = today()
    with tx() as c:
        for w in words:
            word, ipa, tr, ex, ex_ru = (list(w) + [""] * 5)[:5]
            cur = c.execute(
                "INSERT OR IGNORE INTO user_words(chat_id, word, ipa, translation, example, example_ru, box, due, added) "
                "VALUES(?,?,?,?,?,?,1,?,?)",
                (chat_id, word, ipa, tr, ex, ex_ru, (d + timedelta(days=1)).isoformat(), d.isoformat()),
            )
            added += cur.rowcount
    return added


def due_words(chat_id: int, limit: int = 10):
    with tx() as c:
        return c.execute(
            "SELECT rowid, * FROM user_words WHERE chat_id=? AND due<=? ORDER BY box, due LIMIT ?",
            (chat_id, today().isoformat(), limit),
        ).fetchall()


def all_words(chat_id: int):
    with tx() as c:
        return c.execute("SELECT * FROM user_words WHERE chat_id=? ORDER BY added DESC", (chat_id,)).fetchall()


def words_added_on(chat_id: int, d: date):
    with tx() as c:
        return c.execute(
            "SELECT * FROM user_words WHERE chat_id=? AND added=?", (chat_id, d.isoformat())
        ).fetchall()


def random_translations(chat_id: int, exclude: str, n: int = 3) -> list[str]:
    with tx() as c:
        rows = c.execute(
            "SELECT translation FROM user_words WHERE chat_id=? AND word<>? ORDER BY RANDOM() LIMIT ?",
            (chat_id, exclude, n),
        ).fetchall()
    return [r["translation"] for r in rows]


def review_word(chat_id: int, word: str, knew: bool) -> int:
    with tx() as c:
        row = c.execute(
            "SELECT box FROM user_words WHERE chat_id=? AND word=?", (chat_id, word)
        ).fetchone()
        if not row:
            return 0
        box = min(row["box"] + 1, 6) if knew else 1
        due = today() + timedelta(days=BOX_INTERVALS[box])
        c.execute(
            f"UPDATE user_words SET box=?, due=?, {'correct' if knew else 'wrong'} = "
            f"{'correct' if knew else 'wrong'} + 1 WHERE chat_id=? AND word=?",
            (box, due.isoformat(), chat_id, word),
        )
    return box


def word_stats(chat_id: int) -> dict:
    with tx() as c:
        total = c.execute("SELECT COUNT(*) n FROM user_words WHERE chat_id=?", (chat_id,)).fetchone()["n"]
        learned = c.execute(
            "SELECT COUNT(*) n FROM user_words WHERE chat_id=? AND box>=?", (chat_id, LEARNED_BOX)
        ).fetchone()["n"]
        due = c.execute(
            "SELECT COUNT(*) n FROM user_words WHERE chat_id=? AND due<=?", (chat_id, today().isoformat())
        ).fetchone()["n"]
    return {"total": total, "learned": learned, "due": due}


# ---------- state (ожидание текстового ответа, режим разговора) ----------

def set_state(chat_id: int, mode: str | None, payload: dict | None = None) -> None:
    with tx() as c:
        if mode is None:
            c.execute("DELETE FROM state WHERE chat_id=?", (chat_id,))
        else:
            c.execute(
                "INSERT INTO state(chat_id, mode, payload) VALUES(?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET mode=excluded.mode, payload=excluded.payload",
                (chat_id, mode, json.dumps(payload or {}, ensure_ascii=False)),
            )


def get_state(chat_id: int) -> tuple[str | None, dict]:
    with tx() as c:
        row = c.execute("SELECT mode, payload FROM state WHERE chat_id=?", (chat_id,)).fetchone()
    if not row:
        return None, {}
    return row["mode"], json.loads(row["payload"] or "{}")


# ---------- achievements ----------

def grant_achievement(chat_id: int, code: str) -> bool:
    with tx() as c:
        cur = c.execute(
            "INSERT OR IGNORE INTO achievements(chat_id, code, ts) VALUES(?,?,?)", (chat_id, code, now_iso())
        )
        return cur.rowcount > 0


def achievements(chat_id: int) -> list[str]:
    with tx() as c:
        return [r["code"] for r in c.execute("SELECT code FROM achievements WHERE chat_id=?", (chat_id,))]


def days_completed(chat_id: int) -> int:
    with tx() as c:
        return c.execute(
            "SELECT COUNT(*) n FROM daily WHERE chat_id=? AND completed=1", (chat_id,)
        ).fetchone()["n"]


def history(chat_id: int, days: int = 14):
    with tx() as c:
        return c.execute(
            "SELECT * FROM daily WHERE chat_id=? ORDER BY date DESC LIMIT ?", (chat_id, days)
        ).fetchall()


# ---------- квизы дня ----------

def save_quiz(chat_id: int, d: date, kind: str, questions: list[dict]) -> None:
    col = "boss_json" if kind == "b" else "quiz_json"
    update_daily(chat_id, d, **{col: json.dumps(questions, ensure_ascii=False)})


def load_quiz(chat_id: int, d: date, kind: str) -> list[dict]:
    row = get_daily(chat_id, d)
    raw = row["boss_json" if kind == "b" else "quiz_json"]
    return json.loads(raw) if raw else []


def answered_keys(chat_id: int, d: date) -> set[str]:
    with tx() as c:
        rows = c.execute("SELECT qkey FROM answers WHERE chat_id=? AND date=?", (chat_id, d.isoformat()))
        return {r["qkey"] for r in rows}


def boss_score(chat_id: int, d: date) -> tuple[int, int]:
    with tx() as c:
        row = c.execute(
            "SELECT COUNT(*) n, COALESCE(SUM(correct),0) ok FROM answers "
            "WHERE chat_id=? AND date=? AND qkey LIKE 'b%'",
            (chat_id, d.isoformat()),
        ).fetchone()
    return row["ok"], row["n"]


def word_by_rowid(chat_id: int, rowid: int):
    with tx() as c:
        return c.execute(
            "SELECT rowid, * FROM user_words WHERE chat_id=? AND rowid=?", (chat_id, rowid)
        ).fetchone()
