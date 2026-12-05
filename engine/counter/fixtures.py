"""Acceptance-walkthrough fixture: one fictional flower shop. Every value here is SYNTHETIC demo data."""
from __future__ import annotations

from datetime import date, timedelta

SHOP = {"name": "Golden Lotus Flowers (fictional)", "label": "SYNTHETIC DEMO SHOP"}


def next_friday(today: date) -> date:
    return today + timedelta(days=(4 - today.weekday()) % 7 or 7)


def _ev(i, t, item, qty, unit, amount, lang, original, en, state, hhmm, today, supplier=None, due=None):
    return {"id": f"ev_fx{i}", "observed_at": f"{today.isoformat()}T{hhmm}:00", "type": t, "item": item,
            "quantity": qty, "unit": unit, "amount": amount, "currency": "USD", "language": lang,
            "source": {"kind": "staged_clip", "ref": f"staged/clip_{i}", "label": "STAGED"},
            "transcript_original": original, "transcript_en": en, "review_state": state,
            "supplier": supplier, "due_date": due, "corrects": None, "dedupe_key": f"staged/clip_{i}"}


def fixture(today: date | None = None) -> dict:
    today = today or date.today()
    fri = next_friday(today).isoformat()
    return {
        "shop": dict(SHOP),
        "opening_cash": 500.0,
        "events": [
            _ev(1, "sale", "vase", 1, "vase", 20.0, "yue", "呢個花樽二十蚊，收你現金。", "This vase is $20, cash received.",
                "confirmed", "10:05", today),
            _ev(2, "price_inquiry", "orchid pot", 1, "pot", 30.0, "cmn", "这盆兰花多少钱？三十块。", "How much is this orchid? $30.",
                "confirmed", "10:20", today),
            _ev(3, "possible_sale", "flowers", None, None, None, "mixed", "OK 你攞住先… 唔該。", "OK, take it for now... thanks.",
                "unresolved", "11:02", today),
            _ev(4, "supplier_order", "trays", 6, "trays", None, "yue", "喂，星期五送六盤過嚟。", "Hello, deliver six trays on Friday.",
                "unresolved", "11:40", today, supplier="phone supplier (name not recorded)", due=fri),
        ],
        "obligations": [{"id": "ob_rent", "label": "Rent", "amount": 400.0, "due_date": fri}],
    }
