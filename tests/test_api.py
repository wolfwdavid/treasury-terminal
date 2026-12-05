import json

import pytest
from fastapi.testclient import TestClient

from agent import proposals, tools
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TT_OUT_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.delenv("LLM_MODE", raising=False)
    proposals.STATE["killed"] = False
    tools._CTX.clear()
    with TestClient(app) as c:
        yield c
    proposals.STATE["killed"] = False


def test_read_routes(client):
    for r in ["/api/health", "/api/snapshot", "/api/proposals", "/api/audit", "/api/audit/verify", "/api/policy"]:
        assert client.get(r).status_code == 200, r
    assert client.get("/api/snapshot").json()["forecast"]["weeks"]
    assert client.get("/api/health").json()["provider"] == "none"
    assert client.get("/api/health").json()["mode"] == "rules"


def test_agent_approve_flow(client):
    r = client.post("/api/agent", json={"message": "invest all idle cash"}).json()
    assert r["run_id"] and "BLOCKED" in r["answer"]
    props = {p["id"]: p for p in client.get("/api/proposals").json()}
    pid = next(i for i in r["proposal_ids"] if props[i]["status"] == "PENDING_APPROVAL")
    assert client.post(f"/api/proposals/{pid}/approve", json={"approver": "agent"}).status_code == 403
    assert client.post(f"/api/proposals/{pid}/approve", json={"approver": "Treasurer"}).json()["status"] == "PENDING_APPROVAL"
    assert client.post(f"/api/proposals/{pid}/approve", json={"approver": "Treasurer"}).status_code == 409
    assert client.post(f"/api/proposals/{pid}/approve", json={"approver": "CFO"}).json()["status"] == "EXECUTED_SIM"
    assert client.get("/api/audit/verify").json()["ok"] is True
    assert client.post("/api/proposals/nope/reject", json={"approver": "CFO"}).status_code == 404


def test_kill_switch(client):
    r = client.post("/api/agent", json={"message": "invest all idle cash"}).json()
    assert client.post("/api/kill").status_code == 200
    pid = r["proposal_ids"][-1]
    assert client.post(f"/api/proposals/{pid}/approve", json={"approver": "CFO"}).status_code == 423


def test_reset_clears_demo_state(client, tmp_path):
    r = client.post("/api/agent", json={"message": "invest all idle cash"}).json()
    tools.propose_tbill_ladder(amount=150_000, tenors=["4w"])  # auto-executes -> sim ledger row
    client.post("/api/kill")
    assert (tmp_path / "sim_ledger.jsonl").exists() and r["proposal_ids"]
    out = client.post("/api/reset").json()
    assert out["ok"] and (tmp_path / out["archived_audit"]).exists()
    assert client.get("/api/proposals").json() == [] and client.get("/api/health").json()["killed"] is False
    assert not (tmp_path / "sim_ledger.jsonl").exists() and not (tmp_path / "proposals.json").exists()
    assert client.get("/api/audit/verify").json() == {"ok": True, "first_bad_seq": None, "n": 1}
    assert client.post("/api/agent", json={"message": "invest all idle cash"}).json()["proposal_ids"]


def test_recompute_route(client):
    assert client.post("/api/recompute").status_code in (200, 501)


def test_stream_emits_snapshot(client):
    with client.stream("GET", "/api/stream?once=1", timeout=2) as r:
        body = "".join(r.iter_text())
    assert "event: snapshot" in body
    data = next(l[6:] for l in body.splitlines() if l.startswith("data: "))
    assert json.loads(data)["asof"]


@pytest.mark.skipif(not (tools.ROOT / "web" / "index.html").exists(), reason="web/index.html not built yet")
def test_root_serves_index(client):
    assert client.get("/").status_code == 200


def test_intake_router_mounted(client):
    assert client.get("/api/intake/samples").status_code == 200
