"""Table formatting and number checks for SQL-branch answers (spec 5.5)."""

from agent.report_answer import (ANSWER_MAX_ROWS, TABLE_MAX_ROWS, comment_has_numbers, format_cell, is_empty,
                                 numbers_match_table, render_table)

COLS = ["danh_muc", "tong_dong", "phan_tram_ti_le"]
ROWS = [["dien_nuoc", 182_400_000, 0.235]]
Q = "Điện nước chiếm bao nhiêu phần trăm năm 2026?"


def test_constants():
    assert (ANSWER_MAX_ROWS, TABLE_MAX_ROWS) == (3, 20)


def test_format_cell():
    assert format_cell("tong_dong", 1_250_000) == "1.250.000 ₫"
    assert format_cell("phan_tram_ti_le", 0.235) == "23,5%"
    assert format_cell("x", None) == "-"
    assert format_cell("so_luong", 2.5) == "2,5"
    assert format_cell("category", "van_chuyen") == "van_chuyen"


def test_render_table_limits_rows():
    text = render_table(["k", "tong_dong"], [[f"r{i}", i * 1000] for i in range(25)], truncated=False)
    lines = text.splitlines()
    assert len(lines) == 1 + 20 + 1 and lines[-1] == "… còn 5 dòng"
    assert "1.000 ₫" in text and "r19" in text and "r20" not in text
    assert render_table(["x"], [[i] for i in range(200)], truncated=True).splitlines()[-1] == "… còn hơn 180 dòng"


def test_is_empty():
    assert is_empty([]) and is_empty([[None, None]])
    assert not is_empty([[0]])


def test_numbers_match_table():
    assert numbers_match_table("Điện nước chiếm 23,5% tổng chi năm 2026 (182.400.000 ₫).", COLS, ROWS, Q)
    assert numbers_match_table("Điện nước hết 182,4 triệu.", COLS, ROWS, Q)
    assert not numbers_match_table("Điện nước hết 1,82 tỷ.", COLS, ROWS, Q)
    assert not numbers_match_table("Điện nước chiếm 23,4%.", COLS, ROWS, Q)
    assert not numbers_match_table("Điện nước chiếm 23,5%, chênh 12.000.000 ₫.", COLS, ROWS, Q)
    assert numbers_match_table("Không có số nào.", COLS, ROWS, Q)


def test_numbers_match_table_without_alias_convention():
    assert numbers_match_table("Vận chuyển: 54.307.000 ₫", ["category", "SUM(total_amount)"],
                               [["van_chuyen", 54_307_000]], "vận chuyển bao nhiêu")


def test_numbers_match_table_dates_in_cells():
    assert numbers_match_table("Tháng 11/2026 chi 3.300.000 ₫.", ["thang", "tong_dong"],
                               [["2026-11", 3_300_000]], "tháng nào chi nhiều nhất")


def test_comment_has_numbers():
    q = "So sánh chi phí quý 3 và quý 2"
    assert not comment_has_numbers("Quý 3 cao hơn quý 2, chủ yếu do thuê mặt bằng.", q)
    for bad in ("Quý 3 chênh 12 triệu.", "Thuê mặt bằng chiếm 23,5%.", "Có 3 nhà cung cấp mới.", "Tăng 1.250.000."):
        assert comment_has_numbers(bad, "So sánh chi phí giữa hai quý"), bad


def test_question_number_exempts_only_same_unit():
    assert not numbers_match_table("Tổng chi là 12 triệu đồng", ["tong_dong"], [[4_500_000]], "chi tháng 12 bao nhiêu")
    assert comment_has_numbers("Tháng 12 chi khoảng 12 tỷ.", "chi theo tháng 12")
    assert not comment_has_numbers("Tháng 12 cao nhất.", "chi theo tháng 12")


def test_digits_in_text_cells_do_not_count():
    assert not numbers_match_table("Tổng chi 2.026 đồng", ["vendor", "tong_dong"], [["Cty 2026", 10]], "x")


def test_result_key_ignores_labels_order_and_ratio_noise():
    from agent.report_answer import result_key

    assert result_key([["a", 100], ["b", 300]]) == result_key([["B", 300.0], ["A", 100]])
    assert result_key([[0.3712]]) == result_key([[0.371]]) and result_key([[0.37]]) != result_key([[0.38]])
    assert result_key([[1500000.4]]) == result_key([[1500000]])
    assert result_key([["Bút bi"], ["Giấy"]]) == result_key([["Giấy"], ["Bút bi"]])
    assert result_key([["a", 100]]) != result_key([["a", 100], ["b", 0]])


def test_header_readable():
    from agent.report_answer import header
    assert header("tổng_chi_tháng_này_dong") == "Tổng chi tháng này (₫)"
    assert header("phần_trăm_ti_le") == "Phần trăm (%)"
    assert header("category") == "Danh mục" and header("_dong") == "_dong"
    assert render_table(["vendor", "tổng_dong"], [["A", 5]], truncated=False).splitlines()[0] == "Nhà cung cấp | Tổng (₫)"
