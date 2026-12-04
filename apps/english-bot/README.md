# english-bot — Telegram-репетитор английского

Бот ведёт тебя по курсу из [COURSE.md](COURSE.md) (55 недель, A1 → C1). Каждый учебный день (Пн–Сб) он присылает урок, вопросы и карточки, подводит итоги и раз в неделю устраивает босс-тест. Бот работает без ИИ и внешних сервисов: весь учебный материал лежит в файлах. Всё это доступно personal-os через API.

## Возможности
- ☀️ **09:00 урок дня**: правило + 5 слов (транскрипция, пример, перевод), ссылки на страницы книг
- ❓ **11:00 и 15:00 вопросы**: 5 в день, с кнопками или ответом текстом. Переводы проверяются по списку правильных вариантов (сокращения вроде I'm = I am засчитываются)
- 🔁 **13:00 карточки**: интервальное повторение по Лейтнеру (1 → 2 → 4 → 8 → 16 → 45 дней), в обе стороны
- 🌇 **17:30 итоги**: чек-лист дня, speaking-задание недели: образец ответа и чек-лист для самопроверки
- 👹 **Суббота — босс-тест** недели: 10 вопросов, нужно 70%
- 🗣 **/phrases — разговорник**: 8 ситуаций (кафе, аэропорт, отель, офис, small talk, дорога, магазин, помощь), по 8 фраз, с режимом «проверь себя»
- 🎮 Геймификация: XP, ранги (Новичок → Fluent), серия дней 🔥, 12 достижений
- 🔌 **Интеграция с personal-os**: REST API, iCal-лента расписания и исходящий вебхук с событиями

Готовые уроки: недели 1–4 лежат в `data/content.json`, недели 5–8 — в `data/lessons/week_05.json` … `week_08.json` (2 месяца, до 30.01.2027). Следующие недели добавляются такими же файлами `week_NN.json`. Если урока на какой-то день ещё нет, бот присылает день повторения по теме недели и не ломает расписание.

## В составе Personal OS (рекомендуется)

Бот лежит в монорепозитории `apps/english-bot` и запускается вместе с Personal OS:

```bash
cd deploy/selfhost
# в .env: ENGLISH_BOT_TOKEN, ENGLISH_BOT_OWNER_CHAT_ID, ENGLISH_BOT_API_TOKEN (openssl rand -hex 24)
docker compose --profile quick --profile english up -d --build   # или --profile tunnel
```

1. Напиши боту `/start` в Telegram.
2. Personal OS → Настройки → Интеграции → «Английский»: адрес `http://english_bot:8085` и тот же `ENGLISH_BOT_API_TOKEN`.

Что делает Personal OS (каждые 10 минут, `ENGLISH_SYNC_INTERVAL_SECONDS`):
- закрытые в боте учебные дни отмечают привычку **🇬🇧 English** на дашборде, серия привычки равна серии в боте;
- утренняя сводка показывает строку `🇬🇧 English: неделя N (A1) · серия N 🔥 · слов к повторению: N`;
- если бот недоступен или токен неверный, это попадает в «⚠️ Требует внимания» утренней сводки.

## 📱 Mini App

Приложение внутри Telegram: кнопка «📱 Учёба» у поля ввода и «📱 Открыть приложение» в меню бота.
Вкладки: **Сегодня** (задания дня, серия, XP), **Урок** (правило, слова с озвучкой 🔊), **Карточки**
(переворачиваются, «знал/не знал»), **Фразы** (разговорник с режимом «проверь себя»), **Прогресс**
(календарь дней, путь A1→C1, достижения) и экран вопросов дня. Всё пишется в ту же базу, что и чат.

- Страница: `/app/` на сервере бота (`webapp/index.html`), API: `/miniapp/api/*` с подписью Telegram (initData).
- Telegram открывает Mini App только по **HTTPS**. В Personal OS шлюз nginx отдаёт её по адресу
  `https://<твой хост>/english/app/`. Со своим доменом задай `ENGLISH_WEBAPP_URL`, с quick tunnel ничего
  задавать не нужно: бот сам узнаёт новый адрес trycloudflare и обновляет кнопку.
- Отдельно от Personal OS: `WEBAPP_URL=https://…/app/` (любой HTTPS-прокси до порта 8085).
- Озвучка работает через синтез речи телефона (Web Speech API): если голоса нет, установи английский
  голос в настройках системы.

## Отдельно, без Personal OS

```bash
# 1. Создай бота у @BotFather → получишь TELEGRAM_TOKEN. Свой chat_id узнай у @userinfobot.
git clone <repo> /opt/english-bot && cd /opt/english-bot
python3 -m venv .venv          # нужен Python 3.10+ && .venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env      # TELEGRAM_TOKEN, OWNER_CHAT_ID, API_TOKEN

# 2. Проверка
.venv/bin/python -m bot                # напиши боту /start

# 3. Автозапуск (systemd)
sudo useradd -r -s /usr/sbin/nologin englishbot && sudo chown -R englishbot /opt/english-bot
sudo cp deploy/english-bot.service /etc/systemd/system/
sudo systemctl enable --now english-bot && journalctl -u english-bot -f
```

Или через Docker: `docker build -t english-bot . && docker run -d --env-file .env -v $PWD/data:/app/data -p 127.0.0.1:8085:8085 english-bot` (в `.env` для Docker укажи `API_HOST=0.0.0.0`).


## Команды
`/today` урок · `/quiz` вопрос · `/review` карточки · `/boss` босс-тест · `/speaking` задание · `/phrases` разговорник · `/words` словарь · `/progress` прогресс · `/plan` план · `/pause` `/resume` · `/help`

## Интеграция с personal-os

### 1. API бота (personal-os забирает данные)
Авторизация: `Authorization: Bearer $API_TOKEN` (или `?token=`). По умолчанию API слушает `127.0.0.1:8085`. Если personal-os на том же сервере, обращайся к `http://127.0.0.1:8085`.

| Метод | Что возвращает |
|---|---|
| `GET /api/health` | `{ok, ai}` (без токена) |
| `GET /api/today` | урок дня, слова, статус задач (урок / вопросы / карточки / speaking / закрыт), расписание на сегодня |
| `GET /api/progress` | XP, ранг, серия, словарь (всего / выучено / к повторению), % курса, достижения |
| `GET /api/history?days=30` | статистика по дням |
| `GET /api/schedule?days=7` | блоки занятий с `start` / `end` (ISO), чтобы показать их в ежедневнике |
| `GET /api/calendar.ics?token=…` | iCal-лента занятий на 8 недель: подписка из любого календаря |
| `GET /api/plan` | весь план курса по неделям |

Пример:
```bash
curl -H "Authorization: Bearer $API_TOKEN" http://127.0.0.1:8085/api/today
```

### 2. Вебхук (бот сам сообщает в personal-os)
Задай `PERSONAL_OS_WEBHOOK_URL`, и бот будет POST-ить события:
```json
{"source":"english-bot","event":"day_completed","chat_id":123,"ts":"2027-01-11T15:20:03+05:00",
 "data":{"date":"2027-01-11","correct":5,"total":5,"streak":6,"xp":840}}
```
События: `user_started`, `lesson_sent`, `day_completed`, `daily_summary`, `boss_finished`, `speaking_done`, `achievement`.
Если задан `PERSONAL_OS_WEBHOOK_SECRET`, в заголовке `X-Signature` приходит `hex(HMAC-SHA256(secret, raw_body))`. Проверяй подпись на стороне personal-os.

## Структура
```
bot/__main__.py     запуск, расписание (JobQueue, Пн–Сб)
bot/handlers.py     команды, кнопки, квизы, карточки, speaking, разговорник, ежедневные рассылки
bot/content.py      календарь курса, уроки, сборка квизов
bot/db.py           SQLite: пользователь, словарь + интервальное повторение, прогресс
bot/integration.py  HTTP API + вебхук для personal-os
data/content.json   план 55 недель + уроки недель 1–4 + образцы speaking
data/lessons/       уроки недель 5+ (week_05.json …)
data/phrasebook.json разговорник
```
