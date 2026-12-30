"""FastAPI interface for the local loan officer assistant."""
from pathlib import Path
import os
import secrets
import time
import re
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from assistant_core.calendar import apply_calendar_proposal, find_conflict, suggestions
from assistant_core.classification import CATEGORIES, classify_result
from assistant_core.data import DATA_DIR, ROOT, load_dataset, load_json
from assistant_core.groq_assistant import (canonical_chat_command,
                                           answer_project_question,
                                           draft_email_body,
                                           interpret_chat_request,
                                           write_summary_note)
from assistant_core.guardrails import (GuardrailError, audit_event,
                                       authorize_action, validate_text_input)
from assistant_core.outbox import save_draft
from assistant_core.scoring import applicant_summary, format_summary

app = FastAPI(title="Sauti · Loan Officer Workspace", docs_url="/api/docs")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
VERCEL_READ_ONLY = os.getenv("VERCEL") == "1"
_pending_email_approvals = {}
_pending_calendar_approvals = {}
_assistant_contexts = {}


def dataset():
    rows, labels, applicants = load_dataset()
    return rows, labels, applicants


def applicant_by_id(applicant_id: str, applicants):
    normalized = _applicant_id_from_text(applicant_id) or applicant_id.upper()
    person = next((item for item in applicants if item["applicant_id"] == normalized), None)
    if person is None:
        raise HTTPException(status_code=404, detail="Applicant not found")
    return person


def _applicant_id_from_text(text: str) -> str | None:
    """Accept the sample IDs with or without their display hyphen."""
    match = re.search(r"\bA[\s-]?(10[123])\b", text, re.I)
    return f"A-{match.group(1)}" if match else None


def _portfolio_recommendation_reply(rows, applicants):
    """Compare rule-based signals while leaving every lending decision to an officer."""
    assessments = [(person, applicant_summary(person, rows)) for person in applicants]
    supported = [(person, summary) for person, summary in assessments
                 if summary["recommendation"] is not None and not summary["high_risk_flag"]]
    lines = ["Based on the current rules, here is who may merit further human review:"]
    if supported:
        for person, summary in supported:
            lines.append(
                f"• {person['applicant_id']}: consider for officer review, with an indicative amount "
                f"of KES {summary['recommendation']:,.0f} against KES {summary['requested']:,.0f} requested "
                f"({summary['score']}/100, {summary['band'].lower()} risk band). This is not an approval."
            )
    for person, summary in assessments:
        if summary["recommendation"] is None or summary["high_risk_flag"]:
            reason = ("business-income evidence is insufficient, so no amount is estimated"
                      if summary["recommendation"] is None else
                      f"the current heuristic score is {summary['score']}/100 ({summary['band'].lower()} risk band)")
            lines.append(
                f"• {person['applicant_id']}: do not auto-approve; {reason}. Flag for human review, "
                "not an automatic decline."
            )
    lines.append(
        "These are unvalidated decision-support signals, not a final grant/decline decision. "
        "Verify the evidence and make the lending decision as the officer."
    )
    return {"reply": "\n".join(lines), "intent": "portfolio_guidance"}


def _calendar_question_reply(applicant_id: str | None, applicants):
    """Answer calendar questions from the local sample calendar without exposing contacts."""
    calendar = load_json(DATA_DIR / "calendar.json")
    events = calendar.get("events", [])
    if applicant_id:
        person = applicant_by_id(applicant_id, applicants)
        matches = [event for event in events
                   if applicant_id.casefold() in event.get("title", "").casefold()
                   or person["email"].casefold() in
                   [address.casefold() for address in event.get("attendees", [])]]
    else:
        matches = events
    if not matches:
        return {"reply": f"I don’t see a meeting for {applicant_id} in the local sample calendar.",
                "applicant_id": applicant_id, "intent": "calendar_question"}
    details = []
    for event in sorted(matches, key=lambda item: item.get("start", "")):
        start = datetime.fromisoformat(event["start"])
        end = datetime.fromisoformat(event["end"])
        details.append(
            f"{event['title']} — {start:%A, %B %d, %Y}, {start:%H:%M}–{end:%H:%M} "
            f"({calendar.get('timezone', 'local time')})"
        )
    prefix = (f"The local sample calendar lists for {applicant_id}: " if applicant_id
              else "The local sample calendar lists these meetings: ")
    return {"reply": prefix + "; ".join(details) + ".",
            "applicant_id": applicant_id, "intent": "calendar_question"}


def applicant_payload(person, rows):
    summary = applicant_summary(person, rows)
    audit_event("applicant_summary", applicant_id=person["applicant_id"],
                action_status="COMPLETED", validation="PASSED")
    return {
        "applicant_id": person["applicant_id"], "name": person["name"], "business": person["business"],
        "product": person["product"], "email": person["email"], "phone": person["phone"],
        "requested": summary["requested"], "recommended": summary["recommendation"], "score": summary["score"],
        "band": summary["band"], "avg_in": round(summary["avg_in"]), "avg_out": round(summary["avg_out"]),
        "decision_status": summary["decision_status"], "human_review_required": summary["human_review_required"],
        "high_risk_flag": summary["high_risk_flag"],
        "betting": round(summary["betting"]), "repayments": round(summary["repayments"]),
        "low": summary["low"], "income_months": summary["income_months"], "months": summary["months"],
        "reasons": summary["reasons"], "summary": format_summary(person, summary),
    }


@app.get("/")
def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/customer")
def customer_home():
    return FileResponse(ROOT / "static" / "customer.html")


@app.get("/api/dashboard")
def dashboard():
    rows, _, applicants = dataset()
    people = [applicant_payload(person, rows) for person in applicants]
    return {"applicants": people, "categories": CATEGORIES, "transaction_count": len(rows),
            "review_count": sum(1 for person in people if person["human_review_required"]),
            "portfolio_requested": sum(person["requested"] for person in people),
            "portfolio_recommended": sum(person["recommended"] or 0 for person in people)}


@app.get("/api/applicants/{applicant_id}")
def applicant_detail(applicant_id: str):
    rows, _, applicants = dataset()
    person = applicant_by_id(applicant_id, applicants)
    return applicant_payload(person, rows)


@app.get("/api/customer/{applicant_id}/progress")
def customer_progress(applicant_id: str):
    """Return only customer-facing progress fields for the local demo portal."""
    rows, _, applicants = dataset()
    person = applicant_by_id(applicant_id, applicants)
    person_rows = [row for row in rows if row["applicant_id"] == person["applicant_id"]]
    completed_steps = 3 if person_rows else 1
    steps = [
        {"title": "Application received", "detail": "Your application is in our system.", "state": "complete"},
        {"title": "Statement shared", "detail": "Your mobile money statement has been received.", "state": "complete" if person_rows else "upcoming"},
        {"title": "Statement review", "detail": "Your statement has been organized for review.", "state": "complete" if person_rows else "upcoming"},
        {"title": "Loan officer review", "detail": "A loan officer is reviewing your application.", "state": "current"},
        {"title": "Decision and next steps", "detail": "We’ll update you when a decision is ready.", "state": "upcoming"},
    ]
    dates = [row["completion_time"][:10] for row in person_rows]
    statement_period = f"{min(dates)[:7]} to {max(dates)[:7]}" if dates else "Not received"
    return {
        "applicant_id": person["applicant_id"],
        "name": person["name"].replace(" (fictional)", ""),
        "business": person["business"],
        "product": person["product"],
        "requested": int(person["loan_requested_kes"]),
        "status": "In review",
        "progress_percent": round(completed_steps / len(steps) * 100),
        "completed_steps": completed_steps,
        "total_steps": len(steps),
        "statement_period": statement_period,
        "statement_transactions": len(person_rows),
        "steps": steps,
        "next_step": "Your loan officer is reviewing your application. No decision has been recorded yet.",
    }


@app.get("/api/transactions")
def transactions(applicant_id: Optional[str] = None, category: Optional[str] = None,
                 search: Optional[str] = None, limit: int = Query(100, ge=1, le=455)):
    rows, _, applicants = dataset()
    if applicant_id:
        applicant_by_id(applicant_id, applicants)
    result = []
    for row in reversed(rows):
        prediction = classify_result(row)
        label, reason = prediction["category"], prediction["reason"]
        if applicant_id and row["applicant_id"] != applicant_id.upper():
            continue
        if category and label != category:
            continue
        if search and search.casefold() not in row["details"].casefold() and search.casefold() not in row["receipt_no"].casefold():
            continue
        result.append({"applicant_id": row["applicant_id"], "receipt_no": row["receipt_no"],
                       "date": row["completion_time"], "details": row["details"], "category": label,
                       "confidence": prediction["confidence"], "uncertain": prediction["uncertain"],
                       "review_status": prediction["review_status"],
                       "reason": reason, "status": row["transaction_status"], "in": row["paid_in"],
                       "out": row["withdrawn"], "balance": row["balance"]})
        if len(result) >= limit:
            break
    return {"transactions": result, "count": len(result)}


class DraftRequest(BaseModel):
    applicant_id: str = Field(min_length=5, max_length=5, pattern=r"^A-\d{3}$")
    request: str = Field(default="their last three months of receipts", min_length=1, max_length=500)
    approved: bool = False
    approval_token: Optional[str] = Field(default=None, max_length=100)


@app.post("/api/drafts")
def create_draft(body: DraftRequest):
    _, _, applicants = dataset()
    person = applicant_by_id(body.applicant_id, applicants)
    if VERCEL_READ_ONLY:
        return {"saved": False, "sent": False, "status": "READ_ONLY",
                "reply": "This Vercel preview cannot persist email drafts to the local outbox. Run the app locally to save an approved draft."}
    if body.approval_token and not body.approved:
        proposal = _pending_email_approvals.pop(body.approval_token, None)
        if proposal is None or proposal["applicant_id"] != person["applicant_id"]:
            raise HTTPException(status_code=400, detail="The pending email proposal is unknown or expired")
        audit_event("email_draft", applicant_id=person["applicant_id"],
                    guardrail="human_approval", action_status="CANCELLED",
                    approval_status="REJECTED", validation="PASSED")
        return {"saved": False, "sent": False, "status": "REJECTED",
                "approval_status": "REJECTED"}
    if not body.approved:
        try:
            request = validate_text_input(body.request, max_length=500)
        except GuardrailError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        email_body = draft_email_body(request, person, applicants)
        if email_body is None:
            email_body = f"Hello,\n\nCould you please share {request.rstrip('?.!')}?\n\nThank you."
        subject = "Request for recent receipts"
        token = secrets.token_urlsafe(32)
        # Purge expired proposals and bind approval to this exact applicant/request.
        now = time.monotonic()
        for key in [key for key, value in _pending_email_approvals.items() if value["expires"] <= now]:
            _pending_email_approvals.pop(key, None)
        _pending_email_approvals[token] = {"applicant_id": person["applicant_id"],
                                           "request": request, "body": email_body,
                                           "subject": subject, "expires": now + 300}
        audit_event("email_proposal", applicant_id=person["applicant_id"],
                    guardrail="approval_token_issued", action_status="PENDING_APPROVAL",
                    approval_status="PENDING_APPROVAL", validation="PASSED")
        return {"saved": False, "sent": False, "status": "PENDING_APPROVAL",
                "approval_status": "PENDING_APPROVAL", "approval_token": token,
                "proposal": {"recipient": person["email"], "request": request,
                             "subject": subject, "body": email_body,
                             "destination": "local outbox only", "will_send": False}}
    proposal = _pending_email_approvals.pop(body.approval_token or "", None)
    if (proposal is None or proposal["expires"] <= time.monotonic()
            or proposal["applicant_id"] != person["applicant_id"]
            or proposal["request"] != body.request.strip()):
        audit_event("email_approval_rejected", applicant_id=person["applicant_id"],
                    guardrail="approval_token", action_status="BLOCKED",
                    approval_status="INVALID_OR_EXPIRED", validation="FAILED")
        raise HTTPException(status_code=400, detail="A current approval token for this exact draft proposal is required")
    try:
        request = validate_text_input(proposal["request"], max_length=500)
        email_body = proposal["body"]
        subject = proposal["subject"]
        authorize_action("email", approved=True, proposal_presented=True,
                         applicant_id=person["applicant_id"])
        path = save_draft(person, email_body, subject, approved=True, proposal_presented=True)
    except GuardrailError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"saved": True, "file": path.relative_to(ROOT).as_posix(), "sent": False,
            "status": "SAVED_LOCALLY_NOT_SENT", "approval_status": "APPROVED_DRAFT"}


class AssistantRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: Optional[str] = Field(default=None, min_length=16, max_length=64,
                                     pattern=r"^[A-Za-z0-9-]+$")


def _proposal_expiry(store):
    now = time.monotonic()
    for key in [key for key, value in store.items() if value["expires"] <= now]:
        store.pop(key, None)
    return now


def _greeting_reply(message: str) -> str | None:
    """Use the configured calendar timezone to choose the current daypart greeting."""
    match = re.fullmatch(
        r"\s*(?:good[\s-]*(morning|afternoon|afternon|afternnon|evening)|hello|hi|hey)"
        r"(?:[\s,]+(?:jane|sauti))?[\s,.!?]*",
        message, re.I,
    )
    if not match:
        return None
    calendar = load_json(DATA_DIR / "calendar.json")
    timezone_name = calendar.get("timezone", "Africa/Nairobi")
    try:
        current_hour = datetime.now(ZoneInfo(timezone_name)).hour
    except (ZoneInfoNotFoundError, TypeError):
        current_hour = datetime.now().astimezone().hour
    if 5 <= current_hour < 12:
        greeting = "Good morning"
    elif 12 <= current_hour < 17:
        greeting = "Good afternoon"
    else:
        greeting = "Good evening"
    return (
        f"{greeting}, Jane! What can I help you with today? I can summarize an applicant’s "
        "statement, explain the assessment signals, book or move a follow-up, or prepare an email "
        "draft for your review. Any credit decision stays with you."
    )


def _exact_start(message: str, today):
    """Parse an explicit date and time; broad dayparts deliberately stay unclear."""
    date_match = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", message)
    try:
        date = datetime.fromisoformat(date_match.group(1)).date() if date_match else None
    except ValueError:
        return None
    if date is None:
        month_match = re.search(
            r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:,?\s+(20\d{2}))?\b",
            message, re.I)
        if month_match:
            try:
                month = datetime.strptime(month_match.group(1)[:3].title(), "%b").month
                year = int(month_match.group(3)) if month_match.group(3) else today.year
                date = datetime(year, month, int(month_match.group(2))).date()
            except ValueError:
                return None
    if date is None and re.search(r"\btomorrow\b", message, re.I):
        date = today + timedelta(days=1)
    if date is None:
        day_match = re.search(r"\b(?:next\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", message, re.I)
        if day_match:
            weekdays = {name: index for index, name in enumerate(("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"))}
            date = today + timedelta(days=(weekdays[day_match.group(1).lower()] - today.weekday()) % 7 or 7)
    time_match = re.search(r"\b(?:at\s+)?(\d{1,2}):([0-5]\d)\s*(am|pm)?\b|\b(?:at\s+)?(\d{1,2})\s*(am|pm)\b", message, re.I)
    if not date or not time_match:
        return None
    if time_match.group(1) is not None:
        hour, minute, meridiem = int(time_match.group(1)), int(time_match.group(2)), (time_match.group(3) or "").lower()
    else:
        hour, minute, meridiem = int(time_match.group(4)), 0, time_match.group(5).lower()
    if meridiem:
        if hour < 1 or hour > 12:
            return None
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    elif hour > 23:
        return None
    return datetime.combine(date, datetime.min.time()).replace(hour=hour, minute=minute)


def _calendar_conflict_reply(events, start, duration, conflict, *, choices=None):
    options = suggestions(events, start, duration)
    message = f"That time conflicts with {conflict['title']} ({conflict['start']}–{conflict['end']})."
    if options:
        message += " Available alternatives: " + ", ".join(option.strftime("%Y-%m-%d %H:%M") for option in options) + ". Choose one below to review it."
    else:
        message += " I couldn’t find an open nearby slot; please suggest another date and time."
    result = {"reply": message, "status": "CONFLICT",
              "suggestions": [option.isoformat(timespec="minutes") for option in options]}
    if choices:
        result["choices"] = choices
    return result


def _move_date_time(text, today):
    """Parse a date and optional time from one side of a move request."""
    date = None
    iso_match = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", text)
    if iso_match:
        try:
            date = datetime(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3))).date()
        except ValueError:
            return None
    if date is None:
        month_match = re.search(r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+(\d{1,2})(?:,?\s+(20\d{2}))?\b", text, re.I)
        if month_match:
            month = datetime.strptime(month_match.group(1), "%B").month
            year = int(month_match.group(3)) if month_match.group(3) else today.year
            try:
                date = datetime(year, month, int(month_match.group(2))).date()
            except ValueError:
                return None
    weekdays = {name: index for index, name in enumerate(("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"))}
    day_match = re.search(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", text, re.I)
    if date is None and day_match:
        date = today + timedelta(days=(weekdays[day_match.group(1).lower()] - today.weekday()) % 7)
    time_match = re.search(r"\b(?:at\s+)?(\d{1,2})(?::([0-5]\d))\s*(am|pm)?\b|\b(?:at\s+)?(\d{1,2})\s*(am|pm)\b", text, re.I)
    if date is None or not time_match:
        return None
    if time_match.group(1) is not None:
        hour = int(time_match.group(1)); minute = int(time_match.group(2)); meridiem = (time_match.group(3) or "").lower()
    else:
        hour = int(time_match.group(4)); minute = 0; meridiem = time_match.group(5).lower()
    if meridiem:
        if not 1 <= hour <= 12: return None
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    elif hour > 23:
        return None
    return datetime.combine(date, datetime.min.time()).replace(hour=hour, minute=minute)


def _calendar_proposal(event, *, applicant_id=None, replace_event_id=None, session_id=None):
    if VERCEL_READ_ONLY:
        return {"reply": "This Vercel preview can check calendar availability, but it cannot persist changes to calendar.json. Run the app locally to apply an approved change.",
                "status": "READ_ONLY"}
    token = secrets.token_urlsafe(32)
    now = _proposal_expiry(_pending_calendar_approvals)
    _pending_calendar_approvals[token] = {
        "event": event, "applicant_id": applicant_id,
        "replace_event_id": replace_event_id, "session_id": session_id,
        "expires": now + 300,
    }
    audit_event("calendar_proposal", applicant_id=applicant_id,
                guardrail="approval_token_issued", action_status="PENDING_APPROVAL",
                approval_status="PENDING_APPROVAL", validation="PASSED")
    return {"reply": "Review the proposed local calendar change. Nothing has been changed yet.",
            "status": "PENDING_APPROVAL", "pending_action": {
                "kind": "calendar", "token": token, "title": event["title"],
                "start": event["start"], "end": event["end"],
                "operation": "Move meeting" if replace_event_id else "Book meeting",
            }}


def _summary_followup_reply(applicant_id, message, rows, applicants):
    """Answer common short follow-ups from the last applicant's local summary."""
    text = message.casefold()
    detail_terms = ("what about", "tell me more", "explain", "why", "how about", "and the",
                    "their", "his", "her", "income", "inflow", "outflow", "cash flow",
                    "regular", "cadence", "betting", "gambling", "repayment", "loan",
                    "balance", "score", "risk", "reason", "requested", "amount", "recommend",
                    "grant", "give", "approve", "decline", "should",
                    "spending", "expenses", "decision")
    if not any(term in text for term in detail_terms):
        return None
    person = applicant_by_id(applicant_id, applicants)
    summary = applicant_summary(person, rows)
    prefix = f"For {person['applicant_id']}, "
    if re.search(r"\b(?:recommend(?:ation)?|grant|give|approve|decline|should)\b", text):
        if summary["recommendation"] is None:
            reply = (
                f"{prefix}I can’t support an indicative loan amount yet because explicit business-income "
                "evidence is insufficient. The current assessment is flagged for human review; this is "
                "not an automatic decline."
            )
        else:
            reply = (
                f"{prefix}the rules indicate KES {summary['recommendation']:,.0f} as an indicative amount "
                f"for officer review against KES {summary['requested']:,.0f} requested. The score is "
                f"{summary['score']}/100 ({summary['band'].lower()} risk band). Main signals: "
                f"{summary['reasons'][0]} {summary['reasons'][1]} This is not an approval; verify the "
                "evidence and make the final decision as the loan officer."
            )
    elif re.search(r"\b(?:income|inflow|business|regular|cadence|cash flow)\b", text):
        if summary["sufficient_income_evidence"]:
            cadence = summary["reasons"][0].split("(", 1)[-1].rstrip(").")
            evidence = (f"explicit business income was identified in {summary['income_months']} of "
                        f"{summary['months']} active months; the observed pattern is {cadence}.")
        else:
            evidence = ("the statements did not establish an explicit business-income source, "
                        "so income regularity cannot be assessed reliably.")
        reply = f"{prefix}average monthly inflow was KES {summary['avg_in']:,.0f}; {evidence}"
    elif re.search(r"\b(?:outflow|expenses|spending|money out|costs)\b", text):
        reply = f"{prefix}average monthly outflow was KES {summary['avg_out']:,.0f} across the statement period."
    elif re.search(r"\b(?:betting|gambling)\b", text):
        reply = f"{prefix}identified betting spend was KES {summary['betting']:,.0f} across the statement period."
    elif re.search(r"\b(?:repayment|repayments|existing loan|loan payment|debt)\b", text):
        reply = f"{prefix}identified loan repayments were KES {summary['repayments']:,.0f} across the statement period."
    elif re.search(r"\b(?:balance|low cash|cash buffer)\b", text):
        reply = f"{prefix}{summary['low']} completed transactions had a balance of KES 100 or less."
    elif re.search(r"\b(?:requested|amount|loan size)\b", text):
        estimated = (f"KES {summary['recommendation']:,.0f} indicative" if summary["recommendation"] is not None
                     else "no amount estimated because explicit business-income evidence is insufficient")
        reply = (f"{prefix}requested KES {summary['requested']:,.0f}; the rules indicate {estimated}. "
                 "This is decision support, not a lending decision.")
    elif re.search(r"\b(?:score|risk|reason|why|decision)\b", text):
        reasons = " ".join(f"{index}. {reason}" for index, reason in enumerate(summary["reasons"], 1))
        reply = (f"{prefix}the indicative score is {summary['score']}/100 ({summary['band'].lower()} risk). "
                 f"Main factors: {reasons} The officer makes the final decision.")
    else:
        reply = (f"Which part of {person['applicant_id']}’s summary should I explain: income, spending, "
                 "betting, loan repayments, low balances, or score?")
    return {"reply": reply, "applicant_id": person["applicant_id"], "follow_up": True}


@app.post("/api/assistant")
def assistant_reply(body: AssistantRequest):
    try:
        message = validate_text_input(body.message, max_length=2000)
    except GuardrailError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    session_id = body.session_id
    if message.casefold() in {"quit", "/quit", "exit", "/exit", "end chat", "cancel chat"}:
        if session_id:
            _assistant_contexts.pop(session_id, None)
            for token, proposal in list(_pending_email_approvals.items()):
                if proposal.get("session_id") == session_id:
                    _pending_email_approvals.pop(token, None)
            for token, proposal in list(_pending_calendar_approvals.items()):
                if proposal.get("session_id") == session_id:
                    _pending_calendar_approvals.pop(token, None)
        audit_event("assistant_session_ended", guardrail="quit_command",
                    action_status="CANCELLED", approval_status="PENDING_ACTIONS_CANCELLED",
                    validation="PASSED")
        return {"reply": "Chat ended. Unapproved actions from this chat were cancelled. Send a new message to start again.",
                "session_ended": True}
    rows, _, applicants = dataset()
    greeting = _greeting_reply(message)
    if greeting:
        return {"reply": greeting, "intent": "greeting"}
    if session_id:
        now = time.monotonic()
        for key in [key for key, value in _assistant_contexts.items() if value["expires"] <= now]:
            _assistant_contexts.pop(key, None)
        context = _assistant_contexts.get(session_id)
        if context:
            if context["stage"] == "summary_followup":
                starts_new_request = re.search(
                    r"\b(?:book|schedule|move|reschedule|email|draft|summari[sz]e?|recommend|grant|give|approve|decline|meeting|appointment|calendar)\b",
                    message, re.I)
                if not starts_new_request and not _applicant_id_from_text(message):
                    answer = _summary_followup_reply(context["applicant_id"], message, rows, applicants)
                    if answer:
                        # A completed follow-up answers the current task. Drop its
                        # applicant context so the next message starts independently.
                        _assistant_contexts.pop(session_id, None)
                        return answer
                _assistant_contexts.pop(session_id, None)
                context = None
        if session_id:
            context = _assistant_contexts.get(session_id)
        if context:
            answer_id = _applicant_id_from_text(message)
            time_answer = re.search(
                r"\b(?:20\d{2}-\d{2}-\d{2}|\d{1,2}:[0-5]\d|\d{1,2}\s*(?:am|pm)|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
                message, re.I)
            if context["stage"] == "applicant" and answer_id:
                if re.search(r"\b(?:e-?mail|draft)\b", context["message"], re.I):
                    request_match = re.search(r"\basking\s+for\s+(.+?)[?.!]*$", context["message"], re.I)
                    request_text = f" asking for {request_match.group(1).strip().rstrip('?.! ')}" if request_match else ""
                    message = f"Email {answer_id}{request_text}"
                elif re.search(r"\b(?:summar|summary|score|risk)\b", context["message"], re.I):
                    message = f"Summarize applicant {answer_id}"
                else:
                    message = f"{context['message']} {message}"
                _assistant_contexts.pop(session_id, None)
            elif context["stage"] == "email_request" and not re.search(r"\b(?:book|schedule|summarize|summarise|move|email|draft)\b", message, re.I):
                message = f"{context['message']} asking for {message}"
                _assistant_contexts.pop(session_id, None)
            elif context["stage"] == "move_time" and time_answer and not re.search(r"\b(?:book|schedule|summarize|email|move)\b", message, re.I):
                message = f"{context['message']} {message}"
                _assistant_contexts.pop(session_id, None)
            elif context["stage"] == "time" and time_answer and not re.search(r"\b(?:book|schedule|summarize|email|move)\b", message, re.I):
                message = f"{context['message']} {message}"
                _assistant_contexts.pop(session_id, None)
            else:
                # A new command replaces the pending clarification.
                _assistant_contexts.pop(session_id, None)

    applicant_id = _applicant_id_from_text(message)
    portfolio_request = re.search(
        r"\b(?:who|which|compare|portfolio)\b.{0,100}\b(?:applicants?|loan|grant|give|approve|decline|recommend)\b|"
        r"\b(?:recommendations?|grant|approve|decline)\b.{0,100}\b(?:applicants?|loans?)\b",
        message, re.I,
    )
    if portfolio_request and not applicant_id:
        return _portfolio_recommendation_reply(rows, applicants)

    if applicant_id and re.search(
        r"\b(?:recommend(?:ation)?|grant|give|approve|decline|should)\b", message, re.I
    ):
        return _summary_followup_reply(applicant_id, message, rows, applicants)

    meeting_lookup = (
        re.search(r"\b(?:meetings?|appointments?|follow[- ]?up calls?|site visits?)\b", message, re.I)
        and re.search(r"\b(?:when|what time|what date|scheduled|upcoming|tell me about|check|list|show|display|all)\b", message, re.I)
        and not re.search(r"\b(?:book|schedule|move|reschedule|cancel)\b", message, re.I)
    )
    if meeting_lookup:
        if not applicant_id:
            return _calendar_question_reply(None, applicants)
        return _calendar_question_reply(applicant_id, applicants)

    if os.getenv("GROQ_API_KEY", "").strip():
        calendar_today = load_json(DATA_DIR / "calendar.json").get("today", "2026-01-01")
        plan = interpret_chat_request(message, applicants, today=calendar_today)
        if plan:
            if plan.get("intent") == "project_question":
                question = plan.get("request") or message
                answer = answer_project_question(question, applicants)
                if answer:
                    audit_event("assistant_project_question", guardrail="local_project_docs_only",
                                action_status="READ_ONLY_ANSWER", validation="PASSED")
                    return {"reply": answer, "source": "project_documentation"}
                return {"reply": "I couldn’t get a grounded answer from the project notes just now. Try again, or check README.md and DECISIONS.md.",
                        "source": "project_documentation_unavailable"}
            if plan.get("intent") == "greeting":
                return {"reply": _greeting_reply(message) or "Hello, Jane! What can I help you with today? I can summarize an applicant, explain assessment signals, or help with follow-up tasks.",
                        "intent": "greeting"}
            if plan.get("intent") == "out_of_scope":
                return {"reply": "I’m focused on loan assessment and follow-up work, so I can’t help with general questions like that. I can summarize an applicant’s statement, explain the assessment signals, book or move a follow-up, or prepare an email draft for your review.",
                        "intent": "out_of_scope"}
            normalized = canonical_chat_command(plan)
            if normalized:
                message = normalized
    # Actions are parsed before applicant lookup so scheduling/email requests
    # mentioning an applicant are never mistaken for summary requests.
    if re.search(r"\b(?:e-?mail|draft)\b", message, re.I):
        if not applicant_id:
            if session_id:
                _assistant_contexts[session_id] = {"stage": "applicant", "message": message,
                                                  "expires": time.monotonic() + 600}
            return {"reply": "Which applicant should receive the email draft? Choose a sample profile below.",
                    "choices": ["A-101", "A-102", "A-103"]}
        request_match = re.search(r"\basking\s+for\s+(.+?)[?.!]*$", message, re.I)
        if not request_match:
            if session_id:
                _assistant_contexts[session_id] = {"stage": "email_request", "message": message,
                                                  "expires": time.monotonic() + 600}
            return {"reply": "What should the email ask for? I’ll show you the exact draft before anything is saved."}
        request = request_match.group(1).strip().rstrip("?.! ")
        if VERCEL_READ_ONLY:
            return {"reply": "This Vercel preview cannot save email drafts to the local outbox. Run the app locally to prepare and save an approved draft.",
                    "status": "READ_ONLY"}
        proposal = create_draft(DraftRequest(applicant_id=applicant_id, request=request))
        if session_id:
            _pending_email_approvals[proposal["approval_token"]]["session_id"] = session_id
        return {"reply": "Review the draft proposal. It will be saved to the local outbox only and will not be sent.",
                "status": "PENDING_APPROVAL", "pending_action": {
                    "kind": "email", "token": proposal["approval_token"],
                    "recipient": proposal["proposal"]["recipient"],
                    "request": proposal["proposal"]["request"],
                    "subject": proposal["proposal"]["subject"],
                    "body": proposal["proposal"]["body"],
                    "destination": proposal["proposal"]["destination"],
                }}

    if re.search(r"\b(?:move|reschedule|rearrange|rebook|postpone|delay|push|shift|change|bring\s+forward|push\s+back|put\s+back)\b", message, re.I):
        calendar_path = DATA_DIR / "calendar.json"
        calendar = load_json(calendar_path)
        today = datetime.fromisoformat(calendar["today"]).date()
        move_applicant = None
        if applicant_id:
            move_applicant = applicant_by_id(applicant_id, applicants)
        parts = re.search(r"\bfrom\s+(.+?)\s+to\s+(.+)$", message, re.I)
        if parts:
            old_start = _move_date_time(parts.group(1), today)
            new_start = _move_date_time(parts.group(2), today)
        else:
            # Accept common natural forms such as “Move my Thursday 3pm meeting to Friday”,
            # “Reschedule Thursday's meeting at 3pm to Friday”, or an explicit new time.
            short = re.search(
                r"\b(?P<old_day>monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:['’]s)?\b.*?\b(?P<old_hour>\d{1,2})(?::(?P<old_minute>[0-5]\d))?\s*(?P<old_meridiem>am|pm)\b.*?\bto\s+(?P<new_day>monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:['’]s)?\b(?:.*?\b(?P<new_hour>\d{1,2})(?::(?P<new_minute>[0-5]\d))?\s*(?P<new_meridiem>am|pm)\b)?",
                message, re.I)
            old_start = new_start = None
            if short:
                old_time = f"{short.group('old_hour')}:{short.group('old_minute') or '00'} {short.group('old_meridiem')}"
                old_start = _move_date_time(f"{short.group('old_day')} {old_time}", today)
                new_time = (f"{short.group('new_hour')}:{short.group('new_minute') or '00'} {short.group('new_meridiem')}"
                            if short.group('new_hour') else old_time)
                new_text = f"{short.group('new_day')} {new_time}"
                new_start = _move_date_time(new_text, today)
        if old_start and new_start:
            matches = [event for event in calendar["events"]
                       if datetime.fromisoformat(event["start"]) == old_start]
            if move_applicant:
                matches = [event for event in matches
                           if move_applicant["email"].casefold() in [attendee.casefold() for attendee in event.get("attendees", [])]
                           or move_applicant["applicant_id"].casefold() in event.get("title", "").casefold()]
            if len(matches) != 1:
                if move_applicant:
                    return {"reply": f"I couldn’t find a calendar meeting for {move_applicant['applicant_id']} at {old_start:%Y-%m-%d %H:%M}. I won’t move another applicant’s event. Check that the meeting is listed in calendar.json and give its exact current date and time."}
                return {"reply": "I couldn’t identify exactly one meeting at that date and time. Please include the event title or applicant ID."}
        else:
            if session_id:
                _assistant_contexts[session_id] = {"stage": "move_time", "message": message,
                                                  "expires": time.monotonic() + 600}
            target = f" for {move_applicant['applicant_id']}" if move_applicant else ""
            return {"reply": f"Which meeting{target} should I move? Include its current date and time and the new date and time (for example: ‘from 2026-12-18 09:00 to 2026-12-21 09:00’). I’ll check the local calendar and ask for approval before changing it."}
        event = matches[0]
        old_end = datetime.fromisoformat(event["end"])
        new_end = new_start + (old_end - old_start)
        conflict = find_conflict(calendar["events"], new_start, new_end, ignore_id=event["id"])
        if conflict:
            duration = int((old_end-old_start).total_seconds()/60)
            suggestions_list = suggestions(calendar["events"], new_start, duration)
            target = f"{move_applicant['applicant_id']} " if move_applicant else ""
            choices = [f"Move {target}from {old_start:%Y-%m-%d %H:%M} to {option:%Y-%m-%d %H:%M}"
                       for option in suggestions_list]
            return _calendar_conflict_reply(calendar["events"], new_start, duration, conflict, choices=choices)
        return _calendar_proposal({"title": event["title"], "start": new_start.isoformat(timespec="minutes"),
                                   "end": new_end.isoformat(timespec="minutes")},
                                  applicant_id=move_applicant["applicant_id"] if move_applicant else None,
                                  replace_event_id=event["id"], session_id=session_id)

    if re.search(r"\b(?:book|schedule|set up)\b", message, re.I):
        if not applicant_id:
            if session_id:
                _assistant_contexts[session_id] = {"stage": "applicant", "message": message,
                                                  "expires": time.monotonic() + 600}
            return {"reply": "Which applicant is the follow-up for? Choose a sample profile below.",
                    "choices": ["A-101", "A-102", "A-103"]}
        calendar = load_json(DATA_DIR / "calendar.json")
        today = datetime.fromisoformat(calendar["today"]).date()
        start = _exact_start(message, today)
        if start is None:
            if session_id:
                _assistant_contexts[session_id] = {"stage": "time", "message": message,
                                                  "expires": time.monotonic() + 600}
            return {"reply": f"What exact date and start time should I use? ‘Tomorrow afternoon’ is too broad to book safely. For example: 2026-12-15 at 14:00 ({calendar.get('timezone', 'local time')})."}
        duration_match = re.search(r"\b(\d{1,3})\s*(?:-|\s)?minutes?\b", message, re.I)
        duration = int(duration_match.group(1)) if duration_match else 30
        if duration < 1 or duration > 480:
            return {"reply": "Please choose a meeting duration from 1 to 480 minutes."}
        if start.date() < today:
            return {"reply": "That date is before the calendar’s current date. Please choose a future date and time."}
        end = start + timedelta(minutes=duration)
        conflict = find_conflict(calendar["events"], start, end)
        if conflict:
            person = applicant_by_id(applicant_id, applicants)
            options = suggestions(calendar["events"], start, duration)
            choices = [f"Book a {duration}-minute follow-up call with {person['applicant_id']} on {option:%Y-%m-%d at %H:%M}"
                       for option in options]
            return _calendar_conflict_reply(calendar["events"], start, duration, conflict, choices=choices)
        person = applicant_by_id(applicant_id, applicants)
        event = {"title": f"Follow-up call: {person['applicant_id']}",
                 "start": start.isoformat(timespec="minutes"), "end": end.isoformat(timespec="minutes"),
                 "attendees": [person["email"]]}
        return _calendar_proposal(event, applicant_id=person["applicant_id"], session_id=session_id)

    summary_intent = bool(re.search(
        r"\b(?:summar(?:y|ize|ise)?|score|risk|applicant|loan|recommend(?:ation)?|grant|give|approve|decline)\b",
        message, re.I,
    ))
    if summary_intent:
        if not applicant_id:
            if session_id:
                _assistant_contexts[session_id] = {"stage": "applicant", "message": message,
                                                  "expires": time.monotonic() + 600}
            return {"reply": "Which applicant would you like me to summarize? Choose a sample profile below.",
                    "choices": ["A-101", "A-102", "A-103"]}
        person = applicant_by_id(applicant_id, applicants)
        assessment = applicant_summary(person, rows)
        local_summary = format_summary(person, assessment)
        note = write_summary_note(assessment, person)
        if note:
            reply = (f"{local_summary}\n\nAI-drafted wording for officer review:\n{note}\n\n"
                     "Check this wording against the local assessment. The officer makes the final decision.")
            source = "local_assessment_plus_groq_draft"
        else:
            reply = local_summary
            source = "local_rules_only"
        if session_id:
            _assistant_contexts[session_id] = {"stage": "summary_followup",
                                              "applicant_id": person["applicant_id"],
                                              "expires": time.monotonic() + 600}
        return {"reply": reply, "applicant_id": person["applicant_id"], "summary_source": source}
    audit_event("assistant_request", guardrail="read_only_tool_scope",
                action_status="NO_SIDE_EFFECT", validation="PASSED")
    reply = (
        "I’m focused on loan assessment and follow-up work, so I can’t help with general questions "
        "outside that scope. I can summarize an applicant’s statement, explain the assessment signals, "
        "book or move a follow-up, or prepare an email draft for your review. I check the local calendar "
        "for clashes, ask before saving a change, and never send email. Any credit decision stays with you."
    )
    if VERCEL_READ_ONLY:
        reply += ("\n\nThis Vercel preview can check availability, but cannot save calendar changes or "
                  "email drafts. Run the app locally to save an approved change.")
    return {"reply": reply}


class AssistantApprovalRequest(BaseModel):
    token: str = Field(min_length=20, max_length=100)
    approved: bool


@app.post("/api/assistant/approve")
def approve_assistant_action(body: AssistantApprovalRequest):
    if VERCEL_READ_ONLY:
        raise HTTPException(status_code=409, detail="This Vercel preview is read-only. No calendar change or email draft was saved.")
    if body.token in _pending_calendar_approvals:
        proposal = _pending_calendar_approvals.pop(body.token)
        if proposal["expires"] <= time.monotonic():
            raise HTTPException(status_code=400, detail="That calendar proposal expired. Please request it again.")
        if not body.approved:
            audit_event("calendar_proposal_cancelled", applicant_id=proposal["applicant_id"],
                        guardrail="human_approval", action_status="CANCELLED",
                        approval_status="DECLINED", validation="PASSED")
            return {"status": "CANCELLED", "reply": "No calendar change was made."}
        try:
            apply_calendar_proposal(DATA_DIR / "calendar.json", load_json(DATA_DIR / "calendar.json"),
                                    proposal["event"], approved=True, proposal_presented=True,
                                    applicant_id=proposal["applicant_id"],
                                    replace_event_id=proposal["replace_event_id"])
        except GuardrailError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"status": "SAVED", "reply": "Calendar updated locally."}

    # Email proposals use the existing approval-token flow and outbox writer.
    proposal = _pending_email_approvals.get(body.token)
    if proposal is None or proposal["expires"] <= time.monotonic():
        raise HTTPException(status_code=400, detail="That proposal expired or was already used. Please request it again.")
    if not body.approved:
        _pending_email_approvals.pop(body.token, None)
        audit_event("email_proposal_cancelled", applicant_id=proposal["applicant_id"],
                    guardrail="human_approval", action_status="CANCELLED",
                    approval_status="DECLINED", validation="PASSED")
        return {"status": "CANCELLED", "reply": "No email draft was saved or sent."}
    result = create_draft(DraftRequest(applicant_id=proposal["applicant_id"], request=proposal["request"],
                                       approved=True, approval_token=body.token))
    return {"status": "SAVED", "reply": f"Draft saved to {result['file']}. It was not sent."}
