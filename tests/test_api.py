"""Phase 5a Task 3: FastAPI backend over AgentSession (turn, resume, entries, categories)."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent.qa import QAResult
from agent.session import QUOTA_MESSAGE
from tests.fake_brain import FakeBrain
from tests.test_chat import FIX, GHI, HOI, FakeQA, s  # noqa: F401 (fixture s)

XML = (FIX / "total_mismatch.xml").read_bytes()


@pytest.fixture
def make_client(s):
    from api import create_app

    @contextmanager
    def _make(brain=None, qa=None):
        if brain is None:
            brain = FakeBrain([])
        if qa is None:
            qa = FakeQA()
        app = create_app(s, servers=["invoice", "ledger"], brain=brain, qa=qa)
        with TestClient(app) as c:
            yield c

    return _make


def test_health(make_client):
    with make_client() as c:
        assert c.get("/health").json() == {"ok": True, "demo": False}


def test_question_turn(make_client):  # FakeBrain([HOI]), FakeQA default
    with make_client(FakeBrain([HOI]), FakeQA()) as c:
        r = c.post("/turn", data={"text": "tháng này chi bao nhiêu?"}).json()
        assert "33.000.000" in r["reply"] and r["tools_used"] == ["query_summary"] and r["pending"] is None


def test_upload_review_approve_then_entries(make_client):  # FakeBrain([GHI])
    with make_client(FakeBrain([GHI]), FakeQA()) as c:
        r = c.post("/turn", data={"text": "ghi hóa đơn này"}, files={"file": ("hd.xml", XML)}).json()
        assert r["pending"]["type"] == "review"
        done = c.post("/resume", json={"thread_id": r["thread_id"], "answer": {"action": "approve"}}).json()
        assert done["outcome"] == "written"
        again = c.post("/resume", json={"thread_id": r["thread_id"], "answer": {"action": "approve"}})
        assert again.status_code == 409
        assert c.get("/entries").json()["total"] == 1


def test_bad_money_edit_keeps_turn_pending(make_client):  # FakeBrain([GHI])
    with make_client(FakeBrain([GHI]), FakeQA()) as c:
        r = c.post("/turn", data={"text": "ghi"}, files={"file": ("hd.xml", XML)}).json()
        bad = c.post("/resume", json={"thread_id": r["thread_id"],
                                      "answer": {"action": "edit", "fields": {"total_amount": "abc"}}})
        assert bad.status_code == 400 and "số tiền" in bad.json()["detail"]
        ok = c.post("/resume", json={"thread_id": r["thread_id"], "answer": {"action": "reject"}})
        assert ok.status_code == 200


def test_bad_upload(make_client):
    with make_client(FakeBrain([GHI]), FakeQA()) as c:
        assert c.post("/turn", data={"text": "ghi"}, files={"file": ("x.exe", b"MZ")}).status_code == 400


def test_unknown_thread(make_client):
    with make_client() as c:
        assert c.post("/resume", json={"thread_id": "nope", "answer": {"action": "approve"}}).status_code == 404


def test_failed_turn_does_not_break_next(make_client):  # FakeQA(RuntimeError("boom"), QAResult(...)), FakeBrain([HOI, HOI])
    from agent.qa import QAResult

    qa = FakeQA(RuntimeError("boom"), QAResult(reply="Lần hai ổn.", tools_used=[]))
    with make_client(FakeBrain([HOI, HOI]), qa) as c:
        first = c.post("/turn", data={"text": "a?"})
        assert first.status_code == 500 and "RuntimeError" in first.json()["detail"]
        assert c.post("/turn", data={"text": "b?"}).status_code == 200


def test_quota_is_503(make_client):  # FakeQA(exc with status_code=429)
    class RateLimitError(Exception):
        status_code = 429

    with make_client(FakeBrain([HOI]), FakeQA(RateLimitError("Free usage limit reached"))) as c:
        r = c.post("/turn", data={"text": "a?"})
        assert r.status_code == 503 and r.json()["detail"] == QUOTA_MESSAGE


def test_unusable_model_reply_is_503_with_message(make_client):
    from agent.brain import ModelReplyError
    from agent.session import MODEL_REPLY_MESSAGE

    with make_client(FakeBrain([ModelReplyError("parse_intent"), HOI])) as c:
        r = c.post("/turn", data={"text": "a?"})
        assert r.status_code == 503 and r.json()["detail"] == MODEL_REPLY_MESSAGE
        assert c.post("/turn", data={"text": "b?"}).status_code == 200


def test_categories(make_client):
    with make_client() as c:
        assert "van_chuyen" in c.get("/categories").json()["categories"]


def test_browser_cross_site_post_is_refused(make_client):
    """A web page in the browser could POST a form to 127.0.0.1; demo_ui calls from Python (no Origin header)."""
    with make_client(FakeBrain([HOI]), FakeQA()) as c:
        r = c.post("/turn", data={"text": "a?"}, headers={"Origin": "http://evil.example"})
        assert r.status_code == 403
        r = c.post("/resume", json={"thread_id": "x", "answer": {}}, headers={"Origin": "http://evil.example"})
        assert r.status_code == 403


def test_entries_do_not_wait_for_a_running_turn(make_client):
    """The ledger tab reads the ledger file read-only, so it answers while a turn holds the session lock."""
    import threading

    with make_client(FakeBrain([GHI]), FakeQA()) as c:
        r = c.post("/turn", data={"text": "ghi"}, files={"file": ("hd.xml", XML)}).json()
        c.post("/resume", json={"thread_id": r["thread_id"], "answer": {"action": "approve"}})
        lock = c.app.state.lock
        c.portal.call(lock.acquire)  # a turn is running
        try:
            out = {}
            t = threading.Thread(target=lambda: out.update(r=c.get("/entries?limit=5")))
            t.start()
            t.join(10)
            assert "r" in out, "/entries waited for the turn lock"
            body = out["r"].json()
            assert out["r"].status_code == 200 and body["total"] == 1 and body["entries"][0]["id"] == 1
        finally:
            c.portal.call(lock.release)
            t.join(10)


def test_daily_turn_cap(make_client, s):  # FakeBrain([HOI, HOI]), FakeQA with two answers
    from agent.qa import QAResult

    s.demo_max_turns_per_day = 2
    with make_client(FakeBrain([HOI, HOI]), FakeQA(*[QAResult(reply="ok", tools_used=[])] * 2)) as c:
        assert [c.post("/turn", data={"text": "a?"}).status_code for _ in range(3)] == [200, 200, 429]
        assert "hết 2 lượt" in c.post("/turn", data={"text": "a?"}).json()["detail"]


def test_follow_up_is_rewritten_from_the_same_chat_only(make_client):
    """Chat memory: the 2nd turn of a chat sees the 1st; a new chat sees nothing and skips the rewrite."""
    brain = FakeBrain([HOI, HOI, HOI], rewrites=["Tháng 6 chi bao nhiêu?"])
    qa = FakeQA(*[QAResult(reply=f"Đáp {i}.", tools_used=["query_summary"]) for i in range(3)])
    with make_client(brain, qa) as c:
        first = c.post("/turn", data={"text": "Tháng 5 chi bao nhiêu?"}).json()
        conv = first["conversation_id"]
        second = c.post("/turn", data={"text": "còn tháng 6?", "conversation_id": conv}).json()
        other = c.post("/turn", data={"text": "còn tháng 7?"}).json()
    assert brain.condense_calls == [{"history": [{"q": "Tháng 5 chi bao nhiêu?", "a": "Đáp 0."}], "text": "còn tháng 6?"}]
    assert qa.questions == ["Tháng 5 chi bao nhiêu?", "Tháng 6 chi bao nhiêu?", "còn tháng 7?"]
    assert second["conversation_id"] == conv and second["understood"] == "Tháng 6 chi bao nhiêu?"
    assert other["conversation_id"] != conv and other["understood"] is None


def test_memory_keeps_last_three_finished_turns_not_pending_ones(make_client):
    brain = FakeBrain([HOI] * 4 + [GHI], rewrites=["q1", "q2", "q3"])
    qa = FakeQA(*[QAResult(reply=f"a{i}", tools_used=[]) for i in range(4)])
    with make_client(brain, qa) as c:
        conv = c.post("/turn", data={"text": "q0"}).json()["conversation_id"]
        for i in range(1, 4):
            c.post("/turn", data={"text": f"x{i}", "conversation_id": conv})
        pending = c.post("/turn", data={"text": "ghi hóa đơn này", "conversation_id": conv},
                         files={"file": ("a.xml", XML)}).json()
        session = c.app.state.session
        turns = c.portal.call(session.recent_turns, conv)
    assert pending["pending"] is not None and len(brain.condense_calls) == 3  # a file turn is not rewritten
    assert [t["q"] for t in turns] == ["q1", "q2", "q3"]  # q0 dropped; the waiting invoice not stored


def test_bad_conversation_id_is_400(make_client):
    with make_client(FakeBrain([HOI]), FakeQA()) as c:
        r = c.post("/turn", data={"text": "tháng này chi bao nhiêu?", "conversation_id": "../x"})
    assert r.status_code == 400
