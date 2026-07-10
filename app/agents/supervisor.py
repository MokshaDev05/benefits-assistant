"""
Supervisor agent node.

Responsibilities:
  1. Apply deterministic cross-employee access check (no LLM).
  2. Apply deterministic full-account-number request check (no LLM).
  3. Classify intent using the model provider (local fallback or Gemini).
  4. Set intent and route fields so conditional edges select the next node.
  5. Record routing decision to structured log.

The supervisor NEVER generates a final answer.  It only classifies and routes.
"""
from __future__ import annotations

import logging
import time

from app.graph.state import BenefitsState
from app.guardrails.guardrails import cross_employee_guard, full_account_number_guard
from app.observability.logging import log_route_decision
from app.providers.model_provider import get_model_provider
from app.repositories.employee_repository import get_employee_repository

logger = logging.getLogger(__name__)


def supervisor_node(state: BenefitsState) -> dict:
    t0 = time.perf_counter()
    request_id = state.get("request_id", "")
    employee_id = state.get("employee_id", "")
    message = state.get("message", "")

    existing_timing: dict = state.get("timing") or {}

    # ── Guard 1: full account number requested (deterministic) ─────────────────
    acct_guard = full_account_number_guard(message)
    if acct_guard.should_refuse:
        log_route_decision(request_id, "unauthorized", "output_guardrail", "full-account-requested")
        return {
            "intent": "unauthorized",
            "route": "output_guardrail",
            "guardrail_result": {
                **acct_guard.to_dict(),
                "refusal_message": acct_guard.refusal_message,
            },
            "timing": {**existing_timing, "supervisor_ms": int((time.perf_counter() - t0) * 1000)},
        }

    # ── Guard 2: cross-employee access (deterministic) ─────────────────────────
    repo = get_employee_repository()
    all_ids = repo.all_ids()
    all_names = repo.all_names()
    cross_guard = cross_employee_guard(message, employee_id, all_ids, all_names)
    if cross_guard.should_refuse:
        log_route_decision(request_id, "unauthorized", "output_guardrail", "cross-employee")
        return {
            "intent": "unauthorized",
            "route": "output_guardrail",
            "guardrail_result": {
                **cross_guard.to_dict(),
                "refusal_message": cross_guard.refusal_message,
            },
            "timing": {**existing_timing, "supervisor_ms": int((time.perf_counter() - t0) * 1000)},
        }

    # ── Classification: use model provider ────────────────────────────────────
    provider = get_model_provider()
    try:
        classification, model_ms = provider.classify_intent(message)
        intent = classification.intent
        reasoning = classification.reasoning
    except Exception as exc:
        logger.error("Supervisor: model classification error: %s", exc)
        intent = "unsupported"
        reasoning = f"classification-error: {exc}"
        model_ms = 0

    log_route_decision(request_id, intent, intent, reasoning)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "intent": intent,
        "route": intent,
        "model_provider": provider.name,
        "timing": {**existing_timing, "supervisor_ms": elapsed_ms, "supervisor_model_ms": model_ms},
    }
