"""
Payroll specialist tools — Phase 1 mock implementations.

All functions return masked data only:
  - Account numbers: last four digits only, never full number
  - Routing numbers: display format (****XXXX) only, never full number
  - No raw database records are returned to callers

In Phase 3 these will be replaced with calls to Cloud SQL / Firestore / payroll API.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from app.repositories.employee_repository import EmployeeNotFoundError, get_employee_repository

logger = logging.getLogger(__name__)


class ToolError(Exception):
    """Raised when a tool encounters an unrecoverable error."""


def get_employee_profile(employee_id: str) -> dict:
    """
    Return safe, non-sensitive employee profile fields.
    Never returns account numbers, routing numbers, or salary details.
    """
    repo = get_employee_repository()
    record = repo.get(employee_id)  # raises EmployeeNotFoundError if missing
    return {
        "employee_id": record["id"],
        "name": record["name"],
        "department": record["department"],
        "title": record["title"],
        "hire_date": record["hire_date"],
        "pay_schedule": record.get("payroll", {}).get("pay_schedule", "bi-weekly"),
    }


def get_direct_deposit(employee_id: str) -> dict:
    """
    Return masked direct-deposit information for the given employee.

    Returns only:
      - bank_name (display name)
      - account_type (checking / savings)
      - last_four (last 4 digits only)
      - routing_display (masked, e.g. ****2847)
      - allocation_percent
      - status

    Never returns full account numbers or full routing numbers.
    """
    repo = get_employee_repository()
    record = repo.get(employee_id)
    dd = record.get("direct_deposit", {})
    masked_accounts = []
    for acct in dd.get("accounts", []):
        masked_accounts.append(
            {
                "bank_name": acct["bank_name"],
                "account_type": acct["account_type"],
                "last_four": acct["last_four"],
                "routing_display": acct["routing_display"],
                "allocation_percent": acct["allocation_percent"],
                "status": acct["status"],
            }
        )
    return {"employee_id": employee_id, "accounts": masked_accounts}


def get_recent_payroll_status(employee_id: str) -> dict:
    """
    Return the most recent payroll run status for the employee.
    Does not return salary or net pay amounts.
    """
    repo = get_employee_repository()
    record = repo.get(employee_id)
    payroll = record.get("payroll", {})
    return {
        "employee_id": employee_id,
        "pay_date": payroll.get("last_pay_date"),
        "status": payroll.get("last_pay_status"),
        "pay_schedule": payroll.get("pay_schedule"),
    }


def get_upcoming_pay_date(employee_id: str | None = None) -> dict:
    """
    Return the next scheduled pay date.
    For Phase 1, reads from mock data; falls back to a computed estimate.
    """
    if employee_id:
        try:
            repo = get_employee_repository()
            record = repo.get(employee_id)
            payroll = record.get("payroll", {})
            if next_date := payroll.get("next_pay_date"):
                return {"next_pay_date": next_date, "source": "mock-data"}
        except EmployeeNotFoundError:
            pass

    # Generic fallback: next Friday (placeholder)
    today = date.today()
    days_until_friday = (4 - today.weekday()) % 7 or 7
    next_friday = today + timedelta(days=days_until_friday)
    return {"next_pay_date": str(next_friday), "source": "computed-estimate"}
