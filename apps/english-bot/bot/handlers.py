"""Telegram: команды, кнопки, ежедневные задания по расписанию."""
import html
import logging
import random
import re
from datetime import date, datetime

from telegram import InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup as Kb
from telegram import Update, WebAppInfo
from telegram.ext import ContextTypes

from . import config, content, db
from .integration import emit_bg

log = logging.getLogger(__name__)
esc = html.escape

XP_CORRECT, XP_WRONG, XP_CARD, XP_DAY, XP_BOSS, XP_SPEAK, XP_PHRASES = 10, 2, 3, 30, 100, 20, 15

RANKS = [
    (0, "🥚 Новичок"), (300, "🐣 Starter"), (1200, "📗 Elementary"), (3000, "📘 Pre-Intermediate"),
    (5500, "📙 Intermediate"), (9000, "🚀 Upper-Intermediate"), (13500, "🎓 Advanced"), (19000, "👑 Fluent"),
]

ACHIEVEMENTS = {
    "first_day": "🌱 Первый учебный день закрыт",
    "streak_6": "🔥 Неделя без пропусков",
    "streak_24": "💎 Месяц без пропусков",
    "streak_100": "🏆 100 дней подряд",
    "words_100": "📚 100 слов в словаре",
    "words_500": "📖 500 слов в словаре",
    "words_1000": "🧠 1000 слов в словаре",
    "boss_1": "👹 Первый босс побеждён",
    "boss_10": "🐉 10 боссов побеждено",
    "perfect_day": "🎯 Все вопросы дня без ошибок",
    "speaking_10": "🎤 10 speaking-заданий",
}

def level_title(xp: int) -> str:
    title = RANKS[0][1]
    for threshold, name in RANKS:
        if xp >= threshold:
            title = name
    return title


def _next_rank(xp: int) -> tuple[int, str] | None:
    for threshold, name in RANKS:
        if xp < threshold:
            return threshold, name
    return None


def _now() -> datetime:
    return datetime.now(config.TZ)


def _bar(pct: float, width: int = 12) -> str:
    filled = round(pct / 100 * width)
    return "▓" * filled + "░" * (width - filled)


async def _send(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str, kb=None):
    return await context.bot.send_message(chat_id, text, reply_markup=kb, disable_web_page_preview=True)


def _allowed(update: Update) -> bool:
    return not config.OWNER_CHAT_ID or (update.effective_chat and update.effective_chat.id == config.OWNER_CHAT_ID)


async def _announce_achievements(context, chat_id: int) -> None:
    user = db.get_user(chat_id)
    stats = db.word_stats(chat_id)
    checks = {
        "first_day": db.days_completed(chat_id) >= 1,
        "streak_6": user["streak"] >= 6,
        "streak_24": user["streak"] >= 24,
        "streak_100": user["streak"] >= 100,
        "words_100": stats["total"] >= 100,
        "words_500": stats["total"] >= 500,
        "words_1000": stats["total"] >= 1000,
    }
    for code, ok in checks.items():
        if ok and db.grant_achievement(chat_id, code):
            await _send(context, chat_id, f"🏅 <b>Новое достижение!</b>\n{ACHIEVEMENTS[code]}")
            emit_bg("achievement", chat_id, code=code, title=ACHIEVEMENTS[code])


async def _grant(context, chat_id: int, code: str) -> None:
    if db.grant_achievement(chat_id, code):
        await _send(context, chat_id, f"🏅 <b>Новое достижение!</b>\n{ACHIEVEMENTS[code]}")
        emit_bg("achievement", chat_id, code=code, title=ACHIEVEMENTS[code])


def _main_kb() -> Kb:
    app_row = [[Btn("📱 Открыть приложение", web_app=WebAppInfo(config.WEBAPP_URL))]] if config.WEBAPP_URL else []
    return Kb(app_row + [
        [Btn("📖 Урок дня", callback_data="lesson"), Btn("❓ Вопросы", callback_data="more|q")],
        [Btn("🔁 Карточки", callback_data="rv"), Btn("🗣 Разговорник", callback_data="phr")],
        [Btn("📊 Прогресс", callback_data="progress"), Btn("🗺 План", callback_data="plan")],
    ])


# =====================================================================
# Команды
# =====================================================================

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    chat = update.effective_chat
    db.upsert_user(chat.id, update.effective_user.first_name or "")
    start = config.COURSE_START
    started = db.today() >= start
    text = (
        f"👋 <b>Hi, {esc(update.effective_user.first_name or 'friend')}!</b>\n\n"
        "Я твой репетитор английского. Цель — к концу 2027 года <b>свободно общаться</b> на английском.\n\n"
        "<b>Как устроен день (Пн–Сб):</b>\n"
        f"☀️ {config.LESSON_TIME:%H:%M} — урок дня: правило + 5 новых слов\n"
        f"❓ {config.QUIZ1_TIME:%H:%M} — 2 вопроса\n"
        f"🔁 {config.REVIEW_TIME:%H:%M} — карточки (интервальное повторение)\n"
        f"❓ {config.QUIZ2_TIME:%H:%M} — ещё 3 вопроса\n"
        f"🌇 {config.SUMMARY_TIME:%H:%M} — итоги дня и speaking-задание\n"
        "👹 Суббота — босс-тест недели\n\n"
        "За ответы получаешь XP, за дни без пропусков — серию 🔥. "
        "В любой момент: /phrases — разговорник с готовыми фразами для кафе, офиса, аэропорта и т. д.\n\n"
        + (f"Курс уже идёт — неделя {content.course_progress(db.today())['week']}. Жми «Урок дня»!"
           if started else f"🚀 Старт курса: <b>{start:%d.%m.%Y}</b> (понедельник). Пока загляни в /plan.")
    )
    await update.message.reply_text(text, reply_markup=_main_kb())
    emit_bg("user_started", chat.id)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    await update.message.reply_text(
        "<b>Команды</b>\n"
        "/today — урок дня\n/quiz — следующий вопрос\n/review — карточки слов\n"
        "/boss — босс-тест недели (сб)\n/speaking — speaking-задание недели\n"
        "/phrases — разговорник: фразы для живых ситуаций\n"
        "/words — мои слова\n/progress — прогресс\n/plan — план курса\n"
        "/pause, /resume — пауза напоминаний\n/cancel — отменить ввод ответа",
        reply_markup=_main_kb(),
    )


async def cmd_today(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        await deliver_lesson(context, update.effective_chat.id)


async def cmd_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        await _quiz_entry(context, update.effective_chat.id)


async def cmd_review(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        await send_card(context, update.effective_chat.id, intro=True)


async def cmd_boss(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        await start_boss(context, update.effective_chat.id)


async def cmd_speaking(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        await start_speaking(context, update.effective_chat.id)


async def cmd_phrases(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        await phrasebook_menu(context, update.effective_chat.id)


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    db.set_state(update.effective_chat.id, None)
    await update.message.reply_text("Ок, отменено.", reply_markup=_main_kb())


async def cmd_progress(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        await _send(context, update.effective_chat.id, progress_text(update.effective_chat.id), _main_kb())


async def cmd_plan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        await _send(context, update.effective_chat.id, plan_text())


async def cmd_words(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    chat_id = update.effective_chat.id
    rows = db.all_words(chat_id)
    stats = db.word_stats(chat_id)
    lines = [f"📚 <b>Словарь:</b> {stats['total']} слов · выучено {stats['learned']} · к повторению {stats['due']}\n"]
    for r in rows[:40]:
        mark = "🟢" if r["box"] >= db.LEARNED_BOX else ("🟡" if r["box"] >= 3 else "🔴")
        lines.append(f"{mark} <b>{esc(r['word'])}</b> — {esc(r['translation'])}")
    if len(rows) > 40:
        lines.append(f"… и ещё {len(rows) - 40}")
    lines.append("\n🔴 новое · 🟡 запоминается · 🟢 выучено")
    await update.message.reply_text("\n".join(lines))


async def cmd_pause(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        db.set_paused(update.effective_chat.id, True)
        await update.message.reply_text("⏸ Напоминания на паузе. Вернуться: /resume\n(Серия 🔥 при пропуске учебного дня сгорит.)")


async def cmd_resume(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        db.set_paused(update.effective_chat.id, False)
        await update.message.reply_text("▶️ Снова в строю! Напоминания включены.", reply_markup=_main_kb())


# =====================================================================
# Урок дня
# =====================================================================

def lesson_text(day: dict, idx: int) -> str:
    w = content.week_info(idx)
    total = config.TOTAL_WEEKS * 6
    words = "\n".join(
        f"• <b>{esc(x[0])}</b> [{esc(x[1])}] — {esc(x[2])}\n   <i>{esc(x[3])}</i> — {esc(x[4])}"
        for x in day["words"]
    ) or "— сегодня без новых слов, повторяем изученные (/review)"
    weekday = content.WEEKDAYS_RU[idx % 6]
    return (
        f"☀️ <b>{weekday} · день {idx + 1}/{total} · неделя {w['week']} · {w['level']}</b>\n"
        f"🎯 Тема недели: <b>{esc(w['title'])}</b>\n\n"
        f"📌 <b>{esc(day['topic'])}</b>\n{esc(day['tip'])}\n\n"
        f"🆕 <b>Слова дня</b>\n{words}\n\n"
        f"📚 <b>По книгам:</b> {esc(w['books'])}\n"
        f"🗣 <b>Speaking недели:</b> {esc(w['speaking'])}\n\n"
        f"⏰ {config.QUIZ1_TIME:%H:%M} и {config.QUIZ2_TIME:%H:%M} — вопросы, "
        f"{config.REVIEW_TIME:%H:%M} — карточки, {config.SUMMARY_TIME:%H:%M} — итоги."
    )


async def deliver_lesson(context, chat_id: int, scheduled: bool = False) -> None:
    d = db.today()
    idx = content.study_day_index(d)
    if idx is None:
        if d < config.COURSE_START:
            await _send(context, chat_id, f"🚀 Курс стартует {config.COURSE_START:%d.%m.%Y}. А пока — /plan и /phrases.")
        else:
            await _send(context, chat_id, "😌 Воскресенье — выходной. Можно повторить слова (/review) или полистать разговорник (/phrases).")
        return
    if idx >= config.TOTAL_WEEKS * 6:
        await _send(context, chat_id, "🎓 Курс завершён! Продолжай повторять слова (/review) и говорить вслух каждый день.")
        return
    row = db.get_daily(chat_id, d, idx)
    if not row["lesson_sent"]:
        await context.bot.send_chat_action(chat_id, "typing")
    day = await content.ensure_day(idx, chat_id)
    first_time = not row["lesson_sent"]
    if first_time:
        db.add_words(chat_id, day["words"])
        db.save_quiz(chat_id, d, "q", content.build_quiz(chat_id, day, config.QUESTIONS_PER_DAY))
        db.update_daily(chat_id, d, lesson_sent=1)
        emit_bg("lesson_sent", chat_id, day_index=idx, topic=day["topic"], words=[w[0] for w in day["words"]])
    kb_rows = [[Btn("▶️ Вопросы прямо сейчас", callback_data="more|q")],
               [Btn("🔁 Карточки", callback_data="rv"), Btn("🗣 Разговорник", callback_data="phr")]]
    if idx % 6 == 5:
        kb_rows.insert(0, [Btn("👹 Босс-тест недели", callback_data="boss")])
    await _send(context, chat_id, lesson_text(day, idx), Kb(kb_rows))
    if first_time and not db.load_quiz(chat_id, d, "q"):
        await maybe_complete_day(context, chat_id, d)  # день без вопросов закрывается самим уроком


# =====================================================================
# Вопросы (квиз дня и босс-тест)
# =====================================================================

_CONTRACTIONS = {
    "i'm": "i am", "you're": "you are", "we're": "we are", "they're": "they are", "he's": "he is",
    "she's": "she is", "it's": "it is", "what's": "what is", "isn't": "is not", "aren't": "are not",
    "don't": "do not", "doesn't": "does not", "didn't": "did not", "can't": "cannot", "won't": "will not",
    "i've": "i have", "i'll": "i will", "wasn't": "was not", "weren't": "were not", "haven't": "have not",
    "hasn't": "has not", "that's": "that is", "there's": "there is", "let's": "let us",
}


def normalize(s: str) -> str:
    s = s.lower().replace("’", "'").replace("`", "'")
    s = re.sub(r"[.,!?;:\"«»]", " ", s)
    words = [_CONTRACTIONS.get(w, w) for w in s.split()]
    return " ".join(" ".join(words).split())


def _question_text(q: dict, i: int, total: int, kind: str) -> str:
    head = f"👹 <b>Босс {i + 1}/{total}</b>" if kind == "b" else f"❓ <b>Вопрос {i + 1}/{total}</b>"
    body = esc(q["q"])
    if q["type"] == "text":
        body += "\n\n✍️ <i>Напиши ответ сообщением</i>"
    return f"{head}\n\n{body}"


async def send_question(context, chat_id: int, kind: str, d: date, i: int, qs: list[dict]) -> None:
    q = qs[i]
    tag = d.strftime("%Y%m%d")
    if q["type"] == "mc":
        kb = Kb([[Btn(opt, callback_data=f"a|{kind}|{i}|{j}|{tag}")] for j, opt in enumerate(q["options"])])
        if db.get_state(chat_id)[0] == "answer":
            db.set_state(chat_id, None)
    else:
        kb = Kb([[Btn("🤷 Не знаю", callback_data=f"x|{kind}|{i}|{tag}")]])
        db.set_state(chat_id, "answer", {"kind": kind, "i": i, "date": d.isoformat()})
    await _send(context, chat_id, _question_text(q, i, len(qs), kind), kb)


async def send_next_question(context, chat_id: int, kind: str = "q", upto: int | None = None) -> str:
    """Отправляет следующий неотвеченный вопрос. Возвращает 'sent' | 'block_done' | 'all_done' | 'empty'."""
    d = db.today()
    qs = db.load_quiz(chat_id, d, kind)
    if not qs:
        return "empty"
    answered = db.answered_keys(chat_id, d)
    for i in range(len(qs)):
        if f"{kind}{i}" in answered:
            continue
        if upto is not None and i >= upto:
            return "block_done"
        await send_question(context, chat_id, kind, d, i, qs)
        return "sent"
    return "all_done"


async def _quiz_entry(context, chat_id: int) -> None:
    d = db.today()
    row = db.get_daily(chat_id, d, content.study_day_index(d))
    if not row["lesson_sent"]:
        await deliver_lesson(context, chat_id)
    status = await send_next_question(context, chat_id, "q")
    if status == "all_done":
        await _send(context, chat_id, "✅ Все вопросы дня уже сделаны! Хочешь ещё практики — /review или /phrases.")


async def _after_answer(context, chat_id: int, kind: str, d: date, i: int, correct: bool) -> None:
    db.add_xp(chat_id, XP_CORRECT if correct else XP_WRONG)
    qs = db.load_quiz(chat_id, d, kind)
    if d != db.today():
        return
    if kind == "b":
        if len(db.answered_keys(chat_id, d) & {f"b{j}" for j in range(len(qs))}) >= len(qs):
            await finish_boss(context, chat_id, d, len(qs))
        else:
            await send_next_question(context, chat_id, "b")
        return
    # Ежедневные вопросы: после 2-го до 15:00 — пауза до следующего блока
    if i + 1 == 2 and _now().time() < config.QUIZ2_TIME and len(qs) > 2:
        answered = db.answered_keys(chat_id, d)
        if f"q{i + 1}" not in answered:
            await _send(context, chat_id,
                        f"👍 Блок готов! Следующие вопросы пришлю в {config.QUIZ2_TIME:%H:%M}.",
                        Kb([[Btn("➡️ Продолжить сейчас", callback_data="more|q")]]))
            return
    status = await send_next_question(context, chat_id, "q")
    if status == "all_done":
        await maybe_complete_day(context, chat_id, d)


def _grade_text(q: dict, text: str) -> bool:
    norm = normalize(text)
    return any(norm == normalize(a) for a in q.get("answers", []))


def _result_text(q: dict, correct: bool, user_answer: str, feedback: str = "") -> str:
    if correct:
        head = random.choice(["✅ Correct!", "✅ Well done!", "✅ Great!", "✅ Exactly!"]) + f" +{XP_CORRECT} XP"
    else:
        right = q["options"][q["answer"]] if q["type"] == "mc" else (q.get("answers") or ["—"])[0]
        head = f"❌ Не совсем. Правильно: <b>{esc(right)}</b>"
    parts = [f"<i>{esc(q['q'])}</i>", f"Твой ответ: {esc(user_answer)}", head]
    if feedback:
        parts.append(f"💡 {esc(feedback)}")
    elif q.get("explain"):
        parts.append(f"💡 {esc(q['explain'])}")
    return "\n".join(parts)


async def on_answer_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    chat_id = query.message.chat.id
    parts = query.data.split("|")
    if parts[0] == "a":
        _, kind, i, j, tag = parts
        i, j = int(i), int(j)
    else:  # "x" — не знаю
        _, kind, i, tag = parts
        i, j = int(i), -1
    d = datetime.strptime(tag, "%Y%m%d").date()
    qs = db.load_quiz(chat_id, d, kind)
    if i >= len(qs):
        await query.answer("Вопрос устарел")
        return
    q = qs[i]
    correct = q["type"] == "mc" and j == q["answer"]
    user_answer = q["options"][j] if j >= 0 else "🤷 не знаю"
    if not db.record_answer(chat_id, d, f"{kind}{i}", correct, user_answer):
        await query.answer("Ответ на этот вопрос уже засчитан 😉")
        return
    if parts[0] == "x":
        db.set_state(chat_id, None)
    await query.answer("✅" if correct else "❌")
    await query.edit_message_text(_result_text(q, correct, user_answer))
    await _after_answer(context, chat_id, kind, d, i, correct)


async def maybe_complete_day(context, chat_id: int, d: date) -> None:
    row = db.get_daily(chat_id, d)
    qs = db.load_quiz(chat_id, d, "q")
    if not row["lesson_sent"] or row["q_answered"] < len(qs) or row["completed"]:
        return
    first, streak = db.mark_day_completed(chat_id, d)
    if not first:
        return
    xp = db.add_xp(chat_id, XP_DAY)
    perfect = row["q_correct"] >= len(qs) > 0
    text = (
        f"🎉 <b>День закрыт!</b> {row['q_correct']}/{len(qs)} верно · +{XP_DAY} XP\n"
        f"🔥 Серия: <b>{streak}</b> {'день' if streak == 1 else 'дн.'} подряд\n"
        f"⭐ Всего XP: {xp} · {level_title(xp)}"
    )
    await _send(context, chat_id, text)
    emit_bg("day_completed", chat_id, date=d.isoformat(), correct=row["q_correct"], total=len(qs), streak=streak, xp=xp)
    if perfect:
        await _grant(context, chat_id, "perfect_day")
    await _announce_achievements(context, chat_id)


# ---------- босс-тест ----------

async def start_boss(context, chat_id: int) -> None:
    d = db.today()
    idx = content.study_day_index(d)
    if idx is None or idx % 6 != 5:
        await _send(context, chat_id, "👹 Босс-тест открывается по субботам. Пока тренируйся: /quiz, /review.")
        return
    qs = db.load_quiz(chat_id, d, "b")
    if not qs:
        qs = content.build_boss(chat_id, idx)
        if not qs:
            await _send(context, chat_id, "Пока не из чего собрать босс-тест — сначала пройди уроки недели.")
            return
        db.save_quiz(chat_id, d, "b", qs)
        await _send(context, chat_id, f"👹 <b>БОСС НЕДЕЛИ</b>\n{len(qs)} вопросов. Набери 70%, чтобы победить и получить +{XP_BOSS} XP!")
    status = await send_next_question(context, chat_id, "b")
    if status == "all_done":
        ok, n = db.boss_score(chat_id, d)
        await _send(context, chat_id, f"Босс этой недели уже пройден: {ok}/{n}.")


async def finish_boss(context, chat_id: int, d: date, total: int) -> None:
    ok, n = db.boss_score(chat_id, d)
    db.update_daily(chat_id, d, boss_done=1)
    if ok / max(total, 1) >= 0.7:
        xp = db.add_xp(chat_id, XP_BOSS)
        await _send(context, chat_id, f"🏆 <b>Босс повержен!</b> {ok}/{total} · +{XP_BOSS} XP (всего {xp})")
        await _grant(context, chat_id, "boss_1")
        with db.tx() as c:
            wins = c.execute("SELECT COUNT(*) n FROM daily WHERE chat_id=? AND boss_done=1", (chat_id,)).fetchone()["n"]
        if wins >= 10:
            await _grant(context, chat_id, "boss_10")
    else:
        await _send(context, chat_id, f"💪 {ok}/{total}. Босс пока устоял — повтори слова недели (/review) и правила из урока. В следующую субботу получится!")
    emit_bg("boss_finished", chat_id, date=d.isoformat(), correct=ok, total=total)


# =====================================================================
# Карточки (интервальное повторение)
# =====================================================================

async def send_card(context, chat_id: int, intro: bool = False) -> None:
    due = db.due_words(chat_id, limit=50)
    if not due:
        stats = db.word_stats(chat_id)
        msg = "🎉 Все слова повторены! Новые карточки появятся завтра." if stats["total"] else \
            "Словарь пока пуст — слова появятся с первым уроком."
        await _send(context, chat_id, msg)
        return
    w = due[0]
    direction = random.choice(["en", "ru"]) if w["box"] >= 2 else "en"
    front = f"<b>{esc(w['word'])}</b> [{esc(w['ipa'] or '')}]" if direction == "en" else f"<b>{esc(w['translation'])}</b>"
    hint = "Вспомни перевод 🤔" if direction == "en" else "Вспомни английское слово 🤔"
    head = f"🔁 <b>Карточки</b> · к повторению: {len(due)}\n\n" if intro else f"🔁 Осталось: {len(due)}\n\n"
    await _send(context, chat_id, f"{head}{front}\n<i>{hint}</i>",
                Kb([[Btn("👀 Показать", callback_data=f"r|s|{w['rowid']}")]]))


def _card_back(w) -> str:
    ex = f"\n<i>{esc(w['example'])}</i>\n{esc(w['example_ru'] or '')}" if w["example"] else ""
    return f"<b>{esc(w['word'])}</b> [{esc(w['ipa'] or '')}] — {esc(w['translation'])}{ex}"


async def on_card_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    chat_id = query.message.chat.id
    _, action, rowid = query.data.split("|")
    w = db.word_by_rowid(chat_id, int(rowid))
    if not w:
        await query.answer("Карточка не найдена")
        return
    if action == "s":
        await query.answer()
        await query.edit_message_text(
            _card_back(w),
            reply_markup=Kb([[Btn("✅ Знал", callback_data=f"r|y|{rowid}"), Btn("❌ Не знал", callback_data=f"r|n|{rowid}")]]),
        )
        return
    if w["due"] > db.today().isoformat():
        await query.answer("Уже повторено 😉")
        return
    knew = action == "y"
    box = db.review_word(chat_id, w["word"], knew)
    db.inc_daily(chat_id, db.today(), "reviewed")
    db.add_xp(chat_id, XP_CARD)
    await query.answer("+3 XP")
    status = f"✅ уровень {box}/6" if knew else "🔄 вернётся завтра"
    await query.edit_message_text(f"{_card_back(w)}\n\n{status}")
    await send_card(context, chat_id)


# =====================================================================
# Speaking и разговорник
# =====================================================================

def _current_week(d: date) -> dict:
    p = content.course_progress(d)
    return content.week_info(max(p["day_index"], 0))


async def start_speaking(context, chat_id: int) -> None:
    w = _current_week(db.today())
    db.set_state(chat_id, "speaking", {"week": w["week"]})
    size = "3–5 предложений" if w["level"] in ("A1", "A2") else "6–10 предложений"
    await _send(context, chat_id,
                f"🎤 <b>Speaking-задание недели</b>\n{esc(w['speaking'])}\n\n"
                "1️⃣ Скажи это вслух, лучше запиши себя на диктофон.\n"
                f"2️⃣ Напиши текст сюда ({size}).\n"
                "3️⃣ Я пришлю образец и чек-лист для самопроверки.\n/cancel — отмена")


async def _finish_speaking(update: Update, context, chat_id: int, payload: dict) -> None:
    d = db.today()
    first = not db.get_daily(chat_id, d)["speaking_done"]
    db.update_daily(chat_id, d, speaking_done=1)
    xp = db.add_xp(chat_id, XP_SPEAK) if first else db.get_user(chat_id)["xp"]
    w = content.weeks()[min(int(payload.get("week", 1)), len(content.weeks())) - 1]
    sample = w.get("speaking_sample")
    lines = [f"✅ Принято!{f' +{XP_SPEAK} XP (всего {xp})' if first else ''}\n",
             "🔎 <b>Проверь себя:</b>",
             f"• Грамматика недели: <b>{esc(w['grammar'])}</b> — использована верно?",
             "• В каждом предложении есть глагол (am/is/are или обычный глагол)?",
             "• Артикли a/an/the перед существительными на месте?",
             "• Он/она/оно → глагол с -s (he works)?" if w["level"] in ("A1", "A2") else
             "• Есть связки (because, but, however, so)?"]
    if sample:
        lines.append(f"\n📝 <b>Образец:</b>\n<i>{esc(sample)}</i>")
    lines.append("\n🗣 Теперь прочитай свой текст вслух 3 раза — с каждым разом быстрее.")
    await update.message.reply_text("\n".join(lines))
    with db.tx() as c:
        n = c.execute("SELECT COUNT(*) n FROM daily WHERE chat_id=? AND speaking_done=1", (chat_id,)).fetchone()["n"]
    if n >= 10:
        await _grant(context, chat_id, "speaking_10")
    emit_bg("speaking_done", chat_id, date=d.isoformat())


async def phrasebook_menu(context, chat_id: int) -> None:
    rows, row = [], []
    for code, sc in content.phrasebook().items():
        row.append(Btn(sc["title"], callback_data=f"p|{code}|-1"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    await _send(context, chat_id, "🗣 <b>Разговорник</b>\nГотовые фразы для живых ситуаций. Выбери тему:", Kb(rows))


async def on_phrase_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """p|code|-1 — список фраз; p|code|i — тренировка: русская фраза → показать английскую."""
    query = update.callback_query
    chat_id = query.message.chat.id
    _, code, i = query.data.split("|")
    i = int(i)
    sc = content.phrasebook().get(code)
    await query.answer()
    if not sc:
        return
    phrases = sc["phrases"]
    if i == -1:
        text = f"<b>{esc(sc['title'])}</b>\n\n" + "\n".join(
            f"• <b>{esc(en)}</b>\n   {esc(ru)}" for en, ru in phrases
        ) + "\n\n🗣 Прочитай каждую фразу вслух 3 раза."
        await _send(context, chat_id, text, Kb([[Btn("🧠 Проверь себя", callback_data=f"p|{code}|0")]]))
        return
    if i % 2 == 0:  # показываем русскую фразу
        n = i // 2
        if n >= len(phrases):
            db.add_xp(chat_id, XP_PHRASES)
            await _send(context, chat_id, f"🎉 Разговорник «{esc(sc['title'])}» пройден! +{XP_PHRASES} XP",
                        Kb([[Btn("🗣 Другие темы", callback_data="phr")]]))
            return
        await _send(context, chat_id, f"🧠 {n + 1}/{len(phrases)}\nКак сказать по-английски?\n\n<b>{esc(phrases[n][1])}</b>\n\n<i>Скажи вслух, потом проверь</i>",
                    Kb([[Btn("👀 Проверить", callback_data=f"p|{code}|{i + 1}")]]))
    else:  # показываем ответ
        n = i // 2
        await query.edit_message_text(f"🧠 {n + 1}/{len(phrases)}\n{esc(phrases[n][1])}\n→ <b>{esc(phrases[n][0])}</b>",
                                      reply_markup=Kb([[Btn("➡️ Дальше", callback_data=f"p|{code}|{i + 1}")]]))


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update) or not update.message or not update.message.text:
        return
    chat_id = update.effective_chat.id
    text = update.message.text.strip()
    mode, payload = db.get_state(chat_id)

    if mode == "answer":
        d = date.fromisoformat(payload["date"])
        kind, i = payload["kind"], payload["i"]
        qs = db.load_quiz(chat_id, d, kind)
        db.set_state(chat_id, None)
        if i >= len(qs):
            return
        q = qs[i]
        correct = _grade_text(q, text)
        if not db.record_answer(chat_id, d, f"{kind}{i}", correct, text):
            await update.message.reply_text("Ответ на этот вопрос уже засчитан 😉")
            return
        await update.message.reply_text(_result_text(q, correct, text))
        await _after_answer(context, chat_id, kind, d, i, correct)
        return

    if mode == "speaking":
        db.set_state(chat_id, None)
        await _finish_speaking(update, context, chat_id, payload)
        return

    await update.message.reply_text("Выбери, чем займёмся 👇", reply_markup=_main_kb())


# =====================================================================
# Прогресс и план
# =====================================================================

def progress_text(chat_id: int) -> str:
    user = db.get_user(chat_id)
    if not user:
        return "Сначала нажми /start"
    stats = db.word_stats(chat_id)
    p = content.course_progress(db.today())
    nxt = _next_rank(user["xp"])
    rank_line = f"до «{nxt[1]}» — {nxt[0] - user['xp']} XP" if nxt else "максимальный ранг!"
    ach = db.achievements(chat_id)
    week = content.week_info(max(p["day_index"], 0))
    return (
        f"📊 <b>Прогресс</b>\n\n"
        f"🏷 {level_title(user['xp'])} · ⭐ {user['xp']} XP ({rank_line})\n"
        f"🔥 Серия: {user['streak']} (рекорд {user['best_streak']})\n"
        f"✅ Закрыто дней: {db.days_completed(chat_id)}\n\n"
        f"📚 Слова: {stats['total']} · выучено {stats['learned']} · к повторению {stats['due']}\n\n"
        f"🗺 Курс: неделя {max(p['week'], 0)}/{config.TOTAL_WEEKS} · {week['level']}\n"
        f"{_bar(p['percent'])} {p['percent']}%\n"
        f"🏁 Финиш: {date.fromisoformat(p['end_date']):%d.%m.%Y}\n\n"
        f"🏅 Достижения: {len(ach)}/{len(ACHIEVEMENTS)}\n"
        + ("\n".join(ACHIEVEMENTS[a] for a in ach if a in ACHIEVEMENTS) or "пока нет — всё впереди!")
    )


def plan_text() -> str:
    d = db.today()
    p = content.course_progress(d)
    cur_week = max(p["week"], 1)
    lines = ["🗺 <b>План курса</b>\n"]
    for lvl, info in content.levels().items():
        a, b = info["weeks"]
        start = content.date_of_index((a - 1) * 6)
        end = content.date_of_index(b * 6 - 1)
        mark = "👉 " if a <= cur_week <= b else ("✅ " if cur_week > b else "")
        lines.append(f"{mark}<b>{lvl}</b> · недели {a}–{b} · {start:%d.%m}–{end:%d.%m.%Y}")
    lines.append("\n<b>Ближайшие недели:</b>")
    for w in content.weeks()[cur_week - 1: cur_week + 2]:
        lines.append(f"• <b>Неделя {w['week']} ({w['level']}): {esc(w['title'])}</b>\n"
                     f"  грамматика: {esc(w['grammar'])}\n  лексика: {esc(w['vocab'])}\n  📚 {esc(w['books'])}")
    return "\n".join(lines)


# =====================================================================
# Кнопки общего назначения
# =====================================================================

async def on_menu_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    chat_id = query.message.chat.id
    data = query.data
    await query.answer()
    if data == "lesson":
        await deliver_lesson(context, chat_id)
    elif data == "more|q":
        await _quiz_entry(context, chat_id)
    elif data == "rv":
        await send_card(context, chat_id, intro=True)
    elif data == "phr":
        await phrasebook_menu(context, chat_id)
    elif data == "progress":
        await _send(context, chat_id, progress_text(chat_id), _main_kb())
    elif data == "plan":
        await _send(context, chat_id, plan_text())
    elif data == "boss":
        await start_boss(context, chat_id)
    elif data == "sp":
        await start_speaking(context, chat_id)


# =====================================================================
# Задания по расписанию
# =====================================================================

async def _for_each_user(context, fn) -> None:
    for chat_id in db.active_users():
        try:
            await fn(context, chat_id)
        except Exception:  # noqa: BLE001 — один пользователь не должен ломать рассылку
            log.exception("job failed for %s", chat_id)


async def job_lesson(context: ContextTypes.DEFAULT_TYPE) -> None:
    async def run(ctx, chat_id):
        if db.reset_streak_if_missed(chat_id, db.today()):
            await _send(ctx, chat_id, "🥶 Вчера день пропущен — серия сгорела. Ничего, начинаем новую прямо сейчас!")
        await deliver_lesson(ctx, chat_id, scheduled=True)
    await _for_each_user(context, run)


async def job_quiz1(context: ContextTypes.DEFAULT_TYPE) -> None:
    async def run(ctx, chat_id):
        if content.study_day_index(db.today()) is None:
            return
        row = db.get_daily(chat_id, db.today())
        if not row["lesson_sent"]:
            await deliver_lesson(ctx, chat_id)
        await _send(ctx, chat_id, "⏰ <b>Перерыв на английский!</b> 2 вопроса — 2 минуты 💪")
        await send_next_question(ctx, chat_id, "q", upto=2)
    await _for_each_user(context, run)


async def job_review(context: ContextTypes.DEFAULT_TYPE) -> None:
    async def run(ctx, chat_id):
        if content.study_day_index(db.today()) is None or not db.word_stats(chat_id)["due"]:
            return
        await send_card(ctx, chat_id, intro=True)
    await _for_each_user(context, run)


async def job_quiz2(context: ContextTypes.DEFAULT_TYPE) -> None:
    async def run(ctx, chat_id):
        if content.study_day_index(db.today()) is None:
            return
        status = await send_next_question(ctx, chat_id, "q")
        if status == "sent":
            await _send(ctx, chat_id, "☝️ Вторая порция вопросов дня. Осилишь все без ошибок? 🎯")
    await _for_each_user(context, run)


async def job_summary(context: ContextTypes.DEFAULT_TYPE) -> None:
    async def run(ctx, chat_id):
        d = db.today()
        idx = content.study_day_index(d)
        if idx is None:
            return
        row = db.get_daily(chat_id, d, idx)
        qs = db.load_quiz(chat_id, d, "q")
        user = db.get_user(chat_id)
        def mark(ok): return "✅" if ok else "⬜"
        lines = [
            "🌇 <b>Итоги дня</b>\n",
            f"{mark(row['lesson_sent'])} Урок дня",
            f"{mark(qs and row['q_answered'] >= len(qs))} Вопросы: {row['q_answered']}/{len(qs)} (верно {row['q_correct']})",
            f"{mark(row['reviewed'] > 0)} Карточки: {row['reviewed']}",
            f"{mark(row['speaking_done'])} Speaking-задание",
            f"\n🔥 Серия: {user['streak']} · ⭐ {user['xp']} XP",
        ]
        kb = []
        if not row["completed"]:
            lines.append("\nДень ещё не закрыт — доделай вопросы, чтобы сохранить серию 🔥")
            kb.append([Btn("❓ Доделать вопросы", callback_data="more|q")])
        if not row["speaking_done"]:
            kb.append([Btn("🎤 Speaking-задание", callback_data="sp")])
        if idx % 6 == 5:
            with db.tx() as c:
                week_rows = c.execute(
                    "SELECT COUNT(*) n, COALESCE(SUM(completed),0) done FROM daily WHERE chat_id=? AND day_index BETWEEN ? AND ?",
                    (chat_id, idx - 5, idx),
                ).fetchone()
            lines.append(f"\n📅 <b>Неделя {idx // 6 + 1} позади!</b> Закрыто дней: {week_rows['done']}/6. "
                         "Завтра отдых, в понедельник — новая тема.")
            if not row["boss_done"]:
                kb.insert(0, [Btn("👹 Босс-тест недели", callback_data="boss")])
        await _send(ctx, chat_id, "\n".join(lines), Kb(kb) if kb else None)
        emit_bg("daily_summary", chat_id, date=d.isoformat(), completed=bool(row["completed"]),
                answered=row["q_answered"], correct=row["q_correct"], reviewed=row["reviewed"])
    await _for_each_user(context, run)
