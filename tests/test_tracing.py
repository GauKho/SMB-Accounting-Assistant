"""Langfuse tracing: masking at export and off-without-keys (no network)."""
import json

from config import Settings
from observability import mask_span_attributes, setup_tracing


def test_tracing_off_without_keys():
    assert setup_tracing(Settings(_env_file=None)) is None


def test_mask_span_attributes_masks_tax_ids_in_plain_and_json_values():
    attrs = {
        "langfuse.observation.input": json.dumps({"messages": [{"content": "MST 0312 345 678, SĐT +84901234567"}]}),
        "langfuse.observation.output": json.dumps({"seller_tax_id": "0312345678", "total_amount": 1250000}),
        "langfuse.trace.name": "ledger-turn",
        "gen_ai.prompt.0.content": "ghi hoa don cua MST 0312345678-001",
        "langfuse.observation.usage_details": 12,
    }
    out = mask_span_attributes(attrs)
    blob = json.dumps(out, ensure_ascii=False)
    for digits in ("0312345678", "0312 345 678", "901234567"):
        assert digits not in blob
    assert "1250000" in blob  # money is not a tax id
    assert "langfuse.trace.name" not in out and "langfuse.observation.usage_details" not in out  # unchanged keys not patched
