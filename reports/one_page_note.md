# CosmoBits Loan Officer Assistant — Design Note

## Main decisions

I built a local decision-support tool with separate modules for validation, classification, evaluation, scoring, guardrails, calendar actions, and email drafts. Transaction descriptions are untrusted data: instruction-like text is detected and audited, but cannot change the fixed classification or scoring rules. Optional Groq support makes the chat workflow hybrid by interpreting requests and drafting bounded wording; transaction classification and credit scoring remain local, deterministic rules. Chat text is masked and validated before a Groq request, and summary prompts contain only coarse derived signals. Groq is not called unless an API key is configured.

I kept the credit score and amount calculation in code so they remain reproducible and explainable. The cadence heuristic allows roughly monthly co-operative income for the dairy farmer and more frequent receipts for shop or hawker patterns. Generic person-to-person incoming payments are classified as ambiguous unless their descriptor establishes business purpose. When business income cannot be identified, the system returns `INSUFFICIENT_DATA`, requires human review, and withholds a suggested amount. Scores are heuristics, not repayment probabilities; the loan officer makes every final decision.

Calendar actions use the local JSON calendar, check for overlaps, present a proposal, and require approval before writing. Email actions create local drafts only after approval; the application has no email-sending function. Audit events record status and validation results without names, contact details, or message content.

## Evaluation and what did not work

The rules achieved **40/60 accuracy (66.7%)** on the supplied labeled sample. This is a small development sample, not a held-out estimate. The conservative transfer rule reduced the earlier 57/60 result because many labeled business-income examples have generic person-to-person descriptions. The clearest error is receipt `W78N6G71PU`: labeled business income, predicted ambiguous because the descriptor does not establish the transfer’s purpose. Three categories have no labeled support, and the business-income recall is 0 under the conservative rule. I report these limitations rather than imply the classifier is ready for production.

## What I would do with another week

I would review ambiguous labels with loan officers, collect an adjudicated dataset covering every category, and compare the rules with a hybrid classifier on a separate holdout set. The hybrid would retain rules for clear merchant cases and use a constrained model only for ambiguous transactions, with low-confidence results sent to a person. I would test changes against category-level metrics, add authenticated officer identities before deployment, and validate the score and affordability formula against repayment outcomes and seasonal cash flow.
