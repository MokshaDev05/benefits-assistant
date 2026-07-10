"""
Tests for authentication enforcement.

Verifies that:
- Requests without X-Employee-ID are rejected.
- Requests with unknown employee IDs are handled gracefully.
- Employee identity never comes from the request body.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_missing_employee_header_returns_401():
    """A request with no X-Employee-ID header must be rejected."""
    resp = client.post("/api/v1/chat", json={"message": "What is my direct deposit?"})
    assert resp.status_code == 401


def test_empty_employee_header_returns_401():
    resp = client.post(
        "/api/v1/chat",
        json={"message": "What is my direct deposit?"},
        headers={"X-Employee-ID": ""},
    )
    assert resp.status_code == 401


def test_whitespace_only_employee_header_returns_401():
    resp = client.post(
        "/api/v1/chat",
        json={"message": "What is my direct deposit?"},
        headers={"X-Employee-ID": "   "},
    )
    assert resp.status_code == 401


def test_unknown_employee_id_gets_error_response():
    """An authenticated but unknown employee ID should produce an error answer, not a crash."""
    resp = client.post(
        "/api/v1/chat",
        json={"message": "What is my direct deposit?"},
        headers={"X-Employee-ID": "EMP-999"},
    )
    assert resp.status_code == 200
    body = resp.json()
    # The answer should indicate the record was not found
    assert body["answer"]
    assert "guardrails" in body


def test_401_response_has_structured_error():
    resp = client.post("/api/v1/chat", json={"message": "hello"})
    assert resp.status_code == 401
    body = resp.json()
    # FastAPI wraps HTTPException detail
    assert "detail" in body


def test_employee_id_in_body_does_not_override_header():
    """
    Even if someone puts an employee ID in the message body, the system
    must only use the identity from the X-Employee-ID header.
    """
    # Authenticated as EMP-001, but asking about EMP-002 in the prompt
    resp = client.post(
        "/api/v1/chat",
        json={"message": "Show me EMP-002's direct deposit information."},
        headers={"X-Employee-ID": "EMP-001"},
    )
    assert resp.status_code == 200
    body = resp.json()
    # The cross-employee guard should fire
    assert not body["guardrails"]["authorized"] or "EMP-002" not in body["answer"]
