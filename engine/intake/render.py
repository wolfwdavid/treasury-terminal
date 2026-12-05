"""Render paper-looking meat-vendor invoices to PNG with headless Chrome/Edge (no Pillow).

Run: uv run python -m engine.intake.render   -> data/samples/invoice_N.png + invoice_N.json (ground truth sidecar)
"""
from __future__ import annotations

import html
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SAMPLES_DIR = ROOT / "data" / "samples"
SOURCE_JSON = SAMPLES_DIR / "paper_invoices.json"
BUYER = "Prime Cut Provisions - Central Warehouse"

# Used only when the data engineer's paper_invoices.json is absent.
DEFAULT_INVOICES = [
    {"invoice_no": "HR-20418", "vendor": {"name": "Heartland Ridge Beef Co.", "address": "1400 Stockyard Rd, Omaha, NE 68107"},
     "po_no": "PO-55021", "invoice_date": "2026-12-05", "terms": "Net 45",
     "lines": [{"sku": "BF-RIB-112", "desc": "Beef ribeye, boneless, choice", "qty_lb": 420, "unit_price": 11.85},
               {"sku": "BF-GRD-80", "desc": "Ground beef 80/20, 10 lb chubs", "qty_lb": 900, "unit_price": 4.10},
               {"sku": "BF-BRS-120", "desc": "Brisket, whole packer", "qty_lb": 360, "unit_price": 5.65}],
     "warehouse_signed": True, "driver_signed": True, "warehouse_signer": "M. Alvarez", "driver_signer": "D. Kowalski"},
    {"invoice_no": "GV-7731", "vendor": {"name": "Golden Valley Poultry", "address": "88 Hatchery Ln, Gainesville, GA 30501"},
     "po_no": "PO-55034", "invoice_date": "2026-12-03", "terms": "2/10 Net 45",
     "lines": [{"sku": "CK-BRST-BL", "desc": "Chicken breast, boneless skinless", "qty_lb": 1200, "unit_price": 2.95},
               {"sku": "CK-WING-J", "desc": "Chicken wings, jumbo", "qty_lb": 600, "unit_price": 3.40}],
     "warehouse_signed": False, "driver_signed": True, "warehouse_signer": "", "driver_signer": "T. Nguyen"},
    {"invoice_no": "SP-1093", "vendor": {"name": "Smokehouse Pork Partners", "address": "52 Mill Creek Dr, Ames, IA 50010"},
     "po_no": "PO-55040", "invoice_date": "2026-11-28", "terms": "Net 30",
     "lines": [{"sku": "PK-BUTT-BI", "desc": "Pork butt, bone-in", "qty_lb": 800, "unit_price": 2.25},
               {"sku": "PK-BLY-SK", "desc": "Pork belly, skin-on", "qty_lb": 300, "unit_price": 4.80},
               {"sku": "PK-LOIN-BL", "desc": "Pork loin, boneless", "qty_lb": 450, "unit_price": 3.15}],
     "warehouse_signed": True, "driver_signed": True, "warehouse_signer": "R. Patel", "driver_signer": "J. Brooks"},
]


def line_amount(ln: dict) -> float:
    return round(float(ln["qty_lb"]) * float(ln["unit_price"]), 2)


def invoice_total(inv: dict) -> float:
    return round(float(inv["total"]), 2) if inv.get("total") is not None else round(sum(map(line_amount, inv["lines"])), 2)


def vendor_name(inv: dict) -> str:
    v = inv.get("vendor")
    return v.get("name", "") if isinstance(v, dict) else str(v or inv.get("vendor_name", ""))


def vendor_address(inv: dict) -> str:
    v = inv.get("vendor")
    return v.get("address", "") if isinstance(v, dict) else str(inv.get("vendor_address", ""))


def load_invoices() -> list[dict]:
    if SOURCE_JSON.exists():
        data = json.loads(SOURCE_JSON.read_text(encoding="utf-8"))
        rows = data.get("invoices", data) if isinstance(data, dict) else data
        if rows:
            return rows[:3]
    return DEFAULT_INVOICES


def _signature_svg(name: str, seed: int) -> str:
    # A cursive name plus a looping underline stroke: reads as ink, renders offline.
    k = 7 + seed % 5
    path = f"M4 40 C 30 {10 + k} 50 {58 - k} 80 30 S 130 {8 + k} 150 36 S 200 {50 - k} 236 22"
    return (f'<svg width="240" height="56" viewBox="0 0 240 56"><text x="8" y="30" font-family="Segoe Script, Ink Free, cursive" '
            f'font-size="22" fill="#1d2a6b" transform="rotate(-4 8 30)">{html.escape(name)}</text>'
            f'<path d="{path}" fill="none" stroke="#1d2a6b" stroke-width="1.6" stroke-linecap="round" opacity=".85"/></svg>')


def invoice_html(inv: dict, seed: int = 0) -> str:
    rows = "".join(
        f"<tr><td>{html.escape(str(ln['sku']))}</td><td>{html.escape(str(ln['desc']))}</td>"
        f"<td class=r>{float(ln['qty_lb']):,.0f}</td><td class=r>${float(ln['unit_price']):,.2f}</td>"
        f"<td class=r>${line_amount(ln):,.2f}</td></tr>" for ln in inv["lines"])

    def box(label, signed, name):
        ink = _signature_svg(name, seed) if signed else '<div class="blank"></div>'
        return f'<div class="sig"><div class="lbl">{label}</div>{ink}<div class="line">Signature / Date</div></div>'

    rot = (-1.1, 0.8, -0.5)[seed % 3]
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
body {{ margin:0; background:#5b5650; width:900px; height:1160px; overflow:hidden; }}
.paper {{ position:absolute; left:50px; top:40px; width:800px; height:1070px; padding:48px 52px; box-sizing:border-box;
  background:#f6f1e4; transform:rotate({rot}deg); box-shadow:0 18px 40px rgba(0,0,0,.55);
  font:14px 'Courier New', monospace; color:#222; }}
.paper::before {{ content:""; position:absolute; inset:0; pointer-events:none; opacity:.35; filter:url(#grain); background:#fff; }}
.paper::after {{ content:""; position:absolute; inset:0; pointer-events:none;
  background:linear-gradient(115deg, transparent 55%, rgba(120,90,40,.10) 56%, transparent 64%),
             radial-gradient(ellipse at 85% 90%, rgba(150,110,50,.18), transparent 35%); }}
h1 {{ font:700 26px Georgia, serif; margin:0; letter-spacing:.04em; }}
.hdr {{ display:flex; justify-content:space-between; border-bottom:2px solid #333; padding-bottom:14px; }}
.big {{ font:700 30px Georgia, serif; letter-spacing:.2em; text-align:right; }}
.meta td {{ padding:2px 10px 2px 0; white-space:nowrap; }}
table.items {{ width:100%; border-collapse:collapse; margin-top:22px; }}
table.items th {{ border-top:2px solid #333; border-bottom:1px solid #333; text-align:left; padding:6px 4px; font-size:12px; }}
table.items td {{ border-bottom:1px dashed #999; padding:7px 4px; }}
.r {{ text-align:right; }}
.total {{ text-align:right; font-size:18px; font-weight:700; margin-top:16px; }}
.sigs {{ display:flex; gap:40px; margin-top:60px; }}
.sig {{ flex:1; border:1.5px solid #333; padding:10px 12px; height:120px; position:relative; }}
.lbl {{ font-weight:700; font-size:12px; text-transform:uppercase; }}
.blank {{ height:56px; }}
.line {{ position:absolute; bottom:8px; left:12px; right:12px; border-top:1px solid #555; font-size:10px; padding-top:2px; color:#555; }}
.stamp {{ position:absolute; right:90px; bottom:200px; transform:rotate(-12deg); border:3px solid rgba(180,30,30,.55);
  color:rgba(180,30,30,.6); font:700 20px Georgia, serif; padding:4px 12px; letter-spacing:.15em; }}
</style></head><body>
<svg width="0" height="0"><filter id="grain"><feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="2" seed="{seed + 3}"/>
<feColorMatrix type="saturate" values="0"/></filter></svg>
<div class="paper">
 <div class="hdr"><div><h1>{html.escape(vendor_name(inv))}</h1><div>{html.escape(vendor_address(inv))}</div></div>
  <div class="big">INVOICE</div></div>
 <table class="meta" style="margin-top:16px"><tr><td>Invoice No:</td><td><b>{html.escape(str(inv['invoice_no']))}</b></td>
  <td style="padding-left:60px">Bill To:</td><td>{BUYER}</td></tr>
  <tr><td>Invoice Date:</td><td>{html.escape(str(inv['invoice_date']))}</td><td style="padding-left:60px">PO No:</td><td>{html.escape(str(inv['po_no']))}</td></tr>
  <tr><td>Terms:</td><td>{html.escape(str(inv['terms']))}</td><td></td><td></td></tr></table>
 <div class="stamp">ORIGINAL</div>
 <table class="items"><tr><th>SKU</th><th>Description</th><th class=r>Qty (lb)</th><th class=r>Unit Price</th><th class=r>Amount</th></tr>{rows}</table>
 <div class="total">TOTAL DUE: ${invoice_total(inv):,.2f}</div>
 <div class="sigs">{box('Received by (warehouse)', inv.get('warehouse_signed'), inv.get('warehouse_signer') or 'Received')}
  {box('Delivered by (driver)', inv.get('driver_signed'), inv.get('driver_signer') or 'Driver')}</div>
</div></body></html>"""


def find_browser() -> str | None:
    cands = [os.getenv("CHROME_PATH", ""),
             r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
             r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
             shutil.which("chrome") or "", shutil.which("google-chrome") or "", shutil.which("chromium") or ""]
    return next((c for c in cands if c and Path(c).exists()), None)


def screenshot(page_html: str, out_png: Path, browser: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "invoice.html"
        src.write_text(page_html, encoding="utf-8")
        subprocess.run([browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={tmp}/prof",
                        f"--screenshot={out_png}", "--window-size=900,1160", src.as_uri()],
                       check=True, capture_output=True, timeout=60)


def truth(inv: dict) -> dict:
    """Ground truth in extract_invoice()'s output shape (also the offline fallback)."""
    digits = "".join(ch for ch in str(inv["terms"]).split("Net")[-1] if ch.isdigit())
    return {"invoice_no": inv["invoice_no"], "vendor": vendor_name(inv), "po_no": inv["po_no"],
            "invoice_date": inv["invoice_date"], "terms_days": int(digits) if digits else None, "terms": inv["terms"],
            "lines": [{"sku": ln["sku"], "desc": ln["desc"], "qty_lb": float(ln["qty_lb"]), "unit_price": float(ln["unit_price"]),
                       "amount_usd": line_amount(ln)} for ln in inv["lines"]],
            "total_usd": invoice_total(inv), "warehouse_signed": bool(inv.get("warehouse_signed")),
            "driver_signed": bool(inv.get("driver_signed"))}


def render_all(out_dir: Path = SAMPLES_DIR) -> list[Path]:
    browser = find_browser()
    if not browser:
        raise RuntimeError("no Chrome/Edge found; set CHROME_PATH")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for i, inv in enumerate(load_invoices(), 1):
        png = out_dir / f"invoice_{i}.png"
        screenshot(invoice_html(inv, i), png, browser)
        (out_dir / f"invoice_{i}.json").write_text(json.dumps(truth(inv), indent=2), encoding="utf-8")
        out.append(png)
    return out


if __name__ == "__main__":
    for p in render_all():
        print(p, p.stat().st_size, "bytes")
