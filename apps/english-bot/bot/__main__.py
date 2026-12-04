"""Запуск: python -m bot"""
import logging

from telegram import BotCommand
from telegram.constants import ParseMode
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, Defaults, MessageHandler, filters,
)

from . import config, db, handlers as h, integration, webapp

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("english-bot")

MON_SAT = (1, 2, 3, 4, 5, 6)  # в python-telegram-bot ≥20: 0 = воскресенье … 6 = суббота

COMMANDS = [
    ("today", "Урок дня"), ("quiz", "Следующий вопрос"), ("review", "Карточки слов"),
    ("phrases", "Разговорник"), ("speaking", "Speaking-задание"), ("boss", "Босс-тест (сб)"),
    ("words", "Мои слова"), ("progress", "Прогресс"), ("plan", "План курса"),
    ("pause", "Пауза напоминаний"), ("resume", "Включить напоминания"), ("help", "Помощь"),
]


async def post_init(app: Application) -> None:
    db.init()
    await app.bot.set_my_commands([BotCommand(c, d) for c, d in COMMANDS])
    jq = app.job_queue
    jq.run_daily(h.job_lesson, config.LESSON_TIME, days=MON_SAT, name="lesson")
    jq.run_daily(h.job_quiz1, config.QUIZ1_TIME, days=MON_SAT, name="quiz1")
    jq.run_daily(h.job_review, config.REVIEW_TIME, days=MON_SAT, name="review")
    jq.run_daily(h.job_quiz2, config.QUIZ2_TIME, days=MON_SAT, name="quiz2")
    jq.run_daily(h.job_summary, config.SUMMARY_TIME, days=MON_SAT, name="summary")
    app.bot_data["api_runner"] = await integration.start_api(app.bot)
    if config.WEBAPP_URL:  # свой домен — адрес постоянный
        await webapp.set_menu_button(app.bot)
        log.info("Mini App: %s", config.WEBAPP_URL)
    elif config.WEBAPP_TUNNEL_METRICS_URL:  # quick tunnel — адрес узнаём у cloudflared
        jq.run_repeating(webapp.refresh_public_url, interval=120, first=5, name="webapp_url")
    log.info("Bot ready. Course start %s, TZ %s", config.COURSE_START, config.TZ.key)


async def post_shutdown(app: Application) -> None:
    runner = app.bot_data.get("api_runner")
    if runner:
        await runner.cleanup()


def main() -> None:
    if not config.TELEGRAM_TOKEN:
        raise SystemExit("TELEGRAM_TOKEN не задан — заполни .env (см. .env.example)")
    app = (
        Application.builder()
        .token(config.TELEGRAM_TOKEN)
        .defaults(Defaults(parse_mode=ParseMode.HTML, tzinfo=config.TZ))
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    for name, fn in [
        ("start", h.cmd_start), ("help", h.cmd_help), ("today", h.cmd_today), ("quiz", h.cmd_quiz),
        ("review", h.cmd_review), ("boss", h.cmd_boss), ("speaking", h.cmd_speaking), ("phrases", h.cmd_phrases),
        ("stop", h.cmd_stop), ("cancel", h.cmd_stop), ("progress", h.cmd_progress), ("plan", h.cmd_plan),
        ("words", h.cmd_words), ("pause", h.cmd_pause), ("resume", h.cmd_resume),
    ]:
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(h.on_answer_button, pattern=r"^(a|x)\|"))
    app.add_handler(CallbackQueryHandler(h.on_card_button, pattern=r"^r\|"))
    app.add_handler(CallbackQueryHandler(h.on_phrase_button, pattern=r"^p\|"))
    app.add_handler(CallbackQueryHandler(h.on_menu_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, h.on_text))
    app.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
