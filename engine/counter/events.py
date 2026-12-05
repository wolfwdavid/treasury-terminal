"""Counter event store: out/counter_events.json (TT_OUT_DIR overrides). Missing file -> the fixture."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime
from pathlib import Path

from engine.counter.fixtures import fixture

ROOT = Path(__file__).resolve().parents[2]
TYPES = {"sale", "possible_sale", "price_inquiry", "supplier_order", "reservation", "correction"}
STATES = {"confirmed", "unresolved", "rejected"}
LANGS = {"yue", "cmn", "en", "mixed"}
_LOCK = threading.RLock()


def path() -> Path:
    return Path(os.getenv("TT_OUT_DIR") or ROOT / "out") / "counter_events.json"


def load() -> dict:
    with _LOCK:
        p = path()
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else fixture()


def save(st: dict) -> dict:
    with _LOCK:
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
        return st


def reset() -> dict:
    return save(fixture())


def _num(v, field):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{field} must be a number or null")
    return float(v)


def add_event(ev: dict) -> tuple[dict, bool]:
    """Append; idempotent by dedupe_key. Returns (event, duplicate)."""
    if ev.get("type") not in TYPES:
        raise ValueError(f"type must be one of {sorted(TYPES)}")
    src = ev.get("source") or {"kind": "manual", "ref": "manual", "label": "LIVE"}
    key = ev.get("dedupe_key") or f"{src.get('ref')}|{ev.get('transcript_original', '')}"
    with _LOCK:
        st = load()
        for e in st["events"]:
            if e["dedupe_key"] == key:
                return e, True
        e = {"id": "ev_" + hashlib.sha1(key.encode()).hexdigest()[:10],
             "observed_at": ev.get("observed_at") or datetime.now().isoformat(timespec="seconds"),
             "type": ev["type"], "item": ev.get("item"), "quantity": _num(ev.get("quantity"), "quantity"),
             "unit": ev.get("unit"), "amount": _num(ev.get("amount"), "amount"), "currency": "USD",
             "language": ev.get("language") if ev.get("language") in LANGS else "mixed", "source": src,
             "transcript_original": ev.get("transcript_original", ""), "transcript_en": ev.get("transcript_en", ""),
             "review_state": ev.get("review_state") if ev.get("review_state") in STATES else "unresolved",
             "supplier": ev.get("supplier"), "due_date": ev.get("due_date"), "corrects": ev.get("corrects"),
             "dedupe_key": key}
        st["events"].append(e)
        save(st)
        return e, False


def _find(st, eid):
    for e in st["events"]:
        if e["id"] == eid:
            return e
    raise KeyError(eid)


def correct(eid: str, amount) -> dict:
    """Original event is kept; a dated correction event supersedes its amount."""
    amount = _num(amount, "amount")
    with _LOCK:
        st = load()
        orig = _find(st, eid)
        n = sum(1 for e in st["events"] if e.get("corrects") == eid) + 1
        c = {**orig, "id": f"{eid}_c{n}", "type": "correction", "corrects": eid, "amount": amount,
             "observed_at": datetime.now().isoformat(timespec="seconds"), "review_state": "confirmed",
             "source": {"kind": "manual", "ref": f"correction/{eid}", "label": "LIVE"},
             "transcript_original": "", "transcript_en": f"Owner corrected amount to {amount}",
             "dedupe_key": f"correction/{eid}/{n}"}
        st["events"].append(c)
        save(st)
        return c


def review(eid: str, state: str, amount=None) -> dict:
    if state not in STATES:
        raise ValueError(f"state must be one of {sorted(STATES)}")
    with _LOCK:
        st = load()
        _find(st, eid)["review_state"] = state
        save(st)
        if amount is not None:
            correct(eid, amount)
        return _find(load(), eid)


def set_opening_cash(amount) -> dict:
    with _LOCK:
        st = load()
        st["opening_cash"] = _num(amount, "amount")  # None stays None: unknown, never 0
        return save(st)
