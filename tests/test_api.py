import json

import pytest
from fastapi.testclient import TestClient

from agent import proposals, tools
from app.main import app

TREASURER = {"Authorization": "Bearer test-treasurer"}
CFO = {"Authorization": "Bearer test-cfo"}
ADMIN = {"Authorization": "Bearer test-admin"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TT_OUT_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.delenv("LLM_MODE", raising=False)
    monkeypatch.delenv("TT_DEMO_INSECURE_NO_AUTH", raising=False)
    monkeypatch.setenv("TT_APPROVER_TOKENS", "Treasurer:test-treasurer, CFO:test-cfo")
    monkeypatch.setenv("TT_ADMIN_TOKEN", "test-admin")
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
    url = f"/api/proposals/{pid}/approve"
    assert client.post(url, json={"approver": "Treasurer"}).status_code == 401            # no token
    assert client.post(url, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post(url, json={"approver": "CFO"}, headers=TREASURER).status_code == 403  # body cannot pick the name
    assert all(p["approvals"] == [] for p in client.get("/api/proposals").json())
    assert client.post(url, headers=TREASURER).json()["approvals"][0]["approver"] == "Treasurer"
    assert client.post(url, headers=TREASURER).status_code == 409                           # same credential twice
    assert client.post(url, json={"approver": "CFO"}, headers=CFO).json()["status"] == "EXECUTED_SIM"
    assert client.get("/api/audit/verify").json()["ok"] is True
    approvals = [a for a in client.get("/api/audit").json() if a["type"] == "approval"]
    assert [(a["actor"], a["payload"]["auth"]) for a in approvals] == [("Treasurer", "token"), ("CFO", "token")]
    assert client.post("/api/proposals/nope/reject", headers=CFO).status_code == 404
    assert client.post("/api/proposals/nope/reject").status_code == 401


def _pending(client):
    r = client.post("/api/agent", json={"message": "invest all idle cash"}).json()
    props = {p["id"]: p for p in client.get("/api/proposals").json()}
    return next(i for i in r["proposal_ids"] if props[i]["status"] == "PENDING_APPROVAL")


@pytest.mark.parametrize("tokens", [None, "", "Treasurer:", "Treasurer:same,CFO:same"])
def test_approval_fails_closed_without_config(client, monkeypatch, tokens):
    if tokens is None:
        monkeypatch.delenv("TT_APPROVER_TOKENS")
    else:
        monkeypatch.setenv("TT_APPROVER_TOKENS", tokens)
    url = f"/api/proposals/{_pending(client)}/approve"
    for headers in ({}, TREASURER, {"Authorization": "Bearer "}, {"Authorization": "Bearer same"}):
        assert client.post(url, json={"approver": "Treasurer"}, headers=headers).status_code == 503
    assert all(p["approvals"] == [] for p in client.get("/api/proposals").json())


@pytest.mark.parametrize("route", ["/api/kill", "/api/reset", "/api/recompute"])
def test_admin_routes_need_admin_token(client, monkeypatch, route):
    for headers in ({}, TREASURER, {"Authorization": "Bearer "}, {"Authorization": "test-admin"}):
        assert client.post(route, headers=headers).status_code == 401, headers
    monkeypatch.delenv("TT_ADMIN_TOKEN")
    for headers in ({}, ADMIN, {"Authorization": "Bearer "}):
        assert client.post(route, headers=headers).status_code == 503, headers
    assert client.get("/api/health").json()["killed"] is False
    assert client.post(f"/api/proposals/{_pending(client)}/approve", headers=ADMIN).status_code == 401  # admin is no approver


def test_demo_flag_is_explicit_and_logged(client, monkeypatch, caplog):
    pid = _pending(client)
    monkeypatch.setenv("TT_DEMO_INSECURE_NO_AUTH", "true")  # only the exact value "1" turns auth off
    assert client.post(f"/api/proposals/{pid}/approve", json={"approver": "Treasurer"}).status_code == 401
    monkeypatch.setenv("TT_DEMO_INSECURE_NO_AUTH", "1")
    assert client.post(f"/api/proposals/{pid}/approve", json={"approver": "Treasurer"}).status_code == 200
    assert client.get("/api/audit").json()[-1]["payload"]["auth"] == "demo-unauthenticated"
    assert client.post("/api/kill").status_code == 200
    with caplog.at_level("WARNING", logger="auth"), TestClient(app):
        assert "AUTHENTICATION IS OFF" in caplog.text


def test_kill_switch(client):
    r = client.post("/api/agent", json={"message": "invest all idle cash"}).json()
    assert client.post("/api/kill", headers=ADMIN).status_code == 200
    pid = r["proposal_ids"][-1]
    assert client.post(f"/api/proposals/{pid}/approve", headers=CFO).status_code == 423


def test_reset_clears_demo_state(client, tmp_path):
    r = client.post("/api/agent", json={"message": "invest all idle cash"}).json()
    tools.propose_tbill_ladder(amount=150_000, tenors=["4w"])  # auto-executes -> sim ledger row
    client.post("/api/kill", headers=ADMIN)
    assert (tmp_path / "sim_ledger.jsonl").exists() and r["proposal_ids"]
    out = client.post("/api/reset", headers=ADMIN).json()
    assert out["ok"] and (tmp_path / out["archived_audit"]).exists()
    assert client.get("/api/proposals").json() == [] and client.get("/api/health").json()["killed"] is False
    assert not (tmp_path / "sim_ledger.jsonl").exists() and not (tmp_path / "proposals.json").exists()
    assert client.get("/api/audit/verify").json() == {"ok": True, "first_bad_seq": None, "n": 1}
    assert client.post("/api/agent", json={"message": "invest all idle cash"}).json()["proposal_ids"]


def test_recompute_route(client):
    assert client.post("/api/recompute", headers=ADMIN).status_code in (200, 501)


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
