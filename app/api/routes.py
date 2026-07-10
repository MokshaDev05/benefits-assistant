"""
API routes for the Benefits Assistant.

Authentication:
  Phase 1 uses a development-only X-Employee-ID HTTP header.
  The employee ID is extracted from the header ONLY — never from the JSON body or user prompt.
  Requests without this header are rejected with 401.

  In Phase 3, replace the header extraction logic with IAP JWT validation
  or a verified identity token.  The graph state accepts employee_id from
  any trusted source; only the extraction mechanism changes.

Endpoints:
  GET  /health         — application and provider status
  POST /api/v1/chat    — main chat endpoint
"""
from __future__ import annotations

import logging
import time
import uuid

from fastapi import APIRouter, Header, HTTPException, status

from app.config import settings
from app.graph.workflow import get_compiled_graph
from app.models.requests import ChatRequest
from app.models.responses import ChatResponse, ErrorResponse, GuardrailsResponse, HealthResponse
from app.observability.logging import log_request_complete, log_request_start
from app.providers.model_provider import get_model_provider
from app.services.policy_retrieval import get_policy_retriever

logger = logging.getLogger(__name__)

router = APIRouter()

# ── Dev-only auth header name ──────────────────────────────────────────────────
# This header simulates authenticated identity for Phase 1 local development.
# It is NOT secure for production use.  See README for explanation.
_AUTH_HEADER = "x-employee-id"


def _extract_employee_id(x_employee_id: str | None) -> str | None:
    """
    Extract the authenticated employee ID from the development-only header.

    Phase 3: replace with IAP principal or JWT claim extraction.
    The returned value is the single source of truth for employee identity
    throughout the entire graph — never trust a value from the request body.
    """
    if not x_employee_id or not x_employee_id.strip():
        return None
    return x_employee_id.strip()


# ── Health endpoint ────────────────────────────────────────────────────────────


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """
    Return application and provider health.
    Does not expose credentials, API keys, or internal configuration values.
    """
    provider = get_model_provider()
    retriever = get_policy_retriever()
    return HealthResponse(
        status="ok",
        app=settings.APP_NAME,
        version=settings.VERSION,
        environment=settings.APP_ENV,
        model_provider=provider.name,
        model_provider_status=provider.status,
        retrieval_provider=retriever.name,
        retrieval_provider_status=retriever.status,
    )


# ── Chat endpoint ──────────────────────────────────────────────────────────────


@router.post(
    "/chat",
    response_model=ChatResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Missing or invalid authentication context"},
        422: {"model": ErrorResponse, "description": "Request validation error"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    },
)
async def chat(
    request: ChatRequest,
    x_employee_id: str | None = Header(default=None),
) -> ChatResponse:
    """
    Submit a benefits question on behalf of the authenticated employee.

    Authentication: supply your employee ID in the X-Employee-ID header.
    This is a development-only mechanism — see README for security notes.

    The employee ID in the header is the ONLY source of identity used by the
    agent.  Mentioning another employee ID or name in the message body will
    not grant access to their records.
    """
    request_id = str(uuid.uuid4())[:12]
    t_start = time.perf_counter()

    # ── Extract authenticated identity ─────────────────────────────────────────
    employee_id = _extract_employee_id(x_employee_id)

    log_request_start(request_id, request.thread_id, employee_id or "(none)", request.message)

    if not employee_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error": "Authentication required",
                "detail": (
                    "Include your employee ID in the X-Employee-ID header. "
                    "This is a development-only authentication mechanism."
                ),
                "request_id": request_id,
            },
        )

    # ── Build initial graph state ──────────────────────────────────────────────
    initial_state = {
        "request_id": request_id,
        "thread_id": request.thread_id,
        "employee_id": employee_id,   # from trusted header — never from prompt
        "message": request.message,
        "citations": [],
        "errors": [],
    }

    # ── Run the LangGraph workflow ─────────────────────────────────────────────
    # Use a per-request thread key in the checkpointer so each invocation
    # starts with clean state.  Each benefit query is stateless — there is no
    # meaningful carry-over of payroll_result or intent between turns.
    # The user-visible thread_id is returned in the response for client tracking.
    graph = get_compiled_graph()
    config = {"configurable": {"thread_id": f"{request.thread_id}:{request_id}"}}

    try:
        final_state: dict = await graph.ainvoke(initial_state, config=config)
    except Exception as exc:
        logger.error("Graph execution error request_id=%s: %s", request_id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "Internal server error",
                "detail": "The request could not be processed.",
                "request_id": request_id,
            },
        )

    # ── Extract results ────────────────────────────────────────────────────────
    guardrail_raw = final_state.get("guardrail_result") or {}
    guardrails = GuardrailsResponse(
        authorized=guardrail_raw.get("authorized", True),
        pii_masked=guardrail_raw.get("pii_masked", False),
        grounded=guardrail_raw.get("grounded", True),
        flags=guardrail_raw.get("flags", []),
    )

    total_ms = int((time.perf_counter() - t_start) * 1000)
    timing = final_state.get("timing") or {}
    timing["total_ms"] = total_ms

    route = final_state.get("route") or final_state.get("intent") or "unknown"

    log_request_complete(
        request_id=request_id,
        route=route,
        total_ms=total_ms,
        success=guardrails.authorized,
        guardrail_flags=guardrails.flags,
        timing=timing,
    )

    return ChatResponse(
        request_id=request_id,
        thread_id=request.thread_id,
        answer=final_state.get("final_response") or "No response generated.",
        route=route,
        citations=final_state.get("citations") or [],
        guardrails=guardrails,
        model_provider=final_state.get("model_provider"),
        timing_ms=timing,
    )
