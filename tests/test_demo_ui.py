"""demo_ui.py pure helpers (Phase 5a Task 4); the page itself is checked by hand."""

from demo_ui import changed_fields, fmt_vnd, meta_line


def test_fmt_vnd():
    assert fmt_vnd(24386400) == "24.386.400" and fmt_vnd(None) == ""


def test_changed_fields_only_real_changes():
    proposal = {"seller_name": "Cty A", "total_amount": 24386400, "invoice_date": "2026-12-01"}
    form = {"seller_name": " Cty A ", "total_amount": "24.386.400", "invoice_date": "2026-12-02"}
    assert changed_fields(proposal, form, "dien_nuoc", "dien_nuoc") == {"invoice_date": "2026-12-02"}
    assert changed_fields(proposal, {**form, "invoice_date": "2026-12-01"}, "dien_nuoc", "van_chuyen") == \
        {"category": "van_chuyen"}


def test_meta_line():
    assert meta_line({"tools_used": ["list_entries"], "ms": 2300, "trace_url": None}) == "list_entries · 2,3 s"
    assert meta_line({"tools_used": [], "ms": 1000, "trace_url": "http://t"}) == "1,0 s · [trace](http://t)"


def test_access_code():
    from demo_ui import code_ok

    assert code_ok("anything", "") and code_ok(" abc123 ", "abc123")
    assert not code_ok("abc12", "abc123") and not code_ok("", "abc123")
