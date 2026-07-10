"""
Policy retrieval service — Phase 1 (local keyword) and Phase 2 (Agent Search).

Phase 1 — LocalKeywordRetriever (default, USE_AGENT_SEARCH=false):
  Reads *.md files from data/policies/ at startup and scores them against
  queries using simple term frequency.  No external dependencies.

Phase 2 — AgentSearchRetriever (opt-in, USE_AGENT_SEARCH=true):
  Delegates to Google Cloud Agent Search (Discovery Engine) for semantic
  retrieval with extractive answers.  Requires AGENT_SEARCH_PROJECT and
  AGENT_SEARCH_ENGINE_ID to be set.  Falls back to LocalKeywordRetriever
  automatically if the retriever cannot be initialised.

Call sites (search_hr_policies, HealthResponse, etc.) are unchanged across
both phases — they only call get_policy_retriever() and use PolicyRetriever's
interface.
"""
from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

_POLICIES_DIR = Path(__file__).parent.parent.parent / "data" / "policies"

_STOPWORDS = frozenset(
    "a an the and or but in on at to for of with is are was were be been "
    "being have has had do does did will would could should may might must "
    "shall can i my me your our their his her its this that these those "
    "which who what when where how why not no yes".split()
)


@dataclass
class PolicyDocument:
    title: str
    section: str
    content: str
    source: str       # filename, e.g. "split_deposit.md"
    citation: str     # formal citation string
    score: float = 0.0

    def excerpt(self, max_chars: int = 400) -> str:
        """Return the most relevant portion of the document content."""
        clean = re.sub(r"\n{3,}", "\n\n", self.content)
        return clean[:max_chars].strip() + ("…" if len(clean) > max_chars else "")

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "section": self.section,
            "excerpt": self.excerpt(),
            "source": self.source,
            "citation": self.citation,
        }


class PolicyRetriever(ABC):
    """
    Interface for policy retrieval.
    Phase 1: LocalKeywordRetriever.
    Phase 2: VertexAISearchRetriever / RAG Engine.
    """

    @abstractmethod
    def search(self, query: str, top_k: int = 3) -> list[PolicyDocument]: ...

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    def status(self) -> str:
        return "ok"


class LocalKeywordRetriever(PolicyRetriever):
    """
    Phase 1 local retrieval.  Reads .md files at startup and scores them
    against queries using term frequency weighted by field (title > section > body).
    NOT semantic search.
    """

    def __init__(self, policies_dir: Path = _POLICIES_DIR) -> None:
        self._docs: list[PolicyDocument] = []
        self._load(policies_dir)

    def _load(self, policies_dir: Path) -> None:
        if not policies_dir.exists():
            logger.warning("Policies directory not found: %s", policies_dir)
            return
        for path in sorted(policies_dir.glob("*.md")):
            try:
                text = path.read_text(encoding="utf-8")
                self._docs.append(self._parse(text, path))
            except Exception as exc:
                logger.error("Failed to load policy %s: %s", path.name, exc)
        logger.info("LocalKeywordRetriever: loaded %d policy documents", len(self._docs))

    @staticmethod
    def _parse(text: str, path: Path) -> PolicyDocument:
        lines = text.strip().splitlines()
        title = lines[0].lstrip("#").strip() if lines else path.stem.replace("_", " ").title()
        section = ""
        for line in lines[1:]:
            stripped = line.lstrip("#").strip()
            if line.startswith("##") and stripped:
                section = stripped
                break
        # Find citation line
        citation = f"HR Policy: {title}"
        for line in reversed(lines):
            if line.startswith("Policy Reference:"):
                citation = line.strip()
                break
        return PolicyDocument(
            title=title,
            section=section,
            content=text,
            source=path.name,
            citation=citation,
        )

    @staticmethod
    def _terms(text: str) -> list[str]:
        return [w for w in re.findall(r"\b[a-z]{2,}\b", text.lower()) if w not in _STOPWORDS]

    def _score(self, query_terms: list[str], doc: PolicyDocument) -> float:
        score = 0.0
        title_terms = self._terms(doc.title)
        section_terms = self._terms(doc.section)
        body_terms = self._terms(doc.content)
        body_freq: dict[str, int] = {}
        for t in body_terms:
            body_freq[t] = body_freq.get(t, 0) + 1
        for term in query_terms:
            if term in title_terms:
                score += 5.0
            if term in section_terms:
                score += 2.0
            score += body_freq.get(term, 0) * 0.3
        return score

    def search(self, query: str, top_k: int = 3) -> list[PolicyDocument]:
        if not self._docs:
            return []
        terms = self._terms(query)
        if not terms:
            return self._docs[:top_k]
        scored = [(self._score(terms, doc), doc) for doc in self._docs]
        scored.sort(key=lambda x: x[0], reverse=True)
        results = []
        for score, doc in scored[:top_k]:
            if score > 0:
                doc.score = score
                results.append(doc)
        return results

    @property
    def name(self) -> str:
        return "local-keyword-retriever (Phase 1)"

    @property
    def status(self) -> str:
        return "ok" if self._docs else "no-documents-loaded"


_retriever: PolicyRetriever | None = None


def get_policy_retriever() -> PolicyRetriever:
    """
    Return the configured policy retriever, creating it on first call.

    Selection logic:
      USE_AGENT_SEARCH=false (default) → LocalKeywordRetriever
      USE_AGENT_SEARCH=true            → AgentSearchRetriever
                                         (falls back to LocalKeywordRetriever
                                          if init fails or config is incomplete)
    """
    global _retriever
    if _retriever is not None:
        return _retriever

    if settings.USE_AGENT_SEARCH:
        try:
            # Lazy import avoids circular dependency:
            # agent_search_retriever → policy_retrieval (for ABC / dataclass)
            from app.services.agent_search_retriever import AgentSearchRetriever

            _retriever = AgentSearchRetriever()
            logger.info(
                "get_policy_retriever: using AgentSearchRetriever "
                "(engine=%s location=%s)",
                settings.AGENT_SEARCH_ENGINE_ID,
                settings.AGENT_SEARCH_LOCATION,
            )
        except Exception as exc:
            logger.warning(
                "AgentSearchRetriever could not be initialised (%s); "
                "falling back to LocalKeywordRetriever.",
                exc,
            )
            _retriever = LocalKeywordRetriever()
    else:
        _retriever = LocalKeywordRetriever()

    return _retriever


def reset_retriever() -> None:
    """Reset the cached retriever singleton.  Used in tests for isolation."""
    global _retriever
    _retriever = None
