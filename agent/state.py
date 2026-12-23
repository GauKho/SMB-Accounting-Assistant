"""Graph state and the contracts the ledger graph depends on (spec 5.5, proposal A.1)."""

from __future__ import annotations

from typing import Any, Awaitable, Literal, Protocol

from pydantic import BaseModel, Field, ValidationInfo, field_validator

from core.periods import DateRange
from core.schemas import CategoryPick, CheckResult, Invoice

Intent = Literal[
    "ghi_chung_tu",
    "sua_ban_ghi",
    "truy_van_tong_hop",
    "truy_van_tu_do",
    "hoi_quy_dinh",
    "huy_thao_tac",
    "ngoai_pham_vi",
]


class ParsedCommand(BaseModel):
    intent: Intent
    slots: dict = Field(default_factory=dict)  # find_entry filters: invoice_number, seller_tax_id, vendor...
    patch: dict | None = None  # sua_ban_ghi only, e.g. {"category": "van_chuyen"}
    confidence: float = 0.0
    ambiguous: bool = False

    @field_validator("slots", "patch", mode="before")
    @classmethod
    def _null_text(cls, v, info: ValidationInfo):
        """Some models send the text "None"/"null" for an empty object: read it as empty."""
        if v is None or isinstance(v, str) and v.strip().lower() in ("", "none", "null"):
            return {} if info.field_name == "slots" else None
        return v


class AgentState(BaseModel):
    thread_id: str
    user_id: str = "cli"
    conversation_id: str | None = None  # chat this turn belongs to (memory key); one thread per turn
    history: list[dict] = Field(default_factory=list)  # last finished turns of the chat: {"q": ..., "a": ...}
    text: str | None = None
    asked: str | None = None  # the user's own words when parse_intent rewrote a follow-up into `text`
    file_uri: str | None = None
    command: ParsedCommand | None = None
    periods: list[DateRange] = Field(default_factory=list)  # computed by code from slots.period_texts
    unknown_period: str | None = None  # a phrase normalize_period could not read
    tools_used: list[str] = Field(default_factory=list)  # read tools qa_agent called
    rule_queries: list[str] = Field(default_factory=list)  # search_rules queries qa_agent wrote
    rule_hits: list[dict] = Field(default_factory=list)  # {van_ban, dieu, khoan} search_rules returned
    rule_sources: list[str] = Field(default_factory=list)  # chunk_ids qa_agent named as its sources
    invoice: Invoice | None = None
    category: CategoryPick | None = None
    checks: list[CheckResult] = Field(default_factory=list)
    entry: dict | None = None  # row from list_entries, for sua_ban_ghi
    decision: Literal["auto", "review", "reject"] | None = None
    reasons: list[str] = Field(default_factory=list)
    review: dict | None = None
    duplicate_of: int | None = None
    clarify_count: int = 0
    edit_rounds: int = 0
    result: dict | None = None  # add_entry / update_entry output
    outcome: str | None = None  # what reply() renders, e.g. "written", "error:BAD_CATEGORY"
    reply: str | None = None
    sql: str | None = None  # truy_van_tu_do: last SELECT gen_sql wrote
    sql_explain: str | None = None
    sql_attempts: int = 0
    sql_drafts: list[dict] = Field(default_factory=list)  # all drafts of the last try when sql_samples > 1
    sql_votes: int | None = None  # drafts whose result matched the chosen one (out of len(sql_drafts))
    report: dict | None = None  # run_report output, or {"error_code", "error"}


class SqlDraft(BaseModel):
    sql: str = Field(description="One SELECT on the report views")
    explain: str = Field(description="Short Vietnamese description of what the query computes")


class ToolFailure(Exception):
    """A tool returned a business error (code like DUPLICATE_INVOICE)."""

    def __init__(self, code: str, message: str = ""):
        self.code = code
        super().__init__(f"{code}: {message}" if message else code)


class TransientToolError(Exception):
    """Temporary tool failure; the node's RetryPolicy retries with the same idempotency key."""


RETRYABLE = frozenset({"DB_ERROR"})


class ToolCaller(Protocol):
    def __call__(self, name: str, args: dict) -> Awaitable[Any]: ...


class Brain(Protocol):
    async def condense(self, history: list[dict], text: str) -> str: ...

    async def parse_intent(self, text: str) -> ParsedCommand: ...

    async def classify(self, invoice: Invoice, categories: list[str]) -> CategoryPick: ...

    async def gen_sql(self, question: str, periods: list[DateRange], schema: str, dialect: str,
                      previous: tuple[str, str] | None) -> SqlDraft: ...

    async def answer_report(self, question: str, explain: str, table: str,
                            mode: Literal["answer", "comment"]) -> str: ...
