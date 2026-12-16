# Cosmobits take-home: Loan Officer Assistant

## Implementation in this repository

The first pass is implemented as a standard-library-only Python CLI in
`loan_assistant.py`, with the work split into modules under `assistant_core/`:

- `data.py`: loading, validation, normalization, and PII masking
- `classification.py`: transaction categories and explanation reasons
- `evaluation.py`: precision, recall, and error reporting
- `scoring.py`: applicant signals and explainable score
- `calendar.py`: local slot conflict checks and alternatives
- `outbox.py`: saves approved drafts locally; has no email-sending function
- `guardrails.py`: shared validation, injection detection, privacy checks,
  approval checks, uncertainty statuses, output checks, and PII-minimized audit

The assessment is deliberately rules-based and runs locally. The optional Groq
chat path interprets user requests and can draft wording for summaries and
emails; it does not calculate scores or classifications. Transaction descriptions are untrusted data. Instruction-like
tails are detected, audited, and excluded from rule matching; the rest of the
transaction continues to be processed.

### Run it

The command-line assistant uses Python 3.10 or newer and the standard library.
The web workspace uses FastAPI and Uvicorn; see the setup below.

```sh
python loan_assistant.py chat
python loan_assistant.py inspect
python loan_assistant.py summarize A-102
python loan_assistant.py mask A-101
python loan_assistant.py evaluate
python loan_assistant.py classify
python -m unittest discover -s tests -v
```

### Run the web workspace

The dashboard is a local FastAPI web app. From this project directory, sync its
dependencies and start Uvicorn using the project's virtual environment:

```powershell
uv sync
.\.venv\Scripts\python.exe -m uvicorn web_app:app --reload
```

Keep that terminal open, then visit **http://127.0.0.1:8000** in a browser. If
port 8000 is already in use, add `--port 8001` and visit
`http://127.0.0.1:8001`. The dashboard shows applicant scorecards, cash-flow
signals and classified statement activity. Applicant details explain the score
and offer a locally saved email draft after explicit approval. Drafts are never
sent. API documentation is available at `/api/docs`.

The staff dashboard assistant also supports applicant summaries, calendar
bookings and meeting moves, read-only meeting lookups, and email draft proposals.
It can explain an applicant's indicative amount or compare assessment signals
for officer review, but it cannot approve or decline a loan. Explicit applicant
IDs switch the conversation to that applicant, including IDs typed without a
hyphen (for example, `a102`). Calendar changes are checked against the local
`data/calendar.json` file and are written only after approval; conflicting slots
include alternatives. Give an exact date and time for bookings—vague phrases
such as “tomorrow afternoon” prompt a clarification. Email proposals are saved
to `outbox/` only after approval and are never sent.
Standalone greetings use the current time in the calendar's configured timezone
to choose morning, afternoon, or evening.

### Optional Groq chat assistance

Applicant scoring, transaction classification, amounts, calendar availability,
and decision status remain calculated or checked locally. With `GROQ_API_KEY`,
the staff chatbot uses Groq to interpret chat requests for summaries, bookings,
meeting moves, and email drafts. Groq can also draft summary wording from coarse
signals and prepare email body text. The exact email draft is shown for review;
calendar changes and email saving still require the existing explicit approval.
Groq cannot write to the calendar or outbox directly. Invalid/unavailable model
responses fall back to the current local command handling and email template.

Ask Sauti's shared role, tone, privacy, human-review, and prompt-injection rules
are in `assistant_core/prompts/loan_assistant.json` and are prepended to each
Groq task prompt. Task-specific instructions still constrain each call to
request parsing, project questions, summary wording, or email drafting.

Chat text is sent to Groq after masking known applicant names/contact details.
The summary wording request excludes identifiers, transaction descriptions,
exact amounts, and scores. Review data handling requirements before using real
applicant data. No key means no external API request.

Type `quit` (or `exit`) in Ask Sauti to end the current chat and discard its
follow-up context and unapproved calendar/email proposals. Previously approved
or saved actions are not undone.

Set `GROQ_API_KEY` in the server environment. The default model is Groq's
`openai/gpt-oss-120b`; optionally set `GROQ_MODEL` to another model enabled for
your account. In PowerShell, set the key in the same terminal before starting
Uvicorn:

```powershell
$env:GROQ_API_KEY = "your-new-groq-api-key"
.\.venv\Scripts\python.exe -m uvicorn web_app:app --reload
```

Keep the key out of source control and out of browser code. This prototype uses
synthetic data. Before using real applicant data, review the provider's data
handling terms and your organization's privacy requirements.

### Vercel preview

Vercel can serve the FastAPI dashboard using the configured `web_app:app`
entry point and Python 3.14 runtime. Run `vercel dev` for a local Vercel-style
preview, then `vercel` for a preview deployment or `vercel --prod` for
production. The Vercel deployment is intentionally read-only for calendar and
email actions: its function filesystem does not persist writes to
`data/calendar.json` or `outbox/`. It can display sample data and check
availability, but it will tell the officer to run locally before saving an
approved change or draft. The Vercel preview is for the supplied fictional
data only; this app has no sign-in or customer identity verification.

The customer-facing progress demo is at `/customer` (for example,
`/customer?applicant=A-102`). Its profile switcher uses fictional sample
applications. The local prototype has no sign-in or identity verification, so
use it only with the supplied demo data; a deployed customer portal must bind
the progress endpoint to an authenticated customer account.

`inspect` checks the cleaned dataset and label support. `mask A-101` shows a
masked applicant record and sample transaction text; `mask_text` masks known
applicant contact details, phone/email patterns, and person-to-person
counterparty names before any optional external processing.

`evaluate` writes the per-category metrics to `reports/evaluation.txt`.
`classify` writes all 455 transactions, with category and reason, to
`reports/classified_transactions.csv`, including a rule-match/low-uncertainty
indicator. Applicant summaries are saved in
`reports/` when requested. The chat accepts explicit ISO dates and times for
calendar bookings, checks conflicts, and asks for confirmation before saving a
change. Email requests create drafts in `outbox/` after confirmation; nothing is
sent. The loan officer makes the final credit decision, and any decline requires
human review.

### Guardrails and known limits

- **Prompt injection:** suspicious instruction-like description text is detected
  and recorded in `reports/audit.jsonl`. Rule matching uses only the trusted
  descriptor prefix before the suspicious instruction. The original source CSV
  stays intact and the rest of the transaction is processed.
- **Privacy:** applicant identifiers stay in local files. Masking removes names,
  phone numbers, emails, and person-to-person counterparties; outbound payload
  validation fails closed. The optional Groq summary path sends only coarse,
  derived assessment signals, never identifiers or transaction descriptions.
- **Human oversight:** scores are deterministic heuristics, not repayment
  probabilities. High-risk assessments require review. When business income
  cannot be established, the status is `INSUFFICIENT_DATA` and no amount is
  suggested; missing income evidence is not treated as a negative signal.
- **Calendar:** only the local `data/calendar.json` is used. Time ranges are
  checked for overlap and rechecked immediately before writing. The CLI shows a
  proposal and asks for approval first.
- **Email:** the web flow first creates a pending proposal, then requires a
  short-lived, single-use token bound to that exact applicant and request after
  confirmation. Drafts are saved under `outbox/`; no mail integration exists.
- **Audit:** JSONL events record operations, decision/approval state, and
  validation outcomes without names, phones, emails, statement descriptions, or
  message bodies.

Run the guardrail regression suite with
`python -m unittest discover -s tests -v` on Windows (with the project virtual environment active).
The demo has no authentication or officer identity provider; approval records
therefore show that the local UI/CLI confirmation flow was used, not who the
person was. Bind the web server to loopback and do not deploy this demo as a
multi-user service without authentication, authorization, CSRF protection,
durable approval records, and operational security review. Masking patterns are
best-effort and are not a formal de-identification guarantee.

The score is a transparent heuristic, not a calibrated credit model. It uses a
different expected cadence for dairy co-op income versus shop/hawker receipts.
Generic person-to-person receipts are now marked ambiguous rather than assumed
to be revenue. This conservative change reduced labeled-sample accuracy from
57/60 (95.0%) to 40/60 (66.7%); the lost matches are mostly business-income
labels whose descriptions do not identify a business purpose. This is an
important limitation of the supplied labels and descriptor-only rules, not a
reason to silently restore the unsupported assumption. See the evaluation
report for per-category results.

See `DECISIONS.md` for the one-page design note. Generate current evaluation
results locally with `python loan_assistant.py evaluate`.

Thanks for making it this far. This assignment is close to the work you'd do with us: making AI useful on real-looking financial data, measuring whether it works, and keeping it safe.

**Time:** please spend no more than **6 hours**. We care more about clear thinking than polish. If you run out of time, tell us what you would do next.
**Deadline:** Wednesday 16 December 2026, 12:30pm (East Africa Time). **Presentation:** 20 minutes with us, followed by 10 minutes of questions.

All data in this folder is synthetic. The people, phone numbers and businesses are made up.

---
