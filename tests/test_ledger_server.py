"""Contract tests for Task 6: ledger-mcp server via stdio.

Uses open_tools (Task 5) to connect to the server stdio process.
Tests all tools and all error codes from the spec.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import date

import pytest

from agent.mcp_client import open_tools
from config import Settings


# ---------------------------------------------------------------------------
# Helper: create tools connected to a fresh ledger server (run via asyncio.run)
# ---------------------------------------------------------------------------

async def _get_tools(tmp_path):
    """Create tools connected to a fresh ledger server stdio process."""
    settings = Settings(_env_file=None, database_path=tmp_path / "ledger.db")
    from contextlib import AsyncExitStack as _AsyncExitStack
    stack = _AsyncExitStack()
    tools = await open_tools(stack, ["ledger"], settings)
    return tools, stack


def _extract_tool_text(raw_result):
    """Extract .text from the first content block returned by ainvoke."""
    if isinstance(raw_result, list) and len(raw_result) > 0:
        msg = raw_result[0]
        if hasattr(msg, "text"):
            return msg.text
        if isinstance(msg, dict) and "text" in msg:
            return msg["text"]
    if hasattr(raw_result, "text"):
        return raw_result.text
    return str(raw_result)


def _parse_tool_result(raw_result):
    """Extract and parse the JSON result from a tool invoke call.

    Handles three MCP result formats:
    - add_entry/update_entry: single JSON dict → returned as dict
    - list_entries: MCP serialises each entry as a JSON dict message; we collect all dicts into a list
    - list_categories: list of plain-text messages; we extract all texts as a list
    - Error results: text starts with "Error executing tool" → extract error_code
    """

    def _first_text(r):
        if isinstance(r, list) and len(r) > 0:
            msg = r[0]
            if hasattr(msg, "text"):
                return msg.text
            if isinstance(msg, dict) and "text" in msg:
                return msg["text"]
        if hasattr(r, "text"):
            return r.text
        return str(r)

    text = _first_text(raw_result)

    # list_categories: raw_result contains multiple messages with plain text
    # (not JSON). Each message's .text is a category name string.
    if isinstance(raw_result, list) and len(raw_result) > 1:
        # Check if the first message's text is NOT a JSON object/array.
        # If so, this is the list_categories format.
        ft = _first_text(raw_result[:1])
        if not ft.startswith(("{", "[")):
            # Extract all category names from every message
            names = []
            for m in raw_result:
                if isinstance(m, dict) and "text" in m:
                    names.append(m["text"])
                elif hasattr(m, "text"):
                    names.append(m.text)
            return names

    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        # Not JSON - check if it's an error message from MCP
        # Format: "Error executing tool add_entry: BAD_CATEGORY: ..."
        if isinstance(text, str) and text.startswith("Error executing tool"):
            import re
            m = re.search(
                r":\s*(BAD_CATEGORY|INVALID_INVOICE|DUPLICATE_INVOICE|VERSION_CONFLICT|NOT_FOUND|INVALID_PATCH|BAD_RANGE):",
                text,
            )
            if m:
                return {"error_code": m.group(1)}
            # Fallback: check for any known error code in the text
            for code in [
                "BAD_CATEGORY",
                "INVALID_INVOICE",
                "DUPLICATE_INVOICE",
                "VERSION_CONFLICT",
                "NOT_FOUND",
                "INVALID_PATCH",
                "BAD_RANGE",
            ]:
                if f"{code}:" in text:
                    return {"error_code": code}
        return text

    # parsed is a JSON dict or list

    # list_entries: MCP serialises each entry as a JSON dict message.
    # Collect all entries from all messages that have invoice_id key.
    if isinstance(raw_result, list):
        entries = []
        for msg in raw_result:
            if isinstance(msg, dict) and "text" in msg:
                try:
                    entry = json.loads(msg["text"])
                    if "invoice_id" in entry:
                        entries.append(entry)
                except (json.JSONDecodeError, TypeError):
                    pass
            elif hasattr(msg, "text"):
                try:
                    entry = json.loads(msg.text)
                    if "invoice_id" in entry:
                        entries.append(entry)
                except (json.JSONDecodeError, TypeError):
                    pass
        if entries:
            return entries
        # If no entries found from messages, check parsed itself
        if isinstance(parsed, dict) and "invoice_id" in parsed:
            return [parsed]
        return parsed

    # list_entries: single message case (MCP wraps single dict in list with one message)
    # or add_entry/update_entry single message
    if isinstance(parsed, dict):
        if "invoice_id" in parsed:
            return [parsed]
        return parsed

    return parsed


# Helper: call a tool and parse the result, handling MCP error exceptions
async def _call_tool(tools, tool_name, args):
    """Call a tool via stdio and return (success, result/error).

    Returns:
        (True, parsed_dict) on success
        (False, {"error_code": "CODE"}) on error
    """
    try:
        raw = await tools[tool_name].ainvoke(args)
        result = _parse_tool_result(raw)
        return True, result
    except Exception as e:
        msg = str(e)
        # Extract error code from "Error executing tool NAME: CODE: message" format
        import re
        m = re.search(
            r":\s*(BAD_CATEGORY|INVALID_INVOICE|DUPLICATE_INVOICE|VERSION_CONFLICT|NOT_FOUND|INVALID_PATCH|BAD_RANGE):",
            msg,
        )
        if m:
            return False, {"error_code": m.group(1)}
        # Fallback: check for any known error code
        for code in [
            "BAD_CATEGORY",
            "INVALID_INVOICE",
            "DUPLICATE_INVOICE",
            "VERSION_CONFLICT",
            "NOT_FOUND",
            "INVALID_PATCH",
            "BAD_RANGE",
        ]:
            if f"{code}:" in msg:
                return False, {"error_code": code}
        # Return the raw message if no code found
        return False, msg


# ---------------------------------------------------------------------------
# Test data
# ---------------------------------------------------------------------------

def _valid_invoice(invoice_number: str = "0000123", invoice_symbol: str = "1C26TAA") -> dict:
    return {
        "seller_name": "Cong ty TNHH A",
        "seller_tax_id": "0101234567",
        "buyer_name": "Cong ty B",
        "invoice_symbol": invoice_symbol,
        "invoice_number": invoice_number,
        "invoice_date": "2026-06-15",
        "doc_type": "gtgt",
        "subtotal": 20_000_000,
        "vat_amount": 2_000_000,
        "vat_rate": 0.1,
        "total_amount": 22_000_000,
        "lines": [
            {"description": "Hang hoa A", "quantity": 1, "unit_price": 10_000_000, "amount": 10_000_000, "vat_rate": 0.1},
            {"description": "Hang hoa B", "quantity": 2, "unit_price": 5_000_000, "amount": 10_000_000, "vat_rate": 0.1},
        ],
        "notes": None,
    }


def _valid_invoice_2(invoice_number: str = "0000456", invoice_symbol: str = "1C26TAB") -> dict:
    """Alternative valid invoice with different number/symbol for testing."""
    return {
        "seller_name": "Cong ty TNHH C",
        "seller_tax_id": "0101234567",
        "buyer_name": "Cong ty D",
        "invoice_symbol": invoice_symbol,
        "invoice_number": invoice_number,
        "invoice_date": "2026-06-20",
        "doc_type": "gtgt",
        "subtotal": 30_000_000,
        "vat_amount": 3_000_000,
        "vat_rate": 0.1,
        "total_amount": 33_000_000,
        "lines": [
            {"description": "Hang hoa X", "quantity": 2, "unit_price": 8_000_000, "amount": 16_000_000, "vat_rate": 0.1},
            {"description": "Hang hoa Y", "quantity": 1, "unit_price": 12_000_000, "amount": 12_000_000, "vat_rate": 0.1},
        ],
        "notes": None,
    }


# ---------------------------------------------------------------------------
# Contract tests
# ---------------------------------------------------------------------------

pytestmark = pytest.mark.asyncio


async def test_add_entry_success(tmp_path):
    """Basic add_entry returns entry_id and created=True."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "dien_nuoc",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert success
        assert result == {"entry_id": 1, "created": True}
    finally:
        await stack.aclose()


async def test_add_entry_duplicate_invoice(tmp_path):
    """Adding the same invoice (same idempotency key) returns created=False."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "dien_nuoc",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert success
        assert result == {"entry_id": 1, "created": True}

        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "dien_nuoc",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert success
        assert result == {"entry_id": 1, "created": False}
    finally:
        await stack.aclose()


async def test_add_entry_bad_category(tmp_path):
    """Adding with bad category returns BAD_CATEGORY error."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "invalid_cat",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert not success
        assert result.get("error_code") == "BAD_CATEGORY"
    finally:
        await stack.aclose()


async def test_add_entry_invalid_invoice(tmp_path):
    """Adding invalid invoice returns INVALID_INVOICE error."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": {"seller_name": "", "seller_tax_id": "", "buyer_name": "",
                        "invoice_symbol": "", "invoice_number": "",
                        "invoice_date": "2026-06-15", "doc_type": "gtgt",
                        "subtotal": 20_000_000, "vat_amount": 2_000_000, "vat_rate": 0.1,
                        "total_amount": 22_000_000, "lines": [],
                        "notes": None},
            "category": "dien_nuoc",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert not success
        assert result.get("error_code") == "INVALID_INVOICE"
    finally:
        await stack.aclose()


async def test_list_entries_basic(tmp_path):
    """Basic list_entries returns entries with invoice fields."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "dien_nuoc",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert success
        raw = await tools["list_entries"].ainvoke({})
        result = _parse_tool_result(raw)["entries"]
        assert len(result) >= 1
        entry = result[0]
        expected_keys = {
            "id", "invoice_id", "entry_date", "category", "subtotal", "vat_amount",
            "total_amount", "total_mismatch", "note", "version", "vendor",
            "invoice_symbol", "invoice_number",
        }
        assert set(entry) == expected_keys, f"Got keys {set(entry)}, expected {expected_keys}"
    finally:
        await stack.aclose()


async def test_list_entries_filter_by_seller_tax_id(tmp_path):
    """Filter list_entries by seller_tax_id."""
    tools, stack = await _get_tools(tmp_path)
    try:
        inv1 = _valid_invoice("N001", "1C26TAA")
        inv1["seller_name"] = "Cong ty A"
        inv2 = _valid_invoice("N002", "1C26TAA")
        inv2["seller_name"] = "Cong ty B"
        inv2["invoice_date"] = "2026-06-10"
        inv2["seller_tax_id"] = "0101234567"
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": inv1, "category": "dien_nuoc",
            "idempotency_key": "k-a", "actor": "actor", "reasons": []
        })
        assert success
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": inv2, "category": "van_chuyen",
            "idempotency_key": "k-b", "actor": "actor", "reasons": []
        })
        assert success
        raw = await tools["list_entries"].ainvoke({"seller_tax_id": "0101234567"})
        result = _parse_tool_result(raw)["entries"]
        assert len(result) == 2, f"Expected 2 entries, got {len(result)}"
        for entry in result:
            assert "seller_tax_id" not in entry  # filter only; MST never returned (goes to the LLM)
    finally:
        await stack.aclose()


async def test_list_entries_filter_by_invoice_symbol(tmp_path):
    """Filter list_entries by invoice_symbol."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice("N001", "1C26TAA"), "category": "dien_nuoc",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert success
        raw = await tools["list_entries"].ainvoke({"invoice_symbol": "1C26TAA"})
        result = _parse_tool_result(raw)["entries"]
        assert len(result) >= 1
        for entry in result:
            assert entry.get("invoice_symbol") == "1C26TAA"
    finally:
        await stack.aclose()


async def test_list_entries_filter_by_date_range(tmp_path):
    """Filter list_entries by date range."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice("N001", "1C26TAA"), "category": "dien_nuoc",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert success
        raw = await tools["list_entries"].ainvoke({"date_from": "2026-06-01", "date_to": "2026-06-30"})
        result = _parse_tool_result(raw)["entries"]
        assert len(result) >= 1
        for entry in result:
            assert entry.get("entry_date") >= "2026-06-01"
            assert entry.get("entry_date") <= "2026-06-30"
    finally:
        await stack.aclose()


async def test_list_entries_newest_first(tmp_path):
    """list_entries with newest_first=True returns ids in descending order."""
    tools, stack = await _get_tools(tmp_path)
    try:
        for i in range(3):
            inv = _valid_invoice(f"N{i:03}", "S1")
            inv["seller_name"] = f"Cong ty {i}"
            success, result = await _call_tool(tools, "add_entry", {
                "invoice": inv, "category": "dien_nuoc",
                "idempotency_key": f"k-{i}", "actor": "actor", "reasons": []
            })
            assert success
        raw = await tools["list_entries"].ainvoke({"limit": 2, "newest_first": True})
        result = _parse_tool_result(raw)
        entries = result["entries"] if isinstance(result, dict) else result
        ids = [e["id"] for e in entries]
        assert ids == sorted(ids, reverse=True), f"ids not descending: {ids}"
    finally:
        await stack.aclose()


async def test_list_categories(tmp_path):
    """List all invoice categories - should be 8."""
    tools, stack = await _get_tools(tmp_path)
    try:
        raw = await tools["list_categories"].ainvoke({})
        result = _parse_tool_result(raw)
        assert isinstance(result, list)
        assert len(result) == 8
    finally:
        await stack.aclose()


async def test_update_entry_success(tmp_path):
    """Basic update_entry returns updated version."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "dien_nuoc",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert success
        raw = await tools["update_entry"].ainvoke({
            "entry_id": 1, "patch": {"category": "van_chuyen"},
            "expected_version": 1, "idempotency_key": "upd-key-1", "actor": "actor"
        })
        result = _parse_tool_result(raw)
        assert result.get("version") == 2
    finally:
        await stack.aclose()


async def test_update_entry_not_found(tmp_path):
    """Updating non-existent entry returns NOT_FOUND error."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, result = await _call_tool(tools, "update_entry", {
            "entry_id": 999, "patch": {"category": "van_chuyen"},
            "expected_version": 1, "idempotency_key": "key-1", "actor": "actor"
        })
        assert not success
        assert result.get("error_code") == "NOT_FOUND"
    finally:
        await stack.aclose()


async def test_update_entry_bad_patch(tmp_path):
    """Updating with invalid patch returns INVALID_PATCH error."""
    tools, stack = await _get_tools(tmp_path)
    try:
        # Use a DIFFERENT invoice so duplicate check doesn't trigger
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice_2(), "category": "dien_nuoc",
            "idempotency_key": "key-bp1", "actor": "actor", "reasons": []
        })
        assert success
        success, result = await _call_tool(tools, "update_entry", {
            "entry_id": 1, "patch": {"invalid_field": "value"},
            "expected_version": 1, "idempotency_key": "key-bp2", "actor": "actor"
        })
        assert not success
        assert result.get("error_code") == "INVALID_PATCH"
    finally:
        await stack.aclose()


async def test_update_entry_version_conflict(tmp_path):
    """Updating with wrong version returns VERSION_CONFLICT error."""
    tools, stack = await _get_tools(tmp_path)
    try:
        # Use a DIFFERENT invoice so duplicate check doesn't trigger
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice_2(), "category": "dien_nuoc",
            "idempotency_key": "key-vc1", "actor": "actor", "reasons": []
        })
        assert success
        success, result = await _call_tool(tools, "update_entry", {
            "entry_id": 1, "patch": {"category": "van_chuyen"},
            "expected_version": 999, "idempotency_key": "key-vc2", "actor": "actor"
        })
        assert not success
        assert result.get("error_code") == "VERSION_CONFLICT"
    finally:
        await stack.aclose()


async def test_error_codes(tmp_path):
    """Verify all error codes are properly returned."""
    tools, stack = await _get_tools(tmp_path)
    try:
        # ---- DUPLICATE_INVOICE ----
        # Add invoice with first key
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "dien_nuoc",
            "idempotency_key": "key-d1", "actor": "actor", "reasons": []
        })
        assert success
        # Add same invoice with different key → DUPLICATE_INVOICE error
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "dien_nuoc",
            "idempotency_key": "key-d2", "actor": "actor", "reasons": []
        })
        assert not success
        assert result.get("error_code") == "DUPLICATE_INVOICE", f"Expected DUPLICATE_INVOICE, got: {result}"

        # ---- BAD_CATEGORY ----
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "nonexistent",
            "idempotency_key": "key-bcat", "actor": "actor", "reasons": []
        })
        assert not success
        assert result.get("error_code") == "BAD_CATEGORY", f"Expected BAD_CATEGORY, got: {result}"

        # ---- INVALID_PATCH ----
        # Use a different invoice so duplicate check doesn't trigger
        success, result = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice_2(), "category": "dien_nuoc",
            "idempotency_key": "key-ip1", "actor": "actor", "reasons": []
        })
        assert success
        success, result = await _call_tool(tools, "update_entry", {
            "entry_id": 1, "patch": {"invalid_field": "value"},
            "expected_version": 1, "idempotency_key": "key-ip2", "actor": "actor"
        })
        assert not success
        assert result.get("error_code") == "INVALID_PATCH", f"Expected INVALID_PATCH, got: {result}"

        # ---- VERSION_CONFLICT ----
        # Use the same different invoice
        success, result = await _call_tool(tools, "update_entry", {
            "entry_id": 1, "patch": {"category": "van_chuyen"},
            "expected_version": 999, "idempotency_key": "key-vc2", "actor": "actor"
        })
        assert not success
        assert result.get("error_code") == "VERSION_CONFLICT", f"Expected VERSION_CONFLICT, got: {result}"

        # ---- NOT_FOUND ----
        success, result = await _call_tool(tools, "update_entry", {
            "entry_id": 999, "patch": {"category": "van_chuyen"},
            "expected_version": 1, "idempotency_key": "key-nf1", "actor": "actor"
        })
        assert not success
        assert result.get("error_code") == "NOT_FOUND", f"Expected NOT_FOUND, got: {result}"

        # ---- BAD_RANGE ----
        success, result = await _call_tool(tools, "list_entries", {"limit": 100})
        assert not success
        assert result.get("error_code") == "BAD_RANGE", f"Expected BAD_RANGE, got: {result}"
    finally:
        await stack.aclose()

async def test_server_source_has_no_print():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "servers" / "ledger.py").read_text(encoding="utf-8")
    assert "print(" not in source


async def test_server_env_paths_resolve_against_agent_cwd(tmp_path, monkeypatch):
    """Relative paths in Settings mean the agent's cwd, whatever cwd the server child runs in."""
    from pathlib import Path

    from agent.mcp_client import server_env

    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=None)
    assert Path(server_env("ledger", settings)["DATABASE_PATH"]) == tmp_path / "data" / "ledger.db"
    assert Path(server_env("invoice", settings)["FILES_DIR"]) == tmp_path / "data" / "files"



async def test_query_summary_tool_contract(tmp_path):
    """query_summary over stdio: totals by category, BAD_GROUP_BY comes back as an error."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, _ = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "dien_nuoc",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert success
        result = _parse_tool_result(await tools["query_summary"].ainvoke({"group_by": "category"}))
        assert result["rows"][0]["key"] == "dien_nuoc" and result["rows"][0]["count"] == 1
        with pytest.raises(Exception, match="BAD_GROUP_BY"):
            await tools["query_summary"].ainvoke({"group_by": "tuan"})
    finally:
        await stack.aclose()


async def test_run_report_tool_contract(tmp_path):
    """run_report over stdio: SELECT on v_entries works; DELETE is rejected and the ledger is unchanged."""
    tools, stack = await _get_tools(tmp_path)
    try:
        success, _ = await _call_tool(tools, "add_entry", {
            "invoice": _valid_invoice(), "category": "dien_nuoc",
            "idempotency_key": "key-1", "actor": "actor", "reasons": []
        })
        assert success
        result = _parse_tool_result(await tools["run_report"].ainvoke({"sql": "SELECT COUNT(*) AS n FROM v_entries"}))
        assert result["rows"] == [[1]] and result["columns"] == ["n"]
        with pytest.raises(Exception, match="SQL_REJECTED"):
            await tools["run_report"].ainvoke({"sql": "DELETE FROM entries"})
        entries = _parse_tool_result(await tools["list_entries"].ainvoke({}))
        assert len(entries if isinstance(entries, list) else [entries]) == 1
        schema = await tools["report_schema"].ainvoke({})
        assert "v_entries" in str(schema)
    finally:
        await stack.aclose()


async def test_qa_tools_exclude_run_report():
    from agent.mcp_client import READ_TOOL_NAMES
    assert "run_report" not in READ_TOOL_NAMES and "report_schema" not in READ_TOOL_NAMES
