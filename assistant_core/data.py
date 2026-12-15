"""Input loading, validation, cleaning, and privacy masking."""
import csv
import json
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


def read_csv(path):
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def clean_transactions(rows):
    """Validate required columns, normalize fields and drop duplicate receipts."""
    required = {"applicant_id", "receipt_no", "completion_time", "details", "transaction_status", "paid_in", "withdrawn", "balance"}
    cleaned, seen = [], set()
    for number, source in enumerate(rows, start=2):
        missing = required - source.keys()
        if missing:
            raise ValueError(f"Transaction row {number} is missing columns: {', '.join(sorted(missing))}")
        if any(source[field] is None for field in required):
            raise ValueError(f"Transaction row {number} contains an empty required field")
        text_fields = ("applicant_id", "receipt_no", "completion_time", "details", "transaction_status")
        if any(not isinstance(source[field], str) for field in text_fields):
            raise ValueError(f"Transaction row {number} contains a non-text identity or description field")
        row = dict(source)
        row["applicant_id"] = row["applicant_id"].strip().upper()
        row["receipt_no"] = row["receipt_no"].strip().upper()
        if not row["receipt_no"]:
            raise ValueError(f"Transaction row {number} has no receipt number")
        if row["receipt_no"] in seen:
            continue
        seen.add(row["receipt_no"])
        row["details"] = re.sub(r"\s+", " ", row["details"]).strip()
        row["transaction_status"] = row["transaction_status"].strip().title()
        if row["transaction_status"] not in {"Completed", "Failed"}:
            raise ValueError(f"Transaction row {number} has unsupported status: {row['transaction_status']!r}")
        try:
            datetime.strptime(row["completion_time"], "%Y-%m-%d %H:%M:%S")
        except ValueError as exc:
            raise ValueError(f"Transaction row {number} has invalid completion_time: {row['completion_time']!r}") from exc
        for field in ("paid_in", "withdrawn", "balance"):
            raw = row[field].strip()
            try:
                value = float(raw) if raw else 0.0
            except ValueError as exc:
                raise ValueError(f"Transaction row {number} has invalid {field}: {raw!r}") from exc
            if value < 0:
                raise ValueError(f"Transaction row {number} has negative {field}")
            row[field] = value
        from .guardrails import validate_transaction
        validate_transaction(row)
        cleaned.append(row)
    return cleaned


def mask_text(text, applicants=()):
    """Mask direct identifiers before any optional external processing."""
    from .guardrails import mask_sensitive_text
    return mask_sensitive_text(text, applicants)


def mask_applicant(applicant):
    """Return a copy with direct contact identifiers removed."""
    result = deepcopy(applicant)
    result["name"] = "[NAME]"
    result["phone"] = "[PHONE]"
    result["email"] = "[EMAIL]"
    return result


def load_dataset():
    from .guardrails import audit_event, detect_prompt_injection, validate_applicant
    try:
        applicants = load_json(DATA_DIR / "applicants.json")["applicants"]
        for person in applicants:
            validate_applicant(person)
        applicant_ids = [person["applicant_id"] for person in applicants]
        if len(applicant_ids) != len(set(applicant_ids)):
            raise ValueError("Applicant IDs must be unique")
        transactions = clean_transactions(read_csv(DATA_DIR / "statements.csv"))
        for row in transactions:
            detect_prompt_injection(row["details"], applicant_id=row["applicant_id"])
        labels = read_csv(DATA_DIR / "labels_sample.csv")
    except (OSError, KeyError, ValueError) as exc:
        audit_event("dataset_validation", guardrail="input_validation",
                    action_status="REJECTED", validation="FAILED")
        raise
    audit_event("dataset_validation", action_status="COMPLETED", validation="PASSED")
    return transactions, labels, applicants
