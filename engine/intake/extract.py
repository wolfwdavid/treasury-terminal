"""Paper invoice -> structured fields with a local vision model (Ollama, default gemma4:e4b).

extract_invoice(image_bytes, name=None) -> {invoice_no, vendor, po_no, invoice_date, terms, terms_days, lines[],
  total_usd, warehouse_signed, driver_signed, confidence, flags[], latency_s, model, source, raw}
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from datetime import date

import httpx

from engine.intake.render import SAMPLES_DIR

KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")
TOLERANCE_USD = 0.05

_LINE = {"type": "object", "properties": {"sku": {"type": "string"}, "desc": {"type": "string"},
                                          "qty_lb": {"type": "number"}, "unit_price": {"type": "number"},
                                          "amount_usd": {"type": "number"}},
         "required": ["sku", "desc", "qty_lb", "unit_price", "amount_usd"]}
SCHEMA = {"type": "object", "properties": {
    "invoice_no": {"type": "string"}, "vendor": {"type": "string"}, "po_no": {"type": "string"},
    "invoice_date": {"type": "string"}, "terms": {"type": "string"},
    "lines": {"type": "array", "items": _LINE}, "total_usd": {"type": "number"},
    "warehouse_signed": {"type": "boolean"}, "driver_signed": {"type": "boolean"}},
    "required": ["invoice_no", "vendor", "po_no", "invoice_date", "terms", "lines", "total_usd",
                 "warehouse_signed", "driver_signed"]}

PROMPT = ("This is a photo of a paper meat-vendor invoice. Extract the fields exactly as printed. "
          "invoice_date as YYYY-MM-DD. terms exactly as printed (e.g. 'Net 45' or '2/10 Net 45'). "
          "One entry in lines per table row; numbers without $ or commas. total_usd = the printed TOTAL DUE. "
          "warehouse_signed / driver_signed: true only if that signature box contains handwriting, false if the box is empty.")


def model() -> str:
    return os.getenv("LLM_MODEL", "gemma4:e4b")


def ollama_url() -> str:
    return os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")


def terms_days(terms) -> int | None:
    """'Net 45' -> 45, '2/10 Net 45' -> 45 (net days drive the payment date; the discount window is separate)."""
    m = re.search(r"net\s*(\d+)", str(terms or ""), re.I) or re.fullmatch(r"\s*(\d+)\s*", str(terms or ""))
    return int(m.group(1)) if m else None


def validate(fields: dict) -> dict:
    """Recompute line amounts, check sum(lines) vs total, date and terms. Adds flags + confidence."""
    out = dict(fields)
    flags = []
    lines = []
    for ln in fields.get("lines") or []:
        try:
            qty, price = float(ln.get("qty_lb")), float(ln.get("unit_price"))
        except (TypeError, ValueError):
            flags.append(f"UNREADABLE LINE {ln.get('sku', '?')}")
            continue
        amt = round(qty * price, 2)
        if ln.get("amount_usd") is not None and abs(float(ln["amount_usd"]) - amt) > TOLERANCE_USD:
            flags.append(f"LINE {ln.get('sku', '?')}: QTY x PRICE {amt:,.2f} != PRINTED {float(ln['amount_usd']):,.2f}")
        lines.append({**ln, "qty_lb": qty, "unit_price": price, "amount_usd": amt})
    out["lines"] = lines
    out["lines_sum_usd"] = round(sum(ln["amount_usd"] for ln in lines), 2)
    total = fields.get("total_usd")
    out["total_usd"] = float(total) if total is not None else None
    if out["total_usd"] is None or abs(out["lines_sum_usd"] - out["total_usd"]) > TOLERANCE_USD:
        flags.append(f"TOTAL MISMATCH: LINES {out['lines_sum_usd']:,.2f} vs TOTAL {out['total_usd'] or 0:,.2f}")
    try:
        out["invoice_date"] = date.fromisoformat(str(fields.get("invoice_date"))).isoformat()
    except ValueError:
        flags.append(f"BAD DATE: {fields.get('invoice_date')!r}")
    out["terms_days"] = fields.get("terms_days") if isinstance(fields.get("terms_days"), int) else terms_days(fields.get("terms"))
    if out["terms_days"] is None:
        flags.append(f"TERMS NOT NUMERIC: {fields.get('terms')!r}")
    for k in ("invoice_no", "vendor", "po_no"):
        if not str(fields.get(k) or "").strip():
            flags.append(f"MISSING {k.upper()}")
    out["flags"] = flags
    # shortcut: confidence = share of checks passed (6), not model logprobs; upgrade if the model exposes them
    out["confidence"] = round(max(0.0, 1 - len(flags) / 6), 2)
    return out


def _fallback(image_bytes: bytes, name: str | None, reason: str) -> dict:
    """Ground-truth sidecar for a bundled sample, so the demo never dead-ends when Ollama is down."""
    digest = hashlib.sha256(image_bytes).hexdigest()
    cands = [SAMPLES_DIR / f"{name.rsplit('.', 1)[0]}.json"] if name else []
    cands += [p.with_suffix(".json") for p in sorted(SAMPLES_DIR.glob("invoice_*.png"))
              if hashlib.sha256(p.read_bytes()).hexdigest() == digest]
    for c in cands:
        if c.exists():
            res = validate(json.loads(c.read_text(encoding="utf-8")))
            return {**res, "source": "fallback", "model": None, "latency_s": 0.0, "raw": None, "error": reason}
    raise RuntimeError(f"extraction unavailable ({reason}) and image is not a bundled sample")


def extract_invoice(image_bytes: bytes, name: str | None = None, model_name: str | None = None) -> dict:
    m = model_name or model()
    t0 = time.perf_counter()
    try:
        r = httpx.post(ollama_url() + "/api/chat", timeout=180, json={
            "model": m, "stream": False, "think": False, "format": SCHEMA, "keep_alive": KEEP_ALIVE,
            "options": {"temperature": 0},
            "messages": [{"role": "user", "content": PROMPT, "images": [base64.b64encode(image_bytes).decode()]}]})
        r.raise_for_status()
        raw = r.json()["message"]["content"]
        fields = json.loads(raw)
    except (httpx.HTTPError, KeyError, ValueError) as e:
        return _fallback(image_bytes, name, f"{type(e).__name__}: {e}")
    res = validate(fields)
    return {**res, "source": "llm", "model": m, "latency_s": round(time.perf_counter() - t0, 2), "raw": raw}
