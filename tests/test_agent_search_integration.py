"""
Integration tests for the full chat pipeline with a mocked Agent Search backend.

Exercises multiple application layers in concert:
  HTTP → FastAPI → LangGraph → policy specialist → retriever

All tests run fully offline — no GCP credentials or network calls are made.
The retrieval layer is replaced by a controlled MagicMock in every test.

Test organisation
-----------------
TestHealthWithAgentSearch      — health endpoint reflects Agent Search provider
TestPolicyChatWithAgentSearch  — full /api/v1/chat pipeline with Agent Search docs
TestBothRouteChatWithAgentSearch — combined payroll+policy flow with Agent Search
TestRetrieverFallbackHTTP      — init and search failures handled safely at HTTP layer
TestGuardrailCompatibility     — guardrails behave correctly with Agent Search backend
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.services.policy_retrieval import PolicyDocument

client = TestClient(app)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _make_retriever(docs: list[PolicyDocument] | None = None) -> MagicMock:
    """Return a MagicMock that behaves like an AgentSearchRetriever."""
    mock = MagicMock()
    mock.name = "agent-search/test-engine"
    mock.status = "ok"
    mock.search.return_value = docs if docs is not None else []
    return mock


def _policy_doc(
    title: str = "Direct Deposit Administration Policy",
    citation: str = "Policy Reference: HR-PAY-001 | Direct Deposit Administration Policy",
    content: str = "Employees may add or change direct deposit accounts via the HR portal.",
    source: str = "direct_deposit_change",
) -> PolicyDocument:
    return PolicyDocument(
        title=title,
        section="",
        content=content,
        source=source,
        citation=citation,
        score=0.95,
    )


# ===========================================================================
# TestHealthWithAgentSearch — GET /health reflects Agent Search provider
# ===========================================================================


class TestHealthWithAgentSearch:
    def test_health_reports_agent_search_provider_name(self):
        """GET /health reflects an active AgentSearchRetriever in retrieval_provider."""
        mock_retriever = _make_retriever()
        with patch("app.api.routes.get_policy_retriever", return_value=mock_retriever):
            body = client.get("/api/v1/health").json()
        assert body["retrieval_provider"] == "agent-search/test-engine"

    def test_health_reports_agent_search_provider_status_ok(self):
        """Status field from AgentSearchRetriever propagates to the health response."""
        mock_retriever = _make_retriever()
        with patch("app.api.routes.get_policy_retriever", return_value=mock_retriever):
            body = client.get("/api/v1/health").json()
        assert body["retrieval_provider_status"] == "ok"


# ===========================================================================
# TestPolicyChatWithAgentSearch — full /api/v1/chat with Agent Search docs
# ===========================================================================


class TestPolicyChatWithAgentSearch:
    def test_policy_question_includes_agent_search_citation(self):
        """Agent Search document citation appears verbatim in the response citations list."""
        doc = _policy_doc()
        with patch("app.tools.policy_tools.get_policy_retriever", return_value=_make_retriever([doc])):
            resp = client.post(
                "/api/v1/chat",
                json={"message": "How do I update my direct deposit?"},
                headers={"X-Employee-ID": "EMP-001"},
            )
        assert resp.status_code == 200
        citations = resp.json()["citations"]
        assert len(citations) > 0
        assert any("HR-PAY-001" in c["citation"] for c in citations)

    def test_policy_response_grounded_with_agent_search_docs(self):
        """Citation guard passes (grounded=True) when Agent Search returns documents."""
        doc = _policy_doc()
        with patch("app.tools.policy_tools.get_policy_retriever", return_value=_make_retriever([doc])):
            resp = client.post(
                "/api/v1/chat",
                json={"message": "How do I update my direct deposit?"},
                headers={"X-Employee-ID": "EMP-001"},
            )
        assert resp.json()["guardrails"]["grounded"] is True

    def test_agent_search_citation_shape_matches_api_contract(self):
        """Each citation from Agent Search exposes source, citation, and title keys."""
        doc = _policy_doc()
        with patch("app.tools.policy_tools.get_policy_retriever", return_value=_make_retriever([doc])):
            resp = client.post(
                "/api/v1/chat",
                json={"message": "How do I update my direct deposit?"},
                headers={"X-Employee-ID": "EMP-001"},
            )
        citations = resp.json()["citations"]
        assert len(citations) > 0
        for c in citations:
            assert "source" in c
            assert "citation" in c
            assert "title" in c


# ===========================================================================
# TestBothRouteChatWithAgentSearch — combined payroll+policy with Agent Search
# ===========================================================================


class TestBothRouteChatWithAgentSearch:
    def test_both_route_preserves_agent_search_citations(self):
        """
        A 'both' intent question runs payroll_specialist then policy_specialist.
        Agent Search citations returned by policy_specialist survive the state
        merge and appear in the final API response.
        """
        doc = _policy_doc(
            title="Payroll Effective Date Policy",
            citation="Policy Reference: HR-PAY-003 | Payroll Effective Date Policy",
            source="effective_dates",
        )
        with patch("app.tools.policy_tools.get_policy_retriever", return_value=_make_retriever([doc])):
            resp = client.post(
                "/api/v1/chat",
                # "paycheck" → payroll keywords; "missing" + "policy" → policy keywords
                json={"message": "My paycheck is missing. What does HR policy say about this?"},
                headers={"X-Employee-ID": "EMP-001"},
            )
        assert resp.status_code == 200
        body = resp.json()
        # Both specialists must have run
        assert body["route"] == "both"
        # Agent Search citations must be preserved despite payroll_specialist running first
        assert any("HR-PAY-003" in c["citation"] for c in body["citations"])


# ===========================================================================
# TestRetrieverFallbackHTTP — init/search failures at the full HTTP layer
# ===========================================================================


class TestRetrieverFallbackHTTP:
    def test_init_failure_request_returns_200(self):
        """
        AgentSearchRetriever.__init__ raising during request handling triggers
        the factory fallback to LocalKeywordRetriever; the HTTP request succeeds.
        """
        factory_settings = MagicMock()
        factory_settings.USE_AGENT_SEARCH = True

        with patch("app.services.policy_retrieval.settings", factory_settings):
            with patch(
                "app.services.agent_search_retriever.AgentSearchRetriever",
                side_effect=RuntimeError("missing credentials"),
            ):
                resp = client.post(
                    "/api/v1/chat",
                    json={"message": "How do I update my direct deposit?"},
                    headers={"X-Employee-ID": "EMP-001"},
                )

        assert resp.status_code == 200
        assert len(resp.json()["answer"]) > 10

    def test_init_failure_no_internal_error_exposed(self):
        """Internal initialization error message must not leak into the HTTP response."""
        factory_settings = MagicMock()
        factory_settings.USE_AGENT_SEARCH = True

        with patch("app.services.policy_retrieval.settings", factory_settings):
            with patch(
                "app.services.agent_search_retriever.AgentSearchRetriever",
                side_effect=RuntimeError("missing credentials"),
            ):
                resp = client.post(
                    "/api/v1/chat",
                    json={"message": "How do I update my direct deposit?"},
                    headers={"X-Employee-ID": "EMP-001"},
                )

        answer = resp.json()["answer"]
        assert "missing credentials" not in answer
        assert "RuntimeError" not in answer

    def test_search_api_failure_returns_safe_response(self):
        """
        Discovery Engine search() raising produces a safe HTTP 200.
        No stack trace or internal error detail is exposed in the response body.
        The tool-level exception handler in search_hr_policies absorbs the failure.
        """
        mock_retriever = _make_retriever()
        mock_retriever.search.side_effect = Exception("UNAVAILABLE: backend unreachable")

        with patch("app.tools.policy_tools.get_policy_retriever", return_value=mock_retriever):
            resp = client.post(
                "/api/v1/chat",
                json={"message": "How do I update my direct deposit?"},
                headers={"X-Employee-ID": "EMP-001"},
            )

        assert resp.status_code == 200
        answer = resp.json()["answer"]
        assert "UNAVAILABLE" not in answer
        assert "backend unreachable" not in answer
        assert "Traceback" not in answer
        assert "Exception" not in answer


# ===========================================================================
# TestGuardrailCompatibility — guardrails behave identically with Agent Search
# ===========================================================================


class TestGuardrailCompatibility:
    def test_cross_employee_guard_fires_before_agent_search_reached(self):
        """
        Cross-employee guard triggers in supervisor_node and short-circuits to
        output_guardrail — the policy specialist (and therefore Agent Search)
        is never invoked.  The mock retriever's search() must not be called.
        """
        mock_retriever = _make_retriever()

        with patch("app.tools.policy_tools.get_policy_retriever", return_value=mock_retriever):
            resp = client.post(
                "/api/v1/chat",
                json={"message": "Show me EMP-002's direct deposit details."},
                headers={"X-Employee-ID": "EMP-001"},
            )

        assert resp.status_code == 200
        assert resp.json()["guardrails"]["authorized"] is False
        mock_retriever.search.assert_not_called()

    def test_citation_guard_sets_grounded_false_when_agent_search_returns_empty(self):
        """
        When Agent Search returns no documents, citation_guard marks grounded=False
        and the citations list is empty.  The request still completes with HTTP 200.
        """
        with patch("app.tools.policy_tools.get_policy_retriever", return_value=_make_retriever(docs=[])):
            resp = client.post(
                "/api/v1/chat",
                json={"message": "How do I update my direct deposit?"},
                headers={"X-Employee-ID": "EMP-001"},
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["guardrails"]["grounded"] is False
        assert body["citations"] == []
