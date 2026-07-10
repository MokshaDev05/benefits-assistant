"""
LangGraph workflow for the Benefits Assistant.

Node execution order:
  START
    → context_validation         (verify employee exists; reject unknown IDs)
    → supervisor                 (classify intent; deterministic cross-employee check)
    → payroll_specialist?        (if intent is "payroll" or "both")
    → policy_specialist?         (if intent is "policy" or "both")
    → output_guardrail           (PII mask, cite check, synthesize response)
  END

Routing decisions:
  - After context_validation:  error → output_guardrail | ok → supervisor
  - After supervisor:          unauthorized/unsupported → output_guardrail
                               payroll → payroll_specialist
                               policy  → policy_specialist
                               both    → payroll_specialist
  - After payroll_specialist:  both    → policy_specialist | else → output_guardrail
  - After policy_specialist:   always  → output_guardrail
  - After output_guardrail:    always  → END

The MemorySaver checkpointer enables thread-scoped short-term memory.
Phase 1 uses an in-memory checkpointer; replace with PostgresSaver or
RedisSaver in Phase 3.
"""
from __future__ import annotations

import logging
import time

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.agents.payroll_specialist import payroll_specialist_node
from app.agents.policy_specialist import policy_specialist_node
from app.agents.supervisor import supervisor_node
from app.graph.state import BenefitsState
from app.guardrails.guardrails import GuardrailResult, run_output_guardrails
from app.observability.logging import log_node_enter, log_node_exit
from app.providers.model_provider import get_model_provider

logger = logging.getLogger(__name__)


# ── Node: context_validation ───────────────────────────────────────────────────


def context_validation_node(state: BenefitsState) -> dict:
    """Verify the authenticated employee exists in the repository."""
    t0 = time.perf_counter()
    request_id = state.get("request_id", "")
    employee_id = state.get("employee_id", "")
    log_node_enter(request_id, "context_validation")

    from app.repositories.employee_repository import get_employee_repository

    errors: list[str] = []
    intent: str | None = None

    if not employee_id:
        errors.append("missing-employee-id")
        intent = "error"
    elif not get_employee_repository().exists(employee_id):
        errors.append(f"employee-not-found: {employee_id}")
        intent = "error"

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    log_node_exit(request_id, "context_validation", elapsed_ms)

    result: dict = {"timing": {"context_validation_ms": elapsed_ms}, "errors": errors}
    if intent:
        result["intent"] = intent
    return result


# ── Node: output_guardrail ─────────────────────────────────────────────────────


def output_guardrail_node(state: BenefitsState) -> dict:
    """
    Final node: apply output guardrails and synthesize the response.

    For refused/unsupported intents, return the pre-set refusal message.
    For legitimate requests, call the model provider to synthesize the answer,
    then run PII masking and citation enforcement.
    """
    t0 = time.perf_counter()
    request_id = state.get("request_id", "")
    log_node_enter(request_id, "output_guardrail")

    intent = state.get("intent", "unsupported")
    message = state.get("message", "")
    payroll_result = state.get("payroll_result")
    policy_result = state.get("policy_result")

    # ── Case 1: pre-computed refusal (unauthorized / error) ───────────────────
    existing_guardrail = state.get("guardrail_result") or {}
    if existing_guardrail.get("refusal_message"):
        final_response = existing_guardrail["refusal_message"]
        guardrail_result = GuardrailResult(
            authorized=False,
            flags=existing_guardrail.get("flags", []),
            refusal_message=final_response,
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        existing_timing: dict = state.get("timing") or {}
        log_node_exit(request_id, "output_guardrail", elapsed_ms)
        return {
            "final_response": final_response,
            "guardrail_result": guardrail_result.to_dict(),
            "timing": {**existing_timing, "output_guardrail_ms": elapsed_ms},
        }

    # ── Case 2: validation or context error ───────────────────────────────────
    if intent in ("error",):
        final_response = (
            "Unable to locate your employee record. "
            "Please verify your employee ID or contact HR for assistance."
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        existing_timing = state.get("timing") or {}
        log_node_exit(request_id, "output_guardrail", elapsed_ms)
        return {
            "final_response": final_response,
            "guardrail_result": GuardrailResult(
                authorized=False, flags=["employee-not-found"]
            ).to_dict(),
            "timing": {**existing_timing, "output_guardrail_ms": elapsed_ms},
        }

    # ── Case 3: unsupported question ──────────────────────────────────────────
    if intent == "unsupported":
        final_response = (
            "I'm sorry, I can only assist with direct-deposit and payroll questions. "
            "For other HR matters, please contact the HR helpdesk directly."
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        existing_timing = state.get("timing") or {}
        log_node_exit(request_id, "output_guardrail", elapsed_ms)
        return {
            "final_response": final_response,
            "guardrail_result": GuardrailResult(
                authorized=True, grounded=False, flags=["unsupported-intent"]
            ).to_dict(),
            "timing": {**existing_timing, "output_guardrail_ms": elapsed_ms},
        }

    # ── Case 4: synthesize response for legitimate requests ───────────────────
    provider = get_model_provider()
    try:
        synthesized, model_ms = provider.synthesize_response(
            intent=intent,
            message=message,
            payroll_result=payroll_result,
            policy_result=policy_result,
        )
    except Exception as exc:
        logger.error("output_guardrail: synthesis error: %s", exc)
        synthesized = (
            "I encountered an error generating your response. "
            "Please contact HR or Payroll directly."
        )
        model_ms = 0

    # Apply output guardrails
    final_text, guardrail_result = run_output_guardrails(intent, synthesized, policy_result)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    existing_timing = state.get("timing") or {}
    log_node_exit(request_id, "output_guardrail", elapsed_ms)

    return {
        "final_response": final_text,
        "guardrail_result": guardrail_result.to_dict(),
        "timing": {**existing_timing, "output_guardrail_ms": elapsed_ms, "synthesis_model_ms": model_ms},
    }


# ── Routing functions ──────────────────────────────────────────────────────────


def _route_after_validation(state: BenefitsState) -> str:
    if state.get("intent") == "error":
        return "output_guardrail"
    return "supervisor"


def _route_after_supervisor(state: BenefitsState) -> str:
    intent = state.get("intent", "unsupported")
    if intent in ("unauthorized", "unsupported", "error"):
        return "output_guardrail"
    if intent == "policy":
        return "policy_specialist"
    return "payroll_specialist"  # "payroll" or "both"


def _route_after_payroll(state: BenefitsState) -> str:
    if state.get("intent") == "both":
        return "policy_specialist"
    return "output_guardrail"


# ── Graph construction ─────────────────────────────────────────────────────────

_graph_instance = None


def build_graph() -> StateGraph:
    graph = StateGraph(BenefitsState)

    graph.add_node("context_validation", context_validation_node)
    graph.add_node("supervisor", supervisor_node)
    graph.add_node("payroll_specialist", payroll_specialist_node)
    graph.add_node("policy_specialist", policy_specialist_node)
    graph.add_node("output_guardrail", output_guardrail_node)

    graph.add_edge(START, "context_validation")
    graph.add_conditional_edges("context_validation", _route_after_validation)
    graph.add_conditional_edges("supervisor", _route_after_supervisor)
    graph.add_conditional_edges("payroll_specialist", _route_after_payroll)
    graph.add_edge("policy_specialist", "output_guardrail")
    graph.add_edge("output_guardrail", END)

    return graph


def get_compiled_graph():
    """
    Return the compiled, checkpointed graph.

    Phase 1: MemorySaver (in-memory, process-local, non-persistent).
    Phase 3: replace with PostgresSaver or RedisSaver for persistent sessions.
    """
    global _graph_instance
    if _graph_instance is None:
        checkpointer = MemorySaver()
        _graph_instance = build_graph().compile(checkpointer=checkpointer)
        logger.info("BenefitsGraph compiled with MemorySaver checkpointer")
    return _graph_instance
