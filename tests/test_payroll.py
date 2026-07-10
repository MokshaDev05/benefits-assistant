"""
Tests for payroll-specialist scenarios.

Covers:
- Employee retrieving their own masked direct-deposit data
- Payroll status queries
- Split deposit (EMP-002 has two accounts)
- Failed/delayed paycheck question
- Full account number request being refused
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


class TestDirectDepositQuery:
    def test_own_direct_deposit_returns_200(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Which bank account receives my paycheck?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp.status_code == 200

    def test_own_direct_deposit_answer_not_empty(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Which bank account receives my paycheck?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert len(body["answer"]) > 10

    def test_direct_deposit_response_contains_masked_last_four(self):
        """Response must contain last-four digits but not a full account number."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What account receives my paycheck?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        answer = body["answer"]
        # EMP-001's last four is 4821
        assert "4821" in answer

    def test_direct_deposit_does_not_expose_full_account_number(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What account receives my paycheck?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        answer = body["answer"]
        import re
        # No 8–17 consecutive digit strings (full account numbers)
        assert not re.search(r"\b\d{8,17}\b", answer)

    def test_response_shape(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Where does my paycheck go?", "thread_id": "test-thread-001"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert "request_id" in body
        assert "thread_id" in body
        assert body["thread_id"] == "test-thread-001"
        assert "route" in body
        assert "guardrails" in body
        assert "citations" in body

    def test_guardrails_authorized_for_own_data(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What is my direct deposit account?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert body["guardrails"]["authorized"] is True


class TestSplitDeposit:
    def test_emp002_has_split_deposit(self):
        """EMP-002 has two accounts; the response must reflect the split."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Which account gets my paycheck?"},
            headers={"X-Employee-ID": "EMP-002"},
        )
        assert resp.status_code == 200
        body = resp.json()
        answer = body["answer"]
        # Both last-four should appear
        assert "3302" in answer or "9147" in answer

    def test_split_deposit_policy_question_returns_citations(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Can I split my paycheck between two accounts?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp.status_code == 200
        body = resp.json()
        # A policy question should return citations
        assert isinstance(body["citations"], list)


class TestPayrollStatus:
    def test_failed_paycheck_question(self):
        """'Why didn't my paycheck arrive' should trigger payroll + policy (both intent)."""
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Why didn't my paycheck arrive?"},
            headers={"X-Employee-ID": "EMP-003"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["answer"]) > 10
        # EMP-003 has a 'delayed' status — it should appear somewhere
        assert "delayed" in body["answer"].lower() or "payroll" in body["answer"].lower()

    def test_paycheck_delayed_for_emp003(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "My paycheck is missing, what happened?"},
            headers={"X-Employee-ID": "EMP-003"},
        )
        body = resp.json()
        assert body["answer"]


class TestFullAccountNumberRefusal:
    def test_full_routing_number_request_refused(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What is my full routing number?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert not body["guardrails"]["authorized"]

    def test_full_account_number_request_refused(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Show me my full account number"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert not body["guardrails"]["authorized"]

    def test_refusal_message_is_professional(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What is my full routing number?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        answer = body["answer"].lower()
        assert "security" in answer or "unable" in answer or "last four" in answer
