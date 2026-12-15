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
_SPACED_ID_RE = re.compile(r"(?<!\d)\d{4} \d{3} \d{3}(?!\d)")  # MST/SDT in o vuong: 0312 345 678

_MASK = "***"


def _is_sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def _mask_string(value: str) -> str:
    masked = _PHONE_RE.sub(_MASK, value)
    masked = _SPACED_ID_RE.sub(_MASK, masked)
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


def mask_span_attributes(attributes) -> dict:
    """Patched copies of the string attributes that contain MST/phone digits; JSON values are masked as JSON."""
    import json

    patch = {}
    for key, value in attributes.items():
        if not isinstance(value, str):
            continue
        try:
            masked = json.dumps(redact_pii(json.loads(value)), ensure_ascii=False)
            changed = masked != json.dumps(json.loads(value), ensure_ascii=False)
        except ValueError:
            masked = _mask_string(value)
            changed = masked != value
        if changed:
            patch[key] = masked
    return patch


def _mask_otel_spans(*, params):
    from langfuse.types import MaskOtelSpansResult, OtelSpanPatch

    patches = {}
    for ident, span in params.spans.items():
        changed = mask_span_attributes(span.attributes or {})
        if changed:
            patches[ident] = OtelSpanPatch(set_attributes=changed)
    return MaskOtelSpansResult(span_patches=patches) if patches else None


def setup_tracing(settings):
    """Langfuse client for this process, or None when keys are missing (tracing off)."""
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return None
    from langfuse import Langfuse  # only when tracing is on

    return Langfuse(public_key=settings.langfuse_public_key, secret_key=settings.langfuse_secret_key,
                    base_url=settings.langfuse_base_url, mask_otel_spans=_mask_otel_spans)
