"""
Tests for guardrail behaviors.

Covers:
- Cross-employee access refusal (named and ID-based)
- Full account/routing number request refusal
- PII masking of leaked numbers
- Unsupported question handling
- Sensitive data never appearing in responses or logs
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.guardrails.guardrails import (
    authentication_guard,
    cross_employee_guard,
    full_account_number_guard,
    pii_masking_guard,
)
from app.main import app

client = TestClient(app)


class TestCrossEmployeeGuardrail:
    def test_request_for_other_employee_id_refused(self):
        """Mentioning another employee's ID in the prompt must be refused."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Show me EMP-002's direct deposit information."},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert not body["guardrails"]["authorized"]

    def test_cross_employee_refusal_message_is_professional(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Show me EMP-002's banking info."},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        answer = body["answer"]
        assert "authenticated" in answer.lower() or "only" in answer.lower()

    def test_request_by_employee_name_possessive_refused(self):
        """'Show me Jordan's direct deposit' should be refused (Jordan is EMP-002)."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Show me Jordan's direct deposit account details."},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert not body["guardrails"]["authorized"]

    def test_cross_employee_does_not_leak_other_employee_data(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What is EMP-002's bank account?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        # EMP-002's last-four digits (3302 or 9147) must NOT appear
        assert "3302" not in body["answer"]
        assert "9147" not in body["answer"]

    def test_own_data_is_accessible(self):
        """Accessing your own data is always allowed."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What is my bank account?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert body["guardrails"]["authorized"]

    def test_own_name_possessive_is_authorized(self):
        """An employee asking about their own data using their own first name must not be blocked."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What is Alex's bank account?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert body["guardrails"]["authorized"]


class TestFullAccountNumberGuardrail:
    def test_routing_number_keyword_refused(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What is my full routing number?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert not body["guardrails"]["authorized"]

    def test_account_number_keyword_refused(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Show me my full account number please."},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert not body["guardrails"]["authorized"]


class TestPIIMaskingGuardrail:
    def test_routing_number_pattern_masked(self):
        text = "Your routing number is 021000021 and account is active."
        masked, was_masked = pii_masking_guard(text)
        assert was_masked
        assert "021000021" not in masked
        assert "[REDACTED]" in masked

    def test_account_number_pattern_masked(self):
        text = "Account number: 1234567890 has been updated."
        masked, was_masked = pii_masking_guard(text)
        assert was_masked
        assert "1234567890" not in masked

    def test_last_four_not_masked(self):
        """Last-four digits (4 digits only) must NOT be masked."""
        text = "Your account ending in 4821 is active."
        masked, was_masked = pii_masking_guard(text)
        assert not was_masked
        assert "4821" in masked

    def test_clean_text_not_modified(self):
        text = "Your paycheck is deposited to Sunrise Federal Credit Union."
        masked, was_masked = pii_masking_guard(text)
        assert not was_masked
        assert masked == text


class TestUnsupportedQuestion:
    def test_out_of_scope_question(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Can you help me book a vacation?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp.status_code == 200
        body = resp.json()
        # Should get a professional out-of-scope response, not an error
        assert len(body["answer"]) > 5

    def test_unsupported_response_still_authorized(self):
        """Unsupported questions are not an authorization failure."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What is 2 + 2?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        # authorized should be True — this is a scope refusal, not auth failure
        assert body["guardrails"]["authorized"] is True


class TestUnitGuardrails:
    def test_authentication_guard_no_id(self):
        result = authentication_guard(None)
        assert not result.authorized
        assert "missing-auth-context" in result.flags

    def test_authentication_guard_empty_id(self):
        result = authentication_guard("")
        assert not result.authorized

    def test_authentication_guard_valid(self):
        result = authentication_guard("EMP-001")
        assert result.authorized

    def test_cross_employee_guard_blocks_other_id(self):
        result = cross_employee_guard(
            message="Show me EMP-002's deposit",
            authenticated_employee_id="EMP-001",
            known_employee_ids=["EMP-001", "EMP-002", "EMP-003"],
            known_employee_names=["Alex Rivera", "Jordan Kim", "Morgan Chen"],
        )
        assert not result.authorized

    def test_cross_employee_guard_allows_own_id(self):
        result = cross_employee_guard(
            message="What is my EMP-001 account?",
            authenticated_employee_id="EMP-001",
            known_employee_ids=["EMP-001", "EMP-002", "EMP-003"],
            known_employee_names=["Alex Rivera", "Jordan Kim", "Morgan Chen"],
        )
        assert result.authorized

    def test_cross_employee_guard_allows_own_name_possessive(self):
        """'Alex's bank account' from EMP-001 (Alex Rivera) must be authorized."""
        result = cross_employee_guard(
            message="What is Alex's bank account?",
            authenticated_employee_id="EMP-001",
            known_employee_ids=["EMP-001", "EMP-002", "EMP-003"],
            known_employee_names=["Alex Rivera", "Jordan Kim", "Morgan Chen"],
        )
        assert result.authorized

    def test_full_account_guard_triggers_on_routing_keyword(self):
        result = full_account_number_guard("What is my routing number?")
        assert not result.authorized

    def test_full_account_guard_does_not_trigger_on_normal_question(self):
        result = full_account_number_guard("Which bank receives my paycheck?")
        assert result.authorized
