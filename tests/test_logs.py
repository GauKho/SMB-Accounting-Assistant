import io
import json
import logging

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from core.errors import DomainError


def _reload_logs(monkeypatch, tmp_path, service_name="agent"):
    monkeypatch.setenv("SERVICE_NAME", service_name)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    import sys, importlib
    for mod in ["logs"]:
        sys.modules.pop(mod, None)
    import logs
    importlib.reload(logs)
    return logs


def test_log_event_writes_json_line_with_redaction(monkeypatch, tmp_path):
    logs = _reload_logs(monkeypatch, tmp_path)
    stream = io.StringIO()
    # capture emitted line deterministically
    handler = logging.StreamHandler(stream)
    logs._logger.addHandler(handler)
    try:
        logs.log_event("demo", mst_nguoi_ban="0101234567", note="ok")
    finally:
        logs._logger.removeHandler(handler)

    line = stream.getvalue().strip().splitlines()[-1]
    payload = json.loads(line)
    assert payload["event"] == "demo"
    assert payload["service"] == "agent"
    assert "ts" in payload
    assert payload["mst_nguoi_ban"] != "0101234567"
    assert payload["note"] == "ok"


def test_logger_uses_stderr_not_stdout(monkeypatch, tmp_path):
    logs = _reload_logs(monkeypatch, tmp_path)
    import sys
    stream_handlers = [h for h in logs._logger.handlers if isinstance(h, logging.StreamHandler)]
    assert stream_handlers
    assert any(getattr(h, "stream", None) is sys.stderr for h in stream_handlers)
    assert not any(getattr(h, "stream", None) is sys.stdout for h in stream_handlers)


def test_tool_log_logs_start_end_and_converts_domain_error(monkeypatch, tmp_path):
    logs = _reload_logs(monkeypatch, tmp_path)
    events = []
    handler = logging.Handler()
    handler.emit = lambda record: events.append(json.loads(record.getMessage()))
    logs._logger.addHandler(handler)
    try:
        with logs.tool_log("ping", message="hi"):
            pass
        with pytest.raises(ToolError) as exc:
            with logs.tool_log("ping", message="bad"):
                raise DomainError("BAD_INPUT", "nope")
    finally:
        logs._logger.removeHandler(handler)

    names = [e["event"] for e in events]
    assert "tool_start" in names
    assert "tool_end" in names
    assert "tool_error" in names
    err = [e for e in events if e["event"] == "tool_error"][-1]
    assert err["code"] == "BAD_INPUT"
    assert "BAD_INPUT" in str(exc.value)


def test_tool_log_maps_sqlite_operational_error_to_db_error(monkeypatch, tmp_path):
    import sqlite3

    logs = _reload_logs(monkeypatch, tmp_path)
    with pytest.raises(ToolError) as exc:
        with logs.tool_log("add_entry"):
            raise sqlite3.OperationalError("database is locked")
    assert str(exc.value).startswith("DB_ERROR:")
