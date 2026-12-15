"""Fill the demo ledger (default data/ledger_demo.db) with the clean fake invoices from scripts.gen_invoices.

    .\\.venv\\Scripts\\python -m scripts.seed_ledger [--db data/ledger_demo.db] [--src data/synth_invoices]

Only invoices labelled fault == "ok" are written; running it again writes nothing new.
Refuses the user's real ledger.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from config import Settings
from core.db import connect, ensure_schema
from core.einvoice import parse_einvoice_xml
from core.ledger import DomainError, Ledger
from scripts.gen_invoices import SHOP_TAX_ID


def seed(db: Path, invoices_dir: Path) -> dict:
    if db.name == "ledger.db" or db.resolve() == Settings().database_path.resolve():
        raise ValueError(f"Không ghi dữ liệu mẫu vào sổ thật {db}; dùng --db data/ledger_demo.db.")
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db)
    ensure_schema(conn)
    ledger = Ledger(conn, today=date.today, settings=Settings(_env_file=None, database_path=db, shop_tax_id=SHOP_TAX_ID))
    counts = {"written": 0, "skipped": 0, "already": 0}
    try:
        for line in (invoices_dir / "labels.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row["fault"] != "ok":
                counts["skipped"] += 1
                continue
            invoice = parse_einvoice_xml((invoices_dir / "xml" / f"{row['id']}.xml").read_bytes())
            try:
                result = ledger.add_entry(invoice, row["category"], f"seed-{row['id']}", "seed", [])
            except DomainError as e:
                if e.code != "DUPLICATE_INVOICE":
                    raise
                result = {"created": False}
            counts["written" if result["created"] else "already"] += 1
    finally:
        conn.close()
    return counts


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Ghi hóa đơn mẫu vào sổ demo.")
    p.add_argument("--db", type=Path, default=Path("data/ledger_demo.db"))
    p.add_argument("--src", type=Path, default=Path("data/synth_invoices"))
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        counts = seed(a.db, a.src)
    except ValueError as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    print(f"{a.db}: ghi mới {counts['written']}, đã có {counts['already']}, bỏ qua (hóa đơn lỗi) {counts['skipped']}")


if __name__ == "__main__":
    main()
