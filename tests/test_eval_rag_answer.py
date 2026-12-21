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


B17 = {"id": "b17", "question": "?", "loai": "b", "expected_doc": "Nghị định 254/2026/NĐ-CP", "expected_dieu": "22",
       "also_expected": [{"doc": "Thông tư 91/2026/TT-BTC", "dieu": "19"}],
       "alternatives": [{"for_doc": "Nghị định 254/2026/NĐ-CP", "for_dieu": "22", "doc": "Thông tư 91/2026/TT-BTC",
                         "dieu": "19", "ly_do": "x"},
                        {"for_doc": "Thông tư 91/2026/TT-BTC", "for_dieu": "19", "doc": "Thông tư 91/2026/TT-BTC",
                         "dieu": "Phụ lục II", "ly_do": "y"}]}
HITS = [{"van_ban": "Thông tư 91/2026/TT-BTC", "dieu": "19"}, {"van_ban": "Thông tư 91/2026/TT-BTC", "dieu": "Phụ lục II"},
        {"van_ban": "Nghị định 254/2026/NĐ-CP", "dieu": "22"}]


def test_alternatives_count_once_per_part():
    both = ra.score_answer(B17, "Căn cứ: Điều 19 Thông tư 91/2026/TT-BTC; mục 2 Phụ lục II Thông tư 91/2026/TT-BTC.", HITS)
    assert both["ok"] and both["cite_recall"] == 1.0 and both["cite_precision"] == 1.0
    one = ra.score_answer(B17, "Căn cứ: Điều 19 Thông tư 91/2026/TT-BTC.", HITS)  # one article cannot fill both parts
    assert not one["ok"] and one["cite_recall"] == 0.5
    plain = ra.score_answer({**B17, "alternatives": []}, "Căn cứ: Điều 19 Thông tư 91/2026/TT-BTC; Phụ lục II Thông tư "
                         "91/2026/TT-BTC.", HITS)
    assert not plain["ok"] and plain["cite_precision"] == 0.5


def test_rescore_uses_saved_reply_and_retrieved():
    rec = {"id": "b17", "loai": "b", "reply": "Căn cứ: Điều 19 Thông tư 91/2026/TT-BTC; Phụ lục II Thông tư 91/2026/TT-BTC.",
           "retrieved": [["91", "19"], ["91", "Phụ lục II"]], "ok": False}
    out = ra.rescore([rec, {"id": "zz", "reply": None, "ok": False}], [B17])
    assert out[0]["ok"] and out[0]["grounded"] == 1.0 and out[1] == {"id": "zz", "reply": None, "ok": False}


def test_laws_are_documents_of_their_own():
    assert ra.doc_key("Luật Quản lý thuế số 108/2025/QH15") == "108"
    assert ra.doc_key("Nghị quyết 43/2022/QH15") == "43"
    # a law named without its number is known by its name, and does not lend its articles to the decree before it
    assert ra.cited_articles("Theo Nghị định 254/2026/NĐ-CP, Điều 26 Luật Quản lý thuế quy định thời hạn.") == {
        ("108", "26")}
    assert ra.cited_articles("Theo Nghị định 254/2026/NĐ-CP, Điều 3 Luật Thuế thu nhập doanh nghiệp.") == {("Luật", "3")}
    assert ra.cited_articles("bị nghiêm cấm (theo Điều 13 Luật Thuế GTGT) không được khấu trừ.") == {("48", "13")}
    assert ra.cited_articles("Theo Luật GTGT Điều 14 Khoản 2.") == {("48", "14")}
    assert ra.cited_articles("Luật Thuế GTGT 48/2024/QH15, Điều 14, Khoản 1.") == {("48", "14")}
    assert ra.cited_articles("Điều 5 Luật Phòng, chống rửa tiền số 14/2022/QH15.") == {("14", "5")}
    assert ra.cited_articles("Điều 10 Nghị định 254/2026/NĐ-CP theo pháp luật Việt Nam và Luật này.") == {("254", "10")}



def test_a_replaced_document_does_not_take_the_article():  # hn02, hn03 of the holdout set
    assert ra.cited_articles("Luật Thuế GTGT số 48/2024/QH15 có hiệu lực (theo Khoản 1 Điều 18). Luật này thay thế và "
                             "bãi bỏ Luật Thuế GTGT số 13/2008/QH12 kể từ ngày có hiệu lực (theo Khoản 3 Điều 18).") \
        == {("48", "18")}
    assert ra.cited_articles("Thông tư 94/2026/TT-BTC:\n- Thay thế: Thông tư này thay thế Thông tư số 31/2021/TT-BTC.\n"
                             "- Hiệu lực: kèm Phụ lục II.") == {("94", "Phụ lục II")}
    assert ra.cited_articles("Bãi bỏ Điều 5 Thông tư 31/2021/TT-BTC.") == {("31", "5")}
    assert ra.cited_articles("Luật Thuế GTGT số 48/2024/QH15 (Khoản 1 Điều 18). Luật này thay thế và làm hết hiệu lực "
                             "Luật Thuế GTGT số 13/2008/QH12 (theo Khoản 3 Điều 18).") == {("48", "18")}


def test_an_article_takes_the_document_after_its_clause():  # hb12 of the holdout set
    assert ra.cited_articles("Theo Điều 14 Khoản 3 Luật Thuế GTGT Số 48/2024/QH15 và Điều 23 Khoản 15 Nghị định "
                             "181/2025/NĐ-CP: không được khấu trừ.") == {("48", "14"), ("181", "23")}
    assert ra.cited_articles("Nghị định 254/2026/NĐ-CP (Điều 3, Khoản 8) quy định.") == {("254", "3")}


@pytest.mark.asyncio
async def test_runs_that_raise_are_counted_apart():
    qs = [{"id": "a1", "question": "q", "loai": "a", "expected_doc": ND, "expected_dieu": "9"},
          {"id": "a2", "question": "q", "loai": "a", "expected_doc": ND, "expected_dieu": "9"}]
    good = {"reply": "Theo Điều 9 Nghị định 254/2026/NĐ-CP.", "command": {"intent": "hoi_quy_dinh"},
            "tools_used": ["search_rules"], "rule_queries": ["q"],
            "rule_hits": [{"van_ban": ND, "dieu": "9", "khoan": "1", "chunk_id": "nd:9:1"}], "rule_sources": ["nd:9:1"]}
    records, _ = await ra.run_answer_eval(FakeSession([AttributeError("'NoneType' object has no attribute 'slots'"), good]), qs)
    assert records[0]["error_code"] == "EXC:AttributeError" and "slots" in records[0]["error"]
    summary = ra.summarize_answers(records)["a"]
    assert (summary["n"], summary["errors"], summary["ok"], summary["routed_rules"]) == (1, 1, 1.0, 1.0)


def test_documents_named_as_ended_are_not_cited():  # n01, n02, n04, q14 of qa-20261221-1459
    n01 = ("Nghị định 254/2026/NĐ-CP:\n- Ngày có hiệu lực thi hành: 01 tháng 7 năm 2026 (Điều 43).\n"
           "- Những Nghị định hết hiệu lực thi hành kể từ ngày có hiệu lực:\n"
           "  - Nghị định số 123/2020/NĐ-CP ngày 19 tháng 10 năm 2020.\n"
           "  - Điều 1 Nghị định số 41/2022/NĐ-CP sửa đổi Nghị định số 123/2020/NĐ-CP.\n"
           "- Biên lai giấy dùng đến hết năm (Điều 44).")
    assert ra.cited_articles(n01) == {("254", "43"), ("254", "44")}
    q14 = ("Những văn bản đã hết hiệu lực thi hành theo Khoản 2 Điều 43 Nghị định 254/2026/NĐ-CP:\n"
           "- Điều 1 Nghị định số 41/2022/NĐ-CP ngày 20 tháng 6 năm 2022.\n- Thông tư số 32/2025/TT-BTC.")
    assert ra.cited_articles(q14) == {("254", "43")}
    assert ra.cited_articles("Không, từ ngày Thông tư 91/2026 có hiệu lực theo Khoản 2 Điều 25, Thông tư 32/2025/TT-BTC "
                             "đã hết hiệu lực thi hành.") == {("91", "25")}
    assert ra.cited_articles("Theo Khoản Điều 25 Khoản 2, Thông tư 32/2025/TT-BTC và các Nghị định trên hết hiệu lực.") \
        == {(None, "25")}
    assert ra.cited_articles("Từ ngày Nghị định 254/2026 có hiệu lực thi hành, các quy định của Nghị định 123/2020/NĐ-CP "
                             "về hóa đơn, chứng từ đã hết hiệu lực (Điều 43 Khoản 2).") == {("254", "43")}
    # still cited: an article of the new document next to "có hiệu lực"; "các Nghị định trước" names no number
    assert ra.cited_articles("Theo Điều 43 Nghị định 254/2026/NĐ-CP, các Nghị định trước hết hiệu lực.") == {("254", "43")}
