import json
from observability import redact_pii


def test_redact_pii_masks_sensitive_keys_recursively():
    data = {
        "vendor": "ACME",
        "mst_nguoi_ban": "0101234567",
        "nested": {"phone": "+84901234567", "note": "ok"},
        "items": [{"tax_code": "1234567890"}],
    }

    redacted = redact_pii(data)

    assert redacted["vendor"] == "ACME"
    assert redacted["mst_nguoi_ban"] != "0101234567"
    assert redacted["nested"]["phone"] != "+84901234567"
    assert redacted["nested"]["note"] == "ok"
    assert redacted["items"][0]["tax_code"] != "1234567890"


def test_redact_pii_masks_mst_and_phone_patterns_in_strings():
    text = "MST 0101234567 lien he +84901234567"

    redacted = redact_pii(text)

    assert "0101234567" not in redacted
    assert "+84901234567" not in redacted


def test_redact_pii_masks_12_digit_personal_id():
    assert "001099012345" not in redact_pii("cccd 001099012345")


def test_redact_pii_masks_tax_id_keys_even_when_spaced():
    out = redact_pii({"seller_tax_id": "0312 345 678", "buyer_tax_id": "0312345678-001"})
    assert "0312" not in json.dumps(out)
