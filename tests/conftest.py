"""
Test configuration.

All tests run with USE_GEMINI=false to guarantee deterministic execution
without any external Gemini API calls.  The local fallback provider is used.

The compiled graph singleton is reset between test modules to prevent
state leakage across test runs.
"""
from __future__ import annotations

import os

import pytest

# Force local fallback provider before any app code imports settings.
os.environ.setdefault("USE_GEMINI", "false")
os.environ.setdefault("APP_ENV", "test")

from app.providers.model_provider import reset_provider  # noqa: E402


@pytest.fixture(autouse=True)
def reset_model_provider():
    """Reset the model provider singleton before each test."""
    reset_provider()
    yield
    reset_provider()


@pytest.fixture
def emp001_headers():
    return {"X-Employee-ID": "EMP-001"}


@pytest.fixture
def emp002_headers():
    return {"X-Employee-ID": "EMP-002"}


@pytest.fixture
def emp003_headers():
    """EMP-003 has a delayed payroll status — useful for failure scenario tests."""
    return {"X-Employee-ID": "EMP-003"}
