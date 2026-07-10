"""
Structured logging for the Benefits Assistant.

Emits key-value structured log records that map cleanly to Cloud Logging
JSON payload fields (Phase 4). Locally they are human-readable.

NEVER log: full account numbers, routing numbers, secrets, raw auth headers,
or complete sensitive tool payloads.
"""
from __future__ import annotations

import logging
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)


def configure_logging() -> None:
    """Configure root logger based on APP_ENV and LOG_LEVEL."""
    level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-8s %(name)-40s %(message)s",
    )


def log_request_start(request_id: str, thread_id: str, employee_id: str, message_preview: str) -> None:
    logger.info(
        "request.start request_id=%s thread_id=%s employee_id=%s message=%.60r",
        request_id,
        thread_id,
        employee_id,
        message_preview,
    )


def log_node_enter(request_id: str, node: str) -> None:
    logger.debug("node.enter request_id=%s node=%s", request_id, node)


def log_node_exit(request_id: str, node: str, elapsed_ms: int) -> None:
    logger.debug("node.exit request_id=%s node=%s elapsed_ms=%d", request_id, node, elapsed_ms)


def log_route_decision(request_id: str, intent: str, route: str, reasoning: str) -> None:
    logger.info(
        "routing.decision request_id=%s intent=%s route=%s reasoning=%.80r",
        request_id,
        intent,
        route,
        reasoning,
    )


def log_guardrail_event(request_id: str, event: str, detail: str) -> None:
    logger.warning("guardrail.event request_id=%s event=%s detail=%.80r", request_id, event, detail)


def log_tool_call(request_id: str, tool: str, employee_id: str) -> None:
    logger.info("tool.call request_id=%s tool=%s employee_id=%s", request_id, tool, employee_id)


def log_tool_error(request_id: str, tool: str, error: str) -> None:
    logger.error("tool.error request_id=%s tool=%s error=%.120r", request_id, tool, error)


def log_request_complete(
    request_id: str,
    route: str,
    total_ms: int,
    success: bool,
    guardrail_flags: list[str],
    timing: dict[str, Any],
) -> None:
    logger.info(
        "request.complete request_id=%s route=%s total_ms=%d success=%s "
        "guardrail_flags=%s timing=%s",
        request_id,
        route,
        total_ms,
        success,
        guardrail_flags,
        timing,
    )
