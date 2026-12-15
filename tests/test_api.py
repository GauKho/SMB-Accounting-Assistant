"""api.py (Phase 5a Task 3): FastAPI over a real AgentSession (real invoice/ledger MCP), scripted brain, fake QA."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agent.qa import QAResult
from agent.session import QUOTA_MESSAGE
from api import create_app
from tests.fake_brain import FakeBrain
from tests.test_chat import FIX, GHI, HOI, FakeQA, s  # noqa: F401  (fixture s)

XML = (FIX / "total_mismatch.xml").read_bytes()


class Quota(Exception):
    status_code = 429


@pytest.fixture
def make_client(s):
    clients = []

    def make(brain, qa=None):
        c = TestClient(create_app(s, servers=["invoice", "ledger"], brain=brain, qa=qa or FakeQA()))
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def test_health(make_client):
    assert make_client(FakeBrain([])).get("/health").json() == {"ok": True, "demo": False}


def test_question_turn(make_client):
    r = make_client(FakeBrain([HOI])).post("/turn", data={"text": "tháng này chi bao nhiêu?"}).json()
    assert "33.000.000" in r["reply"] and r["tools_used"] == ["query_summary"] and r["pending"] is None


def test_upload_review_approve_then_entries(make_client):
    client = make_client(FakeBrain([GHI]))
    r = client.post("/turn", data={"text": "ghi hóa đơn này"}, files={"file": ("hd.xml", XML)}).json()
    assert r["pending"]["type"] == "review"
    done = client.post("/resume", json={"thread_id": r["thread_id"], "answer": {"action": "approve"}}).json()
    assert done["outcome"] == "written"
    again = client.post("/resume", json={"thread_id": r["thread_id"], "answer": {"action": "approve"}})
    assert again.status_code == 409
    assert client.get("/entries").json()["total"] == 1


def test_bad_money_edit_keeps_turn_pending(make_client):
    client = make_client(FakeBrain([GHI]))
    r = client.post("/turn", data={"text": "ghi"}, files={"file": ("hd.xml", XML)}).json()
    bad = client.post("/resume", json={"thread_id": r["thread_id"],
                                       "answer": {"action": "edit", "fields": {"total_amount": "abc"}}})
    assert bad.status_code == 400 and "số tiền" in bad.json()["detail"]
    ok = client.post("/resume", json={"thread_id": r["thread_id"], "answer": {"action": "reject"}})
    assert ok.status_code == 200


def test_bad_upload(make_client):
    client = make_client(FakeBrain([]))
    assert client.post("/turn", data={"text": "ghi"}, files={"file": ("x.exe", b"MZ")}).status_code == 400


def test_unknown_thread(make_client):
    client = make_client(FakeBrain([]))
    assert client.post("/resume", json={"thread_id": "nope", "answer": {"action": "approve"}}).status_code == 404


def test_failed_turn_does_not_break_next(make_client):
    client = make_client(FakeBrain([HOI, HOI]), FakeQA(RuntimeError("boom"), QAResult(reply="ok")))
    first = client.post("/turn", data={"text": "a?"})
    assert first.status_code == 500 and "RuntimeError" in first.json()["detail"]
    assert client.post("/turn", data={"text": "b?"}).status_code == 200


def test_quota_is_503(make_client):
    r = make_client(FakeBrain([HOI]), FakeQA(Quota())).post("/turn", data={"text": "a?"})
    assert r.status_code == 503 and r.json()["detail"] == QUOTA_MESSAGE


def test_categories(make_client):
    assert "van_chuyen" in make_client(FakeBrain([])).get("/categories").json()["categories"]
