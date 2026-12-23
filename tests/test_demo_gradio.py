"""demo_gradio.py handlers with a fake API (the page itself is checked by hand)."""

from demo_gradio import NOT_IN, REVIEW_OPEN, Demo, build

REVIEW = {"type": "review", "reasons": ["TOTAL_MATCH"], "allowed": ["approve", "edit", "reject"],
          "proposal": {"seller_name": "Cty A", "total_amount": 870000}, "category": {"name": "van_phong_pham"}}


def reply(text="", pending=None):
    return {"reply": text, "pending": pending, "thread_id": "t1", "tools_used": [], "ms": 1200, "trace_url": None}


class FakeAPI:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def __call__(self, method, path, **kw):
        self.calls.append((method, path, kw))
        if path == "/categories":
            return {"categories": ["van_phong_pham", "dien_nuoc"]}, None
        return self.results.pop(0)


def test_access_code_guards_every_handler():
    api = FakeAPI()
    d = Demo(api, access_code="abc123")
    s = d.new_state()
    h, s = d.send("Tháng này chi bao nhiêu?", None, [], s)
    assert h[-1]["content"] == NOT_IN and not api.calls
    assert d.ledger(s) == ([], NOT_IN) and d.review_view(s) == {"visible": False}
    assert d.login("sai", s) == (s, "Mã truy cập không đúng.")
    assert d.login(" abc123 ", s)[0]["authed"]


def test_upload_review_then_edit(tmp_path):
    f = tmp_path / "2_sai_tong_tien.xml"
    f.write_bytes(b"<x/>")
    api = FakeAPI((reply(pending=REVIEW), None), (reply("Đã ghi."), None))
    d = Demo(api)
    h, s = d.send("", str(f), [], d.new_state())
    method, path, kw = api.calls[0]
    assert path == "/turn" and kw["data"]["text"] == "ghi hóa đơn này" and kw["files"]["file"][0] == f.name
    v = d.review_view(s)
    assert v["visible"] and v["rows"] == [["seller_name", "Cty A"], ["total_amount", "870.000"]]
    assert v["category"] == "van_phong_pham"
    h, s = d.send("thêm câu", None, h, s)  # a review answers only through its buttons
    assert len(api.calls) == 2 and h[-1]["content"] == REVIEW_OPEN
    h, s2 = d.act("edit", v["rows"], "van_phong_pham", h, s)
    assert h[-1]["content"] == "⚠ Chưa sửa trường nào." and s2["pending"]
    h, s = d.act("edit", [["seller_name", "Cty A"], ["total_amount", "880.000"]], "dien_nuoc", h, s)
    assert api.calls[-1][2]["json"]["answer"] == {"action": "edit",
                                                  "fields": {"total_amount": "880.000", "category": "dien_nuoc"}}
    assert s["pending"] is None and h[-1]["content"].startswith("Đã ghi.")


def test_clarify_answer_goes_to_resume_and_errors_show():
    clarify = {"type": "clarify", "question": "Bút toán nào?"}
    api = FakeAPI((reply(pending=clarify), None), (None, "Bản demo đã dùng hết 150 lượt hỏi hôm nay."))
    d = Demo(api)
    h, s = d.send("sửa bút toán", None, [], d.new_state())
    assert h[-1]["content"].startswith("Bút toán nào?")
    h, s = d.send("số 3", None, h, s)
    assert api.calls[-1][1] == "/resume" and api.calls[-1][2]["json"]["answer"] == {"text": "số 3"}
    assert h[-1]["content"] == "⚠ Bản demo đã dùng hết 150 lượt hỏi hôm nay."


def test_clarify_can_be_skipped():
    api = FakeAPI((reply(pending={"type": "clarify", "question": "Bút toán nào?"}), None))
    d = Demo(api)
    h, s = d.send("sửa bút toán", None, [], d.new_state())
    h, s = d.act("skip", [], None, h, s)
    assert s["pending"] is None and s["thread_id"] is None and len(api.calls) == 1


def test_title_says_when_the_api_is_down():
    assert Demo(lambda *a, **k: ({"ok": True, "demo": True}, None)).title() == "# Trợ lý kế toán · sổ demo"
    assert "Chưa kết nối được api.py" in Demo(lambda *a, **k: (None, "Backend chưa sẵn sàng")).title()


def test_page_builds():
    assert build(Demo(FakeAPI()), ["a.xml"], ["xml", "pdf"]) is not None
