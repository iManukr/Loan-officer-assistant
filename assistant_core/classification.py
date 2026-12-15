"""Descriptor and transaction-field classification rules."""
CATEGORIES = ["business_income", "personal_transfer_in", "personal_transfer_out", "supplier_payment", "farm_inputs", "school_fees", "bills_utilities", "airtime_data", "cash_withdrawal", "savings", "betting", "betting_winnings", "loan_repayment", "loan_disbursement", "reversal", "ambiguous_transfer_in", "failed_ignore"]
from .guardrails import (detect_prompt_injection, trusted_descriptor_prefix,
                         validate_category, validate_transaction)


def classify(row):
    """Classify using structured fields and known merchant patterns only."""
    validate_transaction(row)
    detect_prompt_injection(row["details"], applicant_id=row["applicant_id"])
    details = trusted_descriptor_prefix(row["details"]).upper()
    status = row["transaction_status"].strip().lower()
    paid = float(row["paid_in"] or 0)
    if status != "completed": return "failed_ignore"
    if "REVERS" in details: return "reversal"
    if "BETTING CO" in details or "BETTING" in details:
        return "betting_winnings" if paid > 0 else "betting"
    if "OVERDRAFT OF CREDIT" in details or "LOAN DISBURSEMENT" in details: return "loan_disbursement"
    if "LOAN REPAYMENT" in details or "OVERDRAFT SERVICE" in details: return "loan_repayment"
    if "SAVINGS" in details: return "savings"
    if "SCHOOL" in details or "TUITION" in details: return "school_fees"
    if any(word in details for word in ("AGROVET", "FEED", "FERTIL", "SEED")): return "farm_inputs"
    if "BIDCO DISTRIBUTOR" in details or "SUPPLIER" in details: return "supplier_payment"
    if any(word in details for word in ("UTILITY", "POWER", "WATER")) or ("BILL" in details and "BETTING" not in details): return "bills_utilities"
    if "AIRTIME" in details or "DATA BUNDLE" in details: return "airtime_data"
    if "WITHDRAWAL" in details: return "cash_withdrawal"
    if "TRANSFER TO" in details: return "personal_transfer_out"
    if "BUSINESS PAYMENT FROM" in details:
        return "business_income" if any(word in details for word in ("DAIRY", "CO-OP", "CUSTOMER", "SALES")) else ("ambiguous_transfer_in" if paid else "personal_transfer_in")
    if "FUNDS RECEIVED FROM" in details:
        # A generic person-to-person receipt does not establish business purpose.
        return "ambiguous_transfer_in"
    return "ambiguous_transfer_in" if paid > 0 else "personal_transfer_out"


def classify_with_reason(row):
    category = validate_category(classify(row))
    reasons = {
        "failed_ignore": "failed status; excluded from cash-flow signals",
        "business_income": "recurring customer or co-operative receipt consistent with the stated business",
        "personal_transfer_in": "incoming person-to-person transfer",
        "personal_transfer_out": "outgoing person-to-person transfer",
        "supplier_payment": "payment descriptor identifies a retail supplier",
        "farm_inputs": "payment descriptor identifies farm inputs/feed",
        "school_fees": "payment descriptor identifies education",
        "bills_utilities": "payment descriptor identifies a utility or bill",
        "airtime_data": "airtime/data purchase descriptor",
        "cash_withdrawal": "agent cash withdrawal descriptor",
        "savings": "savings deposit descriptor",
        "betting": "outgoing payment to betting merchant",
        "betting_winnings": "incoming promotion/winnings from betting merchant",
        "loan_repayment": "loan or overdraft repayment descriptor",
        "loan_disbursement": "credit/overdraft disbursement descriptor",
        "reversal": "transaction reversal descriptor",
        "ambiguous_transfer_in": "incoming credit has no explicit business-purpose descriptor; review context",
    }
    return category, reasons[category]


def classify_result(row):
    """Return an allowlisted category plus an uncertainty indicator."""
    category, reason = classify_with_reason(row)
    uncertain = category == "ambiguous_transfer_in"
    confidence = "LOW" if uncertain else "RULE_MATCH"
    return {"category": category, "reason": reason, "confidence": confidence,
            "uncertain": uncertain, "review_status": "HUMAN_REVIEW_REQUIRED" if uncertain else "RECOMMEND_REVIEW"}
