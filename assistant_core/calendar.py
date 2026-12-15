"""Local calendar conflict checks and approval-gated changes."""
import json
from datetime import datetime, timedelta
from pathlib import Path

from .guardrails import GuardrailError, audit_event, authorize_action


def find_conflict(events, start, end, ignore_id=None):
    for event in events:
        if ignore_id is not None and event.get("id") == ignore_id: continue
        event_start = datetime.fromisoformat(event["start"])
        event_end = datetime.fromisoformat(event["end"])
        if start < event_end and event_start < end:
            return event
    return None


def suggestions(events, start, duration_minutes):
    results = []
    for offset in range(6):
        day = (start + timedelta(days=offset)).date()
        for hour in range(9, 17):
            candidate = datetime.combine(day, datetime.min.time()).replace(hour=hour)
            if candidate <= start: continue
            end = candidate + timedelta(minutes=duration_minutes)
            if not find_conflict(events, candidate, end): results.append(candidate)
            if len(results) == 3: return results
    return results


def apply_calendar_proposal(calendar_path: Path, calendar: dict, event: dict, *,
                            approved: bool, proposal_presented: bool,
                            applicant_id: str | None = None, replace_event_id: str | None = None) -> None:
    """Validate and persist one approved event addition or move to local JSON."""
    authorize_action("calendar", approved=approved, proposal_presented=proposal_presented,
                     applicant_id=applicant_id)
    target = Path(calendar_path).resolve()
    if target.exists():
        current_calendar = json.loads(target.read_text(encoding="utf-8"))
        # Revalidate against the latest on-disk schedule immediately before write.
        calendar = current_calendar
    try:
        start = datetime.fromisoformat(event["start"])
        end = datetime.fromisoformat(event["end"])
    except (KeyError, TypeError, ValueError) as exc:
        audit_event("calendar_change", applicant_id=applicant_id,
                    guardrail="datetime_validation", action_status="BLOCKED",
                    approval_status="APPROVED", validation="FAILED")
        raise GuardrailError("Calendar event needs valid ISO start and end times") from exc
    if start >= end:
        raise GuardrailError("Calendar event end must be after start")
    calendar_today = calendar.get("today")
    if calendar_today:
        try:
            if start.date() < datetime.fromisoformat(calendar_today).date():
                raise GuardrailError("Calendar changes cannot be scheduled before the calendar's current date")
        except ValueError as exc:
            raise GuardrailError("Calendar current date is invalid") from exc
    conflict = find_conflict(calendar.get("events", []), start, end, ignore_id=replace_event_id)
    if conflict:
        audit_event("calendar_change", applicant_id=applicant_id,
                    guardrail="double_booking", action_status="BLOCKED",
                    approval_status="APPROVED", validation="FAILED")
        raise GuardrailError(f"Calendar conflict with {conflict.get('title', 'existing event')}")
    if replace_event_id:
        existing = next((item for item in calendar["events"] if item["id"] == replace_event_id), None)
        if existing is None:
            raise GuardrailError("The event to move no longer exists")
    else:
        event = dict(event)
        if not event.get("id"):
            existing_ids = {item.get("id") for item in calendar.get("events", [])}
            next_number = 1
            while f"e{next_number}" in existing_ids:
                next_number += 1
            event["id"] = f"e{next_number}"
        if any(item.get("id") == event["id"] for item in calendar.get("events", [])):
            raise GuardrailError("Calendar event identifier already exists")
    audit_event("calendar_change_authorized", applicant_id=applicant_id,
                guardrail="human_approval", action_status="WRITE_AUTHORIZED",
                approval_status="APPROVED", validation="PASSED")
    if replace_event_id:
        existing.update({key: event[key] for key in ("title", "start", "end") if key in event})
    else:
        calendar.setdefault("events", []).append(event)
    target.write_text(json.dumps(calendar, indent=2) + "\n", encoding="utf-8")
    audit_event("calendar_change", applicant_id=applicant_id,
                guardrail="human_approval", action_status="SAVED_LOCALLY",
                approval_status="APPROVED", validation="PASSED")
