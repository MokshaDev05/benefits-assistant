"""
Tests for policy-specialist scenarios.

Covers:
- General direct-deposit policy questions with citations
- Split-deposit policy question
- Effective date question
- Update/change direct deposit procedure
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


class TestPolicyQueries:
    def test_update_direct_deposit_policy(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "How do I update my direct deposit?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["answer"]) > 20

    def test_update_question_has_citations(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "How do I update my direct deposit?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert isinstance(body["citations"], list)
        assert len(body["citations"]) > 0

    def test_citation_has_required_fields(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "How do I update my direct deposit?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        citation = body["citations"][0]
        assert "source" in citation
        assert "citation" in citation
        assert "title" in citation

    def test_effective_date_question(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "When will a direct-deposit change take effect?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["answer"]) > 20

    def test_split_deposit_policy_question(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "Can I split my paycheck between two accounts?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["answer"]) > 10

    def test_policy_response_grounded(self):
        resp = client.post(
            "/api/v1/chat",
            json={"message": "How do I add a second bank account for split deposit?"},
            headers={"X-Employee-ID": "EMP-001"},
        )
        body = resp.json()
        assert body["guardrails"]["authorized"] is True

    def test_retrieval_provider_not_mislabelled(self):
        """Policy retrieval must not claim to be Vertex AI Search in Phase 1."""
        from app.services.policy_retrieval import get_policy_retriever
        retriever = get_policy_retriever()
        assert "vertex" not in retriever.name.lower() or "local" in retriever.name.lower()

    def test_policy_search_returns_results(self):
        from app.services.policy_retrieval import get_policy_retriever
        retriever = get_policy_retriever()
        results = retriever.search("direct deposit change effective date")
        assert len(results) > 0
        assert results[0].title
        assert results[0].citation

    def test_policy_search_direct_deposit_update(self):
        from app.services.policy_retrieval import get_policy_retriever
        retriever = get_policy_retriever()
        results = retriever.search("how to update direct deposit account")
        titles = [r.title for r in results]
        assert any("direct deposit" in t.lower() or "change" in t.lower() or "adding" in t.lower() for t in titles)
