"""English tutor bot integration router: connect, status, manual sync, disconnect."""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.domains.identity.models import Workspace
from src.integrations.english.service import EnglishBotError, english_bot_service
from src.shared.deps import get_db_session, get_workspace

router = APIRouter(prefix="/integrations/english", tags=["english-integration"])


class EnglishConnectRequest(BaseModel):
    base_url: str = Field(min_length=8, max_length=300, description="Bot API address, e.g. http://english_bot:8085")
    token: str = Field(min_length=8, max_length=300, description="API_TOKEN from the bot's environment")


@router.post("/connect", summary="Connect the English tutor bot")
async def connect_english(
    body: EnglishConnectRequest,
    session: AsyncSession = Depends(get_db_session),
    workspace: Workspace = Depends(get_workspace),
) -> Dict[str, Any]:
    try:
        return await english_bot_service.connect(session, workspace.id, body.base_url, body.token)
    except EnglishBotError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Не удалось подключить: {e}")


@router.get("/status", summary="English bot connection status and progress")
async def english_status(
    session: AsyncSession = Depends(get_db_session),
    workspace: Workspace = Depends(get_workspace),
) -> Dict[str, Any]:
    return await english_bot_service.status(session, workspace.id)


@router.post("/sync", summary="Pull progress from the English bot now")
async def english_sync(
    session: AsyncSession = Depends(get_db_session),
    workspace: Workspace = Depends(get_workspace),
) -> Dict[str, Any]:
    try:
        logged = await english_bot_service.sync(session, workspace.id)
        await session.commit()
    except EnglishBotError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Синхронизация не удалась: {e}")
    return {"logged_days": logged, **(await english_bot_service.status(session, workspace.id))}


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, summary="Disconnect the English bot")
async def disconnect_english(
    session: AsyncSession = Depends(get_db_session),
    workspace: Workspace = Depends(get_workspace),
) -> None:
    await english_bot_service.disconnect(session, workspace.id)
