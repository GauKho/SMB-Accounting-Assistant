"""Chay cau SQL bao cao chi doc (core/ thuan). Lop 3-4 trong 4 lop chan (spec 5.3).

Postgres/MySQL (chua lam): mo ket noi bang role chi co quyen SELECT tren hai view,
dat `default_transaction_read_only` / `SET SESSION TRANSACTION READ ONLY` va
`statement_timeout` / `max_execution_time` thay cho authorizer + progress handler.
"""

from __future__ import annotations

import sqlite3
import time

from config import Settings
from core.errors import DomainError
from core.report_sql import ALLOWED_VIEWS, MAX_ROWS, check_report_sql

COLUMN_NOTES = {
    "id": "số bút toán", "entry_id": "số bút toán", "entry_date": "ngày ghi sổ, dạng YYYY-MM-DD",
    "category": "mã danh mục chi", "vendor": "tên người bán",
    "subtotal": "tiền trước thuế, đồng", "vat_amount": "tiền thuế GTGT, đồng", "total_amount": "tổng tiền, đồng",
    "description": "tên hàng hóa/dịch vụ", "quantity": "số lượng", "unit_price": "đơn giá, đồng",
    "amount": "thành tiền dòng hàng, đồng", "vat_rate": "thuế suất, 0.1 = 10%; NULL = không chịu thuế (KCT)",
}
MAX_VALUE_BYTES = 10_000_000
_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


def _authorizer(action, arg1, arg2, db, source):
    if action in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_OK
    # doc qua view: arg1 la bang goc, source la view dang doc; CTE/subquery co db None
    if action == sqlite3.SQLITE_READ and (db is None or (arg1 or "").lower() in ALLOWED_VIEWS
                                          or (source or "").lower() in ALLOWED_VIEWS):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _open_ro(settings: Settings) -> sqlite3.Connection:
    if settings.report_dialect != "sqlite":
        raise DomainError("REPORT_DB_UNSUPPORTED", f"chua ho tro {settings.report_dialect}")
    return sqlite3.connect(f"{settings.database_path.resolve().as_uri()}?mode=ro", uri=True)


def open_report_connection(settings: Settings) -> sqlite3.Connection:
    conn = _open_ro(settings)
    conn.set_authorizer(_authorizer)
    # randomblob/zeroblob lon chay trong mot buoc VM, progress handler khong ngat duoc
    conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
    return conn


def run_report(settings: Settings, sql: str, timeout_s: float = 3.0) -> dict:
    safe = check_report_sql(sql, settings.report_dialect)
    conn = open_report_connection(settings)
    deadline = time.monotonic() + timeout_s
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
    try:
        cur = conn.execute(safe)
        rows = [list(r) for r in cur.fetchall()]
        columns = [d[0] for d in cur.description]
    except sqlite3.OperationalError as e:
        if "interrupted" in str(e):
            raise DomainError("SQL_TIMEOUT", f"truy van qua {timeout_s:g} giay") from e
        raise DomainError("SQL_ERROR", str(e)) from e
    except sqlite3.DatabaseError as e:
        raise DomainError("SQL_ERROR", str(e)) from e
    finally:
        conn.close()
    return {"columns": columns, "rows": rows[:MAX_ROWS], "truncated": len(rows) > MAX_ROWS}


def report_schema(settings: Settings) -> str:
    conn = _open_ro(settings)
    try:
        blocks = []
        for view in sorted(ALLOWED_VIEWS):
            lines = [f"View: {view}"]
            for _, name, typ, *_ in conn.execute(f"PRAGMA table_info({view})"):
                note = COLUMN_NOTES.get(name)
                lines.append(f"- {name}: {typ or 'ANY'}" + (f"  -- {note}" if note else ""))
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)
    finally:
        conn.close()
