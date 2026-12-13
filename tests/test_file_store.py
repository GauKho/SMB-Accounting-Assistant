"""Tests for Task 4: LocalFileStore (core/file_store.py).

TDD: nhung test nay phai FAIL truoc khi core/file_store.py ton tai.
"""

from __future__ import annotations

import re

import pytest

from core.errors import DomainError
from core.file_store import LocalFileStore

NAME_RE = re.compile(r"^[0-9a-f]{64}\.\w{1,5}$")


def test_save_then_read_roundtrip(tmp_path):
    store = LocalFileStore(tmp_path)
    data = b"noi dung hoa don dien tu gia"
    uri = store.save(data, ".xml")
    assert uri.startswith("local:")
    name = uri[len("local:"):]
    assert NAME_RE.match(name) is not None, name
    assert name.endswith(".xml")
    assert (tmp_path / name).read_bytes() == data
    assert store.read(uri) == data


def test_save_same_bytes_returns_same_uri(tmp_path):
    store = LocalFileStore(tmp_path)
    data = b"dong bytes giong nhau"
    uri1 = store.save(data, ".xml")
    uri2 = store.save(data, ".xml")
    assert uri1 == uri2
    files = [p for p in tmp_path.iterdir() if p.is_file()]
    assert len(files) == 1


def test_read_dot_segment_rejected(tmp_path):
    store = LocalFileStore(tmp_path)
    with pytest.raises(DomainError) as exc:
        store.read("local:../x.xml")
    assert exc.value.code == "FILE_NOT_ALLOWED"


def test_read_non_local_uri_rejected(tmp_path):
    store = LocalFileStore(tmp_path)
    with pytest.raises(DomainError) as exc:
        store.read("ftp://example.com/x.xml")
    assert exc.value.code == "FILE_NOT_ALLOWED"


def test_read_bad_filename_rejected(tmp_path):
    store = LocalFileStore(tmp_path)
    with pytest.raises(DomainError) as exc:
        store.read("local:not-a-hex-name.xml")
    assert exc.value.code == "FILE_NOT_ALLOWED"


def test_save_rejects_other_suffix(tmp_path):
    with pytest.raises(ValueError):
        LocalFileStore(tmp_path).save(b"x", ".exe")
    assert list(tmp_path.iterdir()) == []
