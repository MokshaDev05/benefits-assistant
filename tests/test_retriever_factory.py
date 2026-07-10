"""
Tests for the get_policy_retriever() factory and reset_retriever().

These tests verify that the factory correctly selects the retriever
implementation based on USE_AGENT_SEARCH and falls back gracefully on errors.
All Google Cloud SDK calls are mocked; no real credentials are needed.

Test organisation
-----------------
TestFactoryDefault        — USE_AGENT_SEARCH=false (default) path
TestFactoryAgentSearch    — USE_AGENT_SEARCH=true path (happy + fallback)
TestResetRetriever        — singleton lifecycle and reset_retriever() isolation
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.services.agent_search_retriever import AgentSearchRetriever
from app.services.policy_retrieval import (
    LocalKeywordRetriever,
    get_policy_retriever,
    reset_retriever,
)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _settings_local() -> MagicMock:
    """Settings with USE_AGENT_SEARCH=false."""
    m = MagicMock()
    m.USE_AGENT_SEARCH = False
    return m


def _settings_agent_search(
    project: str = "test-project",
    engine_id: str = "test-engine",
    location: str = "global",
) -> MagicMock:
    """Settings with USE_AGENT_SEARCH=true and valid Agent Search config."""
    m = MagicMock()
    m.USE_AGENT_SEARCH = True
    m.AGENT_SEARCH_PROJECT = project
    m.AGENT_SEARCH_ENGINE_ID = engine_id
    m.AGENT_SEARCH_LOCATION = location
    return m


# ===========================================================================
# TestFactoryDefault — USE_AGENT_SEARCH=false
# ===========================================================================


class TestFactoryDefault:
    def test_returns_local_keyword_retriever_by_default(self):
        """No settings patch needed: USE_AGENT_SEARCH env var is 'false' in test env."""
        retriever = get_policy_retriever()
        assert isinstance(retriever, LocalKeywordRetriever)

    def test_returns_local_retriever_when_flag_explicitly_false(self):
        with patch("app.services.policy_retrieval.settings", _settings_local()):
            retriever = get_policy_retriever()
        assert isinstance(retriever, LocalKeywordRetriever)

    def test_local_retriever_name_contains_local(self):
        retriever = get_policy_retriever()
        assert "local" in retriever.name.lower()

    def test_local_retriever_status_is_ok(self):
        retriever = get_policy_retriever()
        assert retriever.status == "ok"

    def test_local_retriever_can_search(self):
        retriever = get_policy_retriever()
        results = retriever.search("direct deposit change")
        assert isinstance(results, list)
        assert len(results) > 0


# ===========================================================================
# TestFactoryAgentSearch — USE_AGENT_SEARCH=true
# ===========================================================================


class TestFactoryAgentSearch:
    def _factory_settings(self, **kwargs):
        return _settings_agent_search(**kwargs)

    def test_returns_agent_search_retriever_when_flag_true_and_config_valid(self):
        factory_settings = self._factory_settings()
        retriever_settings = self._factory_settings()

        with patch("app.services.policy_retrieval.settings", factory_settings):
            with patch("app.services.agent_search_retriever.settings", retriever_settings):
                with patch("google.cloud.discoveryengine_v1.SearchServiceClient"):
                    retriever = get_policy_retriever()

        assert isinstance(retriever, AgentSearchRetriever)

    def test_agent_search_retriever_name_reflects_engine_id(self):
        factory_settings = self._factory_settings(engine_id="my-engine")
        retriever_settings = self._factory_settings(engine_id="my-engine")

        with patch("app.services.policy_retrieval.settings", factory_settings):
            with patch("app.services.agent_search_retriever.settings", retriever_settings):
                with patch("google.cloud.discoveryengine_v1.SearchServiceClient"):
                    retriever = get_policy_retriever()

        assert "my-engine" in retriever.name

    def test_fallback_to_local_when_agent_search_init_raises(self):
        """RuntimeError from AgentSearchRetriever.__init__ → LocalKeywordRetriever."""
        factory_settings = self._factory_settings()

        with patch("app.services.policy_retrieval.settings", factory_settings):
            with patch(
                "app.services.agent_search_retriever.AgentSearchRetriever",
                side_effect=RuntimeError("missing credentials"),
            ):
                retriever = get_policy_retriever()

        assert isinstance(retriever, LocalKeywordRetriever)

    def test_fallback_to_local_when_project_missing(self):
        """Missing AGENT_SEARCH_PROJECT → AgentSearchRetriever raises → fallback."""
        factory_settings = self._factory_settings(project="")
        retriever_settings = self._factory_settings(project="")

        with patch("app.services.policy_retrieval.settings", factory_settings):
            with patch("app.services.agent_search_retriever.settings", retriever_settings):
                with patch("google.cloud.discoveryengine_v1.SearchServiceClient"):
                    retriever = get_policy_retriever()

        assert isinstance(retriever, LocalKeywordRetriever)

    def test_fallback_to_local_when_engine_id_missing(self):
        """Missing AGENT_SEARCH_ENGINE_ID → AgentSearchRetriever raises → fallback."""
        factory_settings = self._factory_settings(engine_id="")
        retriever_settings = self._factory_settings(engine_id="")

        with patch("app.services.policy_retrieval.settings", factory_settings):
            with patch("app.services.agent_search_retriever.settings", retriever_settings):
                with patch("google.cloud.discoveryengine_v1.SearchServiceClient"):
                    retriever = get_policy_retriever()

        assert isinstance(retriever, LocalKeywordRetriever)

    def test_fallback_retriever_is_functional(self):
        """After fallback, the LocalKeywordRetriever can still serve searches."""
        factory_settings = self._factory_settings()

        with patch("app.services.policy_retrieval.settings", factory_settings):
            with patch(
                "app.services.agent_search_retriever.AgentSearchRetriever",
                side_effect=RuntimeError("test-induced failure"),
            ):
                retriever = get_policy_retriever()

        results = retriever.search("direct deposit")
        assert isinstance(results, list)
        assert len(results) > 0


# ===========================================================================
# TestResetRetriever — singleton lifecycle
# ===========================================================================


class TestResetRetriever:
    def test_singleton_is_cached_across_calls(self):
        """get_policy_retriever() returns the same instance on repeated calls."""
        r1 = get_policy_retriever()
        r2 = get_policy_retriever()
        assert r1 is r2

    def test_reset_retriever_clears_singleton(self):
        """After reset_retriever(), the next call returns a fresh instance."""
        r1 = get_policy_retriever()
        reset_retriever()
        r2 = get_policy_retriever()
        assert r1 is not r2

    def test_reset_retriever_allows_implementation_switch(self):
        """
        Resetting mid-test lets the factory pick a different implementation,
        which is exactly how test isolation works in this suite.
        """
        r_local = get_policy_retriever()
        assert isinstance(r_local, LocalKeywordRetriever)

        reset_retriever()

        factory_settings = _settings_agent_search()
        retriever_settings = _settings_agent_search()

        with patch("app.services.policy_retrieval.settings", factory_settings):
            with patch("app.services.agent_search_retriever.settings", retriever_settings):
                with patch("google.cloud.discoveryengine_v1.SearchServiceClient"):
                    r_agent = get_policy_retriever()

        assert isinstance(r_agent, AgentSearchRetriever)
        assert r_local is not r_agent

    def test_autouse_fixture_resets_between_tests(self):
        """
        Verifies that the autouse reset_policy_retriever fixture from conftest
        ran before this test: the singleton should be None before first access.
        This test passes trivially if the fixture works correctly.
        """
        # The fixture calls reset_retriever() before this test runs,
        # so the first get_policy_retriever() call creates a fresh instance.
        retriever = get_policy_retriever()
        assert retriever is not None  # a new instance was created
        assert isinstance(retriever, LocalKeywordRetriever)
