"""
Policy Specialist agent node.

Handles general HR policy questions using local keyword retrieval (Phase 1).
The retrieval backend is isolated behind the PolicyRetriever interface and
can be replaced with Vertex AI Search in Phase 2 with no changes here.

Citations are always attached to the state so the output guardrail can verify
policy grounding before the response is returned.
"""
from __future__ import annotations

import logging
import time

from app.graph.state import BenefitsState
from app.observability.logging import log_tool_call, log_tool_error
from app.tools.policy_tools import search_hr_policies

logger = logging.getLogger(__name__)


def policy_specialist_node(state: BenefitsState) -> dict:
    t0 = time.perf_counter()
    request_id = state.get("request_id", "")
    message = state.get("message", "")

    log_tool_call(request_id, "search_hr_policies", state.get("employee_id", ""))

    try:
        policy_result = search_hr_policies(message, top_k=3)
    except Exception as exc:
        log_tool_error(request_id, "search_hr_policies", str(exc))
        policy_result = {
            "query": message,
            "documents": [],
            "error": f"Policy search failed: {exc}",
        }

    # Surface citations for guardrail and API response
    citations = [
        {"source": d["source"], "citation": d["citation"], "title": d["title"]}
        for d in policy_result.get("documents", [])
    ]

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    existing_timing: dict = state.get("timing") or {}
    errors = [policy_result["error"]] if policy_result.get("error") else []

    return {
        "policy_result": policy_result,
        "citations": citations,
        "errors": errors,
        "timing": {**existing_timing, "policy_specialist_ms": elapsed_ms},
    }
