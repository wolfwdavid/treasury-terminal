"""Deterministic counter money. Unknown amounts stay None and are reported, never summed as 0."""
from __future__ import annotations

SALE_TYPES = {"sale", "possible_sale"}


def effective(st: dict) -> list[dict]:
    """Base events with the latest correction's amount applied (originals untouched in the store)."""
    latest = {}
    for e in st["events"]:
        if e["type"] == "correction" and e.get("corrects"):
            latest[e["corrects"]] = e  # appended in time order -> last wins
    return [{**e, "amount": latest[e["id"]]["amount"], "corrected_by": latest[e["id"]]["id"]} if e["id"] in latest else e
            for e in st["events"] if e["type"] != "correction"]


def totals(st: dict) -> dict:
    evs = effective(st)
    sales = [e for e in evs if e["type"] in SALE_TYPES and e["review_state"] == "confirmed"]
    unresolved = [e for e in evs if e["type"] in SALE_TYPES and e["review_state"] == "unresolved"]
    orders = [e for e in evs if e["type"] == "supplier_order" and e["review_state"] != "rejected"]
    return {
        "confirmed_sales": sum(e["amount"] for e in sales if e["amount"] is not None),
        "confirmed_sale_ids": [e["id"] for e in sales],
        "confirmed_sales_missing_amount": [e["id"] for e in sales if e["amount"] is None],
        "unresolved_count": len(unresolved),
        "unresolved_ids": [e["id"] for e in unresolved],
        "possible_sales_amount_known": sum(e["amount"] for e in unresolved if e["amount"] is not None),
        "supplier_orders": [{"id": e["id"], "item": e["item"], "quantity": e["quantity"], "unit": e["unit"],
                             "due_date": e["due_date"], "supplier": e["supplier"],
                             "confirmed": True if e["review_state"] == "confirmed" else None} for e in orders],
    }


def affordability(st: dict, order_amount: float | None) -> dict:
    """opening cash + confirmed receipts - obligations due on/before rent day - proposed order."""
    t = totals(st)
    rent = next((o for o in st["obligations"] if "rent" in o["label"].lower()), None)
    missing = [k for k, v in (("opening_cash", st.get("opening_cash")), ("order_amount", order_amount),
                              ("rent", rent)) if v is None]
    out = {"opening_cash": st.get("opening_cash"), "confirmed_sales": t["confirmed_sales"],
           "order_amount": order_amount, "rent_due_date": rent and rent["due_date"],
           "excluded_unresolved_count": t["unresolved_count"], "excluded_ids": t["unresolved_ids"],
           "missing": missing, "projected": None, "shortfall": None, "obligations_due": None}
    if rent:
        due = [o for o in st["obligations"] if o["due_date"] <= rent["due_date"]]
        out["obligations_due"] = sum(o["amount"] for o in due)
        out["obligation_ids"] = [o["id"] for o in due]
    if not missing:
        p = st["opening_cash"] + t["confirmed_sales"] - out["obligations_due"] - order_amount
        out["projected"], out["shortfall"] = p, (-p if p < 0 else 0.0)
    return out
