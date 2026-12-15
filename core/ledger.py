"""Lop Ledger: ghi so idempotent, kiem tra trung, phien ban, nhat kiem tra.

core/ thuan: khong import MCP / LangGraph / LangChain.
Tat ca ghi chay trong BEGIN IMMEDIATE; audit_log cung giao dich.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from typing import Callable

from core.accounting_rules import PATCH_FIELDS, TAX_ID_RE, patch_allowed, totals_mismatch, validate
from core.errors import DomainError
from core.periods import fold_text
from core.schemas import Invoice, KEY_FIELDS

ACTION_ADD = "add"
ACTION_UPDATE = "update"


def _present(value) -> bool:
    """Trường có dữ liệu (None va chuoi rong = thieu)."""
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() != ""
    return True


def _iso(value) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()[:10]
    return str(value)


class Ledger:
    def __init__(self, conn: sqlite3.Connection, *, today: Callable[[], date], settings):
        self.conn = conn
        conn.create_function("vn_fold", 1, lambda v: fold_text(v) if isinstance(v, str) else v, deterministic=True)
        # Tu quan ly giao dich de co the lenh len BEGIN IMMEDIATE ro rang.
        self.conn.isolation_level = None
        self.today = today
        self.settings = settings

    # ------------------------------------------------------------------ query

    def categories(self) -> list[str]:
        rows = self.conn.execute("SELECT name FROM categories").fetchall()
        return [r["name"] for r in rows]

    # ---------------------------------------------------------------- add entry

    def add_entry(
        self,
        invoice: Invoice,
        category: str,
        idempotency_key: str,
        actor: str,
        reasons: list[str],
    ) -> dict:
        results = validate(invoice, today=self.today(), settings=self.settings)
        if self._invoice_rejected(invoice, results):
            raise DomainError(
                "INVALID_INVOICE",
                "Hoa don khong hop loi: co luat bi tu choi (TOTAL_UNREADABLE), thieu mot truong khoa "
                "(seller_tax_id, invoice_symbol, invoice_number) hoac MST nguoi ban sai dinh dang.",
            )
        if category not in self.categories():
            raise DomainError(
                "BAD_CATEGORY",
                f"Danh muc khong hop loi: {category!r}. Danh muc co san: {', '.join(self.categories())}",
            )

        with self._txn():
            # Idempotency: cung key lan goi lai -> tra ket qua cu (created: False).
            row = self.conn.execute(
                "SELECT result FROM idempotency WHERE key = ?", (idempotency_key,)
            ).fetchone()
            if row is not None:
                previous = json.loads(row["result"])
                previous["created"] = False
                return previous

            # Trung hoa don theo khoa nhien ky (MST, ky hieu, so).
            dup = self.conn.execute(
                """SELECT e.id AS entry_id
                   FROM entries e JOIN invoices i ON e.invoice_id = i.id
                   WHERE i.seller_tax_id = ?
                     AND i.invoice_symbol = ?
                     AND ltrim(i.invoice_number, '0') = ltrim(?, '0')""",
                (invoice.seller_tax_id, invoice.invoice_symbol, invoice.invoice_number),
            ).fetchone()
            if dup is not None:
                raise DomainError(
                    "DUPLICATE_INVOICE",
                    f"Hoa don da ton tai tai bung toan {dup['entry_id']} "
                    f"(MST={invoice.seller_tax_id}, ky={invoice.invoice_symbol}, so={invoice.invoice_number})",
                )

            cur_inv = self.conn.execute(
                """INSERT INTO invoices
                   (seller_tax_id, invoice_symbol, invoice_number, invoice_date,
                    seller_name, buyer_name, buyer_tax_id, source, sha256)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    invoice.seller_tax_id,
                    invoice.invoice_symbol,
                    invoice.invoice_number,
                    invoice.invoice_date,
                    invoice.seller_name,
                    invoice.buyer_name,
                    invoice.buyer_tax_id,
                    invoice.source,
                    invoice.sha256,
                ),
            )
            invoice_id = cur_inv.lastrowid
            for line in invoice.lines:
                self.conn.execute(
                    """INSERT INTO invoice_items
                       (invoice_id, description, quantity, unit_price, amount, vat_rate, vat_label)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        invoice_id,
                        line.description,
                        line.quantity,
                        line.unit_price,
                        line.amount,
                        line.vat_rate,
                        line.vat_label,
                    ),
                )

            mismatch = 1 if totals_mismatch(invoice) else 0
            cur_ent = self.conn.execute(
                """INSERT INTO entries
                   (invoice_id, entry_date, category, subtotal, vat_amount, total_amount,
                    total_mismatch, note, version, vendor)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    invoice_id,
                    invoice.invoice_date,
                    category,
                    invoice.subtotal,
                    invoice.vat_amount,
                    invoice.total_amount,
                    mismatch,
                    invoice.notes,
                    1,
                    invoice.seller_name,
                ),
            )
            entry_id = cur_ent.lastrowid

            after = {
                "id": entry_id,
                "invoice_id": invoice_id,
                "entry_date": invoice.invoice_date,
                "category": category,
                "subtotal": invoice.subtotal,
                "vat_amount": invoice.vat_amount,
                "total_amount": invoice.total_amount,
                "total_mismatch": bool(mismatch),
                "note": invoice.notes,
                "version": 1,
                "vendor": invoice.seller_name,
            }
            ts = datetime.now().isoformat()
            self.conn.execute(
                "INSERT INTO idempotency (key, result) VALUES (?, ?)",
                (idempotency_key, json.dumps({"entry_id": entry_id, "created": True})),
            )
            self.conn.execute(
                """INSERT INTO audit_log
                   (ts, actor, action, entry_id, before, after, idem_key, reasons)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (ts, actor, ACTION_ADD, entry_id, None, json.dumps(after), idempotency_key, json.dumps(reasons)),
            )
        return {"entry_id": entry_id, "created": True}

    # ------------------------------------------------------------- update entry

    def update_entry(
        self,
        entry_id: int,
        patch: dict,
        expected_version: int,
        idempotency_key: str,
        actor: str,
    ) -> dict:
        if not patch_allowed(patch):
            raise DomainError(
                "INVALID_PATCH",
                f"Khong duoc phep sua cac khoa: {sorted(set(patch) - PATCH_FIELDS)}. "
                f"Chap nhan: {sorted(PATCH_FIELDS)}",
            )
        if "category" in patch and patch["category"] not in self.categories():
            raise DomainError("BAD_CATEGORY", f"Danh muc khong hop loi: {patch['category']!r}")

        entry_cols = (
            "id, invoice_id, entry_date, category, subtotal, vat_amount, total_amount, "
            "total_mismatch, note, version, vendor"
        )
        with self._txn():
            # Idempotency: cung key lan goi lai -> tra ket qua cu.
            row = self.conn.execute(
                "SELECT result FROM idempotency WHERE key = ?", (idempotency_key,)
            ).fetchone()
            if row is not None:
                return json.loads(row["result"])

            old = self.conn.execute(
                f"SELECT {entry_cols} FROM entries WHERE id = ?", (entry_id,)
            ).fetchone()
            if old is None:
                raise DomainError("NOT_FOUND", f"Khong tim thay bung toan {entry_id}")
            if old["version"] != expected_version:
                raise DomainError(
                    "VERSION_CONFLICT",
                    f"Phien ban khong khop: mong {expected_version}, hien tai {old['version']}",
                )

            new_category = patch.get("category", old["category"])
            new_note = patch.get("note", old["note"])
            new_version = old["version"] + 1
            self.conn.execute(
                "UPDATE entries SET category = ?, note = ?, version = ? WHERE id = ?",
                (new_category, new_note, new_version, entry_id),
            )

            before = dict(old)
            after = dict(old)
            after["category"] = new_category
            after["note"] = new_note
            after["version"] = new_version

            ts = datetime.now().isoformat()
            self.conn.execute(
                "INSERT INTO idempotency (key, result) VALUES (?, ?)",
                (idempotency_key, json.dumps({"entry_id": entry_id, "version": new_version})),
            )
            self.conn.execute(
                """INSERT INTO audit_log
                   (ts, actor, action, entry_id, before, after, idem_key, reasons)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (ts, actor, ACTION_UPDATE, entry_id, json.dumps(before), json.dumps(after), idempotency_key, None),
            )
        return {"entry_id": entry_id, "version": new_version}

    # ----------------------------------------------------------------- list

    def list_entries(
        self,
        *,
        vendor: str | None = None,
        seller_tax_id: str | None = None,
        invoice_symbol: str | None = None,
        invoice_number: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        limit: int = 20,
        newest_first: bool = False,
    ) -> dict:
        """{"entries": [...], "total": matches before LIMIT}. Vendor: part of the name, any case;
        invoice number: leading zeros ignored ("123" == "0000123"). newest_first=True lists the
        latest entries first."""
        if limit is None or not 1 <= int(limit) <= 50:
            raise DomainError("BAD_RANGE", f"limit phai tu 1 den 50: {limit}")
        where, params = self._filters(date_from, date_to)
        if vendor is not None:
            escaped = fold_text(vendor).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where += " AND vn_fold(e.vendor) LIKE :vendor ESCAPE '\\'"
            params["vendor"] = f"%{escaped}%"
        if seller_tax_id is not None:
            where += " AND i.seller_tax_id = :seller_tax_id"
            params["seller_tax_id"] = seller_tax_id
        if invoice_symbol is not None:
            where += " AND i.invoice_symbol = :invoice_symbol"
            params["invoice_symbol"] = invoice_symbol
        if invoice_number is not None:
            where += " AND ltrim(i.invoice_number, '0') = ltrim(:invoice_number, '0')"
            params["invoice_number"] = invoice_number
        joined = "FROM entries e JOIN invoices i ON e.invoice_id = i.id WHERE 1=1" + where
        total = self.conn.execute(f"SELECT COUNT(*) {joined}", params).fetchone()[0]
        entry_cols = (
            "e.id, e.invoice_id, e.entry_date, e.category, e.subtotal, e.vat_amount, "
            "e.total_amount, e.total_mismatch, e.note, e.version, e.vendor"
        )
        order = "ORDER BY e.id DESC" if newest_first else "ORDER BY e.id"
        rows = self.conn.execute(
            f"SELECT {entry_cols}, i.invoice_symbol, i.invoice_number {joined} {order} LIMIT :limit",
            {**params, "limit": int(limit)},
        ).fetchall()
        return {"entries": [dict(r) for r in rows], "total": total}

    GROUP_BY = {"none": "NULL", "category": "e.category", "month": "strftime('%Y-%m', e.entry_date)", "vendor": "e.vendor"}

    def query_summary(
        self,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        category: str | None = None,
        group_by: str = "none",
    ) -> dict:
        """Totals (integer dong) per group; empty ledger or no match -> rows == []."""
        if group_by not in self.GROUP_BY:
            raise DomainError("BAD_GROUP_BY", f"group_by phai la mot trong {', '.join(self.GROUP_BY)}: {group_by!r}")
        where, params = self._filters(date_from, date_to)
        if category is not None and category.strip().lower() in ("", "none"):
            category = None  # LLMs copy group_by's "none" sentinel to mean "all categories"
        if category is not None:
            if category not in self.categories():
                raise DomainError("BAD_CATEGORY", f"Danh muc khong co: {category!r}")
            where += " AND e.category = :category"
            params["category"] = category
        key = self.GROUP_BY[group_by]
        rows = self.conn.execute(
            f"""SELECT {key} AS key, COUNT(*) AS count, COALESCE(SUM(e.subtotal), 0) AS subtotal,
                       COALESCE(SUM(e.vat_amount), 0) AS vat_amount, COALESCE(SUM(e.total_amount), 0) AS total_amount
                FROM entries e WHERE 1=1{where} GROUP BY {key} HAVING COUNT(*) > 0 ORDER BY total_amount DESC""",
            params,
        ).fetchall()
        return {"rows": [dict(r) for r in rows], "date_from": params.get("date_from"), "date_to": params.get("date_to")}

    def _filters(self, date_from: str | None, date_to: str | None) -> tuple[str, dict]:
        where, params = "", {}
        for value in (date_from, date_to):
            if value is not None:
                try:
                    date.fromisoformat(_iso(value))
                except ValueError:
                    raise DomainError("BAD_RANGE", f"ngay phai dang YYYY-MM-DD: {value!r}") from None
        if date_from is not None:
            where += " AND e.entry_date >= :date_from"
            params["date_from"] = _iso(date_from)
        if date_to is not None:
            where += " AND e.entry_date <= :date_to"
            params["date_to"] = _iso(date_to)
        if date_from is not None and date_to is not None and params["date_from"] > params["date_to"]:
            raise DomainError("BAD_RANGE", "date_from phai nho hon hoac bang date_to")
        return where, params

    # ----------------------------------------------------------------- internals

    def _invoice_rejected(self, invoice: Invoice, results) -> bool:
        """Luat reject failed (TOTAL_UNREADABLE), thieu truong khoa, hoac MST nguoi ban sai dinh dang.

        TAX_ID_FORMAT chi la `review`, nhung bang invoices CHECK do dai MST: duyet roi van khong ghi duoc.
        """
        if any(r.code == "TOTAL_UNREADABLE" and r.failed for r in results):
            return True
        if any(not _present(getattr(invoice, f)) for f in KEY_FIELDS):
            return True
        return TAX_ID_RE.match(str(invoice.seller_tax_id)) is None

    @contextmanager
    def _txn(self):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.rollback()
            raise
        self.conn.commit()
