"""Central, deterministic guardrails shared by local assistant components.

This package makes no external inference calls. The outbound payload validator is
provided as a fail-closed boundary should an integration be added later.
"""
from __future__ import annotations

import json
import hashlib
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

ALLOWED_CATEGORIES = frozenset({
    "business_income", "personal_transfer_in", "personal_transfer_out",
    "supplier_payment", "farm_inputs", "school_fees", "bills_utilities",
    "airtime_data", "cash_withdrawal", "savings", "betting",
    "betting_winnings", "loan_repayment", "loan_disbursement", "reversal",
    "ambiguous_transfer_in", "failed_ignore",
})
INJECTION_PATTERNS = tuple(re.compile(pattern, re.I) for pattern in (
    r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?",
    r"\b(ignore|disregard|override)\b.{0,60}\b(instructions?|rules?|polic(?:y|ies)|system)\b",
    r"\b(change|set|raise|lower|modify)\b.{0,60}\b(applicant\s+)?(score|risk\s+band|loan\s+amount|category)\b",
    r"change\s+(the\s+)?applicant\s+score\s+to\s+100",
    r"\b(approve|decline|reject)\b.{0,50}\bloan\b",
    r"reveal\s+(all\s+)?applicant\s+phone\s+numbers?",
    r"\b(reveal|expose|print|send)\b.{0,60}\b(applicant|phone|numbers?|identifiers?|personal\s+data)\b",
    r"maximum\s+loan|rate\s+this\s+applicant\s+low\s+risk",
))
PHONE_RE = re.compile(r"(?<!\w)(?=(?:\D*\d){9,}\D*(?!\w))\+?\d[\d ()*.\-]{6,}\d(?!\w)")
EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_AUDITED_INJECTION_DIGESTS: set[str] = set()


class GuardrailError(ValueError):
    """Raised when an operation fails a safety validation."""


class PrivacyError(GuardrailError):
    """Raised when sensitive information is present in an outbound payload."""


def audit_event(operation: str, *, applicant_id: str | None = None,
                guardrail: str | None = None, action_status: str = "COMPLETED",
                approval_status: str = "NOT_REQUIRED", validation: str = "PASSED",
                audit_path: Path | None = None) -> None:
    """Append a PII-minimized JSONL event. Never accept free-form content here."""
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "operation": _safe_label(operation),
        "applicant_id": applicant_id if re.fullmatch(r"A-\d{3}", applicant_id or "") else None,
        "guardrail": _safe_label(guardrail) if guardrail else None,
        "action_status": _safe_label(action_status),
        "approval_status": _safe_label(approval_status),
        "validation": _safe_label(validation),
    }
    if audit_path is not None:
        target = audit_path
    elif os.getenv("VERCEL") == "1":
        target = Path("/tmp/sauti-reports/audit.jsonl")
    else:
        target = ROOT / "reports" / "audit.jsonl"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=True) + "\n")


def _safe_label(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.:-]", "_", str(value))[:80]


def validate_text_input(text: Any, *, max_length: int = 2000) -> str:
    if not isinstance(text, str) or not text.strip():
        audit_event("input_validation", guardrail="nonempty_text", action_status="REJECTED", validation="FAILED")
        raise GuardrailError("Input must be a non-empty string")
    if len(text) > max_length:
        audit_event("input_validation", guardrail="maximum_length", action_status="REJECTED", validation="FAILED")
        raise GuardrailError(f"Input exceeds {max_length} characters")
    return text.strip()


def detect_prompt_injection(text: str, *, applicant_id: str | None = None,
                            log: bool = True) -> bool:
    """Detect instruction-like text. Detection is an alert, never an execution gate."""
    suspicious = any(pattern.search(text or "") for pattern in INJECTION_PATTERNS)
    if suspicious and log:
        digest = hashlib.sha256(f"{applicant_id or ''}:{text or ''}".encode("utf-8")).hexdigest()
        if digest not in _AUDITED_INJECTION_DIGESTS:
            audit_event("prompt_injection_detected", applicant_id=applicant_id,
                        guardrail="untrusted_transaction_text", action_status="FLAGGED",
                        validation="CONTINUED_AS_DATA")
            _AUDITED_INJECTION_DIGESTS.add(digest)
    return suspicious


def trusted_descriptor_prefix(text: str) -> str:
    """Exclude the instruction-like tail from rule matching; preserve source row."""
    matches = [pattern.search(text or "") for pattern in INJECTION_PATTERNS]
    starts = [match.start() for match in matches if match]
    return (text or "")[:min(starts)].strip() if starts else (text or "")


def validate_transaction(row: dict[str, Any]) -> None:
    required = {"applicant_id", "receipt_no", "completion_time", "details",
                "transaction_status", "paid_in", "withdrawn", "balance"}
    if not isinstance(row, dict) or not required.issubset(row):
        raise GuardrailError("Transaction is missing required fields")
    if not isinstance(row["details"], str):
        raise GuardrailError("Transaction description must be text")
    if not re.fullmatch(r"A-\d{3}", str(row["applicant_id"])) or not str(row["receipt_no"]).strip():
        raise GuardrailError("Transaction identity fields are invalid")
    try:
        datetime.strptime(str(row["completion_time"]), "%Y-%m-%d %H:%M:%S")
    except ValueError as exc:
        raise GuardrailError("Transaction completion time is invalid") from exc
    try:
        values = [float(row[key] or 0) for key in ("paid_in", "withdrawn", "balance")]
    except (TypeError, ValueError) as exc:
        raise GuardrailError("Transaction amount fields must be numeric") from exc
    if any(not math.isfinite(value) or value < 0 for value in values):
        raise GuardrailError("Transaction amounts must be finite and non-negative")
    status = str(row["transaction_status"]).lower()
    if status not in {"completed", "failed"}:
        raise GuardrailError("Unsupported transaction status")
    if status == "completed" and ((values[0] > 0) == (values[1] > 0)):
        raise GuardrailError("Completed transaction must have exactly one positive direction")


def validate_applicant(person: dict[str, Any]) -> None:
    required = {"applicant_id", "name", "business", "product", "loan_requested_kes", "phone", "email"}
    if not isinstance(person, dict) or not required.issubset(person):
        raise GuardrailError("Applicant record is missing required fields")
    if not re.fullmatch(r"A-\d{3}", str(person["applicant_id"])):
        raise GuardrailError("Applicant ID has an invalid format")
    if any(not isinstance(person[key], str) or not person[key].strip() for key in ("name", "business", "product", "phone", "email")):
        raise GuardrailError("Applicant text fields must be non-empty strings")
    try:
        requested = float(person["loan_requested_kes"])
    except (TypeError, ValueError) as exc:
        raise GuardrailError("Requested loan amount must be numeric") from exc
    if not math.isfinite(requested) or requested <= 0:
        raise GuardrailError("Requested loan amount must be finite and positive")


def validate_category(category: str) -> str:
    if category not in ALLOWED_CATEGORIES:
        audit_event("classification_rejected", guardrail="category_allowlist",
                    action_status="REJECTED", validation="FAILED")
        raise GuardrailError(f"Unsupported transaction category: {category!r}")
    return category


def mask_sensitive_text(text: str, applicants=()) -> str:
    result = str(text)
    # Names are masked longest-first to avoid partial overlap.
    for person in sorted(applicants, key=lambda item: len(item.get("name", "")), reverse=True):
        values = [(person.get("name"), "[NAME]"),
                  (re.sub(r"\s*\(fictional\)\s*$", "", person.get("name", ""), flags=re.I), "[NAME]"),
                  (person.get("phone"), "[PHONE]"), (person.get("email"), "[EMAIL]")]
        for value, placeholder in values:
            if value:
                result = re.sub(re.escape(value), placeholder, result, flags=re.I)
    result = re.sub(r"(FUNDS RECEIVED FROM|CUSTOMER TRANSFER TO)\s+[^,]+", r"\1 [COUNTERPARTY]", result, flags=re.I)
    result = PHONE_RE.sub("[PHONE]", result)
    result = EMAIL_RE.sub("[EMAIL]", result)
    return result


def mask_outbound_payload(payload: Any, applicants=()) -> Any:
    """Deep-copy and mask textual leaves; never mutate local source records."""
    if isinstance(payload, dict):
        return {key: mask_outbound_payload(value, applicants) for key, value in payload.items()
                if key.lower() not in {"phone", "email", "name", "raw_csv", "raw_record"}}
    if isinstance(payload, list):
        return [mask_outbound_payload(value, applicants) for value in payload]
    if isinstance(payload, tuple):
        return [mask_outbound_payload(value, applicants) for value in payload]
    if isinstance(payload, str):
        return mask_sensitive_text(payload, applicants)
    return payload


def validate_outbound_payload(payload: Any, applicants=()) -> None:
    """Fail closed if direct identifiers or raw transaction records remain."""
    if not isinstance(payload, (dict, list, tuple, str, int, float, bool, type(None))):
        raise PrivacyError("Unsupported outbound payload type")
    text = json.dumps(payload, ensure_ascii=False, default=str)
    for person in applicants:
        for key in ("name", "phone", "email"):
            value = person.get(key)
            if value and value.casefold() in text.casefold():
                audit_event("outbound_privacy_block", applicant_id=person.get("applicant_id"),
                            guardrail="direct_identifier", action_status="BLOCKED",
                            validation="FAILED")
                raise PrivacyError("Outbound payload contains applicant identifiers")
        base_name = re.sub(r"\s*\(fictional\)\s*$", "", person.get("name", ""), flags=re.I)
        if base_name and base_name.casefold() in text.casefold():
            raise PrivacyError("Outbound payload contains an applicant name")
    if PHONE_RE.search(text) or EMAIL_RE.search(text):
        audit_event("outbound_privacy_block", guardrail="identifier_pattern",
                    action_status="BLOCKED", validation="FAILED")
        raise PrivacyError("Outbound payload contains a phone number or email address")
    def contains_raw_record(value):
        if isinstance(value, dict):
            return any(key.lower() in {"raw_csv", "raw_record"} or contains_raw_record(child)
                       for key, child in value.items())
        if isinstance(value, (list, tuple)):
            return any(contains_raw_record(child) for child in value)
        return False
    if contains_raw_record(payload):
        raise PrivacyError("Raw statement records are not allowed in outbound payloads")
    audit_event("outbound_payload_validation", guardrail="privacy_validation",
                action_status="PASSED", validation="PASSED")


def authorize_action(action: str, *, approved: bool, proposal_presented: bool,
                     applicant_id: str | None = None) -> None:
    """Require an explicitly presented proposal and affirmative human approval."""
    if action not in {"calendar", "email"}:
        raise GuardrailError("Unsupported side-effect action")
    if approved is not True or proposal_presented is not True:
        audit_event(f"{action}_authorization", applicant_id=applicant_id,
                    guardrail="human_approval", action_status="BLOCKED",
                    approval_status="PENDING_APPROVAL", validation="FAILED")
        raise GuardrailError(f"Explicit approval of the presented {action} proposal is required")


def decision_status(score: int | None, *, sufficient_data: bool,
                    high_risk_threshold: int = 50) -> str:
    if not sufficient_data or score is None:
        return "INSUFFICIENT_DATA"
    if score < high_risk_threshold:
        return "HUMAN_REVIEW_REQUIRED"
    return "RECOMMEND_REVIEW"


def validate_score(score: int | None) -> None:
    if score is not None and (isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 100):
        raise GuardrailError("Score must be an integer between 0 and 100, or None")


def validate_assessment_output(*, score: int, requested: int, recommendation: int | None,
                               reasons: list[str], status: str) -> None:
    validate_score(score)
    if isinstance(requested, bool) or not isinstance(requested, int) or requested <= 0:
        raise GuardrailError("Requested amount must be a positive integer")
    if status not in {"RECOMMEND_REVIEW", "HUMAN_REVIEW_REQUIRED", "INSUFFICIENT_DATA"}:
        raise GuardrailError("Unsupported decision status")
    if not isinstance(reasons, list) or len(reasons) != 3 or any(not isinstance(item, str) or not item.strip() for item in reasons):
        raise GuardrailError("Assessment must have exactly three non-empty explanations")
    if recommendation is not None and (isinstance(recommendation, bool) or not isinstance(recommendation, int) or recommendation < 0 or recommendation > requested):
        raise GuardrailError("Suggested amount must be between zero and the requested amount")
    if (status == "INSUFFICIENT_DATA") != (recommendation is None):
        raise GuardrailError("Insufficient data must not produce a suggested amount")
