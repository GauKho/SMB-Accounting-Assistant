"""Pure parsing of Vietnamese amendment/repeal introductions."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal, TypedDict

from core.rag import _sequential_khoan_matches, iter_dieu


class Target(TypedDict):
    dieu: str
    khoan: str | None
    diem: str | None
    loai: Literal["sua_doi", "bo_sung", "bai_bo"]


class Amendment(TypedDict):
    van_ban_dich: str
    targets: list[Target]


VerbType = Literal["sua_doi", "bo_sung", "bai_bo"]
SUA_DOI: VerbType = "sua_doi"
BO_SUNG: VerbType = "bo_sung"
BAI_BO: VerbType = "bai_bo"

_NUMBER = r"\d+[a-z]?"
_VERB_PATTERN = (
    r"sửa\s+đổi\s+tên"
    r"|sửa\s+đổi\s*,\s*bổ\s+sung"
    r"|sửa\s+đổi"
    r"|bổ\s+sung"
    r"|bãi\s+bỏ"
)
_VERB_RE = re.compile(rf"\b(?:{_VERB_PATTERN})\b", re.IGNORECASE)
_POINT_RE = re.compile(r"\bđiểm\s+([a-zđ])\b", re.IGNORECASE)
_KHOAN_RE = re.compile(rf"\bkhoản\s+({_NUMBER})\b", re.IGNORECASE)
_KHOAN_WORD_RE = re.compile(r"\bkhoản\b", re.IGNORECASE)
_DIEU_RE = re.compile(rf"\bĐiều\s+({_NUMBER})\b", re.IGNORECASE)
_AFTER_INSERT_RE = re.compile(
    rf"\bvào\s+sau\s+(?:khoản|Điều)\s+{_NUMBER}\b",
    re.IGNORECASE,
)
_DOC_NUMBER_RE = re.compile(r"\d+/\d{4}/[A-ZĐ]+(?:-[A-ZĐ]+)*")


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _verb_type(match: re.Match[str]) -> VerbType:
    value = re.sub(r"\s+", " ", match.group(0).lower()).strip()
    if value.startswith("bãi bỏ"):
        return BAI_BO
    if value.startswith("bổ sung"):
        return BO_SUNG
    return SUA_DOI


def _target(dieu: str, khoan: str | None, diem: str | None, loai: VerbType) -> Target:
    return {"dieu": dieu, "khoan": khoan, "diem": diem, "loai": loai}


def _part_article(part: str) -> str | None:
    matches = list(_DIEU_RE.finditer(part))
    return matches[-1].group(1).lower() if matches else None


def _article_hint(parts: list[str], index: int) -> str | None:
    own = _part_article(parts[index])
    if own is not None:
        return own
    for later in parts[index + 1 :]:
        article = _part_article(later)
        if article is not None:
            return article
    return None


def _scan_part(
    part: str,
    index: int,
    parts: list[str],
    current_verb: VerbType | None,
) -> tuple[list[Target], VerbType | None]:
    output: list[Target] = []
    article_targets: list[Target] = []
    pending_points: list[str] = []
    has_khoan = bool(_KHOAN_WORD_RE.search(part))
    article = _article_hint(parts, index)

    events: list[tuple[int, str, str, re.Match[str] | None]] = []
    events.extend((m.start(), "verb", m.group(0), m) for m in _VERB_RE.finditer(part))
    events.extend((m.start(), "point", m.group(1).lower(), None) for m in _POINT_RE.finditer(part))
    events.extend((m.start(), "khoan", m.group(1).lower(), None) for m in _KHOAN_RE.finditer(part))
    events.extend((m.start(), "dieu", m.group(1).lower(), None) for m in _DIEU_RE.finditer(part))
    events.sort(key=lambda event: event[0])

    for _start, kind, value, match in events:
        if kind == "verb":
            assert match is not None
            current_verb = _verb_type(match)
            continue
        if kind == "point":
            pending_points.append(value)
            continue
        if kind == "khoan":
            if current_verb is not None and article is not None:
                diem_values: list[str | None] = list(pending_points) if pending_points else [None]
                output.extend(_target(article, value, diem, current_verb) for diem in diem_values)
            pending_points = []
            continue
        if kind == "dieu" and current_verb is not None:
            article_targets.append(_target(value, None, None, current_verb))

    if not has_khoan:
        output.extend(article_targets)
    return output, current_verb


def parse_amendment(heading: str) -> list[Target]:
    """Return amendment/repeal targets in encounter order, without duplicates."""

    if not heading:
        return []
    normalized = _nfc(heading)
    if normalized.lstrip().lower().startswith("thay thế"):
        return []
    if not _VERB_RE.search(normalized):
        return []

    cleaned = _AFTER_INSERT_RE.sub("", normalized)
    parts = [part.strip() for part in cleaned.split(";") if part.strip()]
    if not parts or not _DIEU_RE.search(cleaned):
        return []

    output: list[Target] = []
    current_verb: VerbType | None = None
    for index, part in enumerate(parts):
        found, current_verb = _scan_part(part, index, parts, current_verb)
        output.extend(found)

    result: list[Target] = []
    seen: set[tuple[str, str | None, str | None, str]] = set()
    for target in output:
        key = (target["dieu"], target["khoan"], target["diem"], target["loai"])
        if key in seen:
            continue
        seen.add(key)
        result.append(target)
    return result


def doc_number(text: str | None) -> str | None:
    """Return the first Vietnamese document number in *text*, if any."""

    if not text:
        return None
    match = _DOC_NUMBER_RE.search(_nfc(text))
    return match.group(0) if match else None


def amendment_map(text: str) -> dict[tuple[str, str], Amendment]:
    """Map source `(dieu, khoan)` to amendments read from khoản introductions."""

    result: dict[tuple[str, str], Amendment] = {}
    for dieu, ten_dieu, body in iter_dieu(text):
        van_ban_dich = doc_number(ten_dieu)
        if van_ban_dich is None:
            continue

        khoan_matches = _sequential_khoan_matches(body)
        for k_idx, khoan_match in enumerate(khoan_matches):
            content_end = khoan_matches[k_idx + 1].start() if k_idx + 1 < len(khoan_matches) else len(body)
            after_marker = body[khoan_match.end() : content_end]
            first_line = after_marker.split("\n", 1)[0].strip()
            targets = parse_amendment(first_line)
            if not targets:
                continue
            khoan = khoan_match.group(1)
            result[(dieu, khoan)] = {"van_ban_dich": van_ban_dich, "targets": targets}
    return result
