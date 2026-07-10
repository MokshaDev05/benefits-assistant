"""
Unit tests for AgentSearchRetriever and its helper functions.

All tests run without any Google Cloud credentials or network calls.
The SearchServiceClient is replaced with a MagicMock in every test that
constructs an AgentSearchRetriever instance.

Test organisation
-----------------
TestHelpers          — pure-function tests; no patching needed
TestInit             — __init__ config validation and successful construction
TestSearch           — search(), _do_search(), and _parse_result() behaviour
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.services.agent_search_retriever import (
    AgentSearchRetriever,
    _extract_content,
    _source_from_name,
    _struct_to_dict,
)
from app.services.policy_retrieval import PolicyDocument

# ---------------------------------------------------------------------------
# Helpers shared across test classes
# ---------------------------------------------------------------------------

_VALID_SETTINGS = {
    "AGENT_SEARCH_PROJECT": "test-project",
    "AGENT_SEARCH_ENGINE_ID": "test-engine",
    "AGENT_SEARCH_LOCATION": "global",
}


def _mock_settings(**overrides) -> MagicMock:
    """Return a MagicMock with AgentSearch config attributes set."""
    attrs = {**_VALID_SETTINGS, **overrides}
    m = MagicMock()
    for k, v in attrs.items():
        setattr(m, k, v)
    return m


def _build_retriever(settings_mock=None, **setting_overrides):
    """
    Construct an AgentSearchRetriever with a mocked SearchServiceClient.

    Returns (retriever, mock_client).  The mock_client is already set as
    retriever._client, so callers can configure return values directly.
    """
    sm = settings_mock or _mock_settings(**setting_overrides)
    with patch("app.services.agent_search_retriever.settings", sm):
        with patch("google.cloud.discoveryengine_v1.SearchServiceClient") as mock_cls:
            mock_client = mock_cls.return_value
            retriever = AgentSearchRetriever()
            # Keep the same mock_client that __init__ stored
            return retriever, mock_client


def _make_raw_result(
    doc_id: str = "direct_deposit_change",
    struct_data_return: dict | None = None,
    derived_data_return: dict | None = None,
    relevance_score: float = 0.95,
) -> tuple[MagicMock, dict, dict]:
    """
    Return (mock_result, struct_dict, derived_dict).

    struct_dict  — what _struct_to_dict returns for result.document.struct_data
    derived_dict — what _struct_to_dict returns for result.document.derived_struct_data

    The caller patches _struct_to_dict and routes by object identity.
    """
    result = MagicMock()
    result.relevance_score = relevance_score
    result.document.name = (
        f"projects/p/locations/global/collections/default_collection"
        f"/dataStores/store/branches/default_branch/documents/{doc_id}"
    )
    result.document.struct_data = MagicMock(name="struct_data")
    result.document.derived_struct_data = MagicMock(name="derived_struct_data")

    sd = struct_data_return if struct_data_return is not None else {}
    dd = (
        derived_data_return
        if derived_data_return is not None
        else {"extractive_answers": [{"content": "Default policy content."}]}
    )
    return result, sd, dd


def _struct_to_dict_side_effect(
    result: MagicMock, struct_dict: dict, derived_dict: dict
):
    """Build a side_effect function that routes by object identity."""

    def side_effect(struct):
        if struct is result.document.struct_data:
            return struct_dict
        if struct is result.document.derived_struct_data:
            return derived_dict
        return {}

    return side_effect


# ===========================================================================
# TestHelpers — pure-function tests; no mocking
# ===========================================================================


class TestSourceFromName:
    def test_extracts_last_segment(self):
        name = (
            "projects/123/locations/global/collections/default_collection"
            "/dataStores/store/branches/default_branch/documents/direct_deposit_change"
        )
        assert _source_from_name(name) == "direct_deposit_change"

    def test_empty_string_returns_unknown(self):
        assert _source_from_name("") == "unknown"

    def test_trailing_slash_stripped(self):
        assert _source_from_name("a/b/c/") == "c"

    def test_single_segment(self):
        assert _source_from_name("just_an_id") == "just_an_id"


class TestExtractContent:
    def test_returns_first_extractive_answer(self):
        derived = {"extractive_answers": [{"content": "Answer text."}]}
        assert _extract_content(derived) == "Answer text."

    def test_falls_back_to_segment_when_no_answers(self):
        derived = {"extractive_segments": [{"content": "Segment text."}]}
        assert _extract_content(derived) == "Segment text."

    def test_prefers_answer_over_segment(self):
        derived = {
            "extractive_answers": [{"content": "Answer."}],
            "extractive_segments": [{"content": "Segment."}],
        }
        assert _extract_content(derived) == "Answer."

    def test_empty_dict_returns_empty_string(self):
        assert _extract_content({}) == ""

    def test_empty_answers_list_falls_back_to_segments(self):
        derived = {
            "extractive_answers": [],
            "extractive_segments": [{"content": "Fallback."}],
        }
        assert _extract_content(derived) == "Fallback."

    def test_answer_with_empty_content_falls_back(self):
        derived = {
            "extractive_answers": [{"content": ""}],
            "extractive_segments": [{"content": "Segment fallback."}],
        }
        assert _extract_content(derived) == "Segment fallback."


class TestStructToDict:
    def test_returns_empty_dict_for_none(self):
        assert _struct_to_dict(None) == {}

    def test_returns_empty_dict_for_non_proto_object(self):
        # MagicMock is not a proto message; MessageToDict raises; we return {}
        assert _struct_to_dict(MagicMock()) == {}

    def test_returns_empty_dict_on_exception(self):
        class Broken:
            pass

        assert _struct_to_dict(Broken()) == {}


# ===========================================================================
# TestInit — __init__ configuration validation
# ===========================================================================


class TestInit:
    def test_raises_when_project_missing(self):
        with pytest.raises(RuntimeError, match="AGENT_SEARCH_PROJECT"):
            with patch(
                "app.services.agent_search_retriever.settings",
                _mock_settings(AGENT_SEARCH_PROJECT=""),
            ):
                with patch("google.cloud.discoveryengine_v1.SearchServiceClient"):
                    AgentSearchRetriever()

    def test_raises_when_engine_id_missing(self):
        with pytest.raises(RuntimeError, match="AGENT_SEARCH_ENGINE_ID"):
            with patch(
                "app.services.agent_search_retriever.settings",
                _mock_settings(AGENT_SEARCH_ENGINE_ID=""),
            ):
                with patch("google.cloud.discoveryengine_v1.SearchServiceClient"):
                    AgentSearchRetriever()

    def test_raises_listing_all_missing_fields(self):
        with pytest.raises(RuntimeError) as exc_info:
            with patch(
                "app.services.agent_search_retriever.settings",
                _mock_settings(AGENT_SEARCH_PROJECT="", AGENT_SEARCH_ENGINE_ID=""),
            ):
                with patch("google.cloud.discoveryengine_v1.SearchServiceClient"):
                    AgentSearchRetriever()
        msg = str(exc_info.value)
        assert "AGENT_SEARCH_PROJECT" in msg
        assert "AGENT_SEARCH_ENGINE_ID" in msg

    def test_successful_init_sets_name(self):
        retriever, _ = _build_retriever()
        assert retriever.name == "agent-search/test-engine"

    def test_successful_init_status_is_ok(self):
        retriever, _ = _build_retriever()
        assert retriever.status == "ok"

    def test_serving_config_uses_correct_path(self):
        retriever, _ = _build_retriever()
        assert "test-project" in retriever._serving_config
        assert "test-engine" in retriever._serving_config
        assert "global" in retriever._serving_config
        assert "default_serving_config" in retriever._serving_config

    def test_custom_location_reflected_in_serving_config(self):
        retriever, _ = _build_retriever(AGENT_SEARCH_LOCATION="us-central1")
        assert "us-central1" in retriever._serving_config


# ===========================================================================
# TestSearch — search() and result parsing
# ===========================================================================


class TestSearch:
    def test_happy_path_returns_policy_document(self):
        retriever, mock_client = _build_retriever()
        mock_result, sd, dd = _make_raw_result(
            doc_id="direct_deposit_change",
            struct_data_return={
                "title": "Adding or Changing Your Direct Deposit",
                "citation": "Policy Reference: HR-PAY-001 | Direct Deposit Administration Policy",
            },
            derived_data_return={
                "extractive_answers": [
                    {"content": "Employees may add or modify direct deposit accounts."}
                ]
            },
        )
        mock_client.search.return_value = [mock_result]

        with patch(
            "app.services.agent_search_retriever._struct_to_dict",
            side_effect=_struct_to_dict_side_effect(mock_result, sd, dd),
        ):
            docs = retriever.search("how do I change my direct deposit?")

        assert len(docs) == 1
        doc = docs[0]
        assert isinstance(doc, PolicyDocument)
        assert doc.title == "Adding or Changing Your Direct Deposit"
        assert "HR-PAY-001" in doc.citation
        assert "direct deposit accounts" in doc.content
        assert doc.source == "direct_deposit_change"

    def test_empty_search_results_return_empty_list(self):
        retriever, mock_client = _build_retriever()
        mock_client.search.return_value = []
        docs = retriever.search("anything")
        assert docs == []

    def test_api_error_is_caught_and_returns_empty_list(self):
        retriever, mock_client = _build_retriever()
        mock_client.search.side_effect = Exception("UNAVAILABLE: backend unreachable")
        docs = retriever.search("direct deposit question")
        assert docs == []  # graceful degradation — never raises

    def test_top_k_limits_documents_returned(self):
        retriever, mock_client = _build_retriever()

        # Provide 5 results from the API; expect top_k=2 to limit output
        mock_results = []
        sds = []
        dds = []
        for i in range(5):
            r, sd, dd = _make_raw_result(
                doc_id=f"policy_{i}",
                struct_data_return={"title": f"Policy {i}", "citation": f"HR-00{i}"},
                derived_data_return={
                    "extractive_answers": [{"content": f"Content {i}"}]
                },
            )
            mock_results.append(r)
            sds.append((r, sd, dd))

        mock_client.search.return_value = mock_results

        def multi_side_effect(struct):
            for r, sd, dd in sds:
                if struct is r.document.struct_data:
                    return sd
                if struct is r.document.derived_struct_data:
                    return dd
            return {}

        with patch(
            "app.services.agent_search_retriever._struct_to_dict",
            side_effect=multi_side_effect,
        ):
            docs = retriever.search("test query", top_k=2)

        assert len(docs) == 2

    def test_missing_struct_metadata_falls_back_to_source_id_as_title(self):
        retriever, mock_client = _build_retriever()
        mock_result, sd, dd = _make_raw_result(
            doc_id="split_deposit",
            struct_data_return={},  # nothing ingested in struct_data
            derived_data_return={
                "extractive_answers": [{"content": "Split deposit content."}]
            },
        )
        mock_client.search.return_value = [mock_result]

        with patch(
            "app.services.agent_search_retriever._struct_to_dict",
            side_effect=_struct_to_dict_side_effect(mock_result, sd, dd),
        ):
            docs = retriever.search("split deposit")

        assert len(docs) == 1
        # Title falls back to the document ID from the resource name
        assert docs[0].title == "split_deposit"
        assert docs[0].citation == "HR Policy: split_deposit"

    def test_missing_extractive_content_still_returns_document(self):
        retriever, mock_client = _build_retriever()
        mock_result, sd, dd = _make_raw_result(
            doc_id="effective_dates",
            struct_data_return={"title": "Effective Date Policy", "citation": "HR-PAY-003"},
            derived_data_return={},  # no extractive content
        )
        mock_client.search.return_value = [mock_result]

        with patch(
            "app.services.agent_search_retriever._struct_to_dict",
            side_effect=_struct_to_dict_side_effect(mock_result, sd, dd),
        ):
            docs = retriever.search("effective date")

        assert len(docs) == 1
        assert docs[0].title == "Effective Date Policy"
        assert "(no extractive content" in docs[0].content

    def test_multiple_results_all_mapped(self):
        retriever, mock_client = _build_retriever()
        r1, sd1, dd1 = _make_raw_result(
            doc_id="direct_deposit_change",
            struct_data_return={"title": "Direct Deposit Policy", "citation": "HR-PAY-001"},
            derived_data_return={"extractive_answers": [{"content": "Change your deposit."}]},
        )
        r2, sd2, dd2 = _make_raw_result(
            doc_id="effective_dates",
            struct_data_return={"title": "Effective Date Policy", "citation": "HR-PAY-003"},
            derived_data_return={"extractive_answers": [{"content": "Changes take effect next payroll."}]},
        )
        mock_client.search.return_value = [r1, r2]

        def side_effect(struct):
            for r, sd, dd in [(r1, sd1, dd1), (r2, sd2, dd2)]:
                if struct is r.document.struct_data:
                    return sd
                if struct is r.document.derived_struct_data:
                    return dd
            return {}

        with patch(
            "app.services.agent_search_retriever._struct_to_dict",
            side_effect=side_effect,
        ):
            docs = retriever.search("direct deposit effective date", top_k=3)

        assert len(docs) == 2
        assert docs[0].source == "direct_deposit_change"
        assert docs[1].source == "effective_dates"

    def test_malformed_single_result_is_skipped_not_fatal(self):
        retriever, mock_client = _build_retriever()

        # Use a plain class so raising on .document access doesn't infect MagicMock
        class BadResult:
            @property
            def document(self):
                raise RuntimeError("corrupt response entry")

        bad_result = BadResult()

        good_result, sd, dd = _make_raw_result(
            doc_id="good_doc",
            struct_data_return={"title": "Good Policy", "citation": "HR-001"},
            derived_data_return={"extractive_answers": [{"content": "Good content."}]},
        )
        mock_client.search.return_value = [bad_result, good_result]

        with patch(
            "app.services.agent_search_retriever._struct_to_dict",
            side_effect=_struct_to_dict_side_effect(good_result, sd, dd),
        ):
            docs = retriever.search("policy question")

        # bad_result is skipped; good_result is returned
        assert len(docs) == 1
        assert docs[0].title == "Good Policy"

    def test_to_dict_output_matches_expected_shape(self):
        """Verify PolicyDocument.to_dict() shape matches what search_hr_policies returns."""
        retriever, mock_client = _build_retriever()
        mock_result, sd, dd = _make_raw_result(
            doc_id="employee_data_privacy",
            struct_data_return={"title": "Data Privacy Policy", "citation": "HR-SEC-001"},
            derived_data_return={"extractive_answers": [{"content": "Employee data is protected."}]},
        )
        mock_client.search.return_value = [mock_result]

        with patch(
            "app.services.agent_search_retriever._struct_to_dict",
            side_effect=_struct_to_dict_side_effect(mock_result, sd, dd),
        ):
            docs = retriever.search("data privacy")

        d = docs[0].to_dict()
        assert set(d.keys()) == {"title", "section", "excerpt", "source", "citation"}
        assert d["title"] == "Data Privacy Policy"
        assert d["citation"] == "HR-SEC-001"
        assert d["source"] == "employee_data_privacy"
        assert isinstance(d["excerpt"], str)
