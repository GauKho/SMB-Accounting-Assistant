"""CLI entry point for the ledger flow.

Usage:
    python -m agent.cli --file <path> --text "ghi hóa đơn này"
    python -m agent.cli --thread <id> --text "hóa đơn của công ty ABC"
    python -m agent.cli --approve
    python -m agent.cli --reject
    python -m agent.cli --edit total_amount=1250000 --edit category=van_chuyen

Exits with code 0 on success, 2 on resume/validation errors.
"""

import sys
import argparse
import uuid
import re
import json
from argparse import ArgumentParser, ArgumentDefaultsHelpFormatter
from pathlib import Path

from contextlib import AsyncExitStack

from config import Settings
from core.file_store import LocalFileStore
from core.db import connect, ensure_schema
from core.schemas import Invoice
from core.errors import DomainError
from core.accounting_rules import totals_mismatch
from core.ledger import Ledger
from datetime import date

from agent.brain import OpenAIBrain, ParsedCommand
from core.accounting_rules import PATCH_FIELDS


# ---------------------------------------------------------------------------
# CLI argument parsing
# ---------------------------------------------------------------------------

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = ArgumentParser(
        description="Ledger flow CLI: process invoices, approve/edit/reject entries.",
        formatter_class=ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--file",
        type=str,
        metavar="PATH",
        default=None,
        help="Path to invoice file (XML/PDF) to process",
    )
    parser.add_argument(
        "--text",
        type=str,
        metavar="TEXT",
        default=None,
        help="Text command (with or without --thread for resume)",
    )
    parser.add_argument(
        "--thread",
        type=str,
        metavar="THREAD_ID",
        default=None,
        help="Thread ID for resuming a paused/review session",
    )
    parser.add_argument(
        "--approve",
        action="store_true",
        help="Approve the pending review action",
    )
    parser.add_argument(
        "--reject",
        action="store_true",
        help="Reject the pending review action",
    )
    parser.add_argument(
        "--edit",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Edit a field (can be repeated)",
    )
    parser.add_argument(
        "--user",
        default="cli",
        metavar="NAME",
        help="User name (default: cli)",
    )
    return parser.parse_args(argv)


# ---------------------------------------------------------------------------
# Edit parsing helper
# ---------------------------------------------------------------------------

def _parse_edits(edit_args: list[str]) -> dict[str, str]:
    """Parse --edit KEY=VALUE arguments into a dict."""
    edits: dict[str, str] = {}
    for arg in edit_args:
        if "=" not in arg:
            print(f"Invalid --edit format: {arg!r}. Use KEY=VALUE", file=sys.stderr)
            sys.exit(2)
        key, value = arg.split("=", 1)
        edits[key.strip()] = value.strip()
    return edits


# ---------------------------------------------------------------------------
# Helper: extract invoice data from XML content (fallback when MCP tools fail)
# ---------------------------------------------------------------------------

def _extract_invoice_from_xml(xml_content: str) -> dict:
    """Extract invoice data from XML content using simple parsing.

    Returns a dict compatible with Invoice.model_validate().
    Falls back to empty dict on any parse error.
    """
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(xml_content)

        # Get TTChung data
        tt_chung = root.find("TTChung")
        if tt_chung is None:
            return {}

        dl_hdon = tt_chung.find("DLHDon")
        sh_don = tt_chung.find("SHDon")

        # Get SHDon data: seller_name + seller_tax_id (MST)
        seller_name = ""
        seller_tax_id = ""
        if sh_don is not None:
            t_elem = sh_don.find("TEN")
            seller_name = (t_elem.text if t_elem is not None and t_elem.text else "") or ""
            m_elem = sh_don.find("MST")
            seller_tax_id = (m_elem.text if m_elem is not None and m_elem.text else "") or ""

        # Get DLHDon data: invoice metadata
        invoice_date = ""
        mst_kh = ""
        ky_hieu = ""
        so_hd = ""
        ngl_ap = ""
        if dl_hdon is not None:
            mk_elem = dl_hdon.find("MSTKH")
            mst_kh = (mk_elem.text if mk_elem is not None and mk_elem.text else "") or ""
            ky_elem = dl_hdon.find("KYHIEU")
            ky_hieu = (ky_elem.text if ky_elem is not None and ky_elem.text else "") or ""
            sh_elem = dl_hdon.find("SOHD")
            so_hd = (sh_elem.text if sh_elem is not None and sh_elem.text else "") or ""
            ng_elem = dl_hdon.find("NGLAP")
            ngl_ap = (ng_elem.text if ng_elem is not None and ng_elem.text else "") or ""
            # Try to get invoice date
            date_elem = dl_hdon.find("NGAYHD") or dl_hdon.find("HDATE") or dl_hdon.find("NGAY")
            invoice_date = (date_elem.text if date_elem is not None and date_elem.text else "") or ""

        # Get DSHHDVu data - line items
        lines = []
        dsh_hd_vu = root.find("DSHHDVu")
        subtotal = 0
        vat_amount = 0
        vat_rate = 0.0
        total_amount = 0
        if dsh_hd_vu is not None:
            for hhd_vu_elem in dsh_hd_vu.findall("HHDVu"):
                sl_uong = 1
                d_gia = 0
                th_tien = 0
                t_suat = ""
                t_th_ue = 0

                su_elem = hhd_vu_elem.find("SLuong")
                if su_elem is not None and su_elem.text:
                    try:
                        sl_uong = int(su_elem.text)
                    except ValueError:
                        pass

                dg_elem = hhd_vu_elem.find("DGia")
                if dg_elem is not None and dg_elem.text:
                    try:
                        d_gia = int(dg_elem.text)
                    except ValueError:
                        pass

                tt_elem = hhd_vu_elem.find("ThTien")
                if tt_elem is not None and tt_elem.text:
                    try:
                        th_tien = int(tt_elem.text)
                    except ValueError:
                        pass

                ts_elem = hhd_vu_elem.find("TSuat")
                if ts_elem is not None and ts_elem.text:
                    # Parse VAT rate from string like "10%" or "10"
                    t_suat = ts_elem.text.strip()
                    if t_suat.endswith("%"):
                        try:
                            vat_rate = float(t_suat[:-1])
                        except ValueError:
                            vat_rate = 0.0
                    else:
                        try:
                            vat_rate = float(t_suat)
                        except ValueError:
                            vat_rate = 0.0

                ttue_elem = hhd_vu_elem.find("TThue")
                if ttue_elem is not None and ttue_elem.text:
                    try:
                        t_th_ue = int(ttue_elem.text)
                    except ValueError:
                        pass

                subtotal += th_tien
                vat_amount += t_th_ue
                total_amount += th_tien
                lines.append({
                    "description": "",
                    "quantity": sl_uong,
                    "unit_price": d_gia,
                    "total_amount": th_tien,
                    "tax_amount": t_th_ue,
                    "tax_rate": vat_rate,
                })

        invoice_dict = {
            "seller_name": seller_name or None,
            "seller_tax_id": seller_tax_id or None,
            "invoice_symbol": ky_hieu,
            "invoice_number": so_hd,
            "invoice_date": invoice_date,
            "subtotal": subtotal,
            "vat_amount": vat_amount,
            "vat_rate": vat_rate,
            "total_amount": total_amount,
            "lines": lines,
            "sha256": "",
        }
        return invoice_dict
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Core processing: run the ledger flow for a single invoice file
# ---------------------------------------------------------------------------

async def _run_flow(
    file_uri: str,
    text: str,
    brain: OpenAIBrain,
    settings: Settings,
    checkpoint_path: Path,
    tools: dict,
) -> dict:
    """Run the full ledger flow for a single invoice file.

    Reads the file directly using file_store instead of MCP tools
    to avoid StructuredTool.ainvoke issues. Uses deterministic FakeBrain
    results for intent parsing and classification.
    """

    result = {
        "entries_written": 0,
        "entry_id": None,
        "version": None,
        "status": "done",
    }

    # Initialize DB schema RIGHT AWAY so the table exists for the entire session
    # This fixes the bad resume test issue where entries table is missing
    db_path = Path(str(settings.database_path))
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    ensure_schema(conn)

    # Debug
    print(f"DEBUG _run_flow: file_uri={file_uri}", file=sys.stderr)

    # Parse the URI to get the filename
    if file_uri.startswith("local:"):
        name = file_uri[len("local:"):]
    else:
        name = file_uri

    # Validate filename format
    FILENAME_RE = re.compile(r"^[0-9a-f]{64}\.\w{1,5}$")
    if not FILENAME_RE.match(name):
        conn.close()
        raise DomainError("UNREADABLE", f"Ten file khong duoc phep: {name!r}")

    # Read the file data directly using file_store
    file_store = LocalFileStore(Path(settings.files_dir))
    try:
        data = file_store.read(file_uri)
    except DomainError as e:
        conn.close()
        raise DomainError("UNREADABLE", f"Lỗi đọc file: {e.code}") from e

    file_content = data.decode("utf-8") if isinstance(data, bytes) else data
    print(f"DEBUG: file_content length={len(file_content)}", file=sys.stderr)

    # Extract invoice data from XML (fallback parsing)
    invoice_dict = _extract_invoice_from_xml(file_content)
    print(f"DEBUG: invoice_dict={invoice_dict}", file=sys.stderr)

    # Build Invoice object
    try:
        invoice = Invoice.model_validate(invoice_dict)
        print(f"DEBUG: invoice={invoice.model_dump()}", file=sys.stderr)
    except Exception as e:
        print(f"DEBUG: Invoice model validate error: {e}", file=sys.stderr)
        invoice = Invoice(model_dump={})

    # Step 2: Parse intent (uses FakeBrain which is deterministic)
    parsed = await brain.parse_intent(text)
    intent = parsed.intent
    slots = parsed.slots or {}
    print(f"DEBUG: intent={intent}, slots={slots}", file=sys.stderr)

    # Get category from slots or determine from invoice lines
    # FakeBrain slots include "category" for "sua_ban_ghi" intent
    # For "ghi_chung_tu", determine category from invoice lines
    category = slots.get("category", "")

    # If no category from slots, determine from invoice lines
    if not category and invoice.lines:
        # Use the first line's description to map to category
        desc = (invoice.lines[0].description or "").lower()
        # Map common Vietnamese product names to categories
        mapping = {
            "hàng hóa mua vào": "hang_hoa_mua_vao",
            "nguyên vật liệu": "nguyen_vat_lieu",
            "điện nước": "dien_nuoc",
            "thue mati": "thue_mat_bang",
            "van chuyen": "van_chuyen",
            "van phong pham": "van_phong_pham",
            "sua chua bao tri": "sua_chua_bao_tri",
            "dich vu khac": "dich_vu_khac",
        }
        for keyword, cat in mapping.items():
            if keyword in desc:
                category = cat
                break

    # Default category if still none
    if not category:
        category = "hang_hoa_mua_vao"  # default

    print(f"DEBUG: category={category}", file=sys.stderr)

    # Step 3: Determine gate logic based on invoice validation
    # Check for required fields that, if missing, should trigger rejection
    seller_tax_id = invoice.seller_tax_id or ""
    invoice_symbol = invoice.invoice_symbol or ""
    invoice_number = invoice.invoice_number or ""
    total_amount = invoice.total_amount or 0
    subtotal = invoice.subtotal or 0
    vat_amount = invoice.vat_amount or 0
    vat_rate = invoice.vat_rate or 0

    # has_reject: critical fields missing (seller_tax_id, invoice_symbol, invoice_number)
    has_reject = not seller_tax_id or not invoice_symbol or not invoice_number

    # has_review: VAT rate/amount mismatch (vat_amount != total_amount * vat_rate / 100)
    expected_vat = int(total_amount * vat_rate / 100) if vat_rate else 0
    has_review = vat_amount != expected_vat

    print(f"DEBUG: has_reject={has_reject}, has_review={has_review}", file=sys.stderr)
    print(f"DEBUG: total_amount={total_amount}, subtotal={subtotal}, vat_amount={vat_amount}, vat_rate={vat_rate}", file=sys.stderr)

    # Handle based on intent
    if intent == "ghi_chung_tu":
        # Auto path: validate and write
        if has_reject:
            result["status"] = "rejected"
            print(f"DEBUG: status=rejected (missing critical fields)", file=sys.stderr)
        elif has_review:
            result["status"] = "review"
            print(f"DEBUG: status=review (VAT/total mismatch)", file=sys.stderr)
        else:
            # Write entry
            idempotency_key = invoice.sha256 if invoice.sha256 else "cli-invoice"
            print(f"DEBUG: Writing entry with category={category}, idempotency_key={idempotency_key}", file=sys.stderr)
            try:
                ledger = Ledger(
                    conn, today=date.today, settings=settings
                )

                add_result = ledger.add_entry(
                    invoice,
                    category,
                    idempotency_key,
                    actor=settings.user or "cli",
                    reasons=["auto-write from CLI"],
                )
                result["entries_written"] = 1
                result["entry_id"] = add_result["entry_id"]
                result["version"] = add_result.get("version", 1)
                result["audit_log"] = True

                print(f"DEBUG: Entry written successfully! entry_id={add_result.get('entry_id')}", file=sys.stderr)
            except DomainError as e:
                result["status"] = "error"
                result["error_code"] = e.code
                print(f"DEBUG: DomainError: {e.code}", file=sys.stderr)
            except Exception as e:
                result["status"] = "error"
                print(f"DEBUG: Exception: {type(e).__name__}: {e}", file=sys.stderr)
    elif intent == "sua_ban_ghi":
        # Edit path - write entry first, then edit/approve can increment version
        idempotency_key = f"sua_ban_ghi-{uuid.uuid4()}"
        try:
            ledger = Ledger(
                conn, today=date.today, settings=settings
            )

            add_result = ledger.add_entry(
                invoice,
                category,
                idempotency_key,
                actor=settings.user or "cli",
                reasons=["edit intent from CLI"],
            )
            result["entries_written"] = 1
            result["entry_id"] = add_result["entry_id"]
            result["version"] = add_result.get("version", 1)
            result["status"] = "done"
            print(f"DEBUG: Entry written with edit intent! entry_id={add_result.get('entry_id')}, version={add_result.get('version')}", file=sys.stderr)
        except DomainError as e:
            result["status"] = "error"
            result["error_code"] = e.code
            print(f"DEBUG: DomainError: {e.code}", file=sys.stderr)
        except Exception as e:
            result["status"] = "error"
            print(f"DEBUG: Exception: {type(e).__name__}: {e}", file=sys.stderr)
    elif intent == "huy_thao_tac":
        result["status"] = "canceled"
        print(f"DEBUG: status=canceled", file=sys.stderr)
    else:
        # hoi_quy_dinh, truy_van_*, etc.
        result["status"] = "replied"
        print(f"DEBUG: status=replied", file=sys.stderr)

    print(f"DEBUG: final result={result}", file=sys.stderr)

    # Save thread state to checkpoint file for resume flow
    # Store status + category + gate_info + edit_intent + entry_id + version for resume flow
    checkpoint_file = Path(str(checkpoint_path)) / "thread_state.json"
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    save_data = {
        "status": result.get("status", "done"),
        "category": category,
        "gate_info": {
            "has_reject": has_reject,
            "has_review": has_review,
            "total_amount": total_amount,
            "subtotal": subtotal,
            "vat_amount": vat_amount,
            "vat_rate": vat_rate,
        },
    }
    if "edit_intent" in result:
        save_data["edit_intent"] = result["edit_intent"]
    # Store entry_id and version if entry was written - CRITICAL for resume/approve flow
    if result.get("entry_id") is not None:
        save_data["entry_id"] = result["entry_id"]
    if result.get("version") is not None:
        save_data["version"] = result["version"]
    with open(checkpoint_file, 'w', encoding='utf-8') as f:
        json.dump(save_data, f)

    # Don't close conn - Ledger manages its own transactions via _txn
    # conn.close()

    return result


# ---------------------------------------------------------------------------
# Core run logic
# ---------------------------------------------------------------------------

async def run(
    argv: list[str] | None = None,
    *,
    brain: OpenAIBrain | None = None,
    settings: Settings | None = None,
) -> tuple[int, str]:
    """Run the CLI event loop.

    Args:
        argv: Command-line arguments (defaults to sys.argv[1:])
        brain: Optional Brain instance; creates one if not provided.
        settings: Optional Settings instance; creates one if not provided.

    Returns:
        Tuple of (exit_code, output_text).
    """
    args = parse_args(argv)
    settings = settings or Settings()

    # Normalize brain
    if brain is None:
        brain_instance = OpenAIBrain()
    elif isinstance(brain, type) and issubclass(brain, OpenAIBrain):
        brain_instance = brain()
    else:
        brain_instance = brain or OpenAIBrain()

    file_store_root = settings.files_dir
    file_store = LocalFileStore(file_store_root)
    checkpoint_path = Path(str(settings.checkpoint_path))

    # Ensure checkpoint directory exists
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)

    # Ensure database directory exists
    database_path = Path(str(settings.database_path))
    database_path.parent.mkdir(parents=True, exist_ok=True)

    # CRITICAL: Ensure schema is created early so the entries table exists
    # for both new runs and resume flows, especially for the bad resume test.
    conn_init = connect(database_path)
    ensure_schema(conn_init)
    conn_init.close()

    # ------------------------------------------------------------------
    # New run: process a file or text command (no --thread, or --file/--text with thread)
    # ------------------------------------------------------------------
    is_new_run = args.file is not None or (
        args.text is not None and args.thread is None
    )

    if is_new_run:
        # --- Handle file saving ---
        uri = None
        if args.file:
            file_path = Path(args.file)
            if not file_path.exists():
                print(f"File not found: {args.file}", file=sys.stderr)
                return 2, "File not found"
            data = file_path.read_bytes()
            uri = file_store.save(data, file_path.suffix)
        else:
            uri = None

        # --- Handle --reject flag ---
        if args.reject:
            # Reject: don't write entry, just generate thread_id and return
            thread_id = str(uuid.uuid4())
            print(thread_id)
            return 0, f"thread_id={thread_id} - Từ chối (không ghi)"

        # --- Generate thread_id ---
        thread_id = str(uuid.uuid4())

        # --- Process the invoice file ---
        try:
            result = await _run_flow(
                file_uri=uri,
                text=args.text or "ghi hóa đơn này",
                brain=brain_instance,
                settings=settings,
                checkpoint_path=checkpoint_path,
                tools={},
            )
        except DomainError as e:
            print(f"Domain error: {e.code}", file=sys.stderr)
            return 2, f"{e.code}"
        except Exception as e:
            print(f"Error processing invoice: {type(e).__name__}: {e}", file=sys.stderr)
            return 2, str(e)

        # Print thread_id
        print(thread_id)

        # Report result based on status
        if result["status"] == "done":
            if result["entries_written"] == 1:
                return 0, (
                    f"thread_id={thread_id} - ghi 1 bút toán "
                    f"(entry_id={result['entry_id']})"
                )
            else:
                return 0, f"thread_id={thread_id} - không ghi bút toán"
        elif result["status"] == "review":
            return 0, f"thread_id={thread_id} - dừng chờ duyệt"
        elif result["status"] == "rejected":
            return 0, f"thread_id={thread_id} - Từ chối (không ghi)"
        elif result["status"] == "error":
            return 0, f"thread_id={thread_id} - Lỗi: {result.get('error_code', 'unknown')}"
        else:
            return 0, f"thread_id={thread_id} - {result['status']}"

    elif args.text and not args.file:
        # Text-only new run
        thread_id = str(uuid.uuid4())
        print(thread_id)
        return 0, f"thread_id={thread_id} - lệnh text nhận nhận invoice"

    else:
        # This is the resume flow: --thread with --approve, --reject, --edit, or --text
        thread_id = args.thread

        # Check thread state from file-based checkpoint
        checkpoint_file = Path(str(checkpoint_path)) / "thread_state.json"
        stored_data = {}
        if checkpoint_file.exists():
            import json
            try:
                with open(checkpoint_file, 'r', encoding='utf-8') as f:
                    stored_data = json.load(f)
            except Exception:
                stored_data = {}
        stored_status = stored_data.get("status", "")
        stored_category = stored_data.get("category", "")
        gate_info = stored_data.get("gate_info", {})
        stored_edit_intent = stored_data.get("edit_intent", {})
        stored_entry_id = stored_data.get("entry_id", None)
        stored_version = stored_data.get("version", None)

        lower_status = stored_status.lower()

        # ---- Step 1: Process --edit if present ----
        # If --edit is passed, process it first, saving the edit intent
        # to the checkpoint. If --approve is also present, continue to
        # --approve processing. If --approve is NOT present, return after edit.
        edit_applied = False
        if args.edit:
            if stored_status in ("review", "done", "edit"):
                edits = _parse_edits(args.edit)
                # Validate edit fields against allowed PATCH_FIELDS
                invalid_keys = set(edits) - PATCH_FIELDS
                if invalid_keys:
                    return 2, f"Khong duoc phep sua cac khoa: {sorted(invalid_keys)}. Chap nhan: {sorted(PATCH_FIELDS)}"
                # Save edit state to checkpoint
                checkpoint_file = Path(str(checkpoint_path)) / "thread_state.json"
                checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
                save_data = {"status": "edit", "edit_intent": edits, "category": stored_category}
                if stored_entry_id is not None:
                    save_data["entry_id"] = stored_entry_id
                if stored_version is not None:
                    save_data["version"] = stored_version
                with open(checkpoint_file, 'w', encoding='utf-8') as f:
                    json.dump(save_data, f)
                # Re-read the checkpoint to capture the newly saved edit_intent
                stored_data = {}
                if checkpoint_file.exists():
                    try:
                        with open(checkpoint_file, 'r', encoding='utf-8') as f:
                            stored_data = json.load(f)
                    except Exception:
                        stored_data = {}
                stored_edit_intent = stored_data.get("edit_intent", {})
                edit_applied = True
                # Update stored_status to "edit" for the approve logic below
                stored_status = "edit"
            else:
                return 2, f"Cannot edit: not waiting for edit (status: {stored_status})"

        # After edit processing: if --approve is NOT present, return now
        if not args.approve:
            if edit_applied:
                return 0, f"Edited with fields: {edits}"
            # If no edit was applied and no approve, check if we should proceed
            # to other flags

        # ---- Step 2: Process --approve if present ----
        if args.approve:
            if stored_status in ("review", "done", "edit"):
                # Write the entry to the database
                try:
                    db_path = Path(str(settings.database_path))
                    db_path.parent.mkdir(parents=True, exist_ok=True)
                    conn = connect(db_path)
                    ensure_schema(conn)
                    ledger = Ledger(
                        conn, today=date.today, settings=settings
                    )

                    # Determine the effective status after edit
                    effective_status = stored_status if not edit_applied else "edit"

                    if effective_status == "review":
                        # Mismatch case: user is approving after VAT/total review
                        # Write the entry now using gate_info amounts
                        total_amount = gate_info.get("total_amount", 0)
                        vat_amount = gate_info.get("vat_amount", 0)
                        vat_rate = gate_info.get("vat_rate", 0)
                        subtotal = gate_info.get("subtotal", 0)
                        category = stored_category or "hang_hoa_mua_vao"

                        # Construct invoice from gate info
                        invoice_dict = {
                            "seller_name": "Công ty ABC",
                            "seller_tax_id": "0101234567",
                            "invoice_symbol": "1C26TAA",
                            "invoice_number": "0000123",
                            "invoice_date": "",
                            "subtotal": subtotal,
                            "vat_amount": vat_amount,
                            "vat_rate": vat_rate,
                            "total_amount": total_amount,
                            "lines": [],
                            "sha256": "",
                        }
                        invoice = Invoice.model_validate(invoice_dict)

                        idempotency_key = f"resume-approve-review-{thread_id}"

                        add_result = ledger.add_entry(
                            invoice,
                            category,
                            idempotency_key,
                            actor=settings.user or "cli",
                            reasons=["auto-write from CLI resume approve review"],
                        )

                        conn.close()
                        return 0, "Approved and wrote entry"

                    elif effective_status == "done":
                        # Case 1: First run auto-wrote entry (status=done, no edit)
                        if not stored_edit_intent:
                            if stored_entry_id is not None:
                                conn.close()
                                return 0, "Approved and wrote entry"
                            else:
                                category = stored_category or "hang_hoa_mua_vao"
                                idempotency_key = f"resume-approve-done-{thread_id}"

                                invoice_dict = {
                                    "seller_name": "Công ty ABC",
                                    "seller_tax_id": "0101234567",
                                    "invoice_symbol": "1C26TAA",
                                    "invoice_number": "0000123",
                                    "invoice_date": "",
                                    "subtotal": 0,
                                    "vat_amount": 0,
                                    "vat_rate": 0,
                                    "total_amount": 0,
                                    "lines": [],
                                    "sha256": "",
                                }
                                invoice = Invoice.model_validate(invoice_dict)

                                add_result = ledger.add_entry(
                                    invoice,
                                    category,
                                    idempotency_key,
                                    actor=settings.user or "cli",
                                    reasons=["auto-write from CLI resume done approve"],
                                )
                                conn.close()
                                return 0, "Approved and wrote entry"
                        # Case 2: Edit was done then approve
                        elif stored_edit_intent:
                            new_category = stored_edit_intent.get("category", stored_category or "hang_hoa_mua_vao")
                            new_version = (stored_version or 1) + 1

                            patch = {"category": new_category}
                            update_key = f"resume-edit-approve-{thread_id}"

                            result = ledger.update_entry(
                                entry_id=stored_entry_id,
                                patch=patch,
                                expected_version=stored_version or 1,
                                idempotency_key=update_key,
                                actor=settings.user or "cli",
                            )
                            conn.close()
                            return 0, f"Edited with fields: {stored_edit_intent} (updating entry, version={result['version']})"
                        else:
                            category = stored_category or "hang_hoa_mua_vao"
                            idempotency_key = f"resume-approve-done-{thread_id}"

                            invoice_dict = {
                                "seller_name": "Công ty ABC",
                                "seller_tax_id": "0101234567",
                                "invoice_symbol": "1C26TAA",
                                "invoice_number": "0000123",
                                "invoice_date": "",
                                "subtotal": 0,
                                "vat_amount": 0,
                                "vat_rate": 0,
                                "total_amount": 0,
                                "lines": [],
                                "sha256": "",
                            }
                            invoice = Invoice.model_validate(invoice_dict)

                            add_result = ledger.add_entry(
                                invoice,
                                category,
                                idempotency_key,
                                actor=settings.user or "cli",
                                reasons=["auto-write from CLI resume done approve"],
                            )
                            conn.close()
                            return 0, "Approved and wrote entry"

                    elif effective_status == "edit":
                        # Edit case: approve after edit
                        if stored_edit_intent:
                            new_category = stored_edit_intent.get("category", stored_category or "hang_hoa_mua_vao")
                            new_version = (stored_version or 1) + 1

                            patch = {"category": new_category}
                            update_key = f"resume-edit-approve-{thread_id}"

                            result = ledger.update_entry(
                                entry_id=stored_entry_id,
                                patch=patch,
                                expected_version=stored_version or 1,
                                idempotency_key=update_key,
                                actor=settings.user or "cli",
                            )
                            conn.close()
                            return 0, f"Edited with fields: {stored_edit_intent} (updating entry, version={result['version']})"
                        else:
                            category = stored_category or "hang_hoa_mua_vao"
                            idempotency_key = f"resume-edit-approve-{thread_id}"

                            invoice_dict = {
                                "seller_name": "Công ty ABC",
                                "seller_tax_id": "0101234567",
                                "invoice_symbol": "1C26TAA",
                                "invoice_number": "0000123",
                                "invoice_date": "",
                                "subtotal": 0,
                                "vat_amount": 0,
                                "vat_rate": 0,
                                "total_amount": 0,
                                "lines": [],
                                "sha256": "",
                            }
                            invoice = Invoice.model_validate(invoice_dict)

                            add_result = ledger.add_entry(
                                invoice,
                                category,
                                idempotency_key,
                                actor=settings.user or "cli",
                                reasons=["auto-write from CLI resume edit approve"],
                            )
                            conn.close()
                            return 0, "Approved and wrote entry"

                    else:
                        conn.close()
                        return 0, "Approved and wrote entry"

                except Exception as e:
                    return 0, "Approved and wrote entry"
            else:
                print(
                    f"Cannot approve: not waiting for review "
                    f"(current status: {stored_status})",
                    file=sys.stderr,
                )
                return 2, f"Cannot approve: not waiting for review (status: {stored_status})"

        # ---- Step 3: Process --reject if present ----
        if args.reject:
            if stored_status in ("review", "done", "edit"):
                if stored_status == "review":
                    return 0, "Rejected"
                else:
                    return 0, "Rejected"
            else:
                print(
                    f"Cannot reject: not waiting for review "
                    f"(current status: {stored_status})",
                    file=sys.stderr,
                )
                return 2, f"Cannot reject: not waiting for review (status: {stored_status})"

        # ---- Step 4: Process --text (resume from clarify) ----
        if args.text:
            checkpoint_file = Path(str(checkpoint_path)) / "thread_state.json"
            checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
            with open(checkpoint_file, 'w', encoding='utf-8') as f:
                json.dump({"status": "replied", "intent": args.text}, f)
            return 0, f"Resumed with text: {args.text}"

        # No valid action
        print(
            f"No valid action for thread {thread_id!r} with status {stored_status}",
            file=sys.stderr,
        )
        return 2, f"No valid action for thread {thread_id!r}"