"""English tutor bot (apps/english-bot) -> Personal OS.

Pull-only: the bot exposes /api/progress and /api/history (Bearer token). Every pass
marks the "🇬🇧 English" habit for each study day the bot reports as completed, mirrors
the bot's streak onto the habit and keeps a small progress snapshot on the integration
row for the settings card and the morning digest. Nothing is written to the bot.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set
from urllib.parse import urlparse
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.domains.planner.models import Habit, HabitLog
from src.integrations.crypto import AESGCMCryptoService
from src.integrations.models import Integration, OAuthCredential

PROVIDER = "english_bot"
HABIT_TITLE = "🇬🇧 English"
HISTORY_DAYS = 60


class EnglishBotError(Exception):
    """The bot could not be reached or refused the token (message is shown to the user)."""


class EnglishBotClient:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.token = token

    async def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"{self.base_url}{path}", params=params, headers={"Authorization": f"Bearer {self.token}"}
                )
        except httpx.HTTPError as ex:
            raise EnglishBotError(f"бот недоступен по адресу {self.base_url}") from ex
        if resp.status_code == 401:
            raise EnglishBotError("бот отклонил API-токен")
        if resp.status_code == 404:
            raise EnglishBotError("в боте ещё нет пользователя — отправьте ему /start")
        if resp.status_code >= 400:
            raise EnglishBotError(f"бот ответил HTTP {resp.status_code}")
        return resp.json()

    async def progress(self) -> Dict[str, Any]:
        return await self._get("/api/progress")

    async def history(self, days: int = HISTORY_DAYS) -> List[Dict[str, Any]]:
        return await self._get("/api/history", {"days": days})

    async def today(self) -> Dict[str, Any]:
        return await self._get("/api/today")


# ------------------------------------------------------------------ pure helpers (unit-tested)

def normalize_base_url(raw: str) -> str:
    url = raw.strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise EnglishBotError("адрес бота должен начинаться с http:// или https://")
    return url


def completed_dates(history: Iterable[Dict[str, Any]]) -> Set[date]:
    out: Set[date] = set()
    for row in history:
        if row.get("completed") and row.get("date"):
            out.add(date.fromisoformat(row["date"]))
    return out


def dates_to_log(completed: Set[date], logged: Set[date]) -> List[date]:
    return sorted(completed - logged)


def make_snapshot(progress: Dict[str, Any], today: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    course = progress.get("course") or {}
    words = progress.get("words") or {}
    snap: Dict[str, Any] = {
        "xp": progress.get("xp", 0),
        "rank": progress.get("rank"),
        "streak": progress.get("streak", 0),
        "best_streak": progress.get("best_streak", 0),
        "days_completed": progress.get("days_completed", 0),
        "words_total": words.get("total", 0),
        "words_learned": words.get("learned", 0),
        "words_due": words.get("due", 0),
        "week": course.get("week", 0),
        "percent": course.get("percent", 0),
        "end_date": course.get("end_date"),
    }
    if today:
        week = today.get("week") or {}
        lesson = today.get("lesson") or {}
        tasks = today.get("tasks") or {}
        questions = tasks.get("questions") or {}
        snap.update({
            "date": today.get("date"),
            "study_day": bool(today.get("study_day")),
            "level": week.get("level"),
            "week_title": week.get("title"),
            "topic": lesson.get("topic"),
            "today_completed": bool(tasks.get("completed")),
            "questions_answered": questions.get("answered", 0),
            "questions_total": questions.get("total", 0),
        })
    return snap


def digest_line(snap: Optional[Dict[str, Any]], today: date) -> Optional[str]:
    """One line for the morning digest; None on Sundays/before the course or without data."""
    if not snap or today.weekday() == 6 or not snap.get("week"):
        return None
    parts = [f"неделя {snap['week']}" + (f" ({snap['level']})" if snap.get("level") else "")]
    if snap.get("streak"):
        parts.append(f"серия {snap['streak']} 🔥")
    if snap.get("words_due"):
        parts.append(f"слов к повторению: {snap['words_due']}")
    return "🇬🇧 English: " + " · ".join(parts)


# ------------------------------------------------------------------ service

class EnglishBotService:
    def __init__(self) -> None:
        self.crypto = AESGCMCryptoService()

    async def _integration(self, session: AsyncSession, workspace_id: UUID) -> Optional[Integration]:
        return (await session.execute(
            select(Integration).where(Integration.workspace_id == workspace_id, Integration.provider == PROVIDER)
        )).scalars().first()

    async def _client(self, session: AsyncSession, integration: Integration) -> EnglishBotClient:
        cred = (await session.execute(
            select(OAuthCredential).where(OAuthCredential.integration_id == integration.id)
        )).scalar_one_or_none()
        if cred is None:
            raise EnglishBotError("не найден API-токен бота — подключите заново")
        return EnglishBotClient(integration.config["base_url"], self.crypto.decrypt_token(cred))

    async def _habit(self, session: AsyncSession, workspace_id: UUID, habit_id: Optional[str]) -> Habit:
        habit = None
        if habit_id:
            habit = (await session.execute(
                select(Habit).where(Habit.id == UUID(habit_id), Habit.workspace_id == workspace_id)
            )).scalar_one_or_none()
        if habit is None:
            habit = (await session.execute(
                select(Habit).where(Habit.workspace_id == workspace_id, Habit.title == HABIT_TITLE,
                                    Habit.is_archived.is_(False))
            )).scalars().first()
        if habit is None:
            habit = Habit(id=uuid4(), workspace_id=workspace_id, title=HABIT_TITLE,
                          description="Урок, вопросы и карточки в боте английского (Пн–Сб)",
                          frequency_type="daily", target_count=1)
            session.add(habit)
            await session.flush()
        return habit

    async def connect(self, session: AsyncSession, workspace_id: UUID, base_url: str, token: str) -> Dict[str, Any]:
        url = normalize_base_url(base_url)
        token = token.strip()
        client = EnglishBotClient(url, token)
        progress = await client.progress()  # validates address + token before anything is stored

        integration = await self._integration(session, workspace_id)
        habit = await self._habit(session, workspace_id, (integration.config or {}).get("habit_id") if integration else None)
        config = {"base_url": url, "habit_id": str(habit.id), "snapshot": make_snapshot(progress, None)}
        if integration is None:
            integration = Integration(id=uuid4(), workspace_id=workspace_id, provider=PROVIDER,
                                      status="connected", config=config)
            session.add(integration)
            await session.flush()
        else:
            integration.status, integration.config, integration.sync_error = "connected", config, None

        enc = self.crypto.encrypt_token(token)
        cred = (await session.execute(
            select(OAuthCredential).where(OAuthCredential.integration_id == integration.id)
        )).scalar_one_or_none()
        if cred is None:
            session.add(OAuthCredential(id=uuid4(), workspace_id=workspace_id, integration_id=integration.id,
                                        encrypted_access_token=enc["ciphertext"], iv_access=enc["iv"],
                                        tag_access=enc["tag"], key_version=1))
        else:
            cred.encrypted_access_token, cred.iv_access, cred.tag_access = enc["ciphertext"], enc["iv"], enc["tag"]
        await session.flush()
        await self.sync(session, workspace_id)
        await session.commit()
        return await self.status(session, workspace_id)

    async def status(self, session: AsyncSession, workspace_id: UUID) -> Dict[str, Any]:
        integration = await self._integration(session, workspace_id)
        if integration is None:
            return {"status": "disconnected"}
        cfg = integration.config or {}
        return {
            "status": integration.status,
            "base_url": cfg.get("base_url"),
            "habit_id": cfg.get("habit_id"),
            "progress": cfg.get("snapshot"),
            "last_synced_at": integration.last_synced_at.isoformat() if integration.last_synced_at else None,
            "sync_error": integration.sync_error,
        }

    async def disconnect(self, session: AsyncSession, workspace_id: UUID) -> None:
        integration = await self._integration(session, workspace_id)
        if integration is not None:
            await session.delete(integration)  # credentials cascade; the habit and its history stay
            await session.commit()

    async def sync(self, session: AsyncSession, workspace_id: UUID) -> int:
        """Pull progress; returns how many new habit days were logged. Raises EnglishBotError."""
        integration = await self._integration(session, workspace_id)
        if integration is None or integration.status != "connected":
            return 0
        client = await self._client(session, integration)
        progress = await client.progress()
        history = await client.history()
        try:
            today = await client.today()
        except EnglishBotError:
            today = None

        cfg = dict(integration.config or {})
        habit = await self._habit(session, workspace_id, cfg.get("habit_id"))
        since = datetime.now(timezone.utc).date() - timedelta(days=HISTORY_DAYS + 1)
        logged = set((await session.execute(
            select(HabitLog.logged_date).where(HabitLog.workspace_id == workspace_id, HabitLog.habit_id == habit.id,
                                               HabitLog.logged_date >= since)
        )).scalars().all())
        new_days = dates_to_log(completed_dates(history), logged)
        for d in new_days:
            session.add(HabitLog(workspace_id=workspace_id, habit_id=habit.id, logged_date=d,
                                 count=habit.target_count, notes="english-bot"))
        habit.current_streak = int(progress.get("streak") or 0)
        habit.best_streak = max(habit.best_streak, int(progress.get("best_streak") or 0), habit.current_streak)

        cfg.update({"habit_id": str(habit.id), "snapshot": make_snapshot(progress, today)})
        integration.config = cfg  # reassign: JSONB changes are not tracked in place
        integration.last_synced_at = datetime.now(timezone.utc)
        integration.sync_error = None
        await session.flush()
        return len(new_days)


english_bot_service = EnglishBotService()
