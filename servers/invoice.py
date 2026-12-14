"""Invoice MCP server (stdio): `extract_invoice` va `validate_invoice`.

Run: python -m servers.invoice

Doc file tu FileStore (FILE_STORE=local|supabase) qua URI `local:|supabase:<sha256><suffix>`, xac dinh
dinh dang boi magic bytes (khong tin duoi file), tra hoa don da trinh tuat
va ket qua 8 luat kiem tra ke toan.
"""

from __future__ import annotations

import hashlib
import os

os.environ.setdefault("SERVICE_NAME", "invoice-mcp")

from datetime import date

from mcp.server.fastmcp import FastMCP

from config import Settings
from core.accounting_rules import validate as validate_rules
from core.einvoice import parse_einvoice_xml, parse_pdf_text, sniff
from core.errors import DomainError
from core.file_store import make_file_store
from core.schemas import Invoice
from logs import tool_log

mcp = FastMCP("invoice", log_level="WARNING")

settings = Settings(_env_file=None)


@mcp.tool()
def extract_invoice(file_uri: str) -> dict:
    """Trich xuat hoa don tu file trong FileStore (URI `local:` hoac `supabase:<sha256><suffix>`).

    Chi chap nhan URI do FileStore cap (ten file dang `<64 hex><.suffix>`).
    File qua `max_file_mb` -> FILE_TOO_LARGE. sniff = `other` hoac PDF khong
    co lop chu -> UNREADABLE. Tra `{'invoice': ..., 'meta': {'source', 'n_items'}}`.
    """
    with tool_log("extract_invoice", file_uri=file_uri):
        store = make_file_store(settings)
        try:
            data = store.read(file_uri)
        except FileNotFoundError as exc:
            raise DomainError(
                "FILE_NOT_ALLOWED", f"file khong ton tai trong store: {file_uri!r}"
            ) from exc

        max_bytes = settings.max_file_mb * 1024 * 1024
        if len(data) > max_bytes:
            raise DomainError(
                "FILE_TOO_LARGE",
                f"file {len(data)} bytes vuot qua gioi han {settings.max_file_mb} MB",
            )

        kind = sniff(data)
        if kind == "other":
            raise DomainError(
                "UNREADABLE", "khong nhan dang dinh dang file (khong phai XML hoac PDF)"
            )

        if kind == "xml":
            invoice = parse_einvoice_xml(data)  # DomainError("UNREADABLE") neu loi
            source = "xml"
        else:
            invoice = parse_pdf_text(data, max_pages=settings.pdf_max_pages)
            if invoice is None:
                raise DomainError(
                    "UNREADABLE", "PDF khong co lop chu (text layer bo hoac qua trang)"
                )
            source = "pdf_text"

        invoice.sha256 = hashlib.sha256(data).hexdigest()
        return {
            "invoice": invoice.model_dump(),
            "meta": {"source": source, "n_items": len(invoice.lines)},
        }


@mcp.tool()
def validate_invoice(invoice: dict) -> list[dict]:
    """Chay 8 luat kiem tra ke toan tren dict hoa don, tra list CheckResult dict."""
    with tool_log("validate_invoice"):
        invoice_obj = Invoice.model_validate(invoice)
        checks = validate_rules(invoice_obj, today=date.today(), settings=settings)
        return [c.model_dump() for c in checks]


if __name__ == "__main__":
    mcp.run()
