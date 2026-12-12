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
    confidence: float = 0.0


class Invoice(BaseModel):
    seller_name: str | None = None
    seller_tax_id: str | None = None
    buyer_name: str | None = None
    buyer_tax_id: str | None = None
    invoice_number: str | None = None
    invoice_date: str | None = None  # ISO YYYY-MM-DD
    currency: str = "VND"
    subtotal: int | None = None
    vat_amount: int | None = None
    total_amount: int | None = None
    lines: list[InvoiceLine] = Field(default_factory=list)
    source_uri: str | None = None
    sha256: str | None = None
    confidence: float = 0.0
    notes: str | None = None


class CheckResult(BaseModel):
    code: str
    failed: bool
    severity: Literal["review", "reject"]
    detail: str | None = None


class Entry(BaseModel):
    id: str | None = None
    invoice_id: str | None = None
    category: str
    amount: int
    vat_amount: int | None = None
    entry_date: str
    vendor: str | None = None
    version: int = 1
    idempotency_key: str | None = None
