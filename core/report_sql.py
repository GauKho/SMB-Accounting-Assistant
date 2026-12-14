"""Kiem cau SQL bao cao (core/ thuan): dung mot SELECT tren view cho phep, ep LIMIT.

Lop 2 trong 4 lop chan (spec 5.3). Nhan `dialect` de chua cho Postgres/MySQL.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from core.errors import DomainError

ALLOWED_VIEWS = frozenset({"v_entries", "v_invoice_items"})
MAX_ROWS = 200
_WRITE = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
          exp.Command, exp.Pragma, exp.Attach, exp.Detach, exp.TruncateTable, exp.Into)


def check_report_sql(sql: str, dialect: str = "sqlite") -> str:
    """Tra cau SQL da boc `SELECT * FROM (<sql>) AS q LIMIT 201`; nem SQL_PARSE / SQL_REJECTED."""
    try:
        trees = [t for t in sqlglot.parse(sql, read=dialect) if t is not None]
    except ParseError as e:
        raise DomainError("SQL_PARSE", str(e).splitlines()[0][:200]) from e
    if len(trees) != 1:
        raise DomainError("SQL_REJECTED", "chi nhan dung mot cau SELECT")
    tree = trees[0]
    if not isinstance(tree, (exp.Select, exp.Union)):
        if isinstance(tree, _WRITE) and not isinstance(tree, exp.Command):
            raise DomainError("SQL_REJECTED", "chi nhan SELECT")
        # sqlglot doc cau sai cu phap thanh Command hoac mot bieu thuc tran
        raise DomainError("SQL_PARSE", "khong hieu cau lenh; can mot cau SELECT")
    if any(isinstance(n, _WRITE) for n in tree.walk()):
        raise DomainError("SQL_REJECTED", "co lenh ghi/DDL")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        name, db = t.name.lower(), (t.db or "").lower()
        if db not in ("", "main") or (name not in ALLOWED_VIEWS and (db or name not in ctes)):
            raise DomainError("SQL_REJECTED", f"chi duoc doc {', '.join(sorted(ALLOWED_VIEWS))}")
    inner = tree.sql(dialect=dialect)
    return f"SELECT * FROM ({inner}) AS q LIMIT {MAX_ROWS + 1}"
