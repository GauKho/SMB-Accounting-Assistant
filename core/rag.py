"""Pure RAG utilities for Phase 1 regulation retrieval.

No MCP, no model loading, no FAISS index I/O. Functions are deterministic.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_DIEU_RE = re.compile(r"(?m)^Điều\s+(\d+)\s*[.:]\s*(.*?)\s*$")
# Real decrees number khoản as "1. ..." at line start; "Khoản 1." kept for older fixtures.
_KHOAN_RE = re.compile(r"(?m)^[ \t]*(?:Khoản[ \t]+)?(\d+)[ \t]*[.:][ \t]+")
# Appendix of forms after the last Điều is not rule text.
_APPENDIX_RE = re.compile(r"(?m)^[ \t]*PHỤ LỤC\b")
_APPENDIX_HEAD_RE = re.compile(r"(?m)^[ \t]*PHỤ LỤC\b[ \t]*([IVXLA-Z0-9]*)[ \t]*$")
# Fill-in dot leaders mark form templates (tờ khai, thông báo); prose appendices have none.
_FORM_FILL_RE = re.compile(r"\.{5,}|…{2,}")
_POINT_LINE_RE = re.compile(r"(?m)^\s*([a-zđ])\)\s+", re.IGNORECASE)

# Word-like tokens: letters/digits (Unicode), excluding underscore.
_TOKEN_RE = re.compile(r"[^\W_]+", flags=re.UNICODE)


def normalize_text(text: str) -> str:
    """Normalize text to NFC with Unix line endings."""
    normalized = unicodedata.normalize("NFC", text)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    return normalized


def build_chunk_id(
    source: str,
    dieu: str | int,
    khoan: str | int,
    suffix: str | None = None,
) -> str:
    """Build a stable structural chunk ID (no positional counters)."""
    base = f"{source}:{dieu}:{khoan}"
    if suffix is None:
        return base
    suffix_str = str(suffix).strip()
    if not suffix_str:
        return base
    return f"{base}:{suffix_str}"


def tokenize_vi(text: str) -> list[str]:
    """Deterministic Vietnamese-ish tokenizer (unigrams + bigrams).

    Lowercases, normalizes NFC, extracts Unicode word tokens, then emits
    unigrams followed by underscore-joined bigrams.
    """
    normalized = normalize_text(text).lower()
    tokens = _TOKEN_RE.findall(normalized)
    if not tokens:
        return []
    result: list[str] = list(tokens)
    for i in range(len(tokens) - 1):
        result.append(f"{tokens[i]}_{tokens[i + 1]}")
    return result


def iter_dieu(text: str) -> list[tuple[str, str, str]]:
    """Return `(dieu, ten_dieu, body)` in document order.

    Text after `PHỤ LỤC` following the last Điều is excluded, matching
    `split_dieu_khoan`. Input is NFC-normalized with Unix line endings.
    """

    normalized = normalize_text(text)
    dieu_matches = list(_DIEU_RE.finditer(normalized))
    if not dieu_matches:
        return []

    appendix = _APPENDIX_RE.search(normalized, dieu_matches[-1].end())
    text_end = appendix.start() if appendix else len(normalized)

    result: list[tuple[str, str, str]] = []
    for idx, dieu_match in enumerate(dieu_matches):
        dieu_num = dieu_match.group(1)
        ten_dieu = (dieu_match.group(2) or "").strip()
        body_start = dieu_match.end()
        body_end = dieu_matches[idx + 1].start() if idx + 1 < len(dieu_matches) else text_end
        body = normalized[body_start:body_end]
        result.append((dieu_num, ten_dieu, body))
    return result


def split_dieu_khoan(
    text: str,
    *,
    source: str,
    van_ban: str,
    max_chars: int,
) -> list[dict]:
    """Split regulation text into structural chunks by Điều/Khoản.

    Returns list of dicts with keys:
    chunk_id, text, van_ban, dieu, ten_dieu, khoan, source, extra.
    """
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")

    normalized = normalize_text(text)
    chunks: list[dict] = []
    for dieu_num, ten_dieu, body in iter_dieu(normalized):
        khoan_matches = _sequential_khoan_matches(body)
        if khoan_matches:
            for k_idx, khoan_match in enumerate(khoan_matches):
                khoan_num = khoan_match.group(1)
                # Lead-in sentence before khoản 1 ("...được hiểu như sau:") belongs with khoản 1.
                lead_in = "" if k_idx else body[: khoan_match.start()]
                content_end = khoan_matches[k_idx + 1].start() if k_idx + 1 < len(khoan_matches) else len(body)
                raw_content = _normalize_block(lead_in + "\n" + body[khoan_match.end() : content_end])
                if not raw_content:
                    continue
                chunks.extend(
                    _emit_khoan_chunks(
                        source=source,
                        van_ban=van_ban,
                        dieu=dieu_num,
                        ten_dieu=ten_dieu,
                        khoan=khoan_num,
                        content=raw_content,
                        max_chars=max_chars,
                    )
                )
        else:
            # Fallback: Điều without Khoản markers -> emit body as khoan "0".
            raw_content = _normalize_block(body)
            if raw_content:
                chunks.extend(
                    _emit_khoan_chunks(
                        source=source,
                        van_ban=van_ban,
                        dieu=dieu_num,
                        ten_dieu=ten_dieu,
                        khoan="0",
                        content=raw_content,
                        max_chars=max_chars,
                    )
                )

    for ten_pl, title, body in iter_phu_luc(normalized):
        items = _sequential_khoan_matches(body)
        spans = [(m.group(1), body[m.end() : items[i + 1].start() if i + 1 < len(items) else len(body)])
                 for i, m in enumerate(items)] or [("0", body)]
        for muc, part in spans:
            content = _normalize_block(part)
            if content:
                chunks.extend(_emit_khoan_chunks(source=source, van_ban=van_ban, dieu=ten_pl,
                                                 ten_dieu=title, khoan=muc, content=content, max_chars=max_chars))
    return chunks


def iter_phu_luc(text: str) -> list[tuple[str, str, str]]:
    """Return `(ten_phu_luc, title, body)` for prose appendices after the last Điều.

    Form-template appendices (dot-leader fill-ins) are skipped: blank fields are retrieval noise.
    """
    normalized = normalize_text(text)
    dieu_matches = list(_DIEU_RE.finditer(normalized))
    start = dieu_matches[-1].end() if dieu_matches else 0
    heads = list(_APPENDIX_HEAD_RE.finditer(normalized, start))
    result = []
    for idx, head in enumerate(heads):
        end = heads[idx + 1].start() if idx + 1 < len(heads) else len(normalized)
        lines = [line.strip() for line in normalized[head.end() : end].split("\n") if line.strip()]
        if not lines or len(_FORM_FILL_RE.findall("\n".join(lines))) >= 3:
            continue
        title = lines.pop(0).capitalize()
        if lines and lines[0].startswith("(Kèm theo"):
            lines.pop(0)
        result.append((f"Phụ lục {head.group(1)}".strip(), title, "\n".join(lines)))
    return result


def _sequential_khoan_matches(body: str) -> list[re.Match]:
    """Keep only khoản markers numbered 1, 2, 3... in order.

    Out-of-sequence numbers are quoted text (e.g. an amending decree citing
    "2. ..." of another decree) and stay inside the current khoản.
    """
    kept: list[re.Match] = []
    for match in _KHOAN_RE.finditer(body):
        if int(match.group(1)) == len(kept) + 1:
            kept.append(match)
    return kept


def _clean_content(text: str) -> str:
    """Collapse whitespace into a single line."""
    return " ".join(text.split()).strip()


def _normalize_block(text: str) -> str:
    """Normalize whitespace while preserving line breaks for marker detection."""
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    non_empty = [line for line in lines if line]
    return "\n".join(non_empty).strip()


def _make_prefix(van_ban: str, dieu: str, ten_dieu: str, khoan: str) -> str:
    ten_dieu = (ten_dieu or "").strip()
    if dieu.startswith("Phụ lục"):
        muc = f", Mục {khoan}" if khoan != "0" else ""
        return f"{van_ban}, {dieu} ({ten_dieu}){muc}" if ten_dieu else f"{van_ban}, {dieu}{muc}"
    if ten_dieu:
        return f"{van_ban}, Điều {dieu} ({ten_dieu}), Khoản {khoan}"
    return f"{van_ban}, Điều {dieu}, Khoản {khoan}"


def _emit_khoan_chunks(
    *,
    source: str,
    van_ban: str,
    dieu: str,
    ten_dieu: str,
    khoan: str,
    content: str,
    max_chars: int,
) -> list[dict]:
    prefix = _make_prefix(van_ban, dieu, ten_dieu, khoan)
    content_one_line = _clean_content(content)
    full_text = f"{prefix}: {content_one_line}"
    if len(full_text) <= max_chars:
        return [
            _chunk_dict(
                source=source,
                van_ban=van_ban,
                dieu=dieu,
                ten_dieu=ten_dieu,
                khoan=khoan,
                suffix=None,
                text=full_text,
            )
        ]

    # Split using line-preserved content for point-marker detection.
    available = max(80, max_chars - len(prefix) - 2)
    parts = _split_long_text(content, available)
    if not parts:
        parts = [(None, content_one_line)]

    chunks: list[dict] = []
    for suffix, part_text in parts:
        part_text = _clean_content(part_text)
        if not part_text:
            continue
        chunks.append(
            _chunk_dict(
                source=source,
                van_ban=van_ban,
                dieu=dieu,
                ten_dieu=ten_dieu,
                khoan=khoan,
                suffix=suffix,
                text=f"{prefix}: {part_text}",
            )
        )
    return chunks


def _chunk_dict(
    *,
    source: str,
    van_ban: str,
    dieu: str,
    ten_dieu: str,
    khoan: str,
    suffix: str | None,
    text: str,
) -> dict:
    return {
        "chunk_id": build_chunk_id(source, dieu, khoan, suffix),
        "text": text,
        "van_ban": van_ban,
        "dieu": str(dieu),
        "ten_dieu": ten_dieu,
        "khoan": str(khoan),
        "source": source,
        "extra": None,
    }


def _split_long_text(text: str, max_chars: int) -> list[tuple[str | None, str]]:
    """Split text into (suffix, chunk_text) parts when over max_chars.

    Returns a single (None, text) when no split is needed.
    """
    if len(text) <= max_chars:
        return [(None, text)]

    # Try point markers a), b), ...
    point_parts = _split_by_point_markers(text)
    if len(point_parts) > 1:
        parts: list[tuple[str | None, str]] = []
        for letter, part_text in point_parts:
            part_text = part_text.strip()
            if not part_text:
                continue
            if len(part_text) <= max_chars:
                parts.append((letter.lower(), part_text))
            else:
                # Further split by sentence boundaries; keep point letter as prefix.
                sub_parts = _split_by_sentences(part_text, max_chars)
                if len(sub_parts) == 1:
                    parts.append((letter.lower(), sub_parts[0]))
                else:
                    for idx, sub in enumerate(sub_parts):
                        parts.append((f"{letter.lower()}{_suffix_letter(idx)}", sub))
        if parts:
            return _ensure_unique_suffixes(parts)

    # Fallback: sentence boundaries.
    sentence_parts = _split_by_sentences(text, max_chars)
    if len(sentence_parts) <= 1:
        return [(None, text.strip())]
    return [(_suffix_letter(i), part) for i, part in enumerate(sentence_parts)]


def _split_by_point_markers(text: str) -> list[tuple[str, str]]:
    """Split text by point markers like 'a) ...', 'b) ...'.

    Returns list of (letter, text). If no markers found, returns empty list.
    """
    matches = list(_POINT_LINE_RE.finditer(text))
    if not matches:
        return []

    parts: list[tuple[str, str]] = []
    preamble = text[: matches[0].start()].strip()

    for i, match in enumerate(matches):
        letter = match.group(1).lower()
        start = match.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        chunk = text[start:end].strip()
        if i == 0 and preamble:
            # Keep preamble attached to first point to avoid losing content.
            chunk = (preamble + "\n" + chunk).strip()
        parts.append((letter, chunk))

    return parts


def _split_by_sentences(text: str, max_chars: int) -> list[str]:
    """Split text by sentence boundaries, then hard-wrap if needed."""
    raw = re.split(r"(?<=[.!?;])\s+", text.strip())
    sentences = [s.strip() for s in raw if s and s.strip()]
    if not sentences:
        stripped = text.strip()
        return [stripped] if stripped else []

    parts: list[str] = []
    current = ""
    for sentence in sentences:
        if not current:
            candidate = sentence
        else:
            candidate = current + " " + sentence
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                parts.append(current.strip())
                current = sentence
            else:
                # Single sentence longer than max_chars: hard split.
                parts.extend(_hard_split(sentence, max_chars))
                current = ""
    if current:
        if len(current) > max_chars:
            parts.extend(_hard_split(current, max_chars))
        else:
            parts.append(current.strip())

    # Merge a tiny trailing orphan into previous part when possible.
    if len(parts) >= 2 and len(parts[-1]) < max_chars // 4:
        merged = parts[-2] + " " + parts[-1]
        if len(merged) <= max_chars:
            parts = parts[:-2] + [merged]

    return [p for p in parts if p]


def _hard_split(text: str, max_chars: int) -> list[str]:
    """Deterministic hard split on whitespace boundaries."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    parts: list[str] = []
    remaining = text
    while len(remaining) > max_chars:
        cut = remaining.rfind(" ", 0, max_chars + 1)
        if cut < max_chars // 2:
            cut = max_chars
        piece = remaining[:cut].strip()
        if piece:
            parts.append(piece)
        remaining = remaining[cut:].strip()
    if remaining:
        parts.append(remaining)
    return parts


def _suffix_letter(index: int) -> str:
    """Deterministic letter suffix: 0->a, 1->b, ..., 25->z, 26->aa."""
    if index < 0:
        index = 0
    letters: list[str] = []
    n = index
    while True:
        letters.append(chr(ord("a") + (n % 26)))
        n = n // 26 - 1
        if n < 0:
            break
    return "".join(reversed(letters))


def _ensure_unique_suffixes(parts: list[tuple[str | None, str]]) -> list[tuple[str | None, str]]:
    """Ensure suffixes are unique while remaining deterministic."""
    # Check against every suffix already emitted, not per key: a disambiguated "b"+"b"
    # can otherwise collide with a sentence sub-split "bb".
    used: set[str] = set()
    out: list[tuple[str | None, str]] = []
    for suffix, text in parts:
        key = suffix or ""
        candidate = key
        count = 0
        while candidate in used:
            count += 1
            candidate = f"{key}{_suffix_letter(count)}"
        used.add(candidate)
        out.append((candidate or None, text))
    return out

def rrf(*ranked_lists: list[dict], c: int = 60) -> list[dict]:
    """Reciprocal Rank Fusion over ranked lists of dicts keyed by chunk_id.

    Higher fused score means better rank. Deterministic tie-break: first seen.
    """
    if c <= 0:
        raise ValueError("c must be positive")

    scores: dict[str, float] = {}
    items: dict[str, dict[str, Any]] = {}
    first_seen: dict[str, int] = {}
    seen_order = 0

    for ranked in ranked_lists:
        if not ranked:
            continue
        for rank, item in enumerate(ranked, start=1):
            chunk_id = item.get("chunk_id")
            if chunk_id is None:
                continue
            chunk_id = str(chunk_id)
            if chunk_id not in items:
                items[chunk_id] = dict(item)
                first_seen[chunk_id] = seen_order
                seen_order += 1
                scores[chunk_id] = 0.0
            else:
                # Fill missing fields from later occurrences without overriding.
                for key, value in item.items():
                    if key not in items[chunk_id]:
                        items[chunk_id][key] = value
            scores[chunk_id] += 1.0 / (c + rank)

    fused: list[dict] = []
    for chunk_id, item in items.items():
        merged = dict(item)
        merged["rrf_score"] = scores[chunk_id]
        fused.append(merged)

    fused.sort(key=lambda x: (-float(x["rrf_score"]), first_seen.get(str(x.get("chunk_id")), 10**9)))
    return fused
