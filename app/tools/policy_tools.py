"""
Policy specialist tools — Phase 1 local retrieval.

search_hr_policies() is the single tool exposed to the policy specialist.
The retrieval backend is cleanly isolated: swap LocalKeywordRetriever for
Vertex AI Search / RAG Engine in Phase 2 with no change to this function's signature.
"""
from __future__ import annotations

import logging

from app.services.policy_retrieval import get_policy_retriever

logger = logging.getLogger(__name__)


def search_hr_policies(query: str, top_k: int = 3) -> dict:
    """
    Search HR policy documents for content relevant to the query.

    Returns a dict with:
      - documents: list of {title, section, excerpt, source, citation}
      - retriever: name of the retrieval backend used
      - query: the search query (for logging / debugging)

    Phase 1: LocalKeywordRetriever reads from data/policies/*.md
    Phase 2: replace with Vertex AI Search or RAG Engine
    """
    retriever = get_policy_retriever()
    try:
        docs = retriever.search(query, top_k=top_k)
        return {
            "query": query,
            "documents": [d.to_dict() for d in docs],
            "retriever": retriever.name,
        }
    except Exception as exc:
        logger.error("Policy retrieval error for query=%r: %s", query, exc)
        return {
            "query": query,
            "documents": [],
            "retriever": retriever.name,
            "error": f"Retrieval failed: {exc}",
        }
