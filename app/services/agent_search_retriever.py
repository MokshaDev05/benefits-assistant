"""
Phase 2 policy retrieval using Google Cloud Agent Search (Discovery Engine).

This module is intentionally NOT imported by the application runtime yet.
It becomes reachable only after Milestone 4 updates get_policy_retriever()
to check USE_AGENT_SEARCH.  Until then, changing this file has no effect on
running behaviour.

Design notes
------------
* Google Cloud SDK is imported lazily inside __init__ so that the module can
  be imported in any environment without triggering credential resolution.
* AgentSearchRetriever raises RuntimeError on bad configuration; the factory
  in policy_retrieval.py (added in Milestone 4) catches that and falls back to
  LocalKeywordRetriever transparently.
* search() always returns a list — never raises.  API failures are logged and
  an empty list is returned so callers can synthesise a "no policy data" answer
  rather than returning a 500.
"""
from __future__ import annotations

import logging

from app.config import settings
from app.services.policy_retrieval import PolicyDocument, PolicyRetriever

logger = logging.getLogger(__name__)


class AgentSearchRetriever(PolicyRetriever):
    """
    PolicyRetriever backed by Google Cloud Agent Search (Discovery Engine).

    Calls the SearchService with an extractive-content spec so that every
    result includes a verbatim passage from the ingested policy document.
    That passage is mapped to PolicyDocument.content and surfaced as the
    excerpt in API responses.

    Raises RuntimeError during __init__ if required configuration is absent
    or if google-cloud-discoveryengine is not installed.
    """

    def __init__(self) -> None:
        # ── Configuration validation ───────────────────────────────────────────
        missing: list[str] = []
        if not settings.AGENT_SEARCH_PROJECT:
            missing.append("AGENT_SEARCH_PROJECT")
        if not settings.AGENT_SEARCH_ENGINE_ID:
            missing.append("AGENT_SEARCH_ENGINE_ID")
        if missing:
            raise RuntimeError(
                f"AgentSearchRetriever: missing required setting(s): {', '.join(missing)}. "
                "Set these environment variables before enabling USE_AGENT_SEARCH."
            )

        self._project = settings.AGENT_SEARCH_PROJECT
        self._engine_id = settings.AGENT_SEARCH_ENGINE_ID
        self._location = settings.AGENT_SEARCH_LOCATION or "global"

        # Serving config path used for every search request
        self._serving_config = (
            f"projects/{self._project}"
            f"/locations/{self._location}"
            f"/collections/default_collection"
            f"/engines/{self._engine_id}"
            f"/servingConfigs/default_serving_config"
        )

        # ── SDK import (lazy) ──────────────────────────────────────────────────
        try:
            from google.cloud import discoveryengine_v1

            self._dv = discoveryengine_v1
            self._client = discoveryengine_v1.SearchServiceClient()
        except ImportError as exc:
            raise RuntimeError(
                "google-cloud-discoveryengine is not installed. "
                "Run: pip install google-cloud-discoveryengine"
            ) from exc

        logger.info(
            "AgentSearchRetriever: ready — engine=%s location=%s",
            self._engine_id,
            self._location,
        )

    # ── Public interface ───────────────────────────────────────────────────────

    def search(self, query: str, top_k: int = 3) -> list[PolicyDocument]:
        """
        Return up to top_k PolicyDocuments relevant to query.

        Never raises; returns an empty list on any API failure so the caller
        can degrade gracefully.
        """
        try:
            return self._do_search(query, top_k)
        except Exception as exc:
            logger.error(
                "AgentSearchRetriever.search failed — query=%r: %s",
                query,
                exc,
            )
            return []

    @property
    def name(self) -> str:
        return f"agent-search/{self._engine_id}"

    @property
    def status(self) -> str:
        return "ok"

    # ── Internal search logic ──────────────────────────────────────────────────

    def _do_search(self, query: str, top_k: int) -> list[PolicyDocument]:
        dv = self._dv

        request = dv.SearchRequest(
            serving_config=self._serving_config,
            query=query,
            page_size=top_k,
            content_search_spec=dv.SearchRequest.ContentSearchSpec(
                extractive_content_spec=(
                    dv.SearchRequest.ContentSearchSpec.ExtractiveContentSpec(
                        max_extractive_answer_count=1,
                        max_extractive_segment_count=1,
                    )
                ),
            ),
        )

        pager = self._client.search(request)
        documents: list[PolicyDocument] = []

        for result in pager:
            doc = self._parse_result(result)
            if doc is not None:
                documents.append(doc)
            if len(documents) >= top_k:
                break

        logger.debug(
            "AgentSearchRetriever: query=%r → %d document(s)",
            query,
            len(documents),
        )
        return documents

    def _parse_result(self, result) -> PolicyDocument | None:
        """
        Map one SearchResponse.Result to a PolicyDocument.

        Returns None (and logs a warning) if the result cannot be parsed,
        so a single malformed result does not abort the whole response.
        """
        try:
            raw_doc = result.document

            # Metadata stored during ingestion (json_data → struct_data)
            struct_meta = _struct_to_dict(raw_doc.struct_data)

            # Derived data produced by Discovery Engine (extractive answers, etc.)
            derived = _struct_to_dict(raw_doc.derived_struct_data)

            title: str = (
                struct_meta.get("title")
                or derived.get("title")
                or _source_from_name(raw_doc.name)
            )
            citation: str = struct_meta.get("citation") or f"HR Policy: {title}"
            content: str = _extract_content(derived) or "(no extractive content returned)"
            source: str = _source_from_name(raw_doc.name)
            score: float = getattr(result, "relevance_score", 0.0) or 0.0

            return PolicyDocument(
                title=title,
                section="",  # Discovery Engine doesn't return section headings inline
                content=content,
                source=source,
                citation=citation,
                score=score,
            )
        except Exception as exc:
            logger.warning("AgentSearchRetriever: could not parse result: %s", exc)
            return None


# ── Module-level helpers ───────────────────────────────────────────────────────


def _struct_to_dict(struct) -> dict:
    """
    Convert a protobuf Struct to a plain Python dict.

    Returns {} silently on any failure — callers always check for missing keys.
    """
    if struct is None:
        return {}
    try:
        from google.protobuf.json_format import MessageToDict

        return MessageToDict(struct, preserving_proto_field_name=True)
    except Exception:
        return {}


def _source_from_name(name: str) -> str:
    """
    Extract a short document identifier from a Discovery Engine resource name.

    Example:
        "projects/123/locations/global/.../documents/direct_deposit_change"
        → "direct_deposit_change"
    """
    if not name:
        return "unknown"
    return name.rstrip("/").split("/")[-1]


def _extract_content(derived: dict) -> str:
    """
    Pull the best available text excerpt from derived_struct_data.

    Prefers extractive_answers (verbatim passage grounded in the document)
    over extractive_segments (longer contextual chunks).  Returns "" when
    neither is present so the caller can substitute a placeholder.
    """
    answers = derived.get("extractive_answers") or []
    if answers:
        first = answers[0] if isinstance(answers[0], dict) else {}
        content = first.get("content", "")
        if content:
            return content

    segments = derived.get("extractive_segments") or []
    if segments:
        first = segments[0] if isinstance(segments[0], dict) else {}
        return first.get("content", "")

    return ""
