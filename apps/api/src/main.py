"""FastAPI application factory, lifecycle events, middlewares and router registrations."""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator, Dict

from fastapi import FastAPI, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from src.config import settings
from src.db.session import engine, tenant_engine
from src.domains.ai_advisor.router import router as ai_advisor_router
from src.domains.calendar.router import router as calendar_router
from src.domains.dashboard.router import router as dashboard_router
from src.domains.finance.router import router as finance_router
from src.domains.identity.router import router as identity_router
from src.domains.knowledge.router import router as knowledge_router
from src.domains.notifications.router import router as notifications_router
from src.domains.planner.router import router as planner_router
from src.domains.projects.router import (
    goals_router,
    milestones_router,
    router as projects_router,
)
from src.domains.tasks.router import (
    attachments_router,
    kanban_router,
    router as tasks_router,
)
from src.integrations.github.router import router as github_router
from src.integrations.english.router import router as english_router
from src.integrations.google_calendar.router import router as google_router
from src.integrations.telegram.router import (
    integrations_telegram_router,
    telegram_account_router,
    router as telegram_router,
)
from src.shared.exceptions import DomainError, domain_error_handler
from src.shared.outbox import outbox_relay
from src.ws.router import router as ws_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
# httpx logs every request URL at INFO; Telegram URLs contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("personal_os.api")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application startup and graceful shutdown lifecycle."""
    logger.info("Starting up Personal OS API [%s]...", settings.environment)

    # 1. Check Database connection readiness
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        logger.info("Database connection verified successfully.")
    except Exception as ex:
        logger.warning("Database connection check failed during startup (offline/test mode?): %s", ex)

    # 2. Start background Outbox Relay worker
    try:
        await outbox_relay.start()
    except Exception as ex:
        logger.warning("Failed to start outbox relay: %s", ex)

    # 3. Deliver due planner reminders to Telegram
    try:
        from src.integrations.telegram.reminders import reminder_dispatcher
        await reminder_dispatcher.start()
    except Exception as ex:
        logger.warning("Failed to start reminder dispatcher: %s", ex)

    # 4. Follow a Cloudflare Quick Tunnel URL (self-hosting without a domain)
    try:
        from src.integrations.telegram.public_url import public_url_watcher
        if public_url_watcher is not None:
            await public_url_watcher.start()
    except Exception as ex:
        logger.warning("Failed to start public URL watcher: %s", ex)

    # 4a. Pull Google Calendar changes periodically (push channels need a stable URL)
    try:
        from src.integrations.google_calendar.scheduler import calendar_sync_scheduler
        await calendar_sync_scheduler.start()
    except Exception as ex:
        logger.warning("Failed to start calendar auto-sync: %s", ex)

    # 4e. GitHub issues -> tasks for projects linked to repositories
    try:
        from src.integrations.github.scheduler import github_issues_scheduler
        await github_issues_scheduler.start()
    except Exception as ex:
        logger.warning("Failed to start GitHub issues sync: %s", ex)

    # 4f. English tutor bot progress -> "English" habit
    try:
        from src.integrations.english.scheduler import english_sync_scheduler
        await english_sync_scheduler.start()
    except Exception as ex:
        logger.warning("Failed to start English bot sync: %s", ex)

    # 4c. Morning/evening digests and calendar event reminders in Telegram
    try:
        from src.integrations.telegram.daily import daily_loop
        await daily_loop.start()
    except Exception as ex:
        logger.warning("Failed to start daily loop: %s", ex)

    # 4d. Voice messages: fetch the speech model in the background (once; kept in a volume)
    if settings.voice_enabled and settings.environment == "production":
        from src.integrations.telegram.voice import warm_up

        app.state.voice_warm_up = asyncio.create_task(warm_up())

    # 4b. Bank notices read from users' own Telegram accounts (opt-in)
    try:
        from src.integrations.telegram.bank_listener import bank_listener_manager
        await bank_listener_manager.start()
    except Exception as ex:
        logger.warning("Failed to start bank listener: %s", ex)

    # 5. Start Telegram background poller (for local/dev environments)
    try:
        from src.integrations.telegram.poller import telegram_poller
        await telegram_poller.start()
    except Exception as ex:
        logger.warning("Failed to start telegram poller: %s", ex)

    yield

    # Shutdown sequence
    logger.info("Shutting down Personal OS API...")
    try:
        from src.integrations.telegram.reminders import reminder_dispatcher
        await reminder_dispatcher.stop()
        from src.integrations.telegram.bank_listener import bank_listener_manager
        await bank_listener_manager.stop()
        from src.integrations.google_calendar.scheduler import calendar_sync_scheduler
        await calendar_sync_scheduler.stop()
        from src.integrations.github.scheduler import github_issues_scheduler
        await github_issues_scheduler.stop()
        from src.integrations.english.scheduler import english_sync_scheduler
        await english_sync_scheduler.stop()
        from src.integrations.telegram.daily import daily_loop
        await daily_loop.stop()
        from src.integrations.telegram.public_url import public_url_watcher
        if public_url_watcher is not None:
            await public_url_watcher.stop()
    except Exception as ex:
        logger.warning("Error stopping reminder dispatcher: %s", ex)
    try:
        from src.integrations.telegram.poller import telegram_poller
        await telegram_poller.stop()
    except Exception as ex:
        logger.warning("Error stopping telegram poller: %s", ex)

    try:
        await outbox_relay.stop()
    except Exception as ex:
        logger.warning("Error stopping outbox relay: %s", ex)

    await engine.dispose()
    if tenant_engine is not engine:
        await tenant_engine.dispose()
    logger.info("Cleanup completed. Engine disposed.")


def create_app() -> FastAPI:
    """Build and configure the FastAPI application instance."""
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Modular monolith REST and WebSocket API for Personal OS",
        lifespan=lifespan,
        docs_url="/docs" if settings.api_docs_enabled else None,
        redoc_url="/redoc" if settings.api_docs_enabled else None,
        openapi_url="/openapi.json" if settings.api_docs_enabled else None,
    )

    # 1. CORS Middleware
    origins = (
        settings.cors_origins
        if isinstance(settings.cors_origins, list)
        else [settings.cors_origins]
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["ETag", "Idempotency-Key", "X-Workspace-Id"],
    )

    # 2. RFC 9457 Problem Details Exception Handler
    app.add_exception_handler(DomainError, domain_error_handler)

    # 3. Health check routes (Liveness and Readiness)
    @app.get("/health", tags=["system"], status_code=status.HTTP_200_OK)
    @app.get("/v1/health", tags=["system"], status_code=status.HTTP_200_OK)
    @app.get("/v1/health/live", tags=["system"], status_code=status.HTTP_200_OK)
    async def liveness_check() -> Dict[str, str]:
        """Liveness check: process is running and accepting HTTP requests."""
        return {
            "status": "healthy",
            "app": settings.app_name,
            "version": settings.app_version,
            "environment": settings.environment,
        }

    @app.get("/v1/health/ready", tags=["system"], status_code=status.HTTP_200_OK)
    async def readiness_check(response: Response) -> Dict[str, Any]:
        """Readiness check: validates core infrastructure dependencies (DB, Redis, Crypto)."""
        checks: Dict[str, Any] = {"database": "ok", "redis": "ok", "crypto": "ok"}
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception as ex:
            logger.error("Readiness: database check failed: %s", ex)
            checks["database"] = "error"
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "not_ready", "checks": checks}

        # Redis connection check (fail-closed in staging/production, degraded in dev)
        try:
            import redis.asyncio as aioredis
            r = aioredis.from_url(settings.redis_url, decode_responses=True)
            await r.ping()
            await r.aclose()
        except Exception as ex:
            logger.error("Readiness: redis check failed: %s", ex)
            if settings.environment in ("staging", "production"):
                checks["redis"] = "error"
                response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
                return {"status": "not_ready", "checks": checks}
            checks["redis"] = "degraded (dev fallback)"

        from src.integrations.crypto import crypto_service
        if not crypto_service or not crypto_service._key:
            checks["crypto"] = "missing_secret_key"
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "not_ready", "checks": checks}

        return {"status": "ready", "checks": checks}


    # 4. Include Domain Routers with /v1 Prefix
    v1_prefix = settings.api_v1_prefix  # "/v1"

    app.include_router(identity_router, prefix=v1_prefix)
    app.include_router(tasks_router, prefix=v1_prefix)
    app.include_router(attachments_router, prefix=v1_prefix)
    app.include_router(kanban_router, prefix=v1_prefix)
    app.include_router(projects_router, prefix=v1_prefix)
    app.include_router(goals_router, prefix=v1_prefix)
    app.include_router(milestones_router, prefix=v1_prefix)
    app.include_router(calendar_router, prefix=v1_prefix)
    app.include_router(finance_router, prefix=v1_prefix)
    app.include_router(knowledge_router, prefix=v1_prefix)
    app.include_router(notifications_router, prefix=v1_prefix)
    app.include_router(planner_router, prefix=v1_prefix)
    app.include_router(ai_advisor_router, prefix=v1_prefix)
    app.include_router(dashboard_router, prefix=v1_prefix)
    app.include_router(google_router, prefix=v1_prefix)
    app.include_router(github_router, prefix=v1_prefix)
    app.include_router(english_router, prefix=v1_prefix)
    app.include_router(integrations_telegram_router, prefix=v1_prefix)
    app.include_router(telegram_account_router, prefix=v1_prefix)
    app.include_router(telegram_router, prefix=v1_prefix)
    app.include_router(telegram_router)  # Support root webhook URLs from Telegram Bot API
    app.include_router(ws_router, prefix=v1_prefix)

    return app


app = create_app()
