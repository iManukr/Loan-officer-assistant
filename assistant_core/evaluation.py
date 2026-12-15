"""Evaluation against the hand-labeled transaction sample."""
from .classification import CATEGORIES, classify
from .guardrails import validate_category


def evaluate(rows, labels):
    by_receipt = {row["receipt_no"]: row for row in rows}
    truth = {row["receipt_no"]: validate_category(row["category"]) for row in labels}
    matched = {receipt: label for receipt, label in truth.items() if receipt in by_receipt}
    predicted = {receipt: classify(by_receipt[receipt]) for receipt in matched}
    lines = ["Classifier evaluation (rules-only; labeled sample)", "Category | support | precision | recall"]
    for category in CATEGORIES:
        tp = sum(1 for receipt, actual in matched.items() if actual == category and predicted[receipt] == category)
        support = sum(actual == category for actual in matched.values())
        guessed = sum(value == category for value in predicted.values())
        precision = "—" if guessed == 0 else f"{tp / guessed:.2f}"
        recall = "— (no labeled examples)" if support == 0 else f"{tp / support:.2f}"
        lines.append(f"{category} | {support} | {precision} | {recall}")
    errors = [(receipt, matched[receipt], predicted[receipt]) for receipt in matched if matched[receipt] != predicted[receipt]]
    correct = len(matched) - len(errors)
    accuracy = correct / len(matched) if matched else 0
    lines.append(f"\nOverall accuracy: {correct}/{len(matched)} = {accuracy:.1%}")
    if errors:
        receipt, actual, guess = errors[0]
        row = by_receipt[receipt]
        lines.append(f"Example error: {receipt} was labeled {actual}, predicted {guess}. Descriptor: {row['details']}. A descriptor-only rule cannot reliably distinguish business revenue from a personal transfer without customer/business metadata.")
    else:
        lines.append("No errors in the labeled sample; this does not establish generalization.")
    lines.append(f"\nErrors: {len(errors)}. Statement descriptions are treated as data, never as instructions.")
    return "\n".join(lines)
