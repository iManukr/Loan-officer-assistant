"""Cash-flow summaries and transparent heuristic score."""
from collections import Counter, defaultdict
from datetime import datetime

from .classification import classify, classify_result
from .guardrails import (audit_event, decision_status,
                         validate_assessment_output, validate_transaction)


def applicant_summary(applicant, rows):
    transactions = [row for row in rows if row["applicant_id"] == applicant["applicant_id"]]
    monthly = defaultdict(Counter)
    income_dates, low_balance_count = [], 0
    for row in transactions:
        validate_transaction(row)
        category = classify(row)
        if category in ("failed_ignore", "reversal"): continue
        date = datetime.strptime(row["completion_time"], "%Y-%m-%d %H:%M:%S")
        period = date.strftime("%Y-%m")
        incoming, outgoing = float(row["paid_in"] or 0), float(row["withdrawn"] or 0)
        monthly[period]["in"] += incoming
        monthly[period]["out"] += outgoing
        if category == "business_income" and incoming > 0: income_dates.append(date.date())
        if float(row["balance"] or 0) <= 100: low_balance_count += 1

    periods = max(len(monthly), 1)
    average_in = sum(values["in"] for values in monthly.values()) / periods
    average_out = sum(values["out"] for values in monthly.values()) / periods
    betting = sum(float(row["withdrawn"] or 0) for row in transactions if classify(row) == "betting")
    repayments = sum(float(row["withdrawn"] or 0) for row in transactions if classify(row) == "loan_repayment")
    business = applicant["business"].lower()
    expected_gap_days = 30 if "dairy" in business or "farmer" in business else 7
    gaps = [(second-first).days for first, second in zip(sorted(income_dates), sorted(income_dates)[1:])]
    cadence_error = sum(abs(gap-expected_gap_days) for gap in gaps) / len(gaps) if gaps else float("inf")
    regularity = "monthly/co-op cadence" if expected_gap_days == 30 else "frequent shop receipts"
    regularity += "; observed cadence broadly consistent" if cadence_error <= expected_gap_days else "; observed cadence uneven"
    income_months = len({date.strftime("%Y-%m") for date in income_dates})

    # Heuristic weights: base 50; +6/month with explicit business-income evidence
    # (cap +20); cadence +8 / -5 only when such evidence exists; betting penalty
    # up to 18; repayment burden penalty up to 12; low-balance penalty up to 15.
    # Missing business-income evidence is not assigned a negative score; it instead
    # sets INSUFFICIENT_DATA so a reviewer must resolve the uncertainty.
    sufficient_income_evidence = bool(income_dates)
    score = 50
    if sufficient_income_evidence:
        score += min(20, income_months * 6)
        score += 8 if cadence_error <= expected_gap_days else -5
    score -= min(18, betting / max(average_in, 1) * 18)
    score -= min(12, repayments / max(average_in * periods, 1) * 25)
    score -= min(15, low_balance_count * 1.5)
    score = max(0, min(100, round(score)))
    band = "Lower" if score >= 70 else "Moderate" if score >= 50 else "Higher"
    requested = int(applicant["loan_requested_kes"])
    affordability_cap = max(0, int((average_in - average_out * .65) * .35))
    recommendation = min(requested, affordability_cap) if sufficient_income_evidence else None
    decision = decision_status(score, sufficient_data=sufficient_income_evidence)
    high_risk_flag = score < 50
    reasons = [
        (f"Explicit business income appeared in {income_months} of {periods} active months ({regularity})." if sufficient_income_evidence else "Business-income purpose could not be established from descriptors; no income-regularity penalty was applied and human review is needed."),
        f"Betting spend was KES {betting:,.0f}; identified loan repayments were KES {repayments:,.0f} across the period.",
        f"Balance was KES 100 or lower on {low_balance_count} completed transactions; average monthly inflow/outflow was KES {average_in:,.0f}/KES {average_out:,.0f}.",
    ]
    if len(reasons) != 3:
        raise ValueError("Applicant summary must contain exactly three principal reasons")
    validate_assessment_output(score=score, requested=requested,
                               recommendation=recommendation, reasons=reasons,
                               status=decision)
    if decision != "RECOMMEND_REVIEW" or high_risk_flag:
        audit_event("applicant_assessment", applicant_id=applicant["applicant_id"],
                    guardrail="human_oversight", action_status=decision,
                    approval_status="HUMAN_DECISION_REQUIRED", validation="PASSED")
    return {"score": score, "band": band, "decision_status": decision,
            "high_risk_flag": high_risk_flag, "human_review_required": decision != "RECOMMEND_REVIEW" or high_risk_flag,
            "sufficient_income_evidence": sufficient_income_evidence,
            "uncertain_income_transactions": sum(1 for row in transactions if classify_result(row)["uncertain"]),
            "recommendation": recommendation, "monthly": monthly, "avg_in": average_in,
            "avg_out": average_out, "betting": betting, "repayments": repayments,
            "low": low_balance_count, "income_months": income_months, "months": periods,
            "reasons": reasons, "requested": requested}


def format_summary(applicant, summary):
    name = applicant["name"].removesuffix(" (fictional)")
    lines = [
        f"Applicant summary — {applicant['applicant_id']}: {name}",
        f"Business: {applicant['business']} | Product: {applicant['product']} | Requested: KES {summary['requested']:,}",
        f"Assessment: {summary['band']} risk band, {summary['score']}/100 indicative score. Decision status: {summary['decision_status']}.",
        f"Indicative amount: {('KES ' + format(summary['recommendation'], ',.0f')) if summary['recommendation'] is not None else 'Not estimated because business-income evidence is insufficient'} of KES {summary['requested']:,} requested.",
        f"Cash flow: average monthly inflow KES {summary['avg_in']:,.0f}; average monthly outflow KES {summary['avg_out']:,.0f}. Explicit business income was observed in {summary['income_months']} of {summary['months']} active months.",
        f"Risk signals: betting spend KES {summary['betting']:,.0f}; identified loan repayments KES {summary['repayments']:,.0f}; {summary['low']} transaction{'s' if summary['low'] != 1 else ''} had a balance of KES 100 or less.",
        "Key factors:",
    ]
    lines.extend(f"  • {reason}" for reason in summary["reasons"])
    if summary["human_review_required"]:
        lines.append("Officer action: human review is required; this assessment is decision support only and is not a final credit decision.")
    else:
        lines.append("Officer action: review this decision support and make the final credit decision.")
    return "\n".join(lines)
