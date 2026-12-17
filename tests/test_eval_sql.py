"""E3 SQL eval: execution accuracy by result, route misses, quota stop, question file sanity."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

import eval.sql as sqle
from agent.session import TurnResult

DEMO = Path("data/ledger_demo.db")
QUESTIONS = Path("eval/sql_questions.jsonl")


class FakeSession:
    """start() returns a TurnResult; app.aget_state() returns the scripted graph values."""

    def __init__(self, states: list[dict | Exception]):
        self.states = list(states)
        self.s = SimpleNamespace(sql_max_attempts=3)
        self.seen_attempts: list[int] = []
        self._last = {}
        self.app = SimpleNamespace(aget_state=self._state)

    async def start(self, text, file=None, user="cli"):
        self.seen_attempts.append(self.s.sql_max_attempts)
        item = self.states.pop(0)
        if isinstance(item, Exception):
            raise item
        self._last = item
        return TurnResult(thread_id="t", reply=item.get("reply", "ok"), pending=None, outcome=item.get("outcome"),
                          tools_used=[], ms=10)

    async def _state(self, cfg):
        return SimpleNamespace(values=self._last)


def _db(tmp_path) -> Path:
    db = tmp_path / "l.db"
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE entries (category TEXT, total_amount INT)")
        c.executemany("INSERT INTO entries VALUES (?, ?)", [("a", 100), ("b", 300), ("a", 50)])
    return db


def _state(rows, cols=("x",), attempts=1, intent="truy_van_tu_do"):
    return {"command": {"intent": intent}, "sql_attempts": attempts, "sql": "SELECT ...",
            "report": {"columns": list(cols), "rows": rows}}


def test_extra_columns_match():
    assert sqle.result_match([["a", 150]], [(150,)], ordered=False)


def test_float_rounding_match():
    assert sqle.result_match([[149.6]], [(150,)], ordered=False)
    assert not sqle.result_match([[148]], [(150,)], ordered=False)


def test_ordered_vs_unordered():
    got = [["b", 300], ["a", 150]]
    assert sqle.result_match(got, [("a", 150), ("b", 300)], ordered=False)
    assert not sqle.result_match(got, [("a", 150), ("b", 300)], ordered=True)


def test_row_count_mismatch():
    assert not sqle.result_match([["a", 150]], [("a", 150), ("b", 300)], ordered=False)


@pytest.mark.asyncio
async def test_match_and_mode_sets_attempts(tmp_path):
    q = [{"id": "s1", "question": "?", "expected_sql": "SELECT category, SUM(total_amount) FROM entries GROUP BY 1",
          "ordered": False}]
    session = FakeSession([_state([["b", 300], ["a", 150]], cols=("c", "s"))])
    records, stopped = await sqle.run_sql_eval(session, q, _db(tmp_path), date(2026, 12, 16), "S0_no_retry")
    assert stopped is None and records[0]["match"] and records[0]["routed"]
    assert session.seen_attempts == [1]


@pytest.mark.asyncio
async def test_route_miss_counts_wrong(tmp_path):
    q = [{"id": "s1", "question": "?", "expected_sql": "SELECT SUM(total_amount) FROM entries", "ordered": False}]
    qa_state = {"command": {"intent": "truy_van_tong_hop"}, "sql_attempts": 0, "reply": "450"}
    records, _ = await sqle.run_sql_eval(FakeSession([qa_state]), q, _db(tmp_path), date(2026, 12, 16), "S1_retry")
    assert records[0]["routed"] is False and records[0]["match"] is False
    s = sqle.summarize_sql(records)["S1_retry"]
    assert s["ex_acc"] == 0.0 and s["routed"] == 0.0 and s["ex_acc_routed"] is None


@pytest.mark.asyncio
async def test_failed_sql_records_error_code(tmp_path):
    q = [{"id": "s1", "question": "?", "expected_sql": "SELECT SUM(total_amount) FROM entries", "ordered": False}]
    st = {"command": {"intent": "truy_van_tu_do"}, "sql_attempts": 3, "sql": "SELECT nope",
          "report": {"error_code": "SQL_ERROR", "error": "no such column"}, "outcome": "error:SQL_FAILED"}
    records, _ = await sqle.run_sql_eval(FakeSession([st]), q, _db(tmp_path), date(2026, 12, 16), "S1_retry")
    assert records[0]["error_code"] == "SQL_ERROR" and records[0]["match"] is False
    assert sqle.summarize_sql(records)["S1_retry"]["errors"] == {"SQL_ERROR": 1}


@pytest.mark.asyncio
async def test_quota_stops_and_keeps_partial(tmp_path):
    q = [{"id": f"s{i}", "question": "?", "expected_sql": "SELECT SUM(total_amount) FROM entries", "ordered": False}
         for i in range(3)]
    quota = type("RateLimit", (Exception,), {"status_code": 429})("429")
    session = FakeSession([_state([[450]]), quota])
    records, stopped = await sqle.run_sql_eval(session, q, _db(tmp_path), date(2026, 12, 16), "S1_retry")
    assert stopped == "quota" and [r["id"] for r in records] == ["s0"]


@pytest.mark.skipif(not DEMO.exists(), reason="demo ledger not seeded")
def test_questions_file_runs_on_demo_db():
    from scripts.smoke.smoke_qa import fill_params

    rows = [json.loads(l) for l in QUESTIONS.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) == 50 and len({r["id"] for r in rows}) == 50
    with sqlite3.connect(f"file:{DEMO}?mode=ro", uri=True) as conn:
        for r in rows:
            assert {"id", "question", "expected_sql", "ordered", "kind"} <= set(r), r["id"]
            sql, params = fill_params(r["expected_sql"], date(2026, 12, 16))
            assert conn.execute(sql, params).fetchall(), r["id"]


@pytest.mark.asyncio
async def test_each_record_is_reported_as_it_finishes(tmp_path):
    q = [{"id": f"s{i}", "question": "?", "expected_sql": "SELECT SUM(total_amount) FROM entries", "ordered": False}
         for i in range(2)]
    seen = []
    await sqle.run_sql_eval(FakeSession([_state([[450]]), _state([[1]])]), q, _db(tmp_path), date(2026, 12, 16),
                            "S1_retry", on_record=seen.append)
    assert [r["id"] for r in seen] == ["s0", "s1"]


def test_ratio_column_matches_percent():
    # gen_sql.md asks for ratios in 0..1 (_ti_le columns); questions state percentages
    assert sqle.result_match([[0.3712]], [(37.0,)], False)
    assert not sqle.result_match([[0.0]], [(37.0,)], False)


def test_reply_has_numbers():
    assert sqle.reply_has_numbers("Tổng là 434.681.560 đồng, gồm 3 hóa đơn.", [(434681560,), (3,)])
    assert sqle.reply_has_numbers("Chiếm 37,1%.", [(37.0,)])
    assert not sqle.reply_has_numbers("Không có dữ liệu.", [(5,)])
    assert sqle.reply_has_numbers("Tháng 2026-11 cao nhất: 553.444.440 đồng", [("2026-11", 553444440)])


def test_pass_k_counts_questions_right_in_every_run():
    recs = [{"id": i, "mode": "S0_no_retry", "routed": True, "match": m, "attempts": 1, "error_code": None, "ms": 1}
            for i, m in [("a", True), ("b", True), ("a", True), ("b", False)]]
    s = sqle.summarize_sql(recs)["S0_no_retry"]
    assert (s["k"], s["pass_all_k"], s["pass_any_k"], s["ex_acc"]) == (2, 0.5, 1.0, 0.75)


@pytest.mark.skipif(not DEMO.exists(), reason="demo ledger not seeded")
@pytest.mark.parametrize("path", ["eval/sql_questions.holdout.jsonl", "eval/sql_questions.holdout2.jsonl"])
def test_holdout_files_run_on_demo_db(path):
    rows = [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) == 30 and len({r["id"] for r in rows}) == 30
    with sqlite3.connect(f"file:{DEMO}?mode=ro", uri=True) as conn:
        for r in rows:
            assert {"id", "question", "expected_sql", "ordered", "kind"} <= set(r), r["id"]
            assert conn.execute(r["expected_sql"]).fetchall()[0][0] is not None, r["id"]


def test_vote_summary_splits_agreeing_answers():
    recs = [{"id": i, "mode": "S2_vote", "routed": True, "match": m, "attempts": 1, "error_code": None, "ms": 1,
             "votes": v} for i, m, v in [("a", True, 3), ("b", True, 2), ("c", False, 1), ("d", False, 2)]]
    s = sqle.summarize_sql(recs)["S2_vote"]
    assert (s["agree_rate"], s["ex_acc_agree"], s["ex_acc_disagree"]) == (0.75, 2 / 3, 0.0)


@pytest.mark.asyncio
async def test_vote_mode_sets_samples_and_records_votes(tmp_path):
    q = [{"id": "s1", "question": "?", "expected_sql": "SELECT SUM(total_amount) FROM entries", "ordered": False}]
    state = {**_state([[450]]), "sql_votes": 2, "sql_drafts": [{}, {}, {}]}
    session = FakeSession([state])
    records, _ = await sqle.run_sql_eval(session, q, _db(tmp_path), date(2026, 12, 16), "S2_vote")
    assert (session.s.sql_max_attempts, session.s.sql_samples) == (1, 3)
    assert (records[0]["votes"], records[0]["samples"], records[0]["match"]) == (2, 3, True)
