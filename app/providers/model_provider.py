"""
Model provider abstraction for the Benefits Assistant.

Two implementations:
  LocalFallbackProvider  — deterministic keyword classification + template synthesis.
                           Used when USE_GEMINI=false or when credentials are absent.
                           Tests always run against this provider.

  GeminiProvider         — Google Gemini via the google-genai SDK (2.x).
                           Requires GEMINI_API_KEY (AI Studio) or GOOGLE_CLOUD_PROJECT
                           with Application Default Credentials (Vertex AI).
                           Responses clearly indicate which provider was used.

The language model is used ONLY for:
  - Intent classification (payroll / policy / both / unsupported)
  - Natural language synthesis of the final response

The language model is NEVER used for:
  - Authentication decisions
  - Authorization / cross-employee access checks
  - PII detection or masking
  - Routing refusals
"""
from __future__ import annotations

import json
import logging
import re
import time
from abc import ABC, abstractmethod

from pydantic import BaseModel, field_validator

from app.config import settings

logger = logging.getLogger(__name__)

# ── Output schema ──────────────────────────────────────────────────────────────

VALID_INTENTS = frozenset({"payroll", "policy", "both", "unsupported"})


class IntentClassification(BaseModel):
    intent: str
    reasoning: str = ""

    @field_validator("intent")
    @classmethod
    def validate_intent(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in VALID_INTENTS:
            logger.warning("Model returned unknown intent %r, defaulting to 'unsupported'", v)
            return "unsupported"
        return v


# ── Abstract interface ─────────────────────────────────────────────────────────


class ModelProvider(ABC):
    """Abstract model provider. Implement for Gemini or local fallback."""

    @abstractmethod
    def classify_intent(self, message: str) -> tuple[IntentClassification, int]:
        """Classify message intent.  Returns (classification, elapsed_ms)."""
        ...

    @abstractmethod
    def synthesize_response(
        self,
        intent: str,
        message: str,
        payroll_result: dict | None,
        policy_result: dict | None,
    ) -> tuple[str, int]:
        """Synthesize a natural language response.  Returns (text, elapsed_ms)."""
        ...

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    def status(self) -> str:
        return "ok"


# ── Local deterministic fallback ───────────────────────────────────────────────


class LocalFallbackProvider(ModelProvider):
    """
    Deterministic local provider for tests and credential-free development.
    Uses keyword matching for classification and string templates for synthesis.
    This is NOT a language model.  Responses are labelled accordingly.
    """

    _PAYROLL_KEYWORDS: frozenset[str] = frozenset(
        {
            "paycheck", "payroll", "bank account", "account", "routing",
            "direct deposit", "deposit", "bank", "pay", "payment", "salary",
            "wages", "last four", "split", "percentage", "allocation",
            "which account", "my account", "paid",
        }
    )
    _POLICY_KEYWORDS: frozenset[str] = frozenset(
        {
            "policy", "how do i", "how to", "when will", "how long", "rules",
            "update", "change", "add", "effective", "take effect", "process",
            "procedure", "allowed", "can i", "what happens", "why didn't",
            "why did", "failed", "delayed", "missing", "not received",
            "not arrive", "didn't arrive", "didnt arrive", "split",
        }
    )

    def classify_intent(self, message: str) -> tuple[IntentClassification, int]:
        t0 = time.perf_counter()
        msg = message.lower()
        has_payroll = any(kw in msg for kw in self._PAYROLL_KEYWORDS)
        has_policy = any(kw in msg for kw in self._POLICY_KEYWORDS)

        if has_payroll and has_policy:
            intent = "both"
        elif has_payroll:
            intent = "payroll"
        elif has_policy:
            intent = "policy"
        else:
            intent = "unsupported"

        elapsed = int((time.perf_counter() - t0) * 1000)
        return (
            IntentClassification(
                intent=intent,
                reasoning=f"local-keyword-match payroll={has_payroll} policy={has_policy}",
            ),
            elapsed,
        )

    def synthesize_response(
        self,
        intent: str,
        message: str,
        payroll_result: dict | None,
        policy_result: dict | None,
    ) -> tuple[str, int]:
        t0 = time.perf_counter()
        parts: list[str] = []

        if payroll_result and not payroll_result.get("error"):
            dd = payroll_result.get("direct_deposit") or {}
            accounts: list[dict] = dd.get("accounts", [])
            if accounts:
                if len(accounts) == 1:
                    a = accounts[0]
                    parts.append(
                        f"Your paycheck is deposited to a {a['account_type']} account "
                        f"at {a['bank_name']} ending in {a['last_four']} "
                        f"(100% allocation, status: {a['status']})."
                    )
                else:
                    parts.append("Your paycheck is split across the following accounts:")
                    for a in accounts:
                        parts.append(
                            f"  • {a['account_type'].capitalize()} at {a['bank_name']} "
                            f"ending in {a['last_four']} — {a['allocation_percent']}% "
                            f"(status: {a['status']})"
                        )

            status = payroll_result.get("payroll_status") or {}
            if status:
                pay_status = status.get("status", "unknown")
                pay_date = status.get("pay_date", "N/A")
                parts.append(
                    f"Your most recent payroll was {pay_status} on {pay_date}."
                )

            upcoming = payroll_result.get("upcoming_pay_date")
            if upcoming:
                parts.append(f"Your next pay date is {upcoming}.")

        if policy_result and not policy_result.get("error"):
            docs: list[dict] = policy_result.get("documents", [])
            if docs:
                top = docs[0]
                parts.append(f"\n{top.get('excerpt', '')}")

        if not parts:
            return (
                "I was unable to find specific information to answer your question. "
                "Please contact HR or Payroll directly for further assistance.",
                int((time.perf_counter() - t0) * 1000),
            )

        return "\n".join(parts), int((time.perf_counter() - t0) * 1000)

    @property
    def name(self) -> str:
        return "local-fallback"

    @property
    def status(self) -> str:
        return "ok (local-fallback, not Gemini)"


# ── Gemini provider ────────────────────────────────────────────────────────────

_CLASSIFY_PROMPT = """\
You are a benefits assistant router. Classify the employee question into exactly one category.

Categories:
  payroll   — questions about THIS employee's own paycheck, bank account, deposit status,
               or account details.
  policy    — questions about general HR policies, procedures, or rules that apply to everyone.
  both      — questions that require BOTH employee-specific payroll data AND policy context
               (e.g. "Why didn't my paycheck arrive?" needs payroll status + delay policy).
  unsupported — questions outside direct-deposit and payroll scope.

Respond with valid JSON ONLY, no markdown fences:
{{"intent": "<category>", "reasoning": "<one sentence>"}}

Question: {message}
"""

_SYNTHESIZE_PROMPT = """\
You are a professional HR benefits assistant. Write a concise, accurate response to the employee.

Rules:
- Use only the data provided below. Do not invent figures.
- Never reveal full bank account numbers or full routing numbers. Only last four digits are acceptable.
- If citing a policy document, mention its title.
- Be professional and empathetic.
- If information is insufficient, say so clearly and direct the employee to Payroll.

Employee question: {message}

{payroll_section}
{policy_section}

Response:
"""


class GeminiProvider(ModelProvider):
    """
    Gemini integration using the google-genai SDK 2.x.
    Supports AI Studio (GEMINI_API_KEY) and Vertex AI (GOOGLE_CLOUD_PROJECT + ADC).
    Do not use vertexai.generative_models — that API is deprecated.
    """

    def __init__(self) -> None:
        try:
            from google import genai
            from google.genai import types as genai_types
        except ImportError as exc:
            raise RuntimeError(
                "google-genai package not installed. Run: pip install google-genai"
            ) from exc

        self._genai = genai
        self._types = genai_types

        if settings.use_gemini_api_key:
            self._client = genai.Client(api_key=settings.GEMINI_API_KEY)
            logger.info("GeminiProvider: using AI Studio (API key)")
        elif settings.use_vertex_ai:
            self._client = genai.Client(
                vertexai=True,
                project=settings.GOOGLE_CLOUD_PROJECT,
                location=settings.GOOGLE_CLOUD_LOCATION,
            )
            logger.info(
                "GeminiProvider: using Vertex AI project=%s location=%s",
                settings.GOOGLE_CLOUD_PROJECT,
                settings.GOOGLE_CLOUD_LOCATION,
            )
        else:
            raise RuntimeError(
                "USE_GEMINI=true but neither GEMINI_API_KEY nor GOOGLE_CLOUD_PROJECT is set."
            )

    def _call(self, prompt: str, temperature: float = 0.2) -> tuple[str, int]:
        t0 = time.perf_counter()
        response = self._client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=prompt,
            config=self._types.GenerateContentConfig(
                temperature=temperature,
                max_output_tokens=1024,
            ),
        )
        elapsed = int((time.perf_counter() - t0) * 1000)
        return response.text or "", elapsed

    def classify_intent(self, message: str) -> tuple[IntentClassification, int]:
        prompt = _CLASSIFY_PROMPT.format(message=message)
        raw, elapsed = self._call(prompt, temperature=0.1)
        # Strip markdown code fences if the model included them
        raw = re.sub(r"```(?:json)?\s*", "", raw).strip()
        try:
            data = json.loads(raw)
            classification = IntentClassification(
                intent=data.get("intent", "unsupported"),
                reasoning=data.get("reasoning", ""),
            )
        except (json.JSONDecodeError, Exception) as exc:
            logger.warning("Gemini classification parse error: %s — raw=%r", exc, raw[:200])
            classification = IntentClassification(intent="unsupported", reasoning="parse-error")
        return classification, elapsed

    def synthesize_response(
        self,
        intent: str,
        message: str,
        payroll_result: dict | None,
        policy_result: dict | None,
    ) -> tuple[str, int]:
        payroll_section = ""
        if payroll_result and not payroll_result.get("error"):
            payroll_section = "Payroll data:\n" + json.dumps(payroll_result, indent=2)

        policy_section = ""
        if policy_result and not policy_result.get("error"):
            docs = policy_result.get("documents", [])
            policy_section = "Policy documents:\n" + "\n\n".join(
                f"[{d.get('title', '')}]\n{d.get('excerpt', '')}\nCitation: {d.get('citation', '')}"
                for d in docs
            )

        prompt = _SYNTHESIZE_PROMPT.format(
            message=message,
            payroll_section=payroll_section,
            policy_section=policy_section,
        )
        return self._call(prompt, temperature=0.3)

    @property
    def name(self) -> str:
        return f"gemini/{settings.GEMINI_MODEL}"


# ── Factory ────────────────────────────────────────────────────────────────────

_provider: ModelProvider | None = None


def get_model_provider() -> ModelProvider:
    """
    Return the configured model provider.
    Falls back to LocalFallbackProvider if Gemini is not configured or fails to init.
    """
    global _provider
    if _provider is not None:
        return _provider

    if settings.USE_GEMINI:
        try:
            _provider = GeminiProvider()
            return _provider
        except Exception as exc:
            logger.warning("Gemini provider unavailable (%s). Using local fallback.", exc)

    _provider = LocalFallbackProvider()
    return _provider


def reset_provider() -> None:
    """Reset the cached provider — used in tests to force a fresh instance."""
    global _provider
    _provider = None
