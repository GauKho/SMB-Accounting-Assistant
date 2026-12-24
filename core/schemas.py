"""Pydantic schemas for Phase 1/2 invoice and entry contracts.

Pure data models only (no MCP, no model loading, no FAISS index I/O).
Money is integer VND. Dates are ISO strings (YYYY-MM-DD).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class InvoiceLine(BaseModel):
    description: str
    quantity: float | None = None
    unit_price: int | None = None
    amount: int | None = None
    vat_rate: float | None = None
    vat_label: Literal["KCT", "KKKNT"] | None = None
    confidence: float = 0.0


class Invoice(BaseModel):
    seller_name: str | None = None
    seller_tax_id: str | None = None
    buyer_name: str | None = None
    buyer_tax_id: str | None = None
    invoice_number: str | None = None
    invoice_symbol: str | None = None
    invoice_date: str | None = None  # ISO YYYY-MM-DD
    currency: str = "VND"
    doc_type: Literal["gtgt", "ban_le"] = "gtgt"
    subtotal: int | None = None
    vat_amount: int | None = None
    vat_rate: float | None = None
    total_amount: int | None = None
    lines: list[InvoiceLine] = Field(default_factory=list)
    field_conf: dict[str, float] = {}
    source: Literal["xml", "pdf_text", "image", "pdf_scan"] | None = None
    source_uri: str | None = None
    sha256: str | None = None
    confidence: float = 0.0
    notes: str | None = None


KEY_FIELDS = ("seller_tax_id", "invoice_symbol", "invoice_number")
HEADER_FIELDS = (
    "seller_name",
    "seller_tax_id",
    "invoice_symbol",
    "invoice_number",
    "invoice_date",
    "subtotal",
    "vat_amount",
    "total_amount",
)
# what a person reads in place of the field name (review card, reason sentence)
FIELD_LABELS = {"seller_name": "Tên người bán", "seller_tax_id": "Mã số thuế người bán",
                "invoice_symbol": "Ký hiệu hóa đơn", "invoice_number": "Số hóa đơn", "invoice_date": "Ngày hóa đơn",
                "subtotal": "Tiền trước thuế", "vat_amount": "Tiền thuế", "total_amount": "Tổng tiền",
                "category": "Danh mục", "note": "Ghi chú"}


class CheckResult(BaseModel):
    code: str
    failed: bool
    severity: Literal["review", "reject"]
    detail: str | None = None


class Entry(BaseModel):
    id: int | None = None
    invoice_id: int | None = None
    category: str
    subtotal: int
    vat_amount: int
    total_amount: int
    entry_date: str
    vendor: str | None = None
    note: str | None = None
    total_mismatch: bool = False
    version: int = 1


class CategoryPick(BaseModel):
    name: str
    confidence: float
