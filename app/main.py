"""Benefits Assistant — FastAPI application entry point."""
from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.config import settings
from app.observability.logging import configure_logging

configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info(
        "Starting %s v%s (env=%s)", settings.APP_NAME, settings.VERSION, settings.APP_ENV
    )
    # Warm up providers and repositories at startup so first request is fast.
    from app.providers.model_provider import get_model_provider
    from app.repositories.employee_repository import get_employee_repository
    from app.services.policy_retrieval import get_policy_retriever

    get_employee_repository()
    get_policy_retriever()
    provider = get_model_provider()
    logger.info("Model provider: %s (%s)", provider.name, provider.status)

    yield

    logger.info("Shutting down %s", settings.APP_NAME)


app = FastAPI(
    title=settings.APP_NAME,
    description=(
        "Phase 1 MVP — Enterprise Multi-Agent Benefits Assistant.\n\n"
        "Handles direct-deposit and payroll questions using a LangGraph supervisor "
        "with a Payroll Specialist and Policy Specialist.\n\n"
        "**Authentication (Phase 1 only):** pass your employee ID in the "
        "`X-Employee-ID` header. This is a development-only mechanism and is "
        "not suitable for production use.\n\n"
        "Powered by a local deterministic fallback (default) or Google Gemini "
        "when credentials are configured. All mock data is fictional."
    ),
    version=settings.VERSION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

from app.api.routes import router  # noqa: E402

app.include_router(router, prefix="/api/v1")


@app.middleware("http")
async def request_logger(request: Request, call_next):
    request_id = str(uuid.uuid4())[:8]
    t0 = time.perf_counter()
    response: Response = await call_next(request)
    duration_ms = int((time.perf_counter() - t0) * 1000)
    logger.info(
        "%s %s → %d (%dms) [%s]",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
        request_id,
    )
    response.headers["X-Request-Id"] = request_id
    return response


@app.get("/", include_in_schema=False)
async def root():
    return JSONResponse(
        {
            "app": settings.APP_NAME,
            "version": settings.VERSION,
            "docs": "/docs",
            "health": "/api/v1/health",
        }
    )
