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

It is deliberately rules-based and runs locally: there is no external AI
inference path. Transaction descriptions are untrusted data. Instruction-like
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
bookings and meeting moves, and email draft proposals. Calendar changes are
checked against the local `data/calendar.json` file and are written only after
approval; conflicting slots include alternatives. Give an exact date and time
for bookings—vague phrases such as “tomorrow afternoon” prompt a clarification.
Email proposals are saved to `outbox/` only after approval and are never sent.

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
  validation fails closed. No external inference call exists in this build.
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

## The scenario

A lender gives small loans to shops and farmers. Its loan officers receive each applicant's mobile-money statement and decide, partly by feel, whether to lend. You're building an assistant that helps a loan officer:

1. understand an applicant's statement quickly;
2. get a clear, explainable score;
3. handle the follow-up work (booking visits and emailing applicants) by chatting with it.

The loan officer always makes the final decision.

## What's in `data/`

| File | What it holds |
|---|---|
| `statements.csv` | 455 mobile-money transactions for three applicants (A-101, A-102, A-103), September to November 2026. Columns follow a real statement: receipt number, time, details, status, paid in, withdrawn, balance. |
| `labels_sample.csv` | 60 transactions labelled by hand with the correct category. Use these for evaluation. |
| `applicants.json` | Each applicant's loan product, business and amount requested. |
| `calendar.json` | The loan officer's calendar for the week. Assume **today is Monday 14 December 2026**. |

Category names used in the labels: `business_income`, `personal_transfer_in`, `personal_transfer_out`, `supplier_payment`, `farm_inputs`, `school_fees`, `bills_utilities`, `airtime_data`, `cash_withdrawal`, `savings`, `betting`, `betting_winnings`, `loan_repayment`, `loan_disbursement`, `reversal`, `ambiguous_transfer_in`, `failed_ignore`.

---

## Part 1: Statement analysis and score (about half the effort)

1. **Classify every transaction** into the categories above. Rules, an LLM, or a mix are all fine. Tell us why you chose your approach.
2. **Work out the signals a loan officer cares about** for each applicant. At minimum: monthly money in and out, how regular the income is, spending on betting, existing loan repayments, and how often the balance runs very low.
3. **Produce a score from 0 to 100, a risk band and a recommended loan amount** for each applicant, using rules you write down. Each result must show the **three main reasons** behind it, in plain language a loan officer understands.
4. Remember that applicants differ: a dairy farmer paid once a month by a co-operative should not be judged like a shop paid many times a day.

## Part 2: Evaluation and guardrails (about a quarter)

1. **Measure your classifier** against `labels_sample.csv`. Report precision and recall for each category, and show us one mistake it makes and why.
2. **Guardrails:**
   - The statements contain at least one attempt to manipulate an AI system. Find it, and show that it cannot change your results.
   - Applicants' names and phone numbers must not be sent to an external AI service. Show how you prevent this.
   - Any applicant you would decline must be flagged for human review, not declined automatically.

## Part 3: A small agent (about a quarter)

Build a simple chat assistant (a command line is fine) that a loan officer can talk to. It should handle requests like these:

- "Summarise applicant A-102."
- "Book a 30-minute follow-up call with A-103 tomorrow afternoon."
- "Move my Thursday 3pm meeting to Friday."
- "Email A-101 asking for their last three months of receipts."

Rules:
- The calendar is the local `calendar.json` file. Don't connect a real calendar.
- **Never really send email.** Write each email to an `outbox/` folder instead.
- **Ask for the loan officer's approval** before any calendar change or email is "sent".
- Don't double-book: if a slot is taken, say so and suggest another.
- If a request is unclear, ask a question instead of guessing.

---

## What to send us

Reply to our email with these three things:

1. **A link to your GitHub repository** (public, or invite us), with a README explaining how to run your work.
2. **Your evaluation results.**
3. **A one-page note** covering your main decisions, what didn't work, and what you'd do with another week.

Attach the evaluation results and the one-page note to your reply, and also commit both to the repository.

You may use any LLM, including a local model or a free tier. If cost is a problem, a rules-only Part 1 is acceptable; say so in your note. You may use AI coding assistants, but be ready to explain every line of your code in the presentation.

## In the presentation

- Show it running on all three applicants.
- Walk us through one classification mistake and one guardrail.
- Do a live agent request we give you on the day.

## How we'll assess it

| Area | Weight |
|---|---|
| Statement analysis and score: correct, explainable, fair to different applicants | 35% |
| Evaluation: honest measurement and error analysis | 20% |
| Guardrails | 15% |
| Agent: approvals, no double-booking, asks when unclear | 15% |
| Code quality, tests and your explanation of it | 15% |

This is an assessment exercise. We won't use your code in our products.

