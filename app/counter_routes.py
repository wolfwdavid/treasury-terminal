"""Chinatown counter assistant API (synthetic demo shop). Mount with: app.include_router(counter_routes.router)"""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException
from fastapi.concurrency import run_in_threadpool

from engine.counter import ask as counter_ask
from engine.counter import events, money

router = APIRouter(prefix="/api/counter")


def _state() -> dict:
    st = events.load()
    t = money.totals(st)
    times = sorted(e["observed_at"] for e in st["events"])
    return {**st, "totals": t, "coverage": {"from": times[0] if times else None, "to": times[-1] if times else None,
                                            "gaps": [{"event_id": i, "reason": "unclear handoff, not reviewed"}
                                                     for i in t["unresolved_ids"]]}}


def _guard(fn, *a):
    try:
        return fn(*a)
    except KeyError as e:
        raise HTTPException(404, f"no event {e}")
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/state")
def state():
    return _state()


@router.post("/reset")
def reset():
    events.reset()
    return _state()


@router.post("/events")
def add_event(body: dict = Body(...)):
    ev, dup = _guard(events.add_event, body)
    return {"event": ev, "duplicate": dup, "state": _state()}


@router.post("/events/{eid}/review")
def review(eid: str, body: dict = Body(...)):
    ev = _guard(events.review, eid, body.get("state"), body.get("amount"))
    return {"event": ev, "state": _state()}


@router.post("/events/{eid}/correct")
def correct(eid: str, body: dict = Body(...)):
    if "amount" not in body:
        raise HTTPException(400, "amount is required")
    ev = _guard(events.correct, eid, body["amount"])
    return {"event": ev, "state": _state()}


@router.post("/opening_cash")
def opening_cash(body: dict = Body(...)):
    if "amount" not in body:
        raise HTTPException(400, "amount is required (number, or null if unknown)")
    _guard(events.set_opening_cash, body["amount"])
    return _state()


@router.post("/ask")
async def ask(body: dict = Body(...)):
    q = (body.get("question") or "").strip()
    if not q:
        raise HTTPException(400, "question is required")
    return await run_in_threadpool(counter_ask.ask, events.load(), q, body.get("lang") or "en")
