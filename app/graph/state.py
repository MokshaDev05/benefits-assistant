"""
LangGraph state definition for the Benefits Assistant workflow.

Only fields required by the workflow are included.  Sensitive data such as
full account numbers, routing numbers, or raw authorization headers must
never be placed in graph state.

The `errors` and `citations` fields use Annotated reducers so that multiple
nodes can accumulate values into the same list without overwriting each other.
"""
from __future__ import annotations

import operator
from typing import Annotated

from typing_extensions import TypedDict


class BenefitsState(TypedDict, total=False):
    # ── Request context (set before graph entry) ──────────────────────────────
    request_id: str
    thread_id: str
    employee_id: str          # authenticated employee ID from request context — never from prompt
    message: str              # user's original message

    # ── Supervisor output ─────────────────────────────────────────────────────
    intent: str               # "payroll" | "policy" | "both" | "unauthorized" | "unsupported"
    route: str                # mirrors intent for observability

    # ── Specialist results ────────────────────────────────────────────────────
    payroll_result: dict | None   # masked payroll data from payroll specialist
    policy_result: dict | None    # retrieved policy documents from policy specialist

    # ── Citations — accumulated by both specialists ───────────────────────────
    citations: Annotated[list[dict], operator.add]

    # ── Guardrail assessment ──────────────────────────────────────────────────
    guardrail_result: dict | None   # serialised GuardrailResult

    # ── Final response ────────────────────────────────────────────────────────
    final_response: str | None

    # ── Error accumulation — multiple nodes may append ────────────────────────
    errors: Annotated[list[str], operator.add]

    # ── Observability ─────────────────────────────────────────────────────────
    timing: dict | None            # {node: elapsed_ms, ...}
    model_provider: str | None     # name of the model provider used
