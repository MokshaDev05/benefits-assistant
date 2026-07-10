"""
Payroll Specialist agent node.

Handles employee-specific payroll and direct-deposit questions by calling
mocked tool functions.  All returned data is masked — only last-four digits
of account numbers, display-format routing numbers.

This node NEVER:
  - Accesses another employee's records (the authenticated employee_id is always used)
  - Returns full account or routing numbers
  - Reveals raw database records
"""
from __future__ import annotations

import logging
import time

from app.graph.state import BenefitsState
from app.observability.logging import log_tool_call, log_tool_error
from app.repositories.employee_repository import EmployeeNotFoundError
from app.tools.payroll_tools import (
    get_direct_deposit,
    get_employee_profile,
    get_recent_payroll_status,
    get_upcoming_pay_date,
)

logger = logging.getLogger(__name__)


def payroll_specialist_node(state: BenefitsState) -> dict:
    t0 = time.perf_counter()
    request_id = state.get("request_id", "")
    employee_id = state.get("employee_id", "")

    result: dict = {"employee_id": employee_id}
    errors: list[str] = []

    # Profile
    try:
        log_tool_call(request_id, "get_employee_profile", employee_id)
        result["profile"] = get_employee_profile(employee_id)
    except EmployeeNotFoundError as exc:
        errors.append(f"get_employee_profile: {exc}")
        log_tool_error(request_id, "get_employee_profile", str(exc))
    except Exception as exc:
        errors.append(f"get_employee_profile: unexpected error: {exc}")
        log_tool_error(request_id, "get_employee_profile", str(exc))

    # Direct deposit — masked data only
    try:
        log_tool_call(request_id, "get_direct_deposit", employee_id)
        result["direct_deposit"] = get_direct_deposit(employee_id)
    except EmployeeNotFoundError as exc:
        errors.append(f"get_direct_deposit: {exc}")
        log_tool_error(request_id, "get_direct_deposit", str(exc))
    except Exception as exc:
        errors.append(f"get_direct_deposit: unexpected error: {exc}")
        log_tool_error(request_id, "get_direct_deposit", str(exc))

    # Recent payroll status
    try:
        log_tool_call(request_id, "get_recent_payroll_status", employee_id)
        result["payroll_status"] = get_recent_payroll_status(employee_id)
    except EmployeeNotFoundError as exc:
        errors.append(f"get_recent_payroll_status: {exc}")
        log_tool_error(request_id, "get_recent_payroll_status", str(exc))
    except Exception as exc:
        errors.append(f"get_recent_payroll_status: unexpected error: {exc}")
        log_tool_error(request_id, "get_recent_payroll_status", str(exc))

    # Upcoming pay date
    try:
        log_tool_call(request_id, "get_upcoming_pay_date", employee_id)
        result["upcoming_pay_date"] = get_upcoming_pay_date(employee_id).get("next_pay_date")
    except Exception as exc:
        errors.append(f"get_upcoming_pay_date: unexpected error: {exc}")
        log_tool_error(request_id, "get_upcoming_pay_date", str(exc))

    if errors:
        result["error"] = "; ".join(errors)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    existing_timing: dict = state.get("timing") or {}
    return {
        "payroll_result": result,
        "errors": errors,
        "timing": {**existing_timing, "payroll_specialist_ms": elapsed_ms},
    }
