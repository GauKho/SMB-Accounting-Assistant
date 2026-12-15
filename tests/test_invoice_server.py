"""Contract tests for `servers/invoice.py` (Task 5) — real MCP stdio via `agent.mcp_client.open_tools`.

All invoice data is fake.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import AsyncExitStack
from pathlib import Path

import pytest

from agent.mcp_client import open_tools, tool_error_code
from config import Settings
from core.file_store import LocalFileStore

FIX = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "einvoice"


def _settings(tmp_path, monkeypatch) -> Settings:
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    return Settings(_env_file=None, files_dir=tmp_path / "files")


async def _with_invoice_tools(settings, fn):
    async with AsyncExitStack() as stack:
        tools = await open_tools(stack, ["invoice"], settings)
        return await fn(tools)


def _unwrap(result):
    """Unwrap LangChain MCP content-result into plain Python objects.

    - Single-block result (e.g. extract_invoice): returns the parsed JSON dict.
    - Multi-block result (e.g. validate_invoice): returns list of parsed dicts,
      one per block.
    """
    if isinstance(result, list) and result and isinstance(result[0], dict) and "text" in result[0]:
        n = len(result)
        try:
            first = json.loads(result[0]["text"])
        except Exception:
            first = None
        if first is not None and isinstance(first, dict):
            if n == 1:
                return first  # extract-like: one dict
            else:
                # validate-like: n dicts, one per block
                return [json.loads(b["text"]) for b in result]
        # fallback if parsing failed
        return [json.loads(b["text"]) for b in result]

    # fallback for non-block results
    if isinstance(result, dict) and "text" in result:
        return json.loads(result["text"])
    return result


# ---------------------------------------------------------------- extract ---


@pytest.mark.asyncio
async def test_extract_xml_contract(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    data = (FIX / "valid.xml").read_bytes()
    uri = LocalFileStore(settings.files_dir).save(data, ".xml")
    expected_sha = hashlib.sha256(data).hexdigest()

    async def _call(tools):
        result = _unwrap(await tools["extract_invoice"].ainvoke({"file_uri": uri}))
        assert set(result) == {"invoice", "meta"}
        assert result["meta"]["source"] == "xml"
        assert result["meta"]["n_items"] == 2
        assert result["invoice"]["sha256"] == expected_sha
        return result

    await _with_invoice_tools(settings, _call)


@pytest.mark.asyncio
async def test_extract_pdf_contract(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    data = (FIX / "valid.pdf").read_bytes()
    uri = LocalFileStore(settings.files_dir).save(data, ".pdf")

    async def _call(tools):
        result = _unwrap(await tools["extract_invoice"].ainvoke({"file_uri": uri}))
        assert set(result) == {"invoice", "meta"}
        assert result["meta"]["source"] == "pdf_text"
        assert result["invoice"]["sha256"] == hashlib.sha256(data).hexdigest()

    await _with_invoice_tools(settings, _call)


@pytest.mark.asyncio
async def test_extract_bad_uri_file_not_allowed(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)

    async def _call(tools):
        with pytest.raises(Exception) as excinfo:
            await tools["extract_invoice"].ainvoke({"file_uri": "local:../x.xml"})
        assert tool_error_code(excinfo.value) == "FILE_NOT_ALLOWED"

    await _with_invoice_tools(settings, _call)


@pytest.mark.asyncio
async def test_extract_text_file_unreadable(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    data = b"xin chao, day la mot file van ban thuong khong phai hoa don"
    # save() only accepts .xml/.pdf; plant the file directly so the server's content sniffing is what is tested.
    LocalFileStore(settings.files_dir)
    name = hashlib.sha256(data).hexdigest() + ".txt"
    (Path(settings.files_dir) / name).write_bytes(data)
    uri = f"local:{name}"

    async def _call(tools):
        with pytest.raises(Exception) as excinfo:
            await tools["extract_invoice"].ainvoke({"file_uri": uri})
        assert tool_error_code(excinfo.value) == "UNREADABLE"

    await _with_invoice_tools(settings, _call)


# ---------------------------------------------------------------- validate --


@pytest.mark.asyncio
async def test_validate_contract(tmp_path, monkeypatch):
    settings = _settings(tmp_path, monkeypatch)
    invoice = {
        "seller_name": "Cong ty TNHH Thuong Mai ABC",
        "seller_tax_id": "0101234567",
        "buyer_name": "Cong ty TNHH Dich Vu XYZ",
        "buyer_tax_id": "0765432109",
        "invoice_number": "0000123",
        "invoice_symbol": "1C26TAA",
        "invoice_date": "2026-12-10",
        "subtotal": 30_000_000,
        "vat_amount": 3_000_000,
        "total_amount": 33_000_000,
        "vat_rate": 0.1,
        "lines": [
            {
                "description": "Dich vu thiet ke",
                "quantity": 2.0,
                "unit_price": 10_000_000,
                "amount": 20_000_000,
                "vat_rate": 0.1,
            },
            {
                "description": "Phan mem quan ly",
                "quantity": 1.0,
                "unit_price": 10_000_000,
                "amount": 10_000_000,
                "vat_rate": 0.1,
            },
        ],
    }
    expected_codes = [
        "TOTAL_UNREADABLE",
        "LINE_AMOUNT",
        "TOTAL_MATCH",
        "VAT_MATCH",
        "VAT_RATE_VALID",
        "TAX_ID_FORMAT",
        "DATE_RANGE",
        "REQUIRED_FIELDS",
        "BUYER_INFO",
    ]

    async def _call(tools):
        checks = _unwrap(await tools["validate_invoice"].ainvoke({"invoice": invoice}))
        assert len(checks) == 9
        assert [c["code"] for c in checks] == expected_codes
        return checks

    await _with_invoice_tools(settings, _call)


# ------------------------------------------------------------------ server --


def test_server_source_has_no_print():
    repo = Path(__file__).resolve().parents[1]
    source = (repo / "servers" / "invoice.py").read_text(encoding="utf-8")
    assert "print(" not in source


# ---------------------------------------------------------------- Phase 2b: images (in-process, fake VLM)

import io as _io  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402

from PIL import Image  # noqa: E402

from core.errors import DomainError  # noqa: E402

VLM_JSON = json.dumps({"seller_name": "Cty Mẫu", "seller_tax_id": "9916613186", "invoice_symbol": "1C26TAB",
                       "invoice_number": "29962627", "ngay_text": "Ngày 26 tháng 11 năm 2026", "subtotal": "2.289.000",
                       "vat_amount": "147.930", "total_amount": "2.436.930", "lines": []}, ensure_ascii=False)


class FakeReader:
    def __init__(self, out=VLM_JSON):
        self.out, self.images = out, []

    def read(self, image, prompt):
        self.images.append(image)
        if isinstance(self.out, Exception):
            raise self.out
        return self.out


def _img_bytes(fmt="JPEG") -> bytes:
    buf = _io.BytesIO()
    Image.new("RGB", (60, 80), "white").save(buf, format=fmt)
    return buf.getvalue()


def _extract(data, reader):
    from servers.invoice import extract_from_bytes
    return extract_from_bytes(data, Settings(_env_file=None), reader)


def test_image_goes_to_vlm():
    reader = FakeReader()
    out = _extract(_img_bytes(), reader)
    assert out["meta"]["source"] == "image" and out["invoice"]["total_amount"] == 2436930
    assert len(reader.images) == 1 and reader.images[0].mode == "RGB"


def test_scanned_pdf_renders_page_one():
    reader = FakeReader()
    buf = _io.BytesIO()
    Image.new("RGB", (600, 800), "white").save(buf, format="PDF")
    out = _extract(buf.getvalue(), reader)
    assert out["meta"]["source"] == "pdf_scan" and len(reader.images) == 1


def test_text_pdf_and_xml_never_call_vlm():
    reader = FakeReader()
    for name, source in (("valid.pdf", "pdf_text"), ("valid.xml", "xml")):
        assert _extract((FIX / name).read_bytes(), reader)["meta"]["source"] == source
    assert reader.images == []


def test_vlm_unavailable_keeps_server_usable():
    reader = FakeReader(DomainError("VLM_UNAVAILABLE", "khong co CUDA"))
    with pytest.raises(DomainError) as e:
        _extract(_img_bytes("PNG"), reader)
    assert e.value.code == "VLM_UNAVAILABLE"
    assert _extract((FIX / "valid.xml").read_bytes(), reader)["meta"]["source"] == "xml"


def test_fake_jpg_is_unreadable():
    reader = FakeReader()
    with pytest.raises(DomainError) as e:
        _extract(b"MZ\x90\x00" + b"x" * 100, reader)
    assert e.value.code == "UNREADABLE" and reader.images == []


def test_import_does_not_load_torch():
    code = "import servers.invoice, sys; print('torch' in sys.modules, 'transformers' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=Path(__file__).resolve().parents[1])
    assert out.stdout.strip() == "False False", out.stderr[-500:]


def test_server_env_passes_vlm_settings():
    from agent.mcp_client import server_env
    env = server_env("invoice", Settings(_env_file=None))
    assert env["VLM_MODEL"] == "Qwen/Qwen2-VL-2B-Instruct" and env["VLM_DEVICE"] == "cuda"


def test_scanned_pdf_with_huge_page_is_too_large():
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument.new()
    doc.new_page(14400, 14400)
    buf = _io.BytesIO()
    doc.save(buf)
    reader = FakeReader()
    with pytest.raises(DomainError) as e:
        _extract(buf.getvalue(), reader)
    assert e.value.code == "FILE_TOO_LARGE" and reader.images == []
