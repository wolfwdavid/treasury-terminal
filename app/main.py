"""Treasury Terminal HTTP API. Run: uv run uvicorn app.main:app --port 8000"""
from __future__ import annotations

import asyncio
import json
import threading
import uuid
from contextlib import asynccontextmanager

from fastapi import Body, Depends, FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from agent import audit, llm, loop, proposals, tools
from agent.audit import ROOT
from app import auth, counter_routes, intake_routes
from engine.store import atlas

_subscribers: set[asyncio.Queue] = set()
_LOOP: dict = {}


@asynccontextmanager
async def lifespan(_app):
    _LOOP["loop"] = asyncio.get_running_loop()
    auth.warn_at_startup()
    tools.load_snapshot()  # out/snapshot.json, else the test fixture
    if llm.provider() == "ollama":  # pre-load the model so the first demo call is not cold
        threading.Thread(target=llm.warm, daemon=True).start()
    yield


app = FastAPI(title="Treasury Terminal", lifespan=lifespan)
app.include_router(intake_routes.router)
app.include_router(counter_routes.router)


def publish(event: str, data) -> None:
    msg = {"event": event, "data": json.dumps(data, default=str)}
    # sync endpoints (approve/reject) call this from a worker thread; asyncio.Queue is not thread-safe
    for q in list(_subscribers):
        _LOOP["loop"].call_soon_threadsafe(q.put_nowait, msg)


@app.get("/api/health")
def health():
    prov = llm.provider()
    return {"ok": True, "provider": prov, "model": llm.model(), "mode": llm.mode(),
            "ollama_reachable": llm.ollama_reachable() if prov == "ollama" else None,
            "snapshot": tools._CTX.get("snapshot_source"), "killed": proposals.STATE["killed"],
            "atlas": atlas.db() is not None}


@app.get("/api/atlas/status")
def atlas_status():
    return atlas.status()


@app.get("/api/atlas/aging")
def atlas_aging():
    return {"buckets": atlas.ar_aging()}


@app.get("/api/atlas/payment-runs")
def atlas_runs():
    return {"runs": atlas.payment_run_totals()}


@app.get("/api/atlas/verify")
def atlas_verify():
    rows = audit.read()
    return atlas.verify_audit_chain(rows[0]["hash"]) if rows else {"ok": True, "n": 0}


@app.get("/api/snapshot")
def snapshot():
    return tools.snapshot()


@app.post("/api/recompute", dependencies=[Depends(auth.admin)])
async def recompute():
    try:
        from engine.pipeline import run_all
    except ImportError as e:
        raise HTTPException(501, f"pipeline not available: {e}")
    await run_in_threadpool(run_all)
    snap = tools.load_snapshot()
    publish("snapshot", snap)
    return {"ok": True, "asof": snap.get("asof"), "generated_at": snap.get("generated_at")}


@app.get("/api/stream")
async def stream(once: int = 0):
    q: asyncio.Queue = asyncio.Queue()

    async def gen():
        yield {"event": "snapshot", "data": json.dumps(tools.snapshot(), default=str)}
        if once:
            return
        _subscribers.add(q)
        try:
            while True:
                try:
                    yield await asyncio.wait_for(q.get(), timeout=60)
                except asyncio.TimeoutError:  # market tick from cache every 60s
                    yield {"event": "tick", "data": json.dumps(tools.snapshot()["market"], default=str)}
        finally:
            _subscribers.discard(q)

    return EventSourceResponse(gen())


@app.post("/api/agent")
async def agent(body: dict = Body(...)):
    message = (body.get("message") or "").strip()
    if not message:
        raise HTTPException(400, "message is required")
    run_id = body.get("run_id") or uuid.uuid4().hex[:8]
    lang = "zh" if body.get("lang") == "zh" else "en"
    gen = loop.run(message, run_id, lang)
    steps, final = [], None
    while (step := await run_in_threadpool(next, gen, None)) is not None:
        steps.append(step)
        publish("agent_step", step)
        if step.get("final"):
            final = step
    store = proposals.load()
    for pid in (final or {}).get("proposal_ids", []):
        publish("proposal", store[pid])
    publish("audit", {"verified": audit.verify()[0], "n": len(audit.read())})
    return {"run_id": run_id, "answer": (final or {}).get("answer"),
            "proposal_ids": (final or {}).get("proposal_ids", []), "steps": steps}


@app.get("/api/proposals")
def list_proposals():
    return sorted(proposals.load().values(), key=lambda p: p["created_at"], reverse=True)


def _decide(fn, pid: str, body: dict, who: str | None):
    named = (body or {}).get("approver", "")
    if who is not None and named and named != who:  # the token decides who approves, not the body
        raise HTTPException(403, f"this token belongs to {who}, not {named}")
    try:
        p = fn(pid, named, "demo-unauthenticated") if who is None else fn(pid, who, "token")
    except proposals.ApprovalError as e:
        raise HTTPException(e.code, str(e))
    publish("proposal", p)
    return p


@app.post("/api/proposals/{pid}/approve")
def approve(pid: str, body: dict = Body(default={}), who: str | None = Depends(auth.approver)):
    return _decide(proposals.approve, pid, body, who)


@app.post("/api/proposals/{pid}/reject")
def reject(pid: str, body: dict = Body(default={}), who: str | None = Depends(auth.approver)):
    return _decide(proposals.reject, pid, body, who)


@app.get("/api/audit")
def audit_log(limit: int = 200):
    return audit.read()[-limit:]


@app.get("/api/audit/verify")
def audit_verify():
    ok, bad = audit.verify()
    return {"ok": ok, "first_bad_seq": bad, "n": len(audit.read())}


@app.get("/api/policy")
def policy():
    return tools.policy()


@app.post("/api/kill", dependencies=[Depends(auth.admin)])
def kill():
    proposals.kill()
    publish("kill", {"killed": True})
    return {"killed": True}


@app.post("/api/reset", dependencies=[Depends(auth.admin)])
def reset():
    out = proposals.reset()
    publish("reset", out)
    publish("audit", {"verified": audit.verify()[0], "n": len(audit.read())})
    return out


app.mount("/", StaticFiles(directory=ROOT / "web", html=True, check_dir=False), name="web")
