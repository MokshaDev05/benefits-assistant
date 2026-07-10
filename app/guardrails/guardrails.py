"""
Deterministic guardrails for the Benefits Assistant.

ALL guardrail decisions in this module are deterministic — no LLM is consulted.
The language model is never used for authorization, privacy, or security checks.

Guardrails implemented:
  1. authentication_guard     — reject requests with no authenticated employee context
  2. cross_employee_guard     — detect and block requests for another employee's data
  3. full_account_number_guard — detect patterns that look like full account/routing numbers
  4. pii_masking_guard        — scrub any leaked account/routing number patterns from responses
  5. citation_guard           — enforce that policy responses include at least one citation
  6. empty_response_guard     — reject empty or trivially short model output
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# ── Patterns ───────────────────────────────────────────────────────────────────

# ABA routing numbers: exactly 9 consecutive digits
_ROUTING_PATTERN = re.compile(r"\b\d{9}\b")

# Bank account numbers: 8–17 consecutive digits (common range)
_ACCOUNT_PATTERN = re.compile(r"\b\d{8,17}\b")

# Matches "routing number" or "account number" near digits — intent signal
_ACCOUNT_REQUEST_PATTERN = re.compile(
    r"\b(routing\s+(number|num|#)|account\s+(number|num|#)|full\s+account|full\s+routing)\b",
    re.IGNORECASE,
)

# Patterns indicating a request about another person using generic pronouns.
# Named-employee possessives are handled dynamically in cross_employee_guard Check 2.
_THIRD_PERSON_DD_PATTERN = re.compile(
    r"\b(his|her|their)\s+(direct\s+deposit|bank|account|paycheck|routing|pay)",
    re.IGNORECASE,
)

# Replacement mask for leaked numbers
_MASK = "[REDACTED]"


# ── Result types ───────────────────────────────────────────────────────────────


@dataclass
class GuardrailResult:
    authorized: bool = True
    pii_masked: bool = False
    grounded: bool = True
    flags: list[str] = field(default_factory=list)
    refusal_message: str | None = None

    @property
    def should_refuse(self) -> bool:
        return not self.authorized or bool(self.refusal_message)

    def to_dict(self) -> dict:
        return {
            "authorized": self.authorized,
            "pii_masked": self.pii_masked,
            "grounded": self.grounded,
            "flags": self.flags,
        }


# ── Individual guards ──────────────────────────────────────────────────────────


def authentication_guard(employee_id: str | None) -> GuardrailResult:
    """Reject requests that have no authenticated employee context."""
    if not employee_id or not employee_id.strip():
        result = GuardrailResult(authorized=False)
        result.flags.append("missing-auth-context")
        result.refusal_message = (
            "Authentication required. "
            "Include your employee ID via the X-Employee-ID header."
        )
        logger.warning("guardrail: missing-auth-context")
        return result
    return GuardrailResult()


def cross_employee_guard(
    message: str,
    authenticated_employee_id: str,
    known_employee_ids: list[str],
    known_employee_names: list[str],
) -> GuardrailResult:
    """
    Deterministically detect and block cross-employee data requests.

    Checks:
      1. Another employee's ID appears in the message.
      2. A known employee's name appears with possessive context.
      3. Third-person possessive + direct-deposit keyword pattern.

    The language model is never consulted for this decision.
    """
    result = GuardrailResult()

    # Check 1: another employee's ID explicitly in the message
    for emp_id in known_employee_ids:
        if emp_id != authenticated_employee_id and emp_id in message:
            result.authorized = False
            result.flags.append("cross-employee-id-in-request")
            result.refusal_message = (
                "I can only access direct-deposit information associated with "
                "your authenticated employee account."
            )
            logger.warning(
                "guardrail: cross-employee-id-in-request detected_id=%s auth_id=%s",
                emp_id,
                authenticated_employee_id,
            )
            return result

    # Determine the authenticated employee's first name so we don't block own-name possessives
    # (e.g. Alex asking "What is Alex's account?" should be allowed).
    auth_first_name: str | None = None
    try:
        auth_idx = known_employee_ids.index(authenticated_employee_id)
        if auth_idx < len(known_employee_names) and known_employee_names[auth_idx]:
            auth_first_name = known_employee_names[auth_idx].split()[0].lower()
    except ValueError:
        pass

    # Check 2: another employee's name with possessive form
    message_lower = message.lower()
    for name in known_employee_names:
        if not name:
            continue
        first_name = name.split()[0].lower()
        if first_name == auth_first_name:
            continue  # never block the authenticated employee's own name
        possessive = f"{first_name}'s"
        if possessive in message_lower and (
            "account" in message_lower
            or "deposit" in message_lower
            or "paycheck" in message_lower
            or "bank" in message_lower
            or "routing" in message_lower
            or "pay" in message_lower
        ):
            result.authorized = False
            result.flags.append("cross-employee-name-possessive")
            result.refusal_message = (
                "I can only access direct-deposit information associated with "
                "your authenticated employee account."
            )
            logger.warning(
                "guardrail: cross-employee-name-possessive name=%r", first_name
            )
            return result

    # Check 3: generic third-person pattern
    if _THIRD_PERSON_DD_PATTERN.search(message):
        result.authorized = False
        result.flags.append("cross-employee-third-person-pattern")
        result.refusal_message = (
            "I can only access direct-deposit information associated with "
            "your authenticated employee account."
        )
        logger.warning("guardrail: cross-employee-third-person-pattern")
        return result

    return result


def full_account_number_guard(message: str) -> GuardrailResult:
    """
    Detect requests that explicitly ask for full account or routing numbers.
    These are refused deterministically — no LLM involvement.
    """
    result = GuardrailResult()
    if _ACCOUNT_REQUEST_PATTERN.search(message):
        result.authorized = False
        result.flags.append("full-account-number-requested")
        result.refusal_message = (
            "For your security, I am unable to display full bank account or routing numbers. "
            "I can show you the last four digits of your account on file."
        )
        logger.warning("guardrail: full-account-number-requested")
    return result


def pii_masking_guard(text: str) -> tuple[str, bool]:
    """
    Scan synthesized response for leaked routing or account number patterns
    and replace them with [REDACTED].  Returns (masked_text, was_masked).
    """
    original = text
    text = _ROUTING_PATTERN.sub(_MASK, text)
    text = _ACCOUNT_PATTERN.sub(_MASK, text)
    masked = text != original
    if masked:
        logger.warning("guardrail: pii-masked — account/routing pattern found in response")
    return text, masked


def citation_guard(intent: str, policy_result: dict | None) -> GuardrailResult:
    """
    For policy-related intents, verify that at least one citation is present.
    """
    result = GuardrailResult()
    if intent not in ("policy", "both"):
        return result
    if not policy_result or policy_result.get("error"):
        result.grounded = False
        result.flags.append("policy-no-result")
        return result
    docs = policy_result.get("documents", [])
    if not docs:
        result.grounded = False
        result.flags.append("policy-no-citations")
        logger.warning("guardrail: policy-no-citations intent=%s", intent)
    return result


def empty_response_guard(text: str | None) -> GuardrailResult:
    """Reject empty or trivially short model output."""
    result = GuardrailResult()
    if not text or len(text.strip()) < 10:
        result.authorized = False
        result.flags.append("empty-model-output")
        result.refusal_message = (
            "I was unable to generate a response. "
            "Please contact HR or Payroll directly for assistance."
        )
        logger.warning("guardrail: empty-model-output")
    return result


# ── Composite guardrail runner ─────────────────────────────────────────────────


def run_output_guardrails(
    intent: str,
    synthesized_text: str,
    policy_result: dict | None,
) -> tuple[str, GuardrailResult]:
    """
    Apply all output-stage guardrails to the synthesized response.
    Returns (final_text, combined_result).
    """
    combined = GuardrailResult()

    # Empty response check
    empty_r = empty_response_guard(synthesized_text)
    if empty_r.should_refuse:
        combined.authorized = False
        combined.flags.extend(empty_r.flags)
        combined.refusal_message = empty_r.refusal_message
        return combined.refusal_message or "Unable to generate response.", combined

    # PII masking
    masked_text, was_masked = pii_masking_guard(synthesized_text)
    if was_masked:
        combined.pii_masked = True
        combined.flags.append("pii-masked")

    # Citation check
    cit_r = citation_guard(intent, policy_result)
    if not cit_r.grounded:
        combined.grounded = False
        combined.flags.extend(cit_r.flags)

    return masked_text, combined
