"""Regulation graph parser (proposal 12.2): references, effective dates, replaced documents."""

from types import SimpleNamespace

from core.reg_graph import build_graph, law_names, parse_references, references_index, replaced_documents

ND = "254_2026_ND-CP_713085"
TT = "91_2026_TT-BTC_699151"


def _doc(source, van_ban, dieu, khoan, body, ten_dieu="Tên"):
    text = f"{van_ban}, Điều {dieu} ({ten_dieu}), Khoản {khoan}: {body}"
    return SimpleNamespace(page_content=text, metadata={
        "source": source, "van_ban": van_ban, "dieu": dieu, "khoan": khoan, "ten_dieu": ten_dieu,
        "chunk_id": f"{source}:{dieu}:{khoan}"})


def test_list_shares_the_dieu_after_it_and_the_document_at_the_end():
    refs = parse_references("khoản 1, khoản 3 Điều 4, điểm a.2.5, điểm d khoản 2 Điều 6, khoản 7, khoản 8 Điều 10, "
                            "điểm a.2, a.3 khoản 2 Điều 12 Nghị định số 254/2026/NĐ-CP")
    assert [(r["dieu"], r["khoan"]) for r in refs] == [("4", "1"), ("4", "3"), ("6", "2"), ("10", "7"), ("10", "8"),
                                                       ("12", "2")]
    assert {r["doc"] for r in refs} == {"254/2026/NĐ-CP"}


def test_same_document_and_unresolvable_targets():
    assert parse_references("theo Điều 6 Thông tư này và khoản 2 Điều 9.") == [
        {"dieu": "6", "khoan": None, "doc": None}, {"dieu": "9", "khoan": "2", "doc": None}]
    assert parse_references("khoản 4, khoản 7 Điều 26, khoản 3 Điều 27 Luật Quản lý thuế, bao gồm") == []


def test_replaced_documents_skip_names_inside_titles():
    text = ("Kể từ ngày Nghị định này có hiệu lực thi hành, các Nghị định sau đây hết hiệu lực thi hành: "
            "a) Nghị định số 123/2020/NĐ-CP ngày 19 tháng 10 năm 2020; b) Điều 1 Nghị định số 41/2022/NĐ-CP sửa đổi "
            "một số điều của Nghị định số 123/2020/NĐ-CP và Nghị định số 15/2022/NĐ-CP")
    assert replaced_documents(text) == ["123/2020/NĐ-CP", "41/2022/NĐ-CP"]
    assert replaced_documents("Nghị định số 123/2020/NĐ-CP quy định về hóa đơn") == []


def test_build_graph_edges_and_dates():
    docs = [
        _doc(ND, "Nghị định 254/2026/NĐ-CP", "16", "3", "Người bán chuyển dữ liệu theo khoản 1 Điều này."),
        _doc(ND, "Nghị định 254/2026/NĐ-CP", "16", "1", "Chuyển dữ liệu hóa đơn."),
        _doc(ND, "Nghị định 254/2026/NĐ-CP", "43", "1", "Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026.",
             ten_dieu="Hiệu lực thi hành"),
        _doc(ND, "Nghị định 254/2026/NĐ-CP", "43", "2",
             "Các Nghị định sau đây hết hiệu lực thi hành: a) Nghị định số 123/2020/NĐ-CP.", ten_dieu="Hiệu lực thi hành"),
        _doc(TT, "Thông tư 91/2026/TT-BTC", "3", "4",
             "Tổ chức theo điểm b.1 khoản 3 Điều 16 Nghị định số 254/2026/NĐ-CP và Điều 3 của Thông tư này."),
    ]
    g = build_graph(docs)
    refs = references_index(g)
    assert refs[f"{TT}:3:4"] == [f"{ND}:16:3"]  # the "Điều 3 ... này" self-reference is dropped
    assert refs[f"{ND}:16:3"] == [f"{ND}:16:1"]  # "khoản 1 Điều này"
    assert (f"{TT}:3:4", f"{TT}:3", "THUOC", None) in g["edges"] and (f"{TT}:3", TT, "THUOC", None) in g["edges"]
    assert g["nodes"][ND]["hieu_luc_tu"] == "2026-07-01"
    assert (ND, "123/2020/NĐ-CP", "THAY_THE", "2026-07-01") in g["edges"]
    assert g["nodes"]["123/2020/NĐ-CP"]["hieu_luc_den"] == "2026-07-01"


def test_a_law_named_without_its_number_is_found_by_name():  # "khoản 1 Điều 9 của Luật Thuế giá trị gia tăng" (NĐ 181)
    laws = law_names(["Luật Thuế giá trị gia tăng số 48/2024/QH15", "Nghị định 181/2025/NĐ-CP"])
    assert laws == {"thuế giá trị gia tăng": "48/2024/QH"}
    text = "trừ trường hợp áp dụng mức thuế suất 0% quy định tại khoản 1 Điều 9 của Luật Thuế giá trị gia tăng."
    assert parse_references(text, laws) == [{"dieu": "9", "khoan": "1", "doc": "48/2024/QH"}]
    assert parse_references(text) == []  # no names given: as before
    assert parse_references("Điều 27 Luật Quản lý thuế, bao gồm", laws) == []  # a law outside the index


def test_build_graph_links_a_law_named_without_its_number():
    law = "48_2024_QH15_556390"
    docs = [_doc(law, "Luật Thuế giá trị gia tăng số 48/2024/QH15", "9", "1", "Thuế suất 0% áp dụng đối với hàng xuất khẩu."),
            _doc("181_2025_ND-CP_646124", "Nghị định 181/2025/NĐ-CP", "4", "16",
                 "không được khấu trừ, trừ trường hợp áp dụng mức thuế suất 0% quy định tại khoản 1 Điều 9 của Luật Thuế "
                 "giá trị gia tăng.")]
    assert references_index(build_graph(docs))["181_2025_ND-CP_646124:4:16"] == [f"{law}:9:1"]
