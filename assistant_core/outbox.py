"""Write approved email drafts locally; this module has no sending capability."""
from datetime import datetime
import re

from .data import ROOT
from .guardrails import (GuardrailError, audit_event, authorize_action,
                         validate_outbound_payload, validate_text_input)


def save_draft(applicant, body, subject="Request for recent receipts", *,
               approved=False, proposal_presented=False):
    applicant_id = applicant.get("applicant_id")
    authorize_action("email", approved=approved, proposal_presented=proposal_presented,
                     applicant_id=applicant_id)
    recipient = applicant.get("email", "")
    if not re.fullmatch(r"A-\d{3}", str(applicant_id or "")):
        raise GuardrailError("Applicant identifier is invalid")
    if not re.fullmatch(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", recipient, re.I):
        raise GuardrailError("Draft recipient is invalid")
    body = validate_text_input(body, max_length=4000)
    subject = validate_text_input(subject, max_length=200)
    validate_outbound_payload({"subject": subject, "body": body}, [applicant])
    audit_event("email_draft_authorized", applicant_id=applicant_id,
                guardrail="human_approval", action_status="WRITE_AUTHORIZED",
                approval_status="APPROVED_DRAFT", validation="PASSED")
    # There is intentionally no SMTP, Outlook, Gmail, or send API in this module.
    outbox = ROOT / "outbox"
    outbox.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = outbox / f"{applicant_id}-{stamp}.eml"
    # exclusive create prevents overwriting when two drafts share a timestamp
    with path.open("x", encoding="utf-8") as stream:
        stream.write(f"To: {recipient}\nSubject: {subject}\n\n{body}\n")
    audit_event("email_draft", applicant_id=applicant_id,
                guardrail="human_approval", action_status="SAVED_LOCALLY_NOT_SENT",
                approval_status="APPROVED_DRAFT", validation="PASSED")
    return path
