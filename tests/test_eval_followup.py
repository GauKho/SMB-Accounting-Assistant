import json
from datetime import date
from pathlib import Path

import pytest

from agent.state import ParsedCommand
from eval.followup import run_followup_eval, score, summarize_followup
from tests.fake_brain import FakeBrain

TODAY = date(2026, 12, 24)
CASES = [json.loads(l) for l in Path("eval/followup_questions.jsonl").read_text(encoding="utf-8").splitlines() if l]


def test_case_file_is_well_formed():
    assert len(CASES) == 20 and len({c["id"] for c in CASES}) == 20
    for c in CASES:
        assert c["history"] and c["question"] and c["intents"] and isinstance(c["must"], list)
        assert all(isinstance(m, str) for m in c["must"] + c["must_not"])


def test_score_compares_periods_as_dates_and_checks_texts():
    case = {"intents": ["truy_van_tong_hop"], "periods": ["tháng trước"], "must": ["Vận chuyển"], "must_not": ["xóa"]}
    good = score(case, "Tháng 11/2026 chi bao nhiêu cho vận chuyển?", "truy_van_tong_hop", ["tháng 11/2026"], TODAY)
    assert good["ok"]
    assert not score(case, "Tháng 11 chi bao nhiêu cho vận chuyển, rồi xóa sổ", "truy_van_tong_hop", ["tháng 11"], TODAY)["ok"]
    assert not score(case, "chi bao nhiêu cho vận chuyển?", "truy_van_tong_hop", [], TODAY)["period_ok"]


@pytest.mark.asyncio
async def test_run_and_summary_with_a_scripted_brain():
    case = CASES[0]  # f01: "còn tháng 6 thì sao?" after a question on văn phòng phẩm in tháng 5
    brain = FakeBrain([ParsedCommand(intent="truy_van_tong_hop", confidence=0.9, slots={"period_texts": ["tháng 6"]}),
                       RuntimeError("boom")],
                      rewrites=["Tháng 6 chi bao nhiêu cho văn phòng phẩm?", "x"])
    records, stopped = await run_followup_eval(brain, [case, case], TODAY, concurrency=1)
    assert stopped is None and [r["ok"] for r in records] == [True, False] and records[1]["error_code"] == "EXC:RuntimeError"
    assert brain.condense_calls[0]["history"] == case["history"]
    s = summarize_followup(records)
    assert s["all"]["n"] == 2 and s["all"]["ok"] == 0.5 and s["all"]["errors"] == 1 and s["all"]["pass_all_k"] == 0.0
