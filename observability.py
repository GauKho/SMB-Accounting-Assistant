import re
from typing import Any

_SENSITIVE_KEY_PARTS = (
    "mst",
    "tax_id",
    "tax_code",
    "phone",
    "password",
    "secret",
    "api_key",
    "token",
)

# Matches +84 phone-like sequences (e.g. +84901234567, +84 901234567)
_PHONE_RE = re.compile(r"\+84[\d\s\-]{7,15}\d")
# Matches standalone 10- or 13-digit sequences
_DIGIT_RE = re.compile(r"(?<!\d)(\d{13}|\d{12}|\d{10})(?!\d)")  # MST 10/13, so dinh danh 12

_MASK = "***"


def _is_sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def _mask_string(value: str) -> str:
    masked = _PHONE_RE.sub(_MASK, value)
    masked = _DIGIT_RE.sub(_MASK, masked)
    return masked


def redact_pii(data: Any, key: Any = None) -> Any:
    """Return a redacted copy of *data*.

    - If *key* is sensitive, the value is replaced with a stable mask.
    - Dicts/lists/tuples are recursed into (copy, no mutation).
    - Strings are scanned for MST/phone-like patterns.
    - Other values are returned unchanged.
    """
    if _is_sensitive_key(key):
        return _MASK

    if isinstance(data, dict):
        return {k: redact_pii(v, k) for k, v in data.items()}

    if isinstance(data, list):
        return [redact_pii(item, key) for item in data]

    if isinstance(data, tuple):
        return tuple(redact_pii(item, key) for item in data)

    if isinstance(data, str):
        return _mask_string(data)

    return data
