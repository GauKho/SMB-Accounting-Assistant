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
