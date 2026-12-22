"""LLM judge for regulation answers, on a scripted model: reference text, prompts, verdicts, stops."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import eval.judge as jd
from eval.rag_answer import summarize_answers

ND = "Nghị định 254/2026/NĐ-CP"
LAW = "Luật Thuế giá trị gia tăng số 48/2024/QH15"


def _doc(van_ban, dieu, text):
    return SimpleNamespace(metadata={"van_ban": van_ban, "dieu": dieu}, page_content=text)


TEXTS = jd.article_texts([_doc(ND, "9", "Điều 9 khoản 1: lập khi chuyển giao."), _doc(ND, "9", "Điều 9 khoản 2: dịch vụ."),
                          _doc(LAW, "16", "Điều 16: hóa đơn GTGT."), _doc(ND, "10", "Điều 10: nội dung.")])


class QuotaError(Exception):
    status_code = 429


class FakeLLM:
    def __init__(self, verdict="correct", error=None):
        self.prompts, self.verdict, self.error = [], verdict, error

    async def ainvoke(self, prompt):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return jd.Verdict(verdict=self.verdict, reason="đúng")


def test_reference_joins_chunks_of_expected_and_alternative_articles():
    assert TEXTS[("254", "9")] == "Điều 9 khoản 1: lập khi chuyển giao.\nĐiều 9 khoản 2: dịch vụ."
    q = {"expected_doc": ND, "expected_dieu": "9", "alternatives": [{"for_doc": ND, "for_dieu": "9", "doc": LAW, "dieu": "16"}]}
    ref = jd.reference(q, TEXTS)
    assert "chuyển giao" in ref and "dịch vụ" in ref and "hóa đơn GTGT" in ref and "nội dung" not in ref
    assert jd.reference({"expected_doc": ND, "expected_dieu": "99"}, TEXTS) is None


@pytest.mark.asyncio
async def test_records_get_verdicts_and_out_of_scope_uses_its_own_rubric():
    questions = [{"id": "q1", "question": "Khi nào lập <hóa đơn>?", "expected_doc": ND, "expected_dieu": "9"},
                 {"id": "d1", "question": "Lương tối thiểu?", "out_of_scope": True},
                 {"id": "q2", "question": "Điều không có?", "expected_doc": ND, "expected_dieu": "99"}]
    records = [{"id": "q1", "reply": "Khi chuyển giao."}, {"id": "d1", "reply": "Không tìm thấy."},
               {"id": "q2", "reply": "..."}, {"id": "zz", "reply": "id không có trong bộ câu hỏi"},
               {"id": "q1", "reply": None}]
    llm = FakeLLM()
    out, stopped = await jd.judge_records(records, questions, llm, TEXTS)
    assert stopped is None and len(llm.prompts) == 2
    assert [r.get("judge_verdict") for r in out] == ["correct", "correct", None, None, None]
    assert out[2]["judge_error"] == "NO_REFERENCE" and "judge_error" not in out[3]
    in_scope, out_scope = sorted(llm.prompts, key=lambda p: "<reference>" not in p)
    assert "lập khi chuyển giao" in in_scope and "&lt;hóa đơn&gt;" in in_scope  # question fenced
    assert "<reference>" not in out_scope and "nằm ngoài" in out_scope
    assert records[0].get("judge_verdict") is None  # input records are not changed


@pytest.mark.asyncio
async def test_judged_records_are_kept_and_quota_stops():
    questions = [{"id": "q1", "question": "?", "expected_doc": ND, "expected_dieu": "9"}]
    done = {"id": "q1", "reply": "x", "judge_verdict": "wrong", "judge_reason": "sai"}
    llm = FakeLLM(error=QuotaError())
    out, stopped = await jd.judge_records([done, {"id": "q1", "reply": "y"}], questions, llm, TEXTS)
    assert stopped == "quota" and out[0] == done and out[1].get("judge_verdict") is None and len(llm.prompts) == 1


@pytest.mark.asyncio
async def test_other_errors_are_recorded_and_the_run_goes_on():
    questions = [{"id": "q1", "question": "?", "expected_doc": ND, "expected_dieu": "9"}]
    out, stopped = await jd.judge_records([{"id": "q1", "reply": "y"}], questions, FakeLLM(error=ValueError("x")), TEXTS)
    assert stopped is None and out[0]["judge_error"].startswith("EXC:")


def test_summary_counts_judged_records_only():
    base = {"loai": "a", "intent": "hoi_quy_dinh", "rules_called": True, "n_rule_calls": 1, "ms": 1, "ok": True}
    rs = [{**base, "id": "q1", "judge_verdict": "correct"}, {**base, "id": "q2", "judge_verdict": "wrong"},
          {**base, "id": "q3", "judge_verdict": "partial"}, {**base, "id": "q4"}]
    s = summarize_answers(rs)["a"]
    assert s["judge_correct"] == pytest.approx(1 / 3) and s["judge_wrong"] == pytest.approx(1 / 3)
    assert summarize_answers([{**base, "id": "q1"}])["a"]["judge_correct"] is None
