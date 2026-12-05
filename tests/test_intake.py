import json
import os

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import intake_routes
from engine.intake import extract
from engine.intake.render import DEFAULT_INVOICES, SAMPLES_DIR, invoice_html, truth

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
GOOD = {"invoice_no": "X-1", "vendor": "V", "po_no": "PO-1", "invoice_date": "2026-12-05", "terms": "2/10 Net 45",
        "lines": [{"sku": "A", "desc": "a", "qty_lb": 10, "unit_price": 2.5, "amount_usd": 25},
                  {"sku": "B", "desc": "b", "qty_lb": 4, "unit_price": 1.25, "amount_usd": 5}],
        "total_usd": 30.0, "warehouse_signed": False, "driver_signed": True}


def test_terms_days():
    assert extract.terms_days("Net 45") == 45
    assert extract.terms_days("2/10 Net 45") == 45
    assert extract.terms_days("30") == 30
    assert extract.terms_days("COD") is None


def test_validate_clean_and_flags():
    ok = extract.validate(GOOD)
    assert ok["flags"] == [] and ok["confidence"] == 1.0 and ok["terms_days"] == 45 and ok["lines_sum_usd"] == 30.0
    bad = extract.validate({**GOOD, "total_usd": 31.0, "invoice_date": "12/05/2026", "terms": "COD", "po_no": ""})
    joined = " ".join(bad["flags"])
    assert "TOTAL MISMATCH" in joined and "BAD DATE" in joined and "TERMS NOT NUMERIC" in joined and "MISSING PO_NO" in joined
    assert bad["confidence"] < 0.5


def test_validate_line_math():
    v = extract.validate({**GOOD, "lines": [{**GOOD["lines"][0], "amount_usd": 99}, GOOD["lines"][1]]})
    assert any(f.startswith("LINE A") for f in v["flags"]) and v["lines"][0]["amount_usd"] == 25.0


def test_truth_and_html():
    t = truth(DEFAULT_INVOICES[1])
    assert t["terms_days"] == 45 and t["total_usd"] == round(1200 * 2.95 + 600 * 3.40, 2) and t["warehouse_signed"] is False
    html = invoice_html(DEFAULT_INVOICES[1])
    assert "Received by (warehouse)" in html and "T. Nguyen" in html


def _ollama_ok(fields):
    def post(url, **kw):
        assert kw["json"]["think"] is False and kw["json"]["stream"] is False and kw["json"]["messages"][0]["images"]
        return httpx.Response(200, json={"message": {"content": json.dumps(fields)}}, request=httpx.Request("POST", url))
    return post


def _ollama_down(url, **kw):
    raise httpx.ConnectError("refused")


def test_extract_llm_path(monkeypatch):
    monkeypatch.setattr(extract.httpx, "post", _ollama_ok(GOOD))
    r = extract.extract_invoice(PNG)
    assert r["source"] == "llm" and r["total_usd"] == 30.0 and r["flags"] == [] and r["latency_s"] >= 0


def test_extract_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(extract, "SAMPLES_DIR", tmp_path)
    (tmp_path / "invoice_9.png").write_bytes(PNG)
    (tmp_path / "invoice_9.json").write_text(json.dumps({**GOOD, "terms_days": 45}))
    monkeypatch.setattr(extract.httpx, "post", _ollama_down)
    by_hash = extract.extract_invoice(PNG)  # matched by content, no name
    assert by_hash["source"] == "fallback" and by_hash["invoice_no"] == "X-1" and "ConnectError" in by_hash["error"]
    with pytest.raises(RuntimeError):
        extract.extract_invoice(b"\x89PNG other")


def test_routes(monkeypatch):
    monkeypatch.setattr(intake_routes, "extract_invoice", lambda b, n=None: {**extract.validate(GOOD), "source": "llm"})
    app = FastAPI()
    app.include_router(intake_routes.router)
    c = TestClient(app)
    r = c.post("/api/intake/upload", content=PNG, headers={"content-type": "image/png"})
    assert r.status_code == 200
    body = r.json()
    assert body["due_date"] == "2027-01-19"
    if body["match"]["status"] != "UNAVAILABLE":  # AP engine present
        assert body["pay_date"] == "2027-01-19"  # Tuesday run day
        assert body["match"]["status"] == "EXCEPTION"
        assert "NO_WAREHOUSE_SIGNATURE" in [e["code"] for e in body["match"]["exceptions"]]
    assert c.post("/api/intake/upload", content=b"not an image").status_code == 415
    assert c.post("/api/intake/upload", content=b"").status_code == 400
    assert c.get("/api/intake/samples/..%2Fsecret.png").status_code == 404
    names = [s["name"] for s in c.get("/api/intake/samples").json()]
    if names:
        assert c.get(f"/api/intake/samples/{names[0]}").headers["content-type"] == "image/png"


@pytest.mark.skipif(os.getenv("LIVE_LLM") != "1", reason="set LIVE_LLM=1 to call local Ollama")
def test_live_extraction_matches_truth():
    png = SAMPLES_DIR / "invoice_2.png"
    t = json.loads(png.with_suffix(".json").read_text())
    r = extract.extract_invoice(png.read_bytes(), png.name)
    assert r["source"] == "llm"
    for k in ("invoice_no", "po_no", "invoice_date", "terms_days", "total_usd", "warehouse_signed", "driver_signed"):
        assert r[k] == t[k], k


def test_match_uses_erp_receiving():
    """Paper CLV-11620 (PO-45001) was received short in the ERP: intake must agree with the AP book (SHORT_SHIP)."""
    ext = extract.validate({**GOOD, "po_no": "PO-45001", "lines": [{"sku": "LB-RACK-FR", "desc": "Lamb rack",
                                                                   "qty_lb": 500, "unit_price": 16.4, "amount_usd": 8200.0}],
                            "total_usd": 8200.0, "warehouse_signed": True, "driver_signed": True})
    m = intake_routes.match_preview(ext)
    codes = [e["code"] for e in m["match"]["exceptions"]]
    assert codes[0] == "SHORT_SHIP" and "DUPLICATE" not in codes and m["assumptions"] == []
    # the same checklist as the AP book: catch-weight consistency is critical, vendor "V" is not in the master
    failed = {f["id"] for f in m["dq"]["failed"]}
    assert {"AP-K1", "AP-K2", "AP-I1"} <= failed and m["dq"]["critical"] and m["dq"]["dq_score"] == 0.0
    unknown = intake_routes.match_preview({**ext, "po_no": "PO-NOPE"})
    assert unknown["match"]["status"] == "EXCEPTION" and "PO not found in ERP" in unknown["assumptions"][0]
    assert "UNKNOWN_PO" in [e["code"] for e in unknown["match"]["exceptions"]]


def test_intake_catches_duplicate_price_and_ocr_flags():
    """A paper copy of an ERP invoice, billed over the PO price, with an OCR flag: all held."""
    L = intake_routes._ledger()
    vi = L["vendor_invoices"]
    gc = vi[(vi.invoice_no == "GCPC-16946") & (vi.source == "PAPER")].iloc[0]
    vendor = L["vendors"].set_index("vendor_id").name[gc.vendor_id]
    ext = {**GOOD, "invoice_no": "GCPC-16946", "vendor": vendor, "po_no": gc.po_no,
           "lines": [{**ln, "unit_price": ln["unit_price"] * 1.10} for ln in gc.lines],
           "total_usd": float(gc.amount_usd), "warehouse_signed": True, "driver_signed": True,
           "flags": ["TOTAL MISMATCH: LINES 1 vs TOTAL 2"]}
    codes = [e["code"] for e in intake_routes.match_preview(ext)["match"]["exceptions"]]
    assert {"DUPLICATE", "PRICE_VARIANCE", "OCR_FLAG", "DATA_QUALITY"} <= set(codes)


def test_rereading_own_paper_invoice_is_not_a_duplicate():
    """The bundled samples are the AP book's own paper records: intake upserts them, so no DUPLICATE (an ERP copy still is)."""
    L = intake_routes._ledger()
    vi = L["vendor_invoices"]
    pg = vi[vi.invoice_no == "PGB-20076"].iloc[0]
    assert pg.source == "PAPER"
    ext = extract.validate({**GOOD, "invoice_no": pg.invoice_no, "vendor": L["vendors"].set_index("vendor_id").name[pg.vendor_id],
           "po_no": pg.po_no, "invoice_date": str(pg.invoice_date.date()),
           "lines": list(pg.lines), "total_usd": float(pg.amount_usd), "warehouse_signed": True, "driver_signed": True})
    m = intake_routes.match_preview(ext)
    assert m["match"]["status"] == "MATCHED", m["match"]["exceptions"]
    assert not m["dq"]["critical"], m["dq"]["failed"]
