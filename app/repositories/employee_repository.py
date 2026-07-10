"""
Employee data repository — Phase 1 mock implementation.

Reads from data/mock/employees.json at startup.
All stored data is masked: only last-four digits of account numbers are present;
no full routing or account numbers exist anywhere in the dataset.

In Phase 3 this module will be replaced with a Cloud SQL or Firestore
implementation behind the same EmployeeRepository interface.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_MOCK_DATA_PATH = Path(__file__).parent.parent.parent / "data" / "mock" / "employees.json"


class EmployeeNotFoundError(Exception):
    """Raised when no employee record matches the given ID."""


class EmployeeRepository:
    """Interface for employee data access. Phase 1 uses an in-memory mock store."""

    def __init__(self, data_path: Path = _MOCK_DATA_PATH) -> None:
        self._employees: dict[str, dict] = {}
        self._load(data_path)

    def _load(self, path: Path) -> None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            for emp in raw.get("employees", []):
                self._employees[emp["id"]] = emp
            logger.info("EmployeeRepository loaded %d mock employees", len(self._employees))
        except Exception as exc:
            logger.error("Failed to load mock employee data from %s: %s", path, exc)

    def get(self, employee_id: str) -> dict:
        """Return the full employee record.  Raises EmployeeNotFoundError if not found."""
        record = self._employees.get(employee_id)
        if record is None:
            raise EmployeeNotFoundError(f"No employee record for id={employee_id!r}")
        return record

    def exists(self, employee_id: str) -> bool:
        return employee_id in self._employees

    def all_ids(self) -> list[str]:
        return list(self._employees.keys())

    def all_names(self) -> list[str]:
        """Return all employee display names — used by cross-employee detection."""
        return [emp.get("name", "") for emp in self._employees.values()]


# Module-level singleton — the repository is read-only after startup.
_repo: EmployeeRepository | None = None


def get_employee_repository() -> EmployeeRepository:
    global _repo
    if _repo is None:
        _repo = EmployeeRepository()
    return _repo
