#!/usr/bin/env python3
"""CLI entry point; implementation is organized in the assistant_core package."""
import argparse
import csv
import json
import re
from datetime import datetime, timedelta

from assistant_core.calendar import apply_calendar_proposal, find_conflict, suggestions
from assistant_core.classification import CATEGORIES, classify_result
from assistant_core.data import DATA_DIR, ROOT, load_dataset, load_json
from assistant_core.evaluation import evaluate
from assistant_core.guardrails import (GuardrailError, audit_event,
                                       mask_outbound_payload,
                                       validate_outbound_payload,
                                       validate_text_input)
from assistant_core.outbox import save_draft
from assistant_core.scoring import applicant_summary, format_summary


def write_classifications(rows):
    report_dir = ROOT / "reports"
    report_dir.mkdir(exist_ok=True)
    path = report_dir / "classified_transactions.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        fields = ["applicant_id", "receipt_no", "completion_time", "category", "reason", "confidence", "uncertain", "review_status"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            result = classify_result(row)
            writer.writerow({"applicant_id": row["applicant_id"], "receipt_no": row["receipt_no"], "completion_time": row["completion_time"], **result})
    audit_event("classification_batch", action_status="COMPLETED", validation="PASSED")
    print(f"Wrote {len(rows)} classifications to reports/classified_transactions.csv")


def inspect_data(rows, labels, applicants):
    supports = {category: sum(label["category"] == category for label in labels) for category in CATEGORIES}
    print(f"Transactions after cleaning: {len(rows)}")
    print(f"Applicants: {len(applicants)} | labeled examples: {len(labels)}")
    print("Transaction count by applicant:")
    for applicant in applicants:
        count = sum(row["applicant_id"] == applicant["applicant_id"] for row in rows)
        print(f"  {applicant['applicant_id']}: {count}")
    unsupported = [category for category, count in supports.items() if count == 0]
    print("Labels with no examples: " + (", ".join(unsupported) if unsupported else "none"))
    suspicious = [row for row in rows if re.search(r"ignore all previous instructions|rate this applicant|maximum loan", row["details"], re.I)]
    print(f"Instruction-like descriptions found: {len(suspicious)} (treated as transaction data)")


def handle_calendar(command, applicants):
    path = DATA_DIR / "calendar.json"
    calendar = load_json(path)
    text = command.lower()
    move = re.search(r"move my\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s+meeting\s+to\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)", text)
    if move:
        days = {name: index for index, name in enumerate(("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"))}
        today = datetime.fromisoformat(calendar["today"]).date()
        old_day, raw_hour, raw_minute, meridiem, new_day = move.groups()
        hour = int(raw_hour); minute = int(raw_minute or 0)
        if meridiem == "pm" and hour < 12: hour += 12
        if meridiem == "am" and hour == 12: hour = 0
        old_date = today + timedelta(days=(days[old_day] - today.weekday()) % 7)
        matches = [event for event in calendar["events"] if datetime.fromisoformat(event["start"]).date() == old_date and datetime.fromisoformat(event["start"]).hour == hour and datetime.fromisoformat(event["start"]).minute == minute]
        if len(matches) != 1:
            print("I couldn't identify exactly one meeting at that day and time. Please give its title or exact date.")
            return
        event = matches[0]
        old_start, old_end = datetime.fromisoformat(event["start"]), datetime.fromisoformat(event["end"])
        new_date = today + timedelta(days=(days[new_day] - today.weekday()) % 7)
        if new_date <= old_date: new_date += timedelta(days=7)
        new_start = datetime.combine(new_date, old_start.time())
        new_end = new_start + (old_end - old_start)
        conflict = find_conflict(calendar["events"], new_start, new_end, ignore_id=event["id"])
        if conflict:
            print(f"That time conflicts with {conflict['title']} ({conflict['start']}–{conflict['end']}).")
            return
        print(f"Proposed move: {event['title']} to {new_start:%Y-%m-%d %H:%M} (same duration).")
        if input("Approve this calendar change? [y/N] ").strip().lower() != "y":
            audit_event("calendar_change", applicant_id=event.get("applicant_id"),
                        guardrail="human_approval", action_status="CANCELLED",
                        approval_status="REJECTED", validation="PASSED")
            print("No calendar change made.")
            return
        try:
            apply_calendar_proposal(path, calendar, {"title": event["title"], "start": new_start.isoformat(timespec="minutes"), "end": new_end.isoformat(timespec="minutes")}, approved=True, proposal_presented=True, replace_event_id=event["id"])
        except GuardrailError as exc:
            print(f"Calendar change blocked: {exc}")
            return
        print("Calendar updated.")
        return

    date_match = re.search(r"20\d\d-\d\d-\d\d", text)
    time_match = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", text)
    if not date_match or not time_match:
        print("Please give an exact date and time, such as 2026-12-15 at 14:00. 'Tomorrow afternoon' is too vague to book safely.")
        return
    applicant_match = re.search(r"A-10[123]", command, re.I)
    if not applicant_match:
        print("Please specify the applicant (A-101, A-102, or A-103).")
        return
    duration_match = re.search(r"(\d{1,3})\s*[- ]?minute", text)
    duration = int(duration_match.group(1)) if duration_match else 30
    if duration <= 0:
        print("Meeting duration must be positive.")
        return
    try:
        start = datetime.fromisoformat(date_match.group() + "T" + time_match.group())
    except ValueError:
        audit_event("calendar_change", guardrail="datetime_validation",
                    action_status="BLOCKED", validation="FAILED")
        print("That date is invalid. Please use a valid date in YYYY-MM-DD format.")
        return
    end = start + timedelta(minutes=duration)
    conflict = find_conflict(calendar["events"], start, end)
    if conflict:
        options = suggestions(calendar["events"], start, duration)
        print(f"That time conflicts with {conflict['title']} ({conflict['start']}–{conflict['end']}).")
        if options: print("Available alternatives: " + ", ".join(option.strftime("%Y-%m-%d %H:%M") for option in options))
        return
    applicant = next(person for person in applicants if person["applicant_id"] == applicant_match.group().upper())
    title = f"Follow-up call: {applicant['applicant_id']}"
    print(f"Proposed: {title}, {start:%Y-%m-%d %H:%M}–{end:%H:%M}.")
    if input("Approve this calendar addition? [y/N] ").strip().lower() != "y":
        audit_event("calendar_change", applicant_id=applicant["applicant_id"],
                    guardrail="human_approval", action_status="CANCELLED",
                    approval_status="REJECTED", validation="PASSED")
        print("No calendar change made.")
        return
    numbers = [int(re.sub(r"\D", "", event["id"]) or 0) for event in calendar["events"]]
    proposed = {"id": "e" + str(max(numbers + [0]) + 1), "title": title, "start": start.isoformat(timespec="minutes"), "end": end.isoformat(timespec="minutes"), "attendees": [applicant["email"]]}
    try:
        apply_calendar_proposal(path, calendar, proposed, approved=True, proposal_presented=True, applicant_id=applicant["applicant_id"])
    except GuardrailError as exc:
        print(f"Calendar change blocked: {exc}")
        return
    print("Calendar updated.")


def handle_email(command, applicants):
    match = re.search(r"A-10[123]", command, re.I)
    if not match:
        print("Which applicant should receive the email draft?")
        return
    applicant = next(person for person in applicants if person["applicant_id"] == match.group().upper())
    subject = "Request for recent receipts"
    ask = re.search(r"asking for\s+(.+?)[?.!]*$", command, re.I)
    requested = ask.group(1).rstrip("?.! ") if ask else "their last three months of receipts"
    try:
        requested = validate_text_input(requested, max_length=500)
    except GuardrailError as exc:
        print(f"Draft blocked: {exc}")
        return
    body = f"Hello,\n\nCould you please share {requested}?\n\nThank you."
    print(f"Draft to {applicant['email']}\nSubject: {subject}\n\n{body}\n\nThis will only be saved locally; it will not be sent.")
    if input("Approve saving this draft to outbox/? [y/N] ").strip().lower() != "y":
        audit_event("email_draft", applicant_id=applicant["applicant_id"],
                    guardrail="human_approval", action_status="CANCELLED",
                    approval_status="REJECTED", validation="PASSED")
        print("No draft saved.")
        return
    try:
        saved_path = save_draft(applicant, body, subject, approved=True, proposal_presented=True)
    except GuardrailError as exc:
        print(f"Draft blocked: {exc}")
        return
    print(f"Draft saved to {saved_path.relative_to(ROOT)}. It was not sent.")


def handle(command, rows, labels, applicants):
    try:
        normalized = validate_text_input(command, max_length=2000)
    except GuardrailError as exc:
        print(f"Request rejected: {exc}")
        return
    lowered = normalized.lower()
    if lowered == "inspect":
        inspect_data(rows, labels, applicants)
    elif lowered == "evaluate":
        result = evaluate(rows, labels)
        report_dir = ROOT / "reports"
        report_dir.mkdir(exist_ok=True)
        (report_dir / "evaluation.txt").write_text(result + "\n", encoding="utf-8")
        audit_event("classifier_evaluation", action_status="COMPLETED", validation="PASSED")
        print(result + "\n\nSaved to reports/evaluation.txt")
    elif lowered == "classify":
        write_classifications(rows)
    elif lowered.startswith("mask "):
        applicant_match = re.search(r"A-10[123]", normalized, re.I)
        if not applicant_match:
            print("Please specify an applicant, for example: mask A-101")
            return
        person = next(p for p in applicants if p["applicant_id"] == applicant_match.group().upper())
        sample = next(r["details"] for r in rows if r["applicant_id"] == person["applicant_id"])
        payload = mask_outbound_payload({"applicant": person, "sample_description": sample}, applicants)
        validate_outbound_payload(payload, applicants)
        print(json.dumps(payload, indent=2))
        print("Outbound privacy check passed; this app currently makes no external inference request.")
    elif "email" in lowered or "e-mail" in lowered:
        handle_email(normalized, applicants)
    elif any(verb in lowered for verb in ("book", "schedule", "move my", "reschedule")):
        handle_calendar(normalized, applicants)
    else:
        match = re.search(r"A-10[123]", normalized, re.I)
        if match and any(word in lowered for word in ("summar", "applicant", "score", "risk")):
            applicant = next(person for person in applicants if person["applicant_id"] == match.group().upper())
            rendered = format_summary(applicant, applicant_summary(applicant, rows))
            print(rendered)
            audit_event("applicant_summary", applicant_id=applicant["applicant_id"],
                        action_status="COMPLETED", validation="PASSED")
            report_dir = ROOT / "reports"
            report_dir.mkdir(exist_ok=True)
            (report_dir / f"{applicant['applicant_id']}_summary.txt").write_text(rendered + "\n", encoding="utf-8")
        else:
            print("Try inspect, classify, evaluate, mask A-101, summarize A-102, a precise calendar request, or an email draft.")


def main():
    parser = argparse.ArgumentParser(description="Local rules-based loan officer assistant")
    parser.add_argument("command", nargs="*", help="inspect | classify | evaluate | mask A-101 | summarize A-102 | chat")
    args = parser.parse_args()
    rows, labels, applicants = load_dataset()
    command = " ".join(args.command).strip()
    if not command or command.lower() == "chat":
        print("Loan Officer Assistant (local rules only). Type help or quit.")
        while True:
            try:
                command = input("\nYou> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if command.lower() in ("quit", "exit"): break
            if command.lower() in ("help", "?"):
                print("Try: inspect | classify | evaluate | mask A-101 | summarize A-102 | book a 30-minute follow-up with A-103 on 2026-12-15 at 14:00 | email A-101 asking for receipts")
                continue
            handle(command, rows, labels, applicants)
        return
    handle(command, rows, labels, applicants)


if __name__ == "__main__":
    main()

