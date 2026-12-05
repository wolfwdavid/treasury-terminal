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
def _erp_receipts() -> dict:
    """{po_no: (po_qty_lb, received_qty_lb)} from the ERP ledger: the PO and warehouse receipt the paper is matched to."""
    from engine.contracts import ASOF, SEED
    from engine.data.generator import generate
    vi = generate(seed=SEED, asof=ASOF)["vendor_invoices"]
    return {r.po_no: (float(r.po_qty_lb), float(r.received_qty_lb)) for r in vi.itertuples()}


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
    billed = sum(ln["qty_lb"] for ln in ext["lines"])
    erp = _erp_receipts().get(ext.get("po_no"))
    if erp is None:  # PO not in the ERP: assume PO and received equal billed lb; signatures still gate payment
        out["assumptions"].append("PO not found in ERP: PO and received qty taken as billed lb")
    po_qty, received = erp or (billed, billed)
    inv = {"invoice_no": ext.get("invoice_no"), "po_no": ext.get("po_no"), "amount_usd": ext.get("total_usd") or 0.0,
           "lines": ext["lines"], "po_qty_lb": po_qty, "received_qty_lb": received,
           "warehouse_signed": bool(ext.get("warehouse_signed")), "driver_signed": bool(ext.get("driver_signed"))}
    try:
        out["match"] = three_way_match(inv)
    except (KeyError, TypeError, ValueError) as e:
        out["match"] = {"status": "UNAVAILABLE", "exceptions": [], "payable_amount_usd": None, "error": str(e)}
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
