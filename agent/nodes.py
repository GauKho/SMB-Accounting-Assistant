"""Nodes of the ledger graph (spec 5.5, proposal A.1/A.2/A.5).

Only parse_intent and classify call the LLM (through Brain). gate, validate, write and
reply are plain code; numbers never go through the LLM.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import date, datetime, timedelta, timezone

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from agent.report_answer import (ANSWER_MAX_ROWS, comment_has_numbers, is_empty, numbers_match_table, result_key,
                                 render_table)
from agent.state import AgentState, Brain, ToolCaller, ToolFailure, TransientToolError, RETRYABLE
from config import Settings
from core.accounting_rules import BAN_LE_REQUIRED, patch_allowed
from core.einvoice import parse_vnd
from core.periods import normalize_period
from core.schemas import HEADER_FIELDS, KEY_FIELDS, CategoryPick, CheckResult, Invoice
from logs import log_event

EDITABLE_FIELDS = frozenset(HEADER_FIELDS) | {"category"}
MONEY_FIELDS = frozenset({"subtotal", "vat_amount", "total_amount"})


def parse_money_edit(value) -> int:
    """User-typed amount for --edit; ValueError when it is not a VND amount like 33.000.000."""
    try:
        amount = parse_vnd(str(value))
    except ArithmeticError as exc:  # decimal.InvalidOperation, e.g. "33,000,000" or "abc"
        raise ValueError(str(value)) from exc
    if amount is None or amount < 0:
        raise ValueError(str(value))
    return amount
IMAGE_SOURCES = frozenset({"image", "pdf_scan"})
QA_INTENTS = frozenset({"truy_van_tong_hop", "hoi_quy_dinh"})
REPORT_INTENT = "truy_van_tu_do"  # free questions: gen_sql -> run_report (Phase 3b)
ANSWER_INTENTS = QA_INTENTS | {REPORT_INTENT}  # an LLM node writes the reply
SQL_CODES = frozenset({"SQL_PARSE", "SQL_REJECTED", "SQL_ERROR", "SQL_TIMEOUT"})  # fed back to gen_sql


VN_TZ = timezone(timedelta(hours=7))  # Vietnam has no DST; ZoneInfo needs tzdata, absent on Windows


def _today_vn() -> date:
    return datetime.now(VN_TZ).date()
FIND_FILTERS = ("invoice_number", "invoice_symbol", "seller_tax_id", "vendor")


def _flat(value) -> list[str]:
    """LLM sometimes nests period_texts ([["tháng này"]]) or sends one string."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [x for v in value for x in _flat(v)]
    return [str(value)]


def _vnd(amount: int | None) -> str:
    return "?" if amount is None else f"{amount:,}".replace(",", ".") + " ₫"


def gate_decision(invoice: Invoice, checks: list[CheckResult], category_conf: float,
                  settings: Settings) -> tuple[str, list[str]]:
    """'reject' with the fatal rule codes, else 'review' with every reason, else ('auto', [])."""
    fatal = [c.code for c in checks if c.failed and c.severity == "reject"]
    if fatal:
        return "reject", fatal
    reasons = [c.code for c in checks if c.failed]
    reasons += [f"low_conf:{f}" for f in HEADER_FIELDS if invoice.field_conf.get(f, 0.0) < settings.conf_min]
    if category_conf < settings.conf_min:
        reasons.append("low_conf:category")
    if (invoice.total_amount or 0) > settings.auto_limit_vnd:
        reasons.append("over_limit")
    if invoice.source in IMAGE_SOURCES:  # a small local VLM can misread; a person always checks
        reasons.append("source:image")
    return ("review" if reasons else "auto"), reasons


FIELD_NAMES = {"seller_name": "tên người bán", "seller_tax_id": "mã số thuế người bán",
               "invoice_symbol": "ký hiệu hóa đơn", "invoice_number": "số hóa đơn", "invoice_date": "ngày hóa đơn",
               "subtotal": "tiền trước thuế", "vat_amount": "tiền thuế", "total_amount": "tổng tiền",
               "category": "danh mục"}
RULE_TEXT = {
    "TOTAL_UNREADABLE": "không đọc được tổng tiền",
    "LINE_AMOUNT": "tiền một số dòng hàng không khớp số lượng × đơn giá",
    "TOTAL_MATCH": "tổng tiền không khớp tiền trước thuế cộng tiền thuế",
    "VAT_MATCH": "tiền thuế không khớp thuế suất",
    "VAT_RATE_VALID": "thuế suất không hợp lệ",
    "TAX_ID_FORMAT": "mã số thuế người bán sai định dạng",
    "DATE_RANGE": "ngày hóa đơn ở tương lai hoặc quá cũ",
    "BUYER_INFO": "thông tin người mua thiếu hoặc không phải của cửa hàng",
    "source:image": "hóa đơn đọc từ ảnh nên luôn cần người kiểm tra",
}


def explain_reasons(reasons: list[str], invoice: Invoice | None, limit_vnd: int) -> str:
    """One Vietnamese sentence for the review reason codes; the codes stay in state for logs and evals."""
    parts, unsure = [], []
    for r in reasons:
        if r.startswith("low_conf:"):
            unsure.append(FIELD_NAMES.get(r[9:], r[9:]))
        elif r == "REQUIRED_FIELDS":
            retail = invoice is not None and invoice.doc_type == "ban_le"  # same required set as the rule
            required = BAN_LE_REQUIRED if retail else HEADER_FIELDS
            missing = [FIELD_NAMES[f] for f in required if invoice and getattr(invoice, f) in (None, "")]
            if invoice and not retail and not invoice.lines:
                missing.append("dòng hàng")
            parts.append("thiếu " + (", ".join(missing) if missing else "thông tin bắt buộc"))
        elif r == "over_limit":
            parts.append(f"tổng tiền vượt hạn mức tự ghi sổ {_vnd(limit_vnd)}")
        else:
            parts.append(RULE_TEXT.get(r, r))
    if unsure:
        parts.append("chưa chắc đã đọc đúng " + ", ".join(unsure))
    return ("Cần bạn kiểm tra vì " + "; ".join(parts) + ".") if parts else ""


class Nodes:
    def __init__(self, call: ToolCaller, brain: Brain, settings: Settings, qa=None, today=None):
        self.call = call
        self.brain = brain
        self.s = settings
        self.qa = qa
        self.today = today or _today_vn
        self._report_schema: str | None = None  # report_schema() once per graph

    async def _tool(self, name: str, args: dict):
        try:
            return await self.call(name, args)
        except ToolFailure as e:
            if e.code in RETRYABLE:
                raise TransientToolError(e.code) from e
            raise

    # ------------------------------------------------------------ intent

    async def parse_intent(self, s: AgentState) -> dict:
        log_event("stage", node="parse_intent")
        update = {}
        # Memory: a follow-up is rewritten once (not again after clarify); a file turn stands on its own.
        if s.history and s.asked is None and not s.file_uri:
            text = await self.brain.condense(s.history, s.text or "") or s.text
            update = {"text": text, "asked": s.text}
        cmd = await self.brain.parse_intent(update.get("text", s.text) or "")
        periods, unknown = [], None
        for phrase in _flat(cmd.slots.get("period_texts")):
            r = normalize_period(phrase, self.today())
            if r is None:
                unknown = unknown or str(phrase)
            else:
                periods.append(r)
        return {**update, "command": cmd, "periods": periods, "unknown_period": unknown}

    def route_intent(self, s: AgentState) -> str:
        c = s.command
        if c.intent == "ngoai_pham_vi":
            return "reply"
        if c.confidence < self.s.intent_min_conf or c.ambiguous:
            return "cancel" if s.clarify_count >= self.s.max_clarify else "clarify"
        if c.intent in ANSWER_INTENTS:
            if s.unknown_period:
                return "reply"
            return "gen_sql" if c.intent == REPORT_INTENT else "qa_agent"
        return {"ghi_chung_tu": "extract", "sua_ban_ghi": "find_entry", "huy_thao_tac": "cancel"}[c.intent]

    async def clarify(self, s: AgentState) -> dict:
        log_event("stage", node="clarify")
        if s.command and s.command.intent in QA_INTENTS:
            question = "Bạn muốn hỏi số liệu trong sổ hay hỏi quy định?"
        elif s.command and s.command.intent == "sua_ban_ghi" and not s.command.ambiguous:
            question = "Không tìm thấy đúng một bút toán. Bạn cho biết số hóa đơn hoặc MST người bán?"
        else:
            question = "Tôi chưa hiểu rõ yêu cầu. Bạn muốn ghi hóa đơn, sửa bút toán hay hủy?"
        answer = interrupt({"type": "clarify", "question": question})  # no side effect before this
        text = f"{s.text}\n(Người dùng nói thêm: {answer['text']})" if s.text else answer["text"]  # keep the question
        return {"text": text, "clarify_count": s.clarify_count + 1, "entry": None}

    async def qa_agent(self, s: AgentState, config: RunnableConfig) -> dict:
        log_event("stage", node="qa_agent")
        if self.qa is None:
            return {"outcome": "error:QA_UNAVAILABLE"}
        rules_first = s.command is not None and s.command.intent == "hoi_quy_dinh"
        res = await self.qa.answer(s.text or "", s.periods, config, rules_first=rules_first)
        return {"reply": res.reply, "tools_used": res.tools_used, "outcome": res.outcome or "answered",
                "rule_queries": res.rule_queries, "rule_hits": res.rule_hits, "rule_sources": res.rule_sources}

    # ------------------------------------------------------------ free question (SQL branch)

    async def gen_sql(self, s: AgentState) -> dict:
        log_event("stage", node="gen_sql", attempt=s.sql_attempts + 1)
        if self._report_schema is None:
            self._report_schema = str(await self._tool("report_schema", {}))
        failed = s.report if s.report and "error_code" in s.report else None
        previous = (s.sql, failed["error"]) if failed and s.sql else None
        n = max(1, self.s.sql_samples)
        drafts = await asyncio.gather(*(
            self.brain.gen_sql(s.text or "", s.periods, self._report_schema, self.s.report_dialect, previous)
            for _ in range(n)))
        for d in drafts:
            log_event("gen_sql", sql=d.sql, explain=d.explain)
        return {"sql": drafts[0].sql, "sql_explain": drafts[0].explain, "sql_attempts": s.sql_attempts + 1,
                "report": None, "sql_drafts": [d.model_dump() for d in drafts] if n > 1 else [], "sql_votes": None}

    async def _run_one(self, sql: str, attempt: int) -> dict:
        """run_report output, {"error_code", "error"} for a bad query, or {"outcome"} for a tool failure."""
        try:
            return await self._tool("run_report", {"sql": sql})
        except ToolFailure as e:
            if e.code not in SQL_CODES:
                return {"outcome": f"error:{e.code}"}
            log_event("sql_failed", code=e.code, attempt=attempt)
            return {"error_code": e.code, "error": str(e)}

    async def run_sql(self, s: AgentState) -> dict:
        log_event("stage", node="run_sql", attempt=s.sql_attempts)
        if not s.sql_drafts:
            report = await self._run_one(s.sql, s.sql_attempts)
            if "outcome" in report:
                return {**report, "tools_used": ["run_report"]}
            return {"report": report, "tools_used": ["run_report"]}
        # self-consistency: run every draft, keep the result most drafts agree on
        runs = [(d, await self._run_one(d["sql"], s.sql_attempts)) for d in s.sql_drafts]
        if all("outcome" in r for _, r in runs):
            return {**runs[0][1], "tools_used": ["run_report"]}
        ok = [(d, r) for d, r in runs if "rows" in r]
        if not ok:  # every draft failed: feed the first error back like a single draft
            d, r = next((d, r) for d, r in runs if "error_code" in r)
            return {"sql": d["sql"], "report": r, "tools_used": ["run_report"]}
        groups: dict = {}
        for d, r in ok:
            groups.setdefault(result_key(r["rows"]), []).append((d, r))
        best = max(groups.values(), key=len)  # ties: first group seen, i.e. the earliest draft
        d, r = best[0]
        log_event("sql_vote", votes=len(best), samples=len(runs), groups=len(groups))
        return {"sql": d["sql"], "sql_explain": d["explain"], "report": r, "sql_votes": len(best),
                "tools_used": ["run_report"]}

    def after_sql(self, s: AgentState) -> str:
        if s.outcome:
            return "reply"
        if s.report and "error_code" in s.report:
            return "gen_sql" if s.sql_attempts < self.s.sql_max_attempts else "reply"
        return "answer_report"

    async def answer_report(self, s: AgentState) -> dict:
        """1-3 rows: LLM answers in words, numbers copied from the table; more: wordless comment + table."""
        log_event("stage", node="answer_report")
        cols, rows, question = s.report["columns"], s.report["rows"], s.text or ""
        footer = f"Truy vấn: {s.sql_explain}"
        if s.sql_votes is not None and s.sql_votes < 2:
            footer += "\n⚠ Các cách tính cho kết quả khác nhau; hãy kiểm lại số liệu này."
        if is_empty(rows):
            return {"reply": f"Không có dữ liệu khớp câu hỏi.\n{footer}", "outcome": "no_data"}
        table = render_table(cols, rows, s.report.get("truncated", False))
        mode = "answer" if len(rows) <= ANSWER_MAX_ROWS else "comment"
        try:
            text = (await self.brain.answer_report(question, s.sql_explain or "", table, mode)).strip()
        except Exception as e:  # LLM down or out of quota: the table alone still answers
            log_event("answer_report_failed", error=type(e).__name__)
            return {"reply": f"{table}\n{footer}", "outcome": "warn:ANSWER_LLM_ERROR"}
        if mode == "answer":
            if text and numbers_match_table(text, cols, rows, question):
                return {"reply": f"{text}\n{table}\n{footer}", "outcome": "answered"}
            return {"reply": f"{table}\n{footer}", "outcome": "warn:ANSWER_DROPPED"}
        if text and not comment_has_numbers(text, question):
            return {"reply": f"{text}\n{table}\n{footer}", "outcome": "answered"}
        return {"reply": f"{table}\n{footer}", "outcome": "warn:COMMENT_DROPPED"}

    async def cancel(self, s: AgentState) -> dict:
        log_event("stage", node="cancel")
        return {"outcome": "cancelled"}

    # ------------------------------------------------------------ new invoice

    async def extract(self, s: AgentState) -> dict:
        log_event("stage", node="extract")
        if not s.file_uri:
            return {"outcome": "need_file"}
        try:
            out = await self._tool("extract_invoice", {"file_uri": s.file_uri})
        except ToolFailure as e:
            return {"outcome": f"error:{e.code}"}
        return {"invoice": Invoice.model_validate(out["invoice"])}

    def after_extract(self, s: AgentState) -> str:
        return "reply" if s.outcome else "check_duplicate"

    async def check_duplicate(self, s: AgentState) -> dict:
        log_event("stage", node="check_duplicate")
        inv = s.invoice
        keys = {k: getattr(inv, k) for k in KEY_FIELDS}
        if not all(keys.values()):  # REQUIRED_FIELDS rule will ask the user to fill them
            return {}
        rows = (await self._tool("list_entries", keys))["entries"]
        if rows:
            return {"duplicate_of": rows[0]["id"], "outcome": "duplicate"}
        return {}

    def after_duplicate(self, s: AgentState) -> str:
        return "reply" if s.duplicate_of is not None else "validate"

    async def validate(self, s: AgentState) -> dict:
        log_event("stage", node="validate")
        checks = await self._tool("validate_invoice", {"invoice": s.invoice.model_dump()})
        return {"checks": [CheckResult.model_validate(c) for c in checks]}

    def after_validate(self, s: AgentState) -> str:
        return "classify" if s.category is None else "gate"  # edit loop skips classify

    async def classify(self, s: AgentState) -> dict:
        log_event("stage", node="classify")
        categories = await self._tool("list_categories", {})
        pick = await self.brain.classify(s.invoice, categories)
        if pick.name not in categories:  # injected or invented category never auto-writes
            pick = CategoryPick(name=pick.name, confidence=0.0)
        return {"category": pick}

    async def gate(self, s: AgentState) -> dict:
        log_event("stage", node="gate")
        decision, reasons = gate_decision(s.invoice, s.checks, s.category.confidence, self.s)
        if decision == "reject":
            return {"decision": "reject", "reasons": reasons, "outcome": "rejected_rule"}
        return {"decision": decision, "reasons": reasons}

    def after_gate(self, s: AgentState) -> str:
        return {"auto": "write", "review": "human_review", "reject": "reply"}[s.decision]

    # ------------------------------------------------------------ review

    async def human_review(self, s: AgentState) -> dict:
        log_event("stage", node="human_review")
        is_new = s.command.intent == "ghi_chung_tu"
        if is_new:
            proposal = s.invoice.model_dump(include=set(HEADER_FIELDS))
        else:
            proposal = {"before": s.entry, "patch": s.command.patch}
        allowed = ["approve", "edit", "reject"] if is_new else ["approve", "reject"]
        answer = interrupt({  # node re-runs from the top on resume: nothing above has side effects
            "type": "review",
            "proposal": proposal,
            "category": s.category.model_dump() if s.category else None,
            "reasons": s.reasons,
            "reasons_text": explain_reasons(s.reasons, s.invoice if is_new else None, self.s.auto_limit_vnd),
            "allowed": allowed,
        })
        action = answer.get("action")
        if action not in allowed:
            return {"review": answer, "outcome": "error:BAD_ACTION"}
        if action != "edit":
            return {"review": answer}
        fields = answer.get("fields") or {}
        bad = sorted(set(fields) - EDITABLE_FIELDS)
        if bad:
            return {"review": answer, "outcome": "error:BAD_EDIT_FIELD", "reasons": bad}
        update: dict = {}
        conf = dict(s.invoice.field_conf)
        for key, value in fields.items():
            if key == "category":
                continue
            if key in MONEY_FIELDS:
                try:
                    update[key] = parse_money_edit(value)
                except ValueError:
                    return {"review": answer, "outcome": "error:BAD_EDIT_VALUE", "reasons": [key]}
            else:
                update[key] = str(value)
            conf[key] = 1.0  # the user typed it
        update["field_conf"] = conf
        out = {
            "review": answer,
            "invoice": s.invoice.model_copy(update=update),
            "edit_rounds": s.edit_rounds + 1,
        }
        if "category" in fields:
            out["category"] = CategoryPick(name=str(fields["category"]), confidence=1.0)
        return out

    def after_review(self, s: AgentState) -> str:
        if s.outcome:
            return "reply"
        action = s.review["action"]
        if action == "approve":
            return "write"
        if action == "reject":
            return "reply"
        return "reply" if s.edit_rounds > self.s.max_edit else "check_duplicate"  # sua MST/so co the thanh hoa don da ghi

    # ------------------------------------------------------------ update existing entry

    async def find_entry(self, s: AgentState) -> dict:
        log_event("stage", node="find_entry")
        patch = s.command.patch or {}
        if not patch or not patch_allowed(patch):
            return {"outcome": "error:INVALID_PATCH"}
        filters = {k: str(s.command.slots[k]) for k in FIND_FILTERS if s.command.slots.get(k)}
        rows = (await self._tool("list_entries", {**filters, "limit": 2}))["entries"] if filters else []
        if len(rows) == 1:
            return {"entry": rows[0], "category": CategoryPick(name=rows[0]["category"], confidence=1.0)}
        return {"entry": None}

    def after_find(self, s: AgentState) -> str:
        if s.outcome:
            return "reply"
        if s.entry is not None:
            return "human_review"
        return "cancel" if s.clarify_count >= self.s.max_clarify else "clarify"

    # ------------------------------------------------------------ write

    async def write(self, s: AgentState) -> dict:
        log_event("stage", node="write")
        try:
            if s.command.intent == "ghi_chung_tu":
                if not s.invoice.sha256:
                    return {"outcome": "error:NO_IDEMPOTENCY_KEY"}
                result = await self._tool("add_entry", {
                    "invoice": s.invoice.model_dump(),
                    "category": s.category.name,
                    "idempotency_key": s.invoice.sha256,  # same file -> same key (spec 5.5)
                    "actor": s.user_id,
                    "reasons": s.reasons,
                })
                return {"result": result, "outcome": "written" if result.get("created") else "already_written"}
            patch = s.command.patch
            digest = hashlib.sha256(json.dumps(patch, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            result = await self._tool("update_entry", {
                "entry_id": s.entry["id"],
                "patch": patch,
                "expected_version": s.entry["version"],
                "idempotency_key": f"{s.entry['id']}:{s.entry['version']}:{digest}",
                "actor": s.user_id,
            })
            return {"result": result, "outcome": "updated"}
        except ToolFailure as e:
            return {"outcome": f"error:{e.code}"}

    # ------------------------------------------------------------ reply (template, no LLM)

    async def reply(self, s: AgentState) -> dict:
        outcome = self._outcome(s)
        log_event("stage", node="reply", outcome=outcome)
        if s.command and s.command.intent in ANSWER_INTENTS and s.reply and not s.unknown_period:
            return {"reply": s.reply, "outcome": outcome}  # qa_agent / answer_report wrote the answer
        return {"reply": self._render(s), "outcome": outcome}

    def _outcome(self, s: AgentState) -> str:
        if s.outcome:
            return s.outcome
        if s.command and s.command.intent in ANSWER_INTENTS and s.unknown_period:
            return "need_period"
        if s.command and s.command.intent == REPORT_INTENT and s.report and "error_code" in s.report:
            return "error:SQL_FAILED"
        if s.command and s.command.intent == "ngoai_pham_vi":
            return "out_of_scope"
        if s.review and s.review.get("action") == "reject":
            return "rejected_user"
        if s.review and s.review.get("action") == "edit":
            return "edit_limit"
        return "done"

    def _render(self, s: AgentState) -> str:
        o = self._outcome(s)
        inv = s.invoice
        label = f"hóa đơn {inv.invoice_symbol or '?'}/{inv.invoice_number or '?'}" if inv else "hóa đơn"
        if o == "written":
            mark = " (đã duyệt dù lệch tổng tiền)" if any(c.code in ("TOTAL_MATCH", "VAT_MATCH") and c.failed for c in s.checks) else ""
            return (f"Đã ghi {label}, tổng {_vnd(inv.total_amount)}, danh mục {s.category.name}"
                    f" (bút toán #{s.result['entry_id']}){mark}.")
        if o == "already_written":
            return f"{label} đã được ghi trước đó (bút toán #{s.result['entry_id']}); không ghi thêm."
        if o == "duplicate":
            return f"{label} đã có trong sổ (bút toán #{s.duplicate_of}); không ghi lại."
        if o == "updated":
            return f"Đã sửa bút toán #{s.result['entry_id']}: {s.command.patch} (phiên bản {s.result['version']})."
        if o == "rejected_rule":
            return f"Không ghi được {label}: {', '.join(s.reasons)}. Hãy gửi lại file rõ hơn."
        if o == "rejected_user":
            return f"Đã bỏ qua {label} theo yêu cầu; không ghi gì."
        if o == "edit_limit":
            return f"Đã sửa quá {self.s.max_edit} lần; dừng lại. Hãy nhập lại hóa đơn."
        if o == "cancelled":
            return "Đã hủy; không ghi gì."
        if o == "need_file":
            return "Cần gửi kèm file hóa đơn (XML hoặc PDF)."
        if o == "need_period":
            return (f"Tôi chưa hiểu khoảng thời gian '{s.unknown_period}'. Bạn nói rõ, ví dụ 'tháng 11/2026' "
                    "hoặc 'từ 01/11 đến 15/11'.")
        if o == "error:SQL_FAILED":
            return f"Chưa trả lời được câu này bằng truy vấn tự do (đã thử {self.s.sql_max_attempts} lần). Thử hỏi gọn hơn."
        if o == "out_of_scope":
            return "Tôi hỗ trợ ghi hóa đơn, sửa danh mục bút toán, hỏi số liệu trong sổ và hỏi quy định hóa đơn."
        if o.startswith("error:"):
            code = o.split(":", 1)[1]
            messages = {
                "DUPLICATE_INVOICE": "hóa đơn này đã có trong sổ",
                "BAD_CATEGORY": "danh mục không có trong sổ",
                "INVALID_INVOICE": "hóa đơn thiếu MST, ký hiệu hoặc số hóa đơn; hãy dùng --edit để điền",
                "VERSION_CONFLICT": "bút toán vừa bị thay đổi; hãy đọc lại rồi sửa",
                "NOT_FOUND": "không tìm thấy bút toán",
                "INVALID_PATCH": "chỉ sửa được danh mục và ghi chú",
                "UNREADABLE": "không đọc được file (nhận XML, PDF, ảnh JPEG/PNG)",
                "VLM_UNAVAILABLE": "chưa đọc được ảnh vì model đọc ảnh chưa sẵn sàng trên máy",
                "FILE_TOO_LARGE": "file quá lớn",
                "FILE_NOT_ALLOWED": "file không hợp lệ",
                "BAD_ACTION": "hành động không hợp lệ ở bước này",
                "BAD_EDIT_FIELD": f"không sửa được trường {', '.join(s.reasons)}",
                "BAD_EDIT_VALUE": f"không đọc được số tiền ở trường {', '.join(s.reasons)}",
                "SQL_PARSE": "câu truy vấn sai cú pháp",
                "SQL_REJECTED": "câu truy vấn không được phép (chỉ đọc báo cáo)",
                "SQL_ERROR": "câu truy vấn bị lỗi khi chạy",
                "SQL_TIMEOUT": "truy vấn chạy quá lâu",
                "REPORT_DB_UNSUPPORTED": "loại cơ sở dữ liệu báo cáo chưa được hỗ trợ",
            }
            return f"Không thực hiện được: {messages.get(code, code)}."
        return "Xong."
