-- db/schema.sql: schema SQLite cho luong ghi so Phase 2a.
-- Chay qua Ledger/ensure_schema (conn.executescript).
-- Ten c tieng Anh khop Pydantic (core.schemas.Invoice / Entry).
-- Khong co CHECK total_amount = subtotal + vat_amount.

CREATE TABLE IF NOT EXISTS categories (
    name TEXT PRIMARY KEY
);

INSERT OR IGNORE INTO categories (name) VALUES
    ('hang_hoa_mua_vao'),
    ('nguyen_vat_lieu'),
    ('dien_nuoc'),
    ('thue_mat_bang'),
    ('van_chuyen'),
    ('van_phong_pham'),
    ('sua_chua_bao_tri'),
    ('dich_vu_khac');

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    seller_tax_id TEXT NOT NULL CHECK (length(seller_tax_id) IN (10, 14)),
    invoice_symbol TEXT NOT NULL,
    invoice_number TEXT NOT NULL,
    invoice_date TEXT NOT NULL,
    seller_name TEXT,
    buyer_name TEXT,
    buyer_tax_id TEXT,
    source TEXT,
    sha256 TEXT,
    UNIQUE (seller_tax_id, invoice_symbol, invoice_number)
);

CREATE TABLE IF NOT EXISTS invoice_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    description TEXT,
    quantity REAL,
    unit_price INTEGER,
    amount INTEGER,
    vat_rate REAL,
    vat_label TEXT
);

CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices (id),
    entry_date TEXT NOT NULL,
    category TEXT NOT NULL REFERENCES categories (name),
    subtotal INTEGER,
    vat_amount INTEGER,
    total_amount INTEGER NOT NULL,
    total_mismatch INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    vendor TEXT
);

CREATE TABLE IF NOT EXISTS idempotency (
    key TEXT PRIMARY KEY,
    result TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    entry_id INTEGER,
    before TEXT,
    after TEXT,
    idem_key TEXT,
    reasons TEXT
);

-- View bao cao cho nhanh truy van tu do (Phase 3b). Khong co cot MST.
CREATE VIEW IF NOT EXISTS v_entries AS
    SELECT id, entry_date, category, vendor, subtotal, vat_amount, total_amount FROM entries;

CREATE VIEW IF NOT EXISTS v_invoice_items AS
    SELECT e.id AS entry_id, e.entry_date, e.category, e.vendor,
           ii.description, ii.quantity, ii.unit_price, ii.amount, ii.vat_rate
    FROM invoice_items ii JOIN entries e ON e.invoice_id = ii.invoice_id;
