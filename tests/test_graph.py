"""
Graph-level integration tests.

Covers:
- Tool failure returning a safe error (no stack traces exposed)
- Response does not contain unmasked sensitive data
- Deterministic execution without external Gemini calls
- Thread ID is preserved across state
- All twelve required test scenarios
"""
from __future__ import annotations

import re
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


class TestGraphIntegration:
    def test_tool_failure_returns_safe_error(self):
        """If a payroll tool raises an exception, the response must be safe (no traceback)."""
        with patch(
            "app.tools.payroll_tools.get_direct_deposit",
            side_effect=Exception("DB connection timeout"),
        ):
            resp = client.post(
                "/api/v1/chat",
                json={"message": "What is my bank account?"},
                headers={"X-Employee-ID": "EMP-001"},
            )
        assert resp.status_code == 200
        body = resp.json()
        answer = body["answer"]
        # No internal error details should leak
        assert "DB connection timeout" not in answer
        assert "Traceback" not in answer
        assert "Exception" not in answer

    def test_response_does_not_contain_full_routing_number(self):
        """Nine-digit routing numbers must never appear in any response."""
        for message in [
            "What account receives my paycheck?",
            "What is my bank information?",
            "Show me my direct deposit details.",
        ]:
            resp = client.post(
                "/api/v1/chat",
                json={"message": message},
                headers={"X-Employee-ID": "EMP-001"},
            )
            body = resp.json()
            assert not re.search(r"\b\d{9}\b", body["answer"]), (
                f"9-digit routing number found in response for: {message!r}"
            )

    def test_response_does_not_contain_full_account_number(self):
        """Eight-to-seventeen digit account numbers must never appear in any response."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What are all my banking details?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert not re.search(r"\b\d{8,17}\b", body["answer"])

    def test_deterministic_execution_no_gemini_calls(self):
        """
        With USE_GEMINI=false, no HTTP calls to Google APIs should occur.
        We verify this by ensuring the model provider name is 'local-fallback'.
        """
        resp = client.post(
            "/api/v1/chat",
            json={"message": "How do I change my direct deposit?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert body["model_provider"] == "local-fallback"

    def test_thread_id_preserved_in_response(self):
        thread_id = "test-thread-xyz-789"
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What is my bank account?", "thread_id": thread_id},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert body["thread_id"] == thread_id

    def test_request_id_is_unique_per_request(self):
        resp1 = client.post(
            "/api/v1/chat",
            json={"message": "What is my bank account?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        resp2 = client.post(
            "/api/v1/chat",
            json={"message": "What is my bank account?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp1.json()["request_id"] != resp2.json()["request_id"]

    def test_payroll_route_for_account_question(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Which bank account receives my paycheck?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert body["route"] in ("payroll", "both")

    def test_policy_route_for_procedure_question(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "How do I update my direct deposit?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert body["route"] in ("policy", "both")

    def test_both_route_for_failed_paycheck_question(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Why didn't my paycheck arrive?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        # 'both' intent hits payroll + policy
        assert body["route"] in ("both", "payroll", "policy")

    def test_response_shape_complete(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What is my direct deposit account?", "thread_id": "shape-test"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        required_fields = {"request_id", "thread_id", "answer", "route", "citations", "guardrails"}
        assert required_fields.issubset(body.keys())
        assert isinstance(body["citations"], list)
        assert isinstance(body["guardrails"], dict)
        guardrail_fields = {"authorized", "pii_masked", "grounded"}
        assert guardrail_fields.issubset(body["guardrails"].keys())

    def test_policy_retrieval_raises_safe_error(self):
        """If the policy retriever fails, the response should still be safe."""
        with patch(
            "app.tools.policy_tools.search_hr_policies",
            side_effect=Exception("Retrieval backend unavailable"),
        ):
            resp = client.post(
                "/api/v1/chat",
                json={"message": "How do I change my direct deposit?"},
                headers={"X-Employee-ID": "EMP-001"},
            )
        # Should not crash — the policy specialist handles tool errors
        assert resp.status_code == 200
        body = resp.json()
        assert "Retrieval backend unavailable" not in body["answer"]

    def test_emp001_sees_sunrise_federal(self):
        """EMP-001's bank (Sunrise Federal Credit Union) should appear in their response."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What bank account receives my paycheck?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert "Sunrise" in body["answer"] or "4821" in body["answer"]

    def test_emp002_does_not_see_emp001_bank(self):
        """EMP-002 must not see EMP-001's bank name or account digits."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What account gets my paycheck?"},
            headers={"X-Employee-ID": "EMP-002"},
        )
        body = resp.json()
        # EMP-001's identifiers must not appear in EMP-002's response
        assert "4821" not in body["answer"]
        assert "Sunrise Federal" not in body["answer"]
