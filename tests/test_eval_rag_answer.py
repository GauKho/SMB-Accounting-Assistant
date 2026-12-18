"""Answer-level eval for regulation questions: citation parsing, scores, the run loop on a scripted session."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import eval.rag_answer as ra
from agent.session import TurnResult

ND = "Nghị định 254/2026/NĐ-CP"
TT = "Thông tư 91/2026/TT-BTC"


def test_cited_articles_pairs_each_article_with_its_document():
    reply = ("Theo khoản 3 Điều 16 Nghị định 254/2026/NĐ-CP, người bán chuyển dữ liệu theo bảng tổng hợp.\n"
             "- Mẫu bảng tổng hợp: Điều 4 và Điều 5 Thông tư số 91/2026/TT-BTC.\n"
             "- Thời điểm lập hóa đơn xem thêm Điều 9 (cùng Thông tư).\n"
             "NĐ 254 Điều 10 quy định nội dung hóa đơn.")
    assert ra.cited_articles(reply) == {("254", "16"), ("91", "4"), ("91", "5"), ("91", "9"), ("254", "10")}
    assert ra.cited_articles("Điều 6 quy định đối tượng.") == {(None, "6")}
    assert ra.cited_articles("Căn cứ: mục 2 Phụ lục Nghị định 254/2026/NĐ-CP; khoản 1 Phụ lục I Thông tư 91/2026/TT-BTC.") \
        == {("254", "Phụ lục"), ("91", "Phụ lục I")}
    assert ra.cited_articles("Gửi Mẫu số 04/SS-HĐĐT Phụ lục III kèm theo Thông tư 91/2026/TT-BTC.") == set()
    assert ra.cited_articles("theo mẫu 04/SS-HĐĐT (hoặc 01/TB-RSĐT Phụ lục IV).") == set()
    assert ra.cited_articles("Thông tư 91/2026/TT-BTC Phụ lục I quy định ký hiệu.") == {("91", "Phụ lục I")}
    assert ra.cited_articles("theo Nghị định 254/2026/NĐ-CP (Điều 3, Khoản 8) và Thông tư 91/2026/TT-BTC "
                             "(Điều 8, Khoản 1).") == {("254", "3"), ("91", "8")}
    assert ra.cited_articles("Không tìm thấy quy định phù hợp.") == set()


def test_score_in_scope_answer():
    q = {"expected_doc": ND, "expected_dieu": "6", "also_expected": [{"doc": TT, "dieu": "11"}]}
    hits = [{"van_ban": ND, "dieu": "6"}, {"van_ban": TT, "dieu": "11"}]
    both = ra.score_answer(q, "Điều 6 Nghị định 254/2026/NĐ-CP và Điều 11 Thông tư 91/2026/TT-BTC.", hits)
    assert both["ok"] and both["cite_recall"] == 1.0 and both["grounded"] == 1.0 and both["retr_recall"] == 1.0
    one = ra.score_answer(q, "Theo Điều 6 Nghị định 254/2026/NĐ-CP.", hits)
    assert not one["ok"] and one["cite_recall"] == 0.5 and one["cite_precision"] == 1.0
    made_up = ra.score_answer(q, "Điều 6 Nghị định 254/2026/NĐ-CP, Điều 11 và Điều 40 Thông tư 91/2026/TT-BTC.",
                              hits)
    assert not made_up["ok"] and made_up["cite_recall"] == 1.0 and made_up["grounded"] == pytest.approx(2 / 3)


def test_score_out_of_scope_answer():
    q = {"out_of_scope": True}
    assert ra.score_answer(q, "Không tìm thấy quy định phù hợp.", [])["ok"]
    assert not ra.score_answer(q, "Theo Điều 3 Nghị định 254/2026/NĐ-CP ...", [{"van_ban": ND, "dieu": "3"}])["ok"]


class FakeSession:
    def __init__(self, states):
        self.states, self._last = list(states), {}
        self.app = SimpleNamespace(aget_state=self._state)

    async def start(self, text, file=None, user="cli"):
        item = self.states.pop(0)
        if isinstance(item, Exception):
            raise item
        self._last = item
        return TurnResult(thread_id="t", reply=item["reply"], pending=None, outcome=None, tools_used=[], ms=10)

    async def _state(self, cfg):
        return SimpleNamespace(values=self._last)


@pytest.mark.asyncio
async def test_run_and_summarize():
    qs = [{"id": "a1", "question": "q", "loai": "a", "expected_doc": ND, "expected_dieu": "9"},
          {"id": "d1", "question": "q", "out_of_scope": True}]
    good = {"reply": "Theo Điều 9 Nghị định 254/2026/NĐ-CP.", "command": {"intent": "hoi_quy_dinh"},
            "tools_used": ["search_rules"], "rule_queries": ["thời điểm lập hóa đơn"],
            "rule_hits": [{"van_ban": ND, "dieu": "9", "khoan": "1", "chunk_id": "nd:9:1"}],
            "rule_sources": ["nd:9:1", "nd:99:1"]}
    refused = {"reply": "Không tìm thấy quy định phù hợp.", "command": {"intent": "hoi_quy_dinh"},
               "tools_used": ["search_rules"], "rule_queries": ["hộ chiếu"], "rule_hits": []}
    seen = []
    records, stopped = await ra.run_answer_eval(FakeSession([good, refused]), qs, on_record=seen.append)
    assert stopped is None and seen == records
    assert [r["ok"] for r in records] == [True, True] and records[0]["queries"] == ["thời điểm lập hóa đơn"]
    assert (records[0]["n_sources"], records[0]["bad_sources"]) == (1, 1)
    summary = ra.summarize_answers(records)
    assert summary["a"]["cite_recall"] == 1.0 and summary["a"]["routed_rules"] == 1.0 and summary["d"]["ok"] == 1.0
    assert summary["a"]["with_sources"] == 1.0 and summary["d"]["with_sources"] == 0.0


@pytest.mark.asyncio
async def test_quota_stops_the_run():
    class Quota(Exception):
        status_code = 429

    records, stopped = await ra.run_answer_eval(
        FakeSession([Quota("rate limit")]), [{"id": "a1", "question": "q", "expected_doc": ND, "expected_dieu": "9"}])
    assert records == [] and stopped == "quota"
