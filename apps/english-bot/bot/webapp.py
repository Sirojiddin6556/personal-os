"""Telegram Mini App: статическая страница /app/ и её API /miniapp/api/*.

Авторизация — подпись Telegram (initData) в заголовке X-Init-Data:
secret = HMAC_SHA256("WebAppData", bot_token), hash = HMAC_SHA256(secret, data_check_string).
Пользователь = chat_id личного чата с ботом (в личке chat_id == user id).
"""
import hashlib
import hmac
import json
import logging
import time
from datetime import date, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qsl

from aiohttp import web

from . import config, content, db

log = logging.getLogger(__name__)

STATIC_DIR = config.BASE_DIR / "webapp"
INIT_DATA_MAX_AGE = 24 * 3600


# ---------------------------------------------------------------- auth

def check_init_data(raw: str, bot_token: str, now: float | None = None, max_age: int = INIT_DATA_MAX_AGE) -> dict | None:
    """Возвращает пользователя Telegram из initData или None, если подпись/срок неверны."""
    if not raw or not bot_token:
        return None
    pairs = dict(parse_qsl(raw, keep_blank_values=True))
    received = pairs.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not received or not hmac.compare_digest(expected, received):
        return None
    try:
        auth_date = int(pairs.get("auth_date", "0"))
        user = json.loads(pairs.get("user", "{}"))
    except ValueError:
        return None
    if (now or time.time()) - auth_date > max_age or not user.get("id"):
        return None
    return user


def _user(request: web.Request) -> int:
    user = check_init_data(request.headers.get("X-Init-Data", ""), config.TELEGRAM_TOKEN)
    if user is None:
        raise web.HTTPUnauthorized(text="bad initData")
    chat_id = int(user["id"])
    if config.OWNER_CHAT_ID and chat_id != config.OWNER_CHAT_ID:
        raise web.HTTPForbidden(text="not allowed")
    if not db.get_user(chat_id):
        db.upsert_user(chat_id, user.get("first_name") or "")
    return chat_id


def _ctx(request: web.Request):
    """Минимальный «context» для функций из handlers: им нужен только .bot."""
    return SimpleNamespace(bot=request.app.get("bot"))


# ---------------------------------------------------------------- public URL (quick tunnel)

async def set_menu_button(bot) -> None:
    from telegram import MenuButtonWebApp, WebAppInfo

    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp("📱 Учёба", WebAppInfo(config.WEBAPP_URL)))


async def refresh_public_url(context) -> None:
    """Job: читает hostname Quick Tunnel и, если он сменился, обновляет WEBAPP_URL и кнопку меню."""
    from aiohttp import ClientSession, ClientTimeout

    try:
        async with ClientSession(timeout=ClientTimeout(total=5)) as s:
            async with s.get(config.WEBAPP_TUNNEL_METRICS_URL) as r:
                host = (await r.json(content_type=None) or {}).get("hostname") if r.status == 200 else None
    except Exception:  # noqa: BLE001 — туннель ещё не поднялся
        return
    if not host:
        return
    url = f"https://{host}{config.WEBAPP_PATH}"
    if url != config.WEBAPP_URL:
        config.WEBAPP_URL = url
        await set_menu_button(context.bot)
        log.info("Mini App URL -> %s", url)


# ---------------------------------------------------------------- helpers

def _word(w) -> dict:
    return {"word": w[0], "ipa": w[1], "tr": w[2], "ex": w[3] if len(w) > 3 else "",
            "ex_ru": w[4] if len(w) > 4 else ""}


async def _ensure_lesson(chat_id: int, d: date, idx: int) -> dict:
    """То же, что deliver_lesson при первом открытии, но без сообщения в чат."""
    from .integration import emit_bg

    day = await content.ensure_day(idx, chat_id)
    row = db.get_daily(chat_id, d, idx)
    if not row["lesson_sent"]:
        db.add_words(chat_id, day["words"])
        db.save_quiz(chat_id, d, "q", content.build_quiz(chat_id, day, config.QUESTIONS_PER_DAY))
        db.update_daily(chat_id, d, lesson_sent=1)
        emit_bg("lesson_sent", chat_id, day_index=idx, topic=day["topic"], words=[w[0] for w in day["words"]],
                via="miniapp")
    return day


def _heatmap(chat_id: int, d: date, weeks: int = 8) -> list[dict]:
    rows = {r["date"]: r for r in db.history(chat_id, weeks * 7)}
    monday = d - timedelta(days=d.weekday())
    start = max(monday - timedelta(weeks=weeks - 1), config.COURSE_START - timedelta(days=config.COURSE_START.weekday()))
    out = []
    day = start
    while day <= monday + timedelta(days=5):
        if day.weekday() < 6:
            r = rows.get(day.isoformat())
            state = "future" if day > d else ("before" if day < config.COURSE_START else "missed")
            if r is not None and r["completed"]:
                state = "done"
            elif r is not None and (r["q_answered"] or r["reviewed"]) and day <= d:
                state = "partial"
            elif day == d:
                state = "today"
            out.append({"date": day.isoformat(), "state": state})
        day += timedelta(days=1)
    return out


# ---------------------------------------------------------------- endpoints

async def state(request: web.Request) -> web.Response:
    from .handlers import ACHIEVEMENTS, RANKS, _next_rank, level_title

    chat_id = _user(request)
    user = db.get_user(chat_id)
    d = db.today()
    idx = content.study_day_index(d)
    prog = content.course_progress(d)
    week = content.week_info(max(prog["day_index"], 0))
    row = db.get_daily(chat_id, d, idx) if idx is not None else None
    quiz = db.load_quiz(chat_id, d, "q") if idx is not None else []
    nxt = _next_rank(user["xp"])
    prev_threshold = max([t for t, _ in RANKS if t <= user["xp"]], default=0)
    earned = set(db.achievements(chat_id))
    levels = []
    for code, info in content.levels().items():
        a, b = info["weeks"]
        levels.append({"code": code, "weeks": [a, b],
                       "start": content.date_of_index((a - 1) * 6).isoformat(),
                       "end": content.date_of_index(b * 6 - 1).isoformat()})
    return web.json_response({
        "name": user["name"],
        "xp": user["xp"], "rank": level_title(user["xp"]),
        "rank_from": prev_threshold,
        "next_rank": {"xp": nxt[0], "title": nxt[1]} if nxt else None,
        "streak": user["streak"], "best_streak": user["best_streak"],
        "days_completed": db.days_completed(chat_id),
        "words": db.word_stats(chat_id),
        "course": prog,
        "start_date": config.COURSE_START.isoformat(),
        "today": {
            "date": d.isoformat(),
            "study_day": idx is not None,
            "before_start": d < config.COURSE_START,
            "saturday": idx is not None and idx % 6 == 5,
            "lesson": bool(row and row["lesson_sent"]),
            "answered": row["q_answered"] if row else 0,
            "correct": row["q_correct"] if row else 0,
            "total": len(quiz) if row and row["lesson_sent"] else config.QUESTIONS_PER_DAY if idx is not None else 0,
            "reviewed": row["reviewed"] if row else 0,
            "speaking": bool(row and row["speaking_done"]),
            "completed": bool(row and row["completed"]),
        },
        "week": {k: week.get(k) for k in ("week", "level", "title", "grammar", "vocab", "books", "speaking", "speaking_sample")},
        "levels": levels,
        "achievements": [{"code": c, "title": t, "earned": c in earned} for c, t in ACHIEVEMENTS.items()],
        "heatmap": _heatmap(chat_id, d),
        "times": {k: getattr(config, f"{k.upper()}_TIME").strftime("%H:%M") for k in ("lesson", "quiz1", "review", "quiz2", "summary")},
    })


async def lesson(request: web.Request) -> web.Response:
    chat_id = _user(request)
    d = db.today()
    idx = content.study_day_index(d)
    preview = False
    if idx is None or idx >= config.TOTAL_WEEKS * 6:
        # до старта — показываем первый урок как превью; в воскресенье — субботний урок
        prev = content.course_progress(d)["day_index"]
        idx, preview = (0, True) if prev < 0 else (min(prev, config.TOTAL_WEEKS * 6 - 1), True)
        day = await content.ensure_day(idx, chat_id)
    else:
        day = await _ensure_lesson(chat_id, d, idx)
    w = content.week_info(idx)
    return web.json_response({
        "preview": preview, "before_start": d < config.COURSE_START,
        "idx": idx, "day_num": idx + 1, "total_days": config.TOTAL_WEEKS * 6,
        "weekday": content.WEEKDAYS_RU[idx % 6],
        "week": {k: w.get(k) for k in ("week", "level", "title", "grammar", "books", "speaking", "speaking_sample")},
        "topic": day["topic"], "tip": day["tip"],
        "words": [_word(x) for x in day["words"]],
    })


def _public_question(q: dict, i: int, answered: dict) -> dict:
    out = {"i": i, "type": q["type"], "q": q["q"]}
    if q["type"] == "mc":
        out["options"] = q["options"]
    if i in answered:
        out.update(answered[i])
        out["right"] = q["options"][q["answer"]] if q["type"] == "mc" else (q.get("answers") or ["—"])[0]
        out["explain"] = q.get("explain", "")
    return out


def _answered(chat_id: int, d: date) -> dict:
    with db.tx() as c:
        rows = c.execute(
            "SELECT qkey, correct, user_answer FROM answers WHERE chat_id=? AND date=? AND qkey LIKE 'q%'",
            (chat_id, d.isoformat()),
        ).fetchall()
    return {int(r["qkey"][1:]): {"done": True, "correct": bool(r["correct"]), "user_answer": r["user_answer"]}
            for r in rows if r["qkey"][1:].isdigit()}


async def quiz(request: web.Request) -> web.Response:
    chat_id = _user(request)
    d = db.today()
    idx = content.study_day_index(d)
    if idx is None or idx >= config.TOTAL_WEEKS * 6:
        return web.json_response({"available": False, "questions": []})
    await _ensure_lesson(chat_id, d, idx)
    qs = db.load_quiz(chat_id, d, "q")
    answered = _answered(chat_id, d)
    return web.json_response({"available": True, "questions": [_public_question(q, i, answered) for i, q in enumerate(qs)]})


async def quiz_answer(request: web.Request) -> web.Response:
    from . import handlers as h

    chat_id = _user(request)
    body = await request.json()
    d = db.today()
    qs = db.load_quiz(chat_id, d, "q")
    i = int(body.get("i", -1))
    if not 0 <= i < len(qs):
        raise web.HTTPBadRequest(text="no such question")
    q = qs[i]
    if q["type"] == "mc":
        choice = int(body.get("choice", -1))
        correct = choice == q["answer"]
        user_answer = q["options"][choice] if 0 <= choice < len(q["options"]) else "🤷 не знаю"
    else:
        user_answer = str(body.get("text", "")).strip()[:300] or "🤷 не знаю"
        correct = bool(body.get("text")) and h._grade_text(q, user_answer)
    if not db.record_answer(chat_id, d, f"q{i}", correct, user_answer):
        raise web.HTTPConflict(text="already answered")
    db.set_state(chat_id, None)  # бот больше не ждёт текстовый ответ в чате
    xp = db.add_xp(chat_id, h.XP_CORRECT if correct else h.XP_WRONG)
    row = db.get_daily(chat_id, d)
    completed_now = False
    if row["q_answered"] >= len(qs) and not row["completed"]:
        try:
            await h.maybe_complete_day(_ctx(request), chat_id, d)  # поздравление придёт и в чат
        except Exception:  # noqa: BLE001 — чат недоступен не должен ломать приложение
            log.exception("maybe_complete_day from miniapp failed")
        completed_now = bool(db.get_daily(chat_id, d)["completed"])
    user = db.get_user(chat_id)
    return web.json_response({
        "correct": correct,
        "gained": h.XP_CORRECT if correct else h.XP_WRONG,
        "right": q["options"][q["answer"]] if q["type"] == "mc" else (q.get("answers") or ["—"])[0],
        "explain": q.get("explain", ""),
        "xp": user["xp"] if user else xp,
        "day_completed": completed_now,
        "streak": user["streak"] if user else 0,
    })


async def cards(request: web.Request) -> web.Response:
    chat_id = _user(request)
    rows = db.due_words(chat_id, limit=60)
    return web.json_response({
        "stats": db.word_stats(chat_id),
        "cards": [{"id": r["rowid"], "word": r["word"], "ipa": r["ipa"] or "", "tr": r["translation"],
                   "ex": r["example"] or "", "ex_ru": r["example_ru"] or "", "box": r["box"]} for r in rows],
    })


async def card_review(request: web.Request) -> web.Response:
    from . import handlers as h

    chat_id = _user(request)
    body = await request.json()
    w = db.word_by_rowid(chat_id, int(body.get("id", 0)))
    if not w:
        raise web.HTTPNotFound(text="no such card")
    if w["due"] > db.today().isoformat():
        raise web.HTTPConflict(text="already reviewed")
    knew = bool(body.get("knew"))
    box = db.review_word(chat_id, w["word"], knew)
    db.inc_daily(chat_id, db.today(), "reviewed")
    xp = db.add_xp(chat_id, h.XP_CARD)
    return web.json_response({"box": box, "xp": xp, "gained": h.XP_CARD})


async def words(request: web.Request) -> web.Response:
    chat_id = _user(request)
    return web.json_response([
        {"word": r["word"], "ipa": r["ipa"] or "", "tr": r["translation"], "box": r["box"], "due": r["due"]}
        for r in db.all_words(chat_id)
    ])


async def phrases(request: web.Request) -> web.Response:
    _user(request)
    return web.json_response([
        {"code": code, "title": t["title"], "phrases": t["phrases"]} for code, t in content.phrasebook().items()
    ])


async def phrases_done(request: web.Request) -> web.Response:
    from . import handlers as h

    chat_id = _user(request)
    return web.json_response({"xp": db.add_xp(chat_id, h.XP_PHRASES), "gained": h.XP_PHRASES})


async def index(_: web.Request) -> web.Response:
    resp = web.FileResponse(STATIC_DIR / "index.html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


async def app_redirect(_: web.Request) -> web.Response:
    raise web.HTTPFound("app/")


def setup(app: web.Application) -> None:
    app.router.add_get("/app", app_redirect)
    app.router.add_get("/app/", index)
    app.router.add_get("/miniapp/api/state", state)
    app.router.add_get("/miniapp/api/lesson", lesson)
    app.router.add_get("/miniapp/api/quiz", quiz)
    app.router.add_post("/miniapp/api/quiz/answer", quiz_answer)
    app.router.add_get("/miniapp/api/cards", cards)
    app.router.add_post("/miniapp/api/cards/review", card_review)
    app.router.add_get("/miniapp/api/words", words)
    app.router.add_get("/miniapp/api/phrases", phrases)
    app.router.add_post("/miniapp/api/phrases/done", phrases_done)
