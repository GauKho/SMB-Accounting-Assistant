from core.schemas import CheckResult, Entry, Invoice, InvoiceLine


def test_invoice_schema_defaults_and_roundtrip():
    invoice = Invoice(
        seller_name="Cong ty A",
        seller_tax_id="0101234567",
        invoice_number="INV-001",
        invoice_date="2026-01-15",
        subtotal=100000,
        vat_amount=10000,
        total_amount=110000,
        lines=[InvoiceLine(description="Hang hoa", quantity=1, unit_price=100000, amount=100000, vat_rate=0.1)],
    )
    data = invoice.model_dump()
    assert data["currency"] == "VND"
    assert data["lines"][0]["description"] == "Hang hoa"
    assert Invoice.model_validate(data).total_amount == 110000


def test_check_result_and_entry_shapes():
    check = CheckResult(code="TOTAL_MATCH", failed=False, severity="review", detail=None)
    entry = Entry(category="dien", amount=110000, vat_amount=10000, entry_date="2026-01-15", vendor="Cong ty A")
    assert check.severity == "review"
    assert entry.version == 1
    assert entry.idempotency_key is None
