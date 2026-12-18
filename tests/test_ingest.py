import json
import sys
import types
import warnings
from pathlib import Path

class FakeEmbeddings:
    def embed_documents(self, texts):
        return [[float((sum(map(ord, t)) + i) % 7), 1.0, 0.5, 0.0] for i, t in enumerate(texts)]

    def embed_query(self, text):
        return [float(sum(map(ord, text)) % 7), 1.0, 0.5, 0.0]

def test_ingest_same_file_twice_is_idempotent(tmp_path, monkeypatch):
    repo = Path(__file__).resolve().parents[1]
    source = tmp_path / "ND_TEST.txt"
    source.write_text(
        "Điều 1. Phạm vi\nKhoản 1. Quy định chung về hóa đơn điện tử.\nKhoản 2. Áp dụng cho hộ kinh doanh.\n",
        encoding="utf-8",
    )
    rag_dir = tmp_path / "rag"
    monkeypatch.setenv("VECTOR_STORE_DIR", str(rag_dir))
    monkeypatch.setenv("EMBED_MODEL", "fake-embed")

    # run ingest in-process with monkeypatched embeddings factory
    import ingest

    monkeypatch.setattr(ingest, "build_embeddings", lambda model_name: FakeEmbeddings())
    first = ingest.ingest_file(str(source))
    second = ingest.ingest_file(str(source))

    assert first["num_added"] == 2
    assert first["num_skipped"] == 0
    assert second["num_added"] == 0
    assert second["num_skipped"] == 2
    assert (rag_dir / "fake_embed" / "corpus_version").exists()


def test_ingest_summary_includes_model(tmp_path, monkeypatch):
    source = tmp_path / "ND_TEST.txt"
    source.write_text(
        "Điều 1. Phạm vi\nKhoản 1. Nội dung.\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("VECTOR_STORE_DIR", str(tmp_path / "rag"))
    monkeypatch.setenv("EMBED_MODEL", "fake-embed")

    import ingest

    monkeypatch.setattr(ingest, "build_embeddings", lambda model_name: FakeEmbeddings())
    result = ingest.ingest_file(str(source))
    assert result["model"] == "fake-embed"
    assert result["source"] == "ND_TEST"
    assert result["van_ban"] == "ND_TEST"


def test_derive_source_and_van_ban_uses_only_first_heading_or_line():
    import ingest

    repo_path = Path("Sample.md")
    assert ingest.derive_source_and_van_ban(repo_path, "") == ("Sample", "Sample")
    assert ingest.derive_source_and_van_ban(repo_path, "Nội dung đầu tiên\nĐiều 1. Phạm vi") == (
        "Sample",
        "Nội dung đầu tiên",
    )
    assert ingest.derive_source_and_van_ban(repo_path, "# Nghị định 123/2020/NĐ-CP\n\nĐiều 1. Phạm vi") == (
        "Sample",
        "Nghị định 123/2020/NĐ-CP",
    )
    assert ingest.derive_source_and_van_ban(repo_path, "Điều 1. Phạm vi\nNội dung chưa có Khoản.") == (
        "Sample",
        "Sample",
    )
    assert ingest.derive_source_and_van_ban(repo_path, "Điều 1. Phạm vi\nKhoản 1. Nội dung.") == (
        "Sample",
        "Sample",
    )
    assert ingest.derive_source_and_van_ban(repo_path, "Điều 1. Phạm vi\nNội dung.") == (
        "Sample",
        "Sample",
    )


def test_build_embeddings_disables_model_download(monkeypatch):
    captured = {}

    class FakeSentenceTransformer:
        def __init__(self, model_name, cache_folder=None, **kwargs):
            captured["model_name"] = model_name
            captured["cache_folder"] = cache_folder
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=FakeSentenceTransformer))

    import ingest

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ingest.build_embeddings("fake-embed")
    assert captured["local_files_only"] is True


def test_model_slug_punctuation_and_unicode():
    import ingest

    assert ingest.model_slug("fake-embed") == "fake_embed"
    assert ingest.model_slug("BAAI/bge-m3") == "baai_bge_m3"
    assert ingest.model_slug("café") == "café"
    assert ingest.model_slug("a__b--c") == "a_b_c"


def test_cli_output_json_is_ascii_escaped(monkeypatch, capsys):
    import ingest

    monkeypatch.setattr(
        ingest,
        "ingest_file",
        lambda path: {"source": "x", "van_ban": "hóa đơn", "num_added": 1},
    )
    assert ingest.main(["whatever"]) == 0
    out = capsys.readouterr().out.strip()
    assert out.isascii()
    assert json.loads(out)["van_ban"] == "hóa đơn"


def test_derive_van_ban_from_official_file_name_or_bare_doc_type():
    import ingest

    text = "NGHỊ ĐỊNH\nQUY ĐỊNH VỀ HÓA ĐƠN, CHỨNG TỪ\nĐiều 1. Phạm vi"
    assert ingest.derive_source_and_van_ban(Path("123_2020_ND-CP_445980.docx"), text) == (
        "123_2020_ND-CP_445980",
        "Nghị định 123/2020/NĐ-CP",
    )
    assert ingest.derive_source_and_van_ban(Path("nd123.txt"), text) == (
        "nd123",
        "NGHỊ ĐỊNH QUY ĐỊNH VỀ HÓA ĐƠN, CHỨNG TỪ",
    )


def test_derive_van_ban_of_a_law_or_resolution_from_title_and_file_name():
    import ingest

    law = "LUẬT\nQUẢN LÝ, SỬ DỤNG TÀI SẢN CÔNG\nĐiều 1. Phạm vi"
    assert ingest.derive_source_and_van_ban(Path("15_2017_QH14_322220.docx"), law)[1] == (
        "Luật Quản lý, sử dụng tài sản công số 15/2017/QH14")
    resolution = "NGHỊ QUYẾT\nVỀ CHÍNH SÁCH TÀI KHÓA\nĐiều 1. Quan điểm"
    assert ingest.derive_source_and_van_ban(Path("43_2022_QH15_500776.docx"), resolution)[1] == (
        "Nghị quyết 43/2022/QH15")


def test_reingest_source_larger_than_one_index_batch_skips_everything(tmp_path, monkeypatch):
    # index() works in batches of 100; a source spanning batches must not be
    # deleted and re-added by per-batch cleanup.
    source = tmp_path / "ND_BIG.txt"
    body = "\n".join(f"{k}. Nội dung khoản số {k} về hóa đơn." for k in range(1, 151))
    source.write_text(f"Điều 1. Phạm vi\n{body}\n", encoding="utf-8")
    monkeypatch.setenv("VECTOR_STORE_DIR", str(tmp_path / "rag"))
    monkeypatch.setenv("EMBED_MODEL", "fake-embed")

    import ingest

    monkeypatch.setattr(ingest, "build_embeddings", lambda model_name: FakeEmbeddings())
    first = ingest.ingest_file(str(source))
    second = ingest.ingest_file(str(source))

    assert first["num_added"] == 150
    assert (second["num_added"], second["num_deleted"], second["num_skipped"]) == (0, 0, 150)


AMENDING_DOC = (
    "NGHỊ ĐỊNH\n"
    "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 9/2020/NĐ-CP\n"
    "1. Sửa đổi, bổ sung khoản 2 Điều 1 như sau:\n“2. Nội dung mới.”\n"
    "Điều 2. Hiệu lực thi hành\n1. Có hiệu lực từ ngày ký.\n"
)


def _ingest_with_fakes(tmp_path, monkeypatch, source):
    monkeypatch.setenv("VECTOR_STORE_DIR", str(tmp_path / "rag"))
    monkeypatch.setenv("EMBED_MODEL", "fake-embed")
    import ingest

    monkeypatch.setattr(ingest, "build_embeddings", lambda model_name: FakeEmbeddings())
    return ingest.ingest_file(str(source))


def _store_docs(rag_dir, slug="fake_embed"):
    import ingest

    vs = ingest._load_or_create_faiss(rag_dir / slug, ingest._as_embeddings(FakeEmbeddings()))
    return {d.metadata["chunk_id"]: d.metadata for d in vs.docstore._dict.values()}


def test_ingest_attaches_amendment_metadata_only_to_amending_khoan(tmp_path, monkeypatch):
    source = tmp_path / "10_2025_ND-CP_2.txt"
    source.write_text(AMENDING_DOC, encoding="utf-8")
    _ingest_with_fakes(tmp_path, monkeypatch, source)

    meta = _store_docs(tmp_path / "rag")
    assert meta["10_2025_ND-CP_2:1:1"]["sua_doi_van_ban"] == "9/2020/NĐ-CP"
    assert meta["10_2025_ND-CP_2:1:1"]["sua_doi"] == [
        {"dieu": "1", "khoan": "2", "diem": None, "loai": "sua_doi"}
    ]
    assert "sua_doi" not in meta["10_2025_ND-CP_2:2:1"]
    assert "sua_doi_van_ban" not in meta["10_2025_ND-CP_2:2:1"]


def test_reingest_plain_doc_after_feature_skips_all(tmp_path, monkeypatch):
    # Plain decrees must keep their pre-feature metadata hash, so nothing re-embeds.
    source = tmp_path / "ND_TEST.txt"
    source.write_text("Điều 1. Phạm vi\n1. Quy định chung.\n2. Áp dụng.\n", encoding="utf-8")
    first = _ingest_with_fakes(tmp_path, monkeypatch, source)
    second = _ingest_with_fakes(tmp_path, monkeypatch, source)

    assert second["num_skipped"] == second["chunks"] == first["num_added"]
    assert second["num_added"] == 0
    assert all("sua_doi" not in m and "sua_doi_van_ban" not in m for m in _store_docs(tmp_path / "rag").values())


def test_build_documents_plain_metadata_keys_unchanged():
    # Same keys as before the feature => same record-manager hash for NĐ 123.
    import ingest

    chunk = {"chunk_id": "s:1:1", "source": "s", "van_ban": "v", "dieu": "1", "ten_dieu": "t", "khoan": "1", "text": "x"}
    (doc,) = ingest._build_documents([chunk])
    assert set(doc.metadata) == {"chunk_id", "source", "van_ban", "dieu", "ten_dieu", "khoan", "extra"}


def test_remove_source_deletes_only_that_source(tmp_path, monkeypatch):
    old = tmp_path / "ND_OLD.txt"
    old.write_text("Điều 1. Cũ\n1. Khoản cũ một.\n2. Khoản cũ hai.\n", encoding="utf-8")
    new = tmp_path / "ND_NEW.txt"
    new.write_text("Điều 1. Mới\n1. Khoản mới một.\n", encoding="utf-8")
    _ingest_with_fakes(tmp_path, monkeypatch, old)
    v_before = _ingest_with_fakes(tmp_path, monkeypatch, new)["corpus_version"]

    import ingest

    result = ingest.remove_source("ND_OLD")
    docs = _store_docs(tmp_path / "rag")
    assert result["num_deleted"] == 2 and result["corpus_version"] == v_before + 1
    assert {m["source"] for m in docs.values()} == {"ND_NEW"}
    assert ingest.remove_source("ND_OLD")["num_deleted"] == 0  # idempotent
    # re-ingesting the removed file adds it back (record manager forgot it too)
    assert _ingest_with_fakes(tmp_path, monkeypatch, old)["num_added"] == 2
