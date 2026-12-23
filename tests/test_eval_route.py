"""Routing eval: right intent per question group, pass^k, quota stop."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import eval.route as ro

RULE = {"id": "q1", "question": "thời điểm lập hóa đơn?", "loai": "a", "expected_doc": "ND", "expected_dieu": "9"}
OUT = {"id": "d1", "question": "đổi hộ chiếu?", "loai": "d", "out_of_scope": True}
LEDGER = {"id": "s1", "question": "tháng này chi bao nhiêu?", "kind": "tong", "expected_sql": "SELECT 1"}


class FakeBrain:
    def __init__(self, intents: dict):
        self.intents = intents

    async def parse_intent(self, text):
        got = self.intents[text]
        if isinstance(got, Exception):
            raise got
        return SimpleNamespace(intent=got)


def test_is_right_by_group():
    assert ro.is_right(RULE, "hoi_quy_dinh") and not ro.is_right(RULE, "ngoai_pham_vi")
    assert ro.is_right(OUT, "ngoai_pham_vi") and ro.is_right(OUT, "hoi_quy_dinh")
    assert ro.is_right(LEDGER, "truy_van_tong_hop") and not ro.is_right(LEDGER, "hoi_quy_dinh")


@pytest.mark.asyncio
async def test_run_and_summarize():
    brain = FakeBrain({RULE["question"]: "sua_ban_ghi", OUT["question"]: "ngoai_pham_vi",
                       LEDGER["question"]: "truy_van_tu_do"})
    records, stopped = await ro.run_route_eval(brain, [RULE, OUT, LEDGER])
    assert stopped is None and [r["ok"] for r in records] == [False, True, True]
    summary = ro.summarize_route(records)
    assert summary["rules/a"]["intents"] == {"sua_ban_ghi": 1} and summary["ledger/tong"]["to_gen_sql"] == 1.0


@pytest.mark.asyncio
async def test_quota_stops():
    class Quota(Exception):
        status_code = 429

    records, stopped = await ro.run_route_eval(FakeBrain({RULE["question"]: Quota()}), [RULE])
    assert records == [] and stopped == "quota"
