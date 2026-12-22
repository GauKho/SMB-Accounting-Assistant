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
from core.images import MAX_IMAGE_PIXELS, load_image
from core.vlm_invoice import VLM_PROMPT, parse_vlm_output
from core.schemas import Invoice
from logs import tool_log

mcp = FastMCP("invoice", log_level="WARNING")

settings = Settings(_env_file=None)


_vlm = None


def _reader():
    """VLM nap luoi: import servers.invoice khong keo theo torch."""
    global _vlm
    if _vlm is None:
        from servers.vlm_reader import VlmReader
        _vlm = VlmReader(settings)
    return _vlm


def _render_page_one(data: bytes):
    import pypdfium2 as pdfium

    scale = 150 / 72
    try:
        page = pdfium.PdfDocument(data)[0]
        w, h = page.get_size()
        if w * h * scale * scale > MAX_IMAGE_PIXELS:
            raise DomainError("FILE_TOO_LARGE", f"trang PDF {int(w)}x{int(h)} pt qua lon de render")
        return page.render(scale=scale).to_pil().convert("RGB")
    except DomainError:
        raise
    except Exception as exc:
        raise DomainError("UNREADABLE", "khong render duoc trang 1 cua PDF") from exc


def extract_from_bytes(data: bytes, settings: Settings, reader) -> dict:
    """xml -> PDF lop chu -> PDF scan (trang 1) -> anh. VLM chi chay cho hai nguon cuoi."""
    kind = sniff(data)
    if kind == "other":
        raise DomainError("UNREADABLE", "khong nhan dang dinh dang file (XML, PDF, JPEG, PNG)")
    if kind == "xml":
        invoice, source = parse_einvoice_xml(data), "xml"
    elif kind == "pdf" and (invoice := parse_pdf_text(data, max_pages=settings.pdf_max_pages)) is not None:
        source = "pdf_text"
    else:
        source = "pdf_scan" if kind == "pdf" else "image"
        image = _render_page_one(data) if kind == "pdf" else load_image(data)
        invoice = parse_vlm_output(reader.read(image, VLM_PROMPT), source, settings.shop_tax_id)
    invoice.sha256 = hashlib.sha256(data).hexdigest()
    return {"invoice": invoice.model_dump(), "meta": {"source": source, "n_items": len(invoice.lines)}}


@mcp.tool()
def extract_invoice(file_uri: str) -> dict:
    """Trich xuat hoa don tu file trong FileStore (URI `local:` hoac `supabase:<sha256><suffix>`).

    Chi chap nhan URI do FileStore cap (ten file dang `<64 hex><.suffix>`).
    File qua `max_file_mb` -> FILE_TOO_LARGE. sniff = `other` -> UNREADABLE. Anh JPEG/PNG va PDF
    khong co lop chu -> doc bang VLM tren may (VLM_UNAVAILABLE neu model chua san sang). Tra `{'invoice': ..., 'meta': {'source', 'n_items'}}`.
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

        return extract_from_bytes(data, settings, _reader())


@mcp.tool()
def validate_invoice(invoice: dict) -> list[dict]:
    """Chay 8 luat kiem tra ke toan tren dict hoa don, tra list CheckResult dict."""
    with tool_log("validate_invoice"):
        invoice_obj = Invoice.model_validate(invoice)
        checks = validate_rules(invoice_obj, today=date.today(), settings=settings)
        return [c.model_dump() for c in checks]


if __name__ == "__main__":
    # Windows: loading C-extension DLLs (numpy, scipy, torch) inside a tool call, once the stdio server is
    # running, hangs forever. Import the VLM libraries before serving (~7 s); model weights stay lazy.
    from servers.vlm_reader import preload_libraries

    preload_libraries()

    mcp.run()
