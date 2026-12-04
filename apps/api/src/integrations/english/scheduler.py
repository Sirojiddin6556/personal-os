"""Periodic pull of English bot progress into the "🇬🇧 English" habit for every connected workspace."""

import asyncio
import logging
from typing import List, Optional
from uuid import UUID

from sqlalchemy import select

from src.config import settings
from src.db.session import TENANT_INFO_KEY, async_session_factory, set_tenant_context
from src.integrations.english.service import PROVIDER, EnglishBotError, english_bot_service
from src.integrations.models import Integration

logger = logging.getLogger("personal_os.english")


async def connected_workspaces() -> List[UUID]:
    async with async_session_factory() as session:
        res = await session.execute(
            select(Integration.workspace_id)
            .where(Integration.provider == PROVIDER, Integration.status == "connected")
            .distinct()
        )
        return list(res.scalars().all())


async def sync_workspace(workspace_id: UUID) -> int:
    async with async_session_factory() as session:
        session.sync_session.info[TENANT_INFO_KEY] = str(workspace_id)
        await set_tenant_context(session, workspace_id)
        try:
            logged = await english_bot_service.sync(session, workspace_id)
            await session.commit()
            return logged
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            await session.rollback()
            # Outcome on the integration row: the morning digest lists it (src/integrations/health.py).
            integ = (await session.execute(
                select(Integration).where(Integration.workspace_id == workspace_id, Integration.provider == PROVIDER)
            )).scalars().first()
            if integ is not None:
                integ.sync_error = str(ex) if isinstance(ex, EnglishBotError) else "ошибка синхронизации"
                await session.commit()
            raise


async def sync_all() -> None:
    for workspace_id in await connected_workspaces():
        try:
            logged = await sync_workspace(workspace_id)
            if logged:
                logger.info("English bot: %d new habit day(s) for %s", logged, workspace_id)
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            logger.warning("English bot sync failed for workspace %s: %s", workspace_id, ex)


class EnglishSyncScheduler:
    def __init__(self, interval: float):
        self.interval = interval
        self._task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        if self.interval <= 0 or self._task is not None:
            return
        self._task = asyncio.create_task(self._loop())
        logger.info("English bot sync started (every %ss).", self.interval)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(60)
        while True:
            try:
                await sync_all()
            except asyncio.CancelledError:
                raise
            except Exception as ex:
                logger.warning("English bot sync pass failed: %s", ex)
            await asyncio.sleep(self.interval)


english_sync_scheduler = EnglishSyncScheduler(settings.english_sync_interval_seconds)
