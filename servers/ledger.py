"""Ledger MCP server (stdio): add_entry, update_entry, list_entries, query_summary, list_categories,
run_report, report_schema.

Run: python -m servers.ledger
"""

from __future__ import annotations

import os
from datetime import date

os.environ.setdefault("SERVICE_NAME", "ledger-mcp")

from mcp.server.fastmcp import FastMCP

from core.schemas import Invoice
from core.ledger import Ledger
from core.db import connect, ensure_schema
from core import report_db
from config import Settings
from logs import tool_log

mcp = FastMCP("ledger", log_level="WARNING")


_ledger: Ledger | None = None


def _get_ledger() -> Ledger:
    """One connection for the server's lifetime; schema ensured once."""
    global _ledger
    if _ledger is None:
        settings = Settings(_env_file=None)  # only DATABASE_PATH + thresholds from SERVER_ENV
        conn = connect(settings.database_path)
        ensure_schema(conn)
        _ledger = Ledger(conn, today=date.today, settings=settings)
    return _ledger


@mcp.tool()
@tool_log("add_entry")
def add_entry(invoice: dict, category: str, idempotency_key: str, actor: str, reasons: list[str] = []) -> dict:
    """Add a new invoice entry."""
    inv = Invoice.model_validate(invoice)
    ledger = _get_ledger()
    return ledger.add_entry(inv, category, idempotency_key, actor, reasons)


@mcp.tool()
@tool_log("update_entry")
def update_entry(entry_id: int, patch: dict, expected_version: int, idempotency_key: str, actor: str) -> dict:
    """Update an existing entry."""
    return _get_ledger().update_entry(entry_id, patch, expected_version, idempotency_key, actor)


@mcp.tool()
@tool_log("list_entries")
def list_entries(
    vendor: str | None = None,
    seller_tax_id: str | None = None,
    invoice_symbol: str | None = None,
    invoice_number: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 20,
    newest_first: bool = False,
) -> dict:
    """List ledger entries. vendor matches part of the seller name (any case); invoice_number ignores
    leading zeros; dates are YYYY-MM-DD; limit 1..50. newest_first=True lists the latest entries first.
    Returns {"entries": [...], "total": matches before limit}."""
    ledger = _get_ledger()
    return ledger.list_entries(
        vendor=vendor,
        seller_tax_id=seller_tax_id,
        invoice_symbol=invoice_symbol,
        invoice_number=invoice_number,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        newest_first=newest_first,
    )


@mcp.tool()
@tool_log("query_summary")
def query_summary(
    date_from: str | None = None,
    date_to: str | None = None,
    category: str | None = None,
    group_by: str = "none",
) -> dict:
    """Spending totals in integer VND. Dates YYYY-MM-DD (inclusive); category = one name from
    list_categories, or omit it for all categories; group_by one of: none, category, month, vendor.
    Returns {"rows": [{"key", "count", "subtotal", "vat_amount", "total_amount"}], "date_from", "date_to"}."""
    return _get_ledger().query_summary(date_from=date_from, date_to=date_to, category=category, group_by=group_by)


@mcp.tool()
@tool_log("run_report")
def run_report(sql: str) -> dict:
    """Run ONE read-only SELECT on the report views v_entries / v_invoice_items (see report_schema).
    Money column aliases end in _dong, ratio aliases (0-1) end in _ti_le. At most 200 rows.
    Returns {"columns", "rows", "truncated"}; errors SQL_PARSE, SQL_REJECTED, SQL_ERROR, SQL_TIMEOUT."""
    ledger = _get_ledger()  # schema + views exist before the read-only connection opens
    return report_db.run_report(ledger.settings, sql)


@mcp.tool()
@tool_log("report_schema")
def report_schema() -> str:
    """Columns of the report views (names, types, meaning; money in integer VND)."""
    return report_db.report_schema(_get_ledger().settings)


@mcp.tool()
@tool_log("list_categories")
def list_categories() -> list[str]:
    """List all invoice categories."""
    ledger = _get_ledger()
    return ledger.categories()


if __name__ == "__main__":
    mcp.run()