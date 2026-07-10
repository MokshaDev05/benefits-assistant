"""
Test configuration.

All tests run with USE_GEMINI=false and USE_AGENT_SEARCH=false to guarantee
deterministic execution without any external API calls.  Local fallback
implementations are used for both the model provider and the policy retriever.

Both singletons are reset before and after each test to prevent state leakage.
"""
from __future__ import annotations

import os

import pytest

# Force local providers before any app code imports settings.
os.environ.setdefault("USE_GEMINI", "false")
os.environ.setdefault("USE_AGENT_SEARCH", "false")
os.environ.setdefault("APP_ENV", "test")

from app.providers.model_provider import reset_provider  # noqa: E402
from app.services.policy_retrieval import reset_retriever  # noqa: E402


@pytest.fixture(autouse=True)
def reset_model_provider():
    """Reset the model provider singleton before and after each test."""
    reset_provider()
    yield
    reset_provider()


@pytest.fixture(autouse=True)
def reset_policy_retriever():
    """Reset the policy retriever singleton before and after each test."""
    reset_retriever()
    yield
    reset_retriever()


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
