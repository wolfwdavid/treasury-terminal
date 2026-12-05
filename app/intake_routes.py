"""Paper invoice intake: photo -> local Gemma 4 vision extraction -> three-way match preview + payment-run date.

Mount with: app.include_router(intake_routes.router)
POST /api/intake/upload takes the raw image bytes as the request body (python-multipart is not installed);
an optional ?name=invoice_2.png lets a bundled sample fall back to its ground truth when Ollama is down.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from engine.intake.extract import extract_invoice
from engine.intake.render import SAMPLES_DIR

router = APIRouter(prefix="/api/intake")
MAX_BYTES = 15 * 1024 * 1024
_SAMPLE = re.compile(r"invoice_\d+\.png")


@lru_cache(maxsize=1)
def _ledger() -> dict:
    from engine.contracts import ASOF, SEED
    from engine.data.generator import generate
    return generate(seed=SEED, asof=ASOF)


def _erp_receipts() -> dict:
    """{po_no: (po_qty_lb, received_qty_lb)} from the ERP ledger: the PO and warehouse receipt the paper is matched to."""
    return _erp_index()[0]


@lru_cache(maxsize=1)
def _erp_index() -> tuple[dict, dict]:
    vi = _ledger()["vendor_invoices"]
    return ({r.po_no: (float(r.po_qty_lb), float(r.received_qty_lb)) for r in vi.itertuples()},
            {r.po_no: r.received_date for r in vi.itertuples()})


def _vendor_id(name) -> str | None:
    v = _ledger()["vendors"]
    hit = v[v.name.str.lower() == str(name or "").strip().lower()]
    return hit.vendor_id.iloc[0] if len(hit) else None


def _ap_book(ext: dict):
    """AP ledger minus this document's own paper record: intake upserts by invoice_no, so re-reading the same
    paper invoice replaces it. A paper copy of an ERP invoice is still a duplicate."""
    vi = _ledger()["vendor_invoices"]
    return vi[~((vi.source == "PAPER") & (vi.invoice_no == ext.get("invoice_no")))]


def _duplicate_of(ext: dict, vendor_id: str | None) -> str | None:
    """Already in the AP ledger: same invoice number, or same vendor + PO + amount (a re-keyed copy)."""
    vi = _ap_book(ext)
    same_no = vi[vi.invoice_no == ext.get("invoice_no")]
    if len(same_no):
        return f"{same_no.invoice_no.iloc[0]}/{same_no.source.iloc[0]}"
    amt = round(float(ext.get("total_usd") or 0), 2)
    same = vi[(vi.vendor_id == vendor_id) & (vi.po_no == ext.get("po_no")) & (vi.amount_usd.round(2) == amt)] \
        if vendor_id else vi.iloc[:0]
    return f"{same.invoice_no.iloc[0]}/{same.source.iloc[0]}" if len(same) else None


def _market_refs() -> dict:
    """USDA/FRED references from the last pipeline snapshot (the intake route does not fetch live data)."""
    import json
    from engine.pipeline import out_dir
    try:
        return json.loads((out_dir() / "snapshot.json").read_text(encoding="utf-8"))["quality"]["references"]
    except (OSError, KeyError, ValueError):
        return {}


def intake_dq(ext: dict, vendor_id: str | None, po_qty: float | None, received: float | None) -> dict:
    """Run the AP data-quality checklist on the extracted invoice, scored against the whole AP ledger
    (so uniqueness sees the ERP copies). -> {dq_score, critical, failed:[{id, severity, dimension, rule}]}."""
    import pandas as pd
    from engine.quality import CHECKS, run_checks
    L = _ledger()
    inv_date = pd.to_datetime(ext.get("invoice_date"), errors="coerce")
    terms = ext.get("terms_days")
    row = {"invoice_no": ext.get("invoice_no"), "vendor_id": vendor_id, "po_no": ext.get("po_no"),
           "invoice_date": inv_date, "received_date": _erp_index()[1].get(ext.get("po_no"), pd.NaT),
           "due_date": inv_date + pd.Timedelta(days=terms) if terms is not None and pd.notna(inv_date) else pd.NaT,
           "amount_usd": float(ext.get("total_usd") or 0.0), "lines": list(ext.get("lines") or []),
           "po_qty_lb": po_qty, "received_qty_lb": received,
           "warehouse_signed": bool(ext.get("warehouse_signed")), "driver_signed": bool(ext.get("driver_signed")),
           "source": "UPLOAD", "status": "open", "paid_date": pd.NaT}
    vi = pd.concat([_ap_book(ext), pd.DataFrame([row])], ignore_index=True)
    checks = [c for c in CHECKS if c.dataset == "vendor_invoices"]
    _, rs = run_checks({"vendor_invoices": vi, "vendors": L["vendors"]}, _market_refs(), checks)
    rid = f"{row['invoice_no']}/UPLOAD"
    r = rs["vendor_invoices"].set_index("id").loc[rid]
    by_id = {c.id: c for c in checks}
    failed = [{"id": f, "severity": by_id[f].severity, "dimension": by_id[f].dimension, "rule": by_id[f].rule}
              for f in r.failed_check_ids]
    return {"dq_score": float(r.dq_score), "critical": bool(r.critical), "failed": failed}


def match_preview(ext: dict) -> dict:
    """Run the AP three-way match and payment calendar on extracted fields. The AP engine may not be importable yet."""
    out: dict = {"match": None, "due_date": None, "pay_date": None, "assumptions": []}
    try:
        due = date.fromisoformat(ext["invoice_date"]) + timedelta(days=ext["terms_days"])
        out["due_date"] = due.isoformat()
    except (TypeError, ValueError, KeyError):
        due = None
    try:
        from engine.ap.calendar import payment_date
        from engine.ap.matching import three_way_match
    except ImportError as e:
        out["match"] = {"status": "UNAVAILABLE", "exceptions": [], "payable_amount_usd": None, "error": str(e)}
        return out
    if due:
        out["pay_date"] = payment_date(due).isoformat()
    from engine.data.generator import PO_PRICES
    billed = sum(ln["qty_lb"] for ln in ext["lines"])
    erp = _erp_receipts().get(ext.get("po_no"))
    if erp is None:  # PO not in the ERP: nothing to match receipt against -> HOLD (payable computed on billed lb)
        out["assumptions"].append("PO not found in ERP: no PO or receipt to match, invoice held")
    po_qty, received = erp or (billed, billed)
    vendor_id = _vendor_id(ext.get("vendor"))
    dup = _duplicate_of(ext, vendor_id)
    inv = {"invoice_no": ext.get("invoice_no"), "po_no": ext.get("po_no"), "amount_usd": ext.get("total_usd") or 0.0,
           "lines": ext["lines"], "po_qty_lb": po_qty, "received_qty_lb": received,
           "warehouse_signed": bool(ext.get("warehouse_signed")), "driver_signed": bool(ext.get("driver_signed"))}
    try:
        m = three_way_match(inv, po_prices=PO_PRICES, duplicate_of=dup)
    except (KeyError, TypeError, ValueError) as e:
        out["match"] = {"status": "UNAVAILABLE", "exceptions": [], "payable_amount_usd": None, "error": str(e)}
        return out
    amt = round(float(inv["amount_usd"]), 2)
    if erp is None:
        m["exceptions"].append({"code": "UNKNOWN_PO", "amount_at_risk_usd": amt,
                                "detail": f"{ext.get('po_no') or 'no PO'} not found in the ERP"})
    if ext.get("flags"):
        m["exceptions"].append({"code": "OCR_FLAG", "amount_at_risk_usd": amt, "detail": "; ".join(ext["flags"])})
    try:
        out["dq"] = intake_dq(ext, vendor_id, erp[0] if erp else None, erp[1] if erp else None)
    except Exception as e:  # noqa: BLE001 -- the preview must still return the match
        out["dq"] = {"dq_score": None, "critical": False, "failed": [], "error": f"{type(e).__name__}: {e}"}
    crit = [f["id"] for f in out["dq"]["failed"] if f["severity"] == "critical"]
    if crit:
        m["exceptions"].append({"code": "DATA_QUALITY", "amount_at_risk_usd": amt,
                                "detail": "critical data-quality check(s) failed: " + ", ".join(crit)})
    m["status"] = "EXCEPTION" if m["exceptions"] else "MATCHED"
    out["match"] = m
    return out


@router.post("/upload")
async def upload(request: Request, name: str | None = None):
    body = await request.body()
    if not body:
        raise HTTPException(400, "empty body: POST the image bytes")
    if len(body) > MAX_BYTES:
        raise HTTPException(413, "image larger than 15 MB")
    if not (body[:8] == b"\x89PNG\r\n\x1a\n" or body[:3] == b"\xff\xd8\xff" or body[8:12] == b"WEBP"):
        raise HTTPException(415, "expected a PNG, JPEG or WebP image")
    try:
        ext = await run_in_threadpool(extract_invoice, body, name)
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    res = {"extraction": ext, **match_preview(ext)}
    from engine.store import atlas
    doc = {k: v for k, v in ext.items() if k != "raw"}
    await run_in_threadpool(atlas.upsert_vendor_invoice, {**doc, "source": "PAPER", "match": res.get("match")})
    return res


@router.get("/samples")
def samples():
    return [{"name": p.name, "url": f"/api/intake/samples/{p.name}"} for p in sorted(SAMPLES_DIR.glob("invoice_*.png"))]


@router.get("/samples/{name}")
def sample(name: str):
    path = SAMPLES_DIR / name
    if not _SAMPLE.fullmatch(name) or not path.exists():
        raise HTTPException(404, "no such sample")
    return FileResponse(path, media_type="image/png")
