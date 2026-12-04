"""Интеграция с personal-os: HTTP API (pull) и исходящий вебхук (push)."""
import asyncio
import hashlib
import hmac
import json
import logging
from datetime import date, datetime, timedelta

from aiohttp import ClientSession, ClientTimeout, web

from . import config, content, db

log = logging.getLogger(__name__)


# ---------- push: события в personal-os ----------

async def emit(event: str, chat_id: int, **data) -> None:
    """Отправляет событие в personal-os. Подпись: X-Signature = hex(HMAC-SHA256(secret, body))."""
    if not config.PERSONAL_OS_WEBHOOK_URL:
        return
    body = json.dumps(
        {"source": "english-bot", "event": event, "chat_id": chat_id, "ts": db.now_iso(), "data": data},
        ensure_ascii=False,
    ).encode()
    headers = {"Content-Type": "application/json"}
    if config.PERSONAL_OS_WEBHOOK_SECRET:
        sig = hmac.new(config.PERSONAL_OS_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
        headers["X-Signature"] = sig
    try:
        async with ClientSession(timeout=ClientTimeout(total=10)) as s:
            async with s.post(config.PERSONAL_OS_WEBHOOK_URL, data=body, headers=headers) as r:
                if r.status >= 300:
                    log.warning("webhook %s -> HTTP %s", event, r.status)
    except Exception:  # noqa: BLE001 — интеграция не должна ронять бота
        log.exception("webhook %s failed", event)


def emit_bg(event: str, chat_id: int, **data) -> None:
    asyncio.get_running_loop().create_task(emit(event, chat_id, **data))


# ---------- pull: REST API ----------

def _owner_id() -> int | None:
    if config.OWNER_CHAT_ID:
        return config.OWNER_CHAT_ID
    users = db.active_users()
    return users[0] if users else None


def _chat_id(request: web.Request) -> int:
    cid = request.query.get("chat_id")
    if cid:
        return int(cid)
    owner = _owner_id()
    if owner is None:
        raise web.HTTPNotFound(text="no users yet — send /start to the bot")
    return owner


@web.middleware
async def auth(request: web.Request, handler):
    if request.path == "/api/health" or request.path.startswith(("/app", "/miniapp/")):
        return await handler(request)  # Mini App проверяет подпись Telegram сама (webapp.py)
    token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip() or request.query.get("token", "")
    if not config.API_TOKEN or not hmac.compare_digest(token, config.API_TOKEN):
        raise web.HTTPUnauthorized(text="bad token")
    return await handler(request)


def _schedule_for(d: date) -> list[dict]:
    if content.study_day_index(d) is None:
        return []
    items = [
        (config.LESSON_TIME, 15, "lesson", "Урок дня + 5 новых слов"),
        (config.QUIZ1_TIME, 5, "quiz", "Вопросы 1–2"),
        (config.REVIEW_TIME, 10, "review", "Повторение слов"),
        (config.QUIZ2_TIME, 10, "quiz", "Вопросы 3–5"),
        (config.SUMMARY_TIME, 15, "speaking", "Speaking-задание и итоги дня"),
    ]
    out = []
    for t, minutes, kind, title in items:
        start = datetime.combine(d, t, tzinfo=config.TZ)
        out.append({
            "kind": kind, "title": f"🇬🇧 {title}",
            "start": start.isoformat(), "end": (start + timedelta(minutes=minutes)).isoformat(),
        })
    return out


def _progress(chat_id: int) -> dict:
    user = db.get_user(chat_id)
    if not user:
        raise web.HTTPNotFound(text="user not found")
    d = db.today()
    from .handlers import level_title  # локальный импорт, чтобы избежать цикла

    return {
        "chat_id": chat_id,
        "xp": user["xp"],
        "rank": level_title(user["xp"]),
        "streak": user["streak"],
        "best_streak": user["best_streak"],
        "days_completed": db.days_completed(chat_id),
        "words": db.word_stats(chat_id),
        "course": content.course_progress(d),
        "achievements": db.achievements(chat_id),
    }


async def health(_: web.Request) -> web.Response:
    return web.json_response({"ok": True})


async def progress(request: web.Request) -> web.Response:
    return web.json_response(_progress(_chat_id(request)))


async def today(request: web.Request) -> web.Response:
    chat_id = _chat_id(request)
    d = db.today()
    idx = content.study_day_index(d)
    row = db.get_daily(chat_id, d, idx)
    quiz = db.load_quiz(chat_id, d, "q")
    lesson = content.get_day(idx) if idx is not None else None
    week = content.week_info(idx) if idx is not None else None
    return web.json_response({
        "date": d.isoformat(),
        "study_day": idx is not None,
        "week": week,
        "lesson": {"topic": lesson["topic"], "words": [w[0] for w in lesson["words"]]} if lesson else None,
        "tasks": {
            "lesson": bool(row["lesson_sent"]),
            "questions": {"answered": row["q_answered"], "correct": row["q_correct"], "total": len(quiz)},
            "review": row["reviewed"],
            "speaking": bool(row["speaking_done"]),
            "completed": bool(row["completed"]),
        },
        "schedule": _schedule_for(d),
    })


async def history(request: web.Request) -> web.Response:
    chat_id = _chat_id(request)
    rows = db.history(chat_id, int(request.query.get("days", 30)))
    keep = ("date", "day_index", "lesson_sent", "q_answered", "q_correct", "reviewed", "speaking_done", "completed")
    return web.json_response([{k: r[k] for k in keep} for r in rows])


async def schedule(request: web.Request) -> web.Response:
    days = int(request.query.get("days", 7))
    start = db.today()
    out = []
    for i in range(days):
        out.extend(_schedule_for(start + timedelta(days=i)))
    return web.json_response(out)


async def plan(_: web.Request) -> web.Response:
    return web.json_response({"start": config.COURSE_START.isoformat(), "levels": content.levels(), "weeks": content.weeks()})


async def calendar_ics(request: web.Request) -> web.Response:
    """iCal-лента занятий на 8 недель вперёд — можно подписаться из календаря/personal-os."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//english-bot//RU",
             f"X-WR-TIMEZONE:{config.TZ.key}", "X-WR-CALNAME:English"]
    start = db.today()
    for i in range(int(request.query.get("days", 56))):
        for ev in _schedule_for(start + timedelta(days=i)):
            s = datetime.fromisoformat(ev["start"])
            e = datetime.fromisoformat(ev["end"])
            lines += [
                "BEGIN:VEVENT",
                f"UID:{s.strftime('%Y%m%dT%H%M')}-{ev['kind']}@english-bot",
                f"DTSTART;TZID={config.TZ.key}:{s.strftime('%Y%m%dT%H%M%S')}",
                f"DTEND;TZID={config.TZ.key}:{e.strftime('%Y%m%dT%H%M%S')}",
                f"SUMMARY:{ev['title']}",
                "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    return web.Response(text="\r\n".join(lines) + "\r\n", content_type="text/calendar")


def build_app(bot=None) -> web.Application:
    from . import webapp

    app = web.Application(middlewares=[auth])
    app["bot"] = bot
    webapp.setup(app)
    app.router.add_get("/api/health", health)
    app.router.add_get("/api/progress", progress)
    app.router.add_get("/api/today", today)
    app.router.add_get("/api/history", history)
    app.router.add_get("/api/schedule", schedule)
    app.router.add_get("/api/plan", plan)
    app.router.add_get("/api/calendar.ics", calendar_ics)
    return app


async def start_api(bot=None) -> web.AppRunner | None:
    if not config.API_TOKEN and not (config.WEBAPP_URL or config.WEBAPP_TUNNEL_METRICS_URL):
        log.warning("API_TOKEN and WEBAPP_URL are empty — HTTP server (personal-os API, Mini App) is disabled")
        return None
    if not config.API_TOKEN:
        log.warning("API_TOKEN is empty — /api/* will refuse every request; only the Mini App works")
    runner = web.AppRunner(build_app(bot))
    await runner.setup()
    await web.TCPSite(runner, config.API_HOST, config.API_PORT).start()
    log.info("API listening on %s:%s", config.API_HOST, config.API_PORT)
    return runner
