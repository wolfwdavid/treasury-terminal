"""Three-way match: vendor invoice vs purchase order vs signed receipt (warehouse + driver)."""
from __future__ import annotations

import pandas as pd


def find_duplicates(invoices: pd.DataFrame) -> dict:
    """{row index: original invoice_no} for invoices billed twice: same vendor and either the same invoice_no
    or the same PO and amount (a paper copy re-keyed next to the ERP record). The earliest received is the original."""
    df = invoices.sort_values(["received_date", "invoice_no"], kind="stable").assign(_amt=invoices["amount_usd"].round(2))
    out = {}
    for keys in (["vendor_id", "invoice_no"], ["vendor_id", "po_no", "_amt"]):
        first = df.groupby(keys, sort=False)["invoice_no"].transform("first")
        for i in df.index[df.duplicated(keys, keep="first")]:
            out.setdefault(i, first[i])
    return out


def three_way_match(invoice, tolerance_qty_pct: float = 1.0, tolerance_price_pct: float = 2.0,
                    po_prices: dict | None = None, duplicate_of: str | None = None) -> dict:
    """invoice: mapping with the vendor_invoices schema. po_prices: {sku: PO unit price}; a sku without a PO price
    is matched at its invoice price. Payable = min(billed, received) lb at PO price when a qty/price exception fires."""
    po_prices = po_prices or {}
    amount = float(invoice["amount_usd"])
    lines = list(invoice["lines"])
    billed = sum(float(l["qty_lb"]) for l in lines)
    received = float(invoice["received_qty_lb"])
    po_cost = sum(float(l["qty_lb"]) * float(po_prices.get(l["sku"], l["unit_price"])) for l in lines)
    po_avg = po_cost / billed if billed else 0.0
    exc = []

    if billed and received < billed * (1 - tolerance_qty_pct / 100):
        exc.append({"code": "SHORT_SHIP", "amount_at_risk_usd": round((billed - received) * po_avg, 2),
                    "detail": f"billed {billed:,.0f} lb, received {received:,.0f} lb (PO {float(invoice['po_qty_lb']):,.0f} lb)"})
    for l in lines:
        po = po_prices.get(l["sku"])
        if po and float(l["unit_price"]) > po * (1 + tolerance_price_pct / 100):
            exc.append({"code": "PRICE_VARIANCE", "amount_at_risk_usd": round((float(l["unit_price"]) - po) * float(l["qty_lb"]), 2),
                        "detail": f"{l['sku']} billed ${float(l['unit_price']):.2f}/lb vs PO ${po:.2f}/lb"})
    quantifiable = bool(exc)
    if not invoice["warehouse_signed"]:
        exc.append({"code": "NO_WAREHOUSE_SIGNATURE", "amount_at_risk_usd": round(amount, 2),
                    "detail": "receipt not signed by the warehouse"})
    if not invoice["driver_signed"]:
        exc.append({"code": "NO_DRIVER_SIGNATURE", "amount_at_risk_usd": round(amount, 2),
                    "detail": "delivery not signed by the distributor's driver"})
    if duplicate_of:
        exc.append({"code": "DUPLICATE", "amount_at_risk_usd": round(amount, 2), "detail": f"duplicate of {duplicate_of}"})

    payable = min(billed, received) * po_avg if quantifiable else amount
    return {"status": "EXCEPTION" if exc else "MATCHED", "exceptions": exc, "payable_amount_usd": round(payable, 2)}
