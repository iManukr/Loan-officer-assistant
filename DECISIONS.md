# Design note

## Main decisions

I used deterministic, local rules rather than an external model. Transaction
descriptions are untrusted. The guardrail layer detects instruction-like text,
records an event, and excludes the suspicious tail from rule matching while
continuing to process the rest of the transaction. Failed transactions are
excluded from cash-flow signals. Every classification has a reason and a
qualitative certainty flag; generic person-to-person inflows are ambiguous
unless the descriptor itself establishes business purpose.

The centralized controls are in `assistant_core/guardrails.py` and are called by
data loading, classification, scoring, calendar persistence, draft creation,
the CLI, and the web API. Input validation checks required fields, supported
statuses, finite non-negative amounts, and direction consistency. Privacy
masking and outbound payload validation fail closed. There is no external
inference or email-sending code.

The summary calculates monthly inflow and outflow, identifiable business-income
coverage, betting spend, loan repayments, and transactions with a closing
balance of KES 100 or less. The deterministic 0–100 heuristic starts at 50,
adds up to 20 for business-income coverage, adds 8 or subtracts 5 for cadence
only when income is identifiable, subtracts up to 18 for betting, up to 12 for
repayment burden, and up to 15 for low balances. It uses roughly 30-day
co-operative cadence for dairy and 7-day cadence for shop/hawker patterns.
Missing identifiable income is not a penalty: it yields `INSUFFICIENT_DATA`
and no suggested amount. High scores and low scores remain recommendations for
review; no automatic approval or decline occurs. Exactly three principal
reasons are validated before an assessment is returned.

The chat is local and intentionally narrow. Calendar edits require a clear
date/time, check conflicts, display the proposal, require approval, and recheck
the latest local calendar before writing. The email API uses a short-lived,
single-use approval token bound to the exact proposed applicant/request. It
writes only `.eml` drafts in `outbox/`; it never sends email. JSONL audit events
record timestamp, operation, applicant ID where relevant, guardrail, validation,
action and approval statuses, but not names, contact details, descriptions, or
message bodies.

## Evaluation and limitations

Run `python loan_assistant.py evaluate` to produce per-category precision and
recall against the supplied 60 labeled rows. After changing generic P2P inflows
from business income to ambiguous, the measured result is 40/60 (66.7%), down
from the prior 57/60 (95.0%). Most of the difference comes from the labels
calling generic incoming transfers business income without a descriptor proving
that purpose. I kept the conservative behavior and reported the loss instead
of assuming intent. Three categories have no labeled support. These metrics are
neither an independent holdout evaluation nor representative of production.
The scoring rule is uncalibrated because no repayment outcomes were supplied.
The audit log is local and PII-minimized, but this demo has no user identity
provider, so it cannot prove which person approved an action.

## What I would do with another week

I would review ambiguous transfer labels with loan officers, collect a larger
adjudicated dataset covering all categories, and compare a hybrid classifier:
rules for clear merchant/status cases, a constrained model only for ambiguous
cases, and human review below a calibrated confidence threshold. Any external
inference path would require payload masking, validation, and separate privacy
approval. I would add identity and role-based authorization before deployment,
plus a locked-down, durable audit store. Finally, I would calibrate scoring
against repayment outcomes and account for seasonality before using any amount
recommendation operationally.
