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


# ---------------------------------------------------------------- Supabase (fake client, no network)

from config import Settings  # noqa: E402
from core.file_store import SupabaseFileStore, make_file_store  # noqa: E402


class _FakeBucket:
    def __init__(self, files: dict, fail: Exception | None = None):
        self.files, self.fail = files, fail

    def upload(self, path, data, file_options=None):
        if self.fail:
            raise self.fail
        if path in self.files:
            raise Exception("The resource already exists (Duplicate, 409)")
        self.files[path] = data

    def download(self, path):
        if self.fail:
            raise self.fail
        return self.files[path]


class _FakeClient:
    def __init__(self, fail: Exception | None = None):
        self.files: dict = {}
        self.fail = fail
        self.storage = self

    def from_(self, bucket):
        assert bucket == "invoices"
        return _FakeBucket(self.files, self.fail)


def test_supabase_save_read_roundtrip():
    store = SupabaseFileStore(_FakeClient(), "invoices")
    uri = store.save(b"<xml/>", ".xml")
    assert uri.startswith("supabase:") and uri.endswith(".xml") and store.read(uri) == b"<xml/>"


def test_supabase_save_same_content_twice_ok():
    store = SupabaseFileStore(_FakeClient(), "invoices")
    assert store.save(b"a", ".pdf") == store.save(b"a", ".pdf")


def test_supabase_rejects_other_suffix():
    with pytest.raises(ValueError):
        SupabaseFileStore(_FakeClient(), "invoices").save(b"a", ".exe")


@pytest.mark.parametrize("uri", ["supabase:../x.xml", "local:" + "a" * 64 + ".xml", "supabase:abc.xml"])
def test_supabase_read_rejects_bad_uri(uri):
    with pytest.raises(DomainError) as exc:
        SupabaseFileStore(_FakeClient(), "invoices").read(uri)
    assert exc.value.code == "FILE_NOT_ALLOWED"


def test_supabase_client_error_is_file_store_error():
    store = SupabaseFileStore(_FakeClient(fail=ConnectionError("down")), "invoices")
    with pytest.raises(DomainError) as exc:
        store.save(b"a", ".xml")
    assert exc.value.code == "FILE_STORE_ERROR"
    with pytest.raises(DomainError) as exc:
        store.read("supabase:" + "a" * 64 + ".xml")
    assert exc.value.code == "FILE_STORE_ERROR"


def test_make_file_store_picks_by_setting(tmp_path, monkeypatch):
    assert isinstance(make_file_store(Settings(_env_file=None, files_dir=tmp_path)), LocalFileStore)
    monkeypatch.setattr("supabase.create_client", lambda url, key: _FakeClient())
    s = Settings(_env_file=None, file_store="supabase", supabase_url="https://x.supabase.co", supabase_key="k")
    assert isinstance(make_file_store(s), SupabaseFileStore)


def test_server_env_passes_supabase_only_when_selected():
    from agent.mcp_client import server_env

    local = Settings(_env_file=None)
    sb = Settings(_env_file=None, file_store="supabase", supabase_url="https://x.supabase.co", supabase_key="k")
    assert "SUPABASE_KEY" not in server_env("invoice", local)
    env = server_env("invoice", sb)
    assert env["SUPABASE_KEY"] == "k" and env["FILE_STORE"] == "supabase" and env["SUPABASE_BUCKET"] == "invoices"
    assert not any(k.startswith("SUPABASE") for k in server_env("ledger", sb))


@pytest.mark.parametrize("suffix", [".jpg", ".jpeg", ".png"])
def test_local_store_accepts_images(tmp_path, suffix):
    store = LocalFileStore(tmp_path)
    uri = store.save(b"\xff\xd8\xffanh", suffix)
    assert uri.endswith(suffix) and store.read(uri) == b"\xff\xd8\xffanh"


def test_supabase_store_accepts_images():
    store = SupabaseFileStore(_FakeClient(), "invoices")
    uri = store.save(b"\x89PNG\r\n\x1a\nanh", ".png")
    assert uri.endswith(".png") and store.read(uri) == b"\x89PNG\r\n\x1a\nanh"
